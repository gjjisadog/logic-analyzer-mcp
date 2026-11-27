import json

import pytest

from slogic_mcp import server as api


def test_pwm_and_exact_analysis_window(capture):
    result = api.logic_measure_pwm(capture["capture_id"], max_samples=None)
    assert result["success"] and result["measurement"]["valid"]
    assert result["analysis_samples"] == 5005
    assert not result["analysis_truncated"]
    assert result["measurement"]["frequency_mean_hz"] == pytest.approx(50_000)
    assert result["measurement"]["duty_cycle_mean"] == pytest.approx(0.35)
    short = api.logic_measure_pwm(capture["capture_id"], max_samples=2000)
    assert short["analysis_samples"] == 2000 and short["analysis_truncated"]
    json.dumps(result, allow_nan=False)


def test_padding_is_not_an_edge(capture):
    result = api.logic_inspect(capture["capture_id"], channel=15, max_samples=None)
    assert result["success"]
    assert result["total_edges"] == capture["actual_samples"] - 1
    assert len(result["edges"]) == 50


def test_pair_and_three_phase(fake_backend, capture):
    result = api.logic_measure_pair(capture["capture_id"])
    assert result["measurement"]["valid"]
    assert not result["measurement"]["has_overlap"]
    assert result["measurement"]["deadtime_min_ns"] == pytest.approx(2000)
    # A third recorded copy of the high-side PWM is enough to exercise integration.
    result = api.logic_measure_three_phase(capture["capture_id"], 0, 1, 3)
    assert result["success"]
    assert result["measurement"]["carrier"]["carrier_phase_status"] == "NOT_MEASURED"


def test_assert_pass_and_fail(capture):
    result = api.logic_assert(capture["capture_id"], freq_min_hz=49_000, freq_max_hz=51_000,
                              duty_min=0.3, duty_max=0.4, no_overlap_with_channel=1, min_deadtime_ns=1900)
    assert result["success"] and result["passed"]
    assert result["analysis_samples"] == 5005
    result = api.logic_assert(capture["capture_id"], freq_min_hz=60_000)
    assert result["success"] and not result["passed"]
    assert result["failures"]


@pytest.mark.parametrize("kwargs", [
    {}, {"duty_min": 2}, {"freq_min_hz": 100, "freq_max_hz": 10},
    {"min_deadtime_ns": 10}, {"max_jitter_ns": float("nan")},
    {"max_jitter_ns": -1}, {"no_overlap_with_channel": 0},
])
def test_invalid_assertions(capture, kwargs):
    assert api.logic_assert(capture["capture_id"], **kwargs)["error_code"] == "INVALID_CONFIG"


def test_static_signal_cannot_pass(fake_backend):
    cap = api.logic_capture(channels=[7], sample_rate_hz=5_000_000, duration_ms=1)
    result = api.logic_assert(cap["capture_id"], channel=7, freq_min_hz=0)
    assert result["success"] and not result["passed"]
    assert "Invalid PWM" in result["failures"][0]


def test_overlap_cannot_pass(capture):
    result = api.logic_assert(capture["capture_id"], no_overlap_with_channel=3)
    assert result["success"] and not result["passed"]
    assert any("overlap" in item for item in result["failures"])


def test_decode_tools(capture):
    for protocol in ("uart", "i2c", "spi"):
        result = api.logic_decode(capture["capture_id"], protocol=protocol)
        assert result["success"]
        assert result["protocol"] == protocol
        json.dumps(result, allow_nan=False)
    assert api.logic_decode(capture["capture_id"], protocol="can")["error_code"] == "INVALID_CONFIG"
    assert api.logic_decode(capture["capture_id"], baud_rate=0)["error_code"] == "INVALID_CONFIG"
    assert api.logic_decode(capture["capture_id"], baud_rate=10_000_000)["error_code"] == "INVALID_CONFIG"
    assert api.logic_decode(capture["capture_id"], protocol="spi", cpol=2)["error_code"] == "INVALID_CONFIG"
    assert api.logic_measure_pwm(capture["capture_id"], channel=2)["error_code"] == "ARTIFACT_INVALID"
