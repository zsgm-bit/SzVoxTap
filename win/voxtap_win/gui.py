# -*- coding: utf-8 -*-
"""szVoxTap 电脑端图形界面（PyQt5）。

界面按 2026-12 的新原型重做：
    150px 白底侧栏（线性图标 + 文字） + 右侧四页（设备 / 按键映射 / 语音 / 运行日志）

配色约定：中性黑白灰为主，绿色只用于「状态」（连接点、已连接徽标、滑块已填充段、
开关打开态、选中键描边）。主按钮用近黑底白字，不再整块绿。

业务逻辑全部在 runtime.ServerRuntime，本文件只负责呈现与少量本地配置。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

try:
    from PyQt5.QtCore import (
        QObject, QRectF, QSize, Qt, QTimer, pyqtSignal,
    )
    from PyQt5.QtGui import (
        QColor, QFont, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap,
    )
    from PyQt5.QtWidgets import (
        QAbstractButton, QApplication, QButtonGroup, QColorDialog, QComboBox,
        QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog,
        QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
        QScrollArea, QSizePolicy, QSlider, QSpinBox, QStackedWidget,
        QTextBrowser, QVBoxLayout, QWidget,
    )
except ImportError:  # pragma: no cover
    sys.stderr.write(
        "未安装 PyQt5，请先执行：pip install PyQt5\n"
        "也可以继续用命令行模式：python -m voxtap_win\n")
    raise SystemExit(2)

from .keymap import BUTTONS, PRESSES, get_keymap
from .paths import package_asset
from .runtime import ServerRuntime
from .tcp_server import get_local_ips
from .helptext import as_html as help_html

APP_ID = "szvoxtap.desktop.gui"
APP_VERSION = "0.5.0"
ICON_PATH = package_asset("app.png")
SHOT_PATH = package_asset("app-page.png")
LOG_DIR = Path(os.getenv("APPDATA") or str(Path.home())) / "szVoxTap"

# 侧栏导航：(图标名, 中文名, 页面标题, 副标题)
NAV = [
    ("device", "设备", "设备", "遥控器、服务与启动行为"),
    ("keys", "按键映射", "按键映射", "手机按键 → 电脑按键"),
    ("voice", "语音", "语音", "识别引擎、指针与飞鼠"),
    ("log", "日志", "日志", "最近的连接、按键与语音记录"),
]

LOG_LIMIT = 5000
LOG_COUNTS = [50, 100, 200, 500]
LOG_PAGE = 3

# 手机主界面布局：左列四键 / 中间圆盘 / 右列四键（顺序即手机上从上到下）
# 原型：Home/Cus1/Fn/Space 与 Esc/Del/Cus2/P/P/Tab，与 App 端 control_cluster 一致
PHONE_LEFT = ["home", "custom1", "fn", "space"]
PHONE_RIGHT = ["esc", "custom2", "custom3", "tab"]
# 键面展示文案（原型用英文缩写；方向用图形，语音键只放图标）
PHONE_GLYPH = {"up": "↑", "down": "↓", "left": "←", "right": "→",
               "ok": "OK", "voice": "", "fn": "Fn",
               "home": "Home", "custom1": "Cus1", "space": "Space",
               "esc": "Esc/Del", "custom2": "Cus2", "custom3": "P/P",
               "tab": "Tab"}

THEME_OPTIONS = [("跟随系统", "system"), ("浅色", "light"), ("深色", "dark")]

UI_FILE = LOG_DIR / "ui.json"

FONT_STACK = ('"Segoe UI Variable Text","Segoe UI","Microsoft YaHei UI",'
              '"Microsoft YaHei",system-ui,sans-serif')
MONO_STACK = 'Consolas,"Cascadia Mono",monospace'


# ================================================================ 配置读写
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
    forced = os.getenv("VOX_THEME")
    if forced in ("dark", "light"):
        return forced
    theme = load_ui_config().get("theme")
    return theme if theme in ("dark", "light", "system") else "system"


def save_theme(theme: str) -> None:
    data = load_ui_config()
    data["theme"] = theme
    save_ui_config(data)


def system_theme() -> str:
    """读注册表判断系统应用配色；1 → 浅色，0 → 深色，读不到当浅色。"""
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
        return "light"


def resolve_theme(setting: str) -> str:
    if setting == "system":
        return system_theme()
    return setting if setting in ("dark", "light") else "light"


def app_icon() -> QIcon:
    return QIcon(str(ICON_PATH)) if ICON_PATH.exists() else QIcon()


def set_app_user_model_id() -> None:
    """让任务栏用我们自己的图标，而不是 python.exe 的图标。"""
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


# ================================================================ 色板
PALETTES: dict[str, dict[str, str]] = {
    "light": {
        "canvas": "#F4F5F7", "surface": "#FFFFFF", "surface2": "#F7F8FA",
        "line": "#E3E6EC", "lineSoft": "#EFF1F5",
        "ink": "#1B1F27", "ink2": "#4B5563", "ink3": "#6B7280",
        "ink4": "#9CA3AF",
        "brand": "#1B1F27", "brandHover": "#2C323D", "onBrand": "#FFFFFF",
        "brandSoft": "#F0F1F4",
        "ok": "#00B578", "okBg": "#E8F8F0", "okText": "#0A8F5F",
        "bad": "#D33B4A", "badBg": "#FDECEC", "badLine": "#EFC9C9",
        "grayBg": "#F1F3F7",
        "navBg": "#FFFFFF", "navOn": "#EFF1F4",
        "navInk": "#1B1F27", "navInk2": "#6B7280",
        "fieldBg": "#FFFFFF", "fieldLine": "#DFE3EA",
        "fieldLineHover": "#D2D9E4", "track": "#EDF1F6",
        "bannerBg": "#1A1D23", "bannerLine": "#262B33",
        "bannerMuted": "#8A95A5", "bannerHint": "#7C8798",
        "scroll": "#D5D9E0", "phoneBg": "#F7F8FA",
        "switchKnob": "#FFFFFF", "switchOff": "#EDF1F6",
    },
    "dark": {
        "canvas": "#0F1116", "surface": "#151821", "surface2": "#1B2029",
        "line": "#232833", "lineSoft": "#1E232D",
        "ink": "#D5DBE5", "ink2": "#9AA6B8", "ink3": "#6E7686",
        "ink4": "#565F6E",
        "brand": "#E5E9F0", "brandHover": "#F2F5F9", "onBrand": "#1B1F27",
        "brandSoft": "#1C212B",
        "ok": "#3CE09B", "okBg": "#0D2B20", "okText": "#3CE09B",
        "bad": "#FF8A92", "badBg": "#3A1D22", "badLine": "#5C2A31",
        "grayBg": "#1B2029",
        "navBg": "#12151C", "navOn": "#1C212B",
        "navInk": "#E5E9F0", "navInk2": "#8A95A5",
        "fieldBg": "#0B0D12", "fieldLine": "#262B36",
        "fieldLineHover": "#31404F", "track": "#232833",
        "bannerBg": "#12151C", "bannerLine": "#232833",
        "bannerMuted": "#8A95A5", "bannerHint": "#7C8798",
        "scroll": "#2B323E", "phoneBg": "#1B2029",
        "switchKnob": "#E9EFF8", "switchOff": "#232833",
    },
}


QSS_TEMPLATE = """
QWidget { color:@ink; font-family:@font; font-size:12px; }
QLabel { background:transparent; }
QToolTip { background:@surface; color:@ink; border:1px solid @line;
           padding:5px 8px; border-radius:6px; font-size:11px; }

QWidget#shell { background:@canvas; }
QFrame#nav { background:@navBg; border-right:1px solid @line; }
QLabel#brandName { font-size:13px; font-weight:700; color:@navInk; }
QLabel#navTip { font-size:10px; color:@navInk2; }

QLabel#pageTitle { font-size:19px; font-weight:700; color:@ink; }
QLabel#crumb { font-size:11px; color:@ink3; }

/* 设备横幅：白底 + 1px 浅边框，和下方「连接」卡同一套语言 */
QFrame#banner { background:@surface; border:1px solid @line;
                border-radius:14px; }
QLabel#bannerEyebrow { font-size:12px; color:@ink3; }
QLabel#bannerTitle { font-size:16px; font-weight:600; color:@ink; }
QLabel#bannerHint { font-size:12px; color:@ink3; }
QLabel#bannerIcon { background:@grayBg; border:1px solid @lineSoft;
                    border-radius:10px; }
/* 横幅里的「已连接 / 未连接」胶囊：绿底绿字、全圆角 */
QFrame#banner QLabel#badgeGreen, QFrame#banner QLabel#badgeGray {
    border-radius:9px; padding:0 8px; font-size:11px; min-height:18px;
    max-height:18px; }
/* 横幅右上「蓝牙设置 ›」：灰字链接，不是按钮 */
QPushButton#bannerLink { background:transparent; border:none; padding:0;
                         color:@ink3; font-size:12px; min-height:20px;
                         max-height:20px; }
QPushButton#bannerLink:hover { color:@ink; }
/* 横幅右下「选择设备」：全卡唯一的深色块 */
QPushButton#btnPick { background:@brand; color:@onBrand; border:1px solid @brand;
                      border-radius:8px; font-size:12px; font-weight:600;
                      padding:0 14px; min-height:32px; max-height:32px; }

QFrame#panel, QFrame#qcard, QFrame#setCard {
    background:@surface; border:1px solid @line; border-radius:14px; }
QLabel#panelTitle { font-size:12.5px; font-weight:600; color:@ink; }
QLabel#qcardTitle { font-size:13px; font-weight:500; color:@ink; }
QLabel#qcardDesc { font-size:11px; color:@ink3; }
QLabel#qcardIc { background:transparent; border-radius:4px; }
QLabel#note { font-size:10.5px; color:@ink3; }
QLabel#setTitle { font-size:12.5px; font-weight:600; color:@ink; }
QLabel#setDesc { font-size:10.5px; color:@ink3; }
QLabel#connKey { font-size:11.5px; color:@ink3; }
QLabel#statKey { font-size:11px; color:@ink4; }
/* 连接卡底部状态栏：浅灰底 + 上细线（原型 .conn-ft） */
QFrame#connFoot { background:@surface2; border:none;
                  border-top:1px solid @lineSoft;
                  border-bottom-left-radius:14px;
                  border-bottom-right-radius:14px; }
/* 通用设置两列网格：1px 缝隙透出底色即分隔线（原型 .set-grid） */
QFrame#setGrid { background:@lineSoft; border:none; }
QFrame#setCell { background:@surface; }
QWidget#connRow { background:transparent; }
QLabel#sectLabel { font-size:11px; color:@ink3; }
QFrame#sectLine { background:@line; border:none; }
QFrame#cellLine { background:@lineSoft; border:none; }

QFrame#phonePreview { background:@phoneBg; border:1px solid @line;
                      border-radius:22px; }
QFrame#dpad { background:@fieldBg; border:1px solid @line; border-radius:98px; }
QFrame#dpadInner { background:@surface; border:1px solid @line;
                   border-radius:75px; }
QLabel#detailVal { font-family:@mono; font-size:13px; font-weight:600;
                   color:@brand; }
QLabel#detailValMuted { font-size:12px; color:@ink3; }
QLabel#keyHeading { font-size:20px; font-weight:700; color:@ink; }
QLabel#sliderValue { font-size:11px; color:@ink3; }
QLabel#sliderKey { font-size:11px; color:@ink2; }

QPushButton { background:@fieldBg; border:1px solid @fieldLine;
              border-radius:8px; padding:0 13px; min-height:30px;
              color:@ink2; font-size:12px; }
QPushButton:hover { background:@surface2; border-color:@fieldLineHover;
                    color:@ink; }
QPushButton:pressed { background:@grayBg; }
QPushButton:disabled { color:@ink4; border-color:@lineSoft; }
QPushButton#btnPrimary { background:@brand; border-color:@brand;
                         color:@onBrand; font-weight:600; }
QPushButton#btnPrimary:hover { background:@brandHover;
                               border-color:@brandHover; color:@onBrand; }
QPushButton#btnGhost { background:transparent; border-color:transparent;
                       color:@ink2; }
QPushButton#btnGhost:hover { background:@grayBg; color:@ink; }
QPushButton#btnSm { min-height:25px; padding:0 10px; font-size:11px;
                    border-radius:7px; }
QPushButton#btnDanger { color:@bad; border-color:@badLine; background:@fieldBg; }
QPushButton#btnDanger:hover { background:@badBg; }
QPushButton#btnLink { background:transparent; border:none; color:@ink2;
                      padding:2px 0; min-height:22px; font-size:11px; }
QPushButton#btnLink:hover { color:@ink; text-decoration:underline; }
/* 快速卡右侧的文字操作：无按钮框、无最小高度（原型 .qcard-act .link） */
QPushButton#qcardLink { background:transparent; border:none; padding:0;
                        min-height:18px; max-height:18px; min-width:0;
                        font-size:12px; color:@ink3; }
QPushButton#qcardLink:hover { color:@ink; }
QPushButton#qcardLink[strong="true"] { color:@ink; font-weight:500; }
/* 侧栏底部：帮助 / 关于（居中文字入口） */
QPushButton#sideLink { background:transparent; border:none; padding:0;
                       color:@navInk2; font-size:12px; text-align:center; }
QPushButton#sideLink:hover { color:@navInk; }
QPushButton#btnIcon { background:transparent; border:1px solid transparent;
                      border-radius:8px; min-width:30px; max-width:30px;
                      min-height:30px; max-height:30px; padding:0; }
QPushButton#btnIcon:hover { background:@grayBg; }
QPushButton#btnSolid { background:#FFFFFF; border:1px solid #FFFFFF;
                       color:#1B1F27; font-weight:600; }
QPushButton#btnSolid:hover { background:#EFF1F4; border-color:#EFF1F4; }
QPushButton#btnOnDark { background:transparent; border:1px solid transparent;
                        color:#C9D2DE; font-size:11px; min-height:28px;
                        padding:0 9px; }
QPushButton#btnOnDark:hover { background:rgba(255,255,255,.08); color:#FFFFFF; }
QPushButton#choice { background:transparent; border:none; border-radius:6px;
                     min-height:24px; padding:0 10px; font-size:11px;
                     color:@ink2; }
