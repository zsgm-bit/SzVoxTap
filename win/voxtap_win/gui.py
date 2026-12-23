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
import logging
import math
import os
import re
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

try:
    from PyQt5.QtCore import (
        QEvent, QObject, QRectF, QSize, Qt, QThread, QTimer, QUrl,
        pyqtSignal,
    )
    from PyQt5.QtGui import (
        QColor, QDesktopServices, QFont, QIcon, QImage, QPainter,
        QPainterPath, QPen, QPixmap, QTextOption,
    )
    from PyQt5.QtWidgets import (
        QAbstractButton, QAbstractItemView, QApplication, QButtonGroup,
        QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog, QFrame,
        QGraphicsDropShadowEffect, QGridLayout, QHBoxLayout, QHeaderView,
        QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
        QMessageBox, QPlainTextEdit, QProgressBar, QProgressDialog, QPushButton,
        QRadioButton, QScrollArea, QSizePolicy, QSlider, QSpinBox,
        QStackedWidget, QTabWidget, QTableWidget, QTableWidgetItem,
        QTextBrowser, QVBoxLayout, QWidget, QSystemTrayIcon, QMenu,
    )
except ImportError:  # pragma: no cover
    sys.stderr.write(
        "未安装 PyQt5，请先执行：pip install PyQt5\n"
        "也可以继续用命令行模式：python -m voxtap_win\n")
    raise SystemExit(2)

_QtMessageBox = QMessageBox

# 弹窗统一卡片语言：透明顶层 + 自绘圆角卡片 + 柔和投影（与托盘菜单同一套观感）
DIALOG_PAD = 14
DIALOG_RADIUS = 14


def _dialog_theme(widget) -> str:
    """取当前生效主题（跟随父窗口，其次读配置）。"""
    parent = widget.parentWidget() if widget is not None else None
    theme = getattr(parent, "_theme", None)
    if theme in ("light", "dark"):
        return theme
    try:
        return resolve_theme(load_theme())
    except Exception:
        return "light"


def paint_dialog_card(widget, rect, theme: str) -> None:
    """在透明顶层窗口内绘制圆角卡片与外阴影。"""
    palette = PALETTES.get(theme) or PALETTES["light"]
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.Antialiasing, True)
    card = QRectF(rect).adjusted(
        DIALOG_PAD + 0.5, DIALOG_PAD + 0.5,
        -DIALOG_PAD - 0.5, -DIALOG_PAD - 0.5)
    # 外阴影：多层低透明度圆角矩形由外向内叠加，边缘柔和过渡
    painter.setPen(Qt.NoPen)
    layers = DIALOG_PAD
    for i in range(layers, 0, -1):
        grow = float(i)
        alpha = int(round(10 * (1.0 - (i - 1) / float(layers)) ** 1.6)) + 1
        painter.setBrush(QColor(0, 0, 0, alpha))
        painter.drawRoundedRect(
            card.adjusted(-grow, -grow + 2.0, grow, grow + 2.0),
            DIALOG_RADIUS + grow, DIALOG_RADIUS + grow)
    path = QPainterPath()
    path.addRoundedRect(card, DIALOG_RADIUS, DIALOG_RADIUS)
    painter.setBrush(QColor(palette["surface"]))
    painter.setPen(Qt.NoPen)
    painter.drawPath(path)
    pen = QPen(QColor(palette["line"]))
    pen.setWidthF(1.0)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(path)


class _MessageIcon(QWidget):
    """消息框左侧圆形图标：按主题色自绘，不使用系统蓝色图标。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(40, 40)
        self._kind = "info"

    def set_kind(self, kind: str) -> None:
        self._kind = kind
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        kind = self._kind
        if kind == "none":
            return
        palette = PALETTES.get(_dialog_theme(self)) or PALETTES["light"]
        spec = {
            "info": (palette["brandSoft"], palette["ink"], "i", 18.0),
            "warn": (None, palette["warn"], "warn", 20.0),
            "crit": (palette["badBg"], palette["bad"], "close", 18.0),
            "question": (palette["brandSoft"], palette["ink"], "help", 20.0),
        }
        bg, fg, name, size = spec.get(kind, spec["info"])
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if bg is None:
            fill = QColor(fg)
            fill.setAlpha(34)
        else:
            fill = QColor(bg)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawEllipse(QRectF(1, 1, 38, 38))
        off = (40.0 - size) / 2.0
        paint_icon(painter, name, QRectF(off, off, size, size), fg, 2.1)


class _FramelessMessageBox(QDialog):
    """主题化无边框消息框：圆角卡片 + 阴影 + 分隔线 + 悬停高亮按钮。

    兼容原 QMessageBox 的静态调用（information / warning / critical / question）
    与实例用法（setIcon / setWindowTitle / setText / setInformativeText /
    addButton / setDefaultButton / clickedButton / exec_）。
    """

    # 与 Qt 常量对齐，调用方可直接比较返回值
    NoButton = _QtMessageBox.NoButton
    Ok = _QtMessageBox.Ok
    Save = _QtMessageBox.Save
    SaveAll = _QtMessageBox.SaveAll
    Open = _QtMessageBox.Open
    Yes = _QtMessageBox.Yes
    YesToAll = _QtMessageBox.YesToAll
    No = _QtMessageBox.No
    NoToAll = _QtMessageBox.NoToAll
    Abort = _QtMessageBox.Abort
    Retry = _QtMessageBox.Retry
    Ignore = _QtMessageBox.Ignore
    Close = _QtMessageBox.Close
    Cancel = _QtMessageBox.Cancel
    Discard = _QtMessageBox.Discard
    Help = _QtMessageBox.Help
    Apply = _QtMessageBox.Apply
    Reset = _QtMessageBox.Reset
    RestoreDefaults = _QtMessageBox.RestoreDefaults
    NoIcon = _QtMessageBox.NoIcon
    Question = _QtMessageBox.Question
    Information = _QtMessageBox.Information
    Warning = _QtMessageBox.Warning
    Critical = _QtMessageBox.Critical
    ActionRole = _QtMessageBox.ActionRole
    HelpRole = _QtMessageBox.HelpRole
    YesRole = _QtMessageBox.YesRole
    NoRole = _QtMessageBox.NoRole
    RejectRole = _QtMessageBox.RejectRole
    AcceptRole = _QtMessageBox.AcceptRole
    ResetRole = _QtMessageBox.ResetRole
    ApplyRole = _QtMessageBox.ApplyRole
    DestructiveRole = _QtMessageBox.DestructiveRole

    _STD_BUTTONS = (
        (_QtMessageBox.Ok, "确定", _QtMessageBox.AcceptRole),
        (_QtMessageBox.Cancel, "取消", _QtMessageBox.RejectRole),
        (_QtMessageBox.Yes, "是", _QtMessageBox.YesRole),
        (_QtMessageBox.No, "否", _QtMessageBox.NoRole),
        (_QtMessageBox.Close, "关闭", _QtMessageBox.RejectRole),
        (_QtMessageBox.Save, "保存", _QtMessageBox.AcceptRole),
        (_QtMessageBox.SaveAll, "全部保存", _QtMessageBox.AcceptRole),
        (_QtMessageBox.Discard, "不保存", _QtMessageBox.DestructiveRole),
        (_QtMessageBox.Open, "打开", _QtMessageBox.AcceptRole),
        (_QtMessageBox.Abort, "中止", _QtMessageBox.RejectRole),
        (_QtMessageBox.Retry, "重试", _QtMessageBox.AcceptRole),
        (_QtMessageBox.Ignore, "忽略", _QtMessageBox.AcceptRole),
        (_QtMessageBox.YesToAll, "全部是", _QtMessageBox.YesRole),
        (_QtMessageBox.NoToAll, "全部否", _QtMessageBox.NoRole),
        (_QtMessageBox.Help, "帮助", _QtMessageBox.HelpRole),
        (_QtMessageBox.Apply, "应用", _QtMessageBox.AcceptRole),
        (_QtMessageBox.Reset, "重置", _QtMessageBox.ResetRole),
        (_QtMessageBox.RestoreDefaults, "恢复默认", _QtMessageBox.ResetRole),
    )
    _ROLE_RESULT = {
        _QtMessageBox.AcceptRole: _QtMessageBox.Ok,
        _QtMessageBox.YesRole: _QtMessageBox.Yes,
        _QtMessageBox.NoRole: _QtMessageBox.No,
        _QtMessageBox.RejectRole: _QtMessageBox.Cancel,
        _QtMessageBox.ActionRole: _QtMessageBox.Ok,
        _QtMessageBox.DestructiveRole: _QtMessageBox.Discard,
        _QtMessageBox.HelpRole: _QtMessageBox.Help,
        _QtMessageBox.ResetRole: _QtMessageBox.Reset,
        _QtMessageBox.ApplyRole: _QtMessageBox.Apply,
    }
    _PRIMARY_ROLES = (_QtMessageBox.AcceptRole, _QtMessageBox.YesRole)
    _ICON_KIND = {
        _QtMessageBox.Information: "info",
        _QtMessageBox.Warning: "warn",
        _QtMessageBox.Critical: "crit",
        _QtMessageBox.Question: "question",
        _QtMessageBox.NoIcon: "none",
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("dialogCard")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint
                            | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self._drag_pos = None
        self._placed = False
        self._kind = "info"
        self._buttons: list[QPushButton] = []
        self._roles: dict[QPushButton, int] = {}
        self._results: dict[QPushButton, int] = {}
        self._std_map: dict[int, QPushButton] = {}
        self._default_btn: QPushButton | None = None
        self._clicked: QPushButton | None = None
        self.setMinimumWidth(460)
        self.setMaximumWidth(600)

        root = QVBoxLayout(self)
        root.setContentsMargins(DIALOG_PAD + 20, DIALOG_PAD + 18,
                                DIALOG_PAD + 20, DIALOG_PAD + 14)
        root.setSpacing(0)
        body = QHBoxLayout()
        body.setSpacing(14)
        self._icon = _MessageIcon(self)
        body.addWidget(self._icon, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(6)
        self._lbl_title = QLabel("", self)
        self._lbl_title.setObjectName("dlgTitle")
        self._lbl_title.setWordWrap(True)
        col.addWidget(self._lbl_title)
        self._lbl_text = QLabel("", self)
        self._lbl_text.setObjectName("dlgText")
        self._lbl_text.setWordWrap(True)
        self._lbl_text.setTextFormat(Qt.PlainText)
        self._lbl_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._lbl_text.setFixedWidth(338)
        col.addWidget(self._lbl_text)
        self._lbl_info = QLabel("", self)
        self._lbl_info.setObjectName("dlgMuted")
        self._lbl_info.setWordWrap(True)
        self._lbl_info.setTextFormat(Qt.PlainText)
        self._lbl_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._lbl_info.setFixedWidth(338)
        col.addWidget(self._lbl_info)
        col.addStretch(1)
        body.addLayout(col, 1)
        root.addLayout(body)
        root.addSpacing(16)
        line = QFrame(self)
        line.setObjectName("dlgLine")
        line.setFixedHeight(1)
        root.addWidget(line)
        root.addSpacing(12)
        self._foot = QHBoxLayout()
        self._foot.setSpacing(8)
        self._foot.addStretch(1)
        root.addLayout(self._foot)
        self._sync_labels()

    # ---- 兼容 QMessageBox 的实例接口 ----
    def setWindowTitle(self, title: str) -> None:  # noqa: N802
        super().setWindowTitle(str(title or ""))
        self._lbl_title.setText(str(title or ""))
        self._sync_labels()

    def text(self) -> str:
        return self._lbl_text.text()

    def setText(self, text: str) -> None:  # noqa: N802
        self._lbl_text.setText(str(text or ""))
        self._sync_labels()

    def informativeText(self) -> str:  # noqa: N802
        return self._lbl_info.text()

    def setInformativeText(self, text: str) -> None:  # noqa: N802
        self._lbl_info.setText(str(text or ""))
        self._sync_labels()

    def setIcon(self, icon) -> None:  # noqa: N802
        self._kind = self._ICON_KIND.get(icon, "info")
        self._icon.set_kind(self._kind)
        self._sync_labels()

    def _restyle(self, btn: QPushButton) -> None:
        if self._default_btn is not None:
            primary = btn is self._default_btn
        else:
            primary = self._roles.get(btn) in self._PRIMARY_ROLES
        name = "btnPrimary" if primary else "dlgBtn"
        if btn.objectName() != name:
            btn.setObjectName(name)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _pick_default(self) -> None:
        if self._default_btn is not None:
            return
        for btn in self._buttons:
            if self._roles.get(btn) in self._PRIMARY_ROLES:
                self._default_btn = btn
                break
        if self._default_btn is None and self._buttons:
            self._default_btn = self._buttons[0]
        if self._default_btn is not None:
            self._default_btn.setDefault(True)
        for btn in self._buttons:
            self._restyle(btn)

    def _clear_buttons(self) -> None:
        for btn in self._buttons:
            self._foot.removeWidget(btn)
            btn.setParent(None)
            btn.deleteLater()
        self._buttons = []
        self._roles = {}
        self._results = {}
        self._std_map = {}
        self._default_btn = None

    def addButton(self, text, role=None):  # noqa: N802
        # 兼容 addButton(StandardButton) 与 addButton(text, role) 两种用法
        flag = None
        if isinstance(text, int) and not isinstance(text, bool):
            flag = text
            label, role = next(
                ((t, r) for f, t, r in self._STD_BUTTONS if f == flag),
                ("确定", _QtMessageBox.AcceptRole))
            btn_text = label
        else:
            btn_text = str(text)
            if role is None:
                role = _QtMessageBox.AcceptRole
        btn = QPushButton(btn_text, self)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setAutoDefault(False)
        btn.setDefault(False)
        btn.clicked.connect(lambda _=False, b=btn: self._on_click(b))
        self._buttons.append(btn)
        self._roles[btn] = role
        self._results[btn] = self._ROLE_RESULT.get(role, _QtMessageBox.Ok)
        if flag is not None:
            self._std_map[flag] = btn
        self._foot.addWidget(btn)
        self._restyle(btn)
        self._pick_default()
        return btn

    def setStandardButtons(self, buttons) -> None:  # noqa: N802
        self._clear_buttons()
        for flag, _label, role in self._STD_BUTTONS:
            if buttons & flag:
                btn = self.addButton(flag)
                self._roles[btn] = role
                self._results[btn] = flag
                self._std_map[flag] = btn
        self._pick_default()

    def setDefaultButton(self, button) -> None:  # noqa: N802
        if isinstance(button, int):
            if not button:
                return
            button = self._std_map.get(button)
            if button is None:
                return
        if button not in self._buttons:
            return
        self._default_btn = button
        for btn in self._buttons:
            btn.setDefault(btn is button)
            self._restyle(btn)

    def clickedButton(self):  # noqa: N802
        return self._clicked

    def _on_click(self, btn: QPushButton) -> None:
        self._clicked = btn
        self.done(int(self._results.get(btn, _QtMessageBox.Ok)))

    def _sync_labels(self) -> None:
        has_title = bool(self._lbl_title.text().strip())
        has_text = bool(self._lbl_text.text().strip())
        has_info = bool(self._lbl_info.text().strip())
        self._lbl_title.setVisible(has_title)
        self._lbl_text.setVisible(has_text)
        self._lbl_info.setVisible(has_info)
        self._icon.setVisible(self._kind != "none")
        self._icon.set_kind(self._kind)

    def _finalize(self) -> None:
        self._sync_labels()
        self._pick_default()
        self.layout().activate()
        self.adjustSize()

    def paintEvent(self, event) -> None:  # noqa: N802
        paint_dialog_card(self, self.rect(), _dialog_theme(self))

    def exec_(self):
        self._finalize()
        return super().exec_()

    exec = exec_

    def showEvent(self, event) -> None:  # noqa: N802
        self._finalize()
        super().showEvent(event)
        if not self._placed:
            self._placed = True
            parent = self.parentWidget()
            if parent is not None:
                try:
                    geo = self.frameGeometry()
                    geo.moveCenter(parent.frameGeometry().center())
                    self.move(geo.topLeft())
                except Exception:
                    pass

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._drag_pos is None:
            self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_pos is not None and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPos() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    @staticmethod
    def _show(kind, parent, title, text, buttons=None, default=None):
        box = _FramelessMessageBox(parent)
        box.setWindowTitle(title)
        box.setIcon({
            "info": _QtMessageBox.Information,
            "warn": _QtMessageBox.Warning,
            "crit": _QtMessageBox.Critical,
            "question": _QtMessageBox.Question,
        }[kind])
        box.setText(text)
        if buttons is not None:
            box.setStandardButtons(buttons)
        if default is not None:
            box.setDefaultButton(default)
        return box.exec_()

    @staticmethod
    def information(parent, title, text,
                    buttons=_QtMessageBox.Ok,
                    defaultButton=_QtMessageBox.NoButton):
        return _FramelessMessageBox._show(
            "info", parent, title, text, buttons, defaultButton)

    @staticmethod
    def warning(parent, title, text,
                buttons=_QtMessageBox.Ok,
                defaultButton=_QtMessageBox.NoButton):
        return _FramelessMessageBox._show(
            "warn", parent, title, text, buttons, defaultButton)

    @staticmethod
    def critical(parent, title, text,
                 buttons=_QtMessageBox.Ok,
                 defaultButton=_QtMessageBox.NoButton):
        return _FramelessMessageBox._show(
            "crit", parent, title, text, buttons, defaultButton)

    @staticmethod
    def question(parent, title, text,
                 buttons=_QtMessageBox.Yes | _QtMessageBox.No,
                 defaultButton=_QtMessageBox.NoButton):
        return _FramelessMessageBox._show(
            "question", parent, title, text, buttons, defaultButton)


# 模块内所有 QMessageBox 调用统一走无边框版本
QMessageBox = _FramelessMessageBox

from . import __version__, updater
from .buildinfo import display_version
from .keymap import BUTTONS, PRESSES, get_keymap
from .paths import config_dir, data_dir, package_asset, redirect_upstream_data
from .runtime import ServerRuntime, hidden_subprocess_kwargs
from .tcp_server import get_local_ips
from .helptext import as_html as help_html

APP_ID = "szvoxtap.desktop.gui"
APP_VERSION = __version__
GITHUB_URL = "https://github.com/zsgm-bit/SzVoxTap"
ICON_PATH = package_asset("app.png")
LOG_DIR = config_dir()

# 侧栏导航：(图标名, 中文名, 页面标题, 副标题)
NAV = [
    ("device", "设备", "设备", "遥控器、服务与启动行为"),
    ("voice", "语音", "语音", "识别引擎、注入与识别记录"),
    ("keys", "按键", "按键", "手机按键 → 电脑按键"),
    ("touch", "触控", "触控", "触控板与手势"),
    ("air", "飞鼠", "飞鼠", "体感鼠标参数"),
    ("settings", "设置", "设置", "通用、外部程序与 Debug"),
    ("log", "日志", "日志", "最近的连接、按键与语音记录"),
]

LOG_LIMIT = 5000
LOG_COUNTS = [50, 100, 200, 500]
DEVICE_PAGE = 0
VOICE_PAGE = 1
KEYS_PAGE = 2
TOUCH_PAGE = 3
AIR_PAGE = 4
SETTINGS_PAGE = 5
LOG_PAGE = 6
LOG_FILE_NAMES = ("voxtap.log", "diag.log", "phone_debug.log")
LOG_RETENTION_OPTIONS = [("保留 7 天", 7), ("保留 30 天", 30),
                         ("保留 90 天", 90), ("永久保留", 0)]
# 日志等级：Debug 页可选择记录等级，日志行按 [DEBUG]/[INFO]/[WARN]/[ERROR] 分类
LOG_LEVEL_OPTIONS = [("DEBUG（全部）", "DEBUG"), ("INFO", "INFO"),
                     ("WARN", "WARN"), ("ERROR", "ERROR")]
LOG_LEVEL_WEIGHT = {"DEBUG": 10, "INFO": 20, "WARN": 30, "ERROR": 40}
_LEVEL_ALIASES = {
    "DEBUG": "DEBUG", "INFO": "INFO", "WARNING": "WARN", "WARN": "WARN",
    "ERROR": "ERROR", "CRITICAL": "ERROR",
}


def normalize_log_level(name: object) -> str:
    key = str(name or "").strip().upper()
    return _LEVEL_ALIASES.get(key, "INFO")


def classify_log_message(msg: str) -> tuple[str, str]:
    """把一条日志拆成 (等级, 正文)：识别行首的 DEBUG/INFO/WARN/WARNING/ERROR。"""
    text = str(msg or "")
    head, sep, rest = text.partition(" ")
    key = _LEVEL_ALIASES.get(head.strip().upper())
    if sep and key:
        return key, rest
    return "INFO", text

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
# 标题栏最小化按钮的行为：收进任务栏，或隐藏到右下角系统托盘
MINIMIZE_OPTIONS = [("任务栏", "taskbar"), ("系统托盘", "tray")]


def normalize_minimize_mode(value: object) -> str:
    # 默认最小化到系统托盘；只有显式选择 taskbar 时才收进任务栏
    return "taskbar" if str(value or "").strip().lower() == "taskbar" else "tray"

UI_FILE = LOG_DIR / "ui.json"

FONT_STACK = ('"Segoe UI Variable Text","Segoe UI","Microsoft YaHei UI",'
              '"Microsoft YaHei",system-ui,sans-serif')
MONO_STACK = 'Consolas,"Cascadia Mono",monospace'


# ================================================================ 配置读写
def load_ui_config() -> dict:
    """读用户配置目录下的 ui.json，读不到就返回空字典。"""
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
        "warn": "#E8833A", "warnText": "#B5621F",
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
        "winLine": "#C5CDDA",
    },
    "dark": {
        "canvas": "#0F1116", "surface": "#151821", "surface2": "#1B2029",
        "line": "#232833", "lineSoft": "#1E232D",
        "ink": "#D5DBE5", "ink2": "#9AA6B8", "ink3": "#6E7686",
        "ink4": "#565F6E",
        "brand": "#E5E9F0", "brandHover": "#F2F5F9", "onBrand": "#1B1F27",
        "brandSoft": "#1C212B",
        "ok": "#3CE09B", "okBg": "#0D2B20", "okText": "#3CE09B",
        "warn": "#F0A24A", "warnText": "#F0A24A",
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
        "winLine": "#303849",
    },
}


QSS_TEMPLATE = """
QWidget { color:@ink; font-family:@font; font-size:12px; }
QLabel { background:transparent; }
QToolTip { background:@surface; color:@ink; border:1px solid @line;
           padding:5px 8px; border-radius:6px; font-size:11px; }

QWidget#shell { background:transparent; }
/* 弹窗 = 透明顶层 + 自绘圆角卡片/投影；QSS 负责卡片内控件：悬停高亮、分隔线 */
QDialog { background:transparent; border:none; }
QFrame#dlgLine { background:@lineSoft; border:none; }
QLabel#dlgTitle { font-size:14px; font-weight:700; color:@ink; }
QLabel#dlgText { font-size:12.5px; color:@ink; }
QLabel#dlgMuted { font-size:11.5px; color:@ink3; }
QDialog#dialogCard QPushButton#dlgBtn { background:@fieldBg;
              border:1px solid @fieldLine; border-radius:8px; padding:0 14px;
              min-height:30px; color:@ink2; font-size:12px; }
QDialog#dialogCard QPushButton#dlgBtn:hover { background:@brandSoft;
              border-color:@fieldLineHover; color:@ink; }
QDialog#dialogCard QPushButton#dlgBtn:pressed { background:@grayBg; }
QDialog#dialogCard QPushButton#btnSm { min-height:28px; padding:0 12px; }
QDialog#dialogCard QPushButton#btnSm:hover { background:@brandSoft;
              border-color:@fieldLineHover; color:@ink; }
QDialog#dialogCard QPushButton:hover { background:@brandSoft;
              border-color:@fieldLineHover; color:@ink; }
QDialog#dialogCard QPushButton#btnPrimary:hover { background:@brandHover;
              border-color:@brandHover; color:@onBrand; }
QDialog#dialogCard QListWidget { background:@surface2; border:1px solid @line;
              border-radius:10px; padding:4px; outline:none;
              color:@ink2; font-size:12px; }
QDialog#dialogCard QListWidget::item { border-radius:8px; padding:6px 8px; }
QDialog#dialogCard QListWidget::item:hover { background:@brandSoft; color:@ink; }
QDialog#dialogCard QListWidget::item:selected { background:@brandSoft;
              color:@ink; }
QDialog#dialogCard QTabWidget::pane { border:1px solid @line; border-radius:10px;
              background:@surface; top:-1px; }
QDialog#dialogCard QTabBar::tab { background:transparent; color:@ink3;
              border:1px solid transparent; border-top-left-radius:8px;
              border-top-right-radius:8px; padding:7px 14px; margin-right:4px;
              font-size:12px; }
QDialog#dialogCard QTabBar::tab:hover { background:@brandSoft; color:@ink; }
QDialog#dialogCard QTabBar::tab:selected { background:@surface2; color:@ink;
              border-color:@line; }
QDialog#dialogCard QProgressBar { background:@track; border:none;
              border-radius:4px; min-height:8px; max-height:8px; }
QDialog#dialogCard QProgressBar::chunk { background:@brand; border-radius:4px; }
QFrame#nav { background:@navBg; border-right:1px solid @line;
             border-top-left-radius:12px; border-bottom-left-radius:12px; }
QLabel#brandName { font-size:13px; font-weight:700; color:@navInk; }
QLabel#navTip { font-size:10px; color:@navInk2; }

QLabel#pageTitle { font-size:19px; font-weight:700; color:@ink; }
QLabel#crumb { font-size:11px; color:@ink3; }

/* 设备横幅：白底 + 1px 浅边框，和下方「连接」卡同一套语言 */
QFrame#banner { background:@surface; border:1px solid @line;
                border-radius:16px; }
QLabel#bannerEyebrow { font-size:14px; color:@ink3; }
QLabel#bannerTitle { font-size:29px; font-weight:700; color:@ink; }
QLabel#bannerHint { font-size:11.5px; color:@ink4; }
QLabel#bannerIcon { background:transparent; border:none; }
/* 横幅里的「已连接 / 未连接」胶囊：绿底绿字、全圆角 */
QFrame#banner QLabel#badgeGreen, QFrame#banner QLabel#badgeGray {
    border-radius:8px; padding:0 6px; font-size:10px; min-height:16px;
    max-height:16px; }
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
/* 连接卡连体页签（原型 .conn-tabs）：外框 + 竖分隔线 + 选中深色块 */
QFrame#segBox { background:@surface; border:1px solid @line;
                border-radius:8px; }
QPushButton#segBtn { background:transparent; border:none;
                     border-left:1px solid @line; border-radius:0;
                     min-height:29px; padding:0 16px; font-size:11.5px;
                     font-weight:500; color:@ink2; }
QPushButton#segBtn[segPos="first"] { border-left:none;
                     border-top-left-radius:7px; border-bottom-left-radius:7px; }
QPushButton#segBtn[segPos="last"] { border-top-right-radius:7px;
                     border-bottom-right-radius:7px; }
QPushButton#segBtn:hover { background:@surface2; color:@ink; }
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
QPushButton#pvoice { background:@fieldBg; border:1px solid @fieldLine;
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
/* 禁用态必须有可见反馈：样式若和可用时一样，用户会以为控件坏了点不开 */
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {
              background:@surface2; border-color:@lineSoft; color:@ink4; }
