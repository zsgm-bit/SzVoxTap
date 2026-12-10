"""
电脑端 TCP 客户端：连接 szVoxTap 手机的 TCP Server，接收音频流。
"""
from __future__ import annotations

import asyncio
import logging
import socket
import struct
from dataclasses import dataclass
from typing import Optional

from .protocol import StreamParser, pack

LOG = logging.getLogger("voxtap.tcp")

DEFAULT_PORT = 5005
DEFAULT_UUID = "szvoxtap-lan-2026"  # 局域网暴力模式的握手码


async def _read_utf(reader: asyncio.StreamReader) -> str:
    """DataInputStream.readUTF 的对端：u16 长度 + UTF-8 文本。"""
    raw = await reader.readexactly(2)
    (size,) = struct.unpack(">H", raw)
    return (await reader.readexactly(size)).decode("utf-8", "replace")


def _write_utf(writer: asyncio.StreamWriter, text: str) -> None:
    body = text.encode("utf-8")
    writer.write(struct.pack(">H", len(body)) + body)


@dataclass
class ConnectionInfo:
    host: str
    port: int
    mode: str  # LAN_BRUTE / INTERNET
    mtu: int = 65536  # TCP MTU 比 BLE 大得多


class TcpClient:
    def __init__(self, on_packet=None, device_uuid: str = DEFAULT_UUID):
        self._on_packet = on_packet or (lambda p: None)
        self._uuid = device_uuid
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._connected = False
        self._mode = "LAN_BRUTE"

    @property
    def connected(self) -> bool:
        return self._connected

    async def connect(self, host: Optional[str] = None, port: int = DEFAULT_PORT) -> ConnectionInfo:
        """
        连接手机 TCP Server。
        - host=None：自动探测局域网（192.168.x.x / 10.x.x.x / 172.16-31.x.x）
        - host 指定：直接连
        """
        if host is None:
            host = await self._auto_probe(port)

        LOG.info("连接 TCP %s:%d", host, port)
        self._reader, self._writer = await asyncio.open_connection(host, port)
        self._connected = True

        # 握手：互联网模式先写 UUID（writeUTF 格式），再读手机的 writeUTF("OK")
        # 局域网暴力模式手机直接发 writeUTF("OK")，不必发 UUID
        try:
            if self._mode == "INTERNET":
                _write_utf(self._writer, self._uuid)
                await self._writer.drain()
            ack = await asyncio.wait_for(_read_utf(self._reader), timeout=8.0)
            if ack != "OK":
                raise RuntimeError("手机端握手返回 %r（期望 OK）" % ack)
        except asyncio.TimeoutError as exc:
            raise RuntimeError("手机端握手超时") from exc

        info = ConnectionInfo(host=host, port=port, mode=self._mode)
        LOG.info("TCP 已连接 mode=%s", info.mode)
        return info

    async def run_forever(self):
        """持续接收包，直到断开。与 PC Server 共用 protocol.StreamParser。"""
        assert self._reader is not None
        parser = StreamParser()
        while self._connected:
            try:
                data = await self._reader.read(4096)
                if not data:
                    break
                for pkt in parser.feed(data):
                    self._on_packet(pack(pkt.type, pkt.seq, pkt.payload))
            except (ConnectionResetError, ConnectionRefusedError,
                    asyncio.IncompleteReadError) as exc:
                LOG.warning("TCP 断开: %s", exc)
                break
            except Exception as exc:
                LOG.exception("TCP recv 异常: %s", exc)
                break
        self._connected = False

    async def disconnect(self):
        self._connected = False
        if self._writer:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except Exception:
                pass
        self._reader = None
        self._writer = None

    # ---- 局域网自动探测 ----

    async def _auto_probe(self, port: int, timeout: float = 0.3) -> str:
        """扫本机所有非回环 IP，挑第一个能连上的（局域网暴力模式）。"""
        local_ips = _get_local_ips()
        LOG.info("本机 IP: %s", local_ips)
        for ip in local_ips:
            for suffix in range(2, 10):  # 猜前 8 个主机
                candidate = ip.rsplit(".", 1)[0] + f".{suffix}"
                try:
                    fut = asyncio.open_connection(candidate, port)
                    reader, writer = await asyncio.wait_for(fut, timeout=timeout)
                    writer.close()
                    await writer.wait_closed()
                    LOG.info("探测到 szVoxTap: %s:%d", candidate, port)
                    return candidate
                except (ConnectionRefusedError, asyncio.TimeoutError, OSError):
                    continue
        LOG.warning("自动探测没找到，等你手动 --host 指定")
        # 返回本机自己，让 connect 报错提示用户
        return local_ips[0] if local_ips else "127.0.0.1"


def _get_local_ips() -> list[str]:
    """获取本机所有 IPv4 非回环 IP。"""
    ips = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            ip = info[4][0]
            if "." in ip and not ip.startswith("127."):
                ips.append(ip)
    except Exception:
        pass
    return list(dict.fromkeys(ips))  # 去重保序
