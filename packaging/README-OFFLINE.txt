SLogic16U3 MCP — compiled offline package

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

Command-line examples:
  slogic-mcp --version
  slogic-mcp status
  slogic-mcp config --client codex
  slogic-mcp config --client dsh --output slogic.cordis.yml
  slogic-mcp                 (starts MCP stdio; waiting for input is normal)

Windows requires the SLogic device's WinUSB driver; the installer does not replace drivers.
Linux USB permissions: install the following udev rule as an administrator if needed:
  SUBSYSTEM=="usb", ATTR{idVendor}=="359f", ATTR{idProduct}=="3031", MODE="0660", TAG+="uaccess"
Reload udev rules and reconnect the device. Headless deployments need suitable group permissions.
macOS packages have an ad-hoc signature, not Apple notarization. If macOS blocks downloaded
executables, approve the application in System Settings > Privacy & Security.

No SLogic16U3 hardware is connected in the release build environment. Device capture,
maximum throughput and voltage calibration still need hardware verification.
Packages are tested for native startup, relocatability and MCP tool discovery/calls.
For corresponding source, the exact commit and dependency versions, see manifest.json and SOURCE.txt.
Runtime licenses are included in licenses/.
