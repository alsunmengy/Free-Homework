#!/usr/bin/env python3
"""Free Homework · Windows GUI（PySide6 版）

界面沿用原 Win32 自绘版的文案与布局：
  主界面  01 输入 / 02 进度与日志 / 03 API 设置 / 04 运行
  字形页  G1 素材与字母 / G2 拆出的字形 / G3 剔除清单
新增：
  · 每个界面/菜单打开关闭都有回弹动画（effects.FxPage / 对话框弹簧）
  · 等待加载用小米式「一个点在圆球内转圈」（effects.MiLoader）
  · 弹出式「字符偏移」菜单：上/下/左/右，输入框 + 滑块 + 实时预览
  · 图片转换成功、脚本执行完之后：彩纸礼花爆开（effects.ConfettiOverlay）
  · 内容默认不可见：初始化成功后才显示；脚本出错或没执行时保持不可见

用法（开发机上）：
  python windows/pyside/main.py
  python windows/pyside/main.py --screenshot out.png --size 1180x800
  python windows/pyside/main.py --page glyphs --screenshot glyph.png
  python windows/pyside/main.py --open-offsets-menu --screenshot menu.png
  python windows/pyside/main.py --dump-confetti confetti.txt
"""
from __future__ import annotations

import json
import os
import sys
import time

from PySide6.QtCore import (Qt, QEvent, QPoint, QPointF, QRect, QRectF, QSize, QTimer,
                            QVariantAnimation, QEasingCurve, Signal, QProcess,
                            QProcessEnvironment, QUrl)
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontMetrics, QIcon, QKeySequence,
                           QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QPixmap,
                           QTextCharFormat, QTextCursor, QDragEnterEvent, QDropEvent)
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
                               QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
                               QSpinBox, QSlider, QStackedWidget, QVBoxLayout, QWidget)

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import backend  # noqa: E402
import effects  # noqa: E402

VERSION = "v1.3.0"
ZOOMS = [1.0, 1.25, 1.5, 1.75, 2.0]
TOTAL_STEPS = 5


# ============================================================ 字体 / 样式

SANS = "Microsoft YaHei"
MONO = "Consolas"


def load_fonts() -> None:
    global SANS, MONO
    fams = set(QFontDatabase.families())
    for fn in ("LXGWWenKai-Regular.ttf", "LXGWWenKaiMono-Regular.ttf"):
        p = os.path.join(backend.fonts_dir(), fn)
        if os.path.isfile(p):
            QFontDatabase.addApplicationFont(p)
    fams = set(QFontDatabase.families())
    SANS = "LXGW WenKai" if "LXGW WenKai" in fams else "Microsoft YaHei"
    MONO = "LXGW WenKai Mono" if "LXGW WenKai Mono" in fams else "Consolas"


def make_qss(S: float) -> str:
    def f(px):
        return "%dpx" % max(8, int(round(px * S)))

    return (f"""
QWidget {{ font-family: "{SANS}"; font-size: {f(15)}; color: #fafafa; }}
QWidget#root, QDialog {{ background: transparent; }}
QLabel {{ background: transparent; }}
QLabel#eyebrow {{ font-family: "{MONO}"; font-size: {f(12)}; color: #96969d; }}
QLabel#h1 {{ font-size: {f(28)}; }}
QLabel#sub {{ font-size: {f(15)}; color: #96969d; }}
QLabel#idx {{ font-family: "{MONO}"; font-size: {f(12)}; color: #96969d; }}
QLabel#cardtitle {{ font-size: {f(17)}; }}
QLabel#lbl {{ font-family: "{MONO}"; font-size: {f(12)}; color: #96969d; }}
QLabel#stepcount {{ font-family: "{MONO}"; font-size: {f(12)}; color: #96969d; }}
QLabel#steptext {{ font-size: {f(15)}; color: #c8c8cd; }}
QLabel#keynote {{ font-family: "{MONO}"; font-size: {f(11)}; color: #6e6e76; }}
QLabel#statustext {{ font-size: {f(13)}; color: #96969d; }}
QLabel#chktext {{ font-size: {f(13)}; color: #c8c8cd; }}
QLabel#hintinline {{ font-family: "{MONO}"; font-size: {f(11)}; color: #6c6c74; }}
QLabel#gsrcbox {{ background:#101012; border:1px solid rgba(250,250,250,0.09);
                 border-radius:{f(10)}; padding:{f(8)}px {f(12)}px; font-family:"{MONO}";
                 font-size:{f(12)}; color:#c8c8cd; }}
QFrame#card {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1a1a1e, stop:1 #121215);
               border: 1px solid rgba(250,250,250,0.09); border-radius: {f(16)}; }}
QLineEdit#input {{ background:#101012; border:1px solid rgba(250,250,250,0.09);
                  border-radius:{f(10)}; padding: 0 {f(12)}px; font-size:{f(14)}; color:#fafafa;
                  selection-background-color:#3a3a42; }}
QLineEdit#input:focus {{ border-color: rgba(250,250,250,0.2); }}
QLineEdit#input:disabled {{ color:#6a6a72; }}
QPushButton {{ background:#16161a; border:1px solid rgba(250,250,250,0.2);
              border-radius:{f(10)}; padding: 0 {f(16)}px; font-size:{f(15)}; color:#fafafa;
              min-height:{f(30)}; }}
QPushButton:hover {{ background:#1e1e22; }}
QPushButton:pressed {{ background:#101014; }}
QPushButton:disabled {{ color: rgba(250,250,250,0.35); border-color: rgba(250,250,250,0.09);
                       background: #131316; }}
QPushButton[primary="true"] {{ background:#fafafa; color:#0b0b0c; border:1px solid #fafafa; }}
QPushButton[primary="true"]:hover {{ background:#ececec; }}
QPushButton[primary="true"]:disabled {{ background:#3c3c40; color:#82828a; border-color:#3c3c40; }}
QPushButton[ghost="true"] {{ background: transparent; }}
QPushButton[ghost="true"]:hover {{ background: rgba(250,250,250,0.06); }}
QPushButton#chip {{ border-radius:{f(15)}; border:1px solid rgba(250,250,250,0.2);
                   background: transparent; color:#c8c8cd; font-family:"{MONO}";
                   font-size:{f(12)}; padding: 0 {f(12)}px; }}
QPushButton#chip:hover {{ background: rgba(250,250,250,0.05); }}
QPushButton#eye {{ border:none; background:transparent; color:#96969d; font-size:{f(13)};
                  padding: 0 {f(6)}px; }}
QPushButton#eye:hover {{ background: rgba(250,250,250,0.06); }}
QPushButton#closebtn {{ padding: 0; font-size:{f(18)}; color:#c8c8cd; }}
QPushButton#charbtn {{ background:#101012; border:1px solid rgba(250,250,250,0.09);
                      border-radius:{f(8)}; font-family:"{MONO}"; font-size:{f(14)};
                      color:#c8c8cd; padding: 0; }}
QPushButton#charbtn:hover {{ border-color: rgba(250,250,250,0.2); }}
QPushButton#charbtn[active="true"] {{ background:#fafafa; color:#0b0b0c; border-color:#fafafa; }}
QPushButton#charbtn[hasoffset="true"] {{ border-color:#e6be78; }}
QPushButton#charbtn[active="true"][hasoffset="true"] {{ border-color:#e6be78; }}
QPlainTextEdit#log {{ background:#0e0e10; border:1px solid rgba(250,250,250,0.09);
                     border-radius:{f(10)}; font-family:"{MONO}"; font-size:{f(12)};
                     color:#96969d; padding:{f(8)}px {f(10)}px; }}
QPlainTextEdit#g3 {{ background: transparent; border: none; font-family:"{MONO}";
                    font-size:{f(12)}; color:#c8c8cd; }}
QCheckBox {{ color:#c8c8cd; font-size:{f(13)}; spacing:{f(9)}px; }}
QCheckBox::indicator {{ width:{f(15)}px; height:{f(15)}px; border-radius:{f(4)}px;
                       border:1px solid rgba(250,250,250,0.2); background: transparent; }}
QCheckBox::indicator:checked {{ background:#fafafa; border-color:#fafafa; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ width: 10px; background: transparent; }}
QScrollBar::handle:vertical {{ background: #2a2a30; border-radius: 5px; min-height: 24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QFrame#menupanel {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1b1b20, stop:1 #131316);
                   border: 1px solid rgba(250,250,250,0.16); border-radius: {f(18)}; }}
QFrame#anchorRow {{ background: #16161b; border: 1px solid rgba(250,250,250,0.09);
                   border-radius: {f(10)}; }}
QPushButton#arrowbtn {{ padding: 0; font-size: {f(15)}; color: #c8c8cd; }}
QLabel#menutitle {{ font-size:{f(19)}; }}
QLabel#menuhint {{ font-size:{f(12)}; color:#96969d; }}
QLabel#previewchar {{ font-family:"{MONO}"; font-size:{f(30)}; color:#fafafa; }}
QLabel#previewdelta {{ font-family:"{MONO}"; font-size:{f(11)}; color:#96969d; }}
QLabel#charTitle {{ font-family:"{MONO}"; font-size:{f(11)}; color:#96969d; }}
QSpinBox#off {{ background:#101012; color:#fafafa; border:1px solid rgba(250,250,250,0.09);
               border-radius:{f(8)}; font-family:"{MONO}"; font-size:{f(13)};
               padding: 0 {f(4)}px; }}
QSlider::groove:horizontal {{ height: 4px; background: #222225; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -5px 0;
                             border-radius: 7px; background: #fafafa; }}
QSlider::sub-page:horizontal {{ background: #9a9a9f; border-radius: 2px; }}
""").replace("pxpx", "px")


# ============================================================ 小部件

class RootWidget(QWidget):
    """窗口背景：竖向渐变 + 顶部微光。"""

    def paintEvent(self, ev):
        p = QPainter(self)
        w, h = self.width(), self.height()
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0.0, QColor(15, 15, 17))
        g.setColorAt(1.0, QColor(11, 11, 12))
        p.fillRect(self.rect(), g)
        g2 = QLinearGradient(0, 0, 0, min(h, 200))
        g2.setColorAt(0.0, QColor(24, 24, 28, 255))
        g2.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(QRect(0, 0, w, min(h, 200)), g2)


