# -*- coding: utf-8 -*-
"""本地离线识别 · 外挂插件宿主（不侵入 asr_backends）。

设计：
- 插件放在「插件目录」（默认 `%APPDATA%\\szVoxTap\\plugins`，可用环境变量
  `VOXTAP_PLUGIN_DIR` 覆盖）下，每个插件一个子目录，含 `manifest.json` 与
  `engine.py`（提供 `create_engine(cfg, lang="")`）以及 `config.json`。
- 引擎名写作 `plugin:<插件目录名>`（例如 `plugin:sensevoice`）；`asr.create_engine`
  只做一行转发到 `local_engine.create_engine`，`asr_backends.py` 不新增任何引擎类型。
- 随包自带一份「外挂包模板」（`voxtap_win/assets/plugins/sensevoice/`），引导模式
  把模板复制到插件目录，再把 sherpa-onnx 运行时（wheel 解压到 `runtime/`）与
  SenseVoice 模型（`models/`）下载进去，写好 `config.json` 即完成挂载；可随时删除
  插件目录卸载，不影响主程序。
- 两种配置方式共用同一份 `config.json`：
  · 引导模式：`install_sensevoice(model_key, progress)` 一键下载并挂载；
  · 手动配置：`save_config / load_config / config_problems` 逐项填写与校验。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import sysconfig
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin

from .paths import config_dir, package_asset

PREFIX = "plugin:"
SENSEVOICE_ID = "sensevoice"

ProgressFn = Callable[[int, str], None]

# 模型下载镜像（按顺序回退）。均为 SenseVoice Small 2024-07-17 的原始 ONNX 文件。
_MODEL_MIRRORS = (
    # 实测国内 ModelScope 镜像速度远高于 hf-mirror（~13 MB/s vs ~0.5 MB/s），放首位
    "https://www.modelscope.cn/models/gomodels/sherpa/resolve/master/"
    "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/",
    "https://hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/",
)
_PYPI_INDEXES = (
    "https://mirrors.cloud.tencent.com/pypi/simple",
    "https://pypi.org/simple",
)
_PINNED_WHEELS = {"sherpa-onnx": "2.0.4", "sherpa-onnx-core": "2.0.4"}

MODEL_CATALOG: list[dict] = [
    {
        "key": "sensevoice-int8",
        "name": "SenseVoice 多语种 · 轻量 INT8（推荐）",
        "size": "约 228 MB",
        "desc": "中 / 英 / 日 / 韩 / 粤，16k 采样，CPU 即可实时，下载与加载都更快",
        "model_file": "model.int8.onnx",
        "model_bytes": 239_233_841,
        "tokens_bytes": 315_894,
    },
    {
        "key": "sensevoice-fp32",
        "name": "SenseVoice 多语种 · 完整精度 FP32",
        "size": "约 894 MB",
        "desc": "与 INT8 同一模型，不量化，识别略稳、占用与下载体积更大",
        "model_file": "model.onnx",
        "model_bytes": 937_617_178,
        "tokens_bytes": 315_894,
    },
]

LANGUAGES = ("auto", "zh", "en", "ja", "ko", "yue")

DEFAULT_CONFIG: dict = {
    "model": "",
    "tokens": "",
    "runtime": "runtime",
    "threads": 2,
    "language": "auto",
    "use_itn": True,
    "model_key": "",
}


# ---------------------------------------------------------------- 插件目录 / 列表
def plugin_root() -> Path:
    """外挂插件根目录：环境变量 > 用户配置目录/plugins。"""
    override = os.environ.get("VOXTAP_PLUGIN_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return config_dir() / "plugins"


def _template_dir(pid: str) -> Path:
    return package_asset("plugins") / pid


@dataclass
class PluginInfo:
    id: str
    name: str
    version: str
    description: str
    directory: Path
    engine_path: Path
    manifest: dict


def _safe_id(value: str) -> str:
    text = str(value or "").strip().lower()
    return text if re.fullmatch(r"[a-z0-9_][a-z0-9_-]{0,39}", text) else ""


def normalize_plugin_name(name: str) -> str:
    """`plugin:sensevoice` / `plugin:SYSTEMVOICE` / `supersense` → 插件目录名。"""
    text = str(name or "").strip().lower()
    if text.startswith(PREFIX):
        text = text[len(PREFIX):].strip()
    return text


def is_plugin_name(name: str) -> bool:
    return str(name or "").strip().lower().startswith(PREFIX)


def _read_manifest(directory: Path) -> dict | None:
    try:
        data = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def list_plugins() -> list[PluginInfo]:
    """扫描插件目录里可用的外挂包（manifest.json + engine 文件齐全）。"""
    root = plugin_root()
    if not root.is_dir():
        return []
    out: list[PluginInfo] = []
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    for d in entries:
        if not d.is_dir():
            continue
        manifest = _read_manifest(d)
        if not manifest:
            continue
        pid = _safe_id(manifest.get("id") or d.name) or d.name.lower()
        engine_name = str(manifest.get("engine") or "engine.py")
        engine_path = d / engine_name
        if not engine_path.is_file():
            continue
        out.append(PluginInfo(
            id=pid,
            name=str(manifest.get("name") or pid),
            version=str(manifest.get("version") or ""),
            description=str(manifest.get("description") or ""),
            directory=d,
            engine_path=engine_path,
            manifest=manifest,
        ))
    return out


def get_plugin(pid: str) -> PluginInfo | None:
    target = _safe_id(normalize_plugin_name(pid))
    if not target:
        return None
    for info in list_plugins():
        if info.id == target:
            return info
    return None


def engine_label(pid: str) -> str:
    info = get_plugin(pid)
    name = info.name if info else normalize_plugin_name(pid)
    return "%s（本地插件）" % name


def ensure_plugin(pid: str = SENSEVOICE_ID) -> Path:
    """确保插件目录存在：不存在时从随包模板复制 manifest.json 与 engine.py。"""
    pid = _safe_id(pid) or SENSEVOICE_ID
    target = plugin_root() / pid
    tpl = _template_dir(pid)
    if not tpl.is_dir():
        raise RuntimeError("内置插件模板缺失：%s" % tpl)
    target.mkdir(parents=True, exist_ok=True)
    for name in ("manifest.json", "engine.py"):
        src = tpl / name
        if src.is_file():
            dst = target / name
            if not dst.is_file() or name == "engine.py":
                shutil.copyfile(src, dst)
    return target


# ---------------------------------------------------------------- 配置读写
def _config_path(pid: str) -> Path:
    return plugin_root() / (_safe_id(pid) or SENSEVOICE_ID) / "config.json"


def _abs_path(directory: Path, value) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    p = Path(text).expanduser()
    if not p.is_absolute():
        p = directory / p
    return str(p)


def load_config(pid: str = SENSEVOICE_ID) -> dict:
    """读取插件 config.json 并填默认值（路径仍为相对插件目录的原始写法）。"""
    directory = plugin_root() / (_safe_id(pid) or SENSEVOICE_ID)
    cfg = dict(DEFAULT_CONFIG)
    try:
        raw = json.loads((directory / "config.json").read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for key in DEFAULT_CONFIG:
                if key in raw and raw[key] is not None:
                    cfg[key] = raw[key]
    except Exception:
        pass
    return _normalize_config(cfg)


def _normalize_config(cfg: dict) -> dict:
    out = dict(DEFAULT_CONFIG)
    out["model"] = str(cfg.get("model") or "").strip()
    out["tokens"] = str(cfg.get("tokens") or "").strip()
    out["runtime"] = str(cfg.get("runtime") or "runtime").strip() or "runtime"
    try:
        threads = int(cfg.get("threads") or 2)
    except (TypeError, ValueError):
        threads = 2
    out["threads"] = max(1, min(16, threads))
    lang = str(cfg.get("language") or "auto").strip().lower()
    out["language"] = lang if lang in LANGUAGES else "auto"
    out["use_itn"] = bool(cfg.get("use_itn", True))
    out["model_key"] = str(cfg.get("model_key") or "").strip()
    return out


def save_config(pid: str, cfg: dict) -> dict:
    """规范化并写入插件 config.json（保留扩展字段）。"""
    pid = _safe_id(pid) or SENSEVOICE_ID
    directory = plugin_root() / pid
    directory.mkdir(parents=True, exist_ok=True)
    current: dict = {}
    try:
        raw = json.loads((directory / "config.json").read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            current = raw
    except Exception:
        pass
    merged = dict(current)
    merged.update(cfg or {})
    out = _normalize_config(merged)
    (directory / "config.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def resolved_config(pid: str, cfg: dict | None = None) -> dict:
    """给插件引擎用的配置：路径字段解析为绝对路径。"""
    directory = plugin_root() / (_safe_id(pid) or SENSEVOICE_ID)
    data = _normalize_config(cfg if cfg is not None else load_config(pid))
    data["model"] = _abs_path(directory, data["model"])
    data["tokens"] = _abs_path(directory, data["tokens"])
    data["runtime"] = _abs_path(directory, data["runtime"])
    data["plugin_dir"] = str(directory)
    return data


def config_problems(pid: str = SENSEVOICE_ID, cfg: dict | None = None) -> list[str]:
    """检查插件是否可用；返回问题列表（空列表表示已就绪）。"""
    problems: list[str] = []
    info = get_plugin(pid)
    if info is None:
        problems.append("插件尚未挂载：插件目录里没有 %s 的 manifest.json / engine.py" % pid)
    data = resolved_config(pid, cfg)
    directory = plugin_root() / (_safe_id(pid) or SENSEVOICE_ID)
    model, tokens, runtime = data["model"], data["tokens"], data["runtime"]
    if not model:
        problems.append("未配置模型文件（model.int8.onnx / model.onnx）")
    elif not Path(model).is_file():
        problems.append("模型文件不存在：%s" % model)
    if not tokens:
        problems.append("未配置 tokens.txt")
    elif not Path(tokens).is_file():
        problems.append("tokens.txt 不存在：%s" % tokens)
    rt_ok = Path(runtime, "sherpa_onnx", "__init__.py").is_file() or (
        Path(runtime, "sherpa_onnx.py").is_file())
    np_ok = Path(runtime, "numpy", "__init__.py").is_file()
    core_ok = False
    try:
        lib_dir = Path(runtime, "sherpa_onnx", "lib")
        core_ok = any(
            f.name.lower().startswith(("onnxruntime", "libonnxruntime"))
            for f in lib_dir.iterdir()
            if f.is_file() and f.suffix.lower() in (".dll", ".so", ".dylib")) if lib_dir.is_dir() else False
    except OSError:
        core_ok = False
    if not rt_ok:
        problems.append("运行时目录里缺少 sherpa_onnx：%s" % runtime)
    elif not np_ok:
        problems.append("运行时目录里缺少 numpy：%s" % runtime)
    elif not core_ok:
        problems.append("运行时目录里缺少 sherpa-onnx-core 原生库（onnxruntime）：%s" % runtime)
    if not directory.is_dir():
        problems.append("插件目录不存在：%s" % directory)
    return problems


def is_ready(pid: str = SENSEVOICE_ID) -> bool:
    return not config_problems(pid)


# ---------------------------------------------------------------- 引擎加载
def create_engine(name: str, lang: str = ""):
    """按 `plugin:<id>` 创建外挂插件引擎实例（供 asr.create_engine 转发）。"""
    import importlib.util

    pid = normalize_plugin_name(name)
    info = get_plugin(pid)
    if info is None:
        raise RuntimeError(
            "本地插件引擎不存在：%s（插件目录：%s）。请在电脑端「识别设置 → 本地离线识别…」"
            "下载并挂载，或检查插件目录。" % (name, plugin_root()))
    modname = "voxtap_plugin_%s" % info.id
    module = sys.modules.get(modname)
    if module is None:
        spec = importlib.util.spec_from_file_location(modname, str(info.engine_path))
        if spec is None or spec.loader is None:
            raise RuntimeError("无法加载插件引擎文件：%s" % info.engine_path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[modname] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(modname, None)
            raise
    factory = getattr(module, "create_engine", None)
    if not callable(factory):
        raise RuntimeError("插件引擎缺少 create_engine 函数：%s" % info.engine_path)
    return factory(resolved_config(info.id), lang)


def load_test(pid: str = SENSEVOICE_ID) -> tuple[bool, str, float]:
    """尝试加载插件引擎并预热模型，返回 (是否成功, 说明, 耗时毫秒)。"""
    t0 = time.monotonic()
    try:
        engine = create_engine(PREFIX + pid)
        engine.warmup()
        return True, "模型加载成功，可以离线识别", (time.monotonic() - t0) * 1000.0
    except Exception as exc:
        return False, str(exc), (time.monotonic() - t0) * 1000.0


# ---------------------------------------------------------------- 下载工具
def _http_open(url: str, timeout: float = 30.0):
    req = urllib.request.Request(
        url, headers={"User-Agent": "szVoxTap-local-plugin/1.0"})
    return urllib.request.urlopen(req, timeout=timeout)


def _download(urls: list[str], dest: Path, expected: int | None = None,
              label: str = "", on_bytes: Callable[[int, int], None] | None = None) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    errors: list[str] = []
    for url in urls:
        try:
            with _http_open(url) as resp:
                total = int(resp.headers.get("Content-Length") or 0) or (expected or 0)
                done = 0
                last_t = 0.0
                with open(part, "wb") as fh:
                    while True:
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        fh.write(chunk)
                        done += len(chunk)
                        now = time.monotonic()
                        if on_bytes is not None and (now - last_t > 0.6 or done == total):
                            last_t = now
                            on_bytes(done, total)
            size = part.stat().st_size
            if expected and size != expected:
                raise RuntimeError("大小校验失败：期望 %d 字节，实际 %d 字节" % (expected, size))
            if size <= 0:
                raise RuntimeError("下载内容为空")
            part.replace(dest)
            return dest
        except Exception as exc:
            errors.append("%s → %s" % (url.split("/")[2] if "://" in url else url, exc))
            try:
                part.unlink()
            except OSError:
                pass
    raise RuntimeError("下载 %s 失败：%s" % (label or dest.name, "；".join(errors)))


def _platform_tokens() -> list[str]:
    plat = sysconfig.get_platform().lower()  # win-amd64 / macosx-... / linux-x86_64
    if plat.startswith("win"):
        return ["win_amd64"] if "64" in plat else ["win32"]
    if plat.startswith("macosx"):
        return ["macosx_"]
    return ["manylinux", "linux_"]


def _wheel_matches(filename: str, package: str) -> bool:
    if not filename.endswith(".whl"):
        return False
    stem = filename[:-4]
    parts = stem.split("-")
    if len(parts) < 5:
        return False
    name = parts[0].lower().replace("-", "_")
    if name != package.lower().replace("-", "_"):
        return False
    py_tag = parts[-3].lower()
    abi_tag = parts[-2].lower()
    plat_tag = parts[-1].lower()
    cp = "cp%d%d" % sys.version_info[:2]
    py_ok = (cp in py_tag and (cp in abi_tag or "abi3" in abi_tag or "none" in abi_tag)) or (
        ("py3" in py_tag or "py2.py3" in py_tag) and "none" in abi_tag)
    if not py_ok:
        return False
    return any(tok in plat_tag for tok in _platform_tokens())


def _version_key(version: str) -> tuple:
    nums = [int(x) for x in re.findall(r"\d+", version or "")[:4]]
    while len(nums) < 4:
        nums.append(0)
    return tuple(nums)


def find_wheel(package: str) -> tuple[str, str, str]:
    """在 pip 镜像索引里找适配当前解释器/平台的 wheel，返回 (url, 文件名, 版本)。"""
    want = _PINNED_WHEELS.get(package.lower())
    errors: list[str] = []
    for index in _PYPI_INDEXES:
        url = index.rstrip("/") + "/" + package.lower() + "/"
        try:
            with _http_open(url, timeout=20) as resp:
                html = resp.read().decode("utf-8", "replace")
        except Exception as exc:
            errors.append("%s → %s" % (url, exc))
            continue
        found: list[tuple[str, str, str]] = []
        for href in re.findall(r'href="([^"#]+)', html):
            fname = href.rsplit("/", 1)[-1]
            if _wheel_matches(fname, package):
                ver = fname.split("-")[1]
                found.append((urljoin(url, href), fname, ver))
        if not found:
            errors.append("%s 没有适配当前 Python/平台的 wheel" % url)
            continue
        if want:
            pinned = [x for x in found if x[2] == want]
            if pinned:
                return pinned[0]
        # 优先稳定版，避免把 numpy 2.6.0rc1 这类预发布版当成最新版
        stable = [x for x in found if not re.search(r"(rc|dev|a|b|post)\d", x[2], re.I)]
        pool = stable or found
        pool.sort(key=lambda x: _version_key(x[2]), reverse=True)
        return pool[0]
    raise RuntimeError("查找 %s 安装包失败：%s" % (package, "；".join(errors)))


def _unzip_into(wheel: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(wheel) as zf:
        zf.extractall(target)


# ---------------------------------------------------------------- 引导模式：一键下载并挂载
def _model_spec(model_key: str) -> dict:
    for item in MODEL_CATALOG:
        if item["key"] == model_key:
            return item
    return MODEL_CATALOG[0]


def default_threads() -> int:
    try:
        n = os.cpu_count() or 2
    except Exception:
        n = 2
    return max(1, min(4, n))


def install_sensevoice(model_key: str = "sensevoice-int8",
                       progress: ProgressFn | None = None) -> dict:
    """引导模式：安装运行时 + 下载模型 + 挂载插件，返回最终配置。"""
    spec = _model_spec(model_key)

    def emit(pct: float, text: str) -> None:
        if progress is not None:
            try:
                progress(int(max(0, min(100, pct))), text)
            except Exception:
                pass

    pid = SENSEVOICE_ID
    emit(1, "准备插件目录…")
    pdir = ensure_plugin(pid)
    runtime = pdir / "runtime"
    emit(2, "插件目录：%s" % pdir)

    # 1) 运行时：sherpa-onnx + numpy（wheel 解压到插件自带 runtime/，不污染主程序）
    def _pkg_installed(pkg: str) -> bool:
        if pkg == "sherpa-onnx":
            return (runtime / "sherpa_onnx" / "__init__.py").is_file()
        if pkg == "sherpa-onnx-core":
            lib_dir = runtime / "sherpa_onnx" / "lib"
            try:
                return any(
                    f.name.lower().startswith(("onnxruntime", "libonnxruntime"))
                    for f in lib_dir.iterdir()
                    if f.is_file() and f.suffix.lower() in (".dll", ".so", ".dylib"))
            except OSError:
                return False
        return (runtime / pkg / "__init__.py").is_file()

    # 注意顺序：先 sherpa-onnx，再 sherpa-onnx-core（原生库 onnxruntime 在
    # sherpa_onnx/lib 里，缺了会被 Windows System32 里的旧版抢先加载），最后 numpy
    need = [pkg for pkg in ("sherpa-onnx", "sherpa-onnx-core", "numpy")
            if not _pkg_installed(pkg)]
    if need:
        cache = pdir / ".cache"
        cache.mkdir(parents=True, exist_ok=True)
        span = 74.0 / max(1, len(need))
        for i, pkg in enumerate(need):
            base = 2 + i * span
            emit(base, "查找 %s 运行时安装包…" % pkg)
            url, fname, ver = find_wheel(pkg)
            wheel = cache / fname
            if not wheel.is_file() or wheel.stat().st_size <= 0:
                emit(base + 1, "下载 %s %s…" % (pkg, ver))
                _download([url], wheel, label=fname, on_bytes=lambda d, t, b=base: emit(
                    b + (span - 3) * (d / t if t else 0),
                    "下载 %s %s：%.1f / %.1f MB" % (pkg, ver, d / 1048576.0, t / 1048576.0)))
            emit(base + span - 1, "解压 %s 运行时…" % pkg)
            _unzip_into(wheel, runtime)
        try:
            for junk in cache.glob("*"):
                junk.unlink()
        except OSError:
            pass
    else:
        emit(30, "运行时已安装，跳过下载")

    # 2) 模型：tokens.txt + model.int8.onnx / model.onnx
    models = pdir / "models"
    models.mkdir(parents=True, exist_ok=True)
    tokens = models / "tokens.txt"
    if not tokens.is_file() or tokens.stat().st_size != spec["tokens_bytes"]:
        emit(76, "下载词表 tokens.txt…")
        _download([u + "tokens.txt" for u in _MODEL_MIRRORS], tokens,
                  expected=spec["tokens_bytes"], label="tokens.txt")
    model = models / spec["model_file"]
    if not model.is_file() or model.stat().st_size != spec["model_bytes"]:
        emit(78, "开始下载模型 %s（%s）…" % (spec["model_file"], spec["size"]))
        _download(
            [u + spec["model_file"] for u in _MODEL_MIRRORS], model,
            expected=spec["model_bytes"], label=spec["model_file"],
            on_bytes=lambda d, t: emit(
                78 + 20 * (d / t if t else 0),
                "下载 %s：%.0f / %.0f MB（%.0f%%）" % (
                    spec["model_file"], d / 1048576.0, t / 1048576.0,
                    100.0 * d / t if t else 0)))
    emit(99, "写入插件配置…")
    cfg = save_config(pid, {
        "model": "models/" + spec["model_file"],
        "tokens": "models/tokens.txt",
        "runtime": "runtime",
        "threads": default_threads(),
        "language": "auto",
        "use_itn": True,
        "model_key": spec["key"],
    })
    emit(100, "完成：已下载并挂载 %s" % engine_label(pid))
    return cfg
