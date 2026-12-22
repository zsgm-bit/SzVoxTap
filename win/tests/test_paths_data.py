# -*- coding: utf-8 -*-
"""SzVoxTapData：上游运行时数据的目录重定向与旧数据迁移。"""
from __future__ import annotations

import json
import sys
import types

from voxtap_win import paths


def test_data_dir_override(monkeypatch, tmp_path):
    monkeypatch.setenv("VOXTAP_DATA_DIR", str(tmp_path / "SzVoxTapData"))
    assert paths.data_dir() == tmp_path / "SzVoxTapData"


def test_migrate_legacy_data_moves_whitelist_only(monkeypatch, tmp_path):
    # 只把 tmp_path 当"程序目录"，避免扫到真实项目里的上游 app
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    target = tmp_path / "SzVoxTapData"
    target.mkdir()
    (tmp_path / "qwen.json").write_text('{"utdid":"abc"}', encoding="utf-8")
    (tmp_path / "doubao_local.json").write_text(
        '{"device_id":"1234567890123456"}', encoding="utf-8")
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "voice_ime-2026-12-18.log").write_text(
        "x", encoding="utf-8")
    (tmp_path / "szVoxTap.exe").write_text("binary", encoding="utf-8")
    # 目标已存在时不能覆盖（保留用户现有设备标识）
    (target / "qwen.json").write_text('{"utdid":"keep"}', encoding="utf-8")

    moved = paths.migrate_legacy_data(target)
    assert "doubao_local.json" in moved
    assert "logs/" in moved
    assert "qwen.json" not in moved
    assert json.loads((target / "qwen.json").read_text(
        encoding="utf-8"))["utdid"] == "keep"
    assert (target / "logs" / "voice_ime-2026-12-18.log").is_file()
    assert not (tmp_path / "doubao_local.json").exists()
    assert (tmp_path / "szVoxTap.exe").is_file(), "非白名单文件不能动"


def test_redirect_upstream_data_patches_modules(monkeypatch, tmp_path):
    monkeypatch.setenv("VOXTAP_DATA_DIR", str(tmp_path / "SzVoxTapData"))
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    # 用假模块模拟上游（CI 无 third_party，不依赖真实文件）
    common = types.ModuleType("api_common")
    common.APP_DIR = str(tmp_path)

    def resource_path(name):
        return ""

    common.resource_path = resource_path
    ime = types.ModuleType("voice_ime")
    ime.APP_DIR = str(tmp_path)
    ime.LOG_DIR = str(tmp_path / "logs")
    ime.CONFIG_PATH = str(tmp_path / "config.json")
    ime.HOTWORDS_PATH = str(tmp_path / "hotwords.txt")
    monkeypatch.setitem(sys.modules, "api_common", common)
    monkeypatch.setitem(sys.modules, "voice_ime", ime)
    (tmp_path / "doubao_local.json").write_text(
        '{"device_id":"1234567890123456"}', encoding="utf-8")

    target = paths.redirect_upstream_data()
    assert target.is_dir()
    assert common.APP_DIR == str(target)
    assert common._voxtap_resource_app_dir == str(tmp_path)
    assert common.resource_path is not resource_path, "只读资源查找需固定回原目录"
    assert ime.LOG_DIR == str(target / "logs")
    assert ime.CONFIG_PATH == str(target / "config.json")
    assert ime.HOTWORDS_PATH == str(target / "hotwords.txt")
    assert (target / "doubao_local.json").is_file()

    # 幂等：重复调用不再覆盖已打补丁的 resource_path
    sentinel = lambda name: "sentinel"  # noqa: E731
    common.resource_path = sentinel
    paths.redirect_upstream_data()
    assert common.resource_path is sentinel


def test_upstream_resource_path_keeps_original_dir(tmp_path):
    (tmp_path / "opus.dll").write_bytes(b"x")
    find = paths._upstream_resource_path(str(tmp_path))
    assert find("opus.dll") == str(tmp_path / "opus.dll")
    assert find("nope.dll") == ""


