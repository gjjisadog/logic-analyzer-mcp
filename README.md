# Logic Analyzer MCP 多品牌逻辑分析仪

同一个 MCP 服务支持 **Sipeed SLogic16U3**、**正点原子 ATK-DL16 / DL16 Plus** 和 **DreamSourceLab DSLogic U2Pro16**。通过 USB 无界面采集，使用同一套工具进行 PWM、互补死区、三相分析及 UART/I²C/SPI 解码。支持 Codex、Claude、Cursor 和 DeepSeek Harness（DSH），已有客户端配置可继续使用。

`v0.5.0` 加入 DSLogic U2Pro16 支持，继续使用 `slogic-mcp` 命令和已有 MCP 配置。实机采样、最高带宽、阈值精度与断开恢复需要在台架上验证。

## 编译安装包

从 [GitHub Releases](https://github.com/gjjisadog/logic-analyzer-mcp/releases/latest) 下载对应平台文件，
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
| `logic_capabilities` | 无参数返回离线型号规格，传入设备查询实际型号、USB 链路、可用采样率和触发方式 |
| `logic_status` | 查询设备、USB 端口、序列号及实际链路允许的采样率 |
| `logic_capture` | 选择设备、物理通道、采样率、阈值和触发，支持后台采集 |
| `logic_capture_status` | 按采集 ID 查询任务状态或完成记录 |
| `logic_capture_cancel` | 取消本服务的后台采集，返回取消进度或已完成状态 |
| `logic_export_sr` | 将已校验的数字通道导出为供 PulseView 等工具使用的 .sr 文件 |
| `logic_import_sr` | 导入现有 .sr 文件，获得可重复测量、解码和断言的新采集 ID |
| `logic_view_waveform` | 导出带命名标记的 PulseView 会话，可启动桌面查看器并定位第一个标记 |
| `logic_inspect` | 查看电平跳变及采样点时间戳 |
| `logic_measure_pwm` | PWM 频率、占空比、抖动及异常脉冲 |
| `logic_measure_pair` | 两路有效高电平 PWM 的死区及同时为高的重叠 |
| `logic_measure_three_phase` | 三相 PWM 的频率和占空比对称性 |
| `logic_decode` | UART 8N1、I2C、SPI 四种模式解码 |
| `logic_decode_link` | 按指定帧长、帧间空闲和 CRC 格式检查 UART 抓包，并定位异常 |
| `logic_assert` | 根据完整采样检查频率、占空比、抖动、无重叠及最小死区 |
| `logic_search_events` | 按 UART、I²C 或 SPI 字段查找事件，返回时间戳、后续字和原始波形位置 |
| `logic_compare_captures` | 以首个总线事件或复位边沿对齐两条记录，返回第一处内容或时序差异 |
| `logic_assert_events` | 在整段记录或相对复位的时间窗口内检查事件次数上下限 |
| `logic_decoders` | 列出本机 sigrok 解码器，按 ID 查询引脚、输入输出、可选参数与默认值 |
| `logic_decode_external` | 在已有记录上运行 sigrok 解码器，支持堆叠协议层和带时间范围的注释 |
| `logic_channel_activity` | 查看各路静态电平、边沿数、高电平占比及周期稳定的时钟候选 |
| `logic_uart_baud_candidates` | 按实测脉宽和 8N1 试解码结果给出波特率候选 |

参数错误、设备缺失、忙、超时和不完整采集均返回 `success: false` 与 `error_code`。
分析成功仅表示完成计算，测量是否有效应查看 `measurement.valid`，断言是否通过应查看 `passed`。

## 在同一条采集上排查协议问题

下列参数中的 `good`、`bad` 代表实际的 `capture_id`。内置字段查询支持 UART 8N1、I²C 7 位地址，以及 8 位、MSB 在前的 SPI。通道号沿用采集时的物理编号，`options` 使用 `logic_decode` 的通道、波特率和模式参数。

| 要回答的问题 | MCP 工具和参数 |
| --- | --- |
| 第一次 I²C NACK 出现在哪里？ | `logic_search_events` · `{"capture_id":"bad","protocol":"i2c","fields":{"ack":false},"max_hits":1}` |
| SPI 发出 0x9F 后收到了什么？ | `logic_search_events` · `{"capture_id":"bad","protocol":"spi","options":{"miso_channel":2,"cs_channel":3},"fields":{"mosi":"0x9F"},"following":3}` |
| 两块板从哪一步开始有差异？ | `logic_compare_captures` · `{"reference_id":"good","actual_id":"bad","protocol":"spi","anchor_channel":4,"edge":"rising","tolerance_us":5}` |
| 复位释放后 20 ms 内是否开始了 SPI 通信？ | `logic_assert_events` · `{"capture_id":"bad","protocol":"spi","anchor_channel":4,"within_ms":20,"min_count":1}` |
| 初始化 20 ms 内 I²C NACK 是否为零？ | `logic_assert_events` · `{"capture_id":"bad","protocol":"i2c","fields":{"ack":false},"anchor_channel":4,"within_ms":20,"max_count":0}` |

搜索按字段精确匹配，统计所有命中。每项的 `waveform.arguments` 可直接传给 `logic_inspect` 查看原始边沿，也可将 `channel` 改为同一命中的另一条线。`following` 返回随后解码出的事件，可能跨越片选边界。映射 CS 时，SPI 字带有 `transaction_index` 和 `transaction_start`。采样范围两端均包含在内。SPI 字的起点取第一个有效采样边沿，I²C 的 ACK/NACK 取第九个时钟边沿。

比对分别使用两条记录的采样率换算相对时间，并检查相邻事件间隔及从锚点起的累计时间。容差默认为 10 µs 加参考时长的 100 ppm，分别通过 `tolerance_us`、`clock_tolerance_ppm` 调整。`actual_anchor_channel` 和 `actual_options` 可覆盖故障板的引脚映射。不指定复位通道时，以各自第一个解码事件对齐，启动延迟需用复位边沿比对。默认每条记录比较至多 2048 个事件，可用 `max_events` 调整到 4096。重复的相同事务可能有多种对应关系。若仅比较到相同前缀且到达上限，结果为 `inconclusive`。

自动化回归使用 `verdict` 区分 `pass`、`fail` 和 `inconclusive`。采集缺少指定边沿、记录提前结束、总线上没有解出字节却要求证明零错误时，工具给出原因，并返回 `passed=false`。

**使用本机 sigrok 解码器。** 安装含 libsigrokdecode 的 `sigrok-cli`，将它加入 MCP 进程的 PATH，或在该服务环境中将 `SIGROK_CLI` 设为可执行文件绝对路径。`logic_decoders()` 列出本机实际安装的协议。`logic_decoders(decoder="can")` 返回 CAN 所需信号、参数说明和默认值。例如下面的调用在 CH5 上寻找 1-Wire 复位和 presence 脉冲。

```json
{"capture_id":"bad","decoder":"onewire_link","pins":{"owr":5},"options":{"overdrive":"no"}}
```

把以上参数传给 `logic_decode_external`。结果包含注释原文、起止采样点和秒数。解码上层协议可加 `"stack":["onewire_network"]`，顺序由底层向上，上层参数写作 `decoder.option`。外部解码器作为可选依赖单独安装，内置的字段查询、比对、断言均可离线使用。

**识别未知通道。** 先对 `capture_id` 调用 `logic_channel_activity`。周期规则的 PWM 或时钟都可能标为 `clock_like`。对疑似 UART 的通道调用 `logic_uart_baud_candidates`，对照 `measured_bit_ns`、`nearest_standard`、`valid_frames` 和 `preview_hex`。每次最多采集 2048 段完整脉宽，对候选速率试解最多 96 帧。重复字节可能让多个波特率同时通过 8N1 帧校验，此时返回 `ambiguous`，可换一段内容变化较多的记录复核。

## 快速解码 `.sr` 抓包

命令会导入本地抓包并返回 JSON。通道从 0 开始编号，示例中的通道、波特率和 SPI 模式按实际接线与设备设置填写。

```sh
slogic-mcp decode-uart "uart.sr" --channel 2 --baud-rate 115200
slogic-mcp decode-i2c "i2c.sr" --scl 0 --sda 1
slogic-mcp decode-spi "spi.sr" --clk 0 --mosi 1 --miso 2 --cs 3 --mode 0
slogic-mcp decode-can "can.sr" --channel 0 --bitrate 500000
slogic-mcp decode-1wire "onewire.sr" --channel 0
```

UART 使用 8N1，采样率至少为波特率的 4 倍。I²C 使用 7 位地址。SPI 使用 8 位字、MSB 在前，MISO 和低电平有效的 CS 可按接线选择。三条命令默认分析完整抓包，可用 `--max-samples` 限制采样范围，或用 `--max-packets` 限制显示条数。

CAN 和 1-Wire 使用本机的 `sigrok-cli`，通过 PATH 或 `SIGROK_CLI` 查找。CAN 通道接收发器的数字 RX，支持 CAN FD 的解码器可用 `--data-bitrate` 指定数据段速率。1-Wire 可用 `--overdrive` 指定从高速模式开始解码。两条命令可用 `--max-annotations` 限制显示条数。

### 固定长度 UART 帧的 CRC 校验

使用 `decode-link` 或 MCP 的 `logic_decode_link`，显式指定通道、波特率、帧总字节数、最小帧间空闲位数、CRC 算法和线上 CRC 字节顺序。工具按空闲分帧，对末尾 CRC 之前的全部字节计算校验值。

```sh
slogic-mcp decode-link "link.sr" --channel 2 --baud-rate 115200 \
  --frame-bytes 8 --min-idle-bits 4 --crc crc16-modbus --crc-byte-order little
```

支持 `crc16-modbus`、`crc16-ccitt-false`、`crc32-ieee` 和 `crc32-cbb`。CBB 算法把输入还原为小端 32 位字，再按每个字的最高字节到最低字节计算 CRC。

`frame_counts` 统计完整帧的 CRC 结果、短帧、超长帧和含 UART 停止位错误的帧。`crc_pass_rate` 仅以实际完成 CRC 校验的帧为分母，零帧可校验时返回 `null`。抓包从帧中间开始或结束时可能产生短帧。每帧带波形位置和最多 256 字节的十六进制内容，完成校验时还会显示线上与计算出的 CRC。`first_bad_frame` 在输出列表达到 `max_frames` 上限时仍会返回第一处异常。

## 在 PulseView 中查看 AI 标出的异常

协议搜索命中、比对结果中的两侧事件、协议次数断言失败，以及互补 PWM 两路同时为高时，都可返回 `viewer`。比对发现缺失或多余事件时，`first_difference.aligned_viewer` 可打开另一条记录上对应的时间区间。`viewer.arguments` 可直接传给 `logic_view_waveform`。例如查到 I²C NACK 后，默认标记覆盖该字节第一个时钟到第九个应答时钟。需要人工标注时，传入采样点和说明即可。

```json
{"capture_id":"实际采集 ID","markers":[
  {"label":"I²C 地址 0x50 未应答","start_sample":1200,"end_sample":1280},
  {"label":"复位释放","start_sample":800}
],"launch":false}
```

打开返回的 `waveform_path`（`.sr`），并将同目录、同名的 `.pvs` 留在旁边。PulseView 会加载原始通道并将视图定位到列表中的第一个标记。区间标记显示起点和终点，第一个区间若位于列表首位，还会显示一对测量游标。采样点从 0 起算，区间包含终点。每次可写入最多 64 个标记，每次导出保存到采集目录下独立的 `view-*` 子目录。将两个文件一起复制到另一台电脑也可以复核。[PulseView 会话说明](https://sigrok.org/doc/pulseview/0.4.2/manual.html)

本机已有 PulseView 时，传 `"launch":true` 可在 **MCP 服务所在电脑** 启动查看器。服务通过 PATH 或环境变量 `PULSEVIEW_BIN`（可执行文件的绝对路径）查找程序，macOS 还会检查常用的 Applications 目录。`launch_status=started` 表示进程已启动。`unavailable` 或 `failed` 时可用返回的路径手动打开。远程或无桌面的服务可使用默认的文件导出方式。

## 选择设备与后台采集

先调用 `logic_status` 获取设备列表，再将返回的 `device_id` 传给 `logic_capabilities` 或 `logic_capture`。也可用唯一的型号、序列号或 USB 端口选择。只连接一台时可以省略；匹配多台时返回 `AMBIGUOUS_DEVICE` 和候选 ID。ATK 的两个型号使用相同 USB 标识，扫描只列系列，查询具体能力时才打开设备识别型号。

| 设备 | 采集与触发 | 通道和阈值 |
| --- | --- | --- |
| SLogic16U3 | USB 流式采集，主机软件触发 | 按最高通道编号选档，阈值 0..6 V |
| ATK-DL16 | 板载缓冲，硬件触发 | 最多 16 路，最高 250 MHz，阈值 −5..5 V |
| ATK-DL16 Plus | 板载缓冲，硬件触发 | 最多 8 个已选通道时最高 1 GHz，9..16 路最高 500 MHz，阈值 −5..5 V |
| DSLogic U2Pro16 | USB 2.0 High-Speed，板载缓冲，硬件触发 | CH0..CH7 最高 1 GS/s，使用 CH8..CH15 时最高 500 MS/s，阈值 0..5 V |

设备均按物理通道编号（0..15）采集，支持立即、上升沿、下降沿、高、低及双边沿触发，预触发范围为 0..90%。项目限制单次最多 3200 万个采样点，具体档位见能力查询。DSLogic 由 `logic_status` 识别为 `dslogic`，可用型号 `DSLogic U2Pro16` 或返回的 `device_id` 选择。板载采样按硬件块对齐后裁成请求的长度，触发采集按实际触发位置保留指定的前置样本。

例如，传给 `logic_capture` 的后台采集参数可以是：

```json
{"device":"atk:usb/1-3","channels":[0,1],"sample_rate_hz":20000000,"duration_ms":10,
 "trigger":"rising","trigger_channel":0,"pretrigger_percent":20,"background":true}
```

用实际发现的 ID 替换示例端口。后台调用返回 `capture_id`，`logic_capture_status` 的 `state` 为 `running`、`cancelling`、`cancelled`、`complete` 或 `failed`。只有 `complete` 可用于分析。取消后用同一个 ID 轮询终态。同步调用仍直接返回采集结果。启动后台任务的 MCP 服务须保持运行。

## 离线回放与交换

保存采集 ID 后，可断开设备，按同一 ID 反复调整解码参数、测量或断言。已有 0.1.x 的 SLogic 记录可直接读取。调用 `logic_export_sr(capture_id)` 会在采集目录生成 `waveform.sr`，其中保留启用的物理探头、数字波形和采样率。原始设备、触发和完整性信息保存在自己的采集目录中。

将本地文件路径传给 `logic_import_sr(path)` 可导入 sigrok v2 单设备、纯数字、最多 16 路的 .sr 记录，支持单块及连续编号的分块。导入返回新的 ID，分析结果带 `evidence_source=IMPORTED_SR`。对导入记录执行断言，结论只适用于文件中的波形。

## SLogic16U3 通道与采样率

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

## 增加硬件型号

`slogic_mcp/devices.py` 声明驱动及型号能力，包括物理通道范围或启用通道数、采样率、阈值和触发。`backend.py` 使用这些配置处理设备选择、采集任务、数据校验和归档。现有驱动新增型号时，在型号目录声明能力，再让对应的原生适配器识别该型号。

原生 CLI 在 `native/main.c` 统一处理 USB 枚举、端口选择和参数解析。新增采集协议时，实现 `native/driver.h` 中的驱动接口，并在原生驱动表和 Python 驱动目录中注册。驱动负责硬件参数和数据传输，分析工具统一读取每通道位流，也能直接分析历史抓包。

## 源码安装

需要 Python 3.10+、CMake 3.20+、pkg-config、libusb 1.0.24+、GLib 2、zlib 和支持 C++17 的 GCC/Clang。
Sipeed、ATK 和 DSView 驱动源码随仓库提供。DSLogic 采集时，`dslogic-res` 固件目录应与 `slogic-cli` 放在一起，原生构建和安装包会带上该目录。

先克隆本项目，再按对应系统安装：

```bash
git clone https://github.com/gjjisadog/logic-analyzer-mcp.git
cd logic-analyzer-mcp
```

### macOS

```bash
brew install cmake pkg-config libusb glib
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --parallel
.venv/bin/python -m slogic_mcp status
```

### Linux（Debian/Ubuntu）

```bash
sudo apt install build-essential cmake pkg-config libusb-1.0-0-dev libglib2.0-dev zlib1g-dev python3-venv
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
SUBSYSTEM=="usb", ATTR{idVendor}=="1a86", ATTR{idProduct}=="ffcc", MODE="0660", TAG+="uaccess"
SUBSYSTEM=="usb", ATTR{idVendor}=="2a0e", ATTR{idProduct}=="002d", MODE="0660", TAG+="uaccess"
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

每次采集使用独立 ID。两种设备均保存每通道位流，SLogic 额外保留 USB 原始数据：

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
