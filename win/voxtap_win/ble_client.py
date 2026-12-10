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
from .protocol import HEADER_SIZE, MAGIC, VERSION  # noqa: F401（供旧代码引用）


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

    @property
    def connected(self) -> bool:
        return self._connected

    async def scan(self, timeout: float = 10.0) -> list[bleak.BLEDevice]:
        """扫描 BLE 设备，返回名字以 SzVoxTap 开头的所有设备。"""
        LOG.info("扫描 BLE %s 秒…", timeout)
        devices = await BleakScanner.discover(timeout=timeout)
        matches = [d for d in devices if (d.name or "").startswith(self._prefix)]
        if not matches:
            LOG.warning("未发现名字以 %s 开头的 BLE 设备", self._prefix)
            LOG.info("附近设备: %s", [(d.name, d.address) for d in devices[:10]])
        for d in matches:
            LOG.info("发现 szVoxTap 候选: %s (%s)", d.name, d.address)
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

        LOG.info("连接 %s (%s)…", device.name, device.address)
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
        LOG.info("BLE 已连接")

        # 列出服务（调试用）
        services = self._client.services
        LOG.debug("GATT services: %s", [s.uuid for s in services])

        gatt_service = services.get_service(SERVICE_UUID)
        if gatt_service is None:
            # 某些 Bleak 版本用字符串 UUID
            gatt_service = services.get_service(SERVICE_UUID.lower())
        if gatt_service is None:
            raise RuntimeError(f"手机未暴露 UUID={SERVICE_UUID} 的服务")

        self._rx_char = gatt_service.get_characteristic(RX_UUID) or gatt_service.get_characteristic(RX_UUID.lower())
        self._tx_char = gatt_service.get_characteristic(TX_UUID) or gatt_service.get_characteristic(TX_UUID.lower())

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

        info = ConnectionInfo(address=device.address, name=device.name or "", rssi=0, mtu=self._mtu)
        self._on_state("connected", info)
        return info

    def _on_rx(self, sender, data: bytearray):
        """收到手机的 Notify。"""
        try:
            self._on_packet(bytes(data))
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
        if self._client and self._connected:
            try:
                if self._rx_char:
                    await self._client.stop_notify(self._rx_char)
            except Exception:
                pass
            await self._client.disconnect()
            LOG.info("已断开")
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
