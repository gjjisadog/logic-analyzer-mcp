"""MCP tools with explicit capture provenance and fail-closed assertions."""
from __future__ import annotations

import functools
import math

import numpy as np
from mcp.server.mcpserver import MCPServer

from .analysis.complementary import analyze_complementary_pair
from .analysis import protocol as events
from .analysis.diagnostics import activity, estimate_baud
from . import sigrok
from .analysis.edge import bit_to_samples
from .analysis.link import CHECKSUMS, decode_link
from .analysis.pwm import analyze_pwm
from .analysis.three_phase import analyze_three_phase
from .backend import MAX_SAMPLES, Backend, LogicError, atk_capabilities, capabilities, require
from .srzip import export_sr, import_sr
from .viewer import Marker, export_view, viewer_action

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
        except OSError as exc:
            return LogicError("ARTIFACT_ERROR", str(exc)).payload
    return wrapped


def _load(capture_id: str, channels: list[int], max_samples: int | None):
    require(max_samples is None or (type(max_samples) is int and 1 <= max_samples <= MAX_SAMPLES),
            f"max_samples must be null or an integer from 1 to {MAX_SAMPLES}")
    require(len(set(channels)) == len(channels), "Analysis channels must be distinct")
    loaded = [backend.load(capture_id, ch) for ch in channels]
    meta = loaded[0][1]
    count = min(meta["actual_samples"], max_samples or meta["actual_samples"])
    context = {k: meta[k] for k in ("capture_id", "evidence_source", "data_integrity", "mode", "sample_rate_hz")}
    context["backend"] = meta.get("backend", "slogic")
    context.update(analysis_samples=count, analysis_truncated=count < meta["actual_samples"])
    return [item[0] for item in loaded], meta["sample_rate_hz"], count, context


@server.tool()
@result_errors
def logic_capabilities(device: str | None = None) -> dict:
    """Without a selector, list offline model profiles (legacy top-level SLogic limits).
    For a live USB port, device_id, serial or model, query its current rate/channel limits,
    voltage range and trigger implementation. ATK model identification opens the device.
    """
    if device is None:
        return {**capabilities(), "profiles": [capabilities(), atk_capabilities("ATK-DL16"),
                                               atk_capabilities("ATK-DL16 Plus")]}
    return backend.device_caps(backend.select(device, backend.status()["devices"]))


@server.tool()
@result_errors
def logic_status() -> dict:
    """Discover Sipeed and ALIENTEK analyzers with backend, USB port, serial (when available)
    and device_id. Query logic_capabilities(device_id) for hardware-specific limits.
    """
    return backend.status()


@server.tool()
@result_errors
def logic_capture(channels: list[int] | None = None, sample_rate_hz: int = 20_000_000,
                  duration_ms: float = 10.0, threshold_v: float = 1.6,
                  trigger: str = "none", trigger_channel: int = 0,
                  pretrigger_percent: int = 0, timeout_ms: int = 10_000,
                  device: str | None = None, background: bool = False) -> dict:
    """Capture physical digital channels on a SLogic16U3 or ATK-DL16/Plus. Select by
    device_id, serial, USB port or model. Multiple matches require an explicit device_id.
    SLogic uses streaming and software triggers (800 MHz requires CH0..CH3 on USB3).
    ATK uses onboard buffer and hardware triggers. Query logic_capabilities for exact limits.
    Trigger none/rising/falling/high/low/edge; pretrigger 0..90 percent. No implicit rate
    or channel changes. background=true returns a capture_id for status and cancellation.
    """
    return backend.capture([0, 1] if channels is None else channels, sample_rate_hz,
                           duration_ms, threshold_v, trigger, trigger_channel,
                           pretrigger_percent, timeout_ms, device, background)


@server.tool()
@result_errors
def logic_capture_status(capture_id: str) -> dict:
    """Read a background job's state or an archived capture's metadata without USB access."""
    return backend.job_status(capture_id)


@server.tool()
@result_errors
def logic_capture_cancel(capture_id: str) -> dict:
    """Cancel a running background capture. Poll status until cancelled or complete."""
    return backend.job_status(capture_id, cancel=True)


@server.tool()
@result_errors
def logic_export_sr(capture_id: str) -> dict:
    """Export recorded digital probes to a sigrok/PulseView .sr file in the capture directory."""
    return export_sr(backend, capture_id)


@server.tool()
@result_errors
def logic_view_waveform(capture_id: str, markers: list[Marker] | None = None, launch: bool = False) -> dict:
    """Create an annotated PulseView session for a verified capture. Open waveform_path in
    PulseView with the adjacent .pvs file. Each marker has a label, zero-based start_sample
    and optional inclusive end_sample. The first marker sets the initial zoom, and a first
    range also sets the cursors. With launch=true, start PulseView on the server desktop.
    Without a viewer, the files are available for copying to a workstation.
    """
    return export_view(backend, capture_id, markers or [], launch)


