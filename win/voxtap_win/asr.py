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
import json
import os
import sys
import time
from pathlib import Path

from .paths import UPSTREAM_APP, config_dir, redirect_upstream_data

ENGINE_SPECS = {
    "doubao_api": ("api_doubao", "DoubaoApiEngine"),
    "qwen": ("api_qwen", "QwenEngine"),
    "wetype": ("api_wetype", "WeChatEngine"),
    "baidu": ("api_baidu", "BaiduEngine"),
    "ifly": ("api_ifly", "IflyEngine"),
    # 豆包本地 SDK（SAMI Core DLL）：用户实测可用，走本地 DLL + 本地设备凭据。
    # 实现在 voice_ime.py 的 AsrEngine，与云端 api_doubao 是两条独立链路。
    "doubao_sdk": ("voice_ime", "AsrEngine"),
}

# 本地 SDK 引擎：模块名特殊（voice_ime 是上游主程序而非 api_*），
# 单独标记以便加载与字段配置区分。
LOCAL_SDK_ENGINES = frozenset(("doubao_sdk",))

# 旧版曾把 doubao_sdk 别名成 doubao_api（导致用户选「本地」却走云端）。
# 现本地 SDK 已真正接入，别名表清空——doubao_sdk 就是本地 DLL 引擎本身。
ENGINE_ALIASES: dict[str, str] = {}


def normalize_engine_name(name: str) -> str:
    text = str(name or "").strip()
    return ENGINE_ALIASES.get(text, text)


def _split_url(url: str) -> tuple[str, str]:
    """把用户填写的 URL 拆成 (host, path)；解析失败时原样返回 (url, "")。"""
    text = str(url or "").strip()
    if not text:
        return "", ""
    try:
        from urllib.parse import urlsplit
        if "://" in text:
            parts = urlsplit(text)
            host = parts.netloc or parts.path
            path = (parts.path or "").rstrip("/")
            return host, path
    except Exception:
        pass
    return text, ""


def _apply_builtin_overrides(module, name: str, cfg: dict) -> None:
    """把用户在「编辑引擎」里保存的配置真正写进上游模块常量。

    上游各引擎的可配置点不同：
      - doubao_api：WS_URL / APP_ID / APP_KEY（另同步重建 _APP 里的 aid）
      - wetype：HOST ← 服务地址 / SIGN_KEY ← AppKey
      - baidu：HOST ← 服务地址 / BASE ← 路径
      - ifly：HOST / PATH ← 服务地址、APPID ← AppID、API_KEY ← AppKey、
              API_SECRET ← Token
      - qwen：官方地址写死在会话里，无覆盖项（qwen 云端字段在界面置灰）
    首次覆盖前先记住模块原始常量，后续每次创建都先恢复再按当前配置覆盖，
    这样「恢复默认」或清空字段后不会残留上一次的修改。
    """
    orig = getattr(module, "_VOX_BUILTIN_ORIG", None)
    if not isinstance(orig, dict):
        orig = {}
        setattr(module, "_VOX_BUILTIN_ORIG", orig)
    for attr, value in orig.items():
        try:
            setattr(module, attr, value)
        except Exception:
            pass

    def set_const(attr: str, value: str) -> None:
        if not value or not hasattr(module, attr):
            return
        if attr not in orig:
            orig[attr] = getattr(module, attr)
        setattr(module, attr, value)

    def cfg_val(key: str) -> str:
        return str(cfg.get(key) or "").strip()

    if name == "doubao_api":
        set_const("WS_URL", cfg_val("url"))
        set_const("APP_ID", cfg_val("app_id"))
        set_const("APP_KEY", cfg_val("app_key"))
        # 设备注册等请求在模块导入时就把 APP_ID 固化进了 _APP 元组，
        # 只改 APP_ID 不同步 _APP 会导致握手与注册用的 aid 不一致。
        base_app = orig.get("_APP", getattr(module, "_APP", None))
        if isinstance(base_app, (tuple, list)):
            if "_APP" not in orig:
                orig["_APP"] = base_app
            aid = cfg_val("app_id") or dict(base_app).get("aid", "")
            setattr(module, "_APP",
                    tuple((k, aid if k == "aid" else v) for k, v in base_app))
    elif name == "wetype":
        if cfg_val("url"):
            host, _path = _split_url(cfg_val("url"))
            set_const("HOST", host)
        set_const("SIGN_KEY", cfg_val("app_key"))
    elif name == "baidu":
        if cfg_val("url"):
            host, path = _split_url(cfg_val("url"))
            set_const("HOST", host)
            if path:
                set_const("BASE", path)
    elif name == "ifly":
        if cfg_val("url"):
            host, path = _split_url(cfg_val("url"))
            set_const("HOST", host)
            if path:
                set_const("PATH", path)
        set_const("APPID", cfg_val("app_id"))
        set_const("API_KEY", cfg_val("app_key"))
        set_const("API_SECRET", cfg_val("token"))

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
    # 上游会把 config.json / 设备标识 / logs 直接写在 exe 同目录，先建好
    # SzVoxTapData 并迁移旧数据；模块导入后再由 create_engine 二次重定向常量。
    redirect_upstream_data()
    return UPSTREAM_APP


class AsrError(RuntimeError):
    pass


# 引擎不可用时给出的统一排查指引：CLI 自检 + GUI 配置入口
ENGINE_HINT = (
    "排查：运行 `python -m voxtap_win.cli --check-engine` 查看最终会走哪个后端与缺失项；"
    "或在 GUI「语音 → 语音引擎 → 管理（编辑引擎）」新增自定义引擎并选中，"
    "也可以把内置引擎改为标准 API / HTTP 流式协议并填写服务地址。"
)


