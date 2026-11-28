# PyInstaller-recept voor Negative Converter (Windows).
#
# Bouwen:   .\.venv\Scripts\pyinstaller negative_converter.spec --noconfirm
# Resultaat: dist\NegativeConverter\NegativeConverter.exe (map-versie: start veel sneller
#            dan één los .exe-bestand, dat bij elke start ~200 MB moet uitpakken).
# Testen:   dist\NegativeConverter\NegativeConverter.exe --selftest <foto> <uitvoermap>
#            -> exporteert de foto en opent hem in de editor; zie <uitvoermap>\selftest.log
# -*- mode: python ; coding: utf-8 -*-

# Grote Qt-onderdelen die de app niet gebruikt (scheelt honderden MB).
EXCLUDES = [
    "tkinter", "unittest", "pydoc_data", "matplotlib", "IPython", "PIL",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel", "PySide6.QtWebSockets", "PySide6.QtQml", "PySide6.QtQuick",
    "PySide6.QtQuickWidgets", "PySide6.QtQuick3D", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtCharts",
    "PySide6.QtDataVisualization", "PySide6.QtGraphs", "PySide6.Qt3DCore", "PySide6.Qt3DRender",
    "PySide6.QtNetwork", "PySide6.QtSql", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
    "PySide6.QtSvg", "PySide6.QtSvgWidgets", "PySide6.QtDesigner", "PySide6.QtHelp",
    "PySide6.QtBluetooth", "PySide6.QtPositioning", "PySide6.QtLocation",
    "PySide6.QtSerialPort", "PySide6.QtSensors", "PySide6.QtTextToSpeech",
    "PySide6.QtSpatialAudio", "PySide6.QtRemoteObjects", "PySide6.QtScxml",
    "PySide6.QtStateMachine", "PySide6.QtNfc", "PySide6.QtHttpServer",
]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=0,
)
# Bestanden die via plugins meekomen maar die de app nooit laadt: video (OpenCV/ffmpeg),
# software-OpenGL, Qt Quick/QML/PDF (+ de PDF-plugin voor afbeeldingsformaten).
DROP = ("opencv_videoio_ffmpeg", "opengl32sw.dll", "qt6quick", "qt6qml", "qt6pdf", "qpdf.dll",
        "qt6virtualkeyboard", "qtvirtualkeyboard")
a.binaries = [b for b in a.binaries if not any(d in b[0].lower().replace("\\", "/").split("/")[-1]
                                               for d in DROP)]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="NegativeConverter",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,          # UPX geeft vaker valse virusmeldingen en kapotte Qt-DLL's
    console=False,      # vensterprogramma, geen zwart consolevenster
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="NegativeConverter",
)
