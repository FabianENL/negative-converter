from __future__ import annotations

import os

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMainWindow, QStackedWidget

from .. import sidecar
from ..processing import EditSettings
from .editor_view import EditorView, Photo
from .import_view import ImportView
from .live_watcher import LiveWatcher


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Negative Converter")
        self.resize(1500, 900)
        self._settings: dict[str, EditSettings] = {}  # bewerkingen blijven bewaard per bestand
        self._saved: dict[str, dict] = {}              # wat er op schijf staat (per bestand)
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
        self.editor.backRequested.connect(self._back_to_import)
        self.editor.exportTargets.connect(self._on_export_targets)

    def closeEvent(self, e):
        thread = getattr(self.editor, "_export_thread", None)
        if thread is not None:  # lopende export netjes stoppen na de huidige foto
            thread.cancel()
            thread.wait()
        self.save_all()
        super().closeEvent(e)

    # ------------------------------------------------------------------ opslaan
    def settings_for(self, path: str) -> EditSettings:
        """Bewerkingen van een foto: uit het geheugen, anders uit het opslagbestand
        (vorige sessie), anders standaard."""
        s = self._settings.get(path)
        if s is None:
            s = sidecar.load(path) or EditSettings()
            self._settings[path] = s
            self._saved[path] = sidecar.to_dict(s)
        return s

    def save_all(self):
        """Veranderde bewerkingen wegschrijven naast de foto (zie negconv/sidecar.py)."""
        for path, s in self._settings.items():
            d = sidecar.to_dict(s)
            if d == self._saved.get(path):
                continue
            if not os.path.exists(path):  # foto weg (bv. naar de prullenbak in live mode)
                continue
            try:
                sidecar.save(path, s)
            except OSError as e:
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

    # ------------------------------------------------------------------ live mode
    def _photo(self, path: str) -> Photo:
        return Photo(path, self.settings_for(path))

    def _start_live(self, folder: str):
        self._stop_live()
        self._live = LiveWatcher(folder, self)
        self._live.photoAdded.connect(lambda p: self.editor.live_add(self._photo(p)))
        self._live.photoReplaced.connect(lambda old, new: self.editor.live_replace(old, self._photo(new)))
        self.editor.start_live(folder)
        self.stack.setCurrentWidget(self.editor)

    def _stop_live(self):
        if self._live is not None:
            self._live.stop()
            self._live.deleteLater()
            self._live = None

    def _back_to_import(self):
        self.save_all()
        self._stop_live()
        self.stack.setCurrentWidget(self.import_view)

    def _on_export_targets(self, paths):
        if self._live is not None:  # export in de live-map zelf niet als nieuwe foto zien
            self._live.ignore(paths)
