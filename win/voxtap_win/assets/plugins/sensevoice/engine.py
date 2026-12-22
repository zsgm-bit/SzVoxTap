# -*- coding: utf-8 -*-
"""szVoxTap 本地离线识别外挂插件：sherpa-onnx · SenseVoice。

本文件是「外挂插件」——放在插件目录（默认 %APPDATA%\\szVoxTap\\plugins\\sensevoice）
里由宿主 local_engine.py 动态加载，不在 asr_backends.py 里注册任何引擎类型。

接口（与 asr.Backends 约定一致）：
    engine = create_engine(cfg, lang="")
    engine.warmup()
    session = engine.new_session(verbose, on_text)
    session.start(); session.push(pcm16); session.request_release()
    session.finish(); session.text; session.cancel(); session.close()

cfg 字段（由宿主解析成绝对路径后传入）：
    model      model.int8.onnx / model.onnx 绝对路径
    tokens     tokens.txt 绝对路径
    runtime    sherpa-onnx + numpy 所在目录（wheel 解压目录），会临时加入 sys.path
    threads    推理线程数（1~16）
    language   auto / zh / en / ja / ko / yue
    use_itn    是否开启逆文本正则（数字、标点）
"""
from __future__ import annotations

import os
import sys
import threading
import time
from array import array
from pathlib import Path

SAMPLE_RATE = 16000

_IMPORT_LOCK = threading.Lock()
_recognizer_cache: dict = {}


def _log(msg: str) -> None:
    # 宿主日志以 stdout/stderr 收集不现实，这里保持安静；需要排查时用环境变量。
    if os.environ.get("VOXTAP_PLUGIN_DEBUG"):
        print("[plugin:sensevoice] %s" % msg, file=sys.stderr, flush=True)


class PluginError(RuntimeError):
    pass


def _prepare_runtime(cfg: dict):
    """把插件自带 runtime 目录放到 sys.path 前面，然后导入 sherpa_onnx。

    Windows 上必须先把插件 runtime 里的 onnxruntime.dll 用完整路径预加载：
    否则 32 位/旧版 onnxruntime.dll 若存在于 System32 等系统目录，会被优先
    装载并报 “The given version [x] is not supported, only version 1 to 10 …”。
    """
    runtime = str(cfg.get("runtime") or "").strip()
    if runtime and os.path.isdir(runtime):
        if runtime not in sys.path:
            sys.path.insert(0, runtime)
        if os.name == "nt":
            lib_dir = os.path.join(runtime, "sherpa_onnx", "lib")
            dll = os.path.join(lib_dir, "onnxruntime.dll")
            if os.path.isdir(lib_dir):
                try:
                    os.add_dll_directory(lib_dir)
                except Exception:
                    pass
            if os.path.isfile(dll):
                try:
                    import ctypes
                    ctypes.WinDLL(dll)
                except Exception:
                    pass
    try:
        import numpy as np  # noqa: F401
        import sherpa_onnx
        return sherpa_onnx, np
    except Exception as exc:  # pragma: no cover - 仅在运行时缺失时触发
        raise PluginError(
            "无法导入 sherpa-onnx 运行时（%s）。请在电脑端「本地离线识别 → 引导模式」"
            "点「一键下载并挂载」，或手动配置正确的运行时目录。" % exc) from exc


def _get_recognizer(cfg: dict):
    """按配置缓存 OfflineRecognizer（同一配置只加载一次模型）。"""
    model = str(cfg.get("model") or "").strip()
    tokens = str(cfg.get("tokens") or "").strip()
    if not model or not os.path.isfile(model):
        raise PluginError("SenseVoice 模型文件不存在：%s" % (model or "（未配置）"))
    if not tokens or not os.path.isfile(tokens):
        raise PluginError("tokens.txt 不存在：%s" % (tokens or "（未配置）"))
    threads = max(1, min(16, int(cfg.get("threads") or 2)))
    use_itn = bool(cfg.get("use_itn", True))
    language = str(cfg.get("language") or "auto").strip() or "auto"
    key = (os.path.abspath(model), os.path.abspath(tokens), threads, use_itn,
           language, str(cfg.get("runtime") or ""))
    with _IMPORT_LOCK:
        rec = _recognizer_cache.get(key)
        if rec is not None:
            return rec
        sherpa_onnx, _np = _prepare_runtime(cfg)
        t0 = time.monotonic()
        try:
            rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=model,
                tokens=tokens,
                num_threads=threads,
                use_itn=use_itn,
                language=language,
                provider="cpu",
                debug=False,
            )
        except Exception as exc:
            raise PluginError("加载 SenseVoice 模型失败：%s" % exc) from exc
        _log("recognizer loaded in %.2fs (model=%s)" % (time.monotonic() - t0, model))
        _recognizer_cache[key] = rec
        return rec


class _SenseVoiceSession:
    """一次识别会话：手机端把 16k PCM16 全部推完后一次性离线解码。"""

    def __init__(self, engine, verbose: bool, on_text):
        self._engine = engine
        self.verbose = verbose
        self.on_text = on_text
        self.text = ""
        self._pcm = bytearray()
        self._cancelled = False

    def start(self) -> None:
        self._pcm.clear()
        self.text = ""

    def push(self, pcm: bytes) -> None:
        if pcm and not self._cancelled:
            self._pcm.extend(pcm)

    def request_release(self) -> None:
        # 离线模型：等 finish() 时整段解码
        return None

    def finish(self) -> None:
        if self._cancelled or not self._pcm:
            self.text = ""
            return
        sherpa_onnx, np = _prepare_runtime(self._engine.cfg)
        rec = _get_recognizer(self._engine.cfg)
        raw = bytes(self._pcm)
        if len(raw) % 2:
            raw = raw[:-1]
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        if samples.size == 0:
            self.text = ""
            return
        stream = rec.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        rec.decode_stream(stream)
        result = stream.result
        text = (getattr(result, "text", "") or "").strip()
        self.text = text
        if text and self.on_text is not None:
            try:
                self.on_text(text)
            except Exception:
                pass

    def cancel(self) -> None:
        self._cancelled = True
        self._pcm.clear()

    def close(self) -> None:
        self._pcm.clear()


class SenseVoiceEngine:
    name = "plugin_sensevoice"

    def __init__(self, cfg: dict, lang: str = "") -> None:
        self.cfg = dict(cfg)
        if not self.cfg.get("language") or self.cfg.get("language") == "auto":
            # lang（zh/en/mix）只在没有显式指定语言时作为参考：mix → auto
            lang = (lang or "").strip().lower()
            if lang in ("zh", "en", "ja", "ko", "yue"):
                self.cfg["language"] = lang

    def warmup(self) -> None:
        _get_recognizer(self.cfg)

    def new_session(self, verbose: bool, on_text):
        return _SenseVoiceSession(self, verbose, on_text)


def create_engine(cfg: dict, lang: str = "") -> SenseVoiceEngine:
    return SenseVoiceEngine(cfg or {}, lang)