def test_data_dir_falls_back_to_appdata_under_program_files(monkeypatch, tmp_path):
    """Win11 装在 Program Files 时不能往 exe 目录写（PermissionError [WinError 5]）。"""
    exe_dir = tmp_path / "Program Files" / "SzVoxTap"
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(paths.sys, "executable", str(exe_dir / "szVoxTap.exe"))
    monkeypatch.setenv("VOXTAP_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("VOXTAP_DATA_DIR", raising=False)
    # 让 _under_program_files 命中：把 ProgramFiles 环境变量指向 tmp_path/Program Files
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "Program Files"))
    result = paths.data_dir()
    assert result == tmp_path / "config" / "SzVoxTapData"
    assert not (exe_dir / "SzVoxTapData").exists(), "不应在 Program Files 下建目录"


def test_data_dir_falls_back_when_exe_dir_not_writable(monkeypatch, tmp_path):
    """即使不在 Program Files，实际不可写时也要回退（探测必须真建文件）。"""
    exe_dir = tmp_path / "readonly"
    exe_dir.mkdir()
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(paths.sys, "executable", str(exe_dir / "app.exe"))
    monkeypatch.setenv("VOXTAP_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("VOXTAP_DATA_DIR", raising=False)
    # 非 Program Files 路径，但把 _is_writable 打成 False（模拟真实写失败）
    monkeypatch.setattr(paths, "_is_writable", lambda d: False)
    result = paths.data_dir()
    assert result == tmp_path / "config" / "SzVoxTapData"


def test_data_dir_prefers_exe_dir_when_writable(monkeypatch, tmp_path):
    """便携部署（可写目录）：仍保持 exe 同目录，向后兼容。"""
    exe_dir = tmp_path / "portable"
    exe_dir.mkdir()
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(paths.sys, "executable", str(exe_dir / "app.exe"))
    monkeypatch.delenv("VOXTAP_DATA_DIR", raising=False)
    monkeypatch.setattr(paths, "_under_program_files", lambda p: False)
    result = paths.data_dir()
    assert result == exe_dir / "SzVoxTapData"


def test_is_writable_detects_real_write_failure(monkeypatch, tmp_path):
    """os.access 会误判，探测必须真建临时文件且不留残留。"""
    target = tmp_path / "SzVoxTapData"
    assert paths._is_writable(target)
    assert target.is_dir()
    assert list(target.glob(".voxtap_write_probe_*")) == [], "探测文件应已删除"

    # 模拟写探针抛 PermissionError
    def deny(self, *a, **k):
        raise PermissionError(5, "拒绝访问")

    monkeypatch.setattr(paths.Path, "write_bytes", deny)
    assert not paths._is_writable(tmp_path / "blocked")


# ---------------------------------------------------------------- 便携版 / 安装版
def test_installed_build_uses_appdata(monkeypatch, tmp_path):
    """无 portable.flag 的安装版：配置仍写 %APPDATA%\\szVoxTap。"""
    exe_dir = tmp_path / "installed"
    exe_dir.mkdir()
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(paths.sys, "executable", str(exe_dir / "szVoxTap.exe"))
    monkeypatch.delenv("VOXTAP_CONFIG_DIR", raising=False)
    monkeypatch.delenv("VOXTAP_DATA_DIR", raising=False)
    monkeypatch.delenv(paths.PORTABLE_DIR_ENV, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    assert paths.is_portable() is False
    assert paths.config_dir() == tmp_path / "appdata" / "szVoxTap"


def test_portable_flag_keeps_everything_beside_exe(monkeypatch, tmp_path):
    """zip 便携版：exe 旁有 portable.flag → 配置/插件/数据全进 SzVoxTapData。"""
    exe_dir = tmp_path / "portable"
    exe_dir.mkdir()
    (exe_dir / paths.PORTABLE_MARKER).write_text("portable", encoding="utf-8")
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(paths.sys, "executable", str(exe_dir / "szVoxTap.exe"))
    monkeypatch.delenv("VOXTAP_CONFIG_DIR", raising=False)
    monkeypatch.delenv("VOXTAP_DATA_DIR", raising=False)
    monkeypatch.delenv(paths.PORTABLE_DIR_ENV, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    assert paths.is_portable() is True
    data = exe_dir / "SzVoxTapData"
    assert paths.data_dir() == data
    assert paths.config_dir() == data / "config"
    # 安装版的 AppData 目录不应被创建
    assert not (tmp_path / "appdata").exists()


def test_portable_via_env_and_marker_in_data_dir(monkeypatch, tmp_path):
    exe_dir = tmp_path / "p2"
    exe_dir.mkdir()
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(paths.sys, "executable", str(exe_dir / "szVoxTap.exe"))
    monkeypatch.delenv("VOXTAP_CONFIG_DIR", raising=False)
    monkeypatch.delenv("VOXTAP_DATA_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv(paths.PORTABLE_DIR_ENV, "1")
    assert paths.is_portable() is True
    assert paths.config_dir() == exe_dir / "SzVoxTapData" / "config"
    monkeypatch.delenv(paths.PORTABLE_DIR_ENV)
    (exe_dir / "SzVoxTapData").mkdir(exist_ok=True)
    (exe_dir / "SzVoxTapData" / paths.PORTABLE_MARKER).write_text("x", encoding="utf-8")
    assert paths.is_portable() is True


def test_portable_config_override_wins(monkeypatch, tmp_path):
    monkeypatch.setenv(paths.PORTABLE_DIR_ENV, "1")
    monkeypatch.setenv("VOXTAP_CONFIG_DIR", str(tmp_path / "custom"))
    assert paths.config_dir() == tmp_path / "custom"


# ---------------------------------------------------------------- 便携版 / 安装版
def test_installed_build_uses_appdata(monkeypatch, tmp_path):
    """无 portable.flag 的安装版：配置仍写 %APPDATA%\\szVoxTap。"""
    exe_dir = tmp_path / "installed"
    exe_dir.mkdir()
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(paths.sys, "executable", str(exe_dir / "szVoxTap.exe"))
    monkeypatch.delenv("VOXTAP_CONFIG_DIR", raising=False)
    monkeypatch.delenv("VOXTAP_DATA_DIR", raising=False)
    monkeypatch.delenv(paths.PORTABLE_DIR_ENV, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    assert paths.is_portable() is False
    assert paths.config_dir() == tmp_path / "appdata" / "szVoxTap"


def test_portable_flag_keeps_everything_beside_exe(monkeypatch, tmp_path):
    """zip 便携版：exe 旁有 portable.flag → 配置/插件/数据全进 SzVoxTapData。"""
    exe_dir = tmp_path / "portable"
    exe_dir.mkdir()
    (exe_dir / paths.PORTABLE_MARKER).write_text("portable", encoding="utf-8")
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(paths.sys, "executable", str(exe_dir / "szVoxTap.exe"))
    monkeypatch.delenv("VOXTAP_CONFIG_DIR", raising=False)
    monkeypatch.delenv("VOXTAP_DATA_DIR", raising=False)
    monkeypatch.delenv(paths.PORTABLE_DIR_ENV, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    assert paths.is_portable() is True
    data = exe_dir / "SzVoxTapData"
    assert paths.data_dir() == data
    assert paths.config_dir() == data / "config"
    # 安装版的 AppData 目录不应被创建
    assert not (tmp_path / "appdata").exists()


def test_portable_via_env_and_marker_in_data_dir(monkeypatch, tmp_path):
    exe_dir = tmp_path / "p2"
    exe_dir.mkdir()
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(paths.sys, "executable", str(exe_dir / "szVoxTap.exe"))
    monkeypatch.delenv("VOXTAP_CONFIG_DIR", raising=False)
    monkeypatch.delenv("VOXTAP_DATA_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv(paths.PORTABLE_DIR_ENV, "1")
    assert paths.is_portable() is True
    assert paths.config_dir() == exe_dir / "SzVoxTapData" / "config"
    monkeypatch.delenv(paths.PORTABLE_DIR_ENV)
    (exe_dir / "SzVoxTapData").mkdir(exist_ok=True)
    (exe_dir / "SzVoxTapData" / paths.PORTABLE_MARKER).write_text("x", encoding="utf-8")
    assert paths.is_portable() is True


def test_portable_config_override_wins(monkeypatch, tmp_path):
    monkeypatch.setenv(paths.PORTABLE_DIR_ENV, "1")
    monkeypatch.setenv("VOXTAP_CONFIG_DIR", str(tmp_path / "custom"))
    assert paths.config_dir() == tmp_path / "custom"
