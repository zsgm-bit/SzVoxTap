# -*- coding: utf-8 -*-
"""跨平台后端入口：python -m voxtap_win.server

启动本地控制面（浏览器 UI）与手机链路服务，不依赖 PyQt5。
Windows 可继续用 python -m voxtap_win.gui（双前端过渡）。

环境变量：
    VOX_CONTROL_PORT  控制面端口，默认 5007
    VOX_CONTROL_HOST  控制面绑定地址，默认 127.0.0.1（仅限回环）
"""
from __future__ import annotations

from .control_api import main

if __name__ == "__main__":
    main()
