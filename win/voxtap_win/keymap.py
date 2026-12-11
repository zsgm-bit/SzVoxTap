# -*- coding: utf-8 -*-
"""按键适配（v2）：手机主界面每个按键 × 单击 / 双击 / 长按 → 电脑端按键。

配置文件：%APPDATA%\\szVoxTap\\keymap.json

```json
{
  "version": 2,
  "bindings": {
    "home":  {"tap": [36], "double": [], "long": []},
    "up":    {"tap": [38], "double": [], "long": []}
  }
}
```

v1（扁平 `{"home": [36]}`）会自动迁移成 v2 的 tap 绑定。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .inject import send_macro, send_vk_sequence, vk_display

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
VK_SPACE = 0x20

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
    "custom1": {"tap": [0x0D]},
    "custom2": {"tap": [0x09]},
    "tab": {"tap": [0x09]},
    "custom3": {"tap": [0xB3]},
    "voice": {"tap": []},
    "volumeup": {"tap": [0xAF]},
    "volumedown": {"tap": [0xAE]},
    "mediaback": {"tap": [0xB1]},
    "mediaforward": {"tap": [0xB0]},
}

# 旧版按钮 id → 新版按钮 id（v1 配置迁移用）
_LEGACY = {
    "approve": "ok",
    "custom1": "space",
    "delete": "esc",
    "tab": "custom2",
}


def _config_path() -> Path:
    base = os.getenv("APPDATA") or str(Path.home())
    return Path(base) / "szVoxTap" / "keymap.json"


def _empty_binding() -> dict[str, list[int]]:
    return {p: [] for p, _ in PRESSES}


class KeyMap:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or _config_path()
        self.bindings: dict[str, dict[str, list[int]]] = self._defaults()
        self.load()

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

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"version": 2, "bindings": self.bindings}
            self.path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8")
        except Exception:
            pass

    # ---------------------------------------------------------- 查询 / 修改
    def keys(self, button: str, press: str = "tap") -> list[int]:
        return self.bindings.get(button, {}).get(press, [])

    def double_buttons(self) -> list[str]:
        """配置了「双击」的按键：手机端只为这些键启用双击判定窗口。"""
        return [b for b in self.bindings if self.bindings[b].get("double")]

    def label(self, button: str, press: str = "tap") -> str:
        keys = self.keys(button, press)
        return " + ".join(vk_display(k) for k in keys) if keys else "未设置"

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
        self.save()

    def export(self) -> dict:
        return {"version": 2, "bindings": self.bindings}

    def import_data(self, data: dict) -> bool:
        if not isinstance(data, dict):
            return False
        old = self.path
        try:
            self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            self.bindings = self._defaults()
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

        vks = self.keys(button, press)
        if not vks:
            # 双击/长按没单独设置时回落到单击
            if press != "tap":
                vks = self.keys(button, "tap")
            if not vks:
                return False

        # 仍等于默认绑定且是单击时，走原来的语义宏实现
        if press == "tap" and vks == DEFAULTS.get(button, {}).get("tap") and send_macro(button):
            return True
        return send_vk_sequence(vks)


_instance: KeyMap | None = None


def get_keymap() -> KeyMap:
    global _instance
    if _instance is None:
        _instance = KeyMap()
    return _instance
