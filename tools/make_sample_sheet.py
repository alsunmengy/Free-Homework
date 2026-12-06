#!/usr/bin/env python3
"""make_sample_sheet.py —— 生成一张"任意字符"测试素材表（透明底 RGBA，模拟手写）

用途：验证拆字对**任意字符**都成立（不只是 A~F）。
产物是一张 PNG：透明背景、黑色笔画，每个字符占一个格子；
为了贴近真实手写，每个字符带轻微旋转与位置抖动（但同一 seed 可复现）。

用法:
  python tools/make_sample_sheet.py out.png "GHKMa b172中甲" [--cols 6] [--size 320] [--seed 7]
  python tools/make_sample_sheet.py out.png "G H K"          # 空格用来分隔，不会画出来

设计说明：
- 每个字单独一格、格与格之间留足空白 —— 这是拆字算法能正确归组的前提，
  真实手写素材也应该是这样（界面上会提示"字与字之间要留白"）。
- 字体优先用包内/系统里的霞鹜文楷（和本项目的手写风格一致），缺失则退回默认字体。
"""
from __future__ import annotations

import argparse
import os
import random
import sys

from PIL import Image, ImageDraw, ImageFont

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/lxgw/LXGWWenKai-Medium.ttf",
    "/usr/share/fonts/truetype/lxgw/LXGWWenKai-Regular.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "C:/Windows/Fonts/msyh.ttc",
)


def pick_font(size: int):
    for path in FONT_CANDIDATES:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size), path
            except OSError:
                continue
    return ImageFont.load_default(), "(default)"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("chars", help="要画的字符；空格是分隔符，不会画出来")
    ap.add_argument("--cols", type=int, default=5)
    ap.add_argument("--size", type=int, default=320, help="每格边长（像素）")
    ap.add_argument("--font-size", type=int, default=200)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--jitter", type=float, default=1.0, help="旋转/偏移抖动强度；0=完全对齐")
    args = ap.parse_args()

    chars = [c for c in args.chars if not c.isspace()]
    if not chars:
        print("没有字符", file=sys.stderr)
        return 2
    rng = random.Random(args.seed)
    cell = args.size
    cols = max(1, args.cols)
    rows = (len(chars) + cols - 1) // cols
    sheet = Image.new("RGBA", (cols * cell, rows * cell), (0, 0, 0, 0))
    font, font_path = pick_font(args.font_size)

    for i, ch in enumerate(chars):
        # 单独一层：先画字，再旋转，最后贴到格子里（保证透明底 + 笔画边缘保留 alpha）
        tile = Image.new("RGBA", (cell, cell), (0, 0, 0, 0))
        d = ImageDraw.Draw(tile)
        box = d.textbbox((0, 0), ch, font=font)
        w, h = box[2] - box[0], box[3] - box[1]
        jx = rng.uniform(-0.06, 0.06) * cell * args.jitter
        jy = rng.uniform(-0.06, 0.06) * cell * args.jitter
        ang = rng.uniform(-4, 6) * args.jitter
        d.text(((cell - w) / 2 - box[0] + jx, (cell - h) / 2 - box[1] + jy),
               ch, font=font, fill=(18, 18, 20, 255))
        tile = tile.rotate(ang, resample=Image.BICUBIC, fillcolor=(0, 0, 0, 0))
        sheet.paste(tile, ((i % cols) * cell, (i // cols) * cell), tile)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    sheet.save(args.out)
    print(f"写出 {args.out}  {sheet.width}x{sheet.height}  字符 {len(chars)} 个: {' '.join(chars)}")
    print(f"字体: {font_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
