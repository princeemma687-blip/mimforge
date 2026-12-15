"""QML-facing controller: owns auth, store, builder, simulation state."""
from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal, Slot, Property, QTimer

from .backend.auth import FirebaseAuth, AuthError, SessionExpiredError
from .backend.blueprint import estimate_costs, machine_code_python, spec_dimensions
from .backend.builder import Builder, STAGES
from .backend.frames import normalize_video_path, video_file_uri, video_info
from .backend.friendly import friendly_error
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
    # (exception, traceback_text): the detail goes to the run log,
    # a friendly sentence (backend/friendly.py) goes to the UI.
    failed = Signal(object)

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    def run(self):
        try:
            self.done.emit(self._fn())
        except Exception as exc:  # surfaced to UI, never swallowed
            import traceback
            self.failed.emit((exc, traceback.format_exc()))


class Controller(QObject):
    changed = Signal()
    toast = Signal(str)
    navigate = Signal(str)
    requestSignIn = Signal()
    signInDone = Signal()

    def __init__(self, proof_dir=None):
        super().__init__()
        self.store = Store()
        self.runlog = RunLog(str(self.store.root / "app-run.log"))
        # Restores any persisted session (session.json) so the
        # account survives restarts; refreshes lazily/silently.
        self.auth = FirebaseAuth(runlog=self.runlog)
        self.stations = Stations(self.auth, runlog=self.runlog)
        # Last known station reachability for the header chip:
        # optimistic until a probe or station call proves otherwise,
        # so a signed-in-but-offline user is not told "Stations
        # connected" while analysis says offline.
        self._stations_ok = True
        self.builder = Builder(self.stations, self.store, runlog=self.runlog,
                               progress=self._on_progress)
        self._project = None
        self._lib_slug = ""   # set while a Library practical is open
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
        # Silent token refresh: check every minute and refresh in the
        # background before the ID token expires, so the session
        # never drops mid-use. Transient failures keep the session.
        self._refresh_worker = None
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(60_000)
        self._refresh_timer.timeout.connect(self._maybe_refresh_session)
        self._refresh_timer.start()
        if self.auth.signed_in:
            self._log(f"Signed in as {self.auth.email}")
        # Seed the bundled Library practicals (offline-ready). Best
        # effort: a seeding failure must never block startup.
        try:
            seeded = self.store.seed_library()
            n = len(self.store.list_library())
            self._log(f"Library ready: {n} practicals"
                      + (f" ({len(seeded)} newly seeded)" if seeded else ""))
        except Exception as exc:
            self.runlog.log("library_seed_failed", error=repr(exc))
            self._log("Library practicals could not be prepared — your projects still work.")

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

    def _run_async(self, fn, on_done, busy_label, context="generic", on_fail=None):
        if self._busy:
            self.toast.emit("Please wait — work is already running.")
            return
        self._busy = True
        self._log(busy_label)
        self.changed.emit()
        self._worker = _Worker(fn)
        self._worker.done.connect(
            lambda result: self._finish(on_done, result, context, on_fail))
        self._worker.failed.connect(
            lambda failure: self._fail(failure, context, on_fail))
        self._worker.start()

    def _finish(self, on_done, result, context="generic", on_fail=None):
        self._busy = False
        if context in ("analysis", "build", "station"):
            self._stations_ok = True
        try:
            on_done(result)
        except Exception as exc:
            import traceback
            self._fail((exc, traceback.format_exc()), context, on_fail)
            return
        self.changed.emit()

    def _report_error(self, exc, context="generic", message=None, tb=""):
        """Log the detailed error to the run log; show only the
        friendly sentence (toast + log line). Returns the sentence."""
        message = message or friendly_error(exc, context)
        self.runlog.log("error", context=context, error=repr(exc),
                        detail=getattr(exc, "detail", ""),
                        traceback=(tb or "")[-2000:])
        self._log(message)
        self.toast.emit(message)
        return message

    def _fail(self, failure, context="generic", on_fail=None):
        exc, tb = failure if isinstance(failure, tuple) else (failure, "")
        self._busy = False
        if isinstance(exc, StationError) and exc.status == 0:
            self._stations_ok = False
        if isinstance(exc, BaseException):
            message = self._report_error(exc, context, tb=tb)
        else:
            message = str(failure)
            self._log(message)
            self.toast.emit(message)
        self._stage_detail = message
        if on_fail is not None:
            try:
                on_fail(message)
            except Exception as cb_exc:
                self.runlog.log("error_callback_failed", error=repr(cb_exc))
        # A session that just expired (or any account change) must
        # not leave another account's project open on screen.
        self._drop_invisible_project()
        self.changed.emit()

    # ---------------------------------------------------------- session
    def _current_owner(self) -> str:
        """Account whose projects are visible ("" = signed out)."""
        return self.auth.email if self.auth.signed_in else ""

    def _visible_projects(self):
        return self.store.list_projects(owner_email=self._current_owner())

    def _drop_invisible_project(self):
        if self._project and not self._lib_slug and not Store.visible_to(
                self._project, self._current_owner()):
            self._project = None
            self._fitted = []

    def _maybe_refresh_session(self):
        if not self.auth.needs_refresh():
            return
        if self._refresh_worker is not None and self._refresh_worker.isRunning():
            return
        self._refresh_worker = _Worker(lambda: self.auth.token())
        self._refresh_worker.done.connect(lambda _t: self.changed.emit())
        self._refresh_worker.failed.connect(self._on_refresh_failed)
        self._refresh_worker.start()

    def _on_refresh_failed(self, failure):
        exc, tb = failure
        if isinstance(exc, SessionExpiredError):
            self._report_error(exc, "auth", tb=tb)
            self._drop_invisible_project()
            self.changed.emit()
        else:
            # Transient (offline, 5xx): stay signed in and retry on
            # the next timer tick. Identity never flickers to Guest.
            self.runlog.log("token_refresh_deferred", error=repr(exc),
                            detail=getattr(exc, "detail", ""))

    # ---------------------------------------------------------- properties
    @Property(bool, notify=changed)
    def signedIn(self):
        # Session state (persisted, silently refreshed), never the
        # volatile ID token: identity must not flicker to Guest on
        # token expiry or a transient network failure.
        return self.auth.signed_in

    @Property(str, notify=changed)
    def userEmail(self):
        return self.auth.email

    @Property(bool, notify=changed)
    def stationsOk(self):
        return self._stations_ok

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
        for p in self._visible_projects():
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
        ps = self._visible_projects()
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
                "summary": p.task_summary,
                "videoPath": normalize_video_path(p.video_path),
                # video_file_uri never raises: Path("/C:/...").as_uri()
                # raises ValueError on Windows, which broke the
                # Analysis screen for projects saved by older builds.
                "videoUrl": video_file_uri(p.video_path),
                "cannotIdentify": p.cannot_identify,
                "apparatus": p.apparatus, "rating": p.rating,
                "ratingAvailable": p.rating is not None,
                "ratingDimensions": [
                    {"name": name,
                     "score": dim.get("score") if isinstance(dim, dict) else None,
                     "note": dim.get("note", "") if isinstance(dim, dict) else ""}
                    for name, dim in (p.rating_dimensions or {}).items()],
                "ratingNotes": p.rating_notes,
                "hasRobot": p.robot is not None,
                "isLibrary": bool(self._lib_slug),
                "confidence": float(((p.design or {}).get("analysis") or {}).get("confidence", {}).get("overall", 0) or 0),
                "signoff": (p.exports or {}).get("signoff", {}),
                "exports": p.exports or {}}

    @Property(list, notify=changed)
    def steps(self):
        if not self._project:
            return []
        thumbs = self._thumb_for_step()
        return [_step_dict(s, thumbs.get(s.id, "")) for s in self._project.steps]

    def _active_dir(self):
        """Folder holding the open project's files (library practicals
        live in the library store, user projects in the projects store)."""
        if self._lib_slug:
            return self.store.library_dir(self._lib_slug)
        return self.store.project_dir(self._project.id)

    def _library_guard(self):
        if self._lib_slug:
            self.toast.emit("Library practicals are ready-made and read-only — "
                            "create your own project from a video to edit.")
            return True
        return False

    def _thumb_for_step(self):
        out = {}
        if not self._project:
            return out
        frames = sorted(self._active_dir().glob("frame_*.jpg"))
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
        f = self._active_dir() / "blueprint.html"
        if self._project.blueprint_html:
            import hashlib
            digest = hashlib.md5(self._project.blueprint_html.encode("utf-8")).hexdigest()
            if getattr(self, "_bp_digest", None) != digest or not f.exists():
                f.write_text(self._project.blueprint_html, encoding="utf-8")
                self._bp_digest = digest
            return f.as_uri()
        # Library practicals ship blueprint.html as a file beside
        # project.json (not duplicated inside the JSON).
        return f.as_uri() if f.is_file() else ""

    @Property(list, notify=changed)
    def libraryItems(self):
        out = []
        # Bundled practicals first: one "practical" entry (opens the
        # robot simulation via openLibraryPractical) plus its blueprint
        # and QNX package rows, all usable offline.
        for slug, p in self.store.list_library():
            d = self.store.library_dir(slug)
            bp = d / "blueprint.html"
            pkg = d / "qnx-package"
            out.append({"project": p.title, "kind": "practical", "id": slug,
                        "task": p.task_name, "rating": p.rating,
                        "robot": p.robot.name if p.robot else "",
                        "path": str(bp), "exists": bp.is_file()})
            out.append({"project": p.title, "kind": "blueprint", "id": slug,
                        "path": str(bp), "exists": bp.is_file()})
            out.append({"project": p.title, "kind": "qnx_package", "id": slug,
                        "path": str(pkg), "exists": pkg.is_dir()})
        # User exports follow the same account gating as projects;
        # the bundled practicals above are not account data.
        for p in self._visible_projects():
            for kind, path in (p.exports or {}).items():
                if kind in ("blueprint", "qnx_package") and path:
                    out.append({"project": p.title, "kind": kind, "path": str(path),
                                "exists": Path(str(path)).exists()})
        return out

    @Property(list, notify=changed)
    def templates(self):
        return [{"id": p.id, "title": p.title, "task": p.task_name,
                 "robot": p.robot.name if p.robot else "", "rating": p.rating}
                for p in self._visible_projects() if p.robot]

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
        def done(e):
            self._drop_invisible_project()
            self._log(f"Signed in as {e}")
            self.toast.emit("Signed in")
            self.signInDone.emit()
        self._run_async(work, done, "Signing in…", context="auth")

    @Slot()
    def askSignIn(self):
        self.requestSignIn.emit()

    @Slot()
    def signOut(self):
        self.auth.sign_out()  # clears memory + deletes session.json
        self._drop_invisible_project()
        self.toast.emit("Signed out")
        self.changed.emit()

    @Slot(str, str)
    def createProject(self, title, video_path):
        self._lib_slug = ""
        p = Project(title=title.strip() or "Untitled project",
                    owner_email=self._current_owner(),
                    video_path=normalize_video_path(video_path))
        self.store.save(p)
        self._project = p
        self._log(f"Project created: {p.title}")
        self.navigate.emit("analysis")
        self.changed.emit()

    def _migrate_video_path(self, project):
        """Repair a video_path saved by an older build ("/C:/...").

        Normalizes in memory and persists the repair, so a project
        created before the path fix opens and analyses correctly
        after rebuild instead of staying broken.
        """
        fixed = normalize_video_path(project.video_path)
        if fixed != project.video_path:
            project.video_path = fixed
            self.store.save(project)
        return project

    @Slot(str)
    def openProject(self, project_id):
        try:
            project = self.store.load(project_id)
        except Exception as exc:
            self._report_error(
                exc, "generic",
                message="That project could not be opened — it may have been moved or deleted.")
            return
        if not Store.visible_to(project, self._current_owner()):
            self.toast.emit("That project belongs to another account. "
                            "Sign in with that account to open it.")
            return
        self._project = self._migrate_video_path(project)
        self._lib_slug = ""
        self._sim_time = 0.0
        self.navigate.emit("analysis" if not self._project.robot else "robot")
        self.changed.emit()

    @Slot(str)
    def openLibraryPractical(self, slug):
        """Open a bundled Library practical straight into Robot &
        Simulation. Fully offline: the robot spec, motions and
        blueprint were produced by the app's stations at packaging
        time and ship with the app."""
        try:
            self._project = self.store.load_library(slug)
        except Exception as exc:
            self._report_error(
                exc, "generic",
                message="That practical could not be opened. Restart Mimforge and try again.")
            return
        self._lib_slug = slug
        self._sim_time = 0.0
        self._update_pose()
        self.navigate.emit("robot")
        self.changed.emit()

    @Slot()
    def analyse(self):
        if not self._project or self._library_guard():
            return
        if not self.signedIn:
            self.toast.emit("Sign in first — analysis runs on Mimforge's online stations.")
            return
        p = self._project
        def done(_):
            self._log(f"Analysis complete: {p.task_name or 'task not identified'} — {len(p.steps)} steps")
            if p.cannot_identify:
                self.toast.emit(p.cannot_identify)
        def failed(message):
            # No-fail rule: an analysis failure still leaves an
            # honest answer state on the project (what happened and
            # the next step), never a raw error or a dead end.
            p.cannot_identify = message
            self.store.save(p)
        self._run_async(lambda: self.builder.analyse(p), done, "Analyzing video…",
                        context="analysis", on_fail=failed)

    @Slot(str, str)
    def setStepStatus(self, step_id, status):
        if self._library_guard():
            return
        for s in self._project.steps:
            if s.id == step_id:
                s.status = status
        self.store.save(self._project)
        self.changed.emit()

    @Slot(str, str)
    def setFitDecision(self, step_id, decision):
        if self._library_guard():
            return
        for s in self._project.steps:
            if s.id == step_id:
                s.fit_decision = decision
                if decision == "approved":
                    s.status = "approved"
        self.store.save(self._project)
        self.changed.emit()

    @Slot(str, str, str, str)
    def editStep(self, step_id, title, detail, effect):
        if self._library_guard():
            return
        for s in self._project.steps:
            if s.id == step_id:
                s.title, s.detail, s.cause_effect = title, detail, effect
        self.store.save(self._project)
        self.changed.emit()

    @Slot(str, int)
    def moveStep(self, step_id, direction):
        if self._library_guard():
            return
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
        if self._library_guard():
            return
        self._project.steps = [s for s in self._project.steps if s.id != step_id]
        self.store.save(self._project)
        self.changed.emit()

    @Slot()
    def build(self):
        if not self._project or self._library_guard():
            return
        if not self.signedIn:
            self.toast.emit("Sign in first — the build runs on Mimforge's online stations.")
            return
        p = self._project
        def done(fitted):
            self._fitted = fitted or []
            self._sim_time = 0.0
            rating_text = (f"rating {float(p.rating):.1f}/10" if p.rating is not None
                           else "unrated — the rating station couldn't be reached")
            self._log(f"Build complete: {p.robot.name if p.robot else 'no robot'} · {rating_text}")
            self.navigate.emit("robot")
        self._run_async(lambda: self.builder.build(p), done, "Building robot…",
                        context="build")

    @Slot(str)
    def acceptFitted(self, step_id):
        if self._library_guard():
            return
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
        if self._lib_slug:
            self.toast.emit("This practical's blueprint and QNX package are "
                            "already exported — open them from the Library.")
            return
        if not self._project or not self._project.robot:
            self.toast.emit("Build the robot first.")
            return
        p = self._project
        out = self.store.project_dir(p.id) / "exports"
        def done(exports):
            check = exports.get("qnx_host_check") or {}
            if check.get("ok"):
                self._log("Exported blueprint + QNX package. Host check: OK")
                self.toast.emit("Exported: blueprint.html + QNX package")
            elif check.get("stage") in ("unavailable", "timeout"):
                self._log("Exported blueprint + QNX package. Host check unavailable "
                          "on this machine — on-target CI verifies the build.")
                self.toast.emit("Exported: blueprint.html + QNX package "
                                "(host check unavailable here — CI will verify it)")
            else:
                self._log("Exported blueprint + QNX package. Host check reported a "
                          "problem — see the run log.")
                self.toast.emit("Exported, but the host check reported a problem — "
                                "the package is saved in the Library.")
        self._run_async(lambda: self.builder.export(p, out), done, "Exporting…",
                        context="export")

    @Slot(str)
    def signOff(self, name):
        if not self._project or self._library_guard():
            return
        try:
            self._project.exports = {**(self._project.exports or {}),
                                    "signoff": {"name": name.strip() or "Teacher",
                                                "date": time.strftime("%Y-%m-%d")}}
            import time as _t
            from .backend.blueprint import build_blueprint_html
            from .backend.render3d import load_render
            render = load_render(self._active_dir() / "render")
            self._project.blueprint_html = build_blueprint_html(
                self._project, run_id=self.runlog.run_id,
                generated_at=_t.strftime("%Y-%m-%d %H:%M %Z"), render=render)
            self.store.save(self._project)
        except Exception as exc:
            self._report_error(
                exc, "export",
                message="Sign-off couldn't be saved — check the drive isn't full, then try again.")
            return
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
        self.toast.emit("Opened" if ok else
                        "Could not open that file — it may have been moved or deleted.")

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
            self.runlog.log("health_check", status=result[0],
                            body=result[1][:200])
            self._stations_ok = result[0] == 200
            if result[0] == 200:
                self.toast.emit("Stations are reachable.")
                self._log("Station check: reachable")
            else:
                self.toast.emit("Stations answered with a problem — try again in a moment.")
                self._log("Station check: problem reported")
            self.changed.emit()
        self._run_async(work, done, "Checking stations…", context="station")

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
        self._project = self._migrate_video_path(self.store.load(project_id))
        self._lib_slug = ""
        self._update_pose()
        self.changed.emit()

    @Slot(str)
    def proofSignIn(self, email, password):
        self.auth.sign_in(email, password)
        self.changed.emit()
