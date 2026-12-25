# -*- coding: utf-8 -*-
"""整理分发目录：便携版 zip + SHA256SUMS.txt。

用法（项目根目录）:
  python tools/package_dist.py
"""
import hashlib
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = "1.0.0"
BUILD_DIR = ROOT / "dist_build" / "CampusLink"
DIST = ROOT / "dist"
STAGE = ROOT / "build" / "portable" / "CampusLink"
PORTABLE_ZIP = DIST / f"CampusLink-Portable-{VERSION}.zip"
SETUP_EXE = DIST / f"CampusLink-Setup-{VERSION}.exe"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    if not BUILD_DIR.exists():
        raise SystemExit(f"missing build output: {BUILD_DIR}")
    DIST.mkdir(parents=True, exist_ok=True)

    # 1) 便携版 staging：exe + _internal + 文档
    if STAGE.exists():
        shutil.rmtree(STAGE)
    shutil.copytree(BUILD_DIR, STAGE)
    for doc in ("README.md", "LICENSE.txt", "CHANGELOG.md"):
        shutil.copy2(ROOT / doc, STAGE / doc)

    # 2) 便携版 zip（解压后得到 CampusLink/ 文件夹）
    if PORTABLE_ZIP.exists():
        PORTABLE_ZIP.unlink()
    with zipfile.ZipFile(PORTABLE_ZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in sorted(STAGE.parent.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(STAGE.parent))
    print("portable:", PORTABLE_ZIP, PORTABLE_ZIP.stat().st_size)

    # 3) SHA256 校验文件
    lines = []
    for f in (SETUP_EXE, PORTABLE_ZIP):
        if f.exists():
            lines.append(f"{sha256(f)}  {f.name}")
    if lines:
        (DIST / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("sha256 written:", len(lines))


if __name__ == "__main__":
    main()
