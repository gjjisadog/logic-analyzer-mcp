#include "atkdl16/sample_store.h"
#include <fstream>
#include <sstream>
#include <iomanip>
#include <filesystem>
#include <algorithm>

namespace fs = std::filesystem;

namespace atkdl16 {

SampleStore::SampleStore(const CaptureConfig& config)
    : m_config(config) {
    for (uint8_t ch : config.enabled_channels) {
        m_channel_data[ch] = std::vector<uint8_t>();
        m_channel_sample_counts[ch] = 0;
        m_start_offsets[ch] = 0;
    }
}

void SampleStore::append_channel_data(uint8_t channel, const uint8_t* data, size_t length) {
    if (!data || length == 0) {
        return;
    }
    auto& buf = m_channel_data[channel];
    buf.insert(buf.end(), data, data + length);
    m_channel_sample_counts[channel] = buf.size() * 8ULL;
}

void SampleStore::apply_start_offsets(const std::map<uint8_t, uint64_t>& start_offsets) {
    for (const auto& [ch, offset_bits] : start_offsets) {
        m_start_offsets[ch] = offset_bits;
        auto it = m_channel_data.find(ch);
        if (it == m_channel_data.end() || it->second.empty()) {
            m_channel_sample_counts[ch] = 0;
            continue;
        }

        auto& buf = it->second;
        uint64_t orig_samples = m_channel_sample_counts[ch];
        if (offset_bits >= orig_samples) {
            buf.clear();
            m_channel_sample_counts[ch] = 0;
            continue;
        }

        size_t remove_bytes = static_cast<size_t>(offset_bits / 8ULL);
        size_t bit_shift = static_cast<size_t>(offset_bits % 8ULL);

        if (remove_bytes >= buf.size()) {
            buf.clear();
            m_channel_sample_counts[ch] = 0;
            continue;
        }

        if (remove_bytes > 0) {
            buf.erase(buf.begin(), buf.begin() + remove_bytes);
        }

        // Sub-byte bit alignment (bit 0 is early, bit 7 is late)
        if (bit_shift > 0 && !buf.empty()) {
            size_t n = buf.size();
            for (size_t i = 0; i < n - 1; ++i) {
                buf[i] = static_cast<uint8_t>((buf[i] >> bit_shift) | (buf[i + 1] << (8 - bit_shift)));
            }
            buf[n - 1] = static_cast<uint8_t>(buf[n - 1] >> bit_shift);
        }

        // Remaining valid samples count is EXACTLY orig_samples - offset_bits
        uint64_t remaining_samples = orig_samples - offset_bits;
        m_channel_sample_counts[ch] = remaining_samples;

        // Truncate trailing unused storage bytes
        size_t needed_bytes = static_cast<size_t>((remaining_samples + 7) / 8);
        if (buf.size() > needed_bytes) {
            buf.resize(needed_bytes);
        }
        // Zero out unused trailing padding bits in the last byte
        size_t rem_bits = remaining_samples % 8;
        if (rem_bits > 0 && !buf.empty()) {
            uint8_t mask = static_cast<uint8_t>((1 << rem_bits) - 1);
            buf.back() &= mask;
        }
    }
}

void SampleStore::finalize_samples(uint64_t target_samples) {
    for (auto& [ch, buf] : m_channel_data) {
        uint64_t valid_s = m_channel_sample_counts[ch];
        if (valid_s > target_samples) {
            valid_s = target_samples;
            m_channel_sample_counts[ch] = target_samples;
        }
        size_t target_bytes = static_cast<size_t>((valid_s + 7) / 8);
        if (buf.size() > target_bytes) {
            buf.resize(target_bytes);
        }
        // Zero out unused padding bits in the last byte
        size_t remaining_bits = valid_s % 8;
        if (remaining_bits > 0 && !buf.empty()) {
            uint8_t mask = static_cast<uint8_t>((1 << remaining_bits) - 1);
            buf.back() &= mask;
        }
    }
    m_is_finalized = true;
}

uint64_t SampleStore::sample_count(uint8_t channel) const {
    auto it = m_channel_sample_counts.find(channel);
    return (it != m_channel_sample_counts.end()) ? it->second : 0;
}

bool SampleStore::write_channels(const std::string& directory) const {
    for (uint8_t ch : m_config.enabled_channels) {
        std::ostringstream name;
        name << "ch" << std::setw(2) << std::setfill('0') << static_cast<int>(ch) << ".bits";
        const auto& bits = m_channel_data.at(ch);
        std::ofstream out(fs::u8path(directory) / name.str(), std::ios::binary);
        out.write(reinterpret_cast<const char*>(bits.data()), bits.size());
        out.close();
        if (!out) return false;
    }
    return true;
}

} // namespace atkdl16
