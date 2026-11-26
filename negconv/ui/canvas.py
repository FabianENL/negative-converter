"""Beeldweergave met optioneel bewerkbaar uitsnedekader en pipetmodus."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

MIN_CROP = 0.03
MAX_ZOOM = 8.0     # maximaal 800% (van de volle resolutie)
WHEEL_STEP = 1.25
DETAIL_DELAY_MS = 120  # na zoomen/verschuiven even wachten voor de scherpe uitsnede
EDIT_DELAY_MS = 30     # na een bewerking (schuif) sneller vernieuwen
DETAIL_PAD = 0.25      # extra marge rond het zichtbare stuk (minder vaak opnieuw renderen)


def numpy_to_qimage(arr: np.ndarray) -> QImage:
    arr = np.ascontiguousarray(arr, dtype=np.uint8)
    h, w = arr.shape[:2]
    return QImage(arr.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


class ImageCanvas(QWidget):
    pickRequested = Signal(float, float)   # genormaliseerde coördinaten
    cropDragStarted = Signal()             # begin van een sleepbeweging (voor ongedaan maken)
    cropChanging = Signal(object)          # tijdens slepen
    cropEdited = Signal(object)            # bij loslaten
    detailRequested = Signal(int, object)  # volgnummer, gebied (x0, y0, x1, y1) genormaliseerd

    MARGIN = 12
    TOL = 9

    def __init__(self, placeholder: str = "", parent=None):
        super().__init__(parent)
        self._qimg: QImage | None = None
        self._placeholder = placeholder
        self._crop = None
        self._crop_editable = False
        self._pick_mode = False
        self._drag = None
        self._pan_drag = None            # (startpositie muis, startpan)
        self._scale: float | None = None  # None = passend in venster
        self._pan = QPointF()             # beeldcoördinaat (px) in het midden van de view
        self._press_was_pick = False
        # Volle resolutie: _k = pixels in het origineel per pixel in het werkbeeld.
        # Bij inzoomen voorbij het werkbeeld tekent de editor een scherpe uitsnede (detail).
        self._k = 1.0
        self._detail = None            # (QRectF genormaliseerd gebied, QImage)
        self._detail_fresh = False     # False: inhoud verouderd (bewerking), wordt vervangen
        self._detail_seq = 0
        self._detail_loading = False
        self._edit_pending = False     # bewerking: alleen het zichtbare stuk, snel
        self._detail_timer = QTimer(self)
        self._detail_timer.setSingleShot(True)
        self._detail_timer.setInterval(DETAIL_DELAY_MS)
        self._detail_timer.timeout.connect(self._maybe_request_detail)
        self.setMouseTracking(True)
        self.setMinimumSize(240, 200)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    # ------------------------------------------------------------------ API
    def set_image(self, arr: np.ndarray | None):
        old = self._qimg
        self._qimg = None if arr is None else numpy_to_qimage(arr)
        if old is None or self._qimg is None or old.size() != self._qimg.size():
            self._scale = None  # ander beeld/formaat: terug naar passend
            self.clear_detail()
        else:
            self._detail_fresh = False  # zelfde beeld, andere bewerking: detail vernieuwen
            self._edit_pending = True
            self._view_changed()
        self.update()

    def set_full_scale(self, k: float):
        """Verhouding volle resolutie / werkbeeld (bepaalt wat 100% is)."""
        self._k = max(1.0, float(k))

    def full_scale(self) -> float:
        return self._k

    def clear_detail(self):
        self._detail = None
        self._detail_seq += 1       # lopende aanvragen ongeldig maken
        self._detail_loading = False
        self.update()

    def content_changed(self):
        """Bewerking die (nog) niet in het werkbeeld zit: alleen de scherpe uitsnede
        snel vernieuwen."""
        self._detail_fresh = False
        self._edit_pending = True
        self._view_changed()

    def request_detail(self):
        """Opnieuw een scherpe uitsnede aanvragen (bijv. als de volle resolutie klaar is)."""
        self._detail_fresh = False
        self._maybe_request_detail()

    def set_detail_loading(self, on: bool):
        self._detail_loading = on
        self.update()

    def set_detail(self, seq: int, region, arr: np.ndarray):
        if seq != self._detail_seq or self._qimg is None:
            return  # verouderd antwoord
        x0, y0, x1, y1 = region
        self._detail = (QRectF(x0, y0, x1 - x0, y1 - y0), numpy_to_qimage(arr))
        self._detail_fresh = True
        self._detail_loading = False
        self.update()

    def _needs_detail(self) -> bool:
        # Pas nodig als het werkbeeld vergroot getoond wordt
        return (self._qimg is not None and self._scale is not None and self._k > 1.01
                and self._scale * self.devicePixelRatioF() > 1.05)

    def _visible_region(self):
        ir = self._image_rect()
        x0 = max(0.0, -ir.x() / ir.width())
        y0 = max(0.0, -ir.y() / ir.height())
        x1 = min(1.0, (self.width() - ir.x()) / ir.width())
        y1 = min(1.0, (self.height() - ir.y()) / ir.height())
        return x0, y0, x1, y1

    def _maybe_request_detail(self):
        if not self._needs_detail():
            if self._detail is not None or self._detail_loading:
                self.clear_detail()
            return
        x0, y0, x1, y1 = self._visible_region()
        if self._detail is not None and self._detail_fresh:
            r = self._detail[0]
            if r.left() <= x0 and r.top() <= y0 and r.right() >= x1 and r.bottom() >= y1:
                return  # huidige uitsnede dekt het zichtbare stuk al
        # Bij bewerken (schuiven) alleen het zichtbare stuk: sneller. Bij verschuiven
        # een marge, zodat niet bij elke beweging opnieuw gerenderd hoeft te worden.
        pad = 0.0 if self._edit_pending else DETAIL_PAD
        self._edit_pending = False
        px, py = (x1 - x0) * pad, (y1 - y0) * pad
        region = (max(0.0, x0 - px), max(0.0, y0 - py), min(1.0, x1 + px), min(1.0, y1 + py))
        self._detail_seq += 1
        self.detailRequested.emit(self._detail_seq, region)

    def _view_changed(self):
        self.update()
        self._detail_timer.start(EDIT_DELAY_MS if self._edit_pending else DETAIL_DELAY_MS)

    # ------------------------------------------------------------------ zoom
    def _fit_scale(self) -> float:
        aw = max(1, self.width() - 2 * self.MARGIN)
        ah = max(1, self.height() - 2 * self.MARGIN)
        return min(aw / self._qimg.width(), ah / self._qimg.height())

    def _current_scale(self) -> float:
        return self._fit_scale() if self._scale is None else self._scale

    def _scale_100(self) -> float:
        # 100% = één pixel van het origineel per schermpixel (ook bij Windows-schaling)
        return self._k / self.devicePixelRatioF()

    def _zoom_to(self, new_scale: float, anchor: QPointF):
        """Zoom zodat het beeldpunt onder 'anchor' (widget-coördinaten) blijft staan."""
        if self._qimg is None:
            return
        fit = self._fit_scale()
        new_scale = min(max(new_scale, fit), max(MAX_ZOOM * self._scale_100(), fit))
        ir = self._image_rect()
        old = self._current_scale()
        img_pt = QPointF((anchor.x() - ir.x()) / old, (anchor.y() - ir.y()) / old)
        if new_scale <= fit * 1.0001:
            self._scale = None
        else:
            self._scale = new_scale
            c = QPointF(self.width() / 2, self.height() / 2)
            self._pan = img_pt - (anchor - c) / new_scale
            self._clamp_pan()
        self._view_changed()

    def _clamp_pan(self):
        s = self._current_scale()
        iw, ih = self._qimg.width(), self._qimg.height()
        hw, hh = self.width() / (2 * s), self.height() / (2 * s)
        x = iw / 2 if 2 * hw >= iw else min(max(self._pan.x(), hw), iw - hw)
        y = ih / 2 if 2 * hh >= ih else min(max(self._pan.y(), hh), ih - hh)
        self._pan = QPointF(x, y)

    def zoom_label(self) -> str:
        if self._qimg is None:
            return ""
        return f"{self._current_scale() / self._scale_100() * 100:.0f}%"

    def set_placeholder(self, text: str):
        self._placeholder = text
        self.update()

    def set_crop(self, crop):
        self._crop = None if crop is None else tuple(crop)
        self.update()

    def set_crop_editable(self, on: bool):
        self._crop_editable = on

    def set_pick_mode(self, on: bool):
        self._pick_mode = on
        self.setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor)

    # ------------------------------------------------------------------ geometrie
    def _image_rect(self) -> QRectF:
        if self._qimg is None:
            return QRectF()
        iw, ih = self._qimg.width(), self._qimg.height()
        if self._scale is None:
            s = self._fit_scale()
            w, h = iw * s, ih * s
            return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)
        s = self._scale
        return QRectF(self.width() / 2 - self._pan.x() * s, self.height() / 2 - self._pan.y() * s,
                      iw * s, ih * s)

    def _crop_rect(self) -> QRectF:
        ir = self._image_rect()
        x0, y0, x1, y1 = self._crop
        return QRectF(ir.x() + x0 * ir.width(), ir.y() + y0 * ir.height(),
                      (x1 - x0) * ir.width(), (y1 - y0) * ir.height())

    def _to_norm(self, pos: QPointF):
        ir = self._image_rect()
        return (pos.x() - ir.x()) / ir.width(), (pos.y() - ir.y()) / ir.height()

    def _hit(self, pos: QPointF):
        if self._crop is None or not self._crop_editable:
            return None
        cr, t = self._crop_rect(), self.TOL
        x, y = pos.x(), pos.y()
        in_y = cr.top() - t <= y <= cr.bottom() + t
        in_x = cr.left() - t <= x <= cr.right() + t
        h = ""
        if in_y and abs(x - cr.left()) <= t:
            h += "l"
        elif in_y and abs(x - cr.right()) <= t:
            h += "r"
        if in_x and abs(y - cr.top()) <= t:
            h += "t"
        elif in_x and abs(y - cr.bottom()) <= t:
            h += "b"
        if h:
            return h
        # Ingezoomd: slepen binnen het kader verschuift het beeld i.p.v. het kader
        return "move" if cr.contains(pos) and self._scale is None else None

    # ------------------------------------------------------------------ tekenen
    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(22, 22, 24))
        if self._qimg is None:
            p.setPen(QColor(140, 140, 140))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._placeholder)
            return
        ir = self._image_rect()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(ir, self._qimg)
        if self._detail is not None:
            r, img = self._detail
            target = QRectF(ir.x() + r.x() * ir.width(), ir.y() + r.y() * ir.height(),
                            r.width() * ir.width(), r.height() * ir.height())
            # Vanaf 200% losse pixels tonen (korrel beoordelen), daaronder vloeiend
            sharp = self._current_scale() >= 2 * self._scale_100()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, not sharp)
            p.drawImage(target, img)
        if self._crop is not None:
            self._draw_crop(p, ir)
        if self._scale is not None:
            self._draw_zoom_badge(p)

    def _draw_crop(self, p: QPainter, ir: QRectF):
        cr = self._crop_rect()
        shade = QPainterPath()
        shade.addRect(ir)
        shade.addRect(cr)
        p.fillPath(shade, QColor(0, 0, 0, 150))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(255, 196, 0), 1.5))
        p.drawRect(cr)
        if self._crop_editable:
            p.setBrush(QColor(255, 196, 0))
            s = 7
            for hx in (cr.left(), cr.center().x(), cr.right()):
                for hy in (cr.top(), cr.center().y(), cr.bottom()):
                    if hx == cr.center().x() and hy == cr.center().y():
                        continue
                    p.drawRect(QRectF(hx - s / 2, hy - s / 2, s, s))

    def _draw_zoom_badge(self, p: QPainter):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        text = self.zoom_label()
        if self._detail_loading and self._needs_detail():
            text += "  ·  volle resolutie laden…"
        r = QRectF(8, self.height() - 30, p.fontMetrics().horizontalAdvance(text) + 20, 22)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 170))
        p.drawRoundedRect(r, 4, 4)
        p.setPen(QColor(230, 230, 230))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)

    # ------------------------------------------------------------------ muis
    def wheelEvent(self, e):
        if self._qimg is None:
            return
        steps = e.angleDelta().y() / 120
        if steps:
            self._zoom_to(self._current_scale() * WHEEL_STEP ** steps, e.position())
        e.accept()

    def mouseDoubleClickEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or self._qimg is None or self._press_was_pick:
            return
        if self._scale is None:
            self._zoom_to(self._scale_100(), e.position())  # naar 100% rond de klik
        else:
            self._scale = None                              # terug naar passend
            self._view_changed()

    def resizeEvent(self, e):
        if self._qimg is not None and self._scale is not None:
            self._clamp_pan()
            self._detail_timer.start()
        super().resizeEvent(e)

    def mousePressEvent(self, e):
        if self._qimg is None:
            return
        pos = e.position()
        self._press_was_pick = False
        zoomed = self._scale is not None
        if e.button() == Qt.MouseButton.MiddleButton and zoomed:
            self._start_pan(pos)
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self._pick_mode:
            nx, ny = self._to_norm(pos)
            if 0 <= nx <= 1 and 0 <= ny <= 1:
                self._press_was_pick = True
                self.pickRequested.emit(nx, ny)
            return
        hit = self._hit(pos)
        if hit:
            self._drag = (hit, pos, self._crop)
            self.cropDragStarted.emit()
        elif zoomed:
            self._start_pan(pos)

    def _start_pan(self, pos):
        self._pan_drag = (pos, QPointF(self._pan))
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._pan_drag is not None:
            start, pan0 = self._pan_drag
            self._pan = pan0 - (pos - start) / self._current_scale()
            self._clamp_pan()
            self._view_changed()
            return
        if self._drag is None:
            if not self._pick_mode:
                hit = self._hit(pos)
                if hit is None and self._scale is not None:
                    self.setCursor(Qt.CursorShape.OpenHandCursor)
                else:
                    self._update_cursor(hit)
            return
        hit, start, (x0, y0, x1, y1) = self._drag
        ir = self._image_rect()
        dx = (pos.x() - start.x()) / ir.width()
        dy = (pos.y() - start.y()) / ir.height()
        if hit == "move":
            w, h = x1 - x0, y1 - y0
            nx0 = min(max(x0 + dx, 0.0), 1.0 - w)
            ny0 = min(max(y0 + dy, 0.0), 1.0 - h)
            x0, y0, x1, y1 = nx0, ny0, nx0 + w, ny0 + h
        else:
            if "l" in hit:
                x0 = min(max(x0 + dx, 0.0), x1 - MIN_CROP)
            if "r" in hit:
                x1 = max(min(x1 + dx, 1.0), x0 + MIN_CROP)
            if "t" in hit:
                y0 = min(max(y0 + dy, 0.0), y1 - MIN_CROP)
            if "b" in hit:
                y1 = max(min(y1 + dy, 1.0), y0 + MIN_CROP)
        self._crop = (x0, y0, x1, y1)
        self.update()
        self.cropChanging.emit(self._crop)

    def mouseReleaseEvent(self, e):
        if self._pan_drag is not None:
            self._pan_drag = None
            self.setCursor(Qt.CursorShape.CrossCursor if self._pick_mode
                           else Qt.CursorShape.OpenHandCursor)
            return
        if self._drag is not None and e.button() == Qt.MouseButton.LeftButton:
            self._drag = None
            self.cropEdited.emit(self._crop)

    def _update_cursor(self, hit):
        shapes = {
            "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
            "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
            "lt": Qt.CursorShape.SizeFDiagCursor, "rb": Qt.CursorShape.SizeFDiagCursor,
            "rt": Qt.CursorShape.SizeBDiagCursor, "lb": Qt.CursorShape.SizeBDiagCursor,
            "move": Qt.CursorShape.SizeAllCursor,
        }
        self.setCursor(shapes.get(hit, Qt.CursorShape.ArrowCursor))
