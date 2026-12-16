# -*- coding: utf-8 -*-
"""Linux 平台适配器（占位，本轮不要求端到端）。

接口齐全但未实现，调用会抛 NotImplementedError。后续接入路线：

- X11：python-xlib 的 XTest extension 做键鼠注入与光标读写；
- Wayland：无全局光标坐标/跨应用注入能力，需走 ydotool（uinput），
  且「光标回传 + 迷你地图 + 卡边判定」在 Wayland 下不可用，需降级；
- 文本注入：xclip/xsel（X11）或 wl-copy + ydotool key ctrl+v（Wayland）。

上层通过 get_adapter() 拿到本类后应先看 available，再决定是否启用
键鼠能力，避免启动时崩溃。
"""
from __future__ import annotations

from .base import PlatformAdapter


class LinuxAdapter(PlatformAdapter):
    name = "linux"
    available = False

    def _not_ready(self):
        raise NotImplementedError(
            "Linux 适配器尚未实现：X11 需 python-xlib(XTest)，"
            "Wayland 需 ydotool；光标回传在 Wayland 下不可用")

    def inject_text(self, text: str, method: str = "auto") -> tuple[bool, str]:
        self._not_ready()

    def get_clipboard(self) -> str | None:
        self._not_ready()

    def set_clipboard(self, text: str) -> bool:
        self._not_ready()

    def move_cursor(self, dx: int, dy: int) -> bool:
        self._not_ready()

    def scroll_wheel(self, delta: int, horizontal: bool = False) -> bool:
        self._not_ready()

    def mouse_button(self, name: str, down: bool) -> bool:
        self._not_ready()

    def send_macro(self, name: str) -> bool:
        self._not_ready()

    def send_vk_sequence(self, vks: list[int]) -> bool:
        self._not_ready()

    def send_shortcut(self, name: str) -> bool:
        self._not_ready()

    def get_cursor_pos(self) -> tuple[int, int] | None:
        return None  # 不抛异常：光标回传按「不支持」降级

    def set_cursor_pos(self, x: int, y: int) -> bool:
        return False

    def center_cursor(self) -> bool:
        return False

    def cursor_snapshot(self) -> dict | None:
        return None  # 上层据此关闭迷你光标/卡边判定

    def screen_size(self) -> tuple[int, int]:
        return 1920, 1080

    def virtual_screen(self) -> tuple[int, int, int, int]:
        return 0, 0, 1920, 1080

    def vk_display(self, vk: int) -> str:
        return "VK_0x%02X" % vk
