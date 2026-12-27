#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a clean, reproducible pymol_zh.zip package for PyMOL Plugin Manager."""

from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = ROOT / "pymol_zh"
OUTPUT = ROOT / "pymol_zh.zip"
INCLUDE_FILES = ("__init__.py", "translations.py")


def build(output_path: Path = OUTPUT) -> Path:
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel in INCLUDE_FILES:
            src = PKG_DIR / rel
            if not src.is_file():
                raise FileNotFoundError(f"Missing package file: {src}")
            info = zipfile.ZipInfo(f"pymol_zh/{rel}")
            info.compress_type = zipfile.ZIP_DEFLATED
            # Uniform 0644 permissions across macOS/Linux/Windows
            info.external_attr = (0o100644 << 16)
            zf.writestr(info, src.read_bytes())
    return output_path


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else OUTPUT
    built = build(out)
    print(f"Built {built} ({built.stat().st_size} bytes)")
