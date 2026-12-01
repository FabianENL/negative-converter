"""Importscherm: foto's (RAW/JPG/TIFF) selecteren.

Mappen worden niet platgeslagen: een toegevoegde map toont zijn foto's plus een tegel per
submap (dubbelklik = openen, ↑ Omhoog / padbalk = terug). "Start bewerken" neemt de foto's
uit de map die je bekijkt.
"""
from __future__ import annotations

import html
import os

from PySide6.QtCore import QRectF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPainterPath, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
    QVBoxLayout, QWidget,
)

from ..imageio import BITMAP_EXTS, RAW_EXTS, ext_of, is_raw, is_supported, load_thumbnail
from .canvas import numpy_to_qimage
from .workers import TaskRunner

THUMB = 180
ROLE_PATH = Qt.ItemDataRole.UserRole
ROLE_IS_DIR = Qt.ItemDataRole.UserRole + 1

# Sorteren: (sleutel in QSettings, tekst in de keuzelijst)
SORT_MODES = [("added", "Toegevoegd"), ("name", "Naam"), ("type", "Bestandstype")]
_BITMAP_ORDER = {".jpg": 0, ".jpeg": 0, ".tif": 1, ".tiff": 1, ".png": 2}


def sort_key(mode: str, path: str, added_index: int):
    """Volgorde van de foto's. Bestandstype: eerst RAW, dan JPG, TIFF, PNG; binnen een
    type op naam (DSC08570.ARW, DSC08571.ARW, …, DSC08570.JPG, …)."""
    name = os.path.basename(path).lower()
    if mode == "name":
        return (name, added_index)
    if mode == "type":
        ext = ext_of(path)
        group = (0, ext) if is_raw(path) else (1, _BITMAP_ORDER.get(ext, 9), ext)
        return (group, name, added_index)
    return (added_index,)


def _file_filter() -> str:
    raw = " ".join(f"*{e}" for e in sorted(RAW_EXTS))
    bmp = " ".join(f"*{e}" for e in sorted(BITMAP_EXTS))
    return f"Alle foto's ({raw} {bmp});;RAW ({raw});;JPG/TIFF/PNG ({bmp});;Alle bestanden (*)"


def _n_photos(n: int) -> str:
    return f"{n} foto" if n == 1 else f"{n} foto's"


def has_photos(d: str) -> bool:
    """Staat er ergens in deze map (of dieper) een foto?"""
    try:
        for _root, _dirs, names in os.walk(d):
            if any(is_supported(n) for n in names):
                return True
    except OSError:
        pass
    return False


def list_dir(d: str) -> tuple[list[str], list[str]]:
    """(submappen met foto's, foto's direct in deze map), beide op naam."""
    try:
        entries = sorted(os.scandir(d), key=lambda e: e.name.lower())
    except OSError:
        return [], []
    dirs = [os.path.normpath(e.path) for e in entries if e.is_dir() and has_photos(e.path)]
    files = [os.path.normpath(e.path) for e in entries if e.is_file() and is_supported(e.name)]
    return dirs, files


def _folder_icon() -> QIcon:
    """Eenvoudige map-tekening in de stijl van de app (geen systeemicoon: dat is klein/wazig)."""
    w, h = THUMB, int(THUMB * 0.66)
    pm = QPixmap(w, h)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    tab = QPainterPath()
    tab.addRoundedRect(QRectF(w * 0.12, h * 0.10, w * 0.32, h * 0.22), 6, 6)
    p.fillPath(tab, QColor(176, 132, 52))
    body = QPainterPath()
    body.addRoundedRect(QRectF(w * 0.12, h * 0.20, w * 0.76, h * 0.70), 8, 8)
    p.fillPath(body, QColor(214, 162, 64))
    p.end()
    return QIcon(pm)


