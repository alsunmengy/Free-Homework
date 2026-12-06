#!/usr/bin/env python3
"""把"修前 / 修后"两张真机截图拼成一张对比图（带裁切放大与实测标注）。

不做任何"看图判断"：标注里的数字是调用方传进来的实测值（布局导出里算出来的重叠数、
像素统计算出来的爬升宽度），图只负责把差别摆在眼前。

用法：
  python3 tools/make_compare_images.py \
     --before a.png --after b.png --out out.png \
     --crop 390,430,700,570 --zoom 2 \
     --title "字形页 748×666：G2 缩略图与 G3 文字" \
     --before-note "重叠 3 处 / 截断 2 处" --after-note "重叠 0 处 / 截断 0 处"
"""
from __future__ import annotations

import argparse

from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/lxgw/LXGWWenKaiMono-Regular.ttf"


def font(size: int):
    try:
        return ImageFont.truetype(FONT, size)
    except Exception:
        return ImageFont.load_default()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", required=True)
    ap.add_argument("--after", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--crop", default=None, help="x1,y1,x2,y2")
    ap.add_argument("--zoom", type=int, default=2)
    ap.add_argument("--title", default="")
    ap.add_argument("--before-note", default="")
    ap.add_argument("--after-note", default="")
    args = ap.parse_args()

    b = Image.open(args.before).convert("RGB")
    a = Image.open(args.after).convert("RGB")
    # 尺寸不同就补边（左上对齐），**不做缩放** —— 缩放会改变文字像素，图就不算证据了
    W = max(b.width, a.width)
    H = max(b.height, a.height)
    if b.size != (W, H) or a.size != (W, H):
        def pad(im):
            c = Image.new("RGB", (W, H), (14, 14, 16))
            c.paste(im, (0, 0))
            return c
        b, a = pad(b), pad(a)

    pad, head, note = 24, 34, 26
    zoom_img = None
    if args.crop:
        x1, y1, x2, y2 = (int(v) for v in args.crop.split(","))
        z = args.zoom
        zb = b.crop((x1, y1, x2, y2)).resize(((x2 - x1) * z, (y2 - y1) * z), Image.NEAREST)
        za = a.crop((x1, y1, x2, y2)).resize(((x2 - x1) * z, (y2 - y1) * z), Image.NEAREST)
        zw, zh = zb.size
        zoom_img = Image.new("RGB", (zw, zh * 2 + head * 2 + note * 2 + pad), (14, 14, 16))
        zd = ImageDraw.Draw(zoom_img)
        zd.text((10, 6), f"修复前 · {args.before_note}", font=font(18), fill=(226, 186, 108))
        zoom_img.paste(zb, (0, head))
        y2pos = head + zh + (head + note) // 2
        zd.text((10, y2pos - head + 4), f"修复后 · {args.after_note}", font=font(18), fill=(120, 220, 160))
        zoom_img.paste(za, (0, y2pos))
        zd.text((10, y2pos + zh + 2), f"放大 {z}×（最近邻，未插值） · 裁切 {args.crop}", font=font(15), fill=(150, 150, 158))

    tw = W + (zoom_img.width + pad if zoom_img else 0)
    th = H * 2 + head * 2 + note * 2 + pad * 2      # 两张图上下各一份，别把"修复后"裁掉
    out = Image.new("RGB", (tw + pad * 2, th), (14, 14, 16))
    d = ImageDraw.Draw(out)
    d.text((pad, 8), args.title, font=font(22), fill=(240, 240, 244))
    d.text((pad, head + 6), "修复前 " + args.before_note, font=font(17), fill=(226, 186, 108))
    out.paste(b, (pad, head + note))
    y2 = head + note + H + head
    d.text((pad, y2 - head + 6), "修复后 " + args.after_note, font=font(17), fill=(120, 220, 160))
    out.paste(a, (pad, y2))
    if zoom_img:
        out.paste(zoom_img, (pad + W + pad, head + note))
    out.save(args.out)
    print(f"已写 {args.out}  {out.size}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
