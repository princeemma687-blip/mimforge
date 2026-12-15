"""Session persistence + mid-session drop regression tests.

Covers: sign-in persists the refresh token, startup restores the
session, sign-out deletes it, corrupt files are handled, tokens
never reach logs/output, silent refresh before expiry, transient
network failures never end the session, a definitive refresh
rejection does (cleanly), and station 401 -> refresh -> retry.
"""
import io
import json
import os
import stat
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mimforge_v2.backend.auth import (
    AuthNetworkError, FirebaseAuth, InvalidCredentialsError,
    NotSignedInError, SessionExpiredError)
from mimforge_v2.backend.runlog import RunLog
from mimforge_v2.backend.stations import StationError, Stations

EMAIL = "prince@example.com"
SECRET_ID = "SECRET-ID-TOKEN-123"
SECRET_REFRESH = "SECRET-REFRESH-456"
SECRET_ID2 = "SECRET-ID-TOKEN-789"


class _Resp:
    def __init__(self, payload, status=200):
        self._body = json.dumps(payload).encode()
        self.status = status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_error(code, payload):
    return urllib.error.HTTPError(
        "https://example.invalid", code, "error", {},
        io.BytesIO(json.dumps(payload).encode()))


class FakeFirebase:
    """Fake identitytoolkit + securetoken endpoints."""

    def __init__(self):
        self.signin_mode = "ok"       # ok | bad_password | network
        self.refresh_mode = "ok"      # ok | rejected | network | server_error
        self.refresh_calls = 0
        self.signin_calls = 0

    def __call__(self, req, timeout=60):
        url = req.full_url
        if "securetoken" in url:
            self.refresh_calls += 1
            if self.refresh_mode == "network":
                raise urllib.error.URLError("no route to host")
            if self.refresh_mode == "rejected":
                raise _http_error(400, {"error": "invalid_grant"})
            if self.refresh_mode == "server_error":
                raise _http_error(503, {"error": "unavailable"})
            return _Resp({"id_token": SECRET_ID2, "refresh_token": SECRET_REFRESH,
                          "expires_in": "3600", "user_id": "uid-1"})
        if "signInWithPassword" in url or "signUp" in url:
            self.signin_calls += 1
            if self.signin_mode == "network":
                raise urllib.error.URLError("offline")
            if self.signin_mode == "bad_password":
                raise _http_error(400, {"error": {"code": 400,
                                                  "message": "INVALID_LOGIN_CREDENTIALS"}})
            return _Resp({"idToken": SECRET_ID, "refreshToken": SECRET_REFRESH,
                          "expiresIn": "3600", "localId": "uid-1", "email": EMAIL})
        raise AssertionError(f"unexpected URL {url}")


@pytest.fixture
def fake_firebase(monkeypatch):
    fake = FakeFirebase()
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return fake


def _auth(tmp_path, **kw):
    return FirebaseAuth(api_key="test-key",
                        session_path=tmp_path / "session.json", **kw)


def test_signin_persists_and_restores(tmp_path, fake_firebase):
    auth = _auth(tmp_path)
    assert not auth.signed_in
    auth.sign_in(EMAIL, "hunter2")
    assert auth.signed_in and auth.email == EMAIL

    session_file = tmp_path / "session.json"
    assert session_file.is_file()
    saved = json.loads(session_file.read_text())
    assert saved["refresh_token"] == SECRET_REFRESH
    assert saved["email"] == EMAIL
    assert SECRET_ID not in session_file.read_text()  # ID token never persisted
    if os.name == "posix":
        assert stat.S_IMODE(session_file.stat().st_mode) == 0o600

    # Simulate an app restart: a fresh instance restores the session.
    restored = _auth(tmp_path)
    assert restored.signed_in
    assert restored.email == EMAIL       # identity known immediately
    assert restored.id_token == ""       # ID token refreshed lazily
    assert restored.needs_refresh()
    assert restored.token() == SECRET_ID2
    assert fake_firebase.refresh_calls == 1


def test_sign_out_deletes_session_file(tmp_path, fake_firebase):
    auth = _auth(tmp_path)
    auth.sign_in(EMAIL, "hunter2")
    auth.sign_out()
    assert not auth.signed_in and auth.email == ""
    assert not (tmp_path / "session.json").exists()
    assert not _auth(tmp_path).signed_in
    with pytest.raises(NotSignedInError):
        auth.token()


def test_corrupt_session_file_handled(tmp_path, fake_firebase):
    (tmp_path / "session.json").write_text("this is not json {{{")
    auth = _auth(tmp_path)
    assert not auth.signed_in
    assert not (tmp_path / "session.json").exists()  # cleaned up

    (tmp_path / "session.json").write_text(json.dumps({"email": EMAIL}))
    auth = _auth(tmp_path)  # missing refresh token: also corrupt
    assert not auth.signed_in
    assert not (tmp_path / "session.json").exists()


def test_no_token_values_in_logs_or_output(tmp_path, fake_firebase, capsys):
    log_path = tmp_path / "app-run.log"
    runlog = RunLog(str(log_path))
    auth = _auth(tmp_path, runlog=runlog)
    auth.sign_in(EMAIL, "hunter2")
    auth._expires_at = time.time() - 1  # force a refresh
    assert auth.token() == SECRET_ID2
    runlog.close()
    log_text = log_path.read_text()
    out = capsys.readouterr()
    for secret in (SECRET_ID, SECRET_ID2, SECRET_REFRESH):
        assert secret not in log_text
        assert secret not in out.out and secret not in out.err
    assert "session_restored" not in log_text  # first sign-in, not a restore
    assert '"sign_in"' in log_text and EMAIL in log_text


