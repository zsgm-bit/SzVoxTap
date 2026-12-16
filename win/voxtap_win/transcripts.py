# -*- coding: utf-8 -*-
"""识别记录：后台加密落盘，提供搜索 / 查看 / 导出 / 删除。

只用标准库：
- 每条记录一行 `nonce.ciphertext.mac`（base64）；
- 密钥由本机身份信息（主机名 / 用户名 / MAC）+ 随机盐经 PBKDF2 派生，
  加密用 HMAC-SHA256 计数器模式生成密钥流异或，认证用 HMAC-SHA256；
- 单独拷走 `transcripts.enc` 无法还原明文，篡改的行在读取时被忽略。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import platform
import threading
import time
import uuid
from pathlib import Path

from .paths import config_dir

_PEPPER = b"szvoxtap-transcript-v1"
_KDF_ROUNDS = 60000


def _b64e(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


class TranscriptStore:
    def __init__(self, directory: Path | str | None = None) -> None:
        base = Path(directory) if directory else config_dir()
        self.path = base / "transcripts.enc"
        self.salt_path = base / "transcripts.salt"
        self._key: bytes | None = None
        self._lock = threading.RLock()

    # ---------------------------------------------------------- 加密
    @staticmethod
    def _machine_secret() -> bytes:
        try:
            node = str(uuid.getnode())
        except Exception:
            node = ""
        try:
            import getpass
            user = getpass.getuser()
        except Exception:
            user = ""
        parts = [platform.node() or "", user, node]
        return ("\x1f".join(parts).encode("utf-8")
                + b"\x1f" + _PEPPER)

    def _load_salt(self) -> bytes:
        try:
            data = self.salt_path.read_bytes()
        except OSError:
            data = b""
        if len(data) < 16:
            data = os.urandom(16)
            try:
                self.salt_path.parent.mkdir(parents=True, exist_ok=True)
                self.salt_path.write_bytes(data)
            except OSError:
                pass
        return data[:16]

    def _derive_key(self) -> bytes:
        if self._key is None:
            self._key = hashlib.pbkdf2_hmac(
                "sha256", self._machine_secret(), self._load_salt(),
                _KDF_ROUNDS, 32)
        return self._key

    def _subkeys(self) -> tuple[bytes, bytes]:
        key = self._derive_key()
        enc = hmac.new(key, b"enc", hashlib.sha256).digest()
        mac = hmac.new(key, b"mac", hashlib.sha256).digest()
        return enc, mac

    @staticmethod
    def _xor_stream(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
        out = bytearray(len(data))
        counter = 0
        pos = 0
        while pos < len(data):
            block = hmac.new(
                enc_key, nonce + counter.to_bytes(4, "big"),
                hashlib.sha256).digest()
            n = min(len(block), len(data) - pos)
            for i in range(n):
                out[pos + i] = data[pos + i] ^ block[i]
            pos += n
            counter += 1
        return bytes(out)

    def _encrypt(self, plaintext: bytes) -> str:
        enc_key, mac_key = self._subkeys()
        nonce = os.urandom(12)
        ct = self._xor_stream(enc_key, nonce, plaintext)
        mac = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
        return "%s.%s.%s" % (_b64e(nonce), _b64e(ct), _b64e(mac))

    def _decrypt(self, token: str) -> bytes | None:
        try:
            parts = token.strip().split(".")
            if len(parts) != 3:
                return None
            nonce, ct, mac = (_b64d(p) for p in parts)
        except Exception:
            return None
        if len(nonce) != 12:
            return None
        enc_key, mac_key = self._subkeys()
        want = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(want, mac):
            return None
        return self._xor_stream(enc_key, nonce, ct)

    # ---------------------------------------------------------- 读写
    def _read_all(self) -> list[dict]:
        with self._lock:
            try:
                raw = self.path.read_text(encoding="utf-8")
            except OSError:
                return []
        rows: list[dict] = []
        for token in raw.splitlines():
            token = token.strip()
            if not token:
                continue
            plain = self._decrypt(token)
            if plain is None:
                continue
            try:
                row = json.loads(plain.decode("utf-8"))
            except Exception:
                continue
            if isinstance(row, dict) and row.get("text"):
                rows.append(row)
        rows.sort(key=lambda r: float(r.get("ts") or 0.0))
        return rows

    def _write_all(self, rows: list[dict]) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".enc.tmp")
            with tmp.open("w", encoding="utf-8", newline="\n") as fh:
                for row in rows:
                    raw = json.dumps(row, ensure_ascii=False).encode("utf-8")
                    fh.write(self._encrypt(raw) + "\n")
            os.replace(str(tmp), str(self.path))

    def add(self, text: str, engine: str = "", ok: bool = True,
            how: str = "", ts: float | None = None) -> dict | None:
        text = (text or "").strip()
        if not text:
            return None
        row = {
            "id": uuid.uuid4().hex[:12],
            "ts": float(ts if ts is not None else time.time()),
            "text": text[:4000],
            "engine": str(engine or ""),
            "ok": bool(ok),
            "how": str(how or ""),
        }
        token = self._encrypt(json.dumps(row, ensure_ascii=False).encode("utf-8"))
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8", newline="\n") as fh:
                    fh.write(token + "\n")
            except OSError:
                return None
        return row

    def load(self) -> list[dict]:
        return self._read_all()

    def search(self, query: str = "") -> list[dict]:
        rows = self._read_all()
        keyword = (query or "").strip().lower()
        if not keyword:
            return rows
        return [r for r in rows
                if keyword in str(r.get("text", "")).lower()
                or keyword in str(r.get("engine", "")).lower()
                or keyword in str(r.get("how", "")).lower()]

    def delete(self, ids: list[str] | set[str]) -> int:
        wanted = {str(i) for i in ids if i}
        if not wanted:
            return 0
        rows = self._read_all()
        kept = [r for r in rows if str(r.get("id")) not in wanted]
        removed = len(rows) - len(kept)
        if removed:
            try:
                self._write_all(kept)
            except OSError:
                return 0
        return removed

    def clear(self) -> int:
        rows = self._read_all()
        try:
            with self._lock:
                if self.path.exists():
                    self.path.unlink()
        except OSError:
            return 0
        return len(rows)

    @staticmethod
    def format_row(row: dict) -> str:
        try:
            ts = time.strftime("%Y-%m-%d %H:%M:%S",
                               time.localtime(float(row.get("ts") or 0)))
        except Exception:
            ts = ""
        meta = " / ".join(x for x in (
            str(row.get("engine") or ""),
            str(row.get("how") or "")) if x)
        return "[%s]%s %s" % (ts, (" [" + meta + "]") if meta else "",
                              row.get("text", ""))

    def export_text(self, rows: list[dict] | None = None) -> str:
        target = self._read_all() if rows is None else rows
        lines = [
            "szVoxTap 识别记录导出",
            "导出时间 %s · 共 %d 条" % (
                time.strftime("%Y-%m-%d %H:%M:%S"), len(target)),
            "=" * 48,
        ]
        lines.extend(self.format_row(r) for r in target)
        return "\n".join(lines) + "\n"


_stores: dict[str, TranscriptStore] = {}
_stores_lock = threading.Lock()


def get_store() -> TranscriptStore:
    directory = config_dir()
    key = str(directory)
    with _stores_lock:
        store = _stores.get(key)
        if store is None:
            store = TranscriptStore(directory)
            _stores[key] = store
        return store


def reset_store() -> None:
    """测试用：清空缓存，下次调用重新按当前配置目录定位。"""
    with _stores_lock:
        _stores.clear()
