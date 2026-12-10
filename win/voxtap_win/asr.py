# -*- coding: utf-8 -*-
"""适配上游 DoubaoVoiceIME 的识别引擎。

上游接口（各引擎一致）：
    engine = Engine(); session = engine.new_session(verbose, on_text)
    session.start(); session.push(pcm16); session.request_release(); session.finish()
    session.text  -> 最终文本

这里只做生命周期封装、异常归一与耗时打点，不改上游代码。
"""
from __future__ import annotations

import importlib
import sys
import time
from pathlib import Path

UPSTREAM_APP = (Path(__file__).resolve().parents[1]
                / "third_party" / "DoubaoVoiceIME" / "app")

ENGINE_SPECS = {
    "doubao_api": ("api_doubao", "DoubaoApiEngine"),
    "qwen": ("api_qwen", "QwenEngine"),
    "wetype": ("api_wetype", "WeChatEngine"),
    "baidu": ("api_baidu", "BaiduEngine"),
    "ifly": ("api_ifly", "IflyEngine"),
}

FRAME_BYTES = 640  # 20ms @16k 单声道 PCM16

_logger = None


def set_logger(fn) -> None:
    """把日志同时接到上游模块（api_common.logger）。"""
    global _logger
    _logger = fn


def log(message: str) -> None:
    if _logger is not None:
        _logger(message)


def ensure_upstream() -> Path:
    if not (UPSTREAM_APP / "api_common.py").is_file():
        raise RuntimeError(
            "缺少上游引擎代码：%s\n请把 DoubaoVoiceIME 的 app/ 放到该目录" % UPSTREAM_APP)
    if str(UPSTREAM_APP) not in sys.path:
        sys.path.insert(0, str(UPSTREAM_APP))
    return UPSTREAM_APP


class AsrError(RuntimeError):
    pass


def create_engine(name: str):
    """按名字创建上游引擎实例，并把它自己的日志接到我们这里。"""
    ensure_upstream()
    if name not in ENGINE_SPECS:
        raise AsrError("未知引擎 %r，可选：%s" % (name, ", ".join(ENGINE_SPECS)))
    module_name, class_name = ENGINE_SPECS[name]
    module = importlib.import_module(module_name)
    common = importlib.import_module("api_common")
    if _logger is not None:
        common.logger = _logger
    cls = getattr(module, class_name)
    return cls()


class AsrSession:
    """一次「按住说话」的生命周期。"""

    def __init__(self, engine_name: str = "doubao_api", verbose: bool = False,
                 on_partial=None):
        self.engine_name = engine_name
        self.verbose = verbose
        self.on_partial = on_partial
        self.text = ""
        self.error: Exception | None = None
        self.t_start = 0.0
        self.t_first_text = 0.0
        self.t_end = 0.0
        self.frames = 0
        self._engine = None
        self._session = None

    # ---- 生命周期 -------------------------------------------------
    def open(self) -> "AsrSession":
        self._engine = create_engine(self.engine_name)
        self._engine.warmup()
        self._session = self._engine.new_session(self.verbose, self._on_text)
        self.t_start = time.monotonic()
        try:
            self._session.start()
        except Exception as exc:
            self.error = exc
            raise AsrError("%s 启动失败：%s" % (self.engine_name, exc)) from exc
        log("asr[%s] session started in %.2fs"
            % (self.engine_name, time.monotonic() - self.t_start))
        return self

    def _on_text(self, text: str) -> None:
        if not self.t_first_text:
            self.t_first_text = time.monotonic()
        if self.on_partial is not None:
            try:
                self.on_partial(text)
            except Exception:
                pass

    def push(self, pcm: bytes) -> None:
        if not pcm or self._session is None:
            return
        self.frames += len(pcm) // FRAME_BYTES
        self._session.push(pcm)

    def finish(self, timeout: float = 20.0) -> str:
        """停止送音并等最终结果；返回最终文本。"""
        if self._session is None:
            return ""
        try:
            self._session.request_release()
            self._session.finish()
            self.text = (self._session.text or "").strip()
        except Exception as exc:
            self.error = exc
            log("asr[%s] finish error: %r" % (self.engine_name, exc))
        finally:
            self.t_end = time.monotonic()
        return self.text

    def cancel(self) -> None:
        if self._session is not None:
            try:
                self._session.cancel()
            except Exception:
                pass

    def close(self) -> None:
        if self._session is not None:
            try:
                self._session.close()
            except Exception:
                pass
            self._session = None

    # ---- 指标 -----------------------------------------------------
    def metrics(self) -> dict:
        dur = (self.t_end or time.monotonic()) - self.t_start if self.t_start else 0.0
        return {
            "engine": self.engine_name,
            "audio_sec": round(self.frames * 0.02, 2),
            "total_ms": int(dur * 1000),
            "first_text_ms": int((self.t_first_text - self.t_start) * 1000)
            if self.t_first_text and self.t_start else None,
            "error": repr(self.error) if self.error else None,
        }
