# -*- coding: utf-8 -*-
"""局域网设备发现（参考 LocalSend 的 UDP 广播/多播 + 定期宣告 + 主动探测）。

不依赖第三方库、不依赖 Qt，纯标准库实现，便于单测。

协议（UDP，默认端口 53318，与 LocalSend 的 53317 分开避免串扰）：
    {"v":1,"t":"announce"|"discover"|"bye",
     "kind":"pc"|"phone","id":"...","name":"...","host":"...",
     "port":5005,"code":"szvoxtap://connect?...","ts":<epoch>}

- 每 [ANNOUNCE_INTERVAL] 秒向广播 255.255.255.255 与多播 [MULTICAST_GROUP]
  发一次 announce + discover；多网卡时按每个本地 IP 各宣告一次（连接码里的
  host 与网卡对应，避免跨子网拿到连不上的地址）。
- 收到对方的 discover 立刻单播回自己的 announce；收到 announce 记入缓存，
  超过 [PEER_TTL] 秒没刷新就过期；收到 bye 立即移除。
- 电脑端不因发现结果自动建连：手机端列出已发现的电脑供用户选择，
  电脑端只对已经过 token 鉴权且不在禁用/拉黑名单的设备放行。
"""
from __future__ import annotations

import json
import logging
import re
import select
import socket
import struct
import threading
import time
import uuid
from typing import Callable

LOG = logging.getLogger("voxtap.discovery")

DEFAULT_PORT = 53318
MULTICAST_GROUP = "224.0.0.168"
BROADCAST_ADDR = "255.255.255.255"
PROTOCOL_VERSION = 1
ANNOUNCE_INTERVAL = 2.0
PEER_TTL = 7.0

# 进程级稳定设备 id（每次启动相同，重启后不变，方便拉黑名单识别）
DEVICE_ID = "pc-%s" % uuid.uuid5(uuid.NAMESPACE_DNS, "szvoxap.discovery.pc").hex[:16]


def local_name() -> str:
    try:
        return socket.gethostname() or "szVoxTap 电脑"
    except OSError:
        return "szVoxTap 电脑"


def make_message(kind: str, msg_type: str, *, name: str = "",
                 host: str = "", port: int = 0, code: str = "",
                 device_id: str = "") -> dict:
    """构造一条发现报文（纯函数，便于测试）。"""
    return {
        "v": PROTOCOL_VERSION,
        "t": msg_type,
        "kind": kind,
        "id": device_id or DEVICE_ID,
        "name": name or local_name(),
        "host": host,
        "port": int(port),
        "code": code,
        "ts": int(time.time()),
    }


class Peer:
    __slots__ = ("id", "kind", "name", "host", "port", "code", "seen_at")

    def __init__(self, msg: dict, now: float) -> None:
        self.id = str(msg.get("id") or "")
        self.kind = str(msg.get("kind") or "phone")
        self.name = str(msg.get("name") or self.id[:8] or "设备")
        self.host = str(msg.get("host") or "")
        self.port = int(msg.get("port") or 0)
        self.code = str(msg.get("code") or "")
        self.seen_at = now

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "name": self.name,
            "host": self.host, "port": self.port, "code": self.code,
        }


