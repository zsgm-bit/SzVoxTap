# -*- coding: utf-8 -*-
"""自定义语音引擎配置（用户配置目录下 engines.json）。

内置豆包等上游引擎可能失效，这里允许用户自行配置：
- openai：OpenAI 兼容的标准语音转写 API（/audio/transcriptions）
- http：本项目内置的最小 HTTP 流式协议
- mcp：MCP 工具（HTTP JSON-RPC 或 stdio）
- local：本地命令行引擎（如 whisper.cpp / 自写脚本）

引擎实例由 `asr_backends.create_custom_engine` 根据配置创建。
"""
from __future__ import annotations

import json
import shlex
import shutil
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from .paths import config_dir

ENGINE_TYPES: list[tuple[str, str]] = [
    ("标准 API（OpenAI 兼容转写）", "openai"),
    ("HTTP 流式协议（本项目）", "http"),
    ("MCP 工具", "mcp"),
    ("本地命令行引擎", "local"),
]

_TYPE_KEYS = {key for _label, key in ENGINE_TYPES}

# 内置引擎（如默认豆包 API）同样允许编辑：协议 / 地址 / 密钥 / 模型等
BUILTIN_PROTOCOLS: list[tuple[str, str]] = [
    ("豆包输入法云端（DoubaoVoiceIME，免密钥）", "doubao_cloud"),
    ("豆包本地 SDK（本地 DLL + 设备凭据）", "doubao_local"),
    ("标准 API（OpenAI 兼容转写）", "openai"),
    ("HTTP 流式协议（本项目）", "http"),
]
_BUILTIN_PROTOCOL_KEYS = {key for _label, key in BUILTIN_PROTOCOLS}
# 参考 DoubaoVoiceIME 豆包输入法云端默认参数；GUI 可修改并保存到 engines.json
BUILTIN_DEFAULTS: dict[str, dict] = {
    "doubao_sdk": {
        # 本地 DLL（SAMI Core）+ 本地设备凭据，识别服务仍走豆包服务器。
        # 无 URL/密钥可编辑——所有字段置灰，仅可禁用/启用。
        "protocol": "doubao_local",
        "url": "", "app_id": "", "app_key": "",
        "token": "", "model": "", "cluster": "", "language": "",
        "timeout": 30.0,
        "source": "本地 DLL（豆包输入法 SAMI Core），凭据来自豆包输入法",
    },
    "doubao_api": {
        "protocol": "doubao_cloud",
        "url": "wss://frontier-audio-ime-ws.doubao.com/ocean/api/v1/ws",
        "app_id": "401734",
        "app_key": "OrnqKvSSrs",
        "token": "",
        "model": "",
        "cluster": "",
        "language": "",
        "timeout": 30.0,
    },
    "qwen": {
        "protocol": "doubao_cloud", "url": "", "app_id": "", "app_key": "",
        "token": "", "model": "", "cluster": "", "language": "", "timeout": 30.0,
    },
    "wetype": {
        "protocol": "doubao_cloud", "url": "", "app_id": "", "app_key": "",
        "token": "", "model": "", "cluster": "", "language": "", "timeout": 30.0,
    },
    "baidu": {
        "protocol": "doubao_cloud", "url": "", "app_id": "", "app_key": "",
        "token": "", "model": "", "cluster": "", "language": "", "timeout": 30.0,
    },
    "ifly": {
        "protocol": "doubao_cloud", "url": "", "app_id": "", "app_key": "",
        "token": "", "model": "", "cluster": "", "language": "", "timeout": 30.0,
    },
}

# 各内置引擎在「内置云端」协议下真正会被 asr.create_engine 消费的字段；
# 其余字段在对话框中会置灰并说明无效，避免“改了保存但没有效果”。
BUILTIN_CLOUD_FIELDS: dict[str, set[str]] = {
    "doubao_sdk": set(),  # 本地 DLL 无用户可配字段，全部置灰并就近说明原因
    "doubao_api": {"url", "app_id", "app_key"},
    "wetype": {"url", "app_key"},
    "baidu": {"url"},
    "ifly": {"url", "app_id", "app_key", "token"},
    "qwen": set(),
}


def _config_path() -> Path:
    return config_dir() / "engines.json"


def new_engine_id() -> str:
    return "eng_" + uuid.uuid4().hex[:8]


def _normalize_args(value) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value if str(v)]
    if isinstance(value, str):
        return split_command(value)
    return []


def split_command(command: str) -> list[str]:
    """按当前平台拆分命令行字符串（Windows 保留反斜杠路径，去掉外层引号）。"""
    import os

    text = (command or "").strip()
    if not text:
        return []
    if os.name == "nt":
        try:
            parts = shlex.split(text, posix=False)
        except ValueError:
            parts = [text]
        out: list[str] = []
        for part in parts:
            if len(part) >= 2 and part[0] == part[-1] and part[0] in ("'", '"'):
                part = part[1:-1]
            out.append(part)
        return out
    try:
        return shlex.split(text)
    except ValueError:
        return [text]


