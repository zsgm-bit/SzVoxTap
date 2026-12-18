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
