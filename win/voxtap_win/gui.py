# -*- coding: utf-8 -*-
"""szVoxTap 电脑端图形界面（PyQt5）。

启动：
    python -m voxtap_win.gui

界面结构：左侧 64px 图标栏（设备 / 按键 / 语音 / 日志）+ 右侧 QStackedWidget 四页。
业务逻辑全部在 runtime.ServerRuntime，本文件只负责呈现与少量本地配置。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

try:
    from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal
    from PyQt5.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPixmap
    from PyQt5.QtWidgets import (
        QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDialog,
        QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel,
        QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
        QSizePolicy, QSlider, QSpinBox, QStackedWidget, QTextBrowser,
        QToolButton, QVBoxLayout, QWidget,
    )
except ImportError:  # pragma: no cover
    sys.stderr.write(
        "未安装 PyQt5，请先执行：pip install PyQt5\n"
        "也可以继续用命令行模式：python -m voxtap_win\n")
    raise SystemExit(2)

from .keymap import BUTTONS, PRESSES, get_keymap
from .runtime import ServerRuntime
from .helptext import as_html as help_html

APP_ID = "szvoxtap.desktop.gui"
APP_VERSION = "0.5.0"
ASSETS = Path(__file__).with_name("assets")
ICON_PATH = ASSETS / "app.png"
LOG_DIR = Path(os.getenv("APPDATA") or str(Path.home())) / "szVoxTap"

# 左侧图标栏：(符号, 中文名, tooltip, 页面标题, 副标题)
NAV = [
    ("⌂", "设备", "设备：遥控器、服务与驱动行为", "设备", "遥控器、服务与驱动行为"),
    ("⌨", "按键", "按键：手机按键 → 电脑按键的映射", "按键映射", "为每个按键设置动作"),
    ("◎", "语音", "语音：识别引擎与外部联动", "语音", "识别引擎与外部联动"),
    ("≡", "日志", "运行日志：最近的连接、按键与语音记录",
     "运行日志", "最近的连接、按键与语音记录"),
]

# 运行日志：内存里保留的条数上限，以及条数下拉的候选值
LOG_LIMIT = 5000
LOG_COUNTS = [50, 100, 200, 500]
LOG_PAGE = 3

# 手机主界面布局：左列三键 / 中间方向盘 / 右列三键（顺序即手机上从上到下）
PHONE_LEFT = ["home", "fn", "space"]
PHONE_RIGHT = ["esc", "custom3", "custom2"]
# 圆形键面上直接用图形/文字表达，其余键面显示当前单击绑定的值
PHONE_GLYPH = {"up": "↑", "down": "↓", "left": "←", "right": "→",
               "ok": "OK", "voice": "🎤", "fn": "Fn"}

# 外观下拉：(显示文案, 存储值)
THEME_OPTIONS = [("跟随系统", "system"), ("浅色", "light"), ("深色", "dark")]

UI_FILE = LOG_DIR / "ui.json"


def load_ui_config() -> dict:
    """读 %APPDATA%\\szVoxTap\\ui.json，读不到就返回空字典。"""
    try:
        data = json.loads(UI_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def save_ui_config(data: dict) -> None:
    try:
        UI_FILE.parent.mkdir(parents=True, exist_ok=True)
        UI_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    except Exception:
        pass


def load_theme() -> str:
    theme = load_ui_config().get("theme")
    return theme if theme in ("dark", "light", "system") else "system"


def save_theme(theme: str) -> None:
    data = load_ui_config()
    data["theme"] = theme
    save_ui_config(data)


def system_theme() -> str:
    """读注册表判断系统应用配色；1 → 浅色，0 → 深色，读不到当深色。"""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        try:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        finally:
            winreg.CloseKey(key)
        return "light" if int(value) else "dark"
    except Exception:
        return "dark"


def resolve_theme(setting: str) -> str:
    if setting == "system":
        return system_theme()
    return setting if setting in ("dark", "light") else "dark"


def app_icon() -> QIcon:
    return QIcon(str(ICON_PATH)) if ICON_PATH.exists() else QIcon()


def set_app_user_model_id() -> None:
    """让任务栏用我们自己的图标，而不是 python.exe 的图标。"""
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


# 两套配色的色值表：QSS 与内联样式（圆点、徽标等）共用，避免出现「白字白底」
PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "window": "#0f1116", "card": "#151821", "border": "#232833",
        "input": "#0b0d12", "inputBorder": "#262b36",
        "text": "#d5dbe5", "strong": "#eef2f8", "muted": "#6e7686",
        "primary": "#00b578", "onPrimary": "#04140d",
        "selBg": "#1c2230", "side": "#0f1116", "sideSel": "#1c2230",
        "hover": "#232a36", "value": "#7fd4a8",
        "chipBg": "#171b24", "chipBorder": "#262b36",
        "dangerBg": "#3a1d22", "dangerBorder": "#5c2a31", "dangerText": "#ff8a92",
        "okBg": "#0d2b20", "okBorder": "#14513a", "okText": "#3ce09b",
        "dotOff": "#3a4150", "phone": "#12151d",
    },
    "light": {
        "window": "#f4f5f7", "card": "#ffffff", "border": "#e3e6ec",
        "input": "#ffffff", "inputBorder": "#dfe3ea",
        "text": "#1b1f27", "strong": "#1b1f27", "muted": "#6b7280",
        "primary": "#00b578", "onPrimary": "#ffffff",
        "selBg": "#eaf7f1", "side": "#eceef2", "sideSel": "#dfe3ea",
        "hover": "#f0f2f5", "value": "#0b7f57",
        "chipBg": "#f0f2f5", "chipBorder": "#dfe3ea",
        "dangerBg": "#fdecee", "dangerBorder": "#f3c2c7", "dangerText": "#d33b4a",
        "okBg": "#e8f8f0", "okBorder": "#b7e6d0", "okText": "#0a8f5f",
        "dotOff": "#c3c9d4", "phone": "#ffffff",
    },
}

DARK_QSS = """
QWidget { background:#0f1116; color:#d5dbe5;
          font-family:'Microsoft YaHei UI','Segoe UI'; font-size:12px; }
QLabel { background:transparent; }
QLabel#pageTitle { font-size:20px; font-weight:700; color:#eef2f8; }
QLabel#title { font-size:15px; font-weight:600; color:#e8edf5; }
QLabel#cardTitle { font-size:13px; font-weight:600; color:#e2e8f2; }
QLabel#hint  { color:#6e7686; font-size:11px; }
QLabel#strong { color:#dbe2ec; font-size:12px; }
QLabel#keyName { font-size:22px; font-weight:700; color:#eef2f8; }
QLabel#keyValue { font-family:Consolas,'Cascadia Mono'; font-size:16px; color:#7fd4a8; }
QLabel#pressName { color:#6e7686; font-size:12px; }
QLabel#qr { background:#0b0d12; border:1px solid #232833; border-radius:8px;
            color:#6e7686; font-size:11px; }
QLabel#fieldLabel { font-size:13px; font-weight:600; color:#e2e8f2; }
QLabel#cardHint { font-size:12px; color:#8b94a3; }
QLabel#valueText { font-family:Consolas,'Cascadia Mono'; font-size:12px; color:#7fd4a8; }

QFrame#card  { background:#151821; border:1px solid #232833; border-radius:12px; }
QFrame#side  { background:#0f1116; border-right:1px solid #232833; }
QFrame#strip { background:#0b0d12; border-top:1px solid #232833; }
QFrame#thumb { background:#0b0d12; border:1px solid #262b36; border-radius:12px; }
QFrame#thumbDot { background:#2b323e; border:none; border-radius:6px; }
QFrame#phone { background:#12151d; border:1px solid #2b323e; border-radius:24px; }
QWidget#dpad { background:transparent; }

