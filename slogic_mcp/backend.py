"""Validated CLI boundary and exact-length, bit-packed capture storage."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MAX_SAMPLES = 32_000_000
SAMPLE_RATES = (5, 8, 10, 16, 20, 25, 32, 40, 50, 80, 100, 160, 200, 400, 800)
SAMPLE_RATES = tuple(rate * 1_000_000 for rate in SAMPLE_RATES)
TRIGGERS = ("none", "rising", "falling", "high", "low", "edge")


class LogicError(Exception):
    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.payload = {"success": False, "error_code": code, "message": message, **details}


def require(condition: bool, message: str):
    if not condition:
        raise LogicError("INVALID_CONFIG", message)


def validate_channels(channels: list[int]) -> int:
    require(isinstance(channels, list) and 1 <= len(channels) <= 16,
            "channels must contain 1 to 16 distinct channel numbers")
    require(all(type(ch) is int and 0 <= ch <= 15 for ch in channels),
            "Channel numbers must be integers from 0 to 15")
    require(len(set(channels)) == len(channels), "Duplicate channels are not allowed")
    return next(mode for mode in (4, 8, 16) if max(channels) < mode)


def capabilities() -> dict:
    windows = sys.platform == "win32"
    return {
        "model": "SLogic16U3", "channels": 16, "mode": "stream",
        "threshold_range_v": [0.0, 6.0], "threshold_step_v": 0.1,
        "max_capture_samples": MAX_SAMPLES, "trigger_types": list(TRIGGERS),
        "channel_modes": [
            {"channels": mode, "channel_range": [0, mode - 1],
             "max_sample_rate_hz": cap,
             "sample_rates_hz": [r for r in SAMPLE_RATES if r <= cap]}
            for mode, cap in ((4, 400_000_000 if windows else 800_000_000),
                              (8, 200_000_000 if windows else 400_000_000),
                              (16, 100_000_000 if windows else 200_000_000))],
        "note": "Channel mode follows the HIGHEST channel index, not list length. "
                "These ceilings require USB3; logic_status reports actual link limits. "
                "Windows uses conservative half-bandwidth limits. Triggering is software based.",
    }


class Backend:
    def __init__(self, data_dir: Path | None = None, cli: Path | None = None):
        self.data_dir = Path(data_dir or os.environ.get(
            "SLOGIC_DATA_DIR", str(Path.home() / ".slogic-mcp" / "captures"))).expanduser().resolve()
        self.cli = cli
        self.lock = threading.Lock()

    def find_cli(self) -> Path:
        override = self.cli or os.environ.get("SLOGIC_CLI")
        if override:
            candidate = Path(override).expanduser().resolve()
            if candidate.is_file():
                return candidate
            raise LogicError("CLI_NOT_FOUND", f"Configured SLOGIC_CLI does not exist: {candidate}")
        name = "slogic-cli.exe" if sys.platform == "win32" else "slogic-cli"
        for candidate in (Path(__file__).parent / "bin" / name,
                          ROOT / "build" / name, ROOT / "build" / "Release" / name):
            if candidate.is_file():
                return candidate.resolve()
        found = shutil.which(name)
        if found:
            return Path(found)
        raise LogicError("CLI_NOT_FOUND", "Build slogic-cli with CMake or set SLOGIC_CLI to its absolute path")

    def run(self, args: list[str], timeout: float = 15) -> dict:
        cli = self.find_cli()
        if not self.lock.acquire(blocking=False):
            raise LogicError("DEVICE_BUSY", "Another hardware operation is running in this server")
        try:
            try:
                proc = subprocess.run([str(cli), *args], capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                raise LogicError("CLI_TIMEOUT", "Capture process exceeded its deadline; artifacts are incomplete") from exc
            except OSError as exc:
                raise LogicError("CLI_EXECUTION_FAILED", str(exc)) from exc
            try:
                result = json.loads(proc.stdout)
            except ValueError as exc:
                raise LogicError("CLI_INVALID_OUTPUT", "CLI stdout is not a JSON result",
                                 diagnostic=proc.stderr[-4000:]) from exc
            if not isinstance(result, dict) or type(result.get("success")) is not bool:
                raise LogicError("CLI_INVALID_OUTPUT", "CLI result must contain a boolean success field")
            if proc.returncode or not result["success"]:
                result["success"] = False
                result.setdefault("error_code", "CLI_FAILED")
                result["diagnostic"] = proc.stderr[-4000:]
                raise LogicError(result["error_code"], result.get("message", "Acquisition failed"),
                                 **{k: v for k, v in result.items() if k not in ("success", "error_code", "message")})
            return result
        finally:
            self.lock.release()

    def status(self) -> dict:
        return {**self.run(["status"]), "capabilities": capabilities()}

    def capture(self, channels: list[int], sample_rate_hz: int, duration_ms: float,
                threshold_v: float, trigger: str, trigger_channel: int,
                pretrigger_percent: int, timeout_ms: int, device: str | None) -> dict:
        mode = validate_channels(channels)
        require(type(sample_rate_hz) is int and sample_rate_hz in SAMPLE_RATES,
                f"Unsupported rate; use one of {SAMPLE_RATES}")
        cap = next(item["max_sample_rate_hz"] for item in capabilities()["channel_modes"]
                   if item["channels"] == mode)
        if sample_rate_hz > cap:
            valid_modes = [item for item in capabilities()["channel_modes"]
                           if item["max_sample_rate_hz"] >= sample_rate_hz]
            suggestion = (f"Use only CH0..CH{valid_modes[-1]['channels'] - 1} at this rate; "
                          "retain required signal and trigger channels, or lower sample_rate_hz") if valid_modes else "Lower sample_rate_hz"
            raise LogicError("BANDWIDTH_EXCEEDED", f"CH{max(channels)} requires {mode}-channel mode, capped at {cap} Hz",
                             suggested_action=suggestion, channel_mode=mode, max_sample_rate_hz=cap)
        require(isinstance(duration_ms, (float, int)) and not isinstance(duration_ms, bool)
                and math.isfinite(duration_ms) and 0 < duration_ms <= 300_000,
                "duration_ms must be finite and between 0 and 300000")
        count = math.ceil(sample_rate_hz * duration_ms / 1000)
        require(1 <= count <= MAX_SAMPLES, f"Capture must contain 1..{MAX_SAMPLES} samples; reduce duration or rate")
        require(isinstance(threshold_v, (float, int)) and not isinstance(threshold_v, bool)
                and math.isfinite(threshold_v) and 0 <= threshold_v <= 6,
                "threshold_v must be finite and within 0..6 V")
        require(abs(threshold_v * 10 - round(threshold_v * 10)) < 1e-7,
                "threshold_v must use 0.1 V steps")
        require(trigger in TRIGGERS, f"trigger must be one of {TRIGGERS}")
        require(type(trigger_channel) is int and 0 <= trigger_channel <= 15,
                "trigger_channel must be an integer from 0 to 15")
        require(trigger == "none" or trigger_channel in channels, "Trigger channel must be included in channels")
        require(type(pretrigger_percent) is int and 0 <= pretrigger_percent <= 90,
                "pretrigger_percent must be an integer from 0 to 90")
        require(trigger != "none" or pretrigger_percent == 0, "Pretrigger requires a trigger")
        require(type(timeout_ms) is int and 100 <= timeout_ms <= 300_000 and timeout_ms > duration_ms,
                "timeout_ms must be 100..300000 and longer than capture duration")
        require(device is None or bool(re.fullmatch(r"usb/\d+-\d+(?:\.\d+)*", device)),
                "device must be a USB port path returned by logic_status")
        # Resolve the executable before creating artifacts when the build is missing.
        self.find_cli()
        capture_id = uuid.uuid4().hex
        folder = self.data_dir / capture_id
        folder.mkdir(parents=True)
        raw_path = folder / "samples.raw"
        args = ["capture", "--channels", str(mode), "--sample-rate", str(sample_rate_hz),
                "--samples", str(count), "--threshold", str(threshold_v), "--trigger", trigger,
                "--trigger-channel", str(trigger_channel if trigger != "none" else 0),
                "--pretrigger-percent", str(pretrigger_percent), "--timeout-ms", str(timeout_ms),
                "--out", str(raw_path)]
        if device:
            args += ["--device", device]
        try:
            result = self.run(args, timeout=timeout_ms / 1000 + 20)
            for key, expected in (("sample_rate_hz", sample_rate_hz), ("channel_mode", mode),
                                  ("requested_samples", count), ("actual_samples", count),
                                  ("unitsize", 1 if mode <= 8 else 2)):
                if type(result.get(key)) is not int or result[key] != expected:
                    raise LogicError("CAPTURE_CONTRACT_ERROR", f"Driver returned unexpected {key}")
            if result.get("data_integrity") != "COMPLETE" or result.get("evidence_source") != "HARDWARE_CAPTURE":
                raise LogicError("CAPTURE_INCOMPLETE", "Driver did not confirm a complete hardware capture")
            if trigger != "none" and result.get("triggered") is not True:
                raise LogicError("CAPTURE_INCOMPLETE", "Driver did not confirm the requested trigger")
            if not raw_path.is_file() or raw_path.stat().st_size != count * result["unitsize"]:
                raise LogicError("CAPTURE_INCOMPLETE", "Raw sample file length does not match the exact requested count")
            values = np.memmap(raw_path, mode="r", dtype="u1" if mode <= 8 else "<u2")
            hashes = {}
            for ch in channels:
                packed = np.packbits(((values >> ch) & 1).astype(np.uint8), bitorder="little").tobytes()
                (folder / f"ch{ch:02d}.bits").write_bytes(packed)
                hashes[str(ch)] = hashlib.sha256(packed).hexdigest()
            del values
            meta = {**result, "schema_version": 1, "capture_id": capture_id, "channels": channels,
                    "mode": "stream", "threshold_v": threshold_v, "trigger": trigger,
                    "trigger_channel": trigger_channel if trigger != "none" else None,
                    "pretrigger_percent": pretrigger_percent, "sha256": hashes}
            (folder / "meta.json").write_text(json.dumps(meta, indent=2, allow_nan=False), encoding="utf-8")
            return {**meta, "capture_path": str(folder)}
        except (LogicError, OSError) as exc:
            failure = exc.payload if isinstance(exc, LogicError) else {
                "success": False, "error_code": "ARTIFACT_ERROR", "message": str(exc)}
            # A failed metadata write must never leave an analyzable success record.
            (folder / "meta.json").unlink(missing_ok=True)
            try:
                (folder / "failure.json").write_text(json.dumps(failure, indent=2), encoding="utf-8")
            except OSError:
                pass  # Disk-full errors still return the original failure to the client.
            raise LogicError(failure["error_code"], failure["message"],
                             **{k: v for k, v in failure.items() if k not in ("success", "error_code", "message")},
                             capture_id=capture_id, capture_path=str(folder)) from exc

    def load(self, capture_id: str, channel: int) -> tuple[bytes, dict]:
        require(bool(re.fullmatch(r"[0-9a-f]{32}", capture_id)), "Use a capture_id returned by logic_capture")
        validate_channels([channel])
        folder = self.data_dir / capture_id
        try:
            meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                raise ValueError("Invalid metadata object")
            if meta.get("schema_version") != 1 or meta.get("capture_id") != capture_id:
                raise ValueError("Invalid capture metadata version or ID")
            if meta.get("success") is not True or meta.get("data_integrity") != "COMPLETE":
                raise ValueError("Capture is incomplete")
            if meta.get("evidence_source") != "HARDWARE_CAPTURE" or meta.get("mode") != "stream":
                raise ValueError("Capture provenance or mode is unsupported")
            count = meta.get("actual_samples")
            if type(count) is not int or not 1 <= count <= MAX_SAMPLES or count != meta.get("requested_samples"):
                raise ValueError("Invalid sample count")
            rate = meta.get("sample_rate_hz")
            if type(rate) is not int or rate not in SAMPLE_RATES:
                raise ValueError("Invalid sample rate")
            mode = validate_channels(meta.get("channels"))
            if meta.get("channel_mode") != mode:
                raise ValueError("Channel mode disagrees with recorded channels")
            if channel not in meta["channels"]:
                raise ValueError(f"CH{channel} was not recorded")
            path = folder / f"ch{channel:02d}.bits"
            if path.stat().st_size != (count + 7) // 8:
                raise ValueError("Channel file size disagrees with sample count")
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != meta.get("sha256", {}).get(str(channel)):
                raise ValueError("Channel SHA-256 mismatch")
            return raw, meta
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise LogicError("ARTIFACT_INVALID", str(exc)) from exc
