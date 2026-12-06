#!/usr/bin/env python3
"""alpha_extract.py —— 纯 alpha 通道拆字（不删横线、不做形态学、不重新二值化）

用户明确要求的做法：
1. 前景 = `alpha > --alpha-th`（默认 16；实测 8/16/24/32 下的连通域数量与结果一致，取中间值最稳）。
2. 8 连通域标记 → 每个连通域只是"笔画片段"（手写 E 的三条横常与竖笔不连，是独立连通域）。
3. 把属于同一字母的片段按空间邻近**归组**（x 有重叠 + 竖向间隙小）；
   **不删任何"看起来像横线"的片段**——这正是上一版把上横削掉的根因。
4. 每个字母的裁剪**直接从原图 RGBA 上切**，保留原始像素与 alpha。
5. 疑似"两个字母粘一起"（过高/过宽）先用行/列投影谷值切开；切不开就整块剔除并写进报告。
6. 入库前做字母互补自检，不合格一律剔除并记录（绝不静默入库）：
   - E：必须同时具备 上/中/下 三条横杠（>=3 条横杠带）
   - F：必须同时具备 上/中 两条横杠（>=2 条横杠带）
   - 横杠带多于 2 倍期望值（如 E 出现 6 条）→ 判为双影/粘连，剔除

横杠检测（两个互补信号取最大值，避开"手写笔画倾斜导致单行覆盖率低"的坑）：
  信号 A（跨度带）：对高度 t=10%h 的滑动带，取带内墨迹的 x 跨度 / 字宽，>=0.5 记为一个横杠带。
  信号 B（密度峰）：逐行墨点数 / 字宽，做 3 点平滑后取峰（height>=0.20, prominence>=0.08）。
  两者任一能数出 >= 期望条数即通过；因为倾斜的横杠在 A 会被低估、在 B 会有明显峰。

产物：
  <out>/<L>_01.png …   字形（RGBA，直接来自原图）
  <out>/meta.json      清单（含每字横杠数、源图坐标）
  <out>/report.json    统计 + 被剔除块清单（源图坐标 + 原因）
  <out>/_contact.png   目视核对拼版
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage as ndi
from scipy.signal import find_peaks

FONT_PATH = "/usr/share/fonts/truetype/lxgw/LXGWWenKaiMono-Medium.ttf"
CONN8 = np.ones((3, 3), bool)
EXPECT_BARS = {"E": 3, "F": 2}

# 横杠位置要求（归一化高度区间）：用于确认"上横真的在"，而不是数错别的位置的横线。
# E：上横在顶部 40% 内、中横在 20~78%、下横在 55% 以下；
# F：上横在顶部 35% 内、中横在 18~85%。
BAR_ZONES = {
    "E": [(0.00, 0.40), (0.20, 0.78), (0.55, 1.00)],
    "F": [(0.00, 0.35), (0.18, 0.85)],
}


def check_bar_zones(bars, h: int, letter: str) -> tuple[bool, str]:
    """确认横杠分布符合该字母结构（上/中/下都要有）。

    bars: [(y0, y1)] 块内局部坐标；h: 块高。
    """
    zones = BAR_ZONES.get(letter)
    if not zones or not bars:
        return True, ""
    centers = [((a + b) / 2) / max(1, h) for a, b in bars]
    missing = []
    for lo, hi in zones:
        if not any(lo <= c <= hi for c in centers):
            missing.append(f"{int(lo*100)}%~{int(hi*100)}%")
    if missing:
        return False, f"横杠位置缺失（{', '.join(missing)} 区间没有横杠，centers={[round(c,2) for c in centers]}）"
    return True, ""


DEFAULTS = dict(
    alpha_th=16,       # 前景阈值（实测 8~32 结果一致）
    min_area=100,      # 小于此面积的连通域算噪点
    gap_ratio=0.65,    # 归组允许的竖向间隙 = 该比例 × 连通域高度中位数
    min_w=40, min_h=60,
    max_h_ratio=1.75,  # 高度超过中位数的该倍数 → 疑似两个字母粘连
    max_w_ratio=1.80,
    row_cover_min=0.80,
)


# ---------------------------------------------------------------- 基础
def load_alpha(path: str):
    arr = np.array(Image.open(path).convert("RGBA"))
    return arr, arr[:, :, 3]


def label_components(mask: np.ndarray, min_area: int):
    lab, n = ndi.label(mask, CONN8)
    objs = ndi.find_objects(lab)
    sizes = ndi.sum(mask, lab, range(1, n + 1))
    kept, tiny = [], []
    for i, sl in enumerate(objs, 1):
        if sl is None:
            continue
        area = int(sizes[i - 1])
        y0, y1 = int(sl[0].start), int(sl[0].stop)
        x0, x1 = int(sl[1].start), int(sl[1].stop)
        item = (area, x0, y0, x1, y1)
        (kept if area >= min_area else tiny).append(item)
    return kept, tiny


def group_components(comps, gap: int) -> list[list[int]]:
    """同一字母的片段归组：x 重叠 ≥ 30%（按较窄者）且竖向间隙 ≤ gap。不删片段。"""
    n = len(comps)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        _, ax0, ay0, ax1, ay1 = comps[i]
        aw = ax1 - ax0
        for j in range(i + 1, n):
            _, bx0, by0, bx1, by1 = comps[j]
            bw = bx1 - bx0
            if min(ax1, bx1) - max(ax0, bx0) < 0.30 * min(aw, bw):
                continue
            if max(0, by0 - ay1, ay0 - by1) <= gap:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[rj] = ri

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def bbox_of(comps, idxs):
    return (min(comps[i][1] for i in idxs), min(comps[i][2] for i in idxs),
            max(comps[i][3] for i in idxs), max(comps[i][4] for i in idxs))


def tighten(mask, bbox, pad=2):
    x0, y0, x1, y1 = bbox
    sub = mask[y0:y1, x0:x1]
    ys = np.where(sub.any(axis=1))[0]
    xs = np.where(sub.any(axis=0))[0]
    if len(ys) == 0 or len(xs) == 0:
        return None
    return (max(0, x0 + int(xs[0]) - pad), max(0, y0 + int(ys[0]) - pad),
            min(mask.shape[1], x0 + int(xs[-1]) + 1 + pad), min(mask.shape[0], y0 + int(ys[-1]) + 1 + pad))


# ---------------------------------------------------------------- 横杠检测
def bars_by_span(mask, band_frac=0.10, thr=0.50, sep_frac=0.04):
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


def bars_by_peak(mask, height=0.20, prom=0.08, dist_frac=0.08):
    h, w = mask.shape
    d = mask.sum(axis=1) / w
    sm = d.copy()
    if h >= 3:
        sm[1:-1] = (d[:-2] + d[1:-1] + d[2:]) / 3
    peaks, _ = find_peaks(sm, height=height, prominence=prom,
                          distance=max(3, int(dist_frac * h)))
    return list(peaks)


def detect_bars(mask):
    a = bars_by_span(mask)
    b = bars_by_peak(mask)
    if len(a) >= len(b):
        return a, "span", len(a), len(b)
    return [(int(y), int(y) + 1) for y in b], "peak", len(a), len(b)


def row_cover(mask) -> float:
    return float(mask.any(axis=1).mean())


# ---------------------------------------------------------------- 粘连拆分
def split_block(mask, bbox, med_h, med_w):
    """过高按行投影谷值切，过宽按列投影谷值切。返回若干 bbox（切不开返回原块）。"""
    x0, y0, x1, y1 = bbox
    sub = mask[y0:y1, x0:x1]
    h, w = sub.shape
    if h > 1.6 * med_h:
        rs = sub.sum(axis=1).astype(float)
        lo, hi = int(0.35 * h), int(0.65 * h)
        if hi > lo:
            k = lo + int(np.argmin(rs[lo:hi]))
            if rs[k] <= 0.06 * max(1.0, rs.max()):
                a, b = (x0, y0, x1, y0 + k), (x0, y0 + k, x1, y1)
                if (a[3] - a[1]) >= 0.45 * med_h and (b[3] - b[1]) >= 0.45 * med_h:
                    return [a, b]
    if w > 1.7 * med_w:
        cs = sub.sum(axis=0).astype(float)
        lo, hi = int(0.35 * w), int(0.65 * w)
        if hi > lo:
            k = lo + int(np.argmin(cs[lo:hi]))
            if cs[k] <= 0.04 * max(1.0, cs.max()):
                a, b = (x0, y0, x0 + k, y1), (x0 + k, y0, x1, y1)
                if (a[2] - a[0]) >= 0.45 * med_w and (b[2] - b[0]) >= 0.45 * med_w:
                    return [a, b]
    return [bbox]


# ---------------------------------------------------------------- 主流程
def build(src: str, letter: str, out: str, p: dict, verbose=True) -> dict:
    arr, alpha = load_alpha(src)
    H, W = alpha.shape
    mask = alpha > p["alpha_th"]

    comps, tiny = label_components(mask, p["min_area"])
    if not comps:
        raise SystemExit(f"{src}: alpha>{p['alpha_th']} 下没有任何连通域")
    med_h_comp = float(np.median([c[4] - c[2] for c in comps]))
    gap = max(4, int(round(p["gap_ratio"] * med_h_comp)))

    groups = group_components(comps, gap)
    blocks = [bbox_of(comps, g) for g in groups]
    med_h = float(np.median([b[3] - b[1] for b in blocks]))
    med_w = float(np.median([b[2] - b[0] for b in blocks]))

    pieces, splits = [], []
    for b in blocks:
        parts = split_block(mask, b, med_h, med_w)
        if len(parts) > 1:
            splits.append({"block": list(b), "parts": [list(x) for x in parts]})
        pieces.extend(parts)

    need = EXPECT_BARS.get(letter)
    accepted, rejected = [], []
    for b in pieces:
        b2 = tighten(mask, b)
        if b2 is None:
            rejected.append({"bbox": list(b), "reason": "块内没有墨迹"})
            continue
        x0, y0, x1, y1 = b2
        w, h = x1 - x0, y1 - y0
        if w < p["min_w"] or h < p["min_h"]:
            rejected.append({"bbox": list(b2), "reason": f"尺寸过小 {w}x{h}（<{p['min_w']}x{p['min_h']}）"})
            continue
        if h > p["max_h_ratio"] * med_h:
            rejected.append({"bbox": list(b2),
                             "reason": f"高度 {h} > {p['max_h_ratio']}×中位 {med_h:.0f}，疑似两字粘连且切不开"})
            continue
        if w > p["max_w_ratio"] * med_w:
            rejected.append({"bbox": list(b2),
                             "reason": f"宽度 {w} > {p['max_w_ratio']}×中位 {med_w:.0f}，疑似两字并排且切不开"})
            continue
        sub = mask[y0:y1, x0:x1]
        rc = row_cover(sub)
        if rc < p["row_cover_min"]:
            rejected.append({"bbox": list(b2), "reason": f"行覆盖 {rc:.2f} < {p['row_cover_min']}（缺竖笔/碎片）"})
            continue
        bars, which, na, nb = detect_bars(sub)
        if need is not None:
            if len(bars) < need:
                rejected.append({"bbox": list(b2),
                                 "reason": f"横杠不足：{letter} 需要 {need} 条，实测 {len(bars)} 条（span={na} peak={nb}）"})
                continue
            if len(bars) >= 2 * need:
                rejected.append({"bbox": list(b2),
                                 "reason": f"横杠 {len(bars)} 条 ≥ 2×{need}，疑似双影/两字重叠"})
                continue
            ok_zone, why_zone = check_bar_zones(bars, h, letter)
            if not ok_zone:
                rejected.append({"bbox": list(b2), "reason": why_zone})
                continue
        accepted.append({"bbox": b2, "bars": len(bars), "bar_source": which,
                         "span": na, "peak": nb})

    row_band = max(1, int(round(med_h * 0.6)))
    accepted.sort(key=lambda it: (round((it["bbox"][1] + it["bbox"][3]) / 2 / row_band), it["bbox"][0]))

    os.makedirs(out, exist_ok=True)
    for f in os.listdir(out):
        if f.endswith(".png") or f.endswith(".json"):
            os.remove(os.path.join(out, f))

    items = []
    for i, it in enumerate(accepted, 1):
        x0, y0, x1, y1 = it["bbox"]
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(W, x1), min(H, y1)
        crop = arr[y0:y1, x0:x1].copy()      # ← 直接从原图 RGBA 裁，像素原样
        name = f"{letter}_{i:02d}.png"
        Image.fromarray(crop, "RGBA").save(os.path.join(out, name))
        items.append({"file": name, "w": int(x1 - x0), "h": int(y1 - y0),
                      "ink": int((crop[:, :, 3] > p["alpha_th"]).sum()),
                      "src_bbox": [int(x0), int(y0), int(x1), int(y1)],
                      "bars": it["bars"], "bar_source": it["bar_source"],
                      "span_bands": it["span"], "peak_bands": it["peak"]})

    meta = {
        "source": src, "size": [int(W), int(H)], "count": len(items),
        "params": p,
        "mode": "纯 alpha 掩膜 + 8 连通域归组；裁剪直接取自原图 RGBA（不二值化、不形态学、不删横线）",
        "expected_bars": need,
        "w_range": [min((i["w"] for i in items), default=0), max((i["w"] for i in items), default=0)],
        "h_range": [min((i["h"] for i in items), default=0), max((i["h"] for i in items), default=0)],
        "items": items,
    }
    json.dump(meta, open(os.path.join(out, "meta.json"), "w"), ensure_ascii=False, indent=1)

    report = {
        "letter": letter, "source": src, "params": p,
        "components_total": len(comps) + len(tiny),
        "components_kept": len(comps),
        "tiny_dropped": [{"area": c[0], "bbox": [c[1], c[2], c[3], c[4]]} for c in tiny],
        "groups": len(blocks),
        "splits": splits,
        "candidates": len(pieces),
        "accepted": len(accepted),
        "rejected": rejected,
        "bar_check": {"expected": need, "passed": len(accepted), "blocked": len(rejected),
                      "passed_bar_hist": _hist([i["bars"] for i in items])},
    }
    json.dump(report, open(os.path.join(out, "report.json"), "w"), ensure_ascii=False, indent=1)

    if verbose:
        print(f"[{letter}] {W}x{H} alpha>{p['alpha_th']} → 连通域 {len(comps)}(+{len(tiny)} 噪点) "
              f"→ 归组 {len(blocks)} → 拆分 {len(splits)} → 候选 {len(pieces)} "
              f"→ 通过 {len(accepted)} / 剔除 {len(rejected)}")
        for rj in rejected:
            print(f"    剔除 {rj['bbox']}  {rj['reason']}")
    return {"meta": meta, "report": report}


def _hist(vals):
    out = {}
    for v in vals:
        out[str(v)] = out.get(str(v), 0) + 1
    return out


def contact_sheet(out: str, letter: str, cols: int = 9, cell_w: int = 170, cell_h: int = 210):
    meta = json.load(open(os.path.join(out, "meta.json")))
    items = meta["items"]
    if not items:
        return None
    try:
        font = ImageFont.truetype(FONT_PATH, 16)
    except Exception:
        font = ImageFont.load_default()
    rows = (len(items) + cols - 1) // cols
    sheet = Image.new("RGB", (cell_w * cols, cell_h * rows), (252, 252, 252))
    d = ImageDraw.Draw(sheet)
    for idx, it in enumerate(items):
        im = Image.open(os.path.join(out, it["file"]))
        sc = min((cell_w - 40) / im.width, (cell_h - 52) / im.height)
        im2 = im.resize((max(1, int(im.width * sc)), max(1, int(im.height * sc))), Image.LANCZOS)
        cv = Image.new("RGB", (cell_w - 26, cell_h - 42), (255, 255, 255))
        cv.paste(im2, ((cell_w - 26 - im2.width) // 2, (cell_h - 42 - im2.height) // 2), im2)
        x, y = (idx % cols) * cell_w, (idx // cols) * cell_h
        sheet.paste(cv, (x + 13, y + 36))
        d.text((x + 8, y + 6), f'{it["file"].replace(letter + "_", "").replace(".png", "")}', font=font,
               fill=(150, 0, 0))
        d.text((x + 8, y + 21), f'h{it["h"]} bars{it["bars"]}', font=font, fill=(120, 120, 120))
        d.rectangle([x + 2, y + 2, x + cell_w - 3, y + cell_h - 3], outline=(226, 226, 226))
    path = os.path.join(out, "_contact.png")
    sheet.save(path)
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("letter")
    ap.add_argument("out")
    ap.add_argument("--alpha-th", type=int, default=DEFAULTS["alpha_th"])
    ap.add_argument("--min-area", type=int, default=DEFAULTS["min_area"])
    ap.add_argument("--gap-ratio", type=float, default=DEFAULTS["gap_ratio"])
    ap.add_argument("--strict", action="store_true", help="有剔除块时返回非 0")
    args = ap.parse_args()

    p = dict(DEFAULTS)
    p["alpha_th"] = args.alpha_th
    p["min_area"] = args.min_area
    p["gap_ratio"] = args.gap_ratio
    letter = args.letter.upper()
    res = build(args.src, letter, args.out, p)
    print("contact:", contact_sheet(args.out, letter))
    if args.strict and res["report"]["rejected"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
