# -*- coding: utf-8 -*-
"""打包产物必须带版本号（用户 2026-12-22 硬规则）。

覆盖：
- 双端版本号一致（win/voxtap_win/__init__.py == android/pubspec.yaml 的 versionName）；
- win 打包命名（package_stem / server_stem / portable_stem）必含版本号；
- android APK 版本化命名规则与旧产物跳过；
- spec、构建脚本、CI 确实走版本化命名，防止回退成纯时间戳 / app-release.apk。
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WIN = ROOT / "win"
ANDROID = ROOT / "android"
if str(WIN) not in sys.path:
    sys.path.insert(0, str(WIN))

import voxtap_win.packaging as packaging  # noqa: E402
from voxtap_win import __version__  # noqa: E402
from voxtap_win.packaging import package_stem, portable_stem, server_stem  # noqa: E402


def _load_package_apk():
    path = ANDROID / "tools" / "package_apk.py"
    spec = importlib.util.spec_from_file_location("package_apk_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_win_and_android_versions_match():
    version, code = _load_package_apk().read_pubspec_version(ANDROID / "pubspec.yaml")
    assert re.match(r"^\d+\.\d+\.\d+$", __version__)
    assert version == __version__, "双端版本号不一致：改版本要同时改 pubspec.yaml 与 __init__.py"
    assert code > 0


def test_package_stem_always_contains_version():
    assert package_stem("0.7.3", "20261222160000") == "szVoxTap_v0.7.3_20261222160000"
    assert package_stem("0.7.3", "") == "szVoxTap_v0.7.3"
    assert package_stem("v0.7.3", "20261222160000") == "szVoxTap_v0.7.3_20261222160000"
    assert package_stem() == "szVoxTap_v" + __version__
    assert package_stem(tag="20261222160000") == "szVoxTap_v%s_20261222160000" % __version__


def test_package_stem_rejects_missing_version(monkeypatch):
    monkeypatch.setattr(packaging, "__version__", "")
    with pytest.raises(ValueError):
        package_stem()


def test_server_stem_always_contains_version():
    assert server_stem("0.7.3", "20261222160000") == "szvoxap-server_v0.7.3_20261222160000"
    assert server_stem() == "szvoxap-server_v" + __version__


def test_portable_stem_keeps_version_and_rejects_unversioned():
    assert portable_stem("szVoxTap_v0.7.3_20261222160000") == "szVoxTap_v0.7.3_20261222160000_portable"
    with pytest.raises(ValueError):
        portable_stem("szVoxTap_20261222160000")


def test_packaging_entrypoints_use_versioned_names():
    win_spec = _read(WIN / "voxtap.spec")
    assert "from voxtap_win.packaging import package_stem" in win_spec
    assert "NAME = package_stem(APP_VERSION, TAG)" in win_spec
    assert '"szVoxTap" + ("_v" + TAG' not in win_spec

    server_spec = _read(WIN / "server.spec")
    assert "from voxtap_win.packaging import server_stem" in server_spec
    assert "NAME = server_stem(APP_VERSION, TAG)" in server_spec

    portable = _read(WIN / "tools" / "make_portable_zip.py")
    assert "portable_stem" in portable


def test_make_portable_zip_outputs_versioned_names(tmp_path):
    script = _read(WIN / "tools" / "make_portable_zip.py")
    assert "_version_label" in script
    # 真实调用（用假的 exe 文件）
    exe = tmp_path / "szVoxTap_v0.7.3_20261222160000.exe"
    exe.write_bytes(b"MZ")
    sys.path.insert(0, str(WIN / "tools"))
    try:
        import make_portable_zip  # type: ignore
        folder, zip_path = make_portable_zip.make_portable(exe)
    finally:
        sys.path.pop(0)
    assert folder.name == "szVoxTap_v0.7.3_20261222160000_portable"
    assert zip_path.name == "szVoxTap_v0.7.3_20261222160000_portable.zip"
    assert (folder / "szVoxTap_v0.7.3_20261222160000.exe").is_file()
    readme = (folder / "使用说明.txt").read_text(encoding="utf-8-sig")
    assert "v0.7.3 (20261222160000)" in readme


def test_android_versioned_name_rules():
    mod = _load_package_apk()
    assert mod.versioned_name("0.7.3", "20261222160000") == "szVoxTap_v0.7.3_20261222160000.apk"
    assert mod.versioned_name("0.7.3", "20261222160000", abi="arm64-v8a") == \
        "szVoxTap_v0.7.3_20261222160000_arm64-v8a.apk"
    assert mod.versioned_name("0.7.3", "20261222160000", variant="debug") == \
        "szVoxTap_v0.7.3_20261222160000_debug.apk"
    assert mod.versioned_name("0.7.3", "20261222160000", variant="debug", abi="arm64-v8a") == \
        "szVoxTap_v0.7.3_20261222160000_debug_arm64-v8a.apk"
    assert mod.versioned_name("0.7.3") == "szVoxTap_v0.7.3.apk"
    with pytest.raises(ValueError):
        mod.versioned_name("", "20261222160000")


def test_android_version_matching_handles_split_abi_offset():
    """split-per-abi 时 Flutter 自动给 versionCode 加 1000*ABI 序号（v7a=1/arm64=2/x86_64=4）。"""
    mod = _load_package_apk()
    assert mod.version_matches(("0.7.3", 6), "0.7.3", 6)
    assert mod.version_matches(("0.7.3", 1006), "0.7.3", 6, abi="armeabi-v7a")
    assert mod.version_matches(("0.7.3", 2006), "0.7.3", 6, abi="arm64-v8a")
    assert mod.version_matches(("0.7.3", 4006), "0.7.3", 6, abi="x86_64")
    assert not mod.version_matches(("0.7.3", 1006), "0.7.3", 6, abi="arm64-v8a")
    assert not mod.version_matches(("0.7.2", 6), "0.7.3", 6)
    assert not mod.version_matches(("0.7.3", 5), "0.7.3", 6)
    assert mod.expected_version_codes(6, "arm64-v8a") == {6, 2006}


def test_android_collect_versioned_copies_and_skips_stale(tmp_path, monkeypatch):
    mod = _load_package_apk()
    pubspec = tmp_path / "pubspec.yaml"
    pubspec.write_text("name: x\nversion: 0.7.3+6\n", encoding="utf-8")
    apk_dir = tmp_path / "flutter-apk"
    apk_dir.mkdir()
    (apk_dir / "app-release.apk").write_bytes(b"PK")
    (apk_dir / "app-arm64-v8a-release.apk").write_bytes(b"PK")
    (apk_dir / "app-debug.apk").write_bytes(b"PK")

    monkeypatch.setattr(mod, "find_aapt2", lambda: None)
    out: list[str] = []
    produced = mod.collect_versioned(apk_dir, "20261222160000", pubspec=pubspec, out=out.append)
    names = sorted(p.name for p in produced)
    assert names == sorted([
        "szVoxTap_v0.7.3_20261222160000.apk",
        "szVoxTap_v0.7.3_20261222160000_arm64-v8a.apk",
        "szVoxTap_v0.7.3_20261222160000_debug.apk",
    ])
    assert all((apk_dir / n).is_file() for n in names)

    # 内嵌版本与 pubspec 不一致（旧构建残留）必须跳过，不能错贴新版本号
    monkeypatch.setattr(mod, "find_aapt2", lambda: tmp_path)
    monkeypatch.setattr(mod, "apk_embedded_version", lambda _aapt2, _apk: ("0.7.2", 5))
    out.clear()
    stale_dir = tmp_path / "stale"
    stale_dir.mkdir()
    (stale_dir / "app-release.apk").write_bytes(b"PK")
    assert mod.collect_versioned(stale_dir, "20261222160000", pubspec=pubspec, out=out.append) == []
    assert not list(stale_dir.glob("szVoxTap_*.apk"))
    assert any("0.7.2+5" in line and "SKIP" in line for line in out)


def test_android_and_export_scripts_use_versioned_names():
    for name in ("build_release.ps1", "build_debug.ps1"):
        text = _read(ANDROID / name)
        assert "package_apk.py" in text, f"{name} 必须调用 package_apk.py 生成版本化 APK"
        assert "szVoxTap_v" in text
    export = _read(ROOT / "tools" / "export_all.ps1")
    assert "$appVersion" in export and "$winVersion" in export
    assert 'szVoxTap_{0}_debug.apk' not in export
    assert 'szVoxTap_{0}_win.exe' not in export


def test_ci_workflow_uses_versioned_names():
    ci = _read(ROOT / ".github" / "workflows" / "build.yml")
    assert "voxtap_win.packaging import package_stem" in ci
    assert "voxtap_win.packaging import server_stem" in ci
    assert "tools/package_apk.py" in ci
    assert "VOX_PACKAGE_NAME" in ci and "VOX_SERVER_NAME" in ci and "APP_VERSION" in ci
    assert "win/dist/szVoxTap_v$env:VOX_BUILD_TAG" not in ci
    assert "szvoxap-server_v$VOX_BUILD_TAG" not in ci
    assert "flutter-apk/app-debug.apk" not in ci
    assert "flutter-apk/app-release.apk" not in ci