class MiniBar(QWidget):
    """进度条（细条 + 圆角，填充白色）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._v = 0
        self.setFixedHeight(8)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def setValue(self, v: int):
        self._v = max(0, min(100, int(v)))
        self.update()

    def value(self):
        return self._v

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect()
        h = 6
        y = (r.height() - h) / 2.0
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(34, 34, 37))
        p.drawRoundedRect(QRectF(0, y, r.width(), h), 3, 3)
        fw = r.width() * self._v / 100.0
        if fw > 0.5:
            p.setBrush(QColor(250, 250, 250))
            p.drawRoundedRect(QRectF(0, y, max(4.0, fw), h), 3, 3)


class Dot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(9, 9)
        self.color = QColor(120, 220, 160)

    def set_color(self, c: QColor):
        self.color = c
        self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self.color)
        p.drawEllipse(QRectF(1, 1, 7, 7))


class CheckIndicator(QWidget):
    """自绘复选框方框（16px 圆角方框 + 白色对勾），避免 QSS indicator 在部分平台被画成圆形。"""

    def __init__(self, size=16, parent=None):
        super().__init__(parent)
        self._size = max(1, int(size))
        self._on = False
        self.setFixedSize(self._size, self._size)

    def set_on(self, on: bool):
        self._on = bool(on)
        self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = float(self._size)
        r = s * 0.25
        if self._on:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(250, 250, 250))
            p.drawRoundedRect(QRectF(0, 0, s, s), r, r)
            pen = QPen(QColor(11, 11, 12), max(1.4, s * 0.12))
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(s * 0.26, s * 0.52), QPointF(s * 0.43, s * 0.69))
            p.drawLine(QPointF(s * 0.43, s * 0.69), QPointF(s * 0.75, s * 0.31))
        else:
            p.setPen(QPen(QColor(250, 250, 250, 70), 1.0))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(0.5, 0.5, s - 1, s - 1), r, r)


class CheckBox(QWidget):
    """带文字的自绘复选框（整行可点）。"""

    toggled = Signal(bool)

    def __init__(self, text: str, S: float = 1.0, parent=None):
        super().__init__(parent)
        self._on = False
        self.setCursor(Qt.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(max(4, int(round(9 * S))))
        self.ind = CheckIndicator(size=max(10, int(round(16 * S))))
        self.lb = QLabel(text)
        self.lb.setObjectName("chktext")
        self.lb.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay.addWidget(self.ind)
        lay.addWidget(self.lb, 1)

    def isChecked(self) -> bool:
        return self._on

    def setChecked(self, on: bool):
        self._on = bool(on)
        self.ind.set_on(self._on)

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self._on = not self._on
            self.ind.set_on(self._on)
            self.toggled.emit(self._on)
        super().mouseReleaseEvent(ev)


class GlyphPreview(QWidget):
    """实时预览：白纸 + 稿线 + 虚线格 + 当前字符字形，上下左右还放 4 个别的字做参照。

    偏移量 (x, y) 直接作用在当前字上，参照字不动，所以一眼能看出偏了多少。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pix: QPixmap | None = None
        self._ch = "—"
        self._x = 0
        self._y = 0
        self._nb: dict = {}
        self.setMinimumHeight(140)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_char(self, ch: str, pix: QPixmap | None):
        self._ch = ch
        self._pix = pix
        self.update()

    def set_neighbors(self, nb: dict | None):
        """周围参照字：{"up": QPixmap, "down": …, "left": …, "right": …}。"""
        self._nb = dict(nb or {})
        self.update()

    def set_offset(self, x: int, y: int):
        self._x, self._y = int(x), int(y)
        self.update()

    def delta(self) -> tuple[int, int]:
        return self._x, self._y

    @staticmethod
    def _draw_pix(p: QPainter, pix: QPixmap | None, cx: float, cy: float, h: float, opacity: float):
        if pix is None or pix.isNull() or pix.height() <= 0:
            return
        sc = h / float(pix.height())
        w = pix.width() * sc
        p.save()
        p.setOpacity(opacity)
        p.drawPixmap(QRectF(cx - w / 2.0, cy - h / 2.0, w, h), pix, QRectF(pix.rect()))
        p.restore()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = self.rect()
        # 白纸
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(247, 245, 239))
        p.drawRoundedRect(QRectF(r).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        # 稿线
        p.setPen(QPen(QColor(120, 120, 130, 36), 1))
        y = 28.0
        while y < r.height():
            p.drawLine(QPointF(0, y), QPointF(r.width(), y))
            y += 28.0
        # 虚线格
        cw, chh = 96.0, 104.0
        cx, cy = r.width() / 2.0, r.height() / 2.0
        pen = QPen(QColor(80, 80, 95, 90), 1)
        pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(cx - cw / 2, cy - chh / 2, cw, chh), 6, 6)
        # 基线
        p.setPen(QPen(QColor(230, 120, 120, 90), 1))
        p.drawLine(QPointF(0, cy + chh / 2 - 8), QPointF(r.width(), cy + chh / 2 - 8))

        # 周围的参照字（上/下/左/右各一个，淡一点、小一号，不跟着偏移动）
        nb_h = 50.0
        self._draw_pix(p, self._nb.get("left"), cx - 80.0, cy, nb_h, 0.42)
        self._draw_pix(p, self._nb.get("right"), cx + 80.0, cy, nb_h, 0.42)
        self._draw_pix(p, self._nb.get("up"), cx, cy - 66.0, nb_h, 0.42)
        self._draw_pix(p, self._nb.get("down"), cx, cy + 66.0, nb_h, 0.42)

        # 当前字：按 (x, y) 偏移（像素是 400 DPI 基准，这里按预览里字的缩放比等比缩）
        if self._pix is not None and not self._pix.isNull() and self._pix.height() > 0:
            target_h = 82.0
            sc = target_h / float(self._pix.height())
            gw, ghh = self._pix.width() * sc, self._pix.height() * sc
            self._draw_pix(p, self._pix, cx + self._x * sc, cy + self._y * sc, target_h, 1.0)


# ============================================================ 偏移菜单（弹出式）

