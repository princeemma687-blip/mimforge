# PyInstaller spec for Mimforge v2 (Windows). Lean: PySide6 + opencv only.
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src" / "mimforge_v2"

EXCLUDES = [
    "tkinter", "matplotlib", "scipy", "torch", "mujoco", "build123d",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtLocation",
    "PySide6.QtPositioning", "PySide6.QtSensors", "PySide6.QtSerialPort",
    "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPdf",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtStateMachine",
    "PySide6.QtTextToSpeech", "PySide6.QtWebSockets", "PySide6.Qt3DCore",
    "PySide6.Qt3DRender", "PySide6.Qt3DInput", "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation", "PySide6.Qt3DExtras", "PySide6.QtOpenGLWidgets",
    "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtSql", "PySide6.QtTest",
    "PySide6.QtQuick3DPhysics", "PySide6.QtQuick3DParticles",
    "PySide6.QtQuick3DXr", "PySide6.QtSpatialAudio", "PySide6.QtMultimediaWidgets",
]

DROP_SUBSTRINGS = [
    "Qt/translations/",          # 54 MB of UI translations; app is English
    "3DCore", "3DRender", "3DInput", "3DLogic", "3DAnimation", "3DExtras",
    "3DQuick", "Charts", "DataVisualization", "Location", "Sensors",
    "SerialPort", "Bluetooth", "Nfc", "Pdf", "RemoteObjects",
    "Scxml", "StateMachine", "TextToSpeech", "WebSockets",
    "Quick3DPhysics", "Quick3DParticles", "Quick3DXr",
    "SpatialAudio", "Designer", "Help", "Sql", "Test", "Graphs",
    "Wayland", "EglFS", "OpenGLWidgets", "MultimediaWidgets",
    "qtwebengine_locales/",      # keep only en-US below
    # --- bundle-shrink audit 2026-12-14 (verified in trimmed build) ---
    "qtwebengine_devtools_resources",  # devtools UI; app never opens devtools
    "QuickControls2Imagine", "QuickControls2FluentWinUI3",
    "QuickControls2Material", "QuickControls2Universal",
    # Fusion must stay: the app's Controls style resolves to
    # QtQuick.Controls.Fusion (frozen self-test 2026-12-14).
    # The dropped styles' PLUGINS must go with their libraries,
    # or the QtQuick.Controls import fails on orphaned plugins.
    "Controls/Imagine", "Controls/Material",
    "Controls/Universal", "Controls/FluentWinUI3",
    "LabsStyleKit",              # unused Labs module
    # QtWidgets + QtOpenGL must stay: PySide6.QtWebEngineQuick
    # links both (verified 2026-12-14 — frozen app fails to start
    # without either). Dropping WebEngine would free both.
    # libavif must stay: cv2 links it (verified 2026-12-14).
]

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[
        (str(SRC / "qml"), "mimforge_v2/qml"),
        (str(SRC / "assets"), "mimforge_v2/assets"),
        (str(ROOT / "bundled"), "bundled"),
        (str(ROOT / "qnx_template"), "qnx_template"),
    ],
    hiddenimports=["PySide6.QtQuick3D", "PySide6.QtWebEngineQuick", "PySide6.QtMultimedia"],
    hookspath=[],
    excludes=EXCLUDES,
)

def _keep(dest):
    d = dest.replace("\\", "/")
    if "qtwebengine_locales/" in d:
        return d.endswith("en-US.pak")
    return not any(s in d for s in DROP_SUBSTRINGS)

a.binaries = [b for b in a.binaries if _keep(b[0])]
a.datas = [d for d in a.datas if _keep(d[0])]

pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Mimforge", console=False,
          icon=str(SRC / "assets" / "mimforge.ico"))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Mimforge")
