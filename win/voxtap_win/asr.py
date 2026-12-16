# -*- coding: utf-8 -*-
"""适配上游 DoubaoVoiceIME 的识别引擎。

上游项目：https://github.com/yc-2018/DoubaoVoiceIME（本地只读引用，见 third_party/）
其多引擎协议、热词替换、注入校验与剪贴板兜底也作为本项目的参考。

上游接口（各引擎一致）：
    engine = Engine(); session = engine.new_session(verbose, on_text)
    session.start(); session.push(pcm16); session.request_release(); session.finish()
    session.text  -> 最终文本

这里只做生命周期封装、异常归一与耗时打点，不改上游代码。
"""
from __future__ import annotations

import importlib
import os
import sys
import time
from pathlib import Path

from .paths import UPSTREAM_APP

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


def upstream_available() -> bool:
    """上游 DoubaoVoiceIME 是否就位（Windows 本地可选安装）。"""
    return (UPSTREAM_APP / "api_common.py").is_file()


def ensure_upstream() -> Path:
    if not upstream_available():
        raise RuntimeError(
            "缺少上游引擎代码：%s\n请把 DoubaoVoiceIME 的 app/ 放到该目录" % UPSTREAM_APP)
    if str(UPSTREAM_APP) not in sys.path:
        sys.path.insert(0, str(UPSTREAM_APP))
    return UPSTREAM_APP


class AsrError(RuntimeError):
    pass


def create_engine(name: str, lang: str = "zh"):
    """创建识别引擎实例。

    优先级：
      1) VOX_ASR_ENGINE_MODULE 注入自定义引擎（module:factory）；
      2) custom:<id> → 用户配置的自定义引擎（engines.json：标准 API / MCP / 本地引擎）；
      3) 上游 DoubaoVoiceIME 已安装 → 用它（Windows 既有行为，零回归）；
      4) 否则用内置跨平台 HttpStreamEngine（标准库，macOS/Linux 可用）。
    """
    # 1) 环境变量注入
    custom = os.environ.get("VOX_ASR_ENGINE_MODULE", "").strip()
    if custom:
        mod_name, _, factory = custom.partition(":")
        module = importlib.import_module(mod_name)
        fn = getattr(module, factory or "create_engine")
        return fn(name)

    # 2) 用户自定义引擎
    if name.startswith("custom:"):
        from . import asr_backends, engine_config
        eid = name.split(":", 1)[1]
        cfg = engine_config.find_engine(eid)
        if cfg is None:
            raise AsrError("自定义语音引擎不存在：%s（请在识别设置中重新配置）" % eid)
        return asr_backends.create_custom_engine(cfg, lang)

    # 3) 内置引擎（含默认豆包 API）：优先读取用户编辑过的配置
    from . import engine_config
    from . import asr_backends

    builtin_cfg = (engine_config.load_builtin_config(name)
                   if name in engine_config.BUILTIN_DEFAULTS else {})
    if builtin_cfg:
        protocol = builtin_cfg.get("protocol") or "doubao_cloud"
        language = (builtin_cfg.get("language") or lang or "").strip()
        if protocol in ("openai", "http"):
            # 用户把内置引擎改成了标准 API / HTTP 流式协议：直接用跨平台实现
            return asr_backends.create_custom_engine({
                "type": protocol,
                "url": builtin_cfg.get("url") or "",
                "token": builtin_cfg.get("token") or "",
                "model": builtin_cfg.get("model") or "",
                "language": language,
                "timeout": builtin_cfg.get("timeout") or 30,
                "mcp_transport": "http",
                "mcp_tool": "transcribe",
                "command": "",
                "args": [],
            }, language)

        if upstream_available():
            if name not in ENGINE_SPECS:
                raise AsrError("未知引擎 %r，可选：%s" % (
                    name, ", ".join(ENGINE_SPECS)))
            ensure_upstream()
            module_name, class_name = ENGINE_SPECS[name]
            module = importlib.import_module(module_name)
            common = importlib.import_module("api_common")
            if _logger is not None:
                common.logger = _logger
            # 允许编辑豆包云端参数：覆盖上游模块常量（存在才覆盖）
            for attr, key in (("WS_URL", "url"), ("APP_ID", "app_id"),
                              ("APP_KEY", "app_key")):
                value = str(builtin_cfg.get(key) or "").strip()
                if value and hasattr(module, attr):
                    setattr(module, attr, value)
            cls = getattr(module, class_name)
            return cls()

        # 上游未安装：豆包云端无法直接运行，兼容旧版 VOX_ASR_URL 兜底
        if protocol == "doubao_cloud":
            if os.environ.get("VOX_ASR_URL", "").strip():
                return asr_backends.HttpStreamEngine(
                    language=language)
            raise AsrError(
                "豆包云端引擎需要上游 DoubaoVoiceIME 组件；"
                "也可以在「语音 → 编辑引擎」把豆包 API 改为标准 API（OpenAI 兼容）"
                "或 HTTP 流式协议并填写服务地址")

    # 4) 未知引擎沿用旧逻辑
    if upstream_available():
        if name not in ENGINE_SPECS:
            raise AsrError("未知引擎 %r，可选：%s" % (name, ", ".join(ENGINE_SPECS)))
        ensure_upstream()
        module_name, class_name = ENGINE_SPECS[name]
        module = importlib.import_module(module_name)
        common = importlib.import_module("api_common")
        if _logger is not None:
            common.logger = _logger
        cls = getattr(module, class_name)
        return cls()

    log("上游引擎未安装，使用内置跨平台引擎（需配置 VOX_ASR_URL）")
    return asr_backends.create_http_engine(lang)


class AsrSession:
    """一次「按住说话」的生命周期。"""

    def __init__(self, engine_name: str = "doubao_api", verbose: bool = False,
                 on_partial=None, lang: str = "zh"):
        self.engine_name = engine_name
        self.verbose = verbose
        self.on_partial = on_partial
        self.lang = lang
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
        self._engine = create_engine(self.engine_name, self.lang)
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
