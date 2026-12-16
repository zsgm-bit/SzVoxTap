"""
电脑端 BLE GATT 客户端：连接手机 szVoxTap，接收 Opus 音频流。
与 Android BlePeripheral.kt 的 UUID 必须一致。
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Optional

import bleak
from bleak import BleakClient, BleakScanner

LOG = logging.getLogger("voxtap.ble")

# 与 BlePeripheral.kt 中的 UUID 一一对应
SERVICE_UUID = "5f0a0001-1b2c-4d3e-8f90-a1b2c3d4e5f6"
RX_UUID = "5f0a0002-1b2c-4d3e-8f90-a1b2c3d4e5f6"  # Notify：手机→电脑 音频帧
TX_UUID = "5f0a0003-1b2c-4d3e-8f90-a1b2c3d4e5f6"  # Write：电脑→手机 控制指令

# 协议头统一定义在 protocol.py：MAGIC=b"VX"，8 字节头，与 Android protocol.dart / VoxTapChannel.kt 一致
from .protocol import HEADER_SIZE, MAGIC, VERSION, StreamParser, pack  # noqa: F401（供旧代码引用）


@dataclass
class ConnectionInfo:
    address: str
    name: str
    rssi: int
    mtu: int = 23


class BleClient:
    """连接 szVoxTap 手机并接收音频流的 BLE 客户端。"""

    def __init__(
        self,
        on_packet=None,
        on_connection_state=None,
        device_name_prefix: str = "SzVoxTap",
    ):
        self._on_packet = on_packet or (lambda pkt: None)
        self._on_state = on_connection_state or (lambda st, info=None: None)
        self._prefix = device_name_prefix
        self._client: Optional[BleakClient] = None
        self._connected = False
        self._mtu = 23
        self._rx_char = None
        self._tx_char = None
        # 手机端一次 Notify 只发一个分包（MTU 默认 23 → 20 字节），
        # 必须用持久 StreamParser 把半包拼成完整 VX 包再交给上层。
        self._parser = StreamParser()

    @property
    def connected(self) -> bool:
        return self._connected

    async def scan(self, timeout: float = 10.0) -> list[bleak.BLEDevice]:
        """扫描 BLE 设备，返回名称以 SzVoxTap 开头或广播了本程序 GATT 服务 UUID 的设备。

        手机端为了不改蓝牙名（避免重启蓝牙栈导致 HID 断开），广播里以
        Service UUID 为准，所以这里同时按 UUID 匹配。
        """
        LOG.debug("扫描 BLE %s 秒…", timeout)
        near_miss: list = []
        try:
            raw = await BleakScanner.discover(timeout=timeout, return_adv=True)
        except TypeError:
            raw = await BleakScanner.discover(timeout=timeout)

        if isinstance(raw, dict):
            items = list(raw.values())
        else:
            items = [(d, None) for d in raw]

        matches: list[bleak.BLEDevice] = []
        for item in items:
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                dev, adv = item[0], item[1]
            else:
                dev, adv = item, None
            name = dev.name or ""
            uuids: list[str] = []
            if adv is not None:
                for attr in ("service_uuids", "uuids"):
                    val = getattr(adv, attr, None)
                    if val:
                        uuids = [str(u).lower() for u in val]
                        break
            if len(near_miss) < 12:
                near_miss.append((name or "<noname>", getattr(dev, "address", ""), uuids[:3]))
            if name.startswith(self._prefix) or SERVICE_UUID in uuids:
                matches.append(dev)
        if not matches:
            LOG.debug("未发现 szVoxTap BLE 设备（按服务 UUID / 名称前缀匹配）；附近设备: %s",
                      near_miss)
        for d in matches:
            LOG.info("发现 szVoxTap BLE 候选: %s (%s)", d.name or "<noname>", d.address)
        return matches

    async def connect(self, device: Optional[bleak.BLEDevice | str] = None,
                      timeout: float = 8.0) -> ConnectionInfo:
        """扫描（如未指定 device）→ 连接 → 发现服务 → 订阅 Notify。"""
        if self._connected:
            LOG.warning("已连接，先 disconnect()")
            return ConnectionInfo("", "", 0)

        if isinstance(device, str):
            device = bleak.BLEDevice(device, device, None, 0)
        if device is None:
            matches = await self.scan(timeout=timeout)
            if not matches:
                raise RuntimeError("未发现 szVoxTap 手机，请确认 App 已启动且蓝牙已开启")
            device = matches[0]

        name = getattr(device, "name", "") or ""
        addr = getattr(device, "address", "")
        LOG.info("连接 %s (%s)…", name, addr)
        self._on_state("connecting")

        self._client = BleakClient(
            device.address,
            timeout=timeout,
            disconnected_callback=self._on_disconnect,
        )
        try:
            await self._client.connect()
        except Exception as exc:
            self._on_state("error", str(exc))
            LOG.error("连接失败: %s", exc)
            raise

        self._connected = True
        self._parser.reset()
        LOG.info("BLE 已连接")

        try:
            # 列出服务（调试用）
            services = self._client.services
            LOG.debug("GATT services: %s", [s.uuid for s in services])

            gatt_service = services.get_service(SERVICE_UUID)
            if gatt_service is None:
                # 某些 Bleak 版本用字符串 UUID
                gatt_service = services.get_service(SERVICE_UUID.lower())
            if gatt_service is None:
                raise RuntimeError(
                    "手机未暴露 UUID=%s 的服务" % SERVICE_UUID)

            self._rx_char = (gatt_service.get_characteristic(RX_UUID)
                             or gatt_service.get_characteristic(RX_UUID.lower()))
            self._tx_char = (gatt_service.get_characteristic(TX_UUID)
                             or gatt_service.get_characteristic(TX_UUID.lower()))

            if self._rx_char is None or self._tx_char is None:
                raise RuntimeError("GATT 特征发现失败，手机端版本可能不兼容")

            LOG.info("订阅 RX Notify …")
            await self._client.start_notify(self._rx_char, self._on_rx)

            # 请求 MTU 提升（Bleak 3.x 自动协商，拿当前值）
            try:
                self._mtu = self._client.mtu_size or 23
            except Exception:
                self._mtu = 23
            LOG.info("协商 MTU=%d", self._mtu)
        except Exception:
            # 连接/服务发现失败必须断开，否则残留连接会让下次重连失败
            try:
                await self._client.disconnect()
            except Exception:
                pass
            self._connected = False
            self._client = None
            raise

        info = ConnectionInfo(address=addr, name=name, rssi=0, mtu=self._mtu)
        self._on_state("connected", info)
        return info

    def _on_rx(self, sender, data: bytearray):
        """收到手机的 Notify：按流式协议重组成完整包后逐个交付。"""
        try:
            for packet in self._parser.feed(bytes(data)):
                # 上层回调按「完整 VX 包字节串」约定（与 TCP/UDP 出包一致）
                self._on_packet(pack(packet.type, packet.seq, packet.payload))
        except Exception as exc:
            LOG.exception("处理包失败: %s", exc)

    def _on_disconnect(self, client):
        LOG.warning("手机主动断开")
        self._connected = False
        self._on_state("disconnected")

    async def send_bytes(self, data: bytes):
        """给手机写原始 VX 包（统一协议格式）。"""
        if not self._connected or self._tx_char is None or self._client is None:
            LOG.warning("未连接，丢弃 %d 字节", len(data))
            return
        try:
            await self._client.write_gatt_char(self._tx_char, bytes(data), response=False)
        except Exception as exc:
            LOG.warning("GATT 写失败: %s", exc)

    async def send_control(self, cmd: str):
        """给手机发文本控制指令（旧接口）。"""
        await self.send_bytes(cmd.encode("utf-8"))

    async def disconnect(self):
        if self._client is not None:
            try:
                if self._rx_char and self._connected:
                    await self._client.stop_notify(self._rx_char)
            except Exception:
                pass
            try:
                if getattr(self._client, "is_connected", False):
                    await self._client.disconnect()
                    LOG.info("已断开")
            except Exception:
                pass
            self._client = None
            self._rx_char = None
            self._tx_char = None
        self._connected = False
        self._on_state("disconnected")


async def test_scan():
    """手动测试：扫描一次打印所有 szVoxTap 候选。"""
    async with BleakScanner() as scanner:
        devices = await scanner.discover(timeout=10)
        for d in devices:
            name = d.name or "<noname>"
            if "szvox" in name.lower() or "SzVox" in name:
                print(f"  ★  {name:30s} {d.address}  rssi={d.rssi}")
            else:
                print(f"     {name:30s} {d.address}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
    asyncio.run(test_scan())
