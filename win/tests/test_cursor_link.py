"""光标位置回传：坐标读取/回中，以及「一行一个 JSON」的下发格式。

背景：飞鼠是相对映射，手机端只有拿到电脑光标坐标才能做重定位、一键回中、
卡边判定。HID 是单向的，所以这些能力全靠电脑端读坐标再回传；回传是 15Hz，
多个 JSON 会被 TCP 合并进一次 read，手机端按 \\n 切分，所以每条后面必须带换行。
"""
from __future__ import annotations

import asyncio

import pytest

from voxtap_win import inject
from voxtap_win.runtime import ServerRuntime


class _FakeUser32:
    def __init__(self, pos=(100, 200), size=(1920, 1080),
                 virtual=(0, 0, 1920, 1080)):
        self.pos = pos
        self.size = size
        self.virtual = virtual
        self.sets: list[tuple[int, int]] = []

    def GetCursorPos(self, ref):
        p = ref._obj
        p.x, p.y = self.pos
        return 1

    def SetCursorPos(self, x, y):
        self.sets.append((int(x), int(y)))
        self.pos = (int(x), int(y))
        return 1

    def GetSystemMetrics(self, index):
        if index == inject.SM_CXSCREEN:
            return self.size[0]
        if index == inject.SM_CYSCREEN:
            return self.size[1]
        return {
            inject.SM_XVIRTUALSCREEN: self.virtual[0],
            inject.SM_YVIRTUALSCREEN: self.virtual[1],
            inject.SM_CXVIRTUALSCREEN: self.virtual[2],
            inject.SM_CYVIRTUALSCREEN: self.virtual[3],
        }.get(index, 0)


@pytest.fixture()
def fake_user32(monkeypatch):
    fake = _FakeUser32()
    monkeypatch.setattr(inject, "user32", fake)
    return fake


def test_cursor_snapshot_carries_screen_size(fake_user32):
    snap = inject.cursor_snapshot()
    assert snap == {"x": 100, "y": 200, "w": 1920, "h": 1080}


def test_cursor_snapshot_uses_virtual_desktop_for_multi_monitor(monkeypatch):
    """副屏坐标（x 超过主屏宽）不能被夹成「永远贴右」——按虚拟桌面映射。"""
    fake = _FakeUser32(pos=(3307, 516), size=(1920, 1080),
                       virtual=(0, 0, 3840, 1080))
    monkeypatch.setattr(inject, "user32", fake)
    snap = inject.cursor_snapshot()
    assert snap["x"] == 3307
    assert snap["w"] == 3840
    # 归一化后仍在 0~1 之间，且明显在右半屏
    assert 0.8 < snap["x"] / snap["w"] < 1.0


def test_center_cursor_moves_to_screen_center(fake_user32):
    assert inject.center_cursor() is True
    assert fake_user32.sets == [(960, 540)]
    assert inject.get_cursor_pos() == (960, 540)


def test_set_cursor_pos_clamps_nothing_but_passes_through(fake_user32):
    assert inject.set_cursor_pos(0, 1079) is True
    assert fake_user32.sets == [(0, 1079)]


class _FakeServer:
    connected = True
    devices: list[dict] = []

    def __init__(self):
        self.sent: list[bytes] = []
        self.clients: list = []

    async def send(self, data: bytes, device_id=None) -> bool:
        self.sent.append(data)
        return True

    def watching_devices(self) -> list[str]:
        return [c.device_id for c in self.clients if getattr(c, "watching", False)]


def test_send_ctrl_is_newline_delimited():
    rt = ServerRuntime()
    rt._server = _FakeServer()

    async def go():
        await rt._send_ctrl({"cmd": "cursor", "x": 1, "y": 2})
        await rt._send_ctrl({"cmd": "airmouse", "cfg": {}})

    asyncio.run(go())
    assert all(line.endswith(b"\n") for line in rt._server.sent)
    # 手机端按行切分，两行必须能各自解出一个完整 JSON
    import json

    objs = [json.loads(line) for line in rt._server.sent]
    assert [o["cmd"] for o in objs] == ["cursor", "airmouse"]
