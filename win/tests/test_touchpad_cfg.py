# -*- coding: utf-8 -*-
"""触控板参数：两端配置项一致，按设备隔离。"""
from __future__ import annotations

from voxtap_win import touchpad


def test_defaults_match_phone(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    cfg = touchpad.load_config()
    # 与手机端「手势与指针」默认值一致
    assert cfg["sensitivity"] == 2.5
    assert cfg["longPressMs"] == 500
    assert cfg["longPressAction"] == "right"
    assert cfg["twoFingerClick"] == "right"
    assert cfg["threeFingerClick"] == "middle"


def test_clamp_and_step(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    cfg = touchpad.save_config({
        "sensitivity": 9.9,          # 上限 3.0
        "longPressMs": 1234,         # 落到 1200（100ms 档）
        "longPressAction": "xxx",    # 非法值回默认
        "twoFingerClick": "right",
        "threeFingerClick": "middle",
    }, "dev-a")
    assert cfg["sensitivity"] == 3.0
    assert cfg["longPressMs"] == 1200
    assert cfg["longPressAction"] == "right"
    assert cfg["twoFingerClick"] == "right"
    assert cfg["threeFingerClick"] == "middle"


def test_per_device_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    touchpad.save_config({"sensitivity": 1.0}, "phone")
    touchpad.save_config({"sensitivity": 3.0}, "tablet")
    assert touchpad.load_config("phone")["sensitivity"] == 1.0
    assert touchpad.load_config("tablet")["sensitivity"] == 3.0

    # 新设备没存过 → 全局默认
    touchpad.save_config({"sensitivity": 2.0})
    assert touchpad.load_config("fresh")["sensitivity"] == 2.0
    assert touchpad.device_config_path("fresh").exists() is False


def test_to_phone_fields_match_dart_side(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    out = touchpad.to_phone(touchpad.load_config())
    # 这些 key 必须和 transport_service.dart 里 touchpad 分支一一对应
    assert set(out) == {"sensitivity", "longPressMs", "longPressAction",
                        "twoFingerClick", "threeFingerClick"}
