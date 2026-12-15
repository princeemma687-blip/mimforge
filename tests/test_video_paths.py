"""Video-path regression tests (Dell Latitude 3180 field failure).

Prince's build failed with ``ValueError: cannot open video:
/C:/Users/user/Videos/dishwashing-task.mp4`` because the QML picker
stored ``selectedFile`` minus ``file://``, leaving a leading slash
before the Windows drive letter. Worse, ``Path("/C:/...").as_uri()``
raises ValueError on Windows, so the stored broken project also
broke the Analysis screen's ``videoUrl``. These tests pin the fix:
normalize on create, migrate on open, and a URI helper that never
raises. They run on Linux and simulate the Windows failure with
PureWindowsPath.
"""
import os
import sys
from pathlib import Path, PureWindowsPath

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtGui import QGuiApplication

from mimforge_v2.backend.frames import normalize_video_path, video_file_uri, video_info
from mimforge_v2.backend.models import Project
from mimforge_v2.controller import Controller

_app = QGuiApplication.instance() or QGuiApplication([])


# --------------------------------------------------------------- normalize
def test_normalize_windows_shapes():
    assert normalize_video_path("/C:/Users/user/Videos/dishwashing-task.mp4") == \
        "C:/Users/user/Videos/dishwashing-task.mp4"
    assert normalize_video_path("file:///C:/Users/user/Videos/a.mp4") == \
        "C:/Users/user/Videos/a.mp4"
    assert normalize_video_path("file://C:/Users/user/Videos/a.mp4") == \
        "C:/Users/user/Videos/a.mp4"
    assert normalize_video_path("file:/C:/Users/user/Videos/a.mp4") == \
        "C:/Users/user/Videos/a.mp4"
    assert normalize_video_path("C:/Users/user/Videos/a.mp4") == \
        "C:/Users/user/Videos/a.mp4"
    assert normalize_video_path("C:\\Users\\user\\Videos\\a.mp4") == \
        "C:\\Users\\user\\Videos\\a.mp4"
    assert normalize_video_path("d:/clips/b.mov") == "d:/clips/b.mov"


def test_normalize_escaped_and_posix_shapes():
    assert normalize_video_path("file:///C:/Users/user/My%20Videos/a%20b.mp4") == \
        "C:/Users/user/My Videos/a b.mp4"
    assert normalize_video_path("/C:/Users/user/My%20Videos/a%20b.mp4") == \
        "C:/Users/user/My Videos/a b.mp4"
    assert normalize_video_path("file:///home/prince/videos/a%20b.mp4") == \
        "/home/prince/videos/a b.mp4"
    assert normalize_video_path("/home/prince/videos/a.mp4") == \
        "/home/prince/videos/a.mp4"
    assert normalize_video_path("relative/clip.mp4") == "relative/clip.mp4"
    assert normalize_video_path("") == ""
    assert normalize_video_path(None) == ""


def test_normalize_unc_keeps_host():
    assert normalize_video_path("file://server/share/clip.mp4") == \
        "//server/share/clip.mp4"
    assert normalize_video_path("\\\\server\\share\\clip.mp4") == \
        "\\\\server\\share\\clip.mp4"


# --------------------------------------------------------------- uri helper
def test_video_file_uri_never_raises():
    assert video_file_uri("/C:/Users/user/Videos/dishwashing-task.mp4") == \
        "file:///C:/Users/user/Videos/dishwashing-task.mp4"
    assert video_file_uri("file:///C:/Users/user/My Videos/a b.mp4") == \
        "file:///C:/Users/user/My%20Videos/a%20b.mp4"
    assert video_file_uri("C:\\Users\\user\\Videos\\a b.mp4") == \
        "file:///C:/Users/user/Videos/a%20b.mp4"
    assert video_file_uri("/home/prince/videos/a b.mp4") == \
        "file:///home/prince/videos/a%20b.mp4"
    assert video_file_uri("\\\\server\\share\\a b.mp4") == \
        "file://server/share/a%20b.mp4"
    assert video_file_uri("") == ""
    # relative paths raised ValueError through Path.as_uri() before
    assert video_file_uri("clip.mp4").startswith("file:///")


