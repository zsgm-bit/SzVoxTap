# -*- coding: utf-8 -*-
"""电脑端可复用运行时：TCP Server + 输入注入 + 语音识别。

CLI（python -m voxtap_win）与图形界面（python -m voxtap_win.gui）共用这一份逻辑，
差异只在于事件回调：CLI 打到控制台，GUI 打到窗口。
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from typing import Callable, Optional

from .asr import AsrSession, set_logger as set_asr_logger
from .inject import (center_cursor, cursor_snapshot, inject_text, move_cursor,
                     mouse_button, scroll_wheel, send_macro)
from .keymap import get_keymap
from .opus_dec import OpusDecoder
from .protocol import PacketType, StreamParser, pack
from .tcp_server import TcpServer

AUDIO_TYPES = (PacketType.AUDIO_OPUS, PacketType.AUDIO_PCM)


# ---------------------------------------------------------------- USB 通道
def find_adb() -> Optional[str]:
    import os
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
    ]
    for base in bases:
        if not base:
            continue
        p = os.path.join(base, "platform-tools", exe)
        if os.path.exists(p):
            return p
    return None


def setup_usb_channel(port: int, token: str = "") -> Optional[str]:
    """adb reverse：把电脑端口映射到手机 127.0.0.1，返回 USB 连接码。"""
    import subprocess

    adb = find_adb()
    if not adb:
        return None
    try:
        out = subprocess.run([adb, "devices"], capture_output=True, timeout=8)
        lines = out.stdout.decode("utf-8", "replace").splitlines()[1:]
        if not any(line.strip().endswith("device") for line in lines):
            return None
        rv = subprocess.run([adb, "reverse", f"tcp:{port}", f"tcp:{port}"],
                            capture_output=True, timeout=8)
        if rv.returncode != 0:
            return None
        return (f"szvoxtap://connect?host=127.0.0.1&port={port}"
                f"&uuid=szvoxtap-lan-2026&mode=usb&token={token}")
    except Exception:
        return None


def _parse_pkt(pkt: bytes):
    pkts = StreamParser().feed(pkt)
    return pkts[0] if pkts else None


# ---------------------------------------------------------------- 运行时
class ServerRuntime:
    """一个可启动/停止的电脑端服务实例。"""

    def __init__(self, port: int = 5005, engine: str = "doubao_api",
                 inject: bool = True, bind_all: bool = False):
        self.port = port
        self.engine = engine
        self.inject = inject
        self.bind_all = bind_all

        # 事件回调（GUI / CLI 注入）
        self.on_log: Optional[Callable[[str], None]] = None
        self.on_status: Optional[Callable[[dict], None]] = None
        self.on_stats: Optional[Callable[[dict], None]] = None
        self.on_partial: Optional[Callable[[str], None]] = None
        self.on_text: Optional[Callable[[str, bool, str], None]] = None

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
        self._stats = {"packets": 0, "audio_bytes": 0, "input": 0}
        self._asr: Optional[AsrSession] = None
        self._asr_lock: Optional[asyncio.Lock] = None
        self._decoder = OpusDecoder()
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._ready = threading.Event()
        self._last_status = None
        self._last_writer = None
        # device_id -> 接入时间：多设备接入/重连时用来判断「要不要重新下发配置」
        self._known_devices: dict[str, float] = {}
        self._last_device_id = ""
        # 光标位置回传任务（手机开飞鼠时启动，15Hz）
        self._cursor_task: Optional[asyncio.Task] = None

    # -------------------------------------------------- 工具
    def log(self, message: str) -> None:
        if self.on_log:
            try:
                self.on_log(message)
            except Exception:
                pass

    def _emit_status(self) -> None:
        if not self.on_status:
            return
        snap = {
            "listening": self.listening,
            "connected": self.connected,
            "peer": self.peer,
            "port": self.port,
            "engine": self.engine,
            "usb": bool(self.usb_code),
            "pair_pin": self.pair_pin,
            # 媒体面是否已打通（有设备在走 UDP）
            "udp": bool(self.udp_port and self._server is not None
                        and any(c.has_udp for c in self._server.clients)),
            "devices": (self._server.devices if self._server is not None
                        else []),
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

    async def serve(self) -> None:
        """在当前事件循环里跑服务（CLI 用 await，GUI 用线程）。"""
        self._loop = asyncio.get_running_loop()
        self._asr_lock = asyncio.Lock()
        set_asr_logger(self.log)

        server = TcpServer(
            port=self.port, bind_all=self.bind_all,
            on_event=self._on_server_event,
        )
        server._on_packet = self._on_packet
        info = await server.start()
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
        self.usb_code = setup_usb_channel(info.port, self.token) or ""
        if self.usb_code:
            self.log("USB 通道已建立（adb reverse）")
        self._emit_status()
        self._ready.set()

        stats_task = asyncio.create_task(self._tick())
        try:
            await server.run_forever()
        except asyncio.CancelledError:
            pass
        finally:
            self.listening = False
            self.connected = False
            self._stop_cursor_watch()
            stats_task.cancel()
            await server.stop()
            self._emit_status()
            self._ready.set()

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
        if self._server is not None:
            now = bool(self._server.connected)
            # 有新设备接入就给这一台下发它自己的配置（多设备各一份参数）。
            # 用 device_id 集合判断，而不是「writer 变了」——后者在多设备下
            # 会把 A 的连接当成「变化」，给所有人重发一遍。
            seen = {}
            for c in self._server.clients:
                seen[c.device_id] = (c.connected_at, c.name)
                if c.device_id not in self._known_devices:
                    self._known_devices[c.device_id] = c.connected_at
                    self.log("设备接入：%s" % c.label)
                    await self._push_airmouse(c.device_id)
                elif self._known_devices[c.device_id] != c.connected_at:
                    # 同一台设备重连：更新记录并重新下发参数
                    self._known_devices[c.device_id] = c.connected_at
                    await self._push_airmouse(c.device_id)
            gone = [d for d in self._known_devices if d not in seen]
            for d in gone:
                self._known_devices.pop(d, None)
                self.log("设备离开：%s" % d[:8])
            if now != self.connected:
                self.connected = now
                if not now:
                    self._stop_cursor_watch()
                self._emit_status()
                self.log("手机已连接" if now else "手机已断开")
            self._last_device_id = (self._server._last_device_id or "")
            self.peer = ", ".join(
                "%s(%s)" % (c.label, c.peer) for c in self._server.clients)
        self._emit_stats()
        # 每秒补一次状态：UDP 打通、设备名变化这类事件没有专门的触发点，
        # 靠这里兜底（_emit_status 内部按快照比对，没变不会打扰界面）。
        self._emit_status()

    # -------------------------------------------------- 飞鼠参数下发
    async def _push_airmouse(self, device_id: str | None = None) -> None:
        """手机连上后把电脑端配置的飞鼠参数推过去。

        手机端 TcpClient 的读循环把收到的字节当「文本控制命令」处理，
        所以这里发裸 JSON（不是 VX 二进制包），且每条后面必须带 \\n——
        光标回传是 15Hz，多个 JSON 会被 TCP 合并进一次 read，手机端按行切分。
        """
        if self._server is None:
            return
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

        # 告诉手机哪些按键配了「双击」——只有这些键才启用 250ms 双击窗口
        try:
            doubles = get_keymap().double_buttons()
        except Exception:
            doubles = []
        await self._send_ctrl({"cmd": "keymap", "double": doubles}, device_id)
        self.log("参数已下发" if ok else "参数下发失败")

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
            ok = center_cursor()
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
        snap = cursor_snapshot()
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
        from .touchpad import load_config, to_phone

        ids = ([device_id] if device_id else
               [c.device_id for c in self._server.clients])
        ok = False
        for did in ids:
            payload = {"cmd": "touchpad", "cfg": to_phone(load_config(did))}
            if await self._send_ctrl(payload, did):
                ok = True
        return ok

    def stop(self) -> None:
        """停服务（可从任意线程调用）。"""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._shutdown()))

    async def _shutdown(self) -> None:
        if self._asr is not None:
            try:
                self._asr.cancel()
                self._asr.close()
            except Exception:
                pass
            self._asr = None
        if self._server is not None:
            await self._server.stop()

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
            elif cmd == "ping":
                # 原样把 t 打回去，手机端用差值算 RTT（底栏「延迟 xx ms」）
                asyncio.ensure_future(
                    self._send_ctrl({"cmd": "pong", "t": ctrl.get("t")},
                                    device_id))
            elif cmd in ("start", "rec_start", "start_recording", "begin"):
                asyncio.ensure_future(self._asr_start())
            elif cmd in ("end", "stop", "rec_stop", "stop_recording", "finish"):
                asyncio.ensure_future(self._asr_finish_and_inject())
            elif cmd in ("cancel", "rec_cancel"):
                asyncio.ensure_future(self._asr_cancel())

        elif ptype in AUDIO_TYPES:
            if self._asr is None:
                asyncio.ensure_future(self._asr_start())
            pcm = payload
            if ptype == PacketType.AUDIO_OPUS:
                pcm = self._decoder.decode(payload)
                self._stats["audio_bytes"] += len(pcm)
            else:
                self._stats["audio_bytes"] += len(payload)
            if self._asr is not None:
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
                ok, how = inject_text(text)
            except Exception as exc:
                self.log("文字注入异常: %r" % exc)
                ok, how = False, "error"
            self.log("文字注入%s：%s" % ("成功" if ok else "失败", text))
            self._emit_text(text, ok, how)

        elif ptype == PacketType.INPUT:
            try:
                ev = parsed.json()
            except Exception:
                return
            k = ev.get("k") or ""
            self._stats["input"] = self._stats.get("input", 0) + 1
            logging.getLogger("voxtap.input").info("INPUT %s", ev)
            # 鼠标移动/滚轮量太大，只在调试级别输出；按键类事件留在 INFO 便于排查
            if k not in ("move", "wheel"):
                logging.getLogger(__name__).info("INPUT %s", ev)
            try:
                if k == "move":
                    move_cursor(int(ev.get("dx", 0)), int(ev.get("dy", 0)))
                elif k == "wheel":
                    scroll_wheel(int(ev.get("n", 0)))
                elif k == "button":
                    mouse_button(str(ev.get("b", "left")), bool(ev.get("d", False)))
                elif k == "macro":
                    get_keymap().send(str(ev.get("m", "")))
            except Exception as exc:
                self.log("input apply error: %r" % exc)

    def _emit_text(self, text: str, ok: bool, how: str) -> None:
        if self.on_text:
            try:
                self.on_text(text, ok, how)
            except Exception:
                pass

    # -------------------------------------------------- ASR
    async def _asr_start(self) -> None:
        if self._asr_lock is None:
            return
        async with self._asr_lock:
            if self._asr is not None:
                try:
                    self._asr.cancel()
                    self._asr.close()
                except Exception:
                    pass
            asr = AsrSession(engine_name=self.engine, verbose=False,
                             on_partial=self._emit_partial)
            try:
                asr.open()
                self._asr = asr
                self.log("语音识别会话已启动（%s）" % self.engine)
            except Exception as exc:
                self._asr = None
                self.log("语音识别启动失败：%s" % exc)

    def _emit_partial(self, text: str) -> None:
        if self.on_partial:
            try:
                self.on_partial(text)
            except Exception:
                pass

    async def _asr_finish_and_inject(self) -> None:
        if self._asr_lock is None:
            return
        async with self._asr_lock:
            sess = self._asr
            self._asr = None
        if sess is None:
            return
        loop = asyncio.get_running_loop()
        text = await loop.run_in_executor(None, sess.finish, 20.0)
        try:
            sess.close()
        except Exception:
            pass
        text = (text or "").strip()
        if not text:
            self.log("识别结果为空")
            return

        # 联动 OpenMexia：开启后先把这句话交给米家；识别成设备指令就不再打字
        if self.openmexia_voice:
            from .openmexia import get_openmexia
            ok_mi, res = await loop.run_in_executor(None, get_openmexia().say, text)
            if ok_mi:
                self.log("米家已执行：%s" % text)
                self._emit_text(text, True, "openmexia")
                return
            self.log("米家未执行（%s），按普通文字注入" % (res,))

        ok, how = await loop.run_in_executor(None, inject_text, text) \
            if self.inject else (True, "disabled")
        self.log("识别：%s" % text)
        self._emit_text(text, ok, how)

    async def _asr_cancel(self) -> None:
        if self._asr_lock is None:
            return
        async with self._asr_lock:
            if self._asr is not None:
                try:
                    self._asr.cancel()
                    self._asr.close()
                except Exception:
                    pass
                self._asr = None
                self.log("语音识别已取消")