QComboBox:disabled::down-arrow { image:none; }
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
QPlainTextEdit#codeArea { font-size:11px; color:@ink2; }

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
        p.arcTo(QRectF(5, 4, 14, 14), 180, 180)
        p.moveTo(12, 18)
        p.lineTo(12, 21)
    elif name == "log":
        for y in (6, 12, 18):
            p.moveTo(8, y)
            p.lineTo(21, y)
            p.moveTo(3.5, y)
            p.lineTo(3.6, y)
    elif name == "settings":
        # 三条滑杆（tune/sliders）：设置页入口
        for y, kx in ((6, 9), (12, 15), (18, 8)):
            p.moveTo(3, y)
            p.lineTo(21, y)
            p.addEllipse(QRectF(kx - 2, y - 2, 4, 4))
    elif name == "help":
        p.arcMoveTo(QRectF(8.4, 5.6, 7.2, 7.2), 200)
        p.arcTo(QRectF(8.4, 5.6, 7.2, 7.2), 200, -260)
        p.moveTo(12, 13)
        p.lineTo(12, 14.4)
        p.moveTo(12, 18)
        p.lineTo(12.1, 18)
    elif name == "info":
        p.addEllipse(QRectF(3.6, 3.6, 16.8, 16.8))
        p.moveTo(12, 10.6)
        p.lineTo(12, 16.8)
        p.moveTo(12, 7.4)
        p.lineTo(12.1, 7.4)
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
    elif name == "touch":
        # 触控板指针
        p.moveTo(6, 3)
        p.lineTo(6, 18)
        p.lineTo(9.7, 14.6)
        p.lineTo(12.6, 20.5)
        p.lineTo(15, 19.2)
        p.lineTo(12.1, 13.4)
        p.lineTo(17, 12.8)
        p.closeSubpath()
    elif name == "air":
        # 飞鼠：中心点 + 两侧感应弧
        p.addEllipse(QRectF(10, 10, 4, 4))
        p.arcMoveTo(QRectF(5, 5, 14, 14), 40)
        p.arcTo(QRectF(5, 5, 14, 14), 40, 70)
        p.arcMoveTo(QRectF(5, 5, 14, 14), 220)
        p.arcTo(QRectF(5, 5, 14, 14), 220, 70)
    elif name == "exit":
        p.moveTo(10, 4)
        p.lineTo(5, 4)
        p.lineTo(5, 20)
        p.lineTo(10, 20)
        p.moveTo(9, 12)
        p.lineTo(20, 12)
        p.moveTo(16, 8)
        p.lineTo(20, 12)
        p.lineTo(16, 16)
    elif name == "i":
        p.moveTo(12, 10.4)
        p.lineTo(12, 17.2)
        p.moveTo(12, 6.6)
        p.lineTo(12.1, 6.6)
    elif name == "warn":
        p.moveTo(12, 3.6)
        p.lineTo(21.2, 19.4)
        p.lineTo(2.8, 19.4)
        p.closeSubpath()
        p.moveTo(12, 9.4)
        p.lineTo(12, 14.2)
        p.moveTo(12, 16.8)
        p.lineTo(12.1, 16.8)
    elif name == "min":
        p.moveTo(5, 12)
        p.lineTo(19, 12)
    elif name == "close":
        p.moveTo(6, 6)
        p.lineTo(18, 18)
        p.moveTo(18, 6)
        p.lineTo(6, 18)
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
    # 留 1px 余量：refresh 这类路径画到 21/24，按 size 直接铺满时描边会
    # 被 pixmap 边界切掉（表现为右上角箭头缺一截）。
    paint_icon(painter, name, QRectF(1, 1, max(1, size - 2), max(1, size - 2)),
               color, width)
    painter.end()
    return pix


def make_icon(name: str, color: str, size: int = 17,
              width: float = 1.7) -> QIcon:
    return QIcon(make_icon_pixmap(name, color, size, width))


def device_thumb(height: int) -> QPixmap:
    """横幅左侧设备图：最新版 App 手机端实机照片（带机身边框）。

    素材 `device-hero.png`（296×640，透明底）来自原型 assets，按目标高度
    等比缩放，宽度随比例走；换 DPI / 改框大小都自适应。阴影由外层的
    QGraphicsDropShadowEffect 负责，不烘进图里。
    """
    src = QPixmap(str(package_asset("device-hero_v20261215093500.png")))
    if src.isNull():
        return QPixmap()
    return src.scaledToHeight(height, Qt.SmoothTransformation)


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


# 链路五态：颜色语义 + 呼吸节奏。一套状态语言同时服务语音与操控。
# (基础色键, 呼吸周期ms, 呼吸最低透明度, 是否实色不呼吸)
LINK_STATES: dict[str, tuple[str, int, float, bool]] = {
    "good":       ("ink4", 0,    1.0,  True),   # 正常：灰，静态
    "weak":       ("warn", 2400, 0.45, False),  # 弱网轻：橙，慢呼吸
    "severe":     ("warn", 900,  0.70, False),  # 弱网重：橙，快呼吸
    "recovering": ("warn", 0,    1.0,  True),   # 恢复确认中：橙常亮，停呼吸
    "severe_off": ("bad",  0,    1.0,  True),   # 暂停/断连：红常亮
}


