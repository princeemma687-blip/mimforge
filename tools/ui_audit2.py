"""Pre-ship double-click audit: drives the real QML UI with simulated
mouse clicks (located by objectName via the visual tree), clicking
EVERY control TWICE and verifying the state holds / toggles correctly
on the second click. Covers controls the first audit missed
(stepUpBtn, stepDeleteBtn, declineFitBtn/approveFitBtn, editCancelBtn,
settingsSignInBtn, practicalOpenBtn, video slider seek, sign-out).

Usage: ui_audit2.py <project_id> <out_dir> <width> <height>
(run under xvfb-run at the same screen size; MIMFORGE_V2_HOME pointing
at a throwaway seeded store). Stations are stubbed dead (offline) so
analyse/build/health exercise the honest offline paths deterministically;
the live-station paths are proven by tools/proof_run.py separately.
Writes <out_dir>/clickthrough.json + screenshots.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PySide6.QtCore import QObject, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest
from PySide6.QtWebEngineQuick import QtWebEngineQuick

from mimforge_v2.controller import Controller
from mimforge_v2.backend.models import Step
from mimforge_v2.backend.stations import StationError

RESULTS = []
TOASTS = []


def record(control, click_no, ok, evidence):
    RESULTS.append({"control": control, "click": click_no,
                    "ok": bool(ok), "evidence": str(evidence)[:320]})
    print(f"[ct] {'PASS' if ok else 'FAIL'} {control}#{click_no}: {evidence}", flush=True)


def main():
    project_id, out_dir = sys.argv[1], Path(sys.argv[2])
    width, height = int(sys.argv[3]), int(sys.argv[4])
    out_dir.mkdir(parents=True, exist_ok=True)
    QtWebEngineQuick.initialize()
    app = QGuiApplication(sys.argv)
    ctrl = Controller()
    ctrl.toast.connect(lambda m: TOASTS.append(m))

    # offline stubs: every station call fails like a dead network
    def dead(*a, **k):
        raise StationError("/ai/stub", 0, "network error: stubbed offline for audit")
    for name in ("analyse_video", "design", "rate_blueprint",
                 "review_correct", "polish", "health"):
        setattr(ctrl.stations, name, dead)

    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("controller", ctrl)
    qml = Path(__file__).resolve().parents[1] / "src" / "mimforge_v2" / "qml" / "Main.qml"
    engine.load(str(qml))
    roots = engine.rootObjects()
    if not roots:
        print("[ct] FAILED to load UI")
        return 1
    win = roots[0]
    win.setProperty("width", width)
    win.setProperty("height", height)

    # ------------------------------------------------------------ helpers
    def walk(item):
        yield item
        if isinstance(item, QQuickItem):
            if item.objectName() == "blueprintView":
                return
            for c in item.childItems():
                yield from walk(c)

    def all_named(name):
        return [it for it in walk(win.contentItem())
                if it.objectName() == name and it.isVisible() and it.width() > 0]

    def by_name(name):
        found = win.findChild(QObject, name)
        if found is not None:
            return found
        hits = all_named(name)
        return hits[0] if hits else None

    def nth(name, n):
        hits = all_named(name)
        return hits[n] if len(hits) > n else None

    def scroll_into_view(item):
        anc = item.parentItem()
        while anc is not None:
            ci = anc.property("contentItem")
            # Flickable/ListView only: Popup also has contentItem
            # (and contentHeight) but no contentY — float(None)
            # raised and killed dialog clicks (2026-12-15).
            if ci is not None and anc.property("contentHeight") is not None \
                    and anc.property("contentY") is not None:
                pos = item.mapToItem(ci, QPointF(0, 0))
                cy = float(anc.property("contentY"))
                # Already fully visible: do not scroll (a needless
                # scroll shifts the target under the click).
                if cy <= pos.y() and pos.y() + item.height() <= cy + anc.height():
                    return
                target = pos.y() - anc.height() * 0.35
                maxy = max(0.0, float(anc.property("contentHeight")) - anc.height())
                anc.setProperty("contentY", max(0.0, min(target, maxy)))
                return
            anc = anc.parentItem()

    def click(item, dx=0.5, dy=0.5):
        if item is None:
            return False
        scroll_into_view(item)
        # Let the Flickable settle a frame before mapping coords:
        # mapping immediately after a contentY change can return
        # pre-scroll positions and the click lands where the item
        # used to be (videoPlayBtn first-click miss, 2026-12-15).
        QTest.qWait(160)
        p = item.mapToScene(QPointF(item.width() * dx, item.height() * dy))
        QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier,
                         QPoint(int(p.x()), int(p.y())))
        return True

    def drag(item, x0, y0, x1, y1):
        if item is None:
            return False
        scroll_into_view(item)
        p0 = item.mapToScene(QPointF(item.width() * x0, item.height() * y0))
        p1 = item.mapToScene(QPointF(item.width() * x1, item.height() * y1))
        QTest.mousePress(win, Qt.LeftButton, Qt.NoModifier, QPoint(int(p0.x()), int(p0.y())))
        QTest.mouseMove(win, QPoint(int(p1.x()), int(p1.y())), 120)
        QTest.mouseRelease(win, Qt.LeftButton, Qt.NoModifier, QPoint(int(p1.x()), int(p1.y())))
        return True

    def grab(name):
        img = QGuiApplication.primaryScreen().grabWindow(int(win.winId()))
        img.save(str(out_dir / name))
        return img

    def screen():
        return win.property("screen")

    def robot_screen():
        return by_name("robotScreen")

    def fake_sign_in():
        ctrl.auth.id_token = "audit-token"
        ctrl.auth._session_active = True
        ctrl.auth.email = "audit@example.com"
        ctrl.changed.emit()

    def find_filedialog():
        for ch in win.findChildren(QObject):
            if "FileDialog" in ch.metaObject().className():
                return ch
        return None

    def close_filedialog():
        fd = find_filedialog()
        if fd is None:
            return False
        try:
            fd.setProperty("visible", False)
        except Exception:
            pass
        return not bool(fd.property("visible"))

    # ------------------------------------------------------------ sequencer
    queue = []

    def step(fn):
        queue.append(fn)

    def wait(ms):
        def _w(done):
            QTimer.singleShot(ms, done)
        return _w

    def act(fn, wait_ms=700):
        def _a(done):
            fn()
            QTimer.singleShot(wait_ms, done)
        return _a

    def check(control, click_no, cond, evidence, wait_ms=350):
        def _c(done):
            try:
                ok = bool(cond())
                ev = evidence() if callable(evidence) else evidence
            except Exception as exc:
                ok, ev = False, f"check raised {exc!r}"
            record(control, click_no, ok, ev)
            QTimer.singleShot(wait_ms, done)
        return _c

    def until(cond, timeout_ms=30000):
        def _u(done):
            waited = [0]
            def poll():
                if cond() or waited[0] >= timeout_ms:
                    done()
                    return
                waited[0] += 250
                QTimer.singleShot(250, poll)
            poll()
        return _u

    def click_twice(control, getter, verify1, verify2, wait_ms=800,
                    dx=0.5, dy=0.5, before=None):
        """Click a control twice; verify1/verify2 are (cond, evidence)."""
        if before:
            step(act(before, 300))
        step(act(lambda: click(getter(), dx, dy), wait_ms))
        step(check(control, 1, verify1[0], verify1[1]))
        step(act(lambda: click(getter(), dx, dy), wait_ms))
        step(check(control, 2, verify2[0], verify2[1]))

    # ------------------------------------------------------------ boot
    step(wait(1800))
    step(check("boot: seeded store lists dishwashing project", 1,
               lambda: any(p["id"] == project_id for p in ctrl.projects),
               lambda: f"projects={[p['title'] for p in ctrl.projects]}"))
    step(check("boot: library seeded 7 practicals", 1,
               lambda: sum(1 for i in ctrl.libraryItems if i["kind"] == "practical") == 7,
               lambda: f"practicals={sum(1 for i in ctrl.libraryItems if i['kind'] == 'practical')}"))
    step(check("boot: signed-out Guest state", 1,
               lambda: not ctrl.signedIn,
               lambda: f"signedIn={ctrl.signedIn}"))
    step(act(lambda: grab("ct-01-projects.png"), 300))

    # ------------------------------------------------------------ projects screen
    def newcard_visible():
        return nth("createProjectBtn", 0) is not None
    click_twice("newAnalysisBtn", lambda: by_name("newAnalysisBtn"),
                (lambda: newcard_visible(), "new-project card shown"),
                (lambda: not newcard_visible(), "card hidden on second click (toggle)"))
    step(act(lambda: click(by_name("newAnalysisBtn")), 600))

    def filedialog_cycle(no):
        step(act(lambda: click(by_name("chooseVideoBtn")), 1200))
        step(check("chooseVideoBtn", no,
                   lambda: (fd := find_filedialog()) is not None and bool(fd.property("visible")),
                   lambda: f"filedialog visible={bool(find_filedialog().property('visible')) if find_filedialog() else 'not found'}"))
        step(act(lambda: close_filedialog(), 500))
        step(check("chooseVideoBtn:dialog-close", no,
                   lambda: (fd := find_filedialog()) is None or not bool(fd.property("visible")),
                   "dialog closed, app responsive"))
    filedialog_cycle(1)
    filedialog_cycle(2)

    def fill_create(title):
        tf = by_name("titleField")
        if tf:
            tf.setProperty("text", title)
        ps = by_name("projectsScreen")
        if ps:
            ps.setProperty("pendingVideo",
                           "/home/hatch/workspace/your_files/mimforge-test-videos/dishwashing-task.mp4")
    step(act(lambda: fill_create("Audit Created One"), 400))
    step(act(lambda: click(by_name("createProjectBtn")), 1200))
    step(check("createProjectBtn", 1,
               lambda: screen() == "analysis" and ctrl.project.get("title") == "Audit Created One",
               lambda: f"screen={screen()} title={ctrl.project.get('title')}"))
    step(act(lambda: click(by_name("nav-projects")), 900))
    step(act(lambda: click(by_name("newAnalysisBtn")), 600))
    step(act(lambda: fill_create("Audit Created Two"), 400))
    step(act(lambda: click(by_name("createProjectBtn")), 1200))
    step(check("createProjectBtn", 2,
               lambda: screen() == "analysis" and ctrl.project.get("title") == "Audit Created Two"
               and sum(1 for p in ctrl.projects if p["title"].startswith("Audit Created")) == 2,
               lambda: f"created={[p['title'] for p in ctrl.projects if p['title'].startswith('Audit Created')]}"))
    step(act(lambda: click(by_name("nav-projects")), 900))

    def dish_index():
        return next(i for i, p in enumerate(ctrl.projects) if p["id"] == project_id)
    for no in (1, 2):
        step(act(lambda: click(nth("projectOpenBtn", dish_index())), 1600))
        step(check("projectOpenBtn", no,
                   lambda: screen() == "robot" and ctrl.project.get("id") == project_id
                   and ctrl.project.get("hasRobot"),
                   lambda: f"screen={screen()} robot={ctrl.robot.get('name')}"))
        step(act(lambda: click(by_name("nav-projects")), 900))
    step(act(lambda: click(nth("projectOpenBtn", dish_index())), 1600))
    step(act(lambda: grab("ct-02-robot.png"), 300))

    # ------------------------------------------------------------ robot: simulation
    click_twice("simulateBtn", lambda: by_name("simulateBtn"),
                (lambda: ctrl.simPlaying, lambda: f"playing={ctrl.simPlaying}"),
                (lambda: ctrl.simPlaying and ctrl.simTime < 2.5,
                 lambda: f"restarted playing t={ctrl.simTime:.2f}"), wait_ms=900)
    step(until(lambda: ctrl.simTime > 0.3, 15000))
    step(check("simulateBtn:playback-advances", 1,
               lambda: ctrl.simTime > 0.3, lambda: f"t={ctrl.simTime:.2f}"))
    click_twice("playBtn", lambda: by_name("playBtn"),
                (lambda: not ctrl.simPlaying, lambda: f"paused playing={ctrl.simPlaying}"),
                (lambda: ctrl.simPlaying, lambda: f"resumed playing={ctrl.simPlaying}"))
    click_twice("simSlider", lambda: by_name("simSlider"),
                (lambda: abs(ctrl.simTime / max(ctrl.simDuration, 1) - 0.6) < 0.2,
                 lambda: f"t={ctrl.simTime:.1f}/{ctrl.simDuration:.1f}"),
                (lambda: abs(ctrl.simTime / max(ctrl.simDuration, 1) - 0.6) < 0.2,
                 lambda: f"seek holds t={ctrl.simTime:.1f}"), dx=0.6)
    step(act(lambda: click(by_name("playBtn")), 600))  # pause for stable seeks
    click_twice("speedSlider", lambda: by_name("speedSlider"),
                (lambda: ctrl.speed > 1.2, lambda: f"speed={ctrl.speed}"),
                (lambda: ctrl.speed > 1.2, lambda: f"speed holds {ctrl.speed}"), dx=0.85)
    click_twice("restartBtn", lambda: by_name("restartBtn"),
                (lambda: ctrl.simTime < 0.3, lambda: f"t={ctrl.simTime:.2f}"),
                (lambda: ctrl.simTime < 0.3, lambda: f"t holds {ctrl.simTime:.2f}"))
    for i in range(4):
        click_twice(f"stepMarker{i}", (lambda i=i: by_name(f"stepMarker{i}")),
                    ((lambda i=i: ctrl.simStepIndex == i),
                     (lambda i=i: f"stepIndex={ctrl.simStepIndex} want {i}")),
                    ((lambda i=i: ctrl.simStepIndex == i),
                     (lambda i=i: f"marker holds stepIndex={ctrl.simStepIndex}")),
                    wait_ms=1000)
        step(act(lambda: click(by_name("playBtn")), 500))  # pause again
    def orbit(no):
        before = [None]
        def _before():
            before[0] = grab(f"ct-orbit-{no}-before.png")
            drag(by_name("robotScene"), 0.4, 0.5, 0.75, 0.35)
        step(act(_before, 900))
        def _check():
            after = grab(f"ct-orbit-{no}-after.png")
            from PIL import Image
            import numpy as np
            a = np.asarray(Image.open(out_dir / f"ct-orbit-{no}-before.png").convert("L"), dtype=float)
            b = np.asarray(Image.open(out_dir / f"ct-orbit-{no}-after.png").convert("L"), dtype=float)
            return float(abs(a - b).mean())
        step(check("robotScene:orbit-drag", no,
                   lambda: _check() > 0.5, lambda: "pixel diff computed in cond"))
    orbit(1)
    orbit(2)
    def scene_caption():
        starts = ctrl.stepStarts
        durs = [m["duration"] for m in ctrl.robot.get("motions", [])]
        if len(starts) > 1 and len(durs) > 1:
            ctrl.setSimTime(starts[1] + durs[1] * 0.55)
    step(act(scene_caption, 700))
    step(check("robotScene:live-task-effect", 1,
               lambda: bool((ctrl.sceneState or {}).get("caption"))
               and bool(((ctrl.sceneState or {}).get("effects") or {}).get("contact")),
               lambda: f"caption={(ctrl.sceneState or {}).get('caption')}"))

    # ------------------------------------------------------------ robot: tabs + blueprint
    for i, label in enumerate(["3D View", "Blueprint", "Code", "Control Panel"]):
        click_twice(f"tabBtn{i}:{label}", (lambda i=i: by_name(f"tabBtn{i}")),
                    ((lambda i=i: robot_screen() and robot_screen().property("tab") == i),
                     (lambda i=i: f"tab={robot_screen().property('tab')}")),
                    ((lambda i=i: robot_screen() and robot_screen().property("tab") == i),
                     (lambda i=i: f"tab holds {robot_screen().property('tab')}")),
                    wait_ms=1100)
        step(act((lambda i=i: grab(f"ct-03-tab{i}.png")), 300))
    step(act(lambda: click(by_name("tabBtn1")), 1600))
    step(act(lambda: grab("ct-04-blueprint.png"), 300))

    def export_ok():
        pdir = ctrl.store.project_dir(ctrl.project["id"]) / "exports"
        bp = pdir / "blueprint.html"
        qnx = pdir / "qnx-package"
        return bp.exists() and qnx.exists() and "data:image/gif" in bp.read_text(encoding="utf-8", errors="ignore")
    for no in (1, 2):
        step(act(lambda: click(by_name("exportBtn")), 800))
        step(until(lambda: not ctrl.busy, 60000))
        step(check("exportBtn", no, export_ok,
                   lambda: f"exports ok busy={ctrl.busy} log={ctrl.logLines[-1:]}"))
    click_twice("signoffToggleBtn", lambda: by_name("signoffToggleBtn"),
                (lambda: nth("signOffBtn", 0) is not None, "sign-off row shown"),
                (lambda: nth("signOffBtn", 0) is None, "sign-off row hidden (toggle)"))
    step(act(lambda: click(by_name("signoffToggleBtn")), 700))
    def signoff_fill():
        tf = by_name("signNameField")
        if tf:
            tf.setProperty("text", "Audit Teacher")
    for no in (1, 2):
        step(act(signoff_fill, 300))
        step(act(lambda: click(by_name("signOffBtn")), 1200))
        step(check("signOffBtn", no,
                   lambda: (ctrl.project.get("signoff") or {}).get("name") == "Audit Teacher",
                   lambda: f"signoff={ctrl.project.get('signoff')}"))
    step(act(lambda: grab("ct-05-signed.png"), 300))

    # ------------------------------------------------------------ robot: code + panel
    step(act(lambda: click(by_name("tabBtn2")), 1000))
    click_twice("copyCodeBtn", lambda: by_name("copyCodeBtn"),
                (lambda: QGuiApplication.clipboard().text() == (ctrl.robot.get("codePython") or ""),
                 lambda: f"clipboard {len(QGuiApplication.clipboard().text())} chars"),
                (lambda: QGuiApplication.clipboard().text() == (ctrl.robot.get("codePython") or ""),
                 "clipboard holds code on second copy"))
    step(act(lambda: click(by_name("tabBtn3")), 1000))
    step(act(lambda: grab("ct-06-panel.png"), 300))
    click_twice("autoSwitch", lambda: by_name("autoSwitch"),
                (lambda: not ctrl.autoMode, lambda: f"auto={ctrl.autoMode} (manual)"),
                (lambda: ctrl.autoMode, lambda: f"auto={ctrl.autoMode} (back to auto)"))
    step(act(lambda: click(by_name("autoSwitch")), 600))  # manual again for joints
    for joint in ("base_yaw", "shoulder", "elbow", "wrist", "gripper"):
        vals = {}
        def _drag(joint=joint, vals=vals):
            drag(by_name(f"joint-{joint}"), 0.5, 0.5, 0.78, 0.5)
        step(act(_drag, 600))
        step(check(f"joint-{joint}", 1,
                   (lambda joint=joint: abs(ctrl.pose.get(joint, 0) - ctrl.manualPose.get(joint, 0)) < 1.5),
                   (lambda joint=joint: f"{joint}={ctrl.manualPose.get(joint)}")))
        step(act((lambda joint=joint, vals=vals: vals.__setitem__(joint, ctrl.manualPose.get(joint))), 200))
        step(act(_drag, 600))
        step(check(f"joint-{joint}", 2,
                   (lambda joint=joint, vals=vals: abs(ctrl.manualPose.get(joint, 0) - (vals.get(joint) or 0)) < 1.5),
                   (lambda joint=joint: f"{joint} holds {ctrl.manualPose.get(joint)}")))
    click_twice("startRobotBtn", lambda: by_name("startRobotBtn"),
                (lambda: ctrl.autoMode and ctrl.simPlaying,
                 lambda: f"auto={ctrl.autoMode} playing={ctrl.simPlaying}"),
                (lambda: ctrl.autoMode and ctrl.simPlaying and ctrl.simTime < 3.0,
                 lambda: f"restarted t={ctrl.simTime:.2f}"), wait_ms=900)

    # ------------------------------------------------------------ analysis
    step(act(lambda: click(by_name("nav-analysis")), 1600))
    step(act(lambda: grab("ct-07-analysis.png"), 300))
    # inject fitted steps + candidates + sacrificial steps
    def inject():
        p = ctrl._project
        p.steps.append(Step(title="Audit fitted in-step A", detail="proposed fill A", fitted=True))
        p.steps.append(Step(title="Audit fitted in-step B", detail="proposed fill B", fitted=True))
        p.steps.append(Step(title="Audit sacrificial 1", detail="to delete"))
        p.steps.append(Step(title="Audit sacrificial 2", detail="to delete"))
        ctrl._fitted = [Step(title="Audit candidate A", detail="candidate fill A", fitted=True),
                        Step(title="Audit candidate B", detail="candidate fill B", fitted=True)]
        ctrl.store.save(p)
        ctrl.changed.emit()
    step(act(inject, 900))
    def step_idx(title):
        return next(i for i, s in enumerate(ctrl.steps) if s["title"] == title)
    def included(title):
        return next(s["included"] for s in ctrl.steps if s["title"] == title)
    def confirmed_count():
        return sum(1 for s in ctrl.steps if s["included"])

    # video controls (poll: MediaPlayer state flips lag under load;
    # first 1366 run flaked on fixed waits while a proof render ran)
    step(until(lambda: (s := by_name("videoSlider")) is not None
               and float(s.property("to")) > 1, 20000))
    step(check("videoSlider:loaded", 1,
               lambda: float(by_name("videoSlider").property("to")) > 1,
               lambda: f"to={by_name('videoSlider').property('to')}"))
    step(act(lambda: click(by_name("videoPlayBtn")), 400))
    step(until(lambda: "Pause" in str(by_name("videoPlayBtn").property("text")), 15000))
    step(check("videoPlayBtn", 1,
               lambda: "Pause" in str(by_name("videoPlayBtn").property("text")),
               lambda: f"btn={by_name('videoPlayBtn').property('text')}"))
    step(act(lambda: click(by_name("videoPlayBtn")), 400))
    step(until(lambda: "Play" in str(by_name("videoPlayBtn").property("text")), 10000))
    step(check("videoPlayBtn", 2,
               lambda: "Play" in str(by_name("videoPlayBtn").property("text")),
               lambda: f"btn={by_name('videoPlayBtn').property('text')} (paused)"))
    def video_seek(no):
        step(act(lambda: click(by_name("videoSlider"), dx=0.5), 300))
        step(until(lambda: (s := by_name("videoSlider")) is not None
                   and float(s.property("to")) > 1
                   and abs(float(s.property("value")) / float(s.property("to")) - 0.5) < 0.18,
                   10000))
        step(check("videoSlider:seek", no,
                   lambda: (s := by_name("videoSlider")) is not None
                   and float(s.property("to")) > 1
                   and abs(float(s.property("value")) / float(s.property("to")) - 0.5) < 0.18,
                   lambda: f"value={by_name('videoSlider').property('value')} to={by_name('videoSlider').property('to')}"))
    video_seek(1)
    video_seek(2)
    step(act(lambda: grab("ct-08-video.png"), 300))

    # step approve/decline double-clicks (step 0)
    counts = {}
    step(act(lambda: counts.__setitem__("before", confirmed_count()), 200))
    click_twice("stepDeclineBtn", lambda: nth("stepDeclineBtn", 0),
                (lambda: not ctrl.steps[0]["included"],
                 lambda: f"step0 included={ctrl.steps[0]['included']} confirmed={confirmed_count()}"),
                (lambda: not ctrl.steps[0]["included"] and confirmed_count() == counts["before"] - 1,
                 lambda: f"decline holds, confirmed={confirmed_count()} (no double-count)"))
    click_twice("stepApproveBtn", lambda: nth("stepApproveBtn", 0),
                (lambda: ctrl.steps[0]["included"],
                 lambda: f"step0 included={ctrl.steps[0]['included']} confirmed={confirmed_count()}"),
                (lambda: ctrl.steps[0]["included"] and confirmed_count() == counts["before"],
                 lambda: f"approve holds, confirmed back to {confirmed_count()}"))
    # edit cancel x2, then edit save x2
    for no in (1, 2):
        step(act(lambda: click(nth("stepEditBtn", 0)), 700))
        step(check("stepEditBtn", no,
                   lambda: nth("editCancelBtn", 0) is not None, "edit form open"))
        step(act(lambda: click(nth("editCancelBtn", 0)), 700))
        step(check("editCancelBtn", no,
                   lambda: nth("editCancelBtn", 0) is None
                   and ctrl.steps[0]["causeEffect"] != "audit-edited effect",
                   lambda: f"edit cancelled, effect unchanged={ctrl.steps[0]['causeEffect'][:40]}"))
    for no in (1, 2):
        step(act(lambda: click(nth("stepEditBtn", 0)), 700))
        def _save():
            f = nth("stepEffectField", 0)
            if f:
                f.setProperty("text", "audit-edited effect")
            click(nth("stepSaveBtn", 0))
        step(act(_save, 800))
        step(check("stepSaveBtn", no,
                   lambda: ctrl.steps[0]["causeEffect"] == "audit-edited effect",
                   lambda: f"effect={ctrl.steps[0]['causeEffect']}"))
    # move down/up incl. boundary (track the moved step by id)
    order = {}
    step(act(lambda: order.__setitem__("ids", [s["id"] for s in ctrl.steps]), 200))
    def idx_of(step_id):
        return next(i for i, s in enumerate(ctrl.steps) if s["id"] == step_id)
    for no, want in ((1, 1), (2, 2)):
        step(act(lambda: click(nth("stepDownBtn", idx_of(order["ids"][0]))), 800))
        step(check("stepDownBtn", no,
                   (lambda want=want: idx_of(order["ids"][0]) == want),
                   (lambda want=want: f"moved step at index {idx_of(order['ids'][0])}, want {want}")))
    for no, want in ((1, 1), (2, 0)):
        step(act(lambda: click(nth("stepUpBtn", idx_of(order["ids"][0]))), 800))
        step(check("stepUpBtn", no,
                   (lambda want=want: idx_of(order["ids"][0]) == want),
                   (lambda want=want: f"moved step at index {idx_of(order['ids'][0])}, want {want}")))
    step(act(lambda: click(nth("stepUpBtn", 0)), 800))
    step(check("stepUpBtn:boundary", 3,
               lambda: [s["id"] for s in ctrl.steps] == order["ids"],
               "up at top is a no-op; original order fully restored"))
    # fitted in-step decline/approve
    step(act(lambda: click(nth("declineFitBtn", 0)), 800))
    step(check("declineFitBtn", 1,
               lambda: next(s for s in ctrl.steps if s["title"] == "Audit fitted in-step A")["fitDecision"] == "declined",
               lambda: f"fitDecision={next(s for s in ctrl.steps if s['title'] == 'Audit fitted in-step A')['fitDecision']}"))
    step(check("declineFitBtn", 2,
               lambda: all(s["title"] != "Audit fitted in-step A" or s["fitDecision"] == "declined" for s in ctrl.steps)
               and not included("Audit fitted in-step A"),
               "declined fit stays excluded (buttons gone, state holds)"))
    step(act(lambda: click(nth("approveFitBtn", 0)), 800))
    step(check("approveFitBtn", 1,
               lambda: included("Audit fitted in-step B")
               and next(s for s in ctrl.steps if s["title"] == "Audit fitted in-step B")["fitDecision"] == "approved",
               lambda: f"included={included('Audit fitted in-step B')}"))
    step(check("approveFitBtn", 2,
               lambda: included("Audit fitted in-step B"),
               "approved fit holds (labelled fitted, included)"))
    # fitted candidates approve/decline
    step(act(lambda: click(nth("fitApproveBtn", 0)), 800))
    step(check("fitApproveBtn", 1,
               lambda: any(s["title"] == "Audit candidate A" for s in ctrl.steps),
               lambda: f"steps={len(ctrl.steps)}"))
    step(act(lambda: click(nth("fitDeclineBtn", 0)), 800))
    step(check("fitDeclineBtn", 1,
               lambda: not any(s["title"] == "Audit candidate B" for s in ctrl.steps)
               and len(ctrl.fittedCandidates) == 0,
               lambda: f"candidates left={len(ctrl.fittedCandidates)}"))
    step(check("fitApproveBtn/fitDeclineBtn", 2,
               lambda: any(s["title"] == "Audit candidate A" for s in ctrl.steps)
               and not any(s["title"] == "Audit candidate B" for s in ctrl.steps),
               "candidate decisions hold"))
    # delete sacrificial steps x2
    for no, title in ((1, "Audit sacrificial 1"), (2, "Audit sacrificial 2")):
        step(act((lambda title=title: click(nth("stepDeleteBtn", step_idx(title)))), 800))
        step(check("stepDeleteBtn", no,
                   (lambda title=title: not any(s["title"] == title for s in ctrl.steps)),
                   (lambda title=title: f"{title} deleted, steps={len(ctrl.steps)}")))
    # analyse + build offline (stubbed dead stations)
    step(act(fake_sign_in, 400))
    steps_before = {}
    step(act(lambda: steps_before.__setitem__("n", len(ctrl.steps)), 200))
    for no in (1, 2):
        step(act(lambda: click(by_name("analyseBtn")), 700))
        step(until(lambda: not ctrl.busy, 45000))
        step(check("analyseBtn:offline", no,
                   lambda: bool(ctrl.project.get("cannotIdentify"))
                   and len(ctrl.steps) == steps_before["n"],
                   lambda: f"cannotIdentify={str(ctrl.project.get('cannotIdentify'))[:80]} steps={len(ctrl.steps)}"))
    robot_before = {}
    step(act(lambda: robot_before.__setitem__("name", ctrl.robot.get("name")), 200))
    for no in (1, 2):
        step(act(lambda: click(by_name("buildBtn")), 700))
        step(until(lambda: not ctrl.busy, 45000))
        step(check("buildBtn:offline", no,
                   lambda: ctrl.robot.get("name") == robot_before["name"] and not ctrl.busy,
                   lambda: f"robot unchanged={ctrl.robot.get('name')} log={ctrl.logLines[-1:]}"))
    step(act(lambda: grab("ct-09-analysis-after.png"), 300))

    # ------------------------------------------------------------ library + templates
    step(act(lambda: click(by_name("nav-library")), 1400))
    step(act(lambda: grab("ct-10-library.png"), 300))
    step(check("nav-library", 1, lambda: screen() == "library",
               lambda: f"items={len(ctrl.libraryItems)}"))
    for no in (1, 2):
        step(act(lambda: click(nth("practicalOpenBtn", 0)), 1800))
        step(check("practicalOpenBtn", no,
                   lambda: screen() == "robot" and ctrl.project.get("isLibrary"),
                   lambda: f"screen={screen()} practical={ctrl.project.get('title')}"))
        step(act(lambda: click(by_name("nav-library")), 1100))
    toasts_before = {}
    for no in (1, 2):
        step(act((lambda: toasts_before.__setitem__("n", len(TOASTS))), 200))
        step(act(lambda: click(nth("libraryOpenBtn", 0)), 1000))
        step(check("libraryOpenBtn", no,
                   lambda: len(TOASTS) > toasts_before["n"],
                   lambda: f"toast={TOASTS[-1:] }"))
    step(act(lambda: click(by_name("nav-templates")), 1300))
    step(act(lambda: grab("ct-11-templates.png"), 300))
    for no in (1, 2):
        step(act(lambda: click(nth("templateOpenBtn", 0)), 1500))
        step(check("templateOpenBtn", no,
                   lambda: screen() == "robot",
                   lambda: f"screen={screen()} robot={ctrl.robot.get('name')}"))
        step(act(lambda: click(by_name("nav-templates")), 1000))

    # ------------------------------------------------------------ settings + auth
    step(act(lambda: click(by_name("nav-settings")), 1300))
    step(act(lambda: grab("ct-12-settings.png"), 300))
    step(act(lambda: ctrl.signOut() if ctrl.signedIn else None, 500))
    def dialog_visible():
        return by_name("signInBtn") is not None and bool(by_name("signInBtn").isVisible())
    for no in (1, 2):
        step(act(lambda: click(by_name("settingsSignInBtn")), 1000))
        step(check("settingsSignInBtn", no, dialog_visible,
                   "sign-in dialog opened from Settings"))
        step(act(lambda: click(by_name("signInCancelBtn")), 700))
        step(check("signInCancelBtn", no,
                   lambda: not dialog_visible(), "dialog closed"))
    # bad sign-in x2 (real Firebase, wrong password)
    for no in (1, 2):
        step(act(lambda: click(by_name("settingsSignInBtn")), 900))
        def _bad():
            ef, pf = by_name("emailField"), by_name("passField")
            if ef: ef.setProperty("text", "audit@example.com")
            if pf: pf.setProperty("text", "wrong-password")
            click(by_name("signInBtn"))
        step(act(_bad, 700))
        step(until(lambda: not ctrl.busy, 45000))
        step(check("signInBtn:bad-credentials", no,
                   lambda: not ctrl.signedIn,
                   lambda: f"signedIn={ctrl.signedIn} toast={TOASTS[-1:]}"))
        step(act(lambda: click(by_name("signInCancelBtn")), 600))
    # sign-out via settings x2 semantics: sign out, then button offers sign-in
    step(act(fake_sign_in, 400))
    step(check("settingsSignInBtn:signed-in-label", 1,
               lambda: by_name("settingsSignInBtn").property("text") == "Sign out",
               lambda: f"text={by_name('settingsSignInBtn').property('text')}"))
    step(act(lambda: click(by_name("settingsSignInBtn")), 800))
    step(check("settingsSignInBtn:sign-out", 1,
               lambda: not ctrl.signedIn, lambda: f"signedIn={ctrl.signedIn}"))
    step(act(lambda: click(by_name("settingsSignInBtn")), 900))
    step(check("settingsSignInBtn:sign-out", 2,
               lambda: not ctrl.signedIn and dialog_visible(),
               "second click re-opens sign-in (still signed out)"))
    step(act(lambda: click(by_name("signInCancelBtn")), 600))
    for no in (1, 2):
        step(act((lambda: toasts_before.__setitem__("n", len(TOASTS))), 200))
        step(act(lambda: click(by_name("healthBtn")), 700))
        step(until(lambda: not ctrl.busy, 30000))
        step(check("healthBtn:offline", no,
                   lambda: len(TOASTS) > toasts_before["n"] and not ctrl.busy,
                   lambda: f"toast={TOASTS[-1:]}"))
    for no in (1, 2):
        step(act((lambda: toasts_before.__setitem__("n", len(TOASTS))), 200))
        step(act(lambda: click(by_name("openFolderBtn")), 900))
        step(check("openFolderBtn", no,
                   lambda: len(TOASTS) > toasts_before["n"],
                   lambda: f"toast={TOASTS[-1:]}"))
    # sidebar auth x2 + sign-out
    step(act(lambda: click(by_name("sidebarAuthBtn")), 900))
    step(check("sidebarAuthBtn", 1, dialog_visible, "dialog from sidebar"))
    step(act(lambda: click(by_name("signInCancelBtn")), 600))
    step(act(fake_sign_in, 400))
    step(act(lambda: click(by_name("sidebarAuthBtn")), 800))
    step(check("sidebarAuthBtn:sign-out", 1,
               lambda: not ctrl.signedIn, lambda: f"signedIn={ctrl.signedIn}"))
    step(act(lambda: click(by_name("sidebarAuthBtn")), 900))
    step(check("sidebarAuthBtn", 2,
               lambda: dialog_visible() and not ctrl.signedIn,
               "dialog again, still signed out"))
    step(act(lambda: click(by_name("signInCancelBtn")), 600))
    step(act(lambda: grab("ct-13-signin-closed.png"), 300))

    # ------------------------------------------------------------ nav tour x2 + help
    for nav, scr in (("nav-help", "help"), ("nav-settings", "settings"),
                     ("nav-templates", "templates"), ("nav-library", "library"),
                     ("nav-robot", "robot"), ("nav-analysis", "analysis"),
                     ("nav-projects", "projects")):
        click_twice(nav, (lambda nav=nav: by_name(nav)),
                    ((lambda scr=scr: screen() == scr), (lambda scr=scr: f"screen={screen()}")),
                    ((lambda scr=scr: screen() == scr), (lambda scr=scr: f"screen holds {screen()}")),
                    wait_ms=1000)
        step(act((lambda scr=scr: grab(f"ct-14-{scr}.png")), 300))

    # ------------------------------------------------------------ run
    def finish():
        passed = sum(1 for r in RESULTS if r["ok"])
        per_control = {}
        for r in RESULTS:
            per_control.setdefault(r["control"], []).append(r["ok"])
        report = {"size": f"{width}x{height}", "total": len(RESULTS),
                  "passed": passed, "failed": len(RESULTS) - passed,
                  "per_control": {k: {"clicks": len(v), "passed": sum(v)}
                                  for k, v in sorted(per_control.items())},
                  "results": RESULTS}
        (out_dir / "clickthrough.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        print(f"[ct] done {passed}/{len(RESULTS)} passed at {width}x{height}", flush=True)
        app.quit()

    def run_next():
        if not queue:
            finish()
            return
        fn = queue.pop(0)
        try:
            fn(run_next)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            record("harness-step", 0, False, f"step raised {exc!r}")
            QTimer.singleShot(200, run_next)

    QTimer.singleShot(300, run_next)
    QTimer.singleShot(1500000, finish)  # hard stop 25 min
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
