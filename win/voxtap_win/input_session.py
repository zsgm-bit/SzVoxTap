# -*- coding: utf-8 -*-
"""每设备输入会话：模式互斥、弱网暂停、重复包去重。

电脑端同时连多台手机时，不能用一个全局开关决定「谁的输入生效」；这里给每台
设备一个会话对象，运行时按 device_id 取用。指针类事件（move / wheel /
gesture）受模式和弱网状态约束，按键 / 宏 / 文字不受影响。
"""
from __future__ import annotations

import time
from collections import deque
from enum import Enum

RESUME_COOLDOWN_SEC = 10.0
_SEQ_CACHE_SIZE = 512
_POINTER_KINDS = frozenset(("move", "wheel", "gesture"))


class InputMode(str, Enum):
    TOUCHPAD = "touchpad"
    AIRMOUSE = "airmouse"
    OFF = "off"


class LinkQuality(str, Enum):
    GOOD = "good"
    WEAK = "weak"
    SEVERE = "severe"
    # 恢复确认中：指标已正常但须连续确认后才允许切回 good。
    # 与手机端 link_quality.dart 的 recovering 对齐——禁止橙/红直接跳灰。
    RECOVERING = "recovering"


def _parse_mode(value) -> InputMode:
    if isinstance(value, InputMode):
        return value
    try:
        return InputMode(str(value or "").strip().lower())
    except ValueError:
        # 未知模式一律关闭指针，避免误注入
        return InputMode.OFF


def _parse_quality(value) -> LinkQuality:
    if isinstance(value, LinkQuality):
        return value
    text = str(value or "").strip().lower()
    aliases = {"bad": LinkQuality.SEVERE, "poor": LinkQuality.WEAK,
               "ok": LinkQuality.GOOD, "fine": LinkQuality.GOOD,
               "recovering": LinkQuality.RECOVERING,
               "恢复中": LinkQuality.RECOVERING}
    if text in aliases:
        return aliases[text]
    try:
        return LinkQuality(text)
    except ValueError:
        return LinkQuality.GOOD


