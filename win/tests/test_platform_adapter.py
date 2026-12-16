"""平台适配层契约测试：三套实现接口齐全、工厂按平台/环境变量选择。

这些测试不触发任何真实注入，可在 Windows/macOS/Linux 上运行。
"""
from __future__ import annotations

import inspect
import sys

import pytest

from voxtap_win import platform as plat


# PlatformAdapter 要求实现的全部方法（不含 name / available 属性）
REQUIRED = [
    "inject_text", "get_clipboard", "set_clipboard",
    "move_cursor", "scroll_wheel", "mouse_button", "send_macro",
    "send_vk_sequence", "send_shortcut", "get_cursor_pos", "set_cursor_pos",
    "center_cursor", "cursor_snapshot", "screen_size", "virtual_screen",
    "vk_display",
]


def test_all_adapters_implement_contract():
    from voxtap_win.platform.base import PlatformAdapter
    from voxtap_win.platform.linux import LinuxAdapter
    from voxtap_win.platform.macos import MacOSAdapter
    from voxtap_win.platform.windows import WindowsAdapter

    # macOS 适配器需要 pyobjc，未安装时跳过实例化，但仍可检查类的方法集合
    candidates = [WindowsAdapter, LinuxAdapter, MacOSAdapter]
    for cls in candidates:
        assert issubclass(cls, PlatformAdapter), cls
        for method in REQUIRED:
            assert hasattr(cls, method), "%s 缺少 %s" % (cls.__name__, method)
            assert not inspect.isabstract(getattr(cls, method)), \
                "%s.%s 仍是抽象方法" % (cls.__name__, method)


@pytest.mark.skipif(sys.platform != "win32", reason="inject.py 是 Win32 实现")
def test_windows_adapter_forwards_to_inject(monkeypatch):
    """WindowsAdapter 必须转发到 inject 的函数对象（保证 monkeypatch 生效）。"""
    from voxtap_win import inject
    from voxtap_win.platform.windows import WindowsAdapter

    calls = []
    monkeypatch.setattr(inject, "inject_text",
                        lambda text, method="auto": (calls.append(text) or True, "mock"))
    monkeypatch.setattr(inject, "move_cursor", lambda dx, dy: calls.append((dx, dy)))
    monkeypatch.setattr(inject, "cursor_snapshot", lambda: {"x": 1, "y": 2, "w": 3, "h": 4})
    shortcuts = []
    monkeypatch.setattr(inject, "send_vk_sequence",
                        lambda vks: (shortcuts.append(list(vks)) or True))
    wheels = []
    monkeypatch.setattr(inject, "scroll_wheel",
                        lambda delta, horizontal=False: (wheels.append(
                            (delta, horizontal)) or True))

    a = WindowsAdapter()
    assert a.inject_text("hi") == (True, "mock")
    assert a.move_cursor(5, -2) is None
    assert a.cursor_snapshot() == {"x": 1, "y": 2, "w": 3, "h": 4}
    assert calls == ["hi", (5, -2)]
    assert a.send_shortcut("mission_control") is True
    assert shortcuts == [[0x5B, 0x09]]
    assert a.send_shortcut("volumeup") is True
    assert a.send_shortcut("volumedown") is True
    assert shortcuts[-2:] == [[0xAF], [0xAE]]
    assert a.send_shortcut("unknown") is False
    assert a.scroll_wheel(3) is True
    assert a.scroll_wheel(-2, horizontal=True) is True
    assert wheels == [(3, False), (-2, True)]


def test_factory_selects_by_platform(monkeypatch):
    monkeypatch.delenv("VOXTAP_PLATFORM", raising=False)
    monkeypatch.setattr(plat.sys, "platform", "win32")
    assert plat._default_name() == "windows"
    monkeypatch.setattr(plat.sys, "platform", "darwin")
    assert plat._default_name() == "macos"
    monkeypatch.setattr(plat.sys, "platform", "linux")
    assert plat._default_name() == "linux"


