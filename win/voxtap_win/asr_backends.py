# -*- coding: utf-8 -*-
"""跨平台 ASR 后端。

参考项目：
- DoubaoVoiceIME（https://github.com/yc-2018/DoubaoVoiceIME）：多识别引擎切换、
  热词/文字格式/智能整理与注入兜底的产品思路；
- tranvoice（https://github.com/d0odLe/tranvoice）：局域网内手机语音直送电脑的轻量链路。

设计原则：不绑定任何单一云厂商的私有 SDK，用一组小而明确的接口隔离
「识别引擎」与「生命周期」。这样 Windows 可继续用本地上游引擎，
macOS/Linux 用内置的 HTTP 流式引擎（标准库 urllib，无 winreg / opus.dll）。

引擎实例需实现：
    warmup()
    new_session(verbose, on_text) -> session
session 需实现：
    start(); push(pcm16); request_release(); finish(); text; cancel(); close()

内置 HttpStreamEngine 使用一个可配置的 JSON/HTTP 协议（见下方环境变量）。
如果实际云端接口不同，可实现同签名引擎并通过 VOX_ASR_ENGINE_MODULE 注入，
无需改动上层 AsrSession。
"""
from __future__ import annotations

import base64
import json
import os
import struct
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Callable

from .engine_config import split_command

FRAME_BYTES = 640  # 20ms @16k mono PCM16

# 内置 HTTP 引擎配置：
#   VOX_ASR_URL      识别服务地址（POST JSON）。未设置则内置引擎不可用。
#   VOX_ASR_TOKEN    Bearer token（可选，写到 Authorization 头）
#   VOX_ASR_MODEL    模型名（写到 JSON 的 model 字段，可选）
#   VOX_ASR_TIMEOUT  超时秒数，默认 30
#
# 请求：{"action":"start"} / {"action":"chunk","audio_b64":"..."} /
#       {"action":"finish"}；响应：{"text":"...","partial":"..."}
# 这是本项目自定义的最小协议，便于对接任意自建转写服务。
_URL = "VOX_ASR_URL"
_TOKEN = "VOX_ASR_TOKEN"
_MODEL = "VOX_ASR_MODEL"
_TIMEOUT = "VOX_ASR_TIMEOUT"


class BackendError(RuntimeError):
    pass


class _HttpSession:
    def __init__(self, url: str, token: str, model: str, timeout: float,
                 verbose: bool, on_text: Callable[[str], None]):
        self.url = url
        self.token = token
        self.model = model
        self.timeout = timeout
        self.verbose = verbose
        self.on_text = on_text
        self.text = ""
        self._buf = bytearray()
        self._chunks: list[bytes] = []
        self._lock = threading.Lock()
        self._closed = False

    def _post(self, payload: dict) -> dict:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"content-type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
            return json.loads(raw) if raw.strip() else {}
        except (urllib.error.URLError, TimeoutError) as exc:
            raise BackendError("ASR HTTP 请求失败：%s" % exc) from exc

    def start(self) -> None:
        self._post({"action": "start", "model": self.model, "format": "pcm16/16000/1"})

    def push(self, pcm: bytes) -> None:
        if not pcm:
            return
        # 攒够一帧再发，降低请求数；尾帧在 finish 时补发
        self._buf.extend(pcm)
        while len(self._buf) >= FRAME_BYTES:
            self._chunks.append(bytes(self._buf[:FRAME_BYTES]))
            del self._buf[:FRAME_BYTES]

    def request_release(self) -> None:
        pass  # HTTP 无状态，finish 时一次提交

    def finish(self) -> None:
        if self._buf:
            self._chunks.append(bytes(self._buf))
            self._buf.clear()
        texts: list[str] = []
        for chunk in self._chunks:
            resp = self._post({
                "action": "chunk", "model": self.model,
                "audio_b64": base64.b64encode(chunk).decode("ascii"),
            })
            partial = resp.get("partial") or resp.get("text")
            if partial:
                try:
                    self.on_text(str(partial))
                except Exception:
                    pass
        last = self._post({"action": "finish", "model": self.model})
        self.text = str(last.get("text") or "".join(texts) or "").strip()

    def cancel(self) -> None:
        self._closed = True
        self._chunks.clear()
        self._buf.clear()

    def close(self) -> None:
        self._closed = True


