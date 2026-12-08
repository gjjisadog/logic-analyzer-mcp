Logic Analyzer MCP v0.5.0 支持 Sipeed SLogic16U3、正点原子 ATK-DL16 / DL16 Plus 和 DreamSourceLab DSLogic U2Pro16。

- 新增 DSLogic U2Pro16 的 USB 发现、板载缓冲采集、硬件触发及预触发。CH0–CH7 可配置最高 1 GS/s，使用 CH8–CH15 时最高 500 MS/s。DSLogic 固件随包提供。
- 型号目录统一声明通道、采样率、阈值和触发能力。原生驱动负责 USB 识别及采集，各型号共享任务管理、样本校验、归档和分析。
- 仓库更名为 `gjjisadog/logic-analyzer-mcp`。升级后继续使用 `slogic-mcp` 命令、已有 MCP 配置和历史采集记录。

Windows x64 提供 Setup.exe 和 ZIP 便携包。Linux x64、macOS Apple Silicon 和 Intel 提供可离线安装的 `.tar.gz`。各包内置 Python、分析依赖、原生采集程序和 USB 运行库。`configs/` 包含 Codex、Claude、Cursor 和 DSH 配置。

`SHA256SUMS.txt` 提供安装包校验值。对应源码提交和依赖版本见包内 `manifest.json`。

Windows 设备需使用 WinUSB 驱动。Linux 包基于 Ubuntu 22.04 构建。macOS 包使用 ad-hoc 签名，遇到系统拦截时可在“系统设置 → 隐私与安全性”中批准运行。DSLogic 的实机采集、触发位置和最高带宽待台架验证。
