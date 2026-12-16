# -*- coding: utf-8 -*-
"""语音常开：连续语音分段器 + 运行时常开识别注入。"""
from __future__ import annotations

import asyncio
import json
import struct

import pytest

from voxtap_win import runtime as rt_mod
from voxtap_win import transcripts
from voxtap_win.protocol import PacketType, pack, pack_ctrl
from voxtap_win.runtime import ServerRuntime
from voxtap_win.voice_stream import UtteranceSegmenter, VoiceStreamConfig

FRAME_BYTES = 640
LOUD = struct.pack("<320h", *([2000] * 320))
QUIET = b"\x00" * FRAME_BYTES


@pytest.fixture(autouse=True)
def _isolate_config(tmp_path, monkeypatch):
    """识别记录落盘到临时配置目录，不污染真实用户配置。"""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    transcripts.reset_store()
    yield
    transcripts.reset_store()


def _feed(seg: UtteranceSegmenter, frames: list[bytes]) -> list[bytes]:
    out: list[bytes] = []
    for f in frames:
        out.extend(seg.feed(f))
    return out


# ---------------------------------------------------------------- 分段器
def test_silence_produces_nothing():
    seg = UtteranceSegmenter()
    assert _feed(seg, [QUIET] * 100) == []
    assert seg.flush() == []


def test_speech_then_silence_emits_one_utterance():
    seg = UtteranceSegmenter()
    # 30 帧语音(600ms) + 25 帧静音(500ms) 触发切句
    out = _feed(seg, [LOUD] * 30 + [QUIET] * 25)
    assert len(out) == 1
    # 30 帧语音(600ms) + 触发切句的 25 帧静音，切句后保留 tail_silence_frames=10 帧
    assert len(out[0]) == (30 + 10) * FRAME_BYTES


def test_short_noise_is_dropped():
    seg = UtteranceSegmenter()
    # 只有 2 帧能量（< start_frames=3）不触发起句
    assert _feed(seg, [QUIET] * 10 + [LOUD] * 2 + [QUIET] * 50) == []
    # 3 帧起句、4 帧语音满足 min_voiced_frames，能切出；但 1 帧语音不足起句
    seg.reset()
    assert _feed(seg, [QUIET] * 10 + [LOUD] * 1 + [QUIET] * 50) == []


def test_two_sentences_in_one_stream():
    seg = UtteranceSegmenter()
    frames = ([LOUD] * 20 + [QUIET] * 30) * 2
    out = _feed(seg, frames)
    assert len(out) == 2
    # 第一句：20 帧语音 + 10 帧保留静音
    assert len(out[0]) == 30 * FRAME_BYTES
    assert out[0].startswith(LOUD)
    # 第二句起句前会带上预录缓冲（含上一段残留静音 5 帧），语音不丢
    assert len(out[1]) == 35 * FRAME_BYTES
    assert LOUD in out[1]


def test_flush_emits_pending_speech():
    seg = UtteranceSegmenter()
    # 只有语音没有足够静音，feed 不产出，flush 时切出当前句
    assert _feed(seg, [LOUD] * 15) == []
    out = seg.flush()
    assert len(out) == 1
    assert len(out[0]) == 15 * FRAME_BYTES
    # flush 后状态清空
    assert seg.flush() == []


def test_max_frames_forces_split():
    cfg = VoiceStreamConfig(max_frames=40, end_silence_frames=1000)
    seg = UtteranceSegmenter(cfg)
    out = _feed(seg, [LOUD] * 40)
    assert len(out) == 1
    assert seg.flush() == []


def test_arbitrary_chunk_sizes():
    seg = UtteranceSegmenter()
    stream = b"".join([LOUD] * 20 + [QUIET] * 25)
    out: list[bytes] = []
    for i in range(0, len(stream), 333):
        out.extend(seg.feed(stream[i:i + 333]))
    out.extend(seg.flush())
    assert len(out) == 1


# ---------------------------------------------------------------- 运行时
class _FakeAdapter:
    name = "win"

    def __init__(self):
        self.injected: list[str] = []
        self.methods: list[str] = []

    def inject_text(self, text: str, method: str = "auto"):
        self.injected.append(text)
        self.methods.append(method)
        return True, "fake"