QPushButton#choice:hover { color:@ink; }
QPushButton#choice:checked { background:@surface; color:@ink;
                             font-weight:600; }
QFrame#choiceBox { background:@grayBg; border-radius:8px; }
/* 连接卡连体页签：方角、外描边、选中黑底白字（原型 .conn-tabs） */
QFrame#segBox { background:@surface; border:1px solid @line;
                border-radius:8px; }
QPushButton#segBtn { background:transparent; border:none;
                     border-left:1px solid @line; border-radius:0;
                     min-height:31px; padding:0 16px; font-size:11.5px;
                     color:@ink2; }
QPushButton#segBtn[first="true"] { border-left:none; }
QPushButton#segBtn:checked { background:@brand; color:@onBrand; }
QPushButton#pkey { background:@surface; border:1px solid @fieldLine;
                   border-radius:10px; font-size:12px; font-weight:500;
                   color:@ink; padding:0; }
QPushButton#pkey:hover { border-color:@fieldLineHover; background:@surface2; }
QPushButton#pkeySel { background:@surface; border:2px solid @ink;
                      border-radius:10px; font-size:12px; font-weight:600;
                      color:@ink; padding:0; }
QPushButton#pdir { background:@surface; border:1px solid @fieldLine;
                   border-radius:22px; padding:0; }
QPushButton#pdir:hover { border-color:@fieldLineHover; background:@surface2; }
QPushButton#pdirSel { background:@surface; border:2px solid @ink;
                      border-radius:22px; padding:0; }
QPushButton#pok { background:@surface; border:1px solid @fieldLine;
                  border-radius:28px; font-size:12px; font-weight:700;
                  color:@ink; padding:0; }
QPushButton#pok:hover { border-color:@fieldLineHover; }
QPushButton#pokSel { background:@surface; border:2px solid @ink;
                     border-radius:28px; font-size:12px; font-weight:700;
                     color:@ink; padding:0; }
QPushButton#pvoice { background:@surface; border:1px solid @fieldLine;
                     border-radius:26px; padding:0; }
QPushButton#pvoice:hover { border-color:@fieldLineHover; background:@surface2; }
QPushButton#pvoiceSel { background:@surface; border:2px solid @ink;
                        border-radius:26px; padding:0; }

QLineEdit, QComboBox, QSpinBox { background:@fieldBg;
              border:1px solid @fieldLine; border-radius:7px;
              padding:0 9px; min-height:30px; color:@ink; font-size:12px; }
/* 连接卡里的端口：无边框数字，右对齐，看起来是纯文本但可编辑 */
QSpinBox#connPort { background:transparent; border:1px solid transparent;
                    border-radius:6px; padding:0 2px; min-height:22px;
                    max-height:22px; font-size:12.5px; font-weight:600;
                    font-family:@mono; color:@ink; }
QSpinBox#connPort:hover { border-color:@fieldLine; background:@surface2; }
QSpinBox#connPort:focus { border-color:@ink3; background:@surface; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border-color:@ink3; }
/* 下拉框：自绘 chevron，去掉系统按钮的方框（原型 .select） */
QComboBox { padding-right:24px; }
QComboBox::drop-down { subcontrol-origin:padding;
              subcontrol-position:center right; width:20px;
              border:none; background:transparent; }
QComboBox::down-arrow { image:url(@chevron); width:10px; height:10px; }
QComboBox QAbstractItemView { background:@surface; color:@ink;
              border:1px solid @line; selection-background-color:@brandSoft;
              selection-color:@ink; outline:none; }
QSpinBox::up-button, QSpinBox::down-button { width:0; }

QPlainTextEdit { background:@fieldBg; border:1px solid @fieldLine;
                 border-radius:8px; color:@ink2; font-family:@mono;
                 font-size:11px; padding:6px 8px; }
QPlainTextEdit#logView { border:1px solid @line; border-radius:9px;
                         color:@ink2; font-size:12px; padding:9px 12px; }
QPlainTextEdit#codeArea { min-height:34px; max-height:34px;
                          font-size:11px; color:@ink2; }

QLabel#qrBox { background:#FFFFFF; border:0; border-radius:2px; }
QLabel#statValue { font-size:12.5px; font-weight:600; font-family:@mono; color:@ink; }
QLabel#connValue { font-size:11.5px; font-weight:500; font-family:@mono; color:@ink; }
QLabel#badgeGreen { background:@okBg; color:@okText; border-radius:6px;
                    padding:2px 8px; font-size:10px; }
QLabel#badgeGray { background:@grayBg; color:@ink3; border-radius:6px;
                   padding:2px 8px; font-size:10px; }
/* 设置单元格标题后的小徽章（原型 .set-cell .badge，19px 高） */
QLabel[cellBadge="true"] { border-radius:5px; padding:1px 7px; font-size:10px; }

QSlider::groove:horizontal { height:4px; background:@track; border-radius:2px; }
QSlider::sub-page:horizontal { height:4px; background:@brand; border-radius:2px; }
QSlider::handle:horizontal { width:14px; height:14px; margin:-6px 0;
                             border-radius:7px; background:@surface;
                             border:1px solid @brand; }
QSlider::handle:horizontal:hover { background:@brandSoft; }

QScrollArea { background:transparent; border:none; }
QScrollArea > QWidget > QWidget { background:transparent; }
QScrollBar:vertical { background:transparent; width:9px; margin:2px; }
QScrollBar::handle:vertical { background:@scroll; border-radius:4px;
                              min-height:28px; }
QScrollBar::handle:vertical:hover { background:@ink4; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                              background:transparent; }
QScrollBar:horizontal { background:transparent; height:9px; }
QScrollBar::handle:horizontal { background:@scroll; border-radius:4px;
                                min-width:28px; }
