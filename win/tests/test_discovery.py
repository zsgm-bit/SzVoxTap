# -*- coding: utf-8 -*-
"""局域网发现模块单测（回环 UDP，不依赖真实局域网）。"""
import json
import socket
import time
import unittest

from voxtap_win import discovery


class DiscoveryMessageTest(unittest.TestCase):
    def test_make_message(self):
        msg = discovery.make_message(
            "pc", "announce", name="DESKTOP", host="192.168.1.8",
            port=5005, code="szvoxtap://connect?host=192.168.1.8&port=5005")
        self.assertEqual(msg["v"], 1)
        self.assertEqual(msg["t"], "announce")
        self.assertEqual(msg["kind"], "pc")
        self.assertEqual(msg["host"], "192.168.1.8")
        self.assertIn("szvoxtap://connect", msg["code"])
        self.assertTrue(msg["ts"] > 0)


class DiscoveryServiceTest(unittest.TestCase):
    def setUp(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()

    def _wait_peers(self, svc, expect_kind, timeout=2.0):
        end = time.time() + timeout
        while time.time() < end:
            found = [p for p in svc.peers if p["kind"] == expect_kind]
            if found:
                return found
            time.sleep(0.05)
        return []

    def test_udp_receive_and_discover_reply(self):
        """真实 UDP 收包：手机 announce 被电脑缓存，电脑回复 announce。"""
        pc = discovery.DiscoveryService(
            lambda: [discovery.make_message(
                "pc", "announce", name="PC-TEST", host="127.0.0.1",
                port=self.port, code="szvoxtap://connect?host=127.0.0.1")],
            port=self.port, interval=10.0, ttl=2.0)
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sender.settimeout(2.0)
        try:
            self.assertTrue(pc.start())
            phone = discovery.make_message(
                "phone", "discover", name="PHONE-TEST", host="127.0.0.1",
                port=5005, device_id="phone-1")
            sender.sendto(json.dumps(phone).encode("utf-8"),
                          ("127.0.0.1", self.port))
            reply, _ = sender.recvfrom(4096)
            obj = json.loads(reply.decode("utf-8"))
            self.assertEqual(obj["kind"], "pc")
            self.assertEqual(obj["name"], "PC-TEST")
            self.assertIn("szvoxtap://connect", obj["code"])
            self.assertTrue(self._wait_peers(pc, "phone"))
        finally:
            sender.close()
            pc.stop()

    def test_rescan_and_expiry(self):
        pc = discovery.DiscoveryService(
            lambda: [discovery.make_message(
                "pc", "announce", name="PC-TEST", host="127.0.0.1",
                port=self.port, code="szvoxtap://connect?host=127.0.0.1")],
            port=self.port, interval=10.0, ttl=0.5)
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sender.settimeout(1.0)
        try:
            self.assertTrue(pc.start())
            pc.rescan()  # 手动刷新不应抛异常
            # 手机发一次 discover → 电脑立刻单播回带连接码的 announce
            sender.sendto(json.dumps(discovery.make_message(
                "phone", "discover", device_id="phone-1")).encode(),
                ("127.0.0.1", self.port))
            got = json.loads(sender.recvfrom(4096)[0].decode("utf-8"))
            self.assertEqual(got["name"], "PC-TEST")
            self.assertIn("szvoxtap://connect", got["code"])
            # 无人刷新后过期
            time.sleep(0.7)
            self.assertEqual(pc.peers, [])
        finally:
            sender.close()
            pc.stop()

    def test_sender_binds_to_nic_ip(self):
        """广播发送 socket 必须绑定指定网卡 IP，避免 Windows 默认走虚拟网卡。"""
        self.assertTrue(discovery.DiscoveryService._same_subnet(
            "10.0.202.25", "10.0.202.33"))
        self.assertFalse(discovery.DiscoveryService._same_subnet(
            "10.0.202.25", "192.168.178.1"))
        local_ips = [i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None)
                     if i[0] == socket.AF_INET and not i[4][0].startswith(("127.", "169.254."))]
        if not local_ips:
            self.skipTest("无可用非回环 IPv4")
        svc = discovery.DiscoveryService(
            lambda: [], port=self.port, interval=10.0, ttl=2.0)
        try:
            self.assertTrue(svc.start())
            sender = svc._sender_for(local_ips[0])
            self.assertIsNotNone(sender)
            self.assertEqual(sender.getsockname()[0], local_ips[0])
            self.assertIs(svc._sender_for(local_ips[0]), sender)
        finally:
            svc.stop()

    def test_ignore_invalid_and_self(self):
        pc = discovery.DiscoveryService(
            lambda: [], port=self.port, interval=10.0, ttl=2.0)
        try:
            pc.start()
            pc._on_datagram(b"not json", ("127.0.0.1", 1234))
            pc._on_datagram(b"{}", ("127.0.0.1", 1234))
            pc._on_datagram(json.dumps(discovery.make_message(
                "pc", "announce", device_id=discovery.DEVICE_ID)).encode(),
                ("127.0.0.1", 1234))
            self.assertEqual(pc.peers, [])
        finally:
            pc.stop()


if __name__ == "__main__":
    unittest.main()
