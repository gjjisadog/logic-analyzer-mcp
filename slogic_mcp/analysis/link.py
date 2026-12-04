"""Hybrid30K fixed-length DSP/ARM UART frames and their CBB CRC32."""

FRAME_BYTES = 128
DEFAULT_BAUD_RATE = 25_000_000
DEFAULT_IDLE_BITS = 4


def _crc32_table():
    table = []
    for byte in range(256):
        crc = byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ (0x04C11DB7 if crc & 0x80000000 else 0)) & 0xFFFFFFFF
        table.append(crc)
    return table


_CRC32_TABLE = _crc32_table()


def _cbb_crc32(payload):
    crc = 0xFFFFFFFF
    # The firmware feeds each little-endian 32-bit word to the CRC unit MSB first.
    for offset in range(0, len(payload), 4):
        for byte in reversed(payload[offset:offset + 4]):
            crc = ((crc << 8) & 0xFFFFFFFF) ^ _CRC32_TABLE[(crc >> 24) ^ byte]
    return crc


def _bursts(events, min_start_spacing):
    start = last = None
    data = bytearray()
    count = errors = 0
    for event in events:
        if last is not None and event["start_sample"] - last["start_sample"] >= min_start_spacing:
            yield start, last["end_sample"], data, count, errors
            data = bytearray()
            count = errors = 0
        if count == 0:
            start = event["start_sample"]
        if count < FRAME_BYTES:
            data.append(event["data"])
        count += 1
        errors += event["framing_error"]
        last = event
    if last is not None:
        yield start, last["end_sample"], data, count, errors


def decode_link(trace, baud_rate, min_idle_bits, max_frames):
    counts = dict.fromkeys(("crc_ok", "crc_mismatch", "short_frame", "long_frame", "uart_framing_error"), 0)
    frames = []
    first_bad_frame = None
    uart_framing_errors = 0
    spacing = (10 + min_idle_bits) * trace.rate / baud_rate
    for start, end, data, count, errors in _bursts(trace.events, spacing):
        uart_framing_errors += errors
        received = computed = None
        if errors:
            status = "uart_framing_error"
        elif count < FRAME_BYTES:
            status = "short_frame"
        elif count > FRAME_BYTES:
            status = "long_frame"
        else:
            received = int.from_bytes(data[-4:], "little")
            computed = _cbb_crc32(data[:-4])
            status = "crc_ok" if received == computed else "crc_mismatch"
        counts[status] += 1
        first_error = status != "crc_ok" and first_bad_frame is None
        if len(frames) < max_frames or first_error:
            frame = trace.locate({"start_sample": start, "end_sample": end, "status": status,
                                  "byte_count": count, "uart_framing_errors": errors,
                                  "data_hex": data.hex(), "crc_received": received, "crc_computed": computed},
                                 f"Hybrid30K UART {status}")
            if len(frames) < max_frames:
                frames.append(frame)
            if first_error:
                first_bad_frame = frame

    total = sum(counts.values())
    checked = counts["crc_ok"] + counts["crc_mismatch"]
    return {"frame_count": total, "frame_counts": counts, "crc_checked_count": checked,
            "crc_pass_rate": counts["crc_ok"] / checked if checked else None,
            "uart_framing_errors": uart_framing_errors, "frames_truncated": total > len(frames),
            "first_bad_frame": first_bad_frame, "frames": frames}
