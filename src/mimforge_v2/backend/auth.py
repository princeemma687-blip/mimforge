"""Firebase email/password auth via REST (same project as v1).

Session model: signing in persists the refresh token (never the ID
token, never the password) to session.json in the app data dir, so
the account survives restarts. Identity ("signed in") is session
state, not the volatile 1-hour ID token: the token refreshes
silently before expiry, a transient network failure never ends the
session, and only an explicit sign-out or a definitive rejection by
the refresh endpoint (400/401) does. Token values are never logged.
"""
from __future__ import annotations

import http.client
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

_IDENTITY = "https://identitytoolkit.googleapis.com/v1/accounts"
_SECURE_TOKEN = "https://securetoken.googleapis.com/v1/token"

# Refresh the ID token when less than this much of its life remains,
# so a station call never starts with a token about to die.
REFRESH_LEAD_S = 300


def load_firebase_config() -> dict:
    from .resources import resource_path
    candidate = resource_path("bundled", "config", "firebase_config.json")
    if candidate.is_file():
        return json.loads(candidate.read_text(encoding="utf-8"))
    return {}


class AuthError(RuntimeError):
    """Base auth failure. `detail` is for the run log only."""

    def __init__(self, message, detail=""):
        super().__init__(message)
        self.detail = detail


class InvalidCredentialsError(AuthError):
    """The sign-in form itself is the problem; `friendly` is shown."""

    def __init__(self, friendly, detail=""):
        super().__init__(friendly, detail=detail)
        self.friendly = friendly


class AuthNetworkError(AuthError):
    """Transient: the service could not be reached. The session (if
    any) is retained and the refresh is retried later."""


class SessionExpiredError(AuthError):
    """The refresh endpoint definitively rejected the session."""


class NotSignedInError(AuthError):
    """No session exists at all."""


_CREDENTIAL_MESSAGES = {
    "INVALID_PASSWORD": "That email and password don't match an account. Check them and try again.",
    "EMAIL_NOT_FOUND": "That email and password don't match an account. Check them and try again.",
    "INVALID_LOGIN_CREDENTIALS": "That email and password don't match an account. Check them and try again.",
    "INVALID_EMAIL": "That email address doesn't look valid. Check it and try again.",
    "EMAIL_EXISTS": "An account with that email already exists. Try signing in instead.",
    "WEAK_PASSWORD": "That password is too weak — use at least 6 characters.",
    "USER_DISABLED": "That account can't sign in right now.",
    "TOO_MANY_ATTEMPTS_TRY_LATER": "Too many attempts — wait a few minutes and try again.",
}


def _firebase_error_code(body_text: str) -> str:
    try:
        msg = (json.loads(body_text).get("error") or {}).get("message") or ""
    except (ValueError, AttributeError):
        return ""
    return msg.split(":")[0].split()[0].strip() if msg.strip() else ""