"""


def chevron_file() -> str:
    """QSS 的下拉箭头只能引用文件，这里生成一张 10×10 的 chevron。

    两个主题共用同一个灰（原型 --ink-4 附近），所以只生成一份。
    """
    path = LOG_DIR / "chevron.png"
    try:
        if not path.exists():
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            pix = QPixmap(10, 10)
            pix.fill(Qt.transparent)
            painter = QPainter(pix)
            painter.setRenderHint(QPainter.Antialiasing, True)
            pen = QPen(QColor("#8A95A5"), 1.4)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.setPen(pen)
            shape = QPainterPath()
            shape.moveTo(2.5, 3.8)
            shape.lineTo(5.0, 6.3)
            shape.lineTo(7.5, 3.8)
            painter.drawPath(shape)
            painter.end()
            pix.save(str(path), "PNG")
    except Exception:
        pass
    return str(path).replace("\\", "/")


def build_qss(theme: str) -> str:
    """把色板替换进 QSS 模板。

    先替换长键名，避免 @ink 吃掉 @ink2 的前缀。
    """
    palette = dict(PALETTES.get(theme) or PALETTES["light"])
    palette["font"] = FONT_STACK
    palette["mono"] = MONO_STACK
    palette["chevron"] = chevron_file()
    out = QSS_TEMPLATE
    for key in sorted(palette, key=len, reverse=True):
        out = out.replace("@" + key, palette[key])
    return out


# ================================================================ 线性图标
def icon_path(name: str) -> QPainterPath:
    """24×24 坐标系下的描边路径（参照原型的 SVG）。"""
    p = QPainterPath()
    if name == "device":
        p.moveTo(3, 10.5)
        p.lineTo(12, 3)
        p.lineTo(21, 10.5)
        p.moveTo(5, 9.5)
        p.lineTo(5, 21)
        p.lineTo(19, 21)
        p.lineTo(19, 9.5)
    elif name == "keys":
        p.addRoundedRect(QRectF(2, 6, 20, 12), 2, 2)
        for x in (6, 10, 14, 18):
            p.moveTo(x, 10)
            p.lineTo(x + 0.1, 10)
        p.moveTo(7, 14)
        p.lineTo(17, 14)
    elif name == "voice":
        p.addRoundedRect(QRectF(9, 3, 6, 11), 3, 3)
        p.arcMoveTo(QRectF(5, 4, 14, 14), 180)
        p.arcTo(QRectF(5, 4, 14, 14), 180, -180)
        p.moveTo(12, 18)
        p.lineTo(12, 21)
    elif name == "log":
        for y in (6, 12, 18):
            p.moveTo(8, y)
            p.lineTo(21, y)
            p.moveTo(3.5, y)
            p.lineTo(3.6, y)
    elif name == "help":
        p.arcMoveTo(QRectF(8.4, 5.6, 7.2, 7.2), 200)
        p.arcTo(QRectF(8.4, 5.6, 7.2, 7.2), 200, -260)
        p.moveTo(12, 13)
        p.lineTo(12, 14.4)
        p.moveTo(12, 18)
        p.lineTo(12.1, 18)
    elif name == "refresh":
        p.arcMoveTo(QRectF(3, 3, 18, 18), 60)
        p.arcTo(QRectF(3, 3, 18, 18), 60, -300)
        p.moveTo(21, 4)
        p.lineTo(21, 9)
        p.lineTo(16, 9)
    elif name == "update":
        p.moveTo(12, 3)
        p.lineTo(12, 14)
        p.moveTo(7.5, 9.5)
        p.lineTo(12, 14)
        p.lineTo(16.5, 9.5)
        p.arcMoveTo(QRectF(3, 6, 18, 12), 0)
        p.arcTo(QRectF(3, 6, 18, 12), 0, -180)
    elif name == "remote":
        p.arcMoveTo(QRectF(4.5, 4.5, 15, 15), 300)
        p.arcTo(QRectF(4.5, 4.5, 15, 15), 300, -240)
        p.moveTo(12, 12)
        p.lineTo(12, 12.1)
    elif name == "link":
        p.moveTo(14, 4)
        p.lineTo(20, 4)
        p.lineTo(20, 10)
        p.moveTo(20, 4)
        p.lineTo(10, 14)
        p.moveTo(18, 13)
        p.lineTo(18, 19)
        p.lineTo(5, 19)
        p.lineTo(5, 6)
        p.lineTo(11, 6)
    elif name == "up":
        p.moveTo(12, 19)
        p.lineTo(12, 5)
        p.moveTo(5, 12)
        p.lineTo(12, 5)
        p.lineTo(19, 12)
    elif name == "down":
        p.moveTo(12, 5)
        p.lineTo(12, 19)
        p.moveTo(5, 12)
        p.lineTo(12, 19)
        p.lineTo(19, 12)
    elif name == "left":
        p.moveTo(19, 12)
        p.lineTo(5, 12)
        p.moveTo(12, 19)
        p.lineTo(5, 12)
        p.lineTo(12, 5)
    elif name == "phone":
        p.addRoundedRect(QRectF(7, 3, 10, 18), 2.5, 2.5)
        p.moveTo(10.4, 18.2)
        p.lineTo(13.6, 18.2)
    elif name == "right":
        p.moveTo(5, 12)
        p.lineTo(19, 12)
        p.moveTo(12, 5)
        p.lineTo(19, 12)
        p.lineTo(12, 19)
    return p


def paint_icon(painter: QPainter, name: str, rect: QRectF, color: str,
               width: float = 1.7) -> None:
    """把 24×24 的图标路径缩放到 rect 里描边。"""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    scale = rect.width() / 24.0
    painter.translate(rect.left(), rect.top())
    painter.scale(scale, scale)
    pen = QPen(QColor(color), width / max(scale, 0.01))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(icon_path(name))
    painter.restore()


def make_icon_pixmap(name: str, color: str, size: int = 17,
                     width: float = 1.7) -> QPixmap:
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    paint_icon(painter, name, QRectF(0, 0, size, size), color, width)
    painter.end()
    return pix


def make_icon(name: str, color: str, size: int = 17,
              width: float = 1.7) -> QIcon:
    return QIcon(make_icon_pixmap(name, color, size, width))


def rounded_pixmap(pix: QPixmap, radius: int) -> QPixmap:
    """把图片裁成圆角，避免手机截图四角戳出边框。"""
    if pix.isNull():
        return pix
    out = QPixmap(pix.size())
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(pix.rect()), radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, pix)
    painter.end()
    return out


# ================================================================ 自绘控件
class Switch(QAbstractButton):
    """34×19 的胶囊开关（原型里的 .switch）。"""

    def __init__(self, parent: QWidget | None = None,
                 checked: bool = False, theme: str = "light") -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(34, 19)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self._theme = theme

    def set_theme(self, theme: str) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = PALETTES.get(self._theme) or PALETTES["light"]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0, 0, self.width(), self.height())
        # 原型 .switch.on{background:var(--brand)}：打开态是近黑，不是绿色
        track = QColor(palette["brand"] if self.isChecked()
                       else palette["switchOff"])
        painter.setPen(Qt.NoPen)
        painter.setBrush(track)
        painter.drawRoundedRect(rect, 9.5, 9.5)

        painter.setBrush(QColor(palette["switchKnob"]))
        left = 17.0 if self.isChecked() else 2.0
        painter.drawEllipse(QRectF(left, 2, 15, 15))
        painter.end()


class Dot(QWidget):
    """直径 6~8px 的状态圆点（原型 .dot）。

    之前用 QLabel + border-radius:50% 的写法在小尺寸下会被栅格化成方块，
    这里直接画椭圆，边缘是干净的。
    """

    def __init__(self, size: int = 6, color: str = "#9CA3AF",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = color
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_color(self, color: str) -> None:
        self._color = color
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self._color))
        painter.drawEllipse(QRectF(0, 0, self.width(), self.height()))
        painter.end()


class NavButton(QAbstractButton):
    """侧栏导航项：17px 线性图标 + 文字，选中态浅灰底。"""

    def __init__(self, icon: str, text: str, theme: str,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon = icon
        self._theme = theme
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedHeight(38)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_theme(self, theme: str) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = PALETTES.get(self._theme) or PALETTES["light"]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0, 0, self.width(), self.height())

        if self.isChecked():
            bg, ink = palette["navOn"], palette["navInk"]
        elif self.underMouse():
            bg, ink = palette["surface2"], palette["navInk"]
        else:
            bg, ink = None, palette["navInk2"]
        if bg:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(rect, 9, 9)

        paint_icon(painter, self._icon, QRectF(9, 10.5, 17, 17), ink, 1.7)

        font = QFont(self.font())
        font.setPointSizeF(9.0)
        font.setBold(self.isChecked())
        painter.setFont(font)
        painter.setPen(QColor(ink))
        text_rect = QRectF(33, 0, max(0, self.width() - 38), self.height())
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter,
                         self.text())
        painter.end()

    def enterEvent(self, event) -> None:  # noqa: N802
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.update()
        super().leaveEvent(event)


class ChoiceBox(QFrame):
    """分段选择。默认圆角灰底（原型 .choice，外观三选）；
    segmented=True 时连体方角黑底（原型 .conn-tabs，连接卡三页签）。"""

    def __init__(self, options: list[tuple[str, str]],
                 parent: QWidget | None = None, segmented: bool = False):
        super().__init__(parent)
        self.setObjectName("segBox" if segmented else "choiceBox")
        self.on_change = None
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        lay = QHBoxLayout(self)
        if segmented:
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(0)
        else:
            lay.setContentsMargins(3, 3, 3, 3)
            lay.setSpacing(2)
        for index, (label, value) in enumerate(options):
            btn = QPushButton(label)
            btn.setObjectName("segBtn" if segmented else "choice")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setProperty("value", value)
            if segmented:
                btn.setProperty("first", index == 0)
            btn.setFixedHeight(24 if not segmented else 31)
            self._group.addButton(btn, index)
            lay.addWidget(btn)
        self._group.buttonClicked[int].connect(self._on_clicked)

    def _on_clicked(self, index: int) -> None:
        handler = self.on_change
        if callable(handler):
            handler(self._group.button(index).property("value"))

    def value(self) -> str:
        btn = self._group.checkedButton()
        return btn.property("value") if btn is not None else ""

    def set_value(self, value: str) -> None:
        for btn in self._group.buttons():
            if btn.property("value") == value:
                btn.setChecked(True)
                return
        buttons = self._group.buttons()
        if buttons:
            buttons[0].setChecked(True)


class SlideRow(QWidget):
    """一行「标签 + 滑块 + 数值」（原型里的 .slider，82 / 1fr / 62）。"""

    def __init__(self, key: str, slider: QSlider,
                 parent: QWidget | None = None):
        super().__init__(parent)
        lay = QGridLayout(self)
        lay.setContentsMargins(0, 7, 0, 7)
        lay.setHorizontalSpacing(12)
        lay.setVerticalSpacing(0)
        lay.setColumnMinimumWidth(0, 82)
        lay.setColumnStretch(1, 1)
        lay.setColumnMinimumWidth(2, 62)

        label = QLabel(key)
        label.setObjectName("sliderKey")
        lay.addWidget(label, 0, 0)
        slider.setMinimumWidth(0)
        slider.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        lay.addWidget(slider, 0, 1)
        self.value = QLabel("")
        self.value.setObjectName("sliderValue")
        self.value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(self.value, 0, 2)


# ================================================================ 对话框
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
        font = QFont("Microsoft YaHei UI", 10)
        font.setBold(True)
        lbl.setFont(font)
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
    """帮助窗口：界面上不放说明文字，全收在这里。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("帮助 · szVoxTap")
        self.setMinimumSize(660, 560)
        self.resize(660, 620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QWidget()
        head_lay = QHBoxLayout(head)
        head_lay.setContentsMargins(18, 14, 18, 14)
        title = QLabel("帮助 · szVoxTap")
        font = QFont("Microsoft YaHei UI", 10)
        font.setBold(True)
        title.setFont(font)
        head_lay.addWidget(title, 0, Qt.AlignVCenter)
        head_lay.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.setObjectName("btnSm")
        btn_close.clicked.connect(self.accept)
        head_lay.addWidget(btn_close, 0, Qt.AlignVCenter)
        lay.addWidget(head)

        view = QTextBrowser()
        view.setOpenExternalLinks(False)
        view.setFrameShape(QFrame.NoFrame)
        view.setStyleSheet(
            "QTextBrowser{background:transparent;border:none;padding:4px 14px;}")
        view.setHtml(help_html())
        lay.addWidget(view, 1)


class CodeDialog(QDialog):
    """分通道连接码：局域网一条、USB 一条，各自可复制。"""

    def __init__(self, codes: list[tuple[str, str, str]], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("连接码")
        self.setMinimumWidth(560)
        self.resize(640, 280)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)

        title = QLabel("连接码")
        font = QFont("Microsoft YaHei UI", 10)
        font.setBold(True)
        title.setFont(font)
        lay.addWidget(title)

        tip = QLabel("把对应通道的码粘贴到手机端「设置 → 连接码」即可；"
                     "USB 需先用数据线连接并开启 USB 调试。")
        tip.setObjectName("note")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        for name, desc, code in codes:
            row = QHBoxLayout()
            row.setSpacing(8)
            box = QWidget()
            left = QVBoxLayout(box)
            left.setContentsMargins(0, 0, 0, 0)
            left.setSpacing(0)
            lbl = QLabel(name)
            lbl.setObjectName("setTitle")
            left.addWidget(lbl)
            sub = QLabel(desc)
            sub.setObjectName("setDesc")
            left.addWidget(sub)
            left.addStretch(1)
            box.setFixedWidth(112)
            row.addWidget(box, 0, Qt.AlignTop)

            edit = QPlainTextEdit()
            edit.setObjectName("codeArea")
            edit.setReadOnly(True)
            edit.setPlainText(code or "（未生成）")
            edit.setFixedHeight(54)
            row.addWidget(edit, 1)

            btn = QPushButton("复制")
            btn.setObjectName("btnSm")
            btn.setFixedWidth(56)
            btn.clicked.connect(
                lambda _=False, e=edit: QApplication.clipboard().setText(
                    e.toPlainText()))
            row.addWidget(btn, 0, Qt.AlignTop)
            lay.addLayout(row)

        line = QFrame()
        line.setObjectName("cellLine")
        line.setFixedHeight(1)
        lay.addWidget(line)

        foot = QHBoxLayout()
        foot.addStretch(1)
        btn_done = QPushButton("关闭")
        btn_done.clicked.connect(self.accept)
        foot.addWidget(btn_done)
        lay.addLayout(foot)


def _repolish(widget: QWidget) -> None:
    """换 objectName / 属性后强制重算样式。"""
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class MainWindow(QWidget):
    """侧栏 + 四页：设备 / 按键映射 / 语音 / 运行日志。"""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("shell")
        self.setWindowTitle("szVoxTap · 电脑端")
        self.setWindowIcon(app_icon())
        self.resize(980, 690)
        self.setMinimumSize(820, 600)

        self.runtime: ServerRuntime | None = None
        self._closing = False
        self._connected = False
        self._button_names = dict(BUTTONS)
        self._phone_keys: dict[str, QPushButton] = {}
        self._detail_values: dict[str, QLabel] = {}
        self._current_key = BUTTONS[0][0]
        # 运行日志缓冲：只在界面侧保留，不落盘、不影响 runtime
        self._log_lines: list[str] = []
        # 已接入设备（多设备：{id,name,peer}），由 runtime 状态推送
        self._devices: list[dict] = []
        self._icon_labels: list[tuple[QLabel, str]] = []
        self._switches: list[Switch] = []

        self._prefs = load_ui_config()
        self._theme_setting = load_theme()
        self._theme = resolve_theme(self._theme_setting)
        self.setStyleSheet(build_qss(self._theme))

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
        self._set_offline()
        self.lbl_version.setText("v%s" % APP_VERSION)
        self._refresh_keys()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh_codes)
        self._timer.start(1000)

        # 网卡监视：插拔网线 / 切 WiFi / DHCP 换地址后自动按新地址重开监听
        self._net_timer = QTimer(self)
        self._net_timer.timeout.connect(self._watch_network)
        self._net_timer.start(15000)

        # 「启动程序时自动运行服务」默认开；截图自检时默认不抢端口
        shots = os.getenv("VOX_UI_SHOT")
        if self._prefs.get("autostart", True) and (not shots
                                                   or os.getenv("VOX_UI_START")):
            QTimer.singleShot(200, self._start)

    # ------------------------------------------------------------ 骨架
    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_sidebar())

        self.stack = QStackedWidget()
        self.stack.setObjectName("stack")
        self.stack.addWidget(self._device_page())
        self.stack.addWidget(self._keys_page())
        self.stack.addWidget(self._voice_page())
        self.stack.addWidget(self._log_page())
        root.addWidget(self.stack, 1)

        self.stack.setCurrentIndex(0)
        self._nav_buttons[0].setChecked(True)
        # 快速卡默认点色：按键灰（未监听）、服务红（已停止）
        if hasattr(self, "dot_key"):
            self._paint_dot(self.dot_key, self.c("ink4"))
        if hasattr(self, "dot_srv"):
            self._paint_dot(self.dot_srv, "#F87171")

    def _build_sidebar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("nav")
        bar.setFixedWidth(150)
        lay = QVBoxLayout(bar)
        lay.setContentsMargins(12, 14, 12, 12)
        lay.setSpacing(3)

        brand = QWidget()
        brand_lay = QHBoxLayout(brand)
        brand_lay.setContentsMargins(8, 2, 8, 14)
        brand_lay.setSpacing(9)
        logo = QLabel()
        logo.setFixedSize(26, 26)
        if ICON_PATH.exists():
            pix = QPixmap(str(ICON_PATH)).scaled(
                26, 26, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            logo.setPixmap(rounded_pixmap(pix, 7))
        brand_lay.addWidget(logo, 0, Qt.AlignVCenter)
        name = QLabel("szVoxTap")
        name.setObjectName("brandName")
        brand_lay.addWidget(name, 0, Qt.AlignVCenter)
        brand_lay.addStretch(1)
        lay.addWidget(brand)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._nav_buttons: list[NavButton] = []
        for index, (icon, label, _title, _sub) in enumerate(NAV):
            btn = NavButton(icon, label, self._theme)
            btn.setToolTip(label)
            btn.clicked.connect(lambda _=False, i=index: self._go_page(i))
            self._nav_group.addButton(btn, index)
            self._nav_buttons.append(btn)
            lay.addWidget(btn)

        lay.addStretch(1)

        # 底部：灰色分割线在帮助上方，帮助/关于居中
        divider = QFrame()
        divider.setObjectName("cellLine")
        divider.setFixedHeight(1)
        div_wrap = QVBoxLayout()
        div_wrap.setContentsMargins(8, 0, 8, 8)
        div_wrap.addWidget(divider)
        lay.addLayout(div_wrap)

        btn_help = self._side_link("帮助", self._open_help, "界面说明都在这里")
        lay.addWidget(btn_help)
        btn_about = self._side_link("关于", self._open_about, "版本与项目信息")
        lay.addWidget(btn_about)

        status = QWidget()
        status.setVisible(False)  # 原型把连接状态收进横幅，侧栏不再占一行
        status_lay = QHBoxLayout(status)
        status_lay.setContentsMargins(8, 9, 8, 0)
        status_lay.setSpacing(8)
        self.side_dot = QLabel()
        self.side_dot.setFixedSize(8, 8)
        self.side_dot.setToolTip("未连接")
        status_lay.addWidget(self.side_dot, 0, Qt.AlignVCenter)
        self.side_tip = QLabel("未连接")
        self.side_tip.setObjectName("navTip")
        status_lay.addWidget(self.side_tip, 1, Qt.AlignVCenter)
        lay.addWidget(status)

        self._paint_dot(self.side_dot, self.c("ink4"))
        return bar

    def _side_link(self, text: str, slot, tip: str) -> QPushButton:
        """侧栏底部居中的文字入口（帮助 / 关于）。"""
        btn = QPushButton(text)
        btn.setObjectName("sideLink")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(tip)
        btn.setFixedHeight(26)
        btn.clicked.connect(slot)
        return btn

    def _scroll(self, content: QWidget) -> QWidget:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.viewport().setAutoFillBackground(False)
        area.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        area.setWidget(content)
        return area

    def _go_page(self, index: int) -> None:
        if 0 <= index < self.stack.count():
            self.stack.setCurrentIndex(index)
            for i, btn in enumerate(self._nav_buttons[:len(NAV)]):
                btn.setChecked(i == index)
            if index == LOG_PAGE:
                self._refresh_log_view()

    # ------------------------------------------------------------ 通用零件
    def c(self, name: str) -> str:
        """按当前主题取色值。"""
        palette = PALETTES.get(self._theme) or PALETTES["light"]
        return palette.get(name, palette["ink"])

    def _page_header(self, nav_index: int) -> QHBoxLayout:
        _icon, _label, title, _subtitle = NAV[nav_index]
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 14)
        row.setSpacing(10)
        lbl_title = QLabel(title)
        lbl_title.setObjectName("pageTitle")
        # 原型 topbar 只有页面标题，不再显示副标题面包屑
        row.addWidget(lbl_title, 0, Qt.AlignBottom)
        row.addStretch(1)
        return row

    def _sect(self, text: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(2, 16, 2, 8)
        row.setSpacing(12)
        label = QLabel(text)
        label.setObjectName("sectLabel")
        row.addWidget(label, 0, Qt.AlignVCenter)
        line = QFrame()
        line.setObjectName("sectLine")
        line.setFixedHeight(1)
        row.addWidget(line, 1, Qt.AlignVCenter)
        return row

    def _panel(self) -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("panel")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)
        return frame, lay

    def _panel_header(self, title: str) -> tuple[QHBoxLayout, QLabel]:
        row = QHBoxLayout()
        row.setSpacing(12)
        label = QLabel(title)
        label.setObjectName("panelTitle")
        row.addWidget(label, 0, Qt.AlignVCenter)
        row.addStretch(1)
        return row, label

    def _mk_switch(self, checked: bool = False) -> Switch:
        sw = Switch(None, checked, self._theme)
        self._switches.append(sw)
        return sw

    def _icon_label(self, name: str, size: int = 34,
                    icon_size: int = 17) -> QLabel:
        """灰底小方块 + 线性图标（快速卡左上角那种）。"""
        label = QLabel()
        label.setObjectName("qcardIc")
        label.setFixedSize(size, size)
        label.setAlignment(Qt.AlignCenter)
        label.setPixmap(make_icon_pixmap(name, self.c("ink2"), icon_size))
        self._icon_labels.append((label, name))
        return label

    def _btn(self, text: str, name: str = "", tip: str = "") -> QPushButton:
        btn = QPushButton(text)
        btn.setCursor(Qt.PointingHandCursor)
        if name:
            btn.setObjectName(name)
        if tip:
            btn.setToolTip(tip)
        return btn

    def _set_cell(self, title: str, desc: str, control: QWidget,
                  line: bool = True,
                  pad: tuple[int, int, int, int] = (16, 13, 16, 13),
                  badge: str = "") -> QWidget:
        """设置面板里的一个格子：左标题(+可选徽章)+说明，右控件，底部分隔线。"""
        # 用 QFrame 而不是 QWidget：普通 QWidget 需要 WA_StyledBackground
        # 才会画 QSS 里的 background，这里直接用 QFrame 省事。
        cell = QFrame()
        cell.setObjectName("setCell")
        outer = QVBoxLayout(cell)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QWidget()
        row = QHBoxLayout(body)
        row.setContentsMargins(*pad)
        row.setSpacing(14)

        text = QVBoxLayout()
        text.setSpacing(1)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(7)
        lbl = QLabel(title)
        lbl.setObjectName("setTitle")
        title_row.addWidget(lbl, 0, Qt.AlignVCenter)
        if badge:
            b = QLabel(badge)
            b.setObjectName("badgeGray")
            b.setProperty("cellBadge", True)
            title_row.addWidget(b, 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        text.addLayout(title_row)
        if desc:
            sub = QLabel(desc)
            sub.setObjectName("setDesc")
            text.addWidget(sub)
        row.addLayout(text, 1)
        row.addWidget(control, 0, Qt.AlignVCenter)
        outer.addWidget(body)

        if line:
            sep = QFrame()
            sep.setObjectName("cellLine")
            sep.setFixedHeight(1)
            outer.addWidget(sep)
        return cell

    # ------------------------------------------------------------ 页面 1：设备
    def _device_page(self) -> QWidget:
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(20, 18, 20, 26)
        lay.setSpacing(0)

        lay.addLayout(self._page_header(0))
        lay.addWidget(self._banner())
        lay.addWidget(self._quick_cards())
        # 原型：卡片之间只留 12px 间距，不再额外套「连接 / 通用设置 / 软件辅助」分组标题
        gap1 = QWidget()
        gap1.setFixedHeight(12)
        lay.addWidget(gap1)
        lay.addWidget(self._connection_panel())
        gap2 = QWidget()
        gap2.setFixedHeight(12)
        lay.addWidget(gap2)
        lay.addWidget(self._general_card())
        lay.addStretch(1)
        return self._scroll(content)

    def _banner(self) -> QWidget:
        """设备横幅：白底卡片 + 绿色状态胶囊，深色只留给「选择设备」。

        和下方「连接」卡同一套语言（surface + 1px line + 14px 圆角），
        深色从「一大块」收成「一小颗」，识别度保留、重量平衡。
        """
        card = QFrame()
        card.setObjectName("banner")
        card.setFixedHeight(104)
        lay = QHBoxLayout(card)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(14)

        icon_box = QLabel()
        icon_box.setObjectName("bannerIcon")
        icon_box.setFixedSize(48, 48)
        icon_box.setAlignment(Qt.AlignCenter)
        icon_box.setPixmap(make_icon_pixmap("phone", self.c("ink2"), 22, 1.6))
        icon_box.setToolTip("手机端主页")
        lay.addWidget(icon_box, 0, Qt.AlignVCenter)

        meta = QVBoxLayout()
        meta.setSpacing(2)

        top = QHBoxLayout()
        top.setSpacing(8)
        eyebrow = QLabel("当前设备")
        eyebrow.setObjectName("bannerEyebrow")
        top.addWidget(eyebrow, 0, Qt.AlignVCenter)
        self.lbl_dev_badge = QLabel("未连接")
        self.lbl_dev_badge.setObjectName("badgeGray")
        top.addWidget(self.lbl_dev_badge, 0, Qt.AlignVCenter)
        btn_refresh = self._btn("", "btnIcon", "刷新设备状态")
        btn_refresh.setIcon(make_icon("refresh", self.c("ink3"), 14, 1.8))
        btn_refresh.setIconSize(QSize(14, 14))
        btn_refresh.setFixedSize(22, 22)
        btn_refresh.clicked.connect(self._refresh_codes)
        top.addWidget(btn_refresh, 0, Qt.AlignVCenter)
        top.addStretch(1)
        meta.addLayout(top)

        title = QLabel("szVoxTap 手机端")
        title.setObjectName("bannerTitle")
        meta.addWidget(title, 0, Qt.AlignLeft)
        self.lbl_dev_hint = QLabel("等待手机通过二维码或连接码接入")
        self.lbl_dev_hint.setObjectName("bannerHint")
        meta.addWidget(self.lbl_dev_hint, 0, Qt.AlignLeft)
        meta.addStretch(1)
        lay.addLayout(meta, 1)

        # 右列：上「蓝牙设置 ›」（灰字链接），下「选择设备」（全卡唯一深色块）
        actions = QVBoxLayout()
        actions.setSpacing(6)
        actions.setContentsMargins(0, 0, 0, 0)
        btn_bt = self._btn("蓝牙设置 ›", "bannerLink",
                           "打开 Windows 蓝牙设置")
        btn_bt.clicked.connect(self._open_bluetooth)
        actions.addWidget(btn_bt, 0, Qt.AlignRight)
        actions.addStretch(1)
        btn_pick = self._btn("选择设备", "btnPick",
                             "粘贴手机连接码完成配对")
        btn_pick.clicked.connect(self._choose_device)
        actions.addWidget(btn_pick, 0, Qt.AlignRight)
        lay.addLayout(actions, 0)
        return card

    def _quick_cards(self) -> QWidget:
        wrap = QWidget()
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 12, 0, 0)
        row.setSpacing(12)

        # 原型三张单行卡：左「图标 + 标题」，右「状态点 + 文字操作」
        # 1. 按键接收 ●灰点 · 配置
        card, act_btn = self._qcard("keys", ("配置",), "按键接收")
        act_btn[0].clicked.connect(lambda: self._go_page(1))
        self.dot_key = card.findChild(Dot, "qcardDot")
        row.addWidget(card, 1)

        # 2. 遥控器服务 ●红点 · 启动
        card, act_btn = self._qcard("remote", ("启动",), "遥控器服务")
        self.btn_service = act_btn[0]
        self.btn_service.clicked.connect(self._toggle)
        self.dot_srv = card.findChild(Dot, "qcardDot")
        row.addWidget(card, 1)

        # 3. 检查更新 v0.5.0 · 检查（关于已移到侧栏底部）
        card, act_btn = self._qcard("update", ("检查",), "检查更新",
                                    with_desc=True)
        act_btn[0].clicked.connect(self._check_update)
        self.lbl_version = card.findChild(QLabel, "qcardDesc")
        row.addWidget(card, 1)
        return wrap

    def _qcard(self, icon: str, actions: tuple[str, ...],
               title: str, with_desc: bool = False
               ) -> tuple[QFrame, list[QPushButton]]:
        card = QFrame()
        card.setObjectName("qcard")
        card.setMinimumWidth(0)  # 防止单行内容把第三张卡挤出窗口
        lay = QHBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(12)

        # 原型：单行极简 —— 左「图标 + 标题」，右「状态点/版本 + 文字操作」
        left = QHBoxLayout()
        left.setSpacing(11)
        left.addWidget(self._icon_label(icon, size=16, icon_size=16),
                       0, Qt.AlignVCenter)
        lbl_title = QLabel(title)
        lbl_title.setObjectName("qcardTitle")
        left.addWidget(lbl_title, 0, Qt.AlignVCenter)
        lay.addLayout(left, 1)

        # 状态点（版本号那张卡无点）
        status = QHBoxLayout()
        status.setSpacing(6)
        dot = Dot(6, self.c("ink4"))
        dot.setObjectName("qcardDot")
        dot.setToolTip("状态")
        status.addWidget(dot, 0, Qt.AlignVCenter)
        if with_desc:
            desc = QLabel("")
            desc.setObjectName("qcardDesc")
            desc.setWordWrap(False)
            desc.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            status.addWidget(desc, 0, Qt.AlignVCenter)
        if title == "检查更新":
            # 检查更新卡只显示版本号，不显示状态圆点
            dot.hide()
        lay.addLayout(status, 0)

        btns: list[QPushButton] = []
        act = QHBoxLayout()
        act.setSpacing(10)
        for text in actions:
            btn = self._btn(text, "qcardLink")
            # 原型：只有「启动」用强色（.link.strong），其余是灰字
            if text == "启动":
                btn.setProperty("strong", True)
            btn.clicked.connect(lambda: None)
            act.addWidget(btn, 0, Qt.AlignVCenter)
            btns.append(btn)
        lay.addLayout(act, 0)
        return card, btns

    def _connection_panel(self) -> QWidget:
        """原型连接卡：卡头（连接 / 状态 / 启动服务）+ 左二维码右参数 + 底部状态栏。"""
        panel = QFrame()
        panel.setObjectName("panel")
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---------------- 卡头
        head = QHBoxLayout()
        head.setContentsMargins(18, 12, 18, 9)
        head.setSpacing(10)
        title = QLabel("连接")
        title.setObjectName("panelTitle")
        head.addWidget(title, 0, Qt.AlignVCenter)
        badge = QWidget()
        badge_lay = QHBoxLayout(badge)
        badge_lay.setContentsMargins(7, 2, 8, 2)
        badge_lay.setSpacing(6)
        self.dot_run = Dot(6, self.c("ink4"))
        self.dot_run.setToolTip("服务状态")
        badge_lay.addWidget(self.dot_run, 0, Qt.AlignVCenter)
        self.lbl_state = QLabel("未启动")
        self.lbl_state.setObjectName("badgeGray")
        badge_lay.addWidget(self.lbl_state, 0, Qt.AlignVCenter)
        head.addWidget(badge, 0, Qt.AlignVCenter)
        self._paint_dot(self.dot_run, self.c("ink4"))
        head.addStretch(1)
        self.btn_start = self._btn("启动服务", "btnPrimary")
        self.btn_start.clicked.connect(self._toggle)
        head.addWidget(self.btn_start, 0, Qt.AlignVCenter)
        root.addLayout(head)
        sep = QFrame()
        sep.setObjectName("cellLine")
        sep.setFixedHeight(1)
        root.addWidget(sep)

        # ---------------- 主体：左二维码 / 右页签与参数
        body = QHBoxLayout()
        body.setContentsMargins(18, 16, 18, 16)
        body.setSpacing(28)

        qr_col = QWidget()
        qr_col.setFixedWidth(212)
        self.lbl_qr = QLabel("启动后显示二维码")
        self.lbl_qr.setObjectName("qrBox")
        self.lbl_qr.setFixedSize(212, 212)
        self.lbl_qr.setAlignment(Qt.AlignCenter)
        self._style_qr()
        q = QVBoxLayout(qr_col)
        q.setContentsMargins(0, 0, 0, 0)
        q.addWidget(self.lbl_qr, 0, Qt.AlignHCenter | Qt.AlignTop)
        body.addWidget(qr_col, 0, Qt.AlignTop)

        info_box = QWidget()
        # 原型 .conn-rows 是 max-width:430，不是固定宽；窄窗口要能继续收
        info_box.setMaximumWidth(430)
        info = QVBoxLayout(info_box)
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(13)
        # 连体页签「网络直连 / 线缆连接 / 蓝牙连接」
        self.seg_channel = ChoiceBox(
            [("网络直连", "lan"), ("线缆连接", "usb"), ("蓝牙连接", "bt")],
            segmented=True)
        self.seg_channel.on_change = self._on_channel_changed
        self.seg_channel.set_value("lan")
        info.addWidget(self.seg_channel, 0, Qt.AlignLeft)

        rows = QVBoxLayout()
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)

        def conn_row(key_text: str, value: QWidget, last: bool = False) -> None:
            """一行「键 + 值」，底部 1px 分隔线（原型 .conn-row）。"""
            holder = QWidget()
            holder.setObjectName("connRow")
            col = QVBoxLayout(holder)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(0)
            body = QWidget()
            line = QHBoxLayout(body)
            line.setContentsMargins(0, 0, 0, 6)
            line.setSpacing(14)
            key = QLabel(key_text)
            key.setObjectName("connKey")
            line.addWidget(key, 0, Qt.AlignVCenter)
            line.addStretch(1)
            line.addWidget(value, 0, Qt.AlignVCenter)
            col.addWidget(body)
            if not last:
                sep = QFrame()
                sep.setObjectName("cellLine")
                sep.setFixedHeight(1)
                col.addWidget(sep)
                col.addSpacing(6)
            rows.addWidget(holder)

        self.cb_ip = QComboBox()
        self.cb_ip.setFixedSize(150, 26)
        self._fill_ips()
        self.cb_ip.currentTextChanged.connect(self._on_ip_changed)
        ip_row = QWidget()
        ip_lay = QHBoxLayout(ip_row)
        ip_lay.setContentsMargins(0, 0, 0, 0)
        ip_lay.setSpacing(7)
        ip_lay.addWidget(self.cb_ip, 0, Qt.AlignVCenter)
        btn_ip_refresh = self._btn("", "btnIcon", "刷新网卡列表")
        btn_ip_refresh.setIcon(make_icon("refresh", self.c("ink3"), 15, 1.8))
        btn_ip_refresh.setIconSize(QSize(15, 15))
        btn_ip_refresh.setFixedSize(26, 26)
        btn_ip_refresh.clicked.connect(self._fill_ips)
        ip_lay.addWidget(btn_ip_refresh, 0, Qt.AlignVCenter)
        conn_row("IP 地址", ip_row)

        # 端口：可直接编辑（原型是右对齐纯文本，这里做成无边框数字框）
        self.sp_port = QSpinBox()
        self.sp_port.setObjectName("connPort")
        self.sp_port.setRange(1024, 65535)
        self.sp_port.setValue(int(os.getenv("VOX_PORT") or 5005))
        self.sp_port.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.sp_port.setButtonSymbols(QSpinBox.NoButtons)
        self.sp_port.setKeyboardTracking(False)   # 回车/失焦才触发，别每敲一位重绑
        self.sp_port.setFixedSize(76, 22)
        self.sp_port.setToolTip("可直接修改（1024-65535），改完自动重新监听")
        self.sp_port.valueChanged.connect(self._on_port_changed)
        conn_row("端口", self.sp_port)

        self.lbl_pin = QLabel("676036")
        self.lbl_pin.setObjectName("connValue")
        self.lbl_pin.setToolTip("浏览器打开配对页时需输入；App 扫码无需输入")
        pin_row = QWidget()
        pin_lay = QHBoxLayout(pin_row)
        pin_lay.setContentsMargins(0, 0, 0, 0)
        pin_lay.setSpacing(6)
        pin_lay.addWidget(self.lbl_pin, 0, Qt.AlignVCenter)
        tail = QLabel("（浏览器需输入）")
        tail.setObjectName("note")
        pin_lay.addWidget(tail, 0, Qt.AlignVCenter)
        conn_row("配对 PIN", pin_row, last=True)
        info.addLayout(rows)

        code_row = QHBoxLayout()
        code_row.setSpacing(8)
        self.ed_code = QPlainTextEdit()
        self.ed_code.setObjectName("codeArea")
        self.ed_code.setReadOnly(True)
        self.ed_code.setMinimumWidth(0)
        self.ed_code.setFixedHeight(34)
        self.ed_code.setLineWrapMode(QPlainTextEdit.NoWrap)
        # 原型地址框是只读单行 input：内容再长也不出现滚动条，只裁切显示
        self.ed_code.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.ed_code.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.ed_code.setPlaceholderText("启动服务后生成连接码")
        code_row.addWidget(self.ed_code, 1)
        self.btn_copy = self._btn("复制", "btnSm")
        self.btn_copy.setFixedHeight(34)
        self.btn_copy.clicked.connect(self._copy_addr)
        code_row.addWidget(self.btn_copy, 0, Qt.AlignVCenter)
        info.addLayout(code_row)

        body.addWidget(info_box, 1)
        root.addLayout(body)

        sep2 = QFrame()
        sep2.setObjectName("cellLine")
        sep2.setFixedHeight(1)
        root.addWidget(sep2)

        # ---------------- 底部状态栏：设备 / 传输速率 / 已收包 / 运行时长
        foot_wrap = QFrame()
        foot_wrap.setObjectName("connFoot")
        foot = QHBoxLayout(foot_wrap)
        foot.setContentsMargins(18, 11, 18, 11)
        foot.setSpacing(34)

        def stat(k: str, value: QLabel) -> None:
            cell = QHBoxLayout()
            cell.setContentsMargins(0, 0, 0, 0)
            cell.setSpacing(7)
            k_lbl = QLabel(k)
            k_lbl.setObjectName("statKey")
            cell.addWidget(k_lbl, 0, Qt.AlignVCenter)
            value.setObjectName("statValue")
            cell.addWidget(value, 0, Qt.AlignVCenter)
            foot.addLayout(cell)

        self.lbl_peer = QLabel("—")
        self.lbl_peer.setToolTip("手机连接状态")
        self.lbl_rate = QLabel("0.0 KB/s")
        self.lbl_pkt = QLabel("0")
        self.lbl_uptime = QLabel("00:00")
        stat("设备", self.lbl_peer)
        stat("传输速率", self.lbl_rate)
        stat("已收包", self.lbl_pkt)
        stat("运行时长", self.lbl_uptime)
        foot.addStretch(1)
        root.addWidget(foot_wrap)
        return panel

    def _fill_ips(self) -> None:
        """枚举本机 IPv4；下拉选中的地址会写进二维码连接码。

        和服务端共用 get_local_ips()：顺序、过滤规则一致，避免「下拉里有
        这个地址、服务端却没绑它」这种连不上的情况。
        """
        if not hasattr(self, "cb_ip"):
            return
        ips: list[str] = get_local_ips()
        if not ips:
            try:
                for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
                    if not ip.startswith(("127.", "169.254.")):
                        ips.append(ip)
            except OSError:
                pass
        if "127.0.0.1" not in ips:
            ips.append("127.0.0.1")
        current = self.cb_ip.currentText()
        self.cb_ip.blockSignals(True)
        self.cb_ip.clear()
        self.cb_ip.addItems(ips)
        idx = self.cb_ip.findText(current)
        self.cb_ip.setCurrentIndex(idx if idx >= 0 else 0)
        self.cb_ip.blockSignals(False)

        # 服务已在跑时：地址列表变了（换网/DHCP 换地址）或选中的地址没人监听，
        # 都按新地址重开一次，否则二维码指向一个没人监听的 IP。
        prev = getattr(self, "_last_ip_list", [])
        self._last_ip_list = list(ips)
        self._rebind_if_needed(force=bool(prev) and set(prev) != set(ips))

    def _rebind_if_needed(self, force: bool = False) -> None:
        """当前地址（或网卡列表变化）没被监听时，按新地址重开一次服务。"""
        if self.runtime is None or not hasattr(self, "cb_ip"):
            return
        bound = set(getattr(self.runtime, "bound_hosts", []) or [])
        if not bound:
            return                      # 还在启动中，等绑完再说
        selected = self.cb_ip.currentText()
        if not force and (not selected or selected in bound):
            return
        self._append_log("检测到网络地址变化，正在按新地址重新监听…")
        self._restart_runtime()

    def _watch_network(self) -> None:
        """定时比对网卡列表：地址变了就刷新下拉，并触发必要的重绑。"""
        if self._closing or self.runtime is None or not hasattr(self, "cb_ip"):
            return
        local = get_local_ips()
        if not local:
            return
        known = {ip for ip in getattr(self, "_last_ip_list", [])
                 if ip != "127.0.0.1"}
        if set(local) != known:
            self._fill_ips()            # 内部会按需重绑
            return
        self._rebind_if_needed()

    def _on_ip_changed(self, _value: str) -> None:
        self._last_code = ""
        # 未启动时预览地址随下拉切换
        if self.runtime is None and hasattr(self, "ed_code") \
                and self._channel() == "lan":
            preview = self._preview_addr()
            self.ed_code.setPlainText(preview)
            self._set_qr(preview)
        self._refresh_codes()
        # 已启动：换网卡地址要立刻按新地址重绑，否则二维码指向没人听的 IP
        if self.runtime is not None:
            self._append_log("IP 地址切换为 %s，正在重新监听…"
                             % self.cb_ip.currentText())
            self._restart_runtime()

    def _code_for_ip(self, code: str) -> str:
        """把连接码里的 host 换成下拉选中的地址（局域网多个网卡时很关键）。"""
        ip = self.cb_ip.currentText() if hasattr(self, "cb_ip") else ""
        if not code or not ip or ip == "127.0.0.1":
            return code
        try:
            u = urlparse(code)
            q = dict(parse_qsl(u.query, keep_blank_values=True))
            if q.get("host") == ip:
                return code
            q["host"] = ip
            return urlunparse(u._replace(query=urlencode(q)))
        except Exception:
            return code

    def _on_port_changed(self, value: int) -> None:
        """端口改完立刻生效：运行中按新端口重开监听。"""
        self._last_code = ""
        if self.runtime is not None:
            self._append_log("端口改为 %d，正在重新监听…" % value)
            self._restart_runtime()
            return
        if hasattr(self, "ed_code") and self._channel() == "lan":
            preview = self._preview_addr()
            self.ed_code.setPlainText(preview)
            self._set_qr(preview)

    def _edit_port(self) -> None:
        """兼容旧入口：直接把焦点给端口输入框。"""
        if hasattr(self, "sp_port"):
            self.sp_port.setFocus()
            self.sp_port.selectAll()

    def _preview_addr(self) -> str:
        """未启动时的局域网预览地址：http://<IP>:<端口>（对齐原型静态文案）。"""
        ip = self.cb_ip.currentText() if hasattr(self, "cb_ip") else ""
        if not ip or ip == "127.0.0.1":
            ip = "172.16.0.66"
        port = self.sp_port.value() if hasattr(self, "sp_port") else 5005
        return "http://%s:%d" % (ip, port)

    def _copy_addr(self) -> None:
        text = self.ed_code.toPlainText()
        if text:
            QApplication.clipboard().setText(text)
            self._status("连接码已复制")

    def _general_card(self) -> QWidget:
        card = QFrame()
        card.setObjectName("setCard")
        root = QVBoxLayout(card)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        # 原型：通用设置卡自带标题栏
        head = QWidget()
        head_lay = QHBoxLayout(head)
        head_lay.setContentsMargins(16, 13, 16, 9)
        cap = QLabel("通用设置")
        cap.setObjectName("panelTitle")
        head_lay.addWidget(cap, 0, Qt.AlignVCenter)
        head_lay.addStretch(1)
        root.addWidget(head)
        sep = QFrame()
        sep.setObjectName("cellLine")
        sep.setFixedHeight(1)
        root.addWidget(sep)

        grid_holder = QFrame()
        grid_holder.setObjectName("setGrid")
        grid = QGridLayout(grid_holder)
        grid.setContentsMargins(0, 0, 0, 0)
        # 原型 .set-grid：1px 缝隙 + 底色当分隔线，两列随宽度自适应
        grid.setSpacing(1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        self.chk_boot = self._mk_switch(bool(self._prefs.get("boot")))
        self.chk_boot.toggled.connect(self._save_prefs)
        grid.addWidget(self._set_cell("随 Windows 启动", "登录后后台运行",
                                      self.chk_boot, line=False), 0, 0)

        self.chk_autostart = self._mk_switch(
            bool(self._prefs.get("autostart", True)))
        self.chk_autostart.toggled.connect(self._save_prefs)
        grid.addWidget(self._set_cell("启动程序时自动运行服务",
                                      "自动连接上次的手机",
                                      self.chk_autostart, line=False), 0, 1)

        self.chk_hide = self._mk_switch(bool(self._prefs.get("hide")))
        self.chk_hide.toggled.connect(self._save_prefs)
        grid.addWidget(self._set_cell("关闭窗口时隐藏到任务栏", "",
                                      self.chk_hide, line=False,
                                      badge="保留右下角图标"), 1, 0)

        self.choice_theme = ChoiceBox(THEME_OPTIONS)
        self.choice_theme.on_change = self._on_theme_choice
        self.choice_theme.set_value(self._theme_setting)
        grid.addWidget(self._set_cell("外观", "", self.choice_theme,
                                      line=False, badge="界面主题"), 1, 1)
        root.addWidget(grid_holder)
        return card

    def _assist_card(self) -> QWidget:
        card = QFrame()
        card.setObjectName("setCard")
        grid = QGridLayout(card)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)

        actions = QWidget()
        row = QHBoxLayout(actions)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        btn_help = self._btn("查看帮助 ↗", "btnLink")
        btn_help.clicked.connect(self._open_help)
        row.addWidget(btn_help)
        btn_open = self._btn("打开日志位置", "btnLink")
        btn_open.clicked.connect(self._open_log_dir)
        row.addWidget(btn_open)
        btn_export = self._btn("导出日志", "btnLink")
        btn_export.clicked.connect(self._export_log)
        row.addWidget(btn_export)
        self.chk_diag = self._mk_switch(bool(self._prefs.get("diag", True)))
        self.chk_diag.toggled.connect(self._save_prefs)
        row.addWidget(self.chk_diag, 0, Qt.AlignVCenter)

        grid.addWidget(self._set_cell("诊断日志", "记录按键与语音排查信息，本地保存",
                                      actions, line=False), 0, 0)
        return card

    # ------------------------------------------------------------ 页面 2：按键
    def _keys_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(20, 18, 20, 4)
        lay.setSpacing(0)

        head = self._page_header(1)
        self.cb_device = QComboBox()
        self.cb_device.addItem("szVoxTap App · 手机端", "phone")
        self.cb_device.setFixedWidth(196)
        self.cb_device.setToolTip("当前接入的手机设备")
        head.addWidget(self.cb_device, 0, Qt.AlignVCenter)
        lay.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(20)
        body.addWidget(self._phone_preview(), 0, Qt.AlignTop)
        body.addWidget(self._key_detail_panel(), 1, Qt.AlignTop)
        lay.addLayout(body)

        # 原型 .keys-foot：紧跟键盘预览下方（margin-top 14），不是贴窗口底
        lay.addSpacing(14)
        lay.addLayout(self._keys_bottom_bar())
        lay.addStretch(1)

        outer.addWidget(self._scroll(content), 1)
        return page

    def _phone_preview(self) -> QWidget:
        """手机布局预览：左右各三键 + 中间圆盘 + 底部语音键。"""
        card = QFrame()
        card.setObjectName("phonePreview")
        card.setFixedWidth(416)
        card.setToolTip("手机主界面（与 App 布局一致），点按键可编辑映射")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(0)

        top = QHBoxLayout()
        top.setSpacing(8)

        left = QVBoxLayout()
        left.setSpacing(4)
        for button in PHONE_LEFT:
            left.addWidget(self._phone_key(button))
        top.addLayout(left, 0)

        top.addWidget(self._phone_dpad(), 0, Qt.AlignCenter)

        right = QVBoxLayout()
        right.setSpacing(4)
        for button in PHONE_RIGHT:
            right.addWidget(self._phone_key(button))
        top.addLayout(right, 0)
        lay.addLayout(top)

        voice = self._phone_key("voice")
        # QSS 的 min-height 会覆盖 setFixedSize 设的最小高度，布局空间不够时
        # 语音键会被压扁成椭圆。这里套一层固定尺寸的容器，保证 52×52 正圆。
        voice_slot = QWidget()
        voice_slot.setFixedSize(voice.width(), voice.height())
        slot_lay = QVBoxLayout(voice_slot)
        slot_lay.setContentsMargins(0, 0, 0, 0)
        slot_lay.setSpacing(0)
        slot_lay.addWidget(voice)
        lay.addSpacing(14)
        lay.addWidget(voice_slot, 0, Qt.AlignHCenter)
        return card

    def _phone_dpad(self) -> QWidget:
        """196×196 圆盘：外层浅灰环 + 内层白圆，上/左/OK/右/下。"""
        pad = QFrame()
        pad.setObjectName("dpad")
        pad.setFixedSize(196, 196)
        inner = QFrame(pad)
        inner.setObjectName("dpadInner")
        inner.setGeometry(23, 23, 150, 150)
        for button, (x, y) in (("up", (76, 34)), ("left", (34, 76)),
                               ("ok", (70, 70)), ("right", (118, 76)),
                               ("down", (76, 118))):
            btn = self._phone_key(button)
            btn.setParent(pad)
            btn.move(x, y)
            btn.show()
        inner.lower()      # 白圆垫在方向键下面
        return pad

    def _phone_key(self, button: str) -> QPushButton:
        btn = QPushButton()
        btn.setObjectName(self._key_object_name(button, False))
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFocusPolicy(Qt.NoFocus)
        width, height = self._key_size(button)
        btn.setFixedSize(width, height)
        btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        if button in ("up", "down", "left", "right"):
            btn.setIconSize(QSize(16, 16))
            btn.setIcon(make_icon(button, self.c("ink2"), 16, 2.0))
        btn.clicked.connect(lambda _=False, b=button: self._select_key(b))
        self._phone_keys[button] = btn
        return btn

    @staticmethod
    def _key_size(button: str) -> tuple[int, int]:
        if button == "ok":
            return 56, 56
        if button == "voice":
            return 52, 52
        if button in ("up", "down", "left", "right"):
            return 44, 44
        return 84, 45

    @staticmethod
    def _key_object_name(button: str, selected: bool) -> str:
        if button in ("up", "down", "left", "right"):
            base = "pdir"
        elif button == "ok":
            base = "pok"
        elif button == "voice":
            base = "pvoice"
        else:
            base = "pkey"
        return base + ("Sel" if selected else "")

    def _key_detail_panel(self) -> QWidget:
        panel, lay = self._panel()
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(10)
        self.lbl_key_name = QLabel("主页")
        self.lbl_key_name.setObjectName("keyHeading")
        head.addWidget(self.lbl_key_name, 0, Qt.AlignVCenter)
        head.addStretch(1)
        btn_restore = self._btn("恢复该键", "btnGhost")
        btn_restore.setToolTip("把该键的单击 / 双击 / 长按恢复为默认")
        btn_restore.clicked.connect(self._reset_current_key)
        head.addWidget(btn_restore, 0, Qt.AlignVCenter)
        lay.addLayout(head)
        lay.addSpacing(4)

        note = QLabel("单击 / 双击 / 长按可分别绑定动作；映射保存在电脑端，"
                      "App 连接后拉取。")
        note.setObjectName("note")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addSpacing(6)

        for index, (press, press_label) in enumerate(PRESSES):
            row = QWidget()
            row_lay = QVBoxLayout(row)
            row_lay.setContentsMargins(0, 0, 0, 0)
            row_lay.setSpacing(0)

            body = QWidget()
            body_lay = QHBoxLayout(body)
            body_lay.setContentsMargins(0, 9, 0, 9)
            body_lay.setSpacing(9)

            cap = QLabel(press_label)
            cap.setObjectName("sliderKey")
            cap.setFixedWidth(52)  # 原型 .detail-row 首列 52px
            body_lay.addWidget(cap, 0, Qt.AlignVCenter)

            value = QLabel("未设置")
            value.setObjectName("detailVal")
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            body_lay.addWidget(value, 1)
            self._detail_values[press] = value

            btn_set = self._btn("设置", "btnSm")
            btn_set.setFixedWidth(58)
            btn_set.setToolTip("点一下，再按一个电脑按键完成绑定")
            btn_set.clicked.connect(
                lambda _=False, p=press: self._capture_key(self._current_key, p))
            body_lay.addWidget(btn_set, 0, Qt.AlignVCenter)

            btn_clear = self._btn("清除", "btnSm")
            btn_clear.setFixedWidth(58)
            btn_clear.setToolTip("清空该动作的绑定")
            btn_clear.clicked.connect(
                lambda _=False, p=press: self._clear_key(self._current_key, p))
            body_lay.addWidget(btn_clear, 0, Qt.AlignVCenter)

            row_lay.addWidget(body)
            if index < len(PRESSES) - 1:
                sep = QFrame()
                sep.setObjectName("cellLine")
                sep.setFixedHeight(1)
                row_lay.addWidget(sep)
            lay.addWidget(row)

        lay.addStretch(1)
        return panel

    def _refresh_keys(self) -> None:
        """刷新手机面板的键面 / 选中态，以及右侧详情面板的数值。"""
        km = get_keymap()
        for button, btn in self._phone_keys.items():
            name = self._button_names.get(button, button)
            value = km.label(button, "tap")
            selected = button == self._current_key
            object_name = self._key_object_name(button, selected)

            if button in ("up", "down", "left", "right"):
                btn.setIcon(make_icon(button, self.c("ink") if selected
                                      else self.c("ink2"), 16, 2.0))
            elif button == "voice":
                btn.setIcon(make_icon("voice", self.c("ink") if selected
                                      else self.c("ink2"), 19, 1.7))
            else:
                btn.setText(PHONE_GLYPH.get(button) or self._elide(name, 6))

            btn.setToolTip("%s · 单击 %s" % (name, value))
            if btn.objectName() != object_name:
                btn.setObjectName(object_name)
                _repolish(btn)

        name = self._button_names.get(self._current_key, self._current_key)
        if hasattr(self, "lbl_key_name"):
            # 详情标题同键面：英文缩写（Home/Cus1/…），方向键保留中文名
            key = self._current_key
            glyph = PHONE_GLYPH.get(key)
            self.lbl_key_name.setText(
                glyph if glyph and key not in ("up", "down", "left", "right",
                                               "voice") else name)
        for press, _press_label in PRESSES:
            lbl = self._detail_values.get(press)
            if lbl is not None:
                value = km.label(self._current_key, press)
                empty = value in ("", "未设置")
                lbl.setText("未设置" if empty else value)
                target = "detailValMuted" if empty else "detailVal"
                if lbl.objectName() != target:
                    lbl.setObjectName(target)
                    _repolish(lbl)

    def _select_key(self, button: str) -> None:
        if button not in self._button_names:
            return
        self._current_key = button
        self._refresh_keys()

    def _keys_bottom_bar(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(7)

        btn_detect = self._btn("检测按键", "btnSm")
        btn_detect.setToolTip("查看手机传来的按键动作")
        btn_detect.clicked.connect(self._detect_key)
        row.addWidget(btn_detect)

        btn_reset = self._btn("恢复默认", "btnSm")
        btn_reset.setToolTip("把全部按键恢复为默认映射")
        btn_reset.clicked.connect(self._reset_all_keys)
        row.addWidget(btn_reset)

        btn_import = self._btn("导入", "btnSm")
        btn_import.clicked.connect(self._import_keys)
        row.addWidget(btn_import)

        btn_export = self._btn("导出", "btnSm")
        btn_export.clicked.connect(self._export_keys)
        row.addWidget(btn_export)

        row.addStretch(1)
        path = str(get_keymap().path)
        lbl_path = QLabel(self._elide(path, 52))
        lbl_path.setObjectName("note")
        lbl_path.setToolTip(path)
        row.addWidget(lbl_path, 0, Qt.AlignVCenter)
        return row

    def _capture_key(self, button: str, press: str) -> None:
        name = self._button_names.get(button, button)
        press_label = dict(PRESSES).get(press, press)
        dlg = KeyCaptureDialog(self)
        dlg.setWindowTitle("录入按键 · %s · %s" % (name, press_label))
        if dlg.exec_() == QDialog.Accepted and dlg.vks:
            get_keymap().set(button, press, dlg.vks)
            self._refresh_keys()
            self._append_log("已保存 · %s · %s" % (name, press_label))

    def _clear_key(self, button: str, press: str) -> None:
        get_keymap().set(button, press, [])
        self._refresh_keys()
        name = self._button_names.get(button, button)
        self._append_log("已清除 · %s · %s"
                         % (name, dict(PRESSES).get(press, press)))

    def _reset_current_key(self) -> None:
        get_keymap().reset(self._current_key)
        self._refresh_keys()
        self._append_log("已恢复该键默认 · %s"
                         % self._button_names.get(self._current_key,
                                                  self._current_key))

    def _reset_all_keys(self) -> None:
        get_keymap().reset_all()
        self._refresh_keys()
        self._append_log("按键映射已全部恢复默认")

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
        self._append_log("按键配置已导出：%s" % self._elide(path, 60))

    def _detect_key(self) -> None:
        QMessageBox.information(
            self, "检测按键",
            "请按一下手机上的按键。\n收到的动作会显示在「运行日志」页里。")
        self._go_page(LOG_PAGE)

    # ------------------------------------------------------------ 页面 3：语音
    def _voice_page(self) -> QWidget:
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(20, 18, 20, 26)
        lay.setSpacing(0)

        lay.addLayout(self._page_header(2))
        for index, builder in enumerate((
                self._engine_panel, self._touchpad_panel,
                self._airmouse_panel, self._external_panel,
                self._result_panel)):
            if index:
                lay.addSpacing(12)
            lay.addWidget(builder())
        lay.addStretch(1)
        return self._scroll(content)

    def _engine_panel(self) -> QWidget:
        panel, lay = self._panel()
        head, _title = self._panel_header("识别设置")
        lay.addLayout(head)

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
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(5)
        for col, (title, control) in enumerate((
                ("语音引擎", self.cb_engine),
                ("识别语言", self.cb_lang),
                ("注入方式", self.cb_inject_mode))):
            control.setMinimumWidth(0)
            control.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            header = QLabel(title)
            header.setObjectName("note")
            grid.addWidget(header, 0, col)
            grid.addWidget(control, 1, col)
            grid.setColumnStretch(col, 1)
        lay.addLayout(grid)
        lay.addSpacing(4)

        self.chk_inject = self._mk_switch(True)
        self.chk_inject.setToolTip("关闭后只显示识别结果，不输入到电脑")
        lay.addWidget(self._set_cell("自动输入", "识别完成后输入到光标处",
                                     self.chk_inject, line=False,
                                     pad=(0, 0, 0, 4)))
        lay.setContentsMargins(16, 16, 16, 10)
        return panel

    def _touchpad_panel(self) -> QWidget:
        """与手机端「手势与指针」一一对应，按设备保存并下发。"""
        from . import touchpad

        cfg = touchpad.load_config(self._air_target() or None)
        self._touch_cfg = cfg

        panel, lay = self._panel()
        head, _title = self._panel_header("触控板与手势")
        self.btn_touch_apply = self._btn("应用到手机", "btnSm")
        self.btn_touch_apply.setToolTip("把参数立即推送到选中的设备")
        self.btn_touch_apply.clicked.connect(self._apply_touchpad)
        head.addWidget(self.btn_touch_apply, 0, Qt.AlignVCenter)
        lay.addLayout(head)

        self.sl_touch_sens = QSlider(Qt.Horizontal)
        self.sl_touch_sens.setRange(3, 30)   # 0.3 ~ 3.0
        self.sl_touch_sens.setValue(int(cfg["sensitivity"] * 10))
        row_sens = SlideRow("指针速度", self.sl_touch_sens)
        self.lbl_touch_sens = row_sens.value
        self.sl_touch_sens.valueChanged.connect(self._touch_changed)
        lay.addWidget(row_sens)

        self.sl_touch_long = QSlider(Qt.Horizontal)
        self.sl_touch_long.setRange(1, 20)   # 100 ~ 2000ms，每档 100
        self.sl_touch_long.setValue(int(cfg["longPressMs"] // 100))
        row_long = SlideRow("长按右键", self.sl_touch_long)
        self.lbl_touch_long = row_long.value
        self.sl_touch_long.valueChanged.connect(self._touch_changed)
        lay.addWidget(row_long)

        grid = QGridLayout()
        grid.setContentsMargins(0, 6, 0, 0)
        grid.setHorizontalSpacing(0)
        grid.setVerticalSpacing(0)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        self.cb_touch_action = QComboBox()
        for label, val in (("右键", "right"), ("中键", "middle"),
                           ("关闭", "off")):
            self.cb_touch_action.addItem(label, val)
        self.cb_touch_action.setCurrentIndex(
            max(0, self.cb_touch_action.findData(cfg["longPressAction"])))
        self.cb_touch_action.currentIndexChanged.connect(self._touch_changed)
        self.cb_touch_action.setFixedWidth(110)
        grid.addWidget(self._set_cell("长按动作", "", self.cb_touch_action,
                                      pad=(0, 13, 16, 13)), 0, 0)

        self.cb_touch_two = QComboBox()
        for label, val in (("关闭", "off"), ("中键", "middle"),
                           ("右键", "right")):
            self.cb_touch_two.addItem(label, val)
        self.cb_touch_two.setCurrentIndex(
            max(0, self.cb_touch_two.findData(cfg["twoFingerClick"])))
        self.cb_touch_two.currentIndexChanged.connect(self._touch_changed)
        self.cb_touch_two.setFixedWidth(110)
        grid.addWidget(self._set_cell("双指轻点", "", self.cb_touch_two,
                                      pad=(16, 13, 0, 13)), 0, 1)

        self.cb_touch_three = QComboBox()
        for label, val in (("关闭", "off"), ("中键", "middle")):
            self.cb_touch_three.addItem(label, val)
        self.cb_touch_three.setCurrentIndex(
            max(0, self.cb_touch_three.findData(cfg["threeFingerClick"])))
        self.cb_touch_three.currentIndexChanged.connect(self._touch_changed)
        self.cb_touch_three.setFixedWidth(110)
        grid.addWidget(self._set_cell("三指轻点", "", self.cb_touch_three,
                                      line=False, pad=(0, 13, 16, 0)), 1, 0)

        self.chk_edge = self._mk_switch(
            bool(self._prefs.get("edgeDetect", True)))
        self.chk_edge.setToolTip("发位移但光标不动时提示并自动重定位"
                                 "（需手机端 0.6 及以上版本）")
        self.chk_edge.toggled.connect(self._save_prefs)
        grid.addWidget(self._set_cell("场景边判定", "", self.chk_edge,
                                      line=False, pad=(16, 13, 0, 0)), 1, 1)

        lay.addLayout(grid)
        self._refresh_touch_values()
        return panel

    def _refresh_touch_values(self) -> None:
        self.lbl_touch_sens.setText(
            "%.1fx" % (self.sl_touch_sens.value() / 10.0))
        self.lbl_touch_long.setText("%dms" % (self.sl_touch_long.value() * 100))

    def _touch_changed(self, *_args) -> None:
        if not hasattr(self, "lbl_touch_sens"):
            return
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
    def _airmouse_panel(self) -> QWidget:
        from . import airmouse

        cfg = airmouse.load_config()
        self._air_cfg = cfg

        panel, lay = self._panel()
        head, _title = self._panel_header("飞鼠（体感鼠标）")
        # 多设备：参数按设备存，这里选「改哪一台」
        self.cb_air_device = QComboBox()
        self.cb_air_device.setFixedWidth(170)
        self.cb_air_device.setToolTip("参数按设备单独保存；"
                                      "选「默认配置」= 所有设备共用")
        self.cb_air_device.addItem("默认配置（所有设备）", "")
        self.cb_air_device.currentIndexChanged.connect(self._on_air_device_changed)
        head.addWidget(self.cb_air_device, 0, Qt.AlignVCenter)

        self.btn_air_apply = self._btn("应用到手机", "btnSm")
        self.btn_air_apply.setToolTip("把当前飞鼠参数立即推送到选中的设备")
        self.btn_air_apply.clicked.connect(self._apply_airmouse)
        head.addWidget(self.btn_air_apply, 0, Qt.AlignVCenter)
        lay.addLayout(head)

        self.sl_air_sens = QSlider(Qt.Horizontal)
        self.sl_air_sens.setRange(10, 60)
        self.sl_air_sens.setValue(int(cfg["sensitivity"] * 10))
        row_sens = SlideRow("灵敏度", self.sl_air_sens)
        self.lbl_air_sens = row_sens.value
        lay.addWidget(row_sens)

        self.sl_air_smooth = QSlider(Qt.Horizontal)
        self.sl_air_smooth.setRange(0, 90)
        self.sl_air_smooth.setValue(int(cfg["smoothing"] * 100))
        row_smooth = SlideRow("平滑", self.sl_air_smooth)
        self.lbl_air_smooth = row_smooth.value
        lay.addWidget(row_smooth)

        self.sl_air_size = QSlider(Qt.Horizontal)
        self.sl_air_size.setRange(12, 56)
        self.sl_air_size.setValue(int(cfg["arrowSize"]))
        row_size = SlideRow("箭头大小", self.sl_air_size)
        self.lbl_air_size = row_size.value
        lay.addWidget(row_size)

        grid = QGridLayout()
        grid.setContentsMargins(0, 6, 0, 0)
        grid.setHorizontalSpacing(0)
        grid.setVerticalSpacing(0)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        self.btn_air_color = self._btn("", "btnSm")
        self.btn_air_color.setFixedWidth(96)
        self.btn_air_color.setToolTip("手机端飞鼠指示箭头的颜色")
        self.btn_air_color.clicked.connect(self._pick_air_color)
        self._paint_air_color_btn()
        grid.addWidget(self._set_cell("箭头颜色", "", self.btn_air_color,
                                      pad=(0, 13, 16, 0)), 0, 0)

        self.chk_air_invert = self._mk_switch(bool(cfg["invertY"]))
        self.chk_air_invert.setToolTip("觉得方向反了就打开")
        self.chk_air_invert.toggled.connect(self._air_changed)
        grid.addWidget(self._set_cell("上下反向", "", self.chk_air_invert,
                                      line=False, pad=(16, 13, 0, 0)), 0, 1)
        lay.addLayout(grid)

        for slider in (self.sl_air_sens, self.sl_air_smooth, self.sl_air_size):
            slider.valueChanged.connect(self._air_changed)
        self._refresh_air_values()
        return panel

    def _refresh_air_values(self) -> None:
        self.lbl_air_sens.setText("%.1f" % (self.sl_air_sens.value() / 10.0))
        # 原型显示 0.55 这种小数，和 App 端设置页一致
        self.lbl_air_smooth.setText("%.2f" % (self.sl_air_smooth.value() / 100.0))
        self.lbl_air_size.setText("%d px" % self.sl_air_size.value())

    def _paint_air_color_btn(self) -> None:
        color = self._air_cfg.get("arrowColor", "#26B36B")
        self.btn_air_color.setText(color.upper())
        self.btn_air_color.setStyleSheet(
            "QPushButton{background:%s;color:#FFFFFF;border:1px solid %s;"
            "border-radius:7px;min-height:25px;font-size:11px;font-weight:600;}"
            % (color, color))

    def _pick_air_color(self) -> None:
        cur = QColor(self._air_cfg.get("arrowColor", "#26B36B"))
        col = QColorDialog.getColor(cur, self, "选择飞鼠箭头颜色")
        if col.isValid():
            self._air_cfg["arrowColor"] = col.name().upper()
            self._paint_air_color_btn()
            self._apply_airmouse(silent=True)

    def _air_changed(self, *_args) -> None:
        if not hasattr(self, "lbl_air_sens"):
            return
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
        """切设备时把该设备自己的参数读进滑块。"""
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

    def _external_panel(self) -> QWidget:
        panel, lay = self._panel()
        head, _title = self._panel_header("外部程序支持")
        lay.addLayout(head)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(0)
        grid.setVerticalSpacing(0)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        btn_vokie = self._btn("连接", "btnSm")
        btn_vokie.setToolTip("把手机语音直连给 Vokie 插件")
        btn_vokie.clicked.connect(lambda: self._connect_external("Vokie"))

        self.btn_mexia = self._btn("连接", "btnSm")
        self.btn_mexia.setToolTip("语音指令控制米家设备")
        self.btn_mexia.clicked.connect(lambda: self._connect_external("OpenMexia"))

        grid.addWidget(self._set_cell("Vokie", "本机回环，语音直达输入框",
                                      btn_vokie, pad=(0, 13, 16, 13)), 0, 0)
        grid.addWidget(self._set_cell("OpenMexia", "语音控制米家设备",
                                      self.btn_mexia, line=False,
                                      pad=(16, 13, 0, 13)), 0, 1)
        lay.addLayout(grid)
        lay.setContentsMargins(16, 16, 16, 8)
        return panel

    def _result_panel(self) -> QWidget:
        panel, lay = self._panel()
        head, _title = self._panel_header("识别结果")
        self.lbl_live = QLabel("实时结果")
        self.lbl_live.setObjectName("note")
        head.addWidget(self.lbl_live, 0, Qt.AlignVCenter)
        lay.addLayout(head)

        self.txt_result = QPlainTextEdit()
        self.txt_result.setReadOnly(True)
        self.txt_result.setMinimumHeight(88)
        self.txt_result.setMaximumBlockCount(200)
        self.txt_result.setPlaceholderText("等待语音…")
        lay.addWidget(self.txt_result)
        return panel

    # ------------------------------------------------------------ 页面 4：日志
    def _log_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 26)
        lay.setSpacing(0)
        lay.addLayout(self._page_header(LOG_PAGE))

        panel = QFrame()
        panel.setObjectName("panel")
        c = QVBoxLayout(panel)
        c.setContentsMargins(16, 0, 16, 16)
        c.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(0, 13, 0, 9)
        cap = QLabel("日志")
        cap.setObjectName("panelTitle")
        head.addWidget(cap, 0, Qt.AlignVCenter)
        head.addStretch(1)
        c.addLayout(head)

        tools = QHBoxLayout()
        tools.setSpacing(9)
        self.ed_log_search = QLineEdit()
        self.ed_log_search.setPlaceholderText("搜索关键字，支持时间 / 端口 / 错误")
        self.ed_log_search.setClearButtonEnabled(True)
        self.ed_log_search.setMinimumWidth(170)
        self.ed_log_search.setMaximumWidth(360)
        self.ed_log_search.textChanged.connect(self._refresh_log_view)
        tools.addWidget(self.ed_log_search, 1)

        self.cb_log_count = QComboBox()
        for count in LOG_COUNTS:
            self.cb_log_count.addItem("%d 条" % count, count)
        self.cb_log_count.setFixedWidth(92)
        self.cb_log_count.setToolTip("日志视图最多显示的条数")
        self.cb_log_count.currentIndexChanged.connect(self._refresh_log_view)
        tools.addWidget(self.cb_log_count)
        tools.addStretch(1)

        btn_clear = self._btn("清空", "btnSm")
        btn_clear.clicked.connect(self._clear_log)
        tools.addWidget(btn_clear)

        btn_export = self._btn("导出", "btnSm")
        btn_export.clicked.connect(self._export_log)
        tools.addWidget(btn_export)
        c.addLayout(tools)
        c.addSpacing(10)

        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("logView")
        self.log_view.setReadOnly(True)
        self.log_view.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.log_view.setFont(QFont("Consolas", 10))
        # 原型 .log-view：min-height 230，随内容增长但不吃掉整页高度
        self.log_view.setMinimumHeight(230)
        self.log_view.setMaximumHeight(460)
        c.addWidget(self.log_view)

        self.lbl_log_footer = QLabel("显示 0 / 共 0 条")
        self.lbl_log_footer.setObjectName("note")
        c.addSpacing(7)
        c.addWidget(self.lbl_log_footer)

        # ---------------- 诊断日志（原型：分隔线 + 两个文字链 + 开关）
        sep = QFrame()
        sep.setObjectName("cellLine")
        sep.setFixedHeight(1)
        c.addSpacing(12)
        c.addWidget(sep)

        diag = QWidget()
        diag_lay = QHBoxLayout(diag)
        diag_lay.setContentsMargins(0, 13, 0, 0)
        diag_lay.setSpacing(10)

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        diag_title = QLabel("诊断日志")
        diag_title.setObjectName("setTitle")
        text_col.addWidget(diag_title)
        diag_desc = QLabel("记录按键与语音排查信息，本地保存")
        diag_desc.setObjectName("setDesc")
        text_col.addWidget(diag_desc)
        diag_lay.addLayout(text_col, 1)

        btn_help = self._btn("查看帮助 ↗", "btnLink")
        btn_help.clicked.connect(self._open_help)
        diag_lay.addWidget(btn_help, 0, Qt.AlignVCenter)

        btn_dir = self._btn("打开日志位置", "btnLink")
        btn_dir.clicked.connect(self._open_log_dir)
        diag_lay.addWidget(btn_dir, 0, Qt.AlignVCenter)

        self.chk_diag = self._mk_switch(bool(self._prefs.get("diag")))
        self.chk_diag.setToolTip("写入 %s" % (LOG_DIR / "diag.log"))
        self.chk_diag.toggled.connect(self._save_prefs)
        diag_lay.addWidget(self.chk_diag, 0, Qt.AlignVCenter)
        c.addWidget(diag)

        lay.addWidget(panel)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------ 外观
    def _apply_theme(self, value: str, persist: bool = True) -> None:
        if value not in ("dark", "light", "system"):
            value = "light"
        self._theme_setting = value
        self._theme = resolve_theme(value)
        self.setStyleSheet(build_qss(self._theme))

        for btn in getattr(self, "_nav_buttons", []):
            btn.set_theme(self._theme)
        for sw in getattr(self, "_switches", []):
            sw.set_theme(self._theme)
        for label, name in getattr(self, "_icon_labels", []):
            label.setPixmap(make_icon_pixmap(name, self.c("ink2"), 17))

        if persist:
            save_theme(value)
        if hasattr(self, "choice_theme"):
            self.choice_theme.set_value(value)
        self._repaint_dynamic()
        if self._phone_keys:
            self._refresh_keys()

    def _on_theme_choice(self, value: str) -> None:
        self._apply_theme(value)
        self._append_log("外观已切换：%s" % dict(
            (v, k) for k, v in THEME_OPTIONS).get(value, value))

    def _save_prefs(self, *_args) -> None:
        data = load_ui_config()
        data["boot"] = bool(getattr(self, "chk_boot", None)
                            and self.chk_boot.isChecked())
        data["autostart"] = bool(getattr(self, "chk_autostart", None)
                                 and self.chk_autostart.isChecked())
        data["hide"] = bool(getattr(self, "chk_hide", None)
                            and self.chk_hide.isChecked())
        data["diag"] = bool(getattr(self, "chk_diag", None)
                            and self.chk_diag.isChecked())
        data["edgeDetect"] = bool(getattr(self, "chk_edge", None)
                                  and self.chk_edge.isChecked())
        self._prefs = data
        save_ui_config(data)

    def _repaint_dynamic(self) -> None:
        """重画所有内联配色的元素（圆点、徽标、说明文字）。"""
        self._paint_dot(self.side_dot, self.c("ok") if self._connected
                        else self.c("ink4"))
        self.side_tip.setStyleSheet(
            "font-size:10px;color:%s;"
            % (self.c("okText") if self._connected else self.c("navInk2")))
        if hasattr(self, "dot_run"):
            self._paint_dot(self.dot_run, self.c("ok") if self.runtime is not None
                            else self.c("ink4"))
        if hasattr(self, "lbl_state"):
            self.lbl_state.setStyleSheet("color:%s;" % self.c("ink3"))
        if hasattr(self, "lbl_peer"):
            self.lbl_peer.setStyleSheet(
                "color:%s;" % self.c("okText" if self._connected else "ink3"))
        if hasattr(self, "lbl_rate"):
            self.lbl_rate.setStyleSheet("color:%s;" % self.c("ink3"))
        if hasattr(self, "lbl_qr"):
            self._style_qr()
        self._paint_badge(self._connected)
        if hasattr(self, "btn_air_color") and hasattr(self, "_air_cfg"):
            self._paint_air_color_btn()

    # ------------------------------------------------------------ 小工具
    @staticmethod
    def _elide(text: str, limit: int) -> str:
        text = text or ""
        return text if len(text) <= limit else text[: limit - 1] + "…"

    @staticmethod
    def _paint_dot(label: QWidget, color: str) -> None:
        if isinstance(label, Dot):
            label.set_color(color)
            return
        label.setStyleSheet("background:%s;border-radius:50%%;" % color)

    def _paint_badge(self, connected: bool) -> None:
        if not hasattr(self, "lbl_dev_badge"):
            return
        # 已连接 = 绿色胶囊；未连接 = 灰色胶囊（同一形状，只换色）
        self.lbl_dev_badge.setText("已连接" if connected else "未连接")
        name = "badgeGreen" if connected else "badgeGray"
        if self.lbl_dev_badge.objectName() != name:
            self.lbl_dev_badge.setObjectName(name)
            _repolish(self.lbl_dev_badge)

    def _status(self, message: str) -> None:
        """没有底部状态条了，操作反馈落到侧栏状态区的 tooltip 上。"""
        if hasattr(self, "side_tip"):
            self.side_tip.setToolTip(self._elide(message, 90))

    # ------------------------------------------------------------ 运行日志
    def _filtered_logs(self) -> list[str]:
        keyword = ""
        if hasattr(self, "ed_log_search"):
            keyword = self.ed_log_search.text().strip().lower()
        if not keyword:
            return list(self._log_lines)
        return [line for line in self._log_lines if keyword in line.lower()]

    def _refresh_log_view(self, *_args) -> str:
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

    def _open_about(self) -> None:
        QMessageBox.about(
            self, "关于 szVoxTap",
            "szVoxTap 电脑端 · v%s\n\n"
            "手机遥控 / 按键映射 / 语音输入 / 飞鼠\n"
            "局域网 · USB · 蓝牙 HID" % APP_VERSION)

    def _open_bluetooth(self) -> None:
        try:
            subprocess.Popen("start ms-settings:bluetooth", shell=True)
            self._append_log("已打开系统蓝牙设置")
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
            self._append_log("已打开日志目录：%s" % LOG_DIR)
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
        self._append_log("日志已导出：%s" % self._elide(path, 60))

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
            if self.runtime is not None:
                self.runtime.openmexia_voice = False
            return

        if self.runtime is not None:
            self.runtime.openmexia_voice = not self.runtime.openmexia_voice
            on = self.runtime.openmexia_voice
        else:
            on = False
        ok, data = om.status()
        extra = ""
        if ok and isinstance(data, dict):
            extra = "，已同步 %s 台设备" % data.get("deviceCount", "?")
        self.btn_mexia.setText("已开启 · 关闭" if on else "连接")
        self._append_log("米家语音控制%s%s" % ("已开启" if on else "已关闭", extra))

    # ------------------------------------------------------------ 运行时
    def _append_log(self, msg: str) -> None:
        line = "%s  %s" % (time.strftime("%H:%M:%S"), msg)
        self._log_lines.append(line)
        if len(self._log_lines) > LOG_LIMIT:
            del self._log_lines[: len(self._log_lines) - LOG_LIMIT]
        self._status(msg)
        if getattr(self, "chk_diag", None) is not None \
                and self.chk_diag.isChecked():
            self._write_diag(line)
        if hasattr(self, "stack") and self.stack.currentIndex() == LOG_PAGE:
            self._refresh_log_view()

    def _write_diag(self, line: str) -> None:
        """「诊断日志」开关打开时把同一份日志落到 %APPDATA%\\szVoxTap\\diag.log。"""
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with (LOG_DIR / "diag.log").open("a", encoding="utf-8") as fh:
                fh.write("%s %s\n" % (time.strftime("%Y-%m-%d"), line))
        except Exception:
            pass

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

        self._start_ts = time.time()
        self.btn_start.setText("停止服务")
        self.btn_start.setObjectName("btnDanger")
        _repolish(self.btn_start)
        self.sp_port.setEnabled(True)   # 端口随时可改，改完自动重绑
        self.cb_engine.setEnabled(False)
        self.chk_inject.setEnabled(False)
        if hasattr(self, "btn_service"):
            self.btn_service.setText("关闭服务")

    def _stop(self) -> None:
        if self.runtime is not None:
            self.runtime.stop()
            self.runtime = None
        self.btn_start.setText("启动服务")
        self.btn_start.setObjectName("btnPrimary")
        _repolish(self.btn_start)
        self.sp_port.setEnabled(True)
        self.cb_engine.setEnabled(True)
        self.chk_inject.setEnabled(True)
        if hasattr(self, "btn_service"):
            self.btn_service.setText("启动服务")
        self._set_offline()

    def _restart_runtime(self) -> None:
        self._status("正在重新启动遥控器服务…")
        if self.runtime is not None:
            self.runtime.stop()
            self.runtime = None
        self._set_offline()
        QTimer.singleShot(500, self._start)

    def _set_offline(self) -> None:
        self._start_ts = None
        if hasattr(self, "lbl_uptime"):
            self.lbl_uptime.setText("00:00")
        self.lbl_state.setText("未启动")
        self.lbl_peer.setText("—")
        self.lbl_peer.setStyleSheet("color:%s;" % self.c("ink3"))
        if hasattr(self, "dot_srv"):
            self._paint_dot(self.dot_srv, "#F87171")
        if hasattr(self, "dot_key"):
            self._paint_dot(self.dot_key, self.c("ink4"))
        self._paint_dot(self.dot_run, self.c("ink4"))
        # 截图默认态：局域网预览地址 + 占位 PIN + 预览二维码
        self._last_code = ""
        if hasattr(self, "ed_code"):
            if self._channel() == "lan":
                preview = self._preview_addr()
                self.ed_code.setPlainText(preview)
                self._set_qr(preview)
                self.lbl_pin.setText("676036")
            else:
                self.ed_code.setPlainText("")
                self.lbl_qr.setPixmap(QPixmap())
                self.lbl_qr.setText("启动后显示二维码")
                self._style_qr()
                self.lbl_pin.setText("启动后显示")
        self._set_connected(False)

    def _set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._paint_badge(connected)
        self._paint_dot(self.side_dot, self.c("ok") if connected
                        else self.c("ink4"))
        self.side_tip.setText("已连接" if connected else "未连接")
        self.side_tip.setStyleSheet(
            "font-size:10px;color:%s;"
            % (self.c("okText") if connected else self.c("navInk2")))
        self.side_dot.setToolTip("已连接" if connected else "未连接")
        self.lbl_dev_hint.setText(
            "手机已直连，可直接遥控与语音输入" if connected
            else "等待手机通过二维码或连接码接入")

    def _apply_engine(self, _index: int) -> None:
        engine = self.cb_engine.currentData()
        if self.runtime is not None:
            self.runtime.engine = engine
        self._append_log("语音引擎已切换：%s" % self.cb_engine.currentText())

    # ------------------------------------------------------------ 连接码
    def _channel(self) -> str:
        if not hasattr(self, "seg_channel"):
            return "lan"
        return self.seg_channel.value() or "lan"

    def _current_code(self) -> str:
        rt = self.runtime
        if rt is None:
            return ""
        channel = self._channel()
        if channel == "bt":
            return ""  # 蓝牙走系统配对，没有连接码
        if channel == "lan":
            return self._code_for_ip(rt.connection_code or "")
        if channel == "usb":
            return rt.usb_code or ""
        return rt.usb_code or rt.connection_code or ""

    def _on_channel_changed(self, _value: str) -> None:
        self._last_code = ""
        if self.runtime is None:
            if self._channel() == "lan" and hasattr(self, "ed_code"):
                preview = self._preview_addr()
                self.ed_code.setPlainText(preview)
                self._set_qr(preview)
                self.lbl_pin.setText("676036")
            else:
                self.ed_code.setPlainText("")
                self.lbl_qr.setPixmap(QPixmap())
                self.lbl_qr.setText("启动后显示二维码")
                self._style_qr()
        self._refresh_codes()

    def _refresh_codes(self) -> None:
        rt = self.runtime
        if rt is None:
            return
        if not hasattr(self, "_last_code"):
            self._last_code = ""
        code = self._current_code()
        if not code:
            if self._last_code:
                self._last_code = ""
                self.ed_code.setPlainText("")
                self.lbl_qr.setPixmap(QPixmap())
                self.lbl_qr.setText("该通道暂未生成连接码")
                self._style_qr()
        elif code != self._last_code:
            self._last_code = code
            self.ed_code.setPlainText(code)
            self._set_qr(code)
        pin = rt.pair_pin
        if pin and self.lbl_pin.text() != str(pin):
            self.lbl_pin.setText(str(pin))
        if rt.pair_url and hasattr(self, "lbl_pin"):
            self.lbl_pin.setToolTip(
                "配对页：%s\n浏览器打开时需输入 PIN；App 扫码无需" % rt.pair_url)
        # 每秒随连接码刷新一次运行时长
        if hasattr(self, "lbl_uptime"):
            start = getattr(self, "_start_ts", None)
            secs = int(time.time() - start) if start else 0
            self.lbl_uptime.setText("%02d:%02d" % (secs // 60, secs % 60))

    def _style_qr(self) -> None:
        """二维码未生成时画虚线占位，生成后换白底（扫码必须白底）。"""
        if not hasattr(self, "lbl_qr"):
            return
        pix = self.lbl_qr.pixmap()
        if pix is not None and not pix.isNull():
            self.lbl_qr.setStyleSheet("background:#FFFFFF;border:0;")
        else:
            self.lbl_qr.setStyleSheet(
                "background:%s;border:1px dashed %s;border-radius:12px;"
                "color:%s;font-size:10px;"
                % (self.c("surface2"), self.c("line"), self.c("ink3")))

    def _set_qr(self, text: str) -> None:
        # 二维码填满 212 的白框（原型 .qr-box），只留 2 模块静区保证可扫
        pix = make_qr_pixmap(text, 212)
        if not pix.isNull():
            self.lbl_qr.setText("")
            self.lbl_qr.setPixmap(pix)
            self.lbl_qr.setToolTip(text)
            self._style_qr()

    def _open_code_dialog(self) -> None:
        rt = self.runtime
        codes = [
            ("局域网", "同 Wi-Fi 下直连", rt.connection_code if rt else ""),
            ("USB", "数据线 + adb reverse", rt.usb_code if rt else ""),
        ]
        CodeDialog(codes, self).exec_()

    # ------------------------------------------------------------ 信号处理
    def _on_status(self, snap: dict) -> None:
        listening = bool(snap.get("listening"))
        connected = bool(snap.get("connected"))
        pin = snap.get("pair_pin") or ""
        if pin:
            self.lbl_pin.setText(str(pin))
        if not listening:
            self._set_offline()
            return

        self.lbl_state.setText(
            "监听中 · %s%s" % ("USB 通道" if snap.get("usb") else "局域网",
                                " · UDP" if snap.get("udp") else ""))
        self.lbl_peer.setText("手机已连接" if connected else "等待手机")
        self.lbl_peer.setStyleSheet(
            "color:%s;" % self.c("okText" if connected else "ink3"))
        self._paint_dot(self.dot_run, self.c("ok"))
        if hasattr(self, "dot_srv"):
            self._paint_dot(self.dot_srv, self.c("ok"))
        if hasattr(self, "dot_key"):
            self._paint_dot(self.dot_key, self.c("ok"))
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
                "已连接 %d 台" % len(devices) if len(devices) > 1
                else "已连接")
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
        if hasattr(self, "lbl_rate"):
            self.lbl_rate.setText("%.1f KB/s" % s.get("kbps", 0.0))
        if hasattr(self, "lbl_pkt"):
            self.lbl_pkt.setText(str(s.get("packets", 0)))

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

    # ------------------------------------------------------------ 窄窗口
    def resizeEvent(self, event) -> None:  # noqa: N802
        """原型 @container (max-width:820px)：快速卡收起状态文字与版本号。

        窗口最小宽度放宽到 820 后这条才会真的触发；更窄时三张卡仍保持一行，
        只是不再显示「未监听 / 已停止 / v0.5.0」这几个弱信息。
        """
        super().resizeEvent(event)
        narrow = self.width() < 860
        self._narrow = narrow
        for name in ("lbl_version",):
            label = getattr(self, name, None)
            if label is not None:
                label.setVisible(not narrow)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._closing = True
        self._timer.stop()
        if self.runtime is not None:
            self.runtime.stop()
            self.runtime = None
        event.accept()


# ================================================================ 其它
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


class Bridge(QObject):
    log = pyqtSignal(str)
    status = pyqtSignal(dict)
    stats = pyqtSignal(dict)
    text = pyqtSignal(str, bool, str)
    partial = pyqtSignal(str)


def make_qr_pixmap(text: str, size: int = 212) -> QPixmap:
    """用 qrcode 生成 QR 模块矩阵，直接画成 QPixmap（不依赖 PIL）。

    模块宽度按 size/total 取浮点、关闭抗锯齿后落到设备像素，
    这样不同长度的连接码都能填满 size 的正方形，和原型一样不留大白边。
    """
    try:
        import qrcode
    except ImportError:
        return QPixmap()
    qr = qrcode.QRCode(border=1)
    qr.add_data(text)
    qr.make(fit=True)
    modules = qr.modules
    n = len(modules)
    quiet = 1
    total = n + quiet * 2
    cell = size / float(total)
    img = QImage(size, size, QImage.Format_RGB32)
    img.fill(QColor("#FFFFFF"))
    painter = QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing, False)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#000000"))
    for y, row in enumerate(modules):
        for x, on in enumerate(row):
            if on:
                painter.drawRect(QRectF((x + quiet) * cell, (y + quiet) * cell,
                                        cell, cell))
    painter.end()
    return QPixmap.fromImage(img)


def _schedule_screenshots(win: MainWindow) -> None:
    """VOX_UI_SHOT=<目录> 时把四个页面各截一张图，用于离线自检。"""
    target = os.getenv("VOX_UI_SHOT")
    if not target:
        return
    out = Path(target)
    out.mkdir(parents=True, exist_ok=True)

    def shoot() -> None:
        for index, name in enumerate(("device", "keys", "voice", "log")):
            win._go_page(index)
            QApplication.processEvents()
            win.grab().save(str(out / ("%s_%s.png" % (name, win._theme))))
        QApplication.quit()

    QTimer.singleShot(1500, shoot)


def main() -> int:
    import logging
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    set_app_user_model_id()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setWindowIcon(app_icon())
    win = MainWindow()
    win.show()
    _schedule_screenshots(win)
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())



