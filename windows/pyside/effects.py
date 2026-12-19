"""界面动效：苹果式回弹（弹簧）、小米式加载指示、彩纸礼花爆开（Confetti burst）。

- 回弹：阻尼弹簧解析解的采样（不是 cubic-bezier 近似），给界面开合/出场用。
- 加载：一个点在圆球内转圈（QTimer 驱动的自绘小部件）。
- 彩纸：每片彩纸是一个独立对象（ConfettiPiece），各自有一个动画（QVariantAnimation），
  关键帧按物理公式算好（朝上散开初速度、重力落在 fall 处、边飞边转、后 30% 淡出）。
  不靠画布贴图，所以每片的关键帧都能被读到（见 dump_keyframes）。
  开启「减少动态」时什么都不画。
"""
from __future__ import annotations

import math
import os
import random
import sys
import time
from dataclasses import dataclass, field

from PySide6.QtCore import Qt, QTimer, QVariantAnimation, QEasingCurve, QRectF, QPointF, QTimer, QPoint
from PySide6.QtGui import QColor, QPainter, QPen, QPainterPath, QRadialGradient, QPixmap, QRegion
from PySide6.QtWidgets import QWidget


# ------------------------------------------------------------------ 减少动态

SPI_GETCLIENTAREAANIMATION = 0x1042


def reduced_motion() -> bool:
    """系统是否开启了「减少动态」（Windows：设置→辅助功能→视觉效果→动画效果）。

    可用环境变量 FH_REDUCE_MOTION=1 / 0 强制覆盖（测试用）。
    """
    env = os.environ.get("FH_REDUCE_MOTION")
    if env is not None and env != "":
        return env.strip() not in ("0", "false", "False", "no")
    if sys.platform == "win32":
        try:
            import ctypes
            val = ctypes.c_int(1)
            ok = ctypes.windll.user32.SystemParametersInfoW(
                SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(val), 0)
            if ok:
                return not bool(val.value)
        except Exception:
            pass
    return False


# ------------------------------------------------------------------ 弹簧（苹果回弹）

def spring_value(t: float, stiffness: float = 200.0, damping: float = 16.0,
                 mass: float = 1.0, duration: float = 0.56) -> float:
    """阻尼弹簧解析解：x(0)=0 → x(duration)=1，欠阻尼时会冲过 1 再回落（回弹）。

    t 是 0..1 的归一化时间，duration 是弹簧的物理时长（秒）。
    """
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    ts = t * duration
    w0 = math.sqrt(stiffness / mass)
    zeta = damping / (2.0 * math.sqrt(stiffness * mass))
    if zeta >= 1.0:
        return 1.0 - math.exp(-w0 * ts) * (1.0 + w0 * ts)
    wd = w0 * math.sqrt(1.0 - zeta * zeta)
    return 1.0 - math.exp(-zeta * w0 * ts) * (
        math.cos(wd * ts) + (zeta / math.sqrt(1.0 - zeta * zeta)) * math.sin(wd * ts))


class SpringDriver:
    """驱动 0→1 的进度（线性），由调用方经 spring_value() 换成回弹曲线。

    用 QVariantAnimation 是为了和 Qt 的事件循环一致（不漏帧、窗口移动时也能推进）。
    """

    def __init__(self, parent, duration_ms: int, on_frame, on_done=None):
        self._anim = QVariantAnimation(parent)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(duration_ms)
        self._anim.setEasingCurve(QEasingCurve.Linear)
        self._on_frame = on_frame
        self._on_done = on_done
        self._anim.valueChanged.connect(self._tick)
        self._anim.finished.connect(self._finish)

    def _tick(self, v):
        try:
            self._on_frame(float(v))
        except RuntimeError:
            pass

    def _finish(self):
        if self._on_done:
            cb, self._on_done = self._on_done, None
            cb()

    def start(self):
        self._anim.start()

    def stop(self):
        self._anim.stop()


