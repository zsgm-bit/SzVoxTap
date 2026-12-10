# -*- coding: utf-8 -*-
"""协议层单测：封包/解包、半包、粘包、错位重同步、超长包丢弃。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from voxtap_win.protocol import (  # noqa: E402
    HEADER_SIZE,
    MAX_PAYLOAD,
    PacketType,
    StreamParser,
    pack,
    pack_ack,
    pack_ctrl,
)


def test_roundtrip_single():
    parser = StreamParser()
    raw = pack(PacketType.TEXT, 7, "你好".encode("utf-8"))
    packets = parser.feed(raw)
    assert len(packets) == 1
    pkt = packets[0]
    assert pkt.type == PacketType.TEXT
    assert pkt.seq == 7
    assert pkt.text() == "你好"


def test_header_layout():
    raw = pack(PacketType.AUDIO_OPUS, 0x1234, b"\x01\x02")
    assert raw[:2] == b"VX"
    assert raw[2] == 1
    assert raw[3] == PacketType.AUDIO_OPUS
    assert raw[4:6] == b"\x34\x12"
    assert raw[6:8] == b"\x02\x00"
    assert len(raw) == HEADER_SIZE + 2


def test_byte_by_byte_feed():
    parser = StreamParser()
    frames = [pack(PacketType.AUDIO_OPUS, i, bytes([i]) * 40) for i in range(5)]
    data = b"".join(frames)
    got = []
    for i in range(len(data)):
        got.extend(parser.feed(data[i:i + 1]))
    assert [p.seq for p in got] == [0, 1, 2, 3, 4]
    assert all(len(p.payload) == 40 for p in got)


def test_sticky_packets():
    parser = StreamParser()
    data = pack(PacketType.TEXT, 1, b"a") + pack(PacketType.TEXT, 2, b"b")
    packets = parser.feed(data)
    assert [p.text() for p in packets] == ["a", "b"]


def test_garbage_prefix_resync():
    parser = StreamParser()
    packets = parser.feed(b"\x00\xff garbage " + pack(PacketType.CTRL, 3, b"{}"))
    assert len(packets) == 1
    assert parser.dropped_bytes > 0


def test_oversize_length_dropped():
    parser = StreamParser()
    bad = b"VX" + bytes([1, PacketType.AUDIO_PCM]) + b"\x00\x00" + (MAX_PAYLOAD + 1).to_bytes(2, "little")
    good = pack(PacketType.TEXT, 9, b"ok")
    packets = parser.feed(bad + good)
    assert [p.text() for p in packets] == ["ok"]
    assert parser.dropped_packets == 1


def test_empty_payload():
    parser = StreamParser()
    packets = parser.feed(pack(PacketType.ACK, 0))
    assert len(packets) == 1
    assert packets[0].payload == b""


def test_ctrl_and_ack_json():
    parser = StreamParser()
    packets = parser.feed(pack_ctrl({"cmd": "rec_start", "mode": 3}, seq=11))
    assert packets[0].json()["cmd"] == "rec_start"
    assert packets[0].json()["mode"] == 3

    packets = parser.feed(pack_ack(11, rtt_ms=18))
    assert packets[0].type == PacketType.ACK
    assert packets[0].json() == {"ok": True, "seq": 11, "rtt_ms": 18}


def test_payload_too_large_rejected():
    with pytest.raises(ValueError):
        pack(PacketType.AUDIO_PCM, 0, b"\x00" * (MAX_PAYLOAD + 1))