class HttpStreamEngine:
    """内置跨平台引擎：标准库实现，无第三方/系统依赖。"""

    name = "http_stream"

    def __init__(self, url: str | None = None, token: str | None = None,
                 model: str | None = None, timeout: float | None = None,
                 language: str = "") -> None:
        self.url = (os.environ.get(_URL, "") if url is None else url).strip()
        self.token = (os.environ.get(_TOKEN, "") if token is None else token).strip()
        self.model = (os.environ.get(_MODEL, "") if model is None else model).strip()
        if timeout is None:
            try:
                timeout = float(os.environ.get(_TIMEOUT, "30"))
            except ValueError:
                timeout = 30.0
        self.timeout = float(timeout)
        self.language = language

    def warmup(self) -> None:
        if not self.url:
            raise BackendError(
                "未配置内置 ASR 服务：请设置环境变量 VOX_ASR_URL，"
                "或在 Windows 上安装上游 DoubaoVoiceIME 引擎")

    def new_session(self, verbose: bool, on_text: Callable[[str], None]):
        return _HttpSession(self.url, self.token, self.model,
                            self.timeout, verbose, on_text)


def available() -> bool:
    """内置引擎是否可用（配置了端点）。"""
    return bool(os.environ.get(_URL, "").strip())


def create_http_engine(lang: str = "") -> HttpStreamEngine:
    return HttpStreamEngine(language=lang)


# ---------------------------------------------------------------- 自定义引擎
def wav_from_pcm(pcm: bytes, rate: int = 16000, channels: int = 1,
                 width: int = 2) -> bytes:
    """给 16k 单声道 PCM16 套上标准 WAV 头（供标准语音 API / 本地 CLI 使用）。"""
    if not pcm:
        pcm = b"\x00" * width
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, channels,
        rate, rate * channels * width, channels * width, width * 8,
        b"data", len(pcm))
    return header + pcm


def _post_raw(url: str, body: bytes, headers: dict, timeout: float
              ) -> tuple[str, dict]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return raw, hdrs
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        raise BackendError("ASR 服务返回 HTTP %s：%s" % (exc.code, detail or exc.reason)) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BackendError("ASR 请求失败：%s" % exc) from exc


def _multipart_body(fields: dict, files: list[tuple[str, str, bytes, str]]
                    ) -> tuple[bytes, str]:
    boundary = "----szvoxtap" + uuid.uuid4().hex
    out = bytearray()
    for name, value in fields.items():
        if value is None or value == "":
            continue
        out += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                % (boundary, name, value)).encode("utf-8")
    for name, filename, data, ctype in files:
        out += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; "
                "filename=\"%s\"\r\nContent-Type: %s\r\n\r\n"
                % (boundary, name, filename, ctype)).encode("utf-8")
        out += data + b"\r\n"
    out += ("--%s--\r\n" % boundary).encode("utf-8")
    return bytes(out), "multipart/form-data; boundary=" + boundary


def _openai_endpoint(url: str) -> str:
    u = (url or "").strip().rstrip("/")
    if u.endswith("/audio/transcriptions"):
        return u
    return u + "/audio/transcriptions"


