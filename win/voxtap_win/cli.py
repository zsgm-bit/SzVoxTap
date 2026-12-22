# -*- coding: utf-8 -*-
"""szVoxTap Windows 端命令行原型。

用法示例：
    python -m voxtap_win.cli --check-engine
    python -m voxtap_win.cli --list
    python -m voxtap_win.cli --connect szVoxTap --engine doubao_api
    python -m voxtap_win.cli --wav samples/speech16k.wav --no-inject --verbose
    python -m voxtap_win.cli --list-engines
    python -m voxtap_win.cli --check-engine --engine custom:eng_12345678
"""
from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
import time
import wave
from pathlib import Path

from . import __version__
from .asr import ENGINE_SPECS, AsrSession
from .engine_config import ENGINE_TYPES
from .platform import get_adapter
from .opus_dec import FRAME_BYTES, OpusDecoder
from .postproc import PUNCT_MODES, PostProc
from .protocol import Packet, PacketType

LOG_T0 = time.monotonic()


def log(message: str) -> None:
    print("[%7.3fs] %s" % (time.monotonic() - LOG_T0, message), flush=True)


BUILTIN_LABELS = {
    "doubao_api": "豆包 API",
    "wetype": "微信",
    "qwen": "通义千问",
    "baidu": "百度",
    "ifly": "讯飞",
}


def list_engines() -> int:
    """列出内置与自定义引擎：名称 / id / 类型。"""
    from . import engine_config

    print("内置引擎（GUI「语音 → 语音引擎 → 管理」可编辑 / 恢复默认）：")
    for name, cfg in engine_config.load_builtin_configs().items():
        label = BUILTIN_LABELS.get(name, name)
        print("  %-14s id=%-12s type=%s" % (
            label, name, cfg.get("protocol") or "-"))
    print("自定义引擎（engines.json，可新增 / 删除）：")
    engines = engine_config.load_engines()
    if not engines:
        print("  （无，可用 --engine-add NAME --engine-type TYPE 新增）")
    for cfg in engines:
        print("  %-14s id=%-12s type=%s" % (
            cfg.get("name") or "未命名", cfg.get("id") or "",
            cfg.get("type") or ""))
    print("使用：--engine <内置名|custom:<id>|auto>")
    return 0


def _find_opus_readonly() -> tuple[bool, str]:
    """只读定位 libopus：不加载 DLL、不联网。"""
    from .opus_dec import find_opus_dll
    from .paths import bundle_root

    try:
        return True, find_opus_dll()
    except Exception:
        pass
    # 源码树根目录也有一份 opus.dll（打包后这里通常不存在）
    names = ("opus.dll", "libopus.dylib", "libopus.so", "libopus.so.0")
    for base in (bundle_root().parent, Path(__file__).resolve().parent.parent.parent):
        for name in names:
            candidate = base / name
            if candidate.is_file():
                return True, str(candidate)
    return False, ""


def _print_check(item: str, ok: bool, detail: str) -> None:
    print("[%s] %s：%s" % ("OK" if ok else "缺失", item, detail))


