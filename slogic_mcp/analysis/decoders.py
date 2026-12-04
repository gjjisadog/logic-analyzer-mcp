"""Streaming decoders with inclusive evidence spans in capture sample coordinates."""
import numpy as np

from .edge import bit_to_samples


def _edges(mask):
    return np.flatnonzero(mask) + 1


def uart_frames(samples, sample_rate, baud_rate, data_bits=8, parity="none", stop_bits=1.0):
    bit = sample_rate / float(baud_rate)
    stop_center = 1 + data_bits + (parity != "none") + 0.5
    last_stop = stop_center + max(0, stop_bits - 1)
    resume = 0
    for offset in range(0, len(samples) - 1, 65536):
        chunk = samples[offset:offset + 65537]
        for edge in _edges(chunk[1:] < chunk[:-1]):
            start = int(edge) + offset
            if start < resume or samples[int(min(start + bit / 2, len(samples) - 1))]:
                continue
            end = int(start + bit * last_stop)
            if end >= len(samples):
                return
            value = sum(int(samples[int(start + (i + 1.5) * bit)]) << i for i in range(data_bits))
            parity_error = False
            if parity != "none":
                observed = int(samples[int(start + (data_bits + 1.5) * bit)])
                parity_error = observed != (value.bit_count() % 2 ^ (parity == "odd"))
            yield {"sample_index": start, "timestamp_s": start / sample_rate,
                   "start_sample": start, "end_sample": end, "data": value,
                   "char": chr(value) if 32 <= value <= 126 else ".", "hex": f"0x{value:02X}",
                   "parity_error": parity_error,
                   "framing_error": not (samples[int(start + bit * stop_center)] and samples[end])}
            resume = end + 1


def iter_uart(raw_bytes, sample_rate, baud_rate=115200, data_bits=8, parity="none",
              stop_bits=1.0, max_samples=None):
    return uart_frames(bit_to_samples(raw_bytes, max_samples), sample_rate, baud_rate,
                       data_bits, parity, stop_bits)


def iter_i2c(scl_bytes, sda_bytes, sample_rate, max_samples=None):
    scl = bit_to_samples(scl_bytes, max_samples)
    sda = bit_to_samples(sda_bytes, max_samples)
    active = False
    address = False
    value = bits = start = 0
    for offset in range(0, min(len(scl), len(sda)) - 1, 65536):
        clock, data = scl[offset:offset + 65537], sda[offset:offset + 65537]
        n = min(len(clock), len(data))
        clock, data = clock[:n], data[:n]
        for edge in _edges((clock[1:] == 1) & ((clock[:-1] == 0) | (data[1:] != data[:-1]))):
            i = offset + int(edge)
            if scl[i - 1]:
                active = sda[i] == 0
                address = True
                bits = value = 0
                event = {"type": "START" if active else "STOP"}
                start = i
            elif not active:
                continue
            elif bits < 8:
                if bits == 0:
                    start = i
                value = (value << 1) | int(sda[i])
                bits += 1
                continue
            else:
                if address:
                    event = {"type": "ADDRESS", "address": value >> 1, "is_read": bool(value & 1)}
                else:
                    event = {"type": "DATA", "data": value}
                event.update(ack=not sda[i], hex=f"0x{(value >> 1 if address else value):02X}")
                address = False
                value = bits = 0
            yield {**event, "sample_index": i, "timestamp_s": i / sample_rate,
                   "start_sample": start, "end_sample": i}


def iter_spi(clk_bytes, mosi_bytes, miso_bytes=None, cs_bytes=None, sample_rate=1e6,
             cpol=0, cpha=0, bits_per_word=8, max_samples=None):
    clk = bit_to_samples(clk_bytes, max_samples)
    mosi = bit_to_samples(mosi_bytes, max_samples)
    miso = bit_to_samples(miso_bytes, max_samples) if miso_bytes is not None else None
    cs = bit_to_samples(cs_bytes, max_samples) if cs_bytes is not None else None
    count = min(len(s) for s in (clk, mosi, miso, cs) if s is not None)
    out_word = in_word = bits = start = 0
    transaction = -1
    word_in_transaction = 0
    new_transaction = True
    for offset in range(0, count - 1, 65536):
        end = min(count, offset + 65537)
        clock = clk[offset:end]
        mask = clock[1:] > clock[:-1] if cpol == cpha else clock[1:] < clock[:-1]
        if cs is not None:
            select = cs[offset:end]
            mask = (mask & (select[1:] == 0)) | (select[1:] > select[:-1])
        for edge in _edges(mask):
            i = offset + int(edge)
            if cs is not None and cs[i]:
                new_transaction = True
                out_word = in_word = bits = 0
                continue
            if new_transaction:
                transaction += 1
                word_in_transaction = 0
                new_transaction = False
            if bits == 0:
                start = i
            out_word = (out_word << 1) | int(mosi[i])
            if miso is not None:
                in_word = (in_word << 1) | int(miso[i])
            bits += 1
            if bits == bits_per_word:
                event = {"sample_index": i, "timestamp_s": i / sample_rate,
                         "start_sample": start, "end_sample": i,
                         "mosi": out_word, "mosi_hex": f"0x{out_word:02X}"}
                if cs is not None:
                    event.update(transaction_index=transaction, transaction_start=word_in_transaction == 0)
                    word_in_transaction += 1
                if miso is not None:
                    event.update(miso=in_word, miso_hex=f"0x{in_word:02X}")
                yield event
                out_word = in_word = bits = 0


# Keep the list-returning interface for existing Python callers.
def decode_uart(raw_bytes, sample_rate, baud_rate=115200, data_bits=8, parity="none",
                stop_bits=1.0, max_samples=None):
    return list(iter_uart(raw_bytes, sample_rate, baud_rate, data_bits, parity, stop_bits, max_samples))


def decode_i2c(scl_bytes, sda_bytes, sample_rate, max_samples=None):
    return list(iter_i2c(scl_bytes, sda_bytes, sample_rate, max_samples))


def decode_spi(clk_bytes, mosi_bytes, miso_bytes=None, cs_bytes=None, sample_rate=1e6,
               cpol=0, cpha=0, bits_per_word=8, max_samples=None):
    return list(iter_spi(clk_bytes, mosi_bytes, miso_bytes, cs_bytes, sample_rate,
                         cpol, cpha, bits_per_word, max_samples))
