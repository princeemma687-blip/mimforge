"""Standalone blueprint screenshot: load exported blueprint.html in Qt
WebEngine, jump to the 3D action render section, capture PNGs.

Usage: blueprint_shot.py <blueprint.html> <out_prefix>
Writes <out_prefix>-render.png and <out_prefix>-stills.png (run under xvfb).
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineWidgets import QWebEngineView


def main():
    html_path, prefix = Path(sys.argv[1]), sys.argv[2]
    app = QApplication(sys.argv[:1])
    view = QWebEngineView()
    view.resize(1100, 820)
    view.setWindowTitle("Mimforge blueprint")
    view.show()
    shots = []

    def grab(name):
        img = view.grab()
        out = f"{prefix}-{name}.png"
        img.save(out)
        shots.append(out)
        print(f"[bp-shot] {out} {img.width()}x{img.height()} null={img.isNull()}")

    def on_load(ok):
        print(f"[bp-shot] loaded ok={ok}")
        QTimer.singleShot(2200, lambda: view.page().runJavaScript("location.hash='action-render';"))
        QTimer.singleShot(3800, lambda: grab("render"))
        QTimer.singleShot(4200, lambda: view.page().runJavaScript("window.scrollBy(0, 780);"))
        QTimer.singleShot(5600, lambda: grab("stills"))
        QTimer.singleShot(6100, app.quit)

    view.loadFinished.connect(on_load)
    view.load(QUrl.fromLocalFile(str(html_path.resolve())))
    rc = app.exec()
    print(f"[bp-shot] done {shots}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
