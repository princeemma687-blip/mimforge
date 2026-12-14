"""Mimforge v2 application entry."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtWebEngineQuick import QtWebEngineQuick

from .controller import Controller


def main(argv=None):
    if os.environ.get("MIMFORGE_RENDER_JOB"):
        from .backend.render_worker import main as render_main
        return render_main()
    QtWebEngineQuick.initialize()
    app = QGuiApplication(argv or sys.argv)
    app.setApplicationName("Mimforge")
    app.setOrganizationName("Mimforge")
    from PySide6.QtGui import QIcon
    from .backend.resources import resource_path as _rp
    _icon = _rp("mimforge_v2", "assets", "mimforge-icon.png")
    if _icon.exists():
        app.setWindowIcon(QIcon(str(_icon)))
    controller = Controller()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("controller", controller)
    from .backend.resources import resource_path
    qml = resource_path("mimforge_v2", "qml", "Main.qml")
    engine.load(str(qml))
    if not engine.rootObjects():
        print("Failed to load Mimforge UI", file=sys.stderr)
        return 1
    if os.environ.get("MIMFORGE_SELFTEST") == "1":
        # Frozen-build smoke test: UI loaded, backend imports OK.
        import cv2  # noqa: F401  (frame sampler dependency)
        from .backend.frames import sample_frames  # noqa: F401
        print("MIMFORGE SELFTEST OK")
        return 0
    # proof mode: auto-open a project and expose screenshot hooks
    proof_project = os.environ.get("MIMFORGE_PROOF_PROJECT")
    if proof_project:
        controller.proofOpenProject(proof_project)
    return app.exec()
