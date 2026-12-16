# -*- coding: utf-8 -*-
"""识别结果后处理：热词替换 → 标点格式 → （可选）豆包智能整理。"""
from __future__ import annotations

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
        return "\n".join(_TRAIL_PERIOD_RE.sub(r"\1", line.rstrip())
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
        self.rules = load_hotwords(hotwords_path)

    def apply(self, text: str) -> str:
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
