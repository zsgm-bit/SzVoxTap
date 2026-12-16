# -*- coding: utf-8 -*-
"""加密识别记录：加密落盘、搜索、导出、删除。"""
from __future__ import annotations

from voxtap_win import transcripts


def test_add_load_search_export_delete(tmp_path):
    store = transcripts.TranscriptStore(tmp_path)
    r1 = store.add("打开浏览器", engine="doubao_api", ok=True, how="type",
                   ts=1700000000)
    r2 = store.add("Hello world", engine="custom:eng_1", ok=False, how="paste",
                   ts=1700000100)
    assert r1 and r2
    rows = store.load()
    assert [r["text"] for r in rows] == ["打开浏览器", "Hello world"]
    assert store.search("浏览")[0]["id"] == r1["id"]
    assert store.search("hello")[0]["id"] == r2["id"]
    assert store.search("custom:eng_1")[0]["id"] == r2["id"]
    assert store.search("不存在") == []

    exported = store.export_text()
    assert "打开浏览器" in exported
    assert "Hello world" in exported

    # 文件内容不是明文
    raw = store.path.read_text(encoding="utf-8")
    assert "打开浏览器" not in raw
    assert "Hello world" not in raw
    assert len(raw.strip().splitlines()) == 2

    removed = store.delete([r1["id"]])
    assert removed == 1
    assert [r["text"] for r in store.load()] == ["Hello world"]

    assert store.clear() == 1
    assert store.load() == []


def test_tampered_line_is_ignored(tmp_path):
    store = transcripts.TranscriptStore(tmp_path)
    store.add("secret one", engine="doubao_api")
    store.add("secret two", engine="doubao_api")
    lines = store.path.read_text(encoding="utf-8").splitlines()
    # 篡改第一行密文的最后一个字符，第二行保持有效
    parts = lines[0].split(".")
    parts[1] = parts[1][:-2] + ("AA" if not parts[1].endswith("AA") else "BB")
    lines[0] = ".".join(parts)
    store.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    rows = store.load()
    assert [r["text"] for r in rows] == ["secret two"]


def test_export_rows_filtered(tmp_path):
    store = transcripts.TranscriptStore(tmp_path)
    store.add("first line", engine="e1")
    store.add("second line", engine="e2")
    rows = store.search("second")
    text = store.export_text(rows)
    assert "second line" in text
    assert "first line" not in text
