"""Field queries, timed assertions and aligned sequence comparisons over the same event stream."""
from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import islice
from typing import Iterator
import math

import numpy as np

from ..backend import require
from ..viewer import viewer_action
from .decoders import iter_i2c, iter_spi, iter_uart
from .edge import bit_to_samples


DEFAULTS = {"uart": {"rx_channel": 0, "baud_rate": 115200},
            "i2c": {"scl_channel": 0, "sda_channel": 1},
            "spi": {"clk_channel": 0, "mosi_channel": 1, "miso_channel": None,
                    "cs_channel": None, "cpol": 0, "cpha": 0}}
FIELDS = {"uart": {"data": int, "framing_error": bool, "parity_error": bool},
          "i2c": {"type": str, "address": int, "is_read": bool, "data": int, "ack": bool},
          "spi": {"mosi": int, "miso": int, "transaction_start": bool}}


@dataclass
class Trace:
    events: Iterator[dict]
    context: dict
    channels: list

    @property
    def rate(self):
        return self.context["sample_rate_hz"]

    @property
    def last(self):
        return self.context["analysis_samples"] - 1

    def locate(self, event, label=None):
        if label is None:
            if "ack" in event:
                label = f"I2C {event['type']} {event['hex']} {'ACK' if event['ack'] else 'NACK'}"
            elif "mosi" in event:
                label = f"SPI MOSI {event['mosi_hex']}"
            elif "hex" in event:
                label = f"UART {event['hex']}"
                if event.get("framing_error"):
                    label += " framing error"
            else:
                label = f"I2C {event['type']}"
        start, end = event["start_sample"], event["end_sample"]
        return {**event, "start_s": start / self.rate, "end_s": end / self.rate,
                "viewer": viewer_action(self.context["capture_id"], label, start, end),
                "waveform": {"tool": "logic_inspect", "arguments": {
                    "capture_id": self.context["capture_id"], "channel": self.channels[0],
                    "start_sample": max(0, start - 1), "max_samples": min(self.last + 1, end + 2),
                    "max_edges": 64}, "channels": self.channels}}


def open_trace(load, capture_id, protocol, options, max_samples):
    require(protocol in DEFAULTS, "protocol must be uart, i2c or spi")
    options = options or {}
    unknown = options.keys() - DEFAULTS[protocol].keys()
    require(not unknown, f"Unknown {protocol} options: {sorted(unknown)}")
    cfg = {**DEFAULTS[protocol], **options}
    channels = [v for k, v in cfg.items() if k.endswith("_channel") and v is not None]
    raw, rate, count, context = load(capture_id, channels, max_samples)
    if protocol == "uart":
        baud = cfg["baud_rate"]
        require(type(baud) is int and 0 < baud <= rate / 4,
                "UART requires positive baud_rate and at least 4 samples per bit")
        events = iter_uart(raw[0], rate, baud, max_samples=count)
    elif protocol == "i2c":
        events = iter_i2c(*raw, rate, max_samples=count)
    else:
        require(all(cfg[k] in (0, 1) for k in ("cpol", "cpha")), "cpol and cpha must be 0 or 1")
        probes = dict(zip(channels, raw))
        events = iter_spi(*raw[:2], probes.get(cfg["miso_channel"]), probes.get(cfg["cs_channel"]),
                          rate, cfg["cpol"], cfg["cpha"], max_samples=count)
    return Trace(events, context, channels)


def predicate(protocol, fields, options):
    expected = {}
    for key, value in (fields or {}).items():
        require(key in FIELDS[protocol], f"Unknown {protocol} field {key}. Supported: {list(FIELDS[protocol])}")
        kind = FIELDS[protocol][key]
        if kind is int and isinstance(value, str):
            try:
                value = int(value, 0)
            except ValueError:
                pass
        require(type(value) is kind, f"{key} requires {kind.__name__}")
        if kind is int:
            require(0 <= value <= (127 if key == "address" else 255), f"{key} is out of range")
        if key == "type":
            value = value.upper()
            require(value in ("START", "STOP", "ADDRESS", "DATA"), "Unknown I2C event type")
        if key == "miso":
            require((options or {}).get("miso_channel") is not None, "miso requires miso_channel")
        if key == "transaction_start":
            require((options or {}).get("cs_channel") is not None, "transaction_start requires cs_channel")
        expected[key] = value
    return lambda event: all(event.get(k) == v for k, v in expected.items())


