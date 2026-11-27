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

更新后端时应重新核对采样率、通道档位、USB 链路限速、首字节丢弃、
采样格式、触发以及报告语义，并运行 CTest 和 pytest。
