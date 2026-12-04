#include "atkdl16/usb_transport.h"
#include "atkdl16/protocol.h"
#include "libusb.h"

namespace atkdl16 {

UsbTransport::UsbTransport() = default;

UsbTransport::~UsbTransport() { close(); }

Error UsbTransport::open(libusb_device* selected) {
    int res = libusb_open(selected, &m_handle);
    if (res != LIBUSB_SUCCESS || !m_handle) {
        if (res == LIBUSB_ERROR_ACCESS) {
            return {ErrorCode::DeviceBusy,
                    "Selected ATK device is busy or access is denied",
                    true, "Close ATK-Logic GUI to release the USB interface"};
        }
        return {ErrorCode::UsbOpenFailed,
                "Failed to open USB device: " + std::string(libusb_error_name(res)),
                true, "Check permissions or reconnect device"};
    }

    res = libusb_claim_interface(m_handle, 0);
    if (res != LIBUSB_SUCCESS) {
        libusb_close(m_handle);
        m_handle = nullptr;
        if (res == LIBUSB_ERROR_BUSY || res == LIBUSB_ERROR_ACCESS) {
            return {ErrorCode::DeviceBusy,
                    "Interface 0 is currently claimed by another process (e.g. ATK-Logic GUI)",
                    true, "Close ATK-Logic GUI to release interface"};
        }
        return {ErrorCode::UsbClaimFailed,
                "Failed to claim interface 0: " + std::string(libusb_error_name(res)),
                true, "Verify WinUSB driver configuration"};
    }

    m_is_open = true;
    return Error::ok();
}

void UsbTransport::close() {
    if (m_handle) {
        libusb_release_interface(m_handle, 0);
        libusb_close(m_handle);
        m_handle = nullptr;
    }
    m_is_open = false;
}

bool UsbTransport::is_open() const noexcept {
    return m_is_open && m_handle != nullptr;
}

Error UsbTransport::write_bulk(uint8_t endpoint, const uint8_t* data, size_t length, int timeout_ms) {
    if (!is_open()) {
        return {ErrorCode::DeviceDisconnected, "Device not open", false, "Open device first"};
    }
    int transferred = 0;
    int res = libusb_bulk_transfer(m_handle, endpoint, const_cast<uint8_t*>(data), static_cast<int>(length), &transferred, timeout_ms);
    if (res != LIBUSB_SUCCESS || static_cast<size_t>(transferred) != length) {
        return {ErrorCode::UsbTransferError,
                "Incomplete bulk write: " + std::string(libusb_error_name(res)),
                true, "Retry command or check USB link"};
    }
    return Error::ok();
}

Error UsbTransport::read_bulk(uint8_t endpoint, uint8_t* buffer, size_t length, size_t& actual_length, int timeout_ms) {
    actual_length = 0;
    if (!is_open()) {
        return {ErrorCode::DeviceDisconnected, "Device not open", false, "Open device first"};
    }
    int transferred = 0;
    int res = libusb_bulk_transfer(m_handle, endpoint, buffer, static_cast<int>(length), &transferred, timeout_ms);
    actual_length = (transferred > 0) ? static_cast<size_t>(transferred) : 0;

    if (res == LIBUSB_SUCCESS) {
        return Error::ok();
    }
    if (res == LIBUSB_ERROR_TIMEOUT) {
        return Error::ok(); // Non-fatal timeout, actual_length recorded
    }
    if (res == LIBUSB_ERROR_NO_DEVICE) {
        close();
        return {ErrorCode::DeviceDisconnected, "Device disconnected during read", false, "Reconnect device"};
    }
    return {ErrorCode::UsbTransferError, "Bulk read failed: " + std::string(libusb_error_name(res)), true, "Retry read"};
}

Error UsbTransport::send_command(CommandCode code, const uint8_t* payload, size_t payload_len) {
    auto frame = build_device_frame(code, payload, payload_len);
    return write_bulk(EP_BULK_OUT, frame.data(), frame.size(), 200);
}

} // namespace atkdl16
