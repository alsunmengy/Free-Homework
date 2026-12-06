"""PDF 读取后端：poppler 优先，缺失时回退 PyMuPDF（Windows 绿色包用）。

为什么要有这一层：
- 原来的实现直接调 `pdftotext` / `pdftoppm`（poppler-utils），Linux 上没问题，
  但 Windows 用户机器上不可能有 poppler，也不该让他们装。
- PyMuPDF(fitz) 是纯 wheel 依赖，`page.get_text("words")` 给的坐标同样是
  「左上角原点 + pt 单位」，和 `pdftotext -bbox-layout` 是对得上的。
- 两个后端对外的返回值形状**完全一致**，上层（layout/compose/check）不用改。
- 选哪个后端可以在日志里看到（`backend()`），出问题好定位。

不在这里做的事：OCR。扫描件/照片没有文本层，两个后端都会明确报错。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile

# --------------------------------------------------------------------------- 后端探测

# 测试/排障用：FH_PDF_BACKEND=poppler|pymupdf 可强制指定后端，默认自动探测
_FORCE = os.environ.get("FH_PDF_BACKEND", "").strip().lower()


def has_poppler() -> bool:
    if _FORCE == "pymupdf":
        return False
    return shutil.which("pdftotext") is not None and shutil.which("pdftoppm") is not None


def _fitz():
    """PyMuPDF 新版本导入名是 pymupdf，老版本是 fitz——两个都试。"""
    try:
        import pymupdf as fitz  # type: ignore
        return fitz
    except ImportError:
        import fitz  # type: ignore
        return fitz


def has_fitz() -> bool:
    if _FORCE == "poppler":
        return False
    try:
        _fitz()
    except Exception:
        return False
    return True


def backend() -> str:
    """返回实际使用的后端名：'poppler' / 'pymupdf'。"""
    if has_poppler():
        return "poppler"
    if has_fitz():
        return "pymupdf"
    raise RuntimeError(
        "找不到任何 PDF 读取后端：既没有 poppler（pdftotext/pdftoppm），也没有 PyMuPDF。\n"
        "  Linux: sudo apt install poppler-utils  或 pip install PyMuPDF\n"
        "  Windows: 绿色包自带 runtime/ 下的 PyMuPDF，无需安装"
    )


class PDFError(Exception):
    pass


# --------------------------------------------------------------------------- 词框

def words(pdf: str) -> tuple[list[tuple[int, float, float, float, float, str]], tuple[float, float]]:
    """返回 ([(page, xMin, yMin, xMax, yMax, text)], (page_w, page_h))。

    坐标单位 pt，原点在页面左上角（y 向下），与 `pdftotext -bbox-layout` 一致。
    page 从 1 开始。
    """
    if not os.path.isfile(pdf):
        raise PDFError(f"PDF 不存在: {pdf}")
    if has_poppler():
        return _words_poppler(pdf)
    return _words_fitz(pdf)


def _words_poppler(pdf: str) -> tuple[list[tuple], tuple[float, float]]:
    import re

    word_re = re.compile(
        r'<word xMin="([\d.\-]+)" yMin="([\d.\-]+)" xMax="([\d.\-]+)" yMax="([\d.\-]+)">(.*?)</word>',
        re.S,
    )
    page_re = re.compile(r'<page width="([\d.\-]+)" height="([\d.\-]+)">')
    with tempfile.TemporaryDirectory() as tmp:
        html_path = os.path.join(tmp, "bbox.html")
        _run(["pdftotext", "-bbox-layout", pdf, html_path])
        with open(html_path, encoding="utf-8", errors="replace") as f:
            html = f.read()

    out: list[tuple] = []
    page_no, size = 0, (595.3, 841.9)
    for chunk in html.split("<page ")[1:]:
        m = page_re.match("<page " + chunk)
        if m:
            size = (float(m.group(1)), float(m.group(2)))
        page_no += 1
        for w in word_re.finditer(chunk):
            x0, y0, x1, y1 = (float(w.group(i)) for i in range(1, 5))
            text = re.sub(r"\s+", "", w.group(5))
            out.append((page_no, x0, y0, x1, y1, text))
    return out, size


def _words_fitz(pdf: str) -> tuple[list[tuple], tuple[float, float]]:
    fitz = _fitz()

    out: list[tuple] = []
    size = (595.3, 841.9)
    with fitz.open(pdf) as doc:
        if doc.needs_pass:
            raise PDFError(f"{pdf} 有打开密码，本项目不解密")
        for i, page in enumerate(doc, start=1):
            rect = page.rect
            if i == 1:
                size = (round(rect.width, 2), round(rect.height, 2))
            for w in page.get_text("words"):
                x0, y0, x1, y1, text = w[0], w[1], w[2], w[3], w[4]
                text = "".join(text.split())
                if text:
                    out.append((i, float(x0), float(y0), float(x1), float(y1), text))
    return out, size


# --------------------------------------------------------------------------- 全文

def page_text(pdf: str) -> str:
    """整篇文本，按页拼、页间空行。用于喂给模型（代替 pdftotext -layout）。"""
    if has_poppler():
        r = _run(["pdftotext", "-layout", pdf, "-"], capture=True)
        return r
    fitz = _fitz()

    chunks: list[str] = []
    with fitz.open(pdf) as doc:
        for page in doc:
            # sort=True：按版面坐标排序，尽量贴近 pdftotext -layout 的阅读顺序
            chunks.append(page.get_text("text", sort=True))
    return "\n\n".join(chunks)


# --------------------------------------------------------------------------- 渲染

def render(pdf: str, out_dir: str, dpi: int = 400, prefix: str = "page") -> list[str]:
    """把 PDF 逐页渲染成 PNG，文件名 page-1.png …（与 pdftoppm 的命名对齐）。

    返回生成的文件路径（按页序）。像素尺寸 = pt × dpi/72，四舍五入。
    """
    os.makedirs(out_dir, exist_ok=True)
    if has_poppler():
        _run(["pdftoppm", "-r", str(dpi), "-png", pdf, os.path.join(out_dir, prefix)])
        paths = []
        n = 1
        while True:
            p = os.path.join(out_dir, f"{prefix}-{n}.png")
            if not os.path.exists(p):
                break
            paths.append(p)
            n += 1
        return paths

    fitz = _fitz()

    paths = []
    with fitz.open(pdf) as doc:
        for i, page in enumerate(doc, start=1):
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            p = os.path.join(out_dir, f"{prefix}-{i}.png")
            pix.save(p)
            paths.append(p)
    return paths


def render_gray(pdf: str, page_number: int, dpi: int = 150):
    """把单页渲染成 PIL 灰度图（layout 里测墨迹左边界用）。"""
    if has_poppler():
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            prefix = os.path.join(tmp, f"p{page_number}")
            _run(["pdftoppm", "-r", str(dpi), "-gray", "-png",
                  "-f", str(page_number), "-l", str(page_number), pdf, prefix])
            path = f"{prefix}-{page_number}.png"
            if not os.path.exists(path):
                return None
            return Image.open(path).convert("L")

    fitz = _fitz()
    from PIL import Image
    import io

    with fitz.open(pdf) as doc:
        page = doc[page_number - 1]
        pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY, alpha=False)
        return Image.open(io.BytesIO(pix.tobytes("png"))).convert("L")


# --------------------------------------------------------------------------- 内部

def _run(cmd: list[str], capture: bool = False) -> str:
    try:
        r = subprocess.run(cmd, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except FileNotFoundError as e:
        raise PDFError(f"系统缺少 {cmd[0]}") from e
    except subprocess.CalledProcessError as e:
        raise PDFError(f"{' '.join(cmd)} 失败：{(e.stderr or '').strip()[:300]}") from e
    return r.stdout if capture else ""