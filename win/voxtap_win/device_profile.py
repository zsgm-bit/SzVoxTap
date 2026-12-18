# -*- coding: utf-8 -*-
"""每台设备一份的「全字段」配置模型。

`airmouse.py` / `touchpad.py` 仍保留原有 API 与文件，手机端现有 CTRL 分支也照常
工作；本模块把两边字段和手机 AppSettings 的扩展项（平台模式、滚动速度、多指
手势、侧键等）合成一份统一配置，供新链路一次下发。

字段名对齐手机 AppSettings 的 getter（airSensitivity / platformMode /
multiFingerGestures / fourLeftAction / leftSideKeys ...），`to_phone()` 输出的是
**扁平 JSON**（不含嵌套 cfg），并把飞鼠颜色转成手机认识的 ARGB 整数。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import airmouse, touchpad
from .paths import config_dir as _user_config_dir

DEFAULTS = {
    # 飞鼠（airmouse.py 的 sensitivity 在这里叫 airSensitivity，避免与触控板速度撞名）
    "airSensitivity": 2.6,
    # 四组独立 DPI（与手机 AppSettings 默认值一致：触控板/飞鼠 × WIN/MAC）
    "touchpadDpiWin": 500,
    "touchpadDpiMac": 400,
    "airDpiWin": 500,
    "airDpiMac": 450,
    "airSmoothing": 0.55,
    "airInvertY": False,
    "arrowColor": "#26B36B",
    "arrowSize": 26.0,
    # 触控板既有字段
    "sensitivity": 2.5,
    "longPressMs": 500,
    "longPressAction": "right",
    "twoFingerClick": "right",
    "threeFingerClick": "middle",
    # 平台 / 手势扩展（与 android AppSettings 默认值一致）
    "platformMode": "win",
    "scrollSpeed": 1.0,
    "multiFingerGestures": True,
    "threeFingerDrag": False,
    "pinchZoom": True,
    "rotateEnabled": True,
    "hapticEnabled": True,
    "hapticLevel": "system",
    "hapticRhythm": "system",
    "edgeFilter": True,
    "palmRejection": True,
    "pressureClick": False,
    "fourLeftAction": "space_left",
    "fourRightAction": "space_right",
    "fourUpAction": "off",
    "fourDownAction": "show_desktop",
    "fiveTapAction": "voice",
    "fiveDoubleTapAction": "voice_always_on",
    "fivePinchAction": "launchpad",
    "fiveSpreadAction": "show_desktop",
    "macCapsuleVisible": True,
    "macCapsuleOpacity": 0.85,
    "leftSideKeys": [
        {"enabled": True, "action": "home"},
        {"enabled": True, "action": "custom1"},
        {"enabled": True, "action": "space"},
    ],
    "rightSideKeys": [
        {"enabled": True, "action": "esc"},
        {"enabled": True, "action": "custom2"},
        {"enabled": True, "action": "tab"},
    ],
}

_HAPTIC_LEVELS = ("system", "light", "medium", "strong")
# DPI 范围与手机端 AppSettings 一致：100~1000，步进 50（1000 DPI = 5.0x）
DPI_MIN, DPI_MAX, DPI_STEP = 100, 1000, 50
SIDE_LABEL_MAX_LEN = 12
_HAPTIC_RHYTHMS = ("system", "short", "standard", "double", "long")
_PLATFORM_MODES = ("win", "mac")
_LONG_ACTIONS = ("right", "middle", "off")
_TWO_CLICKS = ("off", "middle", "right")
_THREE_CLICKS = ("off", "middle", "lookup")
_SIDE_ACTIONS = (
    "home", "esc", "tab", "space", "ok", "up", "down", "left", "right",
    "custom1", "custom2", "custom3", "volumeup", "volumedown",
    "mediaback", "mediaforward",
)
_GESTURE_ACTIONS = (
    "off", "voice", "voice_always_on", "lookup", "mission_control",
    "show_desktop", "space_left", "space_right", "launchpad", "zoom_in",
    "zoom_out", "rotate_left", "rotate_right", "volumeup", "volumedown",
    "left", "right", "middle",
)


def config_dir() -> Path:
    """兼容 airmouse/touchpad 的目录规则（支持 APPDATA / VOXTAP_CONFIG_DIR）。"""
    return _user_config_dir()


def config_path() -> Path:
    """全局统一配置：没有单独保存过的设备沿用这一份。"""
    return config_dir() / "profile.json"


def _safe_id(device_id: str) -> str:
    keep = [c for c in str(device_id) if c.isalnum() or c in "-_.@:"]
    return "".join(keep)[:64] or "unknown"


def device_config_path(device_id: str) -> Path:
    """每设备统一配置：`devices/<id>.profile.json`。"""
    return config_dir() / "devices" / ("%s.profile.json" % _safe_id(device_id))


def _deep_defaults() -> dict:
    out = dict(DEFAULTS)
    for key in ("leftSideKeys", "rightSideKeys"):
        out[key] = [dict(slot) for slot in DEFAULTS[key]]
    return out


def _as_float(value, lo: float, hi: float, default: float) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    if f != f:  # NaN
        return default
    return min(hi, max(lo, f))


def _as_dpi(value, default: int) -> int:
    """DPI：100~1000，按 50 取整（与手机滑块/AppSettings 一致）。"""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return int(default)
    if f != f:
        return int(default)
    n = int(round(f / float(DPI_STEP))) * DPI_STEP
    return max(DPI_MIN, min(DPI_MAX, n))


def _clean_side_label(value) -> str:
    text = str(value or "")
    text = "".join(ch for ch in text if ch >= " " and ch != "\x7f")
    return text.strip()[:SIDE_LABEL_MAX_LEN]


def _as_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes", "on"):
            return True
        if text in ("0", "false", "no", "off"):
            return False
    return default


def _as_enum(value, allowed: tuple[str, ...], default: str) -> str:
    text = str(value or "").strip().lower()
    return text if text in allowed else default


def _as_color(value) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return "#%06X" % (value & 0xFFFFFF)
    text = str(value or "").strip()
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 6:
        try:
            int(text, 16)
            return "#" + text.upper()
        except ValueError:
            pass
    return DEFAULTS["arrowColor"]


def _as_side_keys(value, default: list[dict]) -> list[dict]:
    fallback = [dict(slot) for slot in default]
    if not isinstance(value, (list, tuple)) or len(value) != len(fallback):
        return fallback
    out: list[dict] = []
    for i, item in enumerate(value):
        if not isinstance(item, dict):
            return fallback
        action = _as_enum(item.get("action"), _SIDE_ACTIONS,
                          fallback[i]["action"])
        slot = {"enabled": _as_bool(item.get("enabled"),
                                    fallback[i]["enabled"]),
                "action": action}
        # 侧键自定义名称：仅非空时保留，保持旧配置文件结构不变
        label = _clean_side_label(item.get("label", item.get("name")))
        if label:
            slot["label"] = label
        out.append(slot)
    return out


def _clamp(data: dict) -> dict:
    """把任意输入（含旧字段名）规整为完整、类型正确的统一配置。"""
    out = _deep_defaults()
    if not isinstance(data, dict):
        return out
    d = data
    out["airSensitivity"] = _as_float(
        d.get("airSensitivity", 2.6), 1.0, 5.0, DEFAULTS["airSensitivity"])
    tp = d.get("touchpad") if isinstance(d.get("touchpad"), dict) else {}
    air = d.get("airmouse") if isinstance(d.get("airmouse"), dict) else {}
    def dpi(src: dict, nested: str, flat: str, legacy: str, default: int) -> int:
        if nested in src and src[nested] is not None:
            return _as_dpi(src[nested], default)
        value = d.get(flat, d.get(legacy, default))
        return _as_dpi(value, default)

    out["touchpadDpiWin"] = dpi(
        tp, "dpiWin", "touchpadDpiWin", "touchpad_dpi_win",
        DEFAULTS["touchpadDpiWin"])
    out["touchpadDpiMac"] = dpi(
        tp, "dpiMac", "touchpadDpiMac", "touchpad_dpi_mac",
        DEFAULTS["touchpadDpiMac"])
    out["airDpiWin"] = dpi(
        air, "dpiWin", "airDpiWin", "air_dpi_win", DEFAULTS["airDpiWin"])
    out["airDpiMac"] = dpi(
        air, "dpiMac", "airDpiMac", "air_dpi_mac", DEFAULTS["airDpiMac"])
    out["airSmoothing"] = _as_float(
        d.get("airSmoothing", d.get("smoothing", 0.55)),
        0.0, 0.8, DEFAULTS["airSmoothing"])
    out["airInvertY"] = _as_bool(
        d.get("airInvertY", d.get("invertY", False)), DEFAULTS["airInvertY"])
    out["arrowColor"] = _as_color(d.get("arrowColor", DEFAULTS["arrowColor"]))
    out["arrowSize"] = _as_float(
        d.get("arrowSize", DEFAULTS["arrowSize"]), 12.0, 56.0,
        DEFAULTS["arrowSize"])

    out["sensitivity"] = _as_float(
        d.get("sensitivity", 2.5), 0.3, 3.0, DEFAULTS["sensitivity"])
    ms = int(_as_float(d.get("longPressMs", 500), 100, 2000, 500))
    out["longPressMs"] = min(2000, max(100, int(round(ms / 100.0)) * 100))
    out["longPressAction"] = _as_enum(
        d.get("longPressAction"), _LONG_ACTIONS, DEFAULTS["longPressAction"])
    out["twoFingerClick"] = _as_enum(
        d.get("twoFingerClick"), _TWO_CLICKS, DEFAULTS["twoFingerClick"])
    out["threeFingerClick"] = _as_enum(
        d.get("threeFingerClick"), _THREE_CLICKS, DEFAULTS["threeFingerClick"])

    out["platformMode"] = _as_enum(
        d.get("platformMode"), _PLATFORM_MODES, DEFAULTS["platformMode"])
    out["scrollSpeed"] = _as_float(
        d.get("scrollSpeed", 1.0), 0.4, 2.5, DEFAULTS["scrollSpeed"])
    for key in ("multiFingerGestures", "threeFingerDrag", "pinchZoom",
                "rotateEnabled", "hapticEnabled", "edgeFilter",
                "palmRejection", "pressureClick", "macCapsuleVisible"):
        out[key] = _as_bool(d.get(key, DEFAULTS[key]), DEFAULTS[key])
    out["hapticLevel"] = _as_enum(
        d.get("hapticLevel"), _HAPTIC_LEVELS, DEFAULTS["hapticLevel"])
    out["hapticRhythm"] = _as_enum(
        d.get("hapticRhythm"), _HAPTIC_RHYTHMS, DEFAULTS["hapticRhythm"])
    out["macCapsuleOpacity"] = _as_float(
        d.get("macCapsuleOpacity", 0.85), 0.15, 1.0,
        DEFAULTS["macCapsuleOpacity"])
    for key in ("fourLeftAction", "fourRightAction", "fourUpAction",
                "fourDownAction", "fiveTapAction", "fiveDoubleTapAction",
                "fivePinchAction", "fiveSpreadAction"):
        out[key] = _as_enum(d.get(key), _GESTURE_ACTIONS, DEFAULTS[key])
    out["leftSideKeys"] = _as_side_keys(
        d.get("leftSideKeys"), DEFAULTS["leftSideKeys"])
    out["rightSideKeys"] = _as_side_keys(
        d.get("rightSideKeys"), DEFAULTS["rightSideKeys"])
    return out


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return None


def _from_airmouse(cfg: dict) -> dict:
    """旧 airmouse.json 的字段名 → 统一字段名。"""
    return {
        "airSensitivity": cfg.get("sensitivity"),
        "airSmoothing": cfg.get("smoothing"),
        "airInvertY": cfg.get("invertY"),
        "arrowColor": cfg.get("arrowColor"),
        "arrowSize": cfg.get("arrowSize"),
    }


def _from_touchpad(cfg: dict) -> dict:
    """旧 touchpad.json 的字段名本来就与统一模型一致。"""
    return {k: cfg.get(k) for k in (
        "sensitivity", "longPressMs", "longPressAction",
        "twoFingerClick", "threeFingerClick")}


def _legacy_globals() -> dict:
    out: dict = {}
    if airmouse.config_path().exists():
        out.update(_from_airmouse(airmouse.load_config()))
    if touchpad.global_config_path().exists():
        out.update(_from_touchpad(touchpad.load_config()))
    return out


def _legacy_device(device_id: str) -> dict:
    out: dict = {}
    if airmouse.has_device_config(device_id):
        out.update(_from_airmouse(airmouse.load_config(device_id)))
    if touchpad.device_config_path(device_id).exists():
        out.update(_from_touchpad(touchpad.load_config(device_id)))
    return out


def load_profile(device_id: str | None = None) -> dict:
    """读统一配置。

    优先级（后写覆盖先写）：默认值 → 旧全局配置 → 新全局配置 →
    旧 per-device 文件 → 新 per-device 文件。没存过统一配置的设备会自动沿用
    旧配置，因此升级后不需要用户重新调一遍参数。
    """
    merged = _deep_defaults()
    merged.update(_legacy_globals())
    saved_global = _read(config_path())
    if saved_global is not None:
        merged.update(saved_global)
    if device_id:
        merged.update(_legacy_device(device_id))
        saved = _read(device_config_path(device_id))
        if saved is not None:
            merged.update(saved)
    return _clamp(merged)


def save_profile(device_id: str | None, data: dict) -> dict:
    """保存统一配置（可只传要改的字段），返回规整后的完整配置。"""
    clean = load_profile(device_id)
    clean.update(data or {})
    clean = _clamp(clean)
    path = device_config_path(device_id) if device_id else config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(clean, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    except Exception:
        pass
    return clean


def reset_profile(device_id: str | None) -> bool:
    """删除本模型保存的配置；旧的 airmouse/touchpad 文件不动，避免破坏其 API。"""
    path = device_config_path(device_id) if device_id else config_path()
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except Exception:
        return False


def to_phone(cfg: dict) -> dict:
    """转成手机可一次消费的扁平 JSON。

    保留全部统一字段；另外带上旧 CTRL 分支认识的别名（smoothing / invertY /
    arrowSize），颜色按手机 AppSettings 的 ARGB 整数输出。触控板速度仍叫
    `sensitivity`，飞鼠速度用 `airSensitivity`，两者不会互相覆盖；四组 DPI
    （touchpadDpiWin/Mac、airDpiWin/Mac）单独下发，手机端优先使用 DPI。
    """
    clean = _clamp(cfg or {})
    out = dict(clean)
    argb = 0xFF000000 | int(clean["arrowColor"].lstrip("#"), 16)
    out["arrowColor"] = argb
    out["airArrowColor"] = argb
    out["airSensitivity"] = clean["airSensitivity"]
    out["smoothing"] = clean["airSmoothing"]
    out["invertY"] = clean["airInvertY"]
    out["arrowSize"] = clean["arrowSize"]
    return out


def profile_hash(cfg: dict) -> str:
    """对规整后的配置取稳定摘要（字段顺序无关），便于判断是否变化。"""
    payload = json.dumps(_clamp(cfg or {}), sort_keys=True,
                         ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
