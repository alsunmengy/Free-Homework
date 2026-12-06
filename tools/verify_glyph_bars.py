#!/usr/bin/env python3
"""verify_glyph_bars.py <字母> <目录> —— 独立复核已入库字形（不看构建期结论，重新从 PNG 算）

算法在 `src/glyphcut.py`：alpha>16 掩膜 → 两套信号数横杠 → 检查上/中(/下)区间覆盖。
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import glyphcut  # noqa: E402


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__ or "用法: verify_glyph_bars.py <字母> <目录>", file=sys.stderr)
        return 2
    letter, folder = sys.argv[1], sys.argv[2]      # 保留大小写：a 与 A 是两种字形
    r = glyphcut.verify_dir(letter, folder)
    if not r.get("expected_bars"):
        print(f"{letter}: 该字母不需要横杠校验（共 {r['total']} 个字形）")
        return 0
    print(f"{letter}: 共 {r['total']} 个字形 → 通过 {r['passed']} / 不通过 {r['failed']}"
          f"（期望横杠 {r['expected_bars']} 条）")
    print(f"   通过者横杠条数分布: {r['bar_hist']}")
    if r["failures"]:
        for f in r["failures"]:
            print(f"   ✗ {f['file']}: {f['why']}  centers={f['centers']}")
        return 1
    print(f"   其中检测到顶部横杠（center<=0.35）的: {r['top_bar_ok']}/{r['passed']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