def test_windows_as_uri_regression():
    """The exact Windows failure, simulated on Linux.

    PureWindowsPath("/C:/...").as_uri() raises ValueError; the
    normalized path and our URI helper must not.
    """
    raw = "/C:/Users/user/Videos/dishwashing-task.mp4"
    try:
        PureWindowsPath(raw).as_uri()
        raised = False
    except ValueError:
        raised = True
    assert raised, "expected the raw /C:/ path to raise on Windows semantics"
    fixed = normalize_video_path(raw)
    assert PureWindowsPath(fixed).as_uri() == \
        "file:///C:/Users/user/Videos/dishwashing-task.mp4"
    assert video_file_uri(raw) == PureWindowsPath(fixed).as_uri()


# --------------------------------------------------------------- controller
def _controller(tmp_path, monkeypatch):
    monkeypatch.setenv("MIMFORGE_V2_HOME", str(tmp_path))
    return Controller()


def test_create_project_normalizes_picker_output(tmp_path, monkeypatch):
    ctrl = _controller(tmp_path, monkeypatch)
    ctrl.createProject("Dishwashing", "/C:/Users/user/Videos/dishwashing-task.mp4")
    assert ctrl.project["videoPath"] == "C:/Users/user/Videos/dishwashing-task.mp4"
    assert ctrl.project["videoUrl"] == \
        "file:///C:/Users/user/Videos/dishwashing-task.mp4"
    stored = ctrl.store.load(ctrl.project["id"])
    assert stored.video_path == "C:/Users/user/Videos/dishwashing-task.mp4"


def test_create_project_full_file_url_with_spaces(tmp_path, monkeypatch):
    ctrl = _controller(tmp_path, monkeypatch)
    ctrl.createProject("Spaced", "file:///C:/Users/user/My%20Videos/a%20b.mp4")
    assert ctrl.project["videoPath"] == "C:/Users/user/My Videos/a b.mp4"
    assert ctrl.project["videoUrl"] == \
        "file:///C:/Users/user/My%20Videos/a%20b.mp4"


def test_broken_stored_project_migrates_on_open(tmp_path, monkeypatch):
    """Prince's already-created project must heal after rebuild."""
    ctrl = _controller(tmp_path, monkeypatch)
    broken = Project(title="Broken", video_path="/C:/Users/user/Videos/dishwashing-task.mp4")
    ctrl.store.save(broken)
    ctrl.openProject(broken.id)
    assert ctrl.project["videoPath"] == "C:/Users/user/Videos/dishwashing-task.mp4"
    assert ctrl.project["videoUrl"] == \
        "file:///C:/Users/user/Videos/dishwashing-task.mp4"
    # migration persisted, not just in memory
    assert ctrl.store.load(broken.id).video_path == \
        "C:/Users/user/Videos/dishwashing-task.mp4"


def test_project_property_survives_every_stored_shape(tmp_path, monkeypatch):
    ctrl = _controller(tmp_path, monkeypatch)
    for raw in ("/C:/x/a.mp4", "file:///C:/x/a b.mp4", "C:\\x\\a.mp4",
                "/home/x/a.mp4", "relative.mp4", ""):
        ctrl._project = Project(title="T", video_path=raw)
        info = ctrl.project  # must not raise
        assert info["videoUrl"] == video_file_uri(raw)


# --------------------------------------------------------------- real file
def test_video_info_opens_real_file_through_url_shapes(tmp_path):
    import cv2
    import numpy as np
    target = tmp_path / "My Videos" / "a b.mp4"
    target.parent.mkdir(parents=True)
    writer = cv2.VideoWriter(str(target), cv2.VideoWriter_fourcc(*"mp4v"), 10, (64, 48))
    assert writer.isOpened()
    for _ in range(5):
        writer.write(np.zeros((48, 64, 3), dtype=np.uint8))
    writer.release()
    assert target.is_file() and target.stat().st_size > 0
    # plain path, file URL, and percent-escaped file URL all open
    for form in (str(target), target.as_uri(),
                 target.as_uri().replace(" ", "%20")):
        info = video_info(form)
        assert info["width"] == 64 and info["height"] == 48
        assert info["frame_count"] >= 5
    # the "/..."-style leftover shape, simulated on Linux: a leading
    # slash before a drive letter is stripped by normalize (asserted
    # above); here the same normalize path opens the real file.
    assert normalize_video_path("/C:/" + str(target).lstrip("/")) == \
        "C:/" + str(target).lstrip("/")
