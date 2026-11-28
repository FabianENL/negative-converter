import sys

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from negconv.ui.main_window import MainWindow


DOUBLE_CLICK_MS = 200  # 125 was te kort (dubbelklik werkte niet meer), 500 te lang


def dark_palette() -> QPalette:
    p = QPalette()
    c = {
        QPalette.ColorRole.Window: (37, 37, 40),
        QPalette.ColorRole.WindowText: (225, 225, 225),
        QPalette.ColorRole.Base: (28, 28, 30),
        QPalette.ColorRole.AlternateBase: (45, 45, 48),
        QPalette.ColorRole.Text: (225, 225, 225),
        QPalette.ColorRole.Button: (52, 52, 56),
        QPalette.ColorRole.ButtonText: (225, 225, 225),
        QPalette.ColorRole.Highlight: (214, 150, 40),
        QPalette.ColorRole.HighlightedText: (20, 20, 20),
        QPalette.ColorRole.ToolTipBase: (50, 50, 54),
        QPalette.ColorRole.ToolTipText: (225, 225, 225),
    }
    for role, rgb in c.items():
        p.setColor(role, QColor(*rgb))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(110, 110, 110))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(110, 110, 110))
    return p


def selftest(app: QApplication, photo: str, out_dir: str) -> int:
    """Controle van een gebouwde .exe (zie CLAUDE.md, "De .exe bouwen"): exporteert één foto
    op volle resolutie en opent hem in de editor (schermafbeelding). 0 = gelukt."""
    import os
    import time
    import traceback

    from negconv import processing as proc
    from negconv.export import export_photo

    os.makedirs(out_dir, exist_ok=True)
    # de .exe heeft geen console: alles ook naar een logbestand
    log = open(os.path.join(out_dir, "selftest.log"), "w", encoding="utf-8")
    sys.stdout = sys.stderr = log
    try:
        t = time.time()
        written = export_photo(photo, proc.EditSettings(rotation=2), out_dir, ["jpg", "tif"])
        print(f"export: {[os.path.basename(w) for w in written]} in {time.time() - t:.1f} s")
        win = MainWindow()
        win.resize(1400, 900)
        win.show()
        win.import_view.add_paths([photo])
        win._start_editing(0)
        ed = win.editor
        t = time.time()
        while ed._pos_idx is None and time.time() - t < 60:
            app.processEvents()
            time.sleep(0.02)
        if ed._pos_idx is None:
            print("editor: foto niet geladen")
            return 1
        shot = os.path.join(out_dir, "selftest_editor.png")
        win.grab().save(shot)
        print(f"editor: geladen, schermafbeelding {shot}")
        win.close()
        return 0
    except Exception:  # noqa: BLE001 — alles melden, de .exe heeft geen console
        traceback.print_exc()
        return 1
    finally:
        log.flush()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Negative Converter")
    app.setOrganizationName("NegativeConverter")  # voor QSettings (onthouden exportkeuzes)
    app.setStyle("Fusion")
    app.setPalette(dark_palette())
    # Windows-standaard (500 ms) is te lang: een bewuste tweede klik (bv. slider-bolletje
    # vergrendelen) werd dan als dubbelklik gezien
    app.styleHints().setMouseDoubleClickInterval(DOUBLE_CLICK_MS)
    if len(sys.argv) == 4 and sys.argv[1] == "--selftest":
        sys.exit(selftest(app, sys.argv[2], sys.argv[3]))
    win = MainWindow()
    win.show()
    if len(sys.argv) > 1:  # bestanden/mappen als argument meegeven kan ook
        win.import_view.add_paths(sys.argv[1:])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