class FxPage(QWidget):
    """包住一个页面/面板，给它做「回弹放大 + 上移 + 淡入」的进出场动画。

    做法：动画期间把子控件快照成一张位图，按弹簧曲线缩放/位移/淡入；动画结束显示真实子控件。
    """

    def __init__(self, child: QWidget, parent: QWidget | None = None):
        super().__init__(parent)
        self._child = child
        child.setParent(self)
        child.show()
        self._pix: QPixmap | None = None
        self._animating = False
        self._s = 1.0
        self._dy = 0.0
        self._alpha = 1.0
        self._driver: SpringDriver | None = None

    def child(self) -> QWidget:
        return self._child

    def _snapshot(self) -> QPixmap:
        """把子控件画成一张透明底快照（不画调色板背景，否则动画期间会先闪一片浅灰/白）。"""
        pm = QPixmap(self._child.size())
        pm.fill(Qt.transparent)
        self._child.render(pm, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
        return pm

    def show_now(self):
        """不做动画直接显示子控件（截图 / 减少动态时用）。"""
        if self._driver is not None:
            try:
                self._driver.stop()
            except Exception:
                pass
            self._driver = None
        self._animating = False
        self._pix = None
        self._s = 1.0
        self._dy = 0.0
        self._alpha = 1.0
        self._child.show()
        self.update()

    def resizeEvent(self, ev):
        self._child.setGeometry(self.rect())
        super().resizeEvent(ev)

    def _apply(self, prog: float, from_s: float, from_dy: float, closing: bool):
        if closing:
            e = prog * prog
            self._s = 1.0 - 0.06 * e
            self._dy = 8.0 * e
            self._alpha = 1.0 - e
        else:
            x = spring_value(prog)
            self._s = from_s + (1.0 - from_s) * x
            self._dy = from_dy * (1.0 - x)
            self._alpha = max(0.0, min(1.0, x / 0.55))
        self.update()

    def play_in(self, duration_ms: int = 620, from_scale: float = 0.94, from_dy: float = 14.0):
        """打开动画（回弹）。返回 False 表示「减少动态」时直接跳过。"""
        if reduced_motion():
            self._child.show()
            self.update()
            return False
        self._pix = self._snapshot()
        self._child.hide()
        self._animating = True
        self._apply(0.0, from_scale, from_dy, False)
        self._driver = SpringDriver(self, duration_ms,
                                    lambda p: self._apply(p, from_scale, from_dy, False),
                                    self._finish_in)
        self._driver.start()
        return True

    def _finish_in(self):
        self._animating = False
        self._pix = None
        self._child.show()
        self.update()

    def play_out(self, duration_ms: int = 240, on_done=None):
        """关闭动画（缩一点 + 下移 + 淡出）。减少动态时立即完成。"""
        if reduced_motion():
            if on_done:
                on_done()
            return
        self._pix = self._snapshot()
        self._child.hide()
        self._animating = True
        self._apply(0.0, 1.0, 0.0, True)

        def done():
            self._animating = False
            self._pix = None
            self.update()
            if on_done:
                on_done()

        self._driver = SpringDriver(self, duration_ms,
                                    lambda p: self._apply(p, 1.0, 0.0, True), done)
        self._driver.start()

    def paintEvent(self, ev):
        if not self._animating or self._pix is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setOpacity(self._alpha)
        w, h = self.width(), self.height()
        p.translate(w / 2.0, h / 2.0 + self._dy)
        p.scale(self._s, self._s)
        p.drawPixmap(int(-w / 2), int(-h / 2), self._pix)


# ------------------------------------------------------------------ 小米式加载（球里一个点转圈）

class MiLoader(QWidget):
    """小米式的等待加载：一个圆球（半透明、带微光），里面一个点在绕圈。"""

    def __init__(self, parent: QWidget | None = None, size: int = 22):
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self._t0 = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self.update)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def showEvent(self, ev):
        self._t0 = time.monotonic()
        self._timer.start()
        super().showEvent(ev)

    def hideEvent(self, ev):
        self._timer.stop()
        super().hideEvent(ev)

    def phase(self) -> float:
        """0..1 的绕圈相位（每 1.05s 一圈），给测试读取。"""
        return ((time.monotonic() - self._t0) % 1.05) / 1.05

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = float(self._size)
        r = s / 2.0 - 1.0
        cx, cy = s / 2.0, s / 2.0

        # 球体：细边 + 内发光
        grad = QRadialGradient(QPointF(cx - r * 0.3, cy - r * 0.35), r * 1.6)
        grad.setColorAt(0.0, QColor(250, 250, 250, 42))
        grad.setColorAt(0.7, QColor(250, 250, 250, 6))
        grad.setColorAt(1.0, QColor(250, 250, 250, 0))
        p.setBrush(grad)
        p.setPen(QPen(QColor(250, 250, 250, 56), 1.0))
        p.drawEllipse(QPointF(cx, cy), r, r)

        # 绕圈的点
        ang = -math.pi / 2.0 + self.phase() * 2.0 * math.pi
        orbit = r - 5.0
        px = cx + math.cos(ang) * orbit
        py = cy + math.sin(ang) * orbit
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(250, 250, 250, 235))
        p.drawEllipse(QPointF(px, py), 2.6, 2.6)
        # 轻微光晕
        glow = QRadialGradient(QPointF(px, py), 6.0)
        glow.setColorAt(0.0, QColor(250, 250, 250, 90))
        glow.setColorAt(1.0, QColor(250, 250, 250, 0))
        p.setBrush(glow)
        p.drawEllipse(QPointF(px, py), 6.0, 6.0)


