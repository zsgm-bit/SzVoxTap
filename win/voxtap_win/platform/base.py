# -*- coding: utf-8 -*-
"""平台适配器抽象接口。

电脑端的输入注入、光标读取、剪贴板都是操作系统相关能力。上层
（runtime / keymap / control_api）只依赖本接口，不直接调用 Win32
或 Quartz API，从而让 Windows / macOS / Linux 共用同一套业务代码。

实现约定：
- WindowsAdapter 转发到本包原有的 inject.py（保持既有行为与测试兼容）
- MacOSAdapter 用 pyobjc（Quartz CGEvent + AppKit NSPasteboard）
- LinuxAdapter 目前是占位，接口齐全但抛 NotImplementedError
"""
from __future__ import annotations

from abc import ABC, abstractmethod


class PlatformAdapter(ABC):
    """一个平台的一套输入/光标能力。"""

    name = "base"

    # ---- 文本注入 -------------------------------------------------
    @abstractmethod
    def inject_text(self, text: str, method: str = "auto") -> tuple[bool, str]:
        """把文本注入当前焦点窗口，返回 (是否成功, 实际方式)。

        method: auto / paste（剪贴板粘贴）/ type（逐字注入，别名 char/unicode）。
        """

    @abstractmethod
    def get_clipboard(self) -> str | None:
        """读剪贴板文本；无文本或被占用时返回 None。"""

    @abstractmethod
    def set_clipboard(self, text: str) -> bool:
        """写剪贴板文本。"""

    def backspace(self, n: int) -> bool:
        """发送 n 个退格键（n 为 UTF-16 码元数）；默认不支持。"""
        return False

    def focus_snapshot(self) -> dict | None:
        """记录当前焦点目标（实时上屏 / 注入校验用）；默认不支持。"""
        return None

    def same_target(self, snap: dict | None) -> bool:
        """当前焦点是否仍是 snap 记录的目标；未实现校验时视为未变化。"""
        return True

    # ---- 键鼠注入 -------------------------------------------------
    @abstractmethod
    def move_cursor(self, dx: int, dy: int) -> bool:
        """相对移动光标（像素增量）。"""

    @abstractmethod
    def scroll_wheel(self, delta: int, horizontal: bool = False) -> bool:
        """滚轮，正负表示方向；horizontal=True 表示横向滚动。"""

    def scroll_pixels(self, dx_px: float, dy_px: float) -> bool:
        """平滑滚动像素增量；与手机触控板手势方向一致（手指上滑 = 页面上滑）。

        默认按 40px = 1 档换算成滚轮档位并保留未满一档的余量（适合只有整档
        滚轮的平台）；macOS 覆盖为 kCGScrollEventUnitPixel 像素级滚动。
        """
        acc_x = float(getattr(self, "_pixel_scroll_x", 0.0)) + float(dx_px)
        acc_y = float(getattr(self, "_pixel_scroll_y", 0.0)) + float(dy_px)
        nx = int(acc_x / 40.0)
        ny = int(acc_y / 40.0)
        self._pixel_scroll_x = acc_x - nx * 40.0
        self._pixel_scroll_y = acc_y - ny * 40.0
        ok = True
        if nx:
            ok = bool(self.scroll_wheel(nx, horizontal=True)) and ok
        if ny:
            # 页面内容跟随手指：dy_px > 0（手指上滑）应对应向下的滚轮档位
            ok = bool(self.scroll_wheel(-ny)) and ok
        return ok

    @abstractmethod
    def mouse_button(self, name: str, down: bool) -> bool:
        """鼠标按键 down/up；name 为 left/middle/right/back/forward。"""

    @abstractmethod
    def send_macro(self, name: str) -> bool:
        """语义宏（approve/esc/newline/...）→ 平台按键序列。"""

    @abstractmethod
    def send_vk_sequence(self, vks: list[int]) -> bool:
        """按下再逆序抬起一串平台虚拟键码。"""

    @abstractmethod
    def send_shortcut(self, name: str) -> bool:
        """触控板语义手势 → 当前平台快捷键（Mission Control / 虚拟桌面等）。"""

    # ---- 光标状态 -------------------------------------------------
    @abstractmethod
    def get_cursor_pos(self) -> tuple[int, int] | None:
        """全局光标坐标；平台不支持时返回 None。"""

    @abstractmethod
    def set_cursor_pos(self, x: int, y: int) -> bool:
        """设置全局光标坐标。"""

    @abstractmethod
    def center_cursor(self) -> bool:
        """把光标移到主屏中心（飞鼠一键回中）。"""

    @abstractmethod
    def cursor_snapshot(self) -> dict | None:
        """一帧光标状态 {x, y, w, h}，坐标以虚拟桌面左上角为原点。"""

    @abstractmethod
    def screen_size(self) -> tuple[int, int]:
        """主屏逻辑分辨率。"""

    @abstractmethod
    def virtual_screen(self) -> tuple[int, int, int, int]:
        """虚拟桌面矩形 (x, y, w, h)。"""

    # ---- 键名显示 -------------------------------------------------
    @abstractmethod
    def vk_display(self, vk: int) -> str:
        """虚拟键码 → 可读名字。"""
