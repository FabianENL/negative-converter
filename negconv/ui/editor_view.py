"""Bewerkscherm: links negatief (met uitsnede + pipet), rechts positief."""
from __future__ import annotations

import os
import time
from collections import OrderedDict
from dataclasses import dataclass, fields, replace

from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout,
    QInputDialog, QLabel,
    QMenu, QMessageBox, QProgressDialog, QPushButton, QScrollArea, QSizePolicy, QSlider, QSplitter,
    QStyle, QStyleOptionSlider, QToolButton, QVBoxLayout, QWidget,
)

import cv2
import numpy as np

from .. import processing as proc
from ..imageio import bitmap_clipped, full_size, is_raw, load_full, load_working
from .canvas import ImageCanvas
from .curve_widget import CurveEditor
from .filmstrip import FilmStrip
from ..export import output_paths
from ..live import Roll, move_to_trash, restore_from_trash
from .roll_dialog import RollDialog, choose_roll
from ..templates import TemplateStore, apply_template
from .export_dialog import ExportDialog, ExportThread
from .workers import TaskRunner

CACHE_SIZE = 6
LIVE_LABEL_MAX = 420  # px; langere rolnaam (tweede rij) wordt ingekort met "…"
UNDO_LIMIT = 100
MERGE_SECONDS = 1.0  # snelle opeenvolgende wijzigingen van hetzelfde soort = één stap


@dataclass
class Photo:
    path: str
    settings: proc.EditSettings


def _panel(title: str, canvas: QWidget) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(4)
    lbl = QLabel(title)
    lbl.setStyleSheet("color: #bbb; font-weight: 600; padding-left: 4px;")
    lay.addWidget(lbl)
    lay.addWidget(canvas, 1)
    return w


def _load_working_and_size(path: str):
    return load_working(path), full_size(path)


def _render_detail(which: str, full_rot: np.ndarray, region, s: proc.EditSettings,
                   pp: proc.PositiveParams, show_wb: bool, ref: np.ndarray):
    """Rendert een stuk van het beeld op volle resolutie (voor inzoomen tot 100%+).

    region is genormaliseerd t.o.v. wat het canvas toont: het hele negatief, of de
    uitsnede bij het positief. Geeft (uint8 beeld, exact gerenderd gebied) terug.
    """
    H, W = full_rot.shape[:2]
    if which == "neg":
        ox, oy, cw, ch = 0, 0, W, H
    else:
        cx0, cy0, cx1, cy1 = proc.crop_pixels(full_rot.shape, s.crop)
        ox, oy, cw, ch = cx0, cy0, cx1 - cx0, cy1 - cy0
    x0, x1 = int(region[0] * cw), max(int(np.ceil(region[2] * cw)), int(region[0] * cw) + 1)
    y0, y1 = int(region[1] * ch), max(int(np.ceil(region[3] * ch)), int(region[1] * ch) + 1)
    if which == "neg":
        sub = np.ascontiguousarray(full_rot[oy + y0:oy + y1, ox + x0:ox + x1])
        out = proc.render_negative(sub, s.film_base if show_wb else None, ref=ref)
    else:
        out = proc.render_positive_region(full_rot, ox + x0, oy + y0, ox + x1, oy + y1,
                                          s.film_base, pp, s, fast=True,
                                          bounds=(cx0, cy0, cx1, cy1))
    return out, (x0 / cw, y0 / ch, x1 / cw, y1 / ch)


_SLIDER_STYLE = """
QSlider::groove:horizontal {{ height: 4px; border-radius: 2px; background: {groove}; }}
QSlider::handle:horizontal {{ background: {handle}; border: 1px solid #222; width: 10px;
    margin: -5px 0; border-radius: 5px; }}
QSlider::handle:horizontal:hover {{ background: {hover}; }}
"""
_HANDLE = ("#d0d0d0", "#ffffff")
_HANDLE_ARMED = ("#e0a030", "#f2b850")  # ontgrendeld voor scrollen (accentkleur van het thema)
_GROOVE_PLAIN = "#5a5a5e"
_GROOVE_TEMP = "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4f7fd6, stop:0.5 #9a9a9a, stop:1 #e2c13c)"
_GROOVE_TINT = "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4fb85a, stop:0.5 #9a9a9a, stop:1 #c552c0)"


class _DisarmFilter(QObject):
    """Ontgrendelde slider weer vergrendelen bij een klik ergens anders of Escape."""

    def eventFilter(self, obj, e):
        armed = WheelLockSlider.armed
        if armed is not None:
            t = e.type()
            if t == QEvent.Type.Wheel:
                armed.wheel_step(e)  # ontgrendeld: scrollen past altijd deze slider aan,
                return True      # waar de muis ook staat
            # Alleen widgets: een klik komt eerst binnen bij het venster (QWindow) en pas
            # daarna bij de slider — anders zou een klik op het bolletje eerst vergrendelen
            # en de slider zichzelf daarna weer ontgrendelen.
            if (t in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)
                    and obj.isWidgetType() and obj is not armed):
                armed.set_armed(False)
            elif (t in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride)
                  and e.key() == Qt.Key.Key_Escape):
                armed.set_armed(False)
        return False


