# -*- coding: utf-8 -*-
"""输入会话：模式互斥、弱网暂停、冷却、去重与运行时联动。"""
from __future__ import annotations

import json
import time

from voxtap_win.input_session import (
    RESUME_COOLDOWN_SEC, InputMode, InputSession, LinkQuality,
)
from voxtap_win.protocol import PacketType, pack, pack_ctrl
from voxtap_win.runtime import ServerRuntime


class _FakeAdapter:
    name = "win"

    def __init__(self):
        self.calls: list[tuple] = []

    def mouse_button(self, name: str, down: bool) -> bool:
        self.calls.append((name, down))
        return True


def test_modes_are_mutually_exclusive():
    sess = InputSession("dev-a")
    assert sess.mode is InputMode.TOUCHPAD
    assert sess.should_accept({"k": "move", "dx": 1, "dy": 0}, 1)

    assert sess.update_mode("airmouse") is InputMode.AIRMOUSE
    # 手机上报的模式和会话模式不一致：指针事件丢弃
    assert not sess.should_accept({"k": "move", "m": "touchpad"}, 2)
    assert sess.should_accept({"k": "move", "m": "airmouse"}, 3)
    assert not sess.should_accept({"k": "wheel", "m": "touchpad", "n": 1}, 4)

    sess.update_mode("off")
    assert not sess.should_accept({"k": "move"}, 5)
    assert not sess.should_accept({"k": "gesture", "g": "show_desktop"}, 6)


def test_buttons_macro_and_text_ignore_mode_and_pause():
    sess = InputSession("dev-a")
    sess.update_mode("off")
    sess.pause_pointer("test")
    assert sess.should_accept({"k": "button", "b": "left", "d": True}, 1)
    assert sess.should_accept({"k": "macro", "m": "home"}, 2)
    assert sess.should_accept({"k": "text", "t": "hello"}, 3)
    assert not sess.should_accept({"k": "move", "dx": 1}, 4)


def test_severe_link_auto_pauses_and_resume_needs_force():
    sess = InputSession("dev-b")
    assert sess.update_link("weak", "rtt=280") is LinkQuality.WEAK
    assert not sess.pointer_paused
    assert sess.should_accept({"k": "move", "dx": 2}, 1)

    assert sess.update_link("severe", "rtt=900") is LinkQuality.SEVERE
    assert sess.pointer_paused
    assert not sess.should_accept({"k": "move", "dx": 3}, 2)
    assert sess.should_accept({"k": "button", "b": "right", "d": True}, 3)

    # 冷却期内不能恢复；force 可立即恢复
    assert not sess.resume_pointer()
    assert sess.resume_pointer(force=True)
    assert not sess.pointer_paused
    assert sess.should_accept({"k": "move", "dx": 4}, 4)


def test_ten_second_cooldown_expires(monkeypatch):
    assert RESUME_COOLDOWN_SEC == 10.0
    sess = InputSession("dev-c")
    sess.pause_pointer("weak")
    assert sess.resume_cooldown_until > time.monotonic()

    # 模拟 10 秒过去
    sess.resume_cooldown_until = time.monotonic() - 0.01
    assert sess.resume_pointer()
    assert sess.resume_cooldown_until == 0.0


def test_seq_dedup_and_event_counts():
    sess = InputSession("dev-d")
    assert sess.should_accept({"k": "button", "b": "left"}, 100) is True
    assert sess.should_accept({"k": "button", "b": "left"}, 100) is False
    assert sess.should_accept({"k": "move", "dx": 1}, 101) is True
    assert sess.event_count == 3
    assert sess.accepted_count == 2
    assert sess.rejected_count == 1
    assert sess.duplicate_count == 1
    summary = sess.summary()
    assert summary["mode"] == "touchpad"
    assert summary["quality"] == "good"
    assert summary["pointer_paused"] is False
    assert summary["late"] == 0 and summary["resync"] == 0
    # 分层 Tooltip 字段存在
    assert {"rtt", "jitter", "loss", "recover_progress", "released"} <= summary.keys()


def test_runtime_filters_pointer_by_mode_and_keeps_buttons():
    adapter = _FakeAdapter()
    rt = ServerRuntime(adapter=adapter)
    got: list[tuple] = []
    rt.on_input = lambda ev, dev: got.append((ev, dev))

    rt._on_packet(pack_ctrl({"cmd": "input.mode", "mode": "airmouse"}), "dev-a")
    assert rt._sessions["dev-a"].mode is InputMode.AIRMOUSE

    rejected = pack(PacketType.INPUT, 11, json.dumps(
        {"k": "move", "m": "touchpad", "dx": 8}).encode())
    rt._on_packet(rejected, "dev-a")
    assert got == []

    accepted = pack(PacketType.INPUT, 12, json.dumps(
        {"k": "button", "b": "left", "d": True}).encode())
    rt._on_packet(accepted, "dev-a")
    assert len(got) == 1 and got[0][0]["k"] == "button"
    assert adapter.calls == [("left", True)]


def test_runtime_link_commands_and_status_summary():
    rt = ServerRuntime(adapter=_FakeAdapter())
    statuses: list[dict] = []
    rt.on_status = statuses.append

    rt._on_packet(pack_ctrl({
        "cmd": "link.state", "quality": "severe", "reason": "rtt=900",
    }), "dev-b")
    sess = rt._sessions["dev-b"]
    assert sess.pointer_paused is True
    dev_summary = statuses[-1]["input_sessions"]["dev-b"]
    assert dev_summary["mode"] == "touchpad"
    assert dev_summary["quality"] == "severe"
    assert dev_summary["pointer_paused"] is True
    assert dev_summary["late"] == 0 and dev_summary["resync"] == 0

    # 冷却期内恢复被拒；force 恢复后状态摘要同步更新
    rt._on_packet(pack_ctrl({"cmd": "link.resume"}), "dev-b")
    assert sess.pointer_paused is True
    rt._on_packet(pack_ctrl({"cmd": "link.resume", "force": True}), "dev-b")
    assert sess.pointer_paused is False
    assert statuses[-1]["input_sessions"]["dev-b"]["pointer_paused"] is False
