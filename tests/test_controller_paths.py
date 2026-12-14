"""Controller critical-path tests: the logic behind every UI control.

Covers step approve/decline/edit/move/delete, fitted accept/decline,
sign-off state, export writing real files, simulation state (scrub,
speed, manual joints, live task effects), clipboard copy, open-path
guard, and the signed-out build guard. Runs headless (offscreen Qt);
station calls are faked the same way as test_builder_mock.
"""
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtGui import QGuiApplication

from mimforge_v2.controller import Controller
from mimforge_v2.backend.models import Project, Step
from mimforge_v2.backend.builder import Builder
from mimforge_v2.backend.store import Store
from test_builder_mock import ANALYSIS, FakeStations

_app = QGuiApplication.instance() or QGuiApplication([])


def _controller(tmp_path, monkeypatch):
    monkeypatch.setenv("MIMFORGE_V2_HOME", str(tmp_path))
    ctrl = Controller()
    builder = Builder(FakeStations(7.8), ctrl.store)
    p = Project(title="Dishwashing Robot Test", video_path="x.mp4")
    builder._apply_analysis(p, ANALYSIS, 58.0)
    for s in p.steps:
        s.status = "approved"
    fitted = builder.build(p)
    ctrl._project = p
    ctrl._fitted = fitted
    ctrl.store.save(p)
    return ctrl, p


def _wait_idle(ctrl, timeout=120):
    deadline = time.time() + timeout
    while ctrl.busy and time.time() < deadline:
        _app.processEvents()
        time.sleep(0.05)
    assert not ctrl.busy, "controller stayed busy"


def test_step_ops(tmp_path, monkeypatch):
    ctrl, p = _controller(tmp_path, monkeypatch)
    s0 = p.steps[0]
    ctrl.setStepStatus(s0.id, "declined")
    assert ctrl.steps[0]["included"] is False
    ctrl.setStepStatus(s0.id, "approved")
    assert ctrl.steps[0]["included"] is True
    ctrl.editStep(s0.id, "Scrub the bowl well", "scrub hard", "dirt lifts off")
    assert ctrl.steps[0]["title"] == "Scrub the bowl well"
    assert ctrl.steps[0]["causeEffect"] == "dirt lifts off"
    before = [s["id"] for s in ctrl.steps]
    ctrl.moveStep(s0.id, 1)
    after = [s["id"] for s in ctrl.steps]
    assert after == [before[1], before[0]]
    ctrl.deleteStep(after[0])
    assert len(ctrl.steps) == 1


def test_fitted_accept_and_decline(tmp_path, monkeypatch):
    ctrl, p = _controller(tmp_path, monkeypatch)
    assert [c["title"] for c in ctrl.fittedCandidates] == ["Dry the bowl"]
    cand_id = ctrl.fittedCandidates[0]["id"]
    ctrl.acceptFitted(cand_id)
    titles = [s["title"] for s in ctrl.steps]
    assert "Dry the bowl" in titles
    accepted = [s for s in ctrl.steps if s["title"] == "Dry the bowl"][0]
    assert accepted["included"] is True
    assert accepted["label"] == "fitted — teacher-approved"
    assert ctrl.fittedCandidates == []
    extra = Step(title="Polish bowl", detail="extra", fitted=True)
    ctrl._fitted = [extra]
    ctrl.declineFitted(extra.id)
    assert ctrl.fittedCandidates == []
    assert "Polish bowl" not in [s["title"] for s in ctrl.steps]


def test_signoff_records_teacher_and_rebuilds_blueprint(tmp_path, monkeypatch):
    ctrl, p = _controller(tmp_path, monkeypatch)
    ctrl.signOff("  Ms Audit  ")
    assert p.exports["signoff"]["name"] == "Ms Audit"
    assert "Ms Audit" in p.blueprint_html
    reloaded = ctrl.store.load(p.id)
    assert reloaded.exports["signoff"]["name"] == "Ms Audit"


def test_export_writes_blueprint_and_qnx(tmp_path, monkeypatch):
    ctrl, p = _controller(tmp_path, monkeypatch)
    ctrl.exportProject()
    _wait_idle(ctrl)
    out = ctrl.store.project_dir(p.id) / "exports"
    bp = out / "blueprint.html"
    assert bp.is_file() and bp.stat().st_size > 10_000
    html = bp.read_text(encoding="utf-8")
    assert "3D Action Render" in html
    assert "data:image/gif;base64," in html
    qnx_files = list((out / "qnx-package").rglob("*"))
    assert any(f.is_file() for f in qnx_files)
    assert (out / "render" / "action.gif").is_file()


def test_simulation_state_and_manual_joints(tmp_path, monkeypatch):
    ctrl, p = _controller(tmp_path, monkeypatch)
    assert ctrl.simDuration > 0
    starts = ctrl.stepStarts
    durs = [m["duration"] for m in ctrl.robot["motions"]]
    ctrl.setSimTime(starts[0] + durs[0] * 0.55)
    st = ctrl.sceneState
    assert st["effects"]["scrubbing"] is True
    assert st["effects"]["contact"]
    assert "Scrub" in st["caption"] or "scrub" in st["caption"].lower()
    ctrl.setSpeed(1.75)
    assert ctrl.speed == 1.75
    ctrl.setAutoMode(False)
    ctrl.setManualJoint("shoulder", 90.0)
    assert ctrl.pose["shoulder"] == 90.0
    assert ctrl.sceneState["effects"]["scrubbing"] is False
    assert "Manual control" in ctrl.sceneState["caption"]
    ctrl.setAutoMode(True)
    assert ctrl.sceneState["effects"]["scrubbing"] is True


def test_copy_text_and_openpath_guard(tmp_path, monkeypatch):
    ctrl, p = _controller(tmp_path, monkeypatch)
    toasts = []
    ctrl.toast.connect(toasts.append)
    ctrl.copyText("mimforge-code-sample")
    assert QGuiApplication.clipboard().text() == "mimforge-code-sample"
    ctrl.openPath(str(tmp_path / "does-not-exist" / "nope.html"))
    assert any("Could not open" in t for t in toasts)


def test_build_guard_when_signed_out(tmp_path, monkeypatch):
    ctrl, p = _controller(tmp_path, monkeypatch)
    toasts = []
    ctrl.toast.connect(toasts.append)
    assert ctrl.signedIn is False
    ctrl.build()
    assert ctrl.busy is False
    assert any("Sign in first" in t for t in toasts)
