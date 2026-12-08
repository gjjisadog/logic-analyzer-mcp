#include "../native/dslogic_samples.h"
#include <cassert>
#include <utility>

static void test_packet_windows(unsigned width) {
    DsLogicSamples sink;
    sink.width = width;
    sink.start = 13;
    sink.count = 91;
    const std::pair<unsigned, const char *> outputs[] = {
        {0, "dslogic-first-channel.tmp"}, {width - 1, "dslogic-last-channel.tmp"},
    };
    for (const auto &[channel, filename] : outputs) {
        sink.files[channel] = std::fopen(filename, "w+b");
        assert(sink.files[channel]);
    }

    std::array<uint8_t, 16 * 8 * 2> blocks{};
    auto level = [](unsigned channel, unsigned sample) { return (sample / 3 + channel + sample / 19) % 2; };
    for (unsigned sample = 0; sample < 128; ++sample)
        for (unsigned channel = 0; channel < width; ++channel)
            blocks[(sample / 64 * width + channel) * 8 + sample % 64 / 8] |=
                level(channel, sample) << (sample % 8);

    assert(sink.append(blocks.data(), 19));
    assert(!sink.complete());
    assert(sink.append(blocks.data() + 19, width * 16 - 19));
    assert(sink.complete());
    for (const auto &[channel, filename] : outputs) {
        auto *file = sink.files[channel];
        std::rewind(file);
        for (unsigned offset = 0; offset < sink.count; offset += 8) {
            unsigned expected = 0;
            for (unsigned bit = 0; bit < 8 && offset + bit < sink.count; ++bit)
                expected |= level(channel, sink.start + offset + bit) << bit;
            assert(std::fgetc(file) == static_cast<int>(expected));
        }
        assert(std::fgetc(file) == EOF);
        assert(std::fclose(file) == 0);
        assert(std::remove(filename) == 0);
    }
}

int main() {
    test_packet_windows(8);
    test_packet_windows(16);
}