def test_refresh_before_expiry_and_on_expiry(tmp_path, fake_firebase):
    auth = _auth(tmp_path)
    auth.sign_in(EMAIL, "hunter2")
    # 200 s of life left (< 5 min lead): refresh happens early.
    auth._expires_at = time.time() + 200
    assert auth.needs_refresh()
    assert auth.token() == SECRET_ID2
    assert fake_firebase.refresh_calls == 1
    # Fresh token: no further refresh.
    assert auth.token() == SECRET_ID2
    assert fake_firebase.refresh_calls == 1
    # Expired token: refresh again.
    auth._expires_at = time.time() - 5
    assert auth.token() == SECRET_ID2
    assert fake_firebase.refresh_calls == 2


def test_transient_refresh_failure_keeps_session(tmp_path, fake_firebase):
    auth = _auth(tmp_path)
    auth.sign_in(EMAIL, "hunter2")
    fake_firebase.refresh_mode = "network"
    # Still-valid ID token is served despite the failed refresh.
    assert auth.token(force=True) == SECRET_ID
    assert auth.signed_in and auth.email == EMAIL
    # Expired ID token + network failure: error, but session retained.
    auth._expires_at = time.time() - 5
    with pytest.raises(AuthNetworkError):
        auth.token()
    assert auth.signed_in and auth.email == EMAIL
    assert (tmp_path / "session.json").is_file()
    # 5xx from the refresh endpoint is transient too.
    fake_firebase.refresh_mode = "server_error"
    with pytest.raises(AuthNetworkError):
        auth.token()
    assert auth.signed_in
    # And recovery works when the network returns.
    fake_firebase.refresh_mode = "ok"
    assert auth.token() == SECRET_ID2
    assert auth.signed_in


def test_refresh_rejection_ends_session_cleanly(tmp_path, fake_firebase):
    auth = _auth(tmp_path)
    auth.sign_in(EMAIL, "hunter2")
    fake_firebase.refresh_mode = "rejected"
    auth._expires_at = time.time() - 5
    with pytest.raises(SessionExpiredError):
        auth.token()
    assert not auth.signed_in and auth.email == ""
    assert not (tmp_path / "session.json").exists()


def test_signin_error_mapping(tmp_path, fake_firebase):
    auth = _auth(tmp_path)
    fake_firebase.signin_mode = "bad_password"
    with pytest.raises(InvalidCredentialsError) as err:
        auth.sign_in(EMAIL, "wrong")
    assert "don't match" in err.value.friendly
    assert not auth.signed_in
    fake_firebase.signin_mode = "network"
    with pytest.raises(AuthNetworkError):
        auth.sign_in(EMAIL, "hunter2")
    assert not auth.signed_in


def test_station_401_refreshes_once_and_retries(tmp_path, monkeypatch):
    fake = FakeFirebase()
    station_calls = {"n": 0}

    def urlopen(req, timeout=60):
        if "securetoken" in req.full_url or "identitytoolkit" in req.full_url:
            return fake(req, timeout=timeout)
        station_calls["n"] += 1
        auth_header = req.headers.get("Authorization", "")
        if SECRET_ID2 not in auth_header:
            raise _http_error(401, {"error": "token expired"})
        return _Resp({"ok": True})

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    auth = _auth(tmp_path)
    auth.sign_in(EMAIL, "hunter2")
    stations = Stations(auth, base_url="https://stations.example")
    result = stations.analyse_video([(0.0, "AAAA")], 10.0)
    assert result == {"ok": True}
    assert station_calls["n"] == 2          # original + one retry
    assert fake.refresh_calls == 1          # exactly one refresh


def test_station_second_401_is_station_error(tmp_path, monkeypatch):
    fake = FakeFirebase()

    def urlopen(req, timeout=60):
        if "securetoken" in req.full_url or "identitytoolkit" in req.full_url:
            return fake(req, timeout=timeout)
        raise _http_error(401, {"error": "still rejected"})

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    auth = _auth(tmp_path)
    auth.sign_in(EMAIL, "hunter2")
    stations = Stations(auth, base_url="https://stations.example")
    with pytest.raises(StationError) as err:
        stations.analyse_video([(0.0, "AAAA")], 10.0)
    assert err.value.status == 401
    assert fake.refresh_calls == 1  # refreshed once, not in a loop


def test_station_401_with_dead_refresh_token_expires_session(tmp_path, monkeypatch):
    fake = FakeFirebase()
    fake.refresh_mode = "rejected"

    def urlopen(req, timeout=60):
        if "securetoken" in req.full_url or "identitytoolkit" in req.full_url:
            return fake(req, timeout=timeout)
        raise _http_error(401, {"error": "token expired"})

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    auth = _auth(tmp_path)
    auth.sign_in(EMAIL, "hunter2")
    stations = Stations(auth, base_url="https://stations.example")
    with pytest.raises(SessionExpiredError):
        stations.analyse_video([(0.0, "AAAA")], 10.0)
    assert not auth.signed_in