def normalize_engine(data: dict) -> dict:
    typ = str(data.get("type") or "openai").strip().lower()
    if typ not in _TYPE_KEYS:
        typ = "openai"
    try:
        timeout = float(data.get("timeout") or 30)
    except (TypeError, ValueError):
        timeout = 30.0
    timeout = max(5.0, min(120.0, timeout))
    transport = str(data.get("mcp_transport") or "http").strip().lower()
    if transport not in ("http", "stdio"):
        transport = "http"
    return {
        "id": str(data.get("id") or "").strip() or new_engine_id(),
        "name": (str(data.get("name") or "").strip() or "未命名引擎")[:60],
        "type": typ,
        "url": str(data.get("url") or "").strip(),
        "token": str(data.get("token") or "").strip(),
        "model": str(data.get("model") or "").strip(),
        "language": str(data.get("language") or "").strip(),
        "timeout": timeout,
        "mcp_transport": transport,
        "mcp_tool": (str(data.get("mcp_tool") or "").strip() or "transcribe"),
        "command": str(data.get("command") or "").strip(),
        "args": _normalize_args(data.get("args")),
    }


def _read_store() -> dict:
    try:
        data = json.loads(_config_path().read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _write_store(data: dict) -> None:
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8")


def normalize_builtin_config(name: str, data: dict | None) -> dict:
    base = dict(BUILTIN_DEFAULTS.get(name) or BUILTIN_DEFAULTS["doubao_api"])
    src = data if isinstance(data, dict) else {}
    protocol = str(src.get("protocol") or base.get("protocol") or "doubao_cloud")
    if protocol not in _BUILTIN_PROTOCOL_KEYS:
        protocol = "doubao_cloud"
    try:
        timeout = float(src.get("timeout") or base.get("timeout") or 30)
    except (TypeError, ValueError):
        timeout = 30.0
    timeout = max(5.0, min(120.0, timeout))

    def pick(key: str) -> str:
        if key in src and src.get(key) is not None:
            return str(src.get(key) or "").strip()
        return str(base.get(key) or "").strip()

    return {
        "name": name,
        "protocol": protocol,
        "url": pick("url"),
        "app_id": pick("app_id"),
        "app_key": pick("app_key"),
        "token": pick("token"),
        "model": pick("model"),
        "cluster": pick("cluster"),
        "language": pick("language"),
        "timeout": timeout,
    }


def load_builtin_configs() -> dict[str, dict]:
    raw = _read_store().get("builtin")
    if not isinstance(raw, dict):
        raw = {}
    out: dict[str, dict] = {}
    for name in BUILTIN_DEFAULTS:
        item = raw.get(name)
        out[name] = normalize_builtin_config(name, item if isinstance(item, dict) else None)
    return out


def load_builtin_config(name: str) -> dict:
    if name not in BUILTIN_DEFAULTS:
        return {}
    return load_builtin_configs().get(name) or normalize_builtin_config(name, None)


def save_builtin_config(name: str, data: dict) -> dict:
    if name not in BUILTIN_DEFAULTS:
        raise ValueError("未知内置引擎：%s" % name)
    cfg = normalize_builtin_config(name, data)
    store = _read_store()
    builtin = store.get("builtin")
    if not isinstance(builtin, dict):
        builtin = {}
    builtin[name] = {k: v for k, v in cfg.items() if k != "name"}
    store["builtin"] = builtin
    store.setdefault("version", 2)
    store.setdefault("engines", [])
    _write_store(store)
    return cfg


def reset_builtin_config(name: str) -> dict:
    if name not in BUILTIN_DEFAULTS:
        return {}
    store = _read_store()
    builtin = store.get("builtin")
    if isinstance(builtin, dict) and name in builtin:
        builtin.pop(name, None)
        store["builtin"] = builtin
        try:
            _write_store(store)
        except Exception:
            pass
    return normalize_builtin_config(name, None)


def validate_builtin_config(cfg: dict) -> str:
    name = str(cfg.get("name") or "doubao_api")
    protocol = str(cfg.get("protocol") or "doubao_cloud")
    url = str(cfg.get("url") or "").strip()
    if protocol in ("openai", "http"):
        if not url:
            return "请填写服务地址 URL"
        if not (url.startswith("http://") or url.startswith("https://")):
            return "服务地址需以 http:// 或 https:// 开头"
        return ""
    # 内置云端通道：豆包 API 必须有完整参数；其他内置引擎的覆盖字段可留空
    # （留空即使用引擎自带默认地址/凭据），填了才校验格式。
    if name == "doubao_api":
        if not url:
            return "请填写豆包服务地址（wss://...）"
        if not url.startswith(("ws://", "wss://", "http://", "https://")):
            return "豆包服务地址需以 ws:// 或 wss:// 开头"
        if not str(cfg.get("app_id") or "").strip():
            return "请填写豆包 App ID"
        if not str(cfg.get("app_key") or "").strip():
            return "请填写豆包 App Key"
        return ""
    if url and not url.startswith(("ws://", "wss://", "http://", "https://")):
        return "服务地址需以 ws:// 或 wss:// 开头"
    return ""


def test_builtin_config(cfg: dict) -> tuple[bool, str]:
    err = validate_builtin_config(cfg)
    if err:
        return False, err
    if cfg.get("protocol") == "doubao_cloud":
        # 豆包云端走上游 WebSocket/protobuf 私有协议，标准库无法安全握手；
        # 这里只校验字段，必须明确告知，避免把「校验通过」误读成「服务连通」。
        name = str(cfg.get("name") or "doubao_api")
        if name == "doubao_api":
            return True, ("豆包输入法云端参数格式合法（仅字段校验，未做真实握手）；"
                          "实际连通性以首次识别结果为准")
        return True, ("内置引擎参数格式合法（仅字段校验，未做真实握手）；"
                      "实际连通性以首次识别结果为准")
    return test_engine({
        "name": cfg.get("name") or "doubao_api",
        "type": "openai" if cfg.get("protocol") in ("openai", "http") else "http",
        "url": cfg.get("url") or "",
        "token": cfg.get("token") or "",
    })


def load_engines() -> list[dict]:
    data = _read_store()
    items = data.get("engines") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        cfg = normalize_engine(item)
        if cfg["id"] in seen:
            continue
        seen.add(cfg["id"])
        out.append(cfg)
    return out


def save_engines(engines: list[dict]) -> None:
    store = _read_store()
    store["version"] = 2
    store["engines"] = [normalize_engine(e) for e in engines]
    if not isinstance(store.get("builtin"), dict):
        store["builtin"] = {}
    _write_store(store)


def find_engine(engine_id: str) -> dict | None:
    for cfg in load_engines():
        if cfg["id"] == engine_id:
            return cfg
    return None


def upsert_engine(data: dict) -> dict:
    """新增或整条更新一个自定义引擎；返回规范化后的配置。"""
    cfg = normalize_engine(data)
    engines = load_engines()
    for i, item in enumerate(engines):
        if item["id"] == cfg["id"]:
            engines[i] = cfg
            break
    else:
        engines.append(cfg)
    save_engines(engines)
    return cfg


def delete_engine(engine_id: str) -> bool:
    """删除自定义引擎；返回是否真的删掉了配置。"""
    engines = load_engines()
    kept = [item for item in engines if item["id"] != engine_id]
    if len(kept) == len(engines):
        return False
    save_engines(kept)
    return True


def validate_engine(cfg: dict) -> str:
    """返回空字符串表示配置有效，否则返回错误说明。"""
    name = str(cfg.get("name") or "").strip()
    if not name:
        return "请填写引擎名称"
    typ = cfg.get("type")
    if typ not in _TYPE_KEYS:
        return "未知引擎类型：%s" % typ
    if typ in ("openai", "http"):
        url = str(cfg.get("url") or "").strip()
        if not url:
            return "请填写服务地址 URL"
        if not (url.startswith("http://") or url.startswith("https://")):
            return "服务地址需以 http:// 或 https:// 开头"
    elif typ == "mcp":
        if cfg.get("mcp_transport") == "stdio":
            if not str(cfg.get("command") or "").strip():
                return "MCP stdio 模式需要填写启动命令"
        else:
            url = str(cfg.get("url") or "").strip()
            if not (url.startswith("http://") or url.startswith("https://")):
                return "MCP HTTP 模式需要填写 http(s) 地址"
        if not str(cfg.get("mcp_tool") or "").strip():
            return "请填写 MCP 工具名"
    elif typ == "local":
        if not str(cfg.get("command") or "").strip():
            return "请填写本地引擎命令行"
    return ""


def _local_executable(command: str) -> str:
    parts = split_command(command)
    return parts[0] if parts else ""


def test_engine(cfg: dict) -> tuple[bool, str]:
    """轻量连通性检查：本地引擎检查可执行文件，网络引擎探测地址可达。"""
    err = validate_engine(cfg)
    if err:
        return False, err
    typ = cfg.get("type")
    if typ == "local":
        exe = _local_executable(str(cfg.get("command") or ""))
        if Path(exe).is_file() or shutil.which(exe):
            return True, "已找到可执行程序：%s" % exe
        return False, "找不到可执行程序：%s" % exe
    if typ == "mcp" and cfg.get("mcp_transport") == "stdio":
        exe = _local_executable(str(cfg.get("command") or ""))
        if Path(exe).is_file() or shutil.which(exe):
            return True, "已找到 MCP 服务程序：%s" % exe
        return False, "找不到 MCP 服务程序：%s" % exe
    url = str(cfg.get("url") or "").strip()
    headers = {}
    token = str(cfg.get("token") or "").strip()
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return True, "地址可访问（HTTP %s）" % getattr(resp, "status", 200)
    except urllib.error.HTTPError as exc:
        # 401/404/405 等都说明网络可达，具体鉴权/路径在对话中按接口规范填写
        return True, "地址可访问（HTTP %s）" % exc.code
    except Exception as exc:
        return False, "无法连接：%s" % exc
