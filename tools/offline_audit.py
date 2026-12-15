"""Offline-degradation audit (pre-ship): with the station Worker
pointed at a dead local port, prove that analyse shows the honest
offline answer state (no raw exception, no hang), projects open,
the simulation plays, and blueprint + QNX export complete — with
gcc present and with gcc absent from PATH.

Usage: offline_audit.py <project_id> <out_dir>
Env: MIMFORGE_V2_HOME=<seeded store>, MIMFORGE_WORKER_URL=http://127.0.0.1:9
Writes <out_dir>/offline-audit.json.
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QGuiApplication

from mimforge_v2.controller import Controller

RESULTS = []


def record(name, ok, evidence):
    RESULTS.append({"check": name, "ok": bool(ok), "evidence": str(evidence)[:400]})
    print(f"[offline] {'PASS' if ok else 'FAIL'} {name}: {evidence}", flush=True)


def pump_until(cond, timeout_s=40):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        QGuiApplication.processEvents(QEventLoop.AllEvents, 100)
        if cond():
            return time.time() - t0
        time.sleep(0.05)
    return None


def main():
    project_id, out_dir = sys.argv[1], Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    app = QGuiApplication(sys.argv)
    ctrl = Controller()
    toasts = []
    ctrl.toast.connect(lambda m: toasts.append(m))
    record("worker URL is the dead port", "127.0.0.1:9" in ctrl.workerUrl,
           f"workerUrl={ctrl.workerUrl}")

    ctrl.openProject(project_id)
    record("project opens offline", ctrl.project.get("hasRobot"),
           f"title={ctrl.project.get('title')} robot={ctrl.robot.get('name')}")
    steps_before = len(ctrl.steps)

    # fake a valid session so analyse reaches the station call
    ctrl.auth.id_token = "audit-token"
    ctrl.auth._session_active = True
    ctrl.auth.email = "audit@example.com"
    ctrl.auth._expires_at = time.time() + 3600
    ctrl.changed.emit()

    # --- analyse offline: honest answer, no raw exception, no hang
    t0 = time.time()
    ctrl.analyse()
    waited = pump_until(lambda: not ctrl.busy, timeout_s=35)
    elapsed = time.time() - t0
    cannot = ctrl.project.get("cannotIdentify") or ""
    raw_markers = ("Traceback", "StationError", "URLError", "ConnectionRefused",
                   "Errno", "Exception", "raise")
    record("analyse offline completes <30s", waited is not None and elapsed < 30,
           f"elapsed={elapsed:.1f}s busy={ctrl.busy}")
    record("analyse offline honest answer state", bool(cannot),
           f"cannotIdentify={cannot[:160]}")
    record("analyse offline no raw exception shown",
           not any(m in cannot for m in raw_markers)
           and not any(m in t for t in toasts for m in raw_markers),
           f"toasts={toasts[-2:]}")
    record("analyse offline preserves steps", len(ctrl.steps) == steps_before,
           f"steps {steps_before} -> {len(ctrl.steps)}")

    # --- simulation plays offline
    starts = ctrl.stepStarts
    durs = [m["duration"] for m in ctrl.robot.get("motions", [])]
    if len(starts) > 1:
        ctrl.setSimTime(starts[1] + durs[1] * 0.5)
    st = ctrl.sceneState or {}
    record("sim scene state offline", bool(st.get("caption")),
           f"caption={st.get('caption')}")
    ctrl.setSimTime(0)
    ctrl.setSimPlaying(True)
    pump_until(lambda: ctrl.simTime > 0.4, timeout_s=15)
    record("sim plays offline", ctrl.simTime > 0.4, f"t={ctrl.simTime:.2f}")
    ctrl.setSimPlaying(False)

    # --- export with gcc present
    ctrl.exportProject()
    pump_until(lambda: not ctrl.busy, timeout_s=60)
    pdir = ctrl.store.project_dir(project_id) / "exports"
    bp = pdir / "blueprint.html"
    qnx = pdir / "qnx-package"
    check = (ctrl.project.get("exports") or {}).get("qnx_host_check") or {}
    record("export offline (gcc present) completes",
           bp.exists() and qnx.exists() and "data:image/gif" in bp.read_text(encoding="utf-8", errors="ignore"),
           f"blueprint={bp.exists()} qnx={qnx.exists()} host_check={check}")
    record("export registers in Library offline",
           any(i["kind"] == "qnx_package" and i["exists"] for i in ctrl.libraryItems),
           f"library rows={len(ctrl.libraryItems)}")

    # --- export with gcc absent (PATH without compilers)
    saved_path = os.environ.get("PATH", "")
    os.environ["PATH"] = "/nonexistent-mimforge-audit-bin"
    try:
        ctrl.exportProject()
        pump_until(lambda: not ctrl.busy, timeout_s=60)
    finally:
        os.environ["PATH"] = saved_path
    check2 = (ctrl.project.get("exports") or {}).get("qnx_host_check") or {}
    record("export offline (gcc absent) completes + registers",
           bp.exists() and qnx.exists()
           and check2.get("stage") in ("unavailable", "timeout")
           and any(i["kind"] == "qnx_package" and i["exists"] for i in ctrl.libraryItems),
           f"host_check={check2} toast={toasts[-1:]}")
    record("gcc-absent toast is honest, not an error dump",
           bool(toasts) and not any(m in toasts[-1] for m in raw_markers),
           f"toast={toasts[-1:]}")

    passed = sum(1 for r in RESULTS if r["ok"])
    report = {"total": len(RESULTS), "passed": passed, "results": RESULTS}
    (out_dir / "offline-audit.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"[offline] done {passed}/{len(RESULTS)} passed", flush=True)
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