class _FakeAsrSession:
    instances: list["_FakeAsrSession"] = []

    def __init__(self, engine_name="doubao_api", verbose=False, on_partial=None,
                 lang="zh"):
        self.engine_name = engine_name
        self.lang = lang
        self.pcm = bytearray()
        self.closed = False
        self.cancelled = False
        _FakeAsrSession.instances.append(self)

    def open(self):
        return self

    def push(self, pcm: bytes):
        self.pcm.extend(pcm)

    def finish(self, timeout=20.0):
        return "识别:%d" % (len(self.pcm) // FRAME_BYTES)

    def cancel(self):
        self.cancelled = True

    def close(self):
        self.closed = True


def _audio(pcm: bytes, seq: int) -> bytes:
    return pack(PacketType.AUDIO_PCM, seq, pcm)


async def _wait_for(cond, timeout=2.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not cond():
        if loop.time() > deadline:
            raise AssertionError("等待条件超时")
        await asyncio.sleep(0.01)


def test_always_on_streaming_injects_per_sentence(monkeypatch):
    _FakeAsrSession.instances = []
    monkeypatch.setattr(rt_mod, "AsrSession", _FakeAsrSession)

    adapter = _FakeAdapter()
    rt = ServerRuntime(adapter=adapter)

    async def run():
        rt._on_packet(pack_ctrl({"cmd": "voice_mode", "always_on": True}))
        assert rt._voice_always_on is True
        seq = 0
        # 两句话，每句 20 帧语音 + 30 帧静音
        for _ in range(2):
            for _ in range(20):
                rt._on_packet(_audio(LOUD, seq))
                seq += 1
            for _ in range(30):
                rt._on_packet(_audio(QUIET, seq))
                seq += 1
        # 常开时不应启动普通单次会话
        assert rt._asr is None
        await _wait_for(lambda: len(adapter.injected) == 2)
        # 片段帧数 = 20 帧语音 + 10 帧保留静音；第二句含 5 帧预录静音
        assert adapter.injected == ["识别:30", "识别:35"]
        # 每个片段一次独立会话，用完关闭
        assert len(_FakeAsrSession.instances) == 2
        assert all(s.closed for s in _FakeAsrSession.instances)

        # 关闭常开：尾部未切出的句子会被 flush 并识别注入
        for _ in range(8):
            rt._on_packet(_audio(LOUD, seq))
            seq += 1
        rt._on_packet(pack_ctrl({"cmd": "voice_mode", "always_on": False}))
        assert rt._voice_always_on is False
        await _wait_for(lambda: len(adapter.injected) == 3)
        # worker 处理完结束标记后退出
        await _wait_for(lambda: rt._voice_worker is None)

    asyncio.run(run())


def test_rec_start_always_on_and_rec_stop(monkeypatch):
    _FakeAsrSession.instances = []
    monkeypatch.setattr(rt_mod, "AsrSession", _FakeAsrSession)
    adapter = _FakeAdapter()
    rt = ServerRuntime(adapter=adapter)

    async def run():
        rt._asr_lock = asyncio.Lock()
        rt._voice_end_lock = asyncio.Lock()
        rt._on_packet(pack_ctrl({"cmd": "rec_start", "always_on": True}))
        assert rt._voice_always_on is True
        seq = 0
        for _ in range(20):
            rt._on_packet(_audio(LOUD, seq))
            seq += 1
        for _ in range(30):
            rt._on_packet(_audio(QUIET, seq))
            seq += 1
        await _wait_for(lambda: len(adapter.injected) == 1)
        # rec_stop 结束常开，而不是走普通 _asr_finish_and_inject
        rt._on_packet(pack_ctrl({"cmd": "rec_stop"}))
        assert rt._voice_always_on is False
        await _wait_for(lambda: rt._voice_worker is None)

        # 普通 rec_start 不带 always_on：仍是单次会话路径
        rt._on_packet(pack_ctrl({"cmd": "rec_start"}))
        await _wait_for(lambda: rt._asr is not None)
        assert rt._voice_always_on is False
        rt._asr.cancel()
        rt._asr.close()
        rt._asr = None

    asyncio.run(run())


def test_cancel_drops_pending_and_resets(monkeypatch):
    _FakeAsrSession.instances = []
    monkeypatch.setattr(rt_mod, "AsrSession", _FakeAsrSession)
    adapter = _FakeAdapter()
    rt = ServerRuntime(adapter=adapter)

    async def run():
        rt._on_packet(pack_ctrl({"cmd": "voice_mode", "always_on": True}))
        seq = 0
        for _ in range(20):
            rt._on_packet(_audio(LOUD, seq))
            seq += 1
        rt._on_packet(pack_ctrl({"cmd": "cancel"}))
        await _wait_for(lambda: rt._voice_worker is None)
        assert rt._voice_always_on is False
        assert adapter.injected == []
        # 再次关闭是幂等的
        rt._on_packet(pack_ctrl({"cmd": "voice_mode", "always_on": False}))

    asyncio.run(run())


def test_recognized_text_is_encrypted_and_inject_mode_passed(monkeypatch):
    _FakeAsrSession.instances = []
    monkeypatch.setattr(rt_mod, "AsrSession", _FakeAsrSession)
    adapter = _FakeAdapter()
    rt = ServerRuntime(adapter=adapter, inject_mode="type", lang="en",
                       record_transcripts=True)

    async def run():
        await rt._inject_recognized_text("这是一句识别结果")
        assert adapter.injected == ["这是一句识别结果"]
        assert adapter.methods == ["type"]
        store = transcripts.get_store()
        rows = store.load()
        assert [r["text"] for r in rows] == ["这是一句识别结果"]
        assert rows[0]["how"] == "fake"
        # 落盘文件不是明文
        raw = store.path.read_text(encoding="utf-8")
        assert "这是一句识别结果" not in raw
        # 注入方式 "paste" 也会原样传给平台适配器
        rt.inject_mode = "paste"
        await rt._inject_recognized_text("second")
        assert adapter.methods[-1] == "paste"
        assert len(store.load()) == 2

    asyncio.run(run())


def test_defaults_mix_language_and_transcript_recording_off(monkeypatch):
    _FakeAsrSession.instances = []
    monkeypatch.setattr(rt_mod, "AsrSession", _FakeAsrSession)
    adapter = _FakeAdapter()
    rt = ServerRuntime(adapter=adapter)
    assert rt.lang == "mix"
    assert rt.record_transcripts is False

    async def run():
        await rt._inject_recognized_text("不落盘")
        assert adapter.injected == ["不落盘"]
        assert transcripts.get_store().load() == []

    asyncio.run(run())


def test_push_keymap_includes_side_keys(monkeypatch):
    adapter = _FakeAdapter()
    rt = ServerRuntime(adapter=adapter)
    sent: list[dict] = []

    async def fake_send_ctrl(obj, device_id=None):
        sent.append(obj)
        return True

    monkeypatch.setattr(rt, "_send_ctrl", fake_send_ctrl)
    asyncio.run(rt._push_keymap())
    assert len(sent) == 1
    payload = sent[0]
    assert payload["cmd"] == "keymap"
    assert isinstance(payload["double"], list)
    assert payload["sideKeys"]["left"] == [
        {"enabled": True, "action": "home"},
        {"enabled": True, "action": "custom1"},
        {"enabled": True, "action": "space"},
    ]
    assert payload["sideKeys"]["right"] == [
        {"enabled": True, "action": "esc"},
        {"enabled": True, "action": "custom2"},
        {"enabled": True, "action": "tab"},
    ]


def test_wheel_pixel_input_routes_to_smooth_scroll(monkeypatch):
    adapter = _FakeAdapter()
    calls = []

    def scroll_pixels(dx_px, dy_px):
        calls.append((dx_px, dy_px))
        return True

    adapter.scroll_pixels = scroll_pixels
    rt = ServerRuntime(adapter=adapter)
    payload = json.dumps({"k": "wheel", "px": -3.5, "py": 18.0}).encode("utf-8")
    rt._on_packet(pack(PacketType.INPUT, 1, payload))
    assert calls == [(-3.5, 18.0)]
    # 旧版整档滚轮仍然兼容
    wheels = []
    adapter.scroll_wheel = lambda delta, horizontal=False: (
        wheels.append((delta, horizontal)) or True)
    rt._on_packet(pack(PacketType.INPUT, 2, json.dumps(
        {"k": "wheel", "n": -2, "h": 1}).encode("utf-8")))
    assert wheels == [(-2, False), (1, True)]
