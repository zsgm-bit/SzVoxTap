# -*- coding: utf-8 -*-
"""MAC 全屏固定键 / Fn 面板自定义键的语义宏测试。"""
from __future__ import annotations

import voxtap_win.keymap as keymap
from voxtap_win import inject


class _FakeAdapter:
    name = "windows"

    def __init__(self):
        self.macros = []
        self.seqs = []

    def send_macro(self, name):
        self.macros.append(name)
        return name in keymap.DEFAULTS or name in (
            "explorer", "show_desktop", "desktop", "backspace",
            "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9",
            "f10", "f11", "f12", "del")

    def send_vk_sequence(self, vks):
        self.seqs.append(list(vks))
        return True


def test_macro_keys_cover_mac_layout_and_fn_keys():
    assert inject.MACRO_KEYS["explorer"] == (0x5B, 0x45)       # Win+E
    assert inject.MACRO_KEYS["show_desktop"] == (0x5B, 0x44)   # Win+D
    assert inject.MACRO_KEYS["desktop"] == (0x5B, 0x44)
    for i in range(12):
        assert inject.MACRO_KEYS["f%d" % (i + 1)] == (0x70 + i,)
    assert inject.MACRO_KEYS["del"] == (0x2E,)
    assert inject.MACRO_KEYS["backspace"] == (0x08,)


def test_keymap_send_falls_back_to_semantic_macro_for_unknown_buttons(tmp_path, monkeypatch):
    km = keymap.KeyMap(path=tmp_path / "keymap.json")
    fake = _FakeAdapter()
    monkeypatch.setattr(keymap, "get_adapter", lambda: fake)

    assert km.send("explorer") is True
    assert km.send("show_desktop") is True
    assert km.send("f5") is True
    assert km.send("backspace") is True
    assert fake.macros == ["explorer", "show_desktop", "f5", "backspace"]
    assert fake.seqs == []


def test_keymap_send_unknown_macro_still_returns_false(tmp_path, monkeypatch):
    km = keymap.KeyMap(path=tmp_path / "keymap.json")
    fake = _FakeAdapter()
    monkeypatch.setattr(keymap, "get_adapter", lambda: fake)
    assert km.send("no_such_key") is False
    # 带 .long 的未知键不回落语义宏
    assert km.send("f5.long") is False


def test_keymap_send_uses_user_binding_before_macro(tmp_path, monkeypatch):
    km = keymap.KeyMap(path=tmp_path / "keymap.json")
    fake = _FakeAdapter()
    monkeypatch.setattr(keymap, "get_adapter", lambda: fake)
    km.set("custom1", "tap", [0x42])
    km.send("custom1")
    assert fake.seqs == [[0x42]]
    assert fake.macros == []
