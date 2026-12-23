# -*- coding: utf-8 -*-
"""电脑端设备禁用 / 拉黑名单（持久化到 data_dir/device_blocklist.json）。

- 禁用（disabled）：临时拒绝设备接入，界面可一键恢复；
- 拉黑（blocked）：长期拒绝，需显式解除。
两种模式在鉴权与 UDP 媒体面都会拒绝，区别仅在界面语义与记录标记。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from .paths import data_dir

LOG = logging.getLogger("voxtap.blocklist")

FILENAME = "device_blocklist.json"
_LOCK = threading.RLock()


def _file_path() -> Path:
    return Path(data_dir()) / FILENAME


def load_blocklist() -> dict[str, dict]:
    """读取 {device_id: {"name", "mode", "at", "peer"}}。"""
    p = _file_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            items = raw.get("devices", raw)
            if isinstance(items, dict):
                return {str(k): dict(v) if isinstance(v, dict) else {}
                        for k, v in items.items()}
    except (OSError, ValueError):
        pass
    return {}


def save_blocklist(items: dict[str, dict]) -> None:
    p = _file_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"devices": items}, ensure_ascii=False,
                                  indent=2), encoding="utf-8")
        tmp.replace(p)
    except OSError as exc:
        LOG.warning("保存设备黑名单失败: %s", exc)


def list_blocked() -> list[dict]:
    with _LOCK:
        items = load_blocklist()
    return [{"id": k, "name": str(v.get("name") or k[:8]),
             "mode": str(v.get("mode") or "blocked"),
             "at": v.get("at", 0), "peer": str(v.get("peer") or "")}
            for k, v in sorted(items.items())]


def block_device(device_id: str, name: str = "",
                 mode: str = "blocked", peer: str = "") -> list[dict]:
    """禁用/拉黑一台设备；mode 取 'disabled' 或 'blocked'。"""
    did = str(device_id or "").strip()
    if not did:
        return list_blocked()
    mode = mode if mode in ("disabled", "blocked") else "blocked"
    with _LOCK:
        items = load_blocklist()
        items[did] = {"name": str(name or items.get(did, {}).get("name") or did[:8]),
                      "mode": mode, "at": int(time.time()), "peer": str(peer or "")}
        save_blocklist(items)
    return list_blocked()


def unblock_device(device_id: str) -> list[dict]:
    did = str(device_id or "").strip()
    with _LOCK:
        items = load_blocklist()
        if did in items:
            items.pop(did, None)
            save_blocklist(items)
    return list_blocked()


def is_blocked(device_id: str, name: str = "", peer: str = "") -> bool:
    """按设备 id 判定；也兼容同一主机名/对端 IP 的重复接入。"""
    did = str(device_id or "").strip()
    with _LOCK:
        items = load_blocklist()
    if did and did in items:
        return True
    peer_ip = ""
    if peer:
        # peer 形如 "('192.168.1.5', 54321)"
        import re
        m = re.search(r"(\d+\.\d+\.\d+\.\d+)", str(peer))
        if m:
            peer_ip = m.group(1)
    for rec in items.values():
        if name and rec.get("name") and rec["name"] == name and name != "手机":
            return True
        if peer_ip and rec.get("peer") and peer_ip in str(rec["peer"]):
            return True
    return False
