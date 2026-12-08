import json
import time
from pathlib import Path
from zipfile import ZipFile

import pytest

from slogic_mcp import server as api
from slogic_mcp.devices import DRIVERS, Model


def wait_for_terminal(capture_id):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        status = api.logic_capture_status(capture_id)
        if status["state"] in ("cancelled", "complete", "failed"):
            return status
        time.sleep(.025)
    pytest.fail("Background capture never reached a terminal state")


def test_three_brands_same_measurement_and_roundtrip(fake_backend, monkeypatch):
    monkeypatch.setenv("TEST_ATK", "1")
    monkeypatch.setenv("TEST_DSLOGIC", "1")
    devices = api.logic_status()["devices"]
    assert len(devices) == 3 and len({d["device_id"] for d in devices}) == 3
    assert api.logic_capture()["error_code"] == "AMBIGUOUS_DEVICE"
    assert api.logic_capabilities("AT-123")["channel_modes"][0]["max_sample_rate_hz"] == 1_000_000_000
    assert api.logic_capabilities("ATK-DL16 Plus")["device_id"] == devices[1]["device_id"]
    assert api.logic_capture(device="AT-123", channels=list(range(9)), sample_rate_hz=1_000_000_000,
                             duration_ms=.1)["error_code"] == "BANDWIDTH_EXCEEDED"
    assert api.logic_capabilities("DSLogic U2Pro16")["device_id"] == devices[2]["device_id"]
    for channels, success in (([0, 7], True), ([0, 8], False)):
        capture = api.logic_capture(device="DS-123", channels=channels, sample_rate_hz=1_000_000_000, duration_ms=.001)
        assert capture["success"] is success
        if not success:
            assert capture["error_code"] == "BANDWIDTH_EXCEEDED"

    def analyze(cid):
        refs = [api.logic_measure_pwm(cid)["measurement"], api.logic_measure_pair(cid)["measurement"],
                api.logic_measure_three_phase(cid, 0, 1, 3)["measurement"],
                api.logic_inspect(cid, 15)["edges"]]
        for protocol in ("uart", "i2c", "spi"):
            refs.append(api.logic_decode(cid, protocol=protocol)["packets"])
        assert api.logic_assert(cid, no_overlap_with_channel=1, min_deadtime_ns=1900)["passed"]
        assert not api.logic_assert(cid, no_overlap_with_channel=3)["passed"]
        return refs

    results = []
    for device in devices:
        cap = api.logic_capture(device=device["device_id"], channels=[0, 1, 3, 15],
                                trigger="rising", pretrigger_percent=20,
                                sample_rate_hz=5_000_000, duration_ms=1.001)
        assert cap["success"], cap
        assert cap["trigger_sample"] == 1001 and cap["actual_samples"] == 5005
        assert cap["trigger_implementation"] == device["trigger_implementation"]
        results.append(analyze(cap["capture_id"]))
    assert results[0] == results[1] == results[2]

    # Replay and export must not query the hardware, even in a new server instance.
    monkeypatch.setenv("SLOGIC_CLI", "/unavailable/cli")
    monkeypatch.setattr(api, "backend", type(fake_backend)(fake_backend.data_dir))
    sr = api.logic_export_sr(cap["capture_id"])
    assert sr["success"], sr
    loaded = api.logic_import_sr(sr["path"])
    assert loaded["evidence_source"] == "IMPORTED_SR"
    assert loaded["capture_id"] != cap["capture_id"] and loaded["channels"] == [0, 1, 3, 15]
    assert loaded["sha256"] == cap["sha256"]
    assert analyze(loaded["capture_id"]) == results[2]


def test_dslogic_short_capture_is_not_analyzable(fake_backend, monkeypatch):
    monkeypatch.setenv("TEST_DSLOGIC", "1")
    monkeypatch.setenv("TEST_DSLOGIC_SHORT", "1")
    result = api.logic_capture(device="DS-123", sample_rate_hz=125_000_000, duration_ms=.01)
    assert result["error_code"] == "CAPTURE_CONTRACT_ERROR"
    assert api.logic_measure_pwm(result["capture_id"])["error_code"] == "ARTIFACT_INVALID"


