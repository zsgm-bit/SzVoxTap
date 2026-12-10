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
from .protocol import PacketType, StreamParser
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

    async def serve(self) -> None:
        """在当前事件循环里跑服务（CLI 用 await，GUI 用线程）。"""
        self._loop = asyncio.get_running_loop()
        self._asr_lock = asyncio.Lock()
        set_asr_logger(self.log)

        server = TcpServer(
            port=self.port, bind_all=self.bind_all,
            on_event=lambda ev: self.log(
                "拒绝未授权连接：%s" % ev.get("peer", "?"))
            if ev.get("state") == "auth_rejected" else None,
        )
        server._on_packet = self._on_packet
        info = await server.start()
        self._server = server
        self.listening = True
        self.connection_code = info.connection_code
        self.pair_url = info.pair_url or ""
        self.token = info.token
        self.pair_pin = info.pair_pin

        self.log("TCP Server 监听 %s:%d（随机 token 鉴权已开启）"
                 % (info.host, info.port))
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
            # 换了一条新 socket 就重新下发一次参数（重连可能快于 1s 心跳）
            writer = getattr(self._server, "_writer", None)
            if writer is not None and writer is not self._last_writer:
                self._last_writer = writer
                await self._push_airmouse()
            if now != self.connected:
                self.connected = now
                if not now:
                    self._stop_cursor_watch()
                self._emit_status()
                self.log("手机已连接" if now else "手机已断开")
        self._emit_stats()

    # -------------------------------------------------- 飞鼠参数下发
    async def _push_airmouse(self) -> None:
        """手机连上后把电脑端配置的飞鼠参数推过去。

        手机端 TcpClient 的读循环把收到的字节当「文本控制命令」处理，
        所以这里发裸 JSON（不是 VX 二进制包），且每条后面必须带 \\n——
        光标回传是 15Hz，多个 JSON 会被 TCP 合并进一次 read，手机端按行切分。
        """
        if self._server is None:
            return
        from .airmouse import load_config, to_phone
        from .keymap import get_keymap

        payload = {"cmd": "airmouse", "cfg": to_phone(load_config())}
        ok = await self._send_ctrl(payload)

        # 告诉手机哪些按键配了「双击」——只有这些键才启用 250ms 双击窗口
        try:
            doubles = get_keymap().double_buttons()
        except Exception:
            doubles = []
        await self._send_ctrl({"cmd": "keymap", "double": doubles})
        self.log("参数已下发" if ok else "参数下发失败")

    async def _send_ctrl(self, obj: dict) -> bool:
        """向手机发一行 JSON（行尾 \\n，手机端按行切分）。"""
        if self._server is None:
            return False
        data = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
        return await self._server.send(data.encode("utf-8"))

    # -------------------------------------------------- 光标位置回传
    # 飞鼠是相对映射：陀螺增量累积成光标位置，电脑端不知道光标在哪，
    # 手机端就无法「重定位 / 回中 / 判断卡边」。这里按需以 15Hz 回传坐标。
    def _on_cursor(self, ctrl: dict) -> None:
        if not self.inject:
            return
        if ctrl.get("set") == "center":
            ok = center_cursor()
            self.log("光标已回中" if ok else "光标回中失败（可能被前台程序锁定）")
            asyncio.ensure_future(self._push_cursor())
            return
        if ctrl.get("watch"):
            self._start_cursor_watch()
        elif "watch" in ctrl:
            self._stop_cursor_watch()
        else:
            asyncio.ensure_future(self._push_cursor())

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

    async def _push_cursor(self) -> None:
        if self._server is None or not self._server.connected:
            return
        snap = cursor_snapshot()
        if not snap:
            return
        await self._send_ctrl({"cmd": "cursor", **snap})

    def push_airmouse_now(self) -> None:
        """GUI 改完参数后调用（任意线程安全），连着手机会立即生效。"""
        loop = self._loop
        if loop is None or loop.is_closed() or not self.connected:
            return
        try:
            asyncio.run_coroutine_threadsafe(self._push_airmouse(), loop)
        except Exception:
            pass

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
    def _on_packet(self, pkt: bytes) -> None:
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
                self._on_cursor(ctrl)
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
