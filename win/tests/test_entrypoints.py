# -*- coding: utf-8 -*-
"""入口级冒烟 + TCP 鉴权回归（P0-1 / P0-3）。"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys

from voxtap_win import runtime
from voxtap_win.protocol import HEADER_SIZE, MAGIC, VERSION, PacketType, pack
from voxtap_win.tcp_server import TcpServer


def test_cli_help_no_import_error():
    """旧 CLI 曾因 from .ble_client import VoxTapBle, scan 直接 ImportError。"""
    out = subprocess.run(
        [sys.executable, "-m", "voxtap_win.cli", "--help"],
        capture_output=True, text=True, timeout=30,
    )
    assert out.returncode == 0, out.stderr
    assert "--list" in out.stdout


def test_main_help_has_no_unimplemented_tcp_client():
    out = subprocess.run(
        [sys.executable, "-m", "voxtap_win", "--help"],
        capture_output=True, text=True, timeout=30,
    )
    assert out.returncode == 0, out.stderr
    assert "--tcp-client" not in out.stdout
    assert "--bind-all" in out.stdout


def test_all_wire_frames_are_vx():
    frame = pack(PacketType.TEXT, 7, b"hello")
    assert frame[:2] == MAGIC == b"VX"
    assert frame[2] == VERSION
    assert len(frame) == HEADER_SIZE + 5


def test_adb_subprocess_hidden_no_console_window(monkeypatch):
    """GUI 调 adb 不能弹出空白控制台窗口：必须带 CREATE_NO_WINDOW 且不继承 stdin。"""
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    rv = runtime._run_adb("adb", ["devices", "-l"], timeout=3)
    assert rv.returncode == 0
    assert captured["cmd"] == ["adb", "devices", "-l"]
    kw = captured["kwargs"]
    assert kw["capture_output"] is True
    assert kw["stdin"] is subprocess.DEVNULL
    assert kw["timeout"] == 3
    if os.name == "nt":
        assert kw["creationflags"] & subprocess.CREATE_NO_WINDOW
        assert kw["startupinfo"].dwFlags & subprocess.STARTF_USESHOWWINDOW
        assert kw["startupinfo"].wShowWindow == 0
    else:
        assert "creationflags" not in kw


def test_token_auth_and_pair_gate():
    async def scenario():
        srv = TcpServer(port=0)
        info = await srv.start()
        runner = asyncio.create_task(srv.run_forever())
        await asyncio.sleep(0.05)
        try:
            # 错误 token：收到 ERR auth，不能进入收包循环
            r, w = await asyncio.open_connection("127.0.0.1", srv.bound_port)
            assert await r.readexactly(2) == b"OK"
            w.write(b"wrong-token\n")
            await w.drain()
            assert await asyncio.wait_for(r.readline(), 3) == b"ERR auth\n"
            w.close()
            await asyncio.sleep(0.05)

            # 浏览器直接打开 /pair：只能看到 PIN 门禁页，拿不到连接码
            r2, w2 = await asyncio.open_connection("127.0.0.1", srv.bound_port)
            w2.write(b"GET /pair HTTP/1.1\r\nHost: x\r\n\r\n")
            await w2.drain()
            body = await asyncio.wait_for(r2.read(), 3)
            assert "需要配对码".encode() in body
            assert info.connection_code.encode() not in body
            r2.feed_eof()
            w2.close()

            # 正确 token：放行并允许 VX 包
            r3, w3 = await asyncio.open_connection("127.0.0.1", srv.bound_port)
            assert await r3.readexactly(2) == b"OK"
            got = []
            srv._on_packet = lambda p: got.append(p)
            w3.write((info.token + "\n").encode("ascii"))
            w3.write(pack(PacketType.TEXT, 1, b"hello"))
            await w3.drain()
            await asyncio.sleep(0.2)
            assert srv.connected is True
            assert len(got) == 1
            w3.close()

            # PIN 验证后能看到二维码和连接码
            r4, w4 = await asyncio.open_connection("127.0.0.1", srv.bound_port)
            w4.write(("GET /pair?pin=%s HTTP/1.1\r\nHost: x\r\n\r\n"
                      % info.pair_pin).encode())
            await w4.drain()
            body = await asyncio.wait_for(r4.read(), 3)
            assert info.connection_code.encode() in body
            w4.close()
        finally:
            await srv.stop()
            runner.cancel()
            try:
                await runner
            except asyncio.CancelledError:
                pass

    asyncio.run(scenario())
