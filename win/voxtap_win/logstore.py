# -*- coding: utf-8 -*-
"""日志文件的保留期清理（按行首日期裁剪，供后台定期执行）。"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from pathlib import Path

_DATE_RE = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})\b")


def prune_log_text(text: str, days: int,
                   now: datetime | None = None) -> tuple[str, int]:
    """只保留最近 `days` 天的行；`days <= 0` 表示永久保留。

    没有日期前缀的行（表头、空行等）原样保留。返回 (新文本, 删除行数)。
    """
    if days <= 0 or not text:
        return text, 0
    now = now or datetime.now()
    cutoff = (now - timedelta(days=days)).date()
    kept: list[str] = []
    removed = 0
    for line in text.splitlines(keepends=True):
        m = _DATE_RE.match(line)
        if not m:
            kept.append(line)
            continue
        try:
            day = datetime(int(m.group(1)), int(m.group(2)),
                           int(m.group(3))).date()
        except ValueError:
            kept.append(line)
            continue
        if day < cutoff:
            removed += 1
        else:
            kept.append(line)
    return "".join(kept), removed


def prune_log_file(path: Path, days: int,
                   now: datetime | None = None) -> int:
    """按保留天数裁剪单个日志文件，返回删除的行数。文件缺失/失败返回 0。"""
    if days <= 0:
        return 0
    try:
        path = Path(path)
        if not path.is_file():
            return 0
        raw = path.read_text(encoding="utf-8", errors="replace")
        new_text, removed = prune_log_text(raw, days, now=now)
        if removed:
            path.write_text(new_text, encoding="utf-8")
        return removed
    except Exception:
        return 0


def prune_log_dir(directory: Path, names: tuple[str, ...], days: int,
                  now: datetime | None = None) -> int:
    """裁剪目录下的指定日志文件及 `.1` 轮转文件，返回删除总行数。"""
    if days <= 0:
        return 0
    base = Path(directory)
    total = 0
    for name in names:
        for fname in (name, name + ".1"):
            total += prune_log_file(base / fname, days, now=now)
    return total


_SECRET_RE = re.compile(
    r'("(?:token|api_key|apiKey|password|secret)"\s*:\s*")[^"]*(")')


def redact_secrets(text: str) -> str:
    """导出配置时把 token / API Key 等敏感字段打码。"""
    return _SECRET_RE.sub(r"\1***\2", text)


def file_age_seconds(path: Path, now: float | None = None) -> float:
    """文件最后修改距今秒数（不存在返回 -1），用于轮转判断。"""
    try:
        return (now or time.time()) - Path(path).stat().st_mtime
    except OSError:
        return -1.0
