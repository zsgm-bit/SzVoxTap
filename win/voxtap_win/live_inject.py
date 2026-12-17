# -*- coding: utf-8 -*-
"""识别直接上屏（live inject）：把流式识别的中间结果增量写进当前输入框。

参考 DoubaoVoiceIME-live-inject 的 live_inject 思路：
- 中间结果到来时先和已上屏文本比较，只退格删掉不一致的尾部，再输入新增部分；
- 识别结束时只补最终修正（标点、热词、智能整理等）造成的差异，不重复整段注入；
- 取消 / 转交米家时把已上屏部分退格撤回；
- 状态变化加锁，ASR 回调线程与收尾 / 取消流程可安全并发调用。

纯逻辑 + 平台适配器，不依赖 Win32，便于单测。
"""
from __future__ import annotations

import logging
import threading

LOG = logging.getLogger("voxtap.live")


def utf16_len(text: str) -> int:
    """UTF-16 码元数：退格按码元删除，emoji 等代理对占 2 个。"""
    return len((text or "").encode("utf-16-le", "ignore")) // 2


def common_prefix_len(a: str, b: str) -> int:
    """两个字符串的最长公共前缀长度（按字符）。"""
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def diff_update(committed: str, text: str) -> tuple[int, str]:
    """从已上屏文本 committed 增量更新到 text：返回 (退格码元数, 新增文本)。"""
    committed = committed or ""
    text = text or ""
    if text == committed:
        return 0, ""
    common = common_prefix_len(committed, text)
    return utf16_len(committed[common:]), text[common:]


class LiveInjector:
    """一次语音会话的实时上屏状态机。"""

    def __init__(self, adapter, target: dict | None = None):
        self.adapter = adapter
        self.target = target
        self._lock = threading.Lock()
        self._committed = ""
        self._active = True
        self._failed = False
        self._aborted = False

    # ---- 状态查询 ----
    @property
    def committed(self) -> str:
        with self._lock:
            return self._committed

    @property
    def has_committed(self) -> bool:
        with self._lock:
            return bool(self._committed)

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active and not self._failed and not self._aborted

    @property
    def failed(self) -> bool:
        with self._lock:
            return self._failed

    @property
    def aborted(self) -> bool:
        with self._lock:
            return self._aborted

    # ---- 内部：按适配器能力发送按键 / 文字 ----
    def _backspace(self, n: int) -> bool:
        if n <= 0:
            return True
        adapter = self.adapter
        fn = getattr(adapter, "backspace", None)
        try:
            if callable(fn):
                return bool(fn(n))
            for _ in range(n):
                if not adapter.send_vk_sequence([0x08]):
                    return False
            return True
        except Exception:
            return False

    def _type(self, text: str) -> bool:
        if not text:
            return True
        try:
            res = self.adapter.inject_text(text, "type")
        except Exception:
            return False
        if isinstance(res, tuple):
            return bool(res[0]) if res else False
        return bool(res)

    def _target_ok(self) -> bool:
        if self.target is None:
            return True
        try:
            check = getattr(self.adapter, "same_target", None)
            if not callable(check):
                return True
            return bool(check(self.target))
        except Exception:
            return True

    # ---- 对外接口 ----
    def update(self, text: str) -> bool:
        """把最新文本增量同步到输入框；返回 True 表示当前屏幕已是 text。"""
        if not isinstance(text, str):
            return False
        with self._lock:
            if not self._active or self._failed or self._aborted:
                return False
            if not self._target_ok():
                self._aborted = True
                self._active = False
                LOG.info("live inject abort: target focus changed")
                return False
            if text == self._committed:
                return True
            backs, addition = diff_update(self._committed, text)
            if backs and not self._backspace(backs):
                self._failed = True
                return False
            if addition and not self._type(addition):
                self._failed = True
                return False
            self._committed = text
            return True

    def deactivate(self) -> str:
        """结束实时写入（不撤回已上屏文字），返回已上屏文本。"""
        with self._lock:
            self._active = False
            return self._committed

    def rollback(self) -> bool:
        """退格撤回已上屏的文字；返回是否撤回成功。"""
        with self._lock:
            committed = self._committed
            self._active = False
            self._aborted = True
            if not committed:
                return True
            ok = self._backspace(utf16_len(committed))
            if ok:
                self._committed = ""
            else:
                self._failed = True
            return ok
