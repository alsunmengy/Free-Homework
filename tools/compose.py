#!/usr/bin/env python3
"""贴图阶段：answer.json + 400dpi 页面 → out/<日期_时分>/page-N.png + placement.json + 成品 PDF

这一步**完全不调用任何模型**：只读 answer.json、扫字形库、随机取值/角度/缩放、旋转缩放、贴图。

用法:
  python3 tools/compose.py                        # 新建 out/<日期_时分>/ 并写入
  python3 tools/compose.py --out out/2026-12-06_1530   # 指定目录（run.sh 用）
  python3 tools/compose.py --seed 2026            # 固定 seed，可复现
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys

import sys as _sys
for _s in (_sys.stdout, _sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import answers as answers_mod   # noqa: E402
from src import compose as compose_mod   # noqa: E402
from src import glyphs as glyphs_mod     # noqa: E402
from src import paths                    # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--layout", default="layout.json")
    ap.add_argument("--answers", default="answer.json")
    ap.add_argument("--pages", default="pages")
    ap.add_argument("--out", default=None, help="本次输出目录；不给则新建 out/<日期_时分>/")
    ap.add_argument("--glyphs", default="Answer")
    ap.add_argument("--dpi", type=int, default=400)
    ap.add_argument("--seed", type=int, default=None, help="随机种子；不填则随机并记录到 placement.json")
    ap.add_argument("--glyph-offsets", default=None,
                    help="字符偏移量 JSON（上/下/左/右，像素）；不填则读 %%APPDATA%%\\\\FreeHomework\\\\glyph_offsets.json")
    ap.add_argument("--anchor-priority", default=None,
                    help="答题位置优先级，逗号分隔：answer_area,brackets,underline,number_before")
    args = ap.parse_args()

    for name, hint in [(args.layout, "python3 tools/pdf_layout.py 试卷.pdf"),
                       (args.answers, "python3 tools/generate_answers.py --pdf 试卷.pdf")]:
        path = name if os.path.isabs(name) else os.path.join(ROOT, name)
        if not os.path.isfile(path):
            print(f"缺少 {path}\n  先跑：{hint}", file=sys.stderr)
            return 2

    layout_path = args.layout if os.path.isabs(args.layout) else os.path.join(ROOT, args.layout)
    answers_path = args.answers if os.path.isabs(args.answers) else os.path.join(ROOT, args.answers)
    pages_path = args.pages if os.path.isabs(args.pages) else os.path.join(ROOT, args.pages)
    glyph_path = args.glyphs if os.path.isabs(args.glyphs) else os.path.join(ROOT, args.glyphs)

    out_dir = os.path.abspath(args.out) if args.out else paths.new_run_dir(ROOT)
    os.makedirs(out_dir, exist_ok=True)

    layout = json.load(open(layout_path, encoding="utf-8"))
    answer_data = answers_mod.load(answers_path)

    # 字符偏移量（GUI 的「字符偏移…」菜单写入）：上/下/左/右，像素 @ 本次 DPI
    offsets_path = args.glyph_offsets
    if not offsets_path:
        _base = os.environ.get("APPDATA") or os.path.expanduser("~")
        offsets_path = os.path.join(_base, "FreeHomework", "glyph_offsets.json")
    glyph_offsets = {}
    if os.path.isfile(offsets_path):
        try:
            with open(offsets_path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                glyph_offsets = raw
            print(f"[偏移] {offsets_path} → {len(glyph_offsets)} 个字符有偏移设置")
        except Exception as e:
            print(f"[偏移] 读取失败，按全部 0 处理：{e}")

    seed = args.seed if args.seed is not None else random.randrange(1_000_000)
    print(f"[随机] seed = {seed}（写进 placement.json，可原样复现）")
    print(f"[输出] {out_dir}")
    print(f"RUN_DIR={out_dir}")

    offset_parts = [s.strip() for s in (args.anchor_priority or "").split(",") if s.strip()]
    anchor_priority = offset_parts or None
    try:
        placement = compose_mod.run(layout, answer_data, pages_path, out_dir,
                                    glyph_path, args.dpi, seed,
                                    glyph_offsets=glyph_offsets,
                                    anchor_priority=anchor_priority)
    except (compose_mod.ComposeError, glyphs_mod.GlyphError, answers_mod.AnswerError) as e:
        print(f"[失败] {e}", file=sys.stderr)
        return 3

    t = placement["totals"]
    print(f"\n[完成] 贴了 {t['stickers']} 个字母，覆盖 {t['questions_covered']}/{t['questions']} 道题；"
          f"其中易错题 {t['easy_wrong_questions']} 道、多选 {t['multi_questions']} 道。")
    print("[LLM] 本阶段调用 0 次（纯脚本）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
