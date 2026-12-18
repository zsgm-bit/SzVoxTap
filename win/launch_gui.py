# -*- coding: utf-8 -*-
"""打包入口：只做一件事——把 GUI 拉起来。

为什么不让 PyInstaller 直接以 `voxtap_win/gui.py` 为入口：
PyInstaller 把入口脚本按 `__main__` 运行，此时 `__package__` 是 None，
`gui.py` 顶部的 `from .keymap import ...` 这类相对导入会抛
`ImportError: attempted relative import with no known parent package`。
源码下 `python -m voxtap_win.gui` 有包上下文所以看不出问题，打包后才暴露。

入口脚本必须放在包外、只用绝对导入。
"""
from __future__ import annotations

import multiprocessing
import os
import sys


def _selftest() -> int:
    """打包后自检：验证资源路径、opus.dll、上游引擎在冻结环境里可用。

    这几样在源码态永远正常，只有打包后才会因为 `_MEIPASS` 路径、动态 import
    或 dll 搜索路径出错。设 `VOX_SELFTEST=1` 运行 exe 即可检查，不用点界面。
    """
    from voxtap_win import paths

    ok = True
    root = paths.bundle_root()
    print("bundle_root:", root, file=sys.stderr)
    print("frozen:", paths.is_frozen(), file=sys.stderr)

    icon = paths.package_asset("app.png")
    print("icon exists:", icon.is_file(), icon, file=sys.stderr)
    ok &= icon.is_file()

    thumb = paths.package_asset("device-hero_v20261215093500.png")
    print("banner thumb:", thumb.is_file(), thumb, file=sys.stderr)
    ok &= thumb.is_file()

    print("upstream app:", paths.UPSTREAM_APP.is_dir(), paths.UPSTREAM_APP,
          file=sys.stderr)
    ok &= paths.UPSTREAM_APP.is_dir()

    from voxtap_win.opus_dec import OpusDecoder, find_opus_dll

    try:
        dll = find_opus_dll()
        dec = OpusDecoder()
        print("opus dll:", dll, "| decoder:", type(dec).__name__, file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print("opus FAILED:", exc, file=sys.stderr)
        ok = False

    try:
        from voxtap_win.asr import ensure_upstream

        ensure_upstream()
        import importlib

        for name in ("api_common", "api_doubao", "api_qwen", "api_baidu",
                     "api_ifly", "api_wetype", "voice_ime"):
            importlib.import_module(name)
        paths.redirect_upstream_data()
        print("data_dir:", paths.data_dir(), file=sys.stderr)
        print("upstream APP_DIR:", sys.modules["api_common"].APP_DIR,
              file=sys.stderr)
        print("upstream LOG_DIR:", sys.modules["voice_ime"].LOG_DIR,
              file=sys.stderr)
        print("upstream modules: import ok", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print("upstream FAILED:", exc, file=sys.stderr)
        ok = False

    print("SELFTEST", "PASS" if ok else "FAIL", file=sys.stderr)
    return 0 if ok else 1


def main() -> int:
    # 冻结后子进程会重新执行本入口（multiprocessing 在 Windows 下没有 fork），
    # 必须先 freeze_support，否则会再弹一个完整窗口。
    multiprocessing.freeze_support()
    # 上游引擎运行时数据统一收进 exe 同目录的 SzVoxTapData（含旧数据迁移）
    from voxtap_win import paths
    paths.redirect_upstream_data()
    if os.environ.get("VOX_SELFTEST"):
        return _selftest()
    from voxtap_win.gui import main as gui_main

    return gui_main()


if __name__ == "__main__":
    sys.exit(main())
