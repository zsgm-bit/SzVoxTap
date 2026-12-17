# -*- coding: utf-8 -*-
"""macOS 平台适配器：Quartz CGEvent + AppKit NSPasteboard。

依赖 pyobjc（仅 macOS 需要，见 requirements.txt 的平台标记）：
    pyobjc-framework-Quartz
    pyobjc-framework-Cocoa

首次使用需要「辅助功能」权限（系统设置 → 隐私与安全性 →
辅助功能），否则 CGEvent.post 会被系统拒绝，所有注入静默失败。

注意 macOS 的坐标系原点在左上角（与 Win32 虚拟桌面一致），
但多屏且副屏在主屏上方/左侧时 y/x 可能为负，这里原样回传，
上层按虚拟桌面归一化处理即可。
"""
from __future__ import annotations

import ctypes
import time

from .base import PlatformAdapter

# macOS 虚拟键码（CGKeyCode），与 Win32 VK 不同
_K_RETURN = 0x24
_K_TAB = 0x30
_K_SPACE = 0x31
_K_DELETE = 0x33        # Backspace
_K_ESCAPE = 0x35
_K_COMMAND = 0x37
_K_SHIFT = 0x38
_K_CAPS = 0x39
_K_OPTION = 0x3A
_K_CONTROL = 0x3B
_K_UP = 0x7E
_K_DOWN = 0x7D
_K_LEFT = 0x7B
_K_RIGHT = 0x7C
_K_HOME = 0x73
_K_END = 0x77
_K_PAGEUP = 0x74
_K_PAGEDOWN = 0x79
_K_F1 = 0x7A
_K_F4 = 0x76
_K_F11 = 0x67
_K_V = 0x09
_K_D = 0x02
_K_F = 0x03
_K_L = 0x25
_K_R = 0x0F
_K_EQUAL = 0x18
_K_MINUS = 0x1B
_K_COMMA = 0x2B
_K_PERIOD = 0x2F
_K_VOLUME_UP = 0x48
_K_VOLUME_DOWN = 0x49

_MACRO_KEYS = {
    "approve": (_K_RETURN,),
    "enter": (_K_RETURN,),
    "esc": (_K_ESCAPE,),
    "escape": (_K_ESCAPE,),
    "delete": (_K_DELETE,),
    "backspace": (_K_DELETE,),
    "tab": (_K_TAB,),
    "space": (_K_SPACE,),
    "up": (_K_UP,),
    "down": (_K_DOWN,),
    "left": (_K_LEFT,),
    "right": (_K_RIGHT,),
    "home": (_K_HOME,),
    "newline": (_K_SHIFT, _K_RETURN),
    # macOS 上用 Command+Enter 提交，贴近系统习惯
    "submit": (_K_COMMAND, _K_RETURN),
    "volumeup": (0x48,),
    "volumedown": (0x49,),
    "mediaback": (0x4A,),
    "mediaforward": (0x4C,),
    "mediaplay": (0x4E,),
    "mediastop": (0x4D,),
}

_KEY_NAMES = {
    _K_RETURN: "Enter", _K_TAB: "Tab", _K_SPACE: "Space",
    _K_DELETE: "Backspace", _K_ESCAPE: "Esc", _K_COMMAND: "Cmd",
    _K_SHIFT: "Shift", _K_CAPS: "CapsLock", _K_OPTION: "Opt",
    _K_CONTROL: "Ctrl", _K_UP: "↑", _K_DOWN: "↓",
    _K_LEFT: "←", _K_RIGHT: "→", _K_HOME: "Home", _K_END: "End",
    _K_PAGEUP: "PageUp", _K_PAGEDOWN: "PageDown",
    0x48: "音量 +", 0x49: "音量 −", 0x4A: "上一曲", 0x4C: "下一曲",
    0x4E: "播放/暂停", 0x4D: "停止",
}
for _i in range(10):
    _KEY_NAMES[0x1D + _i] = str(_i)          # 0-9