class DiscoveryService:
    """后台线程的 UDP 发现服务：两端协议对称。"""

    def __init__(self, messages: Callable[[], list[dict]],
                 on_peers: Callable[[list[dict]], None] | None = None,
                 port: int = DEFAULT_PORT,
                 interval: float = ANNOUNCE_INTERVAL,
                 ttl: float = PEER_TTL):
        # messages() 返回每次宣告要发出的报文列表（电脑端可能有多网卡）
        self._messages = messages
        self._on_peers = on_peers
        self._port = int(port)
        self._interval = float(interval)
        self._ttl = float(ttl)
        self._peers: dict[str, Peer] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None
        # 按本地网卡 IP 绑定的发送 socket：Windows 在 INADDR_ANY 上发广播/多播
        # 会选到 VMware/Hyper-V 等虚拟网卡，必须显式从目标网卡出包。
        self._send_socks: dict[str, socket.socket] = {}

    @property
    def peers(self) -> list[dict]:
        now = time.time()
        with self._lock:
            stale = [k for k, p in self._peers.items()
                     if now - p.seen_at > self._ttl]
            for k in stale:
                self._peers.pop(k, None)
            return [p.to_dict() for p in self._peers.values()]

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return True
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            try:
                mreq = struct.pack(
                    "4s4s", socket.inet_aton(MULTICAST_GROUP),
                    socket.inet_aton("0.0.0.0"))
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            except OSError:
                # 个别网卡不支持多播时仍有广播通路
                pass
            sock.bind(("", self._port))
            sock.setblocking(False)
            self._sock = sock
        except OSError as exc:
            LOG.warning("局域网发现端口 %d 不可用: %s", self._port, exc)
            return False
        self._stop.clear()
        # 起来先发一次 + 主动探测，不等 2 秒
        self._broadcast_all()
        self._thread = threading.Thread(
            target=self._loop, name="voxtap-discovery", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._send_json(make_message("pc", "bye"),
                                (BROADCAST_ADDR, self._port))
                self._send_json(make_message("pc", "bye"),
                                (MULTICAST_GROUP, self._port))
            except OSError:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        for s in self._send_socks.values():
            try:
                s.close()
            except OSError:
                pass
        self._send_socks.clear()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        with self._lock:
            self._peers.clear()

    def rescan(self) -> None:
        """用户手动刷新：立刻广播 + 主动探测。"""
        self._broadcast_all()

    # ------------------------------------------------------------ 内部
    @staticmethod
    def _same_subnet(a: str, b: str) -> bool:
        """粗粒度同网段判断（/24），用于拦截虚拟网卡 IP。"""
        pa, pb = a.split("."), b.split(".")
        return len(pa) == 4 and len(pb) == 4 and pa[:3] == pb[:3]

    def _sender_for(self, local_ip: str) -> socket.socket | None:
        """取/建绑定到指定本地网卡的发送 socket。"""
        if not local_ip or local_ip in ("127.0.0.1",) or \
                local_ip.startswith("169.254."):
            return self._sock
        s = self._send_socks.get(local_ip)
        if s is not None:
            return s
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            try:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                             socket.inet_aton(local_ip))
            except OSError:
                pass
            s.bind((local_ip, 0))
            self._send_socks[local_ip] = s
            return s
        except OSError:
            try:
                s.close()
            except OSError:
                pass
            return self._sock

    def _sender_to(self, remote_ip: str) -> socket.socket | None:
        """单播回复时优先使用与对端同网段的网卡。"""
        for local_ip, s in self._send_socks.items():
            if self._same_subnet(local_ip, remote_ip):
                return s
        return self._sock

    def _send_json(self, msg: dict, addr: tuple,
                   sender: socket.socket | None = None) -> None:
        sock = sender if sender is not None else self._sock
        if sock is None:
            return
        data = json.dumps(msg, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        try:
            sock.sendto(data, addr)
        except OSError:
            pass

    def _broadcast_all(self) -> None:
        targets = ((BROADCAST_ADDR, self._port),
                   (MULTICAST_GROUP, self._port),
                   ("127.0.0.1", self._port))
        seen_ips: set[str] = set()
        for msg in self._messages():
            ip = str(msg.get("host") or "")
            sender = self._sender_for(ip) if ip else self._sock
            for addr in targets:
                self._send_json(msg, addr, sender)
            if ip:
                seen_ips.add(ip)
        # 主动探测：让只听不 advertise 的对端回包；每张网卡各探一次
        probe = make_message("pc", "discover")
        for ip in (sorted(seen_ips) or [""]):
            sender = self._sender_for(ip) if ip else self._sock
            for addr in targets:
                self._send_json(probe, addr, sender)

    def _loop(self) -> None:
        last_send = 0.0
        last_notify = 0.0
        while not self._stop.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                ready, _, _ = select.select([sock], [], [], 0.2)
            except (OSError, ValueError):
                break
            if ready:
                try:
                    data, addr = sock.recvfrom(4096)
                    self._on_datagram(data, addr)
                except BlockingIOError:
                    pass
                except OSError:
                    break
            now = time.time()
            if now - last_send >= self._interval:
                self._broadcast_all()
                last_send = now
            if now - last_notify >= 0.5:
                if self._on_peers:
                    try:
                        self._on_peers(self.peers)
                    except Exception:
                        LOG.debug("发现回调异常", exc_info=True)
                last_notify = now

    def _on_datagram(self, data: bytes, addr: tuple) -> None:
        try:
            msg = json.loads(data.decode("utf-8", "replace"))
        except (UnicodeDecodeError, ValueError):
            return
        if not isinstance(msg, dict) or msg.get("v") != PROTOCOL_VERSION:
            return
        kind = str(msg.get("kind") or "")
        mtype = str(msg.get("t") or "")
        if kind not in ("pc", "phone") or mtype not in ("announce", "discover", "bye"):
            return
        # 忽略自己的广播（端口/主机回环）
        if msg.get("id") == DEVICE_ID:
            return
        now = time.time()
        pid = str(msg.get("id") or "")
        if not pid:
            return
        if mtype == "bye":
            with self._lock:
                self._peers.pop(pid, None)
            return
        if mtype == "discover" and kind == "phone":
            # 手机在找电脑：立刻单播回自己的宣告（含连接码）
            sender = self._sender_to(str(addr[0]) if addr else "")
            for ans in self._messages():
                self._send_json(ans, addr, sender)
        # 用实际上送包的源 IP 修正 host 与连接码里的 host，保证连到真正可达的
        # 那张网卡。仅当报文字段缺失或源 IP 与报文字段同网段时才采信源 IP，
        # 避免 Windows 广播默认走 VMware 虚拟网卡导致 host 被污染。
        src_ip = str(addr[0]) if addr else ""
        host_in_msg = str(msg.get("host") or "")
        if src_ip and src_ip not in ("127.0.0.1",) and \
                not src_ip.startswith("169.254.") and \
                (not host_in_msg or self._same_subnet(src_ip, host_in_msg)):
            msg = dict(msg)
            msg["host"] = src_ip
            code = str(msg.get("code") or "")
            if code.startswith("szvoxtap://"):
                msg["code"] = re.sub(
                    r"([?&]host=)[^&]+", lambda m: m.group(1) + src_ip, code)
        peer = Peer(msg, now)
        with self._lock:
            self._peers[pid] = peer
