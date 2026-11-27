from __future__ import annotations

from PySide6.QtWidgets import QMainWindow, QStackedWidget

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
        super().closeEvent(e)

    def _start_editing(self, index: int):
        paths = self.import_view.paths()
        if not paths:
            return
        self._stop_live()
        self.editor.stop_live()
        photos = [Photo(p, self._settings.setdefault(p, EditSettings())) for p in paths]
        self.stack.setCurrentWidget(self.editor)
        self.editor.set_photos(photos, index)

    # ------------------------------------------------------------------ live mode
    def _photo(self, path: str) -> Photo:
        return Photo(path, self._settings.setdefault(path, EditSettings()))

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
        self._stop_live()
        self.stack.setCurrentWidget(self.import_view)

    def _on_export_targets(self, paths):
        if self._live is not None:  # export in de live-map zelf niet als nieuwe foto zien
            self._live.ignore(paths)
