# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（szVoxTap 电脑端）。

在 win/ 目录下执行：
    set VOX_BUILD_TAG=20261210132000
    .venv\\Scripts\\pyinstaller.exe --noconfirm --clean voxtap.spec

产物文件名必须带版本号（来自 voxtap_win.__version__，见 voxtap_win/packaging.py）：
默认产出 onedir（dist/szVoxTap_v<version>_<tag>/szVoxTap_v<version>_<tag>.exe，启动快）；
加 `set VOX_ONEFILE=1` 则产出单文件 dist/szVoxTap_v<version>_<tag>.exe（启动时解包，慢几秒）；
不设 VOX_BUILD_TAG 时为 dist/szVoxTap_v<version>.exe。

资源用 datas 铺在 `_MEIPASS` 下，相对结构与源码态 `win/` 保持一致：
    <root>/voxtap_win/assets/app.png
    <root>/third_party/DoubaoVoiceIME/app/*
这样 voxtap_win/paths.py 一套推导在两种运行方式下都成立。
"""
import ast
import importlib.util
import json
import os
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.getcwd())
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
# 版本号唯一来源：voxtap_win.__version__；NAME 必须带 _v<version>，不允许纯时间戳
from voxtap_win import __version__ as APP_VERSION  # noqa: E402
from voxtap_win.packaging import package_stem  # noqa: E402

TAG = os.environ.get("VOX_BUILD_TAG", "").strip()
NAME = package_stem(APP_VERSION, TAG)
ONEFILE = os.environ.get("VOX_ONEFILE", "0") == "1"


def _tree(src_dir, dest_dir, skip_dirs=(), skip_names=()):
    """把目录拍平成 (文件, 目标目录) 列表，跳过 __pycache__ 与 .pyc。

    直接用 datas 目录会把 3.13 编译出来的 .pyc 一并塞进去：换解释器版本后
    那些 pyc 失效，PyInstaller 还会报「模块版本不匹配」的噪音。
    skip_names/skip_dirs 用于排除上游运行时生成的数据（设备标识、配置、日志）——
    这些属于用户机器，不能打进发布包。
    """
    out = []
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
# 包内资源整目录带上：图标、.ico、手机主页截图（界面横幅用）
datas += _tree(os.path.join(ROOT, "voxtap_win", "assets"),
               "voxtap_win/assets")
datas += _tree(os.path.join(ROOT, "webui"), "webui")
datas += _tree(os.path.join(ROOT, "third_party", "DoubaoVoiceIME", "app"),
               "third_party/DoubaoVoiceIME/app",
               skip_dirs=("logs",),
               skip_names=("config.json", "hotwords.txt", "qwen.json",
                           "wetype.json", "baidu.json", "doubao_api.json",
                           "doubao_local.json"))
# 本地 SDK（voice_ime.py）在打包态按 <_MEIPASS>/dll 找 audioeffect-mt.dll /
# sscronet.dll；只铺在 third_party/.../app/dll 会报「缺少语音引擎文件」，
# 因此把 app/dll 同时铺一份到 _MEIPASS/dll。
datas += _tree(os.path.join(ROOT, "third_party", "DoubaoVoiceIME", "app", "dll"),
               "dll")

# 构建信息随包附带：界面显示 v<version> (<tag>)，与 exe 文件名一致
_build_info_dir = os.path.join(ROOT, "build", "build_info")
os.makedirs(_build_info_dir, exist_ok=True)
_build_info_path = os.path.join(_build_info_dir, "build_info.json")
with open(_build_info_path, "w", encoding="utf-8") as _fh:
    json.dump({"version": APP_VERSION, "build_tag": TAG}, _fh,
              ensure_ascii=False)
datas.append((_build_info_path, "voxtap_win"))

# 上游引擎是运行时从 _MEIPASS 目录 sys.path 动态 import 的，静态分析看不到它们，
# 所以它们用到的纯 Python 标准库（wave、winreg…）不会被自动收集——漏了就是运行到
# 语音功能时才 ModuleNotFoundError。这里直接扫一遍上游源码的 import 补进去。
def _upstream_imports(app_dir):
    if not os.path.isdir(app_dir):
        return []
    local = {os.path.splitext(f)[0] for f in os.listdir(app_dir)
             if f.endswith(".py")}
    names = set()
    for fn in os.listdir(app_dir):
        if not fn.endswith(".py"):
            continue
        try:
            src = open(os.path.join(app_dir, fn), encoding="utf-8",
                       errors="ignore").read()
            tree = ast.parse(src)
        except (OSError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level \
                    and node.module:
                names.add(node.module.split(".")[0])
    names -= local  # 上游同目录的模块是以数据文件形式带上的，不归 PyInstaller 管
    out = []
    for name in sorted(names):
        try:
            if importlib.util.find_spec(name) is not None:
                out.append(name)
        except (ImportError, ValueError):
            pass
    return out


hiddenimports = collect_submodules("qrcode") + _upstream_imports(
    os.path.join(ROOT, "third_party", "DoubaoVoiceIME", "app")) + [
    # 本地离线识别外挂插件宿主（随包只带 assets/plugins 下的外挂包模板）
    "voxtap_win.local_engine",
]

# 用不到的重量级模块，排除后体积小一截
excludes = [
    "tkinter", "unittest", "pydoc_data", "test",
    "numpy", "pandas", "matplotlib", "scipy",
    "PIL", "PyQt5.QtWebEngineWidgets", "PyQt5.QtQml", "PyQt5.QtQuick",
    "PyQt5.QtBluetooth", "PyQt5.QtNetworkAuth", "PyQt5.QtMultimedia",
]

a = Analysis(
    [os.path.join(ROOT, "launch_gui.py")],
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

if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        runtime_tmpdir=None,
        console=False,
        icon=os.path.join(ROOT, "voxtap_win", "assets", "app.ico"),
    )
else:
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
        console=False,
        icon=os.path.join(ROOT, "voxtap_win", "assets", "app.ico"),
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name=NAME,
    )
