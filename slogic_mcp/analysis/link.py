"""Fixed-length UART 8N1 frames with a trailing CRC."""

from binascii import crc32, crc_hqx

PREVIEW_BYTES = 256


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
    # CBB feeds each little-endian 32-bit word to the CRC MSB first.
    for offset in range(0, len(payload), 4):
        for byte in reversed(payload[offset:offset + 4]):
            crc = ((crc << 8) & 0xFFFFFFFF) ^ _CRC32_TABLE[(crc >> 24) ^ byte]
    return crc


def _modbus_crc16(payload):
    crc = 0xFFFF
    for byte in payload:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


CHECKSUMS = {"crc16-ccitt-false": (2, lambda data: crc_hqx(data, 0xFFFF)),
             "crc16-modbus": (2, _modbus_crc16),
             "crc32-ieee": (4, crc32),
             "crc32-cbb": (4, _cbb_crc32)}


def _bursts(events, min_start_spacing, frame_bytes):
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
        if count < frame_bytes:
            data.append(event["data"])
        count += 1
        errors += event["framing_error"]
        last = event
    if last is not None:
        yield start, last["end_sample"], data, count, errors


def decode_link(trace, baud_rate, frame_bytes, min_idle_bits, crc, crc_byte_order, max_frames):
    crc_size, checksum = CHECKSUMS[crc]
    counts = dict.fromkeys(("crc_ok", "crc_mismatch", "short_frame", "long_frame", "uart_framing_error"), 0)
    frames = []
    first_bad_frame = None
    uart_framing_errors = 0
    spacing = (10 + min_idle_bits) * trace.rate / baud_rate
    for start, end, data, count, errors in _bursts(trace.events, spacing, frame_bytes):
        uart_framing_errors += errors
        received = computed = None
        if errors:
            status = "uart_framing_error"
        elif count < frame_bytes:
            status = "short_frame"
        elif count > frame_bytes:
            status = "long_frame"
        else:
            received = int.from_bytes(data[-crc_size:], crc_byte_order)
            computed = checksum(data[:-crc_size])
            status = "crc_ok" if received == computed else "crc_mismatch"
        counts[status] += 1
        first_error = status != "crc_ok" and first_bad_frame is None
        if len(frames) < max_frames or first_error:
            frame = trace.locate({"start_sample": start, "end_sample": end, "status": status,
                                  "byte_count": count, "uart_framing_errors": errors,
                                  "data_hex": data[:PREVIEW_BYTES].hex(),
                                  "data_hex_truncated": count > min(frame_bytes, PREVIEW_BYTES),
                                  "crc_received": received, "crc_computed": computed}, f"UART frame {status}")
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
