import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from slogic_mcp import server as api
from slogic_mcp.backend import Backend, LogicError, validate_channels


@pytest.mark.parametrize("channels,mode", [([0], 4), ([0, 3], 4), ([4], 8), ([7, 0], 8), ([15], 16)])
def test_mode_follows_highest_index(channels, mode):
    assert validate_channels(channels) == mode


@pytest.mark.parametrize("channels", [[], [0, 0], [-1], [16], [True], [1.0]])
def test_bad_channels(channels):
    with pytest.raises(LogicError):
        validate_channels(channels)


@pytest.mark.parametrize("kwargs", [
    {"duration_ms": 0}, {"duration_ms": float("nan")}, {"duration_ms": float("inf")},
    {"duration_ms": 20000}, {"sample_rate_hz": 123}, {"threshold_v": -1},
    {"threshold_v": 6.1}, {"threshold_v": float("nan")}, {"threshold_v": 1.65},
    {"trigger": "external"}, {"trigger": "rising", "trigger_channel": 15},
    {"pretrigger_percent": 1}, {"timeout_ms": 5}, {"device": "../../bad"},
])
def test_config_rejected_before_cli(fake_backend, kwargs):
    result = api.logic_capture(**kwargs)
    assert result["success"] is False
    assert result["error_code"] == "INVALID_CONFIG"
    assert not fake_backend.data_dir.exists()


def test_high_channel_rate_guidance(fake_backend):
    result = api.logic_capture(channels=[15], sample_rate_hz=800_000_000, duration_ms=1)
    assert result["error_code"] == "BANDWIDTH_EXCEEDED"
    assert result["channel_mode"] == 16
    assert "CH0..CH3" in result["suggested_action"]
    assert not fake_backend.data_dir.exists()


def test_capture_demux_16_and_nonbyte_length(fake_backend, capture):
    assert capture["actual_samples"] == 5005
    assert capture["channel_mode"] == 16
    raw, meta = fake_backend.load(capture["capture_id"], 15)
    bits = np.unpackbits(np.frombuffer(raw, dtype=np.uint8), bitorder="little")[:5005]
    np.testing.assert_array_equal(bits, np.arange(5005) % 2)
    assert len(raw) == 626
    assert meta["mode"] == "stream"


@pytest.mark.parametrize("channels,mode", [([0, 3], 4), ([0, 7], 8)])
def test_capture_byte_modes(fake_backend, channels, mode):
    result = api.logic_capture(channels=channels, sample_rate_hz=5_000_000, duration_ms=1)
    assert result["success"] and result["channel_mode"] == mode
    assert fake_backend.load(result["capture_id"], channels[-1])[1]["actual_samples"] == 5000


def test_trigger_parameters(fake_backend):
    result = api.logic_capture(channels=[3], sample_rate_hz=5_000_000, duration_ms=1,
                               trigger="falling", trigger_channel=3, pretrigger_percent=20, device="usb/1-2")
    assert result["success"] and result["triggered"]
    assert result["trigger_sample"] == 1000


def test_missing_cli_override_does_not_fall_back(tmp_path):
    backend = Backend(tmp_path, tmp_path / "missing")
    with pytest.raises(LogicError, match="does not exist"):
        backend.status()


def test_lock_contention(fake_backend):
    fake_backend.lock.acquire()
    try:
        with pytest.raises(LogicError) as exc:
            fake_backend.status()
        assert exc.value.payload["error_code"] == "DEVICE_BUSY"
    finally:
        fake_backend.lock.release()


@pytest.mark.parametrize("stdout,rc,code", [
    ("invalid", 0, "CLI_INVALID_OUTPUT"), ("[]", 0, "CLI_INVALID_OUTPUT"),
    ('{"success":"yes"}', 0, "CLI_INVALID_OUTPUT"),
    ('{"success":true}', 2, "CLI_FAILED"),
    ('{"success":false,"error_code":"DEVICE_BUSY"}', 1, "DEVICE_BUSY"),
])
def test_cli_json_contract(fake_backend, monkeypatch, stdout, rc, code):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, rc, stdout, "diagnostic"))
    result = api.logic_status()
    assert result["success"] is False and result["error_code"] == code
    assert not fake_backend.lock.locked()


