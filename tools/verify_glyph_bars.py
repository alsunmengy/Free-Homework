#!/usr/bin/env python3
"""verify_bars.py <字母> <目录> —— 独立复核已入库的字形（不看构建期结论，重新从 PNG 算）

对每个字形：
  1. 取 alpha>16 掩膜；
  2. 用同两套信号（跨度带 / 密度峰）数横杠；
  3. 检查横杠位置是否覆盖该字母应有的上/中(/下)区间；
  4. 统计通过/失败，失败逐条打印（文件名 + 实测横杠中心）。

用法: python3 verify_bars.py E /path/to/Answer/E
"""
import json
import os
import sys

import numpy as np
from PIL import Image
from scipy.signal import find_peaks

EXPECT = {"E": 3, "F": 2}
ZONES = {"E": [(0.00, 0.40), (0.20, 0.78), (0.55, 1.00)],
         "F": [(0.00, 0.35), (0.18, 0.85)]}
TH = 16


def bars_span(mask, band_frac=0.10, thr=0.50, sep_frac=0.04):
    h, w = mask.shape
    t = max(4, int(round(band_frac * h)))
    prof = np.zeros(max(1, h - t + 1))
    for y in range(len(prof)):
        sub = mask[y:y + t]
        xs = np.where(sub.any(axis=0))[0]
        prof[y] = 0.0 if len(xs) == 0 else (xs[-1] - xs[0] + 1) / w
    on = prof >= thr
    segs, s = [], None
    for i, v in enumerate(on):
        if v and s is None:
            s = i
        elif not v and s is not None:
            segs.append([s, i])
            s = None
    if s is not None:
        segs.append([s, len(on)])
    g = max(2, int(round(sep_frac * h)))
    merged = []
    for sg in segs:
        if merged and sg[0] - merged[-1][1] <= g:
            merged[-1][1] = sg[1]
        else:
            merged.append(sg)
    return merged


def bars_peak(mask, height=0.20, prom=0.08, dist_frac=0.08):
    h, w = mask.shape
    d = mask.sum(axis=1) / w
    sm = d.copy()
    if h >= 3:
        sm[1:-1] = (d[:-2] + d[1:-1] + d[2:]) / 3
    peaks, _ = find_peaks(sm, height=height, prominence=prom, distance=max(3, int(dist_frac * h)))
    return [(int(y), int(y) + 1) for y in peaks]


def detect(mask):
    a, b = bars_span(mask), bars_peak(mask)
    return (a, "span") if len(a) >= len(b) else (b, "peak")


def main():
    letter, root = sys.argv[1].upper(), sys.argv[2]
    need = EXPECT[letter]
    zones = ZONES[letter]
    files = sorted(f for f in os.listdir(root)
                   if f.startswith(letter + "_") and f.endswith(".png"))
    ok, bad = [], []
    for f in files:
        a = np.array(Image.open(os.path.join(root, f)).convert("RGBA"))[:, :, 3]
        m = a > TH
        h, w = m.shape
        bars, src = detect(m)
        centers = [((y0 + y1) / 2) / max(1, h) for y0, y1 in bars]
        missing = [f"{int(lo*100)}-{int(hi*100)}%" for lo, hi in zones
                   if not any(lo <= c <= hi for c in centers)]
        if len(bars) < need:
            bad.append((f, f"横杠 {len(bars)}<{need}", [round(c, 2) for c in centers]))
        elif missing:
            bad.append((f, "缺区间 " + "/".join(missing), [round(c, 2) for c in centers]))
        else:
            ok.append((f, len(bars), [round(c, 2) for c in centers]))

    print(f"{letter}: 共 {len(files)} 个字形 → 通过 {len(ok)} / 不通过 {len(bad)}（期望横杠 {need} 条，来源 {src}）")
    hist = {}
    for _, n, _ in ok:
        hist[n] = hist.get(n, 0) + 1
    print(f"   通过者横杠条数分布: {dict(sorted(hist.items()))}")
    if bad:
        for f, why, c in bad:
            print(f"   ✗ {f}: {why}  centers={c}")
        return 1
    # 上横存在性单独统计（最直接对应用户抱怨）
    top_ok = sum(1 for _, _, c in ok if any(v <= 0.35 for v in c))
    print(f"   其中检测到顶部横杠（center<=0.35）的: {top_ok}/{len(ok)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