class InputSession:
    """一台设备的一份输入会话状态。"""

    def __init__(self, device_id: str) -> None:
        self.device_id = str(device_id)
        # 手机尚未上报 input.mode 时沿用旧行为：普通触控板事件照常生效
        self.mode = InputMode.TOUCHPAD
        self.link_quality = LinkQuality.GOOD
        self.link_reason = ""
        self.pointer_paused = False
        self.pause_reason = ""
        self.resume_cooldown_until = 0.0
        self.last_seen = 0.0
        # 分层 Tooltip 用的链路指标（手机上报，仅展示不参与判定）
        self.rtt_ms = 0
        self.jitter_ms = 0
        self.loss_pct = 0
        self.recover_progress = 0.0
        self.recover_text = ""
        self.profile = "meeting"
        self.released: list[str] = []
        self.stats = {"seen": 0, "accepted": 0, "rejected": 0,
                      "duplicate": 0, "late": 0, "resync": 0}
        self.last_reject_reason = ""
        self._seq_order: deque = deque(maxlen=_SEQ_CACHE_SIZE)
        self._seq_cache: set = set()
        # 弱网缓存校验：手机 move 帧带 ps（帧序号）与 ax/ay（累计位移快照）。
        # 电脑端只按“快照差值”自检，丢包不重传、缺口不回放——用下一帧的
        # 累计值直接把基线对齐过去，光标不会补跳一段。
        self._last_ptr_seq = 0
        self._acc_x = 0
        self._acc_y = 0

    # -------------------------------------------------- 状态更新
    def touch(self) -> None:
        self.last_seen = time.monotonic()

    def update_mode(self, mode) -> InputMode:
        self.mode = _parse_mode(mode)
        self.touch()
        return self.mode

    def update_link(self, quality, reason: str = "") -> LinkQuality:
        self.link_quality = _parse_quality(quality)
        self.link_reason = str(reason or "")
        # 严重弱网（或手机明确上报严重卡顿）自动停掉指针，按键仍然可用
        if self.link_quality is LinkQuality.SEVERE:
            self.pause_pointer(self.link_reason or "link severe")
        self.touch()
        return self.link_quality

    def pause_pointer(self, reason: str = "") -> None:
        # 重复 pause 不刷新冷却起点（与手机端 InputModeController 一致），
        # 否则弱网期间反复上报会把 10 秒冷却无限往后推。
        if not self.pointer_paused:
            self.resume_cooldown_until = time.monotonic() + RESUME_COOLDOWN_SEC
        self.pointer_paused = True
        self.pause_reason = str(reason or "")
        self.touch()

    def resume_pointer(self, force: bool = False) -> bool:
        """恢复指针；默认需等 10 秒冷却，force=True 可立即恢复。"""
        self.touch()
        if not self.pointer_paused:
            return True
        if not force and time.monotonic() < self.resume_cooldown_until:
            return False
        self.pointer_paused = False
        self.pause_reason = ""
        self.resume_cooldown_until = 0.0
        return True

    # -------------------------------------------------- 事件过滤
    def _remember_seq(self, seq) -> bool:
        """新序号返回 True；重复序号返回 False。"""
        if seq is None:
            return True
        try:
            if seq in self._seq_cache:
                return False
            self._seq_cache.add(seq)
            self._seq_order.append(seq)
            if len(self._seq_order) > _SEQ_CACHE_SIZE:
                old = self._seq_order.popleft()
                self._seq_cache.discard(old)
        except TypeError:  # 序号不可哈希时不参与去重
            pass
        return True

    def _reject(self, reason: str) -> bool:
        self.stats["rejected"] += 1
        self.last_reject_reason = reason
        return False

    def _check_move_snapshot(self, ev: dict) -> bool:
        """累计快照校验：迟到帧丢弃；缺口帧对齐基线但不回放历史位移。

        手机每个 move 帧带 `ps`（递增帧号）和 `ax/ay`（会话累计位移）。
        - ps <= 上次接受的帧号：迟到/乱序 → 丢弃（防止旧增量反向拉扯光标）；
        - ax/ay 与本地累计值不一致：说明中间有帧丢了。此时把本地基线直接
          对齐到手机的累计值（`resync`），**只注入本帧增量，不补发丢的帧**——
          回放会让光标突然跳一段，这正是要避免的弱网手感问题。
        - 旧客户端没有这些字段：跳过校验，行为完全不变。
        """
        ps = ev.get("ps")
        ax = ev.get("ax")
        ay = ev.get("ay")
        if ps is None or ax is None or ay is None:
            return True
        try:
            ps = int(ps)
            ax = int(ax)
            ay = int(ay)
        except (TypeError, ValueError):
            return True
        if ps <= self._last_ptr_seq:
            self.stats["late"] += 1
            return self._reject("late_pointer")
        # 手机 ax 是“加上本帧 dx 之后”的累计值；本地基线加上本帧增量
        # 才是应期望的累计值。两者相等 = 无丢包；不等 = 中间有帧丢了。
        expect_x = self._acc_x + int(ev.get("dx", 0) or 0)
        expect_y = self._acc_y + int(ev.get("dy", 0) or 0)
        # 首帧（含重连/恢复归零后的第一帧）只建立基线，不算缺口。
        if self._last_ptr_seq and (ax != expect_x or ay != expect_y):
            # 存在缺口：把基线直接对齐到手机累计值，不回放历史位移。
            self.stats["resync"] += 1
        self._last_ptr_seq = ps
        self._acc_x = ax
        self._acc_y = ay
        return True

    def reset_pointer_frame(self) -> None:
        """手机重连/恢复计数归零时调用，避免下一帧被误判为迟到。"""
        self._last_ptr_seq = 0
        self._acc_x = 0
        self._acc_y = 0

    def should_accept(self, ev: dict, seq) -> bool:
        """判断一条 INPUT 事件是否应注入；同时更新计数与 last_seen。"""
        self.touch()
        self.stats["seen"] += 1
        if not isinstance(ev, dict):
            return self._reject("bad_event")
        if not self._remember_seq(seq):
            self.stats["duplicate"] += 1
            return self._reject("duplicate_seq")

        kind = str(ev.get("k") or "")
        if kind in _POINTER_KINDS:
            if self.mode is InputMode.OFF:
                return self._reject("mode_off")
            declared = ev.get("m")
            if declared is not None and str(declared) != self.mode.value:
                return self._reject("mode_mismatch")
            if self.pointer_paused:
                return self._reject("pointer_paused")
            if kind == "move" and not self._check_move_snapshot(ev):
                return False

        self.stats["accepted"] += 1
        self.last_reject_reason = ""
        return True

    # -------------------------------------------------- 只读摘要
    @property
    def event_count(self) -> int:
        return self.stats["seen"]

    @property
    def accepted_count(self) -> int:
        return self.stats["accepted"]

    @property
    def rejected_count(self) -> int:
        return self.stats["rejected"]

    @property
    def duplicate_count(self) -> int:
        return self.stats["duplicate"]

    def summary(self) -> dict:
        return {
            "mode": self.mode.value,
            "quality": self.link_quality.value,
            "pointer_paused": self.pointer_paused,
            "late": self.stats["late"],
            "resync": self.stats["resync"],
            # 分层 Tooltip 指标（仅展示）
            "rtt": self.rtt_ms,
            "jitter": self.jitter_ms,
            "loss": self.loss_pct,
            "recover_progress": round(self.recover_progress, 2),
            "recover_text": self.recover_text,
            "profile": self.profile,
            "released": list(self.released),
        }
