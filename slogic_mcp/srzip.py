"""Interchange for single-device digital sigrok v2 sessions."""
from __future__ import annotations

import configparser
from decimal import Decimal
import hashlib
import io
from pathlib import Path
import re
import tempfile
import uuid
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile
import zlib

import numpy as np

from .backend import Backend, LogicError, MAX_SAMPLES, write_json


def export_sr(backend: Backend, capture_id: str, *, decoder_session: Path | None = None) -> dict:
    return write_sr(backend, capture_id, decoder_session, physical_names=decoder_session is not None)


def write_sr(backend: Backend, capture_id: str, destination: Path | None, *, physical_names: bool = False) -> dict:
    meta = backend.metadata(capture_id)
    folder = backend.data_dir / capture_id
    channels = meta["channels"]
    probes = max(channels) + 1
    count = meta["actual_samples"]
    unit = (probes + 7) // 8
    names = {} if physical_names else meta.get("channel_names", {})
    config = configparser.ConfigParser(interpolation=None)
    config["global"] = {"sigrok version": "slogic-mcp"}
    config["device 1"] = {"capturefile": "logic-1", "unitsize": str(unit), "total probes": str(probes),
                          "samplerate": f"{meta['sample_rate_hz']} Hz", "total analog": "0",
                          **{f"probe{ch + 1}": names.get(str(ch), f"CH{ch}") for ch in channels}}
    header = io.StringIO()
    config.write(header, space_around_delimiters=False)
    bits = {ch: np.frombuffer(backend.load(capture_id, ch)[0], dtype="u1") for ch in channels}
    dest = destination or folder / "waveform.sr"
    with tempfile.TemporaryDirectory(dir=dest.parent) as staging:
        tmp = Path(staging) / dest.name
        with ZipFile(tmp, "x", compression=ZIP_DEFLATED, compresslevel=1) as archive:
            archive.writestr("version", "2")
            archive.writestr("metadata", header.getvalue())
            with archive.open("logic-1-1", "w") as stream:
                for start in range(0, count, 1_048_576):
                    end = min(count, start + 1_048_576)
                    words = np.zeros(end - start, dtype="u1" if unit == 1 else "<u2")
                    for ch, raw in bits.items():
                        levels = np.unpackbits(raw[start // 8:(end + 7) // 8], bitorder="little")
                        words |= levels[:end - start].astype(words.dtype) << ch
                    stream.write(words.tobytes())
        tmp.replace(dest)
    return {"capture_id": capture_id, "path": str(dest), "sample_rate_hz": meta["sample_rate_hz"],
            "actual_samples": count, "channels": channels}


def read_session(archive: ZipFile):
    entries = archive.infolist()
    if len(entries) > 4096 or len({entry.filename for entry in entries}) != len(entries):
        raise ValueError("Too many or duplicate ZIP members")
    if archive.getinfo("version").file_size != 1 or archive.read("version") != b"2":
        raise ValueError("Expected a sigrok version 2 session")
    if archive.getinfo("metadata").file_size > 65536:
        raise ValueError("Oversized session metadata")
    config = configparser.ConfigParser(interpolation=None)
    config.read_string(archive.read("metadata").decode("utf-8"))
    if set(config.sections()) != {"global", "device 1"}:
        raise ValueError("Expected a single-device session")
    dev = config["device 1"]
    probes, unit = int(dev["total probes"]), int(dev["unitsize"])
    if not 1 <= probes <= 16 or not (probes + 7) // 8 <= unit <= 2 or int(dev.get("total analog", 0)):
        raise ValueError("Expected a digital session with 1..16 probes and 1 or 2 bytes/sample")
    names = {str(ch): dev[f"probe{ch + 1}"] for ch in range(probes) if f"probe{ch + 1}" in dev}
    if not names:
        raise ValueError("No enabled digital probes")
    if any(any(ord(c) < 32 for c in name) for name in names.values()):
        raise ValueError("Invalid probe name")
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(GHz|MHz|kHz|Hz)", dev["samplerate"], re.IGNORECASE)
    if not match:
        raise ValueError("Unsupported sample rate")
    rate = Decimal(match[1]) * {"ghz": 10**9, "mhz": 10**6, "khz": 1000, "hz": 1}[match[2].lower()]
    if not 1 <= rate <= 10_000_000_000 or rate != int(rate):
        raise ValueError("Expected a positive integer rate in Hz")
    base = dev["capturefile"]
    chunks = {}
    for entry in entries:
        if entry.filename in ("version", "metadata"):
            continue
        if entry.filename == base:
            chunks[0] = entry
        else:
            part = re.fullmatch(re.escape(base) + r"-([1-9]\d{0,5})", entry.filename)
            if part:
                chunks[int(part[1])] = entry
            elif entry.filename.startswith(base + "-"):
                raise ValueError("Invalid chunk name")
    if not chunks or (set(chunks) != {0} and set(chunks) != set(range(1, len(chunks) + 1))):
        raise ValueError("Missing, mixed or nonconsecutive logic chunks")
    size = sum(ch.file_size for ch in chunks.values())
    if not 1 <= size // unit <= MAX_SAMPLES or any(ch.file_size % unit for ch in chunks.values()):
        raise ValueError("Unaligned or oversized logic data")
    data = bytearray()
    for _, entry in sorted(chunks.items()):
        data.extend(archive.read(entry))  # Also validates ZIP CRC.
    return int(rate), names, np.frombuffer(data, dtype="u1" if unit == 1 else "<u2")


def import_sr(backend: Backend, path: str) -> dict:
    source = Path(path).expanduser()
    if source.suffix.lower() != ".sr":
        raise LogicError("INVALID_CONFIG", "Expected a local .sr session file")
    try:
        if not source.is_file() or source.stat().st_size > 2 * MAX_SAMPLES + 2_000_000:
            raise ValueError("Missing or oversized .sr file")
        with ZipFile(source) as archive:
            rate, names, values = read_session(archive)
    except (OSError, ValueError, BadZipFile, KeyError, configparser.Error, RuntimeError, EOFError, zlib.error) as exc:
        raise LogicError("ARTIFACT_INVALID", str(exc)) from exc
    capture_id = uuid.uuid4().hex
    folder = backend.data_dir / capture_id
    backend.data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=backend.data_dir) as staging:
        # Rename a child so the context manager only cleans up the staging directory.
        pending = Path(staging) / capture_id
        pending.mkdir()
        hashes = {}
        channels = [int(ch) for ch in names]
        for ch in channels:
            packed = np.packbits(((values >> ch) & 1).astype("u1"), bitorder="little").tobytes()
            (pending / f"ch{ch:02d}.bits").write_bytes(packed)
            hashes[str(ch)] = hashlib.sha256(packed).hexdigest()
        meta = {"success": True, "schema_version": 2, "capture_id": capture_id, "backend": "sr",
                "evidence_source": "IMPORTED_SR", "data_integrity": "COMPLETE", "mode": "replay",
                "sample_rate_hz": rate, "channels": channels, "channel_names": names,
                "requested_samples": len(values), "actual_samples": len(values), "sha256": hashes,
                "source_file": source.name}
        write_json(pending / "meta.json", meta)
        pending.rename(folder)
    return {**meta, "capture_path": str(folder)}
