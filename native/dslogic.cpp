#if defined(_WIN32) && !defined(NOMINMAX)
#define NOMINMAX
#endif

#include "driver.h"
#include "dslogic_samples.h"
#include "slogic.h"
#include <libsigrok.h>

#include <chrono>
#include <condition_variable>
#include <cstdlib>
#include <filesystem>
#include <initializer_list>
#include <inttypes.h>
#include <mutex>
#include <string>
#include <thread>

#ifdef _WIN32
#include <windows.h>
#endif

extern "C" void mcp_dslogic_rescan(void);

namespace {
struct BufferMode {
    unsigned channels;
    uint64_t max_rate_hz;
    int16_t code;
};

struct UsbModel {
    uint16_t product;
    const char *name;
    const char *firmware;
    const char *bitstream;
    int usb_speed;
    std::initializer_list<BufferMode> modes;
};

constexpr UsbModel models[] = {{0x002d, "DSLogic U2Pro16", "DSLogicU2Pro16.fw", "DSLogicU2Pro16.bin", LIBUSB_SPEED_HIGH,
                               {{16, 500'000'000, DSL_BUFFER500x16}, {8, 1'000'000'000, DSL_BUFFER1000x8}}}};
const UsbModel *selected_model = nullptr;
char selected_port[128] = "";

const UsbModel *find_model(uint16_t vendor, uint16_t product) {
    if (vendor != 0x2a0e) return nullptr;
    for (const auto &model : models)
        if (model.product == product) return &model;
    return nullptr;
}

const char *detect(uint16_t vendor, uint16_t product) {
    const auto *model = find_model(vendor, product);
    return model ? model->name : nullptr;
}

const BufferMode *find_mode(const UsbModel &model, const CaptureRequest &request) {
    for (const auto &mode : model.modes)
        if (request.rate <= mode.max_rate_hz && !(request.channels >> mode.channels)) return &mode;
    return nullptr;
}

int validate(const CaptureRequest *request) {
    if (!request->channels || request->channels > 65535 || request->threshold < 0 || request->threshold > 5)
        return cli_error("INVALID_CONFIG", "DSLogic requires a 16-bit channel mask and threshold 0..5 V");
    if (request->trigger != TRIGGER_NONE && !(request->channels & (1ULL << request->trigger_channel)))
        return cli_error("INVALID_CONFIG", "DSLogic trigger channel must be captured");
    for (const auto &model : models)
        if (find_mode(model, *request)) return 0;
    return cli_error("BANDWIDTH_EXCEEDED", "No DSLogic buffer mode supports the requested channels and rate");
}

struct Capture {
    DsLogicSamples samples;
    std::mutex mutex;
    std::condition_variable changed;
    bool require_trigger = false;
    bool triggered = false;
    bool ended = false;
    bool stopped = false;
    bool timed_out = false;
    uint64_t pre_samples = 0;
    const char *error = nullptr;

    ~Capture() { close_files(); }
    bool close_files() {
        bool ok = true;
        for (auto &file : samples.files) {
            if (file && std::fclose(file) != 0) ok = false;
            file = nullptr;
        }
        return ok;
    }
};

Capture *active = nullptr;

void on_data(const sr_dev_inst *, const sr_datafeed_packet *packet) {
    auto &state = *active;
    std::lock_guard<std::mutex> lock(state.mutex);
    if (state.error) return;
    if (packet->status != SR_PKT_OK || packet->type == SR_DF_OVERFLOW) {
        state.error = "DSLogic reported a packet error or buffer overflow";
    } else if (packet->type == SR_DF_TRIGGER) {
        const auto *trigger = static_cast<const ds_trigger_pos *>(packet->payload);
        state.triggered = trigger && (trigger->status & 1);
        if (state.require_trigger) {
            if (!state.triggered || trigger->real_pos < state.pre_samples)
                state.error = "Requested DSLogic trigger or pretrigger was not captured";
            else
                state.samples.start = trigger->real_pos - state.pre_samples;
        }
    } else if (packet->type == SR_DF_LOGIC) {
        const auto *logic = static_cast<const sr_datafeed_logic *>(packet->payload);
        if (!logic || !logic->data || logic->format != LA_CROSS_DATA || logic->data_error ||
            (state.require_trigger && !state.triggered)) {
            state.error = "Unexpected DSLogic sample packet format or trigger order";
        } else if (!state.samples.append(static_cast<const uint8_t *>(logic->data), logic->length)) {
            state.error = "Unable to write DSLogic sample data";
        }
    } else if (packet->type == SR_DF_END) {
        state.ended = true;
    }
    state.changed.notify_one();
}

void on_event(int event) {
    auto &state = *active;
    if (event != DS_EV_COLLECT_TASK_END && event != DS_EV_COLLECT_TASK_END_BY_ERROR &&
        event != DS_EV_COLLECT_TASK_END_BY_DETACHED) return;
    std::lock_guard<std::mutex> lock(state.mutex);
    state.stopped = true;
    if (event != DS_EV_COLLECT_TASK_END) state.error = "DSLogic acquisition failed or the device detached";
    state.changed.notify_one();
}

// Windows supplies a wide executable path even when argv cannot represent its directory.
std::filesystem::path executable_path(const char *exe) {
#ifdef _WIN32
    (void)exe;
    wchar_t path[32768];
    const auto n = GetModuleFileNameW(nullptr, path, 32768);
    if (!n || n == 32768) return {};
    return std::filesystem::path(path, path + n);
#else
    return std::filesystem::path(exe);
#endif
}

struct Driver {
    bool started = false;
    ~Driver() {
        if (started) ds_lib_exit();
        ds_set_datafeed_callback(nullptr);
        ds_set_event_callback(nullptr);
        active = nullptr;
    }
};

bool set_config(int key, GVariant *value) {
    return ds_set_actived_device_config(nullptr, nullptr, key, value) == SR_OK;
}

bool has_config(int key, GVariant *expected) {
    GVariant *actual = nullptr;
    g_variant_ref_sink(expected);
    const bool ok = ds_get_actived_device_config(nullptr, nullptr, key, &actual) == SR_OK &&
                    g_variant_equal(actual, expected);
    if (actual) g_variant_unref(actual);
    g_variant_unref(expected);
    return ok;
}

bool supports_rate(uint64_t rate) {
    GVariant *options = nullptr;
    if (ds_get_actived_device_config_list(nullptr, SR_CONF_SAMPLERATE, &options) != SR_OK) return false;
    GVariant *rates = g_variant_lookup_value(options, "samplerates", G_VARIANT_TYPE("at"));
    bool allowed = false;
    if (rates) {
        gsize count = 0;
        const auto *values = static_cast<const uint64_t *>(g_variant_get_fixed_array(rates, &count, sizeof(uint64_t)));
        allowed = values && std::find(values, values + count, rate) != values + count;
        g_variant_unref(rates);
    }
    g_variant_unref(options);
    return allowed;
}

ds_device_handle find_device(const char *name) {
    ds_device_base_info *list = nullptr;
    int count = 0;
    ds_device_handle handle = 0;
    if (ds_get_device_list(&list, &count) == SR_OK) {
        for (int i = 0; i < count; ++i) {
            if (std::strncmp(list[i].name, name, sizeof(list[i].name)) == 0) {
                handle = list[i].handle;
                break;
            }
        }
    }
    std::free(list);
    return handle;
}
}  // namespace

// Used by DSView scans to limit firmware upload to the requested USB device.
extern "C" int mcp_dslogic_selected(libusb_device *device) {
    libusb_device_descriptor desc;
    char port[sizeof(selected_port)] = "";
    return selected_model && libusb_get_device_descriptor(device, &desc) == 0 &&
           find_model(desc.idVendor, desc.idProduct) == selected_model &&
           slogic_port_path(device, port, sizeof(port)) == 0 && !std::strcmp(port, selected_port);
}

static int capture(libusb_context *, libusb_device *device, const char *port, const CaptureRequest *request) {
    using namespace std::chrono;
    libusb_device_descriptor desc;
    if (libusb_get_device_descriptor(device, &desc) != 0)
        return cli_error("DEVICE_OPEN_FAILED", "Cannot read DSLogic USB descriptor");
    const auto *model = find_model(desc.idVendor, desc.idProduct);
    if (!model) return cli_error("DEVICE_CHANGED", "Selected DSLogic model changed");
    const auto *mode = find_mode(*model, *request);
    if (!mode) return cli_error("BANDWIDTH_EXCEEDED", "The selected DSLogic model cannot capture at this rate and channel range");
    if (libusb_get_device_speed(device) != model->usb_speed)
        return cli_error("DEVICE_OPEN_FAILED", "USB link speed does not match the selected DSLogic model");
    if (!port[0])
        return cli_error("DEVICE_OPEN_FAILED", "Cannot resolve the selected DSLogic USB port");
    std::snprintf(selected_port, sizeof(selected_port), "%s", port);
    selected_model = model;

    const auto exe = executable_path(request->executable);
    const auto res = exe.parent_path() / "dslogic-res";
    const auto resource_path = res.u8string();
    std::error_code fs_error;
    if (exe.empty() || resource_path.size() >= 500 ||
        !std::filesystem::is_regular_file(res / model->bitstream, fs_error) ||
        !std::filesystem::is_regular_file(res / model->firmware, fs_error))
        return cli_error("FIRMWARE_NOT_FOUND", "Expected DSLogic model firmware in dslogic-res next to slogic-cli");

    Capture state;
    state.samples.width = mode->channels;
    state.samples.count = request->samples;
    state.require_trigger = request->trigger != TRIGGER_NONE;
    state.pre_samples = request->samples * request->pretrigger_percent / 100;
    // DSView aligns hardware depth to 1024 samples and trigger placement to 64.
    const uint64_t depth = (request->samples + (state.require_trigger ? 8192 : 0) + SAMPLES_ALIGN) & ~SAMPLES_ALIGN;
    for (unsigned ch = 0; ch < mode->channels; ++ch) {
        if (!(request->channels & (1u << ch))) continue;
        char name[24];
        std::snprintf(name, sizeof(name), "/ch%02u.bits", ch);
        state.samples.files[ch] = std::fopen((std::string(request->output) + name).c_str(), "wb");
        if (!state.samples.files[ch]) return cli_error("ARTIFACT_ERROR", "Cannot create DSLogic channel file");
    }

    {
        Driver driver;
        active = &state;
        ds_set_firmware_resource_dir(reinterpret_cast<const char *>(resource_path.c_str()));
        ds_set_datafeed_callback(on_data);
        ds_set_event_callback(on_event);
        if (ds_lib_init() != SR_OK) return cli_error("DEVICE_INIT_FAILED", "Cannot initialize the DSView driver");
        driver.started = true;
        const auto reconnect_deadline = steady_clock::now() + seconds(5);
        ds_device_handle handle = 0;
        while (!(handle = find_device(model->name)) && !capture_interrupted() && steady_clock::now() < reconnect_deadline) {
            std::this_thread::sleep_for(milliseconds(150));
            mcp_dslogic_rescan();
        }
        if (capture_interrupted()) return cli_error("CAPTURE_CANCELLED", "Capture cancelled");
        if (!handle || ds_active_device(handle) != SR_OK)
            return cli_error("DEVICE_OPEN_FAILED", "Cannot open DSLogic; check USB permissions, WinUSB and firmware");

        if (!set_config(SR_CONF_OPERATION_MODE, g_variant_new_int16(LO_OP_BUFFER)) ||
            !set_config(SR_CONF_CHANNEL_MODE, g_variant_new_int16(mode->code)))
            return cli_error("INVALID_CONFIG", "DSView rejected the DSLogic buffer mode");
        if (!supports_rate(request->rate) || !set_config(SR_CONF_SAMPLERATE, g_variant_new_uint64(request->rate)) ||
            !set_config(SR_CONF_LIMIT_SAMPLES, g_variant_new_uint64(depth)) ||
            !set_config(SR_CONF_VTH, g_variant_new_double(request->threshold)) ||
            !set_config(SR_CONF_RLE, g_variant_new_boolean(false)))
            return cli_error("INVALID_CONFIG", "DSView rejected the DSLogic capture settings");
        if (!has_config(SR_CONF_CHANNEL_MODE, g_variant_new_int16(mode->code)) ||
            !has_config(SR_CONF_SAMPLERATE, g_variant_new_uint64(request->rate)) ||
            !has_config(SR_CONF_LIMIT_SAMPLES, g_variant_new_uint64(depth)))
            return cli_error("CAPTURE_CONTRACT_ERROR", "DSView changed the requested DSLogic capture settings");
        for (unsigned ch = 0; ch < mode->channels; ++ch)
            if (ds_enable_device_channel_index(ch, TRUE) != SR_OK)
                return cli_error("INVALID_CONFIG", "DSView did not enable the required channel block");

        const char trigger_chars[] = {'X', '0', '1', 'R', 'F', 'C'};
        if (ds_trigger_reset() != SR_OK || ds_trigger_set_mode(SIMPLE_TRIGGER) != SR_OK ||
            ds_trigger_set_pos(request->pretrigger_percent) != SR_OK || ds_trigger_set_en(state.require_trigger) != SR_OK ||
            (state.require_trigger && ds_trigger_probe_set(request->trigger_channel, trigger_chars[request->trigger], 'X') != SR_OK))
            return cli_error("INVALID_CONFIG", "DSView could not configure the requested trigger");
        if (ds_start_collect() != SR_OK) return cli_error("CAPTURE_FAILED", "DSView could not start collection");
        const auto deadline = steady_clock::now() + milliseconds(request->timeout_ms);
        std::unique_lock<std::mutex> lock(state.mutex);
        while (!state.stopped && !state.error && !capture_interrupted() && steady_clock::now() < deadline)
            state.changed.wait_until(lock, std::min(deadline, steady_clock::now() + milliseconds(50)));
        state.timed_out = !state.stopped && steady_clock::now() >= deadline;
    }
    if (capture_interrupted()) return cli_error("CAPTURE_CANCELLED", "Capture cancelled");
    if (state.timed_out) return cli_error("CAPTURE_TIMEOUT", "DSLogic did not finish before the capture deadline");
    if (state.error) return cli_error("CAPTURE_INCOMPLETE", state.error);
    if (!state.ended || !state.stopped || !state.samples.complete() || (state.require_trigger && !state.triggered))
        return cli_error("CAPTURE_INCOMPLETE", "DSLogic timed out or did not return the requested sample window");
    if (!state.close_files()) return cli_error("ARTIFACT_ERROR", "Cannot flush DSLogic channel files");
    std::printf("{\"success\":true,\"backend\":\"dslogic\",\"model\":\"%s\",\"sample_rate_hz\":%" PRIu64
                ",\"requested_samples\":%" PRIu64 ",\"actual_samples\":%" PRIu64 ",\"triggered\":%s"
                ",\"trigger_sample\":%" PRIu64 ",\"data_integrity\":\"COMPLETE\""
                ",\"evidence_source\":\"HARDWARE_CAPTURE\"}\n", model->name, request->rate, request->samples,
                state.samples.written, state.require_trigger ? "true" : "false", state.pre_samples);
    return 0;
}

const CaptureDriver dslogic_driver = {"dslogic", "dslogic-capture", nullptr, detect, nullptr, validate, capture, nullptr};
