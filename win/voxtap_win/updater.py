# -*- coding: utf-8 -*-
"""GitHub Release 更新检查与下载安装（纯标准库，不依赖 Qt，便于单测）。"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

REPO = "zsgm-bit/SzVoxTap"
RELEASES_PAGE = "https://github.com/%s/releases/latest" % REPO
API_LATEST = "https://api.github.com/repos/%s/releases/latest" % REPO
USER_AGENT = "szVoxTap-updater"


class UpdateError(Exception):
    """检查/下载更新失败；消息可直接展示给用户。"""


@dataclass
class Asset:
    name: str
    url: str
    size: int = 0


@dataclass
class Release:
    tag_name: str
    html_url: str
    assets: list[Asset] = field(default_factory=list)
    notes: str = ""


def parse_version(text: str) -> tuple[int, int, int]:
    """解析语义版本：允许 v 前缀、+build 元数据、-pre 后缀；缺段补 0。"""
    raw = str(text or "").strip()
    if raw[:1] in ("v", "V"):
        raw = raw[1:]
    raw = raw.split("+", 1)[0].split("-", 1)[0]
    nums: list[int] = []
    for part in raw.split(".")[:3]:
        found = re.match(r"\d+", part.strip())
        nums.append(int(found.group(0)) if found else 0)
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2]


def is_newer(latest: str, current: str) -> bool:
    """latest 的语义版本是否严格高于 current。"""
    return parse_version(latest) > parse_version(current)


def parse_release(data: dict) -> Release:
    if not isinstance(data, dict) or not data.get("tag_name"):
        raise UpdateError("GitHub 返回的 Release 数据格式不正确")
    assets: list[Asset] = []
    for item in data.get("assets") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or "").strip()
        if not name or not url:
            continue
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        assets.append(Asset(name=name, url=url, size=size))
    return Release(
        tag_name=str(data.get("tag_name") or "").strip(),
        html_url=str(data.get("html_url") or RELEASES_PAGE),
        assets=assets,
        notes=str(data.get("body") or ""),
    )


def select_windows_asset(release: Release) -> Asset | None:
    """优先选 Windows 压缩包；没有则退回 Windows 单文件 exe。"""
    zips = [a for a in release.assets
            if a.name.lower().endswith(".zip") and "windows" in a.name.lower()]
    if zips:
        return zips[0]
    exes = [a for a in release.assets
            if a.name.lower().endswith(".exe") and "windows" in a.name.lower()]
    return exes[0] if exes else None


def _urlopen(url: str, timeout: float = 15.0):
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    })
    return urllib.request.urlopen(req, timeout=timeout)


def fetch_latest_release(opener=_urlopen, timeout: float = 15.0) -> Release:
    """读取 GitHub 最新 Release（仅公开 API，无需 token）。"""
    try:
        with opener(API_LATEST, timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError("仓库还没有发布任何 Release") from exc
        if exc.code == 403:
            raise UpdateError("GitHub API 访问受限（HTTP 403），请稍后重试") from exc
        raise UpdateError("检查更新失败：GitHub 返回 HTTP %s" % exc.code) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise UpdateError("无法连接 GitHub：%s" % reason) from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise UpdateError("GitHub 返回数据无法解析") from exc
    return parse_release(data)


def download_file(url: str, dest: Path, progress=None,
                  timeout: float = 60.0, retries: int = 3) -> Path:
    """流式下载到 dest；支持超时重试 + Range 断点续传，不因一次卡顿丢掉全部进度。

    progress(已下载字节, 总字节) 可为 None。
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    last_exc: Exception | None = None
    for attempt in range(max(1, retries)):
        got = part.stat().st_size if part.is_file() else 0
        headers = {"User-Agent": USER_AGENT}
        if got > 0:
            headers["Range"] = "bytes=%d-" % got
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp, \
                    part.open("ab" if got and resp.status == 206 else "wb") as fh:
                if resp.status != 206:
                    got = 0
                total = int(resp.headers.get("Content-Length") or 0)
                if resp.status == 206:
                    total += got
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    got += len(chunk)
                    if progress is not None:
                        progress(got, total)
            if got <= 0:
                raise UpdateError("下载更新失败：文件为空")
            part.replace(dest)
            return dest
        except urllib.error.HTTPError as exc:
            if exc.code not in (408, 429, 500, 502, 503, 504):
                _quiet_unlink(part)
                raise UpdateError("下载更新失败：HTTP %s" % exc.code) from exc
            last_exc = exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
        # 保留 .part，下一次从断点继续；最后一次失败才清理
        if attempt == max(1, retries) - 1:
            _quiet_unlink(part)
    reason = getattr(last_exc, "reason", last_exc) or "网络中断"
    raise UpdateError("下载更新失败：%s" % reason)


def _quiet_unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def find_launch_exe(root: Path) -> Path | None:
    """在解压目录中寻找启动 exe：优先名称含 szvoxtap 的。"""
    root = Path(root)
    exes = [p for p in root.rglob("*")
            if p.is_file() and p.suffix.lower() == ".exe"]
    if not exes:
        return None
    preferred = [p for p in exes if "szvoxtap" in p.name.lower()]
    pool = preferred or exes
    pool.sort(key=lambda p: (len(p.relative_to(root).parts), p.name.lower()))
    return pool[0]


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> Path:
    """防路径穿越地解压 zip，并返回可启动的 exe。"""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    root = dest_dir.resolve()
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                target = (dest_dir / info.filename).resolve()
                if target != root and root not in target.parents:
                    raise UpdateError("更新包路径异常：%s" % info.filename)
            zf.extractall(dest_dir)
    except zipfile.BadZipFile as exc:
        raise UpdateError("更新包已损坏（不是有效的 zip）") from exc
    exe = find_launch_exe(dest_dir)
    if exe is None:
        raise UpdateError("更新包中没有找到可执行文件")
    return exe


def install_update(asset: Asset, update_dir: Path, progress=None) -> Path:
    """下载并准备更新，返回应启动的新版本 exe 路径。"""
    update_dir = Path(update_dir)
    update_dir.mkdir(parents=True, exist_ok=True)
    name = Path(asset.name).name or "update.zip"
    if not name.lower().endswith((".zip", ".exe")):
        name = "update.zip"
    target = download_file(asset.url, update_dir / name, progress=progress)
    if target.suffix.lower() == ".exe":
        return target
    return safe_extract_zip(target, update_dir / "app")