def test_add_model_by_registering_capabilities(fake_backend, monkeypatch):
    name = "Synthetic 4-channel model"
    monkeypatch.setenv("TEST_DSLOGIC", "1")
    monkeypatch.setenv("TEST_DSLOGIC_MODEL", name)
    monkeypatch.setitem(DRIVERS["dslogic"].models, name, Model(
        (25, 75), ((4, 75),), (0.4, 2.0), threshold_step_v=0.2, trigger_types=("none",)))
    args = {"device": name, "sample_rate_hz": 75_000_000, "duration_ms": 0.002}

    assert name in {profile["model"] for profile in api.logic_capabilities()["profiles"]}
    assert api.logic_capabilities(name)["channels"] == 4
    assert api.logic_capture(**args, channels=[4])["error_code"] == "INVALID_CONFIG"
    assert api.logic_capture(**args, threshold_v=2.1)["error_code"] == "INVALID_CONFIG"
    assert api.logic_capture(**args, threshold_v=1.5)["error_code"] == "INVALID_CONFIG"
    assert api.logic_capture(**args, trigger="rising")["error_code"] == "INVALID_CONFIG"
    capture = api.logic_capture(**args, channels=[0, 3])
    assert capture["success"] and capture["model"] == name
    assert api.logic_inspect(capture["capture_id"], 3)["success"]
    assert api.logic_export_sr(capture["capture_id"])["success"]


def test_legacy_native_status_channel_limits(fake_backend, monkeypatch):
    monkeypatch.setenv("TEST_LEGACY_CHANNEL_MODES", "1")
    bad = api.logic_capture(channels=[8], sample_rate_hz=8_000_000)
    assert bad["error_code"] == "BANDWIDTH_EXCEEDED" and "CH0..CH3" in bad["suggested_action"]
    assert api.logic_capture(channels=[0], sample_rate_hz=8_000_000)["success"]


def test_async_cancel_complete_and_retry(fake_backend, monkeypatch):
    monkeypatch.setenv("TEST_WAIT", "1")
    cap = api.logic_capture(background=True, sample_rate_hz=5_000_000, duration_ms=1)
    cid = cap["capture_id"]
    assert api.logic_capture_status(cid)["state"] == "running"
    assert api.logic_capture_cancel(cid)["state"] == "cancelling"
    assert wait_for_terminal(cid)["result"]["error_code"] == "CAPTURE_CANCELLED"
    assert api.logic_capture_cancel(cid)["state"] == "cancelled"
    assert api.logic_measure_pwm(cid)["error_code"] == "ARTIFACT_INVALID"
    monkeypatch.delenv("TEST_WAIT")
    cap = api.logic_capture(background=True, sample_rate_hz=5_000_000, duration_ms=1)
    assert wait_for_terminal(cap["capture_id"])["state"] == "complete"
    assert api.logic_capture_cancel(cap["capture_id"])["state"] == "complete"


def test_legacy_capture(fake_backend, capture):
    cid = capture["capture_id"]
    p = fake_backend.data_dir / cid / "meta.json"
    meta = json.loads(p.read_text())
    meta["schema_version"] = 1
    for k in ("backend", "model", "device_id", "trigger_implementation"):
        meta.pop(k)
    p.write_text(json.dumps(meta))
    assert api.logic_assert(cid, freq_min_hz=49000)["passed"]
    assert api.logic_export_sr(cid)["success"]


def write_session(path, chunks, rate="2.5 MHz"):
    with ZipFile(path, "w") as f:
        f.writestr("version", "2")
        f.writestr("metadata", "[global]\nsigrok version=0.5.2\n[device 1]\ncapturefile=logic-1\n"
                   f"unitsize=2\ntotal probes=16\nsamplerate={rate}\nprobe16=PWM high\n")
        for name, data in chunks:
            f.writestr(name, data)


def test_external_numbered_chunks_and_labels(fake_backend, tmp_path):
    sr = tmp_path / "external.sr"
    write_session(sr, [("logic-1-2", b"\x00\x80"), ("logic-1-1", b"\x00\x00" * 8)])
    cap = api.logic_import_sr(str(sr))
    assert cap["actual_samples"] == 9 and cap["sample_rate_hz"] == 2_500_000
    assert cap["channel_names"] == {"15": "PWM high"}
    assert api.logic_inspect(cap["capture_id"], 15)["edges"][0]["sample_index"] == 8
    assert api.logic_inspect(cap["capture_id"], 0)["error_code"] == "ARTIFACT_INVALID"
    with ZipFile(api.logic_export_sr(cap["capture_id"])["path"]) as f:
        assert b"probe16=PWM high" in f.read("metadata")


@pytest.mark.parametrize("chunks", [[("logic-1-2", b"\x00\x00")], [("logic-1-1", b"\x00")],
                                    [("logic-1-1", b"")], [("logic-1-1", b""), ("logic-1", b"\x00\x00")]])
def test_bad_sr_never_publishes_record(fake_backend, tmp_path, chunks):
    sr = tmp_path / "bad.sr"
    write_session(sr, chunks)
    assert api.logic_import_sr(str(sr))["error_code"] == "ARTIFACT_INVALID"
    assert not fake_backend.data_dir.exists()