class WheelLockSlider(QSlider):
    """Slider die alleen op het scrollwiel reageert na één klik op het bolletje.

    Zo verschuif je niet per ongeluk een waarde als je door het paneel scrolt.
    Ontgrendeld = oranje bolletje; klik ergens anders of Escape vergrendelt weer.
    Er is steeds hooguit één slider ontgrendeld.
    """

    armed: "WheelLockSlider | None" = None
    _filter: _DisarmFilter | None = None

    def __init__(self, groove: str):
        super().__init__(Qt.Orientation.Horizontal)
        self._groove = groove
        self._wheel_rest = 0.0  # restje van touchpad-scrollen (kleiner dan één stap)
        self._apply_style(False)
        if WheelLockSlider._filter is None:
            WheelLockSlider._filter = _DisarmFilter()
            QApplication.instance().installEventFilter(WheelLockSlider._filter)

    def _apply_style(self, on: bool):
        handle, hover = _HANDLE_ARMED if on else _HANDLE
        self.setStyleSheet(_SLIDER_STYLE.format(groove=self._groove, handle=handle, hover=hover))

    def set_armed(self, on: bool):
        cur = WheelLockSlider.armed
        if on and cur is not None and cur is not self:
            cur.set_armed(False)
        if on == (cur is self):
            return
        WheelLockSlider.armed = self if on else None
        self._wheel_rest = 0.0
        self._apply_style(on)

    def _on_handle(self, pos) -> bool:
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        hit = self.style().hitTestComplexControl(QStyle.ComplexControl.CC_Slider, opt, pos, self)
        return hit == QStyle.SubControl.SC_SliderHandle

    def mousePressEvent(self, e):
        # klik op het bolletje = aan/uit; elders op de groef = vergrendelen
        on_handle = (e.button() == Qt.MouseButton.LeftButton
                     and self._on_handle(e.position().toPoint()))
        self.set_armed(on_handle and WheelLockSlider.armed is not self)
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        # dubbelklik = terug naar standaard en vergrendelen
        self.set_armed(False)
        if self.on_double_click is not None:
            self.on_double_click()

    on_double_click = None  # wordt ingesteld door LabeledSlider

    def wheelEvent(self, e):
        if WheelLockSlider.armed is not self:
            e.ignore()  # doorgeven: het paneel scrolt gewoon
            return
        self.wheel_step(e)

    def wheel_step(self, e):
        """Waarde aanpassen met het scrollwiel (ook als de muis elders staat)."""
        step = max(1, (self.maximum() - self.minimum()) // 200)  # -100..100: 1 per klik
        self._wheel_rest += e.angleDelta().y() / 120.0
        n = int(self._wheel_rest)
        if n:
            self._wheel_rest -= n
            self.setValue(self.value() + n * step)
        e.accept()

    def hideEvent(self, e):
        self.set_armed(False)
        super().hideEvent(e)


def _apply_all_menu(widget: QWidget, text: str, callback, pos) -> None:
    """Rechtsklikmenu met één actie: deze ene instelling op alle foto's toepassen."""
    menu = QMenu(widget)
    menu.addAction(text).triggered.connect(lambda _checked=False: callback())
    menu.exec(pos)


class LabeledSlider(QWidget):
    """Slider met naam en waarde; waarde = int / scale. Dubbelklik = standaardwaarde.

    fmt: format-string voor de waarde, of een functie waarde -> tekst.
    """

    def __init__(self, name, lo, hi, scale, fmt, on_change, default: float = 0.0,
                 groove: str = _GROOVE_PLAIN):
        super().__init__()
        self.scale, self.fmt = scale, fmt
        self.name = name
        self.apply_all = None  # rechtsklik: "op alle foto's toepassen" (ingesteld door de editor)
        self.slider = WheelLockSlider(groove)
        self.slider.setRange(lo, hi)
        self.value_lbl = QLabel()
        self.value_lbl.setMinimumWidth(44)
        self.value_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        name_lbl = QLabel(name)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(1)
        grid.addWidget(name_lbl, 0, 0)
        grid.addWidget(self.value_lbl, 0, 1)
        grid.addWidget(self.slider, 1, 0, 1, 2)
        self.slider.valueChanged.connect(lambda v: (self._show(v), on_change(v / scale)))
        self.slider.on_double_click = lambda: self.slider.setValue(round(default * scale))
        # zoals Lightroom: ook dubbelklik op de naam
        name_lbl.mouseDoubleClickEvent = lambda _e: self.slider.on_double_click()
        self._show(0)

    def contextMenuEvent(self, e):
        if self.apply_all is not None:
            _apply_all_menu(self, f"{self.name} ({self.value_lbl.text()}) op alle foto's toepassen",
                            self.apply_all, e.globalPos())

    def _show(self, v):
        val = v / self.scale
        self.value_lbl.setText(self.fmt(val) if callable(self.fmt) else self.fmt.format(val))

    def set_value(self, value: float):
        self.slider.blockSignals(True)
        self.slider.setValue(round(value * self.scale))
        self.slider.blockSignals(False)
        self._show(self.slider.value())


def _int_fmt(v: float) -> str:
    """-1..1 tonen als -100..+100, zoals Lightroom."""
    n = round(v * 100)
    return f"{n:+d}" if n else "0"


class Section(QWidget):
    """Inklapbaar paneel met kop (zoals de panelen in Lightroom)."""

    def __init__(self, title: str, content: QWidget, expanded: bool = True):
        super().__init__()
        self.btn = QToolButton()
        self.btn.setText(title)
        self.btn.setCheckable(True)
        self.btn.setChecked(expanded)
        self.btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn.setStyleSheet("QToolButton { border: none; font-weight: 600; padding: 4px 0; }")
        self.btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.content = content
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet("color: #444;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(line)
        lay.addWidget(self.btn)
        lay.addWidget(content)
        self.btn.toggled.connect(self._toggle)
        self._toggle(expanded)

    def _toggle(self, on):
        self.btn.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.content.setVisible(on)


def _subhead(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet("color: #8a8a8a; font-size: 11px; padding-top: 6px;")
    return lbl


_STEP_NUM_STYLE = ("QLabel {{ background: #2a2a2d; border: 1px solid {border}; border-radius: 3px;"
                   " font-size: 14px; font-weight: 600; }}")
_STEP_ARROW_STYLE = ("QToolButton { border: 1px solid #4a4a4e; border-radius: 3px; background: #3a3a3e; }"
                     "QToolButton:hover { background: #4a4a50; }"
                     "QToolButton:pressed { background: #5a5a60; }")


class _StepNumber(QLabel):
    """Het getal in een StepBox. Klik = scrollwiel aan/uit (oranje rand), net als het
    bolletje van een slider; dubbelklik = terug naar 0. Deelt WheelLockSlider.armed, zodat
    er steeds hooguit één regelaar op het scrollwiel reageert."""

    def __init__(self, box: "StepBox"):
        super().__init__("0")
        self.box = box
        self._wheel_rest = 0.0
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedSize(46, 26)
        self._apply_style(False)
        if WheelLockSlider._filter is None:
            WheelLockSlider._filter = _DisarmFilter()
            QApplication.instance().installEventFilter(WheelLockSlider._filter)

    def _apply_style(self, on: bool):
        self.setStyleSheet(_STEP_NUM_STYLE.format(border=_HANDLE_ARMED[0] if on else "#555"))

    def set_armed(self, on: bool):
        cur = WheelLockSlider.armed
        if on and cur is not None and cur is not self:
            cur.set_armed(False)
        if on == (cur is self):
            return
        WheelLockSlider.armed = self if on else None
        self._wheel_rest = 0.0
        self._apply_style(on)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.set_armed(WheelLockSlider.armed is not self)

    def mouseDoubleClickEvent(self, e):
        self.set_armed(False)
        self.box.step(-self.box.value)

    def wheelEvent(self, e):
        if WheelLockSlider.armed is not self:
            e.ignore()  # doorgeven: het paneel scrolt gewoon
            return
        self.wheel_step(e)

    def wheel_step(self, e):
        self._wheel_rest += e.angleDelta().y() / 120.0
        n = int(self._wheel_rest)
        if n:
            self._wheel_rest -= n
            self.box.step(n)
        e.accept()

    def hideEvent(self, e):
        self.set_armed(False)
        super().hideEvent(e)


class StepBox(QWidget):
    """Blokje met naam, ▲, getal en ▼ (zoals de C/M/Y-toetsen van een labscanner).
    Pijltjes ingedrukt houden = herhalen."""

    def __init__(self, name: str, color: str, lo: int, hi: int, on_change, tip: str = ""):
        super().__init__()
        self.lo, self.hi, self.value = lo, hi, 0
        self.on_change = on_change
        self.name = name
        self.apply_all = None
        name_lbl = QLabel(name)
        name_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name_lbl.setStyleSheet(f"color: {color}; font-weight: 700; font-size: 13px;")
        self.num = _StepNumber(self)
        up, down = QToolButton(), QToolButton()
        for btn, arrow, d in ((up, Qt.ArrowType.UpArrow, 1), (down, Qt.ArrowType.DownArrow, -1)):
            btn.setArrowType(arrow)
            btn.setFixedSize(46, 20)
            btn.setAutoRepeat(True)
            btn.setAutoRepeatDelay(400)
            btn.setAutoRepeatInterval(90)
            btn.setStyleSheet(_STEP_ARROW_STYLE)
            btn.clicked.connect(lambda _=False, d=d: self.step(d))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        for w in (name_lbl, up, self.num, down):
            lay.addWidget(w, 0, Qt.AlignmentFlag.AlignHCenter)
        self.setToolTip((tip + "\n" if tip else "")
                        + "Klik op het getal = scrollwiel aan/uit, dubbelklik = terug naar 0.")

    def contextMenuEvent(self, e):
        if self.apply_all is not None:
            _apply_all_menu(self, f"{self.name} ({self.num.text()}) op alle foto's toepassen",
                            self.apply_all, e.globalPos())

    def step(self, n: int):
        v = int(np.clip(self.value + n, self.lo, self.hi))
        if v != self.value:
            self.set_value(v)
            self.on_change(v)

    def set_value(self, v: int):
        self.value = int(v)
        self.num.setText(f"{self.value:+d}" if self.value else "0")


# (attribuut, naam, kleur, tooltip)
CC_BOXES = [
    ("cc_c", "C", "#3cc8d8", "Cyaan: + = meer cyaan, − = meer rood."),
    ("cc_m", "M", "#d455cf", "Magenta: + = meer magenta, − = meer groen."),
    ("cc_y", "Y", "#e2c13c", "Geel: + = meer geel, − = meer blauw."),
    ("cc_b", "B", "#dddddd", "Belichting: + = lichter, − = donkerder (0,1 stop per stap)."),
]


# (attribuut, naam, groefkleur, tooltip) — volgorde zoals het Basis-paneel van Lightroom
BASIC_SLIDERS = {
    "Witbalans": [
        ("temperature", "Temperatuur", _GROOVE_TEMP, "Links koeler (blauw), rechts warmer (geel)."),
        ("tint", "Tint", _GROOVE_TINT, "Links groener, rechts magenta."),
    ],
    "Toon": [
        ("exposure", "Belichting", _GROOVE_PLAIN, "In stops, zoals langer/korter afdrukken."),
        ("contrast", "Contrast", _GROOVE_PLAIN, ""),
        ("highlights", "Hooglichten", _GROOVE_PLAIN, "Lichte tonen (rond 2/3) lichter/donkerder."),
        ("shadows", "Schaduwen", _GROOVE_PLAIN, "Donkere tonen (rond 1/3) ophalen of verdiepen."),
        ("whites", "Witte kleuren", _GROOVE_PLAIN, "Het witpunt: rechts feller (kan afkappen)."),
        ("blacks", "Zwarte kleuren", _GROOVE_PLAIN, "Het zwartpunt: links dieper zwart."),
    ],
    "Aanwezigheid": [
        ("clarity", "Helderheid", _GROOVE_PLAIN,
         "Lokaal contrast in de middentonen. Links zachter."),
        ("vibrance", "Levendigheid", _GROOVE_PLAIN,
         "Verzadiging vooral van weinig verzadigde kleuren; sterke kleuren blijven."),
        ("saturation", "Verzadiging", _GROOVE_PLAIN, "Alle kleuren evenveel."),
    ],
}
BASIC_ATTRS = [a for group in BASIC_SLIDERS.values() for a, *_ in group]


def _mirror_settings(s: proc.EditSettings, horizontal: bool):
    """Spiegelen in de weergave. Verticaal = horizontaal spiegelen + 180° draaien."""
    s.flip = not s.flip
    if not horizontal:
        s.rotation = (s.rotation + 2) % 4
    if s.crop is not None:
        s.crop = proc.mirror_crop(s.crop, horizontal)


class EditorView(QWidget):
    backRequested = Signal()
    exportTargets = Signal(list)  # bestanden die de export gaat schrijven (live mode negeert ze)
    rollStarted = Signal(object)  # live mode: filmrol (live.Roll) gestart of geopend
    liveForRollRequested = Signal(object)  # geopende rol (live.Roll): live mode aanzetten

    def __init__(self, parent=None):
        super().__init__(parent)
        self.photos: list[Photo] = []
        self.index = 0
        self._cache: OrderedDict[str, object] = OrderedDict()
        self._pending: set[str] = set()
        self._errors: dict[str, str] = {}
        self._loader = TaskRunner(max_threads=2, parent=self)
        self._loader.finished.connect(self._on_loaded)
        self._loader.failed.connect(self._on_load_failed)
        self._full_sizes: dict[str, tuple[int, int]] = {}

        # Volle resolutie van alleen de huidige foto (voor 1:1 inzoomen), op aanvraag geladen
        self._full = None              # (pad, lineair beeld) of None
        self._full_loading = None      # pad dat nu geladen wordt
        self._full_loader = TaskRunner(max_threads=1, parent=self)
        self._full_loader.finished.connect(self._on_full_loaded)
        self._full_loader.failed.connect(self._on_full_failed)
        self._detail_runner = TaskRunner(max_threads=2, parent=self)
        self._detail_runner.finished.connect(self._on_detail_done)
        self._pp = None

        self._rot_img = None
        self._pos_idx = None
        self._pos_stops = 7.0

        # Ongedaan maken: per foto een stapel momentopnames van EditSettings
        self._undo: dict[str, list[proc.EditSettings]] = {}
        self._redo: dict[str, list[proc.EditSettings]] = {}
        self._last_change = (None, None, 0.0)  # (pad, soort, tijd) om stappen samen te voegen
        self._drag_snapshot = None

        self._pos_timer = QTimer(self)
        self._pos_timer.setSingleShot(True)
        self._pos_timer.setInterval(25)
        self._pos_timer.timeout.connect(self._recompute_positive)
        # Kleurruis: eerst direct de zichtbare 100%-uitsnede; het (op 100% onzichtbare)
        # werkbeeld pas na het loslaten van de schuif herberekenen.
        self._chroma_timer = QTimer(self)
        self._chroma_timer.setSingleShot(True)
        self._chroma_timer.setInterval(300)
        self._chroma_timer.timeout.connect(self._recompute_positive)

        self._tone_timer = QTimer(self)
        self._tone_timer.setSingleShot(True)
        self._tone_timer.setInterval(0)
        self._tone_timer.timeout.connect(self._apply_tone)
        self._curve_snapshot = None

        self._build_ui()

    # ================================================================== UI
    def _build_ui(self):
        # --- bovenbalk
        back_btn = QPushButton("←  Import")
        back_btn.clicked.connect(self._go_back)
        self.prev_btn = QPushButton("◀  Vorige")
        self.next_btn = QPushButton("Volgende  ▶")
        self.prev_btn.clicked.connect(lambda: self.show_index(self.index - 1))
        self.next_btn.clicked.connect(lambda: self.show_index(self.index + 1))
        self.title_lbl = QLabel()
        self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_lbl.setStyleSheet("font-weight: 600;")
        self.title_lbl.setMinimumWidth(260)
        self.live_lbl = QLabel()
        self.live_lbl.setStyleSheet("color: #e0a030; font-weight: 600; padding: 0 8px;")
        self.live_lbl.hide()
        self.live_folder: str | None = None
        self.roll: Roll | None = None  # live mode: actieve filmrol (optioneel)
        self.undo_btn = QPushButton("↶  Ongedaan maken")
        self.redo_btn = QPushButton("↷  Opnieuw")
        self.undo_btn.setToolTip("Ctrl+Z")
        self.redo_btn.setToolTip("Ctrl+Y / Ctrl+Shift+Z")
        self.undo_btn.clicked.connect(self.undo)
        self.redo_btn.clicked.connect(self.redo)
        top = QHBoxLayout()
        # tweede rij, alleen in live mode of bij een filmrol: anders werd de bovenbalk
        # (en dus het venster) breder dan het scherm
        live_bar = QHBoxLayout()
        live_bar.setContentsMargins(0, 0, 0, 0)
        self.live_bar_w = QWidget()
        self.live_bar_w.setLayout(live_bar)
        self.live_bar_w.hide()
        top.addWidget(back_btn)
        top.addWidget(self.undo_btn)
        top.addWidget(self.redo_btn)
        live_bar.addWidget(self.live_lbl)
        self.roll_btn = QPushButton("🎞  Nieuwe filmrol…")
        self.roll_btn.setToolTip(
            "Live mode: nieuwe rol starten. Maakt een map met 'scans' en 'export';\n"
            "nieuwe foto's worden direct naar 'scans' verplaatst, export gaat naar 'export'.\n"
            "Foto's die nog in de wachtrij staan worden gesloten (blijven in hun map).")
        self.roll_btn.clicked.connect(self._new_roll)
        self.roll_btn.hide()
        live_bar.addWidget(self.roll_btn)
        self.roll_open_btn = QPushButton("Filmrol openen…")
        self.roll_open_btn.setToolTip(
            "Live mode: verder scannen in een bestaande rol (kies de map van de rol).\n"
            "Nieuwe foto's gaan dan naar 'scans' van die rol, export naar 'export'.")
        self.roll_open_btn.clicked.connect(self._open_roll)
        self.roll_open_btn.hide()
        live_bar.addWidget(self.roll_open_btn)
        self.live_on_btn = QPushButton("●  Live mode aan…")
        self.live_on_btn.setStyleSheet("color: #e0a030; font-weight: 600;")
        self.live_on_btn.setToolTip(
            "Verder scannen in deze filmrol: kies de map waar de camera-software in schrijft.\n"
            "Nieuwe foto's daarin gaan direct naar 'scans' van deze rol.")
        self.live_on_btn.clicked.connect(lambda: self.liveForRollRequested.emit(self.roll))
        self.live_on_btn.hide()
        live_bar.addWidget(self.live_on_btn)
        self.auto_next_chk = QCheckBox("Automatisch naar nieuwe foto")
        self.auto_next_chk.setToolTip(
            "Live mode: spring naar een nieuwe foto zodra die binnenkomt.\n"
            "Wacht tot je klaar bent met slepen, exporteren of een dialoogvenster.")
        self.auto_next_chk.setChecked(QSettings().value("live/auto_next", True, type=bool))
        self.auto_next_chk.toggled.connect(lambda on: QSettings().setValue("live/auto_next", on))
        self.auto_next_chk.hide()
        live_bar.addWidget(self.auto_next_chk)
        self.inherit_chk = QCheckBox("Instellingen overnemen")
        self.inherit_chk.setToolTip(
            "Live mode: een nieuwe foto krijgt de bewerkingen van de foto die je nu bewerkt\n"
            "(of van de laatst geëxporteerde als de wachtrij leeg is).\n"
            "Uitsnede wordt per foto automatisch bepaald; filmbasis alleen als die met de pipet\n"
            "gekozen is.")
        self.inherit_chk.setChecked(QSettings().value("live/inherit", False, type=bool))
        self.inherit_chk.toggled.connect(lambda on: QSettings().setValue("live/inherit", on))
        self.inherit_chk.hide()
        live_bar.addWidget(self.inherit_chk)
        self._live_template: proc.EditSettings | None = None  # laatst bewerkte, uit de wachtrij
        self._group_seq = 0  # "op alle foto's": één Ctrl+Z draait het op alle foto's terug
        # automatisch wisselen naar de nieuwste foto, uitgesteld zolang je bezig bent
        self._pending_new = False
        self._auto_timer = QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.setInterval(250)
        self._auto_timer.timeout.connect(self._try_auto_switch)
        top.addStretch()
        top.addWidget(self.prev_btn)
        top.addWidget(self.title_lbl)
        top.addWidget(self.next_btn)
        top.addStretch()
        self.trash_btn = QPushButton("Verwijderen")
        self.trash_btn.setToolTip("Live mode: huidige foto naar de submap 'prullenbak' verplaatsen "
                                  "en uit de wachtrij halen (Delete).\nEr wordt niets echt gewist.")
        self.trash_btn.clicked.connect(self._live_delete)
        self.trash_btn.hide()
        live_bar.addStretch()
        live_bar.addWidget(self.trash_btn)
        self.untrash_btn = QPushButton("Verwijderen ongedaan maken")
        self.untrash_btn.setToolTip("Laatst verwijderde foto terugzetten uit de prullenbak, op zijn "
                                    "oude plek in de wachtrij (ook met Ctrl+Z).")
        self.untrash_btn.clicked.connect(self._undo_delete)
        self.untrash_btn.hide()
        live_bar.addWidget(self.untrash_btn)
        # verwijderde foto's (live mode): {photo, moved, index, undo, redo, seq}
        self._trash_stack: list[dict] = []
        self._action_seq = 0
        self._last_edit_seq = 0
        self.export_btn = QPushButton("Exporteren…")
        self.export_btn.setToolTip("Ctrl+E")
        self.export_btn.setStyleSheet("font-weight: 600; padding: 4px 14px;")
        self.export_btn.clicked.connect(self._export)
        # templates: instellingen (zonder filmbasis/uitsnede) bewaren en toepassen
        self.templates = TemplateStore()
        tpl_lbl = QLabel("Template:")
        self.tpl_box = QComboBox()
        self.tpl_box.setMinimumWidth(150)
        self.tpl_box.setToolTip("Actief template. In live mode krijgt elke nieuwe foto dit "
                                "template automatisch.\nEen template bevat alle instellingen "
                                "behalve filmbasis en uitsnede.")
        self.tpl_box.currentIndexChanged.connect(self._on_template_selected)
        tpl_btn = QToolButton()
        tpl_btn.setText("⋯")
        tpl_btn.setToolTip("Template opslaan, toepassen of verwijderen")
        tpl_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.tpl_menu = QMenu(tpl_btn)
        self.tpl_act_new = self.tpl_menu.addAction("Huidige instellingen opslaan als template…")
        self.tpl_act_over = self.tpl_menu.addAction("Gekozen template overschrijven")
        self.tpl_menu.addSeparator()
        self.tpl_act_apply = self.tpl_menu.addAction("Toepassen op deze foto")
        self.tpl_act_all = self.tpl_menu.addAction("Toepassen op alle foto's")
        self.tpl_menu.addSeparator()
        self.tpl_act_del = self.tpl_menu.addAction("Gekozen template verwijderen…")
        self.tpl_act_new.triggered.connect(lambda _checked=False: self._tpl_save_new())
        self.tpl_act_over.triggered.connect(lambda _checked=False: self._tpl_overwrite())
        self.tpl_act_apply.triggered.connect(lambda _checked=False: self._tpl_apply(False))
        self.tpl_act_all.triggered.connect(lambda _checked=False: self._tpl_apply(True))
        self.tpl_act_del.triggered.connect(lambda _checked=False: self._tpl_delete())
        self.tpl_menu.aboutToShow.connect(self._update_tpl_menu)
        tpl_btn.setMenu(self.tpl_menu)
        top.addSpacing(10)
        top.addWidget(tpl_lbl)
        top.addWidget(self.tpl_box)
        self.tpl_apply_btn = QPushButton("Toepassen")
        self.tpl_apply_btn.setToolTip("Gekozen template in één klik op deze foto toepassen "
                                      "(Ctrl+Z = terug).")
        self.tpl_apply_btn.clicked.connect(lambda: self._tpl_apply(False))
        top.addWidget(self.tpl_apply_btn)
        top.addWidget(tpl_btn)
        top.addSpacing(10)
        top.addWidget(self.export_btn)
        self._refresh_templates(QSettings().value("templates/active", "", type=str) or None)

        # --- beelden
        self.neg_canvas = ImageCanvas("Laden…")
        self.pos_canvas = ImageCanvas("")
        self.neg_canvas.set_crop_editable(True)
        self.neg_canvas.pickRequested.connect(self._on_pick)
        self.neg_canvas.cropChanging.connect(self._on_crop_changing)
        self.neg_canvas.cropEdited.connect(self._on_crop_edited)
        self.neg_canvas.cropDragStarted.connect(self._on_crop_drag_started)
        self.neg_canvas.detailRequested.connect(lambda seq, r: self._on_detail_requested("neg", seq, r))
        self.pos_canvas.detailRequested.connect(lambda seq, r: self._on_detail_requested("pos", seq, r))
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(_panel("Negatief", self.neg_canvas))
        splitter.addWidget(_panel("Positief", self.pos_canvas))
        splitter.setChildrenCollapsible(False)

        # --- zijpaneel
        side = QVBoxLayout()
        side.setSpacing(10)

        g = QWidget()
        gl = QVBoxLayout(g)
        gl.setContentsMargins(0, 0, 0, 0)
        self.pick_btn = QPushButton("Pipet: klik op de filmbasis")
        self.pick_btn.setCheckable(True)
        self.pick_btn.toggled.connect(self._on_pick_toggled)
        self.swatch = QFrame()
        self.swatch.setFixedSize(42, 26)
        self.swatch.setFrameShape(QFrame.Shape.Box)
        self.base_lbl = QLabel()
        self.base_lbl.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.swatch)
        row.addWidget(self.base_lbl, 1)
        auto_base_btn = QPushButton("Automatisch schatten")
        auto_base_btn.clicked.connect(self._auto_base)
        apply_all_btn = QPushButton("Toepassen op alle foto's")
        apply_all_btn.setToolTip("Zelfde filmrol? Gebruik deze filmbasis voor alle geïmporteerde foto's.")
        apply_all_btn.clicked.connect(self._apply_base_all)
        self.show_wb_chk = QCheckBox("Witbalans tonen op negatief")
        self.show_wb_chk.setChecked(True)
        self.show_wb_chk.toggled.connect(lambda _: self._refresh_negative())
        for wdg in (self.pick_btn,):
            gl.addWidget(wdg)
        gl.addLayout(row)
        gl.addWidget(auto_base_btn)
        gl.addWidget(apply_all_btn)
        gl.addWidget(self.show_wb_chk)
        side.addWidget(Section("Filmbasis (negatief)", g))

        g = QWidget()
        gl = QGridLayout(g)
        gl.setContentsMargins(0, 0, 0, 0)
        autocrop_btn = QPushButton("Auto crop")
        autocrop_btn.clicked.connect(self._auto_crop)
        full_btn = QPushButton("Hele beeld")
        full_btn.clicked.connect(lambda: self._set_crop(proc.FULL_CROP))
        rotl_btn = QPushButton("⟲  90°")
        rotr_btn = QPushButton("⟳  90°")
        rotl_btn.clicked.connect(lambda: self._rotate(1))
        rotr_btn.clicked.connect(lambda: self._rotate(-1))
        rot_all_btn = QPushButton("Alle foto's 180° draaien")
        rot_all_btn.clicked.connect(self._rotate_all_180)
        mirh_btn = QPushButton("⇆  Spiegelen")
        mirh_btn.setToolTip("Links/rechts spiegelen.")
        mirh_btn.clicked.connect(lambda: self._mirror(True))
        mirv_btn = QPushButton("⇅  Spiegelen")
        mirv_btn.setToolTip("Boven/onder spiegelen.")
        mirv_btn.clicked.connect(lambda: self._mirror(False))
        mir_all_btn = QPushButton("Alle foto's spiegelen")
        mir_all_btn.setToolTip("Alle foto's links/rechts spiegelen, bv. als de hele rol van de "
                               "verkeerde kant gefotografeerd is (tekst in spiegelbeeld).")
        mir_all_btn.clicked.connect(self._mirror_all)
        hint = QLabel("Sleep de randen of hoeken van het kader in het negatief om bij te stellen. "
                      "Scrollen = zoomen, dubbelklik = 100% / passend, slepen = verschuiven.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #9a9a9a;")
        gl.addWidget(autocrop_btn, 0, 0)
        gl.addWidget(full_btn, 0, 1)
        gl.addWidget(rotl_btn, 1, 0)
        gl.addWidget(rotr_btn, 1, 1)
        gl.addWidget(mirh_btn, 2, 0)
        gl.addWidget(mirv_btn, 2, 1)
        gl.addWidget(rot_all_btn, 3, 0, 1, 2)
        gl.addWidget(mir_all_btn, 4, 0, 1, 2)
        gl.addWidget(hint, 5, 0, 1, 2)
        side.addWidget(Section("Uitsnede", g))

        # Kleurcorrectie (C/M/Y/B, zoals een labscanner)
        ccw = QWidget()
        ccl = QVBoxLayout(ccw)
        ccl.setContentsMargins(0, 0, 0, 0)
        ccl.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.cc_boxes: dict[str, StepBox] = {}
        for attr, name, color, tip in CC_BOXES:
            rng = proc.CC_B_RANGE if attr == "cc_b" else proc.CC_RANGE
            box = StepBox(name, color, -rng, rng, lambda v, a=attr: self._on_cc(a, v), tip)
            box.apply_all = lambda a=attr, n=name: self._apply_to_all([a], f"Kleurcorrectie {n}")
            self.cc_boxes[attr] = box
            row.addWidget(box)
        ccl.addLayout(row)
        cc_hint = QLabel("Stap C/M/Y = 0,05 stop, B = 0,1 stop. Werkt bovenop Temperatuur/Tint "
                         "en Belichting.")
        cc_hint.setWordWrap(True)
        cc_hint.setStyleSheet("color: #9a9a9a;")
        ccl.addWidget(cc_hint)
        cc_row = QHBoxLayout()
        cc_reset = QPushButton("Resetten")
        cc_reset.clicked.connect(self._reset_cc)
        cc_all = QPushButton("Op alle foto's")
        cc_all.setToolTip("Zelfde filmrol? Gebruik deze C/M/Y/B-waarden voor alle foto's.")
        cc_all.clicked.connect(self._apply_cc_all)
        cc_row.addWidget(cc_reset)
        cc_row.addWidget(cc_all)
        ccl.addLayout(cc_row)
        side.addWidget(Section("Kleurcorrectie", ccw))

        # Basis (Lightroom-stijl)
        basic = QWidget()
        bl = QVBoxLayout(basic)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(5)
        self.sliders: dict[str, LabeledSlider] = {}
        for group, items in BASIC_SLIDERS.items():
            bl.addWidget(_subhead(group))
            if group == "Witbalans":
                self.auto_bal_chk = QCheckBox("Automatische kleurbalans")
                self.auto_bal_chk.setToolTip("Bepaalt het witpunt per kleurkanaal "
                                             "(compenseert de kleurlagen van de film).")
                self.auto_bal_chk.toggled.connect(self._on_auto_balance)
                bl.addWidget(self.auto_bal_chk)
            for attr, name, groove, tip in items:
                if attr == "exposure":
                    sl = LabeledSlider(name, -300, 300, 100, "{:+.2f}",
                                       lambda v, a=attr: self._on_slider(a, v), groove=groove)
                else:
                    sl = LabeledSlider(name, -100, 100, 100, _int_fmt,
                                       lambda v, a=attr: self._on_slider(a, v), groove=groove)
                sl.setToolTip((tip + "\n" if tip else "") + "Dubbelklik = terug naar 0. "
                              "Rechtsklik = op alle foto's toepassen.")
                sl.apply_all = lambda a=attr, n=name: self._apply_to_all([a], n)
                self.sliders[attr] = sl
                bl.addWidget(sl)
        reset_btn = QPushButton("Basis resetten")
        reset_btn.clicked.connect(self._reset_tone)
        bl.addSpacing(4)
        bl.addWidget(reset_btn)
        side.addWidget(Section("Basis", basic))

        # Tooncurve
        curve_w = QWidget()
        cl = QVBoxLayout(curve_w)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(5)
        ch_row = QHBoxLayout()
        ch_row.setSpacing(3)
        self.curve_group = QButtonGroup(self)
        for i, (attr, label, color) in enumerate([
                ("curve_rgb", "RGB", "#ddd"), ("curve_r", "R", "#eb5555"),
                ("curve_g", "G", "#5ac864"), ("curve_b", "B", "#5f8cf0")]):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setChecked(i == 0)
            btn.setStyleSheet(f"QPushButton {{ color: {color}; font-weight: 600; padding: 3px 0; }}"
                              "QPushButton:checked { background: #5a5a60; }")
            btn.setProperty("curve_attr", attr)
            btn.setToolTip("Rechtsklik = deze curve (of alle curves) op alle foto's toepassen.")
            btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            btn.customContextMenuRequested.connect(
                lambda pos, b=btn, a=attr, n=label: self._curve_menu(b, a, n, pos))
            self.curve_group.addButton(btn, i)
            ch_row.addWidget(btn)
        self.curve_group.idClicked.connect(self._on_curve_channel)
        self.curve_editor = CurveEditor()
        self.curve_editor.dragStarted.connect(self._on_curve_drag_started)
        self.curve_editor.curveChanging.connect(self._on_curve_changing)
        self.curve_editor.curveEdited.connect(self._on_curve_edited)
        curve_hint = QLabel("Klik op de curve = punt toevoegen, slepen = aanpassen, "
                            "dubbelklik of rechtsklik op een punt = verwijderen.")
        curve_hint.setWordWrap(True)
        curve_hint.setStyleSheet("color: #9a9a9a;")
        crow = QHBoxLayout()
        reset_ch_btn = QPushButton("Kanaal resetten")
        reset_ch_btn.clicked.connect(lambda: self._reset_curves(only_current=True))
        reset_all_btn = QPushButton("Alle curves")
        reset_all_btn.setToolTip("Alle vier de curves terug naar recht.")
        reset_all_btn.clicked.connect(lambda: self._reset_curves(only_current=False))
        crow.addWidget(reset_ch_btn)
        crow.addWidget(reset_all_btn)
        cl.addLayout(ch_row)
        cl.addWidget(self.curve_editor)
        cl.addWidget(curve_hint)
        cl.addLayout(crow)
        side.addWidget(Section("Tooncurve", curve_w))

        # Detail
        detail = QWidget()
        dl = QVBoxLayout(detail)
        dl.setContentsMargins(0, 0, 0, 0)
        self.chroma_sl = LabeledSlider("Kleurruis verminderen", 0, 100, 100, "{:.2f}",
                                       self._on_chroma_nr, default=proc.EditSettings.chroma_nr)
        self.chroma_sl.setToolTip("Haalt gekleurde sensorruis weg; de filmkorrel (helderheid) "
                                  "blijft. Beoordelen op 100% (dubbelklik in het beeld).")
        self.chroma_sl.apply_all = lambda: self._apply_to_all(["chroma_nr"], "Kleurruis verminderen")
        dl.addWidget(self.chroma_sl)
        side.addWidget(Section("Detail", detail))

        self.status_lbl = QLabel()
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color: #9a9a9a;")
        side.addWidget(self.status_lbl)
        side.addStretch()

        side_w = QWidget()
        side_w.setLayout(side)
        side.setContentsMargins(0, 0, 6, 0)
        side_w.setFixedWidth(290)  # vaste breedte: lange teksten breken af i.p.v. weg te vallen
        side_scroll = QScrollArea()
        self.side_scroll = side_scroll
        side_scroll.setWidget(side_w)
        side_scroll.setWidgetResizable(True)
        side_scroll.setFrameShape(QFrame.Shape.NoFrame)
        side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        side_scroll.setFixedWidth(290 + side_scroll.verticalScrollBar().sizeHint().width() + 2)

        # filmstrook met alle foto's (negatieven) onder de beelden
        self.strip = FilmStrip()
        self.strip.photoClicked.connect(self.show_index)
        self.strip.hide()
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(splitter, 1)
        left.addWidget(self.strip)

        body = QHBoxLayout()
        body.addLayout(left, 1)
        body.addWidget(side_scroll)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.addLayout(top)
        lay.addWidget(self.live_bar_w)
        lay.addLayout(body, 1)

        QShortcut(QKeySequence(Qt.Key.Key_PageDown), self, lambda: self.show_index(self.index + 1))
        QShortcut(QKeySequence(Qt.Key.Key_PageUp), self, lambda: self.show_index(self.index - 1))
        QShortcut(QKeySequence("P"), self, self.pick_btn.toggle)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, lambda: self.pick_btn.setChecked(False))
        QShortcut(QKeySequence("Ctrl+E"), self, self._export)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self, self._live_delete)
        QShortcut(QKeySequence.StandardKey.Undo, self, self.undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, self.redo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, self.redo)
        self._update_undo_buttons()

    # ================================================================== ongedaan maken
    def _push_undo(self, kind: str | None = None, photo: Photo | None = None,
                   snapshot: proc.EditSettings | None = None, group: int | None = None):
        """Bewaar de huidige instellingen vóór een wijziging.

        Wijzigingen van hetzelfde soort kort na elkaar (slepen, schuiven) worden
        samengevoegd tot één stap.
        """
        photo = photo or self.photos[self.index]
        self._action_seq += 1  # volgorde t.o.v. verwijderen (Ctrl+Z doet het laatste eerst)
        self._last_edit_seq = self._action_seq
        now = time.monotonic()
        last_path, last_kind, last_t = self._last_change
        if kind and (last_path, last_kind) == (photo.path, kind) and now - last_t < MERGE_SECONDS:
            self._last_change = (photo.path, kind, now)
            return
        self._last_change = (photo.path, kind, now)
        stack = self._undo.setdefault(photo.path, [])
        snap = snapshot or replace(photo.settings)
        if group is not None:
            snap._undo_group = group  # zelfde groep = samen ongedaan maken op alle foto's
        stack.append(snap)
        del stack[:-UNDO_LIMIT]
        self._redo.pop(photo.path, None)
        self._update_undo_buttons()

    def undo(self):
        """Ctrl+Z: het laatste eerst. Was verwijderen (live mode) recenter dan de laatste
        bewerking, of heeft de huidige foto niets meer om ongedaan te maken, dan komt de
        laatst verwijderde foto terug."""
        trash = self._trash_stack
        can_edit_undo = bool(self.photos) and bool(self._undo.get(self._current_path()))
        if trash and (trash[-1]["seq"] > self._last_edit_seq or not can_edit_undo):
            self._undo_delete()
            return
        self._step(self._undo, self._redo)

    def redo(self):
        self._step(self._redo, self._undo)

    def _step(self, source, target):
        if not self.photos or self._rot_img is None:
            return
        path = self._current_path()
        stack = source.get(path)
        if not stack:
            return
        snap = stack.pop()
        group = getattr(snap, "_undo_group", None)
        done = 0
        for p in self.photos:
            if p.path == path:
                s_ = snap
            else:  # "op alle foto's": dezelfde stap ook op de andere foto's
                st = source.get(p.path)
                if group is None or not st or getattr(st[-1], "_undo_group", None) != group:
                    continue
                s_ = st.pop()
            cur = replace(p.settings)
            if group is not None:
                cur._undo_group = group
            target.setdefault(p.path, []).append(cur)
            for f in fields(s_):  # in place: het settings-object wordt gedeeld met MainWindow
                setattr(p.settings, f.name, getattr(s_, f.name))
            done += 1
        self._last_change = (None, None, 0.0)
        self.pick_btn.setChecked(False)
        self._update_rot_img()
        # Een momentopname van vóór het laden (bv. via "op alle foto's") heeft nog geen
        # uitsnede/filmbasis (None = nog niet bepaald): opnieuw bepalen, zoals bij laden.
        s = self.s
        if s.crop is None:
            s.crop = proc.auto_crop(self._rot_img)
        if s.film_base is None:
            s.film_base = proc.estimate_film_base(self._rot_img, s.crop)
            s.base_source = "auto"
        self._sync_controls()
        self._refresh_negative()
        self._recompute_positive()
        self._update_undo_buttons()
        self._sync_strip()
        if group is not None:
            what = "Ongedaan gemaakt" if source is self._undo else "Opnieuw gedaan"
            self.status_lbl.setText(f"{what} op {done} foto's.")

    def _update_undo_buttons(self):
        path = self._current_path()
        self.undo_btn.setEnabled(bool(self._undo.get(path)) or bool(self._trash_stack))
        self.redo_btn.setEnabled(bool(self._redo.get(path)))
        self.untrash_btn.setEnabled(bool(self._trash_stack))

    # ================================================================== navigatie
    def set_photos(self, photos: list[Photo], index: int = 0):
        self.photos = photos
        valid = {p.path for p in photos}
        for k in list(self._cache):
            if k not in valid:
                del self._cache[k]
        self.show_index(index)

    def show_index(self, i: int):
        if not self.photos or not 0 <= i < len(self.photos):
            return
        self.index = i
        self.pick_btn.setChecked(False)
        if self._full is not None and self._full[0] != self.photos[i].path:
            self._full = None  # geheugen vrijgeven (~300 MB per foto)
        self.status_lbl.clear()
        photo = self.photos[i]
        self.side_scroll.setEnabled(True)
        self.export_btn.setEnabled(True)
        self.trash_btn.setEnabled(True)
        self._update_title()
        self._update_undo_buttons()

        if photo.path in self._cache:
            self._cache.move_to_end(photo.path)
            self._activate()
        else:
            self._rot_img = None
            self._pos_idx = None
            self.neg_canvas.set_image(None)
            self.neg_canvas.set_crop(None)
            self.pos_canvas.set_image(None)
            msg = self._errors.get(photo.path)
            self.neg_canvas.set_placeholder(f"Kan niet laden:\n{msg}" if msg else "Laden…")
            self._request(photo.path)
        for j in (i + 1, i - 1):  # alvast de buren laden
            if 0 <= j < len(self.photos):
                self._request(self.photos[j].path)

    # ------------------------------------------------------------------ templates
    def _active_template(self) -> str | None:
        return self.tpl_box.currentData()

    def _active_template_values(self) -> dict | None:
        name = self._active_template()
        return self.templates.get(name) if name else None

    def _refresh_templates(self, select: str | None):
        self.tpl_box.blockSignals(True)
        self.tpl_box.clear()
        self.tpl_box.addItem("Geen", None)
        for name in self.templates.names():
            self.tpl_box.addItem(name, name)
        i = self.tpl_box.findData(select) if select else 0
        self.tpl_box.setCurrentIndex(max(i, 0))
        self.tpl_box.blockSignals(False)
        self._on_template_selected()

    def _on_template_selected(self, _i=None):
        name = self._active_template()
        QSettings().setValue("templates/active", name or "")
        self.tpl_apply_btn.setEnabled(name is not None)
        # in live mode heeft een template voorrang op "Instellingen overnemen"
        self.inherit_chk.setEnabled(name is None)
        self.inherit_chk.setToolTip(
            f"Uit: template '{name}' wordt op nieuwe foto's toegepast." if name else
            "Live mode: een nieuwe foto krijgt de bewerkingen van de foto die je nu bewerkt\n"
            "(of van de laatst geëxporteerde als de wachtrij leeg is).\n"
            "Uitsnede wordt per foto automatisch bepaald; filmbasis alleen als die met de pipet\n"
            "gekozen is.")
        if name and self.live_folder:
            self.status_lbl.setText(f"Nieuwe foto's krijgen template '{name}'.")

    def _update_tpl_menu(self):
        has_tpl = self._active_template() is not None
        has_photo = bool(self.photos) and self._rot_img is not None
        self.tpl_act_new.setEnabled(has_photo)
        self.tpl_act_over.setEnabled(has_tpl and has_photo)
        self.tpl_act_apply.setEnabled(has_tpl and has_photo)
        self.tpl_act_all.setEnabled(has_tpl and bool(self.photos))
        self.tpl_act_del.setEnabled(has_tpl)

    def _tpl_save_new(self):
        if not self.photos or self._rot_img is None:
            return
        name, ok = QInputDialog.getText(
            self, "Template opslaan", "Naam van het template (bijv. filmsoort):\n"
            "Alle instellingen behalve filmbasis en uitsnede worden bewaard.")
        name = name.strip()
        if not ok or not name:
            return
        if name in self.templates.names() and QMessageBox.question(
                self, "Template opslaan", f"Template '{name}' bestaat al. Overschrijven?"
        ) != QMessageBox.StandardButton.Yes:
            return
        self._tpl_write(name)

    def _tpl_overwrite(self):
        name = self._active_template()
        if not name or not self.photos or self._rot_img is None:
            return
        if QMessageBox.question(
                self, "Template overschrijven",
                f"Template '{name}' vervangen door de instellingen van deze foto?"
        ) == QMessageBox.StandardButton.Yes:
            self._tpl_write(name)

    def _tpl_write(self, name: str):
        try:
            self.templates.save(name, self.s)
        except OSError as e:
            QMessageBox.warning(self, "Template opslaan", f"Opslaan mislukt:\n{e}")
            return
        self._refresh_templates(name)
        self.status_lbl.setText(f"Template '{name}' opgeslagen.")

    def _tpl_apply(self, all_photos: bool):
        name = self._active_template()
        values = self._active_template_values()
        if values is None or not self.photos:
            return
        if all_photos:
            self._group_seq += 1
            for p in self.photos:
                self._push_undo(photo=p, group=self._group_seq)
                apply_template(p.settings, values)
            self._last_change = (None, None, 0.0)
            msg = f"Template '{name}' toegepast op {len(self.photos)} foto's. Ctrl+Z = op alle terug."
        else:
            if self._rot_img is None:
                return
            self._push_undo()
            apply_template(self.s, values)
            msg = f"Template '{name}' toegepast."
        if self._rot_img is not None:
            self._update_rot_img()
            self._sync_controls()
            self._refresh_negative()
            self._recompute_positive()
        self._sync_strip()
        self._update_undo_buttons()
        self.status_lbl.setText(msg)

    def _tpl_delete(self):
        name = self._active_template()
        if not name:
            return
        if QMessageBox.question(self, "Template verwijderen",
                                f"Template '{name}' verwijderen?") != QMessageBox.StandardButton.Yes:
            return
        try:
            self.templates.delete(name)
        except OSError as e:
            QMessageBox.warning(self, "Template verwijderen", f"Verwijderen mislukt:\n{e}")
            return
        self._refresh_templates(None)
        self.status_lbl.setText(f"Template '{name}' verwijderd.")

    def _sync_strip(self):
        """Filmstrook gelijk houden met de foto's (volgorde, draaiing, huidige)."""
        self.strip.setVisible(bool(self.photos))
        self.strip.set_photos([(p.path, p.settings.rotation, p.settings.flip)
                               for p in self.photos], self.index)

    def _update_title(self):
        self._sync_strip()
        n = len(self.photos)
        self.prev_btn.setEnabled(n > 0 and self.index > 0)
        self.next_btn.setEnabled(n > 0 and self.index < n - 1)
        if not n:
            self.title_lbl.setText("Wachtrij is leeg" if self.live_folder else "")
            return
        name = os.path.basename(self.photos[self.index].path)
        queue = " in wachtrij" if self.live_folder else ""
        self.title_lbl.setText(f"{name}   ({self.index + 1} / {n}{queue})")

    def _go_back(self):
        self.pick_btn.setChecked(False)
        if self.live_folder and self.photos:
            n = len(self.photos)
            what = "staat nog 1 foto" if n == 1 else f"staan nog {n} foto's"
            answer = QMessageBox.question(
                self, "Live mode stoppen",
                f"Live mode stoppen?\n\nEr {what} in de wachtrij die nog niet "
                f"{'is' if n == 1 else 'zijn'} geëxporteerd.")
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.stop_live()
        self.backRequested.emit()

    # ================================================================== live mode
    def start_live(self, folder: str, roll: Roll | None = None):
        """Editor zonder foto's; MainWindow voegt nieuwe foto's toe met live_add().
        Met roll (live mode aan vanuit een geopende rol): de foto's van de rol in de
        wachtrij en op dezelfde foto blijven staan."""
        keep = self._current_path() if roll is not None and self.photos else None
        self.live_folder = folder
        self.roll = None
        self._update_live_label()
        self.live_lbl.show()
        self.live_bar_w.show()
        self.live_on_btn.hide()
        self.roll_btn.show()
        self.roll_open_btn.show()
        self.auto_next_chk.show()
        self.inherit_chk.show()
        self._live_template = None
        self.trash_btn.show()
        self.untrash_btn.show()
        self._trash_stack.clear()
        self.photos = []
        self.index = 0
        self._show_empty()
        if roll is not None:
            self._switch_roll(roll, "live: nieuwe foto's gaan naar scans")
            i = next((k for k, p in enumerate(self.photos) if p.path == keep), None)
            if i is not None and i != self.index:
                self.show_index(i)

    def stop_live(self):
        self.live_folder = None
        self.roll = None
        self.live_lbl.hide()
        self.live_bar_w.hide()
        self.live_on_btn.hide()
        self.roll_btn.hide()
        self.roll_open_btn.hide()
        self.auto_next_chk.hide()
        self.inherit_chk.hide()
        self._live_template = None
        self._pending_new = False
        self._auto_timer.stop()
        self.trash_btn.hide()
        self.untrash_btn.hide()
        self._trash_stack.clear()
        self._update_undo_buttons()

    def _show_empty(self):
        self.pick_btn.setChecked(False)
        self._rot_img = None
        self._pos_idx = None
        self._full = None
        self.neg_canvas.set_image(None)
        self.neg_canvas.set_crop(None)
        self.pos_canvas.set_image(None)
        wait = ""
        if self.live_folder:
            wait = f"Wachten op nieuwe foto's in\n{self.live_folder}"
            if self.roll:
                wait += f"\n\nFilmrol: {self.roll.name}\n(foto's gaan naar {self.roll.scans})"
        self.neg_canvas.set_placeholder(wait)
        self.pos_canvas.set_placeholder("")
        self.side_scroll.setEnabled(False)
        self.export_btn.setEnabled(False)
        self.trash_btn.setEnabled(False)
        self._update_title()
        self._update_undo_buttons()

    def set_roll(self, roll: Roll | None):
        """Bewerken (niet live) van een filmrol: naam bovenin, export naar <rol>/export."""
        self.roll = roll
        self._update_live_label()
        self.live_lbl.setVisible(bool(self.live_folder or roll))
        self.live_bar_w.setVisible(bool(self.live_folder or roll))
        self.live_on_btn.setVisible(bool(roll) and not self.live_folder)

    def _set_live_text(self, text: str):
        """Lange rolnaam inkorten met '…' (anders wordt de bovenbalk en dus het venster breder
        dan het scherm); de volledige naam staat in de tooltip."""
        self.live_lbl.setMaximumWidth(LIVE_LABEL_MAX + 20)
        self.live_lbl.setText(self.live_lbl.fontMetrics().elidedText(
            text, Qt.TextElideMode.ElideRight, LIVE_LABEL_MAX))

    def _update_live_label(self):
        if self.roll and not self.live_folder:
            self._set_live_text(f"🎞 {self.roll.name}")
            self.live_lbl.setToolTip(f"Filmrol {self.roll.root}\n"
                                     f"Export gaat standaard naar {self.roll.export}.")
        elif self.roll:
            self._set_live_text(f"●  LIVE  ·  🎞 {self.roll.name}")
            self.live_lbl.setToolTip(
                f"Live mode met filmrol {self.roll.root}\n"
                f"Nieuwe foto's in {self.live_folder} worden verplaatst naar {self.roll.scans}.\n"
                f"Export gaat standaard naar {self.roll.export}.")
        else:
            self._set_live_text("●  LIVE")
            self.live_lbl.setToolTip(
                f"Live mode: nieuwe foto's in {self.live_folder} komen in de wachtrij.\n"
                "Na exporteren gaat een foto uit de wachtrij.")

    def _new_roll(self):
        """Live mode: nieuwe filmrol. Wachtrij sluiten (bestanden blijven staan), map met
        scans/export aanmaken, template kiezen; nieuwe foto's gaan voortaan naar scans."""
        if not self.live_folder:
            return
        if getattr(self, "_export_thread", None) is not None:
            self.status_lbl.setText("Wacht tot de export klaar is voordat je een nieuwe rol start.")
            return
        self.pick_btn.setChecked(False)
        dlg = RollDialog(self.templates.names(), self._active_template(), len(self.photos), self)
        if dlg.exec() != RollDialog.DialogCode.Accepted or dlg.roll is None:
            return
        tpl = dlg.template()
        self.tpl_box.setCurrentIndex(max(0, self.tpl_box.findData(tpl)) if tpl else 0)
        self._switch_roll(dlg.roll, "gestart" + (f", template '{tpl}'" if tpl else ""))

    def _open_roll(self):
        """Live mode: verder scannen in een bestaande filmrol (map kiezen)."""
        if not self.live_folder:
            return
        if getattr(self, "_export_thread", None) is not None:
            self.status_lbl.setText("Wacht tot de export klaar is voordat je een andere rol opent.")
            return
        self.pick_btn.setChecked(False)
        n = len(self.photos)
        if n and QMessageBox.question(
                self, "Filmrol openen",
                (f"De foto in de wachtrij wordt" if n == 1 else f"De {n} foto's in de wachtrij worden")
                + " gesloten zonder te exporteren.\nDe bestanden en bewerkingen blijven bewaard.\n\n"
                "Doorgaan?") != QMessageBox.StandardButton.Yes:
            return
        roll = choose_roll(self, "Filmrol openen (verder scannen)", create_ok=True)
        if roll is not None:
            self._switch_roll(roll, "geopend: nieuwe foto's gaan naar scans")

    def _switch_roll(self, roll: Roll, what: str):
        """Live mode: naar een (nieuwe of bestaande) filmrol. Wachtrij van de vorige rol
        sluiten (bestanden en bewerkingen blijven staan); alle foto's die al in <rol>/scans
        staan komen in de wachtrij (via MainWindow → live_load), nieuwe foto's gaan voortaan
        ook naar scans."""
        closed = len(self.photos)
        if self.photos:  # vorige rol: niet geëxporteerde foto's sluiten, bestanden blijven
            self.remove_photos([p.path for p in self.photos])
        self._live_template = None   # "Instellingen overnemen" begint opnieuw
        self._pending_new = False
        self._trash_stack.clear()    # prullenbak hoort bij de vorige rol
        self.roll = roll
        self._update_live_label()
        self._show_empty()
        self.rollStarted.emit(roll)  # MainWindow: verplaatsen naar scans + foto's laden
        msg = f"Filmrol '{roll.name}' {what}."
        if self.photos:
            msg += f" {len(self.photos)} foto('s) uit de rol in de wachtrij."
        if closed:
            msg += f" {closed} foto('s) van de vorige rol gesloten."
        self.status_lbl.setText(msg)

    def live_load(self, photos: list[Photo]):
        """Live mode: foto's die al in de rol staan in de wachtrij zetten (met hun eigen
        bewerkingen; het template geldt alleen voor nieuwe foto's)."""
        self.photos = list(photos)
        if self.photos:
            self.show_index(0)
        else:
            self._show_empty()

    def _trash_folder(self) -> str:
        """Prullenbak: in de rolmap als er een filmrol is, anders in de live-map."""
        return self.roll.root if self.roll else self.live_folder

    def _inherit_settings(self, photo: Photo):
        """Live mode: bewerkingen van de huidige (of laatst bewerkte) foto overnemen.
        In place: het settings-object wordt gedeeld met MainWindow."""
        src = self.s if self.photos else self._live_template
        if src is None:
            return
        dst = photo.settings
        for f in fields(src):
            if f.name in ("crop", "film_base", "base_source"):
                continue
            setattr(dst, f.name, getattr(src, f.name))
        if src.base_source == "picked" and src.film_base is not None:
            dst.film_base, dst.base_source = src.film_base, "picked"

    def live_add(self, photo: Photo):
        values = self._active_template_values()
        if values is not None:  # template heeft voorrang op "Instellingen overnemen"
            apply_template(photo.settings, values)
        elif self.inherit_chk.isChecked():
            self._inherit_settings(photo)
        self.photos.append(photo)
        if len(self.photos) == 1:
            self.show_index(0)
            return
        self._update_title()
        self._request(photo.path)  # alvast laden op de achtergrond
        self.status_lbl.setText(f"Nieuw in de wachtrij: {os.path.basename(photo.path)} "
                                f"({len(self.photos)} in totaal).")
        if self.auto_next_chk.isChecked():
            self._pending_new = True
            self._try_auto_switch()

    def _busy(self) -> bool:
        """Niet wegspringen terwijl je sleept, exporteert of een dialoog open hebt."""
        return (QApplication.mouseButtons() != Qt.MouseButton.NoButton
                or getattr(self, "_export_thread", None) is not None
                or QApplication.activeModalWidget() is not None
                or QApplication.activePopupWidget() is not None)

    def _try_auto_switch(self):
        """Live mode: naar de nieuwste foto; bij bezig later opnieuw proberen."""
        if not self._pending_new or not self.live_folder or not self.photos:
            self._pending_new = False
            return
        if self._busy():
            self._auto_timer.start()
            return
        self._pending_new = False
        if self.index != len(self.photos) - 1:
            self.show_index(len(self.photos) - 1)
            self.status_lbl.setText(f"Nieuwe foto: {os.path.basename(self._current_path())} "
                                    f"({len(self.photos)} in de wachtrij).")

    def live_replace(self, old_path: str, photo: Photo):
        """De RAW kwam later binnen dan de JPG met dezelfde naam: RAW gebruiken."""
        for i, p in enumerate(self.photos):
            if p.path == old_path:
                self.photos[i] = photo
                self._forget(old_path)
                if i == self.index:
                    self.show_index(i)
                else:
                    self._update_title()
                self.status_lbl.setText(f"RAW gevonden: {os.path.basename(photo.path)} vervangt "
                                        f"{os.path.basename(old_path)}.")
                return
        self.live_add(photo)  # JPG was al geëxporteerd: RAW als nieuwe foto

    def _live_delete(self):
        """Live mode: huidige foto (+ JPG met dezelfde naam) naar <map>/prullenbak."""
        if (not self.live_folder or not self.photos
                or getattr(self, "_export_thread", None) is not None):
            return
        path = self._current_path()
        try:
            moved = move_to_trash(path, self._trash_folder())
        except OSError as e:  # bv. bestand nog in gebruik door de camera-software
            QMessageBox.warning(self, "Verwijderen", f"Kon {os.path.basename(path)} niet "
                                f"verplaatsen naar de prullenbak:\n{e}")
            return
        self._action_seq += 1
        self._trash_stack.append({
            "photo": self.photos[self.index], "moved": moved, "index": self.index,
            "undo": self._undo.get(path), "redo": self._redo.get(path), "seq": self._action_seq,
            "img": self._cache.get(path),  # al geladen werkbeeld: terugzetten is dan direct
        })
        self.remove_photos([path])
        names = ", ".join(os.path.basename(t) for _, t in moved)
        self.status_lbl.setText(f"Naar prullenbak verplaatst: {names}. "
                                f"Nog {len(self.photos)} in de wachtrij. (Ctrl+Z = terugzetten)")
        self._update_undo_buttons()

    def _undo_delete(self):
        """Laatst verwijderde foto terug uit de prullenbak, op zijn oude plek in de wachtrij,
        met zijn bewerkingen en ongedaan-maken-geschiedenis."""
        if not self._trash_stack or getattr(self, "_export_thread", None) is not None:
            return
        entry = self._trash_stack[-1]
        try:
            restore_from_trash(entry["moved"])
        except OSError as e:
            QMessageBox.warning(self, "Verwijderen ongedaan maken",
                                f"Kon de foto niet terugzetten:\n{e}")
            return
        self._trash_stack.pop()
        photo = entry["photo"]
        if entry["undo"]:
            self._undo[photo.path] = entry["undo"]
        if entry["redo"]:
            self._redo[photo.path] = entry["redo"]
        # een laadfout van toen het bestand weg was (achtergrondlader) telt niet meer
        self._errors.pop(photo.path, None)
        if entry["img"] is not None:
            self._cache[photo.path] = entry["img"]
        self._last_change = (None, None, 0.0)
        pos = min(entry["index"], len(self.photos))
        self.photos.insert(pos, photo)
        self.show_index(pos)
        names = ", ".join(os.path.basename(o) for o, _ in entry["moved"])
        self.status_lbl.setText(f"Teruggezet uit de prullenbak: {names}.")

    def _forget(self, path: str):
        self._cache.pop(path, None)
        self._undo.pop(path, None)
        self._redo.pop(path, None)
        self._errors.pop(path, None)

    def remove_photos(self, paths):
        """Foto's uit de wachtrij halen (live mode, na exporteren)."""
        paths = set(paths)
        if not paths:
            return
        cur = self._current_path()
        if cur in paths:  # voor "Instellingen overnemen" als de wachtrij leeg raakt
            self._live_template = replace(self.s)
        before = sum(1 for p in self.photos[:self.index] if p.path in paths)
        self.photos = [p for p in self.photos if p.path not in paths]
        for path in paths:
            self._forget(path)
        if not self.photos:
            self.index = 0
            self._show_empty()
        elif cur in paths:  # huidige foto weg: de volgende in de wachtrij tonen
            self.show_index(min(self.index - before, len(self.photos) - 1))
        else:
            self.index -= before
            self._update_title()
            self._update_undo_buttons()

    def _request(self, path):
        if path in self._cache or path in self._pending or path in self._errors:
            return
        self._pending.add(path)
        self._loader.submit(path, _load_working_and_size, path)

    def _on_loaded(self, path, result):
        img, size = result
        self._pending.discard(path)
        self._full_sizes[path] = size
        self._cache[path] = img
        current = self._current_path()
        while len(self._cache) > CACHE_SIZE:
            oldest = next(k for k in self._cache if k != current)
            del self._cache[oldest]
        if path == current:
            self._activate()

    def _on_load_failed(self, path, msg):
        self._pending.discard(path)
        self._errors[path] = msg
        if path == self._current_path():
            self.neg_canvas.set_placeholder(f"Kan niet laden:\n{msg}")

    def _current_path(self):
        return self.photos[self.index].path if self.photos else None

    @property
    def s(self) -> proc.EditSettings:
        return self.photos[self.index].settings

    # ================================================================== verwerking
    def _activate(self):
        s = self.s
        self._update_rot_img()
        if s.crop is None:
            s.crop = proc.auto_crop(self._rot_img)
        if s.film_base is None:
            s.film_base = proc.estimate_film_base(self._rot_img, s.crop)
            s.base_source = "auto"
        self._sync_controls()
        self._refresh_negative()
        self._recompute_positive()
        self._check_exposure()

    def _check_exposure(self):
        if not is_raw(self._current_path()):
            self._check_bitmap_clipping()
            return
        frac = proc.saturated_fraction(self._rot_img, self.s.crop)
        if frac > 0.002:
            self.status_lbl.setText(
                f"<span style='color:#e8a33d'>⚠ {frac:.1%} van het beeld is overbelicht in de scan "
                "(wit in het negatief, zwart in het positief). Die informatie is verloren; "
                "fotografeer het negatief korter belicht.</span>")

    def _check_bitmap_clipping(self):
        """JPG/TIFF: staat een kleurkanaal op het maximum (afgekapt)? Bij camera-JPG's van
        een oranje negatief gebeurt dat vaak met rood (camera-witbalans + licht belicht).
        Die informatie is dan weg: kleuren kunnen niet kloppen."""
        c = proc.apply_crop(self._rot_img, self.s.crop)[::2, ::2]
        frac = bitmap_clipped(c)
        names = [n for n, f in zip(("rood", "groen", "blauw"), frac) if f > 0.02]
        if not names:
            return
        worst = float(frac.max())
        what = " en ".join(names)
        self.status_lbl.setText(
            f"<span style='color:#e8a33d'>⚠ In deze JPG/TIFF is het kanaal {what} in "
            f"{worst:.0%} van het beeld afgekapt (op het maximum). Die kleurinformatie zit niet "
            "meer in het bestand, dus de kleuren kunnen niet kloppen.<br>Gebruik de RAW als die "
            "er is. Fotografeer je in JPG: zet de witbalans handmatig op de filmrand (of de lege "
            "lichtbron) en belicht lager, zodat de filmrand ruim onder wit blijft.</span>")

    def _update_rot_img(self):
        """Werkbeeld in de huidige draaiing + wat 100% (1:1 met het origineel) is."""
        path = self._current_path()
        self._rot_img = proc.oriented(self._cache[path], self.s.rotation, self.s.flip)
        fw, fh = self._full_sizes.get(path, (self._rot_img.shape[1], self._rot_img.shape[0]))
        if self.s.rotation % 2:
            fw, fh = fh, fw
        k = fw / self._rot_img.shape[1]
        for c in (self.neg_canvas, self.pos_canvas):
            c.set_full_scale(k)
            c.clear_detail()

    # ================================================================== 1:1 detail
    def _on_detail_requested(self, which, seq, region):
        if self._rot_img is None:
            return
        path = self._current_path()
        canvas = self.neg_canvas if which == "neg" else self.pos_canvas
        if self._full is None or self._full[0] != path:
            canvas.set_detail_loading(True)
            if self._full_loading != path:
                self._full_loading = path
                self._full = None
                self._full_loader.submit(path, load_full, path)
            return  # na het laden vragen de canvassen opnieuw
        full_rot = proc.oriented(self._full[1], self.s.rotation, self.s.flip, copy=False)  # view
        self._detail_runner.submit(
            f"{which}|{seq}|{path}", _render_detail, which, full_rot, region, replace(self.s),
            self._pp, self.show_wb_chk.isChecked(), self._rot_img)

    def _on_detail_done(self, key, result):
        which, seq, path = key.split("|", 2)
        if path != self._current_path():
            return
        arr, region = result
        (self.neg_canvas if which == "neg" else self.pos_canvas).set_detail(int(seq), region, arr)

    def _on_full_loaded(self, path, arr):
        self._full_loading = None
        if path != self._current_path():
            return  # intussen verder gebladerd
        self._full = (path, arr)
        self.neg_canvas.request_detail()
        self.pos_canvas.request_detail()

    def _on_full_failed(self, path, msg):
        self._full_loading = None
        for c in (self.neg_canvas, self.pos_canvas):
            c.set_detail_loading(False)
        self.status_lbl.setText(f"Volle resolutie laden mislukt: {msg}")

    def _sync_controls(self):
        s = self.s
        self.auto_bal_chk.blockSignals(True)
        self.auto_bal_chk.setChecked(s.auto_balance)
        self.auto_bal_chk.blockSignals(False)
        for attr, sl in self.sliders.items():
            sl.set_value(getattr(s, attr))
        self.chroma_sl.set_value(s.chroma_nr)
        for attr, box in self.cc_boxes.items():
            box.set_value(getattr(s, attr))
        self.curve_editor.set_curves({c: getattr(s, c) for c in proc.CURVE_CHANNELS})
        self._update_swatch()

    def _update_swatch(self):
        s = self.s
        if s.film_base is None:
            return
        r, g, b = proc.color_to_display(s.film_base)
        self.swatch.setStyleSheet(f"background: rgb({r},{g},{b}); border: 1px solid #888;")
        src = {"picked": "gekozen met pipet",
               "copied": "overgenomen van andere foto"}.get(s.base_source, "automatisch geschat")
        self.base_lbl.setText(f"{src}\nRGB {r}, {g}, {b}")

    def _refresh_negative(self):
        if self._rot_img is None:
            return
        base = self.s.film_base if self.show_wb_chk.isChecked() else None
        self.neg_canvas.set_image(proc.render_negative(self._rot_img, base))
        self.neg_canvas.set_crop(self.s.crop)

    def _recompute_positive(self):
        if self._rot_img is None:
            return
        s = self.s
        self._pp = proc.positive_params(self._rot_img, s.crop, s.film_base, s.auto_balance)
        self._pos_idx, self._pos_stops = proc.positive_index(
            self._rot_img, s.crop, s.film_base, s.auto_balance, self._pp,
            s.chroma_nr, self.pos_canvas.full_scale())
        self._apply_tone()

    def _apply_tone(self):
        if self._pos_idx is None:
            return
        out = proc.preview_positive(self._pos_idx, self._pos_stops, self.s,
                                    self.pos_canvas.full_scale())
        self.pos_canvas.set_image(out)
        sub = np.ascontiguousarray(out[::3, ::3])
        self.curve_editor.set_histogram(
            [cv2.calcHist([sub], [c], None, [256], [0, 256]).ravel() for c in range(3)])

    # ================================================================== acties
    def _on_pick_toggled(self, on):
        self.neg_canvas.set_pick_mode(on)
        self.neg_canvas.set_crop_editable(not on)
        if on:
            self.status_lbl.setText("Klik in het negatief op een stuk onbelichte film "
                                    "(de oranje rand tussen de beelden of bij de perforatie).")
        else:
            self.status_lbl.clear()

    def _on_pick(self, nx, ny):
        if self._rot_img is None:
            return
        self._push_undo()
        s = self.s
        s.film_base = proc.sample_color(self._rot_img, nx, ny)
        s.base_source = "picked"
        self.pick_btn.setChecked(False)
        self._update_swatch()
        self._refresh_negative()
        self._recompute_positive()

    def _auto_base(self):
        if self._rot_img is None:
            return
        self._push_undo()
        s = self.s
        s.film_base = proc.estimate_film_base(self._rot_img, s.crop)
        s.base_source = "auto"
        self._update_swatch()
        self._refresh_negative()
        self._recompute_positive()

    def _apply_base_all(self):
        s = self.s
        if s.film_base is None:
            return
        self._apply_to_all(["film_base", "base_source"], "Filmbasis")
        if s.base_source == "auto":  # bij de andere foto's is hij nu bewust gekozen
            for p in self.photos:
                if p.settings is not s:
                    p.settings.base_source = "copied"

    def _on_crop_changing(self, crop):
        if self._rot_img is None:
            return
        self.s.crop = tuple(crop)
        self._pos_timer.start()

    def _on_crop_drag_started(self):
        self._drag_snapshot = replace(self.s) if self._rot_img is not None else None

    def _on_crop_edited(self, crop):
        self._on_crop_changing(crop)
        snap, self._drag_snapshot = self._drag_snapshot, None
        if snap is not None and snap.crop != self.s.crop:
            self._push_undo(snapshot=snap)
            self.s.crop_manual = True

    def _set_crop(self, crop, manual: bool = True):
        if self._rot_img is None:
            return
        self._push_undo()
        self.s.crop = tuple(crop)
        self.s.crop_manual = manual
        self.neg_canvas.set_crop(self.s.crop)
        self._recompute_positive()

    def _auto_crop(self):
        if self._rot_img is not None:
            self._set_crop(proc.auto_crop(self._rot_img), manual=False)

    def _rotate(self, delta):
        if self._rot_img is None:
            return
        self._push_undo()
        s = self.s
        s.rotation = (s.rotation + (-delta if s.flip else delta)) % 4
        s.crop = proc.rotate_crop(s.crop, delta)
        self._update_rot_img()
        self._refresh_negative()
        self._recompute_positive()
        self._sync_strip()

    def _mirror(self, horizontal: bool):
        """Spiegelen zoals op het scherm: links/rechts of boven/onder."""
        if self._rot_img is None:
            return
        self._push_undo()
        _mirror_settings(self.s, horizontal)
        self._update_rot_img()
        self._refresh_negative()
        self._recompute_positive()
        self._sync_strip()

    def _mirror_all(self):
        """Alle foto's links/rechts spiegelen (bv. hele rol door de verkeerde kant
        gefotografeerd). Eén Ctrl+Z draait het op alle foto's terug."""
        if not self.photos:
            return
        self._group_seq += 1
        for p in self.photos:
            self._push_undo(photo=p, group=self._group_seq)
            _mirror_settings(p.settings, True)
        self._last_change = (None, None, 0.0)
        if self._rot_img is not None:
            self._update_rot_img()
            self._refresh_negative()
            self._recompute_positive()
        self._sync_strip()
        self._update_undo_buttons()
        self.status_lbl.setText(f"{len(self.photos)} foto's gespiegeld. "
                                "Ctrl+Z = op alle foto's terug.")

    def _rotate_all_180(self):
        for p in self.photos:
            self._push_undo(photo=p)
            st = p.settings
            st.rotation = (st.rotation + 2) % 4
            if st.crop is not None:
                st.crop = proc.rotate_crop(st.crop, 2)
        self._last_change = (None, None, 0.0)
        if self._rot_img is not None:
            self._update_rot_img()
            self._refresh_negative()
            self._recompute_positive()
        self._sync_strip()
        self.status_lbl.setText(f"{len(self.photos)} foto's 180° gedraaid. "
                                "Ctrl+Z draait de huidige foto terug.")

    # ================================================================== export
    def _export(self):
        if not self.photos or getattr(self, "_export_thread", None) is not None:
            return
        self.pick_btn.setChecked(False)
        dlg = ExportDialog(self._current_path(), len(self.photos), self,
                           default_dir=self.roll.export if self.roll else None)
        if dlg.exec() != ExportDialog.DialogCode.Accepted:
            return
        photos = self.photos if dlg.export_all() else [self.photos[self.index]]
        out_dir = dlg.out_dir()
        self.exportTargets.emit([t for p in photos for t in output_paths(p.path, out_dir, dlg.formats())])

        prog = QProgressDialog("Exporteren…", "Annuleren", 0, len(photos), self)
        prog.setWindowTitle("Exporteren")
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(0)
        prog.setAutoClose(False)
        prog.setAutoReset(False)
        prog.setValue(0)

        thread = ExportThread(photos, out_dir, dlg.formats(), dlg.quality(), self)
        errors: list[str] = []
        thread.progress.connect(lambda i, name: (prog.setValue(i), prog.setLabelText(
            f"Exporteren {i + 1} van {len(photos)}: {name}")))
        thread.failed.connect(lambda name, err: errors.append(f"{name}: {err}"))
        exported: list[str] = []
        thread.exported.connect(exported.append)
        prog.canceled.connect(thread.cancel)
        prog.canceled.connect(lambda: prog.setLabelText("Annuleren na de huidige foto…"))

        def finished(done, cancelled):
            prog.close()
            self._export_thread = None
            thread.deleteLater()
            if self.live_folder:
                # live mode: geëxporteerde foto's uit de wachtrij; alleen een melding bij fouten
                self.remove_photos(exported)
                left = len(self.photos)
                self.status_lbl.setText(
                    f"{len(exported)} geëxporteerd naar {out_dir} en uit de wachtrij gehaald. "
                    f"Nog {left} in de wachtrij." if exported else "Niets geëxporteerd.")
                if errors or cancelled:
                    self._show_export_result(done, cancelled, errors, out_dir)
                return
            self._show_export_result(done, cancelled, errors, out_dir)

        thread.finished_all.connect(finished)
        self._export_thread = thread
        thread.start()

    def _show_export_result(self, done, cancelled, errors, out_dir):
        word = "foto" if done == 1 else "foto's"
        msg = f"{done} {word} geëxporteerd naar:\n{out_dir}"
        if cancelled:
            msg += "\n\nGeannuleerd."
        if errors:
            msg += "\n\nMislukt:\n" + "\n".join(errors[:10])
        box = QMessageBox(QMessageBox.Icon.Warning if errors else QMessageBox.Icon.Information,
                          "Exporteren", msg, parent=self)
        open_btn = box.addButton("Map openen", QMessageBox.ButtonRole.ActionRole) if done else None
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if open_btn is not None and box.clickedButton() is open_btn:
            os.startfile(out_dir)

    def _on_auto_balance(self, on):
        self._push_undo()
        self.s.auto_balance = on
        self._recompute_positive()

    def _on_slider(self, attr: str, v: float):
        if not self.photos:
            return
        self._push_undo(attr)
        setattr(self.s, attr, v)
        self._apply_tone()

    def _on_cc(self, attr: str, v: int):
        if not self.photos or self._rot_img is None:
            self.cc_boxes[attr].set_value(getattr(self.s, attr) if self.photos else 0)
            return
        self._push_undo(attr)
        setattr(self.s, attr, v)
        self._apply_tone()

    def _reset_cc(self):
        if self._rot_img is None or not any(getattr(self.s, a) for a in proc.CC_ATTRS):
            return
        self._push_undo()
        for a in proc.CC_ATTRS:
            setattr(self.s, a, 0)
        self._sync_controls()
        self._apply_tone()

    def _apply_cc_all(self):
        self._apply_to_all(list(proc.CC_ATTRS), "Kleurcorrectie (C/M/Y/B)")

    def _apply_to_all(self, attrs: list[str], label: str):
        """Eén instelling (de waarde van de huidige foto) op alle foto's zetten; de rest van
        de bewerkingen per foto blijft. Eén Ctrl+Z draait het op alle foto's terug."""
        if not self.photos or self._rot_img is None:
            return
        vals = {a: getattr(self.s, a) for a in attrs}
        self._group_seq += 1
        changed = 0
        for p in self.photos:
            # Ook bij foto's die al gelijk waren een stap vastleggen: zo lopen de
            # geschiedenissen gelijk en draait Ctrl+Z (vanaf elke foto) dezelfde actie terug.
            changed += any(getattr(p.settings, a) != v for a, v in vals.items())
            self._push_undo(photo=p, group=self._group_seq)
            for a, v in vals.items():
                setattr(p.settings, a, v)
        self._last_change = (None, None, 0.0)
        self._update_undo_buttons()
        self.status_lbl.setText(f"{label} toegepast op alle {len(self.photos)} foto's "
                                f"({changed} aangepast). Ctrl+Z = op alle foto's terug.")

    def _curve_menu(self, btn, attr: str, name: str, pos):
        menu = QMenu(btn)
        menu.addAction(f"Curve {name} op alle foto's toepassen").triggered.connect(
            lambda _checked=False: self._apply_to_all([attr], f"Curve {name}"))
        menu.addAction("Alle curves (RGB, R, G, B) op alle foto's toepassen").triggered.connect(
            lambda _checked=False: self._apply_to_all(list(proc.CURVE_CHANNELS), "Alle curves"))
        menu.exec(btn.mapToGlobal(pos))

    def _on_chroma_nr(self, v):
        if not self.photos:
            return
        self._push_undo("chroma_nr")
        self.s.chroma_nr = v
        self.pos_canvas.content_changed()
        self._chroma_timer.start()

    def _reset_tone(self):
        self._push_undo()
        s = self.s
        for attr in BASIC_ATTRS:
            setattr(s, attr, getattr(proc.EditSettings, attr))
        s.auto_balance = True
        self._sync_controls()
        self._recompute_positive()

    # ------------------------------------------------------------------ tooncurve
    def _on_curve_channel(self, i: int):
        self.curve_editor.set_channel(self.curve_group.button(i).property("curve_attr"))

    def _on_curve_drag_started(self):
        self._curve_snapshot = replace(self.s) if self._rot_img is not None else None

    def _on_curve_changing(self, attr, pts):
        if self._rot_img is None:
            return
        setattr(self.s, attr, tuple(pts))
        self._tone_timer.start()  # samenvoegen: hooguit één render per event-ronde

    def _on_curve_edited(self, attr, pts):
        self._on_curve_changing(attr, pts)
        snap, self._curve_snapshot = self._curve_snapshot, None
        if snap is not None and getattr(snap, attr) != getattr(self.s, attr):
            self._push_undo(snapshot=snap)

    def _reset_curves(self, only_current: bool):
        if self._rot_img is None:
            return
        attrs = [self.curve_editor.channel] if only_current else list(proc.CURVE_CHANNELS)
        if all(getattr(self.s, a) == proc.IDENTITY_CURVE for a in attrs):
            return
        self._push_undo()
        for a in attrs:
            setattr(self.s, a, proc.IDENTITY_CURVE)
        self._sync_controls()
        self._apply_tone()
