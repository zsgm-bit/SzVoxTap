# -*- coding: utf-8 -*-
"""触控板语义手势 → 当前平台动作。

手机端只做手势识别并发送语义动作（mission_control / space_left / zoom_in…），
这里按电脑实际系统翻译成快捷键，避免把 Win32 VK 或 macOS keycode 泄漏到协议。

MAC/WIN 模式在手机端用于蓝牙 HID 回退时的快捷键选择；TCP 链路下由电脑端按
实际操作系统翻译，手机模式与实际系统不一致也不会发错平台的键码。
"""
from __future__ import annotations

from .platform.base import PlatformAdapter

ACTIONS = frozenset({
    "mission_control",
    "show_desktop",
    "space_left",
    "space_right",
    "launchpad",
    "lookup",
    "zoom_in",
    "zoom_out",
    "rotate_left",
    "rotate_right",
    "volumeup",
    "volumedown",
})


def normalize_mode(mode: object, adapter: PlatformAdapter | None = None) -> str:
    value = str(mode or "").strip().lower()
    if value in ("mac", "macos", "darwin"):
        return "mac"
    if value in ("win", "windows"):
        return "win"
    if adapter is not None and adapter.name == "macos":
        return "mac"
    return "win"


def perform(adapter: PlatformAdapter, action: str, mode: str | None = None) -> bool:
    """执行一个语义手势；未知动作或平台不支持返回 False。"""
    name = (action or "").strip().lower()
    if name not in ACTIONS:
        return False
    try:
        return bool(adapter.send_shortcut(name))
    except Exception:
        return False
