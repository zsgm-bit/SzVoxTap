"""
szVoxTap 电脑端 TCP Server：监听端口等手机来连。

手机端扫二维码（或手动输连接码） → 当 TCP Client 连电脑 → 发音频帧。
公网/局域网通用：
  - 局域网模式：电脑用内网 IP（192.168.x.x / 10.x.x.x）
  - 公网模式：电脑用公网 IP + 端口映射

连接码格式：szvoxtap://connect?host=<IP>&port=<PORT>&uuid=<UUID>&token=<TOKEN>&mode=lan|internet

安全约定（P0-1）：
  - 每次 start() 生成随机 token，连接码/二维码才带 token；
  - 客户端连上后必须先发一行 token 才能发任何 VX 包；
  - 默认只绑「主网卡 IP + 127.0.0.1」，不监听 0.0.0.0；
  - 浏览器配对页必须带正确 token 或电脑端显示的 6 位 PIN 才展示二维码。
"""
from __future__ import annotations

import asyncio
import hmac
import inspect
import json
import logging
import secrets
import socket
from dataclasses import dataclass
from typing import Optional

from . import device_blocklist
from .protocol import (
    SESSION_SIZE, StreamParser, UDP_SAFE_PAYLOAD, pack, pack_udp, parse_udp,
    udp_split,
)

LOG = logging.getLogger("voxtap.tcp_server")

DEFAULT_PORT = 5005
DEFAULT_UUID = "szvoxtap-lan-2026"
AUTH_TIMEOUT = 6.0
SNIFF_TIMEOUT = 0.35          # 只用于区分浏览器 GET / App 静默连接
MAX_AUTH_LINE = 128
PIN_ROTATE_SECONDS = 300      # 配对 PIN 轮换周期（浏览器配对页用，App 走 token）


def new_token() -> str:
    """每次启动独立的配对 token（URL-safe，不含 & / =）。"""
    return secrets.token_urlsafe(12)


def new_pair_pin() -> str:
    """配对页兜底 PIN，在电脑端日志/GUI 明示。"""
    return "%06d" % secrets.randbelow(1000000)


@dataclass
class Client:
    """一台已鉴权接入的手机。

    多设备是常态（手机 + 平板 + 备用机），每台单独保存配置，
    所以连接必须带着稳定的设备身份，不能只认「最近一条 socket」。
    """
    device_id: str
    name: str
    peer: str
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    connected_at: float = 0.0
    # 这台设备是否要求 15Hz 回传光标位置（飞鼠开着时才要）
    watching: bool = False
    # UDP 媒体通道：鉴权后下发的 8 字节会话号，手机每个媒体包都要带上
    session: bytes = b""
    # 手机第一次发来 UDP 包时把它的来源地址记下来（也是 NAT 打洞的结果）
    udp_addr: tuple | None = None
    udp_rx: int = 0
    udp_lost: int = 0
    udp_dup: int = 0
    _udp_seq: int = -1

    @property
    def label(self) -> str:
        return self.name or self.device_id[:8]

    @property
    def has_udp(self) -> bool:
        return self.udp_addr is not None


@dataclass
class ServerInfo:
    host: str
    port: int
    connection_code: str  # szvoxtap:// 格式（App 内解析）
    pair_url: str = ""    # http:// 格式（系统相机可扫，浏览器打开配对页）
    token: str = ""
    pair_pin: str = ""
    udp_port: int = 0     # 媒体面端口（TCP 端口 +1，被占用时由系统分配）


class UdpMediaProtocol(asyncio.DatagramProtocol):
    """媒体面接收：一个 datagram 一个包，解析完交给 server 分发。"""

    def __init__(self, server: "TcpServer") -> None:
        self._server = server
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport) -> None:  # noqa: N802
        self.transport = transport

    def datagram_received(self, data: bytes, addr) -> None:  # noqa: N802
        self._server._on_udp(data, addr)

    def error_received(self, exc) -> None:  # noqa: N802
        LOG.debug("UDP 错误: %s", exc)


