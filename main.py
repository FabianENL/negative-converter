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


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Negative Converter")
    app.setOrganizationName("NegativeConverter")  # voor QSettings (onthouden exportkeuzes)
    app.setStyle("Fusion")
    app.setPalette(dark_palette())
    # Windows-standaard (500 ms) is te lang: een bewuste tweede klik (bv. slider-bolletje
    # vergrendelen) werd dan als dubbelklik gezien
    app.styleHints().setMouseDoubleClickInterval(DOUBLE_CLICK_MS)
    win = MainWindow()
    win.show()
    if len(sys.argv) > 1:  # bestanden/mappen als argument meegeven kan ook
        win.import_view.add_paths(sys.argv[1:])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