@server.tool()
@result_errors
def logic_import_sr(path: str) -> dict:
    """Import a local single-device digital .sr file (1..16 probes) for offline analysis.
    Returns a new capture_id with IMPORTED_SR provenance. No USB access required.
    """
    return import_sr(backend, path)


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
    samples = bit_to_samples(raw[0], count)
    edges = []
    for offset in range(max(0, start_sample - 1), count - 1, 65536):
        chunk = samples[offset:offset + 65537]
        positions = np.flatnonzero(chunk[1:] != chunk[:-1])[:max_edges - len(edges)] + offset + 1
        edges.extend({"sample_index": int(i), "timestamp_s": i / rate, "level": int(samples[i])}
                     for i in positions)
        if len(edges) == max_edges:
            break
    return {**context, "channel": channel, "start_sample": start_sample, "initial_level": int(samples[0]),
            "level_at_start": int(samples[start_sample]), "total_edges": np.count_nonzero(samples[1:] != samples[:-1]),
            "edges": edges}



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


def _overlap_view(capture_id, pair):
    if pair and pair.first_overlap_samples:
        label = f"CH{pair.high_channel} and CH{pair.low_channel} simultaneously HIGH"
        return {"viewer": viewer_action(capture_id, label, *pair.first_overlap_samples)}
    return {}


@server.tool()
@result_errors
def logic_measure_pair(capture_id: str, high_channel: int = 0, low_channel: int = 1,
                       max_samples: int | None = 1_000_000) -> dict:
    """Measure active-HIGH complementary PWM deadtime and simultaneous-HIGH overlap.
    Does not invert active-LOW gate signals. Check measurement.valid and sampling resolution.
    max_samples=null analyzes the entire capture.
    """
    raw, rate, count, context = _load(capture_id, [high_channel, low_channel], max_samples)
    measurement = analyze_complementary_pair(raw[0], raw[1], rate, high_channel, low_channel, count)
    return {**context, "measurement": measurement.to_dict(), **_overlap_view(capture_id, measurement)}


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
    params = locals()
    options = {k: params[k] for k in events.DEFAULTS[protocol] if params[k] is not None}
    trace = events.open_trace(_load, capture_id, protocol, options, max_samples)
    packets = []
    count = 0
    for count, packet in enumerate(trace.events, 1):
        if count <= max_packets:
            packets.append(packet)
    return {**trace.context, "protocol": protocol, "packet_count": count,
            "packets_truncated": count > max_packets, "packets": packets}


@server.tool()
@result_errors
def logic_decode_link(capture_id: str, rx_channel: int, baud_rate: int, frame_bytes: int,
                      min_idle_bits: int, crc: str, crc_byte_order: str,
                      max_samples: int | None = None, max_frames: int = 50) -> dict:
    """Check a fixed-length UART 8N1 frame format. frame_bytes includes the trailing CRC.
    The CRC covers the preceding bytes. Choose crc16-ccitt-false, crc16-modbus, crc32-ieee,
    or crc32-cbb and specify the on-wire crc_byte_order (little or big). Separate frames
    by min_idle_bits of idle between characters. Short bursts may cross capture boundaries.
    Returns counts, the first bad burst and up to max_frames rows with waveform coordinates.
    """
    require(isinstance(crc, str) and crc in CHECKSUMS, f"crc must be one of: {', '.join(CHECKSUMS)}")
    crc_size, _ = CHECKSUMS[crc]
    require(type(frame_bytes) is int and crc_size < frame_bytes <= 4096,
            f"frame_bytes must be {crc_size + 1}..4096 including the CRC")
    require(crc != "crc32-cbb" or frame_bytes % 4 == 0, "CBB CRC32 requires complete 32-bit words")
    require(crc_byte_order in ("little", "big"), "crc_byte_order must be little or big")
    require(type(min_idle_bits) is int and 1 <= min_idle_bits <= 1000, "min_idle_bits must be 1..1000")
    require(type(max_frames) is int and 1 <= max_frames <= 1000, "max_frames must be 1..1000")
    trace = events.open_trace(_load, capture_id, "uart", {"rx_channel": rx_channel, "baud_rate": baud_rate},
                              max_samples)
    return {**trace.context, "rx_channel": rx_channel, "baud_rate": baud_rate, "min_idle_bits": min_idle_bits,
            "frame_bytes": frame_bytes, "crc": crc, "crc_byte_order": crc_byte_order,
            **decode_link(trace, baud_rate, frame_bytes, min_idle_bits, crc, crc_byte_order, max_frames)}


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
            "pair_summary": pair.to_dict() if pair else None, **_overlap_view(capture_id, pair)}


