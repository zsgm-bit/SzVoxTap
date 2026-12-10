# -*- coding: utf-8 -*-
"""szVoxTap 传输协议：封包与流式解包。

TCP（控制面）包格式（小端）：MAGIC('VX') | VER(1) | TYPE(1) | SEQ(LE16) | LEN(LE16) | PAYLOAD
UDP（媒体面）包格式：在 TCP 头后面再跟 8 字节会话号，因为 UDP 无连接、
                      没有握手上下文，每个包都得自己证明身份。

    MAGIC('VX') | VER(1) | TYPE(1) | SEQ(LE16) | LEN(LE16) | SESSION(8) | PAYLOAD

UDP 一个 datagram 就是一个完整包，不需要 StreamParser 那套粘包/半包处理；
但要容忍乱序与丢包，所以 SEQ 在 UDP 上用于统计丢包与识别重复包。
"""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from enum import IntEnum

MAGIC = b"VX"
VERSION = 1
HEADER = struct.Struct("<2sBBHH")
HEADER_SIZE = HEADER.size

# UDP：头 + 会话号；单包限制按以太网 MTU 留余量，超了回落 TCP
UDP_HEADER = struct.Struct("<2sBBHH8s")
UDP_HEADER_SIZE = UDP_HEADER.size
UDP_SAFE_PAYLOAD = 1200
SESSION_SIZE = 8

# 单包上限（BLE 单包远小于此值），超出视为脏数据直接丢弃，避免异常长度撑爆缓冲
MAX_PAYLOAD = 8 * 1024


class PacketType(IntEnum):
    TEXT = 0x01
    AUDIO_OPUS = 0x02
    AUDIO_PCM = 0x03
    CTRL = 0x04
    MACRO = 0x05
    ACK = 0x06
    INPUT = 0x07  # 鼠标/键盘事件（IP 直连或 USB 网络时替代蓝牙 HID）


@dataclass(frozen=True)
class Packet:
    type: int
    seq: int
    payload: bytes

    def text(self) -> str:
        return self.payload.decode("utf-8", "replace")

    def json(self) -> dict:
        obj = json.loads(self.payload.decode("utf-8", "replace") or "{}")
        return obj if isinstance(obj, dict) else {}

    def __repr__(self) -> str:
        try:
            name = PacketType(self.type).name
        except ValueError:
            name = "0x%02x" % self.type
        return "Packet(%s seq=%d len=%d)" % (name, self.seq, len(self.payload))


def pack(packet_type: int, seq: int, payload: bytes = b"") -> bytes:
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("payload too large: %d" % len(payload))
    return HEADER.pack(MAGIC, VERSION, int(packet_type) & 0xFF,
                       seq & 0xFFFF, len(payload)) + payload


def pack_ctrl(obj: dict, seq: int = 0) -> bytes:
    body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return pack(PacketType.CTRL, seq, body)


def pack_ack(seq: int, ok: bool = True, **extra) -> bytes:
    body = dict({"ok": bool(ok), "seq": seq & 0xFFFF}, **extra)
    return pack(PacketType.ACK, seq, json.dumps(body, separators=(",", ":")).encode("utf-8"))


def pack_udp(session: bytes, packet_type: int, seq: int,
             payload: bytes = b"") -> bytes:
    """媒体面打包：在标准头后带上 8 字节会话号。

    调用方要保证 payload 不超过 UDP_SAFE_PAYLOAD——超出会被 IP 分片，
    丢一片整包就废了，不如回落 TCP。
    """
    if len(session) != SESSION_SIZE:
        raise ValueError("session must be %d bytes" % SESSION_SIZE)
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("payload too large: %d" % len(payload))
    return UDP_HEADER.pack(MAGIC, VERSION, int(packet_type) & 0xFF,
                           seq & 0xFFFF, len(payload), session) + payload


def parse_udp(datagram: bytes) -> tuple[bytes, "Packet"] | None:
    """解析一个 UDP datagram；格式不对返回 None（调用方直接丢弃）。"""
    if len(datagram) < UDP_HEADER_SIZE:
        return None
    magic, version, ptype, seq, length, session = UDP_HEADER.unpack_from(
        datagram, 0)
    if magic != MAGIC or version != VERSION:
        return None
    if length > MAX_PAYLOAD or len(datagram) < UDP_HEADER_SIZE + length:
        return None
    payload = datagram[UDP_HEADER_SIZE:UDP_HEADER_SIZE + length]
    return session, Packet(ptype, seq, payload)


def udp_split(packet: bytes) -> tuple[int, int, bytes] | None:
    """把一条已封好的 TCP 包拆成 (type, seq, payload)，供改走 UDP 时复用。"""
    if len(packet) < HEADER_SIZE:
        return None
    magic, version, ptype, seq, length = HEADER.unpack_from(packet, 0)
    if magic != MAGIC or version != VERSION:
        return None
    if length > MAX_PAYLOAD or len(packet) < HEADER_SIZE + length:
        return None
    return ptype, seq, packet[HEADER_SIZE:HEADER_SIZE + length]


class StreamParser:
    """把蓝牙通知的任意分片拼成完整包。

    - 半包留到下次
    - 粘包逐个产出
    - 魔数错位时向后重同步
    - 长度超过 MAX_PAYLOAD 时丢掉一个字节继续找魔数
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self.dropped_bytes = 0
        self.dropped_packets = 0

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, chunk: bytes) -> list[Packet]:
        if chunk:
            self._buf.extend(chunk)
        out: list[Packet] = []
        while True:
            start = self._buf.find(MAGIC)
            if start < 0:
                # 没有魔数：保留最后 1 字节，可能是半个魔数
                keep = 1 if self._buf.endswith(MAGIC[:1]) else 0
                self.dropped_bytes += len(self._buf) - keep
                del self._buf[: len(self._buf) - keep]
                break
            if start > 0:
                self.dropped_bytes += start
                del self._buf[:start]
            if len(self._buf) < HEADER_SIZE:
                break
            _, version, ptype, seq, length = HEADER.unpack_from(self._buf, 0)
            if version != VERSION or length > MAX_PAYLOAD:
                self.dropped_packets += 1
                self.dropped_bytes += 2
                del self._buf[:2]
                continue
            total = HEADER_SIZE + length
            if len(self._buf) < total:
                break
            payload = bytes(self._buf[HEADER_SIZE:total])
            del self._buf[:total]
            out.append(Packet(ptype, seq, payload))
        return out
