"""MCP tools with explicit capture provenance and fail-closed assertions."""
from __future__ import annotations

import functools
import math

import numpy as np
from mcp.server.mcpserver import MCPServer

from .analysis.complementary import analyze_complementary_pair
from .analysis.decoders import decode_i2c, decode_spi, decode_uart
from .analysis.edge import extract_edges
from .analysis.pwm import analyze_pwm
from .analysis.three_phase import analyze_three_phase
from .backend import MAX_SAMPLES, Backend, LogicError, capabilities, require

server = MCPServer("slogic16u3")
backend = Backend()


def _plain(value):
    if isinstance(value, np.generic):
        return _plain(value.item())
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def result_errors(fn):
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return _plain({"success": True, **fn(*args, **kwargs)})
        except LogicError as exc:
            return exc.payload
    return wrapped


def _load(capture_id: str, channels: list[int], max_samples: int | None):
    require(max_samples is None or (type(max_samples) is int and 1 <= max_samples <= MAX_SAMPLES),
            f"max_samples must be null or an integer from 1 to {MAX_SAMPLES}")
    require(len(set(channels)) == len(channels), "Analysis channels must be distinct")
    loaded = [backend.load(capture_id, ch) for ch in channels]
    meta = loaded[0][1]
    count = min(meta["actual_samples"], max_samples or meta["actual_samples"])
    context = {k: meta[k] for k in ("capture_id", "evidence_source", "data_integrity", "mode", "sample_rate_hz")}
    context.update(analysis_samples=count, analysis_truncated=count < meta["actual_samples"])
    return [item[0] for item in loaded], meta["sample_rate_hz"], count, context


@server.tool()
@result_errors
def logic_capabilities() -> dict:
    """Return offline SLogic16U3 rate/channel limits, software triggers and storage limits.
    Highest channel index determines 4/8/16-channel mode; USB2 further limits rates.
    """
    return capabilities()


@server.tool()
@result_errors
def logic_status() -> dict:
    """Enumerate only SLogic16U3 devices and their USB port, serial and link-specific rates.
    Does not start capture. USB accessibility does not establish exclusive readiness.
    """
    return backend.status()


@server.tool()
@result_errors
def logic_capture(channels: list[int] | None = None, sample_rate_hz: int = 20_000_000,
                  duration_ms: float = 10.0, threshold_v: float = 1.6,
                  trigger: str = "none", trigger_channel: int = 0,
                  pretrigger_percent: int = 0, timeout_ms: int = 10_000,
                  device: str | None = None) -> dict:
    """Capture SLogic16U3 input signals using the official USB engine; defaults to CH0/CH1.
    Select physical channel numbers 0..15. 800 MHz requires ONLY CH0..CH3;
    400 MHz requires ONLY CH0..CH7; CH8..CH15 require <=200 MHz on USB3.
    Windows conservative caps are 400/200/100 MHz. USB2 has further restrictions.
    At high rates suggest lower-numbered channels, retaining required signal/trigger
    channels. Never silently drop channels, remap probes, or reduce the requested rate.
    trigger: none/rising/falling/high/low/edge (software based, not hardware trigger).
    Trigger channel must be selected. pretrigger_percent is 0..90, threshold 0..6 V
    in 0.1 V steps. Maximum 32M samples. timeout_ms includes trigger wait and must
    exceed capture duration. If multiple devices exist, select a port from logic_status.
    Returns an ID for analysis, exact sample count and data integrity; failures are explicit.
    """
    return backend.capture([0, 1] if channels is None else channels, sample_rate_hz,
                           duration_ms, threshold_v, trigger, trigger_channel,
                           pretrigger_percent, timeout_ms, device)