def test_timeout_releases_lock(fake_backend, monkeypatch):
    def timeout(*a, **k):
        raise subprocess.TimeoutExpired("cli", 1)
    monkeypatch.setattr(subprocess, "run", timeout)
    assert api.logic_status()["error_code"] == "CLI_TIMEOUT"
    assert not fake_backend.lock.locked()


@pytest.mark.parametrize("mutation", ["truncated", "hash", "rate", "incomplete", "provenance", "samples"])
def test_invalid_artifacts_fail_closed(fake_backend, capture, mutation):
    folder = fake_backend.data_dir / capture["capture_id"]
    path = folder / "ch00.bits"
    meta = json.loads((folder / "meta.json").read_text())
    if mutation == "truncated":
        path.write_bytes(path.read_bytes()[:-1])
    elif mutation == "hash":
        path.write_bytes(b"\x00" * path.stat().st_size)
    elif mutation == "rate":
        meta["sample_rate_hz"] = 0
    elif mutation == "incomplete":
        meta["data_integrity"] = "INCOMPLETE"
    elif mutation == "provenance":
        meta["evidence_source"] = "UNKNOWN"
    else:
        meta["actual_samples"] -= 1
    (folder / "meta.json").write_text(json.dumps(meta))
    result = api.logic_assert(capture["capture_id"], freq_min_hz=100)
    assert result["success"] is False
    assert result["error_code"] == "ARTIFACT_INVALID"
    assert result.get("passed") is not True


def test_path_escape_is_rejected(fake_backend):
    assert api.logic_measure_pwm("../../outside")["error_code"] == "INVALID_CONFIG"


def test_incomplete_capture_cannot_be_loaded(fake_backend, monkeypatch):
    run = fake_backend.run
    def bad_capture(args, **k):
        if args == ["status"]:
            return run(args, **k)
        raise LogicError("CAPTURE_TIMEOUT", "No trigger")
    monkeypatch.setattr(fake_backend, "run", bad_capture)
    result = api.logic_capture()
    assert result["success"] is False
    folder = fake_backend.data_dir / result["capture_id"]
    assert (folder / "failure.json").is_file()
    assert not (folder / "meta.json").exists()
    with pytest.raises(LogicError):
        fake_backend.load(result["capture_id"], 0)


@pytest.mark.parametrize("problem", ["rate", "count", "raw_length"])
def test_success_flag_does_not_override_sample_contract(fake_backend, monkeypatch, problem):
    run = fake_backend.run
    def corrupt_result(args, **kwargs):
        result = run(args, **kwargs)
        if args == ["status"]:
            return result
        if problem == "rate":
            result["sample_rate_hz"] //= 2
        elif problem == "count":
            result["actual_samples"] -= 1
        else:
            path = Path(args[args.index("--out") + 1])
            path.write_bytes(path.read_bytes()[:-1])
        return result
    monkeypatch.setattr(fake_backend, "run", corrupt_result)
    result = api.logic_capture()
    assert result["success"] is False
    assert result["error_code"] in ("CAPTURE_CONTRACT_ERROR", "CAPTURE_INCOMPLETE")
    assert not (fake_backend.data_dir / result["capture_id"] / "meta.json").exists()


def test_disk_full_during_artifact_and_error_record(fake_backend, monkeypatch):
    write_bytes = Path.write_bytes
    write_text = Path.write_text
    def full_bits(path, data):
        if path.suffix == ".bits":
            raise OSError("No space left on device")
        return write_bytes(path, data)
    def full_failure(path, data, *args, **kwargs):
        if path.name == "failure.json":
            raise OSError("No space left on device")
        return write_text(path, data, *args, **kwargs)
    monkeypatch.setattr(Path, "write_bytes", full_bits)
    monkeypatch.setattr(Path, "write_text", full_failure)
    result = api.logic_capture()
    assert result["success"] is False and result["error_code"] == "ARTIFACT_ERROR"
    assert not (fake_backend.data_dir / result["capture_id"] / "meta.json").exists()
