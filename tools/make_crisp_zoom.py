#!/usr/bin/env python3
"""把一张真机截图里的文字局部放大，并把 measure_text_crisp.py 的实测值标在图上。

用途：给"清晰度"留证据。放大用最近邻（不插值），所以看到的就是原始像素；
标注里的数字全部来自像素统计，不是人眼判断。

用法：
  python3 tools/make_crisp_zoom.py IN.png OUT.png --crop 36,60,700,180 --zoom 3
"""
from __future__ import annotations

import argparse
import importlib.util
import os

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONT = "/usr/share/fonts/truetype/lxgw/LXGWWenKaiMono-Regular.ttf"


def _load_measure():
    spec = importlib.util.spec_from_file_location("mtc", os.path.join(HERE, "measure_text_crisp.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def font(size: int):
    try:
        return ImageFont.truetype(FONT, size)
    except Exception:
        return ImageFont.load_default()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--crop", required=True, help="x1,y1,x2,y2")
    ap.add_argument("--zoom", type=int, default=3)
    ap.add_argument("--title", default="")
    args = ap.parse_args()

    m = _load_measure().measure(args.src)
    im = Image.open(args.src).convert("RGB")
    x1, y1, x2, y2 = (int(v) for v in args.crop.split(","))
    z = args.zoom
    crop = im.crop((x1, y1, x2, y2)).resize(((x2 - x1) * z, (y2 - y1) * z), Image.NEAREST)

    head, foot, pad = 40, 64, 18
    out = Image.new("RGB", (crop.width + pad * 2, crop.height + head + foot + pad), (14, 14, 16))
    d = ImageDraw.Draw(out)
    d.text((pad, 8), args.title or "文字清晰度 · 最近邻放大（未插值）", font=font(20), fill=(240, 240, 244))
    out.paste(crop, (pad, head))
    lines = [
        f"亮度过渡 ramp_px = {m['ramp_px']}（1.0 = 一个像素走完 → 原生像素级）",
        f"边缘梯度 p99 = {m['g99']} / 255    中间调占比 = {m['mid_share']}",
        f"子像素彩边占比 = {m['ct_fringe']}（>0 说明 ClearType 子像素渲染在生效，不是灰阶糊）",
        f"图源 {os.path.basename(args.src)}  {m['size'][0]}×{m['size'][1]}  裁切 {args.crop}  放大 {z}×",
    ]
    y = crop.height + head + 4
    for ln in lines:
        d.text((pad, y), ln, font=font(15), fill=(160, 160, 168))
        y += 16
    out.save(args.out)
    print(f"已写 {args.out}  {out.size}")
    print({k: m[k] for k in ("ramp_px", "g99", "mid_share", "ct_fringe")})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
