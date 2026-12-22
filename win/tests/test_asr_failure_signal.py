# -*- coding: utf-8 -*-
"""语音识别失败必须显式发信号，不能静默当成成功。

回归 say-it 经验：网络/鉴权/模型错误若只写日志，用户会误判成
「麦克风没声音 / 语音又失效了」。这里断言空结果与引擎错误都通过
on_text 发出 ok=False 的明确信号，供 GUI 显示提示。
"""
from __future__ import annotations

import asyncio

from voxtap_win.runtime import ServerRuntime


class _FakeAdapter:
    name = "win"

    def inject_text(self, text: str, method: str = "auto"):
        return True, method


class _FakeSession:
    """模拟 AsrSession：finish 返回空文本，可带 error。"""

    def __init__(self, error: Exception | None = None):
        self.error = error
        self.closed = False

    def finish(self, timeout: float = 20.0) -> str:
        return ""

    def close(self) -> None:
        self.closed = True


def _runtime_with_session(session) -> tuple[ServerRuntime, list]:
    rt = ServerRuntime(adapter=_FakeAdapter())
    rt._asr_lock = asyncio.Lock()
    rt._asr = session
    rt._live = None
    got: list[tuple] = []
    rt.on_text = lambda text, ok, how: got.append((text, ok, how))
    return rt, got


def test_empty_result_emits_explicit_failure():
    rt, got = _runtime_with_session(_FakeSession())
    asyncio.run(rt._asr_finish_and_inject())
    assert got == [("", False, "empty")], got


def test_engine_error_emits_explicit_failure():
    rt, got = _runtime_with_session(_FakeSession(error=RuntimeError("timeout")))
    asyncio.run(rt._asr_finish_and_inject())
    assert len(got) == 1
    text, ok, how = got[0]
    assert text == "" and ok is False
    assert how.startswith("engine_error:")
    assert "timeout" in how


def test_failed_session_is_always_closed():
    for session in (_FakeSession(), _FakeSession(error=ValueError("x"))):
        rt, _ = _runtime_with_session(session)
        asyncio.run(rt._asr_finish_and_inject())
        assert session.closed is True
