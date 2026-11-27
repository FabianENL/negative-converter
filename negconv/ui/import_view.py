"""Importscherm: foto's (RAW/JPG/TIFF) selecteren."""
from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
    QVBoxLayout, QWidget,
)

from ..imageio import BITMAP_EXTS, RAW_EXTS, is_supported, load_thumbnail
from .canvas import numpy_to_qimage
from .workers import TaskRunner

THUMB = 180


def _file_filter() -> str:
    raw = " ".join(f"*{e}" for e in sorted(RAW_EXTS))
    bmp = " ".join(f"*{e}" for e in sorted(BITMAP_EXTS))
    return f"Alle foto's ({raw} {bmp});;RAW ({raw});;JPG/TIFF/PNG ({bmp});;Alle bestanden (*)"


class ImportView(QWidget):
    startRequested = Signal(int)
    liveRequested = Signal(str)  # map

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._items: dict[str, QListWidgetItem] = {}
        self._thumbs = TaskRunner(max_threads=3, parent=self)
        self._thumbs.finished.connect(self._on_thumb)
        self._last_dir = os.path.expanduser("~")

        title = QLabel("Foto's importeren")
        title.setStyleSheet("font-size: 20px; font-weight: 600;")
        hint = QLabel("Voeg RAW-bestanden of JPG's van je negatieven toe. Slepen en neerzetten kan ook.")
        hint.setStyleSheet("color: #9a9a9a;")

        add_btn = QPushButton("Foto's toevoegen…")
        add_dir_btn = QPushButton("Map toevoegen…")
        live_btn = QPushButton("●  Live mode…")
        live_btn.setStyleSheet("color: #e0a030; font-weight: 600;")
        live_btn.setToolTip("Kies een map: elke nieuwe foto die daarin verschijnt (bv. vanuit de "
                            "camera-software) komt in de wachtrij van de editor.\n"
                            "Na exporteren gaat een foto uit de wachtrij. Bij RAW+JPG wordt alleen "
                            "de RAW gebruikt.")
        live_btn.clicked.connect(self._choose_live)
        self.remove_btn = QPushButton("Verwijder selectie")
        self.clear_btn = QPushButton("Alles wissen")
        add_btn.clicked.connect(self._choose_files)
        add_dir_btn.clicked.connect(self._choose_dir)
        self.remove_btn.clicked.connect(self._remove_selected)
        self.clear_btn.clicked.connect(self._clear)

        bar = QHBoxLayout()
        for b in (add_btn, add_dir_btn, self.remove_btn, self.clear_btn):
            bar.addWidget(b)
        bar.addStretch()
        bar.addWidget(live_btn)

        self.list = QListWidget()
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setIconSize(QSize(THUMB, THUMB))
        self.list.setGridSize(QSize(THUMB + 24, THUMB + 44))
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setMovement(QListWidget.Movement.Static)
        self.list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.list.setUniformItemSizes(True)
        self.list.setWordWrap(True)
        self.list.itemDoubleClicked.connect(lambda it: self.startRequested.emit(self.list.row(it)))
        self.list.itemSelectionChanged.connect(self._update_state)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self.list, self._remove_selected)

        self.count_label = QLabel()
        self.start_btn = QPushButton("Start bewerken  →")
        self.start_btn.setStyleSheet("font-weight: 600; padding: 8px 18px;")
        self.start_btn.clicked.connect(self._start)
        footer = QHBoxLayout()
        footer.addWidget(self.count_label)
        footer.addStretch()
        footer.addWidget(self.start_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.addWidget(title)
        lay.addWidget(hint)
        lay.addLayout(bar)
        lay.addWidget(self.list, 1)
        lay.addLayout(footer)

        pm = QPixmap(THUMB, int(THUMB * 0.66))
        pm.fill(QColor(50, 50, 54))
        self._placeholder_icon = QIcon(pm)
        self._update_state()

    # ------------------------------------------------------------------ publiek
    def paths(self) -> list[str]:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]

    def add_paths(self, paths):
        files = []
        for p in paths:
            if os.path.isdir(p):
                for root, _, names in os.walk(p):
                    files += [os.path.join(root, n) for n in sorted(names)]
            else:
                files.append(p)
        for f in files:
            f = os.path.normpath(f)
            if not is_supported(f) or f in self._items:
                continue
            item = QListWidgetItem(self._placeholder_icon, os.path.basename(f))
            item.setData(Qt.ItemDataRole.UserRole, f)
            item.setToolTip(f)
            self.list.addItem(item)
            self._items[f] = item
            self._thumbs.submit(f, load_thumbnail, f, THUMB * 2)
        self._update_state()

    # ------------------------------------------------------------------ intern
    def _choose_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Foto's kiezen", self._last_dir, _file_filter())
        if files:
            self._last_dir = os.path.dirname(files[0])
            self.add_paths(files)

    def _choose_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Map kiezen", self._last_dir)
        if d:
            self._last_dir = d
            self.add_paths([d])

    def _choose_live(self):
        d = QFileDialog.getExistingDirectory(self, "Map kiezen voor live mode", self._last_dir)
        if d:
            self._last_dir = d
            self.liveRequested.emit(os.path.normpath(d))

    def _remove_selected(self):
        for item in self.list.selectedItems():
            self._items.pop(item.data(Qt.ItemDataRole.UserRole), None)
            self.list.takeItem(self.list.row(item))
        self._update_state()

    def _clear(self):
        self.list.clear()
        self._items.clear()
        self._update_state()

    def _start(self):
        rows = sorted(self.list.row(i) for i in self.list.selectedItems())
        self.startRequested.emit(rows[0] if rows else 0)

    def _on_thumb(self, path, arr):
        item = self._items.get(path)
        if item is not None:
            item.setIcon(QIcon(QPixmap.fromImage(numpy_to_qimage(arr))))

    def _update_state(self):
        n = self.list.count()
        word = "foto" if n == 1 else "foto's"
        self.count_label.setText(f"{n} {word} geïmporteerd")
        self.start_btn.setEnabled(n > 0)
        self.remove_btn.setEnabled(bool(self.list.selectedItems()))
        self.clear_btn.setEnabled(n > 0)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.add_paths([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])
