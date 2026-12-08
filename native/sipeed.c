/* GPL-3.0-or-later. Capture adapter for the Sipeed libslogic core. */
#include <inttypes.h>
#include <stdio.h>
#include "driver.h"
#include "slogic.h"

static const uint16_t supported_pids[] = {SLOGIC_PID_16U3};

static const char *detect(uint16_t vendor, uint16_t product)
{
    if (vendor != SLOGIC_VID) return NULL;
    for (size_t i = 0; i < sizeof(supported_pids) / sizeof(supported_pids[0]); ++i)
        if (product == supported_pids[i]) return slogic_model_for_pid(product)->name;
    return NULL;
}

static void core_log(void *user, int level, const char *msg)
{
    (void)user;
    if (level <= SLOGIC_LOG_INFO) fprintf(stderr, "%s\n", msg);
}

static uint64_t rate_cap(const slogic_model *m, int nch, slogic_link link)
{
    uint64_t cap = slogic_link_max_rate(m, nch, link);
#ifdef _WIN32
    uint64_t safe = slogic_max_rate(m, nch) / 2;
    if (cap > safe) cap = safe;
#endif
    return cap;
}

static void describe(libusb_device *device, uint16_t product)
{
    const slogic_model *model = slogic_model_for_pid(product);
    const slogic_link link = slogic_usb_link(device);
    printf(",\"channel_modes\":[");
    for (size_t i = 0; i < model->limit_count; ++i) {
        const int mode = model->limits[i].channels;
        if (i) putchar(',');
        uint64_t limit = rate_cap(model, mode, link);
        printf("{\"channels\":%d,\"channel_range\":[0,%d],\"max_sample_rate_hz\":%" PRIu64
               ",\"sample_rates_hz\":[", mode, mode - 1, limit);
        int first = 1;
        for (size_t j = 0; j < model->rate_count; ++j) {
            if (model->rates[j] > limit) continue;
            printf("%s%" PRIu64, first ? "" : ",", model->rates[j]);
            first = 0;
        }
        printf("]}");
    }
    printf("]");
}

static int accepts(const slogic_model *model, const CaptureRequest *request)
{
    uint64_t channels = request->channels;
    return channels && channels <= (uint64_t)model->physical_channels && request->trigger_channel < channels &&
           request->threshold >= 0 && request->threshold <= 6 &&
           slogic_pick_rate(model, (int)channels, SLOGIC_LINK_SUPER, request->rate, 1);
}

static int validate(const CaptureRequest *request)
{
    for (size_t i = 0; i < sizeof(supported_pids) / sizeof(supported_pids[0]); ++i)
        if (accepts(slogic_model_for_pid(supported_pids[i]), request)) return 0;
    return cli_error("INVALID_CONFIG", "Invalid SLogic channel mode, rate, threshold or trigger");
}

typedef struct {
    FILE *file;
    uint64_t samples;
    int failed;
} output_sink;

static int write_samples(void *user, const uint8_t *samples, size_t n, unsigned unit)
{
    output_sink *sink = user;
    size_t wrote = fwrite(samples, unit, n, sink->file);
    sink->samples += wrote;
    if (wrote != n) { sink->failed = 1; return 1; }
    return 0;
}

