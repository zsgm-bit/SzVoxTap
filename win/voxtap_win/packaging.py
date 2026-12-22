# -*- coding: utf-8 -*-
"""打包命名规则：电脑端产物文件名必须带语义版本号。

硬规则（用户 2026-12-22 要求）：App 与电脑端打包产物必须带版本号，
版本号只认 `voxtap_win.__version__`（与界面显示的 v<version> 一致），
不允许再用纯时间戳冒充版本号；构建时间戳只作为可选后缀区分同版本多次构建。

命名约定：
    Windows exe / onedir : szVoxTap_v<version>_<tag>.exe（无 tag 时 szVoxTap_v<version>.exe）
    便携版目录 / zip     : szVoxTap_v<version>_<tag>_portable.zip（沿用 exe 主干）
    macOS 后端 bundle    : szvoxap-server_v<version>_<tag>
"""
from __future__ import annotations

from . import __version__


def _norm(version: str = "", tag: str = "") -> tuple[str, str]:
    ver = (version or __version__).strip().lstrip("vV")
    if not ver:
        raise ValueError("缺少版本号：voxtap_win.__version__ 为空")
    return ver, (tag or "").strip()


def package_stem(version: str = "", tag: str = "") -> str:
    """Windows 主程序文件名主干（不含扩展名）。"""
    ver, tg = _norm(version, tag)
    return f"szVoxTap_v{ver}_{tg}" if tg else f"szVoxTap_v{ver}"


def server_stem(version: str = "", tag: str = "") -> str:
    """跨平台后端（macOS server bundle）文件名主干。"""
    ver, tg = _norm(version, tag)
    return f"szvoxap-server_v{ver}_{tg}" if tg else f"szvoxap-server_v{ver}"


def portable_stem(exe_stem: str) -> str:
    """便携版目录 / zip 文件名主干：沿用 exe 主干，保证版本号不丢。"""
    stem = (exe_stem or "").strip()
    if "_v" not in stem:
        raise ValueError(f"打包文件名缺少版本号: {stem!r}")
    return stem + "_portable"