class _OpenAiSession:
    """OpenAI 兼容 /audio/transcriptions：一次性上传整段 WAV。"""

    def __init__(self, cfg: dict, lang: str):
        self.cfg = cfg
        self.lang = (lang or cfg.get("language") or "").strip()
        self.text = ""
        self._pcm = bytearray()
        self._cancelled = False

    def start(self) -> None:
        self._pcm.clear()

    def push(self, pcm: bytes) -> None:
        if pcm and not self._cancelled:
            self._pcm.extend(pcm)

    def request_release(self) -> None:
        pass

    def _language_field(self) -> str:
        lang = self.lang.lower()
        if not lang:
            return ""
        if lang in ("mix", "auto", "multi"):
            return ""
        if lang.startswith("zh"):
            return "zh"
        if lang.startswith("en"):
            return "en"
        return lang

    def finish(self) -> None:
        if self._cancelled or not self._pcm:
            self.text = ""
            return
        cfg = self.cfg
        wav = wav_from_pcm(bytes(self._pcm))
        fields = {"model": cfg.get("model") or "whisper-1",
                  "language": self._language_field(),
                  "response_format": "json"}
        body, ctype = _multipart_body(
            fields, [("file", "audio.wav", wav, "audio/wav")])
        headers = {"Content-Type": ctype}
        token = (cfg.get("token") or "").strip()
        if token:
            headers["Authorization"] = "Bearer " + token
        raw, _hdrs = _post_raw(_openai_endpoint(cfg.get("url") or ""),
                               body, headers, float(cfg.get("timeout") or 30))
        try:
            data = json.loads(raw) if raw.strip() else {}
        except Exception as exc:
            raise BackendError("ASR 响应不是 JSON：%s" % raw[:200]) from exc
        if isinstance(data, dict) and data.get("error"):
            err = data["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise BackendError("ASR 返回错误：%s" % msg)
        text = ""
        if isinstance(data, dict):
            text = str(data.get("text") or "")
            if not text:
                choices = data.get("choices")
                if isinstance(choices, list) and choices:
                    msg = choices[0].get("message") or {}
                    text = str(msg.get("content") or "")
        self.text = text.strip()

    def cancel(self) -> None:
        self._cancelled = True
        self._pcm.clear()

    def close(self) -> None:
        pass


class CustomOpenAiEngine:
    name = "custom_openai"

    def __init__(self, cfg: dict, lang: str = "") -> None:
        self.cfg = cfg
        self.lang = lang

    def warmup(self) -> None:
        if not (self.cfg.get("url") or "").strip():
            raise BackendError("自定义引擎 %s 未填写服务地址"
                               % self.cfg.get("name", ""))

    def new_session(self, verbose: bool, on_text: Callable[[str], None]):
        return _OpenAiSession(self.cfg, self.lang)


def _mcp_result_text(obj: dict) -> str:
    if not isinstance(obj, dict):
        raise BackendError("MCP 响应格式异常")
    if obj.get("error"):
        err = obj["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise BackendError("MCP 返回错误：%s" % msg)
    result = obj.get("result") if isinstance(obj.get("result"), dict) else obj
    content = result.get("content")
    texts: list[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                texts.append(str(item.get("text") or ""))
            elif isinstance(item, dict) and item.get("text"):
                texts.append(str(item.get("text") or ""))
    if not texts and isinstance(result.get("structuredContent"), dict):
        sc = result["structuredContent"]
        for key in ("text", "transcript", "result", "content"):
            if sc.get(key):
                texts.append(str(sc[key]))
                break
    if not texts and isinstance(result, dict) and result.get("text"):
        texts.append(str(result["text"]))
    return "\n".join(t for t in texts if t).strip()


class _McpSession:
    """MCP 工具调用：支持 HTTP JSON-RPC（含 SSE 响应）与 stdio。"""

    def __init__(self, cfg: dict, lang: str):
        self.cfg = cfg
        self.lang = (lang or cfg.get("language") or "").strip()
        self.text = ""
        self._pcm = bytearray()
        self._cancelled = False
        self._rpc_id = 0
        self._mcp_session = ""

    def start(self) -> None:
        self._pcm.clear()

    def push(self, pcm: bytes) -> None:
        if pcm and not self._cancelled:
            self._pcm.extend(pcm)

    def request_release(self) -> None:
        pass

    def _arguments(self) -> dict:
        args = {
            "audio_b64": base64.b64encode(wav_from_pcm(bytes(self._pcm))).decode("ascii"),
            "format": "wav",
        }
        if self.lang:
            args["language"] = self.lang
        model = (self.cfg.get("model") or "").strip()
        if model:
            args["model"] = model
        return args

    # ---- HTTP JSON-RPC -------------------------------------------
    def _http_rpc(self, url: str, payload: dict, timeout: float) -> dict:
        headers = {
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
        }
        token = (self.cfg.get("token") or "").strip()
        if token:
            headers["Authorization"] = "Bearer " + token
        if self._mcp_session:
            headers["Mcp-Session-Id"] = self._mcp_session
        raw, hdrs = _post_raw(url, json.dumps(payload).encode("utf-8"),
                              headers, timeout)
        sid = hdrs.get("mcp-session-id")
        if sid:
            self._mcp_session = sid
        if "id" not in payload:
            return {}
        if raw.lstrip().startswith("data:"):
            objs: list = []
            for line in raw.splitlines():
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                piece = line[5:].strip()
                if not piece or piece == "[DONE]":
                    continue
                try:
                    objs.append(json.loads(piece))
                except Exception:
                    continue
            for obj in objs:
                if isinstance(obj, dict) and obj.get("id") == payload["id"]:
                    return obj
            for obj in reversed(objs):
                if isinstance(obj, dict) and ("result" in obj or "error" in obj):
                    return obj
            return {}
        try:
            return json.loads(raw) if raw.strip() else {}
        except Exception as exc:
            raise BackendError("MCP 响应不是 JSON：%s" % raw[:200]) from exc

    def _http_finish(self) -> str:
        url = (self.cfg.get("url") or "").strip()
        timeout = float(self.cfg.get("timeout") or 30)
        self._rpc_id += 1
        self._http_rpc(url, {
            "jsonrpc": "2.0", "id": self._rpc_id, "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "szVoxTap", "version": "1.0"},
            },
        }, timeout)
        self._http_rpc(url, {"jsonrpc": "2.0",
                             "method": "notifications/initialized"}, timeout)
        self._rpc_id += 1
        resp = self._http_rpc(url, {
            "jsonrpc": "2.0", "id": self._rpc_id, "method": "tools/call",
            "params": {"name": self.cfg.get("mcp_tool") or "transcribe",
                       "arguments": self._arguments()},
        }, timeout)
        return _mcp_result_text(resp)

    # ---- stdio JSON-RPC ------------------------------------------
    def _stdio_finish(self) -> str:
        import queue as _queue
        import subprocess

        timeout = float(self.cfg.get("timeout") or 30)
        cmd = split_command(self.cfg.get("command") or "") + list(
            self.cfg.get("args") or [])
        if not cmd:
            raise BackendError("MCP stdio 模式未配置启动命令")
        kwargs = {}
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0
            kwargs = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
                      "startupinfo": si}
        try:
            proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                errors="replace", bufsize=1, **kwargs)
        except Exception as exc:
            raise BackendError("无法启动 MCP 服务：%s" % exc) from exc
        lines: "_queue.Queue" = _queue.Queue()

        def _reader() -> None:
            try:
                for line in proc.stdout:
                    lines.put(line)
            except Exception:
                pass
            lines.put(None)

        threading.Thread(target=_reader, daemon=True).start()

        def send(payload: dict) -> None:
            if proc.stdin is None:
                raise BackendError("MCP 服务未就绪")
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()

        def wait_for(expect_id: int) -> dict:
            deadline = time.monotonic() + timeout
            while True:
                remain = deadline - time.monotonic()
                if remain <= 0:
                    raise BackendError("MCP 调用超时")
                try:
                    line = lines.get(timeout=remain)
                except _queue.Empty:
                    raise BackendError("MCP 调用超时") from None
                if line is None:
                    raise BackendError("MCP 服务已退出")
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if isinstance(obj, dict) and obj.get("id") == expect_id:
                    return obj

        try:
            send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                  "params": {"protocolVersion": "2024-11-05",
                             "capabilities": {},
                             "clientInfo": {"name": "szVoxTap",
                                            "version": "1.0"}}})
            wait_for(1)
            send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            send({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                  "params": {"name": self.cfg.get("mcp_tool") or "transcribe",
                             "arguments": self._arguments()}})
            resp = wait_for(2)
            return _mcp_result_text(resp)
        finally:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def finish(self) -> None:
        if self._cancelled or not self._pcm:
            self.text = ""
            return
        if (self.cfg.get("mcp_transport") or "http") == "stdio":
            self.text = (self._stdio_finish() or "").strip()
        else:
            self.text = (self._http_finish() or "").strip()

    def cancel(self) -> None:
        self._cancelled = True
        self._pcm.clear()

    def close(self) -> None:
        pass


