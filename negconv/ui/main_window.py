from __future__ import annotations

import os
import sqlite3

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QFileDialog, QMainWindow, QMessageBox, QStackedWidget

from .. import sidecar
from ..processing import EditSettings
from ..store import EditStore
from .editor_view import EditorView, Photo
from .import_view import ImportView
from .live_watcher import LiveWatcher


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Negative Converter")
        self.resize(1500, 900)
        self._settings: dict[str, EditSettings] = {}  # bewerkingen blijven bewaard per bestand
        self._saved: dict[str, dict] = {}              # wat er opgeslagen is (per bestand)
        self.store = EditStore()  # één database in de programmamap (negconv/store.py)
        self._save_errors: set[str] = set()
        # Automatisch opslaan: elke seconde kijken welke foto's veranderd zijn. Zo hoeft
        # geen enkele plek die iets aanpast (schuif, undo, "op alle foto's"…) eraan te denken.
        self._save_timer = QTimer(self)
        self._save_timer.setInterval(1000)
        self._save_timer.timeout.connect(self.save_all)
        self._save_timer.start()
        self._live: LiveWatcher | None = None

        self.import_view = ImportView()
        self.editor = EditorView()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.import_view)
        self.stack.addWidget(self.editor)
        self.setCentralWidget(self.stack)

        self.import_view.startRequested.connect(self._start_editing)
        self.import_view.liveRequested.connect(self._start_live)
        self.import_view.rollRequested.connect(self._open_roll)
        self.editor.backRequested.connect(self._back_to_import)
        self.editor.exportTargets.connect(self._on_export_targets)
        self.editor.rollStarted.connect(self._on_roll_started)
        self.editor.liveForRollRequested.connect(self._live_for_roll)

    def closeEvent(self, e):
        thread = getattr(self.editor, "_export_thread", None)
        if thread is not None:  # lopende export netjes stoppen na de huidige foto
            thread.cancel()
            thread.wait()
        self.save_all()
        self.store.close()
        super().closeEvent(e)

    # ------------------------------------------------------------------ opslaan
    def settings_for(self, path: str) -> EditSettings:
        """Bewerkingen van een foto: uit het geheugen, anders uit de database (vorige
        sessie), anders standaard."""
        s = self._settings.get(path)
        if s is None:
            try:
                s = self.store.load(path)
            except sqlite3.Error:
                s = None
            s = s or EditSettings()
            self._settings[path] = s
            self._saved[path] = sidecar.to_dict(s)
        return s

    def save_all(self):
        """Veranderde bewerkingen opslaan in de database (zie negconv/store.py)."""
        for path, s in self._settings.items():
            d = sidecar.to_dict(s)
            if d == self._saved.get(path):
                continue
            if not os.path.exists(path):  # foto weg (bv. naar de prullenbak in live mode)
                continue
            try:
                self.store.save(path, s)
            except (OSError, sqlite3.Error) as e:
                if path not in self._save_errors:
                    self._save_errors.add(path)
                    self.editor.status_lbl.setText(
                        f"Bewerkingen opslaan mislukt voor {os.path.basename(path)}: {e}")
                continue
            self._save_errors.discard(path)
            self._saved[path] = d

    def _start_editing(self, index: int):
        paths = self.import_view.paths()
        if not paths:
            return
        self._stop_live()
        self.editor.stop_live()
        photos = [Photo(p, self.settings_for(p)) for p in paths]
        self.stack.setCurrentWidget(self.editor)
        self.editor.set_photos(photos, index)

    def _open_roll(self, roll):
        """Importscherm → 'Filmrol openen': foto's uit <rol>/scans bewerken."""
        paths = roll.photos()
        if not paths:
            QMessageBox.information(self, "Filmrol openen",
                                    f"Er staan nog geen foto's in\n{roll.scans}")
            return
        self._stop_live()
        self.editor.stop_live()
        photos = [Photo(p, self.settings_for(p)) for p in paths]
        self.stack.setCurrentWidget(self.editor)
        self.editor.set_photos(photos, 0)
        self.editor.set_roll(roll)

    # ------------------------------------------------------------------ live mode
    def _photo(self, path: str) -> Photo:
        return Photo(path, self.settings_for(path))

    def _start_live(self, folder: str, roll=None):
        self._stop_live()
        QSettings().setValue("live/folder", folder)
        self._live = LiveWatcher(folder, self)
        self._live.photoAdded.connect(lambda p: self.editor.live_add(self._photo(p)))
        self._live.photoReplaced.connect(lambda old, new: self.editor.live_replace(old, self._photo(new)))
        self.editor.start_live(folder, roll)
        self.stack.setCurrentWidget(self.editor)

    def _live_for_roll(self, roll):
        """Geopende filmrol: live mode aanzetten (map van de camera-software kiezen)."""
        if roll is None or getattr(self.editor, "_export_thread", None) is not None:
            return
        start = QSettings().value("live/folder", "", type=str) or os.path.dirname(roll.root)
        d = QFileDialog.getExistingDirectory(
            self, "Live mode: map waar de camera-software in schrijft", start)
        if not d:
            return
        d = os.path.normpath(d)
        if os.path.normcase(d) in (os.path.normcase(roll.scans), os.path.normcase(roll.export)):
            QMessageBox.warning(self, "Live mode", "Kies de map waar de camera-software de foto's "
                                "in zet, niet de map 'scans' of 'export' van de rol zelf.")
            return
        self.save_all()
        self._start_live(d, roll)

    def _stop_live(self):
        if self._live is not None:
            self._live.stop()
            self._live.deleteLater()
            self._live = None

    def _back_to_import(self):
        self.save_all()
        self._stop_live()
        self.stack.setCurrentWidget(self.import_view)

    def _on_roll_started(self, roll):
        """Filmrol: alle foto's die al in <rol>/scans staan in de wachtrij; nieuwe foto's
        uit de live-map direct naar scans verplaatsen."""
        self.save_all()  # bewerkingen van de gesloten foto's van de vorige rol vastleggen
        if self._live is not None:
            self._live.live.move_to = roll.scans
        self.editor.live_load([self._photo(p) for p in roll.photos()])

    def _on_export_targets(self, paths):
        if self._live is not None:  # export in de live-map zelf niet als nieuwe foto zien
            self._live.ignore(paths)
