// Exercise the ATK acquisition state machine with synthetic USB input, without opening hardware.
#include "atkdl16/capture.h"
#include "atkdl16/capability.h"
#include "atkdl16/protocol.h"
#include <cassert>
#include <filesystem>
#include <fstream>
#include <vector>

using namespace atkdl16;
static std::vector<uint8_t> input;

namespace atkdl16 {
Device::Device() : m_transport(std::make_unique<UsbTransport>()) {}
Device::~Device() = default;
bool Device::is_open() const noexcept { return true; }
Error Device::wake_fpga() { return Error::ok(); }
Error Device::flush_buffers() { return Error::ok(); }
UsbTransport::UsbTransport() = default;
UsbTransport::~UsbTransport() = default;
Error UsbTransport::write_bulk(uint8_t, const uint8_t*, size_t, int) { return Error::ok(); }
Error UsbTransport::read_bulk(uint8_t, uint8_t* buffer, size_t size, size_t& actual, int) {
    assert(size >= USB_BLOCK_SIZE && input.size() <= USB_BLOCK_SIZE);
    input.resize(USB_BLOCK_SIZE);
    convert_to_device(input.data(), buffer, USB_BLOCK_SIZE);
    actual = USB_BLOCK_SIZE;
    input.clear();
    return Error::ok();
}
}

static void frame(RxMessageType type, std::initializer_list<uint8_t> data) {
    input.insert(input.end(), {0x0A, static_cast<uint8_t>(type), static_cast<uint8_t>(data.size()), 0});
    input.insert(input.end(), data);
    input.insert(input.end(), {0, 0x0B});
}

int main() {
    Device dev;
    CaptureConfig config;
    config.sample_count = 13;
    config.enabled_channels = {0, 15};
    config.trigger.is_instantly = true;
    config.trigger.position_percent = 0;
    CaptureEngine engine(dev);
    const auto dir = std::filesystem::current_path() / "atk-test-output";
    std::filesystem::create_directories(dir);
    frame(RxMessageType::Ack, {0, 0, 0x12, 3});
    frame(RxMessageType::ChannelData, {0, 0, 0x33, 0xFF});
    frame(RxMessageType::ChannelData, {15, 0, 0x55, 0xFF});
    frame(RxMessageType::Complete, {});
    auto report = engine.execute_capture(config, dir.string());
    assert(report.success && report.minimum_actual_samples == 13);
    std::ifstream bits(dir / "ch15.bits", std::ios::binary);
    assert(bits.get() == 0x55 && bits.get() == 0x1F && bits.get() == EOF);
    frame(RxMessageType::Ack, {0, 0, 0x12, 3});
    frame(RxMessageType::ChannelData, {0, 0, 0xFF});
    frame(RxMessageType::Complete, {});
    assert(!engine.execute_capture(config, dir.string()).success);

    config.trigger.is_instantly = false;
    config.trigger.triggers.push_back({15, TriggerType::RisingEdge});
    frame(RxMessageType::Ack, {0, 0, 0x12, 3});
    frame(RxMessageType::ChannelData, {0, 0, 0xFF, 0xFF});
    frame(RxMessageType::ChannelData, {15, 0, 0xFF, 0xFF});
    frame(RxMessageType::Complete, {});
    assert(!engine.execute_capture(config, dir.string()).success); // Absent hardware trigger offset.
    assert(!CapabilityManager::is_sample_rate_valid(DeviceModel::DL16, 2, CaptureMode::Buffer, 500000000));
    assert(CapabilityManager::is_sample_rate_valid(DeviceModel::DL16Plus, 8, CaptureMode::Buffer, 1000000000));
    assert(!CapabilityManager::is_sample_rate_valid(DeviceModel::DL16Plus, 9, CaptureMode::Buffer, 1000000000));
}
