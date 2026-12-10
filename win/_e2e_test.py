"""
szVoxTap 端到端自检脚本（完全不依赖真机）：
  1. 电脑端启动 TCP Server（监听 0.0.0.0:5005）
  2. 电脑端自己当 Client 连 localhost:5005，按真实握手流程
  3. Client 发一段 SVTP 封包的 PCM 音频帧 + Opus 帧
  4. Server 收到后用 StreamParser 正确解析出类型和 payload

如果 4 步全通，说明协议 + 传输层没问题——真机只差最后一跳。
"""
from __future__ import annotations
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from voxtap_win.protocol import StreamParser, PacketType, pack  # type: ignore
from voxtap_win.tcp_server import TcpServer, get_local_ips, make_connection_code  # type: ignore


async def test():
    # ---- 1. Server ----
    print("=" * 60)
    print(" 1️⃣  启动 TCP Server")
    print("=" * 60)
    server = TcpServer(port=5005)
    received = []
    server._on_packet = received.append
    info = await server.start()
    print(f"  ✅ 监听 0.0.0.0:5005")
    print(f"  📍 本机 IP: {get_local_ips()}")
    print(f"  🔗 连接码: {info.connection_code}")

    # 后台跑 serve_forever（在它自己的 asyncio 里）
    server_task = asyncio.create_task(server.run_forever())
    await asyncio.sleep(0.3)  # 等 bind 完成

    # ---- 2. Client 握手 ----
    print()
    print("=" * 60)
    print(" 2️⃣  Client 连 localhost:5005")
    print("=" * 60)
    reader, writer = await asyncio.open_connection("127.0.0.1", 5005)
    # 握手 1：等 Server 发 OK
    ack = await reader.readexactly(2)
    print(f"  Server 发 OK: {ack}")
    assert ack == b"OK", f"Expected b'OK', got {ack}"
    # 局域网模式：跳过 UUID 校验（Client 直接发 SVTP 包）
    print(f"  ✅ LAN 模式，跳过 UUID 握手")

    # ---- 3. Client 发真实 SVTP 音频帧 ----
    print()
    print("=" * 60)
    print(" 3️⃣  Client 发 SVTP 封包（PCM 640 bytes + Opus 50 bytes）")
    print("=" * 60)
    # 先 Opus 50 bytes
    opus_payload = bytes(range(50))
    opus_pkt = pack(PacketType.AUDIO_OPUS, 1, opus_payload)
    writer.write(opus_pkt)
    await writer.drain()
    print(f"  ✅ Opus 包: {len(opus_pkt)} bytes (头 8 + 数据 {len(opus_payload)})")

    # 等 Server 收到
    await asyncio.sleep(0.1)

    # 再 PCM 640 bytes（暴力模式）
    pcm_payload = bytes([i % 256 for i in range(640)])
    pcm_pkt = pack(PacketType.AUDIO_PCM, 2, pcm_payload)
    writer.write(pcm_pkt)
    await writer.drain()
    print(f"  ✅ PCM 包: {len(pcm_pkt)} bytes (头 8 + 数据 {len(pcm_payload)})")

    # 等 Server 收完
    await asyncio.sleep(0.3)

    # 关闭连接
    writer.close()
    await writer.wait_closed()
    await asyncio.sleep(0.3)

    # ---- 4. 验证 Server 正确解析 ----
    print()
    print("=" * 60)
    print(" 4️⃣  Server 解析结果")
    print("=" * 60)
    assert len(received) == 2, f"Expected 2 packets, got {len(received)}"
    parser = StreamParser()
    pkts1 = parser.feed(received[0])
    assert len(pkts1) == 1, f"Expected 1 parsed, got {len(pkts1)}"
    p1 = pkts1[0]
    assert p1.type == PacketType.AUDIO_OPUS, f"Expected Opus, got {p1.type}"
    assert len(p1.payload) == 50, f"Expected 50 bytes Opus, got {len(p1.payload)}"
    print(f"  ✅ Opus:  type=0x{p1.type:02x}  payload={len(p1.payload)}  seq={p1.seq}")

    parser2 = StreamParser()
    pkts2 = parser2.feed(received[1])
    assert len(pkts2) == 1, f"Expected 1 parsed, got {len(pkts2)}"
    p2 = pkts2[0]
    assert p2.type == PacketType.AUDIO_PCM, f"Expected PCM, got {p2.type}"
    assert len(p2.payload) == 640, f"Expected 640 bytes PCM, got {len(p2.payload)}"
    print(f"  ✅ PCM:   type=0x{p2.type:02x}  payload={len(p2.payload)}  seq={p2.seq}")

    # ---- 5. 清场 ----
    print()
    print("=" * 60)
    print(" 5️⃣  全部通过 ✅")
    print("=" * 60)
    server._connected = False
    await server.stop()
    server_task.cancel()


asyncio.run(test())
