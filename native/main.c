/* GPL-3.0-or-later. Thin CLI adapter for the unmodified Sipeed libslogic core. */
#include <errno.h>
#include <inttypes.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <libusb.h>
#include "slogic.h"
#include "atk.h"

#define MAX_SAMPLES UINT64_C(32000000)
static volatile sig_atomic_t interrupted;
static void on_signal(int sig) { (void)sig; interrupted = 1; }

static const char *cancel_file;

static double monotonic_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000.0 + ts.tv_nsec / 1000000.0;
}

int capture_interrupted(void)
{
    static double last_check;
    double now = monotonic_ms();
    if (!interrupted && cancel_file && now - last_check >= 50) {
        last_check = now;
        FILE *file = fopen(cancel_file, "rb");
        if (file) { fclose(file); interrupted = 1; }
    }
    return interrupted != 0;
}

static void json_string(const char *s)
{
    putchar('"');
    for (const unsigned char *p = (const unsigned char *)(s ? s : ""); *p; p++) {
        if (*p == '"' || *p == '\\') printf("\\%c", *p);
        else if (*p < 32) printf("\\u%04x", *p);
        else putchar(*p);
    }
    putchar('"');
}

int cli_error(const char *code, const char *message)
{
    printf("{\"success\":false,\"error_code\":"); json_string(code);
    printf(",\"message\":"); json_string(message); puts("}");
    return 1;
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

static int list_devices(libusb_device **list, ssize_t count)
{
    int found = 0;
    printf("{\"success\":true,\"model\":\"SLogic16U3\",\"serial_selection\":true,\"devices\":[");
    for (ssize_t i = 0; i < count; i++) {
        struct libusb_device_descriptor desc;
        if (libusb_get_device_descriptor(list[i], &desc)) continue;
        int atk = atk_matches(desc.idVendor, desc.idProduct);
        if (!atk && (desc.idVendor != SLOGIC_VID || desc.idProduct != SLOGIC_PID_16U3)) continue;
        char port[128] = "", serial[256] = "";
        slogic_port_path(list[i], port, sizeof(port));
        libusb_device_handle *handle = NULL;
        int accessible = libusb_open(list[i], &handle) == 0;
        if (accessible) {
            if (desc.iSerialNumber) libusb_get_string_descriptor_ascii(handle,
                desc.iSerialNumber, (unsigned char *)serial, sizeof(serial) - 1);
            libusb_close(handle);
        }
        slogic_link link = slogic_usb_link(list[i]);
        const slogic_model *m = slogic_model_for_pid(SLOGIC_PID_16U3);
        if (found++) putchar(',');
        printf("{\"port\":"); json_string(port);
        printf(",\"serial\":"); json_string(serial);
        printf(",\"usb_link\":"); json_string(slogic_link_name(link));
        printf(",\"accessible\":%s", accessible ? "true" : "false");
        if (atk) {
            printf(",\"backend\":\"atk\",\"model\":\"ATK-DL16 family\"}");
            continue;
        }
        printf(",\"backend\":\"slogic\",\"model\":\"SLogic16U3\",\"channel_modes\":[");
        for (int mode = 4; mode <= 16; mode *= 2) {
            if (mode != 4) putchar(',');
            printf("{\"channels\":%d,\"max_sample_rate_hz\":%" PRIu64
                ",\"sample_rates_hz\":[", mode, rate_cap(m, mode, link));
            int first = 1;
            for (size_t j = 0; j < m->rate_count; j++) {
                if (m->rates[j] > rate_cap(m, mode, link)) continue;
                printf("%s%" PRIu64, first ? "" : ",", m->rates[j]); first = 0;
            }
            printf("]}");
        }
        printf("]}");
    }
    printf("],\"device_count\":%d,\"connected\":%s,\"readiness_probed\":false}\n",
        found, found ? "true" : "false");
    return 0;
}

static int parse_u64(const char *s, uint64_t *value)
{
    if (!s[0] || s[0] < '0' || s[0] > '9') return 0;
    char *end;
    errno = 0;
    unsigned long long v = strtoull(s, &end, 10);
    if (errno || *end) return 0;
    *value = (uint64_t)v;
    return 1;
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

static int capture(libusb_context *ctx, libusb_device **list, ssize_t count,
                   int argc, char **argv)
{
    int atk = !strcmp(argv[1], "atk-capture") || !strcmp(argv[1], "atk-info");
    int info = !strcmp(argv[1], "atk-info");
    uint64_t nch = 4, rate = 20000000, samples = 200000, timeout = 10000;
    uint64_t trigger_ch = 0, pre_percent = 0;
    double threshold = 1.6;
    const char *out = NULL, *port_wanted = NULL, *serial_wanted = NULL, *trigger = "none";
    for (int i = 2; i < argc; i += 2) {
        if (i + 1 >= argc) return cli_error("INVALID_CONFIG", "Option requires a value");
        const char *opt = argv[i], *v = argv[i + 1];
        uint64_t *number = NULL;
        if (!strcmp(opt, "--channels")) number = &nch;
        else if (!strcmp(opt, "--sample-rate")) number = &rate;
        else if (!strcmp(opt, "--samples")) number = &samples;
        else if (!strcmp(opt, "--timeout-ms")) number = &timeout;
        else if (!strcmp(opt, "--trigger-channel")) number = &trigger_ch;
        else if (!strcmp(opt, "--pretrigger-percent")) number = &pre_percent;
        else if (!strcmp(opt, "--cancel-file")) cancel_file = v;
        else if (!strcmp(opt, "--out")) out = v;
        else if (!strcmp(opt, "--device")) port_wanted = v;
        else if (!strcmp(opt, "--serial")) serial_wanted = v;
        else if (!strcmp(opt, "--trigger")) trigger = v;
        else if (!strcmp(opt, "--threshold")) {
            char *end; threshold = strtod(v, &end);
            if (end == v || *end || !isfinite(threshold))
                return cli_error("INVALID_CONFIG", "Threshold must be finite");
        } else return cli_error("INVALID_CONFIG", "Unknown option");
        if (number && !parse_u64(v, number))
            return cli_error("INVALID_CONFIG", "Expected an unsigned integer");
    }
    const slogic_model *m = slogic_model_for_pid(SLOGIC_PID_16U3);
    if (!info) {
        if (!samples || samples > MAX_SAMPLES || !out || !*out || timeout < 100 || timeout > 300000 ||
            pre_percent > 90 || trigger_ch >= 16 || !rate || rate > 1000000000)
            return cli_error("INVALID_CONFIG", "Invalid output, sample count, rate, trigger or timeout");
        if (atk) {
            if (!nch || nch > 65535 || threshold < -5 || threshold > 5)
                return cli_error("INVALID_CONFIG", "ATK requires a 16-bit channel mask and threshold -5..5 V");
        } else if ((nch != 4 && nch != 8 && nch != 16) || trigger_ch >= nch ||
                   threshold < 0 || threshold > 6 || !slogic_pick_rate(m, (int)nch, SLOGIC_LINK_SUPER, rate, 1)) {
            return cli_error("INVALID_CONFIG", "Invalid SLogic channel mode, rate, threshold or trigger");
        }
    }
    int trigger_kind = 0;
    if (!strcmp(trigger, "rising")) trigger_kind = SLOGIC_TRIG_RISING;
    else if (!strcmp(trigger, "falling")) trigger_kind = SLOGIC_TRIG_FALLING;
    else if (!strcmp(trigger, "high")) trigger_kind = SLOGIC_TRIG_ONE;
    else if (!strcmp(trigger, "low")) trigger_kind = SLOGIC_TRIG_ZERO;
    else if (!strcmp(trigger, "edge")) trigger_kind = SLOGIC_TRIG_EDGE;
    else if (strcmp(trigger, "none")) return cli_error("INVALID_CONFIG", "Unknown trigger");
    if (!trigger_kind && pre_percent)
        return cli_error("INVALID_CONFIG", "Pretrigger requires a trigger");
    libusb_device *selected = NULL;
    int matches = 0;
    for (ssize_t i = 0; i < count; i++) {
        struct libusb_device_descriptor desc;
        char port[128] = "";
        if (libusb_get_device_descriptor(list[i], &desc)) continue;
        if (atk ? !atk_matches(desc.idVendor, desc.idProduct) :
            (desc.idVendor != SLOGIC_VID || desc.idProduct != SLOGIC_PID_16U3)) continue;
        slogic_port_path(list[i], port, sizeof(port));
        if (port_wanted && strcmp(port, port_wanted)) continue;
        selected = list[i]; matches++;
    }
    if (!matches) return cli_error("DEVICE_NOT_FOUND", "No matching analyzer on the requested port");
    if (matches > 1) return cli_error("AMBIGUOUS_DEVICE", "Select a port from status with --device");
    if (serial_wanted) {
        char serial[256] = "";
        struct libusb_device_descriptor desc;
        libusb_device_handle *handle = NULL;
        if (libusb_get_device_descriptor(selected, &desc) || !desc.iSerialNumber ||
            libusb_open(selected, &handle))
            return cli_error("DEVICE_OPEN_FAILED", "Cannot verify the selected device serial number");
        int n = libusb_get_string_descriptor_ascii(handle, desc.iSerialNumber,
            (unsigned char *)serial, sizeof(serial) - 1);
        libusb_close(handle);
        if (n < 0 || strcmp(serial_wanted, serial))
            return cli_error("DEVICE_CHANGED", "Device serial changed after discovery");
    }
    if (atk) {
        char port[128] = "";
        slogic_port_path(selected, port, sizeof(port));
        return atk_run(selected, port, (unsigned)nch, rate, samples, threshold, trigger,
                       (unsigned)trigger_ch, (unsigned)pre_percent, (unsigned)timeout, info ? NULL : out);
    }
    if (rate > rate_cap(m, (int)nch, slogic_usb_link(selected)))
        return cli_error("BANDWIDTH_EXCEEDED", "Reduce rate or use lower-numbered channels; check USB3 link");
    slogic_dev *dev = NULL;
    int ret = slogic_dev_open(ctx, selected, core_log, NULL, &dev);
    if (ret != SLOGIC_OK) return cli_error(ret == SLOGIC_ERR_BUSY ? "DEVICE_BUSY" : "DEVICE_OPEN_FAILED",
        "Close PulseView/other capture tools and check USB permissions/driver");
    char device_port[128] = "", device_serial[256] = "";
    slogic_port_path(selected, device_port, sizeof(device_port));
    struct libusb_device_descriptor selected_desc;
    if (!libusb_get_device_descriptor(selected, &selected_desc) && selected_desc.iSerialNumber)
        libusb_get_string_descriptor_ascii(slogic_dev_handle(dev), selected_desc.iSerialNumber,
            (unsigned char *)device_serial, sizeof(device_serial) - 1);
    const char *usb_link = slogic_link_name(slogic_dev_link(dev));
    output_sink sink = {0};
    sink.file = fopen(out, "wbx");
    if (!sink.file) { slogic_dev_close(dev); return cli_error("OUTPUT_ERROR", "Cannot create new output file"); }
    slogic_capture_config config = {0};
    config.dev.channel_count = (int)nch;
    config.dev.samplerate_hz = rate;
    config.dev.threshold_v = threshold;
    config.limit_samples = samples;
    config.trigger.match[trigger_ch] = (uint8_t)trigger_kind;
    config.pretrigger_samples = samples * pre_percent / 100;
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
        if (!timed_out && monotonic_ms() - start >= timeout) {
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
        timed_out ? "CAPTURE_TIMEOUT" : interrupted ? "CAPTURE_INTERRUPTED" : "CAPTURE_INCOMPLETE";
    printf("{\"success\":%s,\"error_code\":", ok ? "true" : "false"); json_string(code);
    printf(",\"end_reason\":"); json_string(report.reason ? report.reason : code);
    printf(",\"device_port\":"); json_string(device_port);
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

int main(int argc, char **argv)
{
    if (argc < 2 || (strcmp(argv[1], "status") && strcmp(argv[1], "capture") &&
                     strcmp(argv[1], "atk-info") && strcmp(argv[1], "atk-capture")))
        return cli_error("USAGE", "slogic-cli status | capture --out FILE [options]");
    signal(SIGINT, on_signal); signal(SIGTERM, on_signal);
    libusb_context *ctx = NULL;
    if (libusb_init(&ctx)) return cli_error("USB_INIT_FAILED", "Cannot initialize libusb");
    libusb_device **list = NULL;
    ssize_t count = libusb_get_device_list(ctx, &list);
    if (count < 0) { libusb_exit(ctx); return cli_error("USB_ENUM_FAILED", "Cannot enumerate USB devices"); }
    int result = !strcmp(argv[1], "status") ? list_devices(list, count) : capture(ctx, list, count, argc, argv);
    libusb_free_device_list(list, 1); libusb_exit(ctx);
    return result;
}
