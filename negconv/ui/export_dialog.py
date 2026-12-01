"""Exportdialoog en achtergrond-export met voortgang."""
from __future__ import annotations

import os
import traceback
from dataclasses import replace

from PySide6.QtCore import QSettings, QThread, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QRadioButton, QSpinBox, QVBoxLayout, QWidget,
)

from ..export import export_photo


class ExportDialog(QDialog):
    def __init__(self, current_path: str, n_photos: int, parent=None, default_dir: str | None = None):
        super().__init__(parent)
        self.setWindowTitle("Exporteren")
        self.setMinimumWidth(520)
        st = QSettings()

        # Bereik
        self.rb_current = QRadioButton(f"Huidige foto ({os.path.basename(current_path)})")
        self.rb_all = QRadioButton(f"Alle {n_photos} foto's")
        grp = QButtonGroup(self)
        grp.addButton(self.rb_current)
        grp.addButton(self.rb_all)
        (self.rb_all if st.value("export/all", False, bool) else self.rb_current).setChecked(True)
        scope = QVBoxLayout()
        scope.addWidget(self.rb_current)
        scope.addWidget(self.rb_all)

        # Formaat
        self.cb_jpg = QCheckBox("JPG (8-bit)")
        self.cb_jpg.setChecked(st.value("export/jpg", True, bool))
        self.sp_quality = QSpinBox()
        self.sp_quality.setRange(50, 100)
        self.sp_quality.setValue(st.value("export/quality", 95, int))
        self.sp_quality.setPrefix("kwaliteit ")
        self.cb_tif = QCheckBox("TIFF (16-bit) – voor verdere bewerking")
        self.cb_tif.setChecked(st.value("export/tif", False, bool))
        jpg_row = QHBoxLayout()
        jpg_row.addWidget(self.cb_jpg)
        jpg_row.addWidget(self.sp_quality)
        jpg_row.addStretch()
        fmt = QVBoxLayout()
        fmt.addLayout(jpg_row)
        fmt.addWidget(self.cb_tif)
        self.cb_jpg.toggled.connect(self._validate)
        self.cb_jpg.toggled.connect(self.sp_quality.setEnabled)
        self.cb_tif.toggled.connect(self._validate)
        self.sp_quality.setEnabled(self.cb_jpg.isChecked())

        # Map
        if not default_dir:  # filmrol: <rol>/export, anders <bronmap>/positief
            default_dir = os.path.join(os.path.dirname(current_path), "positief")
        self.ed_dir = QLineEdit(default_dir)
        browse = QPushButton("Bladeren…")
        browse.clicked.connect(self._browse)
        dir_row = QHBoxLayout()
        dir_row.addWidget(self.ed_dir, 1)
        dir_row.addWidget(browse)

        note = QLabel("Volle resolutie. Bestaande bestanden met dezelfde naam worden overschreven.")
        note.setStyleSheet("color: #9a9a9a;")
        note.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Foto's:", _wrap(scope))
        form.addRow("Formaat:", _wrap(fmt))
        form.addRow("Map:", _wrap(dir_row))

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.ok_btn = self.buttons.addButton("Exporteren", QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(note)
        lay.addWidget(self.buttons)
        self._validate()

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Exportmap kiezen", self.ed_dir.text())
        if d:
            self.ed_dir.setText(os.path.normpath(d))

    def _validate(self):
        self.ok_btn.setEnabled(self.cb_jpg.isChecked() or self.cb_tif.isChecked())

    def _accept(self):
        if not self.ed_dir.text().strip():
            return
        st = QSettings()
        st.setValue("export/all", self.rb_all.isChecked())
        st.setValue("export/jpg", self.cb_jpg.isChecked())
        st.setValue("export/tif", self.cb_tif.isChecked())
        st.setValue("export/quality", self.sp_quality.value())
        self.accept()

    # resultaat
    def export_all(self) -> bool:
        return self.rb_all.isChecked()

    def formats(self) -> list[str]:
        return [f for f, cb in (("jpg", self.cb_jpg), ("tif", self.cb_tif)) if cb.isChecked()]

    def quality(self) -> int:
        return self.sp_quality.value()

    def out_dir(self) -> str:
        return os.path.normpath(self.ed_dir.text().strip())


def _wrap(layout) -> QWidget:
    w = QWidget()
    layout.setContentsMargins(0, 0, 0, 0)
    w.setLayout(layout)
    return w


class ExportThread(QThread):
    progress = Signal(int, str)      # aantal klaar, naam van de volgende
    failed = Signal(str, str)        # bestand, fout
    exported = Signal(str)           # volledig pad van een gelukte foto
    finished_all = Signal(int, bool)  # aantal gelukt, geannuleerd

    def __init__(self, photos, out_dir, formats, quality, parent=None):
        super().__init__(parent)
        # Momentopnames van de instellingen: verder bewerken tijdens export is veilig
        self.jobs = [(p.path, replace(p.settings)) for p in photos]
        self.out_dir, self.formats, self.quality = out_dir, formats, quality
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        done = 0
        for i, (path, settings) in enumerate(self.jobs):
            if self._cancel:
                break
            self.progress.emit(i, os.path.basename(path))
            try:
                export_photo(path, settings, self.out_dir, self.formats, self.quality)
                done += 1
                self.exported.emit(path)
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self.failed.emit(os.path.basename(path), str(e))
        self.finished_all.emit(done, self._cancel)
