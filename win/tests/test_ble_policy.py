# -*- coding: utf-8 -*-
"""蓝牙硬规则：启动不占用蓝牙；蓝牙只在用户显式操作后做一次有界尝试，不循环扫描/重连。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import voxtap_win.ble_client as ble_client_mod
from voxtap_win import runtime
from voxtap_win.runtime import ServerRuntime


class _FakeAdapter:
    name = "win"


class _FakeServer:
    """最小 TcpServer 替身，避免策略测试绑定真实端口。"""

    def __init__(self, port=0, bind_all=False, on_event=None):
        self.port = port
        self.bind_all = bind_all
        self.on_event = on_event
        self.bound_hosts = ["127.0.0.1"]
        self._on_packet = None
        self._never = asyncio.Event()

    async def start(self):
        return SimpleNamespace(
            port=5005, udp_port=0, connection_code="code", pair_url="",
            token="tok", pair_pin="123456", host="127.0.0.1",
        )

    async def run_forever(self):
        await self._never.wait()

    async def stop(self):
        pass


def test_ble_policy_is_hardcoded():
    assert ServerRuntime.STARTUP_CHANNEL == "lan"
    assert ServerRuntime.BLE_SCAN_TIMEOUT == 6.0
    assert ServerRuntime.BLE_CONNECT_TIMEOUT == 10.0


def test_startup_never_starts_ble_even_if_channel_bt(monkeypatch):
    """即使上次保存的是蓝牙通道，服务启动也必须固定网络通道且不启动 BLE。"""
    ble_starts = []
    monkeypatch.setattr(runtime, "TcpServer", _FakeServer)
    monkeypatch.setattr(
        ServerRuntime, "_ensure_ble_task",
        lambda self: ble_starts.append("started"),
    )

    async def scenario():
        rt = ServerRuntime(port=0, channel="bt", adapter=_FakeAdapter())
        logs: list[str] = []
        rt.on_log = logs.append
        task = asyncio.create_task(rt.serve())
        await asyncio.sleep(0.1)
        assert rt.channel == "lan", "启动时必须回落到网络通道"
        assert rt._ble_task is None, "启动时不得创建 BLE 任务"
        assert ble_starts == [], "启动时不得触发任何 BLE 扫描"
        rt.stop()
        await asyncio.wait_for(task, 3.0)

    asyncio.run(scenario())


def test_ble_scan_is_single_shot_not_found_then_stops(monkeypatch):
    """未发现设备：只扫描一次，随即 stopped/not_found，不循环重试。"""
    instances = []

    class FakeBleClient:
        def __init__(self):
            self.scans = []
            self.disconnects = 0
            self.connected = False
            self._on_packet = None
            instances.append(self)

        async def scan(self, timeout=10.0):
            self.scans.append(timeout)
            return []

        async def connect(self, device=None, timeout=8.0):
            raise AssertionError("未发现设备时不应尝试连接")

        async def disconnect(self):
            self.disconnects += 1

    monkeypatch.setattr(ble_client_mod, "BleClient", FakeBleClient)

    async def scenario():
        rt = ServerRuntime(adapter=_FakeAdapter())
        rt.channel = "bt"
        logs: list[str] = []
        rt.on_log = logs.append
        await asyncio.wait_for(rt._ble_loop(), 3.0)
        assert len(instances) == 1
        assert instances[0].scans == [ServerRuntime.BLE_SCAN_TIMEOUT]
        assert rt.ble_state == "not_found"
        assert rt.ble_connected is False
        assert rt._ble_task is None or rt._ble_task.done()
        assert any("不自动重试" in line for line in logs)
        assert any("已停止扫描" in line for line in logs)

    asyncio.run(scenario())


def test_ble_disconnect_does_not_auto_rescan(monkeypatch):
    """连上后再断开：不自动重连/重扫，直接结束本次尝试。"""
    instances = []

    class FakeBleClient:
        def __init__(self):
            self.scans = []
            self.connects = 0
            self.disconnects = 0
            self.connected = False
            self._on_packet = None
            instances.append(self)

        async def scan(self, timeout=10.0):
            self.scans.append(timeout)
            return [SimpleNamespace(name="SzVoxTap", address="AA:BB")]

        async def connect(self, device=None, timeout=8.0):
            self.connects += 1
            self.connected = True
            return SimpleNamespace(name="SzVoxTap", address="AA:BB", mtu=23)

        async def disconnect(self):
            self.disconnects += 1

    monkeypatch.setattr(ble_client_mod, "BleClient", FakeBleClient)

    async def scenario():
        rt = ServerRuntime(adapter=_FakeAdapter())
        rt.channel = "bt"
        logs: list[str] = []
        rt.on_log = logs.append

        async def drop_later():
            await asyncio.sleep(0.05)
            if instances:
                instances[0].connected = False

        asyncio.create_task(drop_later())
        await asyncio.wait_for(rt._ble_loop(), 3.0)
        assert len(instances) == 1
        assert len(instances[0].scans) == 1, "断开后不得重新扫描"
        assert instances[0].connects == 1, "断开后不得自动重连"
        assert rt.ble_state == "disconnected"
        assert rt.ble_connected is False
        assert any("不自动重连" in line for line in logs)

    asyncio.run(scenario())
