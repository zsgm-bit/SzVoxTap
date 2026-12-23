# szVoxTap 声控版

> 让安卓手机化身电脑的**第二支麦克风**与**无线输入外设**。

AI 写代码、和智能体对话、改一大段 prompt，手敲既慢又累——**脑子比手快**。szVoxTap 让你用嘴把话说进光标处：手机采集语音流式上行，电脑端识别、热词纠错、智能整理后直接注入到当前光标位置，"vibe coding 用嘴说"比键盘更快。顺手还附赠一套离屏输入外设——触控板、空中鼠标、宏键盘，电脑离屏幕远、或你就是想躺着刷剧时也能操控。

English: Turn an Android phone into a second microphone and a wireless input device for Windows and macOS. Speak — it transcribes, cleans up, and types at your cursor (vibe coding by mouth). Plus a driver-free touchpad, air mouse and macro keyboard over Bluetooth HID / TCP / UDP.

## 版本基线

| 组件 | 当前版本 | 说明 |
|---|---|---|
| Windows 伴侣 | `0.7.3` | `win/voxtap_win/__init__.py` 的 `__version__`；界面显示 `v0.7.3 (构建时间)` |
| Android 端 | `0.7.3+6` | `android/pubspec.yaml`；界面显示 `0.7.3+6 (构建时间)` |
| 文档基线 | `2026-12-15` | 按当前工作树重构，CI/CD 同步落地 |

> **打包必须带版本号**：App 与电脑端的安装包文件名一律为 `szVoxTap_v<版本>_<构建时间>…`（如 `szVoxTap_v0.7.3_20261222160000.exe`、`szVoxTap_v0.7.3_20261222160000.apk`、`szVoxTap_v0.7.3_20261222160000_arm64-v8a.apk`），版本号取自上面两个唯一来源，命名由 `win/voxtap_win/packaging.py` 与 `android/tools/package_apk.py` 统一生成（缺版本直接报错），构建时间只作后缀区分同版本多次构建。构建时间戳同时注入界面显示，与文件名一致；两端均可在「检查更新」中读取 GitHub 最新 Release 并下载安装新版本（Android 需同签名安装包；CI 打 `v*` 标签时若配置了 `ANDROID_KEYSTORE_BASE64` / `ANDROID_KEYSTORE_PASSWORD` / `ANDROID_KEY_ALIAS` / `ANDROID_KEY_PASSWORD` 四个 Secrets，会额外发布已签名的 release APK）。

本地工作副本请放在 **ASCII 路径**（如 `C:\dev\szvoxap`）：AGP 生成的 CMake JSON 对中文路径转义有缺陷，放在中文目录下会直接构建失败。

---

## 目录