class McpEngine:
    name = "custom_mcp"

    def __init__(self, cfg: dict, lang: str = "") -> None:
        self.cfg = cfg
        self.lang = lang

    def warmup(self) -> None:
        if self.cfg.get("mcp_transport") == "stdio":
            if not (self.cfg.get("command") or "").strip():
                raise BackendError("MCP 引擎未配置启动命令")
        elif not (self.cfg.get("url") or "").strip():
            raise BackendError("MCP 引擎未配置服务地址")

    def new_session(self, verbose: bool, on_text: Callable[[str], None]):
        return _McpSession(self.cfg, self.lang)


class _LocalSession:
    """本地命令行引擎：把整段语音写成 WAV 后调用命令，取 stdout 最后一行。"""

    def __init__(self, cfg: dict, lang: str):
        self.cfg = cfg
        self.lang = (lang or cfg.get("language") or "").strip()
        self.text = ""
        self._pcm = bytearray()
        self._cancelled = False

    def start(self) -> None:
        self._pcm.clear()

    def push(self, pcm: bytes) -> None:
        if pcm and not self._cancelled:
            self._pcm.extend(pcm)

    def request_release(self) -> None:
        pass

    def finish(self) -> None:
        import subprocess
        import tempfile

        if self._cancelled or not self._pcm:
            self.text = ""
            return
        cfg = self.cfg
        wav = wav_from_pcm(bytes(self._pcm))
        tmp_path = ""
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
                fh.write(wav)
                tmp_path = fh.name
            parts = split_command(cfg.get("command") or "")
            args = [str(a).replace("{audio}", tmp_path) for a in cfg.get("args") or []]
            if not any("{audio}" in str(a) for a in cfg.get("args") or []):
                args.append(tmp_path)
            env = dict(os.environ)
            env["VOX_ASR_LANGUAGE"] = self.lang
            kwargs = {}
            if os.name == "nt":
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = 0
                kwargs = {
                    "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    "startupinfo": si,
                }
            try:
                proc = subprocess.run(
                    parts + args, capture_output=True, text=True,
                    encoding="utf-8", errors="replace",
                    timeout=float(cfg.get("timeout") or 30),
                    env=env, **kwargs)
            except subprocess.TimeoutExpired as exc:
                raise BackendError("本地引擎执行超时") from exc
            except Exception as exc:
                raise BackendError("本地引擎启动失败：%s" % exc) from exc
            lines = [ln.strip() for ln in (proc.stdout or "").splitlines()
                     if ln.strip()]
            if proc.returncode != 0 and not lines:
                err = (proc.stderr or "").strip()[-200:]
                raise BackendError("本地引擎退出码 %s：%s"
                                   % (proc.returncode, err or "无输出"))
            self.text = lines[-1] if lines else ""
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def cancel(self) -> None:
        self._cancelled = True
        self._pcm.clear()

    def close(self) -> None:
        pass


class LocalCommandEngine:
    name = "custom_local"

    def __init__(self, cfg: dict, lang: str = "") -> None:
        self.cfg = cfg
        self.lang = lang

    def warmup(self) -> None:
        if not (self.cfg.get("command") or "").strip():
            raise BackendError("本地引擎未配置命令行")

    def new_session(self, verbose: bool, on_text: Callable[[str], None]):
        return _LocalSession(self.cfg, self.lang)


def create_custom_engine(cfg: dict, lang: str = ""):
    """按 engines.json 中的自定义配置创建引擎实例。"""
    typ = str(cfg.get("type") or "openai").lower()
    language = (lang or cfg.get("language") or "").strip()
    if typ == "openai":
        return CustomOpenAiEngine(cfg, language)
    if typ == "http":
        return HttpStreamEngine(
            url=cfg.get("url") or "", token=cfg.get("token") or "",
            model=cfg.get("model") or "", timeout=float(cfg.get("timeout") or 30),
            language=language)
    if typ == "mcp":
        return McpEngine(cfg, language)
    if typ == "local":
        return LocalCommandEngine(cfg, language)
    raise BackendError("未知的自定义引擎类型：%s" % typ)
