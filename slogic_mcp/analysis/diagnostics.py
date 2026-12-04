"""Digital activity and candidate UART rates from measured edge spacing."""
from itertools import islice
import numpy as np

from .decoders import uart_frames
from .edge import bit_to_samples


STANDARD = (110, 300, 600, 1200, 2400, 4800, 9600, 14400, 19200, 28800, 31250, 38400,
            57600, 76800, 115200, 128000, 230400, 250000, 460800, 500000, 921600,
            1000000, 1500000, 2000000, 2500000, 3000000, 4000000, 6000000, 8000000)


def activity(raw, rate, count, channel):
    s = bit_to_samples(raw, count)
    transitions = 0
    first = last = prev_rise = None
    periods = period_sum = 0
    fastest, slowest = count, 0
    for offset in range(0, count - 1, 65536):
        part = s[offset:offset + 65537]
        edges = np.flatnonzero(part[1:] != part[:-1]) + offset + 1
        if not edges.size:
            continue
        transitions += len(edges)
        if first is None:
            first = int(edges[0])
        last = int(edges[-1])
        rising = edges[s[edges] == 1]
        if rising.size:
            diffs = np.diff(rising, prepend=prev_rise) if prev_rise is not None else np.diff(rising)
            prev_rise = int(rising[-1])
            if diffs.size:
                fastest, slowest = min(fastest, int(diffs.min())), max(slowest, int(diffs.max()))
                periods += len(diffs)
                period_sum += int(diffs.sum())
    typical = period_sum / periods if periods else 0
    clock_like = periods >= 4 and slowest - fastest <= max(1, 0.05 * typical)
    return {"channel": channel, "state": ("static_high" if s[0] else "static_low") if not transitions
            else "active", "edges": transitions, "high_fraction": float(s.mean()),
            "first_edge_sample": first, "last_edge_sample": last, "clock_like": clock_like,
            "clock_hz": rate / typical if clock_like else None}


def estimate_baud(raw, rate, count, max_candidates):
    samples = bit_to_samples(raw, count)
    edges = []
    for offset in range(0, count - 1, 65536):
        chunk = samples[offset:offset + 65537]
        found = np.flatnonzero(chunk[1:] != chunk[:-1])[:2049 - len(edges)] + offset + 1
        edges.extend(found.tolist())
        if len(edges) == 2049:
            break
    widths = np.diff(edges)
    result = {"framing": "8N1, idle high", "pulses_examined": len(widths), "candidates": []}
    if len(widths) < 8:
        return {**result, "status": "insufficient_edges"}
    lengths, counts = np.unique(widths, return_counts=True)
    common = np.argsort(-counts, kind="stable")[:12]
    result["pulse_widths"] = [{"samples": int(lengths[i]), "count": int(counts[i])} for i in common]
    proposals = set(STANDARD)
    for i in common:
        for multiple in range(1, 10):
            proposals.add(round(rate * multiple / lengths[i]))
    fits = []
    for baud in proposals:
        if not 0 < baud <= rate / 4:
            continue
        bit = rate / baud
        multiples = np.rint(widths / bit)
        good = (multiples >= 1) & (multiples <= 10) & (np.abs(widths - multiples * bit) <= max(1, bit * 0.09))
        fraction = np.mean(good)
        if fraction < 0.65:
            continue
        measured = float(np.sum(widths[good]) / np.sum(multiples[good]))
        residual = float(np.mean(np.abs(widths[good] / bit - multiples[good])))
        score = float(fraction - min(0.2, residual))
        fits.append((score, baud in STANDARD, baud, fraction, measured, int(np.sum(good & (multiples == 1)))))
    # Prefer a nearby standard setting if its pulse fit is nearly as good.
    selected = []
    for fit in sorted(fits, key=lambda f: (f[0] + 0.035 * f[1], f[0]), reverse=True):
        if all(abs(fit[2] / other[2] - 1) > 0.04 for other in selected):
            selected.append(fit)
        if len(selected) == 32:
            break
    start = max(0, edges[0] - 1)
    stop = min(count, edges[-1] + int(max(widths)) + 2, start + 2_000_000)
    result.update(trial_start_sample=start, trial_end_sample=stop - 1)
    for fit, _, baud, fraction, measured, singles in selected:
        frames = list(islice(uart_frames(samples[start:stop], rate, baud), 96))
        if not frames:
            continue
        valid = sum(not frame["framing_error"] for frame in frames)
        # Prefer trials that explain the observed transitions with actual UART frames.
        last_end = start + frames[-1]["end_sample"]
        observed = np.asarray(edges[:np.searchsorted(edges, last_end, side="right")])
        explained = 0
        for frame in frames:
            a = np.searchsorted(observed, start + frame["start_sample"])
            b = np.searchsorted(observed, start + frame["end_sample"], side="right")
            explained += b - a
        coverage = float(explained) / max(1, len(observed))
        score = 0.40 * fit + 0.35 * valid / len(frames) + 0.25 * coverage
        result["candidates"].append({"baud_rate": baud, "measured_bit_ns": measured * 1e9 / rate,
            "measured_baud": rate / measured, "nearest_standard": min(STANDARD, key=lambda b: abs(b - rate / measured)),
            "pulse_fit_fraction": float(fraction), "single_bit_pulses": singles, "frames_tried": len(frames),
            "valid_frames": valid, "framing_errors": len(frames) - valid, "edge_coverage": coverage,
            "score": round(score, 4), "preview_hex": [e["hex"] for e in frames[:12]]})
    ranked = sorted(result["candidates"], key=lambda c: (-c["score"], -c["single_bit_pulses"], c["baud_rate"]))
    result["candidates"] = ranked[:max_candidates]
    if not ranked or ranked[0]["valid_frames"] < 3:
        return {**result, "status": "insufficient_frames"}
    best = ranked[0]
    close = len(ranked) > 1 and best["score"] - ranked[1]["score"] < 0.06
    ambiguous = close or not best["single_bit_pulses"] or best["score"] < 0.90
    return {**result, "status": "ambiguous" if ambiguous else "likely"}
