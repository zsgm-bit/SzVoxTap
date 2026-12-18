# -*- coding: utf-8 -*-
"""更新检查/下载解压与版本显示：全部离线（假 opener / 临时 zip）。"""
from __future__ import annotations

import io
import json
import sys
import urllib.error
import zipfile

import pytest

from voxtap_win import __version__, buildinfo, updater


class _FakeResponse:
    def __init__(self, payload: bytes):
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._payload


def _release_json(**overrides) -> dict:
    data = {
        "tag_name": "v0.7.0",
        "html_url": "https://github.com/zsgm-bit/SzVoxTap/releases/tag/v0.7.0",
        "body": "修复版本显示与自动更新",
        "assets": [
            {"name": "szvoxap-macos.zip", "browser_download_url": "https://x/mac.zip", "size": 10},
            {"name": "szvoxap-windows.zip", "browser_download_url": "https://x/win.zip", "size": 2048},
        ],
    }
    data.update(overrides)
    return data


def test_parse_version_and_is_newer():
    assert updater.parse_version("v0.6.0") == (0, 6, 0)
    assert updater.parse_version("0.7") == (0, 7, 0)
    assert updater.parse_version("v1.2.3+build.9") == (1, 2, 3)
    assert updater.parse_version("v1.2.3-beta") == (1, 2, 3)
    assert updater.is_newer("v0.7.0", "0.6.0")
    assert not updater.is_newer("v0.6.0", "0.6.0")
    assert not updater.is_newer("v0.5.9", "0.6.0")
    assert updater.is_newer("v0.10.0", "v0.9.9")


def test_parse_release_and_select_windows_asset():
    release = updater.parse_release(_release_json())
    assert release.tag_name == "v0.7.0"
    asset = updater.select_windows_asset(release)
    assert asset is not None
    assert asset.name == "szvoxap-windows.zip"
    assert asset.url == "https://x/win.zip"
    assert asset.size == 2048


def test_select_windows_asset_falls_back_to_exe():
    release = updater.parse_release(_release_json(assets=[
        {"name": "szvoxap-android-debug-v0.7.0.apk", "browser_download_url": "https://x/a.apk"},
        {"name": "szvoxap-windows.exe", "browser_download_url": "https://x/win.exe"},
    ]))
    asset = updater.select_windows_asset(release)
    assert asset is not None and asset.name == "szvoxap-windows.exe"


def test_select_windows_asset_none_when_missing():
    release = updater.parse_release(_release_json(assets=[
        {"name": "szvoxap-android-debug-v0.7.0.apk", "browser_download_url": "https://x/a.apk"},
    ]))
    assert updater.select_windows_asset(release) is None


def test_parse_release_rejects_invalid():
    with pytest.raises(updater.UpdateError):
        updater.parse_release({"assets": []})
    with pytest.raises(updater.UpdateError):
        updater.parse_release("not a dict")  # type: ignore[arg-type]


def test_fetch_latest_release_with_fake_opener():
    payload = json.dumps(_release_json()).encode("utf-8")
    called = {}

    def fake_opener(url, timeout=15.0):
        called["url"] = url
        called["timeout"] = timeout
        return _FakeResponse(payload)

    release = updater.fetch_latest_release(opener=fake_opener, timeout=3.0)
    assert release.tag_name == "v0.7.0"
    assert release.notes.startswith("修复")
    assert called["url"].endswith("/repos/zsgm-bit/SzVoxTap/releases/latest")
    assert called["timeout"] == 3.0


def test_fetch_latest_release_error_messages():
    def not_found(url, timeout=15.0):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    with pytest.raises(updater.UpdateError, match="还没有发布"):
        updater.fetch_latest_release(opener=not_found)

    def offline(url, timeout=15.0):
        raise urllib.error.URLError("offline")

    with pytest.raises(updater.UpdateError, match="无法连接"):
        updater.fetch_latest_release(opener=offline)

    def bad_json(url, timeout=15.0):
        return _FakeResponse(b"{not json")

    with pytest.raises(updater.UpdateError, match="无法解析"):
        updater.fetch_latest_release(opener=bad_json)


def test_safe_extract_zip_finds_exe(tmp_path):
    zip_path = tmp_path / "update.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("szVoxTap_v0.7.0/szVoxTap_v0.7.0.exe", b"MZ")
        zf.writestr("szVoxTap_v0.7.0/_internal/data.txt", "x")
    exe = updater.safe_extract_zip(zip_path, tmp_path / "app")
    assert exe.name == "szVoxTap_v0.7.0.exe"
    assert exe.is_file()


def test_safe_extract_zip_rejects_path_traversal(tmp_path):
    zip_path = tmp_path / "evil.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("../evil.exe", b"MZ")
    with pytest.raises(updater.UpdateError, match="路径异常"):
        updater.safe_extract_zip(zip_path, tmp_path / "app")


def test_safe_extract_zip_rejects_bad_zip_and_missing_exe(tmp_path):
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")
    with pytest.raises(updater.UpdateError, match="损坏"):
        updater.safe_extract_zip(bad, tmp_path / "a")

    empty = tmp_path / "empty.zip"
    with zipfile.ZipFile(empty, "w") as zf:
        zf.writestr("readme.txt", "hi")
    with pytest.raises(updater.UpdateError, match="可执行文件"):
        updater.safe_extract_zip(empty, tmp_path / "b")


def test_install_update_downloads_and_extracts(tmp_path, monkeypatch):
    zip_path = tmp_path / "win.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("szVoxTap_v0.7.0/szVoxTap_v0.7.0.exe", b"MZ")
    asset = updater.Asset("szvoxap-windows.zip", "https://x/win.zip", 100)
    seen = {}

    def fake_download(url, dest, progress=None, timeout=30.0):
        seen["url"] = url
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(zip_path.read_bytes())
        if progress:
            progress(100, 100)
        return dest

    monkeypatch.setattr(updater, "download_file", fake_download)
    exe = updater.install_update(asset, tmp_path / "upd", progress=lambda g, t: None)
    assert seen["url"] == "https://x/win.zip"
    assert exe.name == "szVoxTap_v0.7.0.exe"
    assert (tmp_path / "upd" / "app") in exe.parents


def test_install_update_single_exe_asset(tmp_path, monkeypatch):
    asset = updater.Asset("szvoxap-windows.exe", "https://x/win.exe", 10)

    def fake_download(url, dest, progress=None, timeout=30.0):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"MZ")
        return dest

    monkeypatch.setattr(updater, "download_file", fake_download)
    exe = updater.install_update(asset, tmp_path / "upd")
    assert exe.name == "szvoxap-windows.exe"
    assert exe.read_bytes() == b"MZ"


def test_display_version_with_and_without_build_tag(monkeypatch):
    monkeypatch.delenv("VOX_BUILD_TAG", raising=False)
    assert not getattr(sys, "frozen", False)
    assert buildinfo.display_version() == "v" + __version__
    assert buildinfo.build_tag() == ""

    monkeypatch.setenv("VOX_BUILD_TAG", "20261217113523")
    assert buildinfo.display_version() == "v%s (20261217113523)" % __version__
    assert buildinfo.build_tag() == "20261217113523"
