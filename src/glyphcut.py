"""纯 alpha 通道确定性拆字（无 scipy 依赖，只靠 numpy + Pillow）。

这是 `tools/build_glyphs_alpha.py` 与 `tools/verify_glyph_bars.py` 的**共同内核**，
从 Windows 绿色包里也能跑（包内只带 numpy + Pillow + PyMuPDF，不带 scipy）。

算法与 v1 完全一致（逐条对应，任何一条都不许"优化"掉）：
  1. 前景 = alpha > alpha_th（默认 16）。
  2. 8 连通域标记（等价于 scipy.ndimage.label(mask, ones((3,3)))）——只标记，不求形状。
  3. 按几何邻近把"同一字母的笔画片段"归组：x 重叠 ≥ 较窄者 30%，且竖向间隙 ≤ gap。
     **不删任何片段**（上一版把上横削掉就是删片段导致的）。
  4. 裁剪**直接从原 RGBA 数组切**：不二值化、不做形态学、不改 alpha。
  5. 疑似"两个字粘一起"（过高/过宽）先用行/列投影谷值切；切不开 → 整块剔除并写报告。
  6. 入库前做字母互补自检：E 要 3 条横杠、F 要 2 条，且必须落在该字母的上/中(/下)区间；
     横杠 ≥ 2×期望 → 判双影/重叠，剔除。**用户自定义素材走同一套校验，不减免。**

与 scipy 版本的等价性：`find_peaks` 用等价的峰值定义（严格局部极大 + 平台取中点，
prominence = peak − max(左基, 右基)），在真实素材上产出与 scipy 逐字节相同。
"""
from __future__ import annotations

import json
import os
import re

import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------------------- 结构声明（通用）
# 拆字本身对**任意字符**都一样：不认字符、只看像素。这里只是"要不要额外做横杠校验"的开关。
#
# 机制：结构是**按字符声明**的一份可选数据，任意字符都能声明，缺省 = 不做横杠校验
#      （只走连通域 / 投影切分 / 尺寸异常 / 行覆盖这些纯像素规则，未知字符默认放行）。
#
# 为什么默认表里只有 E/F：这是**历史内置素材** Answer/E、Answer/F 的既有声明，
# 保留它是为了让已发布的字形重建结果逐字节不变（md5 稳定）。它不是白名单 ——
# 表里没有的字符不会因此被拒绝，只是不做横杠校验。任何字符都可以在调用时用
# structure={"bars": N, "zones": [(lo,hi), ...]} 明确声明，或写进 STRUCTURE_PRESETS。
STRUCTURE_PRESETS: dict[str, dict] = {
    "E": {"bars": 3, "zones": [(0.00, 0.40), (0.20, 0.78), (0.55, 1.00)]},
    "F": {"bars": 2, "zones": [(0.00, 0.35), (0.18, 0.85)]},
}

# 兼容旧名字（外部脚本/文档引用过）
EXPECT_BARS = {k: v["bars"] for k, v in STRUCTURE_PRESETS.items()}
BAR_ZONES = {k: v["zones"] for k, v in STRUCTURE_PRESETS.items()}

# 自适应模式：不声明横杠数时，用"横杠数明显多于中位数"来抓双影/两字重叠，
# 这是对任意字符都成立的统计规则（不依赖字符形状）。
AUTO_BAR_OUTLIER = 2.0     # 某块横杠数 > 中位数 × 该倍数 → 判双影


def structure_for(letter: str, structure: dict | None = None) -> dict | None:
    """取某字符的结构声明。返回 None 表示"不做横杠校验"。

    优先级：显式传入的 structure > STRUCTURE_PRESETS 里的同名条目 > None（放行）。
    """
    if structure:
        bars = structure.get("bars")
        if not bars:
            return None
        zones = structure.get("zones")
        return {"bars": int(bars), "zones": [tuple(z) for z in zones] if zones else []}
    return STRUCTURE_PRESETS.get(letter)

