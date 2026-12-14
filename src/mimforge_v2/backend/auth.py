"""Firebase email/password auth via REST (same project as v1)."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

_IDENTITY = "https://identitytoolkit.googleapis.com/v1/accounts"


def load_firebase_config() -> dict:
    from .resources import resource_path
    candidate = resource_path("bundled", "config", "firebase_config.json")
    if candidate.is_file():
        return json.loads(candidate.read_text(encoding="utf-8"))
    return {}


class AuthError(RuntimeError):
    pass


class FirebaseAuth:
    def __init__(self, api_key=None):
        cfg = load_firebase_config()
        self.api_key = api_key or cfg.get("api_key") or cfg.get("apiKey") or ""
        self.id_token = ""
        self.email = ""
        self.uid = ""
        self._expires_at = 0.0
        self._refresh_token = ""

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
            detail = exc.read().decode(errors="replace")[:300]
            raise AuthError(f"Firebase {action} failed ({exc.code}): {detail}") from exc
        except urllib.error.URLError as exc:
            raise AuthError(f"Firebase {action} unreachable: {exc.reason}") from exc

    def _adopt(self, data, email=""):
        self.id_token = data.get("idToken", "")
        self._refresh_token = data.get("refreshToken", self._refresh_token)
        self.uid = data.get("localId", self.uid)
        self.email = data.get("email", email) or email
        self._expires_at = time.time() + int(data.get("expiresIn", 3600)) - 120
        return self.id_token

    def sign_in(self, email, password):
        return self._adopt(self._post("signInWithPassword",
                                      {"email": email, "password": password, "returnSecureToken": True}), email)

    def sign_up(self, email, password):
        return self._adopt(self._post("signUp",
                                      {"email": email, "password": password, "returnSecureToken": True}), email)

    def token(self) -> str:
        if self.id_token and time.time() < self._expires_at:
            return self.id_token
        if self._refresh_token:
            req = urllib.request.Request(
                f"https://securetoken.googleapis.com/v1/token?key={self.api_key}",
                data=f"grant_type=refresh_token&refresh_token={self._refresh_token}".encode(),
                headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode())
            self.id_token = data["id_token"]
            self._refresh_token = data.get("refresh_token", self._refresh_token)
            self._expires_at = time.time() + int(data.get("expires_in", 3600)) - 120
            return self.id_token
        raise AuthError("not signed in")

    def delete_account(self):
        self._post("delete", {"idToken": self.token()})
        self.id_token = ""
        self._refresh_token = ""