class FirebaseAuth:
    def __init__(self, api_key=None, session_path=None, runlog=None):
        cfg = load_firebase_config()
        self.api_key = api_key or cfg.get("api_key") or cfg.get("apiKey") or ""
        self.runlog = runlog
        if session_path is None:
            from .store import data_dir
            session_path = data_dir() / "session.json"
        self.session_path = Path(session_path)
        self.id_token = ""
        self.email = ""
        self.uid = ""
        self._expires_at = 0.0
        self._refresh_token = ""
        self._session_active = False
        self._restore_session()

    # ---------------------------------------------------------- state
    @property
    def signed_in(self) -> bool:
        # Session state, not the ID token: a restored session counts
        # as signed in before its first refresh, and a transient
        # refresh failure never blanks the identity. (bool(id_token)
        # keeps older callers that poke id_token directly working.)
        return self._session_active or bool(self.id_token)

    def needs_refresh(self) -> bool:
        return self._session_active and (
            not self.id_token or time.time() >= self._expires_at - REFRESH_LEAD_S)

    def _log(self, event, **fields):
        if self.runlog:
            self.runlog.log(event, **fields)

    # ---------------------------------------------------- persistence
    def _save_session(self):
        if not self._refresh_token:
            return
        payload = {"email": self.email, "uid": self.uid,
                   "refresh_token": self._refresh_token,
                   "expires_at": self._expires_at}
        try:
            self.session_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.session_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass  # best effort: Windows has no POSIX mode bits
            os.replace(tmp, self.session_path)
            try:
                os.chmod(self.session_path, 0o600)
            except OSError:
                pass
        except OSError as exc:
            # Persistence is best-effort: the in-memory session still
            # works; the failure is diagnosable from the run log.
            self._log("session_save_failed", error=type(exc).__name__)

    def _restore_session(self):
        try:
            raw = self.session_path.read_text(encoding="utf-8")
        except OSError:
            return  # no saved session: signed out, nothing to do
        try:
            data = json.loads(raw)
            refresh_token = data["refresh_token"]
            email = data["email"]
            if not isinstance(refresh_token, str) or not refresh_token:
                raise ValueError("session file has no refresh token")
            if not isinstance(email, str):
                raise ValueError("session file has no email")
        except (ValueError, KeyError, TypeError):
            # Corrupt session file: treat as signed out and remove it
            # so the app starts clean instead of failing every launch.
            self._delete_session_file()
            self._log("session_file_corrupt", action="deleted, signed out")
            return
        self._refresh_token = refresh_token
        self.email = email
        self.uid = str(data.get("uid") or "")
        try:
            self._expires_at = float(data.get("expires_at") or 0.0)
        except (TypeError, ValueError):
            self._expires_at = 0.0
        self.id_token = ""  # refreshed lazily on first token() call
        self._session_active = True
        self._log("session_restored", email=self.email)

    def _delete_session_file(self):
        try:
            self.session_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _clear_session(self):
        self.id_token = ""
        self._refresh_token = ""
        self.email = ""
        self.uid = ""
        self._expires_at = 0.0
        self._session_active = False
        self._delete_session_file()

    def sign_out(self):
        email = self.email
        self._clear_session()
        self._log("sign_out", email=email)

    # ---------------------------------------------------------- HTTP
    def _post(self, action, payload):
        if not self.api_key:
            raise AuthError("Firebase API key missing from bundled config")
        req = urllib.request.Request(
            f"{_IDENTITY}:{action}?key={self.api_key}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")[:500]
            code = _firebase_error_code(body)
            detail = f"Firebase {action} failed ({exc.code}): {body}"
            if code in _CREDENTIAL_MESSAGES:
                raise InvalidCredentialsError(_CREDENTIAL_MESSAGES[code],
                                              detail=detail) from exc
            if exc.code >= 500:
                raise AuthNetworkError("sign-in service unavailable",
                                       detail=detail) from exc
            raise AuthError("sign-in failed", detail=detail) from exc
        except (urllib.error.URLError, http.client.HTTPException,
                ConnectionError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise AuthNetworkError(
                "sign-in service unreachable",
                detail=f"Firebase {action} unreachable: {reason}") from exc

    def _adopt(self, data, email=""):
        self.id_token = data.get("idToken", "")
        self._refresh_token = data.get("refreshToken", self._refresh_token)
        self.uid = data.get("localId", self.uid)
        self.email = data.get("email", email) or email
        self._expires_at = time.time() + int(data.get("expiresIn", 3600))
        self._session_active = True
        self._save_session()
        self._log("sign_in", email=self.email)
        return self.id_token

    def sign_in(self, email, password):
        return self._adopt(self._post("signInWithPassword",
                                      {"email": email, "password": password, "returnSecureToken": True}), email)

    def sign_up(self, email, password):
        return self._adopt(self._post("signUp",
                                      {"email": email, "password": password, "returnSecureToken": True}), email)

    # --------------------------------------------------------- token
    def _refresh(self) -> str:
        body = urllib.parse.urlencode(
            {"grant_type": "refresh_token",
             "refresh_token": self._refresh_token}).encode()
        req = urllib.request.Request(
            f"{_SECURE_TOKEN}?key={self.api_key}", data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:500]
            if exc.code in (400, 401):
                # The refresh token itself is dead (revoked/expired):
                # this is the one failure that ends the session.
                self._log("session_expired", status=exc.code, detail=detail)
                self._clear_session()
                raise SessionExpiredError("refresh token rejected",
                                          detail=detail) from exc
            raise AuthNetworkError("token refresh unavailable",
                                   detail=f"refresh failed ({exc.code}): {detail}") from exc
        except (urllib.error.URLError, http.client.HTTPException,
                ConnectionError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise AuthNetworkError("token refresh unreachable",
                                   detail=f"refresh unreachable: {reason}") from exc
        self.id_token = data["id_token"]
        self._refresh_token = data.get("refresh_token", self._refresh_token)
        self.uid = data.get("user_id", self.uid)
        self._expires_at = time.time() + int(data.get("expires_in", 3600))
        self._session_active = True
        self._save_session()
        self._log("token_refreshed", email=self.email)
        return self.id_token

    def token(self, force=False) -> str:
        now = time.time()
        if not force and self.id_token and now < self._expires_at - REFRESH_LEAD_S:
            return self.id_token
        if not self._refresh_token:
            if self.id_token and now < self._expires_at:
                return self.id_token
            raise NotSignedInError("not signed in")
        try:
            return self._refresh()
        except AuthNetworkError:
            # Transient failure: the session stays signed in. Serve
            # the current ID token while it is still valid; the
            # refresh is retried on the next call / timer tick.
            if self.id_token and time.time() < self._expires_at:
                return self.id_token
            raise

    def delete_account(self):
        self._post("delete", {"idToken": self.token()})
        self.sign_out()
