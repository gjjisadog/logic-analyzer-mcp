# 第三方来源

本项目采用 GPL-3.0，完整许可证见 LICENSE。各上游文件保留其原有许可声明。

- `third_party/libslogic/*`：逐字复制自 Sipeed 官方
  [libsigrok slogic-dev](https://github.com/sipeed/libsigrok/tree/bf6b346e597d112f48102fe6a7b2318c6d7b49e2/src/hardware/sipeed-slogic-analyzer/slogic)，
  提交 `bf6b346e597d112f48102fe6a7b2318c6d7b49e2`。
  原作者 Shenzhen Sipeed Technology Co., Ltd.；GPL-3.0-or-later。
  保留全部版权头。包含完整模型注册表，但本项目 CLI 只开放 SLogic16U3。
- `slogic_mcp/analysis/*.py`：复制自
  [ATK-Logic-Mcp](https://github.com/gjjisadog/ATK-Logic-Mcp/tree/664d828f8861b7104abf920496c86d89c08bb37b/analysis)，
  提交 `664d828f8861b7104abf920496c86d89c08bb37b`；作者 gjjisadog；GPL-3.0。
  用于每通道 LSB-first 位流分析，不包含 ATK USB 协议。
  `tests/test_analysis_engine.py` 同样从该提交的 `tests/test_analysis.py` 中改编合成波形测试。

- `third_party/atkdl16/` 基于同一 GPL-3.0 项目
  [ATK-Logic-Mcp/core](https://github.com/gjjisadog/ATK-Logic-Mcp/tree/664d828f8861b7104abf920496c86d89c08bb37b/core)，
  提交 `664d828f8861b7104abf920496c86d89c08bb37b`。沿用设备协议、USB 收发、能力与板载缓冲采集。
  本项目适配了按完整 USB 端口打开设备、精确采样深度、取消、触发确认与逐通道位流输出；原生适配入口为 `native/atk.cpp`。

- `third_party/dsview/` 取自 DreamSourceLab [DSView v1.3.2](https://github.com/DreamSourceLab/DSView/tree/03131dd261f08f84262c0172fd051b16cc3bb586) 的 `libsigrok4DSL`、共用日志和 MiniZip 组件，保留各文件原始许可声明。此处仅注册 DSLogic 驱动，限制扫描到所选 U2Pro16 USB 端口，另适配了固件重连轮询、头文件与固件路径、清理返回值。`res/DSLogicU2Pro16.bin` 来自同一版本，`res/DSLogicU2Pro16.fw` 来自参考项目 `DSLogicU2Pro16MCP` 提交 `8f07dbf68003b9e7fa181d997a2d3a33f568fe52` 的 `runtime/res`，固件许可见 `res/license.txt`。原生采集入口为 `native/dslogic.cpp`。

更新后端时应重新核对采样率、通道档位、USB 链路限速、首字节丢弃、
采样格式、触发以及报告语义，并运行 CTest 和 pytest。