- [它能做什么](#它能做什么)
- [当前状态](#当前状态)
- [平台支持矩阵](#平台支持矩阵)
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

## 平台支持矩阵

电脑端已拆成「共享后端 + 双前端 + 平台适配器」，`ServerRuntime` 只处理业务，注入能力由 `PlatformAdapter` 按平台选择。

| 平台 | 前端 | 平台适配器 | 状态 |
|---|---|---|---|
| Windows | PyQt5 GUI + 浏览器 Web 控制台 | `WindowsAdapter` → 现有 `inject.py` / `SendInput` | 完整可用，既有行为与单测零回归 |
| macOS | 浏览器 Web 控制台 | `MacOSAdapter` → Quartz `CGEvent` + AppKit 剪贴板 | 端到端打通；首次需授予辅助功能与麦克风权限 |
| Linux | 浏览器 Web 控制台（接口层） | `LinuxAdapter` 占位：光标读取降级为 `None`，注入抛 `NotImplementedError` | 仅定义契约，本轮不做端到端 |

平台可用 `VOXTAP_PLATFORM=win|mac|linux` 强制覆盖（主要用于测试），默认按 `sys.platform` 选择。配置目录由 `platformdirs` 统一：Windows 保持 `%APPDATA%\szVoxTap`，macOS 落到 `~/Library/Application Support/szVoxTap`，Linux 走 XDG 配置目录。

## 核心 · 用嘴输入（vibe coding）

这是本项目的第一主线：**把说的话变成打在光标处的文字**，全程不需要碰键盘。

```text
手机[按住说话] → 16 kHz 音频 → Opus 编码 → TCP/UDP 上行
   → 电脑端 Opus 解码 → 流式 ASR → 热词纠错 → 标点格式化 → 智能整理 → 逐字注入光标
```

- **流式识别**：边说边出，不必等一句话说完。
- **识别直接上屏（可选，默认关闭）**：在「语音 → 识别直接上屏」开启后，说话过程中 ASR 的中间结果会按公共前缀增量写进当前输入框——只退格删掉被改写的尾部、再补新增部分；识别结束时只补标点、热词、智能整理等最终修正造成的差异，不重复整段注入。说话期间若切走焦点窗口会自动停止上屏并改为把最终文字放进剪贴板；取消录音或转交米家指令时会退格撤回本次已上屏的文字。常开模式下仍按静音分句、每句识别完成后注入。
- **识别引擎**：内置 `doubao_api`（默认）/ `qwen` / `wetype` / `baidu` / `ifly` 等云端引擎（`doubao_sdk` 为占位）；内置引擎也可在 GUI「语音 → 编辑引擎…」里选中后直接修改服务地址、AppID、AppKey、Token、模型（豆包默认 WSS 地址 / AppID / AppKey 可编辑，改坏可点「恢复默认」）；还可配置标准 API（OpenAI 兼容转写）、本项目 HTTP 流式协议、MCP 工具（HTTP JSON-RPC / stdio）与本地命令行引擎，支持测试连接。
- **热词纠错**：`hotwords.txt`（位于配置目录，如 `%APPDATA%\szVoxTap\hotwords.txt`，每行 `原文 -> 替换为`，较长规则优先，改完保存下次识别自动生效）把你的专有名词、函数名、项目代号纠回来；GUI 语音页提供「热词纠错」开关与「打开热词文件」按钮，命令行用 `--hotwords`。
- **标点格式**：GUI「语音 → 标点格式」或命令行 `--punctuation` 可选 保留全部标点 / 句末不加句号 / 句末不加标点 / 空格代替标点。
- **智能整理**（GUI「语音 → 智能整理」或 `--smart`）：口头语、重复、断句自动顺一遍，直接得到能用的成稿；整理失败时保留原文。
- **注入到光标处**：默认逐字注入（逐字符模拟键盘输入），也可在「语音 → 注入方式」切到剪贴板 + 粘贴落到你正在编辑的位置——IDE、聊天框、文档皆可。任何注入方式失败时，识别文字会自动复制到剪贴板并在界面提示，不会丢字。识别结果不在界面实时展示，也不写入明文日志；「保存识别记录」默认关闭，开启后才加密保存在本机「语音 → 识别记录」（支持搜索、查看、导出、删除）。识别语言默认「中英混合」（旧配置会一次性迁移）。

典型用法：开着 Copilot / 智能体对话，**按住手机说话 → 松手，一大段 prompt 已出现在输入框**。

**先不连手机，离线验证整条语音链路：**

```powershell
cd win
.venv\Scripts\python.exe -m voxtap_win.cli --wav tests\samples\speech16k.wav --no-inject --verbose
```

## 核心 · 无线输入外设

语音之外的第二组能力——让手机当鼠标、键盘、遥控器。

**手机端**

- **触控板**：复刻妙控板的多指手势——单指轻点左键、移动光标（任何速度/停顿都只移动光标，不会误触发选中）、双击后按住拖动选中；单指按住不动触发长按动作（默认查词，时长/动作可调，可选右键/中键/关闭或压感模拟重按）；双指横竖滚动（页面跟随手势方向）、捏合缩放、旋转、轻点右键（默认）；三指上/下滑 = 音量加/减、轻点默认中键（可配置为查词/关闭，开启三指拖移后三指移动改为拖移）；四指左/右 = 切换桌面、下滑 = 显示桌面（上滑默认关闭）；五指轻点 = 语音开关、双击 = 语音常开、捏合 = 启动台、张开 = 显示桌面。四指各方向与五指各动作均可在设置中自定义。触控区域移动不再显示蓝色高亮，移动轨迹由 设置 → 显示轨迹 开关控制。TCP 连接时手势以语义发给电脑端，由电脑按实际系统翻译（macOS 用 ⌘/Ctrl+↑/F11/F4 等，Windows 用 Ctrl 缩放旋转、Win+Tab、Win+D、Win+Ctrl+←/→ 等）；蓝牙 HID 回退时按所选 MAC/WIN 模式发快捷键。双指滚动在手机端按 8ms 合批发送像素增量：macOS 走 `kCGScrollEventUnitPixel` 像素级滚动，Windows 按 40px/档折算滚轮并保留余量，避免一段一段的滚动顿挫。MAC 模式下捏合/旋转阈值更低、开启三指拖移时更快确认、四指滑动更灵敏（五指动作保持不变）。设置页可调滚动速度、多指手势/三指拖移/缩放/旋转开关、触感反馈及强度、手掌过滤、边缘防误触；双击/三指轻点若被厂商 ROM 抢占可在设置里关闭，或使用实体三键条。
- **默认竖屏（WIN 布局）**：首次启动默认 WIN 模式竖屏布局；在设置或触控板右上角手动切到 MAC 才会进入全屏横屏触控板。默认走网络（TCP）通道：未在设置里明确切到「蓝牙」模式时，App 不初始化蓝牙、不注册 HID、不启动 BLE 广播；切回网络模式时立即停止 BLE 广播并注销 HID。
- **MAC 全屏触控板**：MAC 模式下整屏进入左右横屏触控板（随重力传感器在左右横屏方向间切换），隐藏顶栏、方向键区、输入栏、底栏与三键条；左右边各保留 3 个可在设置中开关并自定义动作与显示名称的侧键（默认左：主页/F4/空格，右：退出/Backspace/Tab；电脑端「按键 → MAC 全屏侧键」按左右两列配置，带「显示自定义」开关，每行可改启用 / 动作 / 自定义名称，修改后实时下发手机）；右上角保留小型「切换 WIN / 设置」胶囊（设置中可控制胶囊显示与透明度）。切到 WIN 模式或进入设置/帮助/扫码等页面时恢复竖屏锁定。
- **语音输入与语音常开**：主界面语音按钮「点按 = 语音常开」（再点一下结束），「长按 = 语音条输入」（松开即结束并发送）；常开中电脑端持续接收音频、按静音自动分句，每句识别后立即注入光标处；再次点按麦克风或五指双击结束。识别语言默认中英混合（在电脑端「语音 → 识别语言」调整）。
- **空中鼠标（飞鼠）**：陀螺仪角速度积分成光标位移，**按住操控区才生效、松手立即锁定**；灵敏度/平滑/上下反向/箭头样式可调。算法详见[空中鼠标算法](#空中鼠标算法)。
- **实体三键条**：左/中/右与滚轮走独立控件，不参与系统多指手势识别，「按住左键 + 触控板滑动」即标准拖拽。
- **迷你桌面缩略图**：实时显示电脑光标位置，顶到屏幕边缘时提示并自动重锚定；长按顶栏胶囊一键回中。
- **宏键盘**：自定义按键映射与语义宏，支持「双击」组合键判定。

**电脑端**

- 三种入口：Windows 用 PyQt5 GUI / CLI，macOS 用浏览器 Web 控制台；连接页提供二维码、连接码、网卡/IP 与端口选择（端口可直接修改，改动后自动重新监听）。
- Windows GUI 侧栏分为「设备 / 语音 / 按键 / 触控 / 飞鼠 / 设置 / 日志」七页，主窗口与卡片采用 12px 圆角边框，窗口无边框、右侧标题栏提供最小化与退出按钮（按住窗口空白处可拖动）；设备横幅大标题显示已接入的设备型号，下方小字显示「szVoxTap 手机端」与当前输入模式/链路状态（未接入时显示产品名与等待提示）；设置页用二级页签分为「通用 / 外部程序 / Debug」（Debug 页签仅在开启调试可见时出现）；语音页保留识别设置与识别记录；触控、飞鼠各自独立成页，触控板与飞鼠的 WIN / MAC 四组 DPI 滑块与手机端一致（100–1000，步进 50，默认触控 500/400、飞鼠 500/450）；按键页底部内置「按键检测」，按下手机按键后就地显示收到的动作，并新增「MAC 全屏侧键」区（「显示自定义」开关 + 左右两列各 3 个启用开关 / 动作下拉 / 自定义名称输入框，修改立即保存并下发手机，随「恢复默认」一起复位）。所有按键均可在按键页详情里自定义键面显示名称（留空用默认键名）；方向键左右改键后键面显示自定义名称，`Cus1` 默认 `F4`、`Cus2` 默认 `Backspace`。
- 服务默认监听**全部本机 IPv4 + `127.0.0.1`**；网卡变化后会重新枚举并重绑，避免「同 VLAN 也连不上」。
- 多设备配置：飞鼠参数按设备分别持久化。
- 文本注入默认逐字注入，可选剪贴板 + 粘贴；键鼠注入经平台适配器（Windows `SendInput` / macOS `CGEvent`），多屏使用虚拟桌面坐标。
- 日志记录默认关闭：日志页右上角「记录日志」开关打开后才后台写入文件（日志页不实时刷新，进入页面或点「刷新」时读取）；识别记录同样默认关闭。Debug 模式默认关闭；设置页「Debug」页签（需开启调试可见）可切换 Debug 模式、按日志等级分类记录（DEBUG / INFO / WARN / ERROR 下拉选择）、诊断日志、日志保留期（自动清理过期行）、立即清理、Debug 日志导出与手机转发调试日志（`phone_debug.log`）。

## 架构

```text
┌──── 前端（双形态） ────────────────┐
│ Windows：PyQt5 GUI（进程内回调）    │
│ macOS/Linux：浏览器 Web 控制台     │
│   HTTP REST + SSE → 127.0.0.1:5007 │
└──────────────┬─────────────────────┘
               ▼
        ServerRuntime（共享后端：鉴权 / Opus 解码 / ASR / 热词 / 整理）
               │
        PlatformAdapter（运行时按平台选择）
        ├─ WindowsAdapter → inject.py / SendInput
        ├─ MacOSAdapter   → Quartz CGEvent + NSPasteboard
        └─ LinuxAdapter   → 占位（本轮不端到端）
               │
┌──────────────▼──────────────────────────────────────────────────┐
│                  Android（Flutter + 原生 Kotlin）                │
│  [按住说话]  触控板  空中鼠标  宏键盘                             │
│  AudioRecord + MediaCodec(Opus)  /  BluetoothHidDevice(BR/EDR)   │
│  TCP 控制面 + UDP 媒体面（双向） /  HID（单向）                   │
│  ← 光标坐标回传（15 Hz）→ 手机缩略图 / 卡边判定 / 一键回中        │
└─────────────────────────────────────────────────────────────────┘
```

`control_api.py` 把后端的 log/status/stats/text/partial 回调包装成 SSE 广播，Web 控制台用 `fetch` + `EventSource` 消费；PyQt5 前端继续用原回调，两者共享同一个 `ServerRuntime`。

三条通道各自独立，任一条不通都能降级工作：

| 通道 | 用途 | 不通时的表现 |
|---|---|---|
| 蓝牙 HID | 免驱鼠标/键盘，无需装电脑端 | 光标与按键照常，但没有坐标回传（无缩略图/卡边提示/回中） |
| BLE GATT | 蓝牙模式下的输入/语音/文本兜底；电脑端 GUI 启动后自动扫描连接 | 无经典 HID 配对时由 BLE 注入键鼠；未连接时仅剩 TCP |
| TCP 控制面 | 鉴权、按键 down/up、宏、配置下发、光标回传 | 无法使用电脑端注入与回传能力 |
| UDP 媒体面 | 鼠标增量、音频帧、坐标回传（新包覆盖旧包） | 自动回落 TCP，功能不丢，但会有队头阻塞带来的手感退化 |

## 快速开始

### 电脑端 · Windows（PyQt5 / CLI）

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
| `--pointer hid\|gatt` | `hid` 由手机发 HID 报告；`gatt` 由电脑端平台适配器兜底（Windows `SendInput` / macOS `CGEvent`） |
| `--quiet-partial` | 不打印中间识别结果 |
| `--verbose` | 输出详细日志 |

> `--port` / `--bind-all` 属于服务端内部参数，CLI 未暴露；TCP 端口请在 GUI 连接卡中修改。GUI 默认已监听全部本机 IPv4 与回环，不再只绑主网卡。

### 电脑端 · macOS（Web 控制台）

要求 Python 3.13 与系统 libopus（`brew install opus`；也可用 `VOX_OPUS_DLL` 指向动态库）。不装 PyQt5。

```bash
cd win
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m voxtap_win.server
# 浏览器打开 http://127.0.0.1:5007，点「启动服务」后用手机扫码或粘贴连接码
```

首次注入前请在「系统设置 → 隐私与安全性 → 辅助功能」中授权运行中的 Python / 打包程序，并在「麦克风」中授权语音输入；否则键鼠注入会被系统静默拒绝。使用 CI 产物时，解压 `szvoxap-macos-v<版本>.zip` 后直接运行其中的 `szvoxap-server_v<版本>_<时间戳>` 即可，无需 Python 环境。

Web 控制台复用了 Qt 版的四页结构（设备 / 按键映射 / 语音 / 日志），通过 `GET /api/status` 取快照、`POST /api/control` 控制服务、`GET /api/events` 订阅 SSE 推送，按键与飞鼠/触控配置分别走 `/api/keys`、`/api/touchpad`、`/api/airmouse`。控制面默认只绑 `127.0.0.1:5007`，可用 `VOX_CONTROL_HOST` / `VOX_CONTROL_PORT` 覆盖；不要把控制面暴露到不可信网络。

### 电脑端 · Linux（接口预览）

`LinuxAdapter` 已定义完整契约，但键鼠注入尚未实现；当前只能验证配置 API 与 Web UI。后续可接入 X11 XTest / Wayland `ydotool`。

Android 发布请使用按 ABI 拆分的 release 构建（单包 < 30 MB），debug 仅用于真机调试；Release 签名见下文。

### Android 端

要求：Flutter 3.50+（Dart 3.14+）、JDK 17+（本机用 JDK 21 验证）、Android SDK（platform 36、platform-tools、build-tools 36.0.0；构建还需 NDK 28.2.13676358 与 CMake 3.22.1，国内网络可用腾讯镜像 `SDK_TEST_BASE_URL=https://mirrors.cloud.tencent.com/AndroidSDK/`）。国内网络建议设置 `PUB_HOSTED_URL=https://pub.flutter-io.cn`、`FLUTTER_STORAGE_BASE_URL=https://storage.flutter-io.cn`；Gradle 与 Maven 已配置腾讯/阿里镜像。

```powershell
cd android
flutter pub get
flutter run            # 真机调试
flutter build apk --debug
flutter build apk --release --split-per-abi
# Windows 也可直接运行 .\build_release.ps1（自动探测 Flutter/JDK/Android SDK，构建后调用
# tools/package_apk.py 把产物复制成带版本号的 szVoxTap_v<版本>_<时间戳>_<abi>.apk 并打印各包体积）
# Flutter 原始输出（build/app/outputs/flutter-apk/）：
#   app-arm64-v8a-release.apk    ~24.3 MB  绝大多数现代手机
#   app-armeabi-v7a-release.apk  ~20.4 MB  旧 32 位手机
#   app-x86_64-release.apk       ~26.4 MB  模拟器
# 版本化产物（发布/装机用这些，文件名必带版本号）：
#   szVoxTap_v0.7.3_<时间戳>_arm64-v8a.apk / _armeabi-v7a.apk / _x86_64.apk
#   （整包构建时为 szVoxTap_v0.7.3_<时间戳>.apk，debug 为 ..._debug.apk）
```

体积控制：不要发布通用 `app-release.apk`（三套 ABI 的原生库打在一起约 64.4 MB）。体积主要来自 `libflutter.so`（约 11 MB/ABI）、`libapp.so`（约 5.4 MB/ABI）、ML Kit 条码扫描原生库 `libbarhopper_v3.so`（约 5 MB/ABI）和 `classes.dex`（约 2 MB）；按 ABI 拆分后每包都在 30 MB 内，二维码扫码功能保持内置可用，无需裁剪。

首次启动会申请蓝牙扫描/广播/连接与录音权限。若要用蓝牙 HID，需先在系统蓝牙里与电脑配对一次，App 内「注册 HID」会自动申请权限并重试；未配对经典 HID 时，手机选「蓝牙 BLE」通道后电脑端 GUI（Windows）会自动扫描并连接手机的 BLE 广播，输入经 GATT INPUT 包注入。

**Debug 模式**：正式版默认隐藏调试入口，可通过 `--debug`、环境变量 `VOX_DEBUG=1`、电脑端 `ui.json` 的 `show_debug: true`，或 App 外部配置 `config.json` 的 `show_debug: true`（也可 `--dart-define=VOX_DEBUG_VISIBLE=true`）打开。Debug 模式默认关闭，日志记录与识别记录也默认关闭。开启后：App 主界面显示调试浮层，「设置 → 调试」可开启调试模式并「转发调试日志到电脑」；电脑端「设置 → Debug」页签可切换 Debug 模式、选择日志记录等级（DEBUG 模式打开时固定记录全部 DEBUG，关闭时按所选 INFO/WARN/ERROR 等级过滤）、诊断日志、日志保留期、立即清理、导出 Debug 日志，并查看/清空手机转发的调试日志（`phone_debug.log`）。日志页右上角开关打开后才后台写入文件，日志页不实时刷新，进入页面或点「刷新」时读取；识别结果不会实时展示，「保存识别记录」开启后才加密保存在「语音 → 识别记录」中。内置豆包引擎的修改保存在 `engines.json` 的 `builtin` 字段，`keymap.json` 的 v4 结构保存 MAC 侧键配置。

**一键导出**：在项目根目录执行

```powershell
powershell -ExecutionPolicy Bypass -File tools\export_all.ps1            # debug APK + release APK + Windows 单文件 exe
powershell -ExecutionPolicy Bypass -File tools\export_all.ps1 -DebugOnly  # 只导出 debug APK 与 exe
powershell -ExecutionPolicy Bypass -File tools\export_all.ps1 -SkipAndroid
```

产物统一复制到 `dist\export_<时间戳>\` 并生成 `SHA256SUMS.txt`，文件名一律带版本号（如 `szVoxTap_v0.7.3_20261222_160000_release_arm64-v8a.apk`、`szVoxTap_v0.7.3_20261222160000.exe`）；也可以直接运行 `android\build_debug.ps1` / `android\build_release.ps1` 单独构建，构建脚本会自动调用 `android\tools\package_apk.py` 生成版本化 APK。

Release 构建不使用 debug 签名：放置 `android/app/release.keystore`，或通过环境变量 `VOXTAP_KEYSTORE`、`VOXTAP_STORE_PASSWORD`、`VOXTAP_KEY_ALIAS`、`VOXTAP_KEY_PASSWORD` 提供；未配置时构建直接失败（而不是悄悄退回 debug 签名）。Windows 下已在 `android/android/gradle.properties` 关闭 Kotlin 增量编译并改用进程内编译，规避多模块并行编译时 `Storage ... is already registered` 的缓存注册错误。

### 连接方式

| 方式 | 说明 |
|---|---|
| 网络直连 | 手机与电脑同一网段，App 扫电脑二维码或粘贴连接码；电脑防火墙需放行 TCP 5005 与 UDP 5006 |
| 线缆连接 | USB 数据线 + USB 调试，`adb reverse tcp:5005 tcp:5005` 把端口映射到回环（此模式 UDP 不可用，自动走 TCP） |
| 蓝牙连接 | 系统蓝牙配对 + App 注册 HID（免电脑端程序，单向无坐标回传）；或选「蓝牙 BLE」由电脑端 GUI 自动连接 GATT 注入输入与语音 |

## 连接与安全

- 每次启动生成随机 token，连接码与二维码都带 `token=`；手机连上后必须先发一行 token，才允许发送音频与键鼠事件。旧连接码在电脑重启后失效。
- 配对页 PIN 每 300 秒轮换一次（仅浏览器打开配对页时需要输入；App 扫码走 token，不受影响）。
- 默认枚举并监听**全部本机 IPv4 + `127.0.0.1`**，不监听 `0.0.0.0`；服务内部保留显式 `0.0.0.0` 开关，仅用于可信网络，日常不要开启。
- 浏览器控制面默认只绑 `127.0.0.1:5007`，不复用手机链路的 token（仅回环可访问）；如需改地址/端口，用 `VOX_CONTROL_HOST` / `VOX_CONTROL_PORT`，不要开放到局域网。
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
| `CTRL` | 0x04 | 双向 | 配置下发（含 `{"cmd":"keymap",...,"sideKeys":{"left":[...],"right":[...]}}`）、光标回传开关（`{"cmd":"cursor","watch":1}`）、回中（`{"set":"center"}`）、`ping/pong` |
| `MACRO` | 0x05 | 手机 → 电脑 | 宏与组合键 |
| `ACK` | 0x06 | 电脑 → 手机 | 确认 |
| `INPUT` | 0x07 | 手机 → 电脑 | 鼠标增量、按键、滚轮（TCP/UDP 链路下替代蓝牙 HID）；滚轮支持整档 `{"k":"wheel","n":N}` / 横向 `h`，以及像素平滑滚动 `{"k":"wheel","px":x,"py":y}` |

鉴权不是独立包类型：建立 TCP 连接后手机**先发送一行 token 文本**，校验通过才接受后续音频与键鼠事件；UDP 会话号由 TCP 侧下发。

控制面指令采用**一行一个 JSON（`\n` 结尾）**：15 Hz 坐标回传会与参数下发被 TCP 合并进同一次 read，按「一次 read 一个 JSON」解析会整包失败。客户端同时兼容无换行的完整 JSON（括号配平 + 字符串闭合判定）。

详见 `docs/一期协议.md`、`docs/UDP媒体通道_v20261210160237.md`。

## 测试

```powershell
# Windows 端全量测试（协议、Opus 编解码、注入、UDP 会话、GUI 入口）
cd win
.venv\Scripts\python.exe -m pytest -q
```

```bash
# macOS/Linux 跨平台子集（平台适配契约 + 协议 + 配置 + 入口冒烟）
cd win
python -m pytest -q tests/test_protocol.py tests/test_udp_media.py \
  tests/test_multi_device.py tests/test_touchpad_cfg.py \
  tests/test_platform_adapter.py tests/test_entrypoints.py

# 控制面手工联调
curl http://127.0.0.1:5007/api/status

# Android 端（飞鼠滤波、卡边判定、HID 分段）
cd ../android
flutter test
```

`flutter analyze` 目前有 2 个 `unused_field` 警告（`lib/widgets/ptt_button.dart`）和 2 条 `touchpad_gesture.dart` 风格提示，无编译错误，未纳入 CI 阻断项；`flutter test` 48 项全部通过，功能测试不受影响。

飞鼠算法的单测覆盖：静止零漂移、慢速连续输出无长空档、dt 抖动总位移差 < 20%、超长采样间隔不丢位移、灵敏度线性、软死区连续、恒定零偏 0.022 rad/s 跑 10 s 累计 < 40 px、慢速平移不被误学、松手后保持静止零位移、锚定语义拆分（按下/松手/卡边/静止回收）。

## CI/CD 自动化构建

`.github/workflows/build.yml` 定义了三条并行流水线，**全部在 GitHub 托管的 Actions runner 上执行**，不依赖本地机器：

| 触发 | Windows 作业 | macOS 作业 | Android 作业 |
|---|---|---|---|
| `push` 到 `main` / Pull Request / 手动触发 | Python 3.13 + 全量 `pytest` + `voxtap.spec` 单文件 exe + portable zip | Python 3.13 + 跨平台测试子集 + `server.spec` onedir 打包 | Flutter 3.50.1 + JDK 17 + `flutter test` + debug APK；配置签名 Secrets 时同时构建 signed release APK（正常包） |
| 打 `v*` 标签 | 三个作业产物合并为 GitHub Release | 同上 | 同上 |

自动更新：Windows 端「检查更新」与 Android 端「设置 → 关于 → 更新」通过 GitHub Releases 最新版本判断是否有更新；有新版时可一键下载并安装（Windows 下载 `szvoxap-windows-v<版本>.zip` 解压后启动新版本，Android 下载 APK 并拉起系统安装器，需允许「安装未知应用」）。Release 由推送 `v*` 标签触发自动创建。

CI 产物从 Actions 运行页的 **Artifacts** 下载（每次构建明确区分 4 类安装/使用包，另含 macOS 后端）：

- `windows-x64-exe`：Windows x64 单文件安装版 `szVoxTap_v<版本>_<14位时间戳>.exe`
- `windows-x64-zip`：Windows x64 便携版 `szVoxTap_v<版本>_<14位时间戳>_portable.zip`（内含 `portable.flag` 与使用说明，配置/日志写在同目录 `SzVoxTapData/`）
- `android-debug`：Android Debug 包 `szVoxTap_v<版本>_<14位时间戳>_debug.apk`
- `android-release`：Android 正常包（signed release）`szVoxTap_v<版本>_<14位时间戳>.apk`；需在仓库 Secrets 配置 `ANDROID_KEYSTORE_BASE64`、`ANDROID_KEYSTORE_PASSWORD`、`ANDROID_KEY_ALIAS`、`ANDROID_KEY_PASSWORD`（对应本地 `android/android/key.properties` 与 `release.keystore`），未配置时跳过并输出 warning
- `szvoxap-macos-server`：跨平台后端 + Web 控制台（`szvoxap-server_v<版本>_<14位时间戳>/`，直接运行同名可执行文件）

> `win/third_party/DoubaoVoiceIME/` 是上游识别引擎与 `opus.dll` 的本地只读引用，按 `.gitignore` 不入库。Windows CI 缺少 `opus.dll` 时会跳过 `tests/test_opus.py` 及 `test_send_ctrl_is_newline_delimited`；云端产物不含第三方 ASR 引擎与 Opus 运行库，macOS 侧依赖系统 libopus（`brew install opus`）。本地完整打包需自行放回该目录后执行 `pyinstaller --clean voxtap.spec`（Windows）或 `pyinstaller --clean server.spec`（macOS）。

## 仓库结构

```text
szVoxTap/
├─ .github/workflows/build.yml   CI/CD：Windows exe + macOS server + Android APK + 标签 Release
├─ android/                 Flutter 工程（UI + 原生 Kotlin：HID / TCP / UDP / 音频）
│  ├─ lib/services/         飞鼠滤波、光标回传、HID 封装、传输与配置
│  ├─ lib/widgets/          触控板、三键条、控制区
│  └─ test/                 纯 Dart 单测（算法与回传判定）
├─ win/                     电脑端共享后端 + 双前端（Python）
│  ├─ voxtap_win/
│  │  ├─ platform/         Windows / macOS / Linux 平台适配器
│  │  ├─ control_api.py     HTTP REST + SSE 控制面
│  │  ├─ server.py          无 GUI 后端入口
│  │  ├─ runtime.py         共享业务逻辑（双前端复用）
│  │  ├─ asr.py / asr_backends.py / opus_dec.py / postproc.py
│  │  └─ gui.py / cli.py / inject.py（Windows 前端与兼容层）
│  ├─ webui/                浏览器控制台（index.html / app.js / style.css）
│  ├─ tests/                协议、编解码、注入、回传、平台契约与入口自检
│  ├─ launch_server.py      PyInstaller 后端入口
│  ├─ server.spec           跨平台后端打包配置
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
6. **Linux 仅接口占位**：`LinuxAdapter` 不注入键鼠、不读光标；Wayland 无全局光标坐标也是后续接入的硬约束。
7. **macOS 依赖系统授权与 libopus**：辅助功能/麦克风权限需手动授予；系统未装 libopus 时语音链路不可用。
8. **CI 产物不含上游 ASR 引擎**：许可证未核对前不入库，详见上文 CI/CD 说明。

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
| `docs/可复制经验与踩坑记录_v20261215155236.md` | 构建/网络/飞鼠/UI/CI 的可复用经验与踩坑（现象→根因→解法） |

## 开源参考与致谢

本项目站在以下开源项目与工具的肩膀上，相关思路或代码在本地实现中有所参考：

| 项目 / 工具 | 用途 | 链接 |
|---|---|---|
| DoubaoVoiceIME | 上游语音识别引擎与 `opus.dll` 的本地只读引用；多引擎切换（本地 SDK / 豆包 / 千问 / 微信 / 百度 / 讯飞）、热词替换、智能整理、注入校验与失败剪贴板兜底的参考；ASR 实现来源 | https://github.com/yc-2018/DoubaoVoiceIME |
| DoubaoVoiceIME-live-inject | 识别中间结果直接上屏（公共前缀差分 + 退格修正、结束只补标点/热词最终修正、取消撤回）与实时上屏思路的参考 | https://github.com/username-main/DoubaoVoiceIME-live-inject |
| tranvoice | 手机语音转文字直送电脑光标（局域网、不走云端、手机浏览器免装 App）；配对二维码与令牌/Origin 校验、端口自适应、ACK 回报、Windows 剪贴板粘贴与 macOS `pbcopy`+`osascript` 注入路径的参考 | https://github.com/d0odLe/tranvoice |
| MoteDeck | 遥控器按键映射与语音输入中枢；单击/双击/长按语义映射、按应用切换按键布局、`SendInput`/WinUHid/Interception 多注入后端、语音输入与注入兜底的参考 | https://github.com/HZDavy/MoteDeck |
| VibePad | 手柄操控 AI 编程助手（Claude Code / Codex CLI）；双图层映射、Smart Paste、摇杆死区与迟滞、按 press/release/hold-to-talk 触发的离屏交互参考 | https://github.com/ignatovv/VibePad |
| AirMouse（Siddz-17） | 飞鼠动态零偏、连续死区、自适应平滑、弹道曲线与亚像素累积的整体思路 | https://github.com/Siddz-17/AirMouse |
| AirMouse（cornradio） | 手机浏览器即触控板/键盘/陀螺仪飞鼠、免装 App；单指/双指/三指手势、三指拖拽、触控板逻辑模块化与飞鼠微小动作滤除的参考 | https://github.com/cornradio/AirMouse |
| Gyro4All / GyroLib | 漂移只在静止期更新、速度死区与低速衰减的参数化做法 | https://github.com/gfgerard/gyro4all |
| EvilKey-firmware | 触控区 `HOLD TO MOVE` 的 UI 布局参考（`docs/AIR_MOUSE.md`） | https://github.com/mwr666/EvilKey-firmware |
| Flutter / Dart | Android 端 UI 与跨平台框架 | https://github.com/flutter/flutter |
| PyQt5 | Windows 伴侣图形界面 | https://www.riverbankcomputing.com/software/pyqt/ |
| PyInstaller | Windows exe 打包 | https://github.com/pyinstaller/pyinstaller |
| bleak | 电脑端 BLE 相关能力 | https://github.com/hbldh/bleak |
| qrcode | 二维码矩阵生成（不依赖 PIL） | https://github.com/lincolnloop/python-qrcode |
| GitHub Actions | 云端 CI/CD：`checkout` / `setup-python` / `setup-java` / `flutter-action` / `action-gh-release` | https://github.com/features/actions |

AirMouse（Siddz-17）、Gyro4All/GyroLib、EvilKey-firmware 等飞鼠相关参考项目的链接见上表；各参考项目仅借鉴思路与交互设计，不代表直接复制其代码或包含其文件，具体许可证与使用限制以各自仓库为准。

Steam Input 的 `Hold to Enable Gyro` 与 ratcheting 交互模型也影响了飞鼠的启停设计，但它不是开源软件，详见[空中鼠标算法](#空中鼠标算法)中的说明。

## 合规

本项目根目录已有 `LICENSE`（Apache License 2.0）。

语音识别引擎引用上游非官方项目及其 SDK，`win/third_party/` 仅用于本地运行与本地打包，不入库；发布前请自行核对上游许可证，并确认分发物是否满足相应许可要求。
