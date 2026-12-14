"""QML-facing controller: owns auth, store, builder, simulation state."""
from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal, Slot, Property, QTimer

from .backend.auth import FirebaseAuth, AuthError
from .backend.blueprint import estimate_costs, machine_code_python, spec_dimensions
from .backend.builder import Builder, STAGES
from .backend.frames import video_info
from .backend.models import HOME_POSE, Project, Step
from .backend.runlog import RunLog
from .backend.stations import Stations, StationError
from .backend.taskfx import state_at
from .backend.store import Store


def _step_dict(s: Step, thumb=""):
    return {"id": s.id, "title": s.title, "detail": s.detail,
            "causeEffect": s.cause_effect, "action": s.action,
            "status": s.status, "fitted": s.fitted, "fitDecision": s.fit_decision,
            "label": s.label, "included": s.included,
            "startS": s.start_s, "endS": s.end_s, "thumb": thumb}


class _Worker(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    def run(self):
        try:
            self.done.emit(self._fn())
        except Exception as exc:  # surfaced to UI, never swallowed
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class Controller(QObject):
    changed = Signal()
    toast = Signal(str)
    navigate = Signal(str)
    requestSignIn = Signal()
    signInDone = Signal()

    def __init__(self, proof_dir=None):
        super().__init__()
        self.store = Store()
        self.auth = FirebaseAuth()
        self.runlog = RunLog(str(self.store.root / "app-run.log"))
        self.stations = Stations(self.auth, runlog=self.runlog)
        self.builder = Builder(self.stations, self.store, runlog=self.runlog,
                               progress=self._on_progress)
        self._project = None
        self._busy = False
        self._stage = -1
        self._stage_detail = ""
        self._log_lines = []
        self._fitted = []
        self._worker = None
        # simulation
        self._sim_time = 0.0
        self._sim_playing = False
        self._speed = 1.0
        self._auto = True
        self._manual = dict(HOME_POSE)
        self._pose = dict(HOME_POSE)
        self._step_index = -1
        self._scene_state = {}
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._last_tick = time.time()
        self.proof_dir = proof_dir
        self._thumbs = []

    # ---------------------------------------------------------- helpers
    def _log(self, line):
        self._log_lines.append(line)
        self._log_lines = self._log_lines[-60:]
        self.changed.emit()

    def _on_progress(self, stage, detail):
        self._stage = stage
        self._stage_detail = detail
        self._log(f"[{STAGES[stage]}] {detail}")
        self.changed.emit()

    def _run_async(self, fn, on_done, busy_label):
        if self._busy:
            self.toast.emit("Please wait — work is already running.")
            return
        self._busy = True
        self._log(busy_label)
        self.changed.emit()
        self._worker = _Worker(fn)
        self._worker.done.connect(lambda result: self._finish(on_done, result))
        self._worker.failed.connect(self._fail)
        self._worker.start()

    def _finish(self, on_done, result):
        self._busy = False
        try:
            on_done(result)
        except Exception as exc:
            self._fail(f"{type(exc).__name__}: {exc}")
            return
        self.changed.emit()

    def _fail(self, message):
        self._busy = False
        self._stage_detail = message
        self._log(f"ERROR: {message}")
        self.toast.emit(message)
        self.changed.emit()

    # ---------------------------------------------------------- properties
    @Property(bool, notify=changed)
    def signedIn(self):
        return bool(self.auth.id_token)

    @Property(str, notify=changed)
    def userEmail(self):
        return self.auth.email

    @Property(bool, notify=changed)
    def busy(self):
        return self._busy

    @Property(int, notify=changed)
    def stage(self):
        return self._stage

    @Property(str, notify=changed)
    def stageDetail(self):
        return self._stage_detail

    @Property(list, notify=changed)
    def stages(self):
        return STAGES

    @Property(list, notify=changed)
    def logLines(self):
        return self._log_lines

    @Property(list, notify=changed)
    def projects(self):
        out = []
        for p in self.store.list_projects():
            total = max(len(p.steps), 1)
            done = len(p.approved_steps())
            pct = 100 if p.robot else round(100 * done / total) if p.steps else 0
            status = "Completed" if p.robot else ("In Progress" if p.steps else "Draft")
            thumb = ""
            f = self.store.root / p.id / "frame_02.jpg"
            if f.is_file():
                thumb = f.as_uri()
            out.append({"id": p.id, "title": p.title, "task": p.task_name,
                        "status": status, "percent": pct, "thumb": thumb,
                        "rating": p.rating, "steps": len(p.steps)})
        return out

    @Property(dict, notify=changed)
    def stats(self):
        ps = self.store.list_projects()
        completed = sum(1 for p in ps if p.robot)
        ratings = [p.rating for p in ps if p.rating]
        return {"total": len(ps), "completed": completed,
                "inProgress": len(ps) - completed,
                "avgRating": round(sum(ratings) / len(ratings), 1) if ratings else 0}

    @Property(dict, notify=changed)
    def project(self):
        p = self._project
        if not p:
            return {}
        return {"id": p.id, "title": p.title, "task": p.task_name,
                "summary": p.task_summary, "videoPath": p.video_path,
                "videoUrl": Path(p.video_path).as_uri() if p.video_path else "",
                "cannotIdentify": p.cannot_identify,
                "apparatus": p.apparatus, "rating": p.rating,
                "ratingNotes": p.rating_notes,
                "hasRobot": p.robot is not None,
                "confidence": float(((p.design or {}).get("analysis") or {}).get("confidence", {}).get("overall", 0) or 0),
                "signoff": (p.exports or {}).get("signoff", {}),
                "exports": p.exports or {}}

    @Property(list, notify=changed)
    def steps(self):
        if not self._project:
            return []
        thumbs = self._thumb_for_step()
        return [_step_dict(s, thumbs.get(s.id, "")) for s in self._project.steps]

    def _thumb_for_step(self):
        out = {}
        if not self._project:
            return out
        frames = sorted((self.store.root / self._project.id).glob("frame_*.jpg"))
        if not frames or not self._project.steps:
            return out
        n = len(self._project.steps)
        for i, s in enumerate(self._project.steps):
            idx = min(len(frames) - 1, int(len(frames) * (i + 0.5) / n))
            out[s.id] = frames[idx].as_uri()
        return out

    @Property(list, notify=changed)
    def fittedCandidates(self):
        return [_step_dict(s) for s in self._fitted]

    @Property(dict, notify=changed)
    def robot(self):
        p = self._project
        if not p or not p.robot:
            return {}
        spec = p.robot
        dims = spec_dimensions(spec)
        costs = estimate_costs(spec)
        return {
            "name": spec.name, "summary": spec.summary, "source": spec.source,
            "effectorType": spec.effector_type,
            "effectorDescription": spec.effector_description,
            "bench": spec.bench_mm, "objects": spec.objects,
            "base": spec.base_position_mm, "links": spec.link_lengths_mm,
            "limits": spec.joint_limits_deg, "parts": spec.parts,
            "motions": [{"step": m.step_title, "duration": m.duration_s,
                         "causeEffect": m.cause_effect} for m in spec.motions],
            "safety": spec.safety, "dims": dims, "costs": costs,
            "totalDuration": spec.total_duration_s,
            "codePython": machine_code_python(spec),
            "motionPath": spec.motion_path(),
        }

    @Property(dict, notify=changed)
    def pose(self):
        return self._pose

    @Property(dict, notify=changed)
    def sceneState(self):
        return self._scene_state

    @Property(list, notify=changed)
    def stepStarts(self):
        if not self._project or not self._project.robot:
            return []
        out, acc = [], 0.0
        for m in self._project.robot.motions:
            out.append(acc)
            acc += max(m.duration_s, 0.1)
        return out

    @Property(float, notify=changed)
    def simTime(self):
        return self._sim_time

    @Property(float, notify=changed)
    def simDuration(self):
        return self._project.robot.total_duration_s if self._project and self._project.robot else 0.0

    @Property(bool, notify=changed)
    def simPlaying(self):
        return self._sim_playing

    @Property(int, notify=changed)
    def simStepIndex(self):
        return self._step_index

    @Property(float, notify=changed)
    def speed(self):
        return self._speed

    @Property(bool, notify=changed)
    def autoMode(self):
        return self._auto

    @Property(dict, notify=changed)
    def manualPose(self):
        return self._manual

    @Property(str, notify=changed)
    def blueprintUrl(self):
        if not self._project:
            return ""
        f = self.store.project_dir(self._project.id) / "blueprint.html"
        if self._project.blueprint_html:
            import hashlib
            digest = hashlib.md5(self._project.blueprint_html.encode("utf-8")).hexdigest()
            if getattr(self, "_bp_digest", None) != digest or not f.exists():
                f.write_text(self._project.blueprint_html, encoding="utf-8")
                self._bp_digest = digest
            return f.as_uri()
        return ""

    @Property(list, notify=changed)
    def libraryItems(self):
        out = []
        for p in self.store.list_projects():
            for kind, path in (p.exports or {}).items():
                if kind in ("blueprint", "qnx_package") and path:
                    out.append({"project": p.title, "kind": kind, "path": str(path),
                                "exists": Path(str(path)).exists()})
        return out

    @Property(list, notify=changed)
    def templates(self):
        return [{"id": p.id, "title": p.title, "task": p.task_name,
                 "robot": p.robot.name if p.robot else "", "rating": p.rating}
                for p in self.store.list_projects() if p.robot]

    @Property(str, notify=changed)
    def workerUrl(self):
        return self.stations.base_url

    @Property(str, notify=changed)
    def dataDir(self):
        return str(self.store.root)

    # ---------------------------------------------------------- actions
    @Slot(str, str)
    def signIn(self, email, password):
        def work():
            self.auth.sign_in(email.strip(), password)
            return self.auth.email
        self._run_async(work, lambda e: (self._log(f"Signed in as {e}"), self.toast.emit("Signed in"),
                                         self.signInDone.emit()),
                        "Signing in…")

    @Slot()
    def askSignIn(self):
        self.requestSignIn.emit()

    @Slot()
    def signOut(self):
        self.auth.id_token = ""
        self.auth.email = ""
        self.changed.emit()

    @Slot(str, str)
    def createProject(self, title, video_path):
        p = Project(title=title.strip() or "Untitled project",
                    video_path=video_path.replace("file://", ""))
        self.store.save(p)
        self._project = p
        self._log(f"Project created: {p.title}")
        self.navigate.emit("analysis")
        self.changed.emit()

    @Slot(str)
    def openProject(self, project_id):
        self._project = self.store.load(project_id)
        self._sim_time = 0.0
        self.navigate.emit("analysis" if not self._project.robot else "robot")
        self.changed.emit()

    @Slot()
    def analyse(self):
        if not self._project:
            return
        if not self.signedIn:
            self.toast.emit("Sign in first — analysis runs through the Muse stations.")
            return
        p = self._project
        def done(_):
            self._log(f"Analysis complete: {p.task_name or 'task not identified'} — {len(p.steps)} steps")
            if p.cannot_identify:
                self.toast.emit(p.cannot_identify)
        self._run_async(lambda: self.builder.analyse(p), done, "Analyzing video…")

    @Slot(str, str)
    def setStepStatus(self, step_id, status):
        for s in self._project.steps:
            if s.id == step_id:
                s.status = status
        self.store.save(self._project)
        self.changed.emit()

    @Slot(str, str)
    def setFitDecision(self, step_id, decision):
        for s in self._project.steps:
            if s.id == step_id:
                s.fit_decision = decision
                if decision == "approved":
                    s.status = "approved"
        self.store.save(self._project)
        self.changed.emit()

    @Slot(str, str, str, str)
    def editStep(self, step_id, title, detail, effect):
        for s in self._project.steps:
            if s.id == step_id:
                s.title, s.detail, s.cause_effect = title, detail, effect
        self.store.save(self._project)
        self.changed.emit()

    @Slot(str, int)
    def moveStep(self, step_id, direction):
        steps = self._project.steps
        for i, s in enumerate(steps):
            if s.id == step_id:
                j = i + direction
                if 0 <= j < len(steps):
                    steps[i], steps[j] = steps[j], steps[i]
                break
        self.store.save(self._project)
        self.changed.emit()

    @Slot(str)
    def deleteStep(self, step_id):
        self._project.steps = [s for s in self._project.steps if s.id != step_id]
        self.store.save(self._project)
        self.changed.emit()

    @Slot()
    def build(self):
        if not self._project:
            return
        if not self.signedIn:
            self.toast.emit("Sign in first — the build runs through the Muse stations.")
            return
        p = self._project
        def done(fitted):
            self._fitted = fitted or []
            self._sim_time = 0.0
            self._log(f"Build complete: {p.robot.name if p.robot else 'no robot'} · rating {p.rating:.1f}/10")
            self.navigate.emit("robot")
        self._run_async(lambda: self.builder.build(p), done, "Building robot…")

    @Slot(str)
    def acceptFitted(self, step_id):
        for s in list(self._fitted):
            if s.id == step_id:
                s.fit_decision = "approved"
                s.status = "approved"
                self._project.steps.append(s)
                self._fitted.remove(s)
        self.store.save(self._project)
        self.changed.emit()

    @Slot(str)
    def declineFitted(self, step_id):
        self._fitted = [s for s in self._fitted if s.id != step_id]
        self.changed.emit()

    @Slot()
    def exportProject(self):
        if not self._project or not self._project.robot:
            self.toast.emit("Build the robot first.")
            return
        p = self._project
        out = self.store.project_dir(p.id) / "exports"
        def done(exports):
            check = exports.get("qnx_host_check") or {}
            self._log(f"Exported blueprint + QNX package. Host check: {'OK' if check.get('ok') else 'FAILED'}")
            self.toast.emit("Exported: blueprint.html + QNX package")
        self._run_async(lambda: self.builder.export(p, out), done, "Exporting…")

    @Slot(str)
    def signOff(self, name):
        if not self._project:
            return
        self._project.exports = {**(self._project.exports or {}),
                                "signoff": {"name": name.strip() or "Teacher",
                                            "date": time.strftime("%Y-%m-%d")}}
        import time as _t
        from .backend.blueprint import build_blueprint_html
        from .backend.render3d import load_render
        render = load_render(self.store.project_dir(self._project.id) / "render")
        self._project.blueprint_html = build_blueprint_html(
            self._project, run_id=self.runlog.run_id,
            generated_at=_t.strftime("%Y-%m-%d %H:%M %Z"), render=render)
        self.store.save(self._project)
        self.toast.emit("Blueprint signed off — Ready for Use")
        self.changed.emit()

    @Slot(str)
    def openPath(self, path):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        p = Path(str(path))
        target = p if p.is_dir() else p.parent
        if p.is_file():
            ok = QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
        elif target.exists():
            ok = QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
        else:
            ok = False
        self.toast.emit("Opened" if ok else f"Could not open: {path}")

    @Slot()
    def openDataDir(self):
        self.openPath(str(self.store.root))

    @Slot(str)
    def copyText(self, text):
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(text)
        self.toast.emit("Copied to clipboard")

    @Slot()
    def healthCheck(self):
        def work():
            return self.stations.health()
        def done(result):
            self.toast.emit(f"Worker health: {result[0]}")
            self._log(f"Worker health check: {result[0]} {result[1][:80]}")
        self._run_async(work, done, "Checking Worker…")

    # ---------------------------------------------------------- simulation
    @Slot(bool)
    def setSimPlaying(self, playing):
        self._sim_playing = playing
        self.changed.emit()

    @Slot(float)
    def setSimTime(self, t):
        self._sim_time = max(0.0, min(t, self.simDuration))
        self._update_pose()
        self.changed.emit()

    @Slot(float)
    def setSpeed(self, speed):
        self._speed = speed
        self.changed.emit()

    @Slot(bool)
    def setAutoMode(self, auto):
        self._auto = auto
        if auto:
            self._update_pose()
        self.changed.emit()

    @Slot(str, float)
    def setManualJoint(self, joint, value):
        self._manual[joint] = value
        self._pose = dict(self._manual)
        if self._project and self._project.robot:
            st = state_at(self._project.robot, self._sim_time)
            st["effects"] = {"waterOn": False, "soapStream": False, "pourStream": False,
                             "scrubbing": False, "contact": "", "heldTool": "",
                             "heldItem": "", "steam": False}
            st["caption"] = "Manual control — task effects resume in Auto mode"
            self._scene_state = st
        self.changed.emit()

    def _tick(self):
        now = time.time()
        dt = now - self._last_tick
        self._last_tick = now
        if not self._project or not self._project.robot:
            return
        if self._sim_playing and self._auto:
            self._sim_time += dt * self._speed
            if self._sim_time >= self.simDuration:
                self._sim_time = self.simDuration
                self._sim_playing = False
            self._update_pose()
            self.changed.emit()

    def _update_pose(self):
        if self._project and self._project.robot and self._auto:
            pose, idx, _ = self._project.robot.pose_at(self._sim_time)
            self._pose = pose
            self._step_index = idx
            self._scene_state = state_at(self._project.robot, self._sim_time)

    # ---------------------------------------------------------- proof hooks
    @Slot(str)
    def proofOpenProject(self, project_id):
        self._project = self.store.load(project_id)
        self._update_pose()
        self.changed.emit()

    @Slot(str)
    def proofSignIn(self, email, password):
        self.auth.sign_in(email, password)
        self.changed.emit()