for _i in range(26):
    _KEY_NAMES[0x00 + _i] = chr(ord("a") + _i)  # A-Z
for _i in range(1, 13):
    _KEY_NAMES[_K_F1 + _i - 1] = "F%d" % _i


class MacOSAdapter(PlatformAdapter):
    name = "macos"

    def __init__(self) -> None:
        try:
            import Quartz
            from AppKit import NSPasteboard, NSStringPboardType
        except ImportError as exc:  # pragma: no cover - 仅非 macOS 环境触发
            raise RuntimeError(
                "macOS 适配器需要 pyobjc：pip install pyobjc-framework-Quartz "
                "pyobjc-framework-Cocoa"
            ) from exc
        self.q = Quartz
        self.NSPasteboard = NSPasteboard
        self.NSStringPboardType = NSStringPboardType
        self._last_paste = 0.0

    # ---- 内部 helpers --------------------------------------------
    def _post(self, event) -> bool:
        try:
            self.q.CGEventPost(self.q.kCGHIDEventTap, event)
            return True
        except Exception:
            return False

    _MOD_FLAGS = {
        _K_SHIFT: "kCGEventFlagMaskShift",
        _K_COMMAND: "kCGEventFlagMaskCommand",
        _K_OPTION: "kCGEventFlagMaskAlternate",
        _K_CONTROL: "kCGEventFlagMaskControl",
        _K_CAPS: "kCGEventFlagMaskAlphaShift",
    }

    def _modifier_flag(self, keycode: int) -> int:
        name = self._MOD_FLAGS.get(keycode)
        return int(getattr(self.q, name)) if name else 0

    def _key(self, keycode: int, down: bool, flags: int = 0):
        ev = self.q.CGEventCreateKeyboardEvent(None, keycode, down)
        if flags:
            self.q.CGEventSetFlags(ev, flags)
        return ev

    def _modifier_event(self, keycode: int, down: bool, active: int):
        """修饰键自身用 FlagsChanged 事件，组合中的普通键再带 CGEventFlags。"""
        flag = self._modifier_flag(keycode)
        mask = (active | flag) if down else (active & ~flag)
        ev = self.q.CGEventCreate(None)
        self.q.CGEventSetType(ev, self.q.kCGEventFlagsChanged)
        self.q.CGEventSetFlags(ev, mask)
        return ev

    # ---- 文本 / 剪贴板 -------------------------------------------
    def get_clipboard(self) -> str | None:
        try:
            pb = self.NSPasteboard.generalPasteboard()
            s = pb.stringForType_(self.NSStringPboardType)
            return str(s) if s is not None else None
        except Exception:
            return None

    def set_clipboard(self, text: str) -> bool:
        try:
            pb = self.NSPasteboard.generalPasteboard()
            pb.clearContents()
            return bool(pb.setString_forType_(text, self.NSStringPboardType))
        except Exception:
            return False

    def _type_text(self, text: str, interval: float = 0.012) -> bool:
        """逐字注入：CGEventKeyboardSetUnicodeString 逐字符发送。"""
        try:
            for ch in text:
                raw = ch.encode("utf-16-le")
                units = [int.from_bytes(raw[i:i + 2], "little")
                         for i in range(0, len(raw), 2)]
                buf = (ctypes.c_uint16 * len(units))(*units)
                for down in (True, False):
                    ev = self.q.CGEventCreateKeyboardEvent(None, 0, down)
                    self.q.CGEventKeyboardSetUnicodeString(ev, len(units), buf)
                    if not self._post(ev):
                        return False
                if interval > 0:
                    time.sleep(interval)
            return True
        except Exception:
            return False

    def inject_text(self, text: str, method: str = "auto") -> tuple[bool, str]:
        """注入文本：type = 逐字输入；paste/auto = 剪贴板 + Cmd+V。"""
        if not text:
            return False, "empty"
        if method in ("type", "char", "unicode"):
            if self._type_text(text):
                return True, "type"
            return False, "type"
        backup = self.get_clipboard()
        if not self.set_clipboard(text):
            return False, "clipboard"
        try:
            # Cmd 按下 → V 按下/抬起 → Cmd 抬起
            cmd = self._modifier_flag(_K_COMMAND)
            self._post(self._modifier_event(_K_COMMAND, True, 0))
            time.sleep(0.02)
            self._post(self._key(_K_V, True, cmd))
            self._post(self._key(_K_V, False, cmd))
            self._post(self._modifier_event(_K_COMMAND, False, cmd))
            time.sleep(0.15)
        except Exception:
            return False, "paste"
        if backup is not None:
            self.set_clipboard(backup)
        return True, "paste"

    def backspace(self, n: int) -> bool:
        """发送 n 个退格键（实时上屏修正已输入的尾部）。"""
        try:
            for _ in range(int(n or 0)):
                if not self._post(self._key(_K_DELETE, True)):
                    return False
                if not self._post(self._key(_K_DELETE, False)):
                    return False
            return True
        except Exception:
            return False

    # ---- 键鼠 -----------------------------------------------------
    def move_cursor(self, dx: int, dy: int) -> bool:
        try:
            cur = self.q.CGEventGetLocation(self.q.CGEventCreate(None))
            ev = self.q.CGEventCreateMouseEvent(
                None, self.q.kCGEventMouseMoved,
                self.q.CGPointMake(cur.x + dx, cur.y + dy), 0)
            return self._post(ev)
        except Exception:
            return False

    def scroll_wheel(self, delta: int, horizontal: bool = False) -> bool:
        try:
            if horizontal:
                ev = self.q.CGEventCreateScrollWheelEvent(
                    None, self.q.kCGScrollEventUnitLine, 2, 0, -int(delta))
            else:
                ev = self.q.CGEventCreateScrollWheelEvent(
                    None, self.q.kCGScrollEventUnitLine, 1, -int(delta))
            return self._post(ev)
        except Exception:
            return False

    def scroll_pixels(self, dx_px: float, dy_px: float) -> bool:
        """像素级平滑滚动：避免整行滚轮 40px 一跳的段落感。"""
        try:
            acc_x = float(getattr(self, "_pixel_scroll_x", 0.0)) + float(dx_px)
            acc_y = float(getattr(self, "_pixel_scroll_y", 0.0)) + float(dy_px)
            ix = int(acc_x)
            iy = int(acc_y)
            self._pixel_scroll_x = acc_x - ix
            self._pixel_scroll_y = acc_y - iy
            if ix == 0 and iy == 0:
                return True
            unit = getattr(self.q, "kCGScrollEventUnitPixel",
                           self.q.kCGScrollEventUnitLine)
            ev = self.q.CGEventCreateScrollWheelEvent(
                None, unit, 2, -iy, -ix)
            return self._post(ev)
        except Exception:
            return False

    def mouse_button(self, name: str, down: bool) -> bool:
        key = (name or "left").strip().lower()
        table = {
            "left": (self.q.kCGEventLeftMouseDown, self.q.kCGEventLeftMouseUp,
                     self.q.kCGMouseButtonLeft),
            "right": (self.q.kCGEventRightMouseDown, self.q.kCGEventRightMouseUp,
                      self.q.kCGMouseButtonRight),
            "middle": (self.q.kCGEventOtherMouseDown, self.q.kCGEventOtherMouseUp,
                       self.q.kCGMouseButtonCenter),
        }
        down_type, up_type, button = table.get(key, table["left"])
        try:
            cur = self.q.CGEventGetLocation(self.q.CGEventCreate(None))
            ev = self.q.CGEventCreateMouseEvent(
                None, down_type if down else up_type, cur, button)
            return self._post(ev)
        except Exception:
            return False

    def send_macro(self, name: str) -> bool:
        keys = _MACRO_KEYS.get((name or "").strip().lower())
        if not keys:
            return False
        return self.send_vk_sequence(list(keys))

    _SHORTCUTS = {
        "mission_control": (_K_CONTROL, _K_UP),
        "show_desktop": (_K_F11,),
        "space_left": (_K_CONTROL, _K_LEFT),
        "space_right": (_K_CONTROL, _K_RIGHT),
        "launchpad": (_K_F4,),
        "lookup": (_K_CONTROL, _K_COMMAND, _K_D),
        "zoom_in": (_K_COMMAND, _K_EQUAL),
        "zoom_out": (_K_COMMAND, _K_MINUS),
        "rotate_left": (_K_COMMAND, _K_L),
        "rotate_right": (_K_COMMAND, _K_R),
        "volumeup": (_K_VOLUME_UP,),
        "volumedown": (_K_VOLUME_DOWN,),
    }

    def send_shortcut(self, name: str) -> bool:
        keys = self._SHORTCUTS.get((name or "").strip().lower())
        if not keys:
            return False
        return self.send_vk_sequence(list(keys))

    def send_vk_sequence(self, vks: list[int]) -> bool:
        if not vks:
            return False
        try:
            active = 0
            for vk in vks:
                flag = self._modifier_flag(vk)
                if flag:
                    active |= flag
                    self._post(self._modifier_event(vk, True, active))
                else:
                    self._post(self._key(vk, True, active))
            for vk in reversed(vks):
                flag = self._modifier_flag(vk)
                if flag:
                    active &= ~flag
                    self._post(self._modifier_event(vk, False, active))
                else:
                    self._post(self._key(vk, False, active))
            return True
        except Exception:
            return False

    # ---- 光标状态 -------------------------------------------------
    def get_cursor_pos(self) -> tuple[int, int] | None:
        try:
            p = self.q.CGEventGetLocation(self.q.CGEventCreate(None))
            return int(p.x), int(p.y)
        except Exception:
            return None

    def set_cursor_pos(self, x: int, y: int) -> bool:
        try:
            ev = self.q.CGEventCreateMouseEvent(
                None, self.q.kCGEventMouseMoved,
                self.q.CGPointMake(int(x), int(y)), 0)
            return self._post(ev)
        except Exception:
            return False

    def center_cursor(self) -> bool:
        w, h = self.screen_size()
        return self.set_cursor_pos(w // 2, h // 2)

    def screen_size(self) -> tuple[int, int]:
        try:
            from AppKit import NSScreen
            frame = NSScreen.mainScreen().frame()
            return int(frame.size.width), int(frame.size.height)
        except Exception:
            return 1920, 1080

    def virtual_screen(self) -> tuple[int, int, int, int]:
        """合并所有显示器，返回 Quartz 全局坐标（左上角原点，y 向下）。

        NSScreen.frame 用左下角原点；直接拿它的 min(y) 会和 CGEventGetLocation
        的坐标系不一致，副屏在主屏上方时尤其明显。这里按主屏高度翻转 y。
        """
        try:
            from AppKit import NSScreen
            screens = NSScreen.screens()
            if not screens:
                return 0, 0, *self.screen_size()
            main_h = float(NSScreen.mainScreen().frame().size.height)
            rects = []
            for screen in screens:
                f = screen.frame()
                rects.append((
                    int(f.origin.x),
                    int(main_h - (f.origin.y + f.size.height)),
                    int(f.origin.x + f.size.width),
                    int(main_h - f.origin.y),
                ))
            return (min(r[0] for r in rects), min(r[1] for r in rects),
                    max(r[2] for r in rects) - min(r[0] for r in rects),
                    max(r[3] for r in rects) - min(r[1] for r in rects))
        except Exception:
            w, h = self.screen_size()
            return 0, 0, w, h

    def cursor_snapshot(self) -> dict | None:
        pos = self.get_cursor_pos()
        if pos is None:
            return None
        vx, vy, vw, vh = self.virtual_screen()
        return {"x": pos[0] - vx, "y": pos[1] - vy, "w": vw, "h": vh}

    def vk_display(self, vk: int) -> str:
        return _KEY_NAMES.get(vk, "VK_0x%02X" % vk)
