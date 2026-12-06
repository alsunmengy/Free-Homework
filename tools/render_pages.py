#!/usr/bin/env python3
"""把 PDF 渲染成逐页 PNG（默认 400 DPI，A4 → 3308×4678）。

跨平台：poppler 的 `pdftoppm` 在就用它，没有就用 PyMuPDF（Windows 绿色包自带）。

用法:
  python tools/render_pages.py sample.pdf [输出目录] [DPI]
  python tools/render_pages.py sample.pdf pages 300
"""
from __future__ import annotations

import os
import sys

import sys as _sys
for _s in (_sys.stdout, _sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import pdfio  # noqa: E402


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        return 1
    pdf = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else "pages"
    dpi = int(sys.argv[3]) if len(sys.argv) > 3 else 400
    if not os.path.isfile(pdf):
        print(f"PDF 不存在: {pdf}", file=sys.stderr)
        return 1
    try:
        paths = pdfio.render(pdf, out, dpi)
    except pdfio.PDFError as e:
        print(f"[错误] {e}", file=sys.stderr)
        return 1
    print(f"完成：{len(paths)} 页 @ {dpi}DPI → {out}（后端 {pdfio.backend()}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