def search(trace, matches, start_sample, max_hits, following):
    require(0 <= start_sample <= trace.last, "start_sample outside capture")
    require(1 <= max_hits <= 100 and 0 <= following <= 32, "max_hits must be 1..100 and following 0..32")
    hits = []
    pending = []
    total = 0
    for event in trace.events:
        if event["start_sample"] < start_sample:
            continue
        for tail in pending:
            tail.append(event)
        pending = [tail for tail in pending if len(tail) < following]
        if matches(event):
            total += 1
            if len(hits) < max_hits:
                hit = {**trace.locate(event), "following": []}
                hits.append(hit)
                if following:
                    pending.append(hit["following"])
    return {**trace.context, "match_count": total, "hits_truncated": total > len(hits), "hits": hits}


def reset_sample(load, trace, channel, edge):
    require(edge in ("rising", "falling"), "edge must be rising or falling")
    raw, _, n, _ = load(trace.context["capture_id"], [channel], trace.last + 1)
    levels = bit_to_samples(raw[0], n)
    for offset in range(0, n - 1, 65536):
        s = levels[offset:offset + 65537]
        transitions = s[1:] > s[:-1] if edge == "rising" else s[1:] < s[:-1]
        if transitions.any():
            return offset + 1 + int(np.argmax(transitions))
    return None


def assert_events(load, trace, matches, minimum, maximum, channel, edge, within_ms):
    require(minimum is not None or maximum is not None, "Specify min_count or max_count")
    require((minimum is None or minimum >= 0) and (maximum is None or maximum >= (minimum or 0)),
            "Invalid count range")
    require(within_ms is None or (math.isfinite(within_ms) and 0 <= within_ms <= 1e12),
            "within_ms must be finite and nonnegative")
    start = reset_sample(load, trace, channel, edge) if channel is not None else 0
    result = {**trace.context, "anchor_sample": start, "passed": False, "matched_count": 0,
              "first_match": None}
    if start is None:
        return {**result, "verdict": "inconclusive", "reason": "anchor_not_observed"}
    end = trace.last if within_ms is None else start + math.floor(trace.rate * within_ms / 1000)
    total = evidence = 0
    for event in trace.events:
        if event["start_sample"] > end:
            break
        # I2C ACK/NACK becomes observable on the ninth clock. SPI deadlines use
        # the first sample edge of the decoded word, even if it ends later.
        when = event["sample_index"] if "ack" in event else event["start_sample"]
        if not start <= when <= end:
            continue
        if event.get("type") not in ("START", "STOP"):
            evidence += 1
        if matches(event):
            total += 1
            if total == 1:
                result["first_match"] = trace.locate(event)
            if maximum is not None and total == maximum + 1:
                result["viewer"] = trace.locate(event, "Count above maximum")["viewer"]
    result.update(matched_count=total, decoded_words=evidence, window_end_sample=end)
    if maximum is not None and total > maximum:
        return {**result, "verdict": "fail", "reason": "above_max_count"}
    if end > trace.last:
        return {**result, "verdict": "inconclusive", "reason": "capture_ends_before_deadline"}
    if total < (minimum or 0):
        return {**result, "verdict": "fail", "reason": "below_min_count",
                "viewer": viewer_action(trace.context["capture_id"], "Event count below minimum at window end", end)}
    if not evidence and not total:
        return {**result, "verdict": "inconclusive", "reason": "no_decoded_bus_words"}
    return {**result, "verdict": "pass", "passed": True}


