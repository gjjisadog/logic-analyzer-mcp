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
import json, pathlib, sys
import numpy as np
if sys.argv[1] == "status":
    print(json.dumps({"success": True, "connected": True, "devices": [{"port": "usb/1-2"}]}))
    raise SystemExit()
args = dict(zip(sys.argv[2::2], sys.argv[3::2]))
mode = int(args["--channels"])
rate = int(args["--sample-rate"])
count = int(args["--samples"])
# Complementary 50 kHz, 35/40% duty at 5 MHz; 10-sample minimum deadtime.
t = np.arange(count) % 100
high = ((t >= 10) & (t < 45)).astype(np.uint16)
low = ((t >= 55) & (t < 95)).astype(np.uint16)
values = high | (low << 1) | (high << 3) | ((t % 2) << 15)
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
