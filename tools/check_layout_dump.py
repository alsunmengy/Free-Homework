#!/usr/bin/env python3
"""核对界面的"文字矩形"有没有互相压住 / 挤出框 —— 纯数值，不看图。

输入：FreeHomework.exe --dump-layout <文件> 生成的文本（每行 T|x|y|w|h|字号|实测宽|实测高|是否截断|文字）
输出：
  1) 越界项（实测尺寸 > 矩形）——这些是被省略号截断的，只允许出现在长路径/长文案
  2) 重叠对（两个文字矩形相交且交集面积 > 0）
  3) 同列相邻行的最小垂直间隙（判断"挨太紧"）
退出码：0 = 无重叠且无越界；1 = 有问题（方便脚本判）
"""
from __future__ import annotations

import sys


def load(path: str):
    items, meta = [], {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\n")
            if line.startswith("META|"):
                meta = dict(kv.split("=", 1) for kv in line[5:].split("|") if "=" in kv)
                continue
            if not line.startswith("T|"):
                continue
            p = line.split("|")
            if len(p) < 11:
                continue
            x, y, w, h, fs, mw, mh, tr, al, ln = (int(p[1]), int(p[2]), int(p[3]), int(p[4]),
                                                  int(p[5]), int(p[6]), int(p[7]), int(p[8]),
                                                  int(p[9]), int(p[10]))
            iw, ih = min(mw, w), min(mh, h)          # 墨迹 = 实测文字尺寸，夹到框内
            ix = x if al == 0 else (x + (w - iw) // 2 if al == 1 else x + w - iw)
            iy = y if ln == 0 else (y + (h - ih) // 2 if ln == 1 else y + h - ih)
            role = int(p[12]) if len(p) >= 13 and p[12].lstrip("-").isdigit() else 0
            txt = "|".join(p[11:12]) if role else "|".join(p[11:])
            items.append({"x": x, "y": y, "w": w, "h": h, "fs": fs, "mw": mw, "mh": mh,
                          "ix": ix, "iy": iy, "iw": iw, "ih": ih, "al": al, "ln": ln,
                          "trunc": tr, "text": txt, "role": role})
    return items, meta


def inter(a, b) -> int:
    """按"墨迹框"（对齐后文字真正覆盖的像素范围）算交集，而不是按框算。"""
    x1 = max(a["ix"], b["ix"]); y1 = max(a["iy"], b["iy"])
    x2 = min(a["ix"] + a["iw"], b["ix"] + b["iw"]); y2 = min(a["iy"] + a["ih"], b["iy"] + b["ih"])
    if x2 <= x1 or y2 <= y1:
        return 0
    return (x2 - x1) * (y2 - y1)


def check(path: str, verbose: bool = True) -> dict:
    items, meta = load(path)
    trunc = [it for it in items if it["trunc"]]
    over = [it for it in items if it["mw"] > it["w"] + 1 or it["mh"] > it["h"] + 1]

    overlaps = []
    n = len(items)
    for i in range(n):
        for j in range(i + 1, n):
            a = inter(items[i], items[j])
            if a <= 0:
                continue
            # 只关心"文字被另一段文字压住"：交集超过较小矩形面积的 8% 才算真压字
            small = min(items[i]["iw"] * items[i]["ih"], items[j]["iw"] * items[j]["ih"])
            if a >= max(8, int(small * 0.08)):
                overlaps.append((items[i]["text"], items[j]["text"], a))

    # 左边界齐不齐：标签(role=1) 必须与它下面那个输入框里的文字(role=2) 左边界一致。
    # 这是"字对不齐/有偏移"的直接判据 —— 差 1px 以上就报，不靠眼睛看。
    misaligned = []
    labels = [it for it in items if it.get("role") == 1]
    fields = [it for it in items if it.get("role") == 2]
    for lb in labels:
        best, bestdy = None, 10 ** 9
        for fd in fields:
            dy = fd["iy"] - (lb["iy"] + lb["ih"])
            # 必须真的在标签正下方、左边界也接近（否则会跨卡片错配，报出几百 px 的假差）
            if -2 <= dy <= 60 and abs(fd["ix"] - lb["ix"]) <= 40 and dy < bestdy:
                best, bestdy = fd, dy
        if best is None:
            continue
        d = abs(best["ix"] - lb["ix"])
        if d > 1:
            misaligned.append((lb["text"], best["text"], lb["ix"], best["ix"], d))

    # 同列相邻行间隙：按 x 起点分组，同一列的相邻两项算垂直间隙
    rows = sorted(items, key=lambda it: (it["ix"], it["iy"]))
    gaps = []
    for i in range(len(rows) - 1):
        a, b2 = rows[i], rows[i + 1]
        if abs(a["ix"] - b2["ix"]) <= 6 and b2["iy"] >= a["iy"]:
            g = b2["iy"] - (a["iy"] + a["ih"])
            if g >= 0:
                gaps.append(g)

    res = {"file": path, "items": n, "meta": meta, "overflow": len(over),
           "trunc": len(trunc), "overlaps": len(overlaps), "misaligned": len(misaligned),
           "min_gap": min(gaps) if gaps else None}
    if verbose:
        print(f"[{path.split('/')[-1]}] 文字项 {n}  {meta}")
        print(f"  越界(实测>矩形) {len(over)}   被省略号截断 {len(trunc)}   文字矩形互相压住 {len(overlaps)}   同列最小行间隙 {res['min_gap']}px")
        print(f"  标签↔框内文字 左边界不齐 {len(misaligned)} 处"
              + ("" if not misaligned else "（差 px：" + "、".join(str(m[4]) for m in misaligned) + "）"))
        for m in misaligned[:6]:
            print(f"    · 「{m[0][:16]}」x={m[2]}  vs  「{m[1][:16]}」x={m[3]}   差 {m[4]}px")
        for t in trunc[:6]:
            print(f"    · 截断：{t['text'][:30]}  实测 {t['mw']}x{t['mh']} / 框 {t['w']}x{t['h']}")
        for a, b2, area in overlaps[:6]:
            print(f"    · 重叠 {area}px²：「{a[:18]}」×「{b2[:18]}」")
    return res


def main() -> int:
    bad = 0
    for p in sys.argv[1:]:
        r = check(p)
        if r["overlaps"] or r["overflow"] or r.get("misaligned"):
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
