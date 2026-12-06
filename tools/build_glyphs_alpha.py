#!/usr/bin/env python3
"""build_glyphs_alpha.py —— alpha 通道确定性拆字（命令行薄壳）

真正的算法在 `src/glyphcut.py`（numpy + Pillow，不依赖 scipy），
这样 Windows 绿色包里的 GUI 也能跑同一套逻辑，两边结果逐字节一致。

用法:
  python3 tools/build_glyphs_alpha.py A.png A Answer/A
  python3 tools/build_glyphs_alpha.py E.png E Answer/E --strict
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import glyphcut  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("letter")
    ap.add_argument("out")
    ap.add_argument("--alpha-th", type=int, default=glyphcut.DEFAULTS["alpha_th"])
    ap.add_argument("--min-area", type=int, default=glyphcut.DEFAULTS["min_area"])
    ap.add_argument("--gap-ratio", type=float, default=glyphcut.DEFAULTS["gap_ratio"])
    ap.add_argument("--strict", action="store_true", help="有剔除块时返回非 0")
    args = ap.parse_args()

    p = dict(glyphcut.DEFAULTS)
    p["alpha_th"] = args.alpha_th
    p["min_area"] = args.min_area
    p["gap_ratio"] = args.gap_ratio
    letter = args.letter          # 不做大写转换：a 与 A 是两种字形
    try:
        res = glyphcut.cut_sheet(args.src, letter, args.out, p)
    except glyphcut.GlyphCutError as e:
        print(f"[错误] {e}", file=sys.stderr)
        return 2

    rep, meta = res["report"], res["meta"]
    print(f"[{letter}] {meta['size'][0]}x{meta['size'][1]} alpha>{p['alpha_th']} "
          f"→ 连通域 {rep['components_kept']}(+{len(rep['tiny_dropped'])} 噪点) "
          f"→ 归组 {rep['groups']} → 拆分 {len(rep['splits'])} → 候选 {rep['candidates']} "
          f"→ 通过 {rep['accepted']} / 剔除 {len(rep['rejected'])}")
    for rj in rep["rejected"]:
        print(f"    剔除 {rj['bbox']}  {rj['reason']}")
    print("contact:", glyphcut.contact_sheet(args.out, letter))
    if args.strict and rep["rejected"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
