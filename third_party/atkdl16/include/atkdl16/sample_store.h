#pragma once

#include "types.h"
#include <vector>
#include <map>
#include <string>
#include <cstdint>
#include <memory>

namespace atkdl16 {

class SampleStore {
public:
    explicit SampleStore(const CaptureConfig& config);

    // Append newly arrived raw sample bytes for a specific channel
    void append_channel_data(uint8_t channel, const uint8_t* data, size_t length);

    // Apply hardware trigger offset and pre-trigger cropping
    // start_offsets: map from channel ID to sample offset count
    void apply_start_offsets(const std::map<uint8_t, uint64_t>& start_offsets);

    // Crop or clamp all channel sample buffers to target_samples
    void finalize_samples(uint64_t target_samples);

    // Get total valid sample count for a channel
    uint64_t sample_count(uint8_t channel) const;

    bool write_channels(const std::string& directory) const;

private:
    CaptureConfig m_config;
    std::map<uint8_t, std::vector<uint8_t>> m_channel_data;
    std::map<uint8_t, uint64_t> m_channel_sample_counts;
    std::map<uint8_t, uint64_t> m_start_offsets;
    bool m_is_finalized{false};
};

} // namespace atkdl16
