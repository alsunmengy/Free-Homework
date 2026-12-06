"""从 PDF 文本层取「题号坐标」，生成 layout.json。

为什么这一步不靠 OCR：有文本层的 PDF 里，题号的位置是精确数据（pt 坐标系），
`pdftotext -bbox-layout` 直接给出每个 word 的矩形。猜位置没有意义。

只支持有文本层的 PDF。扫描件/照片没有文本层 → 这里会明确报错，提示先 OCR（本项目不做 OCR）。
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile

WORD_RE = re.compile(
    r'<word xMin="([\d.\-]+)" yMin="([\d.\-]+)" xMax="([\d.\-]+)" yMax="([\d.\-]+)">(.*?)</word>',
    re.S,
)
PAGE_RE = re.compile(r'<page width="([\d.\-]+)" height="([\d.\-]+)">')
NUM_RE = re.compile(r"^(\d{1,3})[.．]\s*$")          # 选项行行首： "41."
INLINE_RE = re.compile(r"^(\d{1,3})[.．]?_{2,}")      # 正文里的 "41.______"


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
    with tempfile.TemporaryDirectory() as tmp:
        html_path = os.path.join(tmp, "bbox.html")
        # 注意：本机 poppler 的 `pdftotext -bbox-layout f.pdf -`（写 stdout）会返回 1，
        # 必须先落临时文件再读。
        _run(["pdftotext", "-bbox-layout", pdf, html_path])
        with open(html_path, encoding="utf-8", errors="replace") as f:
            html = f.read()

    words, page_no, size = [], 0, (595.3, 841.9)
    for chunk in html.split("<page ")[1:]:
        m = PAGE_RE.match("<page " + chunk)
        if m:
            size = (float(m.group(1)), float(m.group(2)))
        page_no += 1
        for w in WORD_RE.finditer(chunk):
            x0, y0, x1, y1 = (float(w.group(i)) for i in range(1, 5))
            text = re.sub(r"\s+", "", w.group(5))
            words.append((page_no, x0, y0, x1, y1, text))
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
    from PIL import Image

    scale = dpi / 72.0
    result: dict[int, tuple] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for page in sorted(pages):
            prefix = os.path.join(tmp, f"p{page}")
            _run(["pdftoppm", "-r", str(dpi), "-gray", "-png", "-f", str(page), "-l", str(page), pdf, prefix])
            path = f"{prefix}-{page}.png"
            if os.path.exists(path):
                result[page] = (Image.open(path).convert("L"), scale)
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
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    import json
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=False)
        f.write("\n")
    return data