DEFAULTS = dict(
    alpha_th=16,
    min_area=100,
    gap_ratio=0.65,
    min_w=40,
    min_h=60,
    max_h_ratio=1.75,
    max_w_ratio=1.80,
    row_cover_min=0.80,
)


# 字符名里不能出现的字节（会破坏文件名/路径）。除此之外**任意字符**都接受：
# 大写/小写/数字/希腊字母/中文/CJK 标点，都走同一套像素规则。
_BAD_CHARS = set(' \t\r\n/\\:*?"<>|_.')


# ---------------------------------------------------------------------------- 文件名 = 字符身份
# 规则（**不要求括号**，文件名本身是那个字就够了）：
#   E.png / 7.png / 中.png / 拆.png   → 字符就是文件名
#   (E).png / （拆）.png              → 括号里那一个字（半角/全角都认，只为兼容旧写法）
#   试卷(拆).png / IMG_001(7).png     → 文件名里夹一对括号标注
#   E (1).png / E - 副本.png          → 先剥 Windows 副本后缀，再按上面规则认 → E
# 这是**唯一**的字符身份来源：不识别图片内容、不查字库、不做任何猜测。
_CJK_PARENS = str.maketrans({"（": "(", "）": ")"})
_FILENAME_RE = re.compile(r"^\((.)\)$")
_INLINE_RE = re.compile(r"\(([^()])\)")
# Windows 复制/下载常见的副本后缀： (1)（2） - 副本 (副本)
_COPY_SUFFIX_RE = re.compile(r"\s*(?:\(\d+\)|\(\s*副本\s*\)|\s-\s*副本\s*|\s*的副本\s*)\s*$")
# 单个字 + 紧贴的数字括号：E(2).png → E（副本标记），不是字符 2
_ONE_CHAR_COPY_RE = re.compile(r"^(.)\(\d+\)$")


def _char_from_stem(stem: str) -> str | None:
    """把文件名主体（已去扩展名）按上面的规则读成一个字符；读不出来返回 None。"""
    s = stem.translate(_CJK_PARENS)
    if len(s) == 1:
        return s
    # 「一个字 + 数字副本」优先认那个字：E(2).png / 拆(3).png → E / 拆
    # （紧贴的 (数字) 更像副本标记；真正想表示数字字符时文件名会是 2.png 这种）
    m = _ONE_CHAR_COPY_RE.match(s)
    if m:
        return m.group(1)
    m = _FILENAME_RE.match(s)
    if m:
        return m.group(1)
    for m in _INLINE_RE.finditer(s):
        inner = m.group(1)
        before = s[m.start() - 1] if m.start() > 0 else ""
        # " (1)" / " (2)" 这种前面带空白的纯数字括号是副本标记，不是字符
        if inner.isdigit() and (before == "" or before.isspace()):
            continue
        return inner
    return None


def char_from_filename(path: str) -> str | None:
    """从文件名取字符。读不出来返回 None（由调用方明确提示/跳过，绝不猜）。

    最常用的是最简的一条：**文件名就是那个字**。`E.png` → 字符 E，`拆.png` → 字符「拆」。
    括号写法只作兼容，不是要求。
    """
    def ok(ch: str) -> str | None:
        """非法字符（空格、斜杠、控制符…）返回 None，交给调用方列为"看不出是哪个字"。"""
        try:
            return normalize_char(ch)
        except GlyphCutError:
            return None

    stem = os.path.splitext(os.path.basename(path))[0]
    ch = _char_from_stem(stem)
    if ch:
        return ok(ch)
    # 再试"剥掉副本后缀"：E (1).png → E、拆 - 副本.png → 拆
    prev = None
    while stem and stem != prev:
        prev = stem
        stem = _COPY_SUFFIX_RE.sub("", stem)
        if stem == prev:
            break
        ch = _char_from_stem(stem)
        if ch:
            return ok(ch)
    return None


