# -*- coding: utf-8 -*-
"""识别后处理：标点格式、热词文件解析与热重载。"""
from __future__ import annotations

import os

import os

from voxtap_win.postproc import PostProc, format_text, load_hotwords


def test_format_text_punctuation_modes():
    assert format_text("你好。", "keep_all") == "你好。"
    assert format_text("你好。", "remove_period") == "你好"
    # 只去掉句末句号，问号/感叹号保留
    assert format_text("你好？", "remove_period") == "你好？"
    assert format_text("你好！", "remove_trailing") == "你好"
    assert format_text("你好？", "remove_trailing") == "你好"
    assert format_text("你好。", "remove_trailing") == "你好"
    # 多行逐行处理
    assert format_text("第一句。\n第二句！", "remove_trailing") == "第一句\n第二句"
    # 空格代替标点
    assert format_text("你好，世界！", "space_replace") == "你好 世界"
    # 未知模式 / 空文本按原样返回
    assert format_text("  你好。  ", "unknown") == "你好。"
    assert format_text("", "remove_period") == ""


def test_load_hotwords_separators_comments_and_longest_first(tmp_path):
    path = tmp_path / "hotwords.txt"
    path.write_text(
        "# 注释行\n"
        "a -> b\n"
        "ab => c\n"
        "x → y\n"
        "\n"
        "  a -> z  \n",
        encoding="utf-8",
    )
    rules = load_hotwords(path)
    assert ("ab", "c") in rules
    assert ("a", "b") in rules and ("x", "y") in rules
    # 较长规则优先
    assert rules[0] == ("ab", "c")
    assert len(rules) == 4
    # 不存在的路径返回空规则
    assert load_hotwords(tmp_path / "missing.txt") == []
    assert load_hotwords(None) == []


def test_postproc_applies_longest_hotword_first(tmp_path):
    path = tmp_path / "hotwords.txt"
    path.write_text("abc -> X\nab -> Y\n", encoding="utf-8")
    post = PostProc(path, "keep_all")
    assert post.apply("abc ab") == "X Y"


def test_postproc_reloads_when_hotwords_file_changes(tmp_path):
    path = tmp_path / "hotwords.txt"
    path.write_text("vox tap -> szVoxTap\n", encoding="utf-8")
    post = PostProc(path, "keep_all")
    assert post.apply("vox tap") == "szVoxTap"
    # 大小变化触发重载（修改文件后下次识别即生效）
    path.write_text("vox tap -> VoxTapOK\n", encoding="utf-8")
    assert post.apply("vox tap") == "VoxTapOK"
    # 文件被删除后规则清空
    path.unlink()
    assert post.apply("vox tap") == "vox tap"


def test_postproc_reloads_same_size_and_same_mtime(tmp_path):
    """等长替换且 mtime 未变（NTFS 粗粒度）也必须重载，防 CI 偶发漏判。"""
    path = tmp_path / "hotwords.txt"
    path.write_text("vox tap -> szVoxTap\n", encoding="utf-8")
    post = PostProc(path, "keep_all")
    st = path.stat()
    path.write_text("vox tap -> VoxTapOK\n", encoding="utf-8")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert path.stat().st_size == st.st_size
    assert path.stat().st_mtime_ns == st.st_mtime_ns
    assert post.apply("vox tap") == "VoxTapOK"


def test_postproc_reloads_same_size_and_same_mtime(tmp_path):
    """等长替换且 mtime 未变（NTFS 粗粒度）也必须重载，防 CI 偶发漏判。"""
    path = tmp_path / "hotwords.txt"
    path.write_text("vox tap -> szVoxTap\n", encoding="utf-8")
    post = PostProc(path, "keep_all")
    st = path.stat()
    path.write_text("vox tap -> VoxTapOK\n", encoding="utf-8")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert path.stat().st_size == st.st_size
    assert path.stat().st_mtime_ns == st.st_mtime_ns
    assert post.apply("vox tap") == "VoxTapOK"


def test_postproc_without_hotwords_is_identity_plus_formatting():
    post = PostProc(None, "remove_period")
    assert post.apply("你好。") == "你好"
