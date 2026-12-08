Logic Analyzer MCP (SLogic16U3, ATK-DL16, DL16 Plus and DSLogic U2Pro16) — compiled offline package

Python, analysis dependencies, native capture CLI and USB runtime libraries are included.
No Python installation, package downloads or compiler are needed on the target computer.

Windows: run the Setup.exe, or extract the ZIP and double-click install.cmd.
Default installation: %LOCALAPPDATA%\SLogic16U3MCP (no administrator privileges).
Linux/macOS: extract the archive, then run ./install.sh
Default installation: ~/.local/share/slogic-mcp
An optional first argument to install.sh sets a different destination.
Portable use: keep the entire extracted directory together and run slogic-mcp directly.

Installation generates configs/ with Codex TOML, Claude/Cursor JSON and a DSH Cordis overlay.
Merge the appropriate file into your MCP client's configuration and restart the client.
DSH: dsh web --patch <installation>/configs/dsh.cordis.yml
Existing client profiles are not edited by the installer.
If you move the installation, rerun generate-config.sh or generate-config.ps1.

Open the .sr returned by logic_view_waveform in PulseView with its sibling .pvs
to see AI-marked points, ranges and the initial focus. Copy both files to share a view.
To launch locally, use launch=true and install PulseView on the server desktop.
Set PULSEVIEW_BIN in the MCP environment if the executable is outside PATH.

Protocol workflows accept hardware capture IDs and imported .sr recordings.
Use logic_search_events, logic_compare_captures and logic_assert_events for UART/I2C/SPI.
Use logic_channel_activity and logic_uart_baud_candidates to inspect unknown signals.
Use logic_decode_link for fixed-length UART frames with a configurable trailing CRC.
For additional protocol decoders, install sigrok-cli with libsigrokdecode and set SIGROK_CLI
to its absolute executable path in the MCP service environment. Query logic_decoders for pins
and options, then run logic_decode_external on a capture ID.

Command-line examples:
  slogic-mcp --version
  slogic-mcp status
  slogic-mcp decode-uart "capture.sr" --channel 0 --baud-rate 115200
  slogic-mcp decode-i2c "capture.sr" --scl 0 --sda 1
  slogic-mcp decode-spi "capture.sr" --clk 0 --mosi 1 --mode 0
  slogic-mcp decode-can "capture.sr" --channel 0 --bitrate 500000   (requires sigrok-cli)
  slogic-mcp decode-1wire "capture.sr" --channel 0                (requires sigrok-cli)
  slogic-mcp decode-link --help
  slogic-mcp config --client codex
  slogic-mcp config --client dsh --output slogic.cordis.yml
  slogic-mcp                 (starts MCP stdio; waiting for input is normal)

Windows requires the analyzer's WinUSB driver; the installer does not replace drivers.
Linux USB permissions: install the following udev rule as an administrator if needed:
  SUBSYSTEM=="usb", ATTR{idVendor}=="359f", ATTR{idProduct}=="3031", MODE="0660", TAG+="uaccess"
  SUBSYSTEM=="usb", ATTR{idVendor}=="1a86", ATTR{idProduct}=="ffcc", MODE="0660", TAG+="uaccess"
  SUBSYSTEM=="usb", ATTR{idVendor}=="2a0e", ATTR{idProduct}=="002d", MODE="0660", TAG+="uaccess"
Reload udev rules and reconnect the device. Headless deployments need suitable group permissions.
macOS packages have an ad-hoc signature, not Apple notarization. If macOS blocks downloaded
executables, approve the application in System Settings > Privacy & Security.

No analyzer hardware is connected in the release build environment. Device capture,
maximum throughput and voltage calibration still need hardware verification.
Packages are tested for native startup, relocatability and MCP tool discovery/calls.
For corresponding source, the exact commit and dependency versions, see manifest.json and SOURCE.txt.
Runtime licenses are included in licenses/.