QLineEdit { background:#0b0d12; border:1px solid #262b36; border-radius:6px;
            padding:6px 8px; color:#c9d2de; selection-background-color:#2d6bff; }
QComboBox, QSpinBox { background:#0b0d12; border:1px solid #262b36;
            border-radius:6px; padding:5px 8px; color:#c9d2de; }
QComboBox QAbstractItemView { background:#151821; color:#c9d2de;
            selection-background-color:#22304d; }

QPushButton { background:#1b2029; border:1px solid #2b323e; border-radius:7px;
              padding:7px 16px; color:#cfd7e3; }
QPushButton:hover { background:#232a36; }
QPushButton#primary { background:#00b578; border:none; color:#04140d; font-weight:600; }
QPushButton#primary:hover { background:#12c98a; }
QPushButton#danger { background:#3a1d22; border:1px solid #5c2a31; color:#ff8a92; }
QPushButton#ghost { background:transparent; border:1px solid #2b323e; color:#9aa6b8;
                    padding:5px 12px; font-size:11px; }
QPushButton#ghost:hover { background:#1b2029; color:#cfd7e3; }
QPushButton#value { background:#0b0d12; border:1px solid #262b36; border-radius:8px;
                    padding:4px 2px; color:#7fd4a8; font-family:Consolas,'Cascadia Mono';
                    font-size:11px; }
QPushButton#value:hover { background:#161b24; border-color:#31404f; }

QToolButton#nav { background:transparent; border:none; border-left:3px solid transparent;
                  border-radius:10px; color:#6e7686; font-size:20px; }
QToolButton#nav:hover { background:#161a23; color:#cfd7e3; }
QToolButton#nav:checked { background:#1c2230; border-left:3px solid #00b578;
                          color:#eef2f8; }

QToolButton#phoneKey { background:#1b2029; border:1px solid #2b323e; border-radius:12px;
                       color:#cfd7e3; font-size:13px; font-weight:600; padding:0px; }
QToolButton#phoneKey:hover { background:#232a36; border-color:#3a4453; }
QToolButton#phoneKeyOn { background:#10281f; border:2px solid #00b578; border-radius:12px;
                         color:#7fd4a8; font-size:13px; font-weight:600; padding:0px; }
QToolButton#phoneDir { background:#1b2029; border:1px solid #2b323e; border-radius:24px;
                       color:#cfd7e3; font-size:16px; font-weight:600; padding:0px; }
QToolButton#phoneDir:hover { background:#232a36; border-color:#3a4453; }
QToolButton#phoneDirOn { background:#10281f; border:2px solid #00b578; border-radius:24px;
                         color:#7fd4a8; font-size:16px; font-weight:600; padding:0px; }
QToolButton#phoneOk { background:#1f2530; border:1px solid #2b323e; border-radius:31px;
                      color:#eef2f8; font-size:13px; font-weight:700; padding:0px; }
QToolButton#phoneOk:hover { background:#262e3a; border-color:#3a4453; }
QToolButton#phoneOkOn { background:#10281f; border:2px solid #00b578; border-radius:31px;
                        color:#7fd4a8; font-size:13px; font-weight:700; padding:0px; }
QToolButton#phoneVoice { background:#1b2029; border:1px solid #2b323e; border-radius:28px;
                         color:#cfd7e3; font-size:18px; padding:0px; }
QToolButton#phoneVoice:hover { background:#232a36; border-color:#3a4453; }
QToolButton#phoneVoiceOn { background:#10281f; border:2px solid #00b578; border-radius:28px;
                           color:#7fd4a8; font-size:18px; padding:0px; }

QPlainTextEdit { background:#0b0d12; border:1px solid #232833; border-radius:8px;
                 color:#9fb0c6; font-family:Consolas,'Cascadia Mono'; font-size:11px; }
QPlainTextEdit#logView { background:#0b0d12; border:1px solid #232833; border-radius:8px;
                         color:#c3cddb; font-family:Consolas,'Cascadia Mono';
                         font-size:12px; padding:6px 8px; }
QFrame#logTool { background:transparent; border:none;
                 border-bottom:1px solid #232833; }
QLineEdit#searchBox { background:#0b0d12; border:1px solid #262b36; border-radius:6px;
                      padding:6px 10px; color:#c9d2de; }
QLineEdit#searchBox:focus { border-color:#00b578; }
QComboBox#logCount { background:#0b0d12; border:1px solid #262b36; border-radius:6px;
                     padding:5px 8px; color:#c9d2de; }
QComboBox#logCount QAbstractItemView { background:#151821; color:#c9d2de;
                     selection-background-color:#22304d; }
QPushButton#mini { background:#1b2029; border:1px solid #2b323e; border-radius:7px;
                   padding:5px 14px; color:#cfd7e3; }
QPushButton#mini:hover { background:#232a36; }
QCheckBox { color:#b9c1ce; spacing:8px; }
QCheckBox::indicator { width:32px; height:16px; border-radius:8px;
                       background:#232833; border:1px solid #2b323e; }
QCheckBox::indicator:checked { background:#00b578; border:1px solid #00b578; }

QSlider::groove:horizontal { height:4px; background:#232833; border-radius:2px; }
QSlider::sub-page:horizontal { height:4px; background:#00b578; border-radius:2px; }
QSlider::handle:horizontal { width:14px; height:14px; margin:-6px 0;
                             border-radius:7px; background:#00b578; }
QSlider::handle:horizontal:hover { background:#12c98a; }

QScrollArea { background:transparent; border:none; }
QScrollBar:vertical { background:transparent; width:8px; margin:2px; }
QScrollBar::handle:vertical { background:#2b323e; border-radius:4px; min-height:24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0px; }
"""

LIGHT_QSS = """
QWidget { background:#f4f5f7; color:#1b1f27;
          font-family:'Microsoft YaHei UI','Segoe UI'; font-size:12px; }
QLabel { background:transparent; }
QLabel#pageTitle { font-size:20px; font-weight:700; color:#1b1f27; }
QLabel#title { font-size:15px; font-weight:600; color:#1b1f27; }
QLabel#cardTitle { font-size:13px; font-weight:600; color:#1b1f27; }
QLabel#hint  { color:#6b7280; font-size:11px; }
QLabel#strong { color:#1b1f27; font-size:12px; }
QLabel#keyName { font-size:22px; font-weight:700; color:#1b1f27; }
QLabel#keyValue { font-family:Consolas,'Cascadia Mono'; font-size:16px; color:#0b7f57; }
QLabel#pressName { color:#6b7280; font-size:12px; }
QLabel#qr { background:#ffffff; border:1px solid #e3e6ec; border-radius:8px;
            color:#6b7280; font-size:11px; }
QLabel#fieldLabel { font-size:13px; font-weight:600; color:#1b1f27; }
QLabel#cardHint { font-size:12px; color:#4b5563; }
QLabel#valueText { font-family:Consolas,'Cascadia Mono'; font-size:12px; color:#0b7f57; }

QFrame#card  { background:#ffffff; border:1px solid #e3e6ec; border-radius:12px; }
QFrame#side  { background:#eceef2; border-right:1px solid #e3e6ec; }
QFrame#strip { background:#eceef2; border-top:1px solid #e3e6ec; }
QFrame#thumb { background:#f4f5f7; border:1px solid #e3e6ec; border-radius:12px; }
QFrame#thumbDot { background:#d6dae2; border:none; border-radius:6px; }
QFrame#phone { background:#ffffff; border:1px solid #e3e6ec; border-radius:24px; }
QWidget#dpad { background:transparent; }

QLineEdit { background:#ffffff; border:1px solid #dfe3ea; border-radius:6px;
            padding:6px 8px; color:#1b1f27; selection-background-color:#eaf7f1;
            selection-color:#1b1f27; }
QComboBox, QSpinBox { background:#ffffff; border:1px solid #dfe3ea;
            border-radius:6px; padding:5px 8px; color:#1b1f27; }
QComboBox QAbstractItemView { background:#ffffff; color:#1b1f27;
            selection-background-color:#eaf7f1; selection-color:#1b1f27; }

QPushButton { background:#ffffff; border:1px solid #e3e6ec; border-radius:7px;
              padding:7px 16px; color:#1b1f27; }
QPushButton:hover { background:#f0f2f5; }
QPushButton#primary { background:#00b578; border:none; color:#ffffff; font-weight:600; }
QPushButton#primary:hover { background:#12c98a; }
QPushButton#danger { background:#fdecee; border:1px solid #f3c2c7; color:#d33b4a; }
QPushButton#ghost { background:transparent; border:1px solid #e3e6ec; color:#6b7280;
                    padding:5px 12px; font-size:11px; }
QPushButton#ghost:hover { background:#f0f2f5; color:#1b1f27; }
QPushButton#value { background:#ffffff; border:1px solid #dfe3ea; border-radius:8px;
                    padding:4px 2px; color:#0b7f57; font-family:Consolas,'Cascadia Mono';
                    font-size:11px; }
QPushButton#value:hover { background:#eaf7f1; border-color:#b7e6d0; }

QToolButton#nav { background:transparent; border:none; border-left:3px solid transparent;
                  border-radius:10px; color:#6b7280; font-size:20px; }
QToolButton#nav:hover { background:#e3e6ec; color:#1b1f27; }
QToolButton#nav:checked { background:#dfe3ea; border-left:3px solid #00b578;
                          color:#1b1f27; }

QToolButton#phoneKey { background:#f7f8fa; border:1px solid #e3e6ec; border-radius:12px;
                       color:#1b1f27; font-size:13px; font-weight:600; padding:0px; }
QToolButton#phoneKey:hover { background:#eef1f5; border-color:#d3d9e2; }
QToolButton#phoneKeyOn { background:#eaf7f1; border:2px solid #00b578; border-radius:12px;
                         color:#0b7f57; font-size:13px; font-weight:600; padding:0px; }
QToolButton#phoneDir { background:#f7f8fa; border:1px solid #e3e6ec; border-radius:24px;
                       color:#1b1f27; font-size:16px; font-weight:600; padding:0px; }
QToolButton#phoneDir:hover { background:#eef1f5; border-color:#d3d9e2; }
QToolButton#phoneDirOn { background:#eaf7f1; border:2px solid #00b578; border-radius:24px;
                         color:#0b7f57; font-size:16px; font-weight:600; padding:0px; }
QToolButton#phoneOk { background:#f2f4f8; border:1px solid #dfe3ea; border-radius:31px;
                      color:#1b1f27; font-size:13px; font-weight:700; padding:0px; }
QToolButton#phoneOk:hover { background:#eaeef4; border-color:#d3d9e2; }
QToolButton#phoneOkOn { background:#eaf7f1; border:2px solid #00b578; border-radius:31px;
                        color:#0b7f57; font-size:13px; font-weight:700; padding:0px; }
QToolButton#phoneVoice { background:#f7f8fa; border:1px solid #e3e6ec; border-radius:28px;
                         color:#1b1f27; font-size:18px; padding:0px; }
QToolButton#phoneVoice:hover { background:#eef1f5; border-color:#d3d9e2; }
QToolButton#phoneVoiceOn { background:#eaf7f1; border:2px solid #00b578; border-radius:28px;
                           color:#0b7f57; font-size:18px; padding:0px; }

QPlainTextEdit { background:#ffffff; border:1px solid #e3e6ec; border-radius:8px;
                 color:#3b4250; font-family:Consolas,'Cascadia Mono'; font-size:11px; }
QPlainTextEdit#logView { background:#ffffff; border:1px solid #e3e6ec; border-radius:8px;
                         color:#2b3240; font-family:Consolas,'Cascadia Mono';
                         font-size:12px; padding:6px 8px; }
QFrame#logTool { background:transparent; border:none;
                 border-bottom:1px solid #e3e6ec; }
QLineEdit#searchBox { background:#ffffff; border:1px solid #dfe3ea; border-radius:6px;
                      padding:6px 10px; color:#1b1f27;
                      selection-background-color:#eaf7f1; selection-color:#1b1f27; }
QLineEdit#searchBox:focus { border-color:#00b578; }
QComboBox#logCount { background:#ffffff; border:1px solid #dfe3ea; border-radius:6px;
                     padding:5px 8px; color:#1b1f27; }
QComboBox#logCount QAbstractItemView { background:#ffffff; color:#1b1f27;
                     selection-background-color:#eaf7f1; selection-color:#1b1f27; }
QPushButton#mini { background:#ffffff; border:1px solid #e3e6ec; border-radius:7px;
                   padding:5px 14px; color:#1b1f27; }
QPushButton#mini:hover { background:#f0f2f5; }
QCheckBox { color:#1b1f27; spacing:8px; }
QCheckBox::indicator { width:32px; height:16px; border-radius:8px;
                       background:#dfe3ea; border:1px solid #cbd2dc; }
QCheckBox::indicator:checked { background:#00b578; border:1px solid #00b578; }

QSlider::groove:horizontal { height:4px; background:#dfe3ea; border-radius:2px; }
QSlider::sub-page:horizontal { height:4px; background:#00b578; border-radius:2px; }
QSlider::handle:horizontal { width:14px; height:14px; margin:-6px 0;
                             border-radius:7px; background:#00b578; }
QSlider::handle:horizontal:hover { background:#12c98a; }

QScrollArea { background:transparent; border:none; }
QScrollBar:vertical { background:transparent; width:8px; margin:2px; }
QScrollBar::handle:vertical { background:#c9cfd9; border-radius:4px; min-height:24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0px; }
"""

ENGINES = [
    ("豆包 API（推荐）", "doubao_api"),
    ("豆包本地 SDK", "doubao_sdk"),
    ("微信", "wetype"),
    ("通义千问", "qwen"),
    ("百度", "baidu"),
    ("讯飞", "ifly"),
]

LANGUAGES = [("中文", "zh"), ("英文", "en"), ("中英混合", "mix")]
INJECT_MODES = [("剪贴板粘贴", "paste"), ("逐字输入", "type")]


def make_qr_pixmap(text: str, size: int = 260) -> QPixmap:
    """用 qrcode 生成 QR 模块矩阵，直接画成 QPixmap（不依赖 PIL）。

    模块边长取整数像素，避免手机上出现"糊成一团"导致扫不出来。
    """
    try:
        import qrcode
    except ImportError:
        return QPixmap()
    qr = qrcode.QRCode(border=2)
    qr.add_data(text)
    qr.make(fit=True)
    modules = qr.modules
    n = len(modules)
    quiet = 2  # 静区，单位=模块
    total = n + quiet * 2
    cell = max(2, size // total)
    canvas = cell * total
    img = QImage(canvas, canvas, QImage.Format_RGB32)
    img.fill(QColor("#ffffff"))
    painter = QPainter(img)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#000000"))
    for y, row in enumerate(modules):
        for x, on in enumerate(row):
            if on:
                painter.drawRect((x + quiet) * cell, (y + quiet) * cell,
                                 cell, cell)
    painter.end()
    return QPixmap.fromImage(img)


class Bridge(QObject):
    log = pyqtSignal(str)
    status = pyqtSignal(dict)
    stats = pyqtSignal(dict)
    text = pyqtSignal(str, bool, str)
    partial = pyqtSignal(str)


class KeyCaptureDialog(QDialog):
    """弹出后按任意键，取它的虚拟键码作为绑定。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.vks: list[int] | None = None
        self.setModal(True)
        self.resize(340, 140)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 12)
        lay.setSpacing(10)
        lbl = QLabel("请按下要绑定的按键\n（按 Esc 取消录入）")
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setObjectName("title")
        lbl.setStyleSheet("font-size:13px;")
        lay.addWidget(lbl)
        row = QHBoxLayout()
        row.addStretch(1)
        btn = QPushButton("取消")
        btn.clicked.connect(self.reject)
        row.addWidget(btn)
        lay.addLayout(row)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.reject()
            return
        vk = int(event.nativeVirtualKey() or 0)
        if not vk:
            # 极少数情况拿不到原生键码，退回 Qt 键值换算
            qt = event.key()
            if Qt.Key_A <= qt <= Qt.Key_Z:
                vk = 0x41 + (qt - Qt.Key_A)
            elif Qt.Key_0 <= qt <= Qt.Key_9:
                vk = 0x30 + (qt - Qt.Key_0)
            elif Qt.Key_F1 <= qt <= Qt.Key_F12:
                vk = 0x70 + (qt - Qt.Key_F1)
        if vk:
            self.vks = [vk]
            self.accept()


class HelpDialog(QDialog):
    """帮助窗口：界面上删掉的说明文字都收在这里。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("帮助 · szVoxTap")
        self.setMinimumSize(640, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        head = QHBoxLayout()
        title = QLabel("帮助")
        f = QFont("Microsoft YaHei UI", 14)
        f.setBold(True)
        title.setFont(f)
        head.addWidget(title)
        head.addStretch(1)
        lay.addLayout(head)

        view = QTextBrowser()
        view.setOpenExternalLinks(False)
        view.setHtml(help_html())
        lay.addWidget(view, 1)

        btn = QPushButton("关闭")
        btn.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(btn)
        lay.addLayout(row)


class MainWindow(QWidget):
    """左侧图标栏 + 四个页面（设备 / 按键 / 语音 / 日志）。"""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("szVoxTap · 电脑端")
        self.setWindowIcon(app_icon())
        self.resize(1040, 700)
        self.setMinimumSize(980, 660)

        self.runtime: ServerRuntime | None = None
        self._closing = False
        self._connected = False
        self._button_names = dict(BUTTONS)
        self._phone_keys: dict[str, QToolButton] = {}
        self._detail_values: dict[str, QLabel] = {}
        self._current_key = BUTTONS[0][0]
        # 运行日志缓冲：只在界面侧保留，不落盘、不影响 runtime
        self._log_lines: list[str] = []
        # 已接入设备（多设备：{id,name,peer}），由 runtime 状态推送
        self._devices: list[dict] = []

        self._theme_setting = load_theme()
        self._theme = resolve_theme(self._theme_setting)
        self.setStyleSheet(DARK_QSS if self._theme == "dark" else LIGHT_QSS)

        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

        self.bridge = Bridge()
        self.bridge.log.connect(self._append_log)
        self.bridge.status.connect(self._on_status)
        self.bridge.stats.connect(self._on_stats)
        self.bridge.text.connect(self._on_text)
        self.bridge.partial.connect(self._on_partial)

        self._build_ui()
        self._sync_theme_combo()
        self._refresh_keys()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh_codes)
        self._timer.start(1000)

        # 打开界面即自动开始监听，省得再点一次“启动服务”
        QTimer.singleShot(200, self._start)

    # ------------------------------------------------------------ 骨架
    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_sidebar())

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._device_page())
        self.stack.addWidget(self._keys_page())
        self.stack.addWidget(self._voice_page())
        self.stack.addWidget(self._log_page())
        right.addWidget(self.stack, 1)
        right.addWidget(self._build_status_strip())
        root.addLayout(right, 1)

        self.stack.setCurrentIndex(0)
        self._nav_buttons[0].setChecked(True)

        if hasattr(self, "cb_theme"):
            self.cb_theme.currentIndexChanged.connect(self._on_theme_changed)

    def _build_sidebar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("side")
        bar.setFixedWidth(64)
        lay = QVBoxLayout(bar)
        lay.setContentsMargins(6, 14, 6, 12)
        lay.setSpacing(8)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._nav_buttons: list[QToolButton] = []
        for index, (symbol, name, tip, _title, _sub) in enumerate(NAV):
            btn = QToolButton()
            btn.setObjectName("nav")
            btn.setText(symbol)
            btn.setToolTip("%s\n%s" % (name, tip))
            btn.setCheckable(True)
            btn.setFixedSize(52, 46)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setAccessibleName(name)
            btn.clicked.connect(lambda _=False, i=index: self._go_page(i))
            self._nav_group.addButton(btn, index)
            self._nav_buttons.append(btn)
            lay.addWidget(btn, 0, Qt.AlignHCenter)

        lay.addStretch(1)

        btn_help = QToolButton()
        btn_help.setObjectName("nav")
        btn_help.setText("?")
        btn_help.setToolTip("帮助\n界面说明都在这里")
        btn_help.setFixedSize(52, 40)
        btn_help.setCursor(Qt.PointingHandCursor)
        btn_help.clicked.connect(self._open_help)
        lay.addWidget(btn_help, 0, Qt.AlignHCenter)

        self.side_dot = QLabel()
        self.side_dot.setFixedSize(8, 8)
        self.side_dot.setToolTip("未连接")
        lay.addWidget(self.side_dot, 0, Qt.AlignHCenter)
        self.side_tip = QLabel("未连接")
        self.side_tip.setAlignment(Qt.AlignCenter)
        self.side_tip.setObjectName("sideTip")
        self.side_tip.setStyleSheet("font-size:9px; color:%s;" % self.c("muted"))
        lay.addWidget(self.side_tip)
        self._paint_dot(self.side_dot, self.c("dotOff"))
        return bar

    def _build_status_strip(self) -> QWidget:
        strip = QFrame()
        strip.setObjectName("strip")
        strip.setFixedHeight(26)
        lay = QHBoxLayout(strip)
        lay.setContentsMargins(12, 0, 12, 0)
        lay.setSpacing(10)
        self.lbl_status = self._mk_hint_label("就绪")
        lay.addWidget(self.lbl_status, 1)
        self.lbl_meta = self._mk_hint_label(
            "szVoxTap %s · 端口 5005" % APP_VERSION)
        lay.addWidget(self.lbl_meta)
        return strip

    def _scroll_page(self, content: QWidget) -> QWidget:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(content)
        return area

    def _go_page(self, index: int) -> None:
        if 0 <= index < self.stack.count():
            self.stack.setCurrentIndex(index)
            if 0 <= index < len(self._nav_buttons):
                self._nav_buttons[index].setChecked(True)
            if index == LOG_PAGE:
                self._refresh_log_view()

    # ------------------------------------------------------------ 页面 1：设备
    def _device_page(self) -> QWidget:
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(14)

        lay.addLayout(self._page_header(0))
        lay.addWidget(self._hero_card())
        lay.addLayout(self._service_row())
        lay.addWidget(self._connection_card())
        lay.addWidget(self._general_card())
        lay.addWidget(self._assist_card())
        lay.addStretch(1)
        return self._scroll_page(content)

    def _page_header(self, nav_index: int) -> QHBoxLayout:
        _, _, _, title, subtitle = NAV[nav_index]
        row = QHBoxLayout()
        row.setSpacing(10)
        lbl_title = QLabel(title)
        lbl_title.setObjectName("pageTitle")
        lbl_sub = self._mk_hint_label(subtitle)
        row.addWidget(lbl_title, 0, Qt.AlignBottom)
        row.addWidget(lbl_sub, 0, Qt.AlignBottom)
        row.addStretch(1)
        return row

    def _hero_card(self) -> QWidget:
        card, c = self._card()
        card.setFixedHeight(120)
        row = QHBoxLayout()
        row.setSpacing(16)
        row.addWidget(self._device_thumb())

        info = QVBoxLayout()
        info.setSpacing(4)
        info.addWidget(self._mk_hint_label("当前设备"))
        badge_row = QHBoxLayout()
        self.lbl_dev_badge = QLabel("○ 未连接")
        self.lbl_dev_badge.setToolTip("手机连接状态")
        self._paint_badge(False)
        badge_row.addWidget(self.lbl_dev_badge)
        badge_row.addStretch(1)
        info.addLayout(badge_row)
        name = QLabel("szVoxTap 手机端")
        f = QFont("Microsoft YaHei UI", 15)
        f.setBold(True)
        name.setFont(f)
        info.addWidget(name)
        self.lbl_dev_hint = self._mk_hint_label("等待手机通过二维码或连接码接入")
        info.addWidget(self.lbl_dev_hint)
        info.addStretch(1)
        row.addLayout(info, 1)

        btns = QVBoxLayout()
        btns.setSpacing(8)
        btn_bt = QPushButton("蓝牙设置")
        btn_bt.setToolTip("打开 Windows 蓝牙设置")
        btn_bt.clicked.connect(self._open_bluetooth)
        btns.addWidget(btn_bt)
        btn_pick = QPushButton("选择设备")
        btn_pick.setObjectName("primary")
        btn_pick.setToolTip("粘贴连接码完成配对")
        btn_pick.clicked.connect(self._choose_device)
        btns.addWidget(btn_pick)
        row.addLayout(btns)

        c.addLayout(row)
        return card

    def _device_thumb(self) -> QWidget:
        """64×96 的圆角“遥控器”示意图。"""
        thumb = QFrame()
        thumb.setObjectName("thumb")
        thumb.setFixedSize(64, 96)
        thumb.setToolTip("手机遥控器")
        lay = QVBoxLayout(thumb)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addStretch(1)
        for _ in range(2):
            dot = QFrame()
            dot.setObjectName("thumbDot")
            dot.setFixedSize(12, 12)
            lay.addWidget(dot, 0, Qt.AlignHCenter)
        lay.addStretch(1)
        return thumb

    def _service_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(14)

        card, c = self._card()
        c.addWidget(self._card_title("按键接收"))
        self.lbl_key_service = self._mk_hint_label("未监听")
        c.addWidget(self.lbl_key_service)
        btn = QPushButton("按键设置")
        btn.clicked.connect(lambda: self._go_page(1))
        c.addWidget(btn)
        c.addStretch(1)
        row.addWidget(card, 1)

        card, c = self._card()
        c.addWidget(self._card_title("遥控器服务"))
        self.lbl_srv_state = self._mk_hint_label("已停止")
        c.addWidget(self.lbl_srv_state)
        btn = QPushButton("重新启动")
        btn.clicked.connect(self._restart_runtime)
        c.addWidget(btn)
        c.addStretch(1)
        row.addWidget(card, 1)

        card, c = self._card()
        c.addWidget(self._card_title("检查更新"))
        c.addWidget(self._mk_hint_label("关于 · 版本 %s" % APP_VERSION))
        btn = QPushButton("检查更新")
        btn.clicked.connect(self._check_update)
        c.addWidget(btn)
        c.addStretch(1)
        row.addWidget(card, 1)
        return row

    def _connection_card(self) -> QWidget:
        card, c = self._card()

        head = QHBoxLayout()
        head.addWidget(self._card_title("连接"))
        head.addStretch(1)
        self.lbl_pair = self._mk_hint_label("")
        head.addWidget(self.lbl_pair)
        c.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(16)

        qr_col = QVBoxLayout()
        qr_col.setSpacing(6)
        self.lbl_qr = QLabel("启动后显示二维码")
        self.lbl_qr.setObjectName("qr")
        self.lbl_qr.setFixedSize(150, 150)
        self.lbl_qr.setAlignment(Qt.AlignCenter)
        qr_col.addWidget(self.lbl_qr)
        body.addLayout(qr_col)

        col = QVBoxLayout()
        col.setSpacing(8)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(8)
        ctrl.addWidget(QLabel("端口"))
        self.sp_port = QSpinBox()
        self.sp_port.setRange(1024, 65535)
        self.sp_port.setValue(5005)
        self.sp_port.setFixedWidth(84)
        ctrl.addWidget(self.sp_port)
        self.dot_run = QLabel()
        self.dot_run.setFixedSize(8, 8)
        self.dot_run.setToolTip("监听状态")
        self._paint_dot(self.dot_run, self.c("dotOff"))
        ctrl.addWidget(self.dot_run)
        self.lbl_state = QLabel("未启动")
        ctrl.addWidget(self.lbl_state)
        ctrl.addStretch(1)
        self.btn_start = QPushButton("启动服务")
        self.btn_start.setObjectName("primary")
        self.btn_start.clicked.connect(self._toggle)
        ctrl.addWidget(self.btn_start)
        col.addLayout(ctrl)

        stats = QHBoxLayout()
        stats.setSpacing(18)
        self.lbl_peer = QLabel("等待手机")
        self.lbl_peer.setToolTip("手机连接状态")
        self.lbl_rate = self._mk_hint_label("0 包 / 0.0 KB/s")
        stats.addWidget(self.lbl_peer)
        stats.addWidget(self.lbl_rate)
        stats.addStretch(1)
        col.addLayout(stats)

        self.lbl_pin = QLabel("配对页 PIN：启动后显示")
        self.lbl_pin.setToolTip("浏览器打开配对页时需输入；App 直接扫二维码无需输入")
        col.addWidget(self.lbl_pin)

        self.ed_usb = self._code_row(col, "USB 连接码（数据线，启动后生成）")
        self.ed_lan = self._code_row(col, "局域网连接码")
        col.addStretch(1)
        body.addLayout(col, 1)

        c.addLayout(body)
        return card

    def _general_card(self) -> QWidget:
        card, c = self._card()
        head = QHBoxLayout()
        head.addWidget(self._card_title("通用设置"))
        head.addStretch(1)
        c.addLayout(head)

        self.chk_boot = QCheckBox()
        self.chk_boot.setToolTip("登录 Windows 后自动在后台运行")
        c.addWidget(self._setting_row("Windows 启动", "登录后后台运行", self.chk_boot))

        self.chk_autostart = QCheckBox()
        self.chk_autostart.setChecked(True)
        self.chk_autostart.setToolTip("程序启动时自动开始监听")
        c.addWidget(self._setting_row("启动程序时自动运行服务",
                                      "自动监听手机连接", self.chk_autostart))

        self.chk_hide = QCheckBox()
        self.chk_hide.setToolTip("关闭窗口时保留右下角托盘图标")
        c.addWidget(self._setting_row("关闭窗口时隐藏到任务栏",
                                      "保留右下角图标", self.chk_hide))

        self.cb_theme = QComboBox()
        for label, value in THEME_OPTIONS:
            self.cb_theme.addItem(label, value)
        self.cb_theme.setToolTip("跟随系统 / 浅色 / 深色")
        self.cb_theme.setFixedWidth(120)
        c.addWidget(self._setting_row("外观", "选择界面配色", self.cb_theme))
        return card

    def _assist_card(self) -> QWidget:
        card, c = self._card()
        head = QHBoxLayout()
        head.addWidget(self._card_title("软件辅助"))
        head.addStretch(1)
        c.addLayout(head)

        box = QWidget()
        box_lay = QHBoxLayout(box)
        box_lay.setContentsMargins(0, 0, 0, 0)
        box_lay.setSpacing(8)
        btn_open = QPushButton("打开日志位置")
        btn_open.clicked.connect(self._open_log_dir)
        box_lay.addWidget(btn_open)
        btn_export = QPushButton("导出日志")
        btn_export.clicked.connect(self._export_log)
        box_lay.addWidget(btn_export)
        c.addWidget(self._setting_row("诊断日志", "记录按键与语音排查信息，本地保存", box))
        return card

    def _setting_row(self, title: str, desc: str, control: QWidget) -> QWidget:
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 5, 0, 5)
        lay.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(2)
        lbl_title = QLabel(title)
        lbl_title.setObjectName("strong")
        left.addWidget(lbl_title)
        left.addWidget(self._mk_hint_label(desc))
        lay.addLayout(left, 1)
        lay.addWidget(control, 0, Qt.AlignVCenter)
        return row

    # ------------------------------------------------------------ 页面 2：按键
    def _keys_page(self) -> QWidget:
        """页面 2：手机布局的按键面板 + 选中按键的详情面板。"""
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(22, 16, 22, 8)
        lay.setSpacing(12)

        # 顶部：标题 + 设备下拉
        head = self._page_header(1)
        dev = QHBoxLayout()
        dev.setSpacing(6)
        self.cb_device = QComboBox()
        self.cb_device.addItem("szVoxTap App · 手机端", "phone")
        self.cb_device.setFixedWidth(196)
        self.cb_device.setToolTip("当前接入的手机设备")
        dev.addWidget(self.cb_device, 0, Qt.AlignVCenter)
        dev.addWidget(self._mk_hint_label("设备"), 0, Qt.AlignVCenter)
        head.addLayout(dev)
        lay.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(18)

        left = QWidget()
        left.setFixedWidth(380)
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(6)
        left_lay.addWidget(self._phone_mock(), 0, Qt.AlignHCenter)
        left_lay.addStretch(1)
        body.addWidget(left, 0, Qt.AlignTop)

        body.addWidget(self._key_detail_panel(), 1)
        lay.addLayout(body, 1)

        outer.addWidget(self._scroll_page(content), 1)

        # 底部操作行固定在窗口底部，不随内容滚动
        bar = QWidget()
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(22, 8, 22, 12)
        bar_lay.addLayout(self._keys_bottom_bar())
        outer.addWidget(bar)
        return page

    def _phone_mock(self) -> QWidget:
        """手机外框：左列三键 + 中间方向盘 + 右列三键 + 底部语音键。"""
        phone = QFrame()
        phone.setObjectName("phone")
        phone.setFixedSize(380, 360)
        phone.setToolTip("手机主界面（与 App 布局一致），点击按键可编辑映射")
        lay = QVBoxLayout(phone)
        lay.setContentsMargins(8, 12, 8, 12)
        lay.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(6)

        col_left = QVBoxLayout()
        col_left.setSpacing(6)
        for button in PHONE_LEFT:
            col_left.addWidget(self._phone_key(button))
        row.addLayout(col_left, 0)

        row.addWidget(self._phone_dpad(), 0, Qt.AlignVCenter)

        col_right = QVBoxLayout()
        col_right.setSpacing(6)
        for button in PHONE_RIGHT:
            col_right.addWidget(self._phone_key(button))
        row.addLayout(col_right, 0)
        lay.addLayout(row)

        lay.addWidget(self._phone_key("voice"), 0, Qt.AlignHCenter)
        return phone

    def _phone_dpad(self) -> QWidget:
        """200×200 的圆形方向盘：上 / 左 / OK / 右 / 下 五个圆钮。"""
        pad = QWidget()
        pad.setObjectName("dpad")
        pad.setFixedSize(200, 200)
        # 绝对定位，保证五个圆钮正好落在圆盘的十字位置上
        for button, (x, y) in (("up", (76, 0)), ("left", (0, 76)),
                               ("ok", (69, 69)), ("right", (152, 76)),
                               ("down", (76, 152))):
            btn = self._phone_key(button)
            btn.setParent(pad)
            btn.move(x, y)
            btn.show()
        return pad

    def _phone_key(self, button: str) -> QToolButton:
        """手机面板上的单个按键；键面显示当前「单击」绑定的值。"""
        btn = QToolButton()
        btn.setObjectName(self._key_object_name(button, False))
        width, height = self._key_size(button)
        btn.setFixedSize(width, height)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFocusPolicy(Qt.NoFocus)
        btn.clicked.connect(lambda _=False, b=button: self._select_key(b))
        self._phone_keys[button] = btn
        return btn

    @staticmethod
    def _key_size(button: str) -> tuple[int, int]:
        if button == "ok":
            return 62, 62
        if button == "voice":
            return 56, 56
        if button in ("up", "down", "left", "right"):
            return 48, 48
        return 76, 86

    @staticmethod
    def _key_object_name(button: str, selected: bool) -> str:
        if button in ("up", "down", "left", "right"):
            base = "phoneDir"
        elif button == "ok":
            base = "phoneOk"
        elif button == "voice":
            base = "phoneVoice"
        else:
            base = "phoneKey"
        return (base + "On") if selected else base

    def _key_detail_panel(self) -> QWidget:
        """右侧详情面板：按键名 + 单击 / 双击 / 长按 三行绑定。"""
        card, c = self._card()
        c.setSpacing(10)

        head = QHBoxLayout()
        self.lbl_key_name = QLabel("主页")
        self.lbl_key_name.setObjectName("keyName")
        head.addWidget(self.lbl_key_name, 0, Qt.AlignVCenter)
        head.addStretch(1)
        btn_restore = QPushButton("恢复该键")
        btn_restore.setObjectName("ghost")
        btn_restore.setToolTip("把该键的单击 / 双击 / 长按恢复为默认")
        btn_restore.clicked.connect(self._reset_current_key)
        head.addWidget(btn_restore, 0, Qt.AlignVCenter)
        c.addLayout(head)


        for press, press_label in PRESSES:
            row = QHBoxLayout()
            row.setSpacing(10)
            cap = QLabel(press_label)
            cap.setObjectName("pressName")
            cap.setFixedWidth(40)
            row.addWidget(cap, 0, Qt.AlignVCenter)
            value = QLabel("未设置")
            value.setObjectName("keyValue")
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            row.addWidget(value, 1)
            self._detail_values[press] = value
            btn_set = QPushButton("设置")
            btn_set.setFixedWidth(64)
            btn_set.setToolTip("点一下，再按一个电脑按键完成绑定")
            btn_set.clicked.connect(
                lambda _=False, p=press: self._capture_key(self._current_key, p))
            row.addWidget(btn_set, 0, Qt.AlignVCenter)
            btn_clear = QPushButton("清除")
            btn_clear.setFixedWidth(64)
            btn_clear.setToolTip("清空该动作的绑定")
            btn_clear.clicked.connect(
                lambda _=False, p=press: self._clear_key(self._current_key, p))
            row.addWidget(btn_clear, 0, Qt.AlignVCenter)
            c.addLayout(row)

        c.addStretch(1)
        return card

    def _refresh_keys(self) -> None:
        """刷新手机面板的键面 / 选中态，以及右侧详情面板的数值。"""
        km = get_keymap()
        for button, btn in self._phone_keys.items():
            name = self._button_names.get(button, button)
            value = km.label(button, "tap")
            btn.setText(PHONE_GLYPH.get(button) or self._elide(value, 6))
            btn.setToolTip("%s · 单击 %s" % (name, value))
            object_name = self._key_object_name(button, button == self._current_key)
            if btn.objectName() != object_name:
                btn.setObjectName(object_name)
                btn.style().unpolish(btn)
                btn.style().polish(btn)

        name = self._button_names.get(self._current_key, self._current_key)
        if hasattr(self, "lbl_key_name"):
            self.lbl_key_name.setText(name)
        for press, _press_label in PRESSES:
            lbl = self._detail_values.get(press)
            if lbl is not None:
                lbl.setText(km.label(self._current_key, press))

    def _select_key(self, button: str) -> None:
        if button not in self._button_names:
            return
        self._current_key = button
        self._refresh_keys()

    def _keys_bottom_bar(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        btn_detect = QPushButton("检测按键")
        btn_detect.setToolTip("查看手机传来的按键动作")
        btn_detect.clicked.connect(self._detect_key)
        row.addWidget(btn_detect)
        btn_reset = QPushButton("恢复默认")
        btn_reset.setToolTip("把全部按键恢复为默认映射")
        btn_reset.clicked.connect(self._reset_all_keys)
        row.addWidget(btn_reset)
        btn_import = QPushButton("导入")
        btn_import.clicked.connect(self._import_keys)
        row.addWidget(btn_import)
        btn_export = QPushButton("导出")
        btn_export.clicked.connect(self._export_keys)
        row.addWidget(btn_export)
        row.addStretch(1)
        path = str(get_keymap().path)
        lbl_path = self._mk_hint_label("配置文件：%s" % self._elide(path, 36))
        lbl_path.setToolTip(path)
        row.addWidget(lbl_path)
        return row

    def _capture_key(self, button: str, press: str) -> None:
        name = self._button_names.get(button, button)
        press_label = dict(PRESSES).get(press, press)
        dlg = KeyCaptureDialog(self)
        dlg.setWindowTitle("录入按键 · %s · %s" % (name, press_label))
        if dlg.exec_() == QDialog.Accepted and dlg.vks:
            get_keymap().set(button, press, dlg.vks)
            self._refresh_keys()
            self._status("已保存 · %s · %s" % (name, press_label))

    def _clear_key(self, button: str, press: str) -> None:
        get_keymap().set(button, press, [])
        self._refresh_keys()
        name = self._button_names.get(button, button)
        self._status("已清除 · %s · %s"
                     % (name, dict(PRESSES).get(press, press)))

    def _reset_current_key(self) -> None:
        get_keymap().reset(self._current_key)
        self._refresh_keys()
        self._status("已恢复该键默认 · %s"
                     % self._button_names.get(self._current_key, self._current_key))

    def _reset_all_keys(self) -> None:
        get_keymap().reset_all()
        self._refresh_keys()
        self._status("按键映射已全部恢复默认")

    def _import_keys(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入按键配置", "", "JSON 文件 (*.json);;所有文件 (*)")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as exc:
            QMessageBox.warning(self, "导入失败", "无法解析该配置文件：\n%r" % exc)
            return
        ok = get_keymap().import_data(data)
        self._refresh_keys()
        if ok:
            QMessageBox.information(self, "导入按键配置", "配置已导入并生效。")
        else:
            QMessageBox.warning(self, "导入按键配置", "配置格式不正确，未导入。")

    def _export_keys(self) -> None:
        default = "szvoxtap-keymap.json"
        path, _ = QFileDialog.getSaveFileName(
            self, "导出按键配置", default, "JSON 文件 (*.json)")
        if not path:
            return
        try:
            Path(path).write_text(
                json.dumps(get_keymap().export(), ensure_ascii=False, indent=2),
                encoding="utf-8")
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", "写入文件出错：\n%r" % exc)
            return
        self._status("按键配置已导出：%s" % self._elide(path, 60))

    def _detect_key(self) -> None:
        QMessageBox.information(
            self, "检测按键",
            "请按一下手机上的按键。\n收到的动作会显示在「日志」页的运行日志里。")
        self._go_page(LOG_PAGE)

    # ------------------------------------------------------------ 页面 3：语音
    def _voice_page(self) -> QWidget:
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(14)

        lay.addLayout(self._page_header(2))
        lay.addWidget(self._engine_card())
        lay.addWidget(self._touchpad_card())
        lay.addWidget(self._airmouse_card())
        lay.addWidget(self._external_card())
        lay.addWidget(self._result_card())
        lay.addStretch(1)
        return self._scroll_page(content)

    def _engine_card(self) -> QWidget:
        """三列等宽网格：行 0 标签 / 行 1 下拉框 / 行 2 说明，基线完全对齐。"""
        card, c = self._card()
        c.setContentsMargins(18, 16, 18, 16)
        c.setSpacing(12)

        head = QHBoxLayout()
        head.addWidget(self._card_title("识别设置"))
        head.addStretch(1)
        c.addLayout(head)

        self.cb_engine = QComboBox()
        for label, key in ENGINES:
            self.cb_engine.addItem(label, key)
        self.cb_engine.setToolTip("决定语音识别走哪个服务")
        self.cb_engine.currentIndexChanged.connect(self._apply_engine)

        self.cb_lang = QComboBox()
        for label, key in LANGUAGES:
            self.cb_lang.addItem(label, key)
        self.cb_lang.setToolTip("影响识别准确率与标点")

        self.cb_inject_mode = QComboBox()
        for label, key in INJECT_MODES:
            self.cb_inject_mode.addItem(label, key)
        self.cb_inject_mode.setToolTip("识别结果如何送到当前窗口")

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        columns = (
            ("语音引擎", self.cb_engine),
            ("识别语言", self.cb_lang),
            ("注入方式", self.cb_inject_mode),
        )
        for col, (title, control) in enumerate(columns):
            control.setMinimumWidth(0)
            control.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            header = QLabel(title)
            header.setObjectName("fieldLabel")
            grid.addWidget(header, 0, col)
            grid.addWidget(control, 1, col)
            grid.setColumnStretch(col, 1)
        c.addLayout(grid)

        self.chk_inject = QCheckBox()
        self.chk_inject.setChecked(True)
        self.chk_inject.setToolTip("关闭后只显示识别结果，不输入到电脑")
        c.addWidget(self._setting_row("自动输入", "识别完成后输入到光标处",
                                      self.chk_inject))
        return card

    def _external_card(self) -> QWidget:
        card, c = self._card()
        c.setContentsMargins(18, 16, 18, 16)
        c.setSpacing(10)

        head = QHBoxLayout()
        head.addWidget(self._card_title("外部程序支持"))
        head.addStretch(1)
        c.addLayout(head)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        grid.setColumnMinimumWidth(0, 96)
        grid.setColumnStretch(1, 1)
        grid.setRowMinimumHeight(0, 44)
        grid.setRowMinimumHeight(1, 44)

        lbl_vokie = QLabel("Vokie")
        lbl_vokie.setObjectName("fieldLabel")
        btn_vokie = QPushButton("连接")
        btn_vokie.setObjectName("mini")
        btn_vokie.setMinimumSize(96, 30)
        btn_vokie.setToolTip("把手机语音直连给 Vokie 插件")
        btn_vokie.clicked.connect(lambda: self._connect_external("Vokie"))
        grid.addWidget(lbl_vokie, 0, 0, Qt.AlignVCenter)
        grid.addWidget(btn_vokie, 0, 2, Qt.AlignRight | Qt.AlignVCenter)

        lbl_mexia = QLabel("OpenMexia")
        lbl_mexia.setObjectName("fieldLabel")
        self.btn_mexia = QPushButton("连接")
        self.btn_mexia.setObjectName("mini")
        self.btn_mexia.setMinimumSize(96, 30)
        self.btn_mexia.setToolTip("语音指令控制米家设备")
        self.btn_mexia.clicked.connect(lambda: self._connect_external("OpenMexia"))
        grid.addWidget(lbl_mexia, 1, 0, Qt.AlignVCenter)
        grid.addWidget(self.btn_mexia, 1, 2, Qt.AlignRight | Qt.AlignVCenter)
        c.addLayout(grid)
        return card

    def _result_card(self) -> QWidget:
        card, c = self._card()
        c.setContentsMargins(18, 16, 18, 16)
        c.setSpacing(12)

        head = QHBoxLayout()
        head.addWidget(self._card_title("识别结果"), 0, Qt.AlignVCenter)
        head.addStretch(1)
        self.lbl_live = self._card_hint("实时结果")
        head.addWidget(self.lbl_live, 0, Qt.AlignVCenter)
        c.addLayout(head)

        self.txt_result = QPlainTextEdit()
        self.txt_result.setReadOnly(True)
        self.txt_result.setMinimumHeight(90)
        self.txt_result.setPlaceholderText("等待语音…")
        self.txt_result.setMaximumBlockCount(200)
        c.addWidget(self.txt_result)
        return card

    # ------------------------------------------------------------ 页面 4：日志
    def _log_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(12)

        lay.addLayout(self._page_header(LOG_PAGE))

        card, c = self._card()
        c.setContentsMargins(18, 16, 18, 14)
        c.setSpacing(10)

        tool = QFrame()
        tool.setObjectName("logTool")
        trow = QHBoxLayout(tool)
        trow.setContentsMargins(0, 0, 0, 10)
        trow.setSpacing(10)

        self.ed_log_search = QLineEdit()
        self.ed_log_search.setObjectName("searchBox")
        self.ed_log_search.setPlaceholderText("搜索关键字，支持时间/端口/错误")
        self.ed_log_search.setClearButtonEnabled(True)
        self.ed_log_search.setMinimumHeight(30)
        self.ed_log_search.textChanged.connect(self._refresh_log_view)
        trow.addWidget(self.ed_log_search, 1)

        self.cb_log_count = QComboBox()
        self.cb_log_count.setObjectName("logCount")
        for count in LOG_COUNTS:
            self.cb_log_count.addItem("%d 条" % count, count)
        self.cb_log_count.setFixedWidth(96)
        self.cb_log_count.setMinimumHeight(30)
        self.cb_log_count.setToolTip("日志视图最多显示的条数")
        self.cb_log_count.currentIndexChanged.connect(self._refresh_log_view)
        trow.addWidget(self.cb_log_count)

        btn_clear = QPushButton("清空")
        btn_clear.setObjectName("mini")
        btn_clear.setMinimumSize(72, 30)
        btn_clear.clicked.connect(self._clear_log)
        trow.addWidget(btn_clear)

        btn_export = QPushButton("导出")
        btn_export.setObjectName("mini")
        btn_export.setMinimumSize(72, 30)
        btn_export.clicked.connect(self._export_log)
        trow.addWidget(btn_export)
        c.addWidget(tool)

        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("logView")
        self.log_view.setReadOnly(True)
        self.log_view.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.log_view.setFont(QFont("Consolas", 12))
        self.log_view.setMinimumHeight(240)
        c.addWidget(self.log_view, 1)

        self.lbl_log_footer = self._card_hint("显示 0 / 共 0 条")
        c.addWidget(self.lbl_log_footer)
        lay.addWidget(card, 1)
        return page

    # ------------------------------------------------------------ 外观
    def c(self, name: str) -> str:
        """按当前主题取色值，供内联样式使用，避免浅色下出现白字白底。"""
        palette = PALETTES.get(self._theme) or PALETTES["dark"]
        return palette.get(name, palette["text"])

    def _apply_theme(self, value: str, persist: bool = True) -> None:
        if value not in ("dark", "light", "system"):
            value = "system"
        self._theme_setting = value
        self._theme = resolve_theme(value)
        self.setStyleSheet(DARK_QSS if self._theme == "dark" else LIGHT_QSS)
        if persist:
            save_theme(value)
        self._sync_theme_combo()
        self._repaint_dynamic()

    def _on_theme_changed(self, index: int) -> None:
        value = self.cb_theme.itemData(index)
        self._apply_theme(value)
        self._status("外观已切换：%s" % self.cb_theme.currentText())

    def _sync_theme_combo(self) -> None:
        if not hasattr(self, "cb_theme"):
            return
        index = self.cb_theme.findData(self._theme_setting)
        if index >= 0 and index != self.cb_theme.currentIndex():
            self.cb_theme.blockSignals(True)
            self.cb_theme.setCurrentIndex(index)
            self.cb_theme.blockSignals(False)

    def _repaint_dynamic(self) -> None:
        """重画所有内联配色的元素（圆点、徽标、二维码框等）。"""
        self._paint_dot(self.side_dot, self.c("primary") if self._connected
                        else self.c("dotOff"))
        self._paint_dot(self.dot_run, self.c("primary")
                        if self.runtime is not None else self.c("dotOff"))
        self.side_tip.setStyleSheet("font-size:9px; color:%s;"
                                    % self.c("okText" if self._connected else "muted"))
        self._paint_badge(self._connected)
        self.lbl_peer.setStyleSheet(
            "color:%s;" % self.c("primary" if self._connected else "muted"))
        if hasattr(self, "btn_air_color") and hasattr(self, "_air_cfg"):
            self._paint_air_color_btn()

    # ------------------------------------------------------------ 小工具
    def _card(self) -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("card")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        return frame, lay

    def _card_title(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("cardTitle")
        return lbl

    def _mk_hint_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("hint")
        return lbl

    def _card_hint(self, text: str) -> QLabel:
        """卡片内的说明小字：12px 次要色，深浅主题下都够清楚。"""
        lbl = QLabel(text)
        lbl.setObjectName("cardHint")
        return lbl

    def _field_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("fieldLabel")
        return lbl

    def _value_label(self) -> QLabel:
        """滑块右侧的数值：固定宽度 + 右对齐 + 等宽字体，避免抖动。"""
        lbl = QLabel("")
        lbl.setObjectName("valueText")
        lbl.setFixedWidth(64)
        lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lbl.setFont(QFont("Consolas", 10))
        return lbl

    def _code_row(self, parent_lay: QVBoxLayout, placeholder: str) -> QLineEdit:
        row = QHBoxLayout()
        row.setSpacing(8)
        edit = QLineEdit()
        edit.setReadOnly(True)
        edit.setPlaceholderText(placeholder)
        btn = QPushButton("复制")
        btn.setFixedWidth(56)
        btn.clicked.connect(lambda: self._copy(edit.text()))
        row.addWidget(edit, 1)
        row.addWidget(btn)
        parent_lay.addLayout(row)
        return edit

    @staticmethod
    def _elide(text: str, limit: int) -> str:
        text = text or ""
        return text if len(text) <= limit else text[: limit - 1] + "…"

    @staticmethod
    def _paint_dot(label: QLabel, color: str) -> None:
        label.setStyleSheet(
            "background:%s; border-radius:%dpx;" % (color, label.width() // 2 or 4))

    def _paint_badge(self, connected: bool) -> None:
        if connected:
            self.lbl_dev_badge.setText("● 已连接")
            bg, fg = self.c("okBg"), self.c("okText")
            border = self.c("okBorder")
        else:
            self.lbl_dev_badge.setText("○ 未连接")
            bg, fg = self.c("chipBg"), self.c("muted")
            border = self.c("chipBorder")
        self.lbl_dev_badge.setStyleSheet(
            "QLabel { background:%s; color:%s; border:1px solid %s;"
            " border-radius:9px; padding:2px 10px; font-size:11px; }"
            % (bg, fg, border))

    def _status(self, message: str) -> None:
        self.lbl_status.setText(self._elide(message, 90))

    # ------------------------------------------------------------ 运行日志
    def _filtered_logs(self) -> list[str]:
        """按搜索框关键字过滤缓冲（大小写不敏感、子串匹配）。"""
        keyword = ""
        if hasattr(self, "ed_log_search"):
            keyword = self.ed_log_search.text().strip().lower()
        if not keyword:
            return list(self._log_lines)
        return [line for line in self._log_lines if keyword in line.lower()]

    def _refresh_log_view(self, *_args) -> str:
        """重画日志视图：过滤 → 取最后 N 条 → 滚到底，返回底部计数文案。"""
        if not hasattr(self, "log_view"):
            return ""
        lines = self._filtered_logs()
        total = len(self._log_lines)
        count = 50
        if hasattr(self, "cb_log_count"):
            try:
                count = int(self.cb_log_count.currentData() or 50)
            except (TypeError, ValueError):
                count = 50
        shown = lines[-count:] if count > 0 else []
        self.log_view.setPlainText("\n".join(shown))
        bar = self.log_view.verticalScrollBar()
        bar.setValue(bar.maximum())
        text = "显示 %d / 共 %d 条" % (len(shown), total)
        if hasattr(self, "lbl_log_footer"):
            self.lbl_log_footer.setText(text)
        return text

    def _clear_log(self) -> None:
        self._log_lines.clear()
        self._refresh_log_view()
        self._status("日志已清空")

    # ------------------------------------------------------------ 系统动作
    def _copy(self, text: str) -> None:
        if not text:
            return
        QApplication.clipboard().setText(text)
        self._append_log("已复制到剪贴板")

    def _open_help(self) -> None:
        HelpDialog(self).exec_()

    def _open_bluetooth(self) -> None:
        try:
            subprocess.Popen("start ms-settings:bluetooth", shell=True)
            self._status("已打开系统蓝牙设置")
        except Exception as exc:
            QMessageBox.warning(self, "蓝牙设置", "打开系统设置失败：\n%r" % exc)

    def _choose_device(self) -> None:
        text, ok = QInputDialog.getText(
            self, "选择设备",
            "把手机端的连接码粘贴到这里（szvoxtap://connect?...）：")
        if not ok:
            return
        code = (text or "").strip()
        if not code:
            return
        self._append_log("收到连接码：%s" % self._elide(code, 60))
        QMessageBox.information(
            self, "选择设备",
            "把连接码粘贴到手机端「设置 → IP 直连」页面即可完成配对。")

    def _check_update(self) -> None:
        QMessageBox.information(self, "检查更新",
                                "当前已是最新版本 %s" % APP_VERSION)

    def _open_log_dir(self) -> None:
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(LOG_DIR))
            self._status("已打开日志目录：%s" % LOG_DIR)
        except Exception as exc:
            QMessageBox.warning(self, "打开日志位置", "打开目录失败：\n%r" % exc)

    def _export_log(self) -> None:
        default = "szvoxtap-log-%s.txt" % time.strftime("%Y%m%d-%H%M%S")
        path, _ = QFileDialog.getSaveFileName(
            self, "导出日志", default, "文本文件 (*.txt)")
        if not path:
            return
        try:
            Path(path).write_text("\n".join(self._filtered_logs()),
                                  encoding="utf-8")
        except Exception as exc:
            QMessageBox.warning(self, "导出日志", "写入文件出错：\n%r" % exc)
            return
        self._status("日志已导出：%s" % self._elide(path, 60))

    def _connect_external(self, name: str) -> None:
        if name != "OpenMexia":
            QMessageBox.information(
                self, name,
                "暂未检测到 %s，请先启动对应程序。" % name)
            return

        from .openmexia import get_openmexia

        om = get_openmexia()
        if not om.available():
            QMessageBox.information(
                self, "OpenMexia",
                "未检测到 OpenMexia。\n请先启动 OpenMexia 桌面版，再回来点一次。")
            self.btn_mexia.setText("连接")
            self.runtime.openmexia_voice = False
            return

        self.runtime.openmexia_voice = not self.runtime.openmexia_voice
        on = self.runtime.openmexia_voice
        ok, data = om.status()
        extra = ""
        if ok and isinstance(data, dict):
            extra = "，已同步 %s 台设备" % data.get("deviceCount", "?")
        self.btn_mexia.setText("已开启 · 关闭" if on else "连接")
        self._append_log("米家语音控制%s%s" % ("已开启" if on else "已关闭", extra))

    # ------------------------------------------------------------ 触控板
    def _touchpad_card(self) -> QWidget:
        """与手机端「手势与指针」一一对应，按设备保存并下发。"""
        from . import touchpad

        cfg = touchpad.load_config(self._air_target() or None)
        self._touch_cfg = cfg

        card, c = self._card()
        c.setContentsMargins(18, 16, 18, 16)
        c.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(self._card_title("触控板与手势"), 0, Qt.AlignVCenter)
        head.addStretch(1)
        self.btn_touch_apply = QPushButton("应用到手机")
        self.btn_touch_apply.setMinimumSize(112, 30)
        self.btn_touch_apply.clicked.connect(self._apply_touchpad)
        head.addWidget(self.btn_touch_apply, 0, Qt.AlignVCenter)
        c.addLayout(head)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.setColumnMinimumWidth(0, 84)
        grid.setColumnStretch(1, 1)

        self.sl_touch_sens = QSlider(Qt.Horizontal)
        self.sl_touch_sens.setRange(3, 30)   # 0.3 ~ 3.0
        self.sl_touch_sens.setValue(int(cfg["sensitivity"] * 10))
        self.lbl_touch_sens = self._value_label()
        self.sl_touch_sens.valueChanged.connect(self._touch_changed)
        self._air_row(grid, 0, "指针速度", self.sl_touch_sens,
                      self.lbl_touch_sens)

        self.sl_touch_long = QSlider(Qt.Horizontal)
        self.sl_touch_long.setRange(1, 20)   # 100 ~ 2000ms，每档 100
        self.sl_touch_long.setValue(int(cfg["longPressMs"] // 100))
        self.lbl_touch_long = self._value_label()
        self.sl_touch_long.valueChanged.connect(self._touch_changed)
        self._air_row(grid, 1, "长按右键", self.sl_touch_long,
                      self.lbl_touch_long)

        self.cb_touch_action = QComboBox()
        for label, val in (("右键", "right"), ("中键", "middle"),
                           ("关闭", "off")):
            self.cb_touch_action.addItem(label, val)
        self.cb_touch_action.setCurrentIndex(
            max(0, self.cb_touch_action.findData(cfg["longPressAction"])))
        self.cb_touch_action.currentIndexChanged.connect(self._touch_changed)
        grid.addWidget(self._field_label("长按动作"), 2, 0)
        grid.addWidget(self.cb_touch_action, 2, 1, 1, 2)

        self.cb_touch_two = QComboBox()
        for label, val in (("关闭", "off"), ("中键", "middle"),
                           ("右键", "right")):
            self.cb_touch_two.addItem(label, val)
        self.cb_touch_two.setCurrentIndex(
            max(0, self.cb_touch_two.findData(cfg["twoFingerClick"])))
        self.cb_touch_two.currentIndexChanged.connect(self._touch_changed)
        grid.addWidget(self._field_label("双指轻点"), 3, 0)
        grid.addWidget(self.cb_touch_two, 3, 1, 1, 2)

        self.cb_touch_three = QComboBox()
        for label, val in (("关闭", "off"), ("中键", "middle")):
            self.cb_touch_three.addItem(label, val)
        self.cb_touch_three.setCurrentIndex(
            max(0, self.cb_touch_three.findData(cfg["threeFingerClick"])))
        self.cb_touch_three.currentIndexChanged.connect(self._touch_changed)
        grid.addWidget(self._field_label("三指轻点"), 4, 0)
        grid.addWidget(self.cb_touch_three, 4, 1, 1, 2)

        c.addLayout(grid)
        self._refresh_touch_values()
        return card

    def _refresh_touch_values(self) -> None:
        self.lbl_touch_sens.setText(
            "%.1fx" % (self.sl_touch_sens.value() / 10.0))
        self.lbl_touch_long.setText("%dms" % (self.sl_touch_long.value() * 100))

    def _touch_changed(self, *_args) -> None:
        self._refresh_touch_values()
        self._touch_cfg["sensitivity"] = self.sl_touch_sens.value() / 10.0
        self._touch_cfg["longPressMs"] = self.sl_touch_long.value() * 100
        self._touch_cfg["longPressAction"] = self.cb_touch_action.currentData()
        self._touch_cfg["twoFingerClick"] = self.cb_touch_two.currentData()
        self._touch_cfg["threeFingerClick"] = self.cb_touch_three.currentData()

    def _apply_touchpad(self) -> None:
        from . import touchpad

        self._touch_changed()
        did = self._air_target()
        self._touch_cfg = touchpad.save_config(self._touch_cfg, did)
        if self.runtime is not None:
            self.runtime.push_touchpad_now(did)
        self.btn_touch_apply.setText("已应用")
        QTimer.singleShot(1000, lambda: self.btn_touch_apply.setText("应用到手机"))

    def _load_touchpad(self, device_id: str) -> None:
        from . import touchpad

        cfg = touchpad.load_config(device_id or None)
        self._touch_cfg = cfg
        pairs = (
            (getattr(self, "sl_touch_sens", None),
             int(cfg["sensitivity"] * 10)),
            (getattr(self, "sl_touch_long", None),
             int(cfg["longPressMs"] // 100)),
        )
        for slider, value in pairs:
            if slider is not None:
                slider.blockSignals(True)
                slider.setValue(value)
                slider.blockSignals(False)
        for combo, key in (
            (getattr(self, "cb_touch_action", None), "longPressAction"),
            (getattr(self, "cb_touch_two", None), "twoFingerClick"),
            (getattr(self, "cb_touch_three", None), "threeFingerClick"),
        ):
            if combo is not None:
                combo.blockSignals(True)
                combo.setCurrentIndex(max(0, combo.findData(cfg[key])))
                combo.blockSignals(False)
        if hasattr(self, "lbl_touch_sens"):
            self._refresh_touch_values()

    # ------------------------------------------------------------ 飞鼠
    def _airmouse_card(self) -> QWidget:
        from . import airmouse

        cfg = airmouse.load_config()
        self._air_cfg = cfg

        card, c = self._card()
        c.setContentsMargins(18, 16, 18, 16)
        c.setSpacing(12)

        # 标题栏右侧：应用到手机（与标题同一行、同一基线）
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(self._card_title("飞鼠（体感鼠标）"), 0, Qt.AlignVCenter)
        head.addStretch(1)
        # 多设备：参数按设备存，这里选「改哪一台」
        self.cb_air_device = QComboBox()
        self.cb_air_device.setMinimumWidth(150)
        self.cb_air_device.setToolTip("参数按设备单独保存；选「默认配置」= 所有设备共用")
        self.cb_air_device.addItem("默认配置（所有设备）", "")
        self.cb_air_device.currentIndexChanged.connect(self._on_air_device_changed)
        head.addWidget(self.cb_air_device, 0, Qt.AlignVCenter)
        self.btn_air_apply = QPushButton("应用到手机")
        self.btn_air_apply.setMinimumSize(112, 30)
        self.btn_air_apply.setToolTip("把当前飞鼠参数立即推送到选中的设备")
        self.btn_air_apply.clicked.connect(self._apply_airmouse)
        head.addWidget(self.btn_air_apply, 0, Qt.AlignVCenter)
        c.addLayout(head)

        # 列 0 标签（固定 84）/ 列 1 滑块（自适应）/ 列 2 数值（固定 64 右对齐）
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.setColumnMinimumWidth(0, 84)
        grid.setColumnStretch(1, 1)

        self.sl_air_sens = QSlider(Qt.Horizontal)
        self.sl_air_sens.setRange(10, 60)
        self.sl_air_sens.setValue(int(cfg["sensitivity"] * 10))
        self.lbl_air_sens = self._value_label()
        self._air_row(grid, 0, "灵敏度", self.sl_air_sens, self.lbl_air_sens)

        self.sl_air_smooth = QSlider(Qt.Horizontal)
        self.sl_air_smooth.setRange(0, 90)
        self.sl_air_smooth.setValue(int(cfg["smoothing"] * 100))
        self.lbl_air_smooth = self._value_label()
        self._air_row(grid, 1, "平滑", self.sl_air_smooth, self.lbl_air_smooth)

        self.sl_air_size = QSlider(Qt.Horizontal)
        self.sl_air_size.setRange(12, 56)
        self.sl_air_size.setValue(int(cfg["arrowSize"]))
        self.lbl_air_size = self._value_label()
        self._air_row(grid, 2, "箭头大小", self.sl_air_size, self.lbl_air_size)

        # 第 4 行：箭头颜色 + 上下反向 同一行
        color_row = QHBoxLayout()
        color_row.setSpacing(16)
        self.btn_air_color = QPushButton()
        self.btn_air_color.setMinimumSize(112, 30)
        self.btn_air_color.setToolTip("手机端飞鼠指示箭头的颜色")
        self.btn_air_color.clicked.connect(self._pick_air_color)
        self._paint_air_color_btn()
        color_row.addWidget(self.btn_air_color, 0, Qt.AlignVCenter)
        self.chk_air_invert = QCheckBox("上下反向")
        self.chk_air_invert.setChecked(bool(cfg["invertY"]))
        self.chk_air_invert.setToolTip("觉得方向反了就勾上")
        self.chk_air_invert.stateChanged.connect(self._air_changed)
        color_row.addWidget(self.chk_air_invert, 0, Qt.AlignVCenter)
        color_row.addStretch(1)
        grid.addWidget(self._field_label("箭头颜色"), 3, 0)
        grid.addLayout(color_row, 3, 1, 1, 2)
        c.addLayout(grid)

        for slider in (self.sl_air_sens, self.sl_air_smooth, self.sl_air_size):
            slider.valueChanged.connect(self._air_changed)
        self._refresh_air_values()

        return card

    def _air_row(self, grid: QGridLayout, row: int, title: str,
                 slider: QSlider, value: QLabel) -> None:
        slider.setMinimumWidth(0)
        slider.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        grid.addWidget(self._field_label(title), row, 0)
        grid.addWidget(slider, row, 1)
        grid.addWidget(value, row, 2)

    def _refresh_air_values(self) -> None:
        """滑块 → 右侧数值的实时刷新（一位小数 / 百分比 / 像素）。"""
        self.lbl_air_sens.setText("%.1f" % (self.sl_air_sens.value() / 10.0))
        self.lbl_air_smooth.setText("%d%%" % self.sl_air_smooth.value())
        self.lbl_air_size.setText("%d px" % self.sl_air_size.value())

    def _paint_air_color_btn(self) -> None:
        color = self._air_cfg.get("arrowColor", "#26B36B")
        self.btn_air_color.setText("■ %s" % color.upper())
        self.btn_air_color.setStyleSheet(
            "QPushButton{background:%s;color:#0b0d12;border:none;"
            "border-radius:6px;font-weight:600;font-size:12px;}"
            "QPushButton:hover{background:%s;}" % (color, color))

    def _pick_air_color(self) -> None:
        from PyQt5.QtGui import QColor

        cur = QColor(self._air_cfg.get("arrowColor", "#26B36B"))
        col = QColorDialog.getColor(cur, self, "选择飞鼠箭头颜色")
        if col.isValid():
            self._air_cfg["arrowColor"] = col.name().upper()
            self._paint_air_color_btn()
            self._apply_airmouse(silent=True)

    def _air_changed(self, *_args) -> None:
        if hasattr(self, "lbl_air_sens"):
            self._refresh_air_values()
        self._air_cfg["sensitivity"] = self.sl_air_sens.value() / 10.0
        self._air_cfg["smoothing"] = self.sl_air_smooth.value() / 100.0
        self._air_cfg["arrowSize"] = float(self.sl_air_size.value())
        self._air_cfg["invertY"] = self.chk_air_invert.isChecked()

    def _apply_airmouse(self, silent: bool = False) -> None:
        from . import airmouse

        self._air_changed()
        did = self._air_target()
        self._air_cfg = airmouse.save_config(self._air_cfg, did)
        if self.runtime is not None:
            self.runtime.push_airmouse_now(did)
        if not silent:
            where = "" if did else "（所有设备）"
            self._append_log("飞鼠参数已保存%s" % where
                             + ("，并推送" if self.runtime and
                                self.runtime.connected
                                else "（设备未连接，下次连上自动生效）"))
            self.btn_air_apply.setText("已应用")
            QTimer.singleShot(1000, self._restore_air_apply_text)

    def _air_target(self) -> str:
        """当前飞鼠参数对应的设备 id（空 = 全局默认）。"""
        if not hasattr(self, "cb_air_device"):
            return ""
        return self.cb_air_device.currentData() or ""

    def _on_air_device_changed(self, _index: int) -> None:
        """切设备时把该设备自己的参数读进滑块，避免"看着 A 的数值改 B"。"""
        from . import airmouse

        cfg = airmouse.load_config(self._air_target() or None)
        self._air_cfg = cfg
        widgets = [
            (getattr(self, "sl_air_sens", None),
             int(cfg["sensitivity"] * 10)),
            (getattr(self, "sl_air_smooth", None),
             int(cfg["smoothing"] * 100)),
            (getattr(self, "sl_air_size", None), int(cfg["arrowSize"])),
        ]
        for slider, value in widgets:
            if slider is not None:
                slider.blockSignals(True)
                slider.setValue(value)
                slider.blockSignals(False)
        if hasattr(self, "chk_air_invert"):
            self.chk_air_invert.blockSignals(True)
            self.chk_air_invert.setChecked(bool(cfg["invertY"]))
            self.chk_air_invert.blockSignals(False)
        if hasattr(self, "lbl_air_sens"):
            self._refresh_air_values()
        if hasattr(self, "btn_air_color"):
            self._paint_air_color_btn()
        # 触控板参数也是按设备存的，切设备要一起换过来
        if hasattr(self, "sl_touch_sens"):
            self._load_touchpad(self._air_target())

    def _restore_air_apply_text(self) -> None:
        if hasattr(self, "btn_air_apply"):
            self.btn_air_apply.setText("应用到手机")

    # ------------------------------------------------------------ 运行时
    def _append_log(self, msg: str) -> None:
        """日志唯一入口：写缓冲 + 更新状态条 + 在日志页时刷新视图。"""
        line = "%s  %s" % (time.strftime("%H:%M:%S"), msg)
        self._log_lines.append(line)
        if len(self._log_lines) > LOG_LIMIT:
            del self._log_lines[: len(self._log_lines) - LOG_LIMIT]
        self._status(msg)
        if self.stack.currentIndex() == LOG_PAGE:
            self._refresh_log_view()

    def _toggle(self) -> None:
        if self.runtime is None:
            self._start()
        else:
            self._stop()

    def _start(self) -> None:
        if self._closing or self.runtime is not None:
            return
        rt = ServerRuntime(port=self.sp_port.value(),
                           engine=self.cb_engine.currentData(),
                           inject=self.chk_inject.isChecked())
        rt.on_log = self.bridge.log.emit
        rt.on_status = self.bridge.status.emit
        rt.on_stats = self.bridge.stats.emit
        rt.on_text = self.bridge.text.emit
        rt.on_partial = self.bridge.partial.emit
        self.runtime = rt
        rt.start_thread()

        self.btn_start.setText("停止服务")
        self.btn_start.setObjectName("danger")
        self.btn_start.style().unpolish(self.btn_start)
        self.btn_start.style().polish(self.btn_start)
        self.sp_port.setEnabled(False)
        self.cb_engine.setEnabled(False)
        self.chk_inject.setEnabled(False)
        self.lbl_srv_state.setText("运行中")
        self.lbl_key_service.setText("正常")
        self.lbl_meta.setText("szVoxTap %s · 端口 %d" % (APP_VERSION, rt.port))

    def _stop(self) -> None:
        if self.runtime is not None:
            self.runtime.stop()
            self.runtime = None
        self.btn_start.setText("启动服务")
        self.btn_start.setObjectName("primary")
        self.btn_start.style().unpolish(self.btn_start)
        self.btn_start.style().polish(self.btn_start)
        self.sp_port.setEnabled(True)
        self.cb_engine.setEnabled(True)
        self.chk_inject.setEnabled(True)
        self._set_offline()

    def _restart_runtime(self) -> None:
        self._status("正在重新启动遥控器服务…")
        if self.runtime is not None:
            self.runtime.stop()
            self.runtime = None
        self._set_offline()
        QTimer.singleShot(500, self._start)

    def _set_offline(self) -> None:
        self.lbl_state.setText("已停止")
        self.lbl_peer.setText("等待手机")
        self.lbl_peer.setStyleSheet("color:%s;" % self.c("muted"))
        self.lbl_srv_state.setText("已停止")
        self.lbl_key_service.setText("未监听")
        self._paint_dot(self.dot_run, self.c("dotOff"))
        self._set_connected(False)

    def _set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._paint_badge(connected)
        self._paint_dot(self.side_dot,
                        self.c("primary") if connected else self.c("dotOff"))
        self.side_tip.setText("已连接" if connected else "未连接")
        self.side_tip.setStyleSheet(
            "color:%s; font-size:9px;"
            % self.c("okText" if connected else "muted"))
        self.side_dot.setToolTip("已连接" if connected else "未连接")
        if connected:
            self.lbl_dev_hint.setText("手机已直连，可直接遥控与语音输入")
        else:
            self.lbl_dev_hint.setText("等待手机通过二维码或连接码接入")

    def _apply_engine(self, _index: int) -> None:
        engine = self.cb_engine.currentData()
        if self.runtime is not None:
            self.runtime.engine = engine
        self._status("语音引擎已切换：%s" % self.cb_engine.currentText())

    def _refresh_codes(self) -> None:
        rt = self.runtime
        if rt is None:
            return
        if rt.usb_code and self.ed_usb.text() != rt.usb_code:
            self.ed_usb.setText(rt.usb_code)
            self.ed_usb.setCursorPosition(0)
            self._set_qr(rt.usb_code)
        if rt.connection_code and self.ed_lan.text() != rt.connection_code:
            self.ed_lan.setText(rt.connection_code)
            self.ed_lan.setCursorPosition(0)
            if not rt.usb_code:
                self._set_qr(rt.connection_code)
        if rt.pair_url and self.lbl_pair.text() != self._elide(rt.pair_url, 52):
            self.lbl_pair.setText(self._elide(rt.pair_url, 52))
            self.lbl_pair.setToolTip(rt.pair_url)

    def _set_qr(self, text: str) -> None:
        pix = make_qr_pixmap(text, 150)
        if not pix.isNull():
            self.lbl_qr.setText("")
            self.lbl_qr.setPixmap(pix)
            self.lbl_qr.setToolTip(text)

    # ------------------------------------------------------------ 信号处理
    def _on_status(self, snap: dict) -> None:
        listening = bool(snap.get("listening"))
        connected = bool(snap.get("connected"))
        pin = snap.get("pair_pin") or ""
        if pin:
            self.lbl_pin.setText("配对页 PIN：%s" % pin)
        if not listening:
            self._set_offline()
            return

        self.lbl_state.setText(
            "监听中 · %s" % ("USB 通道" if snap.get("usb") else "局域网"))
        self.lbl_peer.setText("手机已连接" if connected else "等待手机")
        self.lbl_peer.setStyleSheet(
            "color:%s;" % self.c("primary" if connected else "muted"))
        self._paint_dot(self.dot_run, self.c("primary"))
        self.lbl_srv_state.setText("运行中")
        self.lbl_key_service.setText("正常")
        self._set_connected(connected)
        self._sync_devices(snap.get("devices") or [])

    def _sync_devices(self, devices: list[dict]) -> None:
        """多设备：刷新徽标、设备名提示与两个设备下拉。"""
        self._devices = devices
        if devices:
            names = "、".join(
                (d.get("name") or (d.get("id") or "")[:6]) for d in devices)
            self.lbl_dev_hint.setText(
                ("%d 台已接入：%s" % (len(devices), names))
                if len(devices) > 1 else names)
            self.lbl_dev_badge.setText(
                "● 已连接 %d 台" % len(devices) if len(devices) > 1
                else "● 已连接")
            self.lbl_peer.setText(
                "%d 台手机在线" % len(devices) if len(devices) > 1
                else "手机已连接")

        self._fill_device_combo(getattr(self, "cb_air_device", None),
                                devices, keep_first=("默认配置（所有设备）", ""))
        self._fill_device_combo(getattr(self, "cb_device", None), devices,
                                keep_first=None)

    @staticmethod
    def _fill_device_combo(combo, devices: list[dict],
                           keep_first: tuple[str, str] | None) -> None:
        if combo is None:
            return
        cur = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        if keep_first is not None:
            combo.addItem(keep_first[0], keep_first[1])
        for d in devices:
            label = d.get("name") or "手机"
            combo.addItem("%s · %s" % (label, (d.get("id") or "")[:6]),
                          d.get("id") or "")
        if combo.count() == 0:
            combo.addItem("暂无设备接入", "" if keep_first is not None
                          else "phone")
        idx = combo.findData(cur)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.blockSignals(False)

    def _on_stats(self, s: dict) -> None:
        self.lbl_rate.setText("%d 包 / %.1f KB/s" % (s.get("packets", 0),
                                                     s.get("kbps", 0.0)))

    def _on_text(self, text: str, ok: bool, how: str) -> None:
        suffix = "已输入" if ok else "未输入（%s）" % how
        self.txt_result.appendPlainText(
            "%s  %s  [%s]" % (time.strftime("%H:%M:%S"), text, suffix))
        bar = self.txt_result.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.lbl_live.setText("实时结果")
        self._append_log("识别：%s  [%s]" % (text, suffix))

    def _on_partial(self, text: str) -> None:
        if not text:
            return
        self.lbl_live.setText("实时结果 · %s" % self._elide(text, 40))

    def closeEvent(self, event) -> None:  # noqa: N802
        self._closing = True
        self._timer.stop()
        if self.runtime is not None:
            self.runtime.stop()
            self.runtime = None
        event.accept()


def main() -> int:
    import logging
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    set_app_user_model_id()
    app = QApplication(sys.argv)
    app.setWindowIcon(app_icon())
    win = MainWindow()
    win.show()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
