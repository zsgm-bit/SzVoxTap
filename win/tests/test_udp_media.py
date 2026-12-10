# -*- coding: utf-8 -*-
"""UDP 媒体通道：会话号鉴权、双向收发、无主包丢弃。

控制面（TCP）负责鉴权与配置，媒体面（UDP）只承载音频帧、飞鼠增量和光标
回传。UDP 没有连接概念，所以每个包都带 8 字节会话号——这个用例就是把这套
约定钉死，防止以后有人把会话头去掉。
"""
from __future__ import annotations

import asyncio
import json
import socket

from voxtap_win.protocol import (
    HEADER, MAGIC, VERSION, PacketType, UDP_HEADER, pack, pack_udp, parse_udp,
)
from voxtap_win.tcp_server import TcpServer


def _input_packet(x: int) -> bytes:
    body = json.dumps({"k": "home", "a": "down", "x": x}).encode()
    return pack(PacketType.INPUT, x & 0xFFFF, body)


async def _handshake(server: TcpServer, info):
    """走一遍 TCP 握手，返回 (reader, writer, udp_ctrl)。

    鉴权行第 4 段的能力标记是「愿不愿意开 UDP」——不带这一段的旧版 App
    不会收到会话号，也就不会被多出来的一行 JSON 打乱读循环。
    """
    reader, writer = await asyncio.open_connection("127.0.0.1", info.port)
    assert await reader.readexactly(2) == b"OK"
    writer.write((server.token + "|dev-test|测试机|udp\n").encode("utf-8"))
    await writer.drain()
    line = await asyncio.wait_for(reader.readline(), 2.0)
    return reader, writer, json.loads(line)


def test_udp_roundtrip():
    async def scenario():
        received: list[tuple[bytes, str]] = []
        server = TcpServer(
            on_packet=lambda pkt, did=None: received.append((pkt, did)),
            port=0)
        info = await server.start()
        try:
            assert info.udp_port > 0
            reader, writer, ctrl = await _handshake(server, info)

            # 1) 握手后必须下发会话号，端口与 ServerInfo 一致
            assert ctrl["cmd"] == "udp"
            assert ctrl["port"] == info.udp_port
            session = bytes.fromhex(ctrl["session"])
            assert len(session) == 8

            loop = asyncio.get_running_loop()
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(("127.0.0.1", 0))
            sock.setblocking(False)
            dest = ("127.0.0.1", info.udp_port)

            # 2) 手机 → 电脑：媒体包按 device_id 归属到对应设备
            sock.sendto(pack_udp(session, PacketType.INPUT, 7,
                                 b'{"k":"home","a":"down"}'), dest)
            for _ in range(40):
                if received:
                    break
                await asyncio.sleep(0.02)
            assert received, "UDP 包没有被分发到 on_packet"
            pkt, device_id = received[0]
            assert device_id == "dev-test"
            assert pkt == pack(PacketType.INPUT, 7, b'{"k":"home","a":"down"}')

            # 3) 电脑 → 手机：打通后媒体包走 UDP 发回来源地址
            cursor = pack(PacketType.CTRL, 0, b'{"cmd":"cursor","x":1}\n')
            assert await server.send_media(cursor, "dev-test") is True
            data, _addr = await asyncio.wait_for(
                loop.sock_recvfrom(sock, 2048), 2.0)
            got_session, got_pkt = parse_udp(data)
            assert got_session == session
            assert got_pkt.type == PacketType.CTRL
            assert got_pkt.payload == b'{"cmd":"cursor","x":1}\n'

            # 4) 错会话号的包必须丢弃，不能崩也不该串到设备上
            before = len(received)
            sock.sendto(pack_udp(b"\x00" * 8, PacketType.INPUT, 8, b"{}"), dest)
            await asyncio.sleep(0.15)
            assert len(received) == before
            assert server.udp_dropped >= 1

            # 5) 会话号对但格式坏掉（少一截）也不能崩
            bad = pack_udp(session, PacketType.INPUT, 9, b"{}")[:12]
            sock.sendto(bad, dest)
            await asyncio.sleep(0.1)

            sock.close()
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_legacy_client_gets_no_udp_line():
    """不带能力标记的旧版 App：不能收到会话号，读循环不能被插入一行 JSON。"""
    async def scenario():
        received = []
        server = TcpServer(
            on_packet=lambda p, d=None: received.append(p), port=0)
        info = await server.start()
        try:
            reader, writer = await asyncio.open_connection(
                "127.0.0.1", info.port)
            assert await reader.readexactly(2) == b"OK"
            writer.write((server.token + "|old-dev|旧手机\n").encode("utf-8"))
            await writer.drain()
            writer.write(pack(PacketType.INPUT, 1, b'{"k":"fn","a":"tap"}'))
            await writer.drain()

            for _ in range(20):
                if received:
                    break
                await asyncio.sleep(0.02)
            assert received, "旧客户端的包必须照常处理"

            try:
                extra = await asyncio.wait_for(reader.readline(), 0.4)
                assert extra == b"", "旧客户端不该收到 udp 会话号: %r" % extra
            except asyncio.TimeoutError:
                pass
            writer.close()
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_ready_event_sees_has_udp_already_true():
    """udp/ready 事件触发时，客户端状态必须已经是「已打通」。

    回归用例：早先是在 set udp_addr 之前抛事件，订阅方（界面）在回调里读
    状态快照拿到的还是 has_udp=False，状态行上的「· UDP」要等下一次心跳
    才亮起来——快连快断的会话里根本等不到。
    """
    async def scenario():
        seen: list[list[bool]] = []
        server = TcpServer(port=0)
        server._on_event = lambda ev: (
            seen.append([c.has_udp for c in server.clients])
            if ev.get("state") == "ready" else None)
        info = await server.start()
        try:
            reader, writer, ctrl = await _handshake(server, info)
            session = bytes.fromhex(ctrl["session"])

            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(("127.0.0.1", 0))
            sock.setblocking(False)
            sock.sendto(pack_udp(session, PacketType.CTRL, 1, b'{"cmd":"ping"}'),
                        ("127.0.0.1", info.udp_port))

            for _ in range(40):
                if seen:
                    break
                await asyncio.sleep(0.02)
            assert seen == [[True]], "事件回调里看到的 has_udp 应为 True: %r" % seen

            sock.close()
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_udp_packet_layout():
    """包头布局固定：MAGIC|VER|TYPE|SEQ|LEN|SESSION，长度只算 payload。"""
    session = b"12345678"
    payload = b"hello"
    raw = pack_udp(session, PacketType.AUDIO_OPUS, 3, payload)
    assert len(raw) == UDP_HEADER.size + len(payload)
    magic, version, ptype, seq, length, sess = UDP_HEADER.unpack_from(raw)
    assert (magic, version, ptype, seq, length) == (
        MAGIC, VERSION, int(PacketType.AUDIO_OPUS), 3, len(payload))
    assert sess == session
    assert len(MAGIC) == 2 and HEADER.size == 8


def test_udp_rejects_oversized_or_truncated():
    session = b"12345678"
    raw = pack_udp(session, PacketType.CTRL, 1, b"abc")
    assert parse_udp(raw) is not None
    assert parse_udp(raw[:-1]) is None          # 半包
    assert parse_udp(b"") is None
    assert parse_udp(b"XX" + raw[2:]) is None   # 魔数不对
