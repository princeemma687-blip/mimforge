"""GUI proof: launch the real app, open a proof project, screenshot every
screen + capture a 3D simulation frame sequence. Run under xvfb-run.

Usage: proof_shots.py <project_id> <out_dir>
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtWebEngineQuick import QtWebEngineQuick

from mimforge_v2.controller import Controller


def main():
    project_id, out_dir = sys.argv[1], Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    QtWebEngineQuick.initialize()
    app = QGuiApplication(sys.argv)
    controller = Controller()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("controller", controller)
    qml = Path(__file__).resolve().parents[1] / "src" / "mimforge_v2" / "qml" / "Main.qml"
    engine.load(str(qml))
    roots = engine.rootObjects()
    if not roots:
        print("[shots] FAILED to load UI")
        return 1
    win = roots[0]
    controller.proofOpenProject(project_id)
    print(f"[shots] project open: {controller.project.get('title')} robot={controller.robot.get('name')}")

    shots = []
    def grab(name):
        screen = QGuiApplication.primaryScreen()
        img = screen.grabWindow(int(win.winId()))
        path = out_dir / name
        img.save(str(path))
        shots.append(str(path))
        print(f"[shots] {name} {img.width()}x{img.height()} null={img.isNull()}")

    def robot_screen():
        return win.findChild(QObject, "robotScreen")

    steps = []
    def at(ms, fn):
        steps.append((ms, fn))

    at(2500, lambda: (setattr(win, "_x", None), win.setProperty("screen", "projects")))
    at(3500, lambda: grab("01-projects.png"))
    at(4000, lambda: win.setProperty("screen", "analysis"))
    at(7500, lambda: grab("02-analysis-steps.png"))
    at(8000, lambda: win.setProperty("screen", "robot"))
    at(12000, lambda: controller.setSimTime(controller.simDuration * 0.30))
    at(13400, lambda: grab("03-robot-3d-midtask.png"))
    at(13800, lambda: controller.setSimTime(controller.simDuration * 0.62))
    at(15000, lambda: grab("04-robot-3d-rinse.png"))
    # frame sequence for the recording
    seq_dir = out_dir / "sim-frames"
    seq_dir.mkdir(exist_ok=True)
    def seq(i, n=24):
        def _do():
            controller.setSimTime(controller.simDuration * i / (n - 1))
            QTimer.singleShot(350, lambda: grab(f"sim-frames/frame-{i:02d}.png"))
        return _do
    for i in range(24):
        at(15600 + i * 450, seq(i))
    base = 15600 + 24 * 450 + 600
    at(base, lambda: robot_screen() and robot_screen().setProperty("tab", 1))
    at(base + 3500, lambda: grab("05-blueprint.png"))
    def scroll_to_render():
        view = win.findChild(QObject, "blueprintView")
        if view:
            view.setProperty("url", controller.blueprintUrl + "#action-render")
    for k in range(5):
        at(base + 4000 + k * 700, scroll_to_render)
    at(base + 7800, lambda: grab("05b-blueprint-render.png"))
    def scroll_to_stills():
        view = win.findChild(QObject, "blueprintView")
        if view:
            view.runJavaScript("window.scrollBy(0, 850);")
    at(base + 8200, scroll_to_stills)
    at(base + 9400, lambda: grab("05c-blueprint-stills.png"))
    at(base + 9900, lambda: robot_screen() and robot_screen().setProperty("tab", 2))
    at(base + 10900, lambda: grab("06-code.png"))
    at(base + 11400, lambda: robot_screen() and robot_screen().setProperty("tab", 3))
    at(base + 12400, lambda: grab("07-control-panel.png"))
    at(base + 12900, lambda: win.setProperty("screen", "library"))
    at(base + 13900, lambda: grab("08-library.png"))
    at(base + 14400, lambda: win.setProperty("screen", "settings"))
    at(base + 15400, lambda: grab("09-settings.png"))

    for ms, fn in steps:
        QTimer.singleShot(ms, fn)
    QTimer.singleShot(base + 14000, app.quit)
    rc = app.exec()
    # assemble GIF from frames
    try:
        from PIL import Image
        frames = sorted((out_dir / "sim-frames").glob("frame-*.png"))
        if frames:
            imgs = [Image.open(f).convert("RGB") for f in frames]
            w, h = imgs[0].size
            imgs = [im.resize((w // 2, h // 2)) for im in imgs]
            imgs[0].save(out_dir / "sim-recording.gif", save_all=True,
                         append_images=imgs[1:], duration=220, loop=0)
            print(f"[shots] GIF assembled from {len(imgs)} frames")
    except Exception as exc:
        print(f"[shots] GIF assembly skipped: {exc}")
    print(f"[shots] done: {len(shots)} screenshots")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
