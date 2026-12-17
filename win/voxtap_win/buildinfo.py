# -*- coding: utf-8 -*-
"""版本与构建时间展示。

语义版本来自 `voxtap_win.__version__`；构建时间戳（构建脚本写入的
VOX_BUILD_TAG）在打包后从随包附带的 `voxtap_win/build_info.json` 读取，
源码运行时读取环境变量。显示格式：`v0.6.0 (20261217113523)`。
"""
from __future__ import annotations

import json
import os

from . import __version__
from .paths import bundle_root, is_frozen

APP_VERSION = __version__


def build_tag() -> str:
    """当前构建时间戳；源码运行且未设置时返回空串。"""
    if is_frozen():
        path = bundle_root() / "voxtap_win" / "build_info.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return str(data.get("build_tag") or "").strip()
        except (OSError, ValueError, TypeError):
            return ""
    return os.environ.get("VOX_BUILD_TAG", "").strip()


def display_version() -> str:
    """用于界面/日志展示的版本文本。"""
    tag = build_tag()
    return "v%s (%s)" % (APP_VERSION, tag) if tag else "v%s" % APP_VERSION
