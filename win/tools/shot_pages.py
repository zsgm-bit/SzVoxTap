# -*- coding: utf-8 -*-
"""把四个页面按「整页不裁切」方式各截一张图，用于和 HTML 原型逐像素比对。

用法（仓库根目录 win/ 下）：
    py -3.14 tools/shot_pages.py 输出目录 [窗口宽 窗口高]

和 gui._schedule_screenshots 的区别：那个截的是窗口视口（980×690，长页面会被
裁掉），这里直接把窗口拉高，保证「设备」页能一次看到横幅到通用设置全貌。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PyQt5.QtWidgets import QApplication

from voxtap_win import gui


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "shots")
    wide = int(sys.argv[2]) if len(sys.argv) > 2 else 980
    tall = int(sys.argv[3]) if len(sys.argv) > 3 else 1500
    out.mkdir(parents=True, exist_ok=True)
    # 复用 MainWindow 里的「截图模式」判断：不自动启服务，免得抢 5005 端口
    os.environ.setdefault("VOX_UI_SHOT", str(out))

    app = QApplication.instance() or QApplication(sys.argv[:1])
    gui.set_app_user_model_id()
    app.setWindowIcon(gui.app_icon())
    app.setStyleSheet(gui.build_qss(gui.resolve_theme(gui.load_theme())))

    win = gui.MainWindow()
    win.setFixedSize(wide, tall)
    win.show()
    app.processEvents()

    for index, name in enumerate(
            ("device", "keys", "touch", "air", "voice", "settings", "log")):
        win._go_page(index)
        app.processEvents()
        win.grab().save(str(out / ("%s.png" % name)))
        if name == "settings":
            for key in win._settings_tab_keys[1:]:
                win._on_settings_tab(key)
                app.processEvents()
                win.grab().save(str(out / ("settings_%s.png" % key)))
            win._on_settings_tab("general")
            app.processEvents()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
