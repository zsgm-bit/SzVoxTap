# -*- coding: utf-8 -*-
"""统一设备配置：默认值、往返、隔离、旧配置兼容与下发。"""
from __future__ import annotations

import asyncio

from voxtap_win import airmouse, device_profile, keymap, touchpad
from voxtap_win.protocol import PacketType, pack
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
    # 四组 DPI 默认值与手机端一致且互不相同（100~1000 步进 50）
    assert cfg["touchpadDpiWin"] == 500
    assert cfg["touchpadDpiMac"] == 400
    assert cfg["airDpiWin"] == 500
    assert cfg["airDpiMac"] == 450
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
    assert out["touchpadDpiWin"] == 500
    assert out["touchpadDpiMac"] == 400
    assert out["airDpiWin"] == 500
    assert out["airDpiMac"] == 450
    assert not any(isinstance(v, dict) for v in out.values())


def test_dpi_four_groups_roundtrip_clamp_and_flat_alias(tmp_path, monkeypatch):
    _isolated(monkeypatch, tmp_path)
    saved = device_profile.save_profile("dev-dpi", {
        "touchpad": {"dpiWin": 900, "dpiMac": 700},
        "airmouse": {"dpiWin": 850, "dpiMac": 600},
    })
    assert saved["touchpadDpiWin"] == 900
    assert saved["touchpadDpiMac"] == 700
    assert saved["airDpiWin"] == 850
    assert saved["airDpiMac"] == 600
    got = device_profile.load_profile("dev-dpi")
    assert got["touchpadDpiWin"] == 900
    assert got["airDpiMac"] == 600
    # 与 legacy sensitivity 互不干扰
    assert got["sensitivity"] == 2.5
    assert got["airSensitivity"] == 2.6

    clamped = device_profile.save_profile("dev-dpi", {
        "touchpadDpiWin": 12345,
        "touchpadDpiMac": 10,
        "airDpiWin": 974,
        "airDpiMac": "3100",
    })
    assert clamped["touchpadDpiWin"] == 1000
    assert clamped["touchpadDpiMac"] == 100
    assert clamped["airDpiWin"] == 950
    assert clamped["airDpiMac"] == 1000


def test_side_keys_preserve_custom_label(tmp_path, monkeypatch):
    _isolated(monkeypatch, tmp_path)
    saved = device_profile.save_profile("dev-label", {
        "rightSideKeys": [
            {"enabled": False, "action": "esc", "label": " 返回 "},
            {"enabled": True, "action": "custom2", "name": "x" * 30},
            {"enabled": True, "action": "tab"},
        ],
    })
    assert saved["rightSideKeys"][0] == {
        "enabled": False, "action": "esc", "label": "返回"}
    assert saved["rightSideKeys"][1]["label"] == "x" * 12
    assert saved["rightSideKeys"][2] == {"enabled": True, "action": "tab"}
    got = device_profile.to_phone(device_profile.load_profile("dev-label"))
    assert got["rightSideKeys"][0]["label"] == "返回"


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


def test_runtime_profile_carries_keymap_side_key_labels(tmp_path, monkeypatch):
    _isolated(monkeypatch, tmp_path)
    monkeypatch.setattr(keymap, "_instance", None)
    km = keymap.get_keymap()
    km.set_side_key("left", 0, label="桌面键")
    km.set_side_key("right", 0, label="返回键")

    class _Client:
        device_id = "dev-k"
        connected_at = 1.0
        name = "phone"
        label = "phone"

    class _Server:
        clients = [_Client()]

    def _capture(run):
        sent: list[tuple[str | None, dict]] = []

        rt = ServerRuntime(adapter=None)
        rt._server = _Server()

        async def fake_send(obj: dict, device_id: str | None = None) -> bool:
            sent.append((device_id, obj))
            return True

        rt._send_ctrl = fake_send  # type: ignore[assignment]
        asyncio.run(run(rt))
        return sent

    for run in (lambda rt: rt._push_airmouse("dev-k"),
                lambda rt: rt._push_touchpad("dev-k")):
        sent = _capture(run)
        profiles = [obj["cfg"] for _, obj in sent if obj.get("cmd") == "profile"]
        assert len(profiles) == 1
        cfg = profiles[0]
        assert cfg["leftSideKeys"][0]["label"] == "桌面键"
        assert cfg["rightSideKeys"][0]["label"] == "返回键"
        assert cfg["leftSideKeys"][1]["action"] == "custom1"
        assert cfg["rightSideKeys"][2]["action"] == "tab"


def test_phone_platform_mode_survives_reconnect_profile(tmp_path, monkeypatch):
    _isolated(monkeypatch, tmp_path)
    monkeypatch.setattr(keymap, "_instance", None)
    rt = ServerRuntime(adapter=None)
    pkt = pack(PacketType.CTRL, 0, b'{"cmd":"platform","mode":"mac"}')
    rt._on_packet(pkt, "dev-mac")
    assert rt.trackpad_mode == "mac"
    assert device_profile.load_profile("dev-mac")["platformMode"] == "mac"
    # 其他设备不受影响
    assert device_profile.load_profile("dev-other")["platformMode"] == "win"
    # 重连时下发的 profile 携带手机上次的选择，不会把 MAC 冲回 WIN
    rt._server = None
    assert rt._profile_payload("dev-mac")["platformMode"] == "mac"
    rt._on_packet(pack(PacketType.CTRL, 0, b'{"cmd":"platform","mode":"win"}'),
                  "dev-mac")
    assert rt.trackpad_mode == "win"
    assert device_profile.load_profile("dev-mac")["platformMode"] == "win"