static int capture(libusb_context *ctx, libusb_device *selected, const char *port,
                   const CaptureRequest *request)
{
    struct libusb_device_descriptor selected_desc;
    if (libusb_get_device_descriptor(selected, &selected_desc) ||
        !detect(selected_desc.idVendor, selected_desc.idProduct))
        return cli_error("DEVICE_CHANGED", "Selected SLogic device changed");
    const slogic_model *m = slogic_model_for_pid(selected_desc.idProduct);
    if (!accepts(m, request)) return cli_error("INVALID_CONFIG", "Invalid settings for the selected SLogic model");
    const uint64_t nch = request->channels, rate = request->rate, samples = request->samples;
    const unsigned trigger_ch = (unsigned)request->trigger_channel;
    const char *out = request->output;
    const uint8_t match[] = {SLOGIC_TRIG_X, SLOGIC_TRIG_ZERO, SLOGIC_TRIG_ONE,
                             SLOGIC_TRIG_RISING, SLOGIC_TRIG_FALLING, SLOGIC_TRIG_EDGE};
    const uint8_t trigger_kind = match[request->trigger];
    if (rate > rate_cap(m, (int)nch, slogic_usb_link(selected)))
        return cli_error("BANDWIDTH_EXCEEDED", "Reduce rate or use lower-numbered channels; check USB3 link");
    slogic_dev *dev = NULL;
    int ret = slogic_dev_open(ctx, selected, core_log, NULL, &dev);
    if (ret != SLOGIC_OK) return cli_error(ret == SLOGIC_ERR_BUSY ? "DEVICE_BUSY" : "DEVICE_OPEN_FAILED",
        "Close PulseView/other capture tools and check USB permissions/driver");
    char device_serial[256] = "";
    if (selected_desc.iSerialNumber)
        libusb_get_string_descriptor_ascii(slogic_dev_handle(dev), selected_desc.iSerialNumber,
            (unsigned char *)device_serial, sizeof(device_serial) - 1);
    const char *usb_link = slogic_link_name(slogic_dev_link(dev));
    output_sink sink = {0};
    sink.file = fopen(out, "wbx");
    if (!sink.file) { slogic_dev_close(dev); return cli_error("OUTPUT_ERROR", "Cannot create new output file"); }
    slogic_capture_config config = {0};
    config.dev.channel_count = (int)nch;
    config.dev.samplerate_hz = rate;
    config.dev.threshold_v = request->threshold;
    config.limit_samples = samples;
    config.trigger.match[trigger_ch] = (uint8_t)trigger_kind;
    config.pretrigger_samples = samples * request->pretrigger_percent / 100;
    config.max_queue_bytes = 64 * 1024 * 1024;
    config.sink.user = &sink;
    config.sink.data = write_samples;
    slogic_capture *cap = NULL;
    ret = slogic_capture_start(dev, &config, &cap);
    if (ret != SLOGIC_OK) {
        fclose(sink.file); slogic_dev_close(dev);
        return cli_error("CAPTURE_START_FAILED", "Official driver could not start acquisition; see stderr");
    }
    double start = monotonic_ms();
    int timed_out = 0;
    while (slogic_capture_poll(cap, 16, 5) == SLOGIC_CAP_RUNNING) {
        if (!timed_out && monotonic_ms() - start >= request->timeout_ms) {
            timed_out = 1; slogic_capture_stop(cap);
        }
        if (capture_interrupted()) slogic_capture_stop(cap);
    }
    slogic_report report;
    slogic_capture_report(cap, &report);
    slogic_capture_destroy(cap);
    if (fclose(sink.file)) sink.failed = 1;
    slogic_dev_close(dev);
    int ok = report.end == SLOGIC_END_OK && report.samples == samples &&
        sink.samples == samples && !sink.failed && (!trigger_kind || report.triggered);
    const char *code = ok ? "OK" : sink.failed ? "OUTPUT_ERROR" :
        timed_out ? "CAPTURE_TIMEOUT" : capture_interrupted() ? "CAPTURE_INTERRUPTED" : "CAPTURE_INCOMPLETE";
    printf("{\"success\":%s,\"error_code\":", ok ? "true" : "false"); json_string(code);
    printf(",\"end_reason\":"); json_string(report.reason ? report.reason : code);
    printf(",\"device_port\":"); json_string(port);
    printf(",\"device_serial\":"); json_string(device_serial);
    printf(",\"usb_link\":"); json_string(usb_link);
    printf(",\"sample_rate_hz\":%" PRIu64 ",\"channel_mode\":%" PRIu64
        ",\"unitsize\":%u,\"requested_samples\":%" PRIu64
        ",\"actual_samples\":%" PRIu64 ",\"triggered\":%s,\"trigger_sample\":%" PRIu64
        ",\"data_integrity\":\"%s\",\"evidence_source\":\"HARDWARE_CAPTURE\"}\n",
        report.samplerate_hz, (uint64_t)report.nch, slogic_unitsize((int)nch), samples, sink.samples,
        report.triggered ? "true" : "false", report.trig_index, ok ? "COMPLETE" : "INCOMPLETE");
    return ok ? 0 : 1;
}

const CaptureDriver sipeed_driver = {
    .backend = "slogic", .capture_command = "capture", .detect_model = detect,
    .describe = describe, .validate = validate, .capture = capture,
};
