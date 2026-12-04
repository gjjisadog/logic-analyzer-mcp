#pragma once
#include <stdint.h>
#include <libusb.h>

#ifdef __cplusplus
extern "C" {
#endif
int atk_matches(uint16_t vendor, uint16_t product);
int atk_run(libusb_device *device, const char *port, unsigned mask, uint64_t rate,
            uint64_t samples, double threshold, const char *trigger, unsigned trigger_ch,
            unsigned pretrigger, unsigned timeout_ms, const char *folder);
int capture_interrupted(void);
int cli_error(const char *code, const char *message);
#ifdef __cplusplus
}
#endif
