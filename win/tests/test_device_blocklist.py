# -*- coding: utf-8 -*-
"""设备禁用 / 拉黑：持久化 + 鉴权拒绝 + 在线踢除。"""
from __future__ import annotations

import asyncio

from voxtap_win import device_blocklist
from voxtap_win.tcp_server import TcpServer


def test_blocklist_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("VOXTAP_DATA_DIR", str(tmp_path))
    assert device_blocklist.list_blocked() == []
    device_blocklist.block_device("dev-1", "Redmi K40", "blocked")
    device_blocklist.block_device("dev-2", "iPad", "disabled")
    assert device_blocklist.is_blocked("dev-1")
    assert device_blocklist.is_blocked("dev-2")
    assert not device_blocklist.is_blocked("dev-3")
    assert {b["id"]: b["mode"] for b in device_blocklist.list_blocked()} == {
        "dev-1": "blocked", "dev-2": "disabled"}
    device_blocklist.unblock_device("dev-1")
    assert not device_blocklist.is_blocked("dev-1")
    assert device_blocklist.is_blocked("dev-2")


def test_blocked_device_rejected_by_server(tmp_path, monkeypatch):
    monkeypatch.setenv("VOXTAP_DATA_DIR", str(tmp_path))

    async def scenario():
        events = []
        srv = TcpServer(port=0, on_event=events.append)
        info = await srv.start()
        runner = asyncio.create_task(srv.run_forever())
        await asyncio.sleep(0.05)
        try:
            device_blocklist.block_device("dev-bad", "坏手机", "blocked")
            r, w = await asyncio.open_connection("127.0.0.1", srv.bound_port)
            assert await r.readexactly(2) == b"OK"
            w.write(("%s|dev-bad|坏手机\n" % info.token).encode("utf-8"))
            await w.drain()
            assert await asyncio.wait_for(r.readline(), 2) == b"ERR blocked\n"
            assert not srv.connected
            assert any(e.get("state") == "device_blocked" for e in events)
            w.close()

            device_blocklist.block_device("dev-online", "在线手机", "blocked")
            r2, w2 = await asyncio.open_connection("127.0.0.1", srv.bound_port)
            assert await r2.readexactly(2) == b"OK"
            w2.write(("%s|dev-ok|好手机\n" % info.token).encode("utf-8"))
            await w2.drain()
            await asyncio.sleep(0.15)
            assert [d["id"] for d in srv.devices] == ["dev-ok"]
            # 中途拉黑在线设备 → 立刻断开
            srv.kick_device("dev-ok")
            await asyncio.sleep(0.15)
            assert not srv.connected
            w2.close()
        finally:
            await srv.stop()
            runner.cancel()
            try:
                await runner
            except asyncio.CancelledError:
                pass

    asyncio.run(scenario())
