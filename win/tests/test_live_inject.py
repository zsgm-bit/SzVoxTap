# -*- coding: utf-8 -*-
"""识别直接上屏（live inject）与运行时后处理 / 剪贴板兜底。"""
from __future__ import annotations

import asyncio

from voxtap_win import runtime as rt_mod
from voxtap_win import transcripts
from voxtap_win.live_inject import (
    LiveInjector, common_prefix_len, diff_update, utf16_len,
)
from voxtap_win.protocol import pack_ctrl
from voxtap_win.runtime import ServerRuntime

import pytest


@pytest.fixture(autouse=True)
def _isolate_config(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    transcripts.reset_store()
    yield
    transcripts.reset_store()


# ---------------------------------------------------------------- 纯逻辑
def test_utf16_len_counts_surrogate_pairs():
    assert utf16_len("abc") == 3
    assert utf16_len("a😀b") == 4
    assert utf16_len("") == 0


def test_common_prefix_len_and_diff_update():
    assert common_prefix_len("abc", "abd") == 2
    assert diff_update("你好", "你好世界") == (0, "世界")
    assert diff_update("你好世界", "你好，世界。") == (2, "，世界。")
    assert diff_update("abc", "") == (3, "")
    assert diff_update("", "abc") == (0, "abc")
    assert diff_update("same", "same") == (0, "")
    # 退格按 UTF-16 码元计数：emoji 占 2 个
    assert diff_update("a😀", "ab") == (2, "b")


# ---------------------------------------------------------------- LiveInjector
class _Adapter:
    name = "fake"

    def __init__(self, inject_ok=True, backspace_ok=True, same=True,
                 snapshot=None):
        self.typed: list[str] = []
        self.backspaces: list[int] = []
        self.clipboard: list[str] = []
        self.inject_ok = inject_ok
        self.backspace_ok = backspace_ok
        self.same = same
        self.snapshot = snapshot
        self.methods: list[str] = []
        self.buf = ""

    def inject_text(self, text, method="auto"):
        self.methods.append(method)
        if not self.inject_ok:
            return False, method
        self.typed.append(text)
        self.buf += text
        return True, method

    def backspace(self, n):
        if not self.backspace_ok:
            return False
        self.backspaces.append(n)
        self.buf = self.buf[:-n] if n else self.buf
        return True

    def focus_snapshot(self):
        return self.snapshot

    def same_target(self, snap):
        return self.same

    def set_clipboard(self, text):
        self.clipboard.append(text)
        return True


def test_live_injector_only_types_diff_and_fixes_tail():
    a = _Adapter()
    live = LiveInjector(a)
    assert live.update("你好") is True
    assert live.update("你好世界") is True
    assert live.update("你号世界") is True
    # 公共前缀只有「你」，退掉「好世界」再补「号世界」
    assert a.typed == ["你好", "世界", "号世界"]
    assert a.backspaces == [3]
    assert a.buf == "你号世界"
    assert a.methods == ["type", "type", "type"]
    assert live.committed == "你号世界"


def test_live_injector_final_patch_does_not_retype_whole_text():
    a = _Adapter()
    live = LiveInjector(a)
    assert live.update("你好世界") is True
    # 最终修正只补标点：退掉「世界」再补「，世界。」
    assert live.update("你好，世界。") is True
    assert a.typed == ["你好世界", "，世界。"]
    assert a.backspaces == [2]
    assert a.buf == "你好，世界。"
    assert live.deactivate() == "你好，世界。"
    assert not live.active
    assert live.update("再补") is False


def test_live_injector_aborts_when_target_focus_changed():
    a = _Adapter(same=False)
    live = LiveInjector(a, target={"fg": 1, "focus": 2})
    assert live.update("你好") is False
    assert a.typed == [] and a.backspaces == []
    assert live.aborted and not live.active
    assert live.update("你好世界") is False


def test_live_injector_rollback_uses_utf16_length():
    a = _Adapter()
    live = LiveInjector(a)
    assert live.update("ab😀") is True
    assert live.rollback() is True
    # "ab😀" = 1 + 1 + 2 个 UTF-16 码元
    assert a.backspaces == [4]
    assert live.committed == ""
    assert not live.has_committed


def test_live_injector_failed_type_stops_further_updates():
    a = _Adapter(inject_ok=False)
    live = LiveInjector(a)
    assert live.update("你好") is False
    assert live.failed and not live.active
    assert live.update("你好世界") is False
    assert a.typed == []


def test_live_injector_falls_back_to_vk_backspace():
    class _LegacyAdapter:
        def __init__(self):
            self.vks: list[list[int]] = []

        def inject_text(self, text, method="auto"):
            return True, method

        def send_vk_sequence(self, vks):
            self.vks.append(list(vks))
            return True

    a = _LegacyAdapter()
    live = LiveInjector(a)
    assert live.update("ab") is True
    assert live.update("ac") is True
    assert a.vks == [[0x08]]


# ---------------------------------------------------------------- 运行时
class _LiveAsrSession:
    instances: list["_LiveAsrSession"] = []
    final_text = "你好世界。"

    def __init__(self, engine_name="doubao_api", verbose=False,
                 on_partial=None, lang="zh"):
        self.engine_name = engine_name
        self.lang = lang
        self.on_partial = on_partial
        self.pcm = bytearray()
        self.final = type(self).final_text
        self.closed = False
        self.cancelled = False
        _LiveAsrSession.instances.append(self)

    def open(self):
        return self

    def push(self, pcm: bytes):
        self.pcm.extend(pcm)

    def finish(self, timeout=20.0):
        return self.final

    def cancel(self):
        self.cancelled = True

    def close(self):
        self.closed = True


async def _wait_for(cond, timeout=2.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not cond():
        if loop.time() > deadline:
            raise AssertionError("等待条件超时")
        await asyncio.sleep(0.01)


def _make_runtime(adapter, **kwargs):
    rt = ServerRuntime(adapter=adapter, **kwargs)
    rt._asr_lock = asyncio.Lock()
    rt._voice_end_lock = asyncio.Lock()
    return rt


def test_live_inject_runtime_partials_then_final_patch(tmp_path, monkeypatch):
    _LiveAsrSession.instances = []
    _LiveAsrSession.final_text = "你好世界。"
    monkeypatch.setattr(rt_mod, "AsrSession", _LiveAsrSession)
    hot = tmp_path / "hotwords.txt"
    hot.write_text("你好 -> 您好\n", encoding="utf-8")
    adapter = _Adapter(snapshot={"fg": 10, "focus": 11})
    rt = _make_runtime(adapter, live_inject=True, hotwords_path=str(hot))
    emitted: list[tuple] = []
    rt.on_text = lambda text, ok, how: emitted.append((text, ok, how))

    async def run():
        rt._on_packet(pack_ctrl({"cmd": "rec_start"}))
        await _wait_for(lambda: rt._asr is not None)
        session = rt._asr
        session.on_partial("你好")
        session.on_partial("你好世界")
        # 中间结果逐字上屏（不经过后处理，只补差异）
        assert adapter.typed == ["你好", "世界"]
        assert adapter.backspaces == []
        assert adapter.buf == "你好世界"

        rt._on_packet(pack_ctrl({"cmd": "rec_stop"}))
        await _wait_for(lambda: emitted)
        # 最终修正（热词 + 标点）只改差异：退 4 个码元再补「您好世界。」
        assert adapter.backspaces == [4]
        assert adapter.typed == ["你好", "世界", "您好世界。"]
        assert adapter.buf == "您好世界。"
        assert emitted == [("您好世界。", True, "live")]
        assert rt._asr is None and rt._live is None
        assert session.closed and not session.cancelled

    asyncio.run(run())


def test_live_inject_runtime_cancel_rolls_back_typed_text(monkeypatch):
    _LiveAsrSession.instances = []
    monkeypatch.setattr(rt_mod, "AsrSession", _LiveAsrSession)
    adapter = _Adapter()
    rt = _make_runtime(adapter, live_inject=True)
    emitted: list[tuple] = []
    rt.on_text = lambda *args: emitted.append(args)
    logs: list[str] = []
    rt.log = logs.append

    async def run():
        rt._on_packet(pack_ctrl({"cmd": "rec_start"}))
        await _wait_for(lambda: rt._asr is not None)
        rt._asr.on_partial("你好")
        assert adapter.buf == "你好"
        rt._on_packet(pack_ctrl({"cmd": "cancel"}))
        await _wait_for(lambda: rt._asr is None and adapter.backspaces)
        # 取消时退格撤回已上屏文字
        assert adapter.backspaces == [2]
        assert adapter.buf == ""
        assert emitted == []
        assert rt._live is None
        assert any("已撤回实时上屏文字" in line for line in logs)

    asyncio.run(run())


def test_live_inject_target_changed_falls_back_to_clipboard(monkeypatch):
    _LiveAsrSession.instances = []
    _LiveAsrSession.final_text = "你好世界。"
    monkeypatch.setattr(rt_mod, "AsrSession", _LiveAsrSession)
    adapter = _Adapter(same=False, snapshot={"fg": 10, "focus": 11})
    rt = _make_runtime(adapter, live_inject=True)
    emitted: list[tuple] = []
    rt.on_text = lambda text, ok, how: emitted.append((text, ok, how))

    async def run():
        rt._on_packet(pack_ctrl({"cmd": "rec_start"}))
        await _wait_for(lambda: rt._asr is not None)
        rt._asr.on_partial("你好")
        # 焦点已变化：不往别的窗口打字
        assert adapter.typed == []
        rt._on_packet(pack_ctrl({"cmd": "rec_stop"}))
        await _wait_for(lambda: emitted)
        assert emitted == [("你好世界。", False, "clipboard")]
        assert adapter.clipboard == ["你好世界。"]
        assert adapter.typed == []

    asyncio.run(run())


def test_live_inject_disabled_keeps_single_final_inject(monkeypatch):
    _LiveAsrSession.instances = []
    _LiveAsrSession.final_text = "你好世界。"
    monkeypatch.setattr(rt_mod, "AsrSession", _LiveAsrSession)
    adapter = _Adapter()
    rt = _make_runtime(adapter, live_inject=False)
    emitted: list[tuple] = []
    rt.on_text = lambda text, ok, how: emitted.append((text, ok, how))

    async def run():
        rt._on_packet(pack_ctrl({"cmd": "rec_start"}))
        await _wait_for(lambda: rt._asr is not None)
        rt._asr.on_partial("你好")
        assert adapter.typed == []
        rt._on_packet(pack_ctrl({"cmd": "rec_stop"}))
        await _wait_for(lambda: emitted)
        assert emitted == [("你好世界。", True, "type")]
        assert adapter.typed == ["你好世界。"]
        assert adapter.backspaces == []

    asyncio.run(run())


def test_inject_failure_copies_text_to_clipboard():
    adapter = _Adapter(inject_ok=False)
    rt = ServerRuntime(adapter=adapter, inject_mode="type")
    emitted: list[tuple] = []
    rt.on_text = lambda text, ok, how: emitted.append((text, ok, how))
    asyncio.run(rt._inject_recognized_text("别丢"))
    assert adapter.typed == []
    assert adapter.clipboard == ["别丢"]
    assert emitted == [("别丢", False, "clipboard")]


def test_postprocess_hotwords_punctuation_and_smart(tmp_path):
    hot = tmp_path / "hotwords.txt"
    hot.write_text("vox tap -> szVoxTap\n", encoding="utf-8")
    rt = ServerRuntime(adapter=_Adapter(), hotwords_path=str(hot),
                       punctuation="remove_trailing")
    out = asyncio.run(rt._postprocess("vox tap 结束！"))
    assert out == "szVoxTap 结束"

    # 智能整理返回 rewrite 时替换正文，并再次套用热词/标点
    rt.smart = True
    rt.post.organize = lambda text, timeout=15.0: (
        "rewrite", "整理后的 vox tap。")
    out = asyncio.run(rt._postprocess("原文"))
    assert out == "整理后的 szVoxTap"
    # same 时保留原文
    rt.post.organize = lambda text, timeout=15.0: ("same", "")
    assert asyncio.run(rt._postprocess("vox tap！")) == "szVoxTap"


def test_always_on_utterance_uses_postprocess(monkeypatch):
    _LiveAsrSession.instances = []
    _LiveAsrSession.final_text = "vox tap 结束！"
    monkeypatch.setattr(rt_mod, "AsrSession", _LiveAsrSession)
    adapter = _Adapter()
    rt = ServerRuntime(adapter=adapter, punctuation="remove_trailing")
    rt.set_postproc(None, "remove_trailing")
    asyncio.run(rt._identify_and_inject_pcm(b"\x00" * 640))
    # 无热词时只做标点格式化
    assert adapter.typed == ["vox tap 结束"]