class ImportView(QWidget):
    startRequested = Signal(int)  # index in paths()
    liveRequested = Signal(str)   # map
    rollRequested = Signal(object)  # live.Roll: foto's uit <rol>/scans bewerken

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._roots: list[str] = []          # wat je hebt toegevoegd (bestanden en mappen)
        self._excluded: set[str] = set()     # weggehaald binnen een toegevoegde map
        self._cwd: str | None = None         # map die je bekijkt; None = "Alles"
        self._icons: dict[str, QIcon] = {}   # geladen miniaturen
        self._pending: set[str] = set()
        self._thumbs = TaskRunner(max_threads=3, parent=self)
        self._thumbs.finished.connect(self._on_thumb)
        self._thumbs.failed.connect(lambda path, _msg: self._pending.discard(path))
        self._last_dir = os.path.expanduser("~")

        title = QLabel("Foto's importeren")
        title.setStyleSheet("font-size: 20px; font-weight: 600;")
        hint = QLabel("Voeg RAW-bestanden of JPG's van je negatieven toe. Slepen en neerzetten kan ook. "
                      "Submappen verschijnen als map: dubbelklik om te openen.")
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
        roll_btn = QPushButton("🎞  Filmrol openen…")
        roll_btn.setToolTip("Kies de map van een filmrol: de foto's in 'scans' gaan direct de "
                            "editor in,\nexport gaat standaard naar 'export' van de rol.")
        roll_btn.clicked.connect(self._choose_roll)
        self.remove_btn = QPushButton("Verwijder selectie")
        self.remove_btn.setToolTip("Uit het overzicht halen (de bestanden blijven gewoon staan).")
        self.clear_btn = QPushButton("Alles wissen")
        add_btn.clicked.connect(self._choose_files)
        add_dir_btn.clicked.connect(self._choose_dir)
        self.remove_btn.clicked.connect(self._remove_selected)
        self.clear_btn.clicked.connect(self._clear)

        self.sort_box = QComboBox()
        for key, label in SORT_MODES:
            self.sort_box.addItem(label, key)
        saved = QSettings().value("import/sort", "added", type=str)
        self.sort_box.setCurrentIndex(
            next((i for i, (k, _) in enumerate(SORT_MODES) if k == saved), 0))
        self.sort_box.setToolTip("Volgorde van de foto's, ook in de editor en de filmstrook.\n"
                                 "Bestandstype: eerst RAW, dan JPG, TIFF en PNG (binnen een type op naam).\n"
                                 "Mappen staan altijd vooraan, op naam.")
        self.sort_box.currentIndexChanged.connect(self._on_sort_changed)

        bar = QHBoxLayout()
        for b in (add_btn, add_dir_btn, self.remove_btn, self.clear_btn):
            bar.addWidget(b)
        bar.addSpacing(16)
        bar.addWidget(QLabel("Sorteren:"))
        bar.addWidget(self.sort_box)
        bar.addStretch()
        bar.addWidget(roll_btn)
        bar.addWidget(live_btn)

        # padbalk: ↑ Omhoog + "Alles › map › submap" (klikbaar)
        self.up_btn = QPushButton("↑  Omhoog")
        self.up_btn.setToolTip("Naar de bovenliggende map (Backspace)")
        self.up_btn.clicked.connect(self.go_up)
        self.crumbs = QLabel()
        self.crumbs.setTextFormat(Qt.TextFormat.RichText)
        self.crumbs.linkActivated.connect(self._on_crumb)
        crumb_bar = QHBoxLayout()
        crumb_bar.addWidget(self.up_btn)
        crumb_bar.addWidget(self.crumbs, 1)

        self.list = QListWidget()
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setIconSize(QSize(THUMB, THUMB))
        self.list.setGridSize(QSize(THUMB + 24, THUMB + 44))
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setMovement(QListWidget.Movement.Static)
        self.list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.list.setUniformItemSizes(True)
        self.list.setWordWrap(True)
        self.list.itemDoubleClicked.connect(self._on_double_click)
        self.list.itemSelectionChanged.connect(self._update_state)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self.list, self._remove_selected)
        QShortcut(QKeySequence(Qt.Key.Key_Backspace), self.list, self.go_up)

        self.count_label = QLabel()
        self.start_btn = QPushButton("Start bewerken  →")
        self.start_btn.setStyleSheet("font-weight: 600; padding: 8px 18px;")
        self.start_btn.setToolTip("Bewerk de foto's in deze map (submappen niet).")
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
        lay.addLayout(crumb_bar)
        lay.addWidget(self.list, 1)
        lay.addLayout(footer)

        pm = QPixmap(THUMB, int(THUMB * 0.66))
        pm.fill(QColor(50, 50, 54))
        self._placeholder_icon = QIcon(pm)
        self._folder_icon = _folder_icon()
        self._refresh()

    # ------------------------------------------------------------------ publiek
    def paths(self) -> list[str]:
        """De foto's in de map die je bekijkt, in de getoonde volgorde (geen mappen)."""
        return [self.list.item(i).data(ROLE_PATH) for i in range(self.list.count())
                if not self.list.item(i).data(ROLE_IS_DIR)]

    def current_dir(self) -> str | None:
        return self._cwd

    def add_paths(self, paths):
        was_empty = not self._roots
        added = []
        for p in paths:
            p = os.path.normpath(p)
            if p in self._roots:
                continue
            if os.path.isdir(p) or is_supported(p):
                self._roots.append(p)
                self._excluded.discard(p)
                added.append(p)
        # één map toegevoegd aan een leeg overzicht: meteen openen
        if was_empty and len(added) == 1 and os.path.isdir(added[0]):
            self.open_dir(added[0])
        else:
            self._refresh()

    def open_dir(self, d: str | None):
        self._cwd = os.path.normpath(d) if d else None
        self._refresh()
        self.list.scrollToTop()

    def go_up(self):
        if self._cwd is None:
            return
        if self._cwd in self._roots:
            self.open_dir(None)
            return
        parent = os.path.dirname(self._cwd)
        self.open_dir(parent if parent and parent != self._cwd else None)

    # ------------------------------------------------------------------ intern
    def _entries(self) -> tuple[list[str], list[str]]:
        """(mappen, foto's) voor de map die je bekijkt, zonder weggehaalde."""
        if self._cwd is None:
            dirs = [p for p in self._roots if os.path.isdir(p)]
            files = [p for p in self._roots if not os.path.isdir(p)]
        else:
            dirs, files = list_dir(self._cwd)
        return ([d for d in dirs if d not in self._excluded],
                [f for f in files if f not in self._excluded])

    def _order(self, files: list[str]) -> list[str]:
        mode = self.sort_box.currentData()
        if self._cwd is None:  # "Toegevoegd": volgorde van toevoegen
            idx = {p: i for i, p in enumerate(self._roots)}
        else:                  # binnen een map: op naam
            idx = {p: i for i, p in enumerate(files)}
        return sorted(files, key=lambda p: sort_key(mode, p, idx.get(p, 0)))

    def _refresh(self):
        """Overzicht opnieuw opbouwen voor de huidige map; selectie blijft behouden."""
        if self._cwd is not None and not os.path.isdir(self._cwd):
            self._cwd = None  # map bestaat niet meer
        selected = {it.data(ROLE_PATH) for it in self.list.selectedItems()}
        dirs, files = self._entries()
        self.list.blockSignals(True)
        self.list.clear()
        for d in dirs:
            sub_dirs, sub_files = list_dir(d)
            n = len(sub_files)
            extra = f" + {len(sub_dirs)} {'map' if len(sub_dirs) == 1 else 'mappen'}" if sub_dirs else ""
            item = QListWidgetItem(self._folder_icon,
                                   f"{os.path.basename(d) or d} · {_n_photos(n)}{extra}")
            item.setData(ROLE_PATH, d)
            item.setData(ROLE_IS_DIR, True)
            item.setToolTip(f"{d}\nDubbelklik om te openen")
            self.list.addItem(item)
            item.setSelected(d in selected)
        for f in self._order(files):
            item = QListWidgetItem(self._icons.get(f, self._placeholder_icon), os.path.basename(f))
            item.setData(ROLE_PATH, f)
            item.setData(ROLE_IS_DIR, False)
            item.setToolTip(f)
            self.list.addItem(item)
            item.setSelected(f in selected)
            if f not in self._icons and f not in self._pending:
                self._pending.add(f)
                self._thumbs.submit(f, load_thumbnail, f, THUMB * 2)
        self.list.blockSignals(False)
        self._update_crumbs()
        self._update_state()

    def _crumb_chain(self) -> list[tuple[str | None, str]]:
        """[(map of None, tekst), …] van "Alles" tot de huidige map."""
        chain: list[tuple[str | None, str]] = []
        d = self._cwd
        while d is not None:
            chain.append((d, os.path.basename(d) or d))
            if d in self._roots:
                break
            parent = os.path.dirname(d)
            if not parent or parent == d:
                break
            d = parent
        chain.append((None, "Alles"))
        return chain[::-1]

    def _update_crumbs(self):
        chain = self._crumb_chain()
        parts = []
        for i, (_d, label) in enumerate(chain):
            text = html.escape(label)
            if i == len(chain) - 1:
                parts.append(f"<b>{text}</b>")
            else:
                parts.append(f"<a href='{i}' style='color:#e0a030; text-decoration:none'>{text}</a>")
        self._chain = chain
        self.crumbs.setText(" &nbsp;›&nbsp; ".join(parts))
        self.up_btn.setEnabled(self._cwd is not None)

    def _on_crumb(self, link: str):
        self.open_dir(self._chain[int(link)][0])

    def _on_double_click(self, item: QListWidgetItem):
        path = item.data(ROLE_PATH)
        if item.data(ROLE_IS_DIR):
            self.open_dir(path)
        else:
            self.startRequested.emit(self.paths().index(path))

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

    def _choose_roll(self):
        from .roll_dialog import choose_roll
        roll = choose_roll(self, "Filmrol openen", create_ok=False)
        if roll is not None:
            self.rollRequested.emit(roll)

    def _on_sort_changed(self, _i):
        QSettings().setValue("import/sort", self.sort_box.currentData())
        self._refresh()

    def _remove_selected(self):
        """Uit het overzicht halen; bestanden op schijf blijven staan."""
        for item in self.list.selectedItems():
            path = item.data(ROLE_PATH)
            if path in self._roots:
                self._roots.remove(path)
            else:
                self._excluded.add(path)
        self._refresh()

    def _clear(self):
        self._roots.clear()
        self._excluded.clear()
        self._cwd = None
        self._refresh()

    def _start(self):
        photos = self.paths()
        sel = [it.data(ROLE_PATH) for it in self.list.selectedItems() if not it.data(ROLE_IS_DIR)]
        first = min((photos.index(p) for p in sel), default=0)
        self.startRequested.emit(first)

    def _on_thumb(self, path, arr):
        self._pending.discard(path)
        icon = QIcon(QPixmap.fromImage(numpy_to_qimage(arr)))
        self._icons[path] = icon
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.data(ROLE_PATH) == path:
                item.setIcon(icon)
                break

    def _update_state(self):
        n_photos = len(self.paths())
        n_dirs = self.list.count() - n_photos
        photo_txt = _n_photos(n_photos)
        dir_txt = f", {n_dirs} {'map' if n_dirs == 1 else 'mappen'}" if n_dirs else ""
        where = "hier" if self._cwd is not None else "in het overzicht"
        self.count_label.setText(f"{photo_txt}{dir_txt} {where}")
        self.start_btn.setEnabled(n_photos > 0)
        self.remove_btn.setEnabled(bool(self.list.selectedItems()))
        self.clear_btn.setEnabled(bool(self._roots))

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.add_paths([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])
