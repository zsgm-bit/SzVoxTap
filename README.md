# szVoxTap 声控版

手机是你的触控板、宏键盘和第二支麦克风。

> **仓库位置**：`C:\dev\szvoxap`（唯一工作副本，git 主分支 `main`）。
> 放在 ASCII 路径是硬要求——AGP 生成的 CMake JSON 对中文路径转义有缺陷，
> 工程放在 `软件开发\...` 这类中文目录下会直接构建失败。
> 桌面旧路径 `…\软件开发\szVoxTap` 已用目录联接指回这里；若尚未建立，
> 运行 `tools\fix_desktop_path_v20261210104500.bat` 即可（需先关闭占用该目录的程序）。

Android 手机通过蓝牙同时扮演两个角色：**经典蓝牙 HID 鼠标/键盘**（Windows 免驱接管光标与宏按键）和 **BLE 数据通道**（把 16kHz Opus 音频流送到电脑）。电脑端用 Python 接收音频、复用 [DoubaoVoiceIME](https://github.com/yc-2018/DoubaoVoiceIME) 的识别引擎做流式转写，再经热词/标点/智能整理后注入当前光标位置。

```
┌─────────────── Android（Flutter + 原生） ───────────────┐
│ 触控板   宏键盘   [按住说话]                            │
│   │        │          │                                │
│   ├─ BluetoothHidDevice（BR/EDR）──► Windows HID 驱动   │
│   └─ GattServer + AudioRecord/MediaCodec(Opus)          │
└───────────────────────┬─────────────────────────────────┘
                        │ BLE Notify
┌───────────────────────▼──── Windows（Python CLI） ──────┐
│ Bleak → StreamParser → Opus 解码 → ASR 引擎（5 个可选）  │
│      → 热词/标点 → api_smart 智能整理 → 剪贴板 + Ctrl+V  │
└─────────────────────────────────────────────────────────┘
```

## v2 连接与安全（当前实现）

实际主链路是「电脑 TCP Server + 手机 TCP Client」，BLE/HID 为可选通道：

```powershell
cd C://dev//szvoxap//win
.venv\Scripts\python.exe -m voxtap_win            # 默认 TCP Server
.venv\Scripts\python.exe -m voxtap_win --port 6000
```

- 每次启动会生成**随机 token**，连接码与二维码都带 `token=`；手机连上后先发一行 token 才允许发音频/键鼠事件。旧连接码在电脑重启后自动失效。
- 浏览器扫配对链接时需在电脑端显示的 **6 位配对 PIN** 才能拿到二维码；App 内直接扫电脑二维码无需输入。
- 默认只监听「主网卡 IP + 127.0.0.1」（USB `adb reverse` 走回环），不监听 `0.0.0.0`。确需跨网段/公网时显式加 `--bind-all`，并自行保证网络安全。
- `release` 构建不再使用 debug 签名。先放 `android/app/release.keystore`，或在 `android/key.properties` / 环境变量 `VOXTAP_KEYSTORE`、`VOXTAP_STORE_PASSWORD`、`VOXTAP_KEY_ALIAS`、`VOXTAP_KEY_PASSWORD` 中配置；未配置时构建会直接失败。
- 飞鼠算法参考 [Siddz-17/AirMouse](https://github.com/Siddz-17/AirMouse)：动态零偏、连续死区、自适应平滑、弹道曲线与亚像素累积，设置页「飞鼠」可实时调灵敏度/平滑/反向/箭头颜色。

## 目录

```
szvoxap/                   ← C://dev//szvoxap/n├─ android/                  Flutter 工程（UI + 原生 BLE/HID/音频）
├─ win/                      Windows 伴侣（Python 3.13 CLI）
│  ├─ voxtap_win/            protocol / ble_client / opus_dec / asr / postproc / inject / cli
│  ├─ tests/                 协议、Opus 编解码、鼠标按键注入单测
│  └─ third_party/DoubaoVoiceIME/   上游引擎（只读引用，不随产物分发）
├─ tools/                   环境维护脚本（桌面路径归并等）
└─ docs/                     一期协议.md、联调手册.md、screenshots/
```

## 快速开始（Windows 端，无需手机）

```powershell
cd C://dev//szvoxap//win
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt

# 离线验证整条链路：wav → 识别 → 打印（不注入）
.venv\Scripts\python.exe -m voxtap_win.cli --wav tests\samples\speech16k.wav --no-inject --verbose

# 连接手机（先保证手机端已开始广播）
.venv\Scripts\python.exe -m voxtap_win.cli --list
.venv\Scripts\python.exe -m voxtap_win.cli --connect --engine doubao_api
```

常用参数：

| 参数 | 说明 |
|---|---|
| `--engine doubao_api\|qwen\|wetype\|baidu\|ifly` | 识别引擎，默认豆包云端 API |
| `--smart` | 识别后再走豆包智能整理 |
| `--no-inject` | 只识别不注入 |
| `--punctuation keep_all\|remove_period\|remove_trailing\|space_replace` | 标点格式 |
| `--hotwords PATH` | 热词文件（默认当前目录 `hotwords.txt`） |
| `--pointer hid\|gatt` | hid=手机发 HID；gatt=电脑端 SendInput 兜底 |

## 快速开始（Android 端）

```powershell
cd C://dev//szvoxap//android
flutter pub get
flutter run            # 真机调试
flutter analyze
```

App 首次启动会申请蓝牙扫描/广播/连接与录音权限；设置页可切换语音输入模式（一期默认模式 3，模式 1/2 为占位）。

### 本机已安装的工具链

| 组件 | 路径 / 版本 |
|---|---|
| Flutter | `C:\dev\flutter`（3.50.1 stable，Dart 3.14） |
| JDK | `C:\dev\jdk17\jdk-17.0.2`（17.0.2） |
| Android SDK | `C:\dev\android-sdk`（仅 cmdline-tools，平台包待装） |
| Python | `win\.venv`（3.13） |

首次构建 APK 前需要接受 Android SDK 许可并安装平台包（许可确认必须由你本人执行）：

```powershell
$env:JAVA_HOME='C:\dev\jdk17\jdk-17.0.2'
$env:ANDROID_HOME='C:\dev\android-sdk'
$env:ANDROID_SDK_ROOT='C:\dev\android-sdk'
C:\dev\android-sdk\cmdline-tools\latest\bin\sdkmanager.bat --licenses
C:\dev\android-sdk\cmdline-tools\latest\bin\sdkmanager.bat "platform-tools" "platforms;android-34" "build-tools;34.0.0"

cd C://dev//szvoxap//android
$env:PUB_HOSTED_URL='https://mirrors.cloud.tencent.com/dart-pub'
$env:FLUTTER_STORAGE_BASE_URL='https://mirrors.cloud.tencent.com/flutter'
flutter build apk --debug
```


## 运行测试

```powershell
cd C://dev//szvoxap//win
.venv\Scripts\python.exe -m pytest tests -q
```

## 一期范围

- ✅ 手机采集/编码 → BLE → 电脑解码 → 流式识别 → 整理 → 注入（已跑通离线链路）
- ✅ 协议、GATT、HID 报告描述符定义与两端实现
- ⏳ 触控板/宏键盘 UI 与 HID 真机联调
- ⏳ 模式 1（系统输入法文字）与模式 2（手机本地 ASR）仅占位

## 合规

上游 DoubaoVoiceIME 为非官方项目，`app/dll` 为豆包 SDK，`third_party/` 只用于本地运行引用，不随本项目产物分发。详见上游 `THIRD_PARTY_NOTICES.md`。
