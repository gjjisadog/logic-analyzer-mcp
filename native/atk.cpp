// ATK buffer acquisition adapter. The C entry point owns USB enumeration and port selection.
#include "driver.h"
#include "atkdl16/capability.h"
#include "atkdl16/capture.h"
#include <cstdio>
#include <exception>

using namespace atkdl16;

static const char *detect(uint16_t vendor, uint16_t product) {
    return vendor == VENDOR_ID && product == PRODUCT_ID ? "ATK-DL16 family" : nullptr;
}

static int validate(const CaptureRequest *request) {
    if (!request->channels || request->channels > 65535 || request->threshold < -5 || request->threshold > 5)
        return cli_error("INVALID_CONFIG", "ATK requires a 16-bit channel mask and threshold -5..5 V");
    if (request->rate > CapabilityManager::get_max_sample_rate(DeviceModel::DL16Plus, 1, CaptureMode::Buffer))
        return cli_error("INVALID_CONFIG", "Unsupported ATK sampling rate");
    return 0;
}

static int run(libusb_device *selected, const char *port, const CaptureRequest *request) try {
    Device dev;
    auto err = dev.open(selected);
    if (!err) return cli_error(to_string(err.code), err.message.c_str());
    const char *model = dev.info().device_level == 1 ? "ATK-DL16 Plus" : "ATK-DL16";
    if (!request) {
        std::printf("{\"success\":true,\"model\":\"%s\",\"usb_link\":\"%s\"}\n",
                    model, dev.info().usb_speed == UsbSpeed::Usb30 ? "USB3" : "USB2");
        return 0;
    }
    CaptureConfig config;
    config.enabled_channels.clear();
    for (unsigned ch = 0; ch < 16; ++ch)
        if (request->channels & (1U << ch)) config.enabled_channels.push_back(static_cast<uint8_t>(ch));
    config.sample_rate = request->rate;
    config.sample_count = request->samples;
    config.threshold_voltage = request->threshold;
    config.trigger.position_percent = request->pretrigger_percent;
    config.trigger.is_instantly = request->trigger == TRIGGER_NONE;
    if (!config.trigger.is_instantly) {
        const TriggerType types[] = {TriggerType::LowLevel, TriggerType::LowLevel, TriggerType::HighLevel,
                                     TriggerType::RisingEdge, TriggerType::FallingEdge, TriggerType::DoubleEdge};
        config.trigger.triggers.push_back({static_cast<uint8_t>(request->trigger_channel), types[request->trigger]});
    }
    CaptureEngine engine(dev);
    auto result = engine.execute_capture(config, request->output, nullptr, request->timeout_ms, capture_interrupted);
    if (!result.success)
        return cli_error(result.error_code == ErrorCode::Ok ? "CAPTURE_INCOMPLETE" : to_string(result.error_code),
                         result.error_message.c_str());
    std::printf("{\"success\":true,\"model\":\"%s\",\"device_port\":\"%s\","
                "\"sample_rate_hz\":%llu,\"requested_samples\":%llu,\"actual_samples\":%llu,"
                "\"triggered\":%s,\"trigger_sample\":%llu,\"evidence_source\":\"HARDWARE_CAPTURE\","
                "\"data_integrity\":\"COMPLETE\"}\n",
                model, port, static_cast<unsigned long long>(request->rate),
                static_cast<unsigned long long>(result.requested_samples),
                static_cast<unsigned long long>(result.minimum_actual_samples),
                config.trigger.is_instantly ? "false" : "true",
                static_cast<unsigned long long>(config.trigger_sample_index()));
    return 0;
} catch (const std::exception& exc) {
    return cli_error("ATK_ERROR", exc.what());
}

static int capture(libusb_context *, libusb_device *device, const char *port, const CaptureRequest *request) {
    return run(device, port, request);
}

static int probe(libusb_device *device) {
    return run(device, nullptr, nullptr);
}

const CaptureDriver atk_driver = {"atk", "atk-capture", "atk-info", detect, nullptr, validate, capture, probe};
