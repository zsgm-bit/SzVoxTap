# -*- coding: utf-8 -*-
"""按键映射（keymap v3）测试：Cus1/Cus2 新默认值、旧配置迁移与自定义键名。"""
from __future__ import annotations

import json

from voxtap_win.keymap import (
    DATA_VERSION, DEFAULTS, LABEL_MAX_LEN, VK_BACK, VK_F4, KeyMap)


def _write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_new_defaults_are_f4_and_backspace(tmp_path):
    km = KeyMap(path=tmp_path / "keymap.json")
    assert DEFAULTS["custom1"]["tap"] == [VK_F4]
    assert DEFAULTS["custom2"]["tap"] == [VK_BACK]
    assert km.keys("custom1") == [VK_F4]
    assert km.keys("custom2") == [VK_BACK]


def test_v2_old_defaults_migrate_to_v3(tmp_path):
    path = tmp_path / "keymap.json"
    _write(path, {
        "version": 2,
        "bindings": {
            "custom1": {"tap": [0x0D]},
            "custom2": {"tap": [0x09]},
            "left": {"tap": [0x25]},
        },
    })
    km = KeyMap(path=path)
    assert km.keys("custom1") == [VK_F4]
    assert km.keys("custom2") == [VK_BACK]
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["version"] == DATA_VERSION
    assert saved["bindings"]["custom1"]["tap"] == [VK_F4]
    assert saved["bindings"]["custom2"]["tap"] == [VK_BACK]


def test_v2_customized_bindings_are_kept(tmp_path):
    path = tmp_path / "keymap.json"
    _write(path, {
        "version": 2,
        "bindings": {
            "custom1": {"tap": [0x41]},
            "custom2": {"tap": [0x09]},
        },
    })
    km = KeyMap(path=path)
    assert km.keys("custom1") == [0x41]
    assert km.keys("custom2") == [VK_BACK]


def test_custom_labels_only_for_customized_or_custom_keys(tmp_path):
    km = KeyMap(path=tmp_path / "keymap.json")
    labels = km.custom_labels()
    # Cus1/Cus2 始终显示实际映射名
    assert labels.get("custom1") == "F4"
    assert labels.get("custom2") == "Backspace"
    # 未改动的方向键不返回自定义名（App / GUI 继续显示箭头）
    assert "left" not in labels
    assert "right" not in labels
    assert "up" not in labels

    # 方向键左右改绑后返回自定义名
    km.set("left", "tap", [0x21])
    km.set("right", "tap", [0x22])
    labels = km.custom_labels()
    assert labels.get("left") == "PageUp"
    assert labels.get("right") == "PageDown"

    # 恢复默认后自定义名消失
    km.reset("left")
    labels = km.custom_labels()
    assert "left" not in labels
    assert labels.get("right") == "PageDown"


def test_custom_key_labels_override_mac_and_reset(tmp_path):
    path = tmp_path / "keymap.json"
    km = KeyMap(path=path)
    assert km.display_label("custom1") == ""
    assert km.set_label("custom1", "  我的确认  ") == "我的确认"
    assert km.set_label("fn", "语音") == "语音"
    assert km.set_label("fn", "x" * 30) == "x" * LABEL_MAX_LEN
    assert km.set_label("not-a-key", "nope") == ""
    labels = km.custom_labels()
    assert labels["custom1"] == "我的确认"
    # 显式命名覆盖默认省略逻辑（fn/voice 原本不返回，命名后返回）
    assert labels["fn"] == "x" * LABEL_MAX_LEN
    assert "voice" not in labels

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["labels"]["custom1"] == "我的确认"
    km2 = KeyMap(path=path)
    assert km2.display_label("custom1") == "我的确认"
    assert km2.custom_labels()["custom1"] == "我的确认"
    exported = km2.export()
    assert exported["labels"]["custom1"] == "我的确认"

    # 清空空名称 = 恢复默认键名
    assert km2.set_label("custom1", "   ") == ""
    assert km2.display_label("custom1") == ""
    assert km2.custom_labels()["custom1"] == "F4"

    km2.set_label("custom2", "返回")
    km2.reset_all()
    assert km2.display_label("custom2") == ""
    km2.set_label("custom2", "返回")
    assert km2.import_data({"version": DATA_VERSION, "labels": {"custom2": "旧名"}})
    assert km2.display_label("custom2") == "旧名"
    km2.import_data({"version": DATA_VERSION, "bindings": {}})
    assert km2.labels == {}


def test_mac_side_keys_defaults_and_payload(tmp_path):
    km = KeyMap(path=tmp_path / "keymap.json")
    assert km.show_mac_side_keys is True
    assert [s["action"] for s in km.side_keys("left")] == [
        "home", "custom1", "space"]
    assert [s["action"] for s in km.side_keys("right")] == [
        "esc", "custom2", "tab"]
    assert all(s["enabled"] for s in km.side_keys("left"))
    payload = km.side_keys_payload()
    assert payload["left"] == km.side_keys("left")
    assert payload["right"] == km.side_keys("right")


def test_mac_side_keys_edit_persist_and_reset(tmp_path):
    path = tmp_path / "keymap.json"
    km = KeyMap(path=path)
    km.set_side_key("left", 1, enabled=False, action="volumeup")
    km.set_side_key("right", 2, action="custom3")
    # 非法动作与越界索引被忽略
    km.set_side_key("left", 0, action="not-exist")
    km.set_side_key("left", 9, action="ok")
    km.set_show_mac_side_keys(False)

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["version"] == DATA_VERSION == 4
    assert saved["macSideKeys"]["visible"] is False
    assert saved["macSideKeys"]["left"][1] == {
        "enabled": False, "action": "volumeup"}
    assert saved["macSideKeys"]["left"][0]["action"] == "home"
    assert saved["macSideKeys"]["right"][2]["action"] == "custom3"

    km2 = KeyMap(path=path)
    assert km2.show_mac_side_keys is False
    assert km2.side_keys("left")[1]["enabled"] is False
    assert km2.side_keys("right")[2]["action"] == "custom3"

    km2.reset_side_keys()
    assert [s["action"] for s in km2.side_keys("right")] == [
        "esc", "custom2", "tab"]
    assert km2.side_keys("left")[1]["enabled"] is True


def test_mac_side_keys_invalid_file_falls_back_and_export_contains_it(tmp_path):
    path = tmp_path / "keymap.json"
    _write(path, {
        "version": 4,
        "bindings": {},
        "macSideKeys": {
            "visible": True,
            "left": [{"enabled": True, "action": "bogus"},
                     {"enabled": True, "action": "home"},
                     {"enabled": True, "action": "home"}],
            "right": [{"enabled": True, "action": "esc"}],
        },
    })
    km = KeyMap(path=path)
    assert [s["action"] for s in km.side_keys("left")] == [
        "home", "custom1", "space"]
    assert [s["action"] for s in km.side_keys("right")] == [
        "esc", "custom2", "tab"]
    exported = km.export()
    assert exported["macSideKeys"]["left"] == km.side_keys("left")

    km.set_side_key("right", 0, action="tab", enabled=False)
    km.import_data(exported)
    assert km.side_keys("right")[0]["action"] == "esc"


def test_mac_side_key_custom_label_roundtrip(tmp_path):
    path = tmp_path / "keymap.json"
    km = KeyMap(path=path)
    assert "label" not in km.side_keys("left")[0]
    km.set_side_key("left", 0, label="  桌面  ")
    km.set_side_key("right", 1, label="x" * 30)
    # 留空清除自定义名称，恢复默认
    km.set_side_key("left", 1, label="临时")
    km.set_side_key("left", 1, label="   ")

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["macSideKeys"]["left"][0] == {
        "enabled": True, "action": "home", "label": "桌面"}
    assert saved["macSideKeys"]["left"][1] == {
        "enabled": True, "action": "custom1"}
    assert saved["macSideKeys"]["right"][1]["label"] == "x" * LABEL_MAX_LEN

    km2 = KeyMap(path=path)
    payload = km2.side_keys_payload()
    assert payload["left"][0]["label"] == "桌面"
    assert "label" not in payload["left"][1]
    assert payload["right"][1]["label"] == "x" * LABEL_MAX_LEN
    assert km2.export()["macSideKeys"]["left"] == payload["left"]

    # 旧格式（无 label 字段）仍可读取
    _write(path, {
        "version": DATA_VERSION,
        "macSideKeys": {
            "visible": True,
            "left": [{"enabled": True, "action": "home", "name": "主页键"},
                     {"enabled": True, "action": "custom1"},
                     {"enabled": True, "action": "space"}],
            "right": [{"enabled": True, "action": "esc"},
                      {"enabled": True, "action": "custom2"},
                      {"enabled": True, "action": "tab"}],
        },
    })
    km3 = KeyMap(path=path)
    assert km3.side_keys("left")[0]["label"] == "主页键"
    km3.set_side_key("left", 0, action="ok")
    assert km3.side_keys("left")[0] == {
        "enabled": True, "action": "ok", "label": "主页键"}
    km3.reset_side_keys()
    assert "label" not in km3.side_keys("left")[0]
