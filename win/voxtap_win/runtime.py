# -*- coding: utf-8 -*-
"""电脑端可复用运行时：TCP Server + 输入注入 + 语音识别。

CLI（python -m voxtap_win）与图形界面（python -m voxtap_win.gui）共用这一份逻辑，
差异只在于事件回调：CLI 打到控制台，GUI 打到窗口。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
import time
from typing import Callable, Optional

from .asr import AsrSession, set_logger as set_asr_logger
# 输入/光标能力全部经平台适配器调用（Win32 / Quartz / Linux 占位）。
# 保留模块级名字仅为兼容旧调用点；业务代码一律走 self.adapter。
from .platform import PlatformAdapter, get_adapter
from .live_inject import LiveInjector
from .postproc import PostProc
from .input_session import InputSession, LinkQuality
from .pointer_buffer import PointerJitterBuffer
from .keymap import get_keymap
from .opus_dec import OpusDecoder, OpusError
from .protocol import PacketType, StreamParser, pack
from . import device_blocklist, discovery as discovery_mod
from .tcp_server import TcpServer
from .trackpad import normalize_mode, perform as perform_gesture
from .voice_stream import UtteranceSegmenter, VoiceStreamConfig

AUDIO_TYPES = (PacketType.AUDIO_OPUS, PacketType.AUDIO_PCM)
LOG = logging.getLogger("voxtap.runtime")


# ---------------------------------------------------------------- USB 通道
def hidden_subprocess_kwargs() -> dict:
    """Windows 下隐藏子进程控制台窗口，避免 GUI 调用 adb 时弹出空白黑框。

    GUI（pythonw / PyInstaller windowed exe）本身没有控制台，直接拉起控制台
    程序（adb.exe / cmd.exe）时系统会给子进程新建可见控制台窗口并持续闪现。
    """
    if os.name != "nt":
        return {}
    import subprocess

    kwargs: dict = {}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if flags:
        kwargs["creationflags"] = flags
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kwargs["startupinfo"] = si
    except Exception:
        pass
    return kwargs


def find_adb() -> Optional[str]:
    import shutil

    cand = shutil.which("adb")
    if cand:
        return cand
    exe = "adb.exe" if os.name == "nt" else "adb"
    bases = [
        os.environ.get("ANDROID_HOME"),
        os.environ.get("ANDROID_SDK_ROOT"),
        os.environ.get("ANDROID_SDK_HOME"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk"),
        r"C:\Android\Sdk",
        r"C:\dev\android-sdk",
        os.path.expanduser("~/Library/Android/sdk"),
        os.path.expanduser("~/Android/Sdk"),
        os.path.expanduser("~/.android/sdk"),
        "/opt/android-sdk",
        "/usr/local/share/android-sdk",
    ]
    for base in bases:
        if not base:
            continue
        p = os.path.join(base, "platform-tools", exe)
        if os.path.exists(p):
            return p
    return None


def _run_adb(adb: str, args: list[str], timeout: float = 6.0):
    import subprocess

    return subprocess.run(
        [adb, *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
        **hidden_subprocess_kwargs(),
    )


def list_adb_devices(adb: Optional[str] = None) -> list[dict]:
    """列出 adb 设备（serial/state/model）；找不到 adb 或执行失败返回空列表。"""
    adb = adb or find_adb()
    if not adb:
        return []
    try:
        out = _run_adb(adb, ["devices", "-l"])
    except Exception:
        return []
    text = out.stdout.decode("utf-8", "replace")
    devices: list[dict] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        info = {"serial": parts[0], "state": parts[1], "model": ""}
        for tok in parts[2:]:
            if tok.startswith("model:"):
                info["model"] = tok[len("model:"):]
        devices.append(info)
    return devices


def probe_usb_channel(port: int, token: str = "") -> dict:
    """检测数据线（adb）并按需建立 adb reverse 通道。

    返回：{"adb": 是否找到 adb, "devices": [...], "connected": 是否可用,
           "code": USB 连接码, "error": 人类可读原因}
    """
    result = {"adb": False, "devices": [], "connected": False,
              "code": "", "error": ""}
    adb = find_adb()
    if not adb:
        result["error"] = "未找到 adb（请安装 Android SDK platform-tools）"
        return result
    result["adb"] = True
    try:
        devices = list_adb_devices(adb)
        result["devices"] = devices
        online = [d for d in devices if d.get("state") == "device"]
        if not online:
            if devices:
                result["error"] = "USB 设备未授权或离线（请在手机上允许 USB 调试）"
            else:
                result["error"] = "未检测到数据线连接的手机"
            return result
        rv = _run_adb(adb, ["reverse", f"tcp:{port}", f"tcp:{port}"])
        if rv.returncode != 0:
            msg = (rv.stderr or rv.stdout).decode("utf-8", "replace").strip()
            result["error"] = "adb reverse 失败：%s" % (msg or rv.returncode)
            return result
        result["connected"] = True
        result["code"] = (
            f"szvoxtap://connect?host=127.0.0.1&port={port}"
            f"&uuid=szvoxtap-lan-2026&mode=usb&token={token}"
        )
        return result
    except Exception as exc:
        result["error"] = "检测 USB 失败：%r" % exc
        return result


def setup_usb_channel(port: int, token: str = "") -> Optional[str]:
    """adb reverse：把电脑端口映射到手机 127.0.0.1，返回 USB 连接码。"""
    res = probe_usb_channel(port, token)
    return res["code"] if res.get("connected") else None


def _parse_pkt(pkt: bytes):
    pkts = StreamParser().feed(pkt)
    return pkts[0] if pkts else None


# ---------------------------------------------------------------- 运行时
class ServerRuntime:
    """一个可启动/停止的电脑端服务实例。"""

    # 蓝牙硬规则（写死，不读环境变量、不随配置改变）：
    #   1) 任何启动路径都不触碰蓝牙：启动固定网络通道，绝不自动扫描 BLE；
    #   2) 用户显式切到蓝牙通道后，只做「一次限时扫描 + 一次连接」；
    #   3) 未发现/失败/断开后立即停止，不循环扫描、不自动重连，等用户再次点击。
    BLE_SCAN_TIMEOUT = 6.0
    BLE_CONNECT_TIMEOUT = 10.0
    STARTUP_CHANNEL = "lan"

    def __init__(self, port: int = 5005, engine: str = "doubao_sdk",
                 inject: bool = True, bind_all: bool = False,
                 adapter: PlatformAdapter | None = None,
                 channel: str = "lan", lang: str = "mix",
                 inject_mode: str = "type",
                 record_transcripts: bool = False,
                 hotwords_path: str | None = None,
                 punctuation: str = "keep_all",
                 smart: bool = False,
                 live_inject: bool = False,
                 clipboard_fallback: bool = True):
        self.port = port
        self.engine = engine
        self.inject = inject
        self.lang = lang or "mix"
        self.inject_mode = inject_mode if inject_mode in ("paste", "type") else "type"
        # 识别结果后处理：热词纠错 → 标点格式 →（可选）豆包智能整理
        self.post = PostProc(hotwords_path, punctuation)
        self.smart = bool(smart)
        # 识别直接上屏：说话过程中把中间结果逐字打进当前输入框
        self.live_inject = bool(live_inject)
        # 注入失败时自动把文字复制到剪贴板，避免文字丢失
        self.clipboard_fallback = bool(clipboard_fallback)
        # 识别记录加密保存开关：默认关闭，GUI 中开启后才记录
        self.record_transcripts = bool(record_transcripts)
        self.bind_all = bind_all
        self.channel = channel if channel in ("lan", "usb", "bt") else "lan"
        self.error = ""
        self.adapter = adapter or get_adapter()
        self.trackpad_mode = normalize_mode(None, self.adapter)

        # 事件回调（GUI / CLI 注入）
        self.on_log: Optional[Callable[[str], None]] = None
        self.on_status: Optional[Callable[[dict], None]] = None
        self.on_stats: Optional[Callable[[dict], None]] = None
        self.on_partial: Optional[Callable[[str], None]] = None
        self.on_text: Optional[Callable[[str, bool, str], None]] = None
        self.on_input: Optional[Callable[[dict, str], None]] = None
        self.on_debug: Optional[Callable[[list, str], None]] = None

        # 语音链路状态灯计数（采集/已发帧/已收帧/识别中/已注入）。
        # 只做展示，不参与识别逻辑；随 status 快照推给 GUI。
        self.voice_frames_received = 0
        # 手机端音频帧序号（发送侧计数），用来在电脑侧还原「已发帧」
        self.voice_frames_sent = 0
        self.voice_injected = 0
        self.voice_last_audio_ts = 0.0
        self.voice_last_level = 0

        # 电脑端已注入过的「按下」鼠标键（只认有按下配对的抬起）。
        # 手机端语音开始/旋转时的防御性释放以前会发孤立的 right-up，
        # Windows 应用（Notepad3 等）会把 WM_RBUTTONUP 当成右键点击弹出菜单。
        self._down_buttons: set[str] = set()

        self.listening = False
        self.connected = False
        self.peer = ""
        self.connection_code = ""
        self.pair_url = ""
        self.usb_code = ""
        self.token = ""
        self.pair_pin = ""
        self.udp_port = 0
        # 实际监听的本地地址（GUI 用来校验「二维码里的地址是否真的有人听」）
        self.bound_hosts: list[str] = []

        # 语音控制米家（OpenMexia 联动）：开启后识别结果先交给米家执行
        self.openmexia_voice = False

        self._server: Optional[TcpServer] = None
        self._discovery: Optional[discovery_mod.DiscoveryService] = None
        self._stats = {"packets": 0, "audio_bytes": 0, "input": 0}
        self._asr: Optional[AsrSession] = None
        self._asr_lock: Optional[asyncio.Lock] = None
        # 当前单次会话的实时上屏状态（无则为 None）
        self._live: Optional[LiveInjector] = None
        # 语音常开：连续音频流在本地按静音切句，逐句识别注入
        self._voice_always_on = False
        self._voice_segmenter = UtteranceSegmenter(VoiceStreamConfig())
        self._voice_queue: Optional[asyncio.Queue] = None
        self._voice_worker: Optional[asyncio.Task] = None
        self._voice_end_lock: Optional[asyncio.Lock] = None
        # 延迟初始化：缺 libopus 时服务仍可启动（PCM 帧可用），避免构造即崩溃
        self._decoder: OpusDecoder | None = None
        self._decoder_error: str | None = None
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._ready = threading.Event()
        self._stop_event: Optional[asyncio.Event] = None
        self._last_status = None
        self._last_writer = None
        # device_id -> 接入时间：多设备接入/重连时用来判断「要不要重新下发配置」
        self._known_devices: dict[str, float] = {}
        # device_id -> 输入会话：模式/链路质量/弱网暂停/seq 去重均按设备独立
        self._sessions: dict[str, InputSession] = {}
        # device_id -> 弱网指针抖动缓冲：仅 weak 档启用，吸收到达抖动、位移守恒
        self._pointer_buffers: dict[str, PointerJitterBuffer] = {}
        self._last_device_id = ""
        # 光标位置回传任务（手机开飞鼠时启动，15Hz）
        self._cursor_task: Optional[asyncio.Task] = None
        # 蓝牙 BLE GATT 客户端：硬规则同类常量——启动绝不触碰蓝牙，
        # 仅用户显式切到「蓝牙」通道时执行一次有界扫描/连接，绝不循环扫描。
        self.ble_enabled = sys.platform == "win32"
        self.ble_connected = False
        self.ble_peer = ""
        # idle / scanning / connecting / connected / not_found / disconnected / error / disabled
        self.ble_state = "idle"
        self.ble_error = ""
        self._ble_client = None
        self._ble_task: Optional[asyncio.Task] = None
        # USB 有线通道（adb reverse）：选择「有线」时后台轮询设备并自动重连
        self.usb_state = "idle"      # idle / connected / no_device / no_adb / error
        self.usb_error = ""
        self.usb_devices: list[dict] = []
        self._usb_task: Optional[asyncio.Task] = None

    # -------------------------------------------------- 工具
    def log(self, message: str) -> None:
        if self.on_log:
            try:
                self.on_log(message)
            except Exception:
                pass

    def _session_for(self, device_id: str | None,
                     reset: bool = False) -> InputSession | None:
        """取设备会话；重连时按需重建，避免旧设备的暂停/序号状态串到新连接。"""
        did = str(device_id or self._last_device_id or "")
        if not did:
            return None
        sess = self._sessions.get(did)
        if sess is None or reset:
            sess = InputSession(did)
            self._sessions[did] = sess
            # 会话重建（重连）时丢弃未吐出的指针余量，避免旧位移突然生效
            self._pointer_buffers.pop(did, None)
        return sess

    def _pointer_buffer(self, did: str) -> PointerJitterBuffer:
        buf = self._pointer_buffers.get(did)
        if buf is None:
            buf = PointerJitterBuffer()
            self._pointer_buffers[did] = buf
        return buf

    def _clear_pointer_buffer(self, did: str) -> None:
        buf = self._pointer_buffers.pop(did, None)
        if buf is not None:
            buf.clear()

    def _emit_status(self) -> None:
        if not self.on_status:
            return
        snap = {
            "listening": self.listening,
            "connected": self.connected,
            "peer": self.peer,
            "port": self.port,
            "engine": self.engine,
            "trackpad_mode": self.trackpad_mode,
            "usb": bool(self.usb_code),
            "pair_pin": self.pair_pin,
            # 媒体面是否已打通（有设备在走 UDP）
            "udp": bool(self.udp_port and self._server is not None
                        and any(c.has_udp for c in self._server.clients)),
            "devices": (self._server.devices if self._server is not None
                        else []),
            "channel": self.channel,
            "error": self.error,
            "ble": self.ble_connected,
            "ble_peer": self.ble_peer,
            "ble_state": self.ble_state,
            "ble_error": self.ble_error,
            "usb_state": self.usb_state,
            "usb_error": self.usb_error,
            "usb_devices": list(self.usb_devices),
            # 局域网发现到的手机（参考 LocalSend 的 UDP 广播/多播）
            "discovery_peers": (self._discovery.peers
                                if self._discovery is not None else []),
            "blocked_devices": device_blocklist.list_blocked(),
            # 每设备输入模式 / 链路质量 / 指针暂停摘要
            "input_sessions": {
                did: sess.summary()
                for did, sess in sorted(self._sessions.items())
            },
            # 语音链路状态灯（只读展示）
            "voice_pipeline": {
                "frames_received": self.voice_frames_received,
                "frames_sent": self.voice_frames_sent,
                "injected": self.voice_injected,
                "recognizing": self._asr is not None,
                "audio_active": (time.monotonic() - self.voice_last_audio_ts)
                                < 0.4 if self.voice_last_audio_ts else False,
            },
        }
        if snap == self._last_status:
            return
        self._last_status = snap
        try:
            self.on_status(snap)
        except Exception:
            pass

    def _emit_stats(self) -> None:
        if not self.on_stats:
            return
        packets = self._stats["packets"]
        audio = self._stats["audio_bytes"]
        self._stats["packets"] = 0
        self._stats["audio_bytes"] = 0
        try:
            self.on_stats({
                "packets": packets,
                "kbps": round(audio / 2.0 / 1024.0, 1),
                "input": self._stats["input"],
            })
        except Exception:
            pass

    # -------------------------------------------------- 生命周期
    def start_thread(self) -> None:
        """后台线程跑 asyncio，GUI 用。"""
        if self._thread and self._thread.is_alive():
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._thread_main,
                                        name="voxtap-runtime", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=8)

    def _thread_main(self) -> None:
        asyncio.run(self.serve())

    def _on_server_event(self, ev: dict) -> None:
        """服务端事件 → 界面日志（只挑用户看得懂的那几条）。"""
        state = ev.get("state")
        if state == "auth_rejected":
            self.log("拒绝未授权连接：%s" % ev.get("peer", "?"))
        elif state == "device_blocked":
            dev = ev.get("device") or {}
            self.log("已拒绝禁用/拉黑设备：%s (%s)" %
                     (dev.get("name") or dev.get("id") or "?",
                      dev.get("peer") or "?"))
            self._emit_status()
        elif state == "pin_rotated":
            self.pair_pin = str(ev.get("pin") or self.pair_pin)
            self.log("配对 PIN 已轮换：%s（浏览器配对需用新 PIN）"
                     % self.pair_pin)
            self._emit_status()
        elif ev.get("type") == "udp" and state == "ready":
            dev = ev.get("device") or {}
            self.log("媒体面已切到 UDP：%s（音频/指针/光标不再走 TCP）"
                     % (dev.get("name") or dev.get("id") or "手机"))
            # 状态行要立刻带上「· UDP」，不用等下一次心跳
            self._emit_status()

    # -------------------------------------------------- 局域网发现
    def _discovery_messages(self) -> list[dict]:
        """按每张本地网卡各生成一条宣告（host 与连接码里的 IP 一致）。"""
        from .tcp_server import get_local_ips, make_connection_code

        ips = get_local_ips() or [self._host or "127.0.0.1"]
        name = discovery_mod.local_name()
        out: list[dict] = []
        for ip in ips:
            code = make_connection_code(
                ip, self.port, self.token, uport=self.udp_port)
            out.append(discovery_mod.make_message(
                "pc", "announce", name=name, host=ip,
                port=self.port, code=code))
        return out

    def _on_discovery_peers(self, peers: list[dict]) -> None:
        seen = {p["id"] for p in peers if p.get("kind") == "phone"}
        fresh = seen - getattr(self, "_discovery_seen", set())
        if fresh:
            self._discovery_seen = seen
            for p in peers:
                if p.get("id") in fresh:
                    self.log("局域网发现手机：%s (%s)" %
                             (p.get("name") or "手机", p.get("host") or "?"))
        else:
            self._discovery_seen = seen
        self._emit_status()

    def rescan_discovery(self) -> None:
        """手动刷新局域网设备列表。"""
        if self._discovery is not None:
            self._discovery.rescan()
            self._emit_status()

    def block_device(self, device_id: str, name: str = "",
                     mode: str = "blocked", peer: str = "") -> None:
        """禁用/拉黑设备：持久化并立即踢掉在线连接。"""
        items = device_blocklist.block_device(device_id, name, mode, peer)
        if self._server is not None:
            self._server.kick_device(device_id)
        self.log("已%s设备：%s" %
                 ("禁用" if mode == "disabled" else "拉黑",
                  name or device_id[:8]))
        self._emit_status()

    def unblock_device(self, device_id: str) -> None:
        device_blocklist.unblock_device(device_id)
        self.log("已恢复设备：%s" % device_id[:8])
        self._emit_status()

    async def serve(self) -> None:
        """在当前事件循环里跑服务（CLI 用 await，GUI 用线程）。"""
        # 硬规则：启动固定网络通道。即使调用方传了 "bt"（例如恢复了上次选择），
        # 也绝不在这里启动 BLE 扫描；蓝牙只能由启动后的显式切换/点击触发。
        if self.channel == "bt":
            self.channel = self.STARTUP_CHANNEL
        self._loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        self._asr_lock = asyncio.Lock()
        self._voice_end_lock = asyncio.Lock()
        self._live = None
        self._voice_always_on = False
        self._voice_segmenter = UtteranceSegmenter(VoiceStreamConfig())
        self._voice_queue = None
        self._voice_worker = None
        self.error = ""
        set_asr_logger(self.log)

        server = TcpServer(
            port=self.port, bind_all=self.bind_all,
            on_event=self._on_server_event,
        )
        server._on_packet = self._on_packet
        try:
            info = await server.start()
        except Exception as exc:
            self.error = "服务启动失败：%s" % exc
            self.listening = False
            self.connected = False
            self.log(self.error)
            LOG.error("服务启动失败: %r", exc)
            self._emit_status()
            self._ready.set()
            return
        self._server = server
        self.port = info.port          # port=0 时以系统实际分配为准
        self.udp_port = info.udp_port
        self.listening = True
        self.connection_code = info.connection_code
        self.pair_url = info.pair_url or ""
        self.token = info.token
        self.pair_pin = info.pair_pin
        self.bound_hosts = server.bound_hosts

        self.log("TCP Server 监听 %s:%d（随机 token 鉴权已开启）"
                 % (",".join(self.bound_hosts) or info.host, info.port))
        if info.udp_port:
            self.log("UDP 媒体通道就绪（端口 %d，音频/指针/光标回传走这里）"
                     % info.udp_port)
        else:
            self.log("UDP 媒体通道不可用，全部走 TCP")
        self.log("配对页 PIN：%s（浏览器扫码时需输入，App 扫码无需）"
                 % self.pair_pin)
        self._discovery_seen = set()
        self._discovery = discovery_mod.DiscoveryService(
            self._discovery_messages, on_peers=self._on_discovery_peers)
        if self._discovery.start():
            self.log("局域网发现已启动（UDP %d，参考 LocalSend 广播/多播）"
                     % discovery_mod.DEFAULT_PORT)
        self._emit_status()
        self._ready.set()

        stats_task = asyncio.create_task(self._tick())
        jitter_task = asyncio.create_task(self._pointer_jitter_loop())
        await self._apply_channel(announce=False)
        run_task = asyncio.create_task(server.run_forever())
        stop_task = asyncio.create_task(self._stop_event.wait())
        try:
            await asyncio.wait({run_task, stop_task},
                               return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError:
            pass
        finally:
            for task in (run_task, stop_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(run_task, stop_task, return_exceptions=True)
            self.listening = False
            self.connected = False
            self._stop_cursor_watch()
            stats_task.cancel()
            jitter_task.cancel()
            for task in (stats_task, jitter_task):
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
            await self._stop_channel_services()
            if self._discovery is not None:
                self._discovery.stop()
                self._discovery = None
            await server.stop()
            self._emit_status()
            self._ready.set()

    # -------------------------------------------------- 通道管理
    @staticmethod
    def _channel_label(channel: str) -> str:
        return {"lan": "网络", "usb": "有线", "bt": "蓝牙"}.get(channel, "网络")

    def set_channel(self, channel: str) -> None:
        """线程安全切换连接通道：自动启动/停止对应服务。"""
        channel = channel if channel in ("lan", "usb", "bt") else "lan"
        if channel == self.channel:
            return
        self.channel = channel
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(
                lambda: asyncio.ensure_future(self._apply_channel()))
        except RuntimeError:
            pass

    def retry_ble(self) -> None:
        """用户显式重试：仅在蓝牙通道下触发一次新的有界扫描（不循环）。"""
        if self.channel != "bt":
            return
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(
                lambda: asyncio.ensure_future(self._apply_channel(announce=False)))
        except RuntimeError:
            pass

    async def _apply_channel(self, announce: bool = True) -> None:
        if self.channel == "bt":
            await self._stop_usb_task()
            if not self.ble_connected:
                self._ensure_ble_task()
            if announce:
                self.log("已切换到「蓝牙」通道：仅执行一次限时扫描，不会后台循环扫描")
        elif self.channel == "usb":
            await self._stop_ble_task()
            self._ensure_usb_task()
            if announce:
                self.log("已切换到「有线」通道，正在自动检测数据线并建立通道…")
        else:
            await self._stop_ble_task()
            await self._stop_usb_task()
            if announce:
                self.log("已切换到「网络」通道，TCP 服务保持监听")
        self._emit_status()

    async def _stop_channel_services(self) -> None:
        await self._stop_ble_task()
        await self._stop_usb_task()

    # -------------------------------------------------- BLE 通道
    def _ensure_ble_task(self) -> None:
        if not self.ble_enabled:
            self.ble_state = "disabled"
            self.ble_error = "当前环境不支持 BLE（仅 Windows 可用）"
            return
        # 只有上一次单次尝试彻底结束（done）才允许用户再次显式触发；
        # 扫描/连接/已连接期间不会新建第二个任务。
        if self._ble_task is None or self._ble_task.done():
            self._ble_task = asyncio.create_task(self._ble_loop())

    async def _stop_ble_task(self) -> None:
        task = self._ble_task
        self._ble_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        client = self._ble_client
        self._ble_client = None
        was = self.ble_connected
        self.ble_connected = False
        self.ble_peer = ""
        self.ble_state = "idle"
        self.ble_error = ""
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass
        if was:
            LOG.info("BLE 通道已停止")
            self._emit_status()

    async def _ble_loop(self) -> None:
        """单次有界蓝牙尝试（硬规则）：扫描一次 → 连接一次 → 保持连接；
        未发现/失败/断开后立即结束，不循环扫描、不自动重连。"""
        from .ble_client import BleClient

        loop = asyncio.get_running_loop()
        client = BleClient()

        def on_pkt(pkt: bytes) -> None:
            # bleak 回调线程不一定是事件循环线程，统一切回 loop
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is loop:
                self._on_packet(pkt, "ble")
            else:
                loop.call_soon_threadsafe(self._on_packet, pkt, "ble")

        client._on_packet = on_pkt
        try:
            self.ble_state = "scanning"
            self.ble_error = ""
            self.ble_peer = ""
            self._emit_status()
            self.log("蓝牙单次扫描中（最多 %.0f 秒，不循环扫描、不自动重连）"
                     % self.BLE_SCAN_TIMEOUT)
            matches = await client.scan(timeout=self.BLE_SCAN_TIMEOUT)
            if self.channel != "bt":
                return
            if not matches:
                self.ble_state = "not_found"
                self.ble_error = "未发现手机（请先在手机端手动开启蓝牙模式）"
                self.log("蓝牙扫描结束：未发现手机；已停止扫描，不自动重试")
                return
            dev = matches[0]
            name = getattr(dev, "name", "") or getattr(dev, "address", "手机")
            addr = getattr(dev, "address", "")
            self.ble_peer = name
            self.ble_state = "connecting"
            self.ble_error = ""
            self._emit_status()
            self.log("发现手机蓝牙 %s（%s），正在连接一次…" % (name, addr))
            info = await client.connect(device=dev, timeout=self.BLE_CONNECT_TIMEOUT)
            if self.channel != "bt":
                return
            self._ble_client = client
            self.ble_connected = True
            self.ble_peer = info.name or info.address or name
            self.ble_state = "connected"
            self.ble_error = ""
            LOG.info("BLE 已连接 %s mtu=%s", self.ble_peer, info.mtu)
            self.log("蓝牙 BLE 已连接：%s（输入/语音走 GATT；断开后不自动重连）"
                     % self.ble_peer)
            self._emit_status()
            while client.connected and self.channel == "bt":
                await asyncio.sleep(0.5)
            if self.channel == "bt":
                self.ble_state = "disconnected"
                self.ble_error = "连接已断开，点击「扫描并连接」重试"
                self.log("蓝牙 BLE 已断开；已停止，不自动重连")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if self.channel == "bt":
                self.ble_state = "error"
                self.ble_error = str(exc)
                self.log("蓝牙连接失败：%s（已停止，不自动重试）" % exc)
            LOG.warning("BLE 连接失败: %s", exc)
        finally:
            self.ble_connected = False
            self._ble_client = None
            self.ble_peer = ""
            try:
                await client.disconnect()
            except Exception:
                pass
            if self.channel != "bt":
                self.ble_state = "idle"
                self.ble_error = ""
            elif self.ble_state in ("scanning", "connecting", "connected"):
                self.ble_state = "idle"
                self.ble_error = ""
            self._emit_status()

    # -------------------------------------------------- USB 有线通道
    def _ensure_usb_task(self) -> None:
        if self._usb_task is None or self._usb_task.done():
            self._usb_task = asyncio.create_task(self._usb_loop())

    async def _stop_usb_task(self) -> None:
        task = self._usb_task
        self._usb_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        changed = (self.usb_state != "idle" or bool(self.usb_code)
                   or bool(self.usb_devices))
        self.usb_state = "idle"
        self.usb_error = ""
        self.usb_devices = []
        self.usb_code = ""
        if changed:
            self._emit_status()

    async def _usb_loop(self) -> None:
        """轮询数据线（adb devices）并自动建立/重连 adb reverse 通道。"""
        last_sig = None
        last_log_at = 0.0
        while self.channel == "usb":
            try:
                res = await asyncio.to_thread(
                    probe_usb_channel, self.port, self.token)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                res = {"adb": False, "devices": [], "connected": False,
                       "code": "", "error": "检测 USB 失败：%r" % exc}
            if self.channel != "usb":
                break
            devices = res.get("devices") or []
            if res.get("connected"):
                state, err = "connected", ""
            elif not res.get("adb"):
                state, err = "no_adb", res.get("error") or ""
            else:
                state, err = "no_device", res.get("error") or ""
            self.usb_devices = devices
            self.usb_state = state
            self.usb_error = err
            self.usb_code = ((res.get("code") or "")
                             if state == "connected" else "")
            sig = (state, tuple(
                (d.get("serial"), d.get("state")) for d in devices))
            now = time.monotonic()
            if sig != last_sig and (last_sig is None or now - last_log_at >= 0.2):
                last_sig = sig
                last_log_at = now
                if state == "connected":
                    names = ", ".join(
                        d.get("model") or d.get("serial") or "手机"
                        for d in devices if d.get("state") == "device")
                    self.log("USB 数据线已连接（%s），adb reverse 通道已自动建立"
                             % (names or "手机"))
                elif state == "no_adb":
                    self.log("未找到 adb：有线通道需要 Android platform-tools（自动重试中）")
                elif devices:
                    self.log("检测到 USB 设备但未就绪（%s），请在手机上允许 USB 调试（自动重试中）"
                             % (err or "未授权"))
                else:
                    self.log("未检测到数据线连接的手机（自动重试中）")
                self._emit_status()
            await asyncio.sleep(2.0)
        self.usb_state = "idle"
        self.usb_error = ""
        self.usb_devices = []
        self.usb_code = ""
        self._emit_status()

    async def _pointer_jitter_loop(self) -> None:
        """弱网指针抖动缓冲的定时吐出：10ms 轮询，够窗口就注入累积位移。"""
        while True:
            await asyncio.sleep(0.01)
            try:
                for did, buf in list(self._pointer_buffers.items()):
                    out = buf.pop()
                    if out is None:
                        continue
                    dx, dy = out
                    if dx or dy:
                        self.adapter.move_cursor(dx, dy)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logging.getLogger(__name__).debug("指针抖动吐出异常: %r", exc)

    async def _tick(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            try:
                await self._tick_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # 心跳不能让整条统计/下发逻辑停摆
                logging.getLogger(__name__).warning("心跳异常: %r", exc)

    async def _tick_once(self) -> None:
        tcp_peer = ""
        if self._server is not None:
            # 有新设备接入就给这一台下发它自己的配置（多设备各一份参数）。
            # 用 device_id 集合判断，而不是「writer 变了」——后者在多设备下
            # 会把 A 的连接当成「变化」，给所有人重发一遍。
            seen = {}
            for c in self._server.clients:
                seen[c.device_id] = (c.connected_at, c.name)
                if c.device_id not in self._known_devices:
                    self._known_devices[c.device_id] = c.connected_at
                    self._session_for(c.device_id, reset=True)
                    # 新设备接入：上一台残留的按键状态作废，避免吞掉新连接的首个抬起
                    self._down_buttons.clear()
                    self.log("设备接入：%s" % c.label)
                    await self._push_airmouse(c.device_id)
                elif self._known_devices[c.device_id] != c.connected_at:
                    # 同一台设备重连：更新记录并重新下发参数，会话状态也重置
                    self._known_devices[c.device_id] = c.connected_at
                    self._session_for(c.device_id, reset=True)
                    self._down_buttons.clear()
                    await self._push_airmouse(c.device_id)
            gone = [d for d in self._known_devices if d not in seen]
            for d in gone:
                self._known_devices.pop(d, None)
                self._sessions.pop(d, None)
                # 设备离开：它按住未松的鼠标键要补一次抬起，防止电脑端卡键
                self._release_all_buttons()
                self.log("设备离开：%s" % d[:8])
            self._last_device_id = (self._server._last_device_id or "")
            tcp_peer = ", ".join(
                "%s(%s)" % (c.label, c.peer) for c in self._server.clients)

        ble_now = bool(self.ble_connected)
        tcp_now = bool(self._server is not None and self._server.connected)
        now = tcp_now or ble_now
        peers = []
        if tcp_peer:
            peers.append(tcp_peer)
        if ble_now:
            peers.append("BLE:%s" % self.ble_peer)
        self.peer = "、".join(peers)
        if now != self.connected:
            self.connected = now
            if not now:
                self._stop_cursor_watch()
            self._emit_status()
            self.log("手机已连接" if now else "手机已断开")
        self._emit_stats()
        # 每秒补一次状态：UDP 打通、设备名变化这类事件没有专门的触发点，
        # 靠这里兜底（_emit_status 内部按快照比对，没变不会打扰界面）。
        self._emit_status()

    # -------------------------------------------------- 飞鼠参数下发
    def _profile_payload(self, device_id: str | None) -> dict:
        """统一全字段配置（手机端一次应用），侧键以按键映射为准。

        MAC 侧键的开关/动作/自定义名称保存在 keymap.macSideKeys，只随 keymap
        指令下发；device_profile 里的左右侧键只是默认兜底值。若 profile 直接带
        兜底侧键，单独推送 profile（如改 DPI 后）会把手机上的自定义名称冲掉，
        因此这里先用按键映射的侧键覆盖，保证 profile 自身也是一致的。
        """
        from . import device_profile
        from .keymap import get_keymap
        cfg = device_profile.to_phone(device_profile.load_profile(device_id))
        try:
            side = get_keymap().side_keys_payload()
            if side.get("left"):
                cfg["leftSideKeys"] = side["left"]
            if side.get("right"):
                cfg["rightSideKeys"] = side["right"]
        except Exception:
            pass
        return cfg

    async def _push_airmouse(self, device_id: str | None = None) -> None:
        """手机连上后把电脑端配置的飞鼠参数推过去。

        手机端 TcpClient 的读循环把收到的字节当「文本控制命令」处理，
        所以这里发裸 JSON（不是 VX 二进制包），且每条后面必须带 \\n——
        光标回传是 15Hz，多个 JSON 会被 TCP 合并进一次 read，手机端按行切分。
        """
        if self._server is None:
            return
        from . import device_profile
        from .airmouse import load_config, to_phone
        from .keymap import get_keymap
        from .touchpad import load_config as load_touch, to_phone as touch_to_phone

        # 每台设备一套参数：device_id 为空时发给所有设备（开机广播场景）
        if device_id:
            ids = [device_id] if device_id in {
                c.device_id for c in self._server.clients} else []
        else:
            ids = [c.device_id for c in self._server.clients]
        ok = False
        for did in ids:
            payload = {"cmd": "airmouse", "cfg": to_phone(load_config(did))}
            if await self._send_ctrl(payload, did):
                ok = True
            # 触控板参数（指针速度 / 长按 / 手势）也按设备下发，两端配置一致
            await self._send_ctrl(
                {"cmd": "touchpad", "cfg": touch_to_phone(load_touch(did))}, did)
            # 统一全字段配置：手机一次拿到飞鼠/触控板/扩展手势/侧键，
            # 不必等多条 CTRL 分别到达，新增字段也不用再改下发包。
            await self._send_ctrl(
                {"cmd": "profile", "cfg": self._profile_payload(did)}, did)

        # 告诉手机哪些按键配了「双击」/ 需要显示自定义键名
        await self._push_keymap(device_id)
        self.log("参数已下发" if ok else "参数下发失败")

    async def _push_keymap(self, device_id: str | None = None) -> None:
        try:
            km = get_keymap()
            doubles = km.double_buttons()
            labels = km.custom_labels()
            side_keys = km.side_keys_payload()
        except Exception:
            doubles, labels, side_keys = [], {}, {}
        await self._send_ctrl(
            {"cmd": "keymap", "double": doubles, "labels": labels,
             "sideKeys": side_keys}, device_id)

    def push_keymap_now(self, device_id: str | None = None) -> None:
        """GUI 修改按键映射后调用（任意线程安全），让手机立即更新键面名称。"""
        loop = self._loop
        if loop is None or loop.is_closed() or not self.connected:
            return
        try:
            asyncio.run_coroutine_threadsafe(self._push_keymap(device_id), loop)
        except Exception:
            pass

    async def _send_ctrl(self, obj: dict, device_id: str | None = None) -> bool:
        """向手机发一行 JSON（行尾 \\n，手机端按行切分）。

        device_id 为 None 时广播给所有已接入设备。
        """
        if self._server is None:
            return False
        data = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
        return await self._server.send(data.encode("utf-8"), device_id)

    async def _send_media_ctrl(self, obj: dict,
                               device_id: str | None = None) -> bool:
        """会「过期即作废」的控制消息（光标坐标）优先走 UDP。

        光标是 15Hz 的当前位置快照，丢一个包下一个就补上了；走 TCP 时一旦
        丢包触发重传，后面的坐标全被队头阻塞，手机上的光点会先卡住再猛跳。
        媒体面没打通（或包太大）就回落 TCP，行为与以前一致。
        """
        if self._server is None:
            return False
        text = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
        raw = text.encode("utf-8")
        pkt = pack(PacketType.CTRL, 0, raw)
        if await self._server.send_media(pkt, device_id):
            return True
        return await self._server.send(raw, device_id)

    # -------------------------------------------------- 光标位置回传
    # 飞鼠是相对映射：陀螺增量累积成光标位置，电脑端不知道光标在哪，
    # 手机端就无法「重定位 / 回中 / 判断卡边」。这里按需以 15Hz 回传坐标。
    def _on_cursor(self, ctrl: dict, device_id: str | None = None) -> None:
        if not self.inject:
            return
        if device_id is None and self._server is not None:
            device_id = self._last_device_id or None
        if ctrl.get("set") == "center":
            ok = self.adapter.center_cursor()
            self.log("光标已回中" if ok else "光标回中失败（可能被前台程序锁定）")
            asyncio.ensure_future(self._push_cursor(device_id))
            return
        if ctrl.get("watch"):
            self._set_watch(device_id, True)
        elif "watch" in ctrl:
            self._set_watch(device_id, False)
        else:
            asyncio.ensure_future(self._push_cursor(device_id))

    def _set_watch(self, device_id: str | None, on: bool) -> None:
        """记录「哪台设备要光标回传」。

        多设备时不能用一个全局开关——A 开着飞鼠、B 没开，
        全局开关会给 B 也推 15Hz 的坐标，白白占带宽。
        """
        if self._server is None or not device_id:
            return
        for c in self._server.clients:
            if c.device_id == device_id:
                c.watching = on
                break
        if any(c.watching for c in self._server.clients):
            self._start_cursor_watch()
        else:
            self._stop_cursor_watch()

    def _start_cursor_watch(self) -> None:
        if self._cursor_task is not None and not self._cursor_task.done():
            return
        self._cursor_task = asyncio.ensure_future(self._cursor_loop())
        self.log("光标位置回传已开启（15Hz）")

    def _stop_cursor_watch(self) -> None:
        task = self._cursor_task
        self._cursor_task = None
        if task is not None and not task.done():
            task.cancel()

    async def _cursor_loop(self) -> None:
        try:
            while True:
                await self._push_cursor()
                await asyncio.sleep(1 / 15.0)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # 读坐标失败不该影响主链路
            logging.getLogger(__name__).debug("光标回传停止: %r", exc)

    async def _push_cursor(self, device_id: str | None = None) -> None:
        if self._server is None or not self._server.connected:
            return
        snap = self.adapter.cursor_snapshot()
        if not snap:
            return
        data = {"cmd": "cursor", **snap}
        if device_id is not None:
            await self._send_media_ctrl(data, device_id)
            return
        # 广播时只发给「正在看光标」的设备
        for did in self._server.watching_devices():
            await self._send_media_ctrl(data, did)

    def push_airmouse_now(self, device_id: str | None = None) -> None:
        """GUI 改完参数后调用（任意线程安全），连着手机会立即生效。

        device_id 为空表示广播给所有在线设备。
        """
        loop = self._loop
        if loop is None or loop.is_closed() or not self.connected:
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self._push_airmouse(device_id), loop)
        except Exception:
            pass

    def push_touchpad_now(self, device_id: str | None = None) -> None:
        """GUI 改完触控板参数后调用（任意线程安全）。"""
        loop = self._loop
        if loop is None or loop.is_closed() or not self.connected:
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self._push_touchpad(device_id), loop)
        except Exception:
            pass

    async def _push_touchpad(self, device_id: str | None = None) -> bool:
        if self._server is None:
            return False
        from . import device_profile
        from .touchpad import load_config, to_phone

        ids = ([device_id] if device_id else
               [c.device_id for c in self._server.clients])
        ok = False
        for did in ids:
            payload = {"cmd": "touchpad", "cfg": to_phone(load_config(did))}
            if await self._send_ctrl(payload, did):
                ok = True
            # 触控板 WIN/MAC DPI 放在统一全字段配置里，改 DPI 后要一起推
            await self._send_ctrl(
                {"cmd": "profile", "cfg": self._profile_payload(did)}, did)
        return ok

    def stop(self) -> None:
        """停服务（可从任意线程调用）。"""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._shutdown()))

    def stop_and_wait(self, timeout: float = 3.0) -> None:
        """停服务并等待工作线程退出（确保端口释放后再重启）。"""
        self.stop()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)

    async def _shutdown(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._asr is not None:
            try:
                self._asr.cancel()
                self._asr.close()
            except Exception:
                pass
            self._asr = None
        self._discard_live(rollback=True)
        self._voice_always_on = False
        try:
            self._voice_segmenter.reset()
        except Exception:
            pass
        worker = self._voice_worker
        self._voice_worker = None
        self._voice_queue = None
        if worker is not None and not worker.done():
            worker.cancel()
            try:
                await worker
            except (asyncio.CancelledError, Exception):
                pass

    # -------------------------------------------------- 收包处理
    def _on_packet(self, pkt: bytes, device_id: str | None = None) -> None:
        parsed = _parse_pkt(pkt)
        if parsed is None:
            return
        ptype = parsed.type
        payload = parsed.payload
        self._stats["packets"] += 1

        if ptype == PacketType.CTRL:
            ctrl = parsed.json()
            cmd = ctrl.get("cmd") or ctrl.get("ptt") or ctrl.get("action") or ""
            if cmd == "cursor":
                self._on_cursor(ctrl, device_id)
            elif cmd == "platform":
                mode = normalize_mode(ctrl.get("mode"), self.adapter)
                if mode != self.trackpad_mode:
                    self.trackpad_mode = mode
                    self.log("触控板模式切换：%s" % ("Mac" if mode == "mac" else "Windows"))
                    self._emit_status()
                # 手机端 WIN/MAC 选择记进该设备的统一配置：重连下发 profile 时
                # 不会被默认值 win 冲回竖屏（手机切 MAC 后重连应仍是 MAC）。
                try:
                    from . import device_profile
                    did = device_id or self._last_device_id or None
                    if device_profile.load_profile(did).get("platformMode") != mode:
                        device_profile.save_profile(did, {"platformMode": mode})
                except Exception:
                    pass
            elif cmd == "input.mode":
                sess = self._session_for(device_id)
                if sess is not None:
                    mode = sess.update_mode(
                        ctrl.get("mode") or ctrl.get("value") or ctrl.get("m"))
                    self.log("设备 %s 输入模式：%s"
                             % (sess.device_id[:8], mode.value))
                    self._emit_status()
            elif cmd in ("link.state", "link.pause", "link.resume"):
                sess = self._session_for(device_id)
                if sess is not None:
                    short = sess.device_id[:8]
                    if cmd == "link.state":
                        quality = sess.update_link(
                            ctrl.get("quality") or ctrl.get("q")
                            or ctrl.get("state") or ctrl.get("value"),
                            str(ctrl.get("reason") or ""))
                        # 分层 Tooltip 指标（手机上报，仅展示不参与判定）
                        try:
                            sess.rtt_ms = int(ctrl.get("rtt") or 0)
                            sess.jitter_ms = int(ctrl.get("jitter") or 0)
                            sess.loss_pct = int(ctrl.get("loss") or 0)
                            sess.recover_progress = float(
                                ctrl.get("recoverProgress") or 0.0)
                            sess.recover_text = str(
                                ctrl.get("recoverText") or "")
                            sess.profile = str(ctrl.get("profile") or "meeting")
                            sess.released = [
                                str(x) for x in (ctrl.get("released") or [])
                            ]
                        except (TypeError, ValueError):
                            pass
                        self.log("设备 %s 链路质量：%s%s"
                                 % (short, quality.value,
                                    "（%s）" % sess.link_reason
                                    if sess.link_reason else ""))
                        if ctrl.get("paused") is True and not sess.pointer_paused:
                            sess.pause_pointer("手机上报指针暂停")
                    elif cmd == "link.pause":
                        sess.pause_pointer(str(ctrl.get("reason") or "手机请求暂停"))
                        self.log("设备 %s 指针已暂停：%s"
                                 % (short, sess.pause_reason))
                    else:
                        ok = sess.resume_pointer(force=bool(ctrl.get("force")))
                        self.log("设备 %s 指针%s"
                                 % (short, "已恢复" if ok else
                                    "恢复被 10 秒冷却拦截"))
                    if not sess.pointer_paused and cmd == "link.resume":
                        # 手机恢复时把指针帧计数归零；两侧基线必须同步，
                        # 否则恢复后首帧会被当成迟到包丢弃。
                        sess.reset_pointer_frame()
                        self._clear_pointer_buffer(sess.device_id)
                    elif cmd == "link.pause":
                        self._clear_pointer_buffer(sess.device_id)
                    self._emit_status()
            elif cmd == "ping":
                # 原样把 t 打回去，手机端用差值算 RTT（底栏「延迟 xx ms」）
                asyncio.ensure_future(
                    self._send_ctrl({"cmd": "pong", "t": ctrl.get("t")},
                                    device_id))
            elif cmd == "voice_mode":
                self._set_voice_always_on(bool(ctrl.get("always_on")))
            elif cmd in ("start", "rec_start", "start_recording", "begin"):
                # 新一次录音：已发帧/已收帧从 0 重新计数
                self.voice_frames_sent = 0
                self.voice_frames_received = 0
                if bool(ctrl.get("always_on")):
                    self._set_voice_always_on(True)
                else:
                    if self._voice_always_on:
                        self._set_voice_always_on(False)
                    asyncio.ensure_future(self._asr_start())
            elif cmd in ("end", "stop", "rec_stop", "stop_recording", "finish"):
                if self._voice_always_on:
                    self._set_voice_always_on(False)
                else:
                    asyncio.ensure_future(self._asr_finish_and_inject())
            elif cmd in ("cancel", "rec_cancel"):
                if self._voice_always_on:
                    self._voice_always_on = False
                    asyncio.ensure_future(self._always_on_cancel())
                else:
                    asyncio.ensure_future(self._asr_cancel())
            elif cmd == "audio_stat":
                try:
                    sent_n = int(ctrl.get("sent") or 0)
                    if sent_n >= self.voice_frames_sent:
                        self.voice_frames_sent = sent_n
                except Exception:
                    pass
            elif cmd == "debug":
                self._on_debug_ctrl(ctrl, device_id)

        elif ptype in AUDIO_TYPES:
            if self._asr is None and not self._voice_always_on:
                asyncio.ensure_future(self._asr_start())
            # 链路状态灯：已收帧 +1，刷新最近音频时间（采集指示）
            self.voice_frames_received += 1
            self.voice_last_audio_ts = time.monotonic()
            pcm = payload
            if ptype == PacketType.AUDIO_OPUS:
                if self._decoder is None and self._decoder_error is None:
                    try:
                        self._decoder = OpusDecoder()
                    except Exception as exc:
                        self._decoder_error = str(exc)
                        self.log("Opus 解码器不可用：%s（改用 PCM 直传链路）" % exc)
                if self._decoder is not None:
                    try:
                        pcm = self._decoder.decode(payload)
                    except Exception as exc:
                        self.log("Opus 解码失败：%r" % exc)
                        return
                    self._stats["audio_bytes"] += len(pcm)
                else:
                    return  # 无解码器，丢弃 Opus 帧，不喂给 ASR
            else:
                self._stats["audio_bytes"] += len(payload)
            if self._voice_always_on:
                try:
                    for utterance in self._voice_segmenter.feed(pcm):
                        self._enqueue_voice(utterance)
                except Exception as exc:
                    self.log("常开分段异常：%r" % exc)
            elif self._asr is not None:
                try:
                    self._asr.push(pcm)
                except Exception as exc:
                    self.log("asr push error: %r" % exc)

        elif ptype == PacketType.TEXT:
            text = payload.decode("utf-8", errors="replace")
            if not self.inject:
                self._emit_text(text, True, "disabled")
                return
            try:
                ok, how = self.adapter.inject_text(text, self.inject_mode)
            except Exception as exc:
                self.log("文字注入异常: %r" % exc)
                ok, how = False, "error"
            self.log("文字注入%s（%d 字）" % ("成功" if ok else "失败", len(text)))
            self._emit_text(text, ok, how)

        elif ptype == PacketType.INPUT:
            try:
                ev = parsed.json()
            except Exception:
                return
            did = device_id or self._last_device_id or ""
            sess = self._session_for(did)
            if sess is not None and not sess.should_accept(
                    ev, ev.get("seq", parsed.seq)):
                logging.getLogger("voxtap.input").debug(
                    "INPUT 丢弃 device=%s reason=%s ev=%s",
                    sess.device_id, sess.last_reject_reason, ev)
                return
            k = ev.get("k") or ""
            self._stats["input"] = self._stats.get("input", 0) + 1
            logging.getLogger("voxtap.input").debug("INPUT %s", ev)
            # 鼠标移动/滚轮量太大，只在调试级别输出；按键类事件留在 INFO 便于排查
            if k not in ("move", "wheel"):
                logging.getLogger(__name__).info("INPUT %s", ev)
                self._emit_input(ev, device_id)
            try:
                if k == "move":
                    dx = int(ev.get("dx", 0))
                    dy = int(ev.get("dy", 0))
                    weak = (sess is not None
                            and sess.link_quality is LinkQuality.WEAK
                            and not sess.pointer_paused)
                    if weak:
                        # 弱网：攒够一个窗口再吐，吸收到达抖动；位移总量不变
                        self._pointer_buffer(did).push(dx, dy)
                    else:
                        # 恢复良好/严重档：清掉未吐余量，直接注入，避免延迟
                        self._clear_pointer_buffer(did)
                        self.adapter.move_cursor(dx, dy)
                elif k == "wheel":
                    if "py" in ev or "px" in ev:
                        scroll_px = getattr(self.adapter, "scroll_pixels", None)
                        if scroll_px is not None:
                            scroll_px(float(ev.get("px") or 0.0),
                                      float(ev.get("py") or 0.0))
                    n = int(ev.get("n", 0))
                    h = int(ev.get("h", 0))
                    if n:
                        self.adapter.scroll_wheel(n)
                    if h:
                        self.adapter.scroll_wheel(h, horizontal=True)
                elif k == "button":
                    self._apply_mouse_button(
                        str(ev.get("b", "left")), bool(ev.get("d", False)))
                elif k == "macro":
                    get_keymap().send(str(ev.get("m", "")))
                elif k == "gesture":
                    action = str(ev.get("g", "")).strip().lower()
                    if not perform_gesture(self.adapter, action, self.trackpad_mode):
                        logging.getLogger(__name__).info("未知/不支持的触控板手势：%s", action)
            except Exception as exc:
                self.log("input apply error: %r" % exc)

    def _apply_mouse_button(self, name: str, down: bool) -> None:
        """注入鼠标按键，但丢弃「没有按下配对的抬起」。

        Windows 上单独的 WM_RBUTTONUP 会被很多应用（Notepad3、记事本等）
        当成一次右键点击直接弹出菜单；手机端防御性释放如果先发了抬键而未
        发过按下，这里必须拦掉。按下过但电脑端未收到按下的抬键同样丢弃。
        """
        b = (name or "left").strip().lower() or "left"
        if down:
            self._down_buttons.add(b)
            self.adapter.mouse_button(b, True)
            return
        if b in self._down_buttons:
            self._down_buttons.discard(b)
            self.adapter.mouse_button(b, False)
        else:
            logging.getLogger("voxtap.input").debug(
                "丢弃孤立的抬键（无按下配对）：%s", b)

    def _release_all_buttons(self) -> None:
        """释放电脑端记录的所有按下键（设备断开 / 会话重置时调用）。"""
        for b in list(self._down_buttons):
            try:
                self.adapter.mouse_button(b, False)
            except Exception:
                pass
        self._down_buttons.clear()

    def _emit_text(self, text: str, ok: bool, how: str) -> None:
        if ok and text:
            self.voice_injected += 1
        if self.on_text:
            try:
                self.on_text(text, ok, how)
            except Exception:
                pass

    def _emit_input(self, ev: dict, device_id: str | None) -> None:
        if self.on_input:
            try:
                self.on_input(ev, device_id or "")
            except Exception:
                pass

    def _on_debug_ctrl(self, ctrl: dict, device_id: str | None) -> None:
        """手机端转发的调试日志（CTRL {"cmd":"debug","lines":[...]}）。"""
        lines = ctrl.get("lines")
        if isinstance(lines, str):
            lines = lines.splitlines()
        if not isinstance(lines, list):
            return
        clean = [str(x)[:1200] for x in lines if str(x).strip()][:200]
        if not clean:
            return
        if self.on_debug:
            try:
                self.on_debug(clean, device_id or "")
                return
            except Exception:
                pass
        # 无 GUI 回调（CLI 场景）：截取前几条写进普通日志
        for line in clean[:10]:
            self.log("手机调试[%s] %s" % ((device_id or "phone")[:6], line))

    # -------------------------------------------------- ASR
    def set_postproc(self, hotwords_path=None, punctuation: str = "keep_all") -> None:
        """重建后处理（热词 / 标点），供 GUI 切换设置后立即生效。"""
        self.post = PostProc(hotwords_path, punctuation)

    def _discard_live(self, rollback: bool = True) -> None:
        """丢弃当前实时上屏状态；rollback=True 时退格撤回已上屏文字。"""
        live = self._live
        self._live = None
        if live is None:
            return
        if rollback and live.has_committed:
            try:
                ok = live.rollback()
            except Exception:
                ok = False
            self.log("已撤回实时上屏文字" if ok else "撤回实时上屏文字失败")
        else:
            live.deactivate()

    async def _asr_start(self) -> None:
        if self._asr_lock is None:
            return
        async with self._asr_lock:
            if self._asr is not None:
                self._discard_live(rollback=True)
                try:
                    self._asr.cancel()
                    self._asr.close()
                except Exception:
                    pass
            asr = AsrSession(engine_name=self.engine, verbose=False,
                             on_partial=self._emit_partial, lang=self.lang)
            try:
                asr.open()
                self._asr = asr
                live = None
                if self.live_inject and self.inject and not self.openmexia_voice:
                    target = None
                    snap = getattr(self.adapter, "focus_snapshot", None)
                    if callable(snap):
                        try:
                            target = snap()
                        except Exception:
                            target = None
                    live = LiveInjector(self.adapter, target=target)
                self._live = live
                if live is not None:
                    self.log("识别直接上屏已开启：边说边输入，结束只补最终修正")
                self.log("语音识别会话已启动（%s）" % self.engine)
            except Exception as exc:
                self._asr = None
                self._live = None
                self.log("语音识别启动失败（engine=%s）：%s: %s"
                         % (self.engine, type(exc).__name__, exc))
                # 空文本 + engine_error 前缀：只走界面回调，不进入注入流程
                self._emit_text("", False, "engine_error:%s" % exc)

    def _emit_partial(self, text: str) -> None:
        live = self._live
        if live is not None:
            try:
                live.update(text)
            except Exception as exc:
                self.log("实时上屏异常：%r" % exc)
        if self.on_partial:
            try:
                self.on_partial(text)
            except Exception:
                pass

    async def _postprocess(self, text: str) -> str:
        """热词纠错 → 标点格式化 →（可选）智能整理。"""
        loop = asyncio.get_running_loop()
        try:
            text = await loop.run_in_executor(None, self.post.apply, text)
        except Exception as exc:
            self.log("后处理异常：%r" % exc)
        if self.smart and text:
            try:
                kind, organized = await loop.run_in_executor(
                    None, self.post.organize, text)
            except Exception as exc:
                kind, organized = "error", str(exc)
            self.log("智能整理：%s" % kind)
            if kind == "rewrite" and organized:
                try:
                    text = await loop.run_in_executor(
                        None, self.post.apply, organized)
                except Exception as exc:
                    self.log("后处理异常：%r" % exc)
                    text = organized
        return text

    async def _asr_finish_and_inject(self) -> None:
        if self._asr_lock is None:
            return
        async with self._asr_lock:
            sess = self._asr
            self._asr = None
            live = self._live
            self._live = None
        if sess is None:
            return
        loop = asyncio.get_running_loop()
        text = await loop.run_in_executor(None, sess.finish, 20.0)
        try:
            sess.close()
        except Exception:
            pass
        text = (text or "").strip()
        if not text and live is not None:
            # 最终结果为空但已有中间结果上屏：保留已上屏内容继续做后处理
            text = live.committed.strip()
        if not text:
            if live is not None:
                await loop.run_in_executor(None, live.rollback)
            # 显式失败提示：一个字都没识别到，不能静默当成成功结束。
            # 用户常见困惑是「说了半天没反应」，这里给出明确原因。
            sess_error = getattr(sess, "error", None)
            if sess_error is not None:
                reason = "识别失败：%s" % sess_error
                how = "engine_error:%s" % sess_error
            else:
                reason = "未识别到语音（检查麦克风音量/是否静音，或说话时间过短）"
                how = "empty"
            self.log(reason)
            self._emit_text("", False, how)
            return
        text = await self._postprocess(text)
        if not text:
            if live is not None:
                await loop.run_in_executor(None, live.rollback)
            self.log("后处理结果为空")
            self._emit_text("", False, "empty")
            return
        await self._inject_recognized_text(text, live=live)

    def _record_transcript(self, text: str, ok: bool, how: str) -> None:
        """识别结果只做后台加密记录，不写明文日志；记录开关关闭时直接跳过。"""
        if not self.record_transcripts:
            return
        try:
            from .transcripts import get_store
            get_store().add(text, engine=self.engine, ok=ok, how=how)
        except Exception as exc:
            logging.getLogger(__name__).warning("识别记录写入失败：%r", exc)

    async def _inject_recognized_text(self, text: str,
                                      live: Optional[LiveInjector] = None) -> None:
        """把一句识别结果交给 OpenMexia 或注入光标处（普通/常开共用）。"""
        loop = asyncio.get_running_loop()
        # 联动 OpenMexia：开启后先把这句话交给米家；识别成设备指令就不再打字
        if self.openmexia_voice:
            from .openmexia import get_openmexia
            try:
                ok_mi, res = await loop.run_in_executor(
                    None, get_openmexia().say, text)
            except Exception as exc:
                ok_mi, res = False, repr(exc)
            if ok_mi:
                if live is not None:
                    # 已实时上屏的部分先撤回，避免指令文字残留在输入框
                    try:
                        await loop.run_in_executor(None, live.rollback)
                    except Exception:
                        pass
                self.log("米家已执行（%d 字）" % len(text))
                self._record_transcript(text, True, "openmexia")
                self._emit_text(text, True, "openmexia")
                return
            self.log("米家未执行（%s），按普通文字注入" % (res,))

        if live is not None and self.inject:
            # 中间结果已逐字上屏：这里只补最终修正（标点 / 热词 / 整理）的差异
            try:
                ok = await loop.run_in_executor(None, live.update, text)
            except Exception as exc:
                self.log("实时上屏异常：%r" % exc)
                ok = False
            try:
                live.deactivate()
            except Exception:
                pass
            if ok:
                self._record_transcript(text, True, "live")
                self.log("识别完成（%d 字，实时上屏已补齐最终修正）" % len(text))
                self._emit_text(text, True, "live")
                return
            why = "目标焦点已变化" if live.aborted else "输入失败"
            how = "live"
            if self.clipboard_fallback:
                set_clip = getattr(self.adapter, "set_clipboard", None)
                copied = False
                if callable(set_clip):
                    try:
                        copied = bool(await loop.run_in_executor(
                            None, set_clip, text))
                    except Exception:
                        copied = False
                if copied:
                    how = "clipboard"
            self.log("实时上屏未完成（%s）%s"
                     % (why, "，文字已复制到剪贴板" if how == "clipboard" else ""))
            self._record_transcript(text, False, how)
            self._emit_text(text, False, how)
            return

        if live is not None:
            live.deactivate()

        if self.inject:
            try:
                ok, how = await loop.run_in_executor(
                    None, self.adapter.inject_text, text, self.inject_mode)
            except Exception as exc:
                self.log("文字注入异常: %r" % exc)
                ok, how = False, "error"
            if not ok and self.clipboard_fallback:
                set_clip = getattr(self.adapter, "set_clipboard", None)
                copied = False
                if callable(set_clip):
                    try:
                        copied = bool(await loop.run_in_executor(
                            None, set_clip, text))
                    except Exception:
                        copied = False
                if copied:
                    how = "clipboard"
                    self.log("文字注入失败，已复制到剪贴板，避免文字丢失")
        else:
            ok, how = True, "disabled"
        self._record_transcript(text, ok, how)
        self.log("识别完成（%d 字，%s，注入方式 %s）" % (
            len(text),
            "已加密记录" if self.record_transcripts else "识别记录未开启",
            how))
        self._emit_text(text, ok, how)

    # -------------------------------------------------- 语音常开（连续识别）
    def _set_voice_always_on(self, on: bool) -> None:
        """切换语音常开（由 CTRL voice_mode / rec_start 驱动，运行在事件循环）。"""
        if on:
            if self._voice_always_on:
                return
            self._voice_always_on = True
            self._voice_segmenter = UtteranceSegmenter(VoiceStreamConfig())
            # 连续流会取代当前普通按住说话会话
            sess = self._asr
            self._asr = None
            self._discard_live(rollback=True)
            if sess is not None:
                try:
                    sess.cancel()
                    sess.close()
                except Exception:
                    pass
            self._voice_queue = asyncio.Queue()
            self._voice_worker = asyncio.ensure_future(
                self._voice_worker_loop(self._voice_queue))
            self.log("语音常开已开启：连续识别，按静音自动分句")
            return

        if not self._voice_always_on:
            return
        self._voice_always_on = False
        try:
            for utterance in self._voice_segmenter.flush():
                self._enqueue_voice(utterance)
        except Exception as exc:
            self.log("常开收尾异常：%r" % exc)
        self._voice_segmenter = UtteranceSegmenter(VoiceStreamConfig())
        # 队列放结束标记：worker 处理完已切出的句子后自然退出
        if self._voice_queue is not None:
            self._enqueue_voice(None)
        self.log("语音常开已结束")

    def _enqueue_voice(self, pcm: Optional[bytes]) -> None:
        q = self._voice_queue
        if q is None:
            return
        try:
            q.put_nowait(pcm)
        except Exception:
            pass

    async def _voice_worker_loop(self, queue: asyncio.Queue) -> None:
        try:
            while True:
                pcm = await queue.get()
                if pcm is None:
                    break
                try:
                    await self._identify_and_inject_pcm(pcm)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.log("常开识别异常：%r" % exc)
        except asyncio.CancelledError:
            raise
        finally:
            if self._voice_worker is asyncio.current_task():
                self._voice_worker = None
                if self._voice_queue is queue:
                    self._voice_queue = None

    async def _identify_and_inject_pcm(self, pcm: bytes) -> None:
        """把切出的一句 PCM 走一次独立的 ASR 会话并立即注入。"""
        if not pcm:
            return
        loop = asyncio.get_running_loop()
        sess = AsrSession(engine_name=self.engine, verbose=False,
                          on_partial=None, lang=self.lang)
        try:
            await loop.run_in_executor(None, sess.open)
            await loop.run_in_executor(None, sess.push, pcm)
            text = await loop.run_in_executor(None, sess.finish, 20.0)
        except asyncio.CancelledError:
            try:
                sess.cancel()
                sess.close()
            except Exception:
                pass
            raise
        except Exception as exc:
            self.log("常开识别失败：%s" % exc)
            try:
                sess.close()
            except Exception:
                pass
            return
        try:
            sess.close()
        except Exception:
            pass
        text = (text or "").strip()
        if not text:
            return
        text = await self._postprocess(text)
        if not text:
            return
        await self._inject_recognized_text(text)

    async def _always_on_cancel(self) -> None:
        """取消常开：丢弃未识别片段并停止 worker。"""
        self._voice_always_on = False
        queue = self._voice_queue
        worker = self._voice_worker
        self._voice_queue = None
        self._voice_worker = None
        try:
            self._voice_segmenter.reset()
        except Exception:
            pass
        if queue is not None:
            while True:
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
        if worker is not None and not worker.done():
            worker.cancel()
            try:
                await worker
            except (asyncio.CancelledError, Exception):
                pass
        self.log("语音常开已取消")

    async def _asr_cancel(self) -> None:
        if self._asr_lock is None:
            return
        async with self._asr_lock:
            sess = self._asr
            self._asr = None
            live = self._live
            self._live = None
        if live is not None and live.has_committed:
            try:
                ok = await asyncio.get_running_loop().run_in_executor(
                    None, live.rollback)
            except Exception:
                ok = False
            self.log("已撤回实时上屏文字" if ok else "撤回实时上屏文字失败")
        elif live is not None:
            live.deactivate()
        if sess is not None:
            try:
                sess.cancel()
                sess.close()
            except Exception:
                pass
            self.log("语音识别已取消")
