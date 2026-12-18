# -*- coding: utf-8 -*-
"""运行时回调：手机调试日志转发、输入事件回调、注入方式传递。"""
from __future__ import annotations

import json

from voxtap_win.protocol import PacketType, pack, pack_ctrl
from voxtap_win.runtime import ServerRuntime


class _FakeAdapter:
    name = "win"

    def __init__(self):
        self.calls: list[tuple] = []

    def inject_text(self, text: str, method: str = "auto"):
        self.calls.append(("text", text, method))
        return True, method

    def mouse_button(self, name: str, down: bool) -> bool:
        self.calls.append(("button", name, down))
        return True


def test_debug_ctrl_forwards_lines_to_callback():
    rt = ServerRuntime(adapter=_FakeAdapter())
    got: list[tuple] = []
    rt.on_debug = lambda lines, dev: got.append((lines, dev))
    rt._on_packet(pack_ctrl({"cmd": "debug", "app": "android",
                             "lines": ["line-1", "line-2", " "]}), "dev123")
    assert got == [(["line-1", "line-2"], "dev123")]


def test_debug_ctrl_without_callback_logs_a_few_lines():
    rt = ServerRuntime(adapter=_FakeAdapter())
    logs: list[str] = []
    rt.log = logs.append
    rt._on_packet(pack_ctrl({"cmd": "debug", "lines": ["hello-debug"]}))
    assert any("手机调试" in line and "hello-debug" in line for line in logs)


def test_input_event_emits_callback():
    rt = ServerRuntime(adapter=_FakeAdapter())
    got: list[tuple] = []
    rt.on_input = lambda ev, dev: got.append((ev, dev))
    pkt = pack(PacketType.INPUT, 1,
               json.dumps({"k": "button", "b": "left", "d": True}).encode())
    rt._on_packet(pkt, "dev9")
    assert len(got) == 1
    ev, dev = got[0]
    assert ev["k"] == "button" and ev["b"] == "left" and ev["d"] is True
    assert dev == "dev9"


def test_text_packet_uses_inject_mode():
    adapter = _FakeAdapter()
    rt = ServerRuntime(adapter=adapter, inject_mode="type")
    texts: list[tuple] = []
    rt.on_text = lambda text, ok, how: texts.append((text, ok, how))
    rt._on_packet(pack(PacketType.TEXT, 1, "你好".encode("utf-8")))
    assert adapter.calls == [("text", "你好", "type")]
    assert texts == [("你好", True, "type")]

    rt.inject_mode = "paste"
    rt._on_packet(pack(PacketType.TEXT, 2, b"abc"))
    assert adapter.calls[-1] == ("text", "abc", "paste")


def _btn(name: str, down: bool, seq: int):
    return pack(PacketType.INPUT, seq,
                json.dumps({"k": "button", "b": name, "d": down}).encode())


def test_stray_button_up_is_dropped():
    """孤立的抬键（无按下配对）不能注入。

    回归：手机端语音开关/屏幕旋转时防御性释放，曾无条件发 right-up，
    Windows 应用（Notepad3）把 WM_RBUTTONUP 当成右键点击弹出菜单。
    """
    adapter = _FakeAdapter()
    rt = ServerRuntime(adapter=adapter)
    for seq, name in enumerate(("right", "left", "middle"), start=1):
        rt._on_packet(_btn(name, False, seq), "dev9")
    assert adapter.calls == []


def test_paired_button_down_up_is_injected_once():
    adapter = _FakeAdapter()
    rt = ServerRuntime(adapter=adapter)
    rt._on_packet(_btn("right", True, 1), "dev9")
    rt._on_packet(_btn("right", False, 2), "dev9")
    rt._on_packet(_btn("right", False, 3), "dev9")  # 重复抬起：丢弃
    assert adapter.calls == [("button", "right", True),
                             ("button", "right", False)]


def test_release_all_buttons_on_disconnect_and_reset():
    adapter = _FakeAdapter()
    rt = ServerRuntime(adapter=adapter)
    rt._on_packet(_btn("left", True, 1), "dev9")
    rt._release_all_buttons()
    assert adapter.calls == [("button", "left", True),
                             ("button", "left", False)]
    # 清空后，再来一次孤立的抬起也要丢弃
    adapter.calls.clear()
    rt._on_packet(_btn("left", False, 2), "dev9")
    assert adapter.calls == []
