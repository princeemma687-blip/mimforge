"""No raw exception text reaches the user: every failure path maps
to a friendly sentence (problem + next step), with detail kept in
the run log. Includes controller-level regression tests for the
mid-session Guest drop (tab/action storm with an expired token)."""
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mimforge_v2.backend.auth import (
    AuthNetworkError, InvalidCredentialsError, NotSignedInError,
    SessionExpiredError)
from mimforge_v2.backend.frames import VIDEO_OPEN_MSG, VideoError, video_info
from mimforge_v2.backend.friendly import (
    EXPORT_FAIL_MSG, OFFLINE_MSG, SESSION_EXPIRED_MSG, friendly_error)
from mimforge_v2.backend.stations import StationError

FORBIDDEN = ["ValueError", "Traceback", "StationError", "AuthError",
             "URLError", "HTTPError", "RuntimeError", "FileNotFoundError",
             "cannot open video", "/C:/", "WinError", "INVALID_",
             "Firebase", "Exception", "KeyError", "TypeError"]


def _assert_friendly(message):
    assert message and message.endswith(".")
    _assert_no_leak(message)


def _assert_no_leak(message):
    for bad in FORBIDDEN:
        assert bad not in message, f"{bad!r} leaked into {message!r}"


@pytest.mark.parametrize("exc,context", [
    (VideoError(VIDEO_OPEN_MSG, detail="cannot open video: /C:/x.mp4"), "analysis"),
    (StationError("/ai/analyse-video", 0, "network error: [Errno 110]"), "analysis"),
    (StationError("/ai/design", 401, "unauthorized"), "build"),
    (StationError("/ai/design", 503, "upstream"), "build"),
    (StationError("/ai/design", 400, "bad request"), "build"),
    (SessionExpiredError("refresh token rejected", detail="invalid_grant"), "auth"),
    (NotSignedInError("not signed in"), "analysis"),
    (InvalidCredentialsError("That email and password don't match an account. Check them and try again."), "auth"),
    (AuthNetworkError("sign-in service unreachable", detail="URLError"), "auth"),
    (AuthNetworkError("token refresh unreachable", detail="URLError"), "analysis"),
    (ValueError("Approve at least one step before building."), "build"),
    (FileNotFoundError(2, "No such file", "/C:/Users/x/video.mp4"), "analysis"),
    (OSError(28, "No space left on device"), "export"),
    (RuntimeError("Qt render failed rc=1: boom"), "build"),
    (KeyError("id_token"), "generic"),
])
def test_friendly_mapping_never_leaks(exc, context):
    _assert_friendly(friendly_error(exc, context))


def test_specific_mappings():
    assert friendly_error(StationError("/ai/x", 0, "n"), "analysis") == OFFLINE_MSG
    assert "projects, simulations and exports still work" in OFFLINE_MSG
    assert friendly_error(SessionExpiredError("x"), "auth") == SESSION_EXPIRED_MSG
    assert friendly_error(OSError("disk"), "export") == EXPORT_FAIL_MSG
    assert friendly_error(
        ValueError("Approve at least one step before building."), "build"
    ) == "Approve at least one step first, then build the robot."


def test_video_error_is_friendly_at_source(tmp_path):
    with pytest.raises(VideoError) as err:
        video_info(str(tmp_path / "missing.mp4"))
    assert err.value.friendly == VIDEO_OPEN_MSG
    assert str(err.value) == VIDEO_OPEN_MSG       # no path in str()
    assert "missing.mp4" in err.value.detail      # path kept for run log
    _assert_friendly(friendly_error(err.value, "analysis"))


# ------------------------------------------------------------ controller
pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QGuiApplication  # noqa: E402

from mimforge_v2.controller import Controller  # noqa: E402

_app = QGuiApplication.instance() or QGuiApplication([])
EMAIL = "prince@example.com"


class _Resp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()
        self.status = 200

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeNet:
    def __init__(self):
        self.refresh_mode = "ok"
        self.signin_mode = "ok"

    def __call__(self, req, timeout=60):
        url = req.full_url
        if "securetoken" in url:
            if self.refresh_mode == "network":
                raise urllib.error.URLError("offline")
            if self.refresh_mode == "rejected":
                raise urllib.error.HTTPError(
                    url, 400, "bad", {}, io.BytesIO(b'{"error":"invalid_grant"}'))
            return _Resp({"id_token": "id2", "refresh_token": "ref2",
                          "expires_in": "3600", "user_id": "uid-1"})
        if "signInWithPassword" in url:
            if self.signin_mode == "bad_password":
                raise urllib.error.HTTPError(
                    url, 400, "bad", {},
                    io.BytesIO(b'{"error":{"message":"INVALID_LOGIN_CREDENTIALS"}}'))
            return _Resp({"idToken": "id1", "refreshToken": "ref1",
                          "expiresIn": "3600", "localId": "uid-1", "email": EMAIL})
        raise AssertionError(url)


def _controller(tmp_path, monkeypatch):
    monkeypatch.setenv("MIMFORGE_V2_HOME", str(tmp_path))
    fake = FakeNet()
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    ctrl = Controller()
    toasts = []
    ctrl.toast.connect(toasts.append)
    return ctrl, fake, toasts


def _wait_idle(ctrl, timeout=30):
    deadline = time.time() + timeout
    while ctrl.busy and time.time() < deadline:
        _app.processEvents()
        time.sleep(0.02)
    _app.processEvents()
    assert not ctrl.busy


