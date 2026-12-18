"""
szVoxTap 电脑端伴生应用（v2 - 电脑 Server 反转方向）。

用法：
  # 默认：电脑当 TCP Server，等手机来连（显示连接码）
  python -m voxtap_win

  # 指定端口
  python -m voxtap_win --port 6000

  # 强制 BLE（旧模式，手机是 Server）
  python -m voxtap_win --ble

  # 仅在可信网络才显式放开 0.0.0.0（默认只绑主网卡 + 127.0.0.1）
  python -m voxtap_win --bind-all
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import time
from typing import Optional

from .protocol import StreamParser, PacketType

LOG = logging.getLogger("voxtap")


def _setup_logging(verbose: bool):
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s.%(msecs)03d [%(levelname)s] %(name)s: %(message)s",
    )


def _parse_pkt(pkt: bytes):
    parser = StreamParser()
    pkts = parser.feed(pkt)
    if pkts:
        return pkts[0]
    return None


def _find_adb():
    """兼容旧调用：实现统一放在 runtime 里，CLI 与 GUI 共用。"""
    from .runtime import find_adb
    return find_adb()


def _setup_usb_channel(port: int, token: str = ""):
    """USB 通道：adb reverse 把电脑端口映射到手机 127.0.0.1，返回 USB 连接码。"""
    from .runtime import setup_usb_channel
    return setup_usb_channel(port, token)


async def run_server(port: int, verbose: bool, bind_all: bool = False):
    """电脑当 TCP Server（反转方向）——等手机来连。"""
    from .tcp_server import TcpServer
    from .opus_dec import OpusDecoder
    from .asr import AsrSession, set_logger as set_asr_logger, FRAME_BYTES
    from .platform import get_adapter

    adapter = get_adapter()

    LOG.info("=" * 56)
    LOG.info("  szVoxTap 电脑端 Server 模式（默认）")
    LOG.info("=" * 56)

    server = TcpServer(port=port, bind_all=bind_all)
    decoder = OpusDecoder()
    set_asr_logger(lambda m: LOG.debug("asr: %s", m))

    stats = {"packets": 0, "audio_bytes": 0}
    asr: AsrSession | None = None  # 当前活跃的 ASR 会话
    asr_lock = asyncio.Lock()      # 保护 asr 状态机

    def on_pkt(pkt: bytes):
        nonlocal asr
        parsed = _parse_pkt(pkt)
        if parsed is None:
            return
        ptype = parsed.type
        payload = parsed.payload
        stats["packets"] += 1

        if ptype == PacketType.CTRL:
            ctrl = parsed.json()
            # 手机端发 {"cmd": "rec_start"} / {"cmd": "rec_stop"}，我们也认
            cmd = ctrl.get("cmd") or ctrl.get("ptt") or ctrl.get("action") or ""
            if cmd in ("start", "rec_start", "start_recording", "begin"):
                asyncio.create_task(_asr_start())
            elif cmd in ("end", "stop", "rec_stop", "stop_recording", "finish"):
                asyncio.create_task(_asr_finish_and_inject())
            elif cmd in ("cancel", "rec_cancel"):
                asyncio.create_task(_asr_cancel())

        elif ptype in (PacketType.AUDIO_OPUS, PacketType.AUDIO_PCM):
            # 音频帧：PCM 直接喂 / Opus 解码后喂
            if asr is None:
                # 手机没发 start 包就发音频了（兼容旧逻辑）
                asyncio.create_task(_asr_start())
            pcm = payload
            if ptype == PacketType.AUDIO_OPUS:
                pcm = decoder.decode(payload)
                stats["audio_bytes"] += len(pcm)
            else:
                stats["audio_bytes"] += len(payload)
            # 后台 asyncio 任务中 push（非阻塞，push 本身很快）
            if asr is not None:
                try:
                    asr.push(pcm)
                except Exception as exc:
                    LOG.warning("asr push error: %r", exc)

        elif ptype == PacketType.TEXT:
            text = payload.decode("utf-8", errors="replace")
            try:
                ok, how = adapter.inject_text(text)
                LOG.info("📝 文字注入 %s(%s): %s", "成功" if ok else "失败", how, text)
            except Exception as exc:
                LOG.warning("文字注入异常: %r", exc)

        elif ptype == PacketType.INPUT:
            # 鼠标/键盘事件（IP 直连 / USB 网络时替代蓝牙 HID）
            try:
                ev = parsed.json()
            except Exception:
                return
            k = ev.get("k") or ""
            if k not in ("move", "wheel"):
                LOG.info("INPUT %s", ev)
            try:
                if k == "move":
                    adapter.move_cursor(int(ev.get("dx", 0)), int(ev.get("dy", 0)))
                elif k == "wheel":
                    if "py" in ev or "px" in ev:
                        adapter.scroll_pixels(float(ev.get("px") or 0.0),
                                              float(ev.get("py") or 0.0))
                    n = int(ev.get("n", 0))
                    h = int(ev.get("h", 0))
                    if n:
                        adapter.scroll_wheel(n)
                    if h:
                        adapter.scroll_wheel(h, horizontal=True)
                elif k == "button":
                    adapter.mouse_button(str(ev.get("b", "left")), bool(ev.get("d", False)))
                elif k == "macro":
                    from .keymap import get_keymap
                    get_keymap().send(str(ev.get("m", "")))
            except Exception as exc:
                LOG.warning("input apply error: %r", exc)
            stats["input"] = stats.get("input", 0) + 1

    async def _asr_start():
        """启动新 ASR 会话；如果已有会话则先 finish 掉。"""
        nonlocal asr
        async with asr_lock:
            if asr is not None:
                try:
                    asr.cancel()
                    asr.close()
                except Exception:
                    pass
            asr = AsrSession(engine_name="doubao_api", verbose=True,
                             on_partial=lambda t: LOG.debug("partial: %s", t))
            try:
                asr.open()
                LOG.info("🎙️  ASR session started (doubao_api)")
            except Exception as exc:
                LOG.error("ASR start failed: %s", exc)
                asr = None

    async def _asr_finish_and_inject():
        """finish ASR 会话 + 拿文字 + 剪贴板注入。"""
        nonlocal asr
        async with asr_lock:
            sess = asr
            asr = None
        if sess is None:
            return
        # finish 可能几秒，放 executor 不阻塞 event loop
        loop = asyncio.get_running_loop()
        text = await loop.run_in_executor(None, sess.finish, 20.0)
        try:
            sess.close()
        except Exception:
            pass
        text = (text or "").strip()
        if not text:
            LOG.info("🔇 识别结果为空")
            return
        # 注入文字（也放 executor）
        ok, method = await loop.run_in_executor(None, adapter.inject_text, text)
        LOG.info("✅ 识别: [%s]  →  注入=%s(%s)", text[:60], ok, method)

    async def _asr_cancel():
        nonlocal asr
        async with asr_lock:
            if asr is not None:
                try:
                    asr.cancel()
                    asr.close()
                except Exception:
                    pass
                asr = None
                LOG.info("❌ ASR cancelled")

    server._on_packet = on_pkt

    info = await server.start()
    LOG.info("")
    LOG.info("📱 手机端操作：")
    LOG.info("   打开 szVoxTap App → 设置 → IP 直连 → 扫描二维码")
    LOG.info("   或手动粘贴下面的连接码")
    LOG.info("")
    LOG.info("🔗 连接码（局域网）: %s", info.connection_code)
    LOG.info("🔐 配对页 PIN（浏览器扫码需输入）: %s", info.pair_pin)
    LOG.info("")

    # USB 通道：若手机用数据线连着并开了 USB 调试，用 adb reverse 把 5005 映射到手机本地
    usb_code = _setup_usb_channel(info.port, info.token)
    if usb_code:
        LOG.info("🔌 连接码（USB 数据线，推荐）: %s", usb_code)
        LOG.info("")

    # 只在终端打印二维码，不保存 PNG
    # 有 USB 通道时二维码优先用 USB（不依赖 WiFi 同网段），否则用局域网/配对链接
    from .tcp_server import render_qr_terminal
    qr_content = usb_code or info.pair_url or info.connection_code
    qr_text = render_qr_terminal(qr_content)
    if qr_text and not qr_text.startswith("("):
        LOG.info("📷 终端二维码（%s）：", "USB 直连" if usb_code else "局域网")
        for line in qr_text.split("\n"):
            LOG.info("   %s", line)
        LOG.info("")
    else:
        LOG.warning("二维码渲染不可用（%s），请直接用上面的连接码字符串", qr_text)

    async def _print_stats():
        while True:
            await asyncio.sleep(2)
            if stats["packets"] > 0:
                bps = stats["audio_bytes"] / 2.0
                LOG.info("⟳ %d 包 / %.1f KB/s 音频", stats["packets"], bps / 1024)
                stats["packets"] = 0
                stats["audio_bytes"] = 0

    asyncio.create_task(_print_stats())

    try:
        await server.run_forever()
    except KeyboardInterrupt:
        pass
    finally:
        await server.stop()


async def run_ble():
    from .ble_client import BleClient
    from .opus_dec import OpusDecoder
    from .platform import get_adapter
    from .trackpad import normalize_mode, perform as perform_gesture

    LOG.info("=== BLE 模式（手机为外设，电脑主动连接）===")
    adapter = get_adapter()
    trackpad_mode = normalize_mode(None, adapter)
    client = BleClient()
    decoder = OpusDecoder()

    stats = {"packets": 0, "audio_bytes": 0}

    def on_pkt(pkt: bytes):
        nonlocal trackpad_mode
        parsed = _parse_pkt(pkt)
        if parsed is None:
            return
        ptype = parsed.type
        payload = parsed.payload
        stats["packets"] += 1
        if ptype == PacketType.AUDIO_OPUS:
            decoder.decode(payload)
        elif ptype == PacketType.AUDIO_PCM:
            stats["audio_bytes"] += len(payload)
        elif ptype == PacketType.TEXT:
            text = payload.decode("utf-8", errors="replace")
            try:
                ok, how = adapter.inject_text(text)
                LOG.info("TEXT 注入=%s(%s): %s", ok, how, text)
            except Exception as exc:
                LOG.warning("文字注入异常: %r", exc)
        elif ptype == PacketType.CTRL:
            try:
                ctrl = parsed.json()
            except Exception:
                return
            cmd = ctrl.get("cmd") or ""
            if cmd == "platform":
                mode = normalize_mode(ctrl.get("mode"), adapter)
                if mode != trackpad_mode:
                    trackpad_mode = mode
                    LOG.info("触控板模式切换：%s", mode)
            elif cmd == "ping":
                LOG.debug("BLE ping t=%s", ctrl.get("t"))
        elif ptype == PacketType.INPUT:
            try:
                ev = parsed.json()
            except Exception:
                return
            kind = ev.get("k") or ""
            try:
                if kind == "move":
                    adapter.move_cursor(int(ev.get("dx", 0)), int(ev.get("dy", 0)))
                elif kind == "wheel":
                    if "py" in ev or "px" in ev:
                        adapter.scroll_pixels(float(ev.get("px") or 0.0),
                                              float(ev.get("py") or 0.0))
                    n = int(ev.get("n", 0))
                    h = int(ev.get("h", 0))
                    if n:
                        adapter.scroll_wheel(n)
                    if h:
                        adapter.scroll_wheel(h, horizontal=True)
                elif kind == "button":
                    adapter.mouse_button(str(ev.get("b", "left")),
                                         bool(ev.get("d", False)))
                elif kind == "macro":
                    from .keymap import get_keymap
                    get_keymap().send(str(ev.get("m", "")))
                elif kind == "gesture":
                    perform_gesture(adapter, str(ev.get("g", "")).strip().lower(),
                                    trackpad_mode)
            except Exception as exc:
                LOG.warning("BLE 输入处理异常: %r", exc)
            if kind not in ("move", "wheel"):
                LOG.info("INPUT %s", ev)

    client._on_packet = on_pkt

    matches = await client.scan(timeout=8.0)
    if not matches:
        LOG.error("没扫到 szVoxTap 手机")
        return
    info = await client.connect(device=matches[0])
    LOG.info("BLE 已连接 %s mtu=%d", info.name, info.mtu)

    try:
        while True: await asyncio.sleep(60)
    except KeyboardInterrupt:
        pass
    finally:
        await client.disconnect()


def main():
    ap = argparse.ArgumentParser(description="szVoxTap 电脑端伴生应用")
    ap.add_argument("--ble", action="store_true", help="旧 BLE 模式（手机是 Server）")
    ap.add_argument("--port", type=int, default=5005, help="Server 模式监听端口")
    ap.add_argument("--bind-all", action="store_true",
                    help="显式监听 0.0.0.0（默认仅主网卡+回环；仅在可信网络使用）")
    ap.add_argument("-v", "--verbose", "--debug", dest="verbose",
                    action="store_true", help="Debug 模式：输出详细日志")
    args = ap.parse_args()
    _setup_logging(args.verbose)
    from .paths import redirect_upstream_data
    redirect_upstream_data()

    if args.ble:
        asyncio.run(run_ble())
    else:
        # 默认：电脑当 TCP Server，等手机来连
        asyncio.run(run_server(args.port, args.verbose, args.bind_all))


if __name__ == "__main__":
    main()
