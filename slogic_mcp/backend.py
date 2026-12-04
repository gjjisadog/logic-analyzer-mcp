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
import time
import uuid
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MAX_SAMPLES = 32_000_000
SAMPLE_RATES = (5, 8, 10, 16, 20, 25, 32, 40, 50, 80, 100, 160, 200, 400, 800)
SAMPLE_RATES = tuple(rate * 1_000_000 for rate in SAMPLE_RATES)
ATK_RATES = tuple(mhz * 1_000_000 for mhz in (1, 2, 4, 5, 10, 20, 25, 40, 50, 100, 200, 250, 500, 1000))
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
        "model": "SLogic16U3", "backend": "slogic", "channels": 16, "mode": "stream",
        "trigger_implementation": "software",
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


def atk_capabilities(model: str) -> dict:
    plus = model == "ATK-DL16 Plus"
    limits = [(8, 1000), (16, 500)] if plus else [(16, 250)]
    return {"backend": "atk", "model": model, "channels": 16, "mode": "buffer",
            "trigger_implementation": "hardware", "trigger_types": list(TRIGGERS),
            "threshold_range_v": [-5.0, 5.0], "threshold_step_v": 0.1,
            "max_capture_samples": MAX_SAMPLES,
            "channel_modes": [{"max_enabled_channels": n, "max_sample_rate_hz": mhz * 1_000_000,
                               "sample_rates_hz": [r for r in ATK_RATES if r <= mhz * 1_000_000]}
                              for n, mhz in limits]}


def check_id(capture_id: str):
    require(isinstance(capture_id, str) and bool(re.fullmatch(r"[0-9a-f]{32}", capture_id)),
            "Use a capture_id returned by the server")


def write_json(path: Path, data: dict):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, allow_nan=False), encoding="utf-8")
    temp.replace(path)