def get_local_ips() -> list[str]:
    """获取本机全部可用 IPv4，走默认路由的那个排第一。

    多网卡（WiFi + 有线 + VMware/Hyper-V/WSL 虚拟网卡）时不能只返回一个：
    界面下拉里能选到任意一张网卡的地址，二维码也会用选中的地址，服务端
    只绑主网卡就会出现「同一 VLAN 也连不上」——地址是真的，只是没人监听。
    """
    primary = ""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # 向公网地址发个包触发路由表查询，拿到默认出口的源地址
        s.connect(("223.5.5.5", 80))
        primary = s.getsockname()[0]
        s.close()
    except OSError:
        pass

    ips: list[str] = []
    if primary and not primary.startswith(("127.", "169.254.")):
        ips.append(primary)

    # 主机名解析能拿到所有网卡地址（含虚拟网卡），按系统返回顺序追加
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            if info[0] != socket.AF_INET:
                continue
            ip = info[4][0]
            if ip.startswith(("127.", "169.254.")):
                continue          # 回环与 APIPA（未拿到 DHCP）不可用于配对
            ips.append(ip)
    except OSError:
        pass

    return list(dict.fromkeys(ips))  # 去重保序


def make_connection_code(host: str, port: int, token: str = "",
                         uuid: str = DEFAULT_UUID, mode: str = "lan",
                         uport: int = 0) -> str:
    # token 必须放在最后：手机端按 & 分段解析，顺序变化不影响兼容
    # uport 是媒体面（UDP）端口，老版本 App 会直接忽略这个未知参数
    extra = f"&uport={uport}" if uport else ""
    return (f"szvoxtap://connect?host={host}&port={port}&uuid={uuid}"
            f"&mode={mode}{extra}&token={token}")


def make_pair_url(host: str, port: int, token: str = "",
                  uuid: str = DEFAULT_UUID, mode: str = "lan",
                  uport: int = 0) -> str:
    """配对链接（参考 tranvoice：https://github.com/d0odLe/tranvoice）：
    http 格式，系统相机/微信可直接扫码打开。"""
    extra = f"&uport={uport}" if uport else ""
    return (f"http://{host}:{port}/pair?host={host}&port={port}&uuid={uuid}"
            f"&mode={mode}{extra}&token={token}")


# 配对页模板（参考 tranvoice pair-template.html 精简版：
# https://github.com/d0odLe/tranvoice）
PAIR_PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>szVoxTap 配对</title>
<style>
body{{background:#0d0f13;color:#d5dbe5;font-family:system-ui;margin:0;padding:24px;
     display:flex;flex-direction:column;align-items:center;min-height:100vh}}
h1{{font-size:20px;margin:12px 0}}
.card{{background:#15171c;border-radius:12px;padding:16px;width:100%;max-width:420px;
       box-sizing:border-box;margin:8px 0}}
.code{{font-size:12px;word-break:break-all;color:#00b578;background:#0d0f13;
       border-radius:8px;padding:10px;margin:8px 0}}