@pytest.mark.parametrize("value,expected", [
    ("win", "windows"), ("Windows", "windows"),
    ("mac", "macos"), ("darwin", "macos"), ("macos", "macos"),
    ("linux", "linux"),
])
def test_factory_env_override(monkeypatch, value, expected):
    monkeypatch.setenv("VOXTAP_PLATFORM", value)
    assert plat._default_name() == expected


def test_factory_returns_singleton(monkeypatch):
    monkeypatch.setenv("VOXTAP_PLATFORM", "linux")
    a = plat.get_adapter(refresh=True)
    b = plat.get_adapter()
    assert a is b
    assert a.name == "linux"


def test_linux_adapter_degrades_gracefully(monkeypatch):
    """Linux 占位：光标读取返回 None（让上层降级），注入抛明确错误。"""
    monkeypatch.setenv("VOXTAP_PLATFORM", "linux")
    a = plat.get_adapter(refresh=True)
    assert a.get_cursor_pos() is None
    assert a.cursor_snapshot() is None
    assert a.set_cursor_pos(1, 2) is False
    with pytest.raises(NotImplementedError):
        a.inject_text("hi")
    with pytest.raises(NotImplementedError):
        a.move_cursor(1, 1)
    with pytest.raises(NotImplementedError):
        a.send_shortcut("mission_control")


def test_macos_combo_sets_event_flags():
    """Cmd+Return 必须带 Command flag，且 Cmd 自身走 FlagsChanged。"""
    from voxtap_win.platform.macos import (
        MacOSAdapter, _K_COMMAND, _K_RETURN,
    )

    class FakeEvent:
        def __init__(self, kind):
            self.kind = kind
            self.flags = 0
            self.keycode = None
            self.down = None

    class FakeQuartz:
        kCGHIDEventTap = 0
        kCGEventFlagMaskCommand = 0x10
        kCGEventFlagMaskShift = 0x02
        kCGEventFlagMaskAlternate = 0x20
        kCGEventFlagMaskControl = 0x01
        kCGEventFlagMaskAlphaShift = 0x08
        kCGEventFlagsChanged = "flags"

        def __init__(self):
            self.events = []

        def CGEventCreate(self, source=None):
            return FakeEvent("flags")

        def CGEventCreateKeyboardEvent(self, source, keycode, down):
            ev = FakeEvent("key")
            ev.keycode, ev.down = keycode, down
            return ev

        def CGEventSetFlags(self, ev, flags):
            ev.flags = flags

        def CGEventSetType(self, ev, event_type):
            ev.kind = event_type

        def CGEventPost(self, tap, ev):
            self.events.append(ev)

    adapter = MacOSAdapter.__new__(MacOSAdapter)
    adapter.q = FakeQuartz()
    assert adapter.send_vk_sequence([_K_COMMAND, _K_RETURN]) is True

    cmd = FakeQuartz.kCGEventFlagMaskCommand
    keys = [(e.keycode, e.down, e.flags)
            for e in adapter.q.events if e.kind == "key"]
    flags = [e.flags for e in adapter.q.events if e.kind == "flags"]
    assert keys == [(_K_RETURN, True, cmd), (_K_RETURN, False, cmd)]
    assert flags == [cmd, 0]

    # 语义手势 → 平台快捷键（Cmd+= 放大）
    adapter.q.events.clear()
    assert adapter.send_shortcut("zoom_in") is True
    keys = [(e.keycode, e.down, e.flags)
            for e in adapter.q.events if e.kind == "key"]
    assert keys == [(0x18, True, cmd), (0x18, False, cmd)]
    # 三指上滑/下滑 → macOS 音量键
    adapter.q.events.clear()
    assert adapter.send_shortcut("volumeup") is True
    keys = [(e.keycode, e.down) for e in adapter.q.events if e.kind == "key"]
    assert keys == [(0x48, True), (0x48, False)]
    adapter.q.events.clear()
    assert adapter.send_shortcut("volumedown") is True
    keys = [(e.keycode, e.down) for e in adapter.q.events if e.kind == "key"]
    assert keys == [(0x49, True), (0x49, False)]
    assert adapter.send_shortcut("not_a_gesture") is False


