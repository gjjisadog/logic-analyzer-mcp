import json
import sys
from pathlib import Path

import numpy as np
import pytest

from slogic_mcp.backend import Backend
from slogic_mcp import server as api


@pytest.fixture
def fake_backend(tmp_path, monkeypatch):
    """An explicitly synthetic external CLI; never evidence of physical hardware validation."""
    cli = tmp_path / "fake-slogic-cli"
    cli.write_text(f"#!{sys.executable}\n" + '''
import json, os, pathlib, sys, time
import numpy as np
dslogic_model = os.getenv("TEST_DSLOGIC_MODEL", "DSLogic U2Pro16")
if sys.argv[1] == "status":
    devices = [{"port": "usb/1-2", "serial": "SI-123"}]
    if os.getenv("TEST_LEGACY_CHANNEL_MODES"):
        devices[0]["channel_modes"] = [{"channels": 4, "max_sample_rate_hz": 8000000, "sample_rates_hz": [5000000, 8000000]},
                                       {"channels": 16, "max_sample_rate_hz": 5000000, "sample_rates_hz": [5000000]}]
    if os.getenv("TEST_ATK"):
        devices.append({"port": "usb/1-3", "serial": "AT-123", "backend": "atk", "model": "ATK-DL16 family"})
    if os.getenv("TEST_DSLOGIC"):
        devices.append({"port": "usb/1-4", "serial": "DS-123", "backend": "dslogic", "model": dslogic_model})
    print(json.dumps({"success": True, "connected": True, "devices": devices}))
    raise SystemExit()
if sys.argv[1] == "atk-info":
    print(json.dumps({"success": True, "model": "ATK-DL16 Plus", "usb_link": "USB3"}))
    raise SystemExit()
args = dict(zip(sys.argv[2::2], sys.argv[3::2]))
if os.getenv("TEST_WAIT") and "--cancel-file" in args:
    marker = pathlib.Path(args["--cancel-file"])
    while not marker.exists():
        time.sleep(0.02)
    raise SystemExit(1)
mode = int(args["--channels"])
rate = int(args["--sample-rate"])
count = int(args["--samples"])
# Complementary 50 kHz, 35/40% duty at 5 MHz; 10-sample minimum deadtime.
t = np.arange(count) % 100
high = ((t >= 10) & (t < 45)).astype(np.uint16)
low = ((t >= 55) & (t < 95)).astype(np.uint16)
values = high | (low << 1) | (high << 3) | ((t % 2) << 15)
if sys.argv[1] in ("atk-capture", "dslogic-capture"):
    folder = pathlib.Path(args["--out"])
    for ch in range(16):
        if mode & (1 << ch):
            (folder / f"ch{ch:02d}.bits").write_bytes(np.packbits((values >> ch) & 1, bitorder="little").tobytes())
    dslogic = sys.argv[1] == "dslogic-capture"
    if dslogic and os.getenv("TEST_DSLOGIC_SHORT"):
        count -= 1
    print(json.dumps({"success": True, "model": dslogic_model if dslogic else "ATK-DL16 Plus", "sample_rate_hz": rate,
        "actual_samples": count, "requested_samples": count, "data_integrity": "COMPLETE",
        "triggered": args["--trigger"] != "none", "trigger_sample": count * int(args["--pretrigger-percent"]) // 100,
        "evidence_source": "HARDWARE_CAPTURE"}))
    raise SystemExit()
pathlib.Path(args["--out"]).write_bytes(values.astype("u1" if mode <= 8 else "<u2").tobytes())
print(json.dumps({"success": True, "sample_rate_hz": rate, "channel_mode": mode,
    "unitsize": 1 if mode <= 8 else 2, "requested_samples": count, "actual_samples": count,
    "triggered": args["--trigger"] != "none", "trigger_sample": count * int(args["--pretrigger-percent"]) // 100,
    "data_integrity": "COMPLETE", "evidence_source": "HARDWARE_CAPTURE"}))
''', encoding="utf-8")
    cli.chmod(0o700)
    backend = Backend(tmp_path / "captures", cli)
    monkeypatch.setattr(api, "backend", backend)
    return backend


@pytest.fixture
def capture(fake_backend):
    result = api.logic_capture(channels=[0, 1, 3, 15], sample_rate_hz=5_000_000, duration_ms=1.001)
    assert result["success"], result
    return result
