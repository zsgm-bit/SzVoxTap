# -*- coding: utf-8 -*-
"""语音常开（连续语音）的能量分段器。

手机端五指双击进入「语音常开」后，音频流会一直推送、不再按一次说话发
rec_stop。电脑端需要在本地按静音切句：检测到有效语音后用预录缓冲起句，
连续静音超过阈值（或单句达到最大时长）时切出一段 PCM，交给 ASR 识别并
立即注入到光标处，实现「边说边分句上屏」。

纯逻辑模块，不依赖音频库 / 事件循环，便于单测。
"""
from __future__ import annotations

import math
import struct
from collections import deque
from dataclasses import dataclass

FRAME_BYTES = 640  # 20ms @ 16kHz 单声道 PCM16
SAMPLE_RATE = 16000


@dataclass(frozen=True)
class VoiceStreamConfig:
    """分段参数（帧长固定 20ms）。"""

    # 绝对能量下限，避免完全安静时噪声底太低导致轻微底噪被判成语音
    min_speech_rms: float = 420.0
    # 动态阈值 = 噪声底 * noise_ratio
    noise_ratio: float = 3.0
    # 连续多少帧超过阈值才确认起句（3 帧 = 60ms）
    start_frames: int = 3
    # 连续多少帧静音后切句（25 帧 = 500ms）
    end_silence_frames: int = 25
    # 起句前保留的预录帧数（8 帧 = 160ms，防止吞掉第一个字）
    pre_roll_frames: int = 8
    # 一句至少包含多少个有效语音帧（4 帧 = 80ms），过滤咳嗽/碰触短噪声
    min_voiced_frames: int = 4
    # 切句时保留的尾部静音帧数（10 帧 = 200ms）
    tail_silence_frames: int = 10
    # 单句最长时长（15 秒），超长强制切句，避免一直不出字
    max_frames: int = 750


class UtteranceSegmenter:
    """把连续 PCM 流切成一句一句的 PCM 片段。"""

    def __init__(self, config: VoiceStreamConfig | None = None) -> None:
        self.config = config or VoiceStreamConfig()
        self._noise_floor = 80.0
        self._byte_buf = bytearray()
        self._pre: deque[bytes] = deque(
            maxlen=max(1, self.config.pre_roll_frames)
        )
        self._cur = bytearray()
        self._in_speech = False
        self._voiced_run = 0
        self._voiced_in_cur = 0
        self._silence_run = 0
        self._frames_in_cur = 0

    # ------------------------------------------------------------ 对外接口
    def feed(self, pcm: bytes) -> list[bytes]:
        """喂入任意长度的 PCM16LE（16k 单声道），返回本批完成切句的片段列表。"""
        if not pcm:
            return []
        self._byte_buf.extend(pcm)
        out: list[bytes] = []
        while len(self._byte_buf) >= FRAME_BYTES:
            frame = bytes(self._byte_buf[:FRAME_BYTES])
            del self._byte_buf[:FRAME_BYTES]
            done = self._process(frame)
            if done:
                out.append(done)
        return out

    def flush(self) -> list[bytes]:
        """停止常开/收尾时调用：把当前未结束的句子切出来。"""
        out: list[bytes] = []
        if self._in_speech:
            if self._byte_buf:
                self._cur.extend(self._byte_buf)
            done = self._finish()
            if done:
                out.append(done)
        self.reset()
        return out

    def reset(self) -> None:
        self._byte_buf.clear()
        self._pre.clear()
        self._cur.clear()
        self._in_speech = False
        self._voiced_run = 0
        self._voiced_in_cur = 0
        self._silence_run = 0
        self._frames_in_cur = 0

    # ------------------------------------------------------------ 内部实现
    @staticmethod
    def _rms(frame: bytes) -> float:
        n = len(frame) // 2
        if n <= 0:
            return 0.0
        samples = struct.unpack("<%dh" % n, frame[: n * 2])
        total = 0
        for s in samples:
            total += s * s
        return math.sqrt(total / n)

    def _process(self, frame: bytes) -> bytes | None:
        cfg = self.config
        rms = self._rms(frame)
        threshold = max(cfg.min_speech_rms, self._noise_floor * cfg.noise_ratio)
        voiced = rms >= threshold

        if not self._in_speech:
            if not voiced:
                # 只在静音帧缓慢跟踪噪声底
                self._noise_floor = self._noise_floor * 0.96 + rms * 0.04
            if voiced:
                self._voiced_run += 1
            else:
                self._voiced_run = 0
            self._pre.append(frame)
            if self._voiced_run >= cfg.start_frames:
                self._in_speech = True
                self._cur = bytearray(b"".join(self._pre))
                self._frames_in_cur = len(self._cur) // FRAME_BYTES
                self._voiced_in_cur = self._voiced_run
                self._silence_run = 0
                self._voiced_run = 0
                self._pre.clear()
            return None

        self._cur.extend(frame)
        self._frames_in_cur += 1
        if voiced:
            self._voiced_in_cur += 1
            self._silence_run = 0
        else:
            self._silence_run += 1
        if (
            self._silence_run >= cfg.end_silence_frames
            or self._frames_in_cur >= cfg.max_frames
        ):
            return self._finish()
        return None

    def _finish(self) -> bytes | None:
        cfg = self.config
        pcm = bytes(self._cur)
        voiced = self._voiced_in_cur
        silence = self._silence_run
        self._in_speech = False
        self._cur = bytearray()
        self._pre.clear()
        self._voiced_run = 0
        self._voiced_in_cur = 0
        self._silence_run = 0
        self._frames_in_cur = 0
        if voiced < cfg.min_voiced_frames:
            return None
        trim_frames = max(0, silence - cfg.tail_silence_frames)
        if trim_frames:
            pcm = pcm[: len(pcm) - trim_frames * FRAME_BYTES]
        return pcm if pcm else None
