# -*- coding: utf-8 -*-
"""平台适配层：按当前操作系统选择输入/光标实现。

上层只 import 本包，不直接 import inject（Win32）或 Quartz：

    from .platform import get_adapter
    adapter = get_adapter()
    adapter.inject_text("...")

可用 VOXTAP_PLATFORM 环境变量强制指定（win/macos/linux），便于测试。
"""
from __future__ import annotations

import os
import sys
import threading

from .base import PlatformAdapter

_adapter: PlatformAdapter | None = None
_lock = threading.Lock()


def _default_name() -> str:
    forced = (os.environ.get("VOXTAP_PLATFORM") or "").strip().lower()
    if forced in ("win", "windows"):
        return "windows"
    if forced in ("mac", "macos", "darwin"):
        return "macos"
    if forced in ("linux",):
        return "linux"
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def _build(name: str) -> PlatformAdapter:
    if name == "windows":
        from .windows import WindowsAdapter
        return WindowsAdapter()
    if name == "macos":
        from .macos import MacOSAdapter
        return MacOSAdapter()
    from .linux import LinuxAdapter
    return LinuxAdapter()


def get_adapter(refresh: bool = False) -> PlatformAdapter:
    """返回进程级单例适配器。refresh=True 用于测试切换平台。"""
    global _adapter
    with _lock:
        if _adapter is None or refresh:
            _adapter = _build(_default_name())
        return _adapter


__all__ = ["PlatformAdapter", "get_adapter"]
