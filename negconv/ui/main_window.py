from __future__ import annotations

from PySide6.QtWidgets import QMainWindow, QStackedWidget

from ..processing import EditSettings
from .editor_view import EditorView, Photo
from .import_view import ImportView


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Negative Converter")
        self.resize(1500, 900)
        self._settings: dict[str, EditSettings] = {}  # bewerkingen blijven bewaard per bestand

        self.import_view = ImportView()
        self.editor = EditorView()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.import_view)
        self.stack.addWidget(self.editor)
        self.setCentralWidget(self.stack)

        self.import_view.startRequested.connect(self._start_editing)
        self.editor.backRequested.connect(lambda: self.stack.setCurrentWidget(self.import_view))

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
        photos = [Photo(p, self._settings.setdefault(p, EditSettings())) for p in paths]
        self.stack.setCurrentWidget(self.editor)
        self.editor.set_photos(photos, index)
