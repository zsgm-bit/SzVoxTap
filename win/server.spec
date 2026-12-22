# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：跨平台后端 + Web 控制台（macOS 本轮产物）。

在 win/ 目录下执行：
    VOX_BUILD_TAG=20261215160000 pyinstaller --noconfirm --clean server.spec

产出 onedir：dist/szvoxap-server_v<version>_<tag>/szvoxap-server_v<version>_<tag>
（版本号来自 voxtap_win.__version__，见 voxtap_win/packaging.py），
浏览器访问 http://127.0.0.1:5007 即可。macOS 首次运行需授予辅助功能与麦克风权限。
"""
import os
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.getcwd())
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from voxtap_win import __version__ as APP_VERSION  # noqa: E402
from voxtap_win.packaging import server_stem  # noqa: E402

TAG = os.environ.get("VOX_BUILD_TAG", "").strip()
NAME = server_stem(APP_VERSION, TAG)


def _tree(src_dir, dest_dir, skip_dirs=(), skip_names=()):
    """把目录拍平成 (文件, 目标目录)，跳过 __pycache__ 与 .pyc 及运行时数据。"""
    out = []
    if not os.path.isdir(src_dir):
        return out
    for base, dirs, files in os.walk(src_dir):
        dirs[:] = [d for d in dirs if d != "__pycache__" and d not in skip_dirs]
        for fn in files:
            if fn.endswith(".pyc") or fn in skip_names:
                continue
            full = os.path.join(base, fn)
            rel = os.path.relpath(base, src_dir)
            target = dest_dir if rel == "." else os.path.join(dest_dir, rel)
            out.append((full, target.replace("\\", "/")))
    return out


datas = []
datas += _tree(os.path.join(ROOT, "voxtap_win", "assets"),
               "voxtap_win/assets")
datas += _tree(os.path.join(ROOT, "webui"), "webui")
datas += _tree(os.path.join(ROOT, "third_party", "DoubaoVoiceIME", "app"),
               "third_party/DoubaoVoiceIME/app",
               skip_dirs=("logs",),
               skip_names=("config.json", "hotwords.txt", "qwen.json",
                           "wetype.json", "baidu.json", "doubao_api.json",
                           "doubao_local.json"))
# 本地 SDK 打包态按 <_MEIPASS>/dll 找 DLL（见 app/voice_ime.py _bundled_dll_dir）
datas += _tree(os.path.join(ROOT, "third_party", "DoubaoVoiceIME", "app", "dll"),
               "dll")

hiddenimports = (
    collect_submodules("qrcode")
    + collect_submodules("voxtap_win.platform")
    + ["platformdirs"]
)

excludes = [
    "tkinter", "unittest", "pydoc_data", "test",
    "numpy", "pandas", "matplotlib", "scipy", "PIL",
    "PyQt5",
]

a = Analysis(
    [os.path.join(ROOT, "launch_server.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name=NAME,
)
