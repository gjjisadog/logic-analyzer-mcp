/* GPL-3.0-or-later. Common USB discovery and capture command dispatcher. */
#include <errno.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <libusb.h>
#include "slogic.h"
#include "driver.h"

#define MAX_SAMPLES UINT64_C(32000000)
static volatile sig_atomic_t interrupted;
static void on_signal(int sig) { (void)sig; interrupted = 1; }

static const char *cancel_file;

double monotonic_ms(void)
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

void json_string(const char *s)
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

static const CaptureDriver *const drivers[] = {&sipeed_driver, &atk_driver, &dslogic_driver};
#define DRIVER_COUNT (sizeof(drivers) / sizeof(drivers[0]))

static int list_devices(libusb_device **list, ssize_t count)
{
    int found = 0;
    // Keep the legacy top-level model field. Each USB device carries its own model below.
    printf("{\"success\":true,\"model\":\"SLogic16U3\",\"serial_selection\":true,\"devices\":[");
    for (ssize_t i = 0; i < count; i++) {
        struct libusb_device_descriptor desc;
        if (libusb_get_device_descriptor(list[i], &desc)) continue;
        const CaptureDriver *driver = NULL;
        const char *model = NULL;
        for (size_t j = 0; j < DRIVER_COUNT; ++j) {
            driver = drivers[j];
            model = driver->detect_model(desc.idVendor, desc.idProduct);
            if (model) break;
        }
        if (!model) continue;
        char port[128] = "", serial[256] = "";
        slogic_port_path(list[i], port, sizeof(port));
        libusb_device_handle *handle = NULL;
        int accessible = libusb_open(list[i], &handle) == 0;
        if (accessible) {
            if (desc.iSerialNumber) libusb_get_string_descriptor_ascii(handle,
                desc.iSerialNumber, (unsigned char *)serial, sizeof(serial) - 1);
            libusb_close(handle);
        }
        if (found++) putchar(',');
        printf("{\"port\":"); json_string(port);
        printf(",\"serial\":"); json_string(serial);
        printf(",\"usb_link\":"); json_string(slogic_link_name(slogic_usb_link(list[i])));
        printf(",\"accessible\":%s", accessible ? "true" : "false");
        printf(",\"backend\":"); json_string(driver->backend);
        printf(",\"model\":"); json_string(model);
        if (driver->describe) driver->describe(list[i], desc.idProduct);
        putchar('}');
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

static int capture(libusb_context *ctx, libusb_device **list, ssize_t count,
                   const CaptureDriver *driver, int probe, int argc, char **argv)
{
    CaptureRequest request = {.executable = argv[0], .channels = 4, .rate = 20000000,
                              .samples = 200000, .timeout_ms = 10000, .threshold = 1.6};
    const char *port_wanted = NULL, *serial_wanted = NULL, *trigger = "none";
    for (int i = 2; i < argc; i += 2) {
        if (i + 1 >= argc) return cli_error("INVALID_CONFIG", "Option requires a value");
        const char *opt = argv[i], *v = argv[i + 1];
        uint64_t *number = NULL;
        if (!strcmp(opt, "--channels")) number = &request.channels;
        else if (!strcmp(opt, "--sample-rate")) number = &request.rate;
        else if (!strcmp(opt, "--samples")) number = &request.samples;
        else if (!strcmp(opt, "--timeout-ms")) number = &request.timeout_ms;
        else if (!strcmp(opt, "--trigger-channel")) number = &request.trigger_channel;
        else if (!strcmp(opt, "--pretrigger-percent")) number = &request.pretrigger_percent;
        else if (!strcmp(opt, "--cancel-file")) cancel_file = v;
        else if (!strcmp(opt, "--out")) request.output = v;
        else if (!strcmp(opt, "--device")) port_wanted = v;
        else if (!strcmp(opt, "--serial")) serial_wanted = v;
        else if (!strcmp(opt, "--trigger")) trigger = v;
        else if (!strcmp(opt, "--threshold")) {
            char *end;
            request.threshold = strtod(v, &end);
            if (end == v || *end || !isfinite(request.threshold))
                return cli_error("INVALID_CONFIG", "Threshold must be finite");
        } else return cli_error("INVALID_CONFIG", "Unknown option");
        if (number && !parse_u64(v, number))
            return cli_error("INVALID_CONFIG", "Expected an unsigned integer");
    }
    if (!probe && (!request.samples || request.samples > MAX_SAMPLES || !request.output || !*request.output ||
        request.timeout_ms < 100 || request.timeout_ms > 300000 || request.pretrigger_percent > 90 ||
        request.trigger_channel >= 16 || !request.rate || request.rate > UINT64_C(10000000000)))
        return cli_error("INVALID_CONFIG", "Invalid output, sample count, rate, trigger or timeout");
    const char *const triggers[] = {"none", "low", "high", "rising", "falling", "edge"};
    size_t trigger_index = 0;
    while (trigger_index < sizeof(triggers) / sizeof(triggers[0]) && strcmp(triggers[trigger_index], trigger))
        ++trigger_index;
    if (trigger_index == sizeof(triggers) / sizeof(triggers[0]))
        return cli_error("INVALID_CONFIG", "Unknown trigger");
    request.trigger = (CaptureTrigger)trigger_index;
    if (request.trigger == TRIGGER_NONE && request.pretrigger_percent)
        return cli_error("INVALID_CONFIG", "Pretrigger requires a trigger");
    if (!probe && driver->validate) {
        int status = driver->validate(&request);
        if (status) return status;
    }

    libusb_device *selected = NULL;
    char selected_port[128] = "";
    int matches = 0;
    for (ssize_t i = 0; i < count; i++) {
        struct libusb_device_descriptor desc;
        char port[128] = "";
        if (libusb_get_device_descriptor(list[i], &desc) || !driver->detect_model(desc.idVendor, desc.idProduct))
            continue;
        slogic_port_path(list[i], port, sizeof(port));
        if (port_wanted && strcmp(port, port_wanted)) continue;
        memcpy(selected_port, port, sizeof(port));
        selected = list[i];
        matches++;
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
    return probe ? driver->probe(selected) : driver->capture(ctx, selected, selected_port, &request);
}

int main(int argc, char **argv)
{
    if (argc < 2) return cli_error("USAGE", "slogic-cli status | capture --out FILE [options]");
    const CaptureDriver *driver = NULL;
    int status_command = !strcmp(argv[1], "status"), probe = 0;
    if (!status_command) {
        for (size_t i = 0; i < DRIVER_COUNT; ++i) {
            const CaptureDriver *candidate = drivers[i];
            probe = candidate->probe_command && !strcmp(argv[1], candidate->probe_command);
            if (probe || !strcmp(argv[1], candidate->capture_command)) {
                driver = candidate;
                break;
            }
        }
        if (!driver) return cli_error("USAGE", "Unknown capture command; use status to list analyzers");
    }
    signal(SIGINT, on_signal); signal(SIGTERM, on_signal);
    libusb_context *ctx = NULL;
    if (libusb_init(&ctx)) return cli_error("USB_INIT_FAILED", "Cannot initialize libusb");
    libusb_device **list = NULL;
    ssize_t count = libusb_get_device_list(ctx, &list);
    if (count < 0) { libusb_exit(ctx); return cli_error("USB_ENUM_FAILED", "Cannot enumerate USB devices"); }
    int result = status_command ? list_devices(list, count) : capture(ctx, list, count, driver, probe, argc, argv);
    libusb_free_device_list(list, 1); libusb_exit(ctx);
    return result;
}
