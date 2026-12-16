# -*- coding: utf-8 -*-
"""触控板参数（电脑端配置，连接时下发给手机）。

与 `airmouse.py` 同一套思路：每台设备一份文件
用户配置目录下的 `devices/<id>.touchpad.json`，没存过就用全局默认。

字段与手机端设置页「手势与指针」一一对应：

```json
{
  "sensitivity": 2.5,        // 指针速度 0.3 ~ 3.0
  "longPressMs": 500,        // 长按右键判定时长 100 ~ 2000（步进 100）
  "longPressAction": "right",// right / middle / off
  "twoFingerClick": "right", // off / middle / right（默认右键，对齐妙控板）
  "threeFingerClick": "middle" // off / middle / lookup
}
```
"""
from __future__ import annotations

import json
from pathlib import Path

from .paths import config_dir as _user_config_dir

DEFAULTS = {
    "sensitivity": 2.5,
    "longPressMs": 500,
    "longPressAction": "right",
    "twoFingerClick": "right",
    "threeFingerClick": "middle",
}

LONG_PRESS_MIN, LONG_PRESS_MAX = 100, 2000
SENS_MIN, SENS_MAX = 0.3, 3.0
_ACTIONS = ("right", "middle", "off")
_TWO = ("off", "middle", "right")
_THREE = ("off", "middle", "lookup")


def config_dir() -> Path:
    """兼容原有公开函数；具体目录规则交给 paths.config_dir。"""
    return _user_config_dir()


def _safe_id(device_id: str) -> str:
    keep = [c for c in str(device_id) if c.isalnum() or c in "-_.@:"]
    return "".join(keep)[:64] or "unknown"


def device_config_path(device_id: str) -> Path:
    return config_dir() / "devices" / ("%s.touchpad.json" % _safe_id(device_id))


def global_config_path() -> Path:
    return config_dir() / "touchpad.json"


def _clamp(d: dict) -> dict:
    out = dict(DEFAULTS)
    try:
        out["sensitivity"] = min(
            SENS_MAX, max(SENS_MIN, float(d.get("sensitivity", 2.5))))
        ms = int(float(d.get("longPressMs", 500)))
        # 按 100ms 取整，和手机端滑块的档位一致
        ms = int(round(ms / 100.0)) * 100
        out["longPressMs"] = min(LONG_PRESS_MAX, max(LONG_PRESS_MIN, ms))
        act = str(d.get("longPressAction", "right"))
        out["longPressAction"] = act if act in _ACTIONS else "right"
        two = str(d.get("twoFingerClick", "right"))
        out["twoFingerClick"] = two if two in _TWO else "right"
        three = str(d.get("threeFingerClick", "middle"))
        out["threeFingerClick"] = three if three in _THREE else "middle"
    except Exception:
        return dict(DEFAULTS)
    return out


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            return _clamp(data)
    except Exception:
        pass
    return None


def load_config(device_id: str | None = None) -> dict:
    if device_id:
        got = _read(device_config_path(device_id))
        if got is not None:
            return got
    got = _read(global_config_path())
    return got if got is not None else dict(DEFAULTS)


def save_config(cfg: dict, device_id: str | None = None) -> dict:
    clean = _clamp(cfg or {})
    path = (device_config_path(device_id) if device_id
            else global_config_path())
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(clean, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    except Exception:
        pass
    return clean


def to_phone(cfg: dict) -> dict:
    """转成手机端 AppSettings 的字段名。"""
    clean = _clamp(cfg or {})
    return {
        "sensitivity": clean["sensitivity"],
        "longPressMs": clean["longPressMs"],
        "longPressAction": clean["longPressAction"],
        "twoFingerClick": clean["twoFingerClick"],
        "threeFingerClick": clean["threeFingerClick"],
    }
