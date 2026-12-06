#!/usr/bin/env python3
"""量文字"锐/糊"的确定性指标（不看图、不猜，全部是像素统计）。

为什么要这些数：
  界面上的字是 8~40px 的深色底白字。同一串字，光栅化时如果笔画正好落在像素列上，
  笔画只有"很亮"和"很暗"两种值；如果落在两列中间，每个笔画就会摊成两列中间灰。
  所以"糊"在像素上等价于：过渡带像素占比高 + 边缘爬升宽度大。

输出（每个都是一张 PNG 的一个标量）：
  mid_share   紧贴笔画的像素里，亮度落在 bg~fg 中间段的占比（越低越锐）
  ramp_px     水平方向上 bg→fg 过渡带平均像素数（1.0 ≈ 一像素完成，2.0 ≈ 摊开）
  g99         边缘亮度梯度 99 分位（越高越锐）
  ct_fringe   笔画附近带子像素彩边（max|R-G|,|G-B|,|R-B| >= 20）的像素占比（ClearType 生效则 >0）

用法：
  python3 tools/measure_text_crisp.py 图1.png [图2.png ...] [--json out.json]
"""
from __future__ import annotations

import json
import sys

import numpy as np
from PIL import Image


def load_lum(path: str):
    im = Image.open(path)
    a = np.asarray(im).astype(np.int32)
    if a.ndim == 2:
        r = g = b = a
    else:
        r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
        if a.shape[2] == 4:                     # 有 alpha 就按黑底合成，避免读到未预乘的颜色
            al = (a[:, :, 3:4] / 255.0)
            r = np.clip(np.round(r[:, :, None] * al), 0, 255).astype(np.int32)[:, :, 0]
            g = np.clip(np.round(g[:, :, None] * al), 0, 255).astype(np.int32)[:, :, 0]
            b = np.clip(np.round(b[:, :, None] * al), 0, 255).astype(np.int32)[:, :, 0]
    lum = (r * 299 + g * 587 + b * 114) // 1000
    dev = np.maximum(np.maximum(np.abs(r - g), np.abs(g - b)), np.abs(r - b))
    return lum, dev


def measure(path: str) -> dict:
    lum, dev = load_lum(path)
    h, w = lum.shape
    bg = int(np.percentile(lum, 20))
    fg = int(np.percentile(lum, 99.5))
    rng = max(1, fg - bg)

    ink = lum > bg + int(rng * 0.55)            # 笔画核心
    ink_n = int(ink.sum())
    if ink_n < 200:
        return {"file": path, "size": [w, h], "bg": bg, "fg": fg, "ink_px": ink_n,
                "mid_share": None, "ramp_px": None, "g99": None, "ct_fringe": None}

    # 笔画的直接邻居（上下左右各 1 像素）——"过渡带"就住在这里
    nb = np.zeros_like(ink)
    nb[1:, :] |= ink[:-1, :]
    nb[:-1, :] |= ink[1:, :]
    nb[:, 1:] |= ink[:, :-1]
    nb[:, :-1] |= ink[:, 1:]
    nb &= ~ink
    nb_n = int(nb.sum())

    lo = bg + rng * 0.25
    hi = bg + rng * 0.75
    mid_share = float(((lum > lo) & (lum < hi) & nb).sum()) / max(1, nb_n)
    ct_fringe = float(((dev >= 20) & nb).sum()) / max(1, nb_n)

    # 水平爬升宽度：只在"笔画核心的左右邻居"所在的扫描线上量
    ramp_px = []
    rows = np.where(ink.any(axis=1))[0]
    for y in rows[:: max(1, len(rows) // 400 or 1)]:
        row = lum[y]
        cols = np.where(nb[y])[0]
        for x in cols[:: max(1, len(cols) // 60 or 1)]:
            # 找到这一侧的外沿方向
            if x + 1 < w and ink[y, x + 1]:
                sgn, xx = 1, x
            elif x - 1 >= 0 and ink[y, x - 1]:
                sgn, xx = -1, x
            else:
                continue
            n = 0
            k = xx
            while 0 <= k < w and lo <= row[k] < hi:
                n += 1
                k -= sgn
            if n:
                ramp_px.append(n)
    ramp = float(np.mean(ramp_px)) if ramp_px else None

    gy, gx = np.gradient(lum.astype(np.float32))
    grad = np.maximum(np.abs(gx), np.abs(gy))
    g99 = float(np.percentile(grad[nb], 99)) if nb_n else None

    return {
        "file": path, "size": [w, h], "bg": bg, "fg": fg, "ink_px": ink_n,
        "mid_share": round(mid_share, 4),
        "ramp_px": round(ramp, 3) if ramp is not None else None,
        "g99": round(g99, 1) if g99 is not None else None,
        "ct_fringe": round(ct_fringe, 4),
    }


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = None
    for i, a in enumerate(sys.argv):
        if a == "--json" and i + 1 < len(sys.argv):
            out = sys.argv[i + 1]
    rows = [measure(p) for p in args]
    for r in rows:
        print(f"[{r['file'].split('/')[-1]}]")
        print(f"  尺寸 {r['size']}  bg={r['bg']} fg={r['fg']} 笔画像素={r['ink_px']}")
        print(f"  中间调占比 mid_share={r['mid_share']}  爬升宽度 ramp_px={r['ramp_px']}px  "
              f"边缘梯度 p99={r['g99']}  彩边占比 ct_fringe={r['ct_fringe']}")
    if out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=2)
        print(f"\n已写 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
