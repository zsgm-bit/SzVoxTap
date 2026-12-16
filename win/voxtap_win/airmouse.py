# -*- coding: utf-8 -*-
"""飞鼠参数（电脑端配置，连接时下发给手机）。

存用户配置目录下的 `airmouse.json`（Windows 仍为 `%APPDATA%\\szVoxTap`）：

```json
{
  "sensitivity": 2.6,      // 1.0 ~ 5.0，越大光标跑得越快
  "smoothing": 0.55,       // 0.0 ~ 0.8，越大越顺但略滞后
  "invertY": false,        // 上下反向
  "arrowColor": "#26B36B", // 手机端飞鼠箭头的颜色
  "arrowSize": 26          // 箭头大小（逻辑像素 12 ~ 56）
}
```

手机连上后由 ServerRuntime 用 CTRL 包推过去：
`{"cmd":"airmouse","cfg":{...}}`，手机侧实时生效并持久化。
"""
from __future__ import annotations

import json
from pathlib import Path

from .paths import config_dir as _user_config_dir

DEFAULTS = {
    "sensitivity": 2.6,
    "smoothing": 0.55,
    "invertY": False,
    "arrowColor": "#26B36B",
    "arrowSize": 26,
}

# 与手机端设置页一致：灵敏度 1~5x、平滑 0~0.8。
# 上限压到 5 是有意的——6x 时手腕 1° 就能甩出半个屏幕，微操完全不可控。
SENS_MIN, SENS_MAX = 1.0, 5.0
SMOOTH_MIN, SMOOTH_MAX = 0.0, 0.8


def config_dir() -> Path:
    """兼容原有公开函数；具体目录规则交给 paths.config_dir。"""
    return _user_config_dir()


def config_path() -> Path:
    """全局默认配置：没有单独保存过的设备都用它。"""
    return config_dir() / "airmouse.json"


def _safe_id(device_id: str) -> str:
    keep = [c for c in str(device_id) if c.isalnum() or c in "-_.@:"]
    return "".join(keep)[:64] or "unknown"


def device_config_path(device_id: str) -> Path:
    """每台设备一份配置：`devices/<id>.json`。

    多设备接入时各设备手感不同（平板转手腕幅度大、手机小），
    共用一份配置必然互相干扰，所以按设备存。
    """
    return config_dir() / "devices" / ("%s.json" % _safe_id(device_id))


def _clamp(d: dict) -> dict:
    out = dict(DEFAULTS)
    try:
        out["sensitivity"] = min(SENS_MAX, max(SENS_MIN, float(d.get("sensitivity", 2.6))))
        out["smoothing"] = min(SMOOTH_MAX, max(SMOOTH_MIN, float(d.get("smoothing", 0.55))))
        out["invertY"] = bool(d.get("invertY", False))
        c = str(d.get("arrowColor", "#26B36B"))
        if not (len(c) == 7 and c.startswith("#")):
            c = "#26B36B"
        out["arrowColor"] = c.upper()
        out["arrowSize"] = min(56.0, max(12.0, float(d.get("arrowSize", 26))))
    except Exception:
        return dict(DEFAULTS)
    return out


def _read(path: Path) -> dict | None:
    try:
        # utf-8-sig：兼容被记事本等编辑器写成带 BOM 的文件
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            return _clamp(data)
    except Exception:
        pass
    return None


def load_config(device_id: str | None = None) -> dict:
    """读配置。

    传 device_id 时优先读该设备自己的文件；没有就退回全局默认
    （第一次接入的设备直接沿用主配置，不用重新调一遍）。
    """
    if device_id:
        got = _read(device_config_path(device_id))
        if got is not None:
            return got
    got = _read(config_path())
    if got is not None:
        return got
    return dict(DEFAULTS)


def has_device_config(device_id: str) -> bool:
    return device_config_path(device_id).exists()


def save_config(cfg: dict, device_id: str | None = None) -> dict:
    """存配置。device_id 为 None 时写全局默认（同时作为新设备的初始值）。"""
    clean = _clamp(cfg or {})
    path = device_config_path(device_id) if device_id else config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(clean, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    except Exception:
        pass
    return clean


def to_phone(cfg: dict) -> dict:
    """转成手机 AppSettings 认识的字段（argb 整数）。"""
    color = str(cfg.get("arrowColor", "#26B36B")).lstrip("#")
    try:
        rgb = int(color, 16)
    except Exception:
        rgb = 0x26B36B
    return {
        "sensitivity": cfg.get("sensitivity", 2.6),
        "smoothing": cfg.get("smoothing", 0.55),
        "invertY": bool(cfg.get("invertY", False)),
        "arrowColor": 0xFF000000 | rgb,
        "arrowSize": cfg.get("arrowSize", 26),
    }
