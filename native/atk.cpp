// ATK buffer acquisition adapter. The C entry point owns USB enumeration and port selection.
#include "atk.h"
#include "atkdl16/capture.h"
#include <cstdio>
#include <cstring>
#include <exception>

using namespace atkdl16;

int atk_matches(uint16_t vendor, uint16_t product) {
    return vendor == VENDOR_ID && product == PRODUCT_ID;
}

int atk_run(libusb_device *selected, const char *port, unsigned mask, uint64_t rate,
            uint64_t samples, double threshold, const char *trigger, unsigned trigger_ch,
            unsigned pretrigger, unsigned timeout_ms, const char *folder) try {
    Device dev;
    auto err = dev.open(selected);
    if (!err) return cli_error(to_string(err.code), err.message.c_str());
    const char *model = dev.info().device_level == 1 ? "ATK-DL16 Plus" : "ATK-DL16";
    if (!folder) {
        std::printf("{\"success\":true,\"model\":\"%s\",\"usb_link\":\"%s\"}\n",
                    model, dev.info().usb_speed == UsbSpeed::Usb30 ? "USB3" : "USB2");
        return 0;
    }
    CaptureConfig config;
    config.enabled_channels.clear();
    for (unsigned ch = 0; ch < 16; ++ch)
        if (mask & (1U << ch)) config.enabled_channels.push_back(static_cast<uint8_t>(ch));
    config.sample_rate = rate;
    config.sample_count = samples;
    config.threshold_voltage = threshold;
    config.trigger.position_percent = pretrigger;
    config.trigger.is_instantly = std::strcmp(trigger, "none") == 0;
    if (!config.trigger.is_instantly) {
        const std::map<std::string, TriggerType> types = {
            {"rising", TriggerType::RisingEdge}, {"falling", TriggerType::FallingEdge},
            {"edge", TriggerType::DoubleEdge}, {"high", TriggerType::HighLevel}, {"low", TriggerType::LowLevel}
        };
        config.trigger.triggers.push_back({static_cast<uint8_t>(trigger_ch), types.at(trigger)});
    }
    CaptureEngine engine(dev);
    auto result = engine.execute_capture(config, folder, nullptr, timeout_ms, capture_interrupted);
    if (!result.success)
        return cli_error(result.error_code == ErrorCode::Ok ? "CAPTURE_INCOMPLETE" : to_string(result.error_code),
                         result.error_message.c_str());
    std::printf("{\"success\":true,\"model\":\"%s\",\"device_port\":\"%s\","
                "\"sample_rate_hz\":%llu,\"requested_samples\":%llu,\"actual_samples\":%llu,"
                "\"triggered\":%s,\"trigger_sample\":%llu,\"evidence_source\":\"HARDWARE_CAPTURE\","
                "\"data_integrity\":\"COMPLETE\"}\n",
                model, port, static_cast<unsigned long long>(rate),
                static_cast<unsigned long long>(result.requested_samples),
                static_cast<unsigned long long>(result.minimum_actual_samples),
                config.trigger.is_instantly ? "false" : "true",
                static_cast<unsigned long long>(config.trigger_sample_index()));
    return 0;
} catch (const std::exception& exc) {
    return cli_error("ATK_ERROR", exc.what());
}
