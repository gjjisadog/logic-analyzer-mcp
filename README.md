# SLogic16U3 MCP

参考 [ATK-Logic-Mcp](https://github.com/gjjisadog/ATK-Logic-Mcp) 的无界面采集和波形分析方式，
为 **Sipeed SLogic16U3** 提供 MCP 工具。使用 Sipeed 官方 USB 核心，采集不依赖 PulseView，
PWM、死区和协议分析复用 ATK 的分析引擎。支持标准 MCP stdio，可连接 Codex、Claude、Cursor 和 DeepSeek Harness（DSH）。

当前版本 `0.1.1`，提供内置 Python 和 USB 运行库的编译安装包。
发布流程在各平台检查原生程序、安装、路径重定位、客户端配置和 MCP stdio 调用。
构建环境未连接 SLogic16U3，真实采样、最高带宽、阈值精度和断开恢复尚未验证。

## 编译安装包

从 [GitHub Releases](https://github.com/gjjisadog/slogic-mcp/releases/latest) 下载对应平台文件，
无需安装 Python、pip、CMake 或其他编译工具。

| 平台 | 文件 | 安装方式 |
| --- | --- | --- |
| Windows x64 | `Windows-x64-Setup-*.exe` | 双击安装，默认安装到 `%LOCALAPPDATA%\SLogic16U3MCP` |
| Windows x64 便携版 | `windows-x64-*.zip` | 完整解压后双击 `install.cmd`，也可直接运行其中的程序 |
| Linux x64 | `linux-x64-*.tar.gz` | 解压后运行 `./install.sh` |
| macOS Apple Silicon | `macos-arm64-*.tar.gz` | 解压后运行 `./install.sh` |
| macOS Intel | `macos-x64-*.tar.gz` | 解压后运行 `./install.sh` |

Linux/macOS 默认安装到 `~/.local/share/slogic-mcp`，可用 `./install.sh /目标目录` 指定路径。
Linux 包基于 Ubuntu 22.04。macOS 包未经过 Apple 公证，如被系统拦截，请在“隐私与安全性”中批准运行。
Windows 设备仍需 WinUSB 驱动；Linux 可能需要下文中的 udev 权限规则。

安装会在安装目录的 `configs/` 下生成 Codex、Claude、Cursor 和 DSH 配置，保留客户端原有配置文件。
将对应片段合并到 MCP 客户端配置后重启；DSH 可直接运行 `dsh web --patch <安装目录>/configs/dsh.cordis.yml`。
移动安装目录后，重新运行其中的 `generate-config.ps1` 或 `generate-config.sh` 更新绝对路径。
压缩包内的 `_internal/` 必须与主程序一起保留，不能仅复制单个可执行文件。

`SHA256SUMS.txt` 提供校验值；包内 `manifest.json` 记录源码提交与依赖版本，`licenses/` 保存运行库许可证。
构建脚本为 `packaging/build_release.py`，GitHub Actions 仅在所有平台验证通过后发布安装包。

## 工具

| 工具 | 用途 |
| --- | --- |
| `logic_capabilities` | 离线查询采样率、通道模式、触发和容量限制 |
| `logic_status` | 查询设备、USB 端口、序列号及实际链路允许的采样率 |
| `logic_capture` | 选择物理通道、采样率、阈值和软件触发并保存采样 |
| `logic_inspect` | 查看电平跳变及采样点时间戳 |
| `logic_measure_pwm` | PWM 频率、占空比、抖动及异常脉冲 |
| `logic_measure_pair` | 两路有效高电平 PWM 的死区及同时为高的重叠 |
| `logic_measure_three_phase` | 三相 PWM 的频率和占空比对称性 |
| `logic_decode` | UART 8N1、I2C、SPI 四种模式解码 |
| `logic_assert` | 根据完整采样检查频率、占空比、抖动、无重叠及最小死区 |

参数错误、设备缺失、忙、超时和不完整采集均返回 `success: false` 与 `error_code`。
分析成功仅表示完成计算，测量是否有效应查看 `measurement.valid`，断言是否通过应查看 `passed`。

## 通道与采样率

| 硬件模式 | 可使用的物理通道 | USB3 最高采样率 | Windows 保守上限 |
| --- | --- | --- | --- |
| 4 路 | CH0–CH3 | 800 MHz | 400 MHz |
| 8 路 | CH0–CH7 | 400 MHz | 200 MHz |
| 16 路 | CH0–CH15 | 200 MHz | 100 MHz |

**按最高通道编号选档，而非所选通道数量。** `[0, 3]` 使用 4 路模式，`[0, 7]` 使用 8 路模式，
单独 `[15]` 也需要 16 路模式。工具只保存所选通道的位文件，硬件仍采集对应完整档位。
需用更高采样率时，Agent 会得到降低通道编号范围的建议；不会擅自丢弃通道或降采样率。

支持离散采样率（MHz）：`5, 8, 10, 16, 20, 25, 32, 40, 50, 80, 100, 160, 200, 400, 800`，
再受模式、平台和 USB 链路限制。USB2 的上限更低，以 `logic_status` 输出为准。
Windows 根据官方说明采用半带宽限制，避免请求 Windows 原生 USB 栈难以稳定支撑的 400 MB/s。
这些规格来自[官方产品介绍](https://en.wiki.sipeed.com/hardware/en/logic_analyzer/slogic16u3/Introduction.html)
和固定版本的[官方驱动模型](https://github.com/sipeed/libsigrok/blob/bf6b346e597d112f48102fe6a7b2318c6d7b49e2/src/hardware/sipeed-slogic-analyzer/slogic/slogic16u3.c)。

只有流式采集，无 ATK 式板载缓冲模式。触发在主机软件中执行：`none/rising/falling/high/low/edge`；
触发通道必须在所选通道中，预触发比例 `0..90%`。阈值 `0..6 V`，步长 `0.1 V`。
默认采集 CH0/CH1、20 MHz、10 ms、1.6 V、立即开始。
单次上限 **3200 万采样点**，防止无界采集占满内存和磁盘；采集点数按时长向上取整。
`timeout_ms` 覆盖软件触发等待及数据采集，必须长于采样时长，范围 `100..300000`。

## 源码安装

需要 Python 3.10+、CMake 3.20+、pkg-config、libusb 1.0.24+ 和 GCC/Clang。
依赖源码随仓库提供，无需额外拉取 ATK 或 Sipeed 仓库。

先克隆本项目，再按对应系统安装：

```bash
git clone https://github.com/gjjisadog/slogic-mcp.git
cd slogic-mcp
```

### macOS

```bash
brew install cmake pkg-config libusb
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --parallel
.venv/bin/python -m slogic_mcp status
```

### Linux（Debian/Ubuntu）

```bash
sudo apt install build-essential cmake pkg-config libusb-1.0-0-dev python3-venv
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --parallel
.venv/bin/python -m slogic_mcp status
```

若设备可见但没有访问权限，将下列规则保存到 `/etc/udev/rules.d/99-slogic16u3.rules`，
执行 `sudo udevadm control --reload-rules` 后重新插拔设备：

```text
SUBSYSTEM=="usb", ATTR{idVendor}=="359f", ATTR{idProduct}=="3031", MODE="0660", TAG+="uaccess"
```

规则适用于有本地登录会话的桌面 Linux；无头系统应由管理员按部署用户配置设备权限。

### Windows

官方核心使用 pthread 和 GCC/Clang 原子操作，**请用 MSYS2 UCRT64 / MinGW，不支持直接用 MSVC 编译**。
在 MSYS2 UCRT64 终端安装编译依赖：

```bash
pacman -S --needed mingw-w64-ucrt-x86_64-toolchain mingw-w64-ucrt-x86_64-cmake \
  mingw-w64-ucrt-x86_64-ninja mingw-w64-ucrt-x86_64-pkgconf mingw-w64-ucrt-x86_64-libusb
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build --parallel
```

再在 Windows PowerShell 中安装 Python 包并查询设备：

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
# 运行时需要 MSYS2 UCRT64 的 libusb 和 winpthreads DLL。
$env:PATH = "C:\msys64\ucrt64\bin;$env:PATH"
.\.venv\Scripts\python.exe -m slogic_mcp status
```

设备应处于应用固件模式并使用 WinUSB 驱动。采集前关闭 PulseView 等占用设备的程序。
MCP 客户端启动环境也必须能找到 libusb/winpthreads DLL（PATH 或放在 slogic-cli.exe 旁）。
本项目不自动更换 USB 驱动，不提供固件刷写功能。

## 接入 MCP 客户端

在源码目录安装 Python 包并编译成功后，生成配置：

```bash
.venv/bin/python -m slogic_mcp config --client codex
.venv/bin/python -m slogic_mcp config --client claude
.venv/bin/python -m slogic_mcp config --client cursor
```

Windows 把 `.venv/bin/python` 换成 `.venv\Scripts\python.exe`。
命令输出当前虚拟环境 Python 和原生 CLI 的绝对路径，复制到客户端配置即可；不会修改已有配置。
若之后移动项目，应重新生成配置。

Codex 使用输出的 TOML；Claude/Cursor 使用输出的 `mcpServers` JSON。
配置里的 `tool_timeout_sec = 330` 为最长 300 秒采集和清理保留时间。
其他客户端如使用长时间触发等待，也需调整相应工具调用超时。

### DeepSeek Harness（DSH）

```bash
.venv/bin/python -m slogic_mcp config --client dsh > slogic.cordis.yml
dsh web --patch ./slogic.cordis.yml
```

输出为 JSON 格式的合法 YAML，可作为 Cordis overlay 加载。
使用 `@deepseek-ai/dsh-mcp-client`，工具前缀为 `mcp__slogic16u3__`。
已使用官方 DSH `0.2.2-rc.5` 验证 overlay 加载和 MCP 桥接工具注册。
DSH 工具调用超时设置为 330 秒；未运行完整的交互式 Agent 实机采集。

### 环境变量

| 变量 | 说明 |
| --- | --- |
| `SLOGIC_CLI` | 原生 slogic-cli 的绝对路径；显式路径错误时直接报错 |
| `SLOGIC_DATA_DIR` | 采样目录，默认 `~/.slogic-mcp/captures` |

CLI 默认查找顺序：显式路径 → 包内 `bin/` → 源码 `build/`、`build/Release/` → PATH。
常规 `pip install` 只安装 Python 部分；原生程序需要在目标平台构建，再用 `SLOGIC_CLI` 指定。
源码 `pip install -e .` 可自动找到当前目录的 `build/slogic-cli`。

## 使用示例

可以直接让 Agent：“采集 CH0 和 CH1，20 MHz、10 ms，检查 PWM 是否在 20 kHz ±1% 内。”

对应调用示例：

```json
{"channels":[0,1],"sample_rate_hz":20000000,"duration_ms":10,"threshold_v":1.6}
```

若要高采样率：“用 800 MHz，只采 CH0 和 CH3，持续 1 ms，以 CH0 上升沿触发。”

```json
{"channels":[0,3],"sample_rate_hz":800000000,"duration_ms":1,
 "trigger":"rising","trigger_channel":0,"pretrigger_percent":10,"timeout_ms":10000}
```

Windows 需要将上述采样率改为不超过 400 MHz。
工具返回 `capture_id`，可传入 `logic_measure_pwm`、`logic_measure_pair` 或 `logic_decode`。
多设备时先调用 `logic_status`，再用 `device` 指定如 `usb/1-2` 的端口。

分析工具默认处理前 100 万采样点，返回 `analysis_samples` 和 `analysis_truncated`。
需要全部分析时传 `max_samples: null`；大窗口尤其包含大量 PWM 周期时耗时会增加。
`logic_assert` 始终处理完整采样，不接受用局部窗口代表全程通过。

```json
{"capture_id":"上一步返回的32位ID","channel":0,
 "freq_min_hz":19800,"freq_max_hz":20200,"duty_min":0.45,"duty_max":0.55,
 "no_overlap_with_channel":1,"min_deadtime_ns":200}
```

占空比使用 `0..1`；死区单位 ns。互补分析假定两个输入均为有效高电平。
采样分辨率限制可观测的时间精度；通过只适用于所记录时间段。

## 数据格式与完整性

每次采集使用独立 ID：

```text
<SLOGIC_DATA_DIR>/<capture_id>/
  samples.raw       # 官方核心输出：4/8路每样本1字节，16路每样本2字节，小端
  ch00.bits         # 所选物理通道，LSB-first，每8个采样点打包成1字节
  ch01.bits
  meta.json         # 真实采样率、精确样本数、通道、软件触发和各通道SHA-256
```

仅当驱动报告正常结束、样本数准确、触发满足且文件长度吻合，才生成 `meta.json`。
失败保留 `failure.json` 和已有部分数据供排查，不允许作为有效测量输入。
加载时检查元数据、长度和哈希，所有分析排除最后字节的补齐位；不会补零凑齐样本。
SHA-256 用于检测意外损坏，不是对本地可修改文件的签名认证。

## 验证

```bash
ctest --test-dir build --output-on-failure
.venv/bin/python -m pytest -q
```

CTest 检查官方核心的通道/采样率限制、首4字节丢弃、4路打包、16路跨块以及预触发。
pytest 检查参数边界、进程失败/超时、互斥、精确样本数、通道拆分、数据损坏、
PWM/互补/三相/UART/I2C/SPI 合成波形及完整 MCP 初始化、工具发现、采集和分析链路。
模拟 CLI 明确只用于测试，不能代替实机验收。

接上设备后的[实机验收步骤](docs/hardware-validation.md)覆盖阈值、触发、通道映射和最高带宽。
第三方版本与许可证见 [THIRD_PARTY.md](THIRD_PARTY.md)。