@server.tool()
@result_errors
def logic_search_events(capture_id: str, protocol: str, fields: dict[str, bool | int | str] | None = None,
                        options: dict[str, int] | None = None, start_sample: int = 0,
                        max_hits: int = 10, following: int = 0) -> dict:
    """Find UART, I2C or SPI events by exact field values (all fields ANDed).
    E.g. i2c {ack:false}, spi {mosi:"0x9F"}, uart {data:65}. Options use logic_decode pin,
    baud_rate and mode names. Each hit includes a callable waveform location. following (0..32)
    includes the next bus events in chronological order. Counts cover the whole capture from start_sample.
    """
    trace = events.open_trace(_load, capture_id, protocol, options, None)
    return events.search(trace, events.predicate(protocol, fields, options), start_sample, max_hits, following)


@server.tool()
@result_errors
def logic_compare_captures(reference_id: str, actual_id: str, protocol: str,
                           options: dict[str, int] | None = None, actual_options: dict[str, int] | None = None,
                           anchor_channel: int | None = None, actual_anchor_channel: int | None = None,
                           edge: str = "rising", tolerance_us: float = 10, max_events: int = 2048,
                           clock_tolerance_ppm: float = 100) -> dict:
    """Compare UART, I2C or SPI bus events, aligned at first event or first reset edge.
    options uses logic_decode channel/baud/mode names. actual_options overrides them per pinout.
    Reports the earliest missing/extra event, changed fields or timing deviation from the anchor.
    Tolerances apply to adjacent intervals and elapsed time (absolute us plus relative ppm).
    max_events bounds alignment per recording (1..4096). An unresolved prefix is inconclusive.
    """
    opts = {**(options or {}), **(actual_options or {})}
    if protocol == "spi":
        require(all((key in (options or {})) == (key in opts) for key in ("miso_channel", "cs_channel")),
                "Compare the same SPI signals on both captures")
    ref = events.open_trace(_load, reference_id, protocol, options, None)
    actual = events.open_trace(_load, actual_id, protocol, opts, None)
    return events.compare(_load, ref, actual, protocol, anchor_channel, actual_anchor_channel,
                          edge, tolerance_us, max_events, clock_tolerance_ppm)


@server.tool()
@result_errors
def logic_assert_events(capture_id: str, protocol: str, fields: dict[str, bool | int | str] | None = None,
                        options: dict[str, int] | None = None, min_count: int | None = None,
                        max_count: int | None = None, anchor_channel: int | None = None,
                        edge: str = "rising", within_ms: float | None = None) -> dict:
    """Assert a count of matching protocol events in an inclusive time window.
    Start at sample zero or first specified reset edge. For SPI the event starts at the first
    sampled clock of a decoded word. End at capture end or within_ms after the anchor.
    Missing anchors, short records and zero-error checks without bus activity are inconclusive.
    """
    trace = events.open_trace(_load, capture_id, protocol, options, None)
    return events.assert_events(_load, trace, events.predicate(protocol, fields, options),
                                min_count, max_count, anchor_channel, edge, within_ms)


@server.tool()
@result_errors
def logic_decoders(decoder: str | None = None) -> dict:
    """List installed sigrok-cli decoders, or query one ID (e.g. can, onewire_link) for
    required/optional pins, upstream inputs and option values/defaults. SIGROK_CLI is optional.
    """
    return sigrok.catalog() if decoder is None else sigrok.decoder_info(decoder)


@server.tool()
@result_errors
def logic_decode_external(capture_id: str, decoder: str, pins: dict[str, int],
                          options: dict[str, str | int | float] | None = None, max_annotations: int = 100,
                          stack: list[str] | None = None) -> dict:
    """Run an installed sigrok logic-input decoder on a verified capture, e.g. onewire_link
    with pins={"owr":0}. stack accepts upper decoders in order, e.g. ["onewire_network"].
    Upper decoder options use "decoder.option". Use logic_decoders for pins, inputs, outputs and options.
    """
    return sigrok.decode(backend, capture_id, decoder, pins, options, max_annotations, stack)


@server.tool()
@result_errors
def logic_channel_activity(capture_id: str, channels: list[int] | None = None,
                           max_samples: int | None = None) -> dict:
    """Survey recorded channels for static levels, transitions, high fraction and regular clock-like periods."""
    channels = backend.metadata(capture_id)["channels"] if channels is None else channels
    require(bool(channels), "Select at least one channel")
    raw, rate, count, context = _load(capture_id, channels, max_samples)
    return {**context, "channels": [activity(bits, rate, count, ch) for ch, bits in zip(channels, raw)]}


@server.tool()
@result_errors
def logic_uart_baud_candidates(capture_id: str, channel: int = 0, max_candidates: int = 5,
                               max_samples: int | None = None) -> dict:
    """Estimate UART baud from measured pulses and bounded idle-high 8N1 decoding trials.
    Returns ranked hypotheses, bit widths, framing errors and preview bytes. Repetitive patterns
    can have several plausible rates. max_samples limits the capture prefix to examine.
    """
    require(1 <= max_candidates <= 12, "max_candidates must be 1..12")
    raw, rate, count, context = _load(capture_id, [channel], max_samples)
    return {**context, "channel": channel, **estimate_baud(raw[0], rate, count, max_candidates)}
