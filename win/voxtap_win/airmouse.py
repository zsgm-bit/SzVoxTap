# -*- coding: utf-8 -*-
"""飞鼠参数（电脑端配置，连接时下发给手机）。

存 `%APPDATA%\\szVoxTap\\airmouse.json`：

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
import os
from pathlib import Path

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


def config_path() -> Path:
    base = os.getenv("APPDATA") or str(Path.home())
    return Path(base) / "szVoxTap" / "airmouse.json"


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


def load_config() -> dict:
    try:
        # utf-8-sig：兼容被记事本/PowerShell 写成带 BOM 的文件
        data = json.loads(config_path().read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            return _clamp(data)
    except Exception:
        pass
    return dict(DEFAULTS)


def save_config(cfg: dict) -> dict:
    clean = _clamp(cfg or {})
    try:
        path = config_path()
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