# ------------------------------------------------------------------ 彩纸礼花（Confetti burst）

CONFETTI_DURATION = 1600      # 每片飞多久（ms）
CONFETTI_SPREAD = 70.0        # 扩散的角度（°）
CONFETTI_POWER = 700.0        # 喷出的力度（px/s）
CONFETTI_FALL = 260.0         # 飞完时落在起点下方多远（px）
CONFETTI_COUNT = 36
CONFETTI_STEPS = 20           # 每片 21 个关键帧（offset 0, .05, … 1：0.7 和 1 都落在关键帧上）
CONFETTI_COLORS = ["#ff5a5f", "#ffb400", "#00a699", "#3b82f6", "#a855f7"]
CONFETTI_MAX_PARTICLES = 300


@dataclass
class Keyframe:
    offset: float
    dx: float
    dy: float
    rot: float
    alpha: float


@dataclass
class PieceSpec:
    index: int
    color: str
    angle_deg: float
    speed: float
    vx: float
    vy: float
    gravity: float
    turn_deg: float
    keyframes: list[Keyframe] = field(default_factory=list)

    def value_at(self, offset: float) -> Keyframe:
        """按已算好的关键帧线性插值（offset 0..1）。"""
        kfs = self.keyframes
        if offset <= 0.0:
            return kfs[0]
        if offset >= 1.0:
            return kfs[-1]
        x = offset * (len(kfs) - 1)
        i = int(x)
        f = x - i
        a, b = kfs[i], kfs[min(i + 1, len(kfs) - 1)]
        return Keyframe(a.offset + (b.offset - a.offset) * f,
                        a.dx + (b.dx - a.dx) * f,
                        a.dy + (b.dy - a.dy) * f,
                        a.rot + (b.rot - a.rot) * f,
                        a.alpha + (b.alpha - a.alpha) * f)


def build_piece(index: int, rng: random.Random, duration_ms: int = CONFETTI_DURATION,
                spread: float = CONFETTI_SPREAD, power: float = CONFETTI_POWER,
                fall: float = CONFETTI_FALL) -> PieceSpec:
    """按物理公式算一片彩纸的关键帧。

    方向 = 正上方加 [-spread/2, +spread/2] 的随机角；初速度在 [0.6, 1] × power；
    x(t) = vx·t，y(t) = vy·t + ½g t²，g 取到「飞完(T) 时正好落在起点下方 fall」；
    飞完总共转 ±(360..1080)°；前 70% 不透明，后 30% 线性淡出。
    """
    T = duration_ms / 1000.0
    angle_deg = (rng.random() * 2.0 - 1.0) * spread / 2.0
    rad = math.radians(angle_deg)
    speed = power * (0.6 + 0.4 * rng.random())
    vx = speed * math.sin(rad)
    vy = -speed * math.cos(rad)                 # 屏幕坐标：向下为正，向上为负
    g = 2.0 * (fall - vy * T) / (T * T)         # 飞完时正好落到起点下方 fall
    turn = (360.0 + rng.random() * 720.0) * (-1.0 if rng.random() < 0.5 else 1.0)
    color = CONFETTI_COLORS[int(rng.random() * len(CONFETTI_COLORS)) % len(CONFETTI_COLORS)]
    kfs = []
    for k in range(CONFETTI_STEPS + 1):
        o = k / CONFETTI_STEPS
        t = o * T
        alpha = 1.0 if o <= 0.7 else max(0.0, 1.0 - (o - 0.7) / 0.3)
        kfs.append(Keyframe(offset=o, dx=vx * t, dy=vy * t + 0.5 * g * t * t,
                            rot=turn * o, alpha=alpha))
    return PieceSpec(index=index, color=color, angle_deg=angle_deg, speed=speed,
                     vx=vx, vy=vy, gravity=g, turn_deg=turn, keyframes=kfs)


class ConfettiPiece:
    """一片彩纸：自带一个 QVariantAnimation（0..1 线性），值由预计算关键帧插值。"""

    WIDTH = 8.0
    HEIGHT = 12.0

    def __init__(self, spec: PieceSpec, duration_ms: int, parent):
        self.spec = spec
        self.x = 0.0
        self.y = 0.0
        self.rot = 0.0
        self.alpha = 1.0
        self.anim = QVariantAnimation(parent)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.setDuration(duration_ms)
        self.anim.setEasingCurve(QEasingCurve.Linear)
        self.anim.valueChanged.connect(self._on_value)

    def _on_value(self, v):
        kf = self.spec.value_at(float(v))
        self.x = kf.dx
        self.y = kf.dy
        self.rot = kf.rot
        self.alpha = kf.alpha

    def start(self):
        self.anim.start()


