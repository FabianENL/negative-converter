"""Achtergrondtaken via QThreadPool, resultaten terug naar de UI-thread via signals."""
from __future__ import annotations

import traceback

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class TaskRunner(QObject):
    finished = Signal(str, object)   # key, resultaat
    failed = Signal(str, str)        # key, foutmelding

    def __init__(self, max_threads: int | None = None, parent=None):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        if max_threads:
            self.pool.setMaxThreadCount(max_threads)

    def submit(self, key: str, fn, *args):
        self.pool.start(_Task(self, key, fn, args))


class _Task(QRunnable):
    def __init__(self, runner: TaskRunner, key, fn, args):
        super().__init__()
        self.runner, self.key, self.fn, self.args = runner, key, fn, args

    def run(self):
        try:
            result = self.fn(*self.args)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._emit(self.runner.failed, self.key, str(e))
        else:
            self._emit(self.runner.finished, self.key, result)

    @staticmethod
    def _emit(signal, *args):
        try:
            signal.emit(*args)
        except RuntimeError:
            pass  # venster al gesloten terwijl de taak nog liep: resultaat niet meer nodig