def compare(load, reference, actual, protocol, channel, actual_channel, edge, tolerance_us, limit, clock_tolerance_ppm):
    require(1 <= limit <= 4096, "max_events must be 1..4096")
    require(math.isfinite(tolerance_us) and tolerance_us >= 0, "tolerance_us must be finite and nonnegative")
    require(math.isfinite(clock_tolerance_ppm) and 0 <= clock_tolerance_ppm <= 1e6,
            "clock_tolerance_ppm must be 0..1000000")
    require(channel is not None or actual_channel is None, "reference anchor channel required")
    traces = (reference, actual)
    anchors, streams = [], []
    limited = []
    for trace, reset_ch in zip(traces, (channel, actual_channel if actual_channel is not None else channel)):
        events = iter(trace.events)
        if reset_ch is None:
            first = next(events, None)
            anchor = first["start_sample"] if first else None
            rows = [first] if first else []
        else:
            anchor = reset_sample(load, trace, reset_ch, edge)
            rows = []
        if anchor is not None:
            rows.extend(islice((e for e in events if e["start_sample"] >= anchor), limit + 1 - len(rows)))
        anchors.append(anchor)
        limited.append(len(rows) > limit)
        streams.append(rows[:limit])
    result = {"reference": reference.context, "actual": actual.context,
              "alignment": "first_event" if channel is None else edge,
              "anchor_samples": anchors, "event_counts_examined": [len(s) for s in streams],
              "events_truncated": any(limited), "first_difference": None, "tolerance_us": tolerance_us,
              "clock_tolerance_ppm": clock_tolerance_ppm}
    if None in anchors or not any(streams):
        return {**result, "verdict": "inconclusive", "reason": "anchor_or_bus_activity_missing"}
    keys = FIELDS[protocol]
    signatures = [[tuple(row.get(k) for k in keys) for row in stream] for stream in streams]

    def delta(side, event):
        return (event["start_sample"] - anchors[side]) / traces[side].rate

    def difference(kind, i, j):
        a = streams[0][i] if i is not None else None
        b = streams[1][j] if j is not None else None
        detail = {"kind": kind, "reference_event": reference.locate(a, f"Reference: {kind}") if a else None,
                  "actual_event": actual.locate(b, f"Actual: {kind}") if b else None}
        if a and b:
            detail["offset_difference_us"] = (delta(1, b) - delta(0, a)) * 1e6
            detail["changed_fields"] = {k: [a.get(k), b.get(k)] for k in keys if a.get(k) != b.get(k)}
        else:
            side = 0 if a else 1
            other = 1 - side
            observed_until = (traces[other].last - anchors[other]) / traces[other].rate
            event_end = ((a or b)["end_sample"] - anchors[side]) / traces[side].rate
            if event_end > observed_until + 1e-15:
                return {**result, "verdict": "inconclusive", "reason": "other_capture_ends_before_event"}
            if limited[other] and delta(side, a or b) >= delta(other, streams[other][-1]):
                return {**result, "verdict": "inconclusive", "reason": "event_limit_reached"}
            window_start = anchors[other] + round(delta(side, a or b) * traces[other].rate)
            window_end = anchors[other] + round(event_end * traces[other].rate)
            detail["aligned_viewer"] = viewer_action(traces[other].context["capture_id"],
                "Aligned interval: no corresponding event", window_start, window_end)
        return {**result, "verdict": "different", "first_difference": detail}

    if signatures[0] == signatures[1]:
        opcodes = [("equal", 0, len(streams[0]), 0, len(streams[1]))]
    else:
        opcodes = SequenceMatcher(None, *signatures, autojunk=False).get_opcodes()
    for op, i, i2, j, j2 in opcodes:
        if op == "replace":
            return difference("changed_fields", i, j)
        if op == "delete":
            return difference("missing_event", i, None)
        if op == "insert":
            return difference("extra_event", None, j)
        for a, b in zip(range(i, i2), range(j, j2)):
            ref_s = delta(0, streams[0][a])
            actual_s = delta(1, streams[1][b])
            ref_gap = ref_s - (delta(0, streams[0][a - 1]) if a else 0)
            actual_gap = actual_s - (delta(1, streams[1][b - 1]) if b else 0)
            for baseline, observed in ((ref_gap, actual_gap), (ref_s, actual_s)):
                error_us = (observed - baseline) * 1e6
                if abs(error_us) > tolerance_us + baseline * clock_tolerance_ppm + 1e-9:
                    diff = difference("late_event" if error_us > 0 else "early_event", a, b)
                    diff["first_difference"].update(reference_interval_us=ref_gap * 1e6,
                                                    actual_interval_us=actual_gap * 1e6)
                    return diff
    if any(limited):
        return {**result, "verdict": "inconclusive", "reason": "event_limit_reached"}
    return {**result, "verdict": "match"}
