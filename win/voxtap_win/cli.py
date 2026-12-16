# -*- coding: utf-8 -*-
"""szVoxTap Windows 端命令行原型。

用法示例：
    python -m voxtap_win.cli --check-engine
    python -m voxtap_win.cli --list
    python -m voxtap_win.cli --connect szVoxTap --engine doubao_api
    python -m voxtap_win.cli --wav samples/speech16k.wav --no-inject --verbose
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
import wave
from pathlib import Path

from . import __version__
from .asr import ENGINE_SPECS, AsrSession
from .platform import get_adapter
from .opus_dec import FRAME_BYTES, OpusDecoder
from .postproc import PUNCT_MODES, PostProc
from .protocol import Packet, PacketType

LOG_T0 = time.monotonic()


def log(message: str) -> None:
    print("[%7.3fs] %s" % (time.monotonic() - LOG_T0, message), flush=True)


class Pipeline:
    """把 BLE 包翻译成「识别 → 整理 → 注入」。"""

    def __init__(self, args, ble=None):
        self.args = args
        self.ble = ble
        self.adapter = get_adapter()
        self.decoder = OpusDecoder()
        self.post = PostProc(args.hotwords, args.punctuation)
        self.session: AsrSession | None = None
        self.last_seq: int | None = None
        self.stats = {"frames": 0, "gaps": 0, "bytes": 0}

    # ---- 录音生命周期 ---------------------------------------------
    def start_recording(self) -> bool:
        if self.session is not None:
            log("已在录音，忽略 rec_start")
            return True
        self.session = AsrSession(self.args.engine, self.args.verbose, self._on_partial)
        try:
            self.session.open()
        except Exception as exc:
            log("识别引擎启动失败：%s" % exc)
            log("请先运行 --check-engine 定位缺失项（上游代码 / opus.dll / 凭据）")
            self.session = None
            return False
        self.stats = {"frames": 0, "gaps": 0, "bytes": 0}
        log("开始接收音频（engine=%s）" % self.args.engine)
        return True

    def _on_partial(self, text: str) -> None:
        if self.args.quiet_partial:
            return
        print("\r  > %s" % text[:120], end="", flush=True)

    def stop_recording(self) -> None:
        if self.session is None:
            return
        session = self.session
        self.session = None
        print("", flush=True)
        text = session.finish()
        metrics = session.metrics()
        session.close()
        if text:
            self.deliver(text, metrics)
        else:
            log("没有识别到文字 metrics=%s" % metrics)

    def deliver(self, text: str, metrics: dict | None = None) -> None:
        final = self.post.apply(text)
        if self.args.smart:
            kind, organized = self.post.organize(final)
            log("智能整理：%s" % kind)
            if kind == "rewrite" and organized:
                final = organized
        log("最终文本：%s" % final)
        if metrics:
            log("指标：%s" % metrics)
        if self.args.no_inject:
            return
        ok, method = self.adapter.inject_text(final)
        log("注入：%s（%s）" % ("成功" if ok else "失败", method))

    # ---- 包分发 ---------------------------------------------------
    def handle(self, packet: Packet) -> None:
        kind = packet.type
        if kind == PacketType.AUDIO_OPUS:
            self._account_seq(packet.seq)
            pcm = self.decoder.decode(packet.payload)
            self.stats["frames"] += 1
            self.stats["bytes"] += len(pcm)
            if self.session is not None:
                self.session.push(pcm)
        elif kind == PacketType.AUDIO_PCM:
            self._account_seq(packet.seq)
            self.stats["frames"] += 1
            self.stats["bytes"] += len(packet.payload)
            if self.session is not None:
                self.session.push(packet.payload)
        elif kind == PacketType.CTRL:
            self._handle_ctrl(packet)
        elif kind == PacketType.TEXT:
            self.deliver(packet.text())
        elif kind == PacketType.MACRO:
            self._handle_macro(packet.text())
        elif kind == PacketType.ACK:
            if self.args.verbose:
                log("ACK %s" % packet.json())

    def _handle_ctrl(self, packet: Packet) -> None:
        try:
            body = packet.json()
        except ValueError:
            log("CTRL 包不是合法 JSON：%r" % packet.payload[:80])
            return
        cmd = body.get("cmd")
        if self.args.verbose:
            log("CTRL %s" % body)
        if cmd == "rec_start":
            self.start_recording()
        elif cmd == "rec_stop":
            self.stop_recording()
        elif cmd == "cancel":
            if self.session is not None:
                self.session.cancel()
                self.session.close()
                self.session = None
                log("本次录音已取消")
        elif cmd == "set_mode" and self.args.verbose:
            log("手机端切到模式 %s（一期只处理模式 3 音频流）" % body.get("mode"))
        self._ack(packet.seq)

    def _handle_macro(self, name: str) -> None:
        if self.args.pointer != "gatt":
            log("MACRO %s（HID 模式下由手机直接发送按键）" % name)
            return
        ok = self.adapter.send_macro(name)
        log("MACRO %s → 电脑注入%s" % (name, "成功" if ok else "失败"))

    def _ack(self, seq: int) -> None:
        if self.ble is None or seq == 0:
            return
        from .protocol import pack_ack

        try:
            asyncio.get_running_loop().create_task(
                self.ble.send_bytes(pack_ack(seq)))
        except RuntimeError:
            pass

    def _account_seq(self, seq: int) -> None:
        if self.last_seq is not None and seq != (self.last_seq + 1) & 0xFFFF:
            self.stats["gaps"] += 1
        self.last_seq = seq

    def close(self) -> None:
        if self.session is not None:
            self.session.cancel()
            self.session.close()
            self.session = None
        self.decoder.close()


def play_wav(path: Path, pipeline: Pipeline, loop: bool = False) -> None:
    """离线回放 16k/单声道/16bit wav，验证引擎链路（不需要手机）。"""
    with wave.open(str(path), "rb") as wav:
        if wav.getframerate() != 16000 or wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise SystemExit("wav 需为 16kHz 单声道 16bit：%s" % path)
        pcm = wav.readframes(wav.getnframes())
    log("载入 %s：%.2fs 音频" % (path.name, len(pcm) / 32000.0))
    if not pipeline.start_recording():
        raise SystemExit(2)
    t0 = time.perf_counter()
    frames = 0
    for offset in range(0, len(pcm), FRAME_BYTES):
        pipeline.handle(Packet(PacketType.AUDIO_PCM, frames & 0xFFFF, pcm[offset:offset + FRAME_BYTES]))
        frames += 1
        delay = t0 + frames * 0.02 - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
    pipeline.stop_recording()


async def run_ble(args) -> None:
    """legacy BLE GATT 路径：直接复用 BleClient，帧格式与 v2 统一为 VX。"""
    from .ble_client import BleClient

    if args.list:
        ble = BleClient(device_name_prefix=args.name)
        hits = await ble.scan(8.0)
        if not hits:
            log("没有扫描到设备（手机端需打开广播，广播名 SzVoxTap-XXXX）")
            return
        for hit in hits:
            print("%-16s %s  rssi=%d" % (hit.name, hit.address, hit.rssi))
        return

    pipeline = Pipeline(args)
    ble = BleClient(on_packet=pipeline.handle, device_name_prefix=args.name)
    pipeline.ble = ble
    info = await ble.connect(args.address or None, timeout=8.0)
    log("BLE 已连接 %s (%s) mtu=%d" % (info.name, info.address, info.mtu))
    log("等待手机端开始说话…（Ctrl+C 退出）")
    try:
        while ble.connected:
            await asyncio.sleep(0.2)
    except asyncio.CancelledError:
        pass
    finally:
        pipeline.close()
        await ble.disconnect()


def list_engines() -> int:
    """列出 --engine 可以填的值（内置 + engines.json 里的自定义引擎）。"""
    from . import engine_config
    from .paths import config_dir

    print("可用引擎（--engine 取值），配置目录：%s" % config_dir())
    for key in sorted(ENGINE_SPECS):
        print("  %-18s 内置   %s.py" % (key, ENGINE_SPECS[key][0]))
    try:
        customs = engine_config.load_engines()
    except Exception as exc:
        print("  [提示] 读取自定义引擎失败：%s" % exc)
        customs = []
    if not customs:
        print("  (无自定义引擎；可在 GUI「语音 → 编辑引擎」新增，或写 engines.json)")
    for cfg in customs:
        print("  custom:%-11s %s（类型 %s）"
              % (cfg.get("id", ""), cfg.get("name", ""), cfg.get("type", "")))
    print("  另可用 VOX_ASR_ENGINE_MODULE=module:factory 注入自定义引擎")
    return 0


def check_engine(engine: str) -> int:
    """只读自检：按 create_engine() 的决策路径逐项核对，不联网、不加载 DLL。"""
    import os

    from . import engine_config
    from .asr import upstream_available
    from .opus_dec import OpusError, find_opus_dll
    from .paths import UPSTREAM_APP, config_dir

    print("引擎自检（只读）  engine=%s" % engine)
    print("  配置目录 : %s" % config_dir())
    print("  上游目录 : %s" % UPSTREAM_APP)
    issues: list[str] = []

    injected = os.environ.get("VOX_ASR_ENGINE_MODULE", "").strip()
    if injected:
        print("  决策路径 : VOX_ASR_ENGINE_MODULE 注入 → %s" % injected)
        print("结论：注入模式不校验第三方模块，以 --wav 实测为准")
        return 0

    upstream = upstream_available()
    print("  [%s]   上游 DoubaoVoiceIME：%s"
          % ("OK" if upstream else "提示",
             "已安装" if upstream else "未安装（可用内置/自定义引擎替代）"))

    # libopus：Pipeline 构造即创建 OpusDecoder，缺库会让 --wav 直接失败
    try:
        print("  [OK]     libopus : %s" % find_opus_dll())
    except OpusError as exc:
        print("  [缺失]   libopus：%s" % exc)
        issues.append("缺 libopus（VOX_OPUS_DLL 指定，或安装系统库）")

    if engine.startswith("custom:"):
        eid = engine.split(":", 1)[1]
        cfg = engine_config.find_engine(eid)
        if cfg is None:
            print("  [错误]   custom 引擎 %s 不存在（engines.json 中无此 id）" % eid)
            issues.append("custom 引擎不存在")
        else:
            print("  [OK]     custom 引擎 %s（%s / 类型 %s）"
                  % (eid, cfg.get("name", ""), cfg.get("type", "")))
            err = engine_config.validate_engine(cfg)
            if err:
                print("  [错误]   配置无效：%s" % err)
                issues.append(err)
        print("  决策路径 : custom:<id> → asr_backends.create_custom_engine（不依赖上游）")
    else:
        builtin = (engine_config.load_builtin_config(engine)
                   if engine in engine_config.BUILTIN_DEFAULTS else {})
        protocol = str(builtin.get("protocol") or "doubao_cloud")
        print("  内置配置 : protocol=%s url=%s"
              % (protocol, builtin.get("url") or "<默认/空>"))
        if protocol in ("openai", "http"):
            print("  决策路径 : 跨平台 asr_backends（不依赖上游代码）")
            if not builtin.get("url"):
                print("  [错误]   标准 API / HTTP 协议未填 url")
                issues.append("未填 url")
        elif upstream:
            if engine not in ENGINE_SPECS:
                print("  [错误]   未知引擎 %r；可选：%s"
                      % (engine, ", ".join(sorted(ENGINE_SPECS))))
                issues.append("未知引擎")
            else:
                module_name, class_name = ENGINE_SPECS[engine]
                if (UPSTREAM_APP / (module_name + ".py")).is_file():
                    print("  [OK]     %s.py -> %s" % (module_name, class_name))
                else:
                    print("  [缺失]   %s.py" % module_name)
                    issues.append("缺 %s.py" % module_name)
            print("  决策路径 : 上游 DoubaoVoiceIME（doubao_cloud）")
            cfg_file = {"doubao_api": "doubao_api.json", "qwen": "qwen.json",
                        "baidu": "baidu.json", "wetype": "wetype.json"}.get(engine)
            if cfg_file:
                if (UPSTREAM_APP / cfg_file).is_file():
                    print("  [OK]     %s（凭据/设备信息）" % cfg_file)
                else:
                    print("  [提示]   缺 %s：上游首次会尝试联网注册设备" % cfg_file)
        else:
            print("  决策路径 : 上游未安装 + doubao_cloud")
            if os.environ.get("VOX_ASR_URL", "").strip():
                print("  [OK]     VOX_ASR_URL 已设 → 内置 HttpStreamEngine 兜底")
            else:
                print("  [错误]   未设 VOX_ASR_URL，且上游未安装；create_engine 会抛 AsrError")
                print("           解法：装上游 app/，或在 GUI「语音 → 编辑引擎」把协议")
                print("           改成标准 API（OpenAI 兼容）/ HTTP 流式并填服务地址")
                issues.append("无可用引擎后端")

    if issues:
        print("结论：未就绪 —— %s" % "；".join(issues))
        print("      详情见 docs/语音输入可复刻SOP_v20261216121907.md §1.4")
        return 1
    print("结论：配置路径就绪，可执行 --wav 离线验收（真实连通性用 --test-engine）")
    return 0


def test_engine_cmd(engine: str) -> int:
    """对当前引擎做一次真实/轻量连通性检查（会联网）。"""
    from . import engine_config

    if engine.startswith("custom:"):
        cfg = engine_config.find_engine(engine.split(":", 1)[1])
        if cfg is None:
            print("自定义引擎不存在：%s" % engine)
            return 1
        ok, msg = engine_config.test_engine(cfg)
    else:
        cfg = engine_config.load_builtin_config(engine)
        ok, msg = engine_config.test_builtin_config(cfg)
    print("测试连接（engine=%s）：%s" % (engine, msg))
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="voxtap-win",
                                     description="szVoxTap Windows 伴侣（CLI 原型）")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--list", action="store_true", help="扫描附近的 szVoxTap")
    parser.add_argument("--connect", dest="connect", action="store_true",
                        help="连接手机并进入语音管道")
    parser.add_argument("--name", default="SzVoxTap", help="蓝牙广播名前缀（默认 SzVoxTap）")
    parser.add_argument("--address", help="直接指定 BLE 地址，跳过扫描")
    parser.add_argument("--list-engines", action="store_true",
                        help="列出可用引擎（内置 + engines.json 自定义）")
    parser.add_argument("--check-engine", action="store_true",
                        help="只读自检引擎依赖是否就绪（不联网、不加载 DLL）")
    parser.add_argument("--test-engine", action="store_true",
                        help="对 --engine 做连通性检查（标准 API/HTTP 会联网；"
                             "豆包云端仅字段校验）")
    parser.add_argument("--engine", default="doubao_api",
                        help="识别引擎（默认 doubao_api；内置 %s，或 custom:<id>）"
                             % ", ".join(sorted(ENGINE_SPECS)))
    parser.add_argument("--wav", type=Path, help="离线回放 wav（16k 单声道 16bit）")
    parser.add_argument("--no-inject", action="store_true", help="只识别，不注入")
    parser.add_argument("--smart", action="store_true", help="识别后做豆包智能整理")
    parser.add_argument("--punctuation", default="keep_all", choices=PUNCT_MODES)
    parser.add_argument("--hotwords", type=Path, help="热词文件（默认 ./hotwords.txt）")
    parser.add_argument("--pointer", default="hid", choices=("hid", "gatt"),
                        help="hid=手机端 HID 发键鼠；gatt=电脑端 SendInput 兜底")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--quiet-partial", action="store_true", help="不打印中间结果")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.hotwords is None:
        candidate = Path.cwd() / "hotwords.txt"
        args.hotwords = candidate if candidate.is_file() else None
    try:
        if args.list_engines:
            return list_engines()
        if args.test_engine:
            return test_engine_cmd(args.engine)
        if args.check_engine:
            return check_engine(args.engine)
        if args.wav:
            pipeline = Pipeline(args)
            try:
                play_wav(args.wav, pipeline)
            finally:
                pipeline.close()
            return 0
        if args.list or args.connect:
            asyncio.run(run_ble(args))
            return 0
    except KeyboardInterrupt:
        log("已退出")
        return 0
    except Exception as exc:
        log("错误：%s" % exc)
        return 1
    build_parser().print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
