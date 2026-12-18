# -*- coding: utf-8 -*-
"""识别结果后处理：热词替换 → 标点格式 → （可选）豆包智能整理。"""
from __future__ import annotations

import hashlib
import importlib
import re
from pathlib import Path

from .asr import ensure_upstream

PUNCT_MODES = ("keep_all", "remove_period", "remove_trailing", "space_replace")

_TRAIL_PERIOD_RE = re.compile(r"(.*?)[。.]+$")
_TRAIL_PUNCT_RE = re.compile(r"(.*?)[。．.，,！!？?；;：:、]+$")
_REPLACE_PUNCT = "，。！？；：、,.!?;:"


def load_hotwords(path: str | Path | None) -> list[tuple[str, str]]:
    """读取热词文件，每行 `原文 -> 替换为`（支持 => 和 →），# 开头忽略。"""
    if not path:
        return []
    file = Path(path)
    if not file.is_file():
        return []
    rules: list[tuple[str, str]] = []
    for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for sep in ("->", "=>", "→"):
            if sep in line:
                src, _, dst = line.partition(sep)
                src, dst = src.strip(), dst.strip()
                if src:
                    rules.append((src, dst))
                break
    rules.sort(key=lambda item: len(item[0]), reverse=True)
    return rules


def format_text(text: str, punctuation: str = "keep_all") -> str:
    text = (text or "").strip()
    if not text or punctuation not in PUNCT_MODES:
        return text
    if punctuation == "keep_all":
        return text
    if punctuation == "remove_period":
        return "\n".join(_TRAIL_PERIOD_RE.sub(r"\1", line.rstrip())
                         for line in text.split("\n")).strip()
    if punctuation == "remove_trailing":
        return "\n".join(_TRAIL_PUNCT_RE.sub(r"\1", line.rstrip())
                         for line in text.split("\n")).strip()
    # space_replace：把标点替换为空格
    text = text.translate({ord(ch): " " for ch in _REPLACE_PUNCT})
    text = re.sub(r"[ \t]+", " ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


class PostProc:
    def __init__(self, hotwords_path: str | Path | None = None,
                 punctuation: str = "keep_all"):
        self.punctuation = punctuation if punctuation in PUNCT_MODES else "keep_all"
        self.hotwords_path = Path(hotwords_path) if hotwords_path else None
        self.rules: list[tuple[str, str]] = []
        self._sig: tuple[int, int, bytes] | None = None
        self.refresh(force=True)

    def refresh(self, force: bool = False) -> None:
        """热词文件有改动时自动重载；「打开热词文件」保存后下次识别即生效。"""
        if self.hotwords_path is None:
            if force or self._sig is not None or self.rules:
                self._sig = None
                self.rules = []
            return
        try:
            raw = self.hotwords_path.read_bytes()
            st = self.hotwords_path.stat()
            # 除 mtime/size 外再加内容摘要：NTFS 时间戳粒度较粗，同长度等长替换
            # （szVoxTap -> VoxTapOK）可能在同一个时间片内完成，只看 mtime+size 会漏重载。
            sig: tuple[int, int, bytes] | None = (
                st.st_mtime_ns, len(raw), hashlib.blake2b(raw, digest_size=8).digest())
        except OSError:
            sig = None
        if not force and sig == self._sig:
            return
        self._sig = sig
        self.rules = load_hotwords(self.hotwords_path) if sig is not None else []

    def apply(self, text: str) -> str:
        self.refresh()
        for src, dst in self.rules:
            text = text.replace(src, dst)
        return format_text(text, self.punctuation)

    def organize(self, text: str, timeout: float = 15.0) -> tuple[str, str]:
        """豆包智能整理，返回 (kind, text)；kind = rewrite | same | error。"""
        if not text.strip():
            return "same", text
        try:
            ensure_upstream()
            api_smart = importlib.import_module("api_smart")
            content, no_rewrite = api_smart.organize(text, timeout=timeout)
        except Exception as exc:
            return "error", str(exc)
        if no_rewrite:
            return "same", ""
        content = content.replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
        content = re.sub(r"\n{3,}", "\n\n", content).strip()
        return ("rewrite", content) if content else ("same", "")