def filename_rule_hint() -> str:
    return "文件名就是那个字（E.png / 7.png / 拆.png），括号写法也认但不要求"


def normalize_char(name: str) -> str:
    """校验并返回字符名。

    这里**不做字符白名单**：只挡文件系统不能用的字符（路径分隔符、冒号、控制符等）。
    不转大写 —— 'a' 和 'A' 是两种字形，必须区分。
    """
    s = (name or "").strip()
    if not s:
        raise GlyphCutError("字符名为空")
    if len(s) != 1:
        raise GlyphCutError(
            f"字符名必须是单个字符，收到 {len(s)} 个（{s!r}）。"
            "如果是多字形素材，请按字符分别提供素材。"
        )
    if s in _BAD_CHARS:
        raise GlyphCutError(f"字符 {s!r} 不能用于文件名，换一个字符（避开空格和 / \\ : * ? \" < > | _ . ）")
    return s


class GlyphCutError(Exception):
    pass


# ============================================================ 连通域（替 scipy.ndimage.label）
def _row_runs(mask: np.ndarray):
    """每行的前景区间：[(y, x0, x1_exclusive), ...]，raster 顺序。"""
    runs = []
    h, w = mask.shape
    for y in range(h):
        row = mask[y]
        if not row.any():
            continue
        # 差分找 0→1 / 1→0 边界
        d = np.diff(np.concatenate(([0], row.view(np.int8), [0])))
        starts = np.flatnonzero(d == 1)
        ends = np.flatnonzero(d == -1)
        for a, b in zip(starts.tolist(), ends.tolist()):
            runs.append((y, int(a), int(b)))
    return runs


def label_components(mask: np.ndarray, min_area: int):
    """8 连通域标记。返回 (kept, tiny)，元素为 (area, x0, y0, x1, y1)（x1/y1 开区间）。

    kept/tiny 的划分只看面积；顺序与 scipy 的 raster 首遇顺序一致。
    """
    runs = _row_runs(mask)
    if not runs:
        return [], []

    n = len(runs)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    # 按行分桶，只在相邻行之间做 8 连通判定（列区间外扩 1 像素即对角相接）
    by_row: dict[int, list[int]] = {}
    for i, (y, _, _) in enumerate(runs):
        by_row.setdefault(y, []).append(i)

    for y in sorted(by_row):
        cur = by_row[y]
        nxt = by_row.get(y + 1, [])
        if not nxt:
            continue
        j0 = 0
        for i in cur:
            _, a0, a1 = runs[i]
            while j0 < len(nxt) and runs[nxt[j0]][2] < a0:      # 下一行该 run 完全在左侧
                j0 += 1
            k = j0
            while k < len(nxt):
                _, b0, b1 = runs[nxt[k]]
                if b0 > a1:                                     # 已经到右侧
                    break
                # 8 连通：区间在 ±1 内相接
                if b0 <= a1 and a0 <= b1:
                    union(i, nxt[k])
                k += 1

    # 汇总
    groups: dict[int, dict] = {}
    order: list[int] = []
    for i, (y, x0, x1) in enumerate(runs):
        r = find(i)
        g = groups.get(r)
        if g is None:
            g = {"area": 0, "x0": x0, "y0": y, "x1": x1, "y1": y + 1}
            groups[r] = g
            order.append(r)
        g["area"] += x1 - x0
        g["x0"] = min(g["x0"], x0)
        g["x1"] = max(g["x1"], x1)
        g["y0"] = min(g["y0"], y)
        g["y1"] = max(g["y1"], y + 1)

    kept, tiny = [], []
    for r in order:                       # order = raster 首遇顺序
        g = groups[r]
        item = (int(g["area"]), int(g["x0"]), int(g["y0"]), int(g["x1"]), int(g["y1"]))
        (kept if item[0] >= min_area else tiny).append(item)
    return kept, tiny


