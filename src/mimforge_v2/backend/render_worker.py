"""QtQuick3D render worker (subprocess).

Drives the app's real RobotScene.qml frame by frame and saves PNGs.
Usage: python -m mimforge_v2.backend.render_worker <job.json> <outdir>
Job: {"robot": {...RobotScene dict...}, "frames": [{"name","pose","step_title","step_label"}]}
Writes <outdir>/<name>.png per frame + manifest.json. Exit 0 on success.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main(job_path=None, out_dir=None):
    job_path = job_path or os.environ.get("MIMFORGE_RENDER_JOB") or sys.argv[1]
    out_dir = Path(out_dir or os.environ.get("MIMFORGE_RENDER_OUT") or sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))

    if "QT_QPA_PLATFORM" not in os.environ:
        # headless render hosts (CI, proof VMs) have no X display;
        # offscreen renders the same Quick3D scene without one
        os.environ["QT_QPA_PLATFORM"] = (
            "offscreen" if sys.platform != "win32" and not os.environ.get("DISPLAY")
            else "xcb" if sys.platform != "win32" else "windows")
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine

    app = QGuiApplication(sys.argv[:1])
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("job", job)
    from .resources import resource_path
    qml = resource_path("mimforge_v2", "qml", "RenderScene.qml")
    engine.load(str(qml))
    roots = engine.rootObjects()
    if not roots:
        print("[render] FAILED to load RenderScene.qml", file=sys.stderr)
        return 1
    win = roots[0]
    frames = job["frames"]
    done = []

    def grab(i):
        fr = frames[i]
        screen = QGuiApplication.primaryScreen()
        img = screen.grabWindow(int(win.winId())) if screen else None
        path = out_dir / f"{fr['name']}.png"
        ok = bool(img and img.save(str(path)) and not img.isNull())
        done.append({"name": fr["name"], "ok": bool(ok),
                     "width": img.width() if img else 0, "height": img.height() if img else 0})
        print(f"[render] {fr['name']} ok={ok} {img.width() if img else 0}x{img.height() if img else 0}", flush=True)
        if i + 1 < len(frames):
            schedule(i + 1)
        else:
            (out_dir / "manifest.json").write_text(
                json.dumps({"method": "qtquick3d", "frames": done}, indent=1), encoding="utf-8")
            app.quit()

    def schedule(i):
        fr = frames[i]
        win.setProperty("pose", fr["pose"])
        win.setProperty("sceneState", fr.get("state", {}))
        win.setProperty("stepTitle", fr.get("step_title", ""))
        win.setProperty("stepLabel", fr.get("step_label", ""))
        def _safe():
            try:
                grab(i)
            except Exception as exc:
                print(f"[render] grab failed: {exc}", file=sys.stderr, flush=True)
                (out_dir / "manifest.json").write_text(
                    json.dumps({"method": "qtquick3d", "frames": done, "error": str(exc)}, indent=1),
                    encoding="utf-8")
                app.quit()
        QTimer.singleShot(420, _safe)

    QTimer.singleShot(1200, lambda: schedule(0))
    rc = app.exec()
    manifest = out_dir / "manifest.json"
    if not manifest.exists():
        print("[render] no manifest produced", file=sys.stderr)
        return 1
    data = json.loads(manifest.read_text(encoding="utf-8"))
    return 0 if rc == 0 and all(f["ok"] for f in data["frames"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
