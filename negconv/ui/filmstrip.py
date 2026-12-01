"""Filmstrook onderin de editor: alle foto's (negatieven) als kleine plaatjes, klik = openen."""
from __future__ import annotations

import os

import numpy as np
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem

from ..imageio import load_thumbnail
from ..processing import oriented
from .canvas import numpy_to_qimage
from .workers import TaskRunner

ICON_W, ICON_H = 108, 72          # vak voor het plaatje (3:2); staand past er ook in
CELL_W, CELL_H = ICON_W + 14, ICON_H + 26
LOAD_SIZE = 240                   # grootte van de geladen thumbnail (lange zijde)

_STYLE = """
QListWidget { background: #202023; border: 1px solid #3a3a3e; }
QListWidget::item { color: #9a9a9a; border: 2px solid transparent; border-radius: 3px; }
QListWidget::item:hover { background: #2e2e33; }
QListWidget::item:selected { background: #3a3326; border: 2px solid #e0a030; color: #e8e8e8; }
"""


class FilmStrip(QListWidget):
    """Horizontale rij met de negatieven. De thumbnail is het ingebouwde voorbeeld uit de
    RAW (dus het oranje negatief), gedraaid zoals de foto in de editor."""

    photoClicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setWrapping(False)
        self.setMovement(QListWidget.Movement.Static)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setIconSize(QSize(ICON_W, ICON_H))
        self.setGridSize(QSize(CELL_W, CELL_H))
        self.setUniformItemSizes(True)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # PageUp/PageDown e.d. blijven van de editor
        self.setStyleSheet(_STYLE)
        sb = self.horizontalScrollBar().sizeHint().height()
        self.setFixedHeight(CELL_H + sb + 8)
        self.itemClicked.connect(lambda it: self.photoClicked.emit(self.row(it)))

        self._paths: list[str] = []
        self._rots: list[tuple[int, bool]] = []  # (draaiing, gespiegeld)
        self._arrays: dict[str, np.ndarray] = {}    # geladen thumbnails (ongedraaid)
        self._pending: set[str] = set()
        self._loader = TaskRunner(max_threads=2, parent=self)
        self._loader.finished.connect(self._on_loaded)
        self._loader.failed.connect(lambda path, _msg: self._pending.discard(path))
        pm = QPixmap(ICON_W, ICON_H)
        pm.fill(QColor(50, 50, 54))
        self._placeholder = QIcon(pm)

    # ------------------------------------------------------------------ publiek
    def set_photos(self, items: list[tuple[str, int, bool]], current: int):
        """items: (pad, draaiing, gespiegeld) per foto in volgorde; current: huidige foto."""
        paths = [p for p, _, _ in items]
        rots = [(r % 4, bool(f)) for _, r, f in items]
        if paths != self._paths:
            self._rebuild(paths, rots)
        elif rots != self._rots:
            for i, (old, new) in enumerate(zip(self._rots, rots)):
                if old != new:
                    self._rots[i] = new
                    self._set_icon(i)
        if 0 <= current < self.count():
            self.blockSignals(True)
            self.setCurrentRow(current)
            self.blockSignals(False)
            self.scrollToItem(self.item(current), QAbstractItemView.ScrollHint.PositionAtCenter)

    # ------------------------------------------------------------------ intern
    def _rebuild(self, paths: list[str], rots: list[int]):
        keep = set(paths)
        for p in list(self._arrays):
            if p not in keep:
                del self._arrays[p]
        self.blockSignals(True)
        self.clear()
        self._paths, self._rots = list(paths), list(rots)
        for i, path in enumerate(paths):
            item = QListWidgetItem(self._placeholder, os.path.splitext(os.path.basename(path))[0])
            item.setToolTip(path)
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            self.addItem(item)
            if path in self._arrays:
                self._set_icon(i)
            elif path not in self._pending:
                self._pending.add(path)
                self._loader.submit(path, load_thumbnail, path, LOAD_SIZE)
        self.blockSignals(False)

    def _set_icon(self, i: int):
        arr = self._arrays.get(self._paths[i])
        if arr is None:
            return
        rot, flip = self._rots[i]
        img = oriented(arr, rot, flip)
        self.item(i).setIcon(QIcon(QPixmap.fromImage(numpy_to_qimage(img))))

    def _on_loaded(self, path, arr):
        self._pending.discard(path)
        if path not in self._paths:
            return  # intussen uit de lijst (live mode: geëxporteerd)
        self._arrays[path] = arr
        self._set_icon(self._paths.index(path))

    def wheelEvent(self, e):
        # gewoon scrollwiel = horizontaal door de strook
        d = e.angleDelta()
        step = d.y() if abs(d.y()) >= abs(d.x()) else d.x()
        bar = self.horizontalScrollBar()
        bar.setValue(bar.value() - step)
        e.accept()