def check_engine(args) -> int:
    """只读自检：按 asr.create_engine 的决策路径报告最终后端。"""
    from . import asr, engine_config
    from .paths import UPSTREAM_APP, config_dir, data_dir

    print("=== 语音引擎自检（只读：不联网、不加载 DLL）===")
    print("[信息] 运行数据目录：%s" % data_dir())
    problems: list[str] = []
    cfg_dir = config_dir()
    _print_check("配置目录", cfg_dir.is_dir(),
                 "%s%s" % (cfg_dir, "" if cfg_dir.is_dir() else "（不存在，使用默认配置）"))
    store_path = engine_config._config_path()
    _print_check("engines.json", store_path.is_file(),
                 "%s%s" % (store_path, "" if store_path.is_file() else "（未创建）"))

    upstream_ok = asr.upstream_available()
    _print_check("上游目录", upstream_ok,
                 "%s（%s）" % (UPSTREAM_APP,
                              "已找到 api_common.py" if upstream_ok else "缺少 api_common.py"))

    builtins = engine_config.load_builtin_configs()
    default_cfg = builtins.get("doubao_api") or {}
    _print_check("内置凭据(doubao_api)",
                 bool(default_cfg.get("app_id")) and bool(default_cfg.get("app_key")),
                 "AppID=%s，AppKey=%s（不打印密钥内容）" % (
                     "已配置" if default_cfg.get("app_id") else "未配置",
                     "已配置" if default_cfg.get("app_key") else "未配置"))
    edited = [name for name, cfg in builtins.items()
              if cfg != engine_config.normalize_builtin_config(name, None)]
    print("[信息] 内置引擎配置：%d 个已编辑（%s）" % (
        len(edited), "、".join(edited) if edited else "无"))
    custom = engine_config.load_engines()
    print("[信息] 自定义引擎配置：%d 个" % len(custom))

    opus_ok, opus_path = _find_opus_readonly()
    _print_check("libopus", opus_ok,
                 opus_path if opus_ok else "未找到（可设置 VOX_OPUS_DLL 指向动态库）")
    if not opus_ok:
        problems.append("缺少 libopus：手机端 Opus 音频无法解码")

    # 与 asr.create_engine 相同的决策顺序：环境变量 → auto → custom → 内置 → 兜底
    env_engine = os.environ.get("VOX_ASR_ENGINE_MODULE", "").strip()
    name = str(args.engine or "").strip() or "doubao_api"
    if not env_engine:
        name = asr.normalize_engine_name(name)
    if env_engine:
        print("[信息] 环境变量注入：VOX_ASR_ENGINE_MODULE=%s（CLI 不导入验证）" % env_engine)
        print("最终后端：环境变量注入模块 %s" % env_engine)
    else:
        if name == "auto":
            try:
                resolved = asr.resolve_auto_engine()
                print("[信息] auto 解析：%s → %s" % (name, resolved))
                name = resolved
            except asr.AsrError as exc:
                problems.append(str(exc))
                name = ""
        if name.startswith("custom:"):
            eid = name.split(":", 1)[1].strip()
            cfg = engine_config.find_engine(eid) if eid else None
            if cfg is None:
                problems.append("自定义引擎不存在：%s" % (eid or "<空>"))
            else:
                err = engine_config.validate_engine(cfg)
                if err:
                    problems.append("自定义引擎「%s」配置无效：%s" % (
                        cfg.get("name") or eid, err))
                else:
                    typ = cfg.get("type") or ""
                    cmd = str(cfg.get("command") or "").strip()
                    local = (typ == "local" or
                             (typ == "mcp" and cfg.get("mcp_transport") == "stdio"))
                    if local:
                        exe = engine_config.split_command(cmd)[0] if cmd else ""
                        found = bool(exe) and (Path(exe).is_file() or shutil.which(exe))
                        _print_check("本地命令", found, exe or "未填写 command")
                        if not found:
                            problems.append("找不到可执行程序：%s" % (exe or "未填写 command"))
                    print("最终后端：自定义引擎 %s（id=%s，type=%s）%s" % (
                        cfg.get("name") or eid, eid, typ,
                        "" if local else " — 仅检查配置，未联网探测"))
        elif name in engine_config.BUILTIN_DEFAULTS:
            cfg = engine_config.load_builtin_config(name)
            protocol = cfg.get("protocol") or "doubao_cloud"
            err = engine_config.validate_builtin_config(cfg)
            if err:
                problems.append("内置引擎「%s」配置无效：%s" % (name, err))
            elif protocol in ("openai", "http"):
                print("最终后端：内置引擎 %s → asr_backends（%s，仅检查配置）" % (
                    name, protocol))
            elif upstream_ok:
                module_name, class_name = asr.ENGINE_SPECS.get(
                    name, ("<未知模块>", "<未知类>"))
                print("最终后端：内置引擎 %s → 上游 %s.%s" % (
                    name, module_name, class_name))
            elif os.environ.get("VOX_ASR_URL", "").strip():
                print("最终后端：内置引擎 %s → 内置 HttpStreamEngine（VOX_ASR_URL）" % name)
            else:
                problems.append("默认引擎 %s 需要上游组件或 VOX_ASR_URL。%s"
                                % (name, asr.ENGINE_HINT))
        elif name:
            if upstream_ok and name in asr.ENGINE_SPECS:
                print("最终后端：%s → 上游 %s" % (name, asr.ENGINE_SPECS[name][0]))
            elif os.environ.get("VOX_ASR_URL", "").strip():
                print("最终后端：%s → 内置 HttpStreamEngine（VOX_ASR_URL）" % name)
            else:
                problems.append("未知引擎 %r；可选内置名 / custom:<id> / auto。%s"
                                % (name, asr.ENGINE_HINT))

    if problems:
        print("自检结果：未就绪")
        for problem in problems:
            print("  - %s" % problem)
        return 1
    print("自检结果：就绪（--engine %s）" % args.engine)
    return 0


def test_engine_cli(args) -> int:
    """连通性 / 字段检查：可能联网；退出码 0=通过，1=失败。"""
    from . import asr, engine_config

    name = str(args.engine or "").strip() or "doubao_api"
    name = asr.normalize_engine_name(name)
    if os.environ.get("VOX_ASR_ENGINE_MODULE", "").strip():
        print("引擎由 VOX_ASR_ENGINE_MODULE 注入，CLI 无法直接测试，请在 GUI 中测试。")
        return 1
    if name == "auto":
        try:
            name = asr.normalize_engine_name(asr.resolve_auto_engine())
        except asr.AsrError as exc:
            print("无法测试 auto 引擎：%s" % exc)
            return 1

    builtin = name in engine_config.BUILTIN_DEFAULTS
    if name.startswith("custom:"):
        eid = name.split(":", 1)[1].strip()
        cfg = engine_config.find_engine(eid) if eid else None
        if cfg is None:
            print("找不到自定义引擎：%s（用 --list-engines 查看）" % eid)
            return 1
        cfg = engine_config.normalize_engine(cfg)
        label = "自定义引擎「%s」" % (cfg.get("name") or eid)
    elif builtin:
        cfg = engine_config.load_builtin_config(name)
        label = "内置引擎「%s」" % name
    else:
        print("未知引擎：%s（用 --list-engines 查看可选值）" % name)
        return 1

    ok, msg = (engine_config.test_builtin_config(cfg) if builtin
               else engine_config.test_engine(cfg))
    print("%s测试：%s" % (label, "通过" if ok else "失败"))
    print(msg)
    return 0 if ok else 1


