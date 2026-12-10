# -*- coding: utf-8 -*-
"""多设备接入：两台手机同时在线、配置按设备隔离。"""
from __future__ import annotations

import asyncio

from voxtap_win import airmouse
from voxtap_win.tcp_server import TcpServer


def _auth(token: str, device_id: str, name: str) -> bytes:
    return ("%s|%s|%s\n" % (token, device_id, name)).encode("utf-8")


def test_two_devices_online_and_targeted_send():
    async def scenario():
        srv = TcpServer(port=0)
        info = await srv.start()
        runner = asyncio.create_task(srv.run_forever())
        await asyncio.sleep(0.05)
        try:
            r1, w1 = await asyncio.open_connection("127.0.0.1", srv.bound_port)
            assert await r1.readexactly(2) == b"OK"
            w1.write(_auth(info.token, "dev-aaa", "Redmi K40"))
            await w1.drain()

            r2, w2 = await asyncio.open_connection("127.0.0.1", srv.bound_port)
            assert await r2.readexactly(2) == b"OK"
            w2.write(_auth(info.token, "dev-bbb", "小米平板"))
            await w2.drain()
            await asyncio.sleep(0.2)

            # 两台同时在，互不踢掉
            assert srv.connected is True
            ids = sorted(d["id"] for d in srv.devices)
            assert ids == ["dev-aaa", "dev-bbb"]
            names = {d["id"]: d["name"] for d in srv.devices}
            assert names["dev-bbb"] == "小米平板"

            # 指定设备：只有它收到
            assert await srv.send(b"only-a\n", "dev-aaa") is True
            assert await asyncio.wait_for(r1.readline(), 2) == b"only-a\n"
            # 另一台不该收到（直接看读缓冲，避免取消 read 把 reader 弄坏）
            await asyncio.sleep(0.2)
            assert getattr(r2, "_buffer", b"") == b""

            # 广播：两台都收到
            await srv.send(b"all\n")
            assert await asyncio.wait_for(r1.readline(), 2) == b"all\n"
            assert await asyncio.wait_for(r2.readline(), 2) == b"all\n"

            w1.close()
            w2.close()
        finally:
            await srv.stop()
            runner.cancel()
            try:
                await runner
            except asyncio.CancelledError:
                pass

    asyncio.run(scenario())


def test_same_device_reconnect_replaces_old_socket():
    async def scenario():
        srv = TcpServer(port=0)
        info = await srv.start()
        runner = asyncio.create_task(srv.run_forever())
        await asyncio.sleep(0.05)
        try:
            r1, w1 = await asyncio.open_connection("127.0.0.1", srv.bound_port)
            await r1.readexactly(2)
            w1.write(_auth(info.token, "dev-aaa", "Redmi K40"))
            await w1.drain()
            await asyncio.sleep(0.15)
            assert len(srv.clients) == 1

            # 同一台重连：旧连接被替换，不能同时留两条（否则事件会处理两遍）
            r2, w2 = await asyncio.open_connection("127.0.0.1", srv.bound_port)
            await r2.readexactly(2)
            w2.write(_auth(info.token, "dev-aaa", "Redmi K40"))
            await w2.drain()
            await asyncio.sleep(0.2)
            assert len(srv.clients) == 1
            assert await srv.send(b"hello\n", "dev-aaa") is True
            assert await asyncio.wait_for(r2.readline(), 2) == b"hello\n"
            w1.close()
            w2.close()
        finally:
            await srv.stop()
            runner.cancel()
            try:
                await runner
            except asyncio.CancelledError:
                pass

    asyncio.run(scenario())


def test_per_device_airmouse_config(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    a = airmouse.save_config({"sensitivity": 2.0}, "dev-aaa")
    b = airmouse.save_config({"sensitivity": 4.5}, "dev-bbb")
    assert a["sensitivity"] == 2.0 and b["sensitivity"] == 4.5

    # 各自读回自己的，互不影响
    assert airmouse.load_config("dev-aaa")["sensitivity"] == 2.0
    assert airmouse.load_config("dev-bbb")["sensitivity"] == 4.5

    # 没单独存过的设备退回全局默认
    airmouse.save_config({"sensitivity": 3.0})
    assert airmouse.load_config("dev-new")["sensitivity"] == 3.0
    assert not airmouse.has_device_config("dev-new")

    # 设备 id 里的非法字符不能逃出配置目录
    path = airmouse.device_config_path("../../evil")
    assert path.parent.name == "devices"
