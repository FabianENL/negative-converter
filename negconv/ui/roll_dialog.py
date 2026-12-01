"""Venster 'Nieuwe filmrol' (live mode): naam, locatie en template voor een rol, en
choose_roll() om een bestaande rol te openen (live mode en importscherm).

De naam wordt samengesteld als '<datum> <film> <verlopen> <tekst>' (live.roll_name) en kan
daarna nog met de hand aangepast worden. De rol wordt <locatie>/<naam>/ met scans/ en export/.
"""
from __future__ import annotations

import os
from datetime import date

from PySide6.QtCore import QDate, QSettings
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from ..live import Roll, clean_name, roll_name

FILM_HISTORY = 20  # zoveel filmnamen onthouden in de keuzelijst


def choose_roll(parent, title: str, create_ok: bool) -> Roll | None:
    """Bestaande filmrol kiezen met een mapvenster (begint bij de laatste locatie).

    Geen map 'scans' erin: met create_ok vragen of hij een rol moet worden (scans + export
    aanmaken), anders een melding.
    """
    st = QSettings()
    start = st.value("roll/location", "", type=str) or os.path.expanduser("~")
    d = QFileDialog.getExistingDirectory(parent, title, start)
    if not d:
        return None
    roll = Roll.from_folder(d)
    if not roll.exists():
        if not create_ok:
            QMessageBox.information(
                parent, title, f"'{roll.name}' is geen filmrol: er staat geen map 'scans' in.\n\n"
                "Kies de map van de rol (waarin 'scans' en 'export' staan).")
            return None
        if QMessageBox.question(
                parent, title, f"'{roll.name}' is nog geen filmrol (er staat geen map 'scans' in).\n\n"
                "Toch als filmrol gebruiken? Dan worden de mappen scans en export aangemaakt."
                ) != QMessageBox.StandardButton.Yes:
            return None
        try:
            roll.create()
        except OSError as e:
            QMessageBox.warning(parent, title, f"Kon de mappen niet aanmaken:\n{e}")
            return None
    else:
        try:  # export mag ontbreken (bv. weggehaald)
            os.makedirs(roll.export, exist_ok=True)
        except OSError:
            pass
    st.setValue("roll/location", os.path.dirname(roll.root))
    return roll


