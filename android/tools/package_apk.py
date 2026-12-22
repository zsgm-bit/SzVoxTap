# -*- coding: utf-8 -*-
"""把 Flutter 构建出的 APK 复制成带版本号的文件名（App 打包硬规则）。

Flutter 固定输出 app-release.apk / app-<abi>-release.apk / app-debug.apk，
文件名里没有版本号；发布、发给测试机前必须经本脚本改名为
    app-release.apk          -> szVoxTap_v<ver>_<tag>.apk
    app-<abi>-release.apk    -> szVoxTap_v<ver>_<tag>_<abi>.apk
    app-debug.apk            -> szVoxTap_v<ver>_<tag>_debug.apk
    app-<abi>-debug.apk      -> szVoxTap_v<ver>_<tag>_<abi>_debug.apk

版本号来自 android/pubspec.yaml 的 `version: <name>+<code>`（与界面显示的
0.7.x+code 一致），不手填；构建时间戳取 --tag 或环境变量 VOX_BUILD_TAG。
若本机有 aapt2，会先读 APK 内嵌的 versionName/versionCode 与 pubspec 比对
（split-per-abi 产物 Flutter 会自动给 versionCode 加 1000*ABI 序号，如 arm64-v8a 的
0.7.3+6 内嵌为 0.7.3+2006，脚本按 ABI 折算后比对），
不一致的旧构建残留直接跳过并报错，绝不把旧包贴上新的版本号。

用法（android 目录下）：
    python tools/package_apk.py --tag 20261222160000
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ANDROID_DIR = Path(__file__).resolve().parent.parent
APK_DIR = ANDROID_DIR / "build" / "app" / "outputs" / "flutter-apk"
PUBSPEC = ANDROID_DIR / "pubspec.yaml"

# app-release.apk / app-debug.apk / app-arm64-v8a-release.apk ...
_APK_RE = re.compile(r"^app(?:-(?P<abi>[A-Za-z0-9_-]+))?-(?P<variant>release|debug)\.apk$")
_BADGING_RE = re.compile(r"versionCode='(\d+)'\s+versionName='([^']*)'")


def read_pubspec_version(pubspec: Path = PUBSPEC) -> tuple[str, int]:
    """返回 (versionName, versionCode)，如 ('0.7.3', 6)。"""
    for line in pubspec.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s.startswith("version:"):
            continue
        raw = s.split(":", 1)[1].strip()
        name, _, code = raw.partition("+")
        if name:
            return name, int(code) if code.isdigit() else 0
    raise ValueError(f"pubspec.yaml 缺少 version: <name>+<code> -> {pubspec}")


def versioned_name(version: str, tag: str = "", variant: str = "release",
                   abi: str = "") -> str:
    """带版本号的 APK 文件名（不含目录）。"""
    ver = (version or "").strip().lstrip("vV")
    if not ver:
        raise ValueError("缺少版本号")
    stem = f"szVoxTap_v{ver}"
    if (tag or "").strip():
        stem += f"_{tag.strip()}"
    if variant == "debug":
        stem += "_debug"
    if abi:
        stem += f"_{abi}"
    return stem + ".apk"


def find_aapt2() -> Path | None:
    roots: list[Path] = []
    for env in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        val = os.environ.get(env, "").strip()
        if val:
            roots.append(Path(val))
    roots += [
        Path.home() / "AppData" / "Local" / "Android" / "Sdk",
        Path("C:/dev/android-sdk"),
    ]
    for root in roots:
        bt = root / "build-tools"
        if not bt.is_dir():
            continue
        for ver_dir in sorted(bt.iterdir(), reverse=True):
            for exe in ("aapt2.exe", "aapt2"):
                cand = ver_dir / exe
                if cand.is_file():
                    return cand
    found = shutil.which("aapt2") or shutil.which("aapt2.exe")
    return Path(found) if found else None


def apk_embedded_version(aapt2: Path, apk: Path) -> tuple[str, int] | None:
    """读取 APK 内嵌的 (versionName, versionCode)；失败返回 None。"""
    try:
        proc = subprocess.run(
            [str(aapt2), "dump", "badging", str(apk)],
            capture_output=True, text=True, encoding="utf-8",
            errors="ignore", timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    m = _BADGING_RE.search(proc.stdout)
    if not m:
        return None
    return m.group(2), int(m.group(1))


# split-per-abi 时 Flutter Gradle 插件自动给 versionCode 加 1000 * ABI_VERSION
_ABI_VERSION_CODE = {"armeabi-v7a": 1, "arm64-v8a": 2, "x86": 3, "x86_64": 4}


def expected_version_codes(code: int, abi: str = "") -> set[int]:
    """该产物允许的内嵌 versionCode：整包为 pubspec 的 code，拆分包为 code + 1000*k。"""
    codes = {code}
    offset = _ABI_VERSION_CODE.get(abi or "")
    if offset and code < 1000:
        codes.add(code + 1000 * offset)
    return codes


def version_matches(embedded: tuple[str, int], version: str, code: int,
                    abi: str = "") -> bool:
    """内嵌 (versionName, versionCode) 是否与 pubspec 版本一致。"""
    name, ecode = embedded
    want_name = (version or "").strip().lstrip("vV")
    return name == want_name and ecode in expected_version_codes(code, abi)


def collect_versioned(apk_dir: Path = APK_DIR, tag: str = "",
                      pubspec: Path = PUBSPEC, out=print) -> list[Path]:
    """把 apk_dir 下的 Flutter 原始产物复制成带版本号文件名，返回新文件列表。"""
    version, code = read_pubspec_version(pubspec)
    aapt2 = find_aapt2()
    if aapt2 is None:
        out("[WARN] 未找到 aapt2，跳过内嵌版本校验")
    candidates = sorted(p for p in apk_dir.glob("app*.apk") if _APK_RE.match(p.name))
    if not candidates:
        out(f"[ERR] {apk_dir} 下没有 Flutter 构建产物（app*-release.apk / app-debug.apk）")
        return []
    produced: list[Path] = []
    stale: list[str] = []
    for apk in candidates:
        m = _APK_RE.match(apk.name)
        abi = m.group("abi") or ""
        variant = m.group("variant")
        if aapt2 is not None:
            embedded = apk_embedded_version(aapt2, apk)
            if embedded is None:
                stale.append(f"{apk.name}（无法读取内嵌版本）")
                continue
            if not version_matches(embedded, version, code, abi):
                stale.append(
                    f"{apk.name}（内嵌 {embedded[0]}+{embedded[1]}，"
                    f"pubspec 为 {version}+{code}）")
                continue
        dest = apk_dir / versioned_name(version, tag, variant, abi)
        shutil.copy2(apk, dest)
        produced.append(dest)
        mb = dest.stat().st_size / (1024 * 1024)
        out(f"[OK] {dest.name}  {mb:.1f} MB  {dest}")
    for item in stale:
        out(f"[SKIP] {item}：可能是旧构建残留，请重新构建")
    return produced


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把 Flutter APK 复制为带版本号的文件名")
    parser.add_argument("--tag", default=os.environ.get("VOX_BUILD_TAG", "").strip(),
                        help="构建时间戳，如 20261222160000；默认取 VOX_BUILD_TAG")
    args = parser.parse_args(argv)
    version, code = read_pubspec_version()
    print(f"pubspec version: {version}+{code}  tag: {args.tag or '-'}")
    produced = collect_versioned(APK_DIR, args.tag)
    if not produced:
        return 1
    print(f"packaged {len(produced)} apk(s), version v{version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