button{{width:100%;padding:12px;border:0;border-radius:8px;font-size:15px;font-weight:600;
        margin:6px 0;background:#00b578;color:#fff}}
button.blue{{background:#2d6bff}}
.hint{{font-size:12px;color:#7a8290;line-height:1.6}}
</style></head><body>
<h1>🎙️ szVoxTap 配对</h1>
<div class="card" style="text-align:center">
  <div class="hint">用手机相机扫这个码</div>
  <img src="/qr.png?token={token}" alt="配对二维码" style="width:100%;max-width:300px;background:#fff;
       border-radius:8px;padding:8px;box-sizing:border-box;margin:8px 0">
</div>
<div class="card">
  <div class="hint">✅ 已发现电脑 <b>{host}</b>（端口 {port}）</div>
  <div class="code" id="code">{connection_code}</div>
  <button onclick="navigator.clipboard.writeText(document.getElementById('code').textContent);this.textContent='✅ 已复制'">📋 复制连接码</button>
  <a href="{connection_code}"><button class="blue">🚀 打开 szVoxTap App 连接</button></a>
  <div class="hint">步骤：复制连接码 → 打开 szVoxTap App → 设置 → IP 直连 → 粘贴 → 连接<br>
  也可直接在 App 内点 📷 扫描此二维码</div>
</div>
</body></html>"""

# 无 token / 无 PIN 的访问者只能看到这一页，拿不到二维码和连接码
PAIR_GATE_TEMPLATE = """<!DOCTYPE html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>szVoxTap 配对验证</title>
<style>
body{{background:#0d0f13;color:#d5dbe5;font-family:system-ui;padding:32px;max-width:420px;margin:auto}}
.card{{background:#15171c;border-radius:12px;padding:18px}}
input{{width:100%;box-sizing:border-box;padding:12px;font-size:18px;letter-spacing:4px;
      border:1px solid #2a2f3a;border-radius:8px;background:#0d0f13;color:#fff;text-align:center}}
button{{width:100%;padding:12px;margin-top:12px;border:0;border-radius:8px;
        background:#00b578;color:#fff;font-size:15px;font-weight:600}}
.hint{{font-size:12px;color:#7a8290;line-height:1.6}}
</style></head><body>
<div class="card">
  <h2>需要配对码</h2>
  <div class="hint">请在电脑端伴生应用窗口/终端找到 6 位配对码后输入。<br>
  直接扫描电脑上显示的二维码无需输入。</div>
  <form method="get" action="/pair">
    <input name="pin" inputmode="numeric" maxlength="6" placeholder="••••••" autofocus>
    <button type="submit">验证并继续</button>
  </form>
</div>
</body></html>"""


def render_qr_png_bytes(text: str):
    """在内存里生成二维码 PNG 字节（不落盘），供配对页直接显示。"""
    try:
        import io
        import qrcode
        qr = qrcode.QRCode(border=2, box_size=8)
        qr.add_data(text)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        buf = io.BytesIO()
        img.save(buf)
        return buf.getvalue()
    except Exception:
        LOG.exception("生成二维码失败")
        return None


def render_qr_terminal(text: str, quiet: bool = True) -> str:
    """把连接码渲染成终端可显示的 ASCII 二维码。"""
    try:
        import qrcode
    except ImportError:
        return "(安装 qrcode: pip install qrcode[pil])"
    qr = qrcode.QRCode(border=1)
    qr.add_data(text)
    qr.make(fit=True)
    lines = []
    for row in qr.modules:
        line = "".join("██" if cell else "  " for cell in row)
        lines.append(line)
    return "\n".join(lines)


def save_qr_png(text: str, path: str) -> bool:
    """保存二维码 PNG 到指定路径，返回是否成功。"""
    try:
        import qrcode
        qr = qrcode.QRCode(border=2)
        qr.add_data(text)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        img.save(path)
        return True
    except Exception:
        return False


class TcpServer:
    def __init__(self, on_packet=None, port: int = DEFAULT_PORT,
                 bind_all: bool = False, on_event=None):
        self._on_packet = on_packet or (lambda p: None)
        self._packet_arity: dict[int, int] = {}
        self._on_event = on_event or (lambda e: None)
        self._port = port
        self._bind_all = bind_all
        self._servers: list[asyncio.AbstractServer] = []
        # 媒体面（UDP）：音频帧、飞鼠增量、光标回传走这里，控制面仍走 TCP
        self._udp_transports: list[asyncio.DatagramTransport] = []
        self._udp_port = 0
        self._pin_task: asyncio.Task | None = None
        self._sessions: dict[bytes, str] = {}     # session -> device_id
        self.udp_rx = 0                            # 累计收包（面板/日志用）
        self.udp_dropped = 0                       # 无主/畸形包
        # device_id -> Client。允许同时接入多台设备，互不影响。
        self._clients: dict[str, Client] = {}
        self._last_device_id: str = ""
        self._mode = "LAN_BRUTE"  # 默认局域网暴力模式（手机端会根据网络类型决定用 Opus 还是 PCM）
        self.token = ""
        self.pair_pin = ""
        self._host = "127.0.0.1"
        self._code = ""
        self._pair_url = ""

    @property
    def connected(self) -> bool:
        return bool(self._clients)

    @property
    def clients(self) -> list[Client]:
        return list(self._clients.values())

    @property
    def devices(self) -> list[dict]:
        """GUI 用的设备快照（不含 socket 句柄）。"""
        return [
            {"id": c.device_id, "name": c.name, "peer": c.peer}
            for c in self._clients.values()
        ]

    @property
    def _writer(self):
        """兼容旧代码：返回最近接入那台设备的 writer。"""
        c = self._clients.get(self._last_device_id)
        if c is not None:
            return c.writer
        for c in self._clients.values():
            return c.writer
        return None

    def watching_devices(self) -> list[str]:
        return [c.device_id for c in self._clients.values() if c.watching]

    @property
    def bound_port(self) -> int:
        """测试用：port=0 时拿到系统实际分配的端口。"""
        for srv in self._servers:
            for sock in srv.sockets or ():
                return int(sock.getsockname()[1])
        return self._port

    @property
    def bound_hosts(self) -> list[str]:
        """实际在监听的本地地址（诊断与界面校验用）。"""
        out: list[str] = []
        for srv in self._servers:
            for sock in srv.sockets or ():
                try:
                    out.append(str(sock.getsockname()[0]))
                except OSError:
                    continue
        return list(dict.fromkeys(out))

    async def start(self) -> ServerInfo:
        """启动 TCP Server，返回带随机 token 的连接码信息。"""
        local_ips = get_local_ips()
        host = local_ips[0] if local_ips else "127.0.0.1"
        self._host = host
        self.token = new_token()
        self.pair_pin = new_pair_pin()

        # 默认绑「本机所有 IPv4 + 回环」：
        #   - 二维码/连接码可以用任意一张网卡的地址（界面下拉可切），只绑主
        #     网卡会让选中的地址无人监听，表现为「同 VLAN 也连不上」；
        #   - 127.0.0.1 给 USB adb reverse 用；
        #   - 显式 --bind-all 才监听 0.0.0.0（避免将来新增网卡自动暴露）。
        if self._bind_all:
            hosts = ["0.0.0.0"]
            LOG.warning("已显式开启 0.0.0.0 监听：仅可在可信网络使用")
        else:
            hosts = list(dict.fromkeys([*local_ips, "127.0.0.1"]))
            if not hosts:
                hosts = ["127.0.0.1"]

        for bind_host in hosts:
            try:
                srv = await asyncio.start_server(
                    self._handle_client, host=bind_host, port=self._port)
                self._servers.append(srv)
                # port=0 时把系统分配的端口固定下来，保证多网卡绑到同一端口
                if self._port == 0:
                    self._port = int(srv.sockets[0].getsockname()[1])
            except OSError as exc:
                if bind_host == "127.0.0.1" or not self._servers:
                    raise
                LOG.warning("监听 %s:%d 失败（回环仍可用）: %s",
                            bind_host, self._port, exc)

        port = self.bound_port
        await self._start_udp(hosts, port)
        # 配对 PIN 每 5 分钟轮换：浏览器配对页的旧 PIN 立即失效，
        # App 走 token（连接码/二维码），不受影响。
        self._pin_task = asyncio.create_task(self._rotate_pin_loop())
        code = make_connection_code(host, port, self.token,
                                    uport=self._udp_port)
        self._pair_url = make_pair_url(host, port, self.token,
                                       uport=self._udp_port)
        self._code = code
        LOG.debug("TCP Server 监听 %s:%d（控制面）",
                  ",".join(self.bound_hosts or hosts), port)
        LOG.debug("配对链接（二维码内容，系统相机可扫）: %s", self._pair_url)
        LOG.debug("连接码: %s", code)
        LOG.debug("配对页 PIN（浏览器扫码时需输入）: %s", self.pair_pin)
        return ServerInfo(host=host, port=port, connection_code=code,
                          pair_url=self._pair_url, token=self.token,
                          pair_pin=self.pair_pin, udp_port=self._udp_port)

    async def _rotate_pin_loop(self) -> None:
        """每 PIN_ROTATE_SECONDS 换一次配对 PIN。"""
        try:
            while True:
                await asyncio.sleep(PIN_ROTATE_SECONDS)
                self.pair_pin = new_pair_pin()
                LOG.debug("配对 PIN 已轮换：%s", self.pair_pin)
                try:
                    self._on_event({"state": "pin_rotated",
                                    "pin": self.pair_pin})
                except Exception:
                    pass
        except asyncio.CancelledError:
            pass

    async def _start_udp(self, hosts: list[str], tcp_port: int) -> None:
        """媒体面监听：默认 TCP 端口 +1，被占用时退到系统分配。

        多网卡绑同一端口（与 TCP 一致）。UDP 绑不上不该拖垮整条链路，
        失败就退化成「全部走 TCP」，功能不受影响。
        """
        loop = asyncio.get_running_loop()
        want = tcp_port + 1 if 0 < tcp_port < 65534 else 0
        for bind_host in hosts:
            port = self._udp_port or want
            try:
                transport, _ = await loop.create_datagram_endpoint(
                    lambda: UdpMediaProtocol(self), local_addr=(bind_host, port))
            except OSError as exc:
                if self._udp_port:
                    LOG.warning("UDP %s:%d 绑定失败（该网卡走 TCP）: %s",
                                bind_host, port, exc)
                    continue
                try:
                    transport, _ = await loop.create_datagram_endpoint(
                        lambda: UdpMediaProtocol(self), local_addr=(bind_host, 0))
                except OSError as exc2:
                    LOG.warning("UDP 监听不可用，媒体改走 TCP: %s", exc2)
                    return
            self._udp_transports.append(transport)
            if self._udp_port == 0:
                self._udp_port = int(
                    transport.get_extra_info("sockname")[1])
                LOG.info("UDP 媒体通道监听 %s:%d", bind_host, self._udp_port)

    async def run_forever(self):
        if not self._servers:
            return
        await asyncio.gather(*(srv.serve_forever() for srv in self._servers))

    async def _handle_client(self, reader: asyncio.StreamReader,
                              writer: asyncio.StreamWriter):
        peer = writer.get_extra_info("peername")
        LOG.info("连入: %s", peer)

        # 嗅探：浏览器会立刻发 "GET /pair"，App 客户端则静默等 b"OK"
        # 注意：不能用 wait_for 取消 read —— Windows proactor 下取消读操作会
        # 破坏 StreamReader 状态导致后续 recv 永久挂起，只能轮询缓冲区
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SNIFF_TIMEOUT
        is_http = False
        while loop.time() < deadline:
            buf = getattr(reader, "_buffer", b"")
            if buf:
                is_http = bytes(buf[:3]) == b"GET"
                break
            await asyncio.sleep(0.01)
        if is_http:
            await self._serve_pair_page(reader, writer)
            return

        # 握手：先告诉手机"我准备好了"，再等它回传一行随机 token
        try:
            writer.write(b"OK")
            await writer.drain()
        except Exception as e:
            LOG.warning("发 OK 失败: %s", e)
            return

        try:
            line = await asyncio.wait_for(reader.readuntil(b"\n"), AUTH_TIMEOUT)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError,
                asyncio.LimitOverrunError, ConnectionError):
            LOG.warning("鉴权超时 / 客户端未发 token，拒绝 %s", peer)
            self._reject(writer)
            return
        # 鉴权行格式：`token` 或 `token|deviceId|设备名`
        # 老版本 App 只发 token，按「peer 作为设备身份」兼容。
        raw_line = line.decode("utf-8", "ignore").strip()
        parts = raw_line.split("|")
        candidate = parts[0][:MAX_AUTH_LINE]
        if not self.token or not hmac.compare_digest(candidate, self.token):
            LOG.warning("token 鉴权失败，拒绝 %s", peer)
            self._on_event({"type": "tcp", "state": "auth_rejected",
                            "peer": str(peer)})
            self._reject(writer)
            return

        device_id = (parts[1].strip()[:64] if len(parts) > 1 else "") \
            or "peer:%s" % (peer,)
        name = (parts[2].strip()[:32] if len(parts) > 2 else "") or "手机"
        # 禁用 / 拉黑名单：token 正确也要拒绝，手机端据此停止重试并明确提示
        if device_blocklist.is_blocked(device_id, name=name, peer=str(peer)):
            LOG.warning("拒绝已禁用/拉黑设备: %s (%s)", name, peer)
            self._on_event({"type": "tcp", "state": "device_blocked",
                            "device": {"id": device_id, "name": name,
                                       "peer": str(peer)}})
            self._reject(writer, b"ERR blocked\n")
            return
        # 鉴权行第 4 段是能力标记（逗号分隔）。老版本 App 不带这一段，
        # 就完全不发 UDP 会话号——否则它会把这行 JSON 当成业务数据误读。
        caps = (parts[3].strip()[:64] if len(parts) > 3 else "")
        want_udp = "udp" in caps.split(",")

        # 同一台设备重连：先踢掉旧连接，否则两个收包循环会重复处理各自的数据
        existed = self._clients.get(device_id)
        if existed is not None:
            try:
                existed.writer.close()
            except Exception:
                pass

        client = Client(device_id=device_id, name=name, peer=str(peer),
                        reader=reader, writer=writer,
                        connected_at=asyncio.get_running_loop().time())
        self._clients[device_id] = client
        self._last_device_id = device_id
        LOG.info("token 鉴权通过: %s (%s)", name, peer)
        self._on_event({"type": "tcp", "state": "device_joined",
                        "device": {"id": device_id, "name": name,
                                   "peer": str(peer)}})

        # 媒体面通路：把会话号发给手机，它拿这个去发 UDP。
        # 走 TCP 下发是为了「先鉴权、后开媒体口」，UDP 本身没有身份。
        if want_udp and self._udp_port:
            client.session = secrets.token_bytes(SESSION_SIZE)
            self._sessions[client.session] = device_id
            try:
                hello = json.dumps({"cmd": "udp", "port": self._udp_port,
                                    "session": client.session.hex(),
                                    "mtu": UDP_SAFE_PAYLOAD},
                                   ensure_ascii=False, separators=(",", ":"))
                writer.write((hello + "\n").encode("utf-8"))
                await writer.drain()
            except Exception as exc:
                LOG.warning("下发 UDP 会话号失败（媒体走 TCP）: %s", exc)
                self._sessions.pop(client.session, None)
                client.session = b""

        await self._recv_loop(client)

    # ------------------------------------------------------------ 媒体面
    def _find_client_by_session(self, session: bytes) -> Client | None:
        device_id = self._sessions.get(session)
        if not device_id:
            return None
        return self._clients.get(device_id)

    def _on_udp(self, data: bytes, addr: tuple) -> None:
        """收到一个媒体包：认会话 → 记来源地址 → 交给统一的分包回调。"""
        parsed = parse_udp(data)
        if parsed is None:
            self.udp_dropped += 1
            return
        session, pkt = parsed
        client = self._find_client_by_session(session)
        if client is not None and device_blocklist.is_blocked(
                client.device_id, name=client.name, peer=client.peer):
            self.udp_dropped += 1
            return
        if client is None:
            # 会话号不认识：可能是刚断开那台还在发，也可能是别人瞎打
            self.udp_dropped += 1
            if self.udp_dropped % 200 == 1:
                LOG.debug("UDP 无主包（累计 %d）来自 %s", self.udp_dropped, addr)
            return

        if client.udp_addr != addr:
            first = client.udp_addr is None
            if not first:
                LOG.info("UDP 来源地址变化: %s %s -> %s",
                         client.label, client.udp_addr, addr)
            # 先把来源地址落到 client 上再通知：订阅方收到 udp/ready 时会
            # 立刻读状态快照，此处若还没写，has_udp 仍是 False，界面上的
            # 「· UDP」要等到下一次心跳才亮。
            client.udp_addr = addr
            if first:
                LOG.info("UDP 媒体通道已打通: %s <- %s", client.label, addr)
                self._on_event({"type": "udp", "state": "ready",
                                "device": {"id": client.device_id,
                                           "name": client.name}})

        self.udp_rx += 1
        client.udp_rx += 1
        # 16 位序号：差值取模，用于统计丢包（UDP 不重传，只做诊断）
        seq = pkt.seq
        if client._udp_seq >= 0:
            gap = (seq - client._udp_seq) & 0xFFFF
            if gap == 0:
                client.udp_dup += 1
            elif gap < 0x8000:
                client.udp_lost += max(0, gap - 1)
        client._udp_seq = seq

        self._call_packet(pack(pkt.type, pkt.seq, pkt.payload), client.device_id)

    def _pick_udp_transport(self, target_ip: str):
        """按目标地址挑绑对了网卡的 UDP socket。

        Windows 上从「绑 172.16.x.x 的 socket」发往 127.0.0.1 会静默丢包
        （transport.sendto 不抛异常），表现就是「上行正常、下行永远收不到」。
        """
        if not self._udp_transports:
            return None
        for transport in self._udp_transports:
            try:
                host = transport.get_extra_info("sockname")[0]
            except Exception:
                continue
            if host == target_ip:
                return transport
        for transport in self._udp_transports:
            try:
                host = transport.get_extra_info("sockname")[0]
            except Exception:
                continue
            if host in ("0.0.0.0", ""):
                return transport
        return None

    async def send_media(self, packet: bytes,
                         device_id: str | None = None) -> bool:
        """把一条已封好的包改走 UDP（不含会话头）。

        返回 False 表示没发出去（未打通 / 太长），调用方应回落 TCP。
        音频与指针都是「新包覆盖旧包」的语义，丢一两个不影响体验。
        """
        if not self._udp_transports:
            return False
        targets = ([self._clients[device_id]]
                   if device_id and device_id in self._clients
                   else (list(self._clients.values()) if device_id is None
                         else []))
        sent = False
        for client in targets:
            if not client.session or client.udp_addr is None:
                continue
            parts = udp_split(packet)
            if parts is None:
                continue
            ptype, seq, payload = parts
            if len(payload) > UDP_SAFE_PAYLOAD:
                continue   # 大帧（PCM）会被 IP 分片，宁可走 TCP
            try:
                datagram = pack_udp(client.session, ptype, seq, payload)
            except ValueError:
                continue
            transport = self._pick_udp_transport(client.udp_addr[0])
            if transport is None:
                continue
            try:
                transport.sendto(datagram, client.udp_addr)
                sent = True
            except Exception:
                continue
        return sent

    @staticmethod
    def _reject(writer: asyncio.StreamWriter,
                line: bytes = b"ERR auth\n") -> None:
        try:
            writer.write(line)
        except Exception:
            pass
        try:
            writer.close()
        except Exception:
            pass

    async def _serve_pair_page(self, reader, writer):
        """浏览器扫码进来：验证 token/PIN 后才返回二维码与连接码。"""
        req = b""
        try:
            req = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=2.0)
        except Exception:
            pass
        first_line = req.split(b"\r\n", 1)[0].decode("utf-8", "replace")
        parts = first_line.split(" ")
        path = parts[1] if len(parts) >= 2 else "/pair"
        query = path.split("?", 1)[1] if "?" in path else ""
        params = {}
        for part in query.split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                params[k] = v
        supplied = params.get("token", "") or params.get("pin", "")
        authorized = bool(self.token) and (
            hmac.compare_digest(supplied, self.token) or
            hmac.compare_digest(supplied, self.pair_pin)
        )
        try:
            if not authorized:
                body = PAIR_GATE_TEMPLATE.encode("utf-8")
                content_type = "text/html; charset=utf-8"
            elif "/qr.png" in path:
                # /qr.png → 内存生成二维码图片（不落盘），供配对页 <img> 直接显示
                png = render_qr_png_bytes(self._pair_url or self._code)
                if png is None:
                    raise RuntimeError("qrcode 不可用")
                body, content_type = png, "image/png"
            else:
                html = PAIR_PAGE_TEMPLATE.format(
                    host=self._host, port=self.bound_port,
                    connection_code=self._code, token=self.token)
                body, content_type = html.encode("utf-8"), "text/html; charset=utf-8"
                LOG.info("配对页已返回: %s", self._pair_url)
            resp = (b"HTTP/1.1 200 OK\r\n"
                    b"Content-Type: " + content_type.encode() + b"\r\n"
                    b"Cache-Control: no-store\r\n"
                    b"Content-Length: " + str(len(body)).encode() + b"\r\n"
                    b"Connection: close\r\n\r\n" + body)
            writer.write(resp)
            await writer.drain()
        except Exception:
            LOG.exception("配对页响应失败")
        finally:
            try: writer.close()
            except Exception: pass

    def _call_packet(self, pkt: bytes, device_id: str) -> None:
        """按回调签名决定是否传 device_id（老测试/CLI 只接受一个参数）。"""
        fn = self._on_packet
        arity = self._packet_arity.get(id(fn))
        if arity is None:
            try:
                arity = len(inspect.signature(fn).parameters)
            except (TypeError, ValueError):
                arity = 1
            self._packet_arity[id(fn)] = arity
        if arity >= 2:
            fn(pkt, device_id)
        else:
            fn(pkt)

    def _is_current(self, client: Client) -> bool:
        """这台设备是否还是自己那条连接（同 id 可能已被重连替换）。"""
        return self._clients.get(client.device_id) is client

    async def _recv_loop(self, client: Client):
        """每条连接独立跑一个收包循环。

        必须只用本连接自己的 reader/writer：重连时旧循环若继续读新连接的
        reader 会和新的循环抢字节，造成「包头不对」→断开→再重连的抖动。
        """
        # 统一走 protocol.StreamParser：魔数重同步、VER/LEN 校验、半包/粘包
        # 全部复用同一份实现，避免 TCP/legacy 各自解析出不同帧格式。
        parser = StreamParser()
        reader, writer = client.reader, client.writer
        try:
            while self._is_current(client):
                if device_blocklist.is_blocked(
                        client.device_id, name=client.name, peer=client.peer):
                    LOG.info("设备已被禁用/拉黑，断开: %s", client.label)
                    return
                data = await reader.read(4096)
                if not data:
                    if self._is_current(client):
                        LOG.info("对端关闭: %s", client.label)
                    return
                for pkt in parser.feed(data):
                    if not self._is_current(client):
                        return
                    # 回调带上设备 id：多设备时「谁在发飞鼠/谁要回传光标」必须分清
                    self._call_packet(
                        pack(pkt.type, pkt.seq, pkt.payload), client.device_id)
                if parser.dropped_packets:
                    LOG.debug("丢包 %d / 脏字节 %d",
                              parser.dropped_packets, parser.dropped_bytes)
        except asyncio.IncompleteReadError as e:
            LOG.warning("接收中断: %s", e)
        except Exception as e:
            # 手机切后台 / 拔线 / 断网属于常态（Windows 报 WinError 64/10054），不打堆栈
            if getattr(e, "winerror", None) in (64, 10054) or \
                    isinstance(e, (ConnectionResetError, ConnectionAbortedError,
                                   BrokenPipeError)):
                LOG.info("连接被对端重置: %s", e)
            else:
                LOG.exception("接收异常: %s", e)
        finally:
            # 只有「自己仍是当前连接」才允许移除，旧循环不能把新连接踢掉
            if self._is_current(client):
                self._clients.pop(client.device_id, None)
                if client.session:
                    self._sessions.pop(client.session, None)
                if self._last_device_id == client.device_id:
                    self._last_device_id = (
                        next(iter(self._clients), ""))
                try:
                    writer.close()
                except Exception:
                    pass
                self._on_event({"type": "tcp", "state": "device_left",
                                "device": {"id": client.device_id,
                                           "name": client.name}})
                LOG.info("设备离开: %s", client.label)

    async def send(self, data: bytes, device_id: str | None = None) -> bool:
        """给手机回数据。

        device_id 为 None 时广播给所有已接入设备（按键映射这类全局配置）；
        指定时只发给那一台（飞鼠参数、光标位置）。
        """
        targets = ([self._clients[device_id]]
                   if device_id and device_id in self._clients
                   else (list(self._clients.values()) if device_id is None
                         else []))
        if not targets:
            return False
        ok = False
        for c in targets:
            try:
                c.writer.write(data)
                await c.writer.drain()
                ok = True
            except Exception:
                pass
        return ok

    def kick_device(self, device_id: str) -> bool:
        """立即断开指定设备（禁用/拉黑在线设备时调用）。"""
        c = self._clients.get(device_id)
        if c is None:
            return False
        try:
            c.writer.close()
        except Exception:
            pass
        return True

    async def stop(self):
        if self._pin_task is not None:
            self._pin_task.cancel()
            self._pin_task = None
        for c in list(self._clients.values()):
            try:
                c.writer.close()
                await c.writer.wait_closed()
            except Exception:
                pass
        self._clients.clear()
        self._sessions.clear()
        self._last_device_id = ""
        for transport in self._udp_transports:
            try:
                transport.close()
            except Exception:
                pass
        self._udp_transports.clear()
        self._udp_port = 0
        for srv in self._servers:
            srv.close()
        for srv in self._servers:
            try:
                await srv.wait_closed()
            except Exception:
                pass
        self._servers.clear()