class ConfettiOverlay(QWidget):
    """彩纸层：盖在页面上、不挡鼠标；飞完整层拿掉；开启减少动态时什么都不画。"""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.hide()
        self._pieces: list[ConfettiPiece] = []
        self._origin = (0.0, 0.0)
        self._done_count = 0
        self._live = 0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._t0 = 0.0

    @staticmethod
    def live_count(overlay_list) -> int:
        return sum(o._live for o in overlay_list)

    def burst(self, origin_x: float, origin_y: float, duration_ms: int = CONFETTI_DURATION,
              spread: float = CONFETTI_SPREAD, power: float = CONFETTI_POWER,
              fall: float = CONFETTI_FALL, count: int = CONFETTI_COUNT,
              seed: int | None = None) -> bool:
        """从给定点（本控件坐标）喷出一把彩纸。返回是否真的喷了。"""
        if reduced_motion():
            return False   # 减少动态：不建彩纸层、不播动画
        if self._live + count > CONFETTI_MAX_PARTICLES:
            return False
        rng = random.Random(seed) if seed is not None else random.Random()
        self._origin = (float(origin_x), float(origin_y))
        self.resize(self.parentWidget().size())
        self.raise_()
        self.show()
        self._pieces = []
        self._done_count = 0
        for i in range(count):
            spec = build_piece(i, rng, duration_ms, spread, power, fall)
            piece = ConfettiPiece(spec, duration_ms, self)
            piece.anim.finished.connect(self._on_piece_done)
            self._pieces.append(piece)
        self._live = count
        self._t0 = time.monotonic()
        for p in self._pieces:
            p.start()
        self._timer.start()
        return True

    def _on_piece_done(self):
        self._done_count += 1
        if self._done_count >= len(self._pieces):
            self._teardown()

    def _teardown(self):
        self._timer.stop()
        self.hide()
        self._pieces = []
        self._live = 0
        self.update()

    def _tick(self):
        self.update()

    def pieces_snapshot(self) -> list[dict]:
        """当前每片的状态（给测试/调试读）。"""
        return [{"i": p.spec.index, "x": p.x, "y": p.y, "rot": p.rot,
                 "alpha": p.alpha, "color": p.spec.color} for p in self._pieces]

    def paintEvent(self, ev):
        if not self._pieces:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        ox, oy = self._origin
        for piece in self._pieces:
            if piece.alpha <= 0.0:
                continue
            c = QColor(piece.spec.color)
            c.setAlphaF(max(0.0, min(1.0, piece.alpha)))
            p.save()
            p.translate(ox + piece.x, oy + piece.y)
            p.rotate(piece.rot)
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            hw, hh = ConfettiPiece.WIDTH / 2.0, ConfettiPiece.HEIGHT / 2.0
            p.drawRoundedRect(QRectF(-hw, -hh, ConfettiPiece.WIDTH, ConfettiPiece.HEIGHT), 2.0, 2.0)
            p.restore()


def dump_keyframes(path: str, duration_ms: int = CONFETTI_DURATION,
                   spread: float = CONFETTI_SPREAD, power: float = CONFETTI_POWER,
                   fall: float = CONFETTI_FALL, count: int = CONFETTI_COUNT,
                   seed: int = 2026) -> None:
    """把每片彩纸的关键帧写成文本（可逐片核对，等价于「每片的动画都能被读到」）。"""
    rng = random.Random(seed)
    lines = [f"# confetti-burst duration={duration_ms} spread={spread} power={power} "
             f"fall={fall} count={count} steps={CONFETTI_STEPS} seed={seed}"]
    for i in range(count):
        sp = build_piece(i, rng, duration_ms, spread, power, fall)
        lines.append(
            f"PIECE|{i}|{sp.color}|{sp.angle_deg:.3f}|{sp.speed:.3f}|{sp.vx:.3f}|"
            f"{sp.vy:.3f}|{sp.gravity:.3f}|{sp.turn_deg:.1f}")
        for kf in sp.keyframes:
            lines.append(f"KF|{i}|{kf.offset:.2f}|{kf.dx:.2f}|{kf.dy:.2f}|"
                         f"{kf.rot:.1f}|{kf.alpha:.3f}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