@server.tool()
@result_errors
def logic_inspect(capture_id: str, channel: int = 0, start_sample: int = 0,
                  max_edges: int = 50, max_samples: int | None = 1_000_000) -> dict:
    """Inspect exact digital transitions. max_samples limits the analysis window from sample 0;
    null analyzes the full capture. Last-byte padding is always excluded.
    """
    require(type(start_sample) is int and start_sample >= 0, "start_sample must be nonnegative")
    require(type(max_edges) is int and 1 <= max_edges <= 1000, "max_edges must be 1..1000")
    raw, rate, count, context = _load(capture_id, [channel], max_samples)
    require(start_sample < count, "start_sample is outside the analysis window")
    initial, edges, levels = extract_edges(raw[0], rate, count)
    selected = np.flatnonzero(edges >= start_sample)[:max_edges]
    return {**context, "channel": channel, "initial_level": initial, "total_edges": len(edges),
            "edges": [{"sample_index": int(edges[i]), "timestamp_s": float(edges[i] / rate),
                       "level": int(levels[i])} for i in selected]}


@server.tool()
@result_errors
def logic_measure_pwm(capture_id: str, channel: int = 0,
                      max_samples: int | None = 1_000_000) -> dict:
    """Measure PWM frequency, duty, jitter and anomalies using ATK's analysis engine.
    max_samples defaults to the first 1M samples; null analyzes all. Duty is a 0..1 fraction.
    Static/insufficient signals return valid=false. Sampling resolution is reported in ns.
    """
    raw, rate, count, context = _load(capture_id, [channel], max_samples)
    return {**context, "measurement": analyze_pwm(raw[0], rate, channel, count).to_dict()}


@server.tool()
@result_errors
def logic_measure_pair(capture_id: str, high_channel: int = 0, low_channel: int = 1,
                       max_samples: int | None = 1_000_000) -> dict:
    """Measure active-HIGH complementary PWM deadtime and simultaneous-HIGH overlap.
    Does not invert active-LOW gate signals. Check measurement.valid and sampling resolution.
    max_samples=null analyzes the entire capture.
    """
    raw, rate, count, context = _load(capture_id, [high_channel, low_channel], max_samples)
    return {**context, "measurement": analyze_complementary_pair(
        raw[0], raw[1], rate, high_channel, low_channel, count).to_dict()}


@server.tool()
@result_errors
def logic_measure_three_phase(capture_id: str, u_channel: int = 0, v_channel: int = 1,
                              w_channel: int = 2, max_samples: int | None = 1_000_000) -> dict:
    """Analyze three-phase PWM frequency and duty symmetry with ATK's analysis engine.
    Does not infer carrier synchronization without a reference signal.
    """
    raw, rate, count, context = _load(capture_id, [u_channel, v_channel, w_channel], max_samples)
    return {**context, "measurement": analyze_three_phase(
        raw[0], raw[1], raw[2], rate, u_channel, v_channel, w_channel, count).to_dict()}


@server.tool()
@result_errors
def logic_decode(capture_id: str, protocol: str = "uart", rx_channel: int = 0,
                 scl_channel: int = 0, sda_channel: int = 1,
                 clk_channel: int = 0, mosi_channel: int = 1,
                 miso_channel: int | None = None, cs_channel: int | None = None,
                 baud_rate: int = 115200, cpol: int = 0, cpha: int = 0,
                 max_samples: int | None = 1_000_000, max_packets: int = 100) -> dict:
    """Decode UART (8N1), I2C or SPI (8-bit, MSB-first, active-LOW CS) from verified captures.
    Select physical channels; SPI supports CPOL/CPHA 0 or 1. UART requires >=4 samples/bit.
    max_samples=null analyzes all; returned packets are bounded by max_packets (1..1000).
    """
    require(protocol in ("uart", "i2c", "spi"), "protocol must be uart, i2c or spi")
    require(type(max_packets) is int and 1 <= max_packets <= 1000, "max_packets must be 1..1000")
    if protocol == "uart":
        require(type(baud_rate) is int and baud_rate > 0, "baud_rate must be positive")
        raw, rate, count, context = _load(capture_id, [rx_channel], max_samples)
        require(rate >= 4 * baud_rate, "UART requires a sample rate >=4 times baud_rate")
        packets = decode_uart(raw[0], rate, baud_rate=baud_rate, max_samples=count)
    elif protocol == "i2c":
        raw, rate, count, context = _load(capture_id, [scl_channel, sda_channel], max_samples)
        packets = decode_i2c(raw[0], raw[1], rate, count)
    else:
        require(type(cpol) is int and type(cpha) is int and cpol in (0, 1) and cpha in (0, 1),
                "cpol and cpha must be 0 or 1")
        channels = [clk_channel, mosi_channel]
        channels += [ch for ch in (miso_channel, cs_channel) if ch is not None]
        raw, rate, count, context = _load(capture_id, channels, max_samples)
        by_channel = dict(zip(channels, raw))
        packets = decode_spi(raw[0], raw[1], by_channel.get(miso_channel),
                             by_channel.get(cs_channel), rate, cpol, cpha, max_samples=count)
    return {**context, "protocol": protocol, "packet_count": len(packets),
            "packets_truncated": len(packets) > max_packets, "packets": packets[:max_packets]}


