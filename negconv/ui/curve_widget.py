"""Tooncurve-editor (zoals de puntcurve in Lightroom): RGB en per kanaal R/G/B."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import processing as proc

CHANNEL_COLORS = {
    "curve_rgb": QColor(230, 230, 230),
    "curve_r": QColor(235, 85, 85),
    "curve_g": QColor(90, 200, 100),
    "curve_b": QColor(95, 140, 240),
}
HIT_RADIUS = 9      # px rond een punt dat nog als "raak" telt
MIN_GAP = 0.02      # minimale afstand tussen punten (invoer)
MARGIN = 8


class CurveEditor(QWidget):
    """Klik op de curve = punt toevoegen, slepen = verplaatsen,
    dubbelklik of rechtermuisknop op een punt = verwijderen."""

    dragStarted = Signal()
    curveChanging = Signal(str, object)   # kanaal-attribuut, punten (tuple) — tijdens slepen
    curveEdited = Signal(str, object)     # bij loslaten

    def __init__(self, parent=None):
        super().__init__(parent)
        self.channel = "curve_rgb"
        self.curves = {c: list(proc.IDENTITY_CURVE) for c in proc.CURVE_CHANNELS}
        self._hist = None          # (3, 256) aantallen van het positief
        self._drag = None          # index van het punt dat versleept wordt
        self._hover = None
        self._readout = None       # (in, uit) tijdens slepen
        self.setMouseTracking(True)
        self.setMinimumHeight(200)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    # ---------------------------------------------------------------- API
    def set_curves(self, curves: dict):
        self.curves = {c: [tuple(p) for p in sorted(curves[c])] for c in proc.CURVE_CHANNELS}
        self._drag = None
        self.update()

    def set_channel(self, channel: str):
        self.channel = channel
        self._drag = self._hover = None
        self.update()

    def set_histogram(self, hist):
        self._hist = hist
        self.update()

    def heightForWidth(self, w):
        return w

    def hasHeightForWidth(self):
        return True

    def resizeEvent(self, e):
        self.setFixedHeight(max(160, self.width()))
        super().resizeEvent(e)

    # ---------------------------------------------------------------- geometrie
    def _area(self) -> QRectF:
        side = min(self.width(), self.height()) - 2 * MARGIN
        return QRectF(MARGIN, MARGIN, side, side)

    def _to_px(self, x, y) -> QPointF:
        a = self._area()
        return QPointF(a.left() + x * a.width(), a.bottom() - y * a.height())

    def _to_val(self, pos: QPointF):
        a = self._area()
        return ((pos.x() - a.left()) / a.width(), (a.bottom() - pos.y()) / a.height())

    def _points(self):
        return self.curves[self.channel]

    def _hit(self, pos: QPointF):
        best, best_d = None, HIT_RADIUS
        for i, (x, y) in enumerate(self._points()):
            p = self._to_px(x, y)
            d = max(abs(p.x() - pos.x()), abs(p.y() - pos.y()))
            if d <= best_d:
                best, best_d = i, d
        return best

    # ---------------------------------------------------------------- tekenen
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        a = self._area()
        p.fillRect(a, QColor(28, 28, 30))

        self._draw_histogram(p, a)

        p.setPen(QPen(QColor(70, 70, 74), 1))
        for i in range(1, 4):
            x = a.left() + a.width() * i / 4
            y = a.top() + a.height() * i / 4
            p.drawLine(QPointF(x, a.top()), QPointF(x, a.bottom()))
            p.drawLine(QPointF(a.left(), y), QPointF(a.right(), y))
        p.setPen(QPen(QColor(90, 90, 95), 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(a.left(), a.bottom()), QPointF(a.right(), a.top()))

        # andere kanalen die aangepast zijn: dun op de achtergrond
        for ch in proc.CURVE_CHANNELS:
            if ch != self.channel and tuple(self.curves[ch]) != proc.IDENTITY_CURVE:
                c = QColor(CHANNEL_COLORS[ch])
                c.setAlpha(110)
                self._draw_curve(p, self.curves[ch], QPen(c, 1))
        self._draw_curve(p, self._points(), QPen(CHANNEL_COLORS[self.channel], 2))

        for i, (x, y) in enumerate(self._points()):
            c = self._to_px(x, y)
            active = i in (self._drag, self._hover)
            p.setPen(QPen(QColor(20, 20, 20), 1))
            p.setBrush(CHANNEL_COLORS[self.channel] if active else QColor(200, 200, 200))
            r = 5 if active else 4
            p.drawEllipse(c, r, r)

        p.setPen(QPen(QColor(80, 80, 84), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(a)

        if self._readout is not None:
            xi, yo = self._readout
            p.setPen(QColor(220, 220, 220))
            p.drawText(a.adjusted(6, 4, -6, -4),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                       f"In {round(xi * 255)}  →  Uit {round(yo * 255)}")
        p.end()

    def _draw_curve(self, p: QPainter, pts, pen: QPen):
        xs = np.linspace(0.0, 1.0, 128)
        ys = proc.eval_curve(pts, xs)
        path = QPainterPath(self._to_px(xs[0], ys[0]))
        for x, y in zip(xs[1:], ys[1:]):
            path.lineTo(self._to_px(x, y))
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    def _draw_histogram(self, p: QPainter, a: QRectF):
        if self._hist is None:
            return
        h = np.asarray(self._hist, np.float64)
        if self.channel == "curve_rgb":
            layers = [(h[i], CHANNEL_COLORS[ch]) for i, ch in enumerate(proc.CURVE_CHANNELS[1:])]
        else:
            i = proc.CURVE_CHANNELS.index(self.channel) - 1
            layers = [(h[i], CHANNEL_COLORS[self.channel])]
        # wortel: kleine pieken blijven zichtbaar naast grote; top 0,5% genegeerd
        scale = np.sqrt(max(np.percentile(np.concatenate([l for l, _ in layers]), 99.5), 1.0))
        p.setPen(Qt.PenStyle.NoPen)
        for vals, col in layers:
            v = np.minimum(np.sqrt(vals) / scale, 1.0)
            poly = QPolygonF([QPointF(a.left(), a.bottom())])
            for i, val in enumerate(v):
                poly.append(QPointF(a.left() + a.width() * i / 255, a.bottom() - val * a.height() * 0.9))
            poly.append(QPointF(a.right(), a.bottom()))
            c = QColor(col)
            c.setAlpha(45 if len(layers) > 1 else 60)
            p.setBrush(c)
            p.drawPolygon(poly)

    # ---------------------------------------------------------------- muis
    def _emit(self, final: bool):
        pts = tuple(self._points())
        (self.curveEdited if final else self.curveChanging).emit(self.channel, pts)

    def mousePressEvent(self, e):
        pos = e.position()
        hit = self._hit(pos)
        pts = self._points()
        if e.button() == Qt.MouseButton.RightButton:
            if hit is not None and 0 < hit < len(pts) - 1:
                self.dragStarted.emit()
                del pts[hit]
                self._hover = None
                self._emit(True)
                self.update()
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self.dragStarted.emit()
        if hit is None:
            x, _ = self._to_val(pos)
            x = float(np.clip(x, 0.0, 1.0))
            # nieuw punt óp de huidige curve (geen sprong), daarna slepen
            if any(abs(x - px) < MIN_GAP for px, _ in pts):
                return
            y = float(proc.eval_curve(pts, np.array([x]))[0])
            pts.append((x, y))
            pts.sort()
            hit = pts.index((x, y))
            self._emit(False)
        self._drag = hit
        self._readout = pts[hit]
        self.update()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._drag is None:
            hov = self._hit(pos)
            if hov != self._hover:
                self._hover = hov
                self.update()
            return
        pts = self._points()
        i = self._drag
        x, y = self._to_val(pos)
        lo = pts[i - 1][0] + MIN_GAP if i > 0 else 0.0
        hi = pts[i + 1][0] - MIN_GAP if i < len(pts) - 1 else 1.0
        x = float(np.clip(x, lo, hi))
        y = float(np.clip(y, 0.0, 1.0))
        pts[i] = (round(x, 4), round(y, 4))
        self._readout = pts[i]
        self._emit(False)
        self.update()

    def mouseReleaseEvent(self, e):
        if self._drag is not None and e.button() == Qt.MouseButton.LeftButton:
            self._drag = None
            self._readout = None
            self._emit(True)
            self.update()

    def mouseDoubleClickEvent(self, e):
        hit = self._hit(e.position())
        pts = self._points()
        if hit is not None and 0 < hit < len(pts) - 1:
            self.dragStarted.emit()
            del pts[hit]
            self._drag = self._hover = self._readout = None
            self._emit(True)
            self.update()

    def leaveEvent(self, _):
        if self._hover is not None:
            self._hover = None
            self.update()
