# -*- coding: utf-8 -*-
"""弱网指针抖动缓冲：把到达时间不均的增量攒够一个窗口后匀速吐出。

只处理光标位移（move）。目的是吸收弱网下的到达抖动，让注入节奏均匀；
**位移总量守恒**：窗口内 dx/dy 累加后一次性吐出，不插值、不重传、不回放。
"""
from __future__ import annotations

import time

DEFAULT_WINDOW_MS = 30.0


class PointerJitterBuffer:
    """按固定窗口合并 move 增量的抖动缓冲（纯逻辑，可单测）。

    - `push` 累加增量并记录本窗口首包时间；
    - `pop(now)` 仅在窗口已满且有累积量时吐出 `(dx, dy)`，否则 `None`；
    - `clear()` 丢弃未吐出的余量（链路断开/暂停/模式切换时调用，避免残量突然生效）。
    """

    def __init__(self, window_ms: float = DEFAULT_WINDOW_MS,
                 now=None) -> None:
        self.window_sec = max(0.0, float(window_ms)) / 1000.0
        self._now = now or time.monotonic
        self._dx = 0
        self._dy = 0
        self._pending = False
        self._opened_at = 0.0

    def push(self, dx: int, dy: int) -> None:
        try:
            dx = int(dx)
            dy = int(dy)
        except (TypeError, ValueError):
            return
        if dx == 0 and dy == 0:
            return
        now = self._now()
        if not self._pending:
            self._pending = True
            self._opened_at = now
        self._dx += dx
        self._dy += dy

    def pop(self, now=None) -> tuple[int, int] | None:
        if not self._pending:
            return None
        t = self._now() if now is None else now
        if t - self._opened_at + 1e-9 < self.window_sec:
            return None
        dx, dy = self._dx, self._dy
        self._dx = 0
        self._dy = 0
        self._pending = False
        return (dx, dy)

    def clear(self) -> None:
        self._dx = 0
        self._dy = 0
        self._pending = False

    @property
    def pending(self) -> bool:
        return self._pending

    @property
    def buffered(self) -> tuple[int, int]:
        return (self._dx, self._dy)
