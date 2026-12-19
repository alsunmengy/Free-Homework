"""从 PDF 文本层取「题号坐标」，生成 layout.json。

为什么这一步不靠 OCR：有文本层的 PDF 里，题号的位置是精确数据（pt 坐标系），
`pdftotext -bbox-layout` 直接给出每个 word 的矩形。猜位置没有意义。

只支持有文本层的 PDF。扫描件/照片没有文本层 → 这里会明确报错，提示先 OCR（本项目不做 OCR）。

后端：poppler 存在时用 `pdftotext`/`pdftoppm`；不存在时（Windows 绿色包）自动改走
PyMuPDF——两者返回的 word 矩形是同一套坐标系（pt、左上角原点），所以下游不需要区分。
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile

from . import pdfio

WORD_RE = re.compile(
    r'<word xMin="([\d.\-]+)" yMin="([\d.\-]+)" xMax="([\d.\-]+)" yMax="([\d.\-]+)">(.*?)</word>',
    re.S,
)
PAGE_RE = re.compile(r'<page width="([\d.\-]+)" height="([\d.\-]+)">')
NUM_RE = re.compile(r"^(\d{1,3})[.．]\s*$")          # 选项行行首： "41."
INLINE_RE = re.compile(r"^(\d{1,3})[.．]?_{2,}")      # 正文里的 "41.______"

# ---- 答题位置（答题区 / 括号 / 横线）检测 ----
BRACKET_PAIR_RE = re.compile(r"^[（(][）)]$")          # 空括号（空白已被 pdfio 去掉）
BRACKET_OPEN = ("（", "(")
BRACKET_CLOSE = ("）", ")")
LABEL_RE = re.compile(r"(答题区|答题处|作答区|作答处|答案区|答题框|答题栏)")
UNDER_RE = re.compile(r"_{2,}")
ANCHOR_KINDS = ("answer_area", "brackets", "underline")


class LayoutError(Exception):
    pass


def _run(cmd: list[str]) -> None:
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except FileNotFoundError as e:
        raise LayoutError(f"系统缺少 {cmd[0]}，请安装 poppler-utils") from e
    except subprocess.CalledProcessError as e:
        raise LayoutError(f"{' '.join(cmd)} 失败：{e.stderr.strip()[:300]}") from e


def extract_words(pdf: str) -> tuple[list[tuple], tuple[float, float]]:
    """返回 ([(page, xMin, yMin, xMax, yMax, text)], (page_w, page_h))"""
    if not os.path.isfile(pdf):
        raise LayoutError(f"PDF 不存在: {pdf}")
    try:
        words, size = pdfio.words(pdf)
    except pdfio.PDFError as e:
        raise LayoutError(str(e)) from e
    if not words:
        raise LayoutError(
            f"{pdf} 没有文本层（扫描件/照片）。本项目只支持有文本层的 PDF，"
            "照片请先 OCR 成带文本层的 PDF 再跑。"
        )
    return words, size


def measure_ink_left(pdf: str, pages: set[int], dpi: int = 150) -> dict[int, tuple]:
    """实测题号墨迹左边界。

    bbox 的 xMin 是文字原点，含 left side bearing，比真实墨迹靠右几个 pt；
    直接拿它当真边界会压到题号。这里把页面按低 DPI 渲染，在题号行带里找最左边的
    深色像素列，换算回 pt。
    """
    scale = dpi / 72.0
    result: dict[int, tuple] = {}
    for page in sorted(pages):
        try:
            im = pdfio.render_gray(pdf, page, dpi)
        except pdfio.PDFError as e:
            raise LayoutError(str(e)) from e
        if im is not None:
            result[page] = (im, scale)
    return result


def _left_edge(im, y0pt: float, y1pt: float, x_stop_pt: float, scale: float) -> float | None:
    px = im.load()
    w, h = im.size
    y0 = max(0, int(y0pt * scale) - 1)
    y1 = min(h, int(y1pt * scale) + 2)
    x_stop = min(w, int(x_stop_pt * scale) + 1)
    best = None
    for y in range(y0, y1):
        for x in range(x_stop):
            if px[x, y] < 130:
                if best is None or x < best:
                    best = x
                break
    return None if best is None else best / scale


def extract_drawings(pdf: str) -> dict[int, dict]:
    """用 PyMuPDF 读页面上的矢量线/矩形（横线、答题框）。

    没有 PyMuPDF 时返回空（只靠文本层的下划线检测）。
    返回 {page: {"lines": [(x0,y0,x1,y1)...], "rects": [(x0,y0,x1,y1)...]}}，单位 pt、左上原点。
    """
    try:
        fitz = pdfio._fitz()
    except Exception:
        return {}
    out: dict[int, dict] = {}
    try:
        with fitz.open(pdf) as doc:
            for i, page in enumerate(doc, start=1):
                lines: list[tuple] = []
                rects: list[tuple] = []
                try:
                    for d in page.get_drawings():
                        for it in d.get("items", []):
                            try:
                                if it[0] == "l":
                                    p1, p2 = it[1], it[2]
                                    if abs(p1.y - p2.y) <= 1.5 and abs(p1.x - p2.x) >= 12:
                                        y = (p1.y + p2.y) / 2.0
                                        lines.append((min(p1.x, p2.x), y, max(p1.x, p2.x), y))
                                elif it[0] == "re":
                                    r = it[1]
                                    rects.append((r.x0, r.y0, r.x1, r.y1))
                            except Exception:
                                continue
                except Exception:
                    pass
                out[i] = {"lines": lines, "rects": rects}
    except Exception:
        return {}
    return out


def _tok_text(t: str) -> str:
    return "".join(t.split()).replace("\u3000", "")


def _pick_bracket(tokens: list, qbbox):
    """在本块里找空的括号对（（ ）/( )/（   ）），返回 (空白矩形(pt), 所属 token)。"""
    qh = max(1.0, qbbox[3] - qbbox[1])
    best = None
    toks = sorted(tokens, key=lambda w: (round(w[1], 1), w[0]))

    def consider(cand, y0, tok):
        nonlocal best
        if cand is None:
            return
        score = (0 if abs(y0 - qbbox[1]) <= qh * 1.2 else 1, abs(y0 - qbbox[1]), cand[0])
        if best is None or score < best[0]:
            best = (score, cand, tok)

    for i, (x0, y0, x1, y1, text) in enumerate(toks):
        compact = _tok_text(text)
        if not compact:
            continue
        th = max(1.0, y1 - y0)
        n = max(1, len(compact))
        # 同一个 token 里就有一对空括号：…（ ）/…（）
        m = re.search(r"[（(][）)]", compact)
        if m:
            cx0 = x0 + (x1 - x0) * (m.start() / n)
            cx1 = x0 + (x1 - x0) * (m.end() / n)
            inset = max(1.5, th * 0.42)
            if cx1 - cx0 - 2 * inset > 1.0:
                consider((cx0 + inset, y0, cx1 - inset, y1), y0, (x0, y0, x1, y1, text))
                continue
        # 开括号在 token 末尾（…正确的是（），闭括号在后面的 token 开头（ ））
        if compact.endswith(BRACKET_OPEN):
            for j in range(i + 1, len(toks)):
                nx0, ny0, nx1, ny1, nt = toks[j]
                if abs(ny0 - y0) > max(3.0, th * 0.8):
                    continue
                if nx0 < x1:
                    continue
                if _tok_text(nt).startswith(BRACKET_CLOSE) and 0 <= nx0 - x1 <= 200:
                    consider((x1 + 1.0, y0, nx0 - 1.0, ny1), y0, (x0, y0, x1, y1, text))
                break
    return (list(best[1]), best[2]) if best else None


def _pick_underline(tokens: list, lines: list, qbbox, block_bottom: float):
    """找横线：文本里的 ___ 优先；没有再看矢量横线。返回 (矩形(pt), 所属 token 或 None)。"""
    qh = max(1.0, qbbox[3] - qbbox[1])
    best = None
    for (x0, y0, x1, y1, text) in tokens:
        m = UNDER_RE.search(text)
        if not m:
            continue
        n = max(1, len(text))
        ux0 = x0 + (x1 - x0) * (m.start() / n)
        ux1 = x0 + (x1 - x0) * (m.end() / n)
        if ux1 - ux0 < 6.0:
            continue
        score = (0 if abs(y0 - qbbox[1]) <= qh * 1.3 else 1, y0)
        if best is None or score < best[0]:
            best = (score, (ux0, y0, ux1, y1), (x0, y0, x1, y1, text))
    if best is not None:
        return list(best[1]), best[2]
    # 矢量横线：本块内、题号右侧、靠上的一条
    lim = min(block_bottom, qbbox[1] + qh * 8.0)
    for (lx0, ly, lx1, _ly1) in sorted(lines, key=lambda t: (t[1], t[0])):
        if ly < qbbox[1] - 2 or ly > lim:
            continue
        if lx1 <= qbbox[0] + 2:
            continue
        h = max(9.0, qh * 0.85)
        return [max(lx0, qbbox[0] + 2), ly - h, lx1, ly], None
    return None


def _pick_answer_area(tokens: list, rects: list, qbbox, block_bottom: float,
                      page_w: float):
    """找答题区：优先「答题区」等文字标签旁的框；其次本块内一个空的方框。

    返回 (矩形(pt), 标签 token 或 None)。
    """
    qh = max(1.0, qbbox[3] - qbbox[1])
    labels = [t for t in tokens if LABEL_RE.search(t[4])]

    def contains(rect, cx, cy):
        return rect[0] - 2 <= cx <= rect[2] + 2 and rect[1] - 2 <= cy <= rect[3] + 2

    for (lx0, ly0, lx1, ly1, _txt) in labels:
        ltok = (lx0, ly0, lx1, ly1, _txt)
        cx, cy = (lx0 + lx1) / 2.0, (ly0 + ly1) / 2.0
        cand = None
        for r in rects:
            w, h = r[2] - r[0], r[3] - r[1]
            if w < 20 or h < 8:
                continue
            if contains(r, cx, cy):
                cand = r
                break
            # 标签在框的左侧/上方
            if abs(r[0] - lx1) <= 80 and r[1] - 10 <= ly1 and r[3] >= ly0 - 10:
                cand = r
                break
        if cand is not None:
            return [cand[0] + 3, cand[1] + 3, max(cand[0] + 4, cand[2] - 3), max(cand[1] + 4, cand[3] - 3)], ltok
        # 没有框：标签右边留白当作答区
        return [lx1 + 4.0, ly0, min(page_w - 15.0, lx1 + 4.0 + max(80.0, qh * 12)), ly1], ltok

    # 没有标签：本块里找一个不含任何文字的矩形框（靠近题号行）
    for r in sorted(rects, key=lambda t: (t[1], t[0])):
        w, h = r[2] - r[0], r[3] - r[1]
        if w < 40 or h < 14:
            continue
        if r[1] < qbbox[1] - qh * 0.5 or r[3] > block_bottom:
            continue
        if r[0] < qbbox[0] - 4:
            continue
        has_word = False
        for t in tokens:
            tx, ty = (t[0] + t[2]) / 2.0, (t[1] + t[3]) / 2.0
            if r[0] <= tx <= r[2] and r[1] <= ty <= r[3]:
                has_word = True
                break
        if has_word:
            continue
        return [r[0] + 3, r[1] + 3, max(r[0] + 4, r[2] - 3), max(r[1] + 4, r[3] - 3)], None
    return None


def _page_grid(page_words: list[tuple]):
    """把一页的词按「行/列」编号：行从上到下 1 起，列在同一行内从左到右 1 起。

    返回 (rows, loc_map)：rows = [[(x0,y0,x1,y1,text), ...], ...]；
    loc_map: token 元组 → [row, col]（1-based）。
    """
    toks = [(w[1], w[2], w[3], w[4], w[5]) for w in page_words]
    toks.sort(key=lambda t: ((t[1] + t[3]) / 2.0, t[0]))
    rows: list[list[tuple]] = []
    for t in toks:
        cy = (t[1] + t[3]) / 2.0
        th = max(1.0, t[3] - t[1])
        placed = False
        if rows:
            last = rows[-1]
            ly = sum((w[1] + w[3]) / 2.0 for w in last) / len(last)
            lh = sum(max(1.0, w[3] - w[1]) for w in last) / len(last)
            if abs(cy - ly) <= max(3.0, 0.5 * max(th, lh)):
                last.append(t)
                placed = True
        if not placed:
            rows.append([t])
    for r in rows:
        r.sort(key=lambda w: w[0])
    loc_map: dict[tuple, list[int]] = {}
    for ri, row in enumerate(rows, start=1):
        for ci, tok in enumerate(row, start=1):
            loc_map[tok] = [ri, ci]
    return rows, loc_map


def _nearest_token(rect, tokens: list[tuple]):
    cx, cy = (rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0
    best = None
    for tok in tokens:
        tx, ty = (tok[0] + tok[2]) / 2.0, (tok[1] + tok[3]) / 2.0
        d = (tx - cx) ** 2 + (ty - cy) ** 2
        if best is None or d < best[0]:
            best = (d, tok)
    return best[1] if best else None


def _nearest_loc(rect, rows: list[list[tuple]]) -> list[int]:
    """矩形（pt）→ 最近的词所在的 [行, 列]；找不到词返回 [1, 1]。"""
    cx, cy = (rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0
    best = None
    for ri, row in enumerate(rows, start=1):
        for ci, tok in enumerate(row, start=1):
            tx, ty = (tok[0] + tok[2]) / 2.0, (tok[1] + tok[3]) / 2.0
            d = (tx - cx) ** 2 + (ty - cy) ** 2
            if best is None or d < best[0]:
                best = (d, [ri, ci])
    return best[1] if best else [1, 1]


def detect_anchors(words: list[tuple], drawings: dict[int, dict], questions: list[dict],
                   page_size: tuple[float, float]) -> None:
    """给每道题补上可选的答题位置锚点（pt 坐标 + 行列坐标，原地修改 questions）。

    q["anchors"] = [{"loc":[行,列], "kind":"...", "rect":[x0,y0,x1,y1]}, ...]
    行列坐标：整页文本层按 y 聚成行（从上到下 1..N），行内按 x 排序（从左到右 1..M）；
    词所在 [行, 列] 就是该位置坐标，提示词里按坐标让模型挑位置。
    after_number（题号后）永远是最后一项兜底；不提供「题号前」。
    """
    W, H = float(page_size[0]), float(page_size[1])
    by_page: dict[int, list[tuple]] = {}
    for w in words:
        by_page.setdefault(w[0], []).append(w)

    pages: dict[int, list[dict]] = {}
    for q in questions:
        pages.setdefault(q["page"], []).append(q)

    for page, qs in pages.items():
        qs.sort(key=lambda q: (q["bbox"][1], q["bbox"][0]))
        page_words = by_page.get(page, [])
        rows, loc_map = _page_grid(page_words)
        dr = drawings.get(page, {"lines": [], "rects": []})
        for i, q in enumerate(qs):
            bbox = q["bbox"]
            qh = max(1.0, bbox[3] - bbox[1])
            block_bottom = qs[i + 1]["bbox"][1] - 2.0 if i + 1 < len(qs) else H - 4.0
            x_min = q.get("num_left", bbox[0]) - 6.0
            tokens = [(w[1], w[2], w[3], w[4], w[5]) for w in page_words
                      if w[2] >= bbox[1] - qh * 0.9 and w[2] < block_bottom and w[3] >= x_min]
            lines = [ln for ln in dr.get("lines", []) if ln[1] >= bbox[1] - qh and ln[1] < block_bottom]
            rects = [r for r in dr.get("rects", [])
                     if r[3] >= bbox[1] - qh and r[1] < block_bottom and r[2] >= x_min]
            anchors: list[dict] = []

            def add(kind, rect, tok=None):
                if rect is None:
                    return
                if tok is not None and tok in loc_map:
                    loc = list(loc_map[tok])
                else:
                    loc = _nearest_loc(rect, rows)
                anchors.append({"loc": loc, "kind": kind,
                                "rect": [round(v, 2) for v in rect]})

            picked = _pick_answer_area(tokens, rects, bbox, block_bottom, W)
            if picked:
                add("answer_area", picked[0], picked[1])
            picked = _pick_bracket(tokens, bbox)
            if picked:
                add("brackets", picked[0], picked[1])
            picked = _pick_underline(tokens, lines, bbox, block_bottom)
            if picked:
                add("underline", picked[0], picked[1])
            # 题号后：兜底位置（规则禁止写题号前）；坐标 = 题号词的 [行,列]
            add("after_number", list(bbox), _nearest_token(bbox, tokens))
            q["anchors"] = anchors


def build(pdf: str, out: str, max_x: float = 100.0, min_height: float = 12.0,
          allow_inline: bool = False, ink_dpi: int = 150) -> dict:
    words, page_size = extract_words(pdf)

    cand: list[tuple[int, str, tuple[float, float, float, float], str]] = []
    for page, x0, y0, x1, y1, text in words:
        if (y1 - y0) < min_height:
            continue
        m = NUM_RE.match(text)
        if m and x0 <= max_x:
            cand.append((page, m.group(1), (x0, y0, x1, y1), "options"))
            continue
        m2 = INLINE_RE.match(text)
        if m2 and allow_inline:
            cand.append((page, m2.group(1), (x0, y0, x1, y1), "inline"))

    # 同位题号去重：options 优先，再取 xMin 最小的
    best: dict[tuple[int, str], tuple] = {}
    for page, num, bbox, kind in cand:
        key = (page, int(num))
        rank = (0 if kind == "options" else 1, bbox[0])
        if key not in best or rank < best[key][0]:
            best[key] = (rank, bbox, kind)

    ink = measure_ink_left(pdf, {p for p, _ in best}, ink_dpi)

    questions = []
    for (page, num), (_rank, bbox, kind) in sorted(best.items()):
        num_left = None
        if page in ink:
            im, scale = ink[page]
            num_left = _left_edge(im, bbox[1] - 1, bbox[3] + 1, bbox[0] + 30, scale)
        if num_left is None:
            num_left = bbox[0] - 4.0   # 经验回退：墨迹通常比 xMin 靠左约 4pt
        questions.append({
            "key": f"p{page}-{num}",
            "page": page,
            "num": str(num),
            "bbox": [round(v, 2) for v in bbox],
            "num_left": round(num_left, 2),
            "kind": kind,
        })

    data = {
        "source": os.path.abspath(pdf),
        "page_size": [round(page_size[0], 2), round(page_size[1], 2)],
        "questions": questions,
    }
    # 给每题补上可选的答题位置锚点（答题区 / 括号 / 横线）
    try:
        detect_anchors(words, extract_drawings(pdf), questions, page_size)
    except Exception:
        for q in questions:
            q.setdefault("anchors", [])
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    import json
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=False)
        f.write("\n")
    return data
