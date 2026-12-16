# szVoxTap 声控版


> **安卓手机作为 Windows 的无线语音输入+外设终端。口述文字直接落到电脑光标，同时兼任触控板、空中飞鼠、宏键盘。**

English: Turn your Android phone into a wireless voice input and HID peripheral for Windows. Dictate text directly to your cursor, and use it as a touchpad, air mouse and macro keyboard.

## 适用场景
- Vibe Coding、AI 对话、写提示词、长文本录入：口述直接输出到光标，热词修正，自动整理文本。
- 大屏、远距离、躺卧操控电脑：手机替代鼠标，触控板+空中飞鼠。
- 高频重复快捷键、固定短语：自定义宏按键一键下发。
- 光标辅助定位：桌面缩略预览、屏幕边缘提示、一键光标回中。

## 当前能力状态
| 能力 | 状态 |
|---|---|
| 蓝牙 HID（免驱键鼠） | ✅ 完成 |
| TCP/UDP 网络直连（双向，支持光标回传） | ✅ 完成 |
| USB adb reverse 有线连接 | ✅ 完成 |
| 流式语音口述输入 | 🟢 基本可用 |
| 宏键盘自定义 | 🟢 基本可用 |
| 触控板手势 | 🟢 基本可用 |
| 空中飞鼠 | 🟢 基本可用 |

## 核心能力 1：语音口述输入（Vibe Coding）
链路：手机按住说话 → 16k 音频 → Opus 编码上行 → Windows 解码 → 流式 ASR → 热词纠错 → 标点/文本整理 → 剪贴板粘贴注入光标。
- 流式识别，边说边出结果。
- 支持引擎切换：`doubao_api`（默认）、qwen、wetype、baidu、ifly；`doubao_sdk` 仅占位，暂未接入本地识别。
- `hotwords.txt` 配置专业词汇、函数名、项目名称。
- `--smart` 自动清理口头冗余、理顺语句。
- 可注入任意支持输入焦点的窗口：IDE、聊天框、文档等。

离线验证语音链路（不注入）：
```powershell
cd win
.venv\Scripts\python.exe -m voxtap_win.cli --wav tests\samples\speech16k.wav --no-inject --verbose
```

## 核心能力 2：无线外设（触控板 / 飞鼠 / 宏键）
### Android 端
- 触控板：单指移动光标、双指滚轮、轻点左键、长按右键；关闭多指手势规避 ROM 抢占。
- 空中飞鼠：按住生效、松手锁定；陀螺仪积分位移，灵敏度、平滑、方向反转可调。
- 独立三键条：左/中/右键+滚轮，支持拖拽。
- 桌面缩略预览：光标实时回传，边缘提示、一键回中。
- 宏键盘：自定义映射，支持双击判定。

### Windows 伴侣
- GUI + CLI 双入口；连接页展示二维码、连接码、网卡选择、端口修改。
- 默认监听本机全部 IPv4 + 127.0.0.1，网卡变更自动重绑定。
- 飞鼠参数按设备独立保存。
- 文本注入使用剪贴板粘贴；键鼠动作调用 `SendInput`，支持多屏坐标。

## 使用方法
### Windows 伴侣
依赖：Python 3.13
```powershell
cd win
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

# 启动
.venv\Scripts\python.exe -m voxtap_win
.venv\Scripts\python.exe -m voxtap_win.cli
```

CLI 参数：
| 参数 | 说明 |
|---|---|
| `--engine` | 指定 ASR 引擎 |
| `--smart` | 开启文本智能整理 |
| `--no-inject` | 仅识别，不写入光标 |
| `--hotwords` | 指定热词文件 |
| `--punctuation` | 标点格式化策略 |

### Android 端
依赖：Flutter 3.50+、JDK17、Android SDK 34
```powershell
cd android
flutter pub get
flutter run
flutter build apk --debug
```
首次运行授予蓝牙、录音权限；蓝牙 HID 需要先在系统蓝牙配对，再在 App 内注册 HID 服务。Release 打包需要签名密钥。

### 连接方式
1. **网络直连**：同一局域网，扫码/填入连接码；防火墙放行 TCP 5005、UDP 5006。
2. **USB 有线**：adb reverse 端口映射；UDP 不可用，自动切 TCP。
3. **蓝牙 HID**：系统蓝牙配对，免电脑程序；单向传输，没有光标回传。

## 已知限制
1. 纯蓝牙 HID 单向，无光标回传、缩略图、边缘提示。
2. 飞鼠为相对映射，光标顶屏后增量丢失，依靠回传提示+重锚缓解，无绝对定位。
3. USB adb reverse 模式 UDP 不可用。
4. 部分厂商 ROM 抢占多指手势，使用独立按键条规避。
5. 当前语音识别依赖云端 API，本地离线识别暂未实现。

## 文档
- `docs/语音输入可复刻SOP_v20261216121907.md`：语音输入全链路可复刻 SOP（采集→编码→传输→ASR→注入，含实测验收与踩坑）。
- `docs/可复制经验与踩坑记录_v20261215155236.md`：构建/网络/飞鼠/UI/CI 的可复用经验与踩坑（现象→根因→解法）。

## 开源参考与致谢
本项目参考了以下开源项目的设计思路与实现经验，感谢原作者公开分享：

| 项目 | 参考方向 | 链接 |
|---|---|---|
| MoteDeck | 遥控器按键映射、语音输入、按应用切换配置 | https://github.com/HZDavy/MoteDeck |
| DoubaoVoiceIME | 豆包语音识别引擎与 `opus.dll` 的本地引用来源 | https://github.com/yc-2018/DoubaoVoiceIME |
| tranvoice | 局域网手机语音转文字、二维码配对与 token 校验 | https://github.com/d0odLe/tranvoice |
| VibePad | 手柄按键映射、双层级按键、摇杆死区/重复策略 | https://github.com/ignatovv/VibePad |
| AirMouse（cornradio） | 免 App 远程触控板/键盘/语音/宏按键与飞鼠实现 | https://github.com/cornradio/AirMouse |

## 许可
主仓库：Apache License 2.0。
第三方语音 SDK、Opus 组件仅本地使用，未入库；对外分发前自行核验上游许可。
