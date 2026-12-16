"""鼠标按键注入的标志位回归测试。

历史 bug：`mouse_button` 只区分 right，其余键名（含 middle）一律当左键，
导致手机端「中键」在电脑上实际是左键。这里锁死三个主键 + 侧键的映射。
"""
from __future__ import annotations

import pytest

from voxtap_win import inject


@pytest.fixture()
def captured(monkeypatch):
    """拦截 _send，记录每次注入的 dwFlags 与 mouseData。"""
    events: list[tuple[int, int]] = []

    def fake_send(items):
        for it in items:
            events.append((it.u.mi.dwFlags, it.u.mi.mouseData))
        return True

    monkeypatch.setattr(inject, "_send", fake_send)
    return events


@pytest.mark.parametrize(
    "name,down_flag,up_flag",
    [
        ("left", inject.MOUSEEVENTF_LEFTDOWN, inject.MOUSEEVENTF_LEFTUP),
        ("middle", inject.MOUSEEVENTF_MIDDLEDOWN, inject.MOUSEEVENTF_MIDDLEUP),
        ("right", inject.MOUSEEVENTF_RIGHTDOWN, inject.MOUSEEVENTF_RIGHTUP),
    ],
)
def test_three_main_buttons(captured, name, down_flag, up_flag):
    inject.mouse_button(name, True)
    inject.mouse_button(name, False)
    assert [f for f, _ in captured] == [down_flag, up_flag]


@pytest.mark.parametrize("name,data", [("back", 1), ("forward", 2)])
def test_side_buttons(captured, name, data):
    inject.mouse_button(name, True)
    inject.mouse_button(name, False)
    assert [f for f, _ in captured] == [inject.MOUSEEVENTF_XDOWN, inject.MOUSEEVENTF_XUP]
    assert [d for _, d in captured] == [data, data]


def test_middle_is_not_left(captured):
    """回归点：中键绝不能退化成左键。"""
    inject.mouse_button("middle", True)
    flags = [f for f, _ in captured]
    assert inject.MOUSEEVENTF_LEFTDOWN not in flags
    assert flags == [inject.MOUSEEVENTF_MIDDLEDOWN]


def test_unknown_name_falls_back_to_left(captured):
    inject.mouse_button("whatever", True)
    assert [f for f, _ in captured] == [inject.MOUSEEVENTF_LEFTDOWN]


def test_scroll_wheel_uses_wheel_delta_units(captured):
    """上层滚轮档位 ×120 才是 WM_MOUSEWHEEL 的滚动量（1 档 = 120）。"""
    assert inject.scroll_wheel(2) is True
    assert inject.scroll_wheel(-1, horizontal=True) is True
    flags = [f for f, _ in captured]
    assert flags == [inject.MOUSEEVENTF_WHEEL, inject.MOUSEEVENTF_HWHEEL]
    assert captured[0][1] & 0xFFFFFFFF == 240
    assert captured[1][1] & 0xFFFFFFFF == ((-120) & 0xFFFFFFFF)
    # 不足一档的 0 档位不发空事件
    captured.clear()
    assert inject.scroll_wheel(0) is True
    assert captured == []
