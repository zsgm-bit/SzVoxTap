# szVoxTap 声控版

> 让安卓手机化身电脑的**第二支麦克风**与**无线输入外设**。

AI 写代码、和智能体对话、改一大段 prompt，手敲既慢又累——**脑子比手快**。szVoxTap 让你用嘴把话说进光标处：手机采集语音流式上行，电脑端识别、热词纠错、智能整理后直接注入到当前光标位置，"vibe coding 用嘴说"比键盘更快。顺手还附赠一套离屏输入外设——触控板、空中鼠标、宏键盘，电脑离屏幕远、或你就是想躺着刷剧时也能操控。

English: Turn an Android phone into a second microphone and a wireless input device for Windows. Speak — it transcribes, cleans up, and types at your cursor (vibe coding by mouth). Plus a driver-free touchpad, air mouse and macro keyboard over Bluetooth HID / TCP / UDP.

## 版本基线

| 组件 | 当前版本 | 说明 |
|---|---|---|
| Windows 伴侣 | `0.5.0` | `win/voxtap_win/gui.py` 中的 `APP_VERSION` |
| Android 端 | `0.1.0+1` | `android/pubspec.yaml` |
| 文档基线 | `2026-12-15` | 按当前工作树重构，CI/CD 同步落地 |

本地工作副本请放在 **ASCII 路径**（如 `C:\dev\szvoxap`）：AGP 生成的 CMake JSON 对中文路径转义有缺陷，放在中文目录下会直接构建失败。

---

## 目录