@server.tool()
@result_errors
def logic_assert(capture_id: str, channel: int = 0, freq_min_hz: float | None = None,
                 freq_max_hz: float | None = None, duty_min: float | None = None,
                 duty_max: float | None = None, max_jitter_ns: float | None = None,
                 no_overlap_with_channel: int | None = None,
                 min_deadtime_ns: float | None = None) -> dict:
    """Evaluate PWM tolerances over the ENTIRE complete capture; fail closed on invalid evidence.
    Duty is 0..1. Deadtime requires no_overlap_with_channel to identify the other active-HIGH gate.
    Rejects static/insufficient PWM, incomplete/corrupt artifacts and invalid complementary pairing.
    A pass applies to the recorded interval at the recorded sample resolution.
    """
    criteria = (freq_min_hz, freq_max_hz, duty_min, duty_max, max_jitter_ns, min_deadtime_ns)
    require(any(x is not None for x in criteria) or no_overlap_with_channel is not None,
            "Provide at least one assertion tolerance")
    require(all(x is None or (isinstance(x, (int, float)) and not isinstance(x, bool)
                             and math.isfinite(x) and x >= 0) for x in criteria),
            "Tolerances must be finite nonnegative numbers")
    for low, high in ((freq_min_hz, freq_max_hz), (duty_min, duty_max)):
        require(low is None or high is None or low <= high, "Minimum must not exceed maximum")
    require(all(x is None or x <= 1 for x in (duty_min, duty_max)), "Duty tolerances must be 0..1")
    require(min_deadtime_ns is None or no_overlap_with_channel is not None,
            "min_deadtime_ns requires no_overlap_with_channel")
    channels = [channel] + ([] if no_overlap_with_channel is None else [no_overlap_with_channel])
    raw, rate, count, context = _load(capture_id, channels, None)
    pwm = analyze_pwm(raw[0], rate, channel, count)
    failures = [] if pwm.valid else [f"Invalid PWM: {pwm.message}"]
    for actual, low, high, label in (
        (pwm.frequency_mean_hz, freq_min_hz, freq_max_hz, "frequency_hz"),
        (pwm.duty_cycle_mean, duty_min, duty_max, "duty"),
        (pwm.jitter_rms_ns, None, max_jitter_ns, "jitter_rms_ns")):
        if (low is not None and actual < low) or (high is not None and actual > high):
            failures.append(f"{label}={actual} outside [{low}, {high}]")
    pair = None
    if no_overlap_with_channel is not None:
        pair = analyze_complementary_pair(raw[0], raw[1], rate, channel, no_overlap_with_channel, count)
        if not pair.valid:
            failures.append(f"Invalid complementary pair: {pair.message}")
        if pair.has_overlap:
            failures.append(f"Simultaneous-HIGH overlap: {pair.overlap_count} intervals")
        if min_deadtime_ns is not None and pair.deadtime_min_ns < min_deadtime_ns:
            failures.append(f"deadtime_ns={pair.deadtime_min_ns} below {min_deadtime_ns}")
    return {**context, "passed": not failures, "failures": failures,
            "measurement_resolution_ns": 1e9 / rate, "pwm_summary": pwm.to_dict(),
            "pair_summary": pair.to_dict() if pair else None}
