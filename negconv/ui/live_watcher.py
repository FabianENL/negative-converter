"""Live mode in Qt: map periodiek scannen en nieuwe foto's doorgeven."""
from __future__ import annotations

import time

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from ..live import LiveFolder

POLL_MS = 500  # vangnet; meestal meldt Windows een wijziging direct


class LiveWatcher(QObject):
    photoAdded = Signal(str)
    photoReplaced = Signal(str, str)  # oud (JPG), nieuw (RAW)

    def __init__(self, folder: str, parent=None):
        super().__init__(parent)
        self.live = LiveFolder(folder)
        self.folder = self.live.folder
        self._fs = QFileSystemWatcher([self.folder], self)
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(150)
        self._soon.timeout.connect(self._scan)
        self._fs.directoryChanged.connect(lambda _: self._soon.start())
        self._poll = QTimer(self)
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self._scan)
        self._poll.start()

    def ignore(self, paths):
        self.live.ignore(paths)

    def stop(self):
        self._poll.stop()
        self._soon.stop()
        self._fs.removePaths(self._fs.directories())

    def _scan(self):
        for ev in self.live.scan(time.monotonic()):
            if ev[0] == "add":
                self.photoAdded.emit(ev[1])
            else:
                self.photoReplaced.emit(ev[1], ev[2])
