本版本提供 支持 SLogic16U3、ATK-DL16 和 DL16 Plus 的 MCP 编译安装包，内置 Python、分析依赖、原生采集程序及 USB 运行库，无需另装 Python 或编译环境。

- Windows x64：Setup.exe 安装程序，以及带 install.cmd 的 ZIP 便携离线包。
- Linux x64、macOS arm64 / Intel x64：解压后运行 install.sh。
- 安装后在 configs/ 生成 Codex、Claude、Cursor 和 DSH 配置，供接入对应客户端；保留现有客户端配置。
- 独立可执行程序生成的 MCP 配置直接启动自身，不再附加 Python 模块参数。
- 新增按型号、序列号或端口选机，后台采集状态与取消，以及 .sr 导入导出。两种品牌共享测量和完整采样断言。
- 新增协议字段搜索与波形定位、双记录比对、复位窗口断言、通道活动概览和 UART 波特率候选。可通过本机 sigrok-cli 查询和运行其他协议解码器。
- 新增从 `.sr` 抓包快速解码 UART、I²C、SPI、CAN 和 1-Wire 的命令。固定长度 UART 帧可按指定帧长、字节序和算法校验 CRC。CAN 和 1-Wire 需要本机 `sigrok-cli`。

- 波形搜索命中、采集差异和协议断言可以导出到 PulseView，打开同名 .sr/.pvs 即可查看时刻、区间和游标。

SHA256SUMS.txt 提供所有安装包的校验值。对应源码提交和依赖版本见包内 manifest.json，许可证在 licenses/。

Linux 包基于 Ubuntu 22.04 构建。macOS 包未经过 Apple 公证；如被系统拦截，请在“系统设置 → 隐私与安全性”中批准运行。
Windows 设备仍需 WinUSB 驱动，安装包不会自动更换驱动。构建环境没有连接分析仪，实机采集及最高带宽仍待验证。
