# -*- coding: utf-8 -*-
"""自定义语音引擎：配置读写、OpenAI 兼容接口、HTTP 协议、MCP、本地命令行。"""
from __future__ import annotations

import base64
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from voxtap_win import asr_backends, engine_config

PCM = b"\x01\x00" * 640  # 20ms @16k mono PCM16


class _Server:
    def __init__(self, handler):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def _reply(handler, payload: dict, status: int = 200,
           content_type: str = "application/json") -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    handler.wfile.write(raw)


def _run_session(engine, chunks=(PCM,)):
    engine.warmup()
    session = engine.new_session(False, lambda _t: None)
    session.start()
    for chunk in chunks:
        session.push(chunk)
    session.request_release()
    session.finish()
    text = session.text
    session.close()
    return text


def test_engine_config_roundtrip_and_validation(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert engine_config.load_engines() == []

    cfg = engine_config.normalize_engine({
        "name": "我的 Whisper",
        "type": "openai",
        "url": "http://127.0.0.1:9000/v1",
        "token": "sk-test",
        "model": "whisper-1",
        "timeout": 500,          # 超上限收敛到 120
    })
    assert cfg["timeout"] == 120.0
    assert engine_config.validate_engine(cfg) == ""
    engine_config.save_engines([cfg])

    loaded = engine_config.load_engines()
    assert len(loaded) == 1
    assert loaded[0]["id"] == cfg["id"]
    assert loaded[0]["name"] == "我的 Whisper"
    assert engine_config.find_engine(cfg["id"])["url"] == "http://127.0.0.1:9000/v1"

    bad = dict(cfg, type="openai", url="")
    assert "URL" in engine_config.validate_engine(bad)
    assert "名称" in engine_config.validate_engine(dict(cfg, name=""))

    ok, msg = engine_config.test_engine(engine_config.normalize_engine({
        "name": "local", "type": "local", "command": sys.executable,
    }))
    assert ok, msg
    assert "找到" in msg


def test_openai_compatible_engine_posts_wav_multipart():
    received: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            received["path"] = self.path
            received["body"] = body
            received["auth"] = self.headers.get("Authorization")
            _reply(self, {"text": "你好世界"})

    server = _Server(Handler)
    try:
        cfg = engine_config.normalize_engine({
            "name": "openai-test", "type": "openai",
            "url": "http://127.0.0.1:%d/v1" % server.port,
            "token": "sk-abc", "model": "whisper-1",
        })
        engine = asr_backends.create_custom_engine(cfg, "zh")
        text = _run_session(engine)
    finally:
        server.close()
    assert text == "你好世界"
    assert received["path"] == "/v1/audio/transcriptions"
    assert received["auth"] == "Bearer sk-abc"
    body = received["body"]
    assert b'name="model"\r\n\r\nwhisper-1' in body
    assert b'name="language"\r\n\r\nzh' in body
    assert b'filename="audio.wav"' in body
    assert b"RIFF" in body


def test_http_stream_protocol_engine():
    actions: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            actions.append(payload)
            if payload.get("action") == "finish":
                _reply(self, {"text": "协议结果"})
            else:
                _reply(self, {"partial": payload.get("action")})

    server = _Server(Handler)
    try:
        cfg = engine_config.normalize_engine({
            "name": "http-test", "type": "http",
            "url": "http://127.0.0.1:%d/asr" % server.port,
            "token": "tkn", "model": "m1",
        })
        engine = asr_backends.create_custom_engine(cfg, "zh")
        text = _run_session(engine, chunks=(PCM, PCM))
    finally:
        server.close()
    assert text == "协议结果"
    kinds = [a.get("action") for a in actions]
    assert kinds[0] == "start"
    # PCM 共 2560 字节，按 640 字节/帧分成 4 个 chunk 请求
    assert kinds.count("chunk") == 4
    assert kinds[-1] == "finish"
    assert actions[0]["model"] == "m1"
    assert base64.b64decode(actions[1]["audio_b64"]) == PCM[:640]


def test_mcp_http_engine_calls_tool():
    calls: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            msg = json.loads(self.rfile.read(length).decode("utf-8"))
            calls.append(msg)
            if "id" not in msg:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if msg.get("method") == "initialize":
                _reply(self, {"jsonrpc": "2.0", "id": msg["id"], "result": {}})
            else:
                _reply(self, {
                    "jsonrpc": "2.0", "id": msg["id"],
                    "result": {"content": [{"type": "text", "text": "MCP结果"}]},
                })

    server = _Server(Handler)
    try:
        cfg = engine_config.normalize_engine({
            "name": "mcp-test", "type": "mcp", "mcp_transport": "http",
            "url": "http://127.0.0.1:%d/mcp" % server.port,
            "mcp_tool": "transcribe", "language": "zh",
        })
        engine = asr_backends.create_custom_engine(cfg, "zh")
        text = _run_session(engine)
    finally:
        server.close()
    assert text == "MCP结果"
    methods = [c.get("method") for c in calls]
    assert methods == ["initialize", "notifications/initialized", "tools/call"]
    tool_call = calls[-1]
    assert tool_call["params"]["name"] == "transcribe"
    args = tool_call["params"]["arguments"]
    assert args["format"] == "wav"
    assert args["language"] == "zh"
    wav = base64.b64decode(args["audio_b64"])
    assert wav[:4] == b"RIFF"


def test_mcp_stdio_engine_calls_tool():
    script = (
        "import sys, json\n"
        "for line in sys.stdin:\n"
        "    msg = json.loads(line)\n"
        "    if 'id' not in msg:\n"
        "        continue\n"
        "    if msg.get('method') == 'initialize':\n"
        "        resp = {'jsonrpc': '2.0', 'id': msg['id'], 'result': {}}\n"
        "    else:\n"
        "        resp = {'jsonrpc': '2.0', 'id': msg['id'], 'result': "
        "{'content': [{'type': 'text', 'text': 'stdio结果'}]}}\n"
        "    print(json.dumps(resp), flush=True)\n"
    )
    cfg = engine_config.normalize_engine({
        "name": "mcp-stdio", "type": "mcp", "mcp_transport": "stdio",
        "command": sys.executable, "args": ["-c", script],
        "mcp_tool": "transcribe",
    })
    engine = asr_backends.create_custom_engine(cfg, "en")
    assert _run_session(engine) == "stdio结果"


def test_local_command_engine_passes_wav_and_reads_stdout():
    script = (
        "import sys\n"
        "p = sys.argv[1]\n"
        "with open(p, 'rb') as fh:\n"
        "    head = fh.read(4)\n"
        "print('HEAD=' + head.decode('ascii'))\n"
        "print('本地识别结果')\n"
    )
    cfg = engine_config.normalize_engine({
        "name": "local-test", "type": "local",
        "command": sys.executable,
        "args": ["-c", script, "{audio}"],
    })
    engine = asr_backends.create_custom_engine(cfg, "zh")
    assert _run_session(engine) == "本地识别结果"


def test_wav_header_is_valid():
    wav = asr_backends.wav_from_pcm(PCM)
    assert wav[:4] == b"RIFF"
    assert wav[8:12] == b"WAVE"
    assert wav[36:40] == b"data"
    assert len(wav) == 44 + len(PCM)
    assert int.from_bytes(wav[40:44], "little") == len(PCM)


def test_builtin_doubao_config_editable_and_preserved(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    # 默认参数来自 DoubaoVoiceIME 上游常量，可直接编辑
    cfg = engine_config.load_builtin_config("doubao_api")
    assert cfg["protocol"] == "doubao_cloud"
    assert cfg["url"].startswith("wss://frontier-audio-ime-ws.doubao.com/")
    assert cfg["app_id"] == "401734"
    assert cfg["app_key"] == "OrnqKvSSrs"
    assert engine_config.validate_builtin_config(cfg) == ""

    saved = engine_config.save_builtin_config("doubao_api", {
        "protocol": "doubao_cloud",
        "url": "wss://example.test/ws",
        "app_id": "123",
        "app_key": "secret",
        "language": "mix",
        "timeout": 500,
    })
    assert saved["timeout"] == 120.0
    loaded = engine_config.load_builtin_config("doubao_api")
    assert loaded["url"] == "wss://example.test/ws"
    assert loaded["app_id"] == "123"
    assert loaded["app_key"] == "secret"
    assert loaded["language"] == "mix"

    # 保存自定义引擎不能把内置配置冲掉
    custom = engine_config.normalize_engine({
        "name": "mine", "type": "openai", "url": "http://127.0.0.1:9/v1",
    })
    engine_config.save_engines([custom])
    assert engine_config.load_builtin_config("doubao_api")["url"] == \
        "wss://example.test/ws"

    # 恢复默认回到上游常量
    reset = engine_config.reset_builtin_config("doubao_api")
    assert reset["url"].startswith("wss://frontier-audio-ime-ws.doubao.com/")
    assert reset["app_id"] == "401734"


def test_builtin_config_validation(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    # 改造成标准 API 时必须填 http(s) 地址
    openai = engine_config.normalize_builtin_config("doubao_api", {
        "protocol": "openai", "url": "wss://example.test/ws",
    })
    assert "http" in engine_config.validate_builtin_config(openai)
    openai["url"] = "http://127.0.0.1:9999/v1"
    assert engine_config.validate_builtin_config(openai) == ""

    cloud = engine_config.normalize_builtin_config("doubao_api", {
        "protocol": "doubao_cloud", "url": "wss://x", "app_id": "", "app_key": "",
    })
    assert "App ID" in engine_config.validate_builtin_config(cloud)
    cloud["app_id"] = "1"
    assert "App Key" in engine_config.validate_builtin_config(cloud)
    cloud["app_key"] = "k"
    assert engine_config.validate_builtin_config(cloud) == ""
    ok, msg = engine_config.test_builtin_config(cloud)
    assert ok is True and "豆包" in msg


def test_create_engine_builtin_edit_and_fallback(tmp_path, monkeypatch):
    from voxtap_win import asr

    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv("VOX_ASR_URL", raising=False)
    monkeypatch.setattr(asr, "upstream_available", lambda: False)
    # 上游未安装：默认豆包云端给出明确指引而不是静默失败
    with pytest.raises(asr.AsrError) as exc:
        asr.create_engine("doubao_api", "mix")
    assert "编辑引擎" in str(exc.value)

    # 改成标准 API 后走跨平台 OpenAI 兼容实现，语言透传
    engine_config.save_builtin_config("doubao_api", {
        "protocol": "openai",
        "url": "http://127.0.0.1:9000/v1",
        "token": "sk-test",
        "model": "whisper-1",
        "language": "",
    })
    captured = {}

    class _Sentinel:
        pass

    def fake_create(cfg, lang=""):
        captured["cfg"] = cfg
        captured["lang"] = lang
        return _Sentinel()

    monkeypatch.setattr(asr_backends, "create_custom_engine", fake_create)
    out = asr.create_engine("doubao_api", "mix")
    assert isinstance(out, _Sentinel)
    assert captured["cfg"]["type"] == "openai"
    assert captured["cfg"]["url"] == "http://127.0.0.1:9000/v1"
    assert captured["cfg"]["token"] == "sk-test"
    assert captured["cfg"]["language"] == "mix"


def test_create_engine_builtin_overrides_upstream_constants(tmp_path, monkeypatch):
    import types
    from voxtap_win import asr

    monkeypatch.setenv("APPDATA", str(tmp_path))
    engine_config.save_builtin_config("doubao_api", {
        "protocol": "doubao_cloud",
        "url": "wss://custom.test/ws",
        "app_id": "999",
        "app_key": "NEWKEY",
    })

    class _FakeEngine:
        def __init__(self):
            self.url = None

    api_mod = types.ModuleType("api_doubao")
    api_mod.WS_URL = "wss://old"
    api_mod.APP_ID = "old"
    api_mod.APP_KEY = "old"
    api_mod.DoubaoApiEngine = _FakeEngine
    common_mod = types.ModuleType("api_common")
    common_mod.logger = None
    monkeypatch.setitem(sys.modules, "api_doubao", api_mod)
    monkeypatch.setitem(sys.modules, "api_common", common_mod)
    monkeypatch.setattr(asr, "upstream_available", lambda: True)
    monkeypatch.setattr(asr, "ensure_upstream", lambda: None)
    # 避免其他测试改过的日志函数影响
    monkeypatch.setattr(asr, "_logger", None)

    engine = asr.create_engine("doubao_api", "mix")
    assert isinstance(engine, _FakeEngine)
    assert api_mod.WS_URL == "wss://custom.test/ws"
    assert api_mod.APP_ID == "999"
    assert api_mod.APP_KEY == "NEWKEY"


def test_builtin_cloud_overrides_all_other_engines_and_alias(tmp_path, monkeypatch):
    import types
    from voxtap_win import asr

    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(asr, "upstream_available", lambda: True)
    monkeypatch.setattr(asr, "ensure_upstream", lambda: None)
    monkeypatch.setattr(asr, "_logger", None)
    common_mod = types.ModuleType("api_common")
    common_mod.logger = None
    monkeypatch.setitem(sys.modules, "api_common", common_mod)

    def _module(name, cls_name, attrs):
        mod = types.ModuleType(name)

        class _Engine:
            pass

        _Engine.__name__ = cls_name
        setattr(mod, cls_name, _Engine)
        for key, value in attrs.items():
            setattr(mod, key, value)
        monkeypatch.setitem(sys.modules, name, mod)
        return mod, _Engine

    # 微信：HOST ← 服务地址、SIGN_KEY ← AppKey
    engine_config.save_builtin_config("wetype", {
        "url": "wss://wx.example.test/ws", "app_key": "WXKEY"})
    wetype, wechat_cls = _module("api_wetype", "WeChatEngine", {
        "HOST": "old.host", "SIGN_KEY": "old-key"})
    assert isinstance(asr.create_engine("wetype"), wechat_cls)
    assert wetype.HOST == "wx.example.test"
    assert wetype.SIGN_KEY == "WXKEY"
    engine_config.reset_builtin_config("wetype")
    asr.create_engine("wetype")
    assert wetype.HOST == "old.host" and wetype.SIGN_KEY == "old-key"

    # 百度：HOST / BASE ← 服务地址拆出的主机与路径
    engine_config.save_builtin_config("baidu", {
        "url": "https://bd.example.test/custom/v2"})
    baidu, baidu_cls = _module("api_baidu", "BaiduEngine", {
        "HOST": "old.bd", "BASE": "/v2"})
    assert isinstance(asr.create_engine("baidu"), baidu_cls)
    assert baidu.HOST == "bd.example.test"
    assert baidu.BASE == "/custom/v2"

    # 讯飞：HOST/PATH/APPID/API_KEY/API_SECRET
    engine_config.save_builtin_config("ifly", {
        "url": "wss://xf.example.test/iat/v2",
        "app_id": "APP1", "app_key": "KEY1", "token": "SEC1"})
    ifly, ifly_cls = _module("api_ifly", "IflyEngine", {
        "HOST": "old.xf", "PATH": "/v2/iat", "APPID": "100IME",
        "API_KEY": "old-key", "API_SECRET": "old-secret"})
    assert isinstance(asr.create_engine("ifly"), ifly_cls)
    assert ifly.HOST == "xf.example.test"
    assert ifly.PATH == "/iat/v2"
    assert ifly.APPID == "APP1"
    assert ifly.API_KEY == "KEY1"
    assert ifly.API_SECRET == "SEC1"

    # 千问：官方地址写死，无覆盖项，不能因保存的无效字段报错
    engine_config.save_builtin_config("qwen", {
        "url": "wss://ignored.test", "app_key": "ignored"})
    qwen, qwen_cls = _module("api_qwen", "QwenEngine", {"HOST": "fixed"})
    assert isinstance(asr.create_engine("qwen"), qwen_cls)
    assert qwen.HOST == "fixed"

    # doubao_sdk 现为真实的本地 SDK 引擎，不再归一到云端 doubao_api
    assert asr.normalize_engine_name("doubao_sdk") == "doubao_sdk"
    assert asr.ENGINE_SPECS["doubao_sdk"] == ("voice_ime", "AsrEngine")
    voice_mod, sdk_cls = _module("voice_ime", "AsrEngine", {"AsrEngine": None})
    voice_mod.AsrEngine = sdk_cls
    assert isinstance(asr.create_engine("doubao_sdk"), sdk_cls)


def test_builtin_cloud_validation_allows_blank_optional_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    for name in ("wetype", "baidu", "ifly", "qwen"):
        cfg = engine_config.normalize_builtin_config(name, None)
        assert engine_config.validate_builtin_config(cfg) == ""
        ok, msg = engine_config.test_builtin_config(cfg)
        assert ok is True and "仅字段校验" in msg
    bad = engine_config.normalize_builtin_config("wetype", {
        "url": "ftp://bad.example"})
    assert "ws://" in engine_config.validate_builtin_config(bad)
    # doubao_sdk 现为真实内置引擎，无用户可配字段（全置灰）
    assert "doubao_sdk" in engine_config.BUILTIN_DEFAULTS
    assert engine_config.BUILTIN_CLOUD_FIELDS["doubao_sdk"] == set()
    sdk_cfg = engine_config.normalize_builtin_config("doubao_sdk", None)
    assert engine_config.validate_builtin_config(sdk_cfg) == ""
