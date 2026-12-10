# -*- coding: utf-8 -*-
"""Opus 编解码往返测试：用上游 api_common.OpusEncoder 编码，本模块解码。"""
import ctypes
import math
import struct
import sys
from pathlib import Path

import pytest

WIN_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WIN_DIR))

from voxtap_win.opus_dec import FRAME_BYTES, FRAME_SAMPLES, OpusDecoder, find_opus_dll  # noqa: E402

UPSTREAM_APP = WIN_DIR / "third_party" / "DoubaoVoiceIME" / "app"


def _tone(frames: int = 25, freq: float = 440.0) -> bytes:
    out = bytearray()
    for i in range(frames * FRAME_SAMPLES):
        value = int(12000 * math.sin(2 * math.pi * freq * i / 16000))
        out += struct.pack("<h", value)
    return bytes(out)


def _energy(pcm: bytes) -> float:
    samples = struct.unpack("<%dh" % (len(pcm) // 2), pcm)
    return sum(s * s for s in samples) / max(1, len(samples))


def _upstream_encoder():
    if not UPSTREAM_APP.is_dir():
        pytest.skip("缺少上游 DoubaoVoiceIME 代码")
    if str(UPSTREAM_APP) not in sys.path:
        sys.path.insert(0, str(UPSTREAM_APP))
    api_common = pytest.importorskip("api_common")
    return api_common.OpusEncoder(24000, 5,
                                  application=api_common.OpusEncoder.APPLICATION_VOIP)


def test_dll_present():
    assert Path(find_opus_dll()).is_file()


def test_decode_roundtrip_energy():
    encoder = _upstream_encoder()
    pcm = _tone()
    frames = []
    for i in range(0, len(pcm), FRAME_BYTES):
        frames.append(encoder.encode(pcm[i:i + FRAME_BYTES]))

    with OpusDecoder() as decoder:
        decoded = b"".join(decoder.decode(frame) for frame in frames)

    assert len(decoded) == len(pcm)
    src_energy = _energy(pcm)
    out_energy = _energy(decoded)
    assert 0.5 < out_energy / src_energy < 1.5


def test_decode_invalid_packet_raises():
    from voxtap_win.opus_dec import OpusError

    with OpusDecoder() as decoder:
        with pytest.raises(OpusError):
            decoder.decode(b"\xff\xff\xff\xff")
