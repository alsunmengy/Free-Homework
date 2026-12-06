#!/usr/bin/env python3
"""像素级核对：标签文字与输入框内文字的左边界是否真的对齐（不用视觉模型，纯阈值扫描）。

做法：
  1) 读 --dump-layout 的文本，取 role=1（标签）与 role=2（输入框内文字）的矩形；
  2) 在同一张截图上，各取该矩形范围，找亮度 > 阈值 的最左像素（这就是"墨迹左边界"）；
  3) 两者差 > 1px 就算不齐，打印明细。
为什么不用看图：阈值扫描是确定性的，同一张图跑一百次结果一样，可以进 CI。

用法：
  python3 tools/check_label_align.py 截图.png 布局.txt [--min-lum 90]
"""
from __future__ import annotations

import sys

import numpy as np
from PIL import Image


def load_items(path: str):
    items = []
    for raw in open(path, encoding="utf-8", errors="replace"):
        if not raw.startswith("T|"):
            continue
        p = raw.rstrip("\n").split("|")
        if len(p) < 13:
            continue
        x, y, w, h = (int(p[1]), int(p[2]), int(p[3]), int(p[4]))
        role = int(p[12]) if p[12].lstrip("-").isdigit() else 0
        items.append({"x": x, "y": y, "w": w, "h": h, "role": role,
                      "text": p[11] if len(p) > 11 else ""})
    return items


def ink_left(lum: np.ndarray, r: dict, th: int) -> int | None:
    H, W = lum.shape
    x1 = max(0, r["x"]); y1 = max(0, r["y"])
    x2 = min(W, r["x"] + max(1, r["w"])); y2 = min(H, r["y"] + max(1, r["h"]))
    if x2 <= x1 or y2 <= y1:
        return None
    sub = lum[y1:y2, x1:x2]
    cols = np.where((sub >= th).any(axis=0))[0]
    return x1 + int(cols[0]) if len(cols) else None


def main() -> int:
    png, dump = sys.argv[1], sys.argv[2]
    th = 90
    for i, a in enumerate(sys.argv):
        if a == "--min-lum" and i + 1 < len(sys.argv):
            th = int(sys.argv[i + 1])

    lum = np.asarray(Image.open(png).convert("L")).astype(np.int32)
    items = load_items(dump)
    labels = [it for it in items if it["role"] == 1]
    fields = [it for it in items if it["role"] == 2]

    bad, checked = [], 0
    for lb in labels:
        lx = ink_left(lum, lb, th)
        if lx is None:
            continue
        cand = None
        for fd in fields:
            dy = fd["y"] - (lb["y"] + lb["h"])
            if -2 <= dy <= 60 and abs(fd["x"] - lb["x"]) <= 40:
                if cand is None or dy < cand[1]:
                    cand = (fd, dy)
        if cand is None:
            continue
        fx = ink_left(lum, cand[0], th)
        if fx is None:
            continue
        checked += 1
        d = fx - lx
        # 容差 2px：布局矩形是同一个 x（dump 里完全相同），剩下的 1~2px 是字形自带的
        # 左侧留白（left side bearing，'sk' 的 s、'https' 的 h 前面本来就有空白）。
        flag = "OK " if abs(d) <= 2 else "BAD"
        if abs(d) > 2:
            bad.append((lb["text"], cand[0]["text"], lx, fx, d))
        print(f"  {flag}  标签「{lb['text'][:14]}」墨迹左边界 x={lx}   框内「{cand[0]['text'][:14]}」x={fx}   差 {d}px")

    print(f"\n{png}: 核对 {checked} 对，对齐 {checked-len(bad)}，不齐 {len(bad)}（阈值 lum>={th}）")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