class RollDialog(QDialog):
    def __init__(self, templates: list[str], active_template: str | None, n_queue: int = 0,
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle("Nieuwe filmrol")
        self.setMinimumWidth(560)
        st = QSettings()
        self.roll: Roll | None = None

        # --- naam: datum, film, verlopen, eigen tekst
        self.ed_date = QDateEdit(QDate.currentDate())
        self.ed_date.setCalendarPopup(True)
        self.ed_date.setDisplayFormat("dd-MM-yyyy")
        self.cb_film = QComboBox()
        self.cb_film.setEditable(True)
        self.cb_film.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        films = st.value("roll/films", [], type=list)
        self.cb_film.addItems([str(f) for f in films])
        self.cb_film.setCurrentText("")
        self.cb_film.lineEdit().setPlaceholderText("bv. Kodak Portra 400")
        self.chk_expired = QCheckBox("Verlopen film")
        self.ed_text = QLineEdit()
        self.ed_text.setPlaceholderText("locatie, activiteit of eigen tekst")
        self.ed_name = QLineEdit()
        self.ed_name.setToolTip("Wordt automatisch ingevuld; je kunt hem ook zelf aanpassen.")
        self._name_manual = False
        self.ed_name.textEdited.connect(self._on_name_edited)

        # --- locatie
        loc = st.value("roll/location", "", type=str)
        if not loc or not os.path.isdir(loc):
            loc = os.path.join(os.path.expanduser("~"), "Pictures")
        self.ed_loc = QLineEdit(os.path.normpath(loc))
        browse = QPushButton("Bladeren…")
        browse.clicked.connect(self._browse)
        loc_row = QHBoxLayout()
        loc_row.addWidget(self.ed_loc, 1)
        loc_row.addWidget(browse)

        # --- template
        self.cb_tpl = QComboBox()
        self.cb_tpl.addItem("Geen")
        self.cb_tpl.addItems(templates)
        want = st.value("roll/template", "", type=str) or active_template or ""
        if want in templates:
            self.cb_tpl.setCurrentText(want)
        self.cb_tpl.setToolTip("Elke nieuwe foto in deze rol krijgt dit template.")

        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color: #9a9a9a;")
        what = "De foto in de wachtrij wordt" if n_queue == 1 else \
            f"De {n_queue} foto's in de wachtrij worden"
        queue_note = QLabel(
            f"{what} gesloten zonder te exporteren. "
            "De bestanden en bewerkingen blijven bewaard in de map van de vorige rol.")
        queue_note.setWordWrap(True)
        queue_note.setStyleSheet("color: #e0a030;")
        queue_note.setVisible(n_queue > 0)

        form = QFormLayout()
        form.addRow("Datum:", self.ed_date)
        form.addRow("Film:", self.cb_film)
        form.addRow("", self.chk_expired)
        form.addRow("Omschrijving:", self.ed_text)
        form.addRow("Naam:", self.ed_name)
        form.addRow("Locatie:", _wrap(loc_row))
        form.addRow("Template:", self.cb_tpl)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.ok_btn = self.buttons.addButton("Rol starten", QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.info)
        lay.addWidget(queue_note)
        lay.addWidget(self.buttons)

        self.ed_date.dateChanged.connect(self._update_name)
        self.cb_film.editTextChanged.connect(self._update_name)
        self.chk_expired.toggled.connect(self._update_name)
        self.ed_text.textChanged.connect(self._update_name)
        self.ed_name.textChanged.connect(self._update_info)
        self.ed_loc.textChanged.connect(self._update_info)
        self._update_name()
        self.cb_film.setFocus()

    # ------------------------------------------------------------------
    def _composed(self) -> str:
        d = self.ed_date.date()
        return roll_name(date(d.year(), d.month(), d.day()), self.cb_film.currentText(),
                         self.chk_expired.isChecked(), self.ed_text.text())

    def _on_name_edited(self, text: str):
        # zelf getypt: niet meer automatisch overschrijven (leeg maken = weer automatisch)
        self._name_manual = bool(text.strip())

    def _update_name(self, *_):
        if not self._name_manual:
            self.ed_name.setText(self._composed())

    def _target(self) -> str | None:
        name = clean_name(self.ed_name.text())
        loc = self.ed_loc.text().strip()
        if not name or not loc:
            return None
        return os.path.normpath(os.path.join(loc, name))

    def _update_info(self, *_):
        target = self._target()
        self.ok_btn.setEnabled(target is not None)
        if target is None:
            self.info.setText("Vul een naam en locatie in.")
        elif os.path.isdir(target):
            self.info.setText(f"Map bestaat al: {target}\nDe foto's die er al in staan komen "
                              "in de wachtrij; nieuwe foto's worden erbij gezet (in scans).")
        else:
            self.info.setText(f"Wordt aangemaakt: {target}\n  met de mappen scans en export")

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Locatie voor de filmrol", self.ed_loc.text())
        if d:
            self.ed_loc.setText(os.path.normpath(d))

    def _accept(self):
        target = self._target()
        if target is None:
            return
        roll = Roll(target)
        try:
            roll.create()
        except OSError as e:
            QMessageBox.warning(self, "Nieuwe filmrol", f"Kon de map niet aanmaken:\n{e}")
            return
        st = QSettings()
        st.setValue("roll/location", os.path.dirname(roll.root))
        st.setValue("roll/template", self.template() or "")
        film = self.cb_film.currentText().strip()
        if film:
            films = [f for f in st.value("roll/films", [], type=list) if f != film]
            st.setValue("roll/films", [film] + films[:FILM_HISTORY - 1])
        self.roll = roll
        self.accept()

    # resultaat
    def template(self) -> str | None:
        return None if self.cb_tpl.currentIndex() == 0 else self.cb_tpl.currentText()


def _wrap(layout) -> QWidget:
    w = QWidget()
    layout.setContentsMargins(0, 0, 0, 0)
    w.setLayout(layout)
    return w
