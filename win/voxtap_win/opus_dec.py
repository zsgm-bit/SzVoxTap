# -*- coding: utf-8 -*-
"""ctypes 封装 libopus 解码器，复用 DoubaoVoiceIME 自带的 opus.dll。

手机端每 20ms 送一帧 Opus，这里解成 320 个采样（640 字节 PCM16LE），
正好等于上游引擎内部的 FRAME 粒度，可直接 session.push()。
"""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from .paths import bundle_root

SAMPLE_RATE = 16000
CHANNELS = 1
FRAME_SAMPLES = 320          # 20ms @ 16kHz
FRAME_BYTES = FRAME_SAMPLES * 2

OPUS_OK = 0
OPUS_BAD_ARG = -1
OPUS_BUFFER_TOO_SMALL = -2
OPUS_INVALID_PACKET = -4


class OpusError(RuntimeError):
    pass


def find_opus_dll() -> str:
    """按优先级找 opus.dll：环境变量 → 包目录 → 解包目录 → 上游 app → 当前目录。"""
    here = Path(__file__).resolve().parent
    env = os.environ.get("VOX_OPUS_DLL")
    root = bundle_root()
    candidates = [
        Path(env) if env else None,
        here / "opus.dll",
        root / "opus.dll",
        root / "third_party" / "DoubaoVoiceIME" / "app" / "opus.dll",
        Path.cwd() / "opus.dll",
        Path(sys.executable).resolve().parent / "opus.dll",
    ]
    for item in candidates:
        if item and Path(item).is_file():
            return str(item)
    raise OpusError("找不到 opus.dll，可设置环境变量 VOX_OPUS_DLL 指向它")


class OpusDecoder:
    def __init__(self, sample_rate: int = SAMPLE_RATE, channels: int = CHANNELS,
                 dll_path: str | None = None):
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        self.dll_path = dll_path or find_opus_dll()
        lib = ctypes.CDLL(self.dll_path)
        lib.opus_decoder_create.restype = ctypes.c_void_p
        lib.opus_decoder_create.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        lib.opus_decoder_destroy.restype = None
        lib.opus_decoder_destroy.argtypes = [ctypes.c_void_p]
        lib.opus_decode.restype = ctypes.c_int
        lib.opus_decode.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int,
                                    ctypes.POINTER(ctypes.c_int16), ctypes.c_int, ctypes.c_int]
        lib.opus_strerror.restype = ctypes.c_char_p
        lib.opus_strerror.argtypes = [ctypes.c_int]
        self._lib = lib
        err = ctypes.c_int(0)
        handle = lib.opus_decoder_create(self.sample_rate, self.channels, ctypes.byref(err))
        if err.value != OPUS_OK or not handle:
            raise OpusError("opus_decoder_create 失败: %s" % self._strerror(err.value))
        self._handle = handle

    def _strerror(self, code: int) -> str:
        try:
            return self._lib.opus_strerror(code).decode("utf-8", "replace")
        except Exception:
            return "code=%d" % code

    def decode(self, data: bytes, fec: bool = False) -> bytes:
        """解一帧 Opus，返回 PCM16LE 字节。允许空帧（丢包补偿由 fec 控制）。"""
        out = (ctypes.c_int16 * (FRAME_SAMPLES * self.channels))()
        payload = data or b""
        n = self._lib.opus_decode(self._handle, payload if payload else None, len(payload),
                                  out, FRAME_SAMPLES, 1 if fec else 0)
        if n < 0:
            raise OpusError("opus_decode 失败: %s" % self._strerror(n))
        return ctypes.string_at(ctypes.cast(out, ctypes.c_void_p), n * self.channels * 2)

    def close(self) -> None:
        if getattr(self, "_handle", None):
            self._lib.opus_decoder_destroy(self._handle)
            self._handle = None

    def __enter__(self) -> "OpusDecoder":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass
