# -*- coding: utf-8 -*-
"""按键适配（v2）：手机主界面每个按键 × 单击 / 双击 / 长按 → 电脑端按键。

同一按键的单击/双击/长按语义映射参考了 MoteDeck 的按键映射设计：
https://github.com/HZDavy/MoteDeck

配置文件：用户配置目录下的 `keymap.json`（Windows 仍为 `%APPDATA%\\szVoxTap`）

```json
{
  "version": 2,
  "bindings": {
    "home":  {"tap": [36], "double": [], "long": []},
    "up":    {"tap": [38], "double": [], "long": []}
  },
  "labels": {"home": "桌面"}
}
```

v1（扁平 `{"home": [36]}`）会自动迁移成 v2 的 tap 绑定。
"""
from __future__ import annotations

import json
from pathlib import Path

from .paths import config_dir
from .platform import get_adapter

# 手机主界面按键（id, 中文名），顺序即 GUI 里的展示顺序
BUTTONS: list[tuple[str, str]] = [
    ("home", "主页"),
    ("fn", "Fn"),
    ("space", "空格"),
    ("up", "方向上"),
    ("down", "方向下"),
    ("left", "方向左"),
    ("right", "方向右"),
    ("ok", "OK / 确认"),
    ("esc", "退出"),
    ("custom1", "自定义 1"),
    ("custom3", "自定义 3"),
    ("custom2", "自定义 2"),
    ("tab", "Tab"),
    ("voice", "语音键"),
    # Fn 打开后方向键变成多媒体键
    ("volumeup", "Fn ↑ 音量 +"),
    ("volumedown", "Fn ↓ 音量 −"),
    ("mediaback", "Fn ← 后退"),
    ("mediaforward", "Fn → 前进"),
]

PRESSES: list[tuple[str, str]] = [
    ("tap", "单击"),
    ("double", "双击"),
    ("long", "长按"),
]

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_BACK = 0x08
VK_SPACE = 0x20
VK_F4 = 0x73

DEFAULTS: dict[str, dict[str, list[int]]] = {
    "home": {"tap": [0x24]},
    "fn": {"tap": []},
    "space": {"tap": [VK_SPACE]},
    "up": {"tap": [0x26]},
    "down": {"tap": [0x28]},
    "left": {"tap": [0x25]},
    "right": {"tap": [0x27]},
    "ok": {"tap": [VK_RETURN]},
    "esc": {"tap": [0x1B]},
    "custom1": {"tap": [VK_F4]},
    "custom2": {"tap": [VK_BACK]},
    "tab": {"tap": [0x09]},
    "custom3": {"tap": [0xB3]},
    "voice": {"tap": []},
    "volumeup": {"tap": [0xAF]},
    "volumedown": {"tap": [0xAE]},
    "mediaback": {"tap": [0xB1]},
    "mediaforward": {"tap": [0xB0]},
}

# MAC 全屏触控板左右各 3 个侧键（与 AppSettings.sideKeyActions 对应）
SIDE_KEY_ACTIONS: list[tuple[str, str]] = [
    ("home", "主页"),
    ("esc", "退出"),
    ("tab", "Tab"),
    ("space", "空格"),
    ("ok", "回车"),
    ("up", "上"),
    ("down", "下"),
    ("left", "左"),
    ("right", "右"),
    ("custom1", "F4"),
    ("custom2", "Backspace"),
    ("custom3", "自定义3"),
    ("volumeup", "音量+"),
    ("volumedown", "音量-"),
    ("mediaback", "上一首"),
    ("mediaforward", "下一首"),
]
SIDE_KEY_ACTION_KEYS = {key for key, _label in SIDE_KEY_ACTIONS}
SIDE_KEY_DEFAULTS: dict[str, list[dict]] = {
    "left": [
        {"enabled": True, "action": "home"},
        {"enabled": True, "action": "custom1"},
        {"enabled": True, "action": "space"},
    ],
    "right": [
        {"enabled": True, "action": "esc"},
        {"enabled": True, "action": "custom2"},
        {"enabled": True, "action": "tab"},
    ],
}

# 旧版按钮 id → 新版按钮 id（v1 配置迁移用）
_LEGACY = {
    "approve": "ok",
    "custom1": "space",
    "delete": "esc",
    "tab": "custom2",
}

# 当前配置版本：v4 增加 MAC 全屏侧键配置；v3 把 Cus1/Cus2 默认键从 Enter/Tab 改成 F4/Backspace
DATA_VERSION = 4
_OLD_DEFAULT_PATCHES = {
    "custom1": ([VK_RETURN], [VK_F4]),
    "custom2": ([0x09], [VK_BACK]),
}


def _config_path() -> Path:
    return config_dir() / "keymap.json"


def _empty_binding() -> dict[str, list[int]]:
    return {p: [] for p, _ in PRESSES}


LABEL_MAX_LEN = 12


def _clean_label(text) -> str:
    """规整用户自定义键面名称：去掉首尾空白/换行，限制长度。"""
    value = str(text or "")
    value = "".join(ch for ch in value if ch >= " " and ch != "\x7f")
    return value.strip()[:LABEL_MAX_LEN]


class KeyMap:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or _config_path()
        self.bindings: dict[str, dict[str, list[int]]] = self._defaults()
        self.mac_side_keys: dict[str, list[dict]] = self._default_side_keys()
        self.show_mac_side_keys: bool = True
        # 用户自定义的键面显示名称（按键 id → 名称），优先级高于按键映射自动名
        self.labels: dict[str, str] = {}
        self.load()

    @staticmethod
    def _default_side_keys() -> dict[str, list[dict]]:
        return {
            side: [dict(slot) for slot in slots]
            for side, slots in SIDE_KEY_DEFAULTS.items()
        }

    @staticmethod
    def _defaults() -> dict[str, dict[str, list[int]]]:
        out: dict[str, dict[str, list[int]]] = {}
        for bid, _ in BUTTONS:
            b = _empty_binding()
            b.update({p: list(v) for p, v in DEFAULTS.get(bid, {}).items()})
            out[bid] = b
        return out

    # ---------------------------------------------------------- 读写
    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(data, dict):
            return

        version = int(data.get("version") or 1) if isinstance(data.get("version"), (int, str)) else 1
        raw_labels = data.get("labels")
        if isinstance(raw_labels, dict):
            for bid, value in raw_labels.items():
                if bid not in self.bindings:
                    continue
                name = _clean_label(value)
                if name:
                    self.labels[bid] = name
        raw = data.get("bindings") if isinstance(data.get("bindings"), dict) else None
        if raw is None:
            # v1：扁平结构 {action: [vk, ...]}
            raw = {}
            for k, v in data.items():
                if isinstance(v, list) and v and all(isinstance(x, int) for x in v):
                    raw[_LEGACY.get(k, k)] = {"tap": v}

        for bid, spec in raw.items():
            if bid not in self.bindings or not isinstance(spec, dict):
                continue
            for press, vks in spec.items():
                if press not in ("tap", "double", "long"):
                    continue
                if isinstance(vks, list) and all(isinstance(x, int) for x in vks):
                    self.bindings[bid][press] = list(vks)

        # v2 → v3：只迁移仍保持旧默认值（Enter / Tab）的 Cus1 / Cus2，
        # 用户手工改过的绑定原样保留。
        if version < DATA_VERSION:
            changed = False
            if version < 3:
                for bid, (old, new) in _OLD_DEFAULT_PATCHES.items():
                    if self.bindings.get(bid, {}).get("tap") == old:
                        self.bindings[bid]["tap"] = list(new)
                        changed = True
            if changed:
                self.save()

        # MAC 侧键配置（缺省用默认左右各 3 个）
        raw_side = data.get("macSideKeys")
        if isinstance(raw_side, dict):
            if isinstance(raw_side.get("visible"), bool):
                self.show_mac_side_keys = raw_side["visible"]
            for side in ("left", "right"):
                arr = raw_side.get(side)
                if not isinstance(arr, list) or len(arr) != 3:
                    continue
                parsed: list[dict] = []
                valid = True
                for item in arr:
                    if not isinstance(item, dict):
                        valid = False
                        break
                    action = str(item.get("action") or "")
                    if action not in SIDE_KEY_ACTION_KEYS:
                        valid = False
                        break
                    slot = {"enabled": bool(item.get("enabled", True)),
                            "action": action}
                    label = _clean_label(item.get("label", item.get("name")))
                    if label:
                        slot["label"] = label
                    parsed.append(slot)
                if valid:
                    self.mac_side_keys[side] = parsed

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": DATA_VERSION,
                "bindings": self.bindings,
                "labels": self.labels,
                "macSideKeys": {
                    "visible": bool(self.show_mac_side_keys),
                    "left": self.mac_side_keys["left"],
                    "right": self.mac_side_keys["right"],
                },
            }
            self.path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8")
        except Exception:
            pass

    # ---------------------------------------------------------- MAC 侧键
    def side_keys(self, side: str) -> list[dict]:
        return [dict(slot) for slot in self.mac_side_keys.get(side, [])]

    def set_side_key(self, side: str, index: int, enabled: bool | None = None,
                     action: str | None = None,
                     label: str | None = None) -> None:
        if side not in self.mac_side_keys or not (0 <= index < 3):
            return
        slot = self.mac_side_keys[side][index]
        if enabled is not None:
            slot["enabled"] = bool(enabled)
        if action is not None and action in SIDE_KEY_ACTION_KEYS:
            slot["action"] = action
        if label is not None:
            clean = _clean_label(label)
            if clean:
                slot["label"] = clean
            else:
                slot.pop("label", None)
        self.save()

    def reset_side_keys(self) -> None:
        self.mac_side_keys = self._default_side_keys()
        self.save()

    def set_show_mac_side_keys(self, visible: bool) -> None:
        self.show_mac_side_keys = bool(visible)
        self.save()

    def side_keys_payload(self) -> dict:
        return {
            "left": self.side_keys("left"),
            "right": self.side_keys("right"),
        }

    # ---------------------------------------------------------- 查询 / 修改
    def keys(self, button: str, press: str = "tap") -> list[int]:
        return self.bindings.get(button, {}).get(press, [])

    def double_buttons(self) -> list[str]:
        """配置了「双击」的按键：手机端只为这些键启用双击判定窗口。"""
        return [b for b in self.bindings if self.bindings[b].get("double")]

    def label(self, button: str, press: str = "tap") -> str:
        keys = self.keys(button, press)
        if not keys:
            return "未设置"
        adapter = get_adapter()
        return " + ".join(adapter.vk_display(k) for k in keys)

    def set_label(self, button: str, name: str) -> str:
        """设置键面显示名称；空名称表示清除，返回最终生效的自定义名称。"""
        if button not in self.bindings:
            return ""
        clean = _clean_label(name)
        if clean:
            self.labels[button] = clean
        else:
            self.labels.pop(button, None)
        self.save()
        return clean

    def display_label(self, button: str) -> str:
        """用户显式命名的键面名称（未设置返回空字符串）。"""
        return self.labels.get(button, "")

    def custom_labels(self) -> dict[str, str]:
        """需要显示自定义键名的按键：用户显式命名的名称优先（所有按键均支持），
        未命名时 Cus1/Cus2 始终显示实际映射，其余按键仅在单击绑定改过默认值
        时显示映射名（方向键左右等随之变化）。"""
        out: dict[str, str] = {}
        for bid, _ in BUTTONS:
            explicit = self.labels.get(bid)
            if explicit:
                out[bid] = explicit
                continue
            if bid in ("fn", "voice"):
                continue
            keys = self.keys(bid, "tap")
            if not keys:
                continue
            customized = keys != DEFAULTS.get(bid, {}).get("tap", [])
            if bid in ("custom1", "custom2") or customized:
                out[bid] = self.label(bid, "tap")
        return out

    def set(self, button: str, press: str, vks: list[int]) -> None:
        if button not in self.bindings or press not in ("tap", "double", "long"):
            return
        self.bindings[button][press] = list(vks)
        self.save()

    def reset(self, button: str, press: str | None = None) -> None:
        if button not in self.bindings:
            return
        if press is None:
            base = _empty_binding()
            base.update({p: list(v) for p, v in DEFAULTS.get(button, {}).items()})
            self.bindings[button] = base
        else:
            self.bindings[button][press] = list(DEFAULTS.get(button, {}).get(press, []))
        self.save()

    def reset_all(self) -> None:
        self.bindings = self._defaults()
        self.labels = {}
        self.save()

    def export(self) -> dict:
        return {
            "version": DATA_VERSION,
            "bindings": self.bindings,
            "labels": self.labels,
            "macSideKeys": {
                "visible": bool(self.show_mac_side_keys),
                "left": self.side_keys("left"),
                "right": self.side_keys("right"),
            },
        }

    def import_data(self, data: dict) -> bool:
        if not isinstance(data, dict):
            return False
        old = self.path
        try:
            self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            self.bindings = self._defaults()
            self.mac_side_keys = self._default_side_keys()
            self.show_mac_side_keys = True
            self.labels = {}
            self.load()
            self.save()
            return True
        except Exception:
            self.path = old
            return False

    # ---------------------------------------------------------- 执行
    def send(self, key: str) -> bool:
        """key 形如 `up`（单击）或 `up.long`（长按）/ `up.double`（双击）。"""
        name = (key or "").strip().lower()
        button, _, press = name.partition(".")
        press = press or "tap"
        if press not in ("tap", "double", "long"):
            press = "tap"

        adapter = get_adapter()
        vks = self.keys(button, press)
        if not vks:
            # 双击/长按没单独设置时回落到单击
            if press != "tap":
                vks = self.keys(button, "tap")
            if not vks:
                # MAC 全屏固定键（explorer / show_desktop / backspace）与 Fn 面板
                # 自定义键（f1~f12 等）不是按键映射表里的按钮，直接走语义宏；
                # 未知名字 send_macro 返回 False，行为与之前一致。
                return adapter.send_macro(button) if press == "tap" else False

        # 仍等于默认绑定且是单击时，走原来的语义宏实现
        if press == "tap" and vks == DEFAULTS.get(button, {}).get("tap") and adapter.send_macro(button):
            return True
        return adapter.send_vk_sequence(vks)


_instance: KeyMap | None = None


def get_keymap() -> KeyMap:
    global _instance
    if _instance is None:
        _instance = KeyMap()
    return _instance