class Backend:
    def __init__(self, data_dir: Path | None = None, cli: Path | None = None):
        self.data_dir = Path(data_dir or os.environ.get(
            "SLOGIC_DATA_DIR", str(Path.home() / ".slogic-mcp" / "captures"))).expanduser().resolve()
        self.cli = cli
        self.lock = threading.Lock()
        self.jobs_lock = threading.Condition()
        self.jobs: dict[str, threading.Event] = {}
        self.device_locks: dict[str, threading.Lock] = {}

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

    def run(self, args: list[str], timeout: float = 15, cancel: threading.Event | None = None) -> dict:
        cli = self.find_cli()
        lock = self.lock
        if "--device" in args:
            port = args[args.index("--device") + 1]
            with self.jobs_lock:
                lock = self.device_locks.setdefault(port, threading.Lock())
        if not lock.acquire(blocking=False):
            raise LogicError("DEVICE_BUSY", "Another operation is running on the selected device")
        try:
            command = [str(cli), *args]
            cwd = None
            if "--out" in command:
                # Win32 launches cwd as Unicode; relative ASCII names also work in C fopen().
                index = command.index("--out") + 1
                output = Path(command[index])
                if args[0] == "atk-capture":
                    cwd, command[index] = output, "."
                else:
                    cwd, command[index] = output.parent, output.name
                if "--cancel-file" in command:
                    command[command.index("--cancel-file") + 1] = "cancel.request"
            try:
                options = dict(cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                               encoding="utf-8", errors="replace")
                if cancel is None:
                    proc = subprocess.run(command, timeout=timeout, **options)
                else:
                    with subprocess.Popen(command, **options) as child:
                        deadline = time.monotonic() + timeout
                        try:
                            while True:
                                if cancel.is_set():
                                    raise LogicError("CAPTURE_CANCELLED", "Capture cancelled")
                                remaining = deadline - time.monotonic()
                                if remaining <= 0:
                                    raise subprocess.TimeoutExpired(args, timeout)
                                try:
                                    stdout, stderr = child.communicate(timeout=min(remaining, 0.1))
                                    break
                                except subprocess.TimeoutExpired:
                                    continue
                        finally:
                            if child.poll() is None:
                                # A cooperative stop lets the native driver disarm before USB closes,
                                # including on Windows where terminate() bypasses signal handlers.
                                if "--cancel-file" in args:
                                    try:
                                        Path(args[args.index("--cancel-file") + 1]).touch()
                                    except OSError:
                                        child.terminate()
                                else:
                                    child.terminate()
                                try:
                                    child.communicate(timeout=2)
                                except subprocess.TimeoutExpired:
                                    child.kill()
                                    child.communicate()
                        proc = subprocess.CompletedProcess(args, child.returncode, stdout, stderr)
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
            lock.release()

    def status(self) -> dict:
        result = self.run(["status"])
        devices = result.get("devices")
        if not isinstance(devices, list) or not all(isinstance(d, dict) and
                isinstance(d.get("port"), str) and d.get("backend", "slogic") in ("slogic", "atk") for d in devices):
            raise LogicError("CLI_INVALID_OUTPUT", "Missing USB device list")
        for d in devices:
            brand = d.setdefault("backend", "slogic")  # Also accepts the original SLogic CLI.
            d.setdefault("model", "SLogic16U3")
            d["device_id"] = f"{brand}:{d['port']}" if d.get("port") else None
            d["trigger_implementation"] = "hardware" if brand == "atk" else "software"
        profiles = capabilities()
        if any(d["backend"] == "atk" for d in devices):
            models = {d["model"] for d in devices}
            result["model"] = next(iter(models)) if len(models) == 1 else None
            profiles = {"profiles": [capabilities(), atk_capabilities("ATK-DL16"), atk_capabilities("ATK-DL16 Plus")]}
        return {**result, "capabilities": profiles, "supported_backends": ["slogic", "atk"]}

    def select(self, device: str | None, devices: list[dict]) -> dict:
        if device is None:
            matches = devices
        else:
            matches = []
            for d in devices:
                if device in (d["device_id"], d["port"], d.get("serial"), d["model"]):
                    matches.append(d)
                elif device in ("ATK-DL16", "ATK-DL16 Plus") and d["backend"] == "atk":
                    if self.device_caps(d)["model"] == device:
                        matches.append(d)
        if not matches:
            raise LogicError("DEVICE_NOT_FOUND", "No matching analyzer", device=device)
        if len(matches) != 1:
            raise LogicError("AMBIGUOUS_DEVICE", "Select one device_id from logic_status",
                             devices=[d["device_id"] for d in matches])
        if not matches[0]["device_id"]:
            raise LogicError("DEVICE_OPEN_FAILED", "USB port unavailable; check device permissions")
        return matches[0]

    def device_caps(self, selected: dict) -> dict:
        if selected["backend"] == "atk":
            info = self.run(["atk-info", "--device", selected["port"]])
            if info.get("model") not in ("ATK-DL16", "ATK-DL16 Plus"):
                raise LogicError("CLI_INVALID_OUTPUT", "Unrecognized ATK model")
            caps = {**atk_capabilities(info["model"]), "usb_link": info.get("usb_link")}
        else:
            caps = capabilities()
            if selected.get("channel_modes"):
                caps["channel_modes"] = selected["channel_modes"]
        return {**selected, **caps}

    def capture(self, channels: list[int], sample_rate_hz: int, duration_ms: float,
                threshold_v: float, trigger: str, trigger_channel: int, pretrigger_percent: int,
                timeout_ms: int, device: str | None, background: bool = False) -> dict:
        mode = validate_channels(channels)
        require(type(sample_rate_hz) is int and sample_rate_hz in (*SAMPLE_RATES, *ATK_RATES),
                "Unsupported sample rate; consult logic_capabilities for the selected device")
        require(isinstance(duration_ms, (float, int)) and not isinstance(duration_ms, bool)
                and math.isfinite(duration_ms) and 0 < duration_ms <= 300_000,
                "duration_ms must be finite and between 0 and 300000")
        count = math.ceil(sample_rate_hz * duration_ms / 1000)
        require(1 <= count <= MAX_SAMPLES, f"Capture must contain 1..{MAX_SAMPLES} samples; reduce duration or rate")
        require(isinstance(threshold_v, (float, int)) and not isinstance(threshold_v, bool)
                and math.isfinite(threshold_v) and -5 <= threshold_v <= 6,
                "threshold_v must be finite and within the device range")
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
        require(device is None or (isinstance(device, str) and bool(device.strip()) and
                ("usb/" in device or "/" not in device) and ".." not in device),
                "device must be a device_id, port, serial or model from logic_status")
        status = self.status()
        devices = status["devices"]
        # Old callers without hardware still get offline SLogic configuration diagnostics.
        target = self.select(device, devices) if devices or device else None
        caps = self.device_caps(target) if target else capabilities()
        atk = caps["backend"] == "atk"
        low, high = caps["threshold_range_v"]
        require(low <= threshold_v <= high, f"{caps['model']} threshold must be within {low}..{high} V")
        if atk:
            profile = next(p for p in caps["channel_modes"] if len(channels) <= p["max_enabled_channels"])
        else:
            profile = next(p for p in caps["channel_modes"] if p["channels"] == mode)
        cap = profile["max_sample_rate_hz"]
        if sample_rate_hz not in profile["sample_rates_hz"]:
            candidates = [p for p in caps["channel_modes"] if sample_rate_hz in p["sample_rates_hz"]]
            suggestion = "Lower sample_rate_hz to a listed rate"
            if candidates:
                suggestion = (f"Select at most {candidates[-1]['max_enabled_channels']} channels"
                              if atk else f"Use only CH0..CH{candidates[-1]['channels'] - 1} at this rate")
            raise LogicError("BANDWIDTH_EXCEEDED" if sample_rate_hz > cap else "INVALID_CONFIG",
                             f"{caps['model']} does not support this rate with the selected channels",
                             suggested_action=suggestion, channel_mode=mode, max_sample_rate_hz=cap,
                             sample_rates_hz=profile["sample_rates_hz"])
        if target is None:
            raise LogicError("DEVICE_NOT_FOUND", "No logic analyzer is connected")
        capture_id = uuid.uuid4().hex
        folder = self.data_dir / capture_id
        folder.mkdir(parents=True)
        raw_path = folder / "samples.raw"
        args = ["atk-capture" if atk else "capture", "--channels",
                str(sum(1 << ch for ch in channels) if atk else mode),
                "--sample-rate", str(sample_rate_hz), "--samples", str(count),
                "--threshold", str(threshold_v), "--trigger", trigger,
                "--trigger-channel", str(trigger_channel if trigger != "none" else 0),
                "--pretrigger-percent", str(pretrigger_percent), "--timeout-ms", str(timeout_ms),
                "--out", str(folder if atk else raw_path), "--device", target["port"]]
        metadata = {"backend": caps["backend"], "model": caps["model"], "device_id": target["device_id"],
                    "device_serial": target.get("serial"), "usb_link": caps.get("usb_link"),
                    "mode": caps["mode"], "trigger": trigger,
                    "trigger_implementation": caps["trigger_implementation"], "threshold_v": threshold_v,
                    "trigger_channel": trigger_channel if trigger != "none" else None,
                    "pretrigger_percent": pretrigger_percent, "channels": channels}
        if target.get("serial") and status.get("serial_selection"):
            args += ["--serial", target["serial"]]
        if background:
            args += ["--cancel-file", str(folder / "cancel.request")]
        def acquire(cancel=None):
            return self._acquire(folder, args, metadata, count, sample_rate_hz, mode, timeout_ms, cancel)

        if not background:
            return acquire()
        cancel = threading.Event()
        def worker():
            try:
                acquire(cancel)
            except LogicError:
                pass  # _acquire persisted the terminal result.
            finally:
                with self.jobs_lock:
                    self.jobs.pop(capture_id, None)
                    self.jobs_lock.notify_all()
        with self.jobs_lock:
            self.jobs[capture_id] = cancel
            threading.Thread(target=worker, name=f"capture-{capture_id}", daemon=True).start()
        return {"capture_id": capture_id, "state": "running"}

    def stop_jobs(self):
        with self.jobs_lock:
            for event in self.jobs.values():
                event.set()
            self.jobs_lock.wait_for(lambda: not self.jobs, timeout=5)

    def job_status(self, capture_id: str, cancel: bool = False) -> dict:
        check_id(capture_id)
        folder = self.data_dir / capture_id
        with self.jobs_lock:
            for filename, state in (("meta.json", "complete"), ("failure.json", "failed")):
                if (folder / filename).is_file():
                    if filename == "meta.json":
                        data = self.metadata(capture_id)
                    else:
                        try:
                            data = json.loads((folder / filename).read_text(encoding="utf-8"))
                        except (OSError, ValueError) as exc:
                            raise LogicError("ARTIFACT_INVALID", str(exc)) from exc
                    if data.get("error_code") == "CAPTURE_CANCELLED":
                        state = "cancelled"
                    return {"capture_id": capture_id, "state": state, "result": data}
            event = self.jobs.get(capture_id)
            if event is None:
                raise LogicError("CAPTURE_NOT_FOUND", "Unknown capture or interrupted server")
            if cancel:
                event.set()
            return {"capture_id": capture_id, "state": "cancelling" if event.is_set() else "running"}

    def _acquire(self, folder, args, metadata, count, sample_rate_hz, mode, timeout_ms, cancel):
        capture_id = folder.name
        atk = metadata["backend"] == "atk"
        channels = metadata["channels"]
        raw_path = folder / "samples.raw"
        try:
            result = self.run(args, timeout=timeout_ms / 1000 + 20, cancel=cancel)
            expected = {"sample_rate_hz": sample_rate_hz, "requested_samples": count, "actual_samples": count}
            if not atk:
                expected.update(channel_mode=mode, unitsize=1 if mode <= 8 else 2)
            for key, value in expected.items():
                if type(result.get(key)) is not int or result[key] != value:
                    raise LogicError("CAPTURE_CONTRACT_ERROR", f"Driver returned unexpected {key}")
            if result.get("data_integrity") != "COMPLETE" or result.get("evidence_source") != "HARDWARE_CAPTURE":
                raise LogicError("CAPTURE_INCOMPLETE", "Driver did not confirm a complete hardware capture")
            if metadata["trigger"] != "none" and result.get("triggered") is not True:
                raise LogicError("CAPTURE_INCOMPLETE", "Driver did not confirm the requested trigger")
            if atk and result.get("model") != metadata["model"]:
                raise LogicError("CAPTURE_CONTRACT_ERROR", "ATK model changed after capability probe")
            if not atk:
                if not raw_path.is_file() or raw_path.stat().st_size != count * result["unitsize"]:
                    raise LogicError("CAPTURE_INCOMPLETE", "Raw file length differs from the requested count")
                values = np.memmap(raw_path, mode="r", dtype="u1" if mode <= 8 else "<u2")
                for ch in channels:
                    packed = np.packbits(((values >> ch) & 1).astype(np.uint8), bitorder="little")
                    (folder / f"ch{ch:02d}.bits").write_bytes(packed.tobytes())
                del values
            hashes = {}
            for ch in channels:
                path = folder / f"ch{ch:02d}.bits"
                if not path.is_file() or path.stat().st_size != (count + 7) // 8:
                    raise LogicError("CAPTURE_INCOMPLETE", f"Invalid sample count for CH{ch}")
                hashes[str(ch)] = hashlib.sha256(path.read_bytes()).hexdigest()
            meta = {**metadata, **result, "schema_version": 2, "capture_id": capture_id, "sha256": hashes}
            with self.jobs_lock:
                if cancel is not None and cancel.is_set():
                    raise LogicError("CAPTURE_CANCELLED", "Capture cancelled before completion")
                write_json(folder / "meta.json", meta)
            return {**meta, "capture_path": str(folder)}
        except (LogicError, OSError) as exc:
            failure = exc.payload if isinstance(exc, LogicError) else {
                "success": False, "error_code": "ARTIFACT_ERROR", "message": str(exc)}
            if cancel is not None and cancel.is_set():
                failure = LogicError("CAPTURE_CANCELLED", "Capture cancelled").payload
            # A failed metadata write must never leave an analyzable success record.
            (folder / "meta.json").unlink(missing_ok=True)
            try:
                write_json(folder / "failure.json", failure)
            except OSError:
                pass  # Disk-full errors still return the original failure to the client.
            raise LogicError(failure["error_code"], failure["message"],
                             **{k: v for k, v in failure.items() if k not in ("success", "error_code", "message")},
                             capture_id=capture_id, capture_path=str(folder)) from exc

    def metadata(self, capture_id: str) -> dict:
        check_id(capture_id)
        folder = self.data_dir / capture_id
        try:
            meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                raise ValueError("Invalid metadata object")
            if meta.get("schema_version") not in (1, 2) or meta.get("capture_id") != capture_id:
                raise ValueError("Invalid capture metadata version or ID")
            if meta.get("success") is not True or meta.get("data_integrity") != "COMPLETE":
                raise ValueError("Capture is incomplete")
            brand = meta.get("backend") if meta["schema_version"] == 2 else "slogic"
            if brand not in ("slogic", "atk", "sr"):
                raise ValueError("Unsupported capture backend")
            source, acquisition = {"slogic": ("HARDWARE_CAPTURE", "stream"),
                                   "atk": ("HARDWARE_CAPTURE", "buffer"),
                                   "sr": ("IMPORTED_SR", "replay")}[brand]
            if meta.get("evidence_source") != source or meta.get("mode") != acquisition:
                raise ValueError("Capture provenance or mode is unsupported")
            count = meta.get("actual_samples")
            if type(count) is not int or not 1 <= count <= MAX_SAMPLES or count != meta.get("requested_samples"):
                raise ValueError("Invalid sample count")
            rate = meta.get("sample_rate_hz")
            if type(rate) is not int or not 1 <= rate <= 10_000_000_000:
                raise ValueError("Invalid sample rate")
            mode = validate_channels(meta.get("channels"))
            if brand == "slogic" and (meta.get("channel_mode") != mode or rate not in SAMPLE_RATES):
                raise ValueError("Invalid SLogic channel mode or sample rate")
            if brand == "atk" and rate not in ATK_RATES:
                raise ValueError("Invalid ATK sample rate")
            return meta
        except (OSError, ValueError, TypeError, LogicError) as exc:
            raise LogicError("ARTIFACT_INVALID", str(exc)) from exc

    def load(self, capture_id: str, channel: int) -> tuple[bytes, dict]:
        meta = self.metadata(capture_id)
        validate_channels([channel])
        count = meta["actual_samples"]
        folder = self.data_dir / capture_id
        try:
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