# ============================================================ 峰值（替 scipy.signal.find_peaks）
def _local_maxima(x: np.ndarray) -> list[int]:
    """严格局部极大；等值平台取中点（与 scipy 行为一致）。"""
    n = len(x)
    if n < 3:
        return []
    peaks = []
    i = 1
    while i < n - 1:
        if x[i] > x[i - 1]:
            j = i
            while j + 1 < n and x[j + 1] == x[i]:
                j += 1
            if j + 1 < n and x[j + 1] < x[i]:
                peaks.append((i + j) // 2)
            i = j + 1
        else:
            i += 1
    return peaks


def _prominence(x: np.ndarray, idx: int) -> float:
    """标准 prominence：peak − max(左基, 右基)。基 = 走到比峰更高处之前的最小值。"""
    peak = x[idx]
    left_base = peak
    j = idx - 1
    while j >= 0:
        if x[j] > peak:
            break
        if x[j] < left_base:
            left_base = x[j]
        j -= 1
    right_base = peak
    j = idx + 1
    n = len(x)
    while j < n:
        if x[j] > peak:
            break
        if x[j] < right_base:
            right_base = x[j]
        j += 1
    return float(peak - max(left_base, right_base))


def find_peaks(x, height=None, prominence=None, distance=None) -> list[int]:
    """scipy.signal.find_peaks 的等价实现（只用到 height/prominence/distance）。"""
    x = np.asarray(x, dtype=float)
    cand = _local_maxima(x)
    if height is not None:
        cand = [i for i in cand if x[i] >= height]
    if prominence is not None:
        cand = [i for i in cand if _prominence(x, i) >= prominence]
    if distance is not None and distance > 1:
        # 贪心：高的先留，与已留峰的距离必须 >= distance
        kept: list[int] = []
        for i in sorted(cand, key=lambda k: (-x[k], k)):
            if all(abs(i - k) >= distance for k in kept):
                kept.append(i)
        cand = kept
    return sorted(cand)


# ============================================================ 横杠检测（两套互补信号）
def bars_by_span(mask, band_frac=0.10, thr=0.50, sep_frac=0.04):
    h, w = mask.shape
    t = max(4, int(round(band_frac * h)))
    if h <= t:
        return []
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
    peaks = find_peaks(sm, height=height, prominence=prom, distance=max(3, int(dist_frac * h)))
    return [int(y) for y in peaks]


def detect_bars(mask):
    a = bars_by_span(mask)
    b = bars_by_peak(mask)
    if len(a) >= len(b):
        return a, "span", len(a), len(b)
    return [(int(y), int(y) + 1) for y in b], "peak", len(a), len(b)


def check_bar_zones(bars, h: int, zones):
    """横杠中心是否覆盖声明的各个区间（上/中/下）。

    zones 直接由调用方给出（来自结构声明），不查任何字母表 —— 任意字符都能声明自己的区间。
    """
    if not zones or not bars:
        return True, ""
    centers = [((a + b) / 2) / max(1, h) for a, b in bars]
    missing = [f"{int(lo*100)}%~{int(hi*100)}%" for lo, hi in zones
               if not any(lo <= c <= hi for c in centers)]
    if missing:
        return False, f"横杠位置缺失（{', '.join(missing)} 区间没有横杠，centers={[round(c,2) for c in centers]}）"
    return True, ""


def row_cover(mask) -> float:
    return float(mask.any(axis=1).mean())


# ============================================================ 归组 / 拆分
def group_components(comps, gap: int) -> list[list[int]]:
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


def split_block(mask, bbox, med_h, med_w):
    """过高按行投影谷值切、过宽按列投影谷值切。切不开返回原块（后续会被剔除）。"""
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


# ============================================================ 主流程
def cut_sheet(src: str, letter: str, out: str, params: dict | None = None,
              write_png: bool = True) -> dict:
    """把一张素材图拆成 <letter>_01.png …。

    write_png=False 时只在内存里跑（GUI 预览用），不会落盘。
    返回 {"meta": {...}, "report": {...}}；两者结构与 v1 完全一致。
    """
    p = dict(DEFAULTS)
    structure = None
    if params:
        params = dict(params)
        structure = params.pop("structure", None)      # 结构声明不是像素参数，单独取
        p.update(params)
    letter = normalize_char(letter)

    if not os.path.isfile(src):
        raise GlyphCutError(f"素材图不存在: {src}")
    img = Image.open(src)
    if img.mode not in ("RGBA", "LA", "PA"):
        # 没有 alpha 通道的图（RGB/JPEG）无法按 alpha 拆 —— 明确报错，不偷偷二值化
        raise GlyphCutError(
            f"{os.path.basename(src)} 是 {img.mode} 模式，没有 alpha 透明通道。\n"
            "手写体素材必须是带透明背景的 PNG（RGBA）。"
        )
    arr = np.array(img.convert("RGBA"))
    alpha = arr[:, :, 3]
    H, W = alpha.shape
    mask = alpha > p["alpha_th"]

    comps, tiny = label_components(mask, p["min_area"])
    if not comps:
        raise GlyphCutError(f"{os.path.basename(src)}: alpha>{p['alpha_th']} 下没有任何连通域（图片是不是全透明？）")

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

    bar_counts: list[int] = []
    spec = structure_for(letter, structure)
    need = spec["bars"] if spec else None
    zones = spec["zones"] if spec else []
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
        bar_counts.append(len(bars))
        if need is not None:
            if len(bars) < need:
                rejected.append({"bbox": list(b2),
                                 "reason": f"横杠不足：{letter} 需要 {need} 条，实测 {len(bars)} 条（span={na} peak={nb}）"})
                continue
            if len(bars) >= 2 * need:
                rejected.append({"bbox": list(b2),
                                 "reason": f"横杠 {len(bars)} 条 ≥ 2×{need}，疑似双影/两字重叠"})
                continue
            ok_zone, why = check_bar_zones(bars, h, zones)
            if not ok_zone:
                rejected.append({"bbox": list(b2), "reason": why})
                continue
        accepted.append({"bbox": b2, "bars": len(bars), "bar_source": which,
                         "span": na, "peak": nb})

    # 自适应双影判定：不依赖字符形状。某块横杠数明显多于中位数 → 两字重叠/双影。
    # 只对没有显式结构声明的字符生效（有声明时上面已经按声明判过，规则更准）。
    auto_note = ""
    if need is None and len(bar_counts) >= 3:
        med_bars = float(np.median(bar_counts))
        if med_bars >= 1:
            limit = max(3.0, med_bars * AUTO_BAR_OUTLIER)
            keep = []
            for it in accepted:
                if it["bars"] > limit:
                    rejected.append({"bbox": it["bbox"],
                                     "reason": f"横杠 {it['bars']} 条 > 中位 {med_bars:.0f}×{AUTO_BAR_OUTLIER}（自适应双影判定）"})
                else:
                    keep.append(it)
            if len(keep) != len(accepted):
                auto_note = f"自适应双影判定剔除 {len(accepted) - len(keep)} 块（中位 {med_bars:.0f} 条横杠）"
            accepted = keep

    row_band = max(1, int(round(med_h * 0.6)))
    accepted.sort(key=lambda it: (round((it["bbox"][1] + it["bbox"][3]) / 2 / row_band), it["bbox"][0]))

    if write_png:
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
        if write_png:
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
        "bar_check": {
            "mode": ("declared" if need is not None else "auto"),
            "declared_bars": need,
            "zones": [list(z) for z in zones],
            "expected": need,
            "passed": len(accepted),
            "blocked": len(rejected),
            "passed_bar_hist": _hist([i["bars"] for i in items]),
            "auto_note": auto_note,
        },
    }

    if write_png:
        with open(os.path.join(out, "meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
    return {"meta": meta, "report": report}


def _hist(vals):
    out = {}
    for v in vals:
        out[str(v)] = out.get(str(v), 0) + 1
    return out


# ============================================================ 复核（不看构建期结论）
def verify_dir(letter: str, root: str, alpha_th: int = 16,
               structure: dict | None = None) -> dict:
    """独立复核目录里已入库的字形：重新从 PNG 算横杠与区间覆盖。

    对没有结构声明的字符（任意字符默认都是这样），这里只统计数量与尺寸，
    不硬套横杠规则；返回 mode="none" 说明"该字符未声明横杠期望，仅像素规则"。
    """
    letter = normalize_char(letter)
    spec = structure_for(letter, structure)
    need = spec["bars"] if spec else None
    zones = spec["zones"] if spec else []
    files_all = sorted(f for f in os.listdir(root)
                       if f.endswith(".png") and f.startswith(letter + "_")
                       and f[len(letter) + 1:-4].isdigit()) if os.path.isdir(root) else []
    if not need:
        return {"letter": letter, "total": len(files_all), "passed": len(files_all), "failed": 0,
                "mode": "none", "expected_bars": None,
                "note": "该字符未声明横杠期望，只做像素规则（连通域/投影切分/尺寸）"}
    files = files_all
    ok, bad = [], []
    for f in files:
        a = np.array(Image.open(os.path.join(root, f)).convert("RGBA"))[:, :, 3]
        m = a > alpha_th
        h, _w = m.shape
        bars, which, _na, _nb = detect_bars(m)
        centers = [((y0 + y1) / 2) / max(1, h) for y0, y1 in bars]
        missing = [f"{int(lo*100)}-{int(hi*100)}%" for lo, hi in zones
                   if not any(lo <= c <= hi for c in centers)]
        if len(bars) < need:
            bad.append({"file": f, "why": f"横杠 {len(bars)}<{need}", "centers": [round(c, 2) for c in centers]})
        elif missing:
            bad.append({"file": f, "why": "缺区间 " + "/".join(missing),
                        "centers": [round(c, 2) for c in centers]})
        else:
            ok.append({"file": f, "bars": len(bars), "centers": [round(c, 2) for c in centers]})
    hist: dict[str, int] = {}
    for it in ok:
        hist[str(it["bars"])] = hist.get(str(it["bars"]), 0) + 1
    return {
        "letter": letter, "total": len(files), "passed": len(ok), "failed": len(bad),
        "mode": "declared", "expected_bars": need, "bar_hist": dict(sorted(hist.items())),
        "top_bar_ok": sum(1 for it in ok if any(c <= 0.35 for c in it["centers"])),
        "failures": bad,
    }


# ============================================================ 目视核对拼版
def contact_sheet(out: str, letter: str, cols: int = 9, cell_w: int = 170, cell_h: int = 210,
                  font_path: str | None = None):
    meta_path = os.path.join(out, "meta.json")
    if not os.path.isfile(meta_path):
        return None
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)
    items = meta["items"]
    if not items:
        return None
    font = None
    for cand in (font_path, "/usr/share/fonts/truetype/lxgw/LXGWWenKaiMono-Medium.ttf"):
        if cand and os.path.isfile(cand):
            try:
                font = ImageFont.truetype(cand, 16)
                break
            except Exception:
                pass
    if font is None:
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
        d.text((x + 8, y + 6), f'{it["file"].replace(letter + "_", "").replace(".png", "")}',
               font=font, fill=(150, 0, 0))
        d.text((x + 8, y + 21), f'h{it["h"]} bars{it["bars"]}', font=font, fill=(120, 120, 120))
        d.rectangle([x + 2, y + 2, x + cell_w - 3, y + cell_h - 3], outline=(226, 226, 226))
    path = os.path.join(out, "_contact.png")
    sheet.save(path)
    return path
