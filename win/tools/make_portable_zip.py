# -*- coding: utf-8 -*-
"""把单文件 exe 打包成 zip 便携版（文件名沿用 exe 主干，必带版本号）。

便携版与安装版的区别：
- 安装版（直接发单文件 exe）：配置写在 %APPDATA%\\szVoxTap；
- zip 便携版（本脚本产物）：目录里带 portable.flag，程序识别后把配置、插件、
  模型、日志等全部放进同目录 SzVoxTapData\\，不写 AppData，整个文件夹可拷贝。

用法（win 目录下）：
    .venv\\Scripts\\python.exe tools\\make_portable_zip.py dist\\szVoxTap_v0.7.3_20261222160000.exe
产物：
    dist\\szVoxTap_v0.7.3_20261222160000_portable\\（exe + portable.flag + 使用说明.txt）
    dist\\szVoxTap_v0.7.3_20261222160000_portable.zip
exe 文件名不含 `_v<版本号>` 时直接报错，避免发出无版本号的包。
"""
from __future__ import annotations

import shutil
import sys
import zipfile
from pathlib import Path

_WIN_ROOT = Path(__file__).resolve().parent.parent
if str(_WIN_ROOT) not in sys.path:
    sys.path.insert(0, str(_WIN_ROOT))

from voxtap_win.packaging import portable_stem  # noqa: E402

FLAG_NAME = "portable.flag"
README_NAME = "使用说明.txt"
README_TEXT = """szVoxTap 便携版 {version}

1. 双击 exe 运行。文件夹里的 {flag} 不要删除，它表示“便携版”。
2. 配置、插件、模型、日志都保存在本目录的 SzVoxTapData\\ 内，不写入 AppData。
3. 整个文件夹可以拷到 U 盘或其他电脑使用；删除 SzVoxTapData 即恢复初始状态。
"""


def _version_label(exe_stem: str) -> str:
    core = exe_stem[len("szVoxTap_"):] if exe_stem.startswith("szVoxTap_") else exe_stem
    ver, tag = (core.split("_", 1) + [""])[:2]
    return f"{ver} ({tag})" if tag else ver


def make_portable(exe: Path) -> tuple[Path, Path]:
    exe = exe.resolve()
    if not exe.is_file():
        raise FileNotFoundError(exe)
    stem = portable_stem(exe.stem)
    folder = exe.parent / stem
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    shutil.copy2(exe, folder / exe.name)
    (folder / FLAG_NAME).write_text("portable\n", encoding="utf-8")
    (folder / README_NAME).write_text(
        README_TEXT.format(flag=FLAG_NAME, version=_version_label(exe.stem)),
        encoding="utf-8-sig")
    zip_path = exe.parent / (stem + ".zip")
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(folder.iterdir()):
            zf.write(item, arcname=f"{folder.name}/{item.name}")
    return folder, zip_path


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    folder, zip_path = make_portable(Path(argv[1]))
    print("portable folder:", folder)
    print("portable zip   :", zip_path, zip_path.stat().st_size, "bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
