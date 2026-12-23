# -*- coding: utf-8 -*-
"""本地控制面：HTTP REST + SSE，供 Web 前端（浏览器）使用。

只监听回环地址，默认 127.0.0.1:5007（VOX_CONTROL_PORT 可覆盖）。
不引入 Web 框架：用 asyncio.start_server 手写最小 HTTP/1.1，
与 tcp_server.py 的配对页写法一致。

Web 前端通过：
    GET  /api/status          取一次状态快照
    GET  /api/events          SSE 订阅 log/status/stats/text/partial
    POST /api/control         start/stop/restart + 端口/引擎/注入开关
    GET|POST /api/keys        按键映射读写
    GET|POST /api/touchpad    触控板配置
    GET|POST /api/airmouse    飞鼠配置
    GET  /  /app.js  /style.css   静态资源
"""
from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import sys
import threading
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from .paths import bundle_root
from .runtime import ServerRuntime

LOG = logging.getLogger("voxtap.control")

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5007

STATIC_DIR = bundle_root() / "webui"
if not STATIC_DIR.is_dir():  # 源码目录被裁剪时的兜底
    STATIC_DIR = Path(__file__).resolve().parent.parent / "webui"


def _json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class ControlServer:
    """把 ServerRuntime 包装成浏览器可访问的服务。"""

    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                 webui_dir: Path | None = None,
                 engine: str = "doubao_api", inject: bool = True,
                 bind_all: bool = False):
        self.host = host
        self.port = int(port)
        self.webui_dir = Path(webui_dir or STATIC_DIR)
        self.engine = engine
        self.inject_enabled = inject
        self.bind_all = bind_all
        self.runtime: ServerRuntime | None = None
        self._server: asyncio.AbstractServer | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[asyncio.Queue] = set()
        self._publish_lock = threading.Lock()
        self._orig_callbacks: dict[str, Callable | None] = {}

    # -------------------------------------------------- 运行时管理
    def _new_runtime(self, port: int | None = None) -> ServerRuntime:
        rt = ServerRuntime(port=port or self.port, engine=self.engine,
                           inject=self.inject_enabled, bind_all=self.bind_all)
        return rt

    def _wire(self, rt: ServerRuntime) -> None:
        """把 runtime 的回调包装成 SSE 广播，同时保留原回调（双前端共存）。"""
        for attr in ("log", "status", "stats", "text", "partial"):
            self._orig_callbacks[attr] = getattr(rt, "on_" + attr, None)

        def hook(attr: str):
            event = attr

            def cb(*args):
                orig = self._orig_callbacks.get(attr)
                if orig:
                    try:
                        orig(*args)
                    except Exception:
                        pass
                data = args[0] if len(args) == 1 else list(args)
                self.publish(event, data)
            return cb

        rt.on_log = hook("log")
        rt.on_status = hook("status")
        rt.on_stats = hook("stats")
        rt.on_text = hook("text")
        rt.on_partial = hook("partial")

    def start_runtime(self, port: int | None = None) -> dict:
        if self.runtime is not None:
            return {"ok": True, "already": True, "status": self.status_snapshot()}
        rt = self._new_runtime(port)
        self._wire(rt)
        rt.start_thread()
        self.runtime = rt
        self.publish("status", self.status_snapshot())
        return {"ok": True, "status": self.status_snapshot()}

    def stop_runtime(self) -> dict:
        rt = self.runtime
        if rt is None:
            return {"ok": True, "already": True}
        try:
            rt.stop()
        except Exception as exc:
            LOG.warning("stop runtime: %r", exc)
        self.runtime = None
        self.publish("status", self.status_snapshot())
        return {"ok": True}

    def status_snapshot(self) -> dict:
        rt = self.runtime
        base = {
            "service": "running" if rt else "stopped",
            "port": self.port,
            "engine": self.engine,
            "inject": self.inject_enabled,
            "control_port": self.port,
            "listening": False, "connected": False, "peer": "",
            "pair_pin": "", "connection_code": "", "usb_code": "",
            "udp": False, "devices": [],
        }
        if rt is not None:
            base.update({
                "listening": rt.listening,
                "connected": rt.connected,
                "peer": rt.peer,
                "pair_pin": rt.pair_pin,
                "connection_code": rt.connection_code,
                "usb_code": rt.usb_code,
                "udp": bool(rt.udp_port),
                "trackpad_mode": getattr(rt, "trackpad_mode", "win"),
                "devices": rt._server.devices if rt._server else [],
                "bound_hosts": rt.bound_hosts,
            })
        return base

    # -------------------------------------------------- SSE 广播
    def publish(self, event: str, data: Any) -> None:
        """从任意线程调用：把事件投递到 HTTP 事件循环，再广播给订阅者。"""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(self._broadcast(event, data), loop)
        except RuntimeError:
            pass

    async def _broadcast(self, event: str, data: Any) -> None:
        if not self._subscribers:
            return
        if isinstance(data, str):
            payload = data
        else:
            payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        frame = ("event: %s\ndata: %s\n\n" % (event, payload)).encode("utf-8")
        for q in list(self._subscribers):
            try:
                q.put_nowait(frame)
            except asyncio.QueueFull:
                pass

    # -------------------------------------------------- HTTP 服务
    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._server = await asyncio.start_server(
            self._handle_client, self.host, self.port)
        LOG.info("控制面已监听 http://%s:%d", self.host, self.port)

    async def stop(self) -> None:
        self.stop_runtime()
        # SSE 处理器阻塞在 queue.get()，先投哨兵让它退出，否则 wait_closed 挂住。
        for q in list(self._subscribers):
            try:
                q.put_nowait(None)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait(None)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_client(self, reader: asyncio.StreamReader,
                             writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
        except Exception:
            writer.close()
            return
        lines = head.decode("utf-8", "replace").split("\r\n")
        first = lines[0].split(" ")
        method = first[0] if first else "GET"
        target = first[1] if len(first) >= 2 else "/"
        parsed = urlparse(target)
        path = parsed.path
        query = parse_qs(parsed.query)

        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        body = b""
        length = int(headers.get("content-length", "0") or 0)
        if length > 0:
            try:
                body = await asyncio.wait_for(reader.readexactly(length), timeout=5.0)
            except Exception:
                pass

        try:
            if path == "/api/events":
                await self._serve_sse(writer)
                return
            status, ctype, payload = self._route(method, path, query, body)
        except Exception as exc:
            LOG.exception("control api error")
            status, ctype, payload = 500, "text/plain; charset=utf-8", str(exc).encode()

        try:
            writer.write(self._response(status, ctype, payload))
            await writer.drain()
        finally:
            writer.close()

    @staticmethod
    def _response(status: int, content_type: str, body: bytes) -> bytes:
        reason = "OK" if status == 200 else ("Not Found" if status == 404 else "Error")
        return (
            b"HTTP/1.1 %d %s\r\n" % (status, reason.encode()) +
            b"Content-Type: " + content_type.encode() + b"\r\n" +
            b"Content-Length: " + str(len(body)).encode() + b"\r\n" +
            b"Cache-Control: no-store\r\n" +
            b"Access-Control-Allow-Origin: *\r\n" +
            b"Connection: close\r\n\r\n" + body
        )

    def _route(self, method: str, path: str, query: dict, body: bytes):
        if path == "/api/status" and method == "GET":
            return 200, "application/json", _json_bytes(self.status_snapshot())

        if path == "/api/control" and method == "POST":
            return self._control(json.loads(body or b"{}"))

        if path == "/api/devices" and method in ("GET", "POST"):
            if method == "POST" and self.runtime:
                data = json.loads(body or b"{}")
                action = str(data.get("action") or "").strip().lower()
                did = str(data.get("id") or "").strip()
                if action in ("block", "disable") and did:
                    self.runtime.block_device(
                        did, name=str(data.get("name") or ""),
                        mode="disabled" if action == "disable" else "blocked",
                        peer=str(data.get("peer") or ""))
                elif action == "unblock" and did:
                    self.runtime.unblock_device(did)
            from .device_blocklist import list_blocked
            return 200, "application/json", _json_bytes({
                "ok": True,
                "connected": (self.runtime._server.devices
                              if self.runtime and self.runtime._server else []),
                "discovered": (self.runtime._discovery.peers
                               if self.runtime and self.runtime._discovery else []),
                "blocked": list_blocked(),
            })

        if path == "/api/discovery" and method in ("GET", "POST"):
            if method == "POST":
                data = json.loads(body or b"{}")
                if (data.get("action") or "scan") == "scan" and self.runtime:
                    self.runtime.rescan_discovery()
            peers = (self.runtime._discovery.peers
                     if self.runtime and self.runtime._discovery else [])
            return 200, "application/json", _json_bytes({
                "ok": True, "peers": peers})

        if path in ("/api/keys", "/api/touchpad", "/api/airmouse"):
            return self._config_route(path, method, body)

        if method == "GET":
            return self._serve_static(path)
        return 404, "text/plain", b"not found"

    def _control(self, data: dict):
        action = (data.get("action") or "").strip().lower()
        if action == "start":
            return 200, "application/json", _json_bytes(
                self.start_runtime(int(data["port"]) if data.get("port") else None))
        if action == "stop":
            return 200, "application/json", _json_bytes(self.stop_runtime())
        if action == "restart":
            self.stop_runtime()
            return 200, "application/json", _json_bytes(
                self.start_runtime(int(data["port"]) if data.get("port") else None))
        if action == "set":
            if data.get("engine"):
                self.engine = str(data["engine"])
                if self.runtime:
                    self.runtime.engine = self.engine
            if "inject" in data:
                self.inject_enabled = bool(data["inject"])
                if self.runtime:
                    self.runtime.inject = self.inject_enabled
            return 200, "application/json", _json_bytes(self.status_snapshot())
        return 400, "application/json", _json_bytes({"ok": False, "error": "unknown action"})

    def _config_route(self, path: str, method: str, body: bytes):
        if path == "/api/keys":
            from .keymap import get_keymap
            obj = get_keymap()
            if method == "GET":
                return 200, "application/json", _json_bytes({
                    "bindings": obj.bindings,
                    "path": str(obj.path) if hasattr(obj, "path") else "",
                })
            data = json.loads(body or b"{}")
            if "bindings" in data:
                obj.bindings = data["bindings"]
                obj.save()
            return 200, "application/json", _json_bytes({"ok": True})

        if path in ("/api/touchpad", "/api/airmouse"):
            from . import airmouse, touchpad
            mod = touchpad if path == "/api/touchpad" else airmouse
            kind = "touchpad" if mod is touchpad else "airmouse"
            device_id = query.get("device_id", [None])[0]
            if method == "GET":
                return 200, "application/json", _json_bytes(mod.load_config(device_id))
            data = json.loads(body or b"{}")
            # device_id 走 query，配置体保持与 to_phone() 字段一致
            mod.save_config(data, device_id)
            self._push_config(kind, data, device_id)
            return 200, "application/json", _json_bytes({"ok": True})

    def _push_config(self, kind: str, data: dict, device_id: str | None) -> None:
        rt = self.runtime
        if rt is None:
            return
        try:
            if kind == "touchpad":
                rt.push_touchpad_now(device_id)
            else:
                rt.push_airmouse_now(device_id)
        except Exception as exc:
            LOG.warning("push %s config: %r", kind, exc)

    def _serve_static(self, path: str):
        rel = "index.html" if path in ("/", "") else unquote(path.lstrip("/"))
        if ".." in rel:
            return 404, "text/plain", b"forbidden"
        file = self.webui_dir / rel
        if not file.is_file():
            return 404, "text/plain", b"not found"
        ctype = mimetypes.guess_type(str(file))[0] or "application/octet-stream"
        if ctype.startswith("text/") or "javascript" in ctype:
            ctype += "; charset=utf-8"
        return 200, ctype, file.read_bytes()

    async def _serve_sse(self, writer: asyncio.StreamWriter) -> None:
        q: asyncio.Queue = asyncio.Queue(maxsize=256)
        self._subscribers.add(q)
        try:
            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/event-stream; charset=utf-8\r\n"
                b"Cache-Control: no-cache\r\n"
                b"Connection: keep-alive\r\n"
                b"Access-Control-Allow-Origin: *\r\n\r\n"
            )
            welcome = ("event: status\ndata: %s\n\n" %
                       json.dumps(self.status_snapshot(), ensure_ascii=False)).encode()
            writer.write(welcome)
            await writer.drain()
            while True:
                frame = await q.get()
                if frame is None:  # 服务关闭
                    break
                writer.write(frame)
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            self._subscribers.discard(q)
            try:
                writer.close()
            except Exception:
                pass


async def run_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                     control_port: int = 5007) -> None:
    """独立后端入口：只跑控制面与手机链路，无 GUI。"""
    ctl = ControlServer(host=host, port=control_port)
    await ctl.start()
    try:
        await asyncio.Event().wait()
    finally:
        await ctl.stop()


def main() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    host = os.environ.get("VOX_CONTROL_HOST", DEFAULT_HOST)
    port = int(os.environ.get("VOX_CONTROL_PORT", DEFAULT_PORT))
    try:
        asyncio.run(run_server(host=host, control_port=port))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
