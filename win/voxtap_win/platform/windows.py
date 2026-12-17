# -*- coding: utf-8 -*-
"""Windows 平台适配器：转发到本包原有的 inject.py。

inject.py 保留了完整的 Win32 实现（ctypes.WinDLL、INPUT 结构体、
VK 常量表），并且现有测试会对它做 monkeypatch（如替换 inject.user32、
inject._send）。这里在调用时转发而不复制实现，保证：

- Windows 现有行为与单测零回归；
- 上层 runtime/keymap 只依赖 PlatformAdapter 接口。
"""
from __future__ import annotations

from .base import PlatformAdapter


def _inject():
    """惰性导入 Win32 实现：macOS/Linux 只做契约检查时不应触碰 ctypes.WinDLL。"""
    from .. import inject
    return inject


class WindowsAdapter(PlatformAdapter):
    name = "windows"

    # 文本 / 剪贴板
    def inject_text(self, text: str, method: str = "auto") -> tuple[bool, str]:
        return _inject().inject_text(text, method)

    def get_clipboard(self) -> str | None:
        return _inject().get_clipboard()

    def set_clipboard(self, text: str) -> bool:
        return _inject().set_clipboard(text)

    def backspace(self, n: int) -> bool:
        return _inject().backspace(n)

    def focus_snapshot(self) -> dict | None:
        return _inject().focus_snapshot()

    def same_target(self, snap: dict | None) -> bool:
        return _inject().same_target(snap)

    # 键鼠
    def move_cursor(self, dx: int, dy: int) -> bool:
        return _inject().move_cursor(dx, dy)

    def scroll_wheel(self, delta: int, horizontal: bool = False) -> bool:
        return _inject().scroll_wheel(delta, horizontal)

    def mouse_button(self, name: str, down: bool) -> bool:
        return _inject().mouse_button(name, down)

    def send_macro(self, name: str) -> bool:
        return _inject().send_macro(name)

    def send_vk_sequence(self, vks: list[int]) -> bool:
        return _inject().send_vk_sequence(vks)

    _SHORTCUTS = {
        "mission_control": (0x5B, 0x09),          # Win+Tab
        "show_desktop": (0x5B, 0x44),             # Win+D
        "space_left": (0x5B, 0x11, 0x25),         # Win+Ctrl+Left
        "space_right": (0x5B, 0x11, 0x27),        # Win+Ctrl+Right
        "launchpad": (0x5B,),                     # 开始菜单（Windows 无启动台）
        "lookup": (0x11, 0x46),                   # Ctrl+F（查词/查找近似替代）
        "zoom_in": (0x11, 0xBB),                  # Ctrl+=
        "zoom_out": (0x11, 0xBD),                 # Ctrl+-
        "rotate_left": (0x11, 0xBC),              # Ctrl+,
        "rotate_right": (0x11, 0xBE),             # Ctrl+.
        "volumeup": (0xAF,),                      # VK_VOLUME_UP
        "volumedown": (0xAE,),                    # VK_VOLUME_DOWN
    }

    def send_shortcut(self, name: str) -> bool:
        keys = self._SHORTCUTS.get((name or "").strip().lower())
        if not keys:
            return False
        return self.send_vk_sequence(list(keys))

    # 光标状态
    def get_cursor_pos(self) -> tuple[int, int] | None:
        return _inject().get_cursor_pos()

    def set_cursor_pos(self, x: int, y: int) -> bool:
        return _inject().set_cursor_pos(x, y)

    def center_cursor(self) -> bool:
        return _inject().center_cursor()

    def cursor_snapshot(self) -> dict | None:
        return _inject().cursor_snapshot()

    def screen_size(self) -> tuple[int, int]:
        return _inject().screen_size()

    def virtual_screen(self) -> tuple[int, int, int, int]:
        return _inject().virtual_screen()

    # 键名
    def vk_display(self, vk: int) -> str:
        return _inject().vk_display(vk)
