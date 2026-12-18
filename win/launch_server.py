# -*- coding: utf-8 -*-
"""跨平台后端打包入口：只启动控制面与手机链路，不依赖 PyQt5。"""
from __future__ import annotations

from voxtap_win import paths
from voxtap_win.server import main

if __name__ == "__main__":
    paths.redirect_upstream_data()
    main()
