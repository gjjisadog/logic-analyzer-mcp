#pragma once

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdio>
#include <cstring>

// DSView delivers groups of 64 sample bits for each enabled channel in order.
class DsLogicSamples {
public:
    unsigned width = 16;
    uint64_t start = 0;
    uint64_t count = 0;
    uint64_t written = 0;
    std::array<FILE *, 16> files{};

    bool append(const uint8_t *data, size_t size) {
        const size_t block_bytes = width * 8;
        while (size) {
            const size_t copied = std::min(size, block_bytes - used);
            std::memcpy(block.data() + used, data, copied);
            used += copied;
            data += copied;
            size -= copied;
            if (used != block_bytes) continue;
            used = 0;
            const uint64_t first = std::max(start, seen);
            const uint64_t end = std::min(start + count, seen + 64);
            if (end > first && !write_window(first - seen, end - first)) return false;
            seen += 64;
        }
        return true;
    }

    bool complete() const { return written == count && used == 0; }

private:
    bool write_window(unsigned offset, unsigned length) {
        unsigned pending = written % 8;
        for (unsigned ch = 0; ch < width; ++ch) {
            if (!files[ch]) continue;
            uint64_t word = 0;
            for (unsigned byte = 0; byte < 8; ++byte)
                word |= uint64_t(block[8 * ch + byte]) << (8 * byte);
            word >>= offset;
            uint8_t packed[9];
            unsigned bytes = 0;
            unsigned take = length;
            unsigned bits = pending;
            while (take) {
                unsigned n = std::min(take, 8 - bits);
                carry[ch] |= (word & ((1u << n) - 1)) << bits;
                word >>= n;
                take -= n;
                bits += n;
                if (bits == 8 || (!take && written + length == count)) {
                    packed[bytes++] = carry[ch];
                    carry[ch] = 0;
                    bits = 0;
                }
            }
            if (std::fwrite(packed, 1, bytes, files[ch]) != bytes) return false;
        }
        written += length;
        return true;
    }

    std::array<uint8_t, 128> block{};
    std::array<uint8_t, 16> carry{};
    size_t used = 0;
    uint64_t seen = 0;
};