- [它能做什么](#它能做什么)
- [当前状态](#当前状态)
- [核心 · 用嘴输入（vibe coding）](#核心--用嘴输入vibe-coding)
- [核心 · 无线输入外设](#核心--无线输入外设)
- [架构](#架构)
- [快速开始](#快速开始)
- [连接与安全](#连接与安全)
- [空中鼠标算法](#空中鼠标算法)
- [协议](#协议)
- [测试](#测试)
- [CI/CD 自动化构建](#cicd-自动化构建)
- [仓库结构](#仓库结构)
- [已知限制](#已知限制)
- [文档](#文档)
- [开源参考与致谢](#开源参考与致谢)
- [合规](#合规)

## 它能做什么

| 场景 | 没有它 | 有它 |
|---|---|---|
| 和 AI 对话、vibe coding、写长段文字 | 一个字一个字敲，手比脑子慢 | 对着手机说 → 电脑识别整理 → 直接打在光标处 |
| 电脑离屏幕远 / 想躺床刷剧 | 起身或用遥控器方向键逐格挪 | 手机当触控板 / 空中鼠标，转手腕即走 |
| 重复性组合键、常用短语 | 记快捷键或反复点 | 手机端宏键一键发送 |
| 光标找不到 / 卡屏幕边缘 | 来回甩手腕试 | 手机显示迷你桌面缩略图 + 卡边提示 + 一键回中 |

## 当前状态

三种连接方式均已打通，四项核心功能基本可用：

| 能力 | 状态 |
|---|---|
| 连接 · 蓝牙（HID 免驱，手机即鼠标键盘） | ✅ 完成 |
| 连接 · 无线（TCP/UDP 网络直连，带光标回传） | ✅ 完成 |
| 连接 · 有线（USB `adb reverse`，免同网段） | ✅ 完成 |
| 语音输入（vibe coding / 长段口述） | 🟢 基本可用 |
| 快捷键 / 宏键盘 | 🟢 基本可用 |
| 触控板 | 🟢 基本可用 |
| 飞鼠（空中鼠标） | 🟢 基本可用 |

> 「基本可用」指主链路跑通、可日常使用，仍有打磨空间；具体边界与未完成项见[已知限制](#已知限制)。

## 核心 · 用嘴输入（vibe coding）

这是本项目的第一主线：**把说的话变成打在光标处的文字**，全程不需要碰键盘。

```text
手机[按住说话] → 16 kHz 音频 → Opus 编码 → TCP/UDP 上行
   → 电脑端 Opus 解码 → 流式 ASR → 热词纠错 → 标点格式化 → 智能整理 → 剪贴板 + Ctrl+V 注入光标
```

- **流式识别**：边说边出，不必等一句话说完。
- **识别引擎**：CLI 当前实际可用 5 个云端引擎：`doubao_api`（默认）/ `qwen` / `wetype` / `baidu` / `ifly`；GUI 下拉里还列有 `doubao_sdk`（豆包本地 SDK），该项尚未接入，属于占位。
- **热词纠错**：`hotwords.txt` 把你的专有名词、函数名、项目代号纠回来。
- **智能整理**（`--smart`）：口头语、重复、断句自动顺一遍，直接得到能用的成稿。
- **注入到光标处**：识别结果通过剪贴板 + 粘贴落到你正在编辑的位置——IDE、聊天框、文档皆可。

典型用法：开着 Copilot / 智能体对话，**按住手机说话 → 松手，一大段 prompt 已出现在输入框**。

**先不连手机，离线验证整条语音链路：**

```powershell
cd win
.venv\Scripts\python.exe -m voxtap_win.cli --wav tests\samples\speech16k.wav --no-inject --verbose
```

## 核心 · 无线输入外设

语音之外的第二组能力——让手机当鼠标、键盘、遥控器。

**手机端**

- **触控板**：单指移动光标、双指滚轮、单指轻点左键、按住不动长按动作（默认右键，时长可调）；双指/三指轻点默认关闭以避开系统手势抢占。
- **空中鼠标（飞鼠）**：陀螺仪角速度积分成光标位移，**按住操控区才生效、松手立即锁定**；灵敏度/平滑/上下反向/箭头样式可调。算法详见[空中鼠标算法](#空中鼠标算法)。
- **实体三键条**：左/中/右与滚轮走独立控件，不参与系统多指手势识别，「按住左键 + 触控板滑动」即标准拖拽。
- **迷你桌面缩略图**：实时显示电脑光标位置，顶到屏幕边缘时提示并自动重锚定；长按顶栏胶囊一键回中。
- **宏键盘**：自定义按键映射与语义宏，支持「双击」组合键判定。

**电脑端**

- 图形界面 + CLI 两种入口；连接页提供二维码、连接码、网卡/IP 与端口选择（端口可直接修改，改动后自动重新监听）。
- 服务默认监听**全部本机 IPv4 + `127.0.0.1`**；网卡变化后会重新枚举并重绑，避免「同 VLAN 也连不上」。
- 多设备配置：飞鼠参数按设备分别持久化。
- 文本注入走剪贴板 + 粘贴，键鼠注入走 `SendInput`；多屏使用虚拟桌面坐标。

## 架构

```text
┌──────────────── Android（Flutter + 原生 Kotlin） ────────────────┐
│  [按住说话]      触控板   空中鼠标   宏键盘                       │
│     │               │         │         │                        │
│  AudioRecord + MediaCodec(Opus)        BluetoothHidDevice(BR/EDR) │
│     │  语音上行（主线）          │  免驱：鼠标 + 键盘 HID 报告     │
└─────┼──────────────────────────┼────────────────────────────────┘
      │  TCP 控制面 / UDP 媒体面（双向）   │  HID（单向）
┌─────▼──────────────────────────▼────────────────────────────────┐
│                Windows 伴侣（Python + PyQt5）                    │
│  鉴权 → Opus 解码 → ASR（5 引擎）→ 热词/标点/智能整理 → SendInput │
│        注入文本与键鼠                                             │
│        → 光标坐标回传（15 Hz）→ 手机缩略图 / 卡边判定 / 一键回中   │
└──────────────────────────────────────────────────────────────────┘
```

三条通道各自独立，任一条不通都能降级工作：

| 通道 | 用途 | 不通时的表现 |
|---|---|---|
| 蓝牙 HID | 免驱鼠标/键盘，无需装电脑端 | 光标与按键照常，但没有坐标回传（无缩略图/卡边提示/回中） |
| TCP 控制面 | 鉴权、按键 down/up、宏、配置下发、光标回传 | 无法使用电脑端注入与回传能力 |
| UDP 媒体面 | 鼠标增量、音频帧、坐标回传（新包覆盖旧包） | 自动回落 TCP，功能不丢，但会有队头阻塞带来的手感退化 |

## 快速开始

### Windows 伴侣

要求：Python 3.13（GUI 与打包均按 3.13 验证）。

```powershell
cd win
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

# 国内加速（可选）
# .venv\Scripts\python.exe -m pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/

# 离线验证整条链路：wav → 识别 → 打印（不注入）
.venv\Scripts\python.exe -m voxtap_win.cli --wav tests\samples\speech16k.wav --no-inject --verbose

# 启动图形界面 / CLI
.venv\Scripts\python.exe -m voxtap_win
.venv\Scripts\python.exe -m voxtap_win.cli --list --connect --engine doubao_api
```

CLI 常用参数：

| 参数 | 说明 |
|---|---|
| `--engine doubao_api\|qwen\|wetype\|baidu\|ifly` | 识别引擎 |
| `--smart` | 识别后再走一次智能整理 |
| `--no-inject` | 只识别不注入 |
| `--punctuation keep_all\|remove_period\|remove_trailing\|space_replace` | 标点格式 |
| `--hotwords PATH` | 热词文件（默认当前目录 `hotwords.txt`） |
| `--pointer hid\|gatt` | `hid` 由手机发 HID 报告；`gatt` 由电脑端 `SendInput` 兜底 |
| `--quiet-partial` | 不打印中间识别结果 |
| `--verbose` | 输出详细日志 |

> `--port` / `--bind-all` 属于服务端内部参数，CLI 未暴露；TCP 端口请在 GUI 连接卡中修改。GUI 默认已监听全部本机 IPv4 与回环，不再只绑主网卡。

Android 打包用 debug 构建即可；Release 签名见下文。

### Android 端

要求：Flutter 3.50+（Dart 3.14+）、JDK 17、Android SDK（platform-tools / android-34 / build-tools 34）。

```powershell
cd android
flutter pub get
flutter run            # 真机调试
flutter build apk --debug
```

首次启动会申请蓝牙扫描/广播/连接与录音权限。若要用蓝牙 HID，需先在系统蓝牙里与电脑配对一次，再在 App 内点「注册 HID」。

Release 构建不使用 debug 签名：放置 `android/app/release.keystore`，或通过环境变量 `VOXTAP_KEYSTORE`、`VOXTAP_STORE_PASSWORD`、`VOXTAP_KEY_ALIAS`、`VOXTAP_KEY_PASSWORD` 提供；未配置时构建直接失败（而不是悄悄退回 debug 签名）。

### 连接方式

| 方式 | 说明 |
|---|---|
| 网络直连 | 手机与电脑同一网段，App 扫电脑二维码或粘贴连接码；电脑防火墙需放行 TCP 5005 与 UDP 5006 |
| 线缆连接 | USB 数据线 + USB 调试，`adb reverse tcp:5005 tcp:5005` 把端口映射到回环（此模式 UDP 不可用，自动走 TCP） |
| 蓝牙连接 | 系统蓝牙配对 + App 注册 HID，免电脑端程序；单向，无坐标回传 |

## 连接与安全

- 每次启动生成随机 token，连接码与二维码都带 `token=`；手机连上后必须先发一行 token，才允许发送音频与键鼠事件。旧连接码在电脑重启后失效。
- 配对页 PIN 每 300 秒轮换一次（仅浏览器打开配对页时需要输入；App 扫码走 token，不受影响）。
- 默认枚举并监听**全部本机 IPv4 + `127.0.0.1`**，不监听 `0.0.0.0`；服务内部保留显式 `0.0.0.0` 开关，仅用于可信网络，日常不要开启。
- 键鼠按键、滚轮、宏一律走 TCP（语义是「状态」，丢一个 down/up 会造成按键卡住）；只有鼠标增量与坐标回传走 UDP（语义是「增量」，丢一帧无副作用，新包覆盖旧包）。

## 空中鼠标算法

空中鼠标是相对映射：光标位移 = 角速度积分。低精度 MEMS 陀螺的零偏会被持续积分，表现为「手不动光标自己飘」。本项目的处理链路（顺序不可随意调换）：

1. **静止判定**：幅度阈值 `|raw-bias| < 0.015 rad/s`，或「方差判稳」（150 ms 窗口均值 < 0.030 且标准差 < 0.015）——后者专门吃掉手机常见的 1°/s 级恒定零偏
2. **动态零偏估计**：确认停手后把零偏拉向窗口均值而非单帧读数；追加「均值必须追上当前读数」闸门，避免把刚结束的甩腕动作学成零点
3. **自适应软死区**：阈值 = `clamp(noise*2.2, 0.0035, 0.018)`，越过阈值用 smoothstep 连续过渡，慢速精准移动不会一顿一顿
4. **dt 无关的指数平滑**：`alpha = 1 - exp(-dt/tau)`，采样间隔抖动不改变等效时间常数
5. **弹道增益**：慢速 0.85× 便于微操，快速甩腕最高 1.5×
6. **亚像素累积 + 固定 100 Hz 输出节拍**：把传感器采样率与 HID 报告率解耦（蓝牙 HID interrupt 周期约 11.25 ms，每个采样都发报告会在协议栈排队溢出后攒批吐出）
7. **按住=生效 / 松手=锁定**：操作边界由手指明确给出；按下后有约 150 ms 起手静默期，按下瞬间抖动不会积分成漂移；未按住期间继续学零偏但丢弃输出

参考实现与文献：

- [Siddz-17/AirMouse](https://github.com/Siddz-17/AirMouse)：动态零偏、连续死区、自适应平滑、弹道曲线与亚像素累积的整体思路
- Steam Input 官方陀螺仪指南：`Hold to Enable Gyro`（按住启用）与 ratcheting（抬起重置锚点）交互模型
- [gfgerard/Gyro4All](https://github.com/gfgerard/gyro4all) / GyroLib：漂移校准只在静止期更新、速度死区与低速衰减的参数化做法
- [mwr666/EvilKey-firmware `docs/AIR_MOUSE.md`](https://github.com/mwr666/EvilKey-firmware)：触控区 `HOLD TO MOVE` 的 UI 布局
- US8786549 B2 *Gyro mouse*：连续更新的补偿偏置 b 与手抖补偿系数 k
- 《基于手机惯性传感器空中鼠标的优化与实现》：加权移动平均 + 动态控制积分

采样率有意停在 50 Hz（`SensorInterval.gameInterval`）：Android 12+ 超过 200 Hz 需要 `HIGH_SAMPLING_RATE_SENSORS` 权限，未声明时传感器会**静默无数据**。

## 协议

自定义二进制包（`PacketType`），TCP 与 UDP 共用同一封装：

| 类型 | 值 | 方向 | 内容 |
|---|---|---|---|
| `TEXT` | 0x01 | 手机 → 电脑 | 文本片段 |
| `AUDIO_OPUS` | 0x02 | 手机 → 电脑 | Opus 帧（20 ms/帧） |
| `AUDIO_PCM` | 0x03 | 手机 → 电脑 | PCM 兜底音频（设备无 Opus 时） |
| `CTRL` | 0x04 | 双向 | 配置下发、光标回传开关（`{"cmd":"cursor","watch":1}`）、回中（`{"set":"center"}`）、`ping/pong` |
| `MACRO` | 0x05 | 手机 → 电脑 | 宏与组合键 |
| `ACK` | 0x06 | 电脑 → 手机 | 确认 |
| `INPUT` | 0x07 | 手机 → 电脑 | 鼠标增量、按键、滚轮（TCP/UDP 链路下替代蓝牙 HID） |

鉴权不是独立包类型：建立 TCP 连接后手机**先发送一行 token 文本**，校验通过才接受后续音频与键鼠事件；UDP 会话号由 TCP 侧下发。

控制面指令采用**一行一个 JSON（`\n` 结尾）**：15 Hz 坐标回传会与参数下发被 TCP 合并进同一次 read，按「一次 read 一个 JSON」解析会整包失败。客户端同时兼容无换行的完整 JSON（括号配平 + 字符串闭合判定）。

详见 `docs/一期协议.md`、`docs/UDP媒体通道_v20261210160237.md`。

## 测试

```powershell
# Windows 端（协议、Opus 编解码、注入、UDP 会话、GUI 入口）
cd win
.venv\Scripts\python.exe -m pytest -q

# Android 端（飞鼠滤波、卡边判定、HID 分段）
cd android
flutter test
```

`flutter analyze` 目前仍有 2 个 `unused_field` 警告（`lib/widgets/ptt_button.dart`），未纳入 CI 阻断项；功能测试不受影响。

飞鼠算法的单测覆盖：静止零漂移、慢速连续输出无长空档、dt 抖动总位移差 < 20%、超长采样间隔不丢位移、灵敏度线性、软死区连续、恒定零偏 0.022 rad/s 跑 10 s 累计 < 40 px、慢速平移不被误学、松手后保持静止零位移、锚定语义拆分（按下/松手/卡边/静止回收）。

## CI/CD 自动化构建

`.github/workflows/build.yml` 定义了两条并行流水线，**全部在 GitHub 托管的 Actions runner 上执行**，不依赖本地机器：

| 触发 | Windows 作业 | Android 作业 |
|---|---|---|
| `push` 到 `main` / Pull Request / 手动触发 | Python 3.13 + `pytest -q` + PyInstaller `--clean` 打包 | Flutter 3.50.1 + JDK 17 + `flutter test` + debug APK 构建 |
| 打 `v*` 标签 | 两个作业产物合并为 GitHub Release | 同上 |

CI 产物从 Actions 运行页的 **Artifacts** 下载：

- `szvoxap-windows`：onedir 目录压缩包（`szVoxTap_v<14位时间戳>/szVoxTap_v<14位时间戳>.exe`）
- `szvoxap-android-debug`：`app-debug.apk`

> `win/third_party/DoubaoVoiceIME/` 是上游识别引擎与 `opus.dll` 的本地只读引用，按 `.gitignore` 不入库。CI 缺少 `opus.dll` 时会跳过 `tests/test_opus.py` 及 `test_send_ctrl_is_newline_delimited`（后者会通过 `ServerRuntime` 间接构造 `OpusDecoder`），打包也会跳过该目录，因此云端产物不含第三方 ASR 引擎与 Opus 运行库；本地完整打包需自行放回该目录后执行 `pyinstaller --clean voxtap.spec`。

## 仓库结构

```text
szVoxTap/
├─ .github/workflows/build.yml   CI/CD：Windows exe + Android APK + 标签 Release
├─ android/                 Flutter 工程（UI + 原生 Kotlin：HID / TCP / UDP / 音频）
│  ├─ lib/services/         飞鼠滤波、光标回传、HID 封装、传输与配置
│  ├─ lib/widgets/          触控板、三键条、控制区
│  └─ test/                 纯 Dart 单测（算法与回传判定）
├─ win/                     Windows 伴侣（Python）
│  ├─ voxtap_win/           protocol / tcp_server / udp_media / opus_dec / asr / postproc / inject / gui / cli
│  ├─ tests/                协议、编解码、注入、回传、入口自检
│  ├─ ui-prototype/         界面原型（HTML，用于设计对照）
│  └─ third_party/          上游识别引擎（本地只读引用，不入库）
├─ tools/                   环境维护脚本
└─ docs/                    协议、联调手册、方案与算法说明、截图
```

## 已知限制

1. **纯蓝牙 HID 是单向的**：拿不到电脑光标坐标，因此迷你缩略图、卡边提示、一键回中只在 TCP/UDP 链路可用；重定位与按住模式不受影响。
2. **相对映射没有绝对位置**：光标顶到屏幕边缘后同方向增量被系统丢弃，靠回传提示 + 自动重锚缓解，未做绝对映射。
3. **USB 模式下 UDP 不通**：`adb reverse` 只转 TCP，位移与回传全程走 TCP。
4. **系统手势抢占**：部分厂商 ROM 会拦截多指与三指手势，因此按键走实体三键条而不是手势。
5. **语音识别依赖云端 API**：本地离线识别（GUI 中的 `doubao_sdk`）尚未实现，当前为占位。
6. **CI 产物不含上游 ASR 引擎**：许可证未核对前不入库，详见上文 CI/CD 说明。

## 文档

| 文件 | 内容 |
|---|---|
| `docs/一期协议.md` | 包格式、GATT 特征、HID 报告描述符 |
| `docs/联调手册.md` | 首次配对、常见问题判读 |
| `docs/手机端飞鼠方案与算法_v20261211105652.md` | 飞鼠全链路现状（采集 → 滤波 → 发送 → 注入 → 回传） |
| `docs/飞鼠防漂移与找回_v20261210113911.md` | 防漂移与找回光标的背景与踩坑 |
| `docs/UDP媒体通道_v20261210160237.md` | UDP 会话鉴权与回落策略 |
| `docs/电脑端重构_v20261210155000.md`、`docs/电脑端打包_v20261210132905.md` | 电脑端结构与打包 |
| `docs/四轮_布局与多设备_v20261210121500.md` | 布局与多设备配置 |
| `docs/二期计划-熄屏触控板评估_v20261210110500.md` | 熄屏触控板可行性 |

## 开源参考与致谢

本项目站在以下开源项目与工具的肩膀上，相关思路或代码在本地实现中有所参考：

| 项目 / 工具 | 用途 | 链接 |
|---|---|---|
| DoubaoVoiceIME | 上游语音识别引擎与 `opus.dll` 的本地只读引用，语音链路的 ASR 实现来源 | https://github.com/yc-2018/DoubaoVoiceIME |
| AirMouse | 飞鼠动态零偏、连续死区、自适应平滑、弹道曲线与亚像素累积的整体思路 | https://github.com/Siddz-17/AirMouse |
| Gyro4All / GyroLib | 漂移只在静止期更新、速度死区与低速衰减的参数化做法 | https://github.com/gfgerard/gyro4all |
| EvilKey-firmware | 触控区 `HOLD TO MOVE` 的 UI 布局参考（`docs/AIR_MOUSE.md`） | https://github.com/mwr666/EvilKey-firmware |
| Flutter / Dart | Android 端 UI 与跨平台框架 | https://github.com/flutter/flutter |
| PyQt5 | Windows 伴侣图形界面 | https://www.riverbankcomputing.com/software/pyqt/ |
| PyInstaller | Windows exe 打包 | https://github.com/pyinstaller/pyinstaller |
| bleak | 电脑端 BLE 相关能力 | https://github.com/hbldh/bleak |
| qrcode | 二维码矩阵生成（不依赖 PIL） | https://github.com/lincolnloop/python-qrcode |
| GitHub Actions | 云端 CI/CD：`checkout` / `setup-python` / `setup-java` / `flutter-action` / `action-gh-release` | https://github.com/features/actions |

Steam Input 的 `Hold to Enable Gyro` 与 ratcheting 交互模型也影响了飞鼠的启停设计，但它不是开源软件，详见[空中鼠标算法](#空中鼠标算法)中的说明。

## 合规

本项目根目录已有 `LICENSE`（Apache License 2.0）。

语音识别引擎引用上游非官方项目及其 SDK，`win/third_party/` 仅用于本地运行与本地打包，不入库；发布前请自行核对上游许可证，并确认分发物是否满足相应许可要求。
