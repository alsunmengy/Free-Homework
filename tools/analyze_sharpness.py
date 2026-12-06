#!/usr/bin/env python3
"""analyze_sharpness.py —— 用像素统计判断"糊不糊"，不靠眼睛看。

为什么不靠识图：结论必须可复现。这里只用 numpy 对 PNG 做确定性统计。

测的四个量：
1. **尺寸 1:1**：PNG 像素尺寸 vs 请求的客户区尺寸。截图被缩放会立刻露馅。
2. **ClearType 影色比**（subpixel fringe ratio）：
   ClearType 在字形边缘产生 R≠G≠B 的彩色条纹。统计"文字边缘像素里有彩色偏移的比例"。
   灰阶抗锯齿（或无抗锯齿）时这个比例接近 0 —— 这是判断"是否真的开了 ClearType"的硬指标。
3. **边缘梯度**（edge sharpness）：沿水平方向的一阶差分，在文字边缘取 99 分位。
   数值越高、跨越 1~2 像素完成过渡，就越锐；若是低分辨率放大，过渡会摊到 3+ 像素、分位数变低。
4. **过渡宽度**（ramp width）：统计强边缘处"从背景到前景"经历多少像素。
   1~2 px = 原生清晰；>=3 px = 被缩放/半透明叠加糊了。

用法:
  python tools/analyze_sharpness.py shot.png [--expect 1888x1016] [--region 40,120,900,260]
  python tools/analyze_sharpness.py a.png b.png --compare     # 两图对比
退出码：0 正常；2 参数错误。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
from PIL import Image


def load(path: str) -> np.ndarray:
    im = Image.open(path).convert("RGB")
    return np.asarray(im).astype(np.int16)


def stats(path: str, region: tuple[int, int, int, int] | None = None,
          expect: tuple[int, int] | None = None) -> dict:
    a = load(path)
    H, W = a.shape[:2]
    if region:
        x0, y0, x1, y1 = region
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(W, x1), min(H, y1)
        a = a[y0:y1, x0:x1]
    if a.size == 0:
        raise SystemExit("区域为空")

    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    lum = (r * 299 + g * 587 + b * 114) // 1000

    # --- 1) 尺寸 ---
    size_ok = None
    if expect:
        size_ok = (W == expect[0] and H == expect[1])

    # --- 2) ClearType 影色比 ---
    # 原理：界面底色/文字色都是中性灰，灰阶抗锯齿只会产出 R=G=B 的像素；
    # 只有 ClearType（子像素渲染）会在字形边缘打出 R≠G≠B 的彩色条纹。
    # 所以：在"确实有字"的像素里，数有多少带彩色偏移。
    dev = np.maximum(np.maximum(np.abs(r - g), np.abs(g - b)), np.abs(r - b))
    bg = int(np.percentile(lum, 20))                  # 背景亮度（深色底）
    textish = lum > bg + 10                           # 比背景亮 = 笔画或抗锯齿过渡
    textish_n = int(textish.sum())
    fringe = dev >= 3                                 # 3 是中性灰噪点以内的安全阈值
    fringe_in_text = int((textish & fringe).sum())
    fringe_ratio = (fringe_in_text / textish_n) if textish_n else 0.0

    # --- 2b) 中间调占比：糊的字边缘会摊出大量"半亮"像素 ---
    fg = int(np.percentile(lum, 99.5))
    if fg - bg > 20:
        mid_lo, mid_hi = bg + (fg - bg) * 0.22, bg + (fg - bg) * 0.78
        mid = (lum > mid_lo) & (lum < mid_hi)
        mid_ratio = float(mid.sum()) / max(1, textish_n)
    else:
        mid_ratio = 0.0

    # --- 3) 边缘梯度 ---
    dx = np.abs(np.diff(lum, axis=1)).astype(np.int16)
    # 只取"确实有字"的行：行内梯度存在明显起伏
    rows = dx.max(axis=1)
    rows = rows[rows > 20]
    grad_p99 = float(np.percentile(rows, 99)) if rows.size else 0.0
    grad_p90 = float(np.percentile(rows, 90)) if rows.size else 0.0

    # --- 4) 过渡宽度 ---
    # 在强边缘像素上，统计"邻域内从最低到最高跨多少像素"的均值
    widths = []
    m = lum.shape[0]
    step = max(1, m // 200)                       # 抽样，控制耗时
    for y in range(0, m, step):
        row = lum[y]
        d = np.abs(np.diff(row))
        idx = np.flatnonzero(d > 40)
        for i in idx[:40]:
            lo_i, hi_i = max(0, i - 3), min(len(row) - 1, i + 3)
            seg = row[lo_i:hi_i + 1]
            if seg.size < 3:
                continue
            span = int(seg.max()) - int(seg.min())
            if span < 40:
                continue
            # 从 min 走到 max 需要几个像素
            j_min = int(np.argmin(seg))
            j_max = int(np.argmax(seg))
            widths.append(abs(j_max - j_min))
    ramp = float(np.mean(widths)) if widths else 0.0

    return {
        "file": os.path.abspath(path),
        "size": [W, H],
        "expected_size": list(expect) if expect else None,
        "size_matches_request": size_ok,
        "cleartype_fringe_ratio": round(fringe_ratio, 4),
        "mid_tone_ratio": round(mid_ratio, 4),
        "edge_gradient_p99": round(grad_p99, 2),
        "edge_gradient_p90": round(grad_p90, 2),
        "ramp_width_px": round(ramp, 2),
        "verdict": _verdict(fringe_ratio, grad_p99, ramp, size_ok, mid_ratio),
    }


def _verdict(fringe: float, g99: float, ramp: float, size_ok, mid: float = 0.0) -> str:
    notes = []
    if size_ok is False:
        notes.append("截图尺寸与请求不符 → 截图被缩放过，看着糊不怪渲染")
    if fringe >= 0.02:
        notes.append(f"笔画像素里 {fringe*100:.1f}% 带子像素彩边 → ClearType 生效")
    else:
        notes.append(f"笔画像素里只有 {fringe*100:.2f}% 带彩边 → ClearType 未生效（灰阶抗锯齿）")
    if mid > 0.45:
        notes.append(f"中间调占比 {mid*100:.1f}% 偏高 → 边缘被摊开（偏糊）")
    else:
        notes.append(f"中间调占比 {mid*100:.1f}% → 边缘集中（锐）")
    if ramp and ramp <= 2.2:
        notes.append("过渡 1~2px → 原生像素级清晰")
    elif ramp:
        notes.append(f"过渡约 {ramp:.1f}px → 偏宽，疑似被缩放或半透明叠加")
    if g99 >= 120:
        notes.append("边缘梯度强 → 锐")
    return "；".join(notes) if notes else "数据不足"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("png", nargs="+")
    ap.add_argument("--expect", default=None, help="请求的客户区尺寸，如 1888x1016")
    ap.add_argument("--region", default=None, help="只分析这块区域: x0,y0,x1,y1")
    ap.add_argument("--json", default=None, help="把结果写到这个 json")
    ap.add_argument("--compare", action="store_true", help="多图并排对比")
    args = ap.parse_args()

    expect = None
    if args.expect:
        w, h = args.expect.lower().split("x")
        expect = (int(w), int(h))
    region = None
    if args.region:
        region = tuple(int(v) for v in args.region.split(","))
        if len(region) != 4:
            print("--region 需要 4 个数", file=sys.stderr)
            return 2

    out = []
    for path in args.png:
        out.append(stats(path, region, expect))

    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)

    if args.compare and len(out) > 1:
        keys = ["size", "cleartype_fringe_ratio", "mid_tone_ratio", "edge_gradient_p99", "ramp_width_px"]
        print(f"{'':26}" + "".join(f"{os.path.basename(o['file'])[:20]:>22}" for o in out))
        for k in keys:
            print(f"{k:26}" + "".join(f"{str(o[k]):>22}" for o in out))
        print()
    for o in out:
        print(f"[{os.path.basename(o['file'])}]")
        print(f"  尺寸 {o['size']}  期望 {o['expected_size']}  1:1={o['size_matches_request']}")
        print(f"  ClearType 彩边比 {o['cleartype_fringe_ratio']}  中间调占比 {o['mid_tone_ratio']}")
        print(f"  边缘梯度 p99={o['edge_gradient_p99']} p90={o['edge_gradient_p90']}  过渡宽度 {o['ramp_width_px']}px")
        print(f"  判定：{o['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
