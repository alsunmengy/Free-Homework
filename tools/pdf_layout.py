#!/usr/bin/env python3
"""从 PDF 文本层提取题号坐标 → layout.json

用法: python3 tools/pdf_layout.py sample.pdf -o layout.json
只支持有文本层的 PDF；扫描件/照片会明确报错（本项目不做 OCR）。
"""
from __future__ import annotations

import argparse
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

from src import pdf_layout   # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("-o", "--out", default="layout.json")
    ap.add_argument("--max-x", type=float, default=100.0, help="行首题号的 xMin 上限（pt）")
    ap.add_argument("--min-height", type=float, default=12.0, help="题号最小字高（pt）")
    ap.add_argument("--allow-inline", action="store_true", help="也接受正文里的 ___41___ 位置")
    args = ap.parse_args()

    try:
        data = pdf_layout.build(args.pdf, args.out, max_x=args.max_x,
                                min_height=args.min_height, allow_inline=args.allow_inline)
    except pdf_layout.LayoutError as e:
        print(f"[错误] {e}", file=sys.stderr)
        return 1

    per_page: dict[int, list[str]] = {}
    for q in data["questions"]:
        per_page.setdefault(q["page"], []).append(q["num"])
    print(f"写出 {args.out}: {len(data['questions'])} 个题号")
    for page in sorted(per_page):
        print(f"  第 {page} 页: {','.join(per_page[page])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