def test_trackpad_perform_delegates_to_adapter():
    from voxtap_win import trackpad

    class FakeAdapter:
        name = "windows"

        def __init__(self):
            self.calls = []

        def send_shortcut(self, name):
            self.calls.append(name)
            return name in trackpad.ACTIONS

    a = FakeAdapter()
    assert trackpad.perform(a, "space_left", "win") is True
    assert trackpad.perform(a, "volumeup", "win") is True
    assert trackpad.perform(a, "volumedown", "win") is True
    assert trackpad.perform(a, "unknown", "win") is False
    assert a.calls == ["space_left", "volumeup", "volumedown"]
    assert trackpad.normalize_mode("mac") == "mac"
    assert trackpad.normalize_mode("windows") == "win"


@pytest.mark.skipif(sys.platform != "win32", reason="inject.py 是 Win32 实现")
def test_windows_smooth_scroll_keeps_remainder(monkeypatch):
    from voxtap_win import inject
    from voxtap_win.platform.windows import WindowsAdapter

    wheels = []
    monkeypatch.setattr(inject, "scroll_wheel",
                        lambda delta, horizontal=False: (wheels.append(
                            (delta, horizontal)) or True))
    a = WindowsAdapter()
    # 不足一档（40px）不发，余量保留
    assert a.scroll_pixels(0, 30) is True
    assert wheels == []
    assert a.scroll_pixels(0, 15) is True
    # dy_px 正方向（手指上滑）= 页面上滑 → 对应负滚轮档位（内容向上）
    assert wheels == [(-1, False)]
    # 余量 5px 继续累积；横向同理
    assert a.scroll_pixels(0, 35) is True
    assert wheels[-1] == (-1, False)
    assert a.scroll_pixels(-42, 0) is True
    assert wheels[-1] == (-1, True)


def test_macos_smooth_scroll_uses_pixel_unit():
    from voxtap_win.platform.macos import MacOSAdapter

    class FakeEvent:
        def __init__(self, kind):
            self.kind = kind
            self.unit = None
            self.count = None
            self.values = None

    class FakeQuartz:
        kCGHIDEventTap = 0
        kCGEventFlagMaskCommand = 0x10
        kCGEventFlagMaskShift = 0x02
        kCGEventFlagMaskAlternate = 0x20
        kCGEventFlagMaskControl = 0x01
        kCGEventFlagMaskAlphaShift = 0x08
        kCGEventFlagMaskSecondaryFn = 0
        kCGScrollEventUnitLine = 1
        kCGScrollEventUnitPixel = 0

        def __init__(self):
            self.events = []

        def CGEventCreateScrollWheelEvent(self, source, unit, count, *values):
            ev = FakeEvent("scroll")
            ev.unit = unit
            ev.count = count
            ev.values = values
            return ev

        def CGEventPost(self, tap, ev):
            self.events.append(ev)

    adapter = MacOSAdapter.__new__(MacOSAdapter)
    adapter.q = FakeQuartz()
    # 1px 以下累积不发
    assert adapter.scroll_pixels(0, 0.4) is True
    assert adapter.q.events == []
    assert adapter.scroll_pixels(0, 2.0) is True
    assert len(adapter.q.events) == 1
    ev = adapter.q.events.pop()
    assert ev.unit == FakeQuartz.kCGScrollEventUnitPixel
    assert ev.count == 2
    # 纵向 -iy、横向 -ix；余量 0.4px 保留到下一帧
    assert ev.values == (-2, 0)
    assert adapter.scroll_pixels(-3.5, 0.4) is True
    ev = adapter.q.events.pop()
    assert ev.values == (0, 3)
    # 余量持续累积：此时 x 余 -0.5、y 余 0.8（0.4+0.4）
    # x 补 0.5 刚好归零不发；y 补 0.1 → 0.9 仍不足 1px
    assert adapter.scroll_pixels(0.5, 0.1) is True
    assert adapter.q.events == []
    # y 再补 0.2 → 1.1 发 1px（余 0.1）
    assert adapter.scroll_pixels(0, 0.2) is True
    ev = adapter.q.events.pop()
    assert ev.values == (-1, 0)
