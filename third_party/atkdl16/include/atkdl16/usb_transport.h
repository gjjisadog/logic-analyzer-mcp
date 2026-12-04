#pragma once

#include "types.h"
#include "constants.h"
#include <vector>
#include <memory>
#include <functional>
#include <mutex>

// Forward declare libusb structs to avoid exposing libusb.h in public header
struct libusb_context;
struct libusb_device;
struct libusb_device_handle;
struct libusb_transfer;

namespace atkdl16 {

class UsbTransport {
public:
    UsbTransport();
    ~UsbTransport();

    // Prevent copying
    UsbTransport(const UsbTransport&) = delete;
    UsbTransport& operator=(const UsbTransport&) = delete;

    Error open(libusb_device* selected);

    // Close active USB handle
    void close();

    // Check connection status
    bool is_open() const noexcept;

    // Synchronous raw transfer methods
    Error write_bulk(uint8_t endpoint, const uint8_t* data, size_t length, int timeout_ms = DEFAULT_USB_TIMEOUT_MS);
    Error read_bulk(uint8_t endpoint, uint8_t* buffer, size_t length, size_t& actual_length, int timeout_ms = DEFAULT_USB_TIMEOUT_MS);

    // Synchronous framed command transmission (handles padding, CRC32, device conversion)
    Error send_command(CommandCode code, const uint8_t* payload = nullptr, size_t payload_len = 0);

private:
    libusb_device_handle* m_handle{nullptr};
    bool m_is_open{false};
};

} // namespace atkdl16