class LinkDot(QWidget):
    """链路状态点：五态着色 + 呼吸动画。

    呼吸用 QTimer 改透明度重绘（不是改颜色），因此切换主题只需换基础色键。
    恢复确认态停止呼吸、常亮——这是「不闪烁」的关键。
    """

    def __init__(self, color_of, size: int = 8,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color_of = color_of          # callable(name) -> hex
        self._state = "good"
        self._opacity = 1.0
        self._phase = 0.0
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def state(self) -> str:
        return self._state

    def set_state(self, state: str) -> None:
        if state not in LINK_STATES:
            state = "good"
        if state == self._state:
            return
        self._state = state
        _base, period, _lo, solid = LINK_STATES[state]
        self._opacity = 1.0
        self._phase = 0.0
        if period and not solid:
            self._timer.start(max(30, period // 40))
        else:
            self._timer.stop()
        self.update()

    def refresh_color(self) -> None:
        self.update()

    def _tick(self) -> None:
        _base, period, lo, _solid = LINK_STATES[self._state]
        # 一个完整呼吸 = period；透明度在 [lo, 1] 间做余弦。
        self._phase = (self._phase + max(30, period // 40)) % period
        ratio = self._phase / float(period)
        self._opacity = lo + (1.0 - lo) * (
            0.5 + 0.5 * math.cos(2 * math.pi * ratio))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        base_key, _period, _lo, _solid = LINK_STATES[self._state]
        color = QColor(self._color_of(base_key))
        color.setAlphaF(max(0.0, min(1.0, self._opacity)))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(QRectF(0, 0, self.width(), self.height()))
        painter.end()


class EdgeBar(QWidget):
    """MAC 全屏场景的顶部纯色条：贴安全区边缘，2~3px，无倒角无阴影。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = "#9CA3AF"
        self.setFixedHeight(0)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_state(self, state: str, color_of) -> None:
        """按状态设色条：弱网轻 35%/2px、弱网重 80%/3px、断连红实色 3px。"""
        style = {
            "good":       (0,  "ink4", 1.0),
            "weak":       (2,  "warn", 0.35),
            "severe":     (3,  "warn", 0.80),
            "recovering": (3,  "warn", 0.80),  # 保持当前色条
            "severe_off": (3,  "bad",  1.0),
        }.get(state, (0, "ink4", 1.0))
        height, key, alpha = style
        c = QColor(color_of(key))
        c.setAlphaF(alpha)
        self._color = c.name()
        self.setFixedHeight(height)
        self.setVisible(height > 0)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        if self.height() <= 0:
            return
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(self._color))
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


class SideLink(QAbstractButton):
    """侧栏底部的「图标 + 文字」入口（帮助 / 关于），整体水平居中。"""

    def __init__(self, icon: str, text: str, theme: str,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon = icon
        self._theme = theme
        self.setText(text)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedHeight(26)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_theme(self, theme: str) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = PALETTES.get(self._theme) or PALETTES["light"]
        ink = palette["navInk"] if self.underMouse() else palette["navInk2"]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        font = QFont(self.font())
        font.setPointSizeF(9.0)
        painter.setFont(font)
        tw = painter.fontMetrics().horizontalAdvance(self.text())
        isz, gap = 13.0, 6.0
        x = max(0.0, (self.width() - (isz + gap + tw)) / 2.0)
        cy = self.height() / 2.0
        paint_icon(painter, self._icon, QRectF(x, cy - isz / 2, isz, isz),
                   ink, 1.6)
        painter.setPen(QColor(ink))
        painter.drawText(QRectF(x + isz + gap, 0, tw + 4, self.height()),
                         Qt.AlignLeft | Qt.AlignVCenter, self.text())
        painter.end()

    def enterEvent(self, event) -> None:  # noqa: N802
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.update()
        super().leaveEvent(event)


class WinButton(QAbstractButton):
    """右上角窗口控制按钮（最小化 / 退出）：自绘图标，关闭悬停变红。"""

    def __init__(self, icon: str, theme: str, danger: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon = icon
        self._theme = theme
        self._danger = danger
        self.setFixedSize(32, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def set_theme(self, theme: str) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        palette = PALETTES.get(self._theme) or PALETTES["light"]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        hover = self.underMouse()
        if hover:
            bg = "#E5484D" if self._danger else palette["grayBg"]
            ink = "#FFFFFF" if self._danger else palette["ink"]
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(
                QRectF(1, 1, self.width() - 2, self.height() - 2), 8, 8)
        else:
            ink = palette.get("ink3", palette["ink2"])
        paint_icon(painter, self._icon,
                   QRectF(8, 6, 16, 16), ink, 1.6)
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
                btn.setProperty("segPos", "first" if index == 0 else
                                ("last" if index == len(options) - 1 else "mid"))
            btn.setFixedHeight(24 if not segmented else 29)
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
class CodeArea(QPlainTextEdit):
    """只读连接码 / 链接框：自动换行（长 URL 任意处断行），高度随内容增长（34~96px）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("codeArea")
        self.setReadOnly(True)
        self.setMinimumWidth(0)
        self.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        opt = self.document().defaultTextOption()
        opt.setWrapMode(QTextOption.WrapAnywhere)
        self.document().setDefaultTextOption(opt)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.setFixedHeight(34)
        self.document().contentsChanged.connect(self._fit_height)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit_height()

    def _fit_height(self) -> None:
        width = max(80, self.viewport().width())
        self.document().setTextWidth(width)
        # QPlainTextDocumentLayout 的 size().height() 是「换行后的行数」而不是像素
        lines = max(1.0, float(self.document().size().height()))
        line_h = max(12, self.fontMetrics().lineSpacing())
        # QSS padding 6px 上下 = 12px，再留 2px 余量
        height = int(round(lines * line_h)) + 14
        height = int(max(34, min(108, height)))
        if self.height() != height:
            self.setFixedHeight(height)


class _FramelessDialog(QDialog):
    """无系统标题栏的弹窗：圆角卡片 + 阴影，可按住空白处拖动。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("dialogCard")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint
                            | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self._drag_pos = None
        self._placed = False
        self._card_ready = False

    def _prepare_card(self) -> None:
        """给内容布局四周留出投影绘制空间（只做一次）。"""
        if self._card_ready:
            return
        self._card_ready = True
        lay = self.layout()
        if lay is not None:
            m = lay.contentsMargins()
            lay.setContentsMargins(m.left() + DIALOG_PAD, m.top() + DIALOG_PAD,
                                   m.right() + DIALOG_PAD,
                                   m.bottom() + DIALOG_PAD)

    def add_separator(self, layout) -> QFrame:
        line = QFrame(self)
        line.setObjectName("dlgLine")
        line.setFixedHeight(1)
        layout.addWidget(line)
        return line

    def paintEvent(self, event) -> None:  # noqa: N802
        self._prepare_card()
        paint_dialog_card(self, self.rect(), _dialog_theme(self))

    def showEvent(self, event) -> None:  # noqa: N802
        self._prepare_card()
        super().showEvent(event)
        # 首次显示时相对父窗口居中（无边框弹窗没有系统默认位置）
        if not self._placed:
            self._placed = True
            parent = self.parentWidget()
            if parent is not None:
                try:
                    geo = self.frameGeometry()
                    geo.moveCenter(parent.frameGeometry().center())
                    self.move(geo.topLeft())
                except Exception:
                    pass

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._drag_pos is None:
            self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_pos is not None and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPos() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_pos = None
        super().mouseReleaseEvent(event)


class _FramelessProgressDialog(_FramelessDialog):
    """更新下载进度框：圆角卡片 + 阴影 + 圆角进度条（兼容原 QProgressDialog 调用）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._title_text = "下载更新"
        self._value = 0
        self.setWindowTitle("下载更新")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)
        self._title = QLabel("下载更新", self)
        self._title.setObjectName("dlgTitle")
        lay.addWidget(self._title)
        self._label = QLabel("正在下载更新…", self)
        self._label.setObjectName("dlgText")
        self._label.setWordWrap(True)
        lay.addWidget(self._label)
        self._bar = QProgressBar(self)
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(8)
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        lay.addWidget(self._bar)
        self.setMinimumWidth(400)

    def setWindowTitle(self, title: str) -> None:  # noqa: N802
        self._title_text = str(title or "")
        super().setWindowTitle(self._title_text)
        if hasattr(self, "_title"):
            self._title.setText(self._title_text)

    def setLabelText(self, text: str) -> None:  # noqa: N802
        self._label.setText(str(text or ""))

    def setRange(self, lo: int, hi: int) -> None:  # noqa: N802
        self._bar.setRange(int(lo), max(int(lo) + 1, int(hi)))

    def setValue(self, value: int) -> None:  # noqa: N802
        self._value = int(value)
        self._bar.setValue(self._value)

    def value(self) -> int:  # noqa: N802
        return self._value

    def setCancelButton(self, *_args, **_kwargs):  # noqa: N802
        return None

    def setMinimumDuration(self, *_args, **_kwargs):  # noqa: N802
        return None


class _TextPromptDialog(_FramelessDialog):
    """无边框单行输入弹窗（替代带系统标题栏的 QInputDialog）。"""

    def __init__(self, parent, title: str, label: str, default: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(480, 210)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        head = QLabel(title)
        head.setObjectName("dlgTitle")
        lay.addWidget(head)
        lbl = QLabel(label)
        lbl.setWordWrap(True)
        lbl.setObjectName("note")
        lay.addWidget(lbl)
        self.edit = QLineEdit()
        self.edit.setText(default)
        lay.addWidget(self.edit)
        lay.addSpacing(2)
        self.add_separator(lay)
        row = QHBoxLayout()
        row.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.setObjectName("btnSm")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("确定")
        btn_ok.setObjectName("btnSm")
        btn_ok.setDefault(True)
        btn_ok.clicked.connect(self.accept)
        row.addWidget(btn_cancel)
        row.addWidget(btn_ok)
        lay.addLayout(row)
        self.edit.returnPressed.connect(self.accept)


class KeyCaptureDialog(_FramelessDialog):
    """弹出后按任意键，取它的虚拟键码作为绑定（支持修饰键组合）。

    修复：原先焦点落在「取消」按钮上，空格/回车会被按钮吃掉（空格直接触发
    取消、回车触发默认按钮），方向键被焦点导航吃掉，导致这些键「按了没反应
    或一按就取消」。现在按钮不抢焦点，并在可见期间用应用级事件过滤器把按键
    统一交给本对话框处理；同时支持 Ctrl / Shift / Alt / Win 组合键。
    """

    _PURE_MODIFIER_VKS = frozenset((0x10, 0x11, 0x12, 0x5B, 0x5C,
                                    0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5))
    _MOD_FLAGS = (
        (Qt.ControlModifier, 0x11),
        (Qt.ShiftModifier, 0x10),
        (Qt.AltModifier, 0x12),
        (Qt.MetaModifier, 0x5B),
    )
    _QT_FALLBACK = {
        Qt.Key_Space: 0x20, Qt.Key_Tab: 0x09, Qt.Key_Backspace: 0x08,
        Qt.Key_Return: 0x0D, Qt.Key_Enter: 0x0D, Qt.Key_Insert: 0x2D,
        Qt.Key_Delete: 0x2E, Qt.Key_Home: 0x24, Qt.Key_End: 0x23,
        Qt.Key_PageUp: 0x21, Qt.Key_PageDown: 0x22,
        Qt.Key_Left: 0x25, Qt.Key_Up: 0x26, Qt.Key_Right: 0x27,
        Qt.Key_Down: 0x28, Qt.Key_CapsLock: 0x14, Qt.Key_NumLock: 0x90,
        Qt.Key_ScrollLock: 0x91,
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.vks: list[int] | None = None
        self._app_filter = None
        self.setModal(True)
        self.resize(400, 190)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 12)
        lay.setSpacing(10)
        self._hint = QLabel(
            "请在电脑键盘上按下要绑定的按键\n（可加 Ctrl / Shift / Alt 组合；Esc 取消）")
        self._hint.setAlignment(Qt.AlignCenter)
        font = QFont("Microsoft YaHei UI", 10)
        font.setBold(True)
        self._hint.setFont(font)
        lay.addWidget(self._hint)
        lay.addSpacing(2)
        self.add_separator(lay)
        row = QHBoxLayout()
        row.addStretch(1)
        btn = QPushButton("取消")
        btn.setFocusPolicy(Qt.NoFocus)   # 不抢焦点：空格/回车才不会被它吃掉
        btn.setAutoDefault(False)
        btn.setDefault(False)
        btn.clicked.connect(self.reject)
        row.addWidget(btn)
        lay.addLayout(row)

    # ---- 应用级拦截：可见期间所有按键先到这里，不让按钮抢走 ----
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        app = QApplication.instance()
        if app is not None and self._app_filter is None:
            app.installEventFilter(self)
            self._app_filter = app

    def hideEvent(self, event) -> None:  # noqa: N802
        self._remove_filter()
        super().hideEvent(event)

    def _remove_filter(self) -> None:
        app, self._app_filter = self._app_filter, None
        if app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if (event.type() == QEvent.KeyPress
                and QApplication.activeModalWidget() is self):
            self._take_key(event)
            return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        self._take_key(event)

    def _take_key(self, event) -> None:
        if event.isAutoRepeat():
            return
        qt = event.key()
        vk = int(event.nativeVirtualKey() or 0)
        if qt == Qt.Key_Escape:
            self.reject()
            return
        if vk in self._PURE_MODIFIER_VKS or qt in (
                Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta,
                Qt.Key_AltGr, Qt.Key_Super_L, Qt.Key_Super_R):
            self._hint.setText("修饰键已按下，请继续按主键…\n（Esc 取消）")
            return
        if not vk:
            vk = self._fallback_vk(qt)
        if not vk:
            return
        vks: list[int] = []
        mods = event.modifiers()
        for flag, mod_vk in self._MOD_FLAGS:
            if mods & flag:
                vks.append(mod_vk)
        vks.append(vk)
        self.vks = vks
        self.accept()

    @classmethod
    def _fallback_vk(cls, qt: int) -> int:
        """极少数拿不到原生键码时，退回 Qt 键值换算。"""
        if Qt.Key_A <= qt <= Qt.Key_Z:
            return 0x41 + (qt - Qt.Key_A)
        if Qt.Key_0 <= qt <= Qt.Key_9:
            return 0x30 + (qt - Qt.Key_0)
        if Qt.Key_F1 <= qt <= Qt.Key_F12:
            return 0x70 + (qt - Qt.Key_F1)
        return int(cls._QT_FALLBACK.get(qt, 0))


class HelpDialog(_FramelessDialog):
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
        line = QFrame()
        line.setObjectName("dlgLine")
        line.setFixedHeight(1)
        lay.addWidget(line)

        view = QTextBrowser()
        view.setOpenExternalLinks(False)
        view.setFrameShape(QFrame.NoFrame)
        view.setStyleSheet(
            "QTextBrowser{background:transparent;border:none;padding:4px 14px;}")
        view.setHtml(help_html())
        lay.addWidget(view, 1)


class CodeDialog(_FramelessDialog):
    """分通道连接码：局域网一条、USB 一条，各自可复制。"""

    def __init__(self, codes: list[tuple[str, str, str]], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("连接码")
        self.setMinimumWidth(560)
        self.resize(640, 320)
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

            edit = CodeArea()
            edit.setPlainText(code or "（未生成）")
            row.addWidget(edit, 1)

            btn = QPushButton("复制")
            btn.setObjectName("btnSm")
            btn.setFixedWidth(56)
            btn.clicked.connect(
                lambda _=False, e=edit: QApplication.clipboard().setText(
                    e.toPlainText()))
            row.addWidget(btn, 0, Qt.AlignTop)
            lay.addLayout(row)

        lay.addStretch(1)
        line = QFrame()
        line.setObjectName("dlgLine")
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
        # 无边框 / 无系统标题栏：窗口控制按钮（最小化 / 退出）在右侧标题栏，空白处可拖动窗口
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        # 透明顶层 + 自绘 12px 圆角底板，四角露出桌面形成圆角外框
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.resize(980, 690)
        self.setMinimumSize(820, 600)
        self._drag_offset = None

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
        # 最小化行为：默认最小化到系统托盘。旧版本默认「任务栏」并会落盘
        # minimizeTo=taskbar，这里做一次性迁移（minimizeTrayDefault 标记），
        # 升级后默认走托盘；之后用户显式改成任务栏不再被覆盖。
        if not self._prefs.get("minimizeTrayDefault"):
            self._prefs["minimizeTo"] = "tray"
            self._prefs["minimizeTrayDefault"] = True
            self._prefs.pop("hide", None)
            save_ui_config(self._prefs)
        self._minimize_mode = normalize_minimize_mode(
            self._prefs.get("minimizeTo"))
        # 托盘图标（仅隐藏到托盘时创建/显示）
        self._tray: QSystemTrayIcon | None = None
        self._tray_hint_shown = False
        # 旧版默认识别语言是「中文」；升级后一次性迁移到新默认「中英混合」，
        # 已显式保存过“中英混合/英文”的不受影响。
        if not self._prefs.get("langMigrated"):
            if (not self._prefs.get("lang")
                    or self._prefs.get("lang") == "zh"):
                self._prefs["lang"] = "mix"
        # 旧版默认引擎是云端 doubao_api，且运行中下拉框被禁用导致用户改不了。
        # 升级后一次性迁移到「豆包本地 SDK（本地 DLL）」并落盘；用户之后显式
        # 换成别的引擎（如重新选回 doubao_api）时标记已迁移，不再覆盖。
        if not self._prefs.get("engineDefaultLocal"):
            if (not self._prefs.get("engine")
                    or self._prefs.get("engine") == "doubao_api"):
                self._prefs["engine"] = "doubao_sdk"
            self._prefs["engineDefaultLocal"] = True
            save_ui_config(self._prefs)
        self._theme_setting = load_theme()
        self._theme = resolve_theme(self._theme_setting)
        self.setStyleSheet(build_qss(self._theme))
        # Debug 功能是否可见：正式版隐藏，ui.json 中 "show_debug": true 打开
        self._debug_visible = (
            "--debug" in sys.argv
            or "-v" in sys.argv
            or os.getenv("VOX_DEBUG", "") not in ("", "0")
            or bool(self._prefs.get("show_debug", False))
            or bool(self._prefs.get("debug", False))
        )
        self._phone_debug_lines: list[str] = []
        self._rec_rows: list[dict] = []
        self._detecting = False
        self._debug_view_pending = False
        self._prune_timer: QTimer | None = None
        # 日志记录与识别记录默认都关闭，由用户显式开启后才写入 / 展示
        self._log_enabled = bool(self._prefs.get("logEnabled", False))
        self._transcript_enabled = bool(
            self._prefs.get("transcriptEnabled", False))
        self._log_level_name = normalize_log_level(
            self._prefs.get("logLevel", "INFO"))

        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

        self.bridge = Bridge()
        self.bridge.log.connect(self._append_log)
        self.bridge.py_log.connect(self._append_py_log)
        self.bridge.status.connect(self._on_status)
        self.bridge.stats.connect(self._on_stats)
        self.bridge.text.connect(self._on_text)
        self.bridge.partial.connect(self._on_partial)
        self.bridge.phone_debug.connect(self._on_phone_debug)
        self.bridge.input.connect(self._on_phone_input)
        self._py_log_handler = None
        self._debug = False

        self._build_ui()
        self._set_offline()
        self.lbl_version.setText(display_version())
        self._refresh_keys()
        self._load_phone_debug_file()
        self._refresh_phone_debug_view()
        # Debug 模式优先级：--debug / VOX_DEBUG=1 / 上次设置页开关
        want_debug = (
            "--debug" in sys.argv
            or os.getenv("VOX_DEBUG", "") not in ("", "0")
            or bool(self._prefs.get("debug", False))
        )
        self.set_debug_mode(want_debug, persist=False)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh_codes)
        self._timer.start(1000)

        # 网卡监视：插拔网线 / 切 WiFi / DHCP 换地址后自动按新地址重开监听
        self._net_timer = QTimer(self)
        self._net_timer.timeout.connect(self._watch_network)
        self._net_timer.start(15000)

        # 后台日志保留期清理：启动时执行一次，之后每 6 小时一次
        self._prune_timer = QTimer(self)
        self._prune_timer.timeout.connect(self._prune_logs)
        self._prune_timer.start(6 * 3600 * 1000)
        QTimer.singleShot(300, self._prune_logs)

        # 「启动程序时自动运行服务」默认开；截图自检时默认不抢端口
        shots = os.getenv("VOX_UI_SHOT")
        if self._prefs.get("autostart", True) and (not shots
                                                   or os.getenv("VOX_UI_START")):
            QTimer.singleShot(200, self._start)

    # ------------------------------------------------------------ 骨架
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        # MAC 全屏场景的纯色状态条：贴安全区上边缘，2~3px，不遮挡内容。
        self.edge_bar = EdgeBar()
        root.addWidget(self.edge_bar)
        body = QHBoxLayout()
        body.setContentsMargins(1, 1, 1, 1)
        body.setSpacing(0)
        body.addWidget(self._build_sidebar())

        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(0)
        right_lay.addWidget(self._build_titlebar())

        self.stack = QStackedWidget()
        self.stack.setObjectName("stack")
        self.stack.addWidget(self._device_page())        # 0 设备
        self.stack.addWidget(self._voice_page())         # 1 语音
        self.stack.addWidget(self._keys_page())          # 2 按键
        self.stack.addWidget(self._touch_page())         # 3 触控
        self.stack.addWidget(self._airmouse_page())      # 4 飞鼠
        self.stack.addWidget(self._settings_page())      # 5 设置
        self.stack.addWidget(self._log_page())           # 6 日志
        right_lay.addWidget(self.stack, 1)
        body.addWidget(right, 1)
        root.addLayout(body)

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

        btn_help = self._side_link("help", "帮助", self._open_help,
                                   "界面说明都在这里")
        lay.addWidget(btn_help)
        btn_about = self._side_link("info", "关于", self._open_about,
                                    "版本与项目信息")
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

    def _build_titlebar(self) -> QWidget:
        """右上角窗口控制条：最小化 / 退出（无边框窗口的标题栏按钮）。"""
        bar = QWidget()
        bar.setObjectName("winBar")
        bar.setFixedHeight(36)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(0, 6, 10, 0)
        lay.setSpacing(4)
        lay.addStretch(1)
        btn_min = WinButton("min", self._theme)
        btn_min.setToolTip(self._min_tooltip())
        btn_min.clicked.connect(self._minimize_app)
        btn_exit = WinButton("close", self._theme, danger=True)
        btn_exit.setToolTip("退出 szVoxTap（结束服务并关闭窗口）")
        btn_exit.clicked.connect(self._quit_app)
        self._win_buttons = [btn_min, btn_exit]
        self._btn_min = btn_min
        lay.addWidget(btn_min)
        lay.addWidget(btn_exit)
        return bar

    def _min_tooltip(self) -> str:
        if self._minimize_mode == "tray":
            return "最小化到系统托盘（服务保持运行，点击托盘图标恢复）"
        return "最小化到任务栏（不中断服务）"

    def _minimize_app(self) -> None:
        """按「通用设置 → 最小化时」收进任务栏或系统托盘；后台服务保持运行。"""
        if self._minimize_mode == "tray":
            if not QSystemTrayIcon.isSystemTrayAvailable():
                self._append_log("系统托盘不可用，已回退为最小化到任务栏")
                self.showMinimized()
                return
            tray = self._ensure_tray()
            self.hide()
            tray.show()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                try:
                    tray.showMessage(
                        "szVoxTap 仍在后台运行",
                        "点击右下角托盘图标可重新打开主界面，右键可退出。",
                        QSystemTrayIcon.Information, 3000)
                except Exception:
                    pass
            return
        self.showMinimized()

    def _ensure_tray(self) -> QSystemTrayIcon:
        """懒创建托盘图标：图标 + 「打开主界面 / 退出」菜单 + 单击/双击恢复。"""
        if self._tray is not None:
            return self._tray
        icon = QIcon(str(ICON_PATH)) if ICON_PATH else QIcon()
        if icon.isNull():
            icon = self.style().standardIcon(self.style().SP_ComputerIcon)
        tray = QSystemTrayIcon(icon, self)
        tray.setToolTip("szVoxTap · 服务运行中")
        menu = QMenu(self)
        # 无系统边框 + 透明底：才能画出圆角卡片与阴影（参考托盘菜单样式）
        menu.setWindowFlags(menu.windowFlags() | Qt.FramelessWindowHint
                            | Qt.NoDropShadowWindowHint)
        menu.setAttribute(Qt.WA_TranslucentBackground, True)
        menu.setStyleSheet(
            "QMenu{background:%s;border:1px solid %s;border-radius:12px;"
            "padding:8px 6px;min-width:118px;}"
            "QMenu::item{padding:10px 34px 10px 16px;border-radius:8px;"
            "color:%s;font-size:13px;}"
            "QMenu::item:selected{background:%s;}"
            "QMenu::separator{height:1px;background:%s;margin:6px 8px;}"
            % (self.c("surface"), self.c("line"), self.c("ink"),
               self.c("brandSoft"), self.c("lineSoft")))
        try:
            shadow = QGraphicsDropShadowEffect(menu)
            shadow.setBlurRadius(20)
            shadow.setOffset(0, 4)
            shadow.setColor(QColor(0, 0, 0, 70))
            menu.setGraphicsEffect(shadow)
        except Exception:
            pass
        act_open = menu.addAction("打开主界面")
        act_open.triggered.connect(self._restore_from_tray)
        act_settings = menu.addAction("设置")
        act_settings.triggered.connect(self._open_settings_from_tray)
        menu.addSeparator()
        act_quit = menu.addAction("退出")
        act_quit.triggered.connect(self._quit_app)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        self._tray_menu = menu
        self._tray = tray
        return tray

    def _open_settings_from_tray(self) -> None:
        """托盘菜单「设置」：恢复主界面并切到设置页。"""
        self._restore_from_tray()
        self._go_page(SETTINGS_PAGE)

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        """从托盘恢复主窗口。"""
        if self._tray is not None:
            self._tray.hide()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _hide_tray(self) -> None:
        if self._tray is not None:
            self._tray.hide()

    def _on_minimize_choice(self, value: str) -> None:
        mode = normalize_minimize_mode(value)
        if mode == "tray" and not QSystemTrayIcon.isSystemTrayAvailable():
            QMessageBox.information(self, "系统托盘不可用",
                                    "当前系统环境没有可用的托盘区域，已保持「最小化到任务栏」。")
            mode = "taskbar"
            if hasattr(self, "choice_min"):
                self.choice_min.set_value(mode)
        self._minimize_mode = mode
        if hasattr(self, "_btn_min"):
            self._btn_min.setToolTip(self._min_tooltip())
        if mode != "tray":
            self._hide_tray()
        self._save_prefs()
        if hasattr(self, "_log_lines"):
            self._append_log("最小化行为已改为：%s" % ("系统托盘" if mode == "tray"
                                                     else "任务栏"))

    def _side_link(self, icon: str, text: str, slot, tip: str) -> QAbstractButton:
        """侧栏底部居中的「图标 + 文字」入口（帮助 / 关于）。"""
        btn = SideLink(icon, text, self._theme)
        btn.setToolTip(tip)
        btn.clicked.connect(slot)
        if not hasattr(self, "_side_links"):
            self._side_links = []
        self._side_links.append(btn)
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
            elif index == VOICE_PAGE:
                # 识别记录不再实时展示：进入语音页时再解密刷新表格
                self._refresh_transcript_view()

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
        lay.addWidget(self._device_security_panel())
        lay.addStretch(1)
        return self._scroll(content)

    def _device_security_panel(self) -> QWidget:
        """设备管理与局域网发现：在线/已发现设备可禁用或拉黑，黑名单一键恢复。"""
        card = QFrame()
        card.setObjectName("qcard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(8)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        title = QLabel("设备管理与局域网发现")
        title.setObjectName("qcardTitle")
        head.addWidget(title, 0, Qt.AlignVCenter)
        head.addStretch(1)
        btn_scan = self._btn("重新扫描", "btnSm")
        btn_scan.setToolTip("立即广播并探测同一局域网内的手机和电脑")
        btn_scan.clicked.connect(self._rescan_discovery)
        head.addWidget(btn_scan, 0, Qt.AlignVCenter)
        lay.addLayout(head)
        self.device_security_box = QVBoxLayout()
        self.device_security_box.setContentsMargins(0, 0, 0, 0)
        self.device_security_box.setSpacing(6)
        lay.addLayout(self.device_security_box)
        self._device_security_sig = None
        return card

    def _rescan_discovery(self) -> None:
        rt = getattr(self, "runtime", None)
        if rt is not None:
            rt.rescan_discovery()
            self._append_log("已重新扫描局域网设备")

    def _block_device(self, device_id: str, name: str, mode: str) -> None:
        rt = getattr(self, "runtime", None)
        if rt is None or not device_id:
            return
        # 黑名单是全局策略，即使服务未启动也应可写：临时构造路径直接落盘
        try:
            from . import device_blocklist
            items = device_blocklist.block_device(device_id, name, mode)
            if rt._server is not None:
                rt._server.kick_device(device_id)
            rt._emit_status()
            self._append_log("已%s设备：%s（%s）" %
                             ("禁用" if mode == "disabled" else "拉黑",
                              name or device_id[:8], len(items)))
        except Exception as exc:
            self._append_log("设备策略保存失败：%s" % exc)

    def _unblock_device(self, device_id: str) -> None:
        rt = getattr(self, "runtime", None)
        if rt is None or not device_id:
            return
        from . import device_blocklist
        device_blocklist.unblock_device(device_id)
        rt._emit_status()
        self._append_log("已恢复设备：%s" % device_id[:8])

    def _sync_device_security(self, snap: dict) -> None:
        """按快照刷新设备策略列表（内容不变时不重建，避免按钮闪烁）。"""
        box = getattr(self, "device_security_box", None)
        if box is None:
            return
        connected = snap.get("devices") or []
        discovered = snap.get("discovery_peers") or []
        blocked = snap.get("blocked_devices") or []
        blocked_ids = {str(b.get("id") or "") for b in blocked}
        sig = (
            tuple((d.get("id"), d.get("name")) for d in connected),
            tuple((d.get("id"), d.get("name"), d.get("host"))
                  for d in discovered if d.get("kind") == "phone"),
            tuple((b.get("id"), b.get("mode"), b.get("name")) for b in blocked),
        )
        if sig == self._device_security_sig:
            return
        self._device_security_sig = sig
        while box.count():
            item = box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
            elif item.layout() is not None:
                lay = item.layout()
                while lay.count():
                    lw = lay.takeAt(0).widget()
                    if lw is not None:
                        lw.deleteLater()

        def add_row(text: str, actions: list[tuple[str, object]]) -> None:
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(6)
            lbl = QLabel(text)
            lbl.setObjectName("note")
            rl.addWidget(lbl, 1, Qt.AlignVCenter)
            for label, cb in actions:
                b = self._btn(label, "btnSm")
                b.clicked.connect(cb)
                rl.addWidget(b, 0, Qt.AlignVCenter)
            box.addWidget(row)

        seen: set[str] = set()
        for d in connected:
            did = str(d.get("id") or "")
            name = str(d.get("name") or did[:8])
            seen.add(did)
            if did in blocked_ids:
                continue
            add_row("已接入 · %s" % name, [
                ("禁用", lambda _d=did, _n=name: self._block_device(_d, _n, "disabled")),
                ("拉黑", lambda _d=did, _n=name: self._block_device(_d, _n, "blocked")),
            ])
        for d in discovered:
            if d.get("kind") != "phone":
                continue
            did = str(d.get("id") or "")
            if not did or did in seen or did in blocked_ids:
                continue
            seen.add(did)
            name = str(d.get("name") or did[:8])
            host = str(d.get("host") or "")
            add_row("已发现 · %s%s" % (name, ("（%s）" % host) if host else ""), [
                ("禁用", lambda _d=did, _n=name: self._block_device(_d, _n, "disabled")),
                ("拉黑", lambda _d=did, _n=name: self._block_device(_d, _n, "blocked")),
            ])
        for b in blocked:
            did = str(b.get("id") or "")
            name = str(b.get("name") or did[:8])
            mode = "已禁用" if b.get("mode") == "disabled" else "已拉黑"
            add_row("%s · %s" % (mode, name), [
                ("恢复", lambda _d=did: self._unblock_device(_d)),
            ])
        if not box.count():
            hint = QLabel("同一局域网内的手机会自动出现在这里；可对单台设备禁用或拉黑。")
            hint.setObjectName("note")
            box.addWidget(hint)

    def _banner(self) -> QWidget:
        """设备横幅：白底卡片 + 左侧手机实机图 + 绿色状态胶囊。

        按原型 .banner：左图 120 高（带投影），中间 当前设备/标题/提示，
        右列底部对齐「蓝牙设置 ↗」+「选择设备」深色块。
        """
        card = QFrame()
        card.setObjectName("banner")
        card.setFixedHeight(152)
        lay = QHBoxLayout(card)
        lay.setContentsMargins(40, 16, 18, 16)
        lay.setSpacing(44)

        icon_box = QLabel()
        icon_box.setObjectName("bannerIcon")
        icon_box.setAlignment(Qt.AlignCenter)
        icon_box.setStyleSheet("background:transparent; border:none;")
        pix = device_thumb(120)
        icon_box.setFixedSize(pix.width(), pix.height())
        icon_box.setPixmap(pix)
        icon_box.setToolTip("szVoxTap 手机端")
        shadow = QGraphicsDropShadowEffect(icon_box)
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 9)
        shadow.setColor(QColor(15, 23, 35, 80))
        icon_box.setGraphicsEffect(shadow)
        lay.addWidget(icon_box, 0, Qt.AlignVCenter)

        meta = QVBoxLayout()
        meta.setContentsMargins(0, 4, 0, 4)
        meta.setSpacing(4)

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
        meta.addStretch(1)

        self.lbl_dev_title = QLabel("szVoxTap 手机端")
        self.lbl_dev_title.setObjectName("bannerTitle")
        self.lbl_dev_title.setToolTip("szVoxTap 手机端")
        meta.addWidget(self.lbl_dev_title, 0, Qt.AlignLeft)
        self.lbl_dev_hint = QLabel("等待手机通过二维码或连接码接入")
        self.lbl_dev_hint.setObjectName("bannerHint")
        meta.addWidget(self.lbl_dev_hint, 0, Qt.AlignLeft)
        meta.addStretch(1)
        lay.addLayout(meta, 1)

        # 右列底部对齐：上「蓝牙设置 ↗」（灰字链接），下「选择设备」（深色块）
        actions = QVBoxLayout()
        actions.setSpacing(0)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.addStretch(1)
        btn_bt = self._btn("蓝牙设置 ↗", "bannerLink",
                           "打开 Windows 蓝牙设置")
        btn_bt.clicked.connect(self._open_bluetooth)
        actions.addWidget(btn_bt, 0, Qt.AlignRight)
        actions.addSpacing(30)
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
        act_btn[0].clicked.connect(lambda: self._go_page(KEYS_PAGE))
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
        self.qr_col = qr_col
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
        # 连体页签「网络 / 有线 / 蓝牙」（默认网络，选择会持久化）
        self.seg_channel = ChoiceBox(
            [("网络", "lan"), ("有线", "usb"), ("蓝牙", "bt")],
            segmented=True)
        self.seg_channel.on_change = self._on_channel_changed
        saved_channel = self._prefs.get("channel", "lan")
        if saved_channel not in ("lan", "usb", "bt"):
            saved_channel = "lan"
        if saved_channel == "bt":
            # 硬规则：启动不占用蓝牙，上次选的蓝牙通道不在启动时恢复
            saved_channel = "lan"
            try:
                data = load_ui_config()
                data["channel"] = "lan"
                save_ui_config(data)
                self._prefs = data
            except Exception:
                pass
        self.seg_channel.set_value(saved_channel)
        info.addWidget(self.seg_channel, 0, Qt.AlignLeft)

        def conn_row(key_text: str, value: QWidget, last: bool = False) -> QWidget:
            """一行「键 + 值」，底部 1px 分隔线（原型 .conn-row）。"""
            holder = QWidget()
            holder.setObjectName("connRow")
            col = QVBoxLayout(holder)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(0)
            row_body = QWidget()
            line = QHBoxLayout(row_body)
            line.setContentsMargins(0, 0, 0, 6)
            line.setSpacing(14)
            key = QLabel(key_text)
            key.setObjectName("connKey")
            line.addWidget(key, 0, Qt.AlignVCenter)
            line.addStretch(1)
            line.addWidget(value, 0, Qt.AlignVCenter)
            col.addWidget(row_body)
            if not last:
                sep = QFrame()
                sep.setObjectName("cellLine")
                sep.setFixedHeight(1)
                col.addWidget(sep)
                col.addSpacing(6)
            return holder

        def rows_box(rows: list[QWidget],
                     hint: QLabel | None = None) -> QWidget:
            box = QWidget()
            lay = QVBoxLayout(box)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(0)
            for row in rows:
                lay.addWidget(row)
            if hint is not None:
                hint.setObjectName("note")
                hint.setWordWrap(True)
                lay.addSpacing(8)
                lay.addWidget(hint)
            return box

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

        # 网络通道：二维码 + IP / 端口 / 配对 PIN + 连接码
        self.rows_lan = rows_box([
            conn_row("IP 地址", ip_row),
            conn_row("端口", self.sp_port),
            conn_row("配对 PIN", pin_row, last=True),
        ])
        info.addWidget(self.rows_lan)

        # 有线通道：只显示数据线 / adb / 反向通道信息，不显示二维码与网络参数
        self.lbl_usb_state = QLabel("未启动服务")
        self.lbl_usb_state.setObjectName("connValue")
        self.lbl_usb_devices = QLabel("—")
        self.lbl_usb_devices.setObjectName("connValue")
        self.lbl_usb_channel = QLabel("—")
        self.lbl_usb_channel.setObjectName("connValue")
        usb_hint = QLabel(
            "数据线连接手机并开启 USB 调试后，电脑端会自动检测设备并建立 "
            "adb reverse 通道；断线后自动重连，切换到此页签即自动启动服务。")
        self.rows_usb = rows_box([
            conn_row("数据线状态", self.lbl_usb_state),
            conn_row("USB 设备", self.lbl_usb_devices),
            conn_row("反向通道", self.lbl_usb_channel, last=True),
        ], usb_hint)
        info.addWidget(self.rows_usb)

        # 蓝牙通道：显示电脑蓝牙适配器、BLE 扫描连接与手机设备信息
        self.lbl_bt_adapter = QLabel("未启动服务")
        self.lbl_bt_adapter.setObjectName("connValue")
        self.lbl_bt_state = QLabel("—")
        self.lbl_bt_state.setObjectName("connValue")
        self.lbl_bt_peer = QLabel("—")
        self.lbl_bt_peer.setObjectName("connValue")
        bt_hint = QLabel(
            "启动时不会扫描蓝牙；点击下方「扫描并连接」只扫描一次（最多 "
            "%.0f 秒）。未发现、连接失败或断开后自动停止，不循环扫描、不自动重连，"
            "需要时再次点击。输入/语音走 BLE GATT，无需二维码/IP。"
            % ServerRuntime.BLE_SCAN_TIMEOUT)
        self.btn_bt_scan = self._btn("扫描并连接", "btnSm")
        self.btn_bt_scan.clicked.connect(self._retry_ble)
        bt_btn_row = QWidget()
        bt_btn_lay = QHBoxLayout(bt_btn_row)
        bt_btn_lay.setContentsMargins(0, 10, 0, 0)
        bt_btn_lay.setSpacing(0)
        bt_btn_lay.addWidget(self.btn_bt_scan, 0, Qt.AlignLeft)
        bt_btn_lay.addStretch(1)
        self.rows_bt = rows_box([
            conn_row("蓝牙适配器", self.lbl_bt_adapter),
            conn_row("BLE 连接", self.lbl_bt_state),
            conn_row("手机设备", self.lbl_bt_peer, last=True),
            bt_btn_row,
        ], bt_hint)
        info.addWidget(self.rows_bt)

        self.code_row_wrap = QWidget()
        code_row = QHBoxLayout(self.code_row_wrap)
        code_row.setContentsMargins(0, 0, 0, 0)
        code_row.setSpacing(8)
        # 连接码自动换行：长链接在框内折行显示，框随行数增高（不再横向截断）
        self.ed_code = CodeArea()
        self.ed_code.setPlaceholderText("启动服务后生成连接码")
        code_row.addWidget(self.ed_code, 1)
        self.btn_copy = self._btn("复制", "btnSm")
        self.btn_copy.setFixedHeight(34)
        self.btn_copy.clicked.connect(self._copy_addr)
        code_row.addWidget(self.btn_copy, 0, Qt.AlignVCenter)
        info.addWidget(self.code_row_wrap)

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
        foot.setSpacing(20)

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

        # 链路状态：小圆点 +「音频流」文字变色（不再显示弱网/断连文字）。
        # 细节全部进 Tooltip，主界面只保留颜色这一层信息。
        link_cell = QHBoxLayout()
        link_cell.setContentsMargins(0, 0, 0, 0)
        link_cell.setSpacing(7)
        self.link_dot = LinkDot(self.c, size=8)
        self.lbl_audio_flow = QLabel("音频流")
        self.lbl_audio_flow.setObjectName("statKey")
        link_cell.addWidget(self.link_dot, 0, Qt.AlignVCenter)
        link_cell.addWidget(self.lbl_audio_flow, 0, Qt.AlignVCenter)
        foot.addLayout(link_cell)

        stat("传输速率", self.lbl_rate)
        stat("已收包", self.lbl_pkt)
        stat("运行时长", self.lbl_uptime)
        # 设备页底部：增加语音状态、触控状态（与语音页状态灯同一份数据）
        self.lbl_voice_status = QLabel("待机")
        self.lbl_touch_status = QLabel("未连接")
        stat("语音", self.lbl_voice_status)
        stat("触控", self.lbl_touch_status)
        foot.addStretch(1)
        root.addWidget(foot_wrap)
        self._apply_channel_view()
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
        if self._channel() != "lan":
            return                      # 有线/蓝牙通道不依赖网卡 IP，别打断当前服务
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
        self._refresh_channel_view()
        # 已启动：换网卡地址要立刻按新地址重绑，否则二维码指向没人听的 IP
        if self.runtime is not None and self._channel() == "lan":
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
        """端口改完立刻生效：运行中按新端口重开监听（网络/有线通道）。"""
        self._last_code = ""
        self._last_usb_code = ""
        if self.runtime is not None and self._channel() in ("lan", "usb"):
            self._append_log("端口改为 %d，正在重新监听…" % value)
            self._restart_runtime()
            return
        if hasattr(self, "ed_code") and self._channel() == "lan" \
                and self.runtime is None:
            preview = self._preview_addr()
            self.ed_code.setPlainText(preview)
            self._set_qr(preview)
        self._refresh_channel_view()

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

        self.choice_min = ChoiceBox(MINIMIZE_OPTIONS)
        self.choice_min.on_change = self._on_minimize_choice
        self.choice_min.set_value(self._minimize_mode)
        grid.addWidget(self._set_cell("最小化到", "点击最小化按钮后的去处，服务继续运行",
                                      self.choice_min, line=False), 1, 0)

        self.choice_theme = ChoiceBox(THEME_OPTIONS)
        self.choice_theme.on_change = self._on_theme_choice
        self.choice_theme.set_value(self._theme_setting)
        grid.addWidget(self._set_cell("外观", "", self.choice_theme,
                                      line=False, badge="界面主题"), 1, 1)
        root.addWidget(grid_holder)
        return card

    def _effective_log_level(self) -> str:
        """Debug 模式下记录全部 DEBUG，否则用 Debug 页选择的日志等级。"""
        return "DEBUG" if getattr(self, "_debug", False) else self._log_level_name

    def _effective_log_weight(self) -> int:
        return LOG_LEVEL_WEIGHT.get(self._effective_log_level(), 20)

    def _apply_logger_level(self) -> None:
        name = self._effective_log_level()
        py_level = getattr(logging, "WARNING" if name == "WARN" else name,
                           logging.INFO)
        if self._py_log_handler is not None:
            self._py_log_handler.setLevel(py_level)
        root_logger = logging.getLogger()
        if self._py_log_handler is not None and self._py_log_handler not in root_logger.handlers:
            root_logger.addHandler(self._py_log_handler)
        root_logger.setLevel(py_level)

    def _on_debug_toggled(self, checked: bool) -> None:
        self.set_debug_mode(bool(checked))

    def _on_log_level_changed(self, *_args) -> None:
        if not hasattr(self, "cb_log_level"):
            return
        self._log_level_name = normalize_log_level(
            self.cb_log_level.currentData())
        self._apply_logger_level()
        self._save_prefs()
        if self._debug and hasattr(self, "chk_debug"):
            pass  # Debug 模式固定记录 DEBUG，避免被下拉框悄悄降级
        self._refresh_log_view()

    def set_debug_mode(self, on: bool, persist: bool = True) -> None:
        """切换 Debug 模式：默认关；打开后记录 DEBUG 级日志并转发到日志页。"""
        self._debug = bool(on)
        root_logger = logging.getLogger()
        if self._py_log_handler is None:
            handler = _BridgeLogHandler(self.bridge)
            handler.setFormatter(logging.Formatter(
                "%(levelname)s %(name)s: %(message)s"))
            self._py_log_handler = handler
        self._apply_logger_level()
        chk = getattr(self, "chk_debug", None)
        if chk is not None and chk.isChecked() != self._debug:
            chk.blockSignals(True)
            chk.setChecked(self._debug)
            chk.blockSignals(False)
        if persist:
            self._save_prefs()
        if hasattr(self, "_log_lines") and (persist or self._debug):
            level = self._effective_log_level()
            self._append_log(
                "调试模式已%s（记录等级 %s，日志文件 %s）"
                % ("开启" if self._debug else "关闭", level,
                   (LOG_DIR / "voxtap.log")), level="INFO")

    def _append_py_log(self, message: str) -> None:
        # Python logging 自带「级别 + logger 名」，拆出等级后分类写入
        level, body = classify_log_message(message)
        self._append_log(body, level=level)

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
        self.chk_diag = self._mk_switch(bool(self._prefs.get("diag", False)))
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

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 12)
        head.setSpacing(10)
        head.addStretch(1)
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
        lay.addSpacing(12)
        lay.addWidget(self._mac_side_panel())
        # 按键检测就地展示最近收到的手机输入（不再跳到日志页）
        detect = QFrame()
        detect.setObjectName("panel")
        detect_lay = QVBoxLayout(detect)
        detect_lay.setContentsMargins(14, 10, 14, 10)
        detect_lay.setSpacing(2)
        detect_title = QLabel("按键检测")
        detect_title.setObjectName("setTitle")
        detect_lay.addWidget(detect_title)
        self.lbl_detect = QLabel(
            "点上方「检测按键」后按一下手机上的按键，收到的动作会显示在这里")
        self.lbl_detect.setObjectName("setDesc")
        self.lbl_detect.setWordWrap(True)
        self.lbl_detect.setTextInteractionFlags(Qt.TextSelectableByMouse)
        detect_lay.addWidget(self.lbl_detect)
        lay.addSpacing(12)
        lay.addWidget(detect)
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
        """196×196 单层圆盘：上/左/OK/右/下 按原型 .dpad 绝对定位。"""
        pad = QFrame()
        pad.setObjectName("dpad")
        pad.setFixedSize(196, 196)
        for button, (x, y) in (("up", (76, 8)), ("left", (8, 76)),
                               ("ok", (70, 70)), ("right", (144, 76)),
                               ("down", (76, 144))):
            btn = self._phone_key(button)
            btn.setParent(pad)
            btn.move(x, y)
            btn.show()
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

        # 快捷键自定义名称：留空则沿用按键映射自动生成的键名
        name_row = QWidget()
        name_lay = QHBoxLayout(name_row)
        name_lay.setContentsMargins(0, 6, 0, 9)
        name_lay.setSpacing(9)
        cap_name = QLabel("显示名称")
        cap_name.setObjectName("sliderKey")
        cap_name.setFixedWidth(52)
        name_lay.addWidget(cap_name, 0, Qt.AlignVCenter)
        self.ed_key_label = QLineEdit()
        self.ed_key_label.setPlaceholderText("留空使用默认键名（回车保存）")
        self.ed_key_label.setMaxLength(12)
        self.ed_key_label.setToolTip(
            "自定义该键在手机键面和电脑端预览上显示的名称（最多 12 个字符）；"
            "留空则自动使用映射键名")
        self.ed_key_label.editingFinished.connect(self._apply_key_label)
        name_lay.addWidget(self.ed_key_label, 1)
        lay.addWidget(name_row)
        sep_name = QFrame()
        sep_name.setObjectName("cellLine")
        sep_name.setFixedHeight(1)
        lay.addWidget(sep_name)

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
        custom = km.custom_labels()
        for button, btn in self._phone_keys.items():
            name = self._button_names.get(button, button)
            value = km.label(button, "tap")
            selected = button == self._current_key
            object_name = self._key_object_name(button, selected)
            # 改过绑定的键（含方向键左右、Cus1/Cus2）直接显示自定义键名，
            # 未改过的方向键保留箭头图标。
            custom_name = custom.get(button)

            if button in ("up", "down", "left", "right"):
                if custom_name:
                    btn.setIcon(QIcon())
                    btn.setText(self._elide(custom_name, 5))
                else:
                    btn.setText("")
                    btn.setIcon(make_icon(button, self.c("ink") if selected
                                          else self.c("ink2"), 16, 2.0))
            elif button == "voice":
                btn.setText("")
                btn.setIcon(make_icon("voice", self.c("ink") if selected
                                      else self.c("ink2"), 20, 1.7))
            else:
                btn.setText(custom_name
                            or PHONE_GLYPH.get(button)
                            or self._elide(name, 6))

            btn.setToolTip("%s · 单击 %s" % (name, value))
            if btn.objectName() != object_name:
                btn.setObjectName(object_name)
                _repolish(btn)

        if hasattr(self, "ed_key_label"):
            self.ed_key_label.blockSignals(True)
            self.ed_key_label.setText(km.display_label(self._current_key))
            self.ed_key_label.blockSignals(False)
        name = self._button_names.get(self._current_key, self._current_key)
        if hasattr(self, "lbl_key_name"):
            # 详情标题同键面：英文缩写（Home/Cus1/…），方向键保留中文名；
            # 改过绑定时附带当前自定义键名。
            key = self._current_key
            glyph = PHONE_GLYPH.get(key)
            title = (glyph if glyph and key not in ("up", "down", "left", "right",
                                                    "voice") else name)
            if custom.get(key):
                title = "%s · %s" % (title, custom[key])
            self.lbl_key_name.setText(title)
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
        self._refresh_mac_side_widgets()

    def _select_key(self, button: str) -> None:
        if button not in self._button_names:
            return
        self._current_key = button
        self._refresh_keys()

    def _apply_key_label(self) -> None:
        """保存当前按键的自定义键面名称（空字符串 = 恢复自动键名）。"""
        if not hasattr(self, "ed_key_label"):
            return
        km = get_keymap()
        key = self._current_key
        before = km.display_label(key)
        saved = km.set_label(key, self.ed_key_label.text())
        if hasattr(self, "ed_key_label") and self.ed_key_label.text() != saved:
            self.ed_key_label.blockSignals(True)
            self.ed_key_label.setText(saved)
            self.ed_key_label.blockSignals(False)
        if saved == before:
            return
        self._refresh_keys()
        self._push_keymap_now()
        name = self._button_names.get(key, key)
        self._append_log(
            "已设置键面名称 · %s → %s" % (name, saved) if saved
            else "已清除键面名称 · %s" % name)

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

    def _mac_side_panel(self) -> QWidget:
        """MAC 全屏按键布局：与 App 的固定布局保持一致（只读说明）。"""
        panel = QFrame()
        panel.setObjectName("panel")
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(14, 10, 14, 12)
        outer.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("MAC 全屏按键（与 App 一致）")
        title.setObjectName("setTitle")
        head.addWidget(title, 0, Qt.AlignVCenter)
        tip = QLabel(
            "左右两列按键固定；Fn 面板的自定义按键在手机「设置 → MAC 全屏触控板」勾选，"
            "多功能键弹出方向键 + OK")
        tip.setObjectName("setDesc")
        tip.setWordWrap(True)
        head.addWidget(tip, 0, Qt.AlignVCenter)
        head.addStretch(1)
        outer.addLayout(head)

        columns = (
            ("左列（从上到下）", (
                ("主页", "Explorer · Win+E"),
                ("桌面", "显示桌面 · Win+D"),
                ("Fn", "弹出 Fn 自定义键 + 多功能键 Fn 层"),
                ("空格", "Space"),
            )),
            ("右列（从上到下）", (
                ("Esc", "Esc"),
                ("Backspace", "Backspace"),
                ("多功能键", "弹出 上 / 下 / 左 / 右 / OK"),
                ("Tab", "Tab"),
            )),
        )
        cols = QHBoxLayout()
        cols.setSpacing(22)
        for cap_text, keys in columns:
            col_w = QWidget()
            col = QVBoxLayout(col_w)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(6)
            cap = QLabel(cap_text)
            cap.setObjectName("note")
            col.addWidget(cap)
            for name, desc in keys:
                row_w = QWidget()
                row = QHBoxLayout(row_w)
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(8)
                key_lbl = QLabel(name)
                key_lbl.setAlignment(Qt.AlignCenter)
                key_lbl.setFixedSize(76, 26)
                key_lbl.setStyleSheet(
                    "QLabel{background:%s;border:1px solid %s;border-radius:7px;"
                    "font-size:11px;font-weight:600;color:%s;}"
                    % (self.c("surface"), self.c("line"), self.c("ink")))
                row.addWidget(key_lbl, 0, Qt.AlignVCenter)
                d = QLabel(desc)
                d.setObjectName("setDesc")
                d.setWordWrap(True)
                row.addWidget(d, 1, Qt.AlignVCenter)
                col.addWidget(row_w)
            col.addStretch(1)
            cols.addWidget(col_w, 1)
        outer.addLayout(cols)
        return panel

    def _on_mac_side_toggle(self, checked: bool) -> None:
        get_keymap().set_show_mac_side_keys(bool(checked))
        if hasattr(self, "_mac_side_body"):
            self._mac_side_body.setVisible(bool(checked))
        self._append_log("MAC 侧键自定义已%s" % ("显示" if checked else "隐藏"))

    def _on_mac_side_changed(self, side: str, index: int,
                             enabled: bool | None = None,
                             action: str | None = None,
                             label: str | None = None) -> None:
        km = get_keymap()
        if side not in ("left", "right") or not (0 <= index < 3):
            return
        before = km.side_keys(side)[index]
        km.set_side_key(side, index, enabled=enabled, action=action,
                        label=label)
        after = km.side_keys(side)[index]
        if label is not None:
            widgets = getattr(self, "_mac_side_widgets", {})
            pair = widgets.get((side, index))
            ed = pair[2] if pair is not None and len(pair) > 2 else None
            if ed is not None:
                saved = str(after.get("label") or "")
                if ed.text() != saved:
                    ed.blockSignals(True)
                    ed.setText(saved)
                    ed.blockSignals(False)
        if after == before:
            return
        widgets = getattr(self, "_mac_side_widgets", {})
        pair = widgets.get((side, index))
        if pair is not None and len(pair) > 2:
            from .keymap import SIDE_KEY_ACTIONS
            ed = pair[2]
            ed.blockSignals(True)
            ed.setText(str(after.get("label") or ""))
            ed.setPlaceholderText(
                dict(SIDE_KEY_ACTIONS).get(after.get("action") or "home",
                                           "侧键名称"))
            ed.blockSignals(False)
        self._push_keymap_now()
        side_label = "左" if side == "left" else "右"
        self._append_log("MAC 侧键 %s侧 %d 已更新" % (side_label, index + 1))

    def _refresh_mac_side_widgets(self) -> None:
        widgets = getattr(self, "_mac_side_widgets", None)
        if not widgets:
            return
        from .keymap import SIDE_KEY_ACTIONS
        default_names = dict(SIDE_KEY_ACTIONS)
        km = get_keymap()
        for (side, i), pair in widgets.items():
            slot = km.side_keys(side)[i]
            sw, cb = pair[0], pair[1]
            sw.blockSignals(True)
            sw.setChecked(bool(slot.get("enabled", True)))
            sw.blockSignals(False)
            cb.blockSignals(True)
            idx = cb.findData(slot.get("action") or "home")
            cb.setCurrentIndex(idx if idx >= 0 else 0)
            cb.blockSignals(False)
            if len(pair) > 2:
                ed = pair[2]
                ed.blockSignals(True)
                ed.setText(str(slot.get("label") or ""))
                ed.setPlaceholderText(
                    default_names.get(slot.get("action") or "home",
                                      "侧键名称"))
                ed.blockSignals(False)
        if hasattr(self, "chk_mac_side"):
            self.chk_mac_side.blockSignals(True)
            self.chk_mac_side.setChecked(bool(km.show_mac_side_keys))
            self.chk_mac_side.blockSignals(False)
        if hasattr(self, "_mac_side_body"):
            self._mac_side_body.setVisible(bool(km.show_mac_side_keys))

    def _push_keymap_now(self) -> None:
        """映射变更后立即下发给手机，让键面名称同步刷新。"""
        rt = self.runtime
        if rt is None:
            return
        try:
            rt.push_keymap_now()
        except Exception:
            pass

    def _capture_key(self, button: str, press: str) -> None:
        name = self._button_names.get(button, button)
        press_label = dict(PRESSES).get(press, press)
        dlg = KeyCaptureDialog(self)
        dlg.setWindowTitle("录入按键 · %s · %s" % (name, press_label))
        if dlg.exec_() == QDialog.Accepted and dlg.vks:
            get_keymap().set(button, press, dlg.vks)
            self._refresh_keys()
            self._push_keymap_now()
            self._append_log("已保存 · %s · %s" % (name, press_label))

    def _clear_key(self, button: str, press: str) -> None:
        get_keymap().set(button, press, [])
        self._refresh_keys()
        self._push_keymap_now()
        name = self._button_names.get(button, button)
        self._append_log("已清除 · %s · %s"
                         % (name, dict(PRESSES).get(press, press)))

    def _reset_current_key(self) -> None:
        get_keymap().reset(self._current_key)
        self._refresh_keys()
        self._push_keymap_now()
        self._append_log("已恢复该键默认 · %s"
                         % self._button_names.get(self._current_key,
                                                  self._current_key))

    def _reset_all_keys(self) -> None:
        km = get_keymap()
        km.reset_all()
        km.reset_side_keys()
        self._refresh_keys()
        self._push_keymap_now()
        self._append_log("按键映射与 MAC 侧键已全部恢复默认")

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
            self._push_keymap_now()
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
        self._detecting = True
        rt = self.runtime
        ready = bool(rt is not None and getattr(rt, "connected", False))
        if hasattr(self, "lbl_detect"):
            if ready:
                self.lbl_detect.setText(
                    "等待按键… 请按一下手机上的按键（收到后会自动选中该键并显示，"
                    "点右侧「设置」可改绑）")
            else:
                self.lbl_detect.setText(
                    "当前没有已连接的手机：先启动服务并在手机上连上，再点「检测按键」")
        self._status("正在等待手机按键…" if ready
                     else "按键检测：当前没有已连接的手机")

    # ------------------------------------------------------------ 触控 / 飞鼠一级页
    def _touch_page(self) -> QWidget:
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(20, 18, 20, 26)
        lay.setSpacing(0)
        lay.addWidget(self._touchpad_panel())
        lay.addStretch(1)
        return self._scroll(content)

    def _airmouse_page(self) -> QWidget:
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(20, 18, 20, 26)
        lay.setSpacing(0)
        lay.addWidget(self._airmouse_panel())
        lay.addStretch(1)
        return self._scroll(content)

    # ------------------------------------------------------------ 页面 5：语音（原页面 3）
    def _voice_page(self) -> QWidget:
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(20, 18, 20, 26)
        lay.setSpacing(0)

        # 语音页顶部：链路状态灯（采集/已发帧/已收帧/识别中/已注入）
        lay.addWidget(self._pipeline_panel())
        lay.addSpacing(12)

        # 语音页只保留识别设置与加密识别记录
        for index, builder in enumerate((
                self._engine_panel, self._result_panel)):
            if index:
                lay.addSpacing(12)
            lay.addWidget(builder())
        lay.addStretch(1)
        return self._scroll(content)

    def _pipeline_panel(self) -> QWidget:
        """语音链路状态灯：五段实时指示，卡在哪一环一眼可见。"""
        card = QFrame()
        card.setObjectName("card")
        v = QVBoxLayout(card)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(10)
        title = QLabel("语音链路")
        title.setObjectName("sectLabel")
        v.addWidget(title)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(18)
        self._pipeline_dots: dict[str, Dot] = {}
        self._pipeline_values: dict[str, QLabel] = {}
        stages = (
            ("capture", "采集"),
            ("sent", "已发帧"),
            ("received", "已收帧"),
            ("recognizing", "识别中"),
            ("injected", "已注入"),
        )
        for key, label in stages:
            cell = QHBoxLayout()
            cell.setContentsMargins(0, 0, 0, 0)
            cell.setSpacing(6)
            dot = Dot(size=7, color=self.c("ink4"))
            dot.setToolTip(label)
            name = QLabel(label)
            name.setObjectName("statKey")
            val = QLabel("—")
            val.setObjectName("statValue")
            self._pipeline_dots[key] = dot
            self._pipeline_values[key] = val
            cell.addWidget(dot, 0, Qt.AlignVCenter)
            cell.addWidget(name, 0, Qt.AlignVCenter)
            cell.addWidget(val, 0, Qt.AlignVCenter)
            row.addLayout(cell)
        row.addStretch(1)
        v.addLayout(row)
        return card

    # ------------------------------------------------------------ 页面 6：设置（二级页签）
    def _settings_page(self) -> QWidget:
        """设置页：顶部二级页签（通用 / 外部程序 / Debug 仅配置文件打开时显示）。"""
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(20, 18, 20, 26)
        lay.setSpacing(0)

        tab_defs = [("通用", "general"), ("外部程序", "external")]
        panels = [self._general_card(), self._external_panel()]
        if self._debug_visible:
            tab_defs.append(("Debug", "debug"))
            panels.append(self._debug_panel())

        self._settings_tabs = ChoiceBox(tab_defs, segmented=True)
        self._settings_tabs.setToolTip("选择要调整的设置分类")
        self._settings_tab_keys = [key for _label, key in tab_defs]
        self._debug_tab_index = (self._settings_tab_keys.index("debug")
                                 if "debug" in self._settings_tab_keys else -1)
        self._settings_tabs.on_change = self._on_settings_tab
        self._settings_tabs.set_value("general")
        lay.addWidget(self._settings_tabs, 0, Qt.AlignLeft)

        gap = QWidget()
        gap.setFixedHeight(12)
        lay.addWidget(gap)

        self._settings_stack = QStackedWidget()
        self._settings_stack.setObjectName("settingsStack")
        for panel in panels:
            holder = QWidget()
            holder_lay = QVBoxLayout(holder)
            holder_lay.setContentsMargins(0, 0, 0, 0)
            holder_lay.setSpacing(0)
            holder_lay.addWidget(panel)
            holder_lay.addStretch(1)
            self._settings_stack.addWidget(holder)
        lay.addWidget(self._settings_stack)
        lay.addStretch(1)
        return self._scroll(content)

    def _on_settings_tab(self, value: str) -> None:
        keys = getattr(self, "_settings_tab_keys", [])
        if value not in keys or not hasattr(self, "_settings_stack"):
            return
        index = keys.index(value)
        self._settings_stack.setCurrentIndex(index)
        if hasattr(self, "_settings_tabs"):
            self._settings_tabs.set_value(value)
        if value == "debug":
            self._refresh_phone_debug_view()

    def _engine_panel(self) -> QWidget:
        panel, lay = self._panel()
        head, _title = self._panel_header("识别设置")
        btn_local = self._btn("本地离线识别…", "btnSm")
        btn_local.setToolTip(
            "本地大模型（离线识别）：sherpa-onnx · SenseVoice 外挂包，装在插件目录、"
            "不侵入 asr_backends。支持引导模式（自选模型一键下载并挂载）与手动配置两种方式")
        btn_local.clicked.connect(self._open_local_engine)
        head.addWidget(btn_local, 0, Qt.AlignVCenter)
        btn_manage = self._btn("编辑引擎…", "btnSm")
        btn_manage.setToolTip(
            "编辑内置豆包 API 等引擎（协议/地址/密钥/模型），或新增标准 API / MCP / 本地引擎")
        btn_manage.clicked.connect(self._open_engine_manager)
        head.addWidget(btn_manage, 0, Qt.AlignVCenter)
        lay.addLayout(head)

        self.cb_engine = QComboBox()
        for label, key in engine_choices():
            self.cb_engine.addItem(label, key)
        saved_engine = self._prefs.get("engine") or "doubao_sdk"
        # doubao_sdk 现为真实的本地 DLL 引擎，不再劫持到云端 API。
        idx = self.cb_engine.findData(saved_engine)
        if idx >= 0:
            self.cb_engine.setCurrentIndex(idx)
        else:
            # 保存的引擎已不存在（如自定义引擎被删）：回落到本地 SDK，
            self.cb_engine.setCurrentIndex(0)
        self.cb_engine.setToolTip(
            "决定语音识别走哪个服务；选中即生效（下一次识别用新引擎）；"
            "可点右上角「编辑引擎…」管理自定义引擎")
        self.cb_engine.currentIndexChanged.connect(self._apply_engine)

        self.cb_lang = QComboBox()
        for label, key in LANGUAGES:
            self.cb_lang.addItem(label, key)
        lang_idx = self.cb_lang.findData(self._prefs.get("lang") or "mix")
        if lang_idx >= 0:
            self.cb_lang.setCurrentIndex(lang_idx)
        self.cb_lang.setToolTip("影响识别准确率与标点；默认中英混合")
        self.cb_lang.currentIndexChanged.connect(self._on_voice_pref_changed)

        self.cb_inject_mode = QComboBox()
        for label, key in INJECT_MODES:
            self.cb_inject_mode.addItem(label, key)
        inj_idx = self.cb_inject_mode.findData(
            self._prefs.get("injectMode") or "type")
        if inj_idx >= 0:
            self.cb_inject_mode.setCurrentIndex(inj_idx)
        self.cb_inject_mode.setToolTip(
            "逐字注入：按字符逐个输入，兼容性更好；剪贴板粘贴：整段粘贴，速度更快")
        self.cb_inject_mode.currentIndexChanged.connect(self._on_voice_pref_changed)

        self.cb_punctuation = QComboBox()
        for label, key in PUNCTUATION_MODES:
            self.cb_punctuation.addItem(label, key)
        punct_idx = self.cb_punctuation.findData(
            self._prefs.get("punctuation") or "keep_all")
        if punct_idx >= 0:
            self.cb_punctuation.setCurrentIndex(punct_idx)
        self.cb_punctuation.setToolTip(
            "识别结果的标点格式：只去掉句末句号 / 去掉句末标点 / 用空格代替标点")
        self.cb_punctuation.currentIndexChanged.connect(self._on_voice_pref_changed)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(5)
        for row_base, pairs in enumerate((
                (("语音引擎", self.cb_engine), ("识别语言", self.cb_lang)),
                (("注入方式", self.cb_inject_mode),
                 ("标点格式", self.cb_punctuation)))):
            for col, (title, control) in enumerate(pairs):
                control.setMinimumWidth(0)
                control.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                header = QLabel(title)
                header.setObjectName("note")
                grid.addWidget(header, row_base * 2, col)
                grid.addWidget(control, row_base * 2 + 1, col)
                grid.setColumnStretch(col, 1)
        lay.addLayout(grid)
        self.lbl_local_state = QLabel("")
        self.lbl_local_state.setObjectName("note")
        self.lbl_local_state.setWordWrap(True)
        lay.addWidget(self.lbl_local_state)
        self._refresh_local_state()
        lay.addSpacing(4)

        self.chk_inject = self._mk_switch(True)
        self.chk_inject.setToolTip("关闭后只加密记录识别结果，不输入到电脑")
        self.chk_inject.toggled.connect(self._on_inject_toggled)
        lay.addWidget(self._set_cell("自动输入", "识别完成后输入到光标处",
                                     self.chk_inject, line=True,
                                     pad=(16, 13, 16, 13)))

        self.chk_live_inject = self._mk_switch(
            bool(self._prefs.get("liveInject", False)))
        self.chk_live_inject.setToolTip(
            "边说边把识别中间结果直接打进当前输入框，结束时只补标点、热词、整理等"
            "最终修正，不重复整段注入；取消录音时撤回本次已上屏文字")
        self.chk_live_inject.toggled.connect(self._on_voice_pref_changed)
        lay.addWidget(self._set_cell(
            "识别直接上屏", "说话过程中逐字输入，结束只补最终修正",
            self.chk_live_inject, line=True))

        self.chk_smart = self._mk_switch(bool(self._prefs.get("smart", False)))
        self.chk_smart.setToolTip(
            "识别结果先交给豆包做排版、纠错、润色再输入；整理失败时保留原文")
        self.chk_smart.toggled.connect(self._on_voice_pref_changed)
        lay.addWidget(self._set_cell(
            "智能整理", "识别后做豆包排版、纠错、润色",
            self.chk_smart, line=True))

        self.chk_hotwords = self._mk_switch(
            bool(self._prefs.get("hotwords", True)))
        self.chk_hotwords.setToolTip(
            "按配置目录 hotwords.txt 中的规则替换热词（每行 原文 -> 替换为）")
        self.chk_hotwords.toggled.connect(self._on_voice_pref_changed)
        btn_hotwords = self._btn("打开热词文件", "btnSm")
        btn_hotwords.setToolTip("用系统编辑器打开 hotwords.txt，保存后下次识别自动生效")
        btn_hotwords.clicked.connect(self._open_hotwords_file)
        cell_hw = self._set_cell(
            "热词纠错", "使用 hotwords.txt 里的替换规则",
            self.chk_hotwords, line=False, pad=(16, 13, 16, 4))
        lay.addWidget(cell_hw)
        lay.addSpacing(4)
        row_hw = QHBoxLayout()
        row_hw.setContentsMargins(16, 0, 16, 8)
        row_hw.addWidget(btn_hotwords, 0, Qt.AlignLeft)
        lay.addLayout(row_hw)
        lay.setContentsMargins(16, 16, 16, 10)
        return panel

    def _hotwords_path(self) -> Path | None:
        """热词文件路径；关闭「热词纠错」时返回 None（不加载规则）。"""
        if hasattr(self, "chk_hotwords") and not self.chk_hotwords.isChecked():
            return None
        return LOG_DIR / "hotwords.txt"

    def _open_hotwords_file(self) -> None:
        path = LOG_DIR / "hotwords.txt"
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                path.write_text(
                    "# 热词纠错：每行一条 原文 -> 替换为（也支持 => 和 →），"
                    "# 开头为注释\n"
                    "# 示例：vox tap -> szVoxTap\n",
                    encoding="utf-8")
            if sys.platform == "win32":
                os.startfile(str(path))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
            self._append_log("已打开热词文件：%s" % path)
        except Exception as exc:
            self._append_log("打开热词文件失败：%r" % exc)

    def _refresh_local_state(self) -> None:
        """识别设置里显示本地离线插件（本地大模型）的当前挂载状态。"""
        if not hasattr(self, "lbl_local_state"):
            return
        try:
            from . import local_engine
            infos = local_engine.list_plugins()
            if not infos:
                self.lbl_local_state.setText(
                    "本地离线识别（本地大模型）：未挂载 —— 点「本地离线识别…」选模型一键下载，"
                    "或手动配置插件目录")
                return
            parts = []
            for info in infos:
                ready = local_engine.is_ready(info.id)
                parts.append("%s：%s" % (info.name, "已就绪 · 离线可用" if ready
                                        else "已挂载但未就绪（缺模型/运行时）"))
            self.lbl_local_state.setText(
                "本地离线识别（本地大模型）：" + "；".join(parts))
        except Exception as exc:
            self.lbl_local_state.setText("本地离线识别状态读取失败：%r" % exc)

    def _open_local_engine(self) -> None:
        dlg = LocalEngineDialog(self)
        dlg.exec_()
        keep = getattr(dlg, "selected_engine", None)
        self._reload_engine_choices(keep=keep)
        self._refresh_local_state()
        if self.runtime is not None and hasattr(self, "cb_engine"):
            self.runtime.engine = self.cb_engine.currentData() or "doubao_sdk"

    def _open_engine_manager(self) -> None:
        current = (self.cb_engine.currentData()
                   if hasattr(self, "cb_engine") else "doubao_sdk")
        dlg = EngineDialog(self, select_engine=current)
        dlg.exec_()
        self._reload_engine_choices()
        if self.runtime is not None:
            self.runtime.engine = (self.cb_engine.currentData()
                                   if hasattr(self, "cb_engine")
                                   else "doubao_sdk")

    def _reload_engine_choices(self, keep: str | None = None) -> None:
        if not hasattr(self, "cb_engine"):
            return
        current = keep or self.cb_engine.currentData() or "doubao_sdk"
        self.cb_engine.blockSignals(True)
        self.cb_engine.clear()
        for label, key in engine_choices():
            self.cb_engine.addItem(label, key)
        idx = self.cb_engine.findData(current)
        self.cb_engine.setCurrentIndex(idx if idx >= 0 else 0)
        self.cb_engine.blockSignals(False)
        self._apply_engine(self.cb_engine.currentIndex())

    def _on_voice_pref_changed(self, *_args) -> None:
        if (hasattr(self, "cb_lang") or hasattr(self, "cb_punctuation")
                or hasattr(self, "chk_live_inject")):
            self._save_prefs()
        rt = self.runtime
        if rt is not None:
            if hasattr(self, "cb_lang"):
                rt.lang = self.cb_lang.currentData() or "mix"
            if hasattr(self, "cb_inject_mode"):
                rt.inject_mode = self.cb_inject_mode.currentData() or "type"
            if hasattr(self, "cb_punctuation"):
                rt.set_postproc(self._hotwords_path(),
                                self.cb_punctuation.currentData() or "keep_all")
            if hasattr(self, "chk_live_inject"):
                rt.live_inject = bool(self.chk_live_inject.isChecked())
            if hasattr(self, "chk_smart"):
                rt.smart = bool(self.chk_smart.isChecked())

    def _touchpad_panel(self) -> QWidget:
        """与手机端「手势与指针」一一对应，按设备保存并下发。"""
        from . import device_profile, touchpad

        did = self._air_target() or None
        cfg = touchpad.load_config(did)
        profile = device_profile.load_profile(did)
        self._touch_cfg = cfg
        self._touch_profile = profile

        panel, lay = self._panel()
        head, _title = self._panel_header("触控板与手势")
        self.btn_touch_apply = self._btn("应用到手机", "btnSm")
        self.btn_touch_apply.setToolTip("把参数立即推送到选中的设备")
        self.btn_touch_apply.clicked.connect(self._apply_touchpad)
        head.addWidget(self.btn_touch_apply, 0, Qt.AlignVCenter)
        lay.addLayout(head)

        # 触控板 DPI：与手机端一致 100~1000 步进 50，WIN / MAC 各自独立
        self.sl_touch_dpi_win = QSlider(Qt.Horizontal)
        self.sl_touch_dpi_win.setRange(device_profile.DPI_MIN,
                                       device_profile.DPI_MAX)
        self.sl_touch_dpi_win.setSingleStep(device_profile.DPI_STEP)
        self.sl_touch_dpi_win.setPageStep(device_profile.DPI_STEP)
        self.sl_touch_dpi_win.setValue(int(profile["touchpadDpiWin"]))
        row_win = SlideRow("触控板 WIN", self.sl_touch_dpi_win)
        self.lbl_touch_dpi_win = row_win.value
        self.sl_touch_dpi_win.valueChanged.connect(self._touch_changed)
        lay.addWidget(row_win)

        self.sl_touch_dpi_mac = QSlider(Qt.Horizontal)
        self.sl_touch_dpi_mac.setRange(device_profile.DPI_MIN,
                                       device_profile.DPI_MAX)
        self.sl_touch_dpi_mac.setSingleStep(device_profile.DPI_STEP)
        self.sl_touch_dpi_mac.setPageStep(device_profile.DPI_STEP)
        self.sl_touch_dpi_mac.setValue(int(profile["touchpadDpiMac"]))
        row_mac = SlideRow("触控板 MAC", self.sl_touch_dpi_mac)
        self.lbl_touch_dpi_mac = row_mac.value
        self.sl_touch_dpi_mac.valueChanged.connect(self._touch_changed)
        lay.addWidget(row_mac)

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
        for label, val in (("关闭", "off"), ("中键", "middle"),
                           ("查词", "lookup")):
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

    @staticmethod
    def _snap_dpi(slider, step: int) -> int:
        """把滑块值吸附到最近一档 step（鼠标拖动 QSlider 默认是连续整数）。"""
        raw = slider.value()
        snapped = int(round(raw / float(step))) * step
        snapped = max(slider.minimum(), min(slider.maximum(), snapped))
        if snapped != raw:
            slider.blockSignals(True)
            slider.setValue(snapped)
            slider.blockSignals(False)
        return snapped

    def _refresh_touch_values(self) -> None:
        if hasattr(self, "lbl_touch_dpi_win"):
            self.lbl_touch_dpi_win.setText(
                "%d DPI" % self.sl_touch_dpi_win.value())
            self.lbl_touch_dpi_mac.setText(
                "%d DPI" % self.sl_touch_dpi_mac.value())
        self.lbl_touch_long.setText("%dms" % (self.sl_touch_long.value() * 100))

    def _touch_changed(self, *_args) -> None:
        if not hasattr(self, "lbl_touch_dpi_win"):
            return
        from . import device_profile

        win = self._snap_dpi(self.sl_touch_dpi_win, device_profile.DPI_STEP)
        mac = self._snap_dpi(self.sl_touch_dpi_mac, device_profile.DPI_STEP)
        self._refresh_touch_values()
        self._touch_profile["touchpadDpiWin"] = win
        self._touch_profile["touchpadDpiMac"] = mac
        # 旧接口字段 sensitivity 与 WIN DPI 同步（1000 DPI = 5.0x → 旧上限 3.0x）
        self._touch_cfg["sensitivity"] = min(3.0, max(0.3, win / 200.0))
        self._touch_cfg["longPressMs"] = self.sl_touch_long.value() * 100
        self._touch_cfg["longPressAction"] = self.cb_touch_action.currentData()
        self._touch_cfg["twoFingerClick"] = self.cb_touch_two.currentData()
        self._touch_cfg["threeFingerClick"] = self.cb_touch_three.currentData()

    def _apply_touchpad(self) -> None:
        from . import device_profile, touchpad

        self._touch_changed()
        did = self._air_target() or None
        self._touch_cfg = touchpad.save_config(self._touch_cfg, did)
        self._touch_profile = device_profile.save_profile(did, {
            "touchpadDpiWin": int(self._touch_profile["touchpadDpiWin"]),
            "touchpadDpiMac": int(self._touch_profile["touchpadDpiMac"]),
        })
        if self.runtime is not None:
            self.runtime.push_touchpad_now(did)
        self.btn_touch_apply.setText("已应用")
        QTimer.singleShot(1000, lambda: self.btn_touch_apply.setText("应用到手机"))

    def _load_touchpad(self, device_id: str) -> None:
        from . import device_profile, touchpad

        did = device_id or None
        cfg = touchpad.load_config(did)
        profile = device_profile.load_profile(did)
        self._touch_cfg = cfg
        self._touch_profile = profile
        pairs = (
            (getattr(self, "sl_touch_dpi_win", None),
             int(profile["touchpadDpiWin"])),
            (getattr(self, "sl_touch_dpi_mac", None),
             int(profile["touchpadDpiMac"])),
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
        if hasattr(self, "lbl_touch_dpi_win"):
            self._refresh_touch_values()

    # ------------------------------------------------------------ 飞鼠
    def _airmouse_panel(self) -> QWidget:
        from . import airmouse, device_profile

        did = self._air_target() or None
        cfg = airmouse.load_config(did)
        profile = device_profile.load_profile(did)
        self._air_cfg = cfg
        self._air_profile = profile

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

        # 飞鼠 DPI：与手机端一致 100~1000 步进 50，WIN / MAC 各自独立
        self.sl_air_dpi_win = QSlider(Qt.Horizontal)
        self.sl_air_dpi_win.setRange(device_profile.DPI_MIN,
                                     device_profile.DPI_MAX)
        self.sl_air_dpi_win.setSingleStep(device_profile.DPI_STEP)
        self.sl_air_dpi_win.setPageStep(device_profile.DPI_STEP)
        self.sl_air_dpi_win.setValue(int(profile["airDpiWin"]))
        row_win = SlideRow("飞鼠 WIN", self.sl_air_dpi_win)
        self.lbl_air_dpi_win = row_win.value
        lay.addWidget(row_win)

        self.sl_air_dpi_mac = QSlider(Qt.Horizontal)
        self.sl_air_dpi_mac.setRange(device_profile.DPI_MIN,
                                     device_profile.DPI_MAX)
        self.sl_air_dpi_mac.setSingleStep(device_profile.DPI_STEP)
        self.sl_air_dpi_mac.setPageStep(device_profile.DPI_STEP)
        self.sl_air_dpi_mac.setValue(int(profile["airDpiMac"]))
        row_mac = SlideRow("飞鼠 MAC", self.sl_air_dpi_mac)
        self.lbl_air_dpi_mac = row_mac.value
        lay.addWidget(row_mac)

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

        for slider in (self.sl_air_dpi_win, self.sl_air_dpi_mac,
                       self.sl_air_smooth, self.sl_air_size):
            slider.valueChanged.connect(self._air_changed)
        self._refresh_air_values()
        return panel

    def _refresh_air_values(self) -> None:
        self.lbl_air_dpi_win.setText("%d DPI" % self.sl_air_dpi_win.value())
        self.lbl_air_dpi_mac.setText("%d DPI" % self.sl_air_dpi_mac.value())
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
        if not hasattr(self, "lbl_air_dpi_win"):
            return
        from . import device_profile

        win = self._snap_dpi(self.sl_air_dpi_win, device_profile.DPI_STEP)
        mac = self._snap_dpi(self.sl_air_dpi_mac, device_profile.DPI_STEP)
        self._refresh_air_values()
        self._air_profile["airDpiWin"] = win
        self._air_profile["airDpiMac"] = mac
        # 旧接口字段 sensitivity 与 WIN DPI 同步（1000 DPI = 5.0x）
        self._air_cfg["sensitivity"] = min(5.0, max(1.0, win / 200.0))
        self._air_cfg["smoothing"] = self.sl_air_smooth.value() / 100.0
        self._air_cfg["arrowSize"] = float(self.sl_air_size.value())
        self._air_cfg["invertY"] = self.chk_air_invert.isChecked()

    def _apply_airmouse(self, silent: bool = False) -> None:
        from . import airmouse, device_profile

        self._air_changed()
        did = self._air_target() or None
        self._air_cfg = airmouse.save_config(self._air_cfg, did)
        self._air_profile = device_profile.save_profile(did, {
            "airDpiWin": int(self._air_profile["airDpiWin"]),
            "airDpiMac": int(self._air_profile["airDpiMac"]),
        })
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
        from . import airmouse, device_profile

        did = self._air_target() or None
        cfg = airmouse.load_config(did)
        profile = device_profile.load_profile(did)
        self._air_cfg = cfg
        self._air_profile = profile
        widgets = [
            (getattr(self, "sl_air_dpi_win", None), int(profile["airDpiWin"])),
            (getattr(self, "sl_air_dpi_mac", None), int(profile["airDpiMac"])),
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
        if hasattr(self, "lbl_air_dpi_win"):
            self._refresh_air_values()
        if hasattr(self, "btn_air_color"):
            self._paint_air_color_btn()
        # 触控板参数也是按设备存的，切设备要一起换过来
        if hasattr(self, "sl_touch_dpi_win"):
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

    def _debug_panel(self) -> QWidget:
        """Debug 二级页：仅当 Debug 功能可见时构建（ui.json show_debug / --debug）。"""
        panel, lay = self._panel()
        head, _title = self._panel_header("Debug 与日志管理")
        lay.addLayout(head)

        self.chk_debug = self._mk_switch(bool(self._prefs.get("debug", False)))
        self.chk_debug.setToolTip("默认关闭；打开后记录 DEBUG 级详细诊断日志")
        self.chk_debug.toggled.connect(self._on_debug_toggled)
        lay.addWidget(self._set_cell(
            "Debug 模式", "默认关闭；打开后记录 DEBUG 详细日志并接收手机转发的调试日志",
            self.chk_debug, line=False, badge="开发调试"))

        lay.addLayout(self._sect("日志等级与后台记录"))

        self.cb_log_level = QComboBox()
        for label, key in LOG_LEVEL_OPTIONS:
            self.cb_log_level.addItem(label, key)
        lvl_idx = self.cb_log_level.findData(self._log_level_name)
        self.cb_log_level.setCurrentIndex(lvl_idx if lvl_idx >= 0 else 1)
        self.cb_log_level.setFixedWidth(150)
        self.cb_log_level.setToolTip(
            "日志按 [DEBUG]/[INFO]/[WARN]/[ERROR] 分类记录；低于该等级的日志不落盘")
        self.cb_log_level.currentIndexChanged.connect(self._on_log_level_changed)
        lay.addWidget(self._set_cell(
            "日志记录等级", "Debug 模式打开时固定记录全部 DEBUG，关闭时按此等级过滤",
            self.cb_log_level))

        self.chk_diag = self._mk_switch(bool(self._prefs.get("diag", False)))
        self.chk_diag.setToolTip("写入 %s" % (LOG_DIR / "diag.log"))
        self.chk_diag.toggled.connect(self._save_prefs)
        lay.addWidget(self._set_cell(
            "诊断日志", "记录连接、按键与语音排查信息到本地 diag.log",
            self.chk_diag))

        self.cb_log_days = QComboBox()
        try:
            days_current = int(self._prefs.get("logDays", 30) or 0)
        except (TypeError, ValueError):
            days_current = 30
        for label, val in LOG_RETENTION_OPTIONS:
            self.cb_log_days.addItem(label, val)
        idx = self.cb_log_days.findData(days_current)
        self.cb_log_days.setCurrentIndex(idx if idx >= 0 else 1)
        self.cb_log_days.setFixedWidth(130)
        self.cb_log_days.setToolTip("后台定期清理超过保留期的日志行")
        self.cb_log_days.currentIndexChanged.connect(self._on_log_days_changed)
        lay.addWidget(self._set_cell(
            "日志保留期", "启动时与每 6 小时自动清理过期的日志行",
            self.cb_log_days, line=False))

        lay.addSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        btn_clean = self._btn("立即清理过期日志", "btnSm")
        btn_clean.clicked.connect(self._prune_logs)
        row.addWidget(btn_clean)
        btn_export = self._btn("导出 Debug 日志", "btnSm")
        btn_export.clicked.connect(lambda: self._export_log(debug=True))
        row.addWidget(btn_export)
        btn_dir = self._btn("打开日志目录", "btnSm")
        btn_dir.clicked.connect(self._open_log_dir)
        row.addWidget(btn_dir)
        btn_data = self._btn("打开数据文件夹", "btnSm")
        btn_data.setToolTip("语音引擎的设备标识、配置与运行日志：%s" % data_dir())
        btn_data.clicked.connect(self._open_data_dir)
        row.addWidget(btn_data)
        row.addStretch(1)
        lay.addLayout(row)

        lay.addLayout(self._sect("手机调试日志（App 转发）"))
        self.lbl_phone_debug = QLabel("共 0 条 · 等待 App 开启「转发调试日志到电脑」")
        self.lbl_phone_debug.setObjectName("note")
        self.lbl_phone_debug.setWordWrap(True)
        lay.addWidget(self.lbl_phone_debug)
        lay.addSpacing(6)
        self.txt_phone_debug = QPlainTextEdit()
        self.txt_phone_debug.setObjectName("logView")
        self.txt_phone_debug.setReadOnly(True)
        self.txt_phone_debug.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.txt_phone_debug.setFont(QFont("Consolas", 10))
        self.txt_phone_debug.setMinimumHeight(150)
        self.txt_phone_debug.setMaximumHeight(240)
        self.txt_phone_debug.setPlaceholderText(
            "在 App「设置 → 调试」中打开「转发调试日志到电脑」，日志会显示在这里")
        lay.addWidget(self.txt_phone_debug)
        lay.addSpacing(6)
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        btn_pd_refresh = self._btn("刷新", "btnSm")
        btn_pd_refresh.clicked.connect(self._refresh_phone_debug_view)
        row2.addWidget(btn_pd_refresh)
        btn_pd_clear = self._btn("清空手机调试日志", "btnSm")
        btn_pd_clear.clicked.connect(self._clear_phone_debug)
        row2.addWidget(btn_pd_clear)
        row2.addStretch(1)
        lbl_file = QLabel("文件：%s" % (LOG_DIR / "phone_debug.log"))
        lbl_file.setObjectName("note")
        row2.addWidget(lbl_file)
        lay.addLayout(row2)

        lay.addSpacing(10)
        hint = QLabel(
            "正式版默认隐藏 Debug 页签：在配置文件 %s 中加入 \"show_debug\": true "
            "后重新启动程序即可打开。" % (LOG_DIR / "ui.json"))
        hint.setObjectName("note")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.setContentsMargins(16, 16, 16, 12)
        return panel

    def _result_panel(self) -> QWidget:
        """识别记录：后台加密保存，这里按需搜索 / 查看 / 导出 / 删除。"""
        panel, lay = self._panel()
        head, _title = self._panel_header("识别记录")
        self.lbl_live = QLabel(
            "加密保存在本机 · 记录功能已开启" if self._transcript_enabled
            else "加密保存在本机 · 记录功能已关闭")
        self.lbl_live.setObjectName("note")
        head.addWidget(self.lbl_live, 0, Qt.AlignVCenter)
        lay.addLayout(head)

        self.chk_recording = self._mk_switch(self._transcript_enabled)
        self.chk_recording.setToolTip(
            "默认关闭；开启后才把识别结果加密保存在本机，界面仍不实时展示")
        self.chk_recording.toggled.connect(self._on_transcript_toggled)
        lay.addWidget(self._set_cell(
            "保存识别记录", "默认关闭；开启后识别结果仅在后台加密保存，可搜索/导出/删除",
            self.chk_recording, line=False, pad=(0, 0, 0, 6)))

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.ed_rec_search = QLineEdit()
        self.ed_rec_search.setPlaceholderText("搜索识别记录（内容 / 引擎 / 注入方式）")
        self.ed_rec_search.setClearButtonEnabled(True)
        self.ed_rec_search.textChanged.connect(self._on_rec_search_changed)
        tools.addWidget(self.ed_rec_search, 1)

        btn_refresh = self._btn("刷新", "btnSm")
        btn_refresh.setToolTip("重新读取并解密本机识别记录")
        btn_refresh.clicked.connect(self._refresh_transcript_view)
        tools.addWidget(btn_refresh)

        btn_export = self._btn("导出", "btnSm")
        btn_export.setToolTip("把当前筛选结果导出为文本文件")
        btn_export.clicked.connect(self._export_transcripts)
        tools.addWidget(btn_export)

        btn_del = self._btn("删除所选", "btnSm")
        btn_del.clicked.connect(self._delete_selected_transcripts)
        tools.addWidget(btn_del)

        btn_clear = self._btn("清空", "btnSm")
        btn_clear.clicked.connect(self._clear_transcripts)
        tools.addWidget(btn_clear)
        lay.addLayout(tools)
        lay.addSpacing(8)

        self.tbl_transcripts = QTableWidget(0, 4)
        self.tbl_transcripts.setHorizontalHeaderLabels(
            ["时间", "引擎", "方式", "识别内容"])
        self.tbl_transcripts.verticalHeader().setVisible(False)
        self.tbl_transcripts.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_transcripts.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tbl_transcripts.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_transcripts.setMinimumHeight(170)
        self.tbl_transcripts.setMaximumHeight(320)
        header = self.tbl_transcripts.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.tbl_transcripts.setColumnWidth(0, 136)
        self.tbl_transcripts.setColumnWidth(1, 112)
        self.tbl_transcripts.setColumnWidth(2, 82)
        self.tbl_transcripts.cellDoubleClicked.connect(self._show_transcript_row)
        lay.addWidget(self.tbl_transcripts)

        self.lbl_rec_footer = QLabel("共 0 条 · 双击查看完整内容 · 识别结果不会实时显示")
        self.lbl_rec_footer.setObjectName("note")
        lay.addSpacing(6)
        lay.addWidget(self.lbl_rec_footer)
        return panel

    # ------------------------------------------------------------ 识别记录操作
    @staticmethod
    def _transcript_store():
        from .transcripts import get_store
        return get_store()

    def _on_rec_search_changed(self, _text: str) -> None:
        self._refresh_transcript_view()

    def _on_transcript_toggled(self, checked: bool) -> None:
        self._transcript_enabled = bool(checked)
        rt = self.runtime
        if rt is not None:
            try:
                rt.record_transcripts = self._transcript_enabled
            except Exception:
                pass
        self._save_prefs()
        if hasattr(self, "lbl_live"):
            self.lbl_live.setText(
                "加密保存在本机 · 记录功能已开启" if self._transcript_enabled
                else "加密保存在本机 · 记录功能已关闭")
        self._refresh_transcript_view()
        self._append_log("识别记录保存已%s" % (
            "开启" if self._transcript_enabled else "关闭"))

    def _refresh_transcript_view(self, *_args) -> None:
        if not hasattr(self, "tbl_transcripts"):
            return
        keyword = self.ed_rec_search.text().strip() if hasattr(
            self, "ed_rec_search") else ""
        try:
            store = self._transcript_store()
            rows = store.search(keyword) if keyword else store.load()
            total = len(store.load())
        except Exception:
            rows, total = [], 0
        rows = list(reversed(rows))
        shown = rows[:500]
        self._rec_rows = shown
        self.tbl_transcripts.setRowCount(len(shown))
        for r, row in enumerate(shown):
            try:
                ts = time.strftime("%Y-%m-%d %H:%M:%S",
                                   time.localtime(float(row.get("ts") or 0)))
            except Exception:
                ts = ""
            values = [ts, str(row.get("engine") or "—"),
                      str(row.get("how") or "—"), str(row.get("text") or "")]
            for c, val in enumerate(values):
                item = QTableWidgetItem(val)
                if c == 3:
                    item.setToolTip(val)
                self.tbl_transcripts.setItem(r, c, item)
        if hasattr(self, "lbl_rec_footer"):
            state = ("保存已开启" if self._transcript_enabled
                     else "保存已关闭 · 不再记录新识别结果")
            self.lbl_rec_footer.setText(
                "显示 %d / 共 %d 条 · %s · 双击查看完整内容 · 不实时显示"
                % (len(shown), total, state))
        if hasattr(self, "lbl_live"):
            self.lbl_live.setText("加密保存在本机 · 共 %d 条" % total)

    def _show_transcript_row(self, row_index: int, _col: int = 0) -> None:
        if row_index < 0 or row_index >= len(self._rec_rows):
            return
        row = self._rec_rows[row_index]
        dlg = _FramelessDialog(self)
        dlg.setWindowTitle("识别记录详情")
        dlg.resize(560, 300)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        _title = QLabel("识别记录详情")
        _title.setObjectName("dlgTitle")
        lay.addWidget(_title)
        try:
            ts = time.strftime("%Y-%m-%d %H:%M:%S",
                               time.localtime(float(row.get("ts") or 0)))
        except Exception:
            ts = ""
        meta = QLabel("%s · %s · %s" % (
            ts, row.get("engine") or "—", row.get("how") or "—"))
        meta.setObjectName("note")
        lay.addWidget(meta)
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText(str(row.get("text") or ""))
        lay.addWidget(view, 1)
        self_line = QFrame(dlg)
        self_line.setObjectName("dlgLine")
        self_line.setFixedHeight(1)
        lay.addWidget(self_line)
        row_btns = QHBoxLayout()
        btn_copy = self._btn("复制", "btnSm")
        btn_copy.clicked.connect(
            lambda: QApplication.clipboard().setText(str(row.get("text") or "")))
        row_btns.addWidget(btn_copy)
        row_btns.addStretch(1)
        btn_close = self._btn("关闭", "btnSm")
        btn_close.clicked.connect(dlg.accept)
        row_btns.addWidget(btn_close)
        lay.addLayout(row_btns)
        dlg.exec_()

    def _selected_transcript_ids(self) -> list[str]:
        if not hasattr(self, "tbl_transcripts"):
            return []
        rows = self.tbl_transcripts.selectionModel().selectedRows()
        ids: list[str] = []
        for index in rows:
            r = index.row()
            if 0 <= r < len(self._rec_rows):
                ids.append(str(self._rec_rows[r].get("id") or ""))
        return [i for i in ids if i]

    def _delete_selected_transcripts(self) -> None:
        ids = self._selected_transcript_ids()
        if not ids:
            QMessageBox.information(self, "删除识别记录", "请先在表格中选中要删除的记录。")
            return
        if QMessageBox.question(
                self, "删除识别记录",
                "确定删除选中的 %d 条识别记录吗？此操作不可恢复。" % len(ids)
        ) != QMessageBox.Yes:
            return
        try:
            removed = self._transcript_store().delete(ids)
        except Exception as exc:
            QMessageBox.warning(self, "删除失败", repr(exc))
            return
        self._refresh_transcript_view()
        self._append_log("已删除 %d 条识别记录" % removed)

    def _clear_transcripts(self) -> None:
        try:
            total = len(self._transcript_store().load())
        except Exception:
            total = 0
        if total == 0:
            return
        if QMessageBox.question(
                self, "清空识别记录",
                "确定清空全部 %d 条加密识别记录吗？此操作不可恢复。" % total
        ) != QMessageBox.Yes:
            return
        try:
            removed = self._transcript_store().clear()
        except Exception as exc:
            QMessageBox.warning(self, "清空失败", repr(exc))
            return
        self._refresh_transcript_view()
        self._append_log("已清空 %d 条识别记录" % removed)

    def _export_transcripts(self) -> None:
        keyword = self.ed_rec_search.text().strip() if hasattr(
            self, "ed_rec_search") else ""
        try:
            store = self._transcript_store()
            rows = store.search(keyword) if keyword else store.load()
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", repr(exc))
            return
        if not rows:
            QMessageBox.information(self, "导出识别记录", "当前没有可导出的记录。")
            return
        default = "szvoxtap-transcripts-%s.txt" % time.strftime("%Y%m%d-%H%M%S")
        path, _ = QFileDialog.getSaveFileName(
            self, "导出识别记录", default, "文本文件 (*.txt)")
        if not path:
            return
        try:
            text = store.export_text(rows)
            if keyword:
                text = "筛选关键字：%s\n%s" % (keyword, text)
            Path(path).write_text(text, encoding="utf-8")
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", "写入文件出错：\n%r" % exc)
            return
        self._append_log("识别记录已导出（%d 条，明文，请妥善保管）" % len(rows))
        QMessageBox.information(
            self, "导出识别记录",
            "已导出 %d 条记录（明文文本，请妥善保管）。" % len(rows))

    # ------------------------------------------------------------ 页面 4：日志
    def _log_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 26)
        lay.setSpacing(0)

        panel = QFrame()
        panel.setObjectName("panel")
        c = QVBoxLayout(panel)
        c.setContentsMargins(16, 0, 16, 16)
        c.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(0, 13, 0, 9)
        head.setSpacing(10)
        cap = QLabel("日志")
        cap.setObjectName("panelTitle")
        head.addWidget(cap, 0, Qt.AlignVCenter)
        self.lbl_log_state = QLabel(
            "日志记录已开启" if self._log_enabled else "日志记录已关闭")
        self.lbl_log_state.setObjectName("note")
        head.addWidget(self.lbl_log_state, 0, Qt.AlignVCenter)
        head.addStretch(1)
        self.chk_log_enabled = self._mk_switch(self._log_enabled)
        self.chk_log_enabled.setToolTip(
            "默认关闭；打开后才记录日志到缓冲与本地文件")
        self.chk_log_enabled.toggled.connect(self._on_log_enabled_toggled)
        head.addWidget(self.chk_log_enabled, 0, Qt.AlignVCenter)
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

        self.cb_log_level_filter = QComboBox()
        self.cb_log_level_filter.addItem("全部等级", "")
        for label, key in LOG_LEVEL_OPTIONS:
            short = "DEBUG" if key == "DEBUG" else key
            self.cb_log_level_filter.addItem(short, key)
        self.cb_log_level_filter.setFixedWidth(100)
        self.cb_log_level_filter.setToolTip("按日志等级筛选（Debug 页可设置记录等级）")
        self.cb_log_level_filter.currentIndexChanged.connect(self._refresh_log_view)
        tools.addWidget(self.cb_log_level_filter)

        self.cb_log_count = QComboBox()
        for count in LOG_COUNTS:
            self.cb_log_count.addItem("%d 条" % count, count)
        self.cb_log_count.setFixedWidth(92)
        self.cb_log_count.setToolTip("日志视图最多显示的条数")
        self.cb_log_count.currentIndexChanged.connect(self._refresh_log_view)
        tools.addWidget(self.cb_log_count)
        tools.addStretch(1)

        btn_refresh = self._btn("刷新", "btnSm")
        btn_refresh.setToolTip("本页不实时刷新；点此读取最新日志")
        btn_refresh.clicked.connect(lambda: self._refresh_log_view())
        tools.addWidget(btn_refresh)

        btn_clear = self._btn("清空", "btnSm")
        btn_clear.clicked.connect(self._clear_log)
        tools.addWidget(btn_clear)

        btn_export = self._btn("导出", "btnSm")
        btn_export.clicked.connect(lambda: self._export_log(debug=False))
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

        # ---------------- 日志管理已移到「设置 → Debug」；这里只做提示
        sep = QFrame()
        sep.setObjectName("cellLine")
        sep.setFixedHeight(1)
        c.addSpacing(12)
        c.addWidget(sep)

        self.hint_log = QLabel(
            "日志在后台写入文件，本页不实时刷新（进入本页或点「刷新」时读取）。"
            "诊断日志开关、日志等级、保留期清理与 Debug 导出在「设置 → Debug」中管理。")
        self.hint_log.setObjectName("note")
        self.hint_log.setWordWrap(True)
        c.addSpacing(10)
        c.addWidget(self.hint_log)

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
        for link in getattr(self, "_side_links", []):
            link.set_theme(self._theme)
        for btn in getattr(self, "_win_buttons", []):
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
        data["minimizeTo"] = (self.choice_min.value()
                              if hasattr(self, "choice_min") else "")
        if data["minimizeTo"] not in ("taskbar", "tray"):
            data["minimizeTo"] = getattr(self, "_minimize_mode", "tray")
        data["minimizeTrayDefault"] = True
        data.pop("hide", None)
        chk_diag = getattr(self, "chk_diag", None)
        if chk_diag is not None:
            data["diag"] = bool(chk_diag.isChecked())
        chk_debug = getattr(self, "chk_debug", None)
        if chk_debug is not None:
            data["debug"] = bool(chk_debug.isChecked())
        data["channel"] = (self._channel()
                           if hasattr(self, "seg_channel") else "lan")
        data["edgeDetect"] = bool(getattr(self, "chk_edge", None)
                                  and self.chk_edge.isChecked())
        if hasattr(self, "cb_engine"):
            data["engine"] = self.cb_engine.currentData() or "doubao_sdk"
        if hasattr(self, "cb_lang"):
            data["lang"] = self.cb_lang.currentData() or "mix"
        data["langMigrated"] = True
        data["engineDefaultLocal"] = True
        if hasattr(self, "cb_inject_mode"):
            data["injectMode"] = self.cb_inject_mode.currentData() or "type"
        if hasattr(self, "cb_punctuation"):
            data["punctuation"] = self.cb_punctuation.currentData() or "keep_all"
        data["liveInject"] = bool(getattr(self, "chk_live_inject", None)
                                  and self.chk_live_inject.isChecked())
        data["smart"] = bool(getattr(self, "chk_smart", None)
                             and self.chk_smart.isChecked())
        if hasattr(self, "chk_hotwords"):
            data["hotwords"] = bool(self.chk_hotwords.isChecked())
        if hasattr(self, "cb_log_days"):
            try:
                data["logDays"] = int(self.cb_log_days.currentData() or 0)
            except (TypeError, ValueError):
                pass
        data["logEnabled"] = bool(getattr(self, "_log_enabled", False))
        data["transcriptEnabled"] = bool(getattr(
            self, "_transcript_enabled", False))
        data["logLevel"] = normalize_log_level(getattr(
            self, "_log_level_name", "INFO"))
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
        if hasattr(self, "link_dot"):
            self.link_dot.refresh_color()
            # 主题切换后用缓存的会话状态重刷文字色与色条
            self._apply_link_indicator(getattr(self, "_link_sessions", {}))
        if hasattr(self, "_pipeline_dots"):
            self._apply_pipeline(getattr(self, "_pipeline_state", {}))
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
        level = ""
        if hasattr(self, "cb_log_level_filter"):
            level = str(self.cb_log_level_filter.currentData() or "")
        lines = list(self._log_lines)
        if level:
            tag = "[%s]" % level
            lines = [line for line in lines if tag in line]
        if keyword:
            lines = [line for line in lines if keyword in line.lower()]
        return lines

    def _on_log_enabled_toggled(self, checked: bool) -> None:
        self._log_enabled = bool(checked)
        self._save_prefs()
        if hasattr(self, "lbl_log_state"):
            self.lbl_log_state.setText(
                "日志记录已开启" if self._log_enabled else "日志记录已关闭")
        if hasattr(self, "log_view"):
            self.log_view.setPlaceholderText(
                "" if self._log_enabled else "日志记录已关闭：打开开关后才记录新日志")
        if self._log_enabled:
            self._append_log("日志记录已开启（记录等级 %s）"
                             % self._effective_log_level(), level="INFO")
        self._refresh_log_view()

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
        if not self._log_enabled:
            text = "日志记录已关闭 · 打开「记录日志」开关后才开始记录"
        else:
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
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle("关于 szVoxTap")
        box.setText(
            "szVoxTap 电脑端 · %s\n\n"
            "手机遥控 / 按键映射 / 语音输入 / 飞鼠\n"
            "局域网 · USB · 蓝牙 HID" % display_version())
        box.setInformativeText("GitHub 仓库：%s" % GITHUB_URL)
        btn_github = box.addButton("打开 GitHub 仓库", QMessageBox.ActionRole)
        btn_close = box.addButton("关闭", QMessageBox.RejectRole)
        box.setDefaultButton(btn_close)
        box.exec_()
        if box.clickedButton() == btn_github:
            self._open_external_url(GITHUB_URL)

    def _open_external_url(self, url: str) -> None:
        ok = False
        try:
            ok = bool(QDesktopServices.openUrl(QUrl(url)))
        except Exception:
            ok = False
        if not ok:
            try:
                ok = bool(webbrowser.open(url))
            except Exception:
                ok = False
        if ok:
            self._append_log("已打开链接：%s" % url)
        else:
            QMessageBox.warning(
                self, "打开链接",
                "打开浏览器失败，请手动访问：\n%s" % url)

    def _open_bluetooth(self) -> None:
        try:
            subprocess.Popen(
                ["cmd", "/c", "start", "", "ms-settings:bluetooth"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **hidden_subprocess_kwargs(),
            )
            self._append_log("已打开系统蓝牙设置")
        except Exception as exc:
            QMessageBox.warning(self, "蓝牙设置", "打开系统设置失败：\n%r" % exc)

    def _choose_device(self) -> None:
        dlg = _TextPromptDialog(
            self, "选择设备",
            "把手机端的连接码粘贴到这里（szvoxtap://connect?...）：")
        if dlg.exec_() != QDialog.Accepted:
            return
        code = (dlg.edit.text() or "").strip()
        if not code:
            return
        self._append_log("收到连接码：%s" % self._elide(code, 60))
        QMessageBox.information(
            self, "选择设备",
            "把连接码粘贴到手机端「设置 → IP 直连」页面即可完成配对。")

    def _check_update(self) -> None:
        if getattr(self, "_update_thread", None) is not None:
            return
        self._append_log("正在检查更新…")
        thread = _UpdateCheckThread(updater.fetch_latest_release, self)
        thread.done.connect(self._on_update_checked)
        thread.finished.connect(thread.deleteLater)
        self._update_thread = thread
        thread.start()

    def _on_update_checked(self, release, error) -> None:
        self._update_thread = None
        if error is not None:
            self._append_log("检查更新失败：%s" % error)
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("检查更新")
            box.setText("检查更新失败")
            box.setInformativeText(str(error))
            btn_page = box.addButton("打开发布页", QMessageBox.ActionRole)
            btn_close = box.addButton("关闭", QMessageBox.RejectRole)
            box.setDefaultButton(btn_close)
            box.exec_()
            if box.clickedButton() == btn_page:
                self._open_external_url(updater.RELEASES_PAGE)
            return
        if not updater.is_newer(release.tag_name, APP_VERSION):
            self._append_log("检查更新：已是最新版本 %s（远端 %s）"
                             % (display_version(), release.tag_name))
            QMessageBox.information(
                self, "检查更新",
                "当前已是最新版本 %s\n\n远端最新：%s"
                % (display_version(), release.tag_name))
            return
        asset = updater.select_windows_asset(release)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle("发现新版本")
        box.setText("发现新版本 %s" % release.tag_name)
        info = ["当前版本：%s" % display_version()]
        if asset is not None:
            size_mb = asset.size / 1048576.0
            info.append("更新包：%s%s" % (
                asset.name, ("（%.1f MB）" % size_mb) if size_mb else ""))
        else:
            info.append("该 Release 未附带 Windows 更新包，可打开发布页手动下载")
        notes = (release.notes or "").strip()
        if notes:
            info.append("")
            info.append(notes[:400] + ("…" if len(notes) > 400 else ""))
        box.setInformativeText("\n".join(info))
        btn_update = (box.addButton("下载并更新", QMessageBox.AcceptRole)
                      if asset is not None else None)
        btn_page = box.addButton("打开发布页", QMessageBox.ActionRole)
        btn_close = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(btn_update or btn_page)
        box.exec_()
        clicked = box.clickedButton()
        if clicked == btn_update and asset is not None:
            self._start_update(release, asset)
        elif clicked == btn_page:
            self._open_external_url(release.html_url or updater.RELEASES_PAGE)

    def _start_update(self, release, asset) -> None:
        safe_tag = re.sub(r"[^0-9A-Za-z._-]", "_", release.tag_name) or "latest"
        update_dir = config_dir() / "updates" / safe_tag
        progress = _FramelessProgressDialog(self)
        progress.setLabelText("正在下载更新…")
        progress.setRange(0, 100)
        progress.setWindowTitle("下载更新")
        progress.setWindowModality(Qt.WindowModal)
        progress.setCancelButton(None)
        progress.setMinimumDuration(0)
        progress.setValue(0)
        self._append_log("开始下载更新 %s（%s）" % (release.tag_name, asset.name))
        thread = _UpdateDownloadThread(asset, update_dir, self)
        thread.progress.connect(
            lambda got, total, p=progress, a=asset:
                self._on_update_progress(p, got, total, a))
        thread.done.connect(
            lambda exe, err, p=progress, r=release:
                self._on_update_downloaded(p, r, exe, err))
        thread.finished.connect(thread.deleteLater)
        self._update_download_thread = thread
        thread.start()

    def _on_update_progress(self, dialog, got: int, total: int, asset) -> None:
        if total <= 0:
            total = asset.size
        if total > 0:
            percent = min(100, int(got * 100 / total))
            dialog.setLabelText("正在下载更新… %d%%（%.1f / %.1f MB）" % (
                percent, got / 1048576.0, total / 1048576.0))
            dialog.setValue(percent)
        else:
            dialog.setLabelText("正在下载更新… %.1f MB" % (got / 1048576.0))

    def _on_update_downloaded(self, dialog, release, exe, error) -> None:
        self._update_download_thread = None
        dialog.close()
        dialog.deleteLater()
        if error is not None:
            self._append_log("更新失败：%s" % error)
            QMessageBox.warning(self, "更新失败",
                                "下载或解压更新失败：\n%s" % error)
            return
        try:
            subprocess.Popen([str(exe)], cwd=str(Path(exe).parent), close_fds=True)
        except Exception as exc:
            self._append_log("启动新版本失败：%r" % exc)
            QMessageBox.warning(
                self, "更新失败",
                "新版本已下载到：\n%s\n但启动失败：\n%s\n\n可手动运行该文件。"
                % (exe, exc))
            return
        self._append_log("已下载并启动新版本 %s：%s，当前程序退出"
                         % (release.tag_name, exe))
        QApplication.quit()

    def _open_log_dir(self) -> None:
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(LOG_DIR))
            self._append_log("已打开日志目录：%s" % LOG_DIR)
        except Exception as exc:
            QMessageBox.warning(self, "打开日志位置", "打开目录失败：\n%r" % exc)

    def _open_data_dir(self) -> None:
        """打开 SzVoxTapData（上游引擎的设备标识、配置与每日日志）。"""
        try:
            target = data_dir()
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(str(target))
            self._append_log("已打开数据文件夹：%s" % target)
        except Exception as exc:
            QMessageBox.warning(self, "打开数据位置", "打开目录失败：\n%r" % exc)

    def _export_log(self, debug: bool = False) -> None:
        if isinstance(debug, bool) is False:  # 被 clicked(bool) 直接连接时兜底
            debug = False
        default = "szvoxtap-%s-%s.txt" % (
            "debug" if debug else "log", time.strftime("%Y%m%d-%H%M%S"))
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 Debug 日志" if debug else "导出日志", default,
            "文本文件 (*.txt)")
        if not path:
            return
        try:
            days = (int(self.cb_log_days.currentData() or 0)
                    if hasattr(self, "cb_log_days") else 0)
            lines = [
                "szVoxTap %s  导出时间 %s  调试模式=%s  通道=%s"
                % (display_version(), time.strftime("%Y-%m-%d %H:%M:%S"),
                   "开" if getattr(self, "_debug", False) else "关",
                   {"lan": "网络", "usb": "有线", "bt": "蓝牙"}.get(
                       self._channel(), self._channel())),
                "日志目录：%s  日志保留=%s" % (
                    LOG_DIR, ("%d 天" % days) if days > 0 else "永久"),
                "=" * 56,
                "[界面日志缓冲 %d 条]" % len(self._log_lines),
            ]
            lines.extend(self._log_lines)
            for fname in LOG_FILE_NAMES:
                path_obj = LOG_DIR / fname
                if path_obj.is_file():
                    try:
                        extra = path_obj.read_text(encoding="utf-8",
                                                   errors="replace")
                        if extra.strip():
                            lines.extend(["-" * 56, "[文件 %s]" % path_obj,
                                          extra.rstrip()])
                    except OSError:
                        pass
            # Debug 导出附带配置文件（便于排查手机按键/参数下发问题）；
            # 其中的 token / API Key 会打码，避免导出文件泄露凭据。
            from .logstore import redact_secrets
            for cfg_name in ("ui.json", "keymap.json", "engines.json"):
                cfg_path = LOG_DIR / cfg_name
                if cfg_path.is_file():
                    try:
                        text = cfg_path.read_text(encoding="utf-8",
                                                  errors="replace").strip()
                        if text:
                            lines.extend(["-" * 56,
                                          "[配置 %s]" % cfg_path,
                                          redact_secrets(text)])
                    except OSError:
                        pass
            Path(path).write_text("\n".join(lines), encoding="utf-8")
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
    @staticmethod
    def _infer_log_level(msg: str) -> str:
        text = str(msg or "")
        lower = text.lower()
        if any(k in lower for k in ("traceback", "exception", "错误", "异常",
                                    "failed", "failure")):
            return "ERROR" if ("错误" in text or "exception" in lower
                               or "traceback" in lower) else "WARN"
        if any(k in text for k in ("失败", "警告", "未找到", "无法", "超时")) or "warn" in lower:
            return "WARN"
        return "INFO"

    def _append_log(self, msg: str, level: str | None = None) -> None:
        # 操作反馈（侧栏 tooltip）始终更新；日志缓冲/文件受「记录日志」开关控制
        self._status(msg)
        if not self._log_enabled:
            return
        lvl = normalize_log_level(level) if level else self._infer_log_level(msg)
        if LOG_LEVEL_WEIGHT.get(lvl, 20) < self._effective_log_weight():
            return
        line = "%s  [%s] %s" % (time.strftime("%H:%M:%S"), lvl, msg)
        self._log_lines.append(line)
        if len(self._log_lines) > LOG_LIMIT:
            del self._log_lines[: len(self._log_lines) - LOG_LIMIT]
        self._write_log_file(line)
        chk_diag = getattr(self, "chk_diag", None)
        if chk_diag is not None and chk_diag.isChecked():
            self._write_diag(line)
        # 日志页不做实时刷新（避免每条日志都重绘文本消耗性能），
        # 进入日志页或手动点「刷新」时再读取。

    def _write_log_file(self, line: str) -> None:
        """界面日志同步落到 voxtap.log（超过 2MB 轮转为 voxtap.log.1）。"""
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            path = LOG_DIR / "voxtap.log"
            try:
                if path.exists() and path.stat().st_size > 2 * 1024 * 1024:
                    old = LOG_DIR / "voxtap.log.1"
                    if old.exists():
                        old.unlink()
                    path.rename(old)
            except OSError:
                pass
            with path.open("a", encoding="utf-8") as fh:
                fh.write("%s %s\n" % (time.strftime("%Y-%m-%d"), line))
        except Exception:
            pass

    def _write_diag(self, line: str) -> None:
        """「诊断日志」开关打开时把同一份日志落到用户配置目录的 diag.log。"""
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

    @staticmethod
    def _clear_runtime_callbacks(rt) -> None:
        for attr in ("on_log", "on_status", "on_stats", "on_text", "on_partial",
                     "on_input", "on_debug"):
            try:
                setattr(rt, attr, None)
            except Exception:
                pass

    def _start(self) -> None:
        if self._closing or self.runtime is not None:
            return
        channel = self._channel()
        channel_label = {"lan": "网络", "usb": "有线",
                         "bt": "蓝牙"}.get(channel, "网络")
        rt = ServerRuntime(port=self.sp_port.value(),
                           engine=self.cb_engine.currentData(),
                           inject=self.chk_inject.isChecked(),
                           channel=channel,
                           lang=(self.cb_lang.currentData()
                                 if hasattr(self, "cb_lang") else "mix"),
                           inject_mode=(self.cb_inject_mode.currentData()
                                        if hasattr(self, "cb_inject_mode")
                                        else "type"),
                           record_transcripts=getattr(
                               self, "_transcript_enabled", False),
                           hotwords_path=self._hotwords_path(),
                           punctuation=(self.cb_punctuation.currentData()
                                        if hasattr(self, "cb_punctuation")
                                        else "keep_all"),
                           smart=bool(getattr(self, "chk_smart", None)
                                      and self.chk_smart.isChecked()),
                           live_inject=bool(
                               getattr(self, "chk_live_inject", None)
                               and self.chk_live_inject.isChecked()))
        rt.on_log = self.bridge.log.emit

        def push_status(snap, _rt=rt):
            # 带运行时标识：旧实例延迟送达的状态不能覆盖/关停新实例
            try:
                data = dict(snap)
                data["_rid"] = id(_rt)
                self.bridge.status.emit(data)
            except Exception:
                pass

        rt.on_status = push_status
        rt.on_stats = self.bridge.stats.emit
        rt.on_text = self.bridge.text.emit
        rt.on_partial = self.bridge.partial.emit
        rt.on_input = self.bridge.input.emit
        rt.on_debug = self.bridge.phone_debug.emit
        self.runtime = rt
        self._start_ts = None
        self.lbl_state.setText("启动中…")
        self.lbl_state.setToolTip("")
        self.btn_start.setText("启动中…")
        self.btn_start.setEnabled(False)
        if hasattr(self, "btn_service"):
            self.btn_service.setEnabled(False)
        QApplication.processEvents()

        rt.start_thread()
        if rt.error or not rt.listening:
            err = rt.error or "服务启动超时（端口可能被占用）"
            self._append_log("服务启动失败：%s" % err)
            self._clear_runtime_callbacks(rt)
            try:
                rt.stop_and_wait(1.0)
            except Exception:
                pass
            self.runtime = None
            self.btn_start.setEnabled(True)
            self.btn_start.setText("启动服务")
            self.btn_start.setObjectName("btnPrimary")
            _repolish(self.btn_start)
            if hasattr(self, "btn_service"):
                self.btn_service.setEnabled(True)
                self.btn_service.setText("启动服务")
            self._set_offline()
            self.lbl_state.setText("启动失败")
            self.lbl_state.setToolTip(err)
            self._paint_dot(self.dot_run, "#F87171")
            return

        self._start_ts = time.time()
        self.btn_start.setEnabled(True)
        self.btn_start.setText("停止服务")
        self.btn_start.setObjectName("btnDanger")
        _repolish(self.btn_start)
        self.sp_port.setEnabled(True)   # 端口随时可改，改完自动重绑
        # 运行中也允许切换引擎 / 自动输入：_apply_engine 与 _on_inject_toggled
        # 会实时写进 runtime，下一次识别即生效（之前这里禁用下拉框又没做
        # 置灰样式，导致下拉框看起来能点、实际点不开）。
        if hasattr(self, "btn_service"):
            self.btn_service.setEnabled(True)
            self.btn_service.setText("关闭服务")
        if channel == "bt":
            # serve() 固定以网络通道启动（启动不触碰蓝牙）；只有用户显式选择/
            # 启动蓝牙页面时，才在启动完成后手动切到蓝牙并执行一次限时扫描。
            rt.set_channel("bt")
            self._append_log("启动固定使用网络通道；按当前选择进入蓝牙（仅单次扫描）")
        self._append_log("遥控器服务已启动（当前通道：%s）" % channel_label)
        self._refresh_channel_view()

    def _stop(self) -> None:
        rt = self.runtime
        self.runtime = None
        if rt is not None:
            self._clear_runtime_callbacks(rt)
            try:
                rt.stop_and_wait(3.0)
            except Exception:
                pass
            self._append_log("遥控器服务已停止")
        self.btn_start.setEnabled(True)
        self.btn_start.setText("启动服务")
        self.btn_start.setObjectName("btnPrimary")
        _repolish(self.btn_start)
        self.sp_port.setEnabled(True)
        if hasattr(self, "btn_service"):
            self.btn_service.setEnabled(True)
            self.btn_service.setText("启动服务")
        self._set_offline()

    def _restart_runtime(self) -> None:
        self._status("正在重新启动遥控器服务…")
        rt = self.runtime
        self.runtime = None
        if rt is not None:
            self._clear_runtime_callbacks(rt)
            try:
                rt.stop_and_wait(3.0)
            except Exception:
                pass
        self._set_offline()
        QTimer.singleShot(400, self._start)

    def _set_offline(self) -> None:
        self._start_ts = None
        if hasattr(self, "lbl_uptime"):
            self.lbl_uptime.setText("00:00")
        if hasattr(self, "lbl_state"):
            self.lbl_state.setText("未启动")
            self.lbl_state.setToolTip("")
        if hasattr(self, "lbl_peer"):
            self.lbl_peer.setText("—")
            self.lbl_peer.setStyleSheet("color:%s;" % self.c("ink3"))
        if hasattr(self, "dot_srv"):
            self._paint_dot(self.dot_srv, "#F87171")
        if hasattr(self, "dot_key"):
            self._paint_dot(self.dot_key, self.c("ink4"))
        if hasattr(self, "dot_run"):
            self._paint_dot(self.dot_run, self.c("ink4"))
        self._last_code = ""
        self._last_usb_code = ""
        if hasattr(self, "lbl_usb_state"):
            self.lbl_usb_state.setText("未启动服务")
            self.lbl_usb_state.setToolTip("")
        if hasattr(self, "lbl_usb_devices"):
            self.lbl_usb_devices.setText("—")
        if hasattr(self, "lbl_usb_channel"):
            self.lbl_usb_channel.setText("—")
        if hasattr(self, "lbl_bt_adapter"):
            self.lbl_bt_adapter.setText("未启动服务")
        if hasattr(self, "lbl_bt_state"):
            self.lbl_bt_state.setText("—")
            self.lbl_bt_state.setToolTip("")
        if hasattr(self, "lbl_bt_peer"):
            self.lbl_bt_peer.setText("—")
        if hasattr(self, "ed_code"):
            self.ed_code.setPlainText("")
            self.ed_code.setPlaceholderText("启动服务后生成连接码")
        if hasattr(self, "lbl_qr"):
            self.lbl_qr.setPixmap(QPixmap())
            self.lbl_qr.setText("启动后显示二维码")
            self._style_qr()
        if hasattr(self, "seg_channel"):
            self._refresh_channel_view()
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
        if not hasattr(self, "lbl_dev_title"):
            return
        # 未接入设备时标题为产品名；接入后由 _sync_devices 换成
        # 大标题=设备型号、下方小字=「szVoxTap 手机端」+ 状态
        self.lbl_dev_title.setText("szVoxTap 手机端")
        self.lbl_dev_title.setToolTip("szVoxTap 手机端")
        self.lbl_dev_hint.setText(
            "已直连，可直接遥控与语音输入" if connected
            else "等待手机通过二维码或连接码接入")

    def _apply_engine(self, _index: int) -> None:
        engine = self.cb_engine.currentData()
        if self.runtime is not None:
            self.runtime.engine = engine
        self._save_prefs()
        self._append_log("语音引擎已切换：%s" % self.cb_engine.currentText())

    def _on_inject_toggled(self, checked: bool) -> None:
        """运行中切换「自动输入」也立即生效，不需要先停止服务。"""
        if self.runtime is not None:
            self.runtime.inject = bool(checked)
        self._save_prefs()
        self._append_log("自动输入已%s" % ("开启" if checked else "关闭"))

    # ------------------------------------------------------------ 连接码 / 通道信息
    def _channel(self) -> str:
        if not hasattr(self, "seg_channel"):
            return "lan"
        value = self.seg_channel.value() or "lan"
        return value if value in ("lan", "usb", "bt") else "lan"

    def _current_code(self) -> str:
        rt = self.runtime
        if rt is None:
            return ""
        channel = self._channel()
        if channel == "bt":
            return ""  # 蓝牙走系统配对 / 自动扫描，没有连接码
        if channel == "lan":
            return self._code_for_ip(rt.connection_code or "")
        return rt.usb_code or ""

    def _apply_channel_view(self) -> None:
        """按当前通道显示对应信息区：网络=二维码+网络参数，有线=数据线信息，蓝牙=蓝牙信息。"""
        if not hasattr(self, "seg_channel"):
            return
        ch = self._channel()
        if hasattr(self, "qr_col"):
            self.qr_col.setVisible(ch == "lan")
        for name, visible in (
            ("rows_lan", ch == "lan"),
            ("rows_usb", ch == "usb"),
            ("rows_bt", ch == "bt"),
            ("code_row_wrap", ch in ("lan", "usb")),
        ):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setVisible(visible)
        self._refresh_channel_view()

    def _refresh_channel_view(self) -> None:
        """刷新当前通道的连接信息（本地/运行中两种状态）。"""
        if not hasattr(self, "seg_channel"):
            return
        ch = self._channel()
        rt = self.runtime
        if ch == "lan":
            self._refresh_lan_view(rt)
        elif ch == "usb":
            self._refresh_usb_view(rt)
        else:
            self._refresh_bt_view(rt)

    def _refresh_lan_view(self, rt) -> None:
        if hasattr(self, "lbl_pin"):
            if rt is None:
                if self.lbl_pin.text() != "676036":
                    self.lbl_pin.setText("676036")
            else:
                pin = rt.pair_pin or "—"
                if self.lbl_pin.text() != str(pin):
                    self.lbl_pin.setText(str(pin))
                if rt.pair_url:
                    self.lbl_pin.setToolTip(
                        "配对页：%s\n浏览器打开时需输入 PIN；App 扫码无需"
                        % rt.pair_url)
        if not hasattr(self, "ed_code"):
            return
        if rt is None:
            preview = self._preview_addr()
            if getattr(self, "_last_code", "") != preview:
                self._last_code = preview
                self.ed_code.setPlainText(preview)
                self.ed_code.setPlaceholderText("启动服务后生成连接码")
                self._set_qr(preview)
            return
        code = self._code_for_ip(rt.connection_code or "")
        if code and getattr(self, "_last_code", "") != code:
            self._last_code = code
            self.ed_code.setPlainText(code)
            self._set_qr(code)
        elif not code and getattr(self, "_last_code", ""):
            self._last_code = ""
            self.ed_code.setPlainText("")
            self.lbl_qr.setPixmap(QPixmap())
            self.lbl_qr.setText("启动后显示二维码")
            self._style_qr()

    def _refresh_usb_view(self, rt) -> None:
        if not hasattr(self, "lbl_usb_state"):
            return
        if rt is None:
            self.lbl_usb_state.setText("未启动服务")
            self.lbl_usb_devices.setText("—")
            self.lbl_usb_channel.setText("—")
            self.lbl_usb_state.setToolTip("")
            if hasattr(self, "ed_code"):
                self.ed_code.setPlainText("")
                self.ed_code.setPlaceholderText("启动服务后自动检测数据线")
            return
        devices = getattr(rt, "usb_devices", None) or []
        names: list[str] = []
        for d in devices:
            label = d.get("model") or d.get("serial") or "手机"
            st = d.get("state") or ""
            names.append("%s(%s)" % (label, st) if st and st != "device" else label)
        self.lbl_usb_devices.setText("、".join(names) if names else "—")
        state = getattr(rt, "usb_state", "idle")
        if state == "connected":
            self.lbl_usb_state.setText("已连接（数据线）")
            self.lbl_usb_channel.setText("adb reverse 已建立 · 断线自动重连")
        elif state == "no_adb":
            self.lbl_usb_state.setText("缺少 adb")
            self.lbl_usb_channel.setText("—")
        elif state == "no_device":
            self.lbl_usb_state.setText("未检测到手机")
            self.lbl_usb_channel.setText("等待数据线连接…")
        else:
            self.lbl_usb_state.setText("检测中…")
            self.lbl_usb_channel.setText("—")
        self.lbl_usb_state.setToolTip(getattr(rt, "usb_error", "") or "")
        code = getattr(rt, "usb_code", "") or ""
        if hasattr(self, "ed_code"):
            if getattr(self, "_last_usb_code", "") != code:
                self._last_usb_code = code
                self.ed_code.setPlainText(code)
            self.ed_code.setPlaceholderText("连接数据线后自动生成 USB 连接码")

    def _refresh_bt_view(self, rt) -> None:
        if not hasattr(self, "lbl_bt_adapter"):
            return
        if rt is None:
            self.lbl_bt_adapter.setText("未启动服务")
            self.lbl_bt_state.setText("—")
            self.lbl_bt_peer.setText("—")
            self.lbl_bt_state.setToolTip("")
            if hasattr(self, "btn_bt_scan"):
                self.btn_bt_scan.setEnabled(False)
                self.btn_bt_scan.setText("扫描并连接")
            return
        self.lbl_bt_adapter.setText(
            "可用（Windows 蓝牙）" if getattr(rt, "ble_enabled", True) else "不可用")
        state = getattr(rt, "ble_state", "idle")
        err = getattr(rt, "ble_error", "") or ""
        peer = getattr(rt, "ble_peer", "") or ""
        text = {
            "scanning": "正在扫描（仅本次，最多 %.0f 秒）" % ServerRuntime.BLE_SCAN_TIMEOUT,
            "connecting": "正在连接（仅尝试一次）…",
            "connected": "已连接（断开后不自动重连）",
            "not_found": "未发现手机，已停止扫描",
            "disconnected": "连接已断开，已停止",
            "error": "失败，已停止（可手动重试）",
            "disabled": "不可用",
            "idle": "未扫描（点击「扫描并连接」）",
        }.get(state, state)
        self.lbl_bt_state.setText(text)
        self.lbl_bt_state.setToolTip(err)
        self.lbl_bt_peer.setText(peer if peer else ("—" if not err else err))
        if hasattr(self, "btn_bt_scan"):
            busy = state in ("scanning", "connecting", "connected")
            self.btn_bt_scan.setEnabled(not busy)
            self.btn_bt_scan.setText(
                "扫描中…" if state == "scanning" else
                ("连接中…" if state == "connecting" else
                 ("已连接" if state == "connected" else "扫描并连接")))

    def _retry_ble(self) -> None:
        """用户显式触发一次蓝牙单次扫描；不会后台循环。"""
        if self._closing:
            return
        if self.runtime is None:
            self._start()
            return
        if self._channel() != "bt":
            return
        if getattr(self.runtime, "ble_connected", False):
            return
        self.runtime.retry_ble()
        self._append_log("蓝牙：开始一次新的限时扫描（不会循环）")

    def _on_channel_changed(self, value: str) -> None:
        if value not in ("lan", "usb", "bt"):
            value = "lan"
        self._last_code = ""
        self._last_usb_code = ""
        # 持久化通道选择
        try:
            data = load_ui_config()
            data["channel"] = value
            save_ui_config(data)
            self._prefs = data
        except Exception:
            pass
        self._apply_channel_view()
        if self._closing:
            return
        label = {"lan": "网络", "usb": "有线", "bt": "蓝牙"}.get(value, "网络")
        if self.runtime is not None:
            self.runtime.set_channel(value)
            self._append_log("已切换连接通道：%s（自动启用对应服务）" % label)
            self._refresh_channel_view()
        else:
            self._append_log("已切换连接通道：%s，自动启动服务…" % label)
            self._start()

    def _refresh_codes(self) -> None:
        rt = self.runtime
        if rt is None:
            return
        self._refresh_channel_view()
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
        rid = snap.get("_rid")
        if rid is not None and (self.runtime is None
                                or rid != id(self.runtime)):
            return
        listening = bool(snap.get("listening"))
        if not listening:
            # 当前运行时意外退出（如服务循环结束）：同步回未启动状态，避免按钮卡在「停止服务」
            if self.runtime is not None:
                rt = self.runtime
                self.runtime = None
                self._clear_runtime_callbacks(rt)
                try:
                    rt.stop_and_wait(1.0)
                except Exception:
                    pass
                self.btn_start.setEnabled(True)
                self.btn_start.setText("启动服务")
                self.btn_start.setObjectName("btnPrimary")
                _repolish(self.btn_start)
                self.sp_port.setEnabled(True)
                if hasattr(self, "btn_service"):
                    self.btn_service.setEnabled(True)
                    self.btn_service.setText("启动服务")
                self._append_log("遥控器服务已停止")
            self._set_offline()
            err = snap.get("error") or ""
            if err:
                self.lbl_state.setText("启动失败")
                self.lbl_state.setToolTip(str(err))
                self._paint_dot(self.dot_run, "#F87171")
            return

        channel = self._channel()
        connected = bool(snap.get("connected")) or (
            channel == "bt" and bool(snap.get("ble")))
        if channel == "lan":
            self.lbl_state.setText(
                "监听中 · 局域网%s" % (" · UDP" if snap.get("udp") else ""))
        elif channel == "usb":
            usb_state = snap.get("usb_state") or (
                "connected" if snap.get("usb") else "no_device")
            self.lbl_state.setText({
                "connected": "有线已连接",
                "no_adb": "缺少 adb",
                "no_device": "等待数据线",
                "idle": "待启动",
            }.get(usb_state, usb_state))
        else:
            ble_state = snap.get("ble_state") or "idle"
            self.lbl_state.setText({
                "connected": "蓝牙已连接",
                "scanning": "蓝牙扫描中（单次）",
                "connecting": "蓝牙连接中",
                "not_found": "蓝牙未发现手机",
                "disconnected": "蓝牙已断开",
                "error": "蓝牙已停止",
                "disabled": "蓝牙不可用",
                "idle": "蓝牙待扫描",
            }.get(ble_state, ble_state))
        self.lbl_state.setToolTip(
            str(snap.get("ble_error") or snap.get("usb_error") or ""))
        self.lbl_peer.setText("手机已连接" if connected else "等待手机")
        self.lbl_peer.setStyleSheet(
            "color:%s;" % self.c("okText" if connected else "ink3"))
        self._paint_dot(self.dot_run, self.c("ok"))
        if hasattr(self, "dot_srv"):
            self._paint_dot(self.dot_srv, self.c("ok"))
        if hasattr(self, "dot_key"):
            self._paint_dot(self.dot_key, self.c("ok"))
        self._set_connected(connected)
        self._sync_devices(snap.get("devices") or [],
                           snap.get("input_sessions") or {})
        self._sync_device_security(snap)
        self._apply_pipeline(snap.get("voice_pipeline") or {})
        self._refresh_channel_view()

    def _sync_devices(self, devices: list[dict],
                      sessions: dict[str, dict] | None = None) -> None:
        """多设备：刷新徽标、设备名提示与两个设备下拉。

        设备标签同时显示当前输入模式 / 链路质量 / 指针暂停状态，
        手机端与电脑端读的是同一份 InputSession 状态。
        """
        sessions = sessions or {}
        self._devices = devices

        def mode_suffix(device_id: str) -> str:
            # 交互分层：主界面只保留输入模式；链路质量/暂停等细节
            # 全部下沉到底栏状态点与 Tooltip，不再用文字堆在主界面。
            s = sessions.get(device_id) or {}
            if not s:
                return ""
            mode = {
                "touchpad": "触控",
                "airmouse": "飞鼠",
                "off": "关闭",
            }.get(str(s.get("mode") or ""), str(s.get("mode") or ""))
            return " · %s" % mode

        if devices:
            enriched: list[dict] = []
            raw_names: list[str] = []
            suffixes: list[str] = []
            for d in devices:
                item = dict(d)
                raw = d.get("name") or (d.get("id") or "")[:6]
                suffix = mode_suffix(str(d.get("id") or ""))
                raw_names.append(str(raw))
                suffixes.append(suffix)
                item["name"] = "%s%s" % (raw, suffix)
                enriched.append(item)
            devices = enriched
        if devices:
            # 大标题显示设备型号（多台用顿号连接），下方小字显示产品名
            #「szVoxTap 手机端」+ 当前输入模式 / 链路质量 / 指针暂停状态
            names = "、".join(raw_names)
            self.lbl_dev_title.setText(names)
            self.lbl_dev_title.setToolTip(names)
            if len(raw_names) > 1:
                hint = "szVoxTap 手机端 · %d 台已接入" % len(raw_names)
            else:
                hint = "szVoxTap 手机端" + (suffixes[0] if suffixes else "")
            self.lbl_dev_hint.setText(hint)
            self.lbl_dev_hint.setToolTip(hint)
            self.lbl_dev_badge.setText(
                "已连接 %d 台" % len(devices) if len(devices) > 1
                else "已连接")
            self.lbl_peer.setText(
                "%d 台手机在线" % len(devices) if len(devices) > 1
                else "手机已连接")
        else:
            self.lbl_dev_title.setText("szVoxTap 手机端")
            self.lbl_dev_title.setToolTip("szVoxTap 手机端")
            self.lbl_dev_hint.setText("等待手机通过二维码或连接码接入")
            self.lbl_dev_hint.setToolTip("等待手机通过二维码或连接码接入")
            self.lbl_dev_badge.setText("未连接")

        self._fill_device_combo(getattr(self, "cb_air_device", None),
                                devices, keep_first=("默认配置（所有设备）", ""))
        self._fill_device_combo(getattr(self, "cb_device", None), devices,
                                keep_first=None)
        self._apply_link_indicator(sessions if devices else {})

    # ------------------------------------------------------------ 链路状态呈现
    def _link_state_of(self, sessions: dict) -> str:
        """多台设备取最差状态；暂停/断连优先级最高。"""
        if not sessions:
            return "offline"
        order = {"good": 0, "recovering": 1, "weak": 2, "severe": 3}
        worst = "good"
        for s in sessions.values():
            q = str(s.get("quality") or "good")
            if s.get("pointer_paused") and q in ("severe", "weak"):
                return "severe_off"
            if q in ("severe", "weak", "recovering"):
                if order.get(q, 0) > order.get(worst, 0):
                    worst = q
        return worst

    def _apply_link_indicator(self, sessions: dict) -> None:
        """把链路状态映射到圆点/文字/色条/Tooltip 四层。"""
        if not hasattr(self, "link_dot"):
            return
        self._link_sessions = dict(sessions)  # 缓存供主题切换重绘
        state = self._link_state_of(sessions)
        # offline 未连接：灰点、文字用中性色；其余走五态。
        dot_state = "good" if state == "offline" else state
        self.link_dot.set_state(dot_state)
        text_color = {
            "offline": "ink4", "good": "okText", "weak": "warnText",
            "severe": "warnText", "recovering": "warnText",
            "severe_off": "bad",
        }.get(state, "ink4")
        self.lbl_audio_flow.setStyleSheet(
            "color:%s;" % self.c(text_color))
        self._apply_edge_bar(state)
        self.link_dot.setToolTip(self._link_tooltip(state, sessions))
        self.lbl_audio_flow.setToolTip(self._link_tooltip(state, sessions))

    def _apply_edge_bar(self, state: str) -> None:
        if not hasattr(self, "edge_bar"):
            return
        if state == "offline":
            self.edge_bar.setFixedHeight(0)
            self.edge_bar.hide()
            return
        self.edge_bar.set_state(state, self.c)

    def _link_tooltip(self, state: str, sessions: dict) -> str:
        """分层 Tooltip：状态+恢复进度 / 语音流 / 操控流 / 原因 / 释放项。"""
        labels = {
            "offline": "未连接", "good": "正常", "weak": "弱网",
            "severe": "严重弱网", "recovering": "恢复确认中",
            "severe_off": "已暂停 / 断连",
        }
        lines = ["【链路状态】%s" % labels.get(state, state)]
        if state == "recovering":
            rec = next((s for s in sessions.values()
                        if s.get("recover_text")), None)
            if rec:
                lines.append("恢复进度：%s" % rec.get("recover_text"))
        lines.append("")
        for did, s in sorted(sessions.items()):
            short = str(did)[:8]
            lines.append("设备 %s · %s" % (
                short, {"touchpad": "触控", "airmouse": "飞鼠",
                        "off": "关闭"}.get(str(s.get("mode")),
                                           s.get("mode", ""))))
            # 语音流
            lines.append("  语音流：丢包 %s%% · RTT %sms" % (
                s.get("loss", 0), s.get("rtt", 0)))
            # 操控流
            stuck = "、".join(s.get("released") or []) or "无"
            lines.append("  操控流：抖动 %sms · 指针%s · 卡住：%s" % (
                s.get("jitter", 0),
                "暂停" if s.get("pointer_paused") else "正常", stuck))
            reason = s.get("pause_reason") or s.get("reason") or ""
            if reason:
                lines.append("  可能原因：%s" % reason)
        if sessions:
            released = sorted({x for s in sessions.values()
                               for x in (s.get("released") or [])})
            if released:
                lines.append("")
                lines.append("已自动释放：%s" % " / ".join(released))
        return "\n".join(lines)

    def _apply_pipeline(self, pipe: dict) -> None:
        """把 runtime 的语音管线计数映射到五段状态灯。"""
        if not hasattr(self, "_pipeline_dots") or not pipe:
            return
        self._pipeline_state = dict(pipe)
        sent_total = int(pipe.get("frames_sent") or 0)   # 手机端音频帧序号
        received = int(pipe.get("frames_received") or 0)  # 电脑侧已收帧
        injected = int(pipe.get("injected") or 0)
        active = {
            "capture": bool(pipe.get("audio_active")),
            "sent": sent_total > 0,
            "received": received > 0,
            "recognizing": bool(pipe.get("recognizing")),
            "injected": injected > 0,
        }
        values = {
            # 采集/识别中只靠圆点表达，不重复写字；数值留给可计数的三段
            "capture": "",
            "sent": str(sent_total) if sent_total else "—",
            "received": str(received) if received else "—",
            "recognizing": "",
            "injected": str(injected),
        }
        for key, dot in self._pipeline_dots.items():
            dot.set_color(self.c("ok") if active[key] else self.c("ink4"))
            self._pipeline_values[key].setText(values[key])

        # 设备页底部语音状态
        if hasattr(self, "lbl_voice_status"):
            if active["recognizing"]:
                self.lbl_voice_status.setText("识别中")
            elif active["capture"]:
                self.lbl_voice_status.setText("采集中")
            elif injected > 0:
                self.lbl_voice_status.setText("已就绪")
            else:
                self.lbl_voice_status.setText("待机")
        # 设备页底部触控状态（来自会话的模式/暂停状态）
        if hasattr(self, "lbl_touch_status"):
            sessions = getattr(self, "_link_sessions", {}) or {}
            modes = [str(s.get("mode") or "") for s in sessions.values()]
            if not modes:
                self.lbl_touch_status.setText("未连接")
            elif any(s.get("pointer_paused") for s in sessions.values()):
                self.lbl_touch_status.setText("已暂停")
            elif "airmouse" in modes:
                self.lbl_touch_status.setText("飞鼠")
            elif "touchpad" in modes:
                self.lbl_touch_status.setText("触控板")
            else:
                self.lbl_touch_status.setText("关闭")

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
        # 识别结果不再实时展示，也不写入明文日志：后台已加密记录。
        # 但「一个字都没识别到 / 引擎失败」必须显式反馈，否则用户以为语音失效。
        fail_hint = ""
        if not ok:
            if how == "empty":
                fail_hint = "未识别到语音：检查麦克风音量/是否静音，或说话时间过短"
            elif str(how).startswith("engine_error"):
                fail_hint = "识别引擎失败：%s" % str(how).split(":", 1)[-1].strip()
        if fail_hint and hasattr(self, "lbl_live"):
            self.lbl_live.setText(fail_hint)
            self._status(fail_hint)
            # 几秒后恢复默认文案，避免失败提示一直停留
            QTimer.singleShot(
                5000,
                lambda: hasattr(self, "lbl_live")
                and self.lbl_live.setText("已加密记录 · 点「刷新」查看"),
            )
        elif hasattr(self, "lbl_live"):
            self.lbl_live.setText("已加密记录 · 点「刷新」查看")

    def _on_partial(self, text: str) -> None:
        # 识别中间结果不实时展示（避免打扰与性能开销）
        return

    def _on_phone_input(self, ev: dict, device_id: str = "") -> None:
        """按键页就地显示手机最近发来的输入动作（按键检测）。"""
        if not isinstance(ev, dict) or not hasattr(self, "lbl_detect"):
            return
        k = str(ev.get("k") or "")
        dev = (" [%s]" % device_id[:6]) if device_id else ""
        stamp = time.strftime("%H:%M:%S")
        if k == "macro":
            macro = str(ev.get("m") or "")
            base = macro.split(".")[0]
            name = self._button_names.get(base, base)
            try:
                custom = get_keymap().custom_labels().get(base)
            except Exception:
                custom = None
            if custom:
                name = custom
            text = "%s%s 收到按键：%s（%s）" % (stamp, dev, name, macro)
            if base in self._button_names:
                # 检测即选中：按下手机按键后自动选中对应键，右侧即可「设置」改绑
                self._select_key(base)
                text += " · 已选中该键，点右侧「设置」可改绑"
        elif k == "button":
            btn = {"left": "左键", "right": "右键", "middle": "中键"}.get(
                str(ev.get("b") or "left"), str(ev.get("b") or ""))
            state = "按下" if ev.get("d") else "抬起"
            text = "%s%s 收到鼠标：%s %s" % (stamp, dev, btn, state)
        elif k == "gesture":
            text = "%s%s 收到手势：%s" % (stamp, dev, ev.get("g") or "")
        else:
            text = "%s%s 收到输入：%s" % (stamp, dev, json.dumps(
                ev, ensure_ascii=False))
        self.lbl_detect.setText(text)
        self._detecting = False
        self._status("按键检测：%s" % text)

    def _on_phone_debug(self, lines: list, device_id: str = "") -> None:
        """收到 App 转发的调试日志：落盘到 phone_debug.log，不刷主日志页。"""
        if not lines:
            return
        day = time.strftime("%Y-%m-%d")
        prefix = "[%s]" % (device_id[:6] if device_id else "phone")
        stamped: list[str] = []
        for raw in lines:
            line = str(raw).strip()
            if not line:
                continue
            stamped.append("%s %s %s" % (day, prefix, line))
        if not stamped:
            return
        self._phone_debug_lines.extend(stamped)
        if len(self._phone_debug_lines) > 5000:
            del self._phone_debug_lines[: len(self._phone_debug_lines) - 5000]
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            path = LOG_DIR / "phone_debug.log"
            if path.exists() and path.stat().st_size > 2 * 1024 * 1024:
                old = LOG_DIR / "phone_debug.log.1"
                try:
                    if old.exists():
                        old.unlink()
                    path.rename(old)
                except OSError:
                    pass
            with path.open("a", encoding="utf-8") as fh:
                fh.write("\n".join(stamped) + "\n")
        except Exception:
            pass
        # 仅当正在看 Debug 页时刷新（500ms 合并一次）
        if self._debug_tab_active():
            self._schedule_debug_view_refresh()
        self._update_phone_debug_status()

    def _debug_tab_active(self) -> bool:
        if not hasattr(self, "stack") or self.stack.currentIndex() != SETTINGS_PAGE:
            return False
        return (getattr(self, "_debug_tab_index", -1) >= 0
                and hasattr(self, "_settings_stack")
                and self._settings_stack.currentIndex() == self._debug_tab_index)

    def _schedule_debug_view_refresh(self) -> None:
        if self._debug_view_pending:
            return
        self._debug_view_pending = True

        def _do() -> None:
            self._debug_view_pending = False
            self._refresh_phone_debug_view()

        QTimer.singleShot(500, _do)

    def _load_phone_debug_file(self) -> None:
        try:
            path = LOG_DIR / "phone_debug.log"
            if path.is_file():
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                self._phone_debug_lines = lines[-5000:]
        except Exception:
            pass

    def _update_phone_debug_status(self) -> None:
        if hasattr(self, "lbl_phone_debug"):
            self.lbl_phone_debug.setText(
                "共 %d 条 · 来自手机端转发（%s）"
                % (len(self._phone_debug_lines),
                   LOG_DIR / "phone_debug.log"))

    def _refresh_phone_debug_view(self, *_args) -> None:
        if hasattr(self, "lbl_phone_debug"):
            self._update_phone_debug_status()
        if hasattr(self, "txt_phone_debug"):
            self.txt_phone_debug.setPlainText(
                "\n".join(self._phone_debug_lines[-800:]))
            bar = self.txt_phone_debug.verticalScrollBar()
            bar.setValue(bar.maximum())

    def _clear_phone_debug(self) -> None:
        if QMessageBox.question(
                self, "清空手机调试日志",
                "确定清空手机端转发来的调试日志吗？"
        ) != QMessageBox.Yes:
            return
        self._phone_debug_lines.clear()
        try:
            path = LOG_DIR / "phone_debug.log"
            if path.exists():
                path.write_text("", encoding="utf-8")
        except Exception:
            pass
        self._refresh_phone_debug_view()
        self._append_log("手机调试日志已清空")

    def _on_log_days_changed(self, _index: int) -> None:
        self._save_prefs()
        self._prune_logs()

    def _prune_logs(self) -> None:
        """按保留期清理后台日志文件（启动时与每 6 小时执行）。"""
        try:
            days = int(self.cb_log_days.currentData() or 0) if hasattr(
                self, "cb_log_days") else int(self._prefs.get("logDays", 30) or 0)
        except (TypeError, ValueError):
            days = 30
        if days <= 0:
            if hasattr(self, "lbl_phone_debug"):
                self._update_phone_debug_status()
            return
        try:
            from .logstore import prune_log_dir
            removed = prune_log_dir(LOG_DIR, LOG_FILE_NAMES, days)
        except Exception:
            removed = 0
        if removed:
            self._load_phone_debug_file()
            self._refresh_phone_debug_view()
            self._append_log("已清理过期日志 %d 行（保留 %d 天）" % (removed, days))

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

    # ------------------------------------------------------------ 无边框窗口
    def paintEvent(self, event) -> None:  # noqa: N802
        """12px 圆角底板 + 简约 1px 外框，让窗口在桌面上边界清晰。"""
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 12.0, 12.0)
        painter.fillPath(path, QColor(self.c("canvas")))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(self.c("winLine")), 1))
        painter.drawPath(path)
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and not self._closing:
            self._drag_offset = (event.globalPos()
                                 - self.frameGeometry().topLeft())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if (self._drag_offset is not None
                and event.buttons() & Qt.LeftButton):
            self.move(event.globalPos() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._drag_offset = None
        super().mouseReleaseEvent(event)

    def _quit_app(self) -> None:
        """左下角退出按钮：结束服务并真正关闭程序。"""
        self.close()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._closing = True
        self._hide_tray()
        self._timer.stop()
        if self._prune_timer is not None:
            self._prune_timer.stop()
        if self.runtime is not None:
            rt = self.runtime
            self.runtime = None
            self._clear_runtime_callbacks(rt)
            try:
                rt.stop_and_wait(2.5)
            except Exception:
                pass
        event.accept()


# ================================================================ 其它
BUILTIN_ENGINES = [
    ("豆包本地 SDK（本地 DLL）", "doubao_sdk"),
    ("豆包 API（推荐）", "doubao_api"),
    ("微信", "wetype"),
    ("通义千问", "qwen"),
    ("百度", "baidu"),
    ("讯飞", "ifly"),
]
ENGINES = BUILTIN_ENGINES  # 兼容旧引用；实际列由 engine_choices() 动态拼装


def engine_choices() -> list[tuple[str, str]]:
    """下拉框选项：5 个真实可用内置引擎 + 用户自定义引擎（去重）。"""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for label, key in BUILTIN_ENGINES:
        out.append((label, key))
        seen.add(key)
    try:
        from .engine_config import load_engines
        for cfg in load_engines():
            eid = str(cfg.get("id") or "").strip()
            if not eid:
                continue
            key = "custom:" + eid
            if key in seen:
                continue
            seen.add(key)
            out.append(("%s（自定义）" % cfg.get("name", "引擎"), key))
    except Exception:
        pass
    # 本地离线识别外挂插件（plugin:<id>）：只在插件目录里已挂载时出现
    try:
        from . import local_engine
        for info in local_engine.list_plugins():
            key = "plugin:" + info.id
            if key in seen:
                continue
            seen.add(key)
            out.append(("本地离线 · %s" % info.name, key))
    except Exception:
        pass
    return out


LANGUAGES = [("中文", "zh"), ("英文", "en"), ("中英混合", "mix")]
INJECT_MODES = [("逐字注入", "type"), ("剪贴板粘贴", "paste")]
PUNCTUATION_MODES = [
    ("保留全部标点", "keep_all"),
    ("句末不加句号", "remove_period"),
    ("句末不加标点", "remove_trailing"),
    ("空格代替标点", "space_replace"),
]


class _LocalInstallWorker(QThread):
    """后台执行「引导模式」的运行时 + 模型下载与挂载，避免卡住界面。"""

    progress = pyqtSignal(int, str)
    done = pyqtSignal(bool, str)

    def __init__(self, model_key: str, parent=None) -> None:
        super().__init__(parent)
        self.model_key = model_key

    def run(self) -> None:
        from . import local_engine
        try:
            local_engine.install_sensevoice(
                self.model_key,
                progress=lambda p, t: self.progress.emit(int(p), str(t)))
            ok, msg, ms = local_engine.load_test("sensevoice")
            if ok:
                self.done.emit(
                    True,
                    "完成：模型已挂载并加载成功（%.0f ms），已可离线识别" % ms)
            else:
                self.done.emit(False, "已下载并挂载，但模型加载失败：%s" % msg)
        except Exception as exc:
            self.done.emit(False, "安装失败：%s" % exc)


class LocalEngineDialog(_FramelessDialog):
    """本地离线识别（本地大模型）：引导模式 + 手动配置两种方式。

    - 引导模式：自选模型（SenseVoice INT8 / FP32）→ 一键下载运行时 + 模型并挂载，
      全部落在插件目录，不改 asr_backends；
    - 手动配置：逐项指定模型文件 / tokens / 运行时目录 / 线程 / 语言 / ITN，保存后挂载。
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        from . import local_engine

        self._le = local_engine
        self._worker: QThread | None = None
        self.selected_engine: str | None = None
        self.setWindowTitle("本地离线识别")
        self.resize(760, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        title = QLabel("本地离线识别（SenseVoice）")
        title.setObjectName("dlgTitle")
        root.addWidget(title)

        desc = QLabel("离线运行，不联网。模型与运行库保存在：%s"
                      % local_engine.plugin_root())
        desc.setObjectName("note")
        desc.setWordWrap(True)
        desc.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(desc)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)
        self.tabs.addTab(self._build_guide_tab(), "① 一键下载")
        self.tabs.addTab(self._build_manual_tab(), "② 手动配置")

        self.lbl_state = QLabel("")
        self.lbl_state.setObjectName("note")
        self.lbl_state.setWordWrap(True)
        root.addWidget(self.lbl_state)

        root.addSpacing(2)
        self.add_separator(root)
        root.addSpacing(4)

        btns = QHBoxLayout()
        btn_open = QPushButton("打开插件目录")
        btn_open.setObjectName("btnSm")
        btn_open.setCursor(Qt.PointingHandCursor)
        btn_open.clicked.connect(self._open_plugin_dir)
        btns.addWidget(btn_open)
        btns.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.setObjectName("btnSm")
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_close)
        root.addLayout(btns)

        self._refresh_state()
        self._load_manual_fields()

    # ------------------------------------------------------------ 引导模式
    def _build_guide_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(8)

        tip = QLabel("选择模型，点「下载并挂载」。完成后会自动加入语音引擎列表。")
        tip.setObjectName("note")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        self.lst_models = QListWidget()
        self.lst_models.setFixedHeight(112)
        for item in self._le.MODEL_CATALOG:
            text = "%s  ·  %s\n%s" % (item["name"], item["size"], item["desc"])
            li = QListWidgetItem(text)
            li.setData(Qt.UserRole, item["key"])
            self.lst_models.addItem(li)
        self.lst_models.setCurrentRow(0)
        lay.addWidget(self.lst_models)

        self.lbl_model_pick = QLabel("")
        self.lbl_model_pick.setObjectName("note")
        self.lbl_model_pick.setWordWrap(True)
        lay.addWidget(self.lbl_model_pick)
        self.lst_models.currentRowChanged.connect(self._on_model_pick)
        self._on_model_pick(0)

        row = QHBoxLayout()
        self.btn_install = QPushButton("下载并挂载")
        self.btn_install.setCursor(Qt.PointingHandCursor)
        self.btn_install.clicked.connect(self._start_install)
        row.addWidget(self.btn_install, 0, Qt.AlignLeft)
        row.addStretch(1)
        lay.addLayout(row)

        self.pb_install = QProgressBar()
        self.pb_install.setRange(0, 100)
        self.pb_install.setValue(0)
        self.pb_install.setTextVisible(True)
        self.pb_install.setVisible(False)
        lay.addWidget(self.pb_install)

        self.lbl_progress = QLabel("")
        self.lbl_progress.setObjectName("note")
        self.lbl_progress.setWordWrap(True)
        lay.addWidget(self.lbl_progress)
        lay.addStretch(1)
        return page

    def _on_model_pick(self, row: int) -> None:
        if row < 0 or row >= len(self._le.MODEL_CATALOG):
            return
        item = self._le.MODEL_CATALOG[row]
        self.lbl_model_pick.setText("已选：%s（%s，另含运行库约 40~90 MB）"
                                    % (item["name"], item["size"]))

    def _picked_model_key(self) -> str:
        it = self.lst_models.currentItem()
        if it is None:
            return self._le.MODEL_CATALOG[0]["key"]
        return str(it.data(Qt.UserRole) or self._le.MODEL_CATALOG[0]["key"])

    def _start_install(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        key = self._picked_model_key()
        self.btn_install.setEnabled(False)
        self.pb_install.setVisible(True)
        self.pb_install.setValue(0)
        self.lbl_progress.setText("准备下载…")
        self.tabs.setTabEnabled(1, False)
        worker = _LocalInstallWorker(key, self)
        self._worker = worker
        worker.progress.connect(self._on_install_progress)
        worker.done.connect(self._on_install_done)
        worker.start()

    def _on_install_progress(self, pct: int, text: str) -> None:
        self.pb_install.setValue(max(0, min(100, int(pct))))
        self.lbl_progress.setText("[%d%%] %s" % (pct, text))

    def _on_install_done(self, ok: bool, message: str) -> None:
        self.btn_install.setEnabled(True)
        self.tabs.setTabEnabled(1, True)
        self.lbl_progress.setText(message)
        if ok:
            self.pb_install.setValue(100)
            self.selected_engine = "plugin:" + self._le.SENSEVOICE_ID
        self._refresh_state()
        self._load_manual_fields()

    # ------------------------------------------------------------ 手动配置
    def _build_manual_tab(self) -> QWidget:
        page = QWidget()
        grid = QGridLayout(page)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        row = 0

        tip = QLabel("已有模型和运行库时在这里指定路径，保存后立即生效。")
        tip.setObjectName("note")
        tip.setWordWrap(True)
        grid.addWidget(tip, row, 0, 1, 3)
        row += 1

        def pick_row(label: str, mode: str, flt: str = "") -> QLineEdit:
            nonlocal row
            lbl = QLabel(label)
            lbl.setObjectName("note")
            grid.addWidget(lbl, row, 0)
            ed = QLineEdit()
            grid.addWidget(ed, row, 1)
            btn = QPushButton("浏览…")
            btn.setObjectName("btnSm")
            btn.setCursor(Qt.PointingHandCursor)

            def browse() -> None:
                if mode == "dir":
                    p = QFileDialog.getExistingDirectory(self, "选择目录", ed.text() or "")
                else:
                    p, _f = QFileDialog.getOpenFileName(
                        self, "选择文件", ed.text() or "", flt or "所有文件 (*.*)")
                if p:
                    ed.setText(p)

            btn.clicked.connect(browse)
            grid.addWidget(btn, row, 2)
            row += 1
            return ed

        self.ed_model = pick_row("模型文件", "file", "ONNX 模型 (*.onnx);;所有文件 (*.*)")
        self.ed_model.setPlaceholderText("…/plugins/sensevoice/models/model.int8.onnx")
        self.ed_tokens = pick_row("tokens.txt", "file", "词表 (*.txt);;所有文件 (*.*)")
        self.ed_tokens.setPlaceholderText("…/plugins/sensevoice/models/tokens.txt")
        self.ed_runtime = pick_row("运行时目录", "dir")
        self.ed_runtime.setPlaceholderText("sherpa_onnx 与 numpy 所在目录（wheel 解压目录）")

        lbl = QLabel("推理参数")
        lbl.setObjectName("note")
        grid.addWidget(lbl, row, 0)
        opt_row = QHBoxLayout()
        opt_row.setSpacing(10)
        self.sp_threads = QSpinBox()
        self.sp_threads.setRange(1, 16)
        self.sp_threads.setFixedWidth(64)
        self.cb_lang = QComboBox()
        for lang in self._le.LANGUAGES:
            self.cb_lang.addItem(lang, lang)
        self.chk_itn = QCheckBox("逆文本正则（数字 / 标点 ITN）")
        opt_row.addWidget(QLabel("线程"))
        opt_row.addWidget(self.sp_threads)
        opt_row.addWidget(QLabel("语言"))
        opt_row.addWidget(self.cb_lang)
        opt_row.addWidget(self.chk_itn)
        opt_row.addStretch(1)
        grid.addLayout(opt_row, row, 1, 1, 2)
        row += 1

        self.lbl_manual = QLabel("")
        self.lbl_manual.setObjectName("note")
        self.lbl_manual.setWordWrap(True)
        grid.addWidget(self.lbl_manual, row, 0, 1, 3)
        row += 1

        btns = QHBoxLayout()
        btns.setSpacing(8)
        for text, slot in (
                ("填入推荐配置", self._restore_recommended),
                ("保存配置并挂载", self._save_manual),
                ("测试加载", self._test_manual)):
            b = QPushButton(text)
            b.setObjectName("btnSm")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(slot)
            btns.addWidget(b)
        btns.addStretch(1)
        grid.addLayout(btns, row, 0, 1, 3)
        grid.setRowStretch(row + 1, 1)
        grid.setColumnStretch(1, 1)
        return page

    def _load_manual_fields(self) -> None:
        cfg = self._le.resolved_config(self._le.SENSEVOICE_ID)
        pdir = self._le.plugin_root() / self._le.SENSEVOICE_ID
        self.ed_model.setText(cfg.get("model") or str(pdir / "models" / "model.int8.onnx"))
        self.ed_tokens.setText(cfg.get("tokens") or str(pdir / "models" / "tokens.txt"))
        self.ed_runtime.setText(cfg.get("runtime") or str(pdir / "runtime"))
        self.sp_threads.setValue(int(cfg.get("threads") or 2))
        idx = self.cb_lang.findData(cfg.get("language") or "auto")
        self.cb_lang.setCurrentIndex(idx if idx >= 0 else 0)
        self.chk_itn.setChecked(bool(cfg.get("use_itn", True)))

    def _restore_recommended(self) -> None:
        pdir = self._le.plugin_root() / self._le.SENSEVOICE_ID
        models = pdir / "models"
        model = models / "model.int8.onnx"
        if not model.is_file():
            alt = models / "model.onnx"
            if alt.is_file():
                model = alt
        self.ed_model.setText(str(model))
        self.ed_tokens.setText(str(models / "tokens.txt"))
        self.ed_runtime.setText(str(pdir / "runtime"))
        self.sp_threads.setValue(self._le.default_threads())
        self.cb_lang.setCurrentIndex(0)
        self.chk_itn.setChecked(True)
        self.lbl_manual.setText("已填入推荐配置（指向插件目录下的默认位置），点「保存配置并挂载」生效。")

    def _manual_cfg(self) -> dict:
        return {
            "model": self.ed_model.text().strip(),
            "tokens": self.ed_tokens.text().strip(),
            "runtime": self.ed_runtime.text().strip() or "runtime",
            "threads": int(self.sp_threads.value()),
            "language": self.cb_lang.currentData() or "auto",
            "use_itn": bool(self.chk_itn.isChecked()),
            "model_key": "manual",
        }

    def _save_manual(self) -> None:
        try:
            self._le.ensure_plugin(self._le.SENSEVOICE_ID)
            self._le.save_config(self._le.SENSEVOICE_ID, self._manual_cfg())
        except Exception as exc:
            self.lbl_manual.setText("保存失败：%s" % exc)
            return
        problems = self._le.config_problems(self._le.SENSEVOICE_ID)
        if problems:
            self.lbl_manual.setText("配置已保存，但还没就绪：\n· " + "\n· ".join(problems))
        else:
            self.lbl_manual.setText("配置已保存并挂载成功：plugin:sensevoice 已就绪。")
            self.selected_engine = "plugin:" + self._le.SENSEVOICE_ID
        self._refresh_state()

    def _test_manual(self) -> None:
        self._save_manual()
        if self._le.config_problems(self._le.SENSEVOICE_ID):
            return
        self.lbl_manual.setText("正在加载模型测试…")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        QApplication.processEvents()
        try:
            ok, msg, ms = self._le.load_test(self._le.SENSEVOICE_ID)
        finally:
            QApplication.restoreOverrideCursor()
        if ok:
            self.lbl_manual.setText("测试通过：%s（%.0f ms）" % (msg, ms))
            self.selected_engine = "plugin:" + self._le.SENSEVOICE_ID
        else:
            self.lbl_manual.setText("测试失败：%s" % msg)

    def _open_plugin_dir(self) -> None:
        try:
            pdir = self._le.ensure_plugin(self._le.SENSEVOICE_ID)
            if sys.platform == "win32":
                os.startfile(str(pdir))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(pdir)])
            else:
                subprocess.Popen(["xdg-open", str(pdir)])
        except Exception as exc:
            self.lbl_state.setText("打开插件目录失败：%s" % exc)

    # ------------------------------------------------------------ 状态刷新
    def _refresh_state(self) -> None:
        try:
            infos = self._le.list_plugins()
            if not infos:
                self.lbl_state.setText("未挂载")
                return
            parts = []
            for info in infos:
                problems = self._le.config_problems(info.id)
                if not problems:
                    parts.append("%s：已就绪" % info.name)
                else:
                    parts.append("%s：未就绪 —— %s" % (
                        info.name, "；".join(problems)))
            self.lbl_state.setText("状态：" + " ｜ ".join(parts))
        except Exception as exc:
            self.lbl_state.setText("读取插件状态失败：%s" % exc)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        worker = self._worker
        if worker is not None and worker.isRunning():
            QMessageBox.information(self, "正在下载", "模型正在下载中，请等待完成后再关闭。")
            event.ignore()
            return
        super().closeEvent(event)


class EngineDialog(_FramelessDialog):
    """语音引擎管理：内置引擎（如豆包 API）与自定义引擎的编辑 / 测试。"""

    def __init__(self, parent=None, select_engine: str | None = None) -> None:
        super().__init__(parent)
        from .engine_config import (
            BUILTIN_CLOUD_FIELDS, BUILTIN_DEFAULTS, BUILTIN_PROTOCOLS,
            ENGINE_TYPES, load_builtin_config, load_engines,
            normalize_builtin_config, normalize_engine, reset_builtin_config,
            save_builtin_config, save_engines, split_command,
            test_builtin_config, test_engine, validate_builtin_config,
            validate_engine,
        )
        self._types = ENGINE_TYPES
        self._protocols = BUILTIN_PROTOCOLS
        self._cloud_fields = BUILTIN_CLOUD_FIELDS
        self._normalize = normalize_engine
        self._save = save_engines
        self._test = test_engine
        self._validate = validate_engine
        self._split_command = split_command
        self._load_builtin = load_builtin_config
        self._normalize_builtin = normalize_builtin_config
        self._save_builtin = save_builtin_config
        self._reset_builtin = reset_builtin_config
        self._validate_builtin = validate_builtin_config
        self._test_builtin = test_builtin_config
        self._builtin_labels = dict(
            (key, label) for label, key in BUILTIN_ENGINES)
        self.engines: list[dict] = load_engines()
        self._rows: list[tuple[str, str]] = []
        self._editing_id = ""
        self._editing_kind = "custom"
        self.setWindowTitle("语音引擎配置")
        self.resize(720, 640)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        _title = QLabel("语音引擎配置")
        _title.setObjectName("dlgTitle")
        root.addWidget(_title)

        guide = QLabel("操作提示：内置引擎仅协议支持且会生效的字段可编辑（其余置灰），可恢复默认；自定义引擎可新增 / 删除。")
        guide.setObjectName("note")
        guide.setWordWrap(True)
        root.addWidget(guide)

        body = QHBoxLayout()
        body.setSpacing(12)
        self.lst = QListWidget()
        self.lst.setFixedWidth(200)
        self.lst.currentRowChanged.connect(self._on_pick)
        body.addWidget(self.lst, 0, Qt.AlignTop)

        form = QGridLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(6)
        row = 0

        def add_row(label: str, widget: QWidget) -> QWidget:
            nonlocal row
            lbl = QLabel(label)
            lbl.setObjectName("note")
            form.addWidget(lbl, row, 0, Qt.AlignVCenter)
            form.addWidget(widget, row, 1)
            row += 1
            return widget

        self.ed_name = add_row("名称", QLineEdit())
        self.ed_name.setPlaceholderText("例如：自建 Whisper 服务")

        self.cb_protocol = add_row("接入协议", QComboBox())
        for label, key in self._protocols:
            self.cb_protocol.addItem(label, key)
        self.cb_protocol.currentIndexChanged.connect(self._update_type_hint)

        self.cb_type = add_row("类型", QComboBox())
        for label, key in self._types:
            self.cb_type.addItem(label, key)
        self.cb_type.currentIndexChanged.connect(self._update_type_hint)

        self.lbl_type_hint = QLabel("")
        self.lbl_type_hint.setObjectName("note")
        self.lbl_type_hint.setWordWrap(True)
        form.addWidget(self.lbl_type_hint, row, 0, 1, 2)
        row += 1

        self.ed_url = add_row("服务地址", QLineEdit())
        self.ed_url.setPlaceholderText(
            "豆包云端 ws:// 或 wss://；标准 API：https://api.openai.com/v1")
        self.ed_token = add_row("Token / Access Token", QLineEdit())
        self.ed_token.setEchoMode(QLineEdit.Password)
        self.ed_token.setPlaceholderText("可选；标准 API 写入 Authorization: Bearer <token>；讯飞填 API Secret")
        self.ed_app_id = add_row("AppID（豆包）", QLineEdit())
        self.ed_app_id.setPlaceholderText("豆包输入法云端默认 401734，可自定义")
        self.ed_app_key = add_row("AppKey / 密钥（豆包）", QLineEdit())
        self.ed_app_key.setEchoMode(QLineEdit.Password)
        self.ed_app_key.setPlaceholderText("豆包输入法云端默认密钥，可自定义")
        self.ed_cluster = add_row("Cluster / 资源ID（可选）", QLineEdit())
        self.ed_cluster.setPlaceholderText("如 volcengine_input_common，按服务商要求填写")
        self.ed_model = add_row("模型", QLineEdit())
        self.ed_model.setPlaceholderText("whisper-1 / 本地模型名，留空用默认")
        self.ed_lang = add_row("默认语言（可选）", QLineEdit())
        self.ed_lang.setPlaceholderText("zh / en / mix，留空跟随「识别设置 → 识别语言」")
        self.sp_timeout = add_row("超时（秒）", QSpinBox())
        self.sp_timeout.setRange(5, 120)
        self.sp_timeout.setValue(30)
        self.cb_mcp_transport = add_row("MCP 传输", QComboBox())
        self.cb_mcp_transport.addItem("HTTP JSON-RPC", "http")
        self.cb_mcp_transport.addItem("stdio 子进程", "stdio")
        self.cb_mcp_transport.currentIndexChanged.connect(self._update_type_hint)
        self.ed_mcp_tool = add_row("MCP 工具名", QLineEdit())
        self.ed_mcp_tool.setPlaceholderText("transcribe")
        self.ed_command = add_row("命令（本地 / MCP）", QLineEdit())
        self.ed_command.setPlaceholderText(
            '例如 whisper-cli 或 "C:/工具/asr.exe"；MCP stdio 时为服务启动命令')
        self.ed_args = add_row("命令参数", QLineEdit())
        self.ed_args.setPlaceholderText(
            "空格分隔；{audio} 代表识别音频 WAV 路径，如 -m model.bin -f {audio}")
        form.setColumnStretch(1, 1)
        body.addLayout(form, 1)
        root.addLayout(body, 1)

        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("note")
        self.lbl_status.setWordWrap(True)
        root.addWidget(self.lbl_status)

        try:
            from .engine_config import _config_path
            path_hint = QLabel(
                "配置文件：%s（内置豆包 API 与自定义引擎都保存在这里）"
                % _config_path())
            path_hint.setObjectName("note")
            path_hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
            path_hint.setWordWrap(True)
            root.addWidget(path_hint)
        except Exception:
            pass

        root.addSpacing(2)
        self.add_separator(root)
        root.addSpacing(4)

        btns = QHBoxLayout()
        btns.setSpacing(8)

        def mk_btn(text: str) -> QPushButton:
            btn = QPushButton(text)
            btn.setObjectName("btnSm")
            btn.setCursor(Qt.PointingHandCursor)
            return btn

        self.btn_new = mk_btn("新增自定义")
        self.btn_new.clicked.connect(self._new_engine)
        btns.addWidget(self.btn_new)
        self.btn_save = mk_btn("保存")
        self.btn_save.clicked.connect(self._save_engine)
        btns.addWidget(self.btn_save)
        self.btn_del = mk_btn("删除")
        self.btn_del.clicked.connect(self._delete_engine)
        btns.addWidget(self.btn_del)
        self.btn_reset = mk_btn("恢复默认")
        self.btn_reset.setToolTip("把当前内置引擎恢复为默认参数")
        self.btn_reset.clicked.connect(self._reset_builtin_engine)
        btns.addWidget(self.btn_reset)
        self.btn_test = mk_btn("测试连接")
        self.btn_test.clicked.connect(self._test_engine)
        btns.addWidget(self.btn_test)
        btns.addStretch(1)
        self.btn_close = mk_btn("关闭")
        self.btn_close.clicked.connect(self.accept)
        btns.addWidget(self.btn_close)
        root.addLayout(btns)

        self._refresh_list(select_engine)
        target_row = 0
        for i, (kind, key) in enumerate(self._rows):
            if kind == "custom" and key == select_engine:
                target_row = i
                break
            if kind == "builtin" and key == select_engine:
                target_row = i
                break
        if self._rows:
            self.lst.setCurrentRow(target_row)
        else:
            self._new_engine()

    def _refresh_list(self, select_id: str | None = None) -> None:
        self.lst.blockSignals(True)
        self.lst.clear()
        self._rows = []
        for label, key in BUILTIN_ENGINES:
            cfg = self._load_builtin(key)
            proto = cfg.get("protocol")
            if proto == "doubao_cloud" and key != "doubao_api":
                proto_label = "内置云端通道"
            else:
                proto_label = dict(self._protocols).get(proto, proto)
            self.lst.addItem("%s\n内置 · %s" % (label, proto_label))
            self._rows.append(("builtin", key))
        for cfg in self.engines:
            type_label = dict(self._types).get(cfg.get("type"), cfg.get("type"))
            self.lst.addItem("%s\n%s" % (cfg.get("name", ""), type_label))
            self._rows.append(("custom", str(cfg.get("id") or "")))
        self.lst.blockSignals(False)
        if select_id:
            for i, (kind, key) in enumerate(self._rows):
                if (kind == "builtin" and key == select_id) or (
                        kind == "custom" and key == select_id):
                    self.lst.setCurrentRow(i)
                    break

    def _clear_form(self) -> None:
        self._set_protocol_label("")
        self.ed_name.clear()
        self.cb_protocol.setCurrentIndex(0)
        self.cb_type.setCurrentIndex(0)
        self.ed_url.clear()
        self.ed_token.clear()
        self.ed_app_id.clear()
        self.ed_app_key.clear()
        self.ed_cluster.clear()
        self.ed_model.clear()
        self.ed_lang.clear()
        self.sp_timeout.setValue(30)
        self.cb_mcp_transport.setCurrentIndex(0)
        self.ed_mcp_tool.clear()
        self.ed_command.clear()
        self.ed_args.clear()
        self._update_type_hint()

    def _new_engine(self) -> None:
        self._editing_id = ""
        self._editing_kind = "custom"
        self.lst.setCurrentRow(-1)
        self._clear_form()
        self.ed_name.setEnabled(True)
        self.cb_protocol.setEnabled(False)
        self._set_builtin_buttons(False)
        self.lbl_status.setText("正在新增自定义引擎：填写后点「保存」。")
        self.ed_name.setFocus()

    def _set_builtin_buttons(self, builtin: bool) -> None:
        # 「新增自定义」始终可见可用：编辑内置引擎时也能随时新建自定义引擎
        self.btn_new.setVisible(True)
        self.btn_new.setEnabled(True)
        # 内置引擎不可删除、可恢复默认；自定义引擎可删除、不显示恢复默认
        self.btn_del.setVisible(not builtin)
        self.btn_del.setEnabled(not builtin and bool(self._editing_id))
        self.btn_reset.setVisible(builtin)
        self.btn_save.setEnabled(True)
        self.ed_name.setEnabled(not builtin)

    def _on_pick(self, row: int) -> None:
        if row < 0 or row >= len(self._rows):
            return
        kind, key = self._rows[row]
        self._editing_kind = kind
        if kind == "builtin":
            cfg = self._load_builtin(key)
            self._editing_id = key
            self._set_protocol_label(key)
            self.ed_name.setText(self._builtin_labels.get(key, key))
            pidx = self.cb_protocol.findData(cfg.get("protocol") or "doubao_cloud")
            self.cb_protocol.setCurrentIndex(pidx if pidx >= 0 else 0)
            self.cb_protocol.setEnabled(True)
            self.ed_url.setText(str(cfg.get("url") or ""))
            self.ed_token.setText(str(cfg.get("token") or ""))
            self.ed_app_id.setText(str(cfg.get("app_id") or ""))
            self.ed_app_key.setText(str(cfg.get("app_key") or ""))
            self.ed_cluster.setText(str(cfg.get("cluster") or ""))
            self.ed_model.setText(str(cfg.get("model") or ""))
            self.ed_lang.setText(str(cfg.get("language") or ""))
            try:
                self.sp_timeout.setValue(int(float(cfg.get("timeout") or 30)))
            except (TypeError, ValueError):
                self.sp_timeout.setValue(30)
            self._set_builtin_buttons(True)
            self._update_type_hint()
            self.lbl_status.setText(
                "正在编辑内置引擎「%s」：可直接修改地址 / 密钥 / 模型后保存，"
                "或恢复默认。" % self._builtin_labels.get(key, key))
            return

        self._set_protocol_label("")
        self.cb_protocol.setEnabled(False)
        cfg = next((c for c in self.engines
                    if str(c.get("id") or "") == key), None)
        if cfg is None:
            return
        self._editing_id = str(cfg.get("id") or "")
        self._set_builtin_buttons(False)
        self.ed_name.setText(str(cfg.get("name") or ""))
        idx = self.cb_type.findData(cfg.get("type") or "openai")
        self.cb_type.setCurrentIndex(idx if idx >= 0 else 0)
        self.ed_url.setText(str(cfg.get("url") or ""))
        self.ed_token.setText(str(cfg.get("token") or ""))
        self.ed_app_id.setText("")
        self.ed_app_key.setText("")
        self.ed_cluster.setText("")
        self.ed_model.setText(str(cfg.get("model") or ""))
        self.ed_lang.setText(str(cfg.get("language") or ""))
        try:
            self.sp_timeout.setValue(int(float(cfg.get("timeout") or 30)))
        except (TypeError, ValueError):
            self.sp_timeout.setValue(30)
        tidx = self.cb_mcp_transport.findData(
            cfg.get("mcp_transport") or "http")
        self.cb_mcp_transport.setCurrentIndex(tidx if tidx >= 0 else 0)
        self.ed_mcp_tool.setText(str(cfg.get("mcp_tool") or ""))
        self.ed_command.setText(str(cfg.get("command") or ""))
        args = cfg.get("args") or []
        if isinstance(args, list):
            import shlex
            self.ed_args.setText(" ".join(
                shlex.quote(str(a)) if (" " in str(a) or not str(a)) else str(a)
                for a in args))
        else:
            self.ed_args.setText(str(args))
        self._update_type_hint()
        self.lbl_status.setText("正在编辑自定义引擎：%s" % cfg.get("name", ""))

    def _set_protocol_label(self, key: str) -> None:
        """非豆包内置引擎的云端协议显示为「内置云端通道」，避免误以为是豆包。"""
        if key == "doubao_sdk":
            label = "豆包本地 SDK（本地 DLL）"
        else:
            protocol_names = {k: name for name, k in self._protocols}
            default_label = protocol_names.get("doubao_cloud", "内置云端通道")
            label = "内置云端通道（固定引擎）" if key and key != "doubao_api" else default_label
        if self.cb_protocol.count() > 0:
            self.cb_protocol.setItemText(0, label)

    def _update_type_hint(self, *_args) -> None:
        builtin = self._editing_kind == "builtin"
        typ = self.cb_type.currentData() or "openai"
        transport = self.cb_mcp_transport.currentData() or "http"
        protocol = self.cb_protocol.currentData() or "doubao_cloud"
        hints = {
            "doubao_local": "豆包本地 SDK：通过豆包输入法的本地 DLL（SAMI Core）识别，"
                            "设备凭据也来自豆包输入法；无需地址/密钥，字段全部置灰。"
                            "识别服务仍在豆包云端，需要联网。如需自定义请把协议改为"
                            "「标准 API」或「HTTP 流式协议」。",
            "doubao_cloud": "豆包输入法云端（参考 DoubaoVoiceIME）：默认 WSS 地址、"
                            "AppID 与 AppKey，免账号密钥；可按需修改地址/AppID/AppKey。"
                            "上游组件未安装时可把协议改为「标准 API」并填写服务地址。",
            "openai": "标准 API：按 OpenAI /audio/transcriptions 规范上传 WAV，"
                      "适用于 OpenAI、Groq、硅基流动、faster-whisper-server、whisper.cpp server 等。",
            "http": "本项目最小 HTTP 流式协议：POST {action:start / chunk / finish}，"
                    "请求与服务端需匹配该协议。",
            "mcp": "调用 MCP 工具：arguments 含 audio_b64（WAV）/ format / language。"
                   "HTTP 模式填服务地址，stdio 模式填启动命令与参数。",
            "local": "本地命令行引擎：识别结束把语音写成 WAV，参数里用 {audio} 指定路径，"
                     "取 stdout 最后一行作为识别文本（如 whisper-cli）。",
        }
        hint_key = protocol if builtin else typ
        if builtin and protocol == "doubao_cloud" and self._editing_id == "qwen":
            self.lbl_type_hint.setText(
                "通义千问为内置固定云端通道，云端参数不可修改；如需自定义，"
                "请把接入协议改为「标准 API（OpenAI 兼容转写）」或「HTTP 流式协议」。")
        elif builtin and protocol == "doubao_cloud" and self._editing_id != "doubao_api":
            allowed = self._cloud_fields.get(self._editing_id, set())
            field_names = {"url": "服务地址", "app_id": "AppID",
                           "app_key": "AppKey", "token": "Token / Secret"}
            effective = "、".join(field_names[k] for k in
                                 ("url", "app_id", "app_key", "token")
                                 if k in allowed)
            self.lbl_type_hint.setText(
                "内置云端通道（参考 DoubaoVoiceIME）：仅 %s 可编辑并生效，"
                "其余字段已置灰；如需完全自定义请把协议改为「标准 API」或「HTTP 流式协议」。"
                % (effective or "无"))
        else:
            self.lbl_type_hint.setText(hints.get(hint_key, ""))
        self.cb_protocol.setVisible(builtin)
        self.cb_type.setVisible(not builtin)
        if builtin:
            if protocol in ("openai", "http"):
                is_net = True
                self.ed_url.setEnabled(True)
                self.ed_token.setEnabled(True)
                self.ed_app_id.setEnabled(False)
                self.ed_app_key.setEnabled(False)
                self.ed_cluster.setEnabled(False)
                self.ed_model.setEnabled(True)
                self.ed_lang.setEnabled(True)
                self.sp_timeout.setEnabled(True)
                self.cb_mcp_transport.setEnabled(False)
                self.ed_mcp_tool.setEnabled(False)
                self.ed_command.setEnabled(False)
                self.ed_args.setEnabled(False)
                return
            allowed = self._cloud_fields.get(self._editing_id, set())
            self.ed_url.setEnabled("url" in allowed)
            self.ed_token.setEnabled("token" in allowed)
            self.ed_app_id.setEnabled("app_id" in allowed)
            self.ed_app_key.setEnabled("app_key" in allowed)
            self.ed_cluster.setEnabled(False)
            self.ed_model.setEnabled(False)
            self.ed_lang.setEnabled(False)
            self.sp_timeout.setEnabled(False)
            self.cb_mcp_transport.setEnabled(False)
            self.ed_mcp_tool.setEnabled(False)
            self.ed_command.setEnabled(False)
            self.ed_args.setEnabled(False)
            return
        is_net = typ in ("openai", "http")
        is_mcp_http = typ == "mcp" and transport == "http"
        is_mcp_stdio = typ == "mcp" and transport == "stdio"
        is_local = typ == "local"
        self.ed_url.setEnabled(is_net or is_mcp_http)
        self.ed_token.setEnabled(is_net or is_mcp_http)
        self.ed_app_id.setEnabled(False)
        self.ed_app_key.setEnabled(False)
        self.ed_cluster.setEnabled(False)
        self.ed_model.setEnabled(is_net or is_mcp_http or is_local or is_mcp_stdio)
        self.ed_lang.setEnabled(True)
        self.sp_timeout.setEnabled(True)
        self.cb_mcp_transport.setEnabled(typ == "mcp")
        self.ed_mcp_tool.setEnabled(typ == "mcp")
        self.ed_command.setEnabled(is_local or is_mcp_stdio)
        self.ed_args.setEnabled(is_local or is_mcp_stdio)

    def _form_data(self) -> dict:
        if self._editing_kind == "builtin":
            return self._normalize_builtin(self._editing_id, {
                "protocol": self.cb_protocol.currentData(),
                "url": self.ed_url.text(),
                "token": self.ed_token.text(),
                "app_id": self.ed_app_id.text(),
                "app_key": self.ed_app_key.text(),
                "cluster": self.ed_cluster.text(),
                "model": self.ed_model.text(),
                "language": self.ed_lang.text(),
                "timeout": self.sp_timeout.value(),
            })
        raw_args = self.ed_args.text().strip()
        args = self._split_command(raw_args) if raw_args else []
        return self._normalize({
            "id": self._editing_id,
            "name": self.ed_name.text(),
            "type": self.cb_type.currentData(),
            "url": self.ed_url.text(),
            "token": self.ed_token.text(),
            "model": self.ed_model.text(),
            "language": self.ed_lang.text(),
            "timeout": self.sp_timeout.value(),
            "mcp_transport": self.cb_mcp_transport.currentData(),
            "mcp_tool": self.ed_mcp_tool.text(),
            "command": self.ed_command.text(),
            "args": args,
        })

    def _save_engine(self) -> None:
        data = self._form_data()
        if self._editing_kind == "builtin":
            err = self._validate_builtin(data)
            if err:
                QMessageBox.warning(self, "配置不完整", err)
                return
            try:
                self._save_builtin(self._editing_id, data)
            except Exception as exc:
                QMessageBox.warning(self, "保存失败", repr(exc))
                return
            self._refresh_list(select_id=self._editing_id)
            self._on_pick(self.lst.currentRow())
            self.lbl_status.setText(
                "已保存内置引擎「%s」，下次识别立即使用新配置。"
                % self._builtin_labels.get(self._editing_id, self._editing_id))
            return
        err = self._validate(data)
        if err:
            QMessageBox.warning(self, "配置不完整", err)
            return
        if self._editing_id:
            for i, cfg in enumerate(self.engines):
                if cfg.get("id") == self._editing_id:
                    self.engines[i] = data
                    break
            else:
                self.engines.append(data)
        else:
            self.engines.append(data)
            self._editing_id = data["id"]
        try:
            self._save(self.engines)
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", repr(exc))
            return
        self._refresh_list(select_id=data["id"])
        self._on_pick(self.lst.currentRow())
        self.lbl_status.setText("已保存：%s（关闭本窗口后立即出现在语音引擎下拉框）"
                                % data.get("name"))

    def _reset_builtin_engine(self) -> None:
        if self._editing_kind != "builtin" or not self._editing_id:
            return
        try:
            self._reset_builtin(self._editing_id)
        except Exception as exc:
            QMessageBox.warning(self, "恢复默认失败", repr(exc))
            return
        self._refresh_list(select_id=self._editing_id)
        current = self.lst.currentRow()
        if current >= 0:
            self._on_pick(current)
        self.lbl_status.setText(
            "已恢复默认：%s" % self._builtin_labels.get(self._editing_id,
                                                     self._editing_id))

    def _delete_engine(self) -> None:
        if self._editing_kind == "builtin":
            return
        if not self._editing_id:
            return
        if QMessageBox.question(
                self, "删除引擎", "确定删除该自定义引擎配置吗？"
        ) != QMessageBox.Yes:
            return
        self.engines = [c for c in self.engines if c.get("id") != self._editing_id]
        try:
            self._save(self.engines)
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", repr(exc))
            return
        self._editing_id = ""
        self._refresh_list()
        if self._rows:
            self.lst.setCurrentRow(0)
        else:
            self._new_engine()
        self.lbl_status.setText("已删除，配置已保存。")

    def _test_engine(self) -> None:
        data = self._form_data()
        if self._editing_kind == "builtin":
            ok, msg = self._test_builtin(data)
        else:
            ok, msg = self._test(data)
        if ok:
            QMessageBox.information(self, "测试连接", msg)
        else:
            QMessageBox.warning(self, "测试连接", msg)


class Bridge(QObject):
    log = pyqtSignal(str)
    py_log = pyqtSignal(str)
    status = pyqtSignal(dict)
    stats = pyqtSignal(dict)
    text = pyqtSignal(str, bool, str)
    partial = pyqtSignal(str)
    input = pyqtSignal(dict, str)
    phone_debug = pyqtSignal(list, str)


class _UpdateCheckThread(QThread):
    """后台检查最新 GitHub Release，避免阻塞界面。"""

    done = pyqtSignal(object, object)

    def __init__(self, fetch, parent=None) -> None:
        super().__init__(parent)
        self._fetch = fetch

    def run(self) -> None:
        try:
            release = self._fetch()
            error = None
        except Exception as exc:
            release, error = None, exc
        self.done.emit(release, error)


class _UpdateDownloadThread(QThread):
    """后台下载并解压 Windows 更新包。"""

    progress = pyqtSignal(int, int)
    done = pyqtSignal(object, object)

    def __init__(self, asset, update_dir: Path, parent=None) -> None:
        super().__init__(parent)
        self._asset = asset
        self._update_dir = update_dir

    def run(self) -> None:
        try:
            exe = updater.install_update(
                self._asset, self._update_dir,
                progress=lambda got, total: self.progress.emit(got, total))
            error = None
        except Exception as exc:
            exe, error = None, exc
        self.done.emit(exe, error)


class _BridgeLogHandler(logging.Handler):
    """把 Python logging（DEBUG）转发到界面线程的日志缓冲。"""

    def __init__(self, bridge: Bridge) -> None:
        super().__init__(level=logging.DEBUG)
        self._bridge = bridge

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._bridge.py_log.emit(self.format(record))
        except Exception:
            pass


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
        for index, name in enumerate(
                ("device", "voice", "keys", "touch", "air", "settings", "log")):
            win._go_page(index)
            QApplication.processEvents()
            win.grab().save(str(out / ("%s_%s.png" % (name, win._theme))))
        QApplication.quit()

    QTimer.singleShot(1500, shoot)


def main() -> int:
    debug = (
        "--debug" in sys.argv
        or "-v" in sys.argv
        or os.getenv("VOX_DEBUG", "") not in ("", "0")
    )
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # 上游引擎运行时数据统一收进 SzVoxTapData，程序目录不再散落 json / logs
    redirect_upstream_data()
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



