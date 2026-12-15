"""Library practicals: bundled app-produced projects, seeded on first
run, fully usable offline, and never mixed into user projects."""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mimforge_v2.backend import library as lib
from mimforge_v2.backend.models import Project
from mimforge_v2.backend.store import Store
from mimforge_v2.backend.taskfx import state_at

BUNDLED = lib.bundled_library_dir()
EXPECTED = {"dishwashing", "yard-sweeping", "chai-pouring", "ironing",
            "football-juggling", "hammering-a-nail", "ballistic-pendulum"}


def _seeded_store(tmp_path):
    store = Store(root=tmp_path / "projects")
    seeded = store.seed_library()
    return store, seeded


def test_bundled_manifest_has_seven_practicals():
    manifest = lib.load_manifest()
    slugs = {e["slug"] for e in manifest["practicals"]}
    assert slugs == EXPECTED, slugs
    for e in manifest["practicals"]:
        d = BUNDLED / e["slug"]
        assert (d / "project.json").is_file()
        assert (d / "blueprint.html").stat().st_size > 5000
        assert (d / "qnx-package" / "ROBOT_SPEC.md").is_file()
        assert (d / "PROVENANCE.json").is_file()


def test_seeding_creates_seven_valid_practicals(tmp_path):
    store, seeded = _seeded_store(tmp_path)
    assert set(seeded) == EXPECTED
    items = store.list_library()
    assert [s for s, _ in items] and {s for s, _ in items} == EXPECTED
    for slug, p in items:
        assert isinstance(p, Project)
        assert p.robot is not None, slug
        assert len(p.robot.motions) >= 2, slug
        assert all(m.keyframes for m in p.robot.motions), slug
        assert p.steps and all(s.included for s in p.steps), slug
        d = store.library_dir(slug)
        assert (d / "blueprint.html").is_file()
        assert (d / "qnx-package" / "ROBOT_SPEC.md").is_file()
        # seeded export paths point at the seeded copies, not the
        # build machine's proof folders
        assert p.exports["blueprint"] == str(d / "blueprint.html")
        assert p.exports["qnx_package"] == str(d / "qnx-package")
        assert p.video_path == ""


def test_reseeding_is_idempotent(tmp_path):
    store, _ = _seeded_store(tmp_path)
    before = {s: (store.library_dir(s) / "project.json").stat().st_mtime_ns
              for s, _ in store.list_library()}
    assert store.seed_library() == []
    after = {s: (store.library_dir(s) / "project.json").stat().st_mtime_ns
             for s, _ in store.list_library()}
    assert before == after


def test_practicals_are_not_user_projects(tmp_path):
    store, _ = _seeded_store(tmp_path)
    assert store.list_projects() == []
    # library lives outside the projects root entirely
    assert store.library_root.parent == store.root.parent
    assert store.library_root != store.root


def test_practicals_simulate_offline_without_stations(tmp_path, monkeypatch):
    """Load + simulation path must make zero station calls: poison
    every Stations entry point, then load each practical and walk its
    whole motion program (pose + task effects)."""
    from mimforge_v2.backend import stations as stations_mod

    def boom(*a, **k):
        raise AssertionError("station call in library load/sim path")

    for name in ("health", "analyse_video", "design", "rate_blueprint",
                 "review_correct", "polish", "_post"):
        if hasattr(stations_mod.Stations, name):
            monkeypatch.setattr(stations_mod.Stations, name, boom)

    store, _ = _seeded_store(tmp_path)
    for slug, p in store.list_library():
        total = p.robot.total_duration_s
        assert total > 0, slug
        captions = set()
        for i in range(21):
            t = total * i / 20
            pose, idx, _local = p.robot.pose_at(t)
            assert set(pose) == {"base_yaw", "shoulder", "elbow", "wrist", "gripper"}, slug
            st = state_at(p.robot, t)
            assert "effects" in st and "caption" in st, slug
            captions.add(st["caption"])
        assert len(captions) >= 2, f"{slug}: scene never changes"
        path = p.robot.motion_path()
        assert len(path) == 61 and all("x" in pt for pt in path), slug


def test_practicals_render_frames_offline(tmp_path):
    """The app's own renderer produces action frames from each
    practical's spec with no network (software path; QtQuick3D path is
    exercised by the frozen-build verification)."""
    from mimforge_v2.backend.render3d import render_action

    store, _ = _seeded_store(tmp_path)
    for slug, p in store.list_library():
        render = render_action(p.robot, prefer_qt=False)
        assert render["frames"] >= 10, slug
        assert len(render["gif_bytes"]) > 1000, slug
        assert render["stills"] and all(s["jpeg_bytes"] for s in render["stills"]), slug


def test_frozen_bundle_resolution(tmp_path, monkeypatch):
    """Simulate the PyInstaller layout: _MEIPASS/bundled/library must
    resolve and seed exactly like the source tree."""
    import shutil
    meipass = tmp_path / "_internal"
    shutil.copytree(BUNDLED, meipass / "bundled" / "library")
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    assert lib.bundled_library_dir() == meipass / "bundled" / "library"
    store = Store(root=tmp_path / "data" / "projects")
    assert set(store.seed_library()) == EXPECTED
    assert len(store.list_library()) == 7


def test_controller_library_items_and_open(tmp_path, monkeypatch):
    from PySide6.QtGui import QGuiApplication
    _app = QGuiApplication.instance() or QGuiApplication([])
    monkeypatch.setenv("MIMFORGE_V2_HOME", str(tmp_path))
    from mimforge_v2.controller import Controller

    ctrl = Controller()
    items = ctrl.libraryItems
    practicals = [i for i in items if i["kind"] == "practical"]
    assert {i["id"] for i in practicals} == EXPECTED
    assert all(i["exists"] for i in practicals)
    kinds = {(i["id"], i["kind"]) for i in items if i.get("id")}
    for slug in EXPECTED:
        assert (slug, "blueprint") in kinds and (slug, "qnx_package") in kinds
    # practicals are not user drafts
    assert ctrl.projects == []
    assert ctrl.stats["total"] == 0

    nav = []
    ctrl.navigate.connect(nav.append)
    ctrl.openLibraryPractical("dishwashing")
    assert nav and nav[-1] == "robot"
    assert ctrl.project["isLibrary"] is True
    assert ctrl.robot["name"]
    assert ctrl.simDuration > 0
    assert ctrl.blueprintUrl.endswith("blueprint.html")
    assert Path(ctrl.blueprintUrl.replace("file://", "")).is_file()
    # playback advances the pose offline
    ctrl.setSimTime(ctrl.simDuration / 2)
    assert ctrl.sceneState.get("caption")
    # read-only: step edits are refused and nothing lands in projects
    step_id = ctrl.steps[0]["id"]
    ctrl.editStep(step_id, "HACKED", "", "")
    assert ctrl.steps[0]["title"] != "HACKED"
    assert ctrl.projects == []
