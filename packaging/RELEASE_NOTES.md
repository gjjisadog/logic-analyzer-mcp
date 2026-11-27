本版本提供 SLogic16U3 MCP 编译安装包，内置 Python、分析依赖、原生采集程序及 USB 运行库，无需另装 Python 或编译环境。

- Windows x64：Setup.exe 安装程序，以及带 install.cmd 的 ZIP 便携离线包。
- Linux x64、macOS arm64 / Intel x64：解压后运行 install.sh。
- 安装后在 configs/ 生成 Codex、Claude、Cursor 和 DSH 配置，供接入对应客户端；保留现有客户端配置。
- 独立可执行程序生成的 MCP 配置直接启动自身，不再附加 Python 模块参数。
- 所有安装包均经过当前平台的安装、包含空格/Unicode 路径重定位、原生 CLI 和 9 个 MCP 工具调用验证。

SHA256SUMS.txt 提供所有安装包的校验值。对应源码提交和依赖版本见包内 manifest.json，许可证在 licenses/。

Linux 包基于 Ubuntu 22.04 构建。macOS 包未经过 Apple 公证；如被系统拦截，请在“系统设置 → 隐私与安全性”中批准运行。
Windows 设备仍需 WinUSB 驱动，安装包不会自动更换驱动。构建环境没有连接 SLogic16U3，实机采集及最高带宽仍待验证。
