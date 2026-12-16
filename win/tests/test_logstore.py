# -*- coding: utf-8 -*-
"""日志保留期清理测试。"""
from __future__ import annotations

from datetime import datetime

from voxtap_win import logstore


def test_prune_log_text_keeps_recent_lines():
    now = datetime(2026, 12, 16, 12, 0, 0)
    text = (
        "header without date\n"
        "2026-11-01 10:00:00  old line 1\n"
        "2026-11-15 10:00:00  edge old\n"
        "2026-11-16 10:00:00  cutoff day\n"
        "2026-12-16 09:00:00  today\n"
    )
    kept, removed = logstore.prune_log_text(text, 30, now=now)
    # 30 天前 = 2026-11-16，早于该日期的行删除
    assert removed == 2
    assert "header without date" in kept
    assert "old line 1" not in kept
    assert "edge old" not in kept
    assert "cutoff day" in kept
    assert "today" in kept


def test_prune_zero_days_means_keep_forever():
    text = "2020-01-01 old\n2026-12-16 new\n"
    kept, removed = logstore.prune_log_text(text, 0)
    assert removed == 0
    assert kept == text


def test_prune_log_file_and_dir(tmp_path):
    (tmp_path / "voxtap.log").write_text(
        "2020-01-01 old\n2026-12-16 new\n", encoding="utf-8")
    (tmp_path / "diag.log.1").write_text(
        "2020-01-02 old2\n2026-12-16 new2\n", encoding="utf-8")
    removed = logstore.prune_log_dir(
        tmp_path, ("voxtap.log", "diag.log"), 7, now=datetime(2026, 12, 16))
    assert removed == 2
    assert (tmp_path / "voxtap.log").read_text(encoding="utf-8") == (
        "2026-12-16 new\n")
    assert (tmp_path / "diag.log.1").read_text(encoding="utf-8") == (
        "2026-12-16 new2\n")
    # 不存在的文件不报错
    assert logstore.prune_log_file(tmp_path / "missing.log", 7) == 0


def test_redact_secrets_masks_tokens():
    raw = ('{"name": "x", "token": "sk-123456", "api_key": "abc",'
           ' "url": "http://example"}')
    masked = logstore.redact_secrets(raw)
    assert "sk-123456" not in masked
    assert "abc" not in masked
    assert '"token": "***"' in masked
    assert '"api_key": "***"' in masked
    assert "http://example" in masked