def engine_crud(args) -> int:
    """自定义引擎的新增 / 编辑 / 删除；不触碰 BLE 或手机。"""
    from . import engine_config

    if args.engine_delete is not None:
        if not engine_config.delete_engine(args.engine_delete):
            print("删除失败：找不到自定义引擎 id=%s（用 --list-engines 查看）"
                  % args.engine_delete)
            return 1
        print("已删除自定义引擎：id=%s" % args.engine_delete)
        return 0

    if args.engine_add is not None:
        if not args.engine_type:
            print("新增失败：需要 --engine-type（%s）" % ", ".join(
                key for _label, key in ENGINE_TYPES))
            return 1
        data = {"name": args.engine_add, "type": args.engine_type}
        action = "已新增"
    elif args.engine_edit is not None:
        existing = engine_config.find_engine(args.engine_edit)
        if existing is None:
            print("编辑失败：找不到自定义引擎 id=%s（用 --list-engines 查看）"
                  % args.engine_edit)
            return 1
        data = dict(existing)
        data["id"] = args.engine_edit
        action = "已更新"
    else:
        return 1

    # 只覆盖显式传入的字段，未传字段保留原值
    for attr in ("url", "token", "model", "command"):
        value = getattr(args, attr)
        if value is not None:
            data[attr] = value
    if args.args is not None:
        data["args"] = engine_config.split_command(args.args)

    cfg = engine_config.normalize_engine(data)
    err = engine_config.validate_engine(cfg)
    if err:
        print("%s失败：%s" % (action, err))
        return 1
    try:
        saved = engine_config.upsert_engine(cfg)
    except Exception as exc:
        print("%s失败：%s" % (action, exc))
        return 1
    print("%s自定义引擎：%s（id=%s，type=%s）" % (
        action, saved.get("name") or "未命名", saved["id"], saved["type"]))
    return 0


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
            log("手机端切到模式 %s（模式 4 音频流由电脑端识别）" % body.get("mode"))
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="voxtap-win",
                                     description="szVoxTap Windows 伴侣（CLI 原型）")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--list", action="store_true", help="扫描附近的 szVoxTap")
    parser.add_argument("--connect", dest="connect", action="store_true",
                        help="连接手机并进入语音管道")
    parser.add_argument("--name", default="SzVoxTap", help="蓝牙广播名前缀（默认 SzVoxTap）")
    parser.add_argument("--address", help="直接指定 BLE 地址，跳过扫描")
    parser.add_argument("--engine", default="doubao_api",
                        help="识别引擎：内置名 / custom:<id> / auto（默认 doubao_api）")
    parser.add_argument("--list-engines", action="store_true",
                        help="列出内置与自定义引擎（名称 / id / 类型）")
    parser.add_argument("--check-engine", action="store_true",
                        help="只读检查引擎环境与配置并打印最终后端（不联网、不加载 DLL）")
    parser.add_argument("--test-engine", action="store_true",
                        help="检查当前引擎的连通性 / 字段（可能联网）")
    crud = parser.add_mutually_exclusive_group()
    crud.add_argument("--engine-add", metavar="NAME", help="新增自定义引擎（需 --engine-type）")
    crud.add_argument("--engine-edit", metavar="ID",
                      help="更新自定义引擎（只覆盖显式传入的字段）")
    crud.add_argument("--engine-delete", metavar="ID", help="删除自定义引擎")
    parser.add_argument("--engine-type", choices=[key for _label, key in ENGINE_TYPES],
                        help="自定义引擎类型（openai / http / mcp / local）")
    parser.add_argument("--url", help="引擎服务地址")
    parser.add_argument("--token", help="引擎 Token（不会打印到日志）")
    parser.add_argument("--model", help="引擎模型名")
    parser.add_argument("--command", help="本地 / MCP stdio 引擎命令")
    parser.add_argument("--args", help="引擎命令参数（空格分隔，{audio} 代表 WAV 路径）")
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
    # 引擎管理 / 自检在入口处处理完直接返回：不连接 BLE、不等待手机
    if args.list_engines:
        return list_engines()
    if args.check_engine:
        return check_engine(args)
    if args.test_engine:
        return test_engine_cli(args)
    if (args.engine_add is not None or args.engine_edit is not None
            or args.engine_delete is not None):
        return engine_crud(args)
    if args.hotwords is None:
        candidate = Path.cwd() / "hotwords.txt"
        args.hotwords = candidate if candidate.is_file() else None
    try:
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
