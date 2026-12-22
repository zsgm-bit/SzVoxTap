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
import shutil
import sys
from pathlib import Path

APP_NAME = "szVoxTap"
DATA_DIR_NAME = "SzVoxTapData"

# 上游 DoubaoVoiceIME 在 exe 同目录生成的运行时数据（新版统一收进 SzVoxTapData）
LEGACY_DATA_FILES = (
    "config.json", "hotwords.txt", "qwen.json", "wetype.json",
    "baidu.json", "doubao_api.json", "doubao_local.json",
)
LEGACY_DATA_DIRS = ("logs",)
_legacy_migrated: set[str] = set()


PORTABLE_MARKER = "portable.flag"
PORTABLE_DIR_ENV = "VOXTAP_PORTABLE"


def app_base_dir() -> Path:
    """程序所在目录：打包态 = exe 所在目录；源码态 = 项目 win/ 目录。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def is_portable() -> bool:
    """便携版判定：exe 同目录（或 SzVoxTapData/ 内）有 portable.flag。

    zip 便携版把配置、插件、模型与运行数据全部放 exe 旁的 SzVoxTapData，
    不写 %APPDATA%；安装版（无 marker）仍按系统规范写 AppData。
    也可用环境变量 VOXTP_PORTABLE=1 强制便携模式（测试 / 调试）。
    """
    flag = os.environ.get(PORTABLE_DIR_ENV, "").strip().lower()
    if flag in ("1", "true", "yes", "on"):
        return True
    if flag in ("0", "false", "no", "off"):
        return False
    try:
        base = app_base_dir()
        return ((base / PORTABLE_MARKER).exists()
                or (base / DATA_DIR_NAME / PORTABLE_MARKER).exists())
    except Exception:
        return False


def _roaming_config_dir() -> Path:
    """系统规范的用户配置目录（不读 VOXTAP_CONFIG_DIR，不判便携）。"""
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


def config_dir() -> Path:
    """用户配置目录。

    - `VOXTAP_CONFIG_DIR`：直接指定目录（测试 / 调试，最高优先级）。
    - 便携版（exe 旁有 portable.flag）：`SzVoxTapData/config`（与数据同目录）。
    - 安装版：Windows `%APPDATA%\\szVoxTap`（macOS / Linux 走 platformdirs）。
    """
    override = os.environ.get("VOXTAP_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    if is_portable():
        return data_dir() / "config"
    return _roaming_config_dir()


def _is_writable(directory: Path) -> bool:
    """真实探测目录可写：必须实际创建一个临时文件。

    Windows 的 UAC 虚拟化会让 os.access(W_OK) 在受保护目录（Program Files）
    返回 True，但普通用户 CreateFile 时抛 PermissionError，因此不能只看
    os.access。这里在目标目录里创建一个唯一临时文件再删掉，最贴近真实写入。
    """
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / (".voxtap_write_probe_%d" % os.getpid())
        try:
            probe.write_bytes(b"")
        finally:
            try:
                probe.unlink()
            except OSError:
                pass
        return True
    except OSError:
        return False


def _program_files_dirs() -> list[Path]:
    """Windows 受保护的程序安装目录（普通用户无写权限）。"""
    if sys.platform != "win32":
        return []
    out: list[Path] = []
    for key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        value = os.environ.get(key)
        if value:
            out.append(Path(value).resolve())
    # 兜底：常见中文/英文路径，防止环境变量被精简
    for drive in ("C:", "D:", "E:"):
        out.append(Path(drive + os.sep + "Program Files"))
        out.append(Path(drive + os.sep + "Program Files (x86)"))
    return out


def _under_program_files(path: Path) -> bool:
    resolved = path.resolve()
    for pf in _program_files_dirs():
        try:
            resolved.relative_to(pf)
            return True
        except ValueError:
            continue
    return False


def data_dir() -> Path:
    """便携运行数据目录：优先 exe 同目录，不可写时回退到用户目录。

    上游 DoubaoVoiceIME 默认把 config.json / hotwords.txt / 设备标识 json /
    logs/ 直接写在 exe 同目录，程序目录会被一堆运行时文件弄乱。这里统一收进
    一个子文件夹；szVoxTap 自己的用户配置仍在 config_dir()（%APPDATA%\\szVoxTap）。

    解析顺序：
    - `VOXTAP_DATA_DIR`：显式指定（最高优先级，测试与便携部署）。
    - 打包态：exe 同目录 `SzVoxTapData`；若 exe 位于 Program Files 或该目录
      不可写（Win11 普通用户场景，历史 bug：PermissionError [WinError 5]），
      回退到 `%APPDATA%\\szVoxTap\\SzVoxTapData`（用户目录恒可写）。
      便携版（portable.flag）的配置目录也落在 `SzVoxTapData/config`。
    - 源码态：`win/ / SzVoxTapData`（bundle_root() 即 win/）。
    """
    override = os.environ.get("VOXTAP_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        local = exe_dir / DATA_DIR_NAME
        # Program Files 下先判定再探测，避免 UAC 虚拟化误判 os.access
        if not _under_program_files(exe_dir) and _is_writable(local):
            return local
        # 回退到漫游目录：显式 VOXTAP_CONFIG_DIR 优先，否则系统规范配置目录
        # （不能走 config_dir()：便携版 config_dir() 依赖 data_dir()，会递归）
        cfg_override = os.environ.get("VOXTAP_CONFIG_DIR")
        base = (Path(cfg_override).expanduser() if cfg_override
                else _roaming_config_dir())
        return base / DATA_DIR_NAME
    return bundle_root() / DATA_DIR_NAME


def migrate_legacy_data(target: Path | None = None) -> list[str]:
    """把旧版散落在程序目录的数据搬进 SzVoxTapData。

    只搬白名单文件/目录，且目标已存在时跳过；设备标识（doubao_local.json 等）
    跟着走，避免升级后重新注册设备导致识别异常。失败静默，不影响启动。
    """
    target = target or data_dir()
    sources = [target.parent]
    if not is_frozen():
        # 源码态上游 app_dir() 指向 third_party/.../app，旧数据也在那里
        sources.append(UPSTREAM_APP)
    moved: list[str] = []
    for source in sources:
        if source == target:
            continue
        for name in LEGACY_DATA_FILES:
            src, dst = source / name, target / name
            if src.is_file() and not dst.exists():
                try:
                    shutil.move(str(src), str(dst))
                    moved.append(name)
                except OSError:
                    pass
        for name in LEGACY_DATA_DIRS:
            src, dst = source / name, target / name
            if src.is_dir() and not dst.exists():
                try:
                    shutil.move(str(src), str(dst))
                    moved.append(name + "/")
                except OSError:
                    pass
    return moved


def _upstream_resource_path(base: str):
    """上游 api_common.resource_path 的等价实现，只读资源固定回原目录查找。

    重定向 `api_common.APP_DIR` 后不能让 opus.dll 等只读资源也跟着跑偏。
    """
    def resource_path(name: str) -> str:
        bases = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bases.append(meipass)
        bases.append(base)
        bases.append(os.path.dirname(os.path.abspath(sys.executable)))
        for item in bases:
            path = os.path.join(item, name)
            if os.path.isfile(path):
                return path
        return ""
    return resource_path


def redirect_upstream_data() -> Path:
    """把已导入的上游模块的数据/日志路径改到 data_dir()，并迁移旧数据。

    上游 `third_party/` 不入库、也不能直接改（会被上游更新覆盖），只能在
    模块导入后重定向模块级常量；未导入的模块不主动 import，避免为改路径
    提前加载 DLL。本函数幂等，可在每次创建识别引擎时重复调用。
    """
    target = data_dir()
    target.mkdir(parents=True, exist_ok=True)
    key = str(target)
    if key not in _legacy_migrated:
        _legacy_migrated.add(key)
        migrate_legacy_data(target)
    os.environ.setdefault("VOXTAP_DATA_DIR", key)

    common = sys.modules.get("api_common")
    if common is not None and hasattr(common, "APP_DIR"):
        original = (getattr(common, "_voxtap_resource_app_dir", None)
                    or common.APP_DIR)
        common._voxtap_resource_app_dir = original
        common.APP_DIR = key
        if not getattr(common, "_voxtap_resource_path_patched", False):
            common.resource_path = _upstream_resource_path(original)
            common._voxtap_resource_path_patched = True

    ime = sys.modules.get("voice_ime")
    if ime is not None and hasattr(ime, "APP_DIR"):
        ime.APP_DIR = key
        ime.LOG_DIR = os.path.join(key, "logs")
        ime.CONFIG_PATH = os.path.join(key, "config.json")
        ime.HOTWORDS_PATH = os.path.join(key, "hotwords.txt")
    return target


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
