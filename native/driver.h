#pragma once

#include <libusb.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    TRIGGER_NONE, TRIGGER_LOW, TRIGGER_HIGH, TRIGGER_RISING, TRIGGER_FALLING, TRIGGER_EDGE,
} CaptureTrigger;

typedef struct {
    const char *executable;
    const char *output;
    uint64_t channels;  /* Encoding is defined by the driver command. */
    uint64_t rate, samples, timeout_ms, trigger_channel, pretrigger_percent;
    double threshold;
    CaptureTrigger trigger;
} CaptureRequest;

typedef struct {
    const char *backend;
    const char *capture_command;
    const char *probe_command;
    const char *(*detect_model)(uint16_t vendor, uint16_t product);
    void (*describe)(libusb_device *device, uint16_t product);
    int (*validate)(const CaptureRequest *request);
    int (*capture)(libusb_context *ctx, libusb_device *device, const char *port, const CaptureRequest *request);
    int (*probe)(libusb_device *device);
} CaptureDriver;

extern const CaptureDriver sipeed_driver;
extern const CaptureDriver atk_driver;
extern const CaptureDriver dslogic_driver;

int cli_error(const char *code, const char *message);
void json_string(const char *value);
int capture_interrupted(void);
double monotonic_ms(void);

#ifdef __cplusplus
}
#endif
