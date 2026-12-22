# -*- coding: utf-8 -*-
"""Windows 全局文字注入：优先剪贴板 + Ctrl+V，失败降级为 Unicode 逐字。

只依赖 ctypes，不引入 pywin32；剪贴板只备份/恢复文本内容。

参考项目：
- DoubaoVoiceIME https://github.com/yc-2018/DoubaoVoiceIME （剪贴板兜底、注入校验、Qt 窗口整段粘贴）
- tranvoice https://github.com/d0odLe/tranvoice （Windows 剪贴板粘贴与 macOS 注入路径）
- MoteDeck https://github.com/HZDavy/MoteDeck （多注入后端与按键语义映射）
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_CONTROL = 0x11
VK_V = 0x56

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
user32.GetForegroundWindow.restype = wintypes.HWND

kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.restype = wintypes.HGLOBAL


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD),
                ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG),
                ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT),
                ("mi", MOUSEINPUT),
                ("padding", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT


def _key_event(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    item = INPUT(type=INPUT_KEYBOARD)
    item.u.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=None)
    return item


def _send(items: list[INPUT]) -> bool:
    if not items:
        return True
    arr = (INPUT * len(items))(*items)
    sent = user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))
    return sent == len(items)


def get_clipboard() -> str | None:
    """读剪贴板文本；没有文本或占用时返回 None。"""
    for _ in range(5):
        if user32.OpenClipboard(None):
            try:
                if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                    return None
                handle = user32.GetClipboardData(CF_UNICODETEXT)
                if not handle:
                    return None
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    return None
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(handle)
            finally:
                user32.CloseClipboard()
        time.sleep(0.01)
    return None


def set_clipboard(text: str) -> bool:
    for _ in range(5):
        if user32.OpenClipboard(None):
            try:
                user32.EmptyClipboard()
                data = text.encode("utf-16-le") + b"\x00\x00"
                handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                if not handle:
                    return False
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    kernel32.GlobalFree(handle)
                    return False
                ctypes.memmove(ptr, data, len(data))
                kernel32.GlobalUnlock(handle)
                if not user32.SetClipboardData(CF_UNICODETEXT, handle):
                    kernel32.GlobalFree(handle)
                    return False
                return True
            finally:
                user32.CloseClipboard()
        time.sleep(0.01)
    return False


def paste_shortcut(delay: float = 0.03) -> bool:
    ok = _send([_key_event(vk=VK_CONTROL), _key_event(vk=VK_V)])
    time.sleep(delay)
    ok = _send([_key_event(vk=VK_V, flags=KEYEVENTF_KEYUP),
                _key_event(vk=VK_CONTROL, flags=KEYEVENTF_KEYUP)]) and ok
    return ok


def type_unicode(text: str) -> bool:
    items: list[INPUT] = []
    raw = text.encode("utf-16-le")
    for i in range(0, len(raw), 2):
        code = int.from_bytes(raw[i:i + 2], "little")
        items.append(_key_event(scan=code, flags=KEYEVENTF_UNICODE))
        items.append(_key_event(scan=code, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
    for i in range(0, len(items), 32):
        if not _send(items[i:i + 32]):
            return False
        time.sleep(0.005)
    return True


def type_text_slowly(text: str, interval: float = 0.012) -> bool:
    """逐字注入：每个字符单独按下/抬起，字符间留出间隔，模拟逐字输入。"""
    for ch in text:
        raw = ch.encode("utf-16-le")
        items: list[INPUT] = []
        for i in range(0, len(raw), 2):
            code = int.from_bytes(raw[i:i + 2], "little")
            items.append(_key_event(scan=code, flags=KEYEVENTF_UNICODE))
            items.append(_key_event(scan=code,
                                    flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        if not _send(items):
            return False
        if interval > 0:
            time.sleep(interval)
    return True


def backspace(n: int) -> bool:
    """发送 n 个退格键（n 为 UTF-16 码元数，emoji 等代理对占 2 个）。

    用于「识别直接上屏」：中间结果被 ASR 改写时退掉不一致的尾巴再补新内容。
    """
    n = int(n or 0)
    if n <= 0:
        return True
    items: list[INPUT] = []
    for _ in range(n):
        items.append(_key_event(vk=VK_BACK))
        items.append(_key_event(vk=VK_BACK, flags=KEYEVENTF_KEYUP))
    for i in range(0, len(items), 64):
        if not _send(items[i:i + 64]):
            return False
    return True


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("hwndActive", wintypes.HWND),
                ("hwndFocus", wintypes.HWND),
                ("hwndCapture", wintypes.HWND),
                ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND),
                ("hwndCaret", wintypes.HWND),
                ("rcCaret", wintypes.RECT)]


user32.GetWindowThreadProcessId.argtypes = [
    wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetGUIThreadInfo.argtypes = [
    wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
user32.GetGUIThreadInfo.restype = wintypes.BOOL


def _thread_focus(tid: int) -> int:
    if not tid:
        return 0
    info = GUITHREADINFO()
    info.cbSize = ctypes.sizeof(GUITHREADINFO)
    try:
        if user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
            return int(info.hwndFocus or info.hwndActive or 0)
    except Exception:
        pass
    return 0


def focus_snapshot() -> dict | None:
    """记录当前焦点目标（前台窗口 + 焦点控件），供实时上屏校验目标未变。"""
    try:
        fg = int(user32.GetForegroundWindow() or 0)
        if not fg:
            return None
        tid = int(user32.GetWindowThreadProcessId(fg, None) or 0)
        focus = _thread_focus(tid) or fg
        return {"fg": fg, "focus": focus}
    except Exception:
        return None


def same_target(snap: dict | None) -> bool:
    """当前焦点是否仍与 snap 记录的目标一致。"""
    if not snap:
        return True
    now = focus_snapshot()
    if now is None:
        return False
    return now["fg"] == snap.get("fg") and now["focus"] == snap.get("focus")


def inject_text(text: str, method: str = "auto") -> tuple[bool, str]:
    """把 text 注入当前焦点窗口。

    method: auto | paste | type（逐字输入，兼容 type/char/unicode 别名）
    返回 (是否成功, 实际使用的方式)。
    """
    if not text:
        return False, "empty"
    if method in ("type", "char", "unicode"):
        if type_text_slowly(text):
            return True, "type"
        return False, "type"
    hwnd_before = user32.GetForegroundWindow()
    if method in ("auto", "paste"):
        backup = get_clipboard()
        if set_clipboard(text):
            time.sleep(0.05)
            if paste_shortcut():
                time.sleep(0.15)
                if user32.GetForegroundWindow() == hwnd_before:
                    if backup is not None:
                        set_clipboard(backup)
                    return True, "paste"
    if method == "paste":
        return False, "paste"
    if type_unicode(text):
        return True, "unicode"
    return False, "unicode"


# ---------------------------------------------------------------- 指针兜底
# HID 未就绪时，由电脑端直接注入鼠标与宏按键（--pointer=gatt）
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000

# 三个主键的按下/抬起标志；side 键（back/forward）走 XBUTTON 通道
_MOUSE_BUTTON_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
}
_MOUSE_XBUTTON_DATA = {"back": 1, "forward": 2}

VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_BACK = 0x08
VK_TAB = 0x09
VK_SHIFT = 0x10
VK_UP = 0x26
VK_DOWN = 0x28
VK_LEFT = 0x25
VK_RIGHT = 0x27
VK_HOME = 0x24

MACRO_KEYS = {
    "approve": (VK_RETURN,),
    "enter": (VK_RETURN,),
    "esc": (VK_ESCAPE,),
    "escape": (VK_ESCAPE,),
    "delete": (VK_BACK,),
    "backspace": (VK_BACK,),
    "tab": (VK_TAB,),
    "space": (0x20,),
    "up": (VK_UP,),
    "down": (VK_DOWN,),
    "left": (VK_LEFT,),
    "right": (VK_RIGHT,),
    "home": (VK_HOME,),
    "newline": (VK_SHIFT, VK_RETURN),
    "submit": (VK_CONTROL, VK_RETURN),
    # 系统快捷键：打开资源管理器 / 显示桌面
    "explorer": (0x5B, 0x45),      # Win+E
    "show_desktop": (0x5B, 0x44),  # Win+D
    "desktop": (0x5B, 0x44),       # show_desktop 别名
    # 独立功能键（Fn 弹出面板的自定义键，如 F4 / F5）
    "f1": (0x70,), "f2": (0x71,), "f3": (0x72,), "f4": (0x73,),
    "f5": (0x74,), "f6": (0x75,), "f7": (0x76,), "f8": (0x77,),
    "f9": (0x78,), "f10": (0x79,), "f11": (0x7A,), "f12": (0x7B,),
    "del": (0x2E,),                # VK_DELETE（"delete" 历史上等同 Backspace，保持兼容）
    # Fn + 方向键：多媒体
    "volumeup": (0xAF,),
    "volumedown": (0xAE,),
    "mediaback": (0xB1,),
    "mediaforward": (0xB0,),
    "mediaplay": (0xB3,),
    "mediastop": (0xB2,),
}


def _mouse_event(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    item = INPUT(type=0)  # INPUT_MOUSE
    item.u.mi = MOUSEINPUT(dx=dx, dy=dy, mouseData=data & 0xFFFFFFFF,
                           dwFlags=flags, time=0, dwExtraInfo=None)
    return item


def move_cursor(dx: int, dy: int) -> bool:
    return _send([_mouse_event(MOUSEEVENTF_MOVE, dx, dy)])


# ---------------------------------------------------------------- 光标位置
# 手机端飞鼠需要「光标现在在哪」才能做重定位/回中/卡边检测。
# HID 是单向的，所以只能由电脑端读坐标再回传。
SM_CXSCREEN = 0
SM_CYSCREEN = 1
# 多屏时用虚拟桌面（所有显示器合并后的矩形）：
# 只取主屏尺寸的话，光标跑到副屏（x > 主屏宽）会被手机端归一化后夹到 1.0，
# 迷你光标点就永远贴在最右边。
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [wintypes.INT]
user32.GetSystemMetrics.restype = ctypes.c_int


def screen_size() -> tuple[int, int]:
    """主屏逻辑分辨率（与 GetCursorPos 同一坐标系）。"""
    try:
        w = int(user32.GetSystemMetrics(SM_CXSCREEN)) or 1920
        h = int(user32.GetSystemMetrics(SM_CYSCREEN)) or 1080
        return w, h
    except Exception:
        return 1920, 1080


def virtual_screen() -> tuple[int, int, int, int]:
    """虚拟桌面矩形 (x, y, w, h)：多显示器合并后的坐标范围。"""
    try:
        x = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        y = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        w = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        h = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        if w <= 0 or h <= 0:
            w, h = screen_size()
            x, y = 0, 0
        return x, y, w, h
    except Exception:
        w, h = screen_size()
        return 0, 0, w, h


def get_cursor_pos() -> tuple[int, int] | None:
    try:
        p = _POINT()
        if user32.GetCursorPos(ctypes.byref(p)):
            return int(p.x), int(p.y)
    except Exception:
        pass
    return None


def set_cursor_pos(x: int, y: int) -> bool:
    try:
        return bool(user32.SetCursorPos(int(x), int(y)))
    except Exception:
        return False


def center_cursor() -> bool:
    """把光标拉回主屏中心（飞鼠「一键回中」）。"""
    w, h = screen_size()
    return set_cursor_pos(w // 2, h // 2)


def cursor_snapshot() -> dict | None:
    """一帧光标状态：坐标 + 屏幕尺寸（手机端据此画迷你光标点）。

    坐标换算到虚拟桌面左上角为原点，多屏时手机上的小地图就是整个桌面，
    光点落在哪块屏上一目了然。
    """
    pos = get_cursor_pos()
    if pos is None:
        return None
    vx, vy, vw, vh = virtual_screen()
    return {"x": pos[0] - vx, "y": pos[1] - vy, "w": vw, "h": vh}


def scroll_wheel(delta: int, horizontal: bool = False) -> bool:
    flag = MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL
    # 上层 delta 以滚轮档位为单位（40px 手指位移 = 1 档），
    # Windows WM_MOUSEWHEEL 以 120 为一档，这里换算成系统滚动量。
    units = int(round(float(delta) * 120.0))
    if not units:
        return True
    return _send([_mouse_event(flag, data=units)])


def mouse_button(name: str, down: bool) -> bool:
    """注入鼠标按键。name: left / middle / right / back / forward。

    旧实现只区分 right，其余一律当左键，导致手机端点「中键」实际是左键。
    """
    key = (name or "left").strip().lower()
    flags = _MOUSE_BUTTON_FLAGS.get(key)
    if flags is not None:
        return _send([_mouse_event(flags[0] if down else flags[1])])
    xdata = _MOUSE_XBUTTON_DATA.get(key)
    if xdata is not None:
        return _send([_mouse_event(MOUSEEVENTF_XDOWN if down else MOUSEEVENTF_XUP,
                                   data=xdata)])
    # 未知键名：按左键处理，保证不会静默丢事件
    return _send([_mouse_event(MOUSEEVENTF_LEFTDOWN if down else MOUSEEVENTF_LEFTUP)])


def send_macro(name: str) -> bool:
    """语义宏 → 组合键；未知宏返回 False。"""
    keys = MACRO_KEYS.get((name or "").strip().lower())
    if not keys:
        return False
    items = [_key_event(vk=vk) for vk in keys]
    items += [_key_event(vk=vk, flags=KEYEVENTF_KEYUP) for vk in reversed(keys)]
    return _send(items)


def send_vk_sequence(vks: list[int]) -> bool:
    """按顺序按下再逆序抬起一串虚拟键码（用于自定义按键映射）。"""
    if not vks:
        return False
    items = [_key_event(vk=vk) for vk in vks]
    items += [_key_event(vk=vk, flags=KEYEVENTF_KEYUP) for vk in reversed(vks)]
    return _send(items)


# ---------------------------------------------------------------- 键名显示
_VK_NAMES = {
    0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x10: "Shift", 0x11: "Ctrl",
    0x12: "Alt", 0x13: "Pause", 0x14: "CapsLock", 0x1B: "Esc", 0x20: "Space",
    0x21: "PageUp", 0x22: "PageDown", 0x23: "End", 0x24: "Home",
    0x25: "←", 0x26: "↑", 0x27: "→", 0x28: "↓",
    0x2C: "PrintScreen", 0x2D: "Insert", 0x2E: "Delete",
    0xAE: "音量 −", 0xAF: "音量 +", 0xB0: "下一曲", 0xB1: "上一曲",
    0xB2: "停止", 0xB3: "播放/暂停",
    0x5B: "Win", 0x5C: "Win", 0x5D: "Menu",
    0x90: "NumLock", 0x91: "ScrollLock",
    0xA0: "LShift", 0xA1: "RShift", 0xA2: "LCtrl", 0xA3: "RCtrl",
    0xA4: "LAlt", 0xA5: "RAlt",
    **{0x30 + i: chr(0x30 + i) for i in range(10)},   # 0-9
    **{0x41 + i: chr(0x41 + i) for i in range(26)},   # A-Z
    **{0x60 + i: "Num%d" % i for i in range(10)},
    **{0x70 + i: "F%d" % (i + 1) for i in range(12)},
}


def vk_display(vk: int) -> str:
    """虚拟键码 → 可读名字（未知的显示 VK_0xNN）。"""
    if vk in _VK_NAMES:
        return _VK_NAMES[vk]
    return "VK_0x%02X" % vk