def _gui_selected_engine() -> str:
    """读取 GUI 保存在 ui.json 的「语音引擎」选择（只读，不导入 GUI 模块）。"""
    try:
        raw = (config_dir() / "ui.json").read_text(encoding="utf-8")
        data = json.loads(raw)
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get("engine") or "").strip()


def resolve_auto_engine() -> str:
    """把逻辑引擎名 auto 解析为实际引擎名（只读，不创建实例、不联网）。

    顺序：GUI 选中的自定义/编辑过的内置 → 上游可用的默认引擎 → 明确报错。
    """
    from . import engine_config

    selected = normalize_engine_name(_gui_selected_engine())
    if selected and selected != "auto":
        if selected.startswith("custom:"):
            eid = selected.split(":", 1)[1].strip()
            if eid and engine_config.find_engine(eid) is not None:
                return "custom:" + eid
        elif selected.lower().startswith("plugin:"):
            # 本地离线插件（外挂包）：插件目录里存在 manifest 就允许直接选中
            from . import local_engine
            if local_engine.get_plugin(selected) is not None:
                return "plugin:" + local_engine.normalize_plugin_name(selected)
        elif selected in engine_config.BUILTIN_DEFAULTS:
            default = engine_config.normalize_builtin_config(selected, None)
            if engine_config.load_builtin_config(selected) != default:
                return selected
    if upstream_available():
        # 本地 SDK 优先：上游 app 目录里的 voice_ime.py（本地 DLL）优先于云端 API。
        if (UPSTREAM_APP / "voice_ime.py").is_file():
            return "doubao_sdk"
        return "doubao_api"
    raise AsrError(
        "无法自动选择语音引擎（auto）：GUI 未选中可用的自定义/已编辑内置引擎，"
        "且上游 DoubaoVoiceIME 未安装。\n" + ENGINE_HINT)


def create_engine(name: str, lang: str = "zh"):
    """创建识别引擎实例。

    优先级：
      0) auto → 按 GUI 选择 / 上游可用性解析为实际引擎名；
      1) VOX_ASR_ENGINE_MODULE 注入自定义引擎（module:factory）；
      2) custom:<id> → 用户配置的自定义引擎（engines.json：标准 API / MCP / 本地引擎）；
      3) 上游 DoubaoVoiceIME 已安装 → 用它（Windows 既有行为，零回归）；
      4) 否则用内置跨平台 HttpStreamEngine（标准库，macOS/Linux 可用）。
    """
    # 1) 环境变量注入（最高优先级，auto 也交给注入模块自行决定）
    custom = os.environ.get("VOX_ASR_ENGINE_MODULE", "").strip()
    if custom:
        mod_name, _, factory = custom.partition(":")
        module = importlib.import_module(mod_name)
        fn = getattr(module, factory or "create_engine")
        return fn(name)

    # 逻辑名：解析后再走下面的实际引擎分支
    name = normalize_engine_name(name)
    if name == "auto":
        name = normalize_engine_name(resolve_auto_engine())

    # 1.5) 本地离线插件（外挂包）：plugin:<插件目录名>，动态加载插件目录里的 engine.py，
    # 不侵入 asr_backends（不在其中注册引擎类型）。
    if name.lower().startswith("plugin:"):
        from . import local_engine
        return local_engine.create_engine(name, lang)

    # 2) 用户自定义引擎
    if name.startswith("custom:"):
        from . import asr_backends, engine_config
        eid = name.split(":", 1)[1]
        cfg = engine_config.find_engine(eid)
        if cfg is None:
            raise AsrError("自定义语音引擎不存在：%s（请在识别设置中重新配置）。\n%s"
                           % (eid, ENGINE_HINT))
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
                raise AsrError("未知引擎 %r，可选：%s。\n%s" % (
                    name, ", ".join(ENGINE_SPECS), ENGINE_HINT))
            ensure_upstream()
            module_name, class_name = ENGINE_SPECS[name]
            module = importlib.import_module(module_name)
            common = importlib.import_module("api_common")
            # api_common / voice_ime 已导入，此刻才能改它们的模块级路径常量
            redirect_upstream_data()
            if _logger is not None:
                common.logger = _logger
            # 把编辑过的云端参数真正写进上游模块常量
            _apply_builtin_overrides(module, name, builtin_cfg)
            cls = getattr(module, class_name)
            return cls()

        # 上游未安装：豆包云端无法直接运行，兼容旧版 VOX_ASR_URL 兜底
        if protocol == "doubao_cloud":
            if os.environ.get("VOX_ASR_URL", "").strip():
                return asr_backends.HttpStreamEngine(
                    language=language)
            raise AsrError(
                "默认引擎「%s」当前不可用：未找到上游 DoubaoVoiceIME 组件，"
                "且未设置 VOX_ASR_URL（内置 HTTP 引擎地址）。\n%s" % (name, ENGINE_HINT))

    # 4) 未知引擎沿用旧逻辑
    if upstream_available():
        if name not in ENGINE_SPECS:
            raise AsrError("未知引擎 %r，可选：%s。\n%s" % (
                name, ", ".join(ENGINE_SPECS), ENGINE_HINT))
        ensure_upstream()
        module_name, class_name = ENGINE_SPECS[name]
        module = importlib.import_module(module_name)
        common = importlib.import_module("api_common")
        redirect_upstream_data()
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
