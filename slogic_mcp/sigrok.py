"""Optional sigrok-cli decoder discovery and offline annotation output."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from .backend import LogicError, require
from .srzip import export_sr

IDENT = r"[A-Za-z0-9_][A-Za-z0-9_-]*"


def _read(pipe, limit):
    data = bytearray()
    size = 0
    with pipe:
        while chunk := pipe.read(65536):
            data.extend(chunk[:max(0, limit - len(data))])
            size += len(chunk)
    if size > limit:
        data = data.rpartition(b"\n")[0]
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n"), size > limit


def run_cli(args):
    exe = shutil.which(os.environ.get("SIGROK_CLI") or "sigrok-cli")
    if not exe:
        raise LogicError("DECODER_UNAVAILABLE", "Install sigrok-cli with libsigrokdecode or set SIGROK_CLI.")
    env = {**os.environ, "LC_ALL": "C"}
    # PyInstaller's private libraries are intended for the MCP process.
    if sys.platform.startswith("linux") and getattr(sys, "frozen", False):
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
        else:
            env.pop("LD_LIBRARY_PATH", None)
    try:
        proc = subprocess.Popen([exe, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, env=env)
    except OSError as exc:
        raise LogicError("DECODER_UNAVAILABLE", f"Cannot start sigrok-cli: {exc}") from exc
    with proc, ThreadPoolExecutor(2) as pool:
        out = pool.submit(_read, proc.stdout, 2_000_000)
        err = pool.submit(_read, proc.stderr, 8192)
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise LogicError("DECODER_TIMEOUT", "sigrok-cli exceeded 60 seconds")
        msg, _ = err.result()
        if proc.returncode or re.search(r"critical|failed|traceback|error:", msg, re.I):
            raise LogicError("DECODER_ERROR", msg.strip() or f"sigrok-cli exited with {proc.returncode}")
        output, truncated = out.result()
    return output, truncated, msg.strip()


def catalog():
    text, _, _ = run_cli(["--list-supported"])
    section = text.partition("Supported protocol decoders:\n")[2].split("\n\n", 1)[0]
    items = [{"id": m[1], "name": m[2]} for m in re.finditer(
        rf"^[ \t]+({IDENT})[ \t]+([^\n]+)$", section, re.M)]
    if not items:
        raise LogicError("DECODER_UNAVAILABLE", "sigrok-cli reported no installed protocol decoders")
    return {"decoders": items, "decoder_count": len(items)}


def decoder_info(decoder):
    require(re.fullmatch(IDENT, decoder) is not None, "Invalid decoder ID")
    text, _, _ = run_cli(["--show", "-P", decoder])
    if not re.search(rf"^ID: {re.escape(decoder)}$", text, re.M):
        raise LogicError("DECODER_ERROR", f"Decoder not found: {decoder}")
    lines = text.split("Documentation:\n", 1)[0].splitlines()
    result = {"id": decoder, "required_channels": {}, "optional_channels": {}, "options": {}, "inputs": [], "outputs": []}
    sections = {"Required channels:": "required_channels", "Optional channels:": "optional_channels",
                "Options:": "options", "Possible decoder input IDs:": "inputs",
                "Possible decoder output IDs:": "outputs"}
    section = None
    for line in lines:
        if line.startswith("- "):
            if section in ("inputs", "outputs"):
                result[section].append(line[2:])
            elif section:
                match = re.fullmatch(rf"- ({IDENT})(?: \((.*?)\))?: (.*)", line)
                if match:
                    result[section][match[1]] = match[3]
        else:
            section = sections.get(line)
            if line.startswith(("Name: ", "Description: ")):
                key, value = line.split(": ", 1)
                result[key.lower()] = value
    return result


def decode(backend, capture_id, decoder, pins, options, max_annotations, stack):
    require(1 <= max_annotations <= 1000, "max_annotations must be 1..1000")
    spec = decoder_info(decoder)
    require("logic" in spec["inputs"], f"{decoder} requires upstream decoder(s): {spec['inputs']}")
    required, optional = set(spec["required_channels"]), set(spec["optional_channels"])
    require(required <= pins.keys() <= required | optional and pins,
            f"Map required pins {sorted(required)}; optional pins {sorted(optional)}")
    meta = backend.metadata(capture_id)
    require(all(type(ch) is int and ch in meta["channels"] for ch in pins.values()), "Pin refers to an unrecorded channel")
    stack = stack or []
    require(len(stack) <= 7 and len(set([decoder, *stack])) == len(stack) + 1,
            "Specify up to seven distinct upper decoders")
    parts = {decoder: [decoder, *(f"{pin}=CH{ch}" for pin, ch in pins.items())]}
    specs = {decoder: spec}
    for upper in stack:
        info = decoder_info(upper)
        require(bool(set(info["inputs"]) & set(spec["outputs"])),
                f"{upper} expects {info['inputs']}; {spec['id']} provides {spec['outputs']}")
        parts[upper] = [upper]
        specs[upper] = spec = info
    options = options or {}
    for name, value in options.items():
        layer, key = name.split(".", 1) if "." in name else (decoder, name)
        require(layer in specs and key in specs[layer]["options"], f"Unknown decoder option {name}")
        require(len(str(value)) <= 256 and re.fullmatch(r"[^,:=\x00-\x1f\x7f]+", str(value)),
                "Invalid decoder option value")
        parts[layer].append(f"{key}={value}")
    pipeline = ",".join(":".join(arguments) for arguments in parts.values())
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "input.sr"
        export_sr(backend, capture_id, decoder_session=path)
        output, truncated, warnings = run_cli(["-i", str(path), "-P", pipeline,
                                              "--protocol-decoder-samplenum"])
    rows = []
    for line in output.splitlines():
        if not line:
            continue
        m = re.fullmatch(r"(\d+)-(\d+) ([^:]+): (.*)", line)
        if not m:
            raise LogicError("DECODER_ERROR", f"Unrecognized sigrok annotation: {line[:200]}")
        if len(rows) == max_annotations:
            truncated = True
            break
        start, end = int(m[1]), int(m[2])
        rows.append({"start_sample": start, "end_sample": end, "start_s": start / meta["sample_rate_hz"],
                     "end_s": end / meta["sample_rate_hz"], "decoder": m[3], "text": m[4]})
    return {"capture_id": capture_id, "decoder": decoder, "stack": stack, "pins": pins, "options": options,
            "evidence_source": meta["evidence_source"], "sample_rate_hz": meta["sample_rate_hz"],
            "annotations": rows, "annotations_truncated": truncated, "warnings": warnings}
