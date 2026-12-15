"""Offscreen Qt harness: open every Library practical through the real
Controller + QML, verify simulation state, render QtQuick3D frames,
and screenshot the Library and Robot screens. Evidence, not a test."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

HOME = tempfile.mkdtemp(prefix="mf-lib-harness-")
os.environ["MIMFORGE_V2_HOME"] = HOME

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtQml import QQmlApplicationEngine  # noqa: E402
from PySide6.QtWebEngineQuick import QtWebEngineQuick  # noqa: E402

QtWebEngineQuick.initialize()  # same as app.py; RobotScreen imports QtWebEngine

from mimforge_v2.backend.render3d import render_action  # noqa: E402
from mimforge_v2.backend.resources import resource_path  # noqa: E402
from mimforge_v2.controller import Controller  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/lib-harness")
OUT.mkdir(parents=True, exist_ok=True)

app = QGuiApplication([])
ctrl = Controller()
items = [i for i in ctrl.libraryItems if i["kind"] == "practical"]
print(f"libraryItems practicals: {len(items)}")
assert len(items) == 7

for it in items:
    ctrl.openLibraryPractical(it["id"])
    assert ctrl.project["isLibrary"] and ctrl.robot["name"], it["id"]
    poses = set()
    for frac in (0.1, 0.35, 0.6, 0.85):
        ctrl.setSimTime(ctrl.simDuration * frac)
        poses.add(round(ctrl.pose["shoulder"], 1))
        assert ctrl.sceneState.get("caption"), it["id"]
    if "--shots-only" in sys.argv:
        print(f"{it['id']}: robot={ctrl.robot['name']} dur={ctrl.simDuration:.1f}s "
              f"distinct shoulder poses={len(poses)} (render skipped)")
        continue
    render = render_action(ctrl._project.robot, prefer_qt=True)
    assert render["method"] == "qtquick3d", (it["id"], render["method"])
    assert len(render["gif_bytes"]) > 5000 and len(render["stills"]) >= 6, it["id"]
    print(f"{it['id']}: robot={ctrl.robot['name']} dur={ctrl.simDuration:.1f}s "
          f"distinct shoulder poses={len(poses)} qt3d gif={len(render['gif_bytes'])}B "
          f"stills={len(render['stills'])} blueprint={Path(ctrl.blueprintUrl[7:]).stat().st_size}B")

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("controller", ctrl)
engine.load(str(resource_path("mimforge_v2", "qml", "Main.qml")))
assert engine.rootObjects(), "QML failed to load"
win = engine.rootObjects()[0]
win.setWidth(1366)
win.setHeight(768)


def shot(name):
    img = app.primaryScreen().grabWindow(int(win.winId()))
    p = OUT / name
    img.save(str(p))
    print(f"shot {p} {img.width()}x{img.height()} {p.stat().st_size}B")


def sequence():
    ctrl.navigate.emit("library")
    QTimer.singleShot(600, lambda: (
        shot("library-screen.png"),
        ctrl.openLibraryPractical("hammering-a-nail"),
        ctrl.setSimPlaying(True),
        QTimer.singleShot(2500, lambda: (
            shot("robot-screen-hammer.png"),
            print(f"hammer simTime={ctrl.simTime:.2f} caption={ctrl.sceneState.get('caption')!r}"),
            app.quit()))))


QTimer.singleShot(800, sequence)
app.exec()
print("HARNESS OK")
