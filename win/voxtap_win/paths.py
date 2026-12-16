# -*- coding: utf-8 -*-
"""资源定位：源码运行与 PyInstaller 打包后共用同一套路径。

打包后 `Path(__file__)` 指向的是解包出来的临时目录（onefile）或 `_internal`，
各模块自己拼 `parents[1] / "third_party"` 就会全部落空。这里统一算一次根目录：
- 打包：`sys._MEIPASS`（onedir 时等于 exe 所在目录）
- 源码：`win/`（包目录的上一级）

datas 在 spec 里按同样的相对路径铺（`third_party/…`、`voxtap_win/assets/…`），
所以两种运行方式下推导结果一致。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "szVoxTap"


def config_dir() -> Path:
    """用户配置目录：Windows 兼容旧路径，macOS/Linux 走 platformdirs。

    - `VOXTAP_CONFIG_DIR`：直接指定目录（便于测试与便携部署）。
    - `APPDATA`：保留旧行为与现有单测的隔离方式，三平台均生效。
    - 否则 Windows 用 `%APPDATA%\\szVoxTap`，macOS 用
      `~/Library/Application Support/szVoxTap`，Linux 用 XDG 配置目录。
    """
    override = os.environ.get("VOXTAP_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata).expanduser() / APP_NAME
    try:
        from platformdirs import user_config_dir
        return Path(user_config_dir(
            APP_NAME, appauthor=False, roaming=(sys.platform == "win32")))
    except ImportError:  # pragma: no cover - requirements 已声明 platformdirs
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / APP_NAME
        if sys.platform == "win32":
            return Path.home() / "AppData" / "Roaming" / APP_NAME
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        return Path(base) / APP_NAME


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_root() -> Path:
    """资源根目录。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def package_asset(name: str) -> Path:
    """包内资源（图标等）。"""
    return bundle_root() / "voxtap_win" / "assets" / name


# 上游 DoubaoVoiceIME 的 app/ 目录（识别引擎与 opus.dll 都在里面）
UPSTREAM_APP = bundle_root() / "third_party" / "DoubaoVoiceIME" / "app"