def _wait_refresh(ctrl, timeout=30):
    deadline = time.time() + timeout
    while (ctrl._refresh_worker is not None and ctrl._refresh_worker.isRunning()
           and time.time() < deadline):
        _app.processEvents()
        time.sleep(0.02)
    _app.processEvents()


def _sign_in(ctrl):
    ctrl.signIn(EMAIL, "hunter2")
    _wait_idle(ctrl)
    assert ctrl.signedIn and ctrl.userEmail == EMAIL


def test_wrong_password_toast_is_friendly(tmp_path, monkeypatch):
    ctrl, fake, toasts = _controller(tmp_path, monkeypatch)
    fake.signin_mode = "bad_password"
    ctrl.signIn(EMAIL, "wrong")
    _wait_idle(ctrl)
    assert not ctrl.signedIn
    assert any("don't match" in t for t in toasts)
    for t in toasts:
        _assert_no_leak(t)


def test_bad_video_analyse_is_friendly_and_honest(tmp_path, monkeypatch):
    ctrl, fake, toasts = _controller(tmp_path, monkeypatch)
    _sign_in(ctrl)
    ctrl.createProject("Broken video", str(tmp_path / "nope.mp4"))
    ctrl.analyse()
    _wait_idle(ctrl)
    assert any(t == VIDEO_OPEN_MSG for t in toasts)
    _assert_friendly(VIDEO_OPEN_MSG)
    for t in toasts:
        _assert_no_leak(t)
    for line in ctrl.logLines:
        for bad in FORBIDDEN:
            assert bad not in line, f"{bad!r} leaked into log line {line!r}"
    assert ctrl.stageDetail == VIDEO_OPEN_MSG
    # Honest answer state persisted on the project.
    project = ctrl.store.load(ctrl._project.id)
    assert project.cannot_identify == VIDEO_OPEN_MSG
    assert project.steps == []
    # Detail (with path) is in the run log, not on screen.
    log_text = (ctrl.store.root / "app-run.log").read_text()
    assert "nope.mp4" in log_text


def test_tab_storm_never_drops_to_guest(tmp_path, monkeypatch):
    """Regression: signed in, token expires mid-use, user switches
    tabs / performs actions repeatedly — identity must not blank."""
    ctrl, fake, toasts = _controller(tmp_path, monkeypatch)
    _sign_in(ctrl)
    ctrl.createProject("Storm", str(tmp_path / "v.mp4"))
    # Token expires mid-session; refresh endpoint is healthy.
    ctrl.auth._expires_at = time.time() - 5
    for i in range(60):
        assert ctrl.signedIn, f"dropped to Guest at iteration {i}"
        assert ctrl.userEmail == EMAIL
        _ = ctrl.projects, ctrl.stats, ctrl.libraryItems, ctrl.templates
        ctrl.setSimPlaying(i % 2 == 0)
        ctrl.setSpeed(1.0)
        _app.processEvents()
    # Silent refresh path recovers a fresh token.
    ctrl._maybe_refresh_session()
    _wait_refresh(ctrl)
    assert ctrl.signedIn and ctrl.userEmail == EMAIL
    assert ctrl.auth.id_token == "id2"
    assert not any("expired" in t for t in toasts)


def test_transient_refresh_failure_retains_session(tmp_path, monkeypatch):
    ctrl, fake, toasts = _controller(tmp_path, monkeypatch)
    _sign_in(ctrl)
    ctrl.auth._expires_at = time.time() - 5
    fake.refresh_mode = "network"
    ctrl._maybe_refresh_session()
    _wait_refresh(ctrl)
    assert ctrl.signedIn and ctrl.userEmail == EMAIL  # no Guest flicker
    assert not any("expired" in t for t in toasts)
    # Network returns: silent refresh succeeds.
    fake.refresh_mode = "ok"
    ctrl._maybe_refresh_session()
    _wait_refresh(ctrl)
    assert ctrl.signedIn and ctrl.auth.id_token == "id2"


def test_refresh_rejection_shows_expired_message(tmp_path, monkeypatch):
    ctrl, fake, toasts = _controller(tmp_path, monkeypatch)
    _sign_in(ctrl)
    ctrl.createProject("Mine", str(tmp_path / "v.mp4"))
    assert any(p["title"] == "Mine" for p in ctrl.projects)
    ctrl.auth._expires_at = time.time() - 5
    fake.refresh_mode = "rejected"
    ctrl._maybe_refresh_session()
    _wait_refresh(ctrl)
    assert not ctrl.signedIn
    assert any(t == SESSION_EXPIRED_MSG for t in toasts)
    # Account drafts are hidden once genuinely signed out.
    assert not any(p["title"] == "Mine" for p in ctrl.projects)
    assert ctrl._project is None


def test_session_restored_on_new_controller(tmp_path, monkeypatch):
    ctrl, fake, toasts = _controller(tmp_path, monkeypatch)
    _sign_in(ctrl)
    ctrl.createProject("Persisted", str(tmp_path / "v.mp4"))
    # New controller (app restart) with the same data dir.
    ctrl2 = Controller()
    assert ctrl2.signedIn and ctrl2.userEmail == EMAIL
    assert any(p["title"] == "Persisted" for p in ctrl2.projects)
    ctrl2.signOut()
    assert not ctrl2.signedIn
    assert not any(p["title"] == "Persisted" for p in ctrl2.projects)
