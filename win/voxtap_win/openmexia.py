# -*- coding: utf-8 -*-
"""OpenMexia 本机联动客户端（米家设备控制）。

OpenMexia 只监听 127.0.0.1 的随机端口，每次启动重新生成 token，
写在 `%APPDATA%\\OpenMexia\\mote-deck.json` 里：

```json
{"protocol":"openmexia-local-api","version":1,"host":"127.0.0.1",
 "port":52341,"token":"48位hex","app":"OpenMexia","appVersion":"0.1.13"}
```

我们只做「按键/语音 → 指令」这一层，米家登录与设备状态全部由 OpenMexia 负责，
不接触任何米家凭据。

用法：
    om = get_openmexia()
    if om.available():
        om.action("书房吸顶灯", "power_toggle")
        om.say("亮度调到 50")
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

PROTOCOL = "openmexia-local-api"


def discovery_path() -> Path:
    base = os.getenv("APPDATA") or str(Path.home())
    return Path(base) / "OpenMexia" / "mote-deck.json"


class OpenMexia:
    """一个很薄的 HTTP 客户端，失败一律返回 (False, 原因)，绝不抛给调用方。"""

    def __init__(self, path: Path | None = None, timeout: float = 4.0) -> None:
        self.path = path or discovery_path()
        self.timeout = timeout
        self._info: Optional[dict] = None

    # ---------------------------------------------------------- 发现
    def _read_info(self) -> Optional[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        if data.get("protocol") != PROTOCOL:
            return None
        if not data.get("port") or not data.get("token"):
            return None
        data.setdefault("host", "127.0.0.1")
        return data

    def info(self, refresh: bool = False) -> Optional[dict]:
        if refresh or self._info is None:
            self._info = self._read_info()
        return self._info

    def available(self) -> bool:
        return self.info(refresh=True) is not None

    def app_version(self) -> str:
        info = self.info()
        return str(info.get("appVersion", "")) if info else ""

    # ---------------------------------------------------------- 请求
    def _request(self, method: str, path: str,
                 body: dict | None = None) -> tuple[bool, object]:
        info = self.info(refresh=True)
        if not info:
            return False, "未找到 OpenMexia（请先启动它）"
        url = "http://%s:%s%s" % (info["host"], info["port"], path)
        data = None
        headers = {
            "Authorization": "Bearer " + str(info["token"]),
            "Accept": "application/json",
        }
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return True, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            try:
                payload = json.loads(e.read().decode("utf-8", "replace"))
                return False, payload.get("error") or ("HTTP %d" % e.code)
            except Exception:
                return False, "HTTP %d" % e.code
        except Exception as e:
            # 进程退出后 mote-deck.json 会被删掉，这里顺手清缓存
            self._info = None
            return False, "%s" % e

    # ---------------------------------------------------------- 接口
    def status(self) -> tuple[bool, object]:
        return self._request("GET", "/v1/status")

    def devices(self) -> tuple[bool, object]:
        ok, data = self._request("GET", "/v1/devices")
        if not ok:
            return ok, data
        return True, (data or {}).get("devices", [])

    def action(self, device: str, op: str) -> tuple[bool, object]:
        """device 可以是设备 id 或名称；op 见 OpenMexia 的 controls[].op。"""
        return self._request("POST", "/v1/action", {"device": device, "op": op})

    def say(self, text: str) -> tuple[bool, object]:
        """一句话指令，例如「打开客厅灯」「亮度调到 50」「空调 26 度」。"""
        text = (text or "").strip()
        if not text:
            return False, "内容为空"
        return self._request("POST", "/v1/say", {"text": text})


_instance: OpenMexia | None = None


def get_openmexia() -> OpenMexia:
    global _instance
    if _instance is None:
        _instance = OpenMexia()
    return _instance
