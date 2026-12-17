# -*- coding: utf-8 -*-
"""弱网指针链路：累计快照校验（迟到丢弃 / 缺口 resync 不回放）与抖动缓冲。"""
from __future__ import annotations

import json

from voxtap_win.input_session import InputSession
from voxtap_win.pointer_buffer import PointerJitterBuffer
from voxtap_win.protocol import PacketType, pack, pack_ctrl
from voxtap_win.runtime import ServerRuntime


class _MoveAdapter:
    name = "win"

    def __init__(self):
        self.moves: list[tuple[int, int]] = []

    def move_cursor(self, dx: int, dy: int) -> None:
        self.moves.append((dx, dy))

    def mouse_button(self, name: str, down: bool) -> bool:
        return True


def test_snapshot_in_sync_accepts_and_tracks_baseline():
    sess = InputSession("d1")
    # 手机第一帧 ps=1，累计 ax=3/ay=2
    assert sess.should_accept({"k": "move", "dx": 3, "dy": 2,
                               "ps": 1, "ax": 3, "ay": 2}, 1)
    assert (sess._last_ptr_seq, sess._acc_x, sess._acc_y) == (1, 3, 2)
    assert sess.stats["resync"] == 0
    # 第二帧连续：3+(-1)=2, 2+4=6
    assert sess.should_accept({"k": "move", "dx": -1, "dy": 4,
                               "ps": 2, "ax": 2, "ay": 6}, 2)
    assert sess.stats["resync"] == 0
    assert (sess._acc_x, sess._acc_y) == (2, 6)


def test_late_pointer_frame_dropped():
    sess = InputSession("d2")
    sess.should_accept({"k": "move", "dx": 3, "dy": 0,
                        "ps": 5, "ax": 3, "ay": 0}, 1)
    # 迟到帧：ps 回退到 4，必须丢弃，避免旧增量反向拉扯光标
    assert not sess.should_accept({"k": "move", "dx": 9, "dy": 0,
                                   "ps": 4, "ax": 12, "ay": 0}, 2)
    assert sess.last_reject_reason == "late_pointer"
    assert sess.stats["late"] == 1
    assert sess.accepted_count == 1


def test_gap_resyncs_without_replaying_history():
    sess = InputSession("d3")
    sess.should_accept({"k": "move", "dx": 2, "dy": 0,
                        "ps": 1, "ax": 2, "ay": 0}, 1)
    # ps=3 说明 ps=2 丢了；手机累计 ax=9 已包含丢失帧的位移。
    # 电脑端只把基线对齐到 9，注入本帧 dx=2，绝不补发丢失的 7。
    assert sess.should_accept({"k": "move", "dx": 2, "dy": 0,
                               "ps": 3, "ax": 9, "ay": 0}, 2)
    assert sess.stats["resync"] == 1
    assert (sess._acc_x, sess._last_ptr_seq) == (9, 3)
    assert sess.accepted_count == 2


def test_legacy_events_without_snapshot_unchanged():
    sess = InputSession("d4")
    assert sess.should_accept({"k": "move", "dx": 5, "dy": 5}, 1)
    assert sess.should_accept({"k": "move", "dx": 5, "dy": 5}, 2)
    assert sess.stats["late"] == 0 and sess.stats["resync"] == 0
    assert sess.accepted_count == 2


def test_reset_pointer_frame_after_reconnect():
    sess = InputSession("d5")
    sess.should_accept({"k": "move", "dx": 5, "dy": 0,
                        "ps": 10, "ax": 5, "ay": 0}, 1)
    sess.reset_pointer_frame()
    # 手机重连后从 ps=1/ax=1 重新计数，应被接受而不是当成迟到
    assert sess.should_accept({"k": "move", "dx": 1, "dy": 0,
                               "ps": 1, "ax": 1, "ay": 0}, 2)
    assert sess.stats["late"] == 0


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def advance(self, dt):
        self.t += dt


def test_jitter_buffer_conserves_displacement_and_respects_window():
    clock = _Clock()
    buf = PointerJitterBuffer(window_ms=30, now=clock)
    buf.push(2, 1)
    buf.push(3, -1)
    # 窗口未满，不吐
    clock.advance(0.02)
    assert buf.pop() is None
    # 攒够窗口：一次性吐出累加值 5/0
    clock.advance(0.011)
    assert buf.pop() == (5, 0)
    assert buf.pop() is None


def test_jitter_buffer_clear_discards_pending():
    clock = _Clock()
    buf = PointerJitterBuffer(window_ms=30, now=clock)
    buf.push(7, 7)
    assert buf.buffered == (7, 7)
    buf.clear()
    assert buf.buffered == (0, 0)
    clock.advance(1.0)
    assert buf.pop() is None


def _move_packet(seq, dx, dy, ps=None, ax=None, ay=None):
    ev = {"k": "move", "dx": dx, "dy": dy}
    if ps is not None:
        ev.update(ps=ps, ax=ax, ay=ay)
    return pack(PacketType.INPUT, seq, json.dumps(ev).encode())


def test_runtime_weak_quality_buffers_move_good_injects_immediately():
    adapter = _MoveAdapter()
    rt = ServerRuntime(adapter=adapter)

    # good 档：move 立即注入，无缓冲
    rt._on_packet(_move_packet(1, 4, 5, ps=1, ax=4, ay=5), "dev-w")
    assert adapter.moves == [(4, 5)]
    assert "dev-w" not in rt._pointer_buffers

    # 切到 weak：move 进入抖动缓冲，不立即注入
    rt._on_packet(pack_ctrl({"cmd": "link.state", "quality": "weak"}), "dev-w")
    rt._on_packet(_move_packet(2, 3, 3, ps=2, ax=7, ay=8), "dev-w")
    rt._on_packet(_move_packet(3, 2, 2, ps=3, ax=9, ay=10), "dev-w")
    assert adapter.moves == [(4, 5)]           # 未新增
    buf = rt._pointer_buffers["dev-w"]
    assert buf.buffered == (5, 5)              # 位移守恒，攒着待吐

    # 手动把缓冲窗口打开并触发吐出（定时 loop 在 serve() 里跑，这里直接验逻辑）
    buf._opened_at -= 1.0
    out = buf.pop()
    assert out == (5, 5)

    # 回到 good：残留余量被清空，后续 move 立即注入
    rt._on_packet(pack_ctrl({"cmd": "link.state", "quality": "good"}), "dev-w")
    rt._on_packet(_move_packet(4, 1, 1, ps=4, ax=10, ay=11), "dev-w")
    assert adapter.moves == [(4, 5), (1, 1)]


def test_runtime_link_resume_resets_pointer_baseline_on_both_sides():
    adapter = _MoveAdapter()
    rt = ServerRuntime(adapter=adapter)
    rt._on_packet(pack_ctrl({
        "cmd": "link.state", "quality": "severe"}), "dev-r")
    rt._on_packet(pack_ctrl({
        "cmd": "link.resume", "force": True}), "dev-r")
    sess = rt._sessions["dev-r"]
    # 手机侧重置帧计数后，ps 从 1 重新计数必须被接受
    assert rt._on_packet(_move_packet(5, 2, 2, ps=1, ax=2, ay=2), "dev-r") is None
    assert sess.last_reject_reason == ""
