# -*- coding: utf-8 -*-
"""统一设备配置：默认值、往返、隔离、旧配置兼容与下发。"""
from __future__ import annotations

import asyncio

from voxtap_win import airmouse, device_profile, touchpad
from voxtap_win.runtime import ServerRuntime


def _isolated(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("VOXTAP_CONFIG_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))


def test_defaults_are_complete_and_match_phone(tmp_path, monkeypatch):
    _isolated(monkeypatch, tmp_path)
    cfg = device_profile.load_profile("dev-a")
    assert set(device_profile.DEFAULTS).issubset(cfg)
    assert cfg["airSensitivity"] == 2.6
    assert cfg["airSmoothing"] == 0.55
    assert cfg["sensitivity"] == 2.5
    assert cfg["longPressMs"] == 500
    assert cfg["platformMode"] == "win"
    assert cfg["scrollSpeed"] == 1.0
    assert cfg["multiFingerGestures"] is True
    assert cfg["threeFingerDrag"] is False
    assert cfg["hapticLevel"] == "system"
    assert cfg["fourLeftAction"] == "space_left"
    assert len(cfg["leftSideKeys"]) == len(cfg["rightSideKeys"]) == 3


def test_roundtrip_and_device_isolation(tmp_path, monkeypatch):
    _isolated(monkeypatch, tmp_path)
    a = device_profile.save_profile("dev-a", {
        "airSensitivity": 4.2,
        "scrollSpeed": 1.8,
        "fourLeftAction": "voice",
        "rightSideKeys": [
            {"enabled": False, "action": "esc"},
            {"enabled": True, "action": "custom2"},
            {"enabled": True, "action": "tab"},
        ],
    })
    device_profile.save_profile("dev-b", {"airSensitivity": 1.5})

    got_a = device_profile.load_profile("dev-a")
    got_b = device_profile.load_profile("dev-b")
    assert got_a == a
    assert got_a["airSensitivity"] == 4.2
    assert got_a["scrollSpeed"] == 1.8
    assert got_a["fourLeftAction"] == "voice"
    assert got_a["rightSideKeys"][0] == {"enabled": False, "action": "esc"}
    assert got_b["airSensitivity"] == 1.5
    assert got_b["scrollSpeed"] == 1.0
    assert device_profile.load_profile("fresh")["airSensitivity"] == 2.6

    # 设备 id 不能逃出配置目录
    path = device_profile.device_config_path("../../evil")
    assert path.parent.name == "devices"
    assert path.name.endswith(".profile.json")


def test_legacy_per_device_files_are_compatible(tmp_path, monkeypatch):
    _isolated(monkeypatch, tmp_path)
    airmouse.save_config({
        "sensitivity": 3.3, "smoothing": 0.2,
        "invertY": True, "arrowColor": "#AABBCC",
    }, "legacy")
    touchpad.save_config({
        "sensitivity": 1.7, "longPressMs": 700,
        "threeFingerClick": "lookup",
    }, "legacy")

    cfg = device_profile.load_profile("legacy")
    assert cfg["airSensitivity"] == 3.3
    assert cfg["airSmoothing"] == 0.2
    assert cfg["airInvertY"] is True
    assert cfg["arrowColor"] == "#AABBCC"
    assert cfg["sensitivity"] == 1.7
    assert cfg["longPressMs"] == 700
    assert cfg["threeFingerClick"] == "lookup"

    # 旧 API 不受影响
    assert airmouse.load_config("legacy")["sensitivity"] == 3.3
    assert touchpad.load_config("legacy")["sensitivity"] == 1.7


def test_to_phone_is_flat_and_converts_color(tmp_path, monkeypatch):
    _isolated(monkeypatch, tmp_path)
    cfg = device_profile.save_profile("phone", {
        "arrowColor": 0x112233,
        "airSensitivity": 3.1,
    })
    out = device_profile.to_phone(cfg)
    assert set(device_profile.DEFAULTS).issubset(out)
    assert out["arrowColor"] == 0xFF112233
    assert out["airArrowColor"] == 0xFF112233
    assert out["smoothing"] == cfg["airSmoothing"]
    assert out["invertY"] == cfg["airInvertY"]
    assert out["sensitivity"] == cfg["sensitivity"]
    assert out["airSensitivity"] == 3.1
    assert not any(isinstance(v, dict) for v in out.values())


def test_profile_hash_and_reset(tmp_path, monkeypatch):
    _isolated(monkeypatch, tmp_path)
    base = device_profile.load_profile("dev-a")
    assert device_profile.profile_hash(base) == device_profile.profile_hash(
        device_profile.load_profile("dev-a"))
    changed = dict(base)
    changed["scrollSpeed"] = 2.1
    assert device_profile.profile_hash(changed) != device_profile.profile_hash(base)

    device_profile.save_profile("dev-a", {"scrollSpeed": 2.1})
    assert device_profile.load_profile("dev-a")["scrollSpeed"] == 2.1
    assert device_profile.reset_profile("dev-a") is True
    assert device_profile.reset_profile("dev-a") is False
    assert device_profile.load_profile("dev-a") == base


def test_runtime_push_airmouse_also_sends_profile(tmp_path, monkeypatch):
    _isolated(monkeypatch, tmp_path)

    class _Client:
        device_id = "dev-a"
        connected_at = 1.0
        name = "phone"
        label = "phone"

    class _Server:
        clients = [_Client()]

    sent: list[tuple[str | None, dict]] = []

    rt = ServerRuntime(adapter=None)
    rt._server = _Server()

    async def fake_send(obj: dict, device_id: str | None = None) -> bool:
        sent.append((device_id, obj))
        return True

    rt._send_ctrl = fake_send  # type: ignore[assignment]
    asyncio.run(rt._push_airmouse("dev-a"))

    cmds = [obj.get("cmd") for _, obj in sent]
    assert "airmouse" in cmds and "touchpad" in cmds and "keymap" in cmds
    assert "profile" in cmds
    profile = next(obj for _, obj in sent if obj.get("cmd") == "profile")
    assert set(device_profile.DEFAULTS).issubset(profile["cfg"])