class OffsetDialog(QDialog):
    """弹出式「字符偏移」菜单：字符列表 + 左右/上下（输入框 + 居中滑块）+ 实时预览。"""

    def __init__(self, parent, anim_enabled=True):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self.anim_enabled = anim_enabled
        self._chars = backend.scan_glyph_chars()
        self._offsets = self._load_offsets()
        self._cur = None
        self._pix_cache = {}
        self._pix_warned = False
        self._anim: effects.SpringDriver | None = None
        self._closing = False
        self._saving = QTimer(self)
        self._saving.setSingleShot(True)
        self._saving.setInterval(160)
        self._saving.timeout.connect(self._save_offsets)

        self._build()
        self._fill_chars()
        if self._chars:
            self._select(self._chars[0]["ch"])

    # ---------- 持久化
    @staticmethod
    def _norm_entry(o) -> dict:
        """把旧格式 {up,down,left,right} 归一到 {x, y}（x 正=右，y 正=下）。"""
        if not isinstance(o, dict):
            return {"x": 0, "y": 0}
        try:
            if "x" in o or "y" in o:
                return {"x": int(round(float(o.get("x", 0) or 0))),
                        "y": int(round(float(o.get("y", 0) or 0)))}
            x = int(round(float(o.get("right", 0) or 0))) - int(round(float(o.get("left", 0) or 0)))
            y = int(round(float(o.get("down", 0) or 0))) - int(round(float(o.get("up", 0) or 0)))
            return {"x": x, "y": y}
        except (TypeError, ValueError):
            return {"x": 0, "y": 0}

    def _load_offsets(self) -> dict:
        try:
            with open(backend.glyph_offsets_path(), encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            return {}
        out = {}
        if isinstance(d, dict):
            for ch, o in d.items():
                n = self._norm_entry(o)
                if n["x"] or n["y"]:
                    out[ch] = n
        return out

    def _save_offsets(self) -> None:
        try:
            with open(backend.glyph_offsets_path(), "w", encoding="utf-8") as f:
                json.dump(self._offsets, f, ensure_ascii=False)
                f.write("\n")
        except Exception:
            pass

    # ---------- 布局
    def _build(self):
        S = self._S = float(getattr(self.parent(), "zoom", 1.0) or 1.0)

        def px(v):
            return int(round(v * S))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.panel = QFrame()
        self.panel.setObjectName("menupanel")
        outer.addWidget(self.panel)

        panel_w = px(780)
        panel_h = px(486)
        self.resize(panel_w, panel_h)
        self.setMinimumSize(int(panel_w * 0.8), int(panel_h * 0.8))

        lay = QVBoxLayout(self.panel)
        lay.setContentsMargins(px(22), px(20), px(22), px(18))
        lay.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(px(12))
        tcol = QVBoxLayout()
        tcol.setSpacing(px(6))
        title = QLabel("字符偏移")
        title.setObjectName("menutitle")
        hint = QLabel("每个字符的偏移量：滑块居中 = 0，左右（负=左，正=右）、上下（负=上，正=下），单位像素（400 DPI 基准）。改动实时生效并自动保存。")
        hint.setObjectName("menuhint")
        hint.setWordWrap(True)
        tcol.addWidget(title)
        tcol.addWidget(hint)
        head.addLayout(tcol, 1)
        self.btnClose = QPushButton("×")
        self.btnClose.setObjectName("closebtn")
        self.btnClose.setFixedSize(px(34), px(34))
        self.btnClose.setProperty("ghost", True)
        self.btnClose.clicked.connect(self.close_animated)
        head.addWidget(self.btnClose, 0, Qt.AlignTop)
        lay.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(px(18))
        body.setContentsMargins(0, px(16), 0, 0)
        lay.addLayout(body, 1)

        # 左：字符列表
        left = QVBoxLayout()
        left.setSpacing(px(8))
        ctitle = QLabel("字符")
        ctitle.setObjectName("charTitle")
        left.addWidget(ctitle)
        self.charScroll = QScrollArea()
        self.charScroll.setWidgetResizable(True)
        self.charScroll.setFixedWidth(px(208))
        self.charScroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.charHost = QWidget()
        self.charGrid = QGridLayout(self.charHost)
        self.charGrid.setContentsMargins(0, 0, px(4), 0)
        self.charGrid.setSpacing(px(6))
        self.charGrid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.charScroll.setWidget(self.charHost)
        left.addWidget(self.charScroll, 1)
        body.addLayout(left, 0)

        # 右：预览 + 四行偏移
        right = QVBoxLayout()
        right.setSpacing(px(10))

        self.preview = GlyphPreview()
        right.addWidget(self.preview, 1)

        self.spin = {}
        self.slider = {}
        rows = [("x", "左右"), ("y", "上下")]
        grid = QGridLayout()
        grid.setHorizontalSpacing(px(10))
        grid.setVerticalSpacing(px(8))
        for i, (key, text) in enumerate(rows):
            lb = QLabel(text)
            lb.setFixedWidth(px(48))
            sp = QSpinBox()
            sp.setObjectName("off")
            sp.setRange(-80, 80)
            sp.setSingleStep(1)
            sp.setFixedWidth(px(62))
            sp.setFixedHeight(px(32))
            sp.setButtonSymbols(QSpinBox.NoButtons)
            sl = QSlider(Qt.Horizontal)
            sl.setRange(-80, 80)
            sl.setSingleStep(1)
            sl.setValue(0)
            sl.setFixedHeight(px(24))
            unit = QLabel("px")
            unit.setFixedWidth(px(22))
            unit.setStyleSheet("font-family:'%s';font-size:%dpx;color:#96969d;" % (MONO, px(11)))
            grid.addWidget(lb, i, 0)
            grid.addWidget(sp, i, 1)
            grid.addWidget(sl, i, 2)
            grid.addWidget(unit, i, 3)
            self.spin[key] = sp
            self.slider[key] = sl
            sp.valueChanged.connect(lambda v, k=key: self._on_spin(k, v))
            sl.valueChanged.connect(lambda v, k=key: self._on_slider(k, v))
        right.addLayout(grid)

        actions = QHBoxLayout()
        actions.addStretch(1)
        self.btnZero = QPushButton("此字符归零")
        self.btnZero.clicked.connect(self._zero_char)
        self.btnDone = QPushButton("完成")
        self.btnDone.setProperty("primary", True)
        self.btnDone.clicked.connect(self.close_animated)
        actions.addWidget(self.btnZero)
        actions.addWidget(self.btnDone)
        right.addLayout(actions)

        body.addLayout(right, 1)

    def _fill_chars(self):
        while self.charGrid.count():
            it = self.charGrid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._char_btns = {}
        cols = 5
        for i, c in enumerate(self._chars):
            ch = c["ch"]
            b = QPushButton(ch)
            b.setObjectName("charbtn")
            b.setFixedSize(32, 32)
            b.setProperty("active", False)
            b.setProperty("hasoffset", False)
            b.clicked.connect(lambda _=False, c=ch: self._select(c))
            self.charGrid.addWidget(b, i // cols, i % cols)
            self._char_btns[ch] = b
        for ch, b in self._char_btns.items():
            self._mark_char(ch)

    def _mark_char(self, ch):
        b = self._char_btns.get(ch)
        if not b:
            return
        o = self._offsets.get(ch) or {}
        has = bool(int(o.get("x", 0) or 0) or int(o.get("y", 0) or 0))
        b.setProperty("hasoffset", bool(has))
        b.style().unpolish(b)
        b.style().polish(b)

    def _neighbor_pixmaps(self, ch: str) -> dict:
        """给预览找上下左右 4 个别的字的字形（不偏，只做参照）。"""
        out = {}
        others = [c for c in self._chars if c["ch"] != ch]
        if not others:
            return out
        for i, d in enumerate(("left", "right", "up", "down")):
            c = others[(i * 7 + 3) % len(others)]
            pix = self._pix_cache.get(c["ch"])
            if pix is None:
                pix = QPixmap(c["images"][0]) if c["images"] else QPixmap()
                self._pix_cache[c["ch"]] = pix
            out[d] = pix
        return out

    def _select(self, ch):
        if self._cur == ch:
            return
        if self._cur and self._cur in self._char_btns:
            b = self._char_btns[self._cur]
            b.setProperty("active", False)
            b.style().unpolish(b)
            b.style().polish(b)
        self._cur = ch
        if ch in self._char_btns:
            b = self._char_btns[ch]
            b.setProperty("active", True)
            b.style().unpolish(b)
            b.style().polish(b)
        # 预览字形（该字符字形库第一张单字 PNG）
        pix = self._pix_cache.get(ch)
        if pix is None:
            entry = next((c for c in self._chars if c["ch"] == ch), None)
            if entry and entry["images"]:
                pix = QPixmap(entry["images"][0])
            self._pix_cache[ch] = pix
        self.preview.set_char(ch, pix)
        self.preview.set_neighbors(self._neighbor_pixmaps(ch))
        o = self._offsets.get(ch) or {}
        for k in ("x", "y"):
            v = int(o.get(k, 0) or 0)
            for w in (self.spin[k], self.slider[k]):
                w.blockSignals(True)
                w.setValue(max(-80, min(80, v)))
                w.blockSignals(False)
        self._update_preview()

    def _on_spin(self, key, v):
        sl = self.slider[key]
        sl.blockSignals(True)
        sl.setValue(v)
        sl.blockSignals(False)
        self._set_offset(key, v)

    def _on_slider(self, key, v):
        sp = self.spin[key]
        sp.blockSignals(True)
        sp.setValue(v)
        sp.blockSignals(False)
        self._set_offset(key, v)

    def _set_offset(self, key, v):
        if not self._cur:
            return
        o = self._offsets.setdefault(self._cur, {"x": 0, "y": 0})
        o.setdefault("x", 0)
        o.setdefault("y", 0)
        o[key] = int(v)
        if int(o.get("x", 0) or 0) == 0 and int(o.get("y", 0) or 0) == 0:
            self._offsets.pop(self._cur, None)
        self._mark_char(self._cur)
        self._update_preview()
        self._saving.start()

    def _zero_char(self):
        if not self._cur:
            return
        self._offsets.pop(self._cur, None)
        for k in ("x", "y"):
            for w in (self.spin[k], self.slider[k]):
                w.blockSignals(True)
                w.setValue(0)
                w.blockSignals(False)
        self._mark_char(self._cur)
        self._update_preview()
        self._saving.start()

    def _update_preview(self):
        if not self._cur:
            return
        o = self._offsets.get(self._cur) or {}
        self.preview.set_offset(int(o.get("x", 0) or 0), int(o.get("y", 0) or 0))

    def offsets(self) -> dict:
        return self._offsets

    # ---------- 回弹开关
    def open_animated(self):
        """在父窗口中心弹出：从 92% 弹簧放大到 100% + 淡入。"""
        par = self.parent()
        if par is not None:
            g = par.window().geometry()
            self.move(g.center().x() - self.width() // 2, g.center().y() - self.height() // 2)
        self.setWindowOpacity(0.0)
        self.show()
        if not self.anim_enabled or effects.reduced_motion():
            self.setWindowOpacity(1.0)
            return
        full = QRect(self.geometry())
        cx, cy = full.center().x(), full.center().y()
        base_w, base_h = full.width(), full.height()

        def frame(t):
            x = effects.spring_value(t)
            w = int(base_w * (0.92 + 0.08 * x))
            h = int(base_h * (0.92 + 0.08 * x))
            self.setGeometry(cx - w // 2, cy - h // 2, w, h)
            self.setWindowOpacity(max(0.0, min(1.0, x / 0.55)))

        self._anim = effects.SpringDriver(self, 600, frame,
                                          lambda: (self.setGeometry(full), self.setWindowOpacity(1.0)))
        self._anim.start()

    def close_animated(self):
        if self._closing:
            return
        self._closing = True
        self._save_offsets()
        if not self.anim_enabled or effects.reduced_motion():
            self.accept()
            return
        full = QRect(self.geometry())
        cx, cy = full.center().x(), full.center().y()
        base_w, base_h = full.width(), full.height()

        def frame(t):
            e = t * t
            w = int(base_w * (1.0 - 0.07 * e))
            h = int(base_h * (1.0 - 0.07 * e))
            self.setGeometry(cx - w // 2, cy - h // 2, w, h)
            self.setWindowOpacity(max(0.0, 1.0 - e))

        self._anim = effects.SpringDriver(self, 200, frame, self.accept)
        self._anim.start()

    def reject(self):
        if self._closing:
            super().reject()
            return
        self.close_animated()


# ============================================================ 答题位置顺序（弹出式）

ANCHOR_ITEMS = [
    ("answer_area", "答题区", "试卷上标出的答题区（「答题区」等文字旁的框，或本块里的空方框）"),
    ("brackets", "括号", "题干里的空括号（ ）"),
    ("underline", "横线", "____ 或下划线的位置"),
    ("after_number", "题号后", "题号右边（形如「41. B」，兜底；不写题号前）"),
]


class AnchorDialog(QDialog):
    """弹出式「答题位置顺序」菜单：↑↓ 调整「答题区 / 括号 / 横线 / 题号前」的优先级。"""

    def __init__(self, parent, anim_enabled=True):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self.anim_enabled = anim_enabled
        self._anim = None
        self._closing = False
        par = parent
        cur = (getattr(par, "conf", {}) or {}).get("anchorPriority") if par is not None else None
        self._order = self._norm(cur)
        self._S = float(getattr(par, "zoom", 1.0) or 1.0) if par is not None else 1.0
        self._build()
        self._render_rows()

    @staticmethod
    def _norm(order) -> list:
        keys = [k for k, _, _ in ANCHOR_ITEMS]
        alias = {"number_before": "after_number"}
        out = []
        if isinstance(order, list):
            for x in order:
                x = alias.get(x, x)
                if x in keys and x not in out:
                    out.append(x)
        for k in keys:
            if k not in out:
                out.append(k)
        return out

    def _build(self):
        S = self._S

        def px(v):
            return int(round(v * S))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.panel = QFrame()
        self.panel.setObjectName("menupanel")
        outer.addWidget(self.panel)
        self.resize(px(560), px(380))
        self.setMinimumSize(int(px(560) * 0.8), int(px(380) * 0.8))

        lay = QVBoxLayout(self.panel)
        lay.setContentsMargins(px(22), px(20), px(22), px(18))
        lay.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(px(12))
        tcol = QVBoxLayout()
        tcol.setSpacing(px(6))
        title = QLabel("答题位置顺序")
        title.setObjectName("menutitle")
        hint = QLabel("每道题的答题位置由模型按【行,列】坐标自己决定；这里设的是模型没给坐标、坐标无效或标「位置待确认」时的兜底顺序（兜底为题号后，不写题号前）。用 ↑ ↓ 调整顺序。")
        hint.setObjectName("menuhint")
        hint.setWordWrap(True)
        tcol.addWidget(title)
        tcol.addWidget(hint)
        head.addLayout(tcol, 1)
        self.btnClose = QPushButton("×")
        self.btnClose.setObjectName("closebtn")
        self.btnClose.setFixedSize(px(34), px(34))
        self.btnClose.setProperty("ghost", True)
        self.btnClose.clicked.connect(self.close_animated)
        head.addWidget(self.btnClose, 0, Qt.AlignTop)
        lay.addLayout(head)

        self.rows_host = QWidget()
        self.rows_lay = QVBoxLayout(self.rows_host)
        self.rows_lay.setContentsMargins(0, px(14), 0, 0)
        self.rows_lay.setSpacing(px(8))
        lay.addWidget(self.rows_host, 1)

        actions = QHBoxLayout()
        actions.addStretch(1)
        self.btnDone = QPushButton("完成")
        self.btnDone.setProperty("primary", True)
        self.btnDone.clicked.connect(self.close_animated)
        actions.addWidget(self.btnDone)
        lay.addLayout(actions)

    def _render_rows(self):
        while self.rows_lay.count():
            it = self.rows_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        sf = self._S

        def S(v):
            return int(round(v * sf))

        info = {k: (t, d) for k, t, d in ANCHOR_ITEMS}
        self._row_widgets = []
        for i, key in enumerate(self._order):
            row = QFrame()
            row.setObjectName("anchorRow")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(S(12), S(8), S(10), S(8))
            rl.setSpacing(S(10))
            num = QLabel("%d" % (i + 1))
            num.setObjectName("idx")
            num.setFixedWidth(S(14))
            t, d = info[key]
            tl = QLabel(t)
            tl.setStyleSheet("font-size:%dpx;color:#fafafa;" % S(15))
            tl.setFixedWidth(S(66))
            dl = QLabel(d)
            dl.setObjectName("hintinline")
            dl.setWordWrap(True)
            up = QPushButton("↑")
            up.setProperty("ghost", True)
            up.setObjectName("arrowbtn")
            up.setFixedSize(S(30), S(30))
            up.setEnabled(i > 0)
            up.clicked.connect(lambda _=False, idx=i: self._move(idx, -1))
            dn = QPushButton("↓")
            dn.setProperty("ghost", True)
            dn.setObjectName("arrowbtn")
            dn.setFixedSize(S(30), S(30))
            dn.setEnabled(i < len(self._order) - 1)
            dn.clicked.connect(lambda _=False, idx=i: self._move(idx, 1))
            rl.addWidget(num)
            rl.addWidget(tl)
            rl.addWidget(dl, 1)
            rl.addWidget(up)
            rl.addWidget(dn)
            self.rows_lay.addWidget(row)
            self._row_widgets.append(row)
        self.rows_lay.addStretch(1)

    def _move(self, i, delta):
        j = i + delta
        if not (0 <= j < len(self._order)):
            return
        self._order[i], self._order[j] = self._order[j], self._order[i]
        self._render_rows()
        par = self.parent()
        if par is not None and hasattr(par, "_save_conf"):
            par._save_conf(anchorPriority=list(self._order))

    def order(self) -> list:
        return list(self._order)

    def open_animated(self):
        par = self.parent()
        if par is not None:
            g = par.window().geometry()
            self.move(g.center().x() - self.width() // 2, g.center().y() - self.height() // 2)
        self.setWindowOpacity(0.0)
        self.show()
        if not self.anim_enabled or effects.reduced_motion():
            self.setWindowOpacity(1.0)
            return
        full = QRect(self.geometry())
        cx, cy = full.center().x(), full.center().y()
        bw, bh = full.width(), full.height()

        def frame(t):
            x = effects.spring_value(t)
            w = int(bw * (0.92 + 0.08 * x))
            h = int(bh * (0.92 + 0.08 * x))
            self.setGeometry(cx - w // 2, cy - h // 2, w, h)
            self.setWindowOpacity(max(0.0, min(1.0, x / 0.55)))

        self._anim = effects.SpringDriver(self, 600, frame,
                                          lambda: (self.setGeometry(full), self.setWindowOpacity(1.0)))
        self._anim.start()

    def close_animated(self):
        if self._closing:
            return
        self._closing = True
        if not self.anim_enabled or effects.reduced_motion():
            self.accept()
            return
        full = QRect(self.geometry())
        cx, cy = full.center().x(), full.center().y()
        bw, bh = full.width(), full.height()

        def frame(t):
            e = t * t
            w = int(bw * (1.0 - 0.07 * e))
            h = int(bh * (1.0 - 0.07 * e))
            self.setGeometry(cx - w // 2, cy - h // 2, w, h)
            self.setWindowOpacity(max(0.0, 1.0 - e))

        self._anim = effects.SpringDriver(self, 200, frame, self.accept)
        self._anim.start()

    def reject(self):
        if self._closing:
            super().reject()
            return
        self.close_animated()


# ============================================================ 主窗口

class AppWindow(QMainWindow):
    def __init__(self, opts: dict):
        super().__init__()
        self.opts = opts
        self.setWindowTitle("Free Homework · 作业自动作答")
        self.setMinimumSize(748, 666)

        self.conf = backend.load_gui_config()
        self.zoom = float(opts.get("zoom") or self.conf.get("zoom") or 1.0)
        if self.zoom not in ZOOMS:
            self.zoom = 1.0
        self.anim_enabled = not opts.get("no_anim", False)

        self.run_proc: QProcess | None = None
        self.glyph_proc: QProcess | None = None
        self.run_buf = ""
        self.glyph_buf = ""
        self.running = False
        self.killed = False
        self.glyph_busy = False
        self.log_lines: list[tuple[str, str]] = []
        self.summary = backend.parse_glyph_summary()
        self.glyph_chars = backend.scan_glyph_chars()
        self.gsrc: list[str] = []
        self.last_run_dir = ""
        self.step_text = "等待开始"
        self.step = 0
        self.pct = 0
        self.status = "就绪"
        self.status_bad = False
        self._confetti_overlays: list[effects.ConfettiOverlay] = []

        self._initialized = False
        self._build_ui()
        self._load_fields()
        self._apply_zoom_label()
        # 窗口大小：默认按缩放比例从设计尺寸 1180x800 放大
        size = opts.get("size")
        if size:
            w, h = size
        else:
            w, h = int(round(1180 * self.zoom)), int(round(800 * self.zoom))
        self.resize(w, h)

    # ---------------------------------------------------------- 尺寸助手
    def S(self, v):
        return int(round(v * self.zoom))

    # ---------------------------------------------------------- 建界面
    def _build_ui(self):
        app = QApplication.instance()
        app.setStyleSheet(make_qss(self.zoom))

        # 换缩放重建时：先摘掉旧的中心控件并删掉，否则它会留在窗口里和新界面叠在一起
        old = self.centralWidget()
        if old is not None:
            self.takeCentralWidget()
            old.setParent(None)
            old.deleteLater()
        self._confetti_overlays = []

        self.root = RootWidget()
        self.root.setObjectName("root")
        self.setCentralWidget(self.root)
        root_lay = QVBoxLayout(self.root)
        root_lay.setContentsMargins(self.S(28), self.S(28), self.S(28), self.S(28))
        root_lay.setSpacing(0)

        self.stack = QStackedWidget()
        root_lay.addWidget(self.stack)

        self.page_main_inner = self._build_main_page()
        self.page_glyph_inner = self._build_glyph_page()
        self.fx_main = effects.FxPage(self.page_main_inner)
        self.fx_glyph = effects.FxPage(self.page_glyph_inner)
        self.stack.addWidget(self.fx_main)
        self.stack.addWidget(self.fx_glyph)
        self.stack.setCurrentIndex(0)

        # 放大后窗口最小尺寸跟着放大，否则版式会被挤到重叠
        self.setMinimumSize(self.S(748), self.S(666))
        QTimer.singleShot(0, self._place_eye)
        # 彩纸层（盖在整个界面上）
        self._sync_overlay()

    def _sync_overlay(self):
        for o in self._confetti_overlays:
            if o.parent() is self.root:
                o.setGeometry(self.root.rect())

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if hasattr(self, "root"):
            self._sync_overlay()
        self._place_eye()

    def _place_eye(self):
        """「显示」按钮叠在 API KEY 输入框的右端里面（同原界面）。"""
        if not hasattr(self, "btn_eye") or not hasattr(self, "ed_key"):
            return
        S = self.S
        try:
            self.btn_eye.move(self.ed_key.width() - S(46) - S(2), (self.ed_key.height() - S(34)) // 2)
            self.btn_eye.raise_()
        except RuntimeError:
            pass

    def eventFilter(self, obj, ev):
        if hasattr(self, "ed_key") and obj is self.ed_key and ev.type() == QEvent.Resize:
            self._place_eye()
        return super().eventFilter(obj, ev)

    # ---------- 主页面
    def _build_main_page(self):
        S = self.S
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # 页眉
        head = QHBoxLayout()
        head.setSpacing(S(18))
        hleft = QVBoxLayout()
        hleft.setSpacing(0)
        self.lb_eyebrow = QLabel("FREE HOMEWORK · WINDOWS GUI")
        self.lb_eyebrow.setObjectName("eyebrow")
        self.lb_eyebrow.setFont(self._spaced_font(MONO, S(12), 1.6))
        self.lb_h1 = QLabel("作业自动作答")
        self.lb_h1.setObjectName("h1")
        self.lb_sub = QLabel("选一份有文本层的 PDF，脚本贴手写答案；模型只在写答案时调用一次。")
        self.lb_sub.setObjectName("sub")
        hleft.addWidget(self.lb_eyebrow)
        hleft.addSpacing(S(10))
        hleft.addWidget(self.lb_h1)
        hleft.addSpacing(S(6))
        hleft.addWidget(self.lb_sub)

        hright = QHBoxLayout()
        hright.setSpacing(S(10))
        self.btn_anchor_menu = QPushButton("答题位置…")
        self.btn_anchor_menu.setProperty("ghost", True)
        self.btn_anchor_menu.setFixedHeight(S(30))
        self.btn_anchor_menu.clicked.connect(self.open_anchor_menu)
        self.btn_offset_menu = QPushButton("字符偏移…")
        self.btn_offset_menu.setProperty("ghost", True)
        self.btn_offset_menu.setFixedHeight(S(30))
        self.btn_offset_menu.clicked.connect(self.open_offset_menu)
        self.btn_zoom = QPushButton("界面 100%% · %s" % VERSION)
        self.btn_zoom.setObjectName("chip")
        self.btn_zoom.setFixedHeight(S(30))
        self.btn_zoom.setCursor(Qt.PointingHandCursor)
        self.btn_zoom.clicked.connect(self.cycle_zoom)
        hright.addWidget(self.btn_anchor_menu)
        hright.addWidget(self.btn_offset_menu)
        hright.addWidget(self.btn_zoom)
        head.addLayout(hleft, 1)
        head.addLayout(hright, 0)
        lay.addLayout(head)

        # 两栏
        body = QHBoxLayout()
        body.setContentsMargins(0, S(22), 0, 0)
        body.setSpacing(S(20))
        left_col = QVBoxLayout()
        left_col.setSpacing(S(20))
        right_col = QVBoxLayout()
        right_col.setSpacing(S(20))

        left_col.addWidget(self._build_card_input())
        left_col.addWidget(self._build_card_progress(), 1)
        right_col.addWidget(self._build_card_api())
        right_col.addWidget(self._build_card_run(), 1)

        rw = QWidget()
        rw.setFixedWidth(S(360))
        rw.setLayout(right_col)
        right_col.setContentsMargins(0, 0, 0, 0)

        body.addLayout(left_col, 1)
        body.addWidget(rw, 0)
        lay.addLayout(body, 1)
        return page

    def _spaced_font(self, family, px, spacing):
        f = QFont(family)
        f.setPixelSize(px)
        f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
        return f

    def _card(self, idx, title, with_count=None):
        S = self.S
        fr = QFrame()
        fr.setObjectName("card")
        lay = QVBoxLayout(fr)
        lay.setContentsMargins(S(20), S(14), S(20), S(16))
        lay.setSpacing(0)
        head = QHBoxLayout()
        head.setSpacing(S(8))
        i = QLabel(idx)
        i.setObjectName("idx")
        t = QLabel(title)
        t.setObjectName("cardtitle")
        head.addWidget(i)
        head.addWidget(t)
        head.addStretch(1)
        if with_count is not None:
            head.addWidget(with_count)
        lay.addLayout(head)
        return fr, lay

    def _field_row(self, title, edit, btn=None):
        S = self.S
        box = QVBoxLayout()
        box.setContentsMargins(0, S(14), 0, 0)
        box.setSpacing(S(8))
        lb = QLabel(title)
        lb.setObjectName("lbl")
        box.addWidget(lb)
        line = QHBoxLayout()
        line.setSpacing(S(10))
        line.addWidget(edit, 1)
        if btn is not None:
            line.addWidget(btn, 0)
        box.addLayout(line)
        return box

    def _mk_edit(self, placeholder, password=False):
        S = self.S
        e = QLineEdit()
        e.setObjectName("input")
        e.setPlaceholderText(placeholder)
        e.setFixedHeight(S(38))
        e.setFont(QFont(SANS))
        if password:
            e.setEchoMode(QLineEdit.Password)
        return e

    def _mk_btn(self, text, primary=False, w=None, h=None):
        S = self.S
        b = QPushButton(text)
        if primary:
            b.setProperty("primary", True)
        if w:
            b.setFixedWidth(S(w))
        if h:
            b.setFixedHeight(S(h))
        b.setCursor(Qt.PointingHandCursor)
        return b

    def _build_card_input(self):
        S = self.S
        card, lay = self._card("01", "输入")
        self.ed_pdf = self._mk_edit("选择或拖入试卷 .pdf")
        self.btn_pick_pdf = self._mk_btn("选择…", w=82, h=38)
        self.btn_pick_pdf.clicked.connect(self.pick_pdf)
        lay.addLayout(self._field_row("试卷 PDF", self.ed_pdf, self.btn_pick_pdf))

        self.ed_out = self._mk_edit("输出根目录（默认：程序目录\\out）")
        self.btn_pick_out = self._mk_btn("更改…", w=82, h=38)
        self.btn_pick_out.clicked.connect(self.pick_out_dir)
        lay.addLayout(self._field_row("输出目录", self.ed_out, self.btn_pick_out))

        self.ed_seed = self._mk_edit("随机种子（留空 = 每次不同；填整数可复现）")
        lay.addLayout(self._field_row("随机种子 seed", self.ed_seed))
        return card

    def _build_card_progress(self):
        S = self.S
        self.lb_stepcount = QLabel("0 / %d" % TOTAL_STEPS)
        self.lb_stepcount.setObjectName("stepcount")
        card, lay = self._card("02", "进度与日志", self.lb_stepcount)

        st = QHBoxLayout()
        st.setSpacing(S(10))
        st.setContentsMargins(0, S(12), 0, 0)
        self.lb_steptext = QLabel(self.step_text)
        self.lb_steptext.setObjectName("steptext")
        self.loader = effects.MiLoader(size=S(22))
        self.loader.hide()
        st.addWidget(self.lb_steptext)
        st.addWidget(self.loader)
        st.addStretch(1)
        lay.addLayout(st)

        self.bar = MiniBar()
        lay.addSpacing(S(10))
        lay.addWidget(self.bar)

        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("log")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_view.setPlaceholderText("日志会显示在这里")
        self.log_view.setFrameShape(QFrame.NoFrame)
        lay.addSpacing(S(12))
        lay.addWidget(self.log_view, 1)
        return card

    def _build_card_api(self):
        S = self.S
        card, lay = self._card("03", "API 设置")
        self.ed_base = self._mk_edit("https://api.example.com/v1")
        lay.addLayout(self._field_row("服务地址 base_url", self.ed_base))
        self.ed_model = self._mk_edit("模型名，例如 gpt-4o-mini")
        lay.addLayout(self._field_row("模型 model", self.ed_model))

        self.ed_key = self._mk_edit("sk-...", password=True)
        self.ed_key.setTextMargins(0, 0, S(48), 0)
        self.btn_eye = QPushButton("显示")
        self.btn_eye.setObjectName("eye")
        self.btn_eye.setFixedSize(S(46), S(34))
        self.btn_eye.setCursor(Qt.PointingHandCursor)
        self.btn_eye.clicked.connect(self.toggle_key_visible)
        self.btn_eye.setParent(self.ed_key)
        self.ed_key.installEventFilter(self)
        lay.addLayout(self._field_row("API KEY", self.ed_key))
        QTimer.singleShot(0, self._place_eye)

        self.lb_keynote = QLabel("key 只存本机 %APPDATA%\\FreeHomework\\key.bin\n"
                                 "（DPAPI 加密）不编译进 exe、不写进仓库，\n"
                                 "也不进任何产物。")
        self.lb_keynote.setObjectName("keynote")
        lay.addSpacing(S(12))
        lay.addWidget(self.lb_keynote)
        return card

    def _build_card_run(self):
        S = self.S
        card, lay = self._card("04", "运行")
        col = QVBoxLayout()
        col.setContentsMargins(0, S(14), 0, 0)
        col.setSpacing(S(10))
        self.btn_start = self._mk_btn("开始处理", primary=True, h=44)
        self.btn_start.clicked.connect(self.start_run)
        self.btn_open = self._mk_btn("打开产物目录", h=38)
        self.btn_open.clicked.connect(self.open_out_dir)
        self.btn_stop = self._mk_btn("停止", h=34)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_run)
        self.btn_glyphs = self._mk_btn("手写体 / 字形素材…", h=34)
        self.btn_glyphs.clicked.connect(lambda: self.switch_page(1))
        for b in (self.btn_start, self.btn_open, self.btn_stop, self.btn_glyphs):
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            col.addWidget(b)
        lay.addLayout(col)

        self.chk_skip = CheckBox("跳过模型，复用 PDF 同目录的 answer.json", S=self.zoom)
        self.chk_skip.toggled.connect(self._on_skip_toggled)
        lay.addSpacing(S(12))
        lay.addWidget(self.chk_skip)

        st = QHBoxLayout()
        st.setSpacing(S(8))
        st.setContentsMargins(0, S(12), 0, 0)
        self.dot = Dot()
        self.lb_status = QLabel(self.status)
        self.lb_status.setObjectName("statustext")
        st.addWidget(self.dot)
        st.addWidget(self.lb_status)
        st.addStretch(1)
        lay.addLayout(st)
        lay.addStretch(1)
        return card

    # ---------- 字形页
    def _build_glyph_page(self):
        S = self.S
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(S(18))
        hleft = QVBoxLayout()
        hleft.setSpacing(0)
        e = QLabel("GLYPH SHEET · 手写体")
        e.setObjectName("eyebrow")
        e.setFont(self._spaced_font(MONO, S(12), 1.6))
        h = QLabel("手写体 / 字形素材")
        h.setObjectName("h1")
        sub = QLabel("文件名就是那个字（E.png / 7.png / 拆.png），不用加括号；逐块像素校验，不合格会列出。")
        sub.setObjectName("sub")
        hleft.addWidget(e)
        hleft.addSpacing(S(10))
        hleft.addWidget(h)
        hleft.addSpacing(S(6))
        hleft.addWidget(sub)
        self.btn_back = QPushButton("← 返回")
        self.btn_back.setProperty("ghost", True)
        self.btn_back.setFixedHeight(S(30))
        self.btn_back.clicked.connect(lambda: self.switch_page(0))
        head.addLayout(hleft, 1)
        head.addWidget(self.btn_back, 0, Qt.AlignTop)
        lay.addLayout(head)

        # G1
        card, cl = self._card("G1", "素材与字母")
        self.lb_gsrc = QLabel("还没有选素材图（透明底 PNG；文件名就是那个字，如 E.png / 拆.png）")
        self.lb_gsrc.setObjectName("gsrcbox")
        self.lb_gsrc.setWordWrap(True)
        self.lb_gsrc.setMinimumHeight(S(38))
        self.lb_gsrc.setMaximumHeight(S(76))
        cl.addSpacing(S(12))
        cl.addWidget(self.lb_gsrc)

        btns = QHBoxLayout()
        btns.setSpacing(S(12))
        self.btn_gpick = self._mk_btn("选择图片…", h=38)
        self.btn_gpick.clicked.connect(self.pick_glyph_images)
        self.btn_gcut = self._mk_btn("拆分并应用", primary=True, h=38)
        self.btn_gcut.clicked.connect(lambda: self.run_glyph_job(False))
        self.btn_grestore = self._mk_btn("恢复内置默认", h=38)
        self.btn_grestore.clicked.connect(lambda: self.run_glyph_job(True))
        self.btn_grefresh = self._mk_btn("刷新", h=38)
        self.btn_grefresh.clicked.connect(self.refresh_glyph_page)
        for b in (self.btn_gpick, self.btn_gcut, self.btn_grestore, self.btn_grefresh):
            btns.addWidget(b)
        btns.addStretch(1)
        cl.addSpacing(S(12))
        cl.addLayout(btns)

        crow = QHBoxLayout()
        crow.setSpacing(S(12))
        clb = QLabel("字符")
        clb.setObjectName("lbl")
        self.ed_gchar = self._mk_edit("留空就用文件名")
        self.ed_gchar.setFixedWidth(S(200))
        hint = QLabel("填了就用它，留空就用文件名")
        hint.setObjectName("hintinline")
        crow.addWidget(clb)
        crow.addWidget(self.ed_gchar)
        crow.addWidget(hint)
        crow.addStretch(1)
        cl.addSpacing(S(12))
        cl.addLayout(crow)
        lay.addSpacing(S(18))
        lay.addWidget(card)

        # G2 / G3
        cols = QHBoxLayout()
        cols.setSpacing(S(20))
        cols.setContentsMargins(0, S(18), 0, 0)

        c2, l2 = self._card("G2", "拆出的字形")
        self.lb_g2count = QLabel("")
        self.lb_g2count.setObjectName("stepcount")
        l2.setStretch(0, 0)
        # 把计数放到标题右侧
        head2 = l2.itemAt(0).layout() if l2.count() else None
        if head2 is not None:
            head2.addWidget(self.lb_g2count)
        self.g2_scroll = QScrollArea()
        self.g2_scroll.setWidgetResizable(True)
        self.g2_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.g2_host = QWidget()
        self.g2_grid = QGridLayout(self.g2_host)
        self.g2_grid.setContentsMargins(0, 0, S(4), 0)
        self.g2_grid.setSpacing(S(8))
        self.g2_grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.g2_scroll.setWidget(self.g2_host)
        l2.addSpacing(S(10))
        l2.addWidget(self.g2_scroll, 1)
        self.lb_g2empty = QLabel("拆完的字形会按字母排在这里（缩略图就是真正会被贴上去的 PNG）")
        self.lb_g2empty.setObjectName("hintinline")
        l2.addWidget(self.lb_g2empty)

        c3, l3 = self._card("G3", "剔除清单（源图坐标 + 原因）")
        self.g3_view = QPlainTextEdit()
        self.g3_view.setObjectName("g3")
        self.g3_view.setReadOnly(True)
        self.g3_view.setFrameShape(QFrame.NoFrame)
        l3.addSpacing(S(8))
        l3.addWidget(self.g3_view, 1)

        cols.addWidget(c2, 1)
        cols.addWidget(c3, 1)
        lay.addLayout(cols, 1)

        st = QHBoxLayout()
        st.setSpacing(S(8))
        st.setContentsMargins(0, S(12), 0, 0)
        self.g_dot = Dot()
        self.g_dot.set_color(QColor(106, 106, 114))
        self.lb_gstatus = QLabel("就绪")
        self.lb_gstatus.setObjectName("statustext")
        self.lb_gactive = QLabel("")
        self.lb_gactive.setObjectName("hintinline")
        st.addWidget(self.g_dot)
        st.addWidget(self.lb_gstatus)
        st.addStretch(1)
        st.addWidget(self.lb_gactive)
        lay.addLayout(st)
        return page

    # ---------------------------------------------------------- 字段载入/保存
    def _load_fields(self):
        c = self.conf
        self.ed_pdf.setText(c.get("pdf") or "")
        self.ed_out.setText(c.get("outDir") or backend.default_out_dir())
        self.ed_seed.setText(str(c.get("seed") or ""))
        self.ed_base.setText(c.get("base") or "")
        self.ed_model.setText(c.get("model") or "")
        self.chk_skip.blockSignals(True)
        self.chk_skip.setChecked(bool(c.get("skipLlm")))
        self.chk_skip.blockSignals(False)
        key = backend.load_key()
        if key:
            self.ed_key.setText(key)
        self._update_status(self.status, self.status_bad)
        self._render_glyph_page()

    def _save_conf(self, **partial):
        self.conf.update(partial)
        backend.save_gui_config(partial)

    def _on_skip_toggled(self, on):
        self._save_conf(skipLlm=bool(on))
        self._update_status("将复用 PDF 同目录的 answer.json，不调模型" if on else "就绪", False)

    def _apply_zoom_label(self):
        self.btn_zoom.setText("界面 %d%% · %s" % (int(round(self.zoom * 100)), VERSION))

    # ---------------------------------------------------------- 状态
    def _update_status(self, text, bad=False):
        self.status = text
        self.status_bad = bad
        if hasattr(self, "lb_status"):
            self.lb_status.setText(text)
            self.lb_status.setStyleSheet("color: %s;" % ("#f07878" if bad else "#96969d"))
        if hasattr(self, "dot"):
            if bad:
                self.dot.set_color(QColor(240, 120, 120))
            elif self.running:
                self.dot.set_color(QColor(240, 240, 240))
            else:
                self.dot.set_color(QColor(120, 220, 160)) if not bad else None

    def _set_step_text(self, t):
        self.step_text = t
        self.lb_steptext.setText(t)

    def _set_progress(self, pct):
        self.pct = max(0, min(100, int(pct)))
        self.bar.setValue(self.pct)

    # ---------------------------------------------------------- 缩放
    def cycle_zoom(self):
        if self.running or self.glyph_busy:
            return
        i = ZOOMS.index(self.zoom) if self.zoom in ZOOMS else 0
        nz = ZOOMS[(i + 1) % len(ZOOMS)]
        # 内容随缩放一起变大：窗口也跟着按比例放大，否则布局被挤在一起会重叠
        # 放不下就拒绝（同原 C++ 的做法）
        ratio = nz / self.zoom
        nw = int(round(self.width() * ratio))
        nh = int(round(self.height() * ratio))
        scr = self.screen().availableGeometry() if self.screen() is not None else None
        if scr is not None and (nw > scr.width() or nh > scr.height()):
            self._update_status("这块屏幕放不下更大的界面了（再大就超出屏幕），保持当前缩放", True)
            return
        cx = self.x() + self.width() // 2
        cy = self.y() + self.height() // 2
        self._rebuild_with_zoom(nz)
        if scr is not None:
            nw = max(nw, self.minimumWidth())
            nh = max(nh, self.minimumHeight())
            x = max(scr.left(), min(cx - nw // 2, scr.left() + scr.width() - nw))
            y = max(scr.top(), min(cy - nh // 2, scr.top() + scr.height() - nh))
            self.setGeometry(x, y, nw, nh)
        self._save_conf(zoom=nz)

    def _rebuild_with_zoom(self, nz):
        """换缩放：保住字段内容/日志/进度/当前页，重建整棵界面树。"""
        keep = {
            "pdf": self.ed_pdf.text(), "out": self.ed_out.text(), "seed": self.ed_seed.text(),
            "base": self.ed_base.text(), "model": self.ed_model.text(), "key": self.ed_key.text(),
            "skip": self.chk_skip.isChecked(),
            "gsrc": list(self.gsrc), "log": list(self.log_lines),
            "stepcount": self.lb_stepcount.text(), "steptext": self.step_text,
            "pct": self.pct, "status": self.status, "status_bad": self.status_bad,
            "gstatus": self.lb_gstatus.text(), "gactive": self.lb_gactive.text(),
            "gchar": self.ed_gchar.text(),
            "page": self.stack.currentIndex(),
        }
        self.zoom = nz
        self._build_ui()
        if keep.get("page") == 1:
            self._switch_now(1)
        self.ed_pdf.setText(keep["pdf"])
        self.ed_out.setText(keep["out"])
        self.ed_seed.setText(keep["seed"])
        self.ed_base.setText(keep["base"])
        self.ed_model.setText(keep["model"])
        self.ed_key.setText(keep["key"])
        self.chk_skip.blockSignals(True)
        self.chk_skip.setChecked(keep["skip"])
        self.chk_skip.blockSignals(False)
        self.ed_gchar.setText(keep["gchar"])
        self.gsrc = keep["gsrc"]
        self.log_lines = keep["log"]
        self._replay_log()
        self.lb_stepcount.setText(keep["stepcount"])
        self._set_step_text(keep["steptext"])
        self._set_progress(keep["pct"])
        self._update_status(keep["status"], keep["status_bad"])
        self.lb_gstatus.setText(keep["gstatus"])
        self.lb_gactive.setText(keep["gactive"])
        self._render_gsrc()
        self._render_glyph_page()
        self._apply_zoom_label()

    # ---------------------------------------------------------- 日志
    def _append_log(self, text, color=None):
        self.log_lines.append((text, color or ""))
        self._append_log_view(text, color)

    def _append_log_view(self, text, color=None):
        col = QColor(150, 150, 157)
        if color == "bad":
            col = QColor(240, 120, 120)
        elif color == "dim":
            col = QColor(130, 130, 138)
        elif color == "ok":
            col = QColor(120, 220, 160)
        cur = QTextCursor(self.log_view.document())
        cur.movePosition(QTextCursor.End)
        if not self.log_view.document().isEmpty():
            cur.insertText("\n")
        fmt = QTextCharFormat()
        fmt.setForeground(col)
        cur.insertText(text, fmt)
        self.log_view.verticalScrollBar().setValue(self.log_view.verticalScrollBar().maximum())

    def _replay_log(self):
        self.log_view.clear()
        for text, color in self.log_lines:
            self._append_log_view(text, color)

    # ---------------------------------------------------------- 页面切换（回弹动画）
    def switch_page(self, idx):
        if self.stack.currentIndex() == idx:
            return
        cur = self.stack.currentWidget()
        nxt = self.fx_glyph if idx == 1 else self.fx_main
        if not self.anim_enabled:
            self._switch_now(idx)
            return

        def after_out():
            self.stack.setCurrentIndex(idx)
            nxt.play_in(620)
            if idx == 1:
                self.refresh_glyph_page()

        cur.play_out(240, on_done=after_out)

    def _switch_now(self, idx):
        self.stack.setCurrentIndex(idx)
        (self.fx_glyph if idx == 1 else self.fx_main).show_now()
        if idx == 1:
            self.refresh_glyph_page()

    # ---------------------------------------------------------- 文件选择
    def pick_pdf(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择试卷 PDF", self.ed_pdf.text() or "",
                                              "PDF 文件 (*.pdf);;所有文件 (*)")
        if not path:
            return
        self.ed_pdf.setText(path)
        self._save_conf(pdf=path)
        self._update_status("已选择 PDF")

    def pick_out_dir(self):
        path = QFileDialog.getExistingDirectory(self, "选择输出根目录", self.ed_out.text() or backend.ROOT_DIR)
        if not path:
            return
        self.ed_out.setText(path)
        self._save_conf(outDir=path)
        self._update_status("输出目录已更新")

    def toggle_key_visible(self):
        if self.ed_key.echoMode() == QLineEdit.Password:
            self.ed_key.setEchoMode(QLineEdit.Normal)
            self.btn_eye.setText("隐藏")
        else:
            self.ed_key.setEchoMode(QLineEdit.Password)
            self.btn_eye.setText("显示")

    # ---------------------------------------------------------- 拖放 PDF
    def dragEnterEvent(self, ev: QDragEnterEvent):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev: QDropEvent):
        urls = ev.mimeData().urls()
        if not urls:
            return
        p = urls[0].toLocalFile()
        if not p.lower().endswith(".pdf"):
            self._update_status("只支持 .pdf", True)
            return
        self.ed_pdf.setText(p)
        self._save_conf(pdf=p)
        self._update_status("已拖入 PDF", True if False else False)

    # ---------------------------------------------------------- 主流程
    def start_run(self):
        if self.running:
            return
        pdf = self.ed_pdf.text().strip()
        if not pdf:
            self._update_status("先选一份 PDF", True)
            return
        if not os.path.isfile(pdf):
            self._update_status("这个 PDF 不存在", True)
            return
        skip = self.chk_skip.isChecked()
        base = self.ed_base.text().strip()
        model = self.ed_model.text().strip()
        key = self.ed_key.text().strip()
        if not skip:
            if not base:
                self._update_status("没填 base_url", True)
                return
            if not model:
                self._update_status("没填 model", True)
                return
            if not key:
                self._update_status("没填 API key", True)
                return
        self._save_conf(pdf=pdf, outDir=self.ed_out.text().strip(),
                        seed=self.ed_seed.text().strip(), base=base, model=model, skipLlm=skip)
        if key:
            if not backend.save_key(key):
                self._update_status("key 保存失败（DPAPI），本次仍会用", True)

        out_root = self.ed_out.text().strip() or backend.default_out_dir()
        cfg = backend.write_llm_config(base, model)
        prio = self.conf.get("anchorPriority") or backend.DEFAULT_ANCHOR_PRIORITY
        cmd = backend.run_cmd(pdf, out_root, self.ed_seed.text().strip(), skip, cfg,
                              anchor_priority=prio)

        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUTF8", "1")
        env.insert("PYTHONIOENCODING", "utf-8")
        if key:
            env.insert("HOMEWORK_LLM_API_KEY", key)

        self.run_proc = QProcess(self)
        self.run_proc.setProcessEnvironment(env)
        self.run_proc.setProgram(backend.python_exe())
        self.run_proc.setArguments(cmd[1:])
        self.run_proc.setWorkingDirectory(backend.APP_DIR)
        self.run_proc.setProcessChannelMode(QProcess.MergedChannels)
        self.run_proc.readyReadStandardOutput.connect(self._on_run_output)
        self.run_proc.finished.connect(self._on_run_finished)
        self.run_buf = ""

        self.running = True
        self.killed = False
        self.last_run_dir = ""
        self._set_progress(0)
        self.lb_stepcount.setText("0 / %d" % TOTAL_STEPS)
        self._set_step_text("启动中…")
        self._update_status("运行中…", False)
        self.loader.show()
        self.log_lines = []
        self.log_view.clear()
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.btn_pick_pdf.setEnabled(False)
        self.btn_pick_out.setEnabled(False)
        self.run_proc.start()

    def _on_run_output(self):
        if not self.run_proc:
            return
        data = bytes(self.run_proc.readAllStandardOutput()).decode("utf-8", "replace")
        self.run_buf += data
        while "\n" in self.run_buf:
            line, self.run_buf = self.run_buf.split("\n", 1)
            self._handle_run_line(line.rstrip("\r"))

    def _handle_run_line(self, line: str):
        if not line:
            return
        if line.startswith("@@STEP|"):
            f = line.split("|")
            if len(f) >= 4:
                self.step = int(f[1] or 0)
                self.lb_stepcount.setText("%s / %s" % (f[1], f[2]))
                self._set_step_text(f[3])
            return
        if line.startswith("@@PROGRESS|"):
            try:
                self._set_progress(int(line.split("|")[1]))
            except Exception:
                pass
            return
        if line.startswith("@@RUN_DIR|"):
            self.last_run_dir = line.split("|", 1)[1].strip()
            return
        if line.startswith("@@DONE|"):
            self.last_run_dir = line.split("|", 1)[1].strip() or self.last_run_dir
            self._set_progress(100)
            self.lb_stepcount.setText("%d / %d" % (TOTAL_STEPS, TOTAL_STEPS))
            self._set_step_text("完成")
            self._update_status("完成，产物已生成", False)
            self._celebrate()
            return
        if line.startswith("@@ERROR|"):
            self._append_log("[错误] " + line.split("|", 1)[1], "bad")
            return
        cls = ""
        if line.startswith("[失败]") or line.startswith("[错误]") or "Traceback" in line:
            cls = "bad"
        elif "[贴]" in line:
            cls = "dim"
        self._append_log(line, cls)

    def _celebrate(self):
        """图片转换成功、脚本执行完毕之后：彩纸礼花爆开（1600ms / 70° / 700px/s / 260px）。"""
        rect = self.root.rect()
        origin = QPoint(rect.width() // 2, rect.height() // 3)
        self._burst_at(origin)

    def _burst_at(self, origin: QPoint):
        overlay = effects.ConfettiOverlay(self.root)
        overlay.setGeometry(self.root.rect())
        self._confetti_overlays.append(overlay)
        ok = overlay.burst(origin.x(), origin.y(),
                           duration_ms=effects.CONFETTI_DURATION,
                           spread=effects.CONFETTI_SPREAD,
                           power=effects.CONFETTI_POWER,
                           fall=effects.CONFETTI_FALL)
        if not ok:
            overlay.deleteLater()
            self._confetti_overlays.remove(overlay)

    def _on_run_finished(self, code, _status):
        self._flush_run_buf()
        self.running = False
        self.loader.hide()
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.btn_pick_pdf.setEnabled(True)
        self.btn_pick_out.setEnabled(True)
        if code == 0:
            self._set_progress(100)
            self._set_step_text("完成")
            if "完成" not in self.status:
                self._update_status("完成，产物已生成", False)
        elif self.killed:
            self._set_step_text("已停止")
            self._update_status("已停止", True)
        else:
            self._set_step_text("失败")
            self._update_status("失败，看日志最后几行", True)
        self.run_proc.deleteLater()
        self.run_proc = None

    def _flush_run_buf(self):
        if self.run_buf:
            for line in self.run_buf.split("\n"):
                if line.strip():
                    self._handle_run_line(line.rstrip("\r"))
            self.run_buf = ""

    def stop_run(self):
        if self.running and self.run_proc:
            self.killed = True
            self.run_proc.kill()

    def open_out_dir(self):
        target = self.last_run_dir or self.ed_out.text().strip() or backend.default_out_dir()
        if os.path.exists(target):
            QUrl.fromLocalFile(target)
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(target))

    # ---------------------------------------------------------- 字形页
    def pick_glyph_images(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "选择手写体素材（可多选）", "",
                                                "PNG 图片（需透明通道） (*.png);;所有文件 (*)")
        if paths:
            self.gsrc = paths
            self._save_conf(gsrc=paths)
            self._render_gsrc()
            self._glyph_status("已选 %d 张素材图" % len(paths), "")

    def _render_gsrc(self):
        if not self.gsrc:
            self.lb_gsrc.setText("还没有选素材图（透明底 PNG；文件名就是那个字，如 E.png / 拆.png）")
            self.lb_gsrc.setStyleSheet("color:#5c5c63;")
            return
        names = "、".join(os.path.basename(p) for p in self.gsrc[:3])
        if len(self.gsrc) > 3:
            names += " …"
        self.lb_gsrc.setStyleSheet("color:#c8c8cd;")
        self.lb_gsrc.setText("%d 张：%s" % (len(self.gsrc), names))

    def _glyph_status(self, text, kind):
        self.lb_gstatus.setText(text)
        if kind == "ok":
            self.g_dot.set_color(QColor(120, 220, 160))
            self.lb_gstatus.setStyleSheet("color:#78dca0;")
        elif kind == "bad":
            self.g_dot.set_color(QColor(240, 120, 120))
            self.lb_gstatus.setStyleSheet("color:#f07878;")
        elif kind == "part":
            self.g_dot.set_color(QColor(230, 190, 120))
            self.lb_gstatus.setStyleSheet("color:#e6be78;")
        else:
            self.g_dot.set_color(QColor(106, 106, 114))
            self.lb_gstatus.setStyleSheet("color:#96969d;")

    def run_glyph_job(self, restore: bool):
        if self.glyph_busy:
            return
        if not restore and not self.gsrc:
            self._glyph_status("先选素材图", "bad")
            return
        cmd = backend.glyph_cmd(self.gsrc, self.ed_gchar.text().strip(), restore)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUTF8", "1")
        env.insert("PYTHONIOENCODING", "utf-8")
        self.glyph_proc = QProcess(self)
        self.glyph_proc.setProcessEnvironment(env)
        self.glyph_proc.setProgram(backend.python_exe())
        self.glyph_proc.setArguments(cmd[1:])
        self.glyph_proc.setWorkingDirectory(backend.APP_DIR)
        self.glyph_proc.setProcessChannelMode(QProcess.MergedChannels)
        self.glyph_proc.readyReadStandardOutput.connect(self._on_glyph_output)
        self.glyph_proc.finished.connect(lambda code, st: self._on_glyph_finished(code))
        self.glyph_buf = ""
        self.glyph_busy = True
        self._set_glyph_buttons(False)
        self._glyph_status("正在恢复内置默认字形…" if restore else "正在拆字…", "")
        self.glyph_proc.start()

    def _set_glyph_buttons(self, enabled):
        for b in (self.btn_gpick, self.btn_gcut, self.btn_grestore, self.btn_grefresh):
            b.setEnabled(enabled)

    def _on_glyph_output(self):
        if not self.glyph_proc:
            return
        self.glyph_buf += bytes(self.glyph_proc.readAllStandardOutput()).decode("utf-8", "replace")
        self.glyph_buf = self.glyph_buf[-4000:]

    def _on_glyph_finished(self, code):
        self.glyph_busy = False
        self._set_glyph_buttons(True)
        self.summary = backend.parse_glyph_summary()
        self.glyph_chars = backend.scan_glyph_chars()
        self._render_glyph_page()
        v = self.summary.get("verdict", "")
        if v == "OK":
            self._glyph_status(self.summary.get("message") or "就绪", "ok")
        elif v == "PART":
            self._glyph_status(self.summary.get("message") or "部分成功", "part")
        elif v in ("FAIL", "ERR"):
            self._glyph_status(self.summary.get("message") or "失败", "bad")
        else:
            self._glyph_status(self.summary.get("message") or "就绪", "")
        self.glyph_proc.deleteLater()
        self.glyph_proc = None
        if code != 0 and v == "OK":
            self._glyph_status(self.summary.get("message") or "失败", "bad")

    def refresh_glyph_page(self):
        self.summary = backend.parse_glyph_summary()
        self.glyph_chars = backend.scan_glyph_chars()
        self._render_glyph_page()

    def _render_glyph_page(self):
        if not hasattr(self, "g2_grid"):
            return
        s = self.summary or {}
        # G2：本次拆出的字形
        while self.g2_grid.count():
            it = self.g2_grid.takeAt(0)
            w = it.widget()
            if w:
                w.deleteLater()
        items = s.get("items") or []
        self.lb_g2count.setText(("%d / %d" % (len(items), len(items))) if items else "")
        self.lb_g2empty.setVisible(not items)
        S = self.S
        cols = 6
        for i, it in enumerate(items):
            cell = QFrame()
            cell.setFixedSize(S(46), S(46))
            cell.setStyleSheet("background:#f6f4ee; border-radius:%dpx;" % S(8))
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(S(4), S(4), S(4), S(4))
            lab = QLabel()
            lab.setAlignment(Qt.AlignCenter)
            pix = QPixmap(it.get("path") or "")
            if not pix.isNull():
                lab.setPixmap(pix.scaled(S(38), S(38), Qt.KeepAspectRatio, Qt.SmoothTransformation))
            cl.addWidget(lab)
            cell.setToolTip("%s · %s  %sx%s" % (it.get("letter"), it.get("file"), it.get("w"), it.get("h")))
            self.g2_grid.addWidget(cell, i // cols, i % cols)

        # G3：剔除清单 / 汇总
        self.g3_view.clear()
        lines = []
        if s.get("nonconform"):
            lines.append(("文件名看不出是哪个字（已跳过，可在「字符」框填空）：", "#e6be78"))
            for n in s["nonconform"]:
                lines.append(("  %s  —— %s" % (n.get("name"), n.get("why")), "#e6be78"))
        for w in s.get("warns") or []:
            lines.append(("⚠ " + w, "#e2ba6c"))
        for txt in s.get("sums") or []:
            lines.append((txt, "#c8c8cd"))
        for rj in s.get("rej") or []:
            lines.append(("  %s  [%s]  %s" % (rj.get("letter"), rj.get("bbox"), rj.get("reason")), "#f07878"))
        if not lines:
            lines.append(("没有被剔除的块", "#96969d"))
        for text, color in lines:
            cur = QTextCursor(self.g3_view.document())
            cur.movePosition(QTextCursor.End)
            if not self.g3_view.document().isEmpty():
                cur.insertText("\n")
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            cur.insertText(text, fmt)

        # 底部状态
        active = s.get("active") or []
        self.lb_gactive.setText(("当前生效：" + "、".join("%s×%s" % (a.get("ch"), a.get("count"))
                                                         for a in active)) if active else "")

    # ---------------------------------------------------------- 弹出式菜单
    def open_offset_menu(self):
        if self.running or self.glyph_busy:
            return
        dlg = OffsetDialog(self, anim_enabled=self.anim_enabled)
        self.offset_dialog = dlg
        self.active_dialog = dlg
        dlg.open_animated()
        dlg.exec()

    def open_anchor_menu(self):
        if self.running or self.glyph_busy:
            return
        dlg = AnchorDialog(self, anim_enabled=self.anim_enabled)
        self.anchor_dialog = dlg
        self.active_dialog = dlg
        dlg.open_animated()
        dlg.exec()

    # ---------------------------------------------------------- 启动
    def finish_init(self):
        """初始化成功：显示界面内容 + 播放打开（回弹）动画。"""
        self._initialized = True
        self.show()
        if self.opts.get("page") == "glyphs":
            self._switch_now(1)
        if self.anim_enabled and not effects.reduced_motion():
            (self.fx_glyph if self.stack.currentIndex() == 1 else self.fx_main).play_in(640)
        if self.opts.get("open_offsets_menu"):
            QTimer.singleShot(50, self.open_offset_menu)
        if self.opts.get("open_anchor_menu"):
            QTimer.singleShot(50, self.open_anchor_menu)


# ============================================================ 入口

def parse_args(argv):
    opts = {"page": None, "size": None, "zoom": None, "screenshot": None,
            "no_anim": False, "open_offsets_menu": False, "open_anchor_menu": False,
            "dump_confetti": None,
            "no_show": False}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--screenshot" and i + 1 < len(argv):
            opts["screenshot"] = argv[i + 1]; i += 2
        elif a == "--page" and i + 1 < len(argv):
            opts["page"] = argv[i + 1]; i += 2
        elif a == "--size" and i + 1 < len(argv):
            try:
                w, h = argv[i + 1].lower().split("x")
                opts["size"] = (int(w), int(h))
            except Exception:
                pass
            i += 2
        elif a == "--zoom" and i + 1 < len(argv):
            try:
                opts["zoom"] = float(argv[i + 1])
            except Exception:
                pass
            i += 2
        elif a == "--dump-confetti" and i + 1 < len(argv):
            opts["dump_confetti"] = argv[i + 1]; i += 2
        elif a == "--open-offsets-menu":
            opts["open_offsets_menu"] = True; i += 1
        elif a == "--open-anchor-menu":
            opts["open_anchor_menu"] = True; i += 1
        elif a == "--no-anim":
            opts["no_anim"] = True; i += 1
        else:
            i += 1
    return opts


def main() -> int:
    opts = parse_args(sys.argv[1:])
    app = QApplication(sys.argv)
    app.setApplicationName("FreeHomework")
    load_fonts()

    if opts.get("dump_confetti"):
        effects.dump_keyframes(opts["dump_confetti"])
        print("dumped", opts["dump_confetti"])
        return 0

    screenshot = opts.get("screenshot")
    if screenshot:
        opts["no_anim"] = True

    win = None
    try:
        win = AppWindow(opts)
        icon_path = os.path.join(HERE, "app.ico")
        if os.path.isfile(icon_path):
            win.setWindowIcon(QIcon(icon_path))
        win.finish_init()
    except Exception as exc:  # 初始化失败：不显示界面内容，只给一条错误提示
        import traceback
        from PySide6.QtWidgets import QMessageBox
        msg = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        try:
            QMessageBox.critical(win, "Free Homework", "界面没有正常启动：\n\n" + msg[-1500:])
        except Exception:
            pass
        return 1

    if screenshot:
        # 截图模式：处理事件后把窗口内容抓成 PNG 再退出（给无交互桌面取证）
        for _ in range(6):
            app.processEvents()
        QTimer.singleShot(120, lambda: _do_screenshot(app, win, screenshot))
    return app.exec()


def _do_screenshot(app, win, path):
    for _ in range(4):
        app.processEvents()
    dlg = getattr(win, "active_dialog", None)
    if dlg is not None and dlg.isVisible():
        # 截图模式同时打开着某个弹出菜单：抓菜单本身
        dlg.grab().save(path)
        try:
            dlg.accept()
        except Exception:
            pass
    else:
        win.grab().save(path)
    app.quit()


if __name__ == "__main__":
    sys.exit(main())
