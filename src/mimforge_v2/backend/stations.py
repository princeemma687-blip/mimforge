"""Client for the live Mimforge Worker stations (Muse via Worker)."""
from __future__ import annotations

import json
import os
import time
import http.client
import urllib.error
import urllib.request

DEFAULT_WORKER_URL = "https://mimforge-ai.princeemma687.workers.dev"


class StationError(RuntimeError):
    def __init__(self, route, status, detail):
        super().__init__(f"{route} failed ({status}): {detail}")
        self.route = route
        self.status = status
        self.detail = detail


class Stations:
    def __init__(self, auth, runlog=None, base_url=None, timeout=240):
        self.auth = auth
        self.runlog = runlog
        self.base_url = (base_url or os.environ.get("MIMFORGE_WORKER_URL") or DEFAULT_WORKER_URL).rstrip("/")
        self.timeout = timeout

    def _post(self, route, payload, request_summary):
        url = self.base_url + route
        body = json.dumps(payload).encode()
        start = time.time()
        for attempt in range(2):
            req = urllib.request.Request(
                url, data=body,
                headers={"Content-Type": "application/json", "User-Agent": "Mimforge/2.0",
                         "Authorization": f"Bearer {self.auth.token()}"},
                method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode())
                    status = resp.status
                if self.runlog:
                    self.runlog.station(route, status, time.time() - start, request_summary, data)
                return data
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode(errors="replace")[:500]
                if self.runlog:
                    self.runlog.station(route, exc.code, time.time() - start, request_summary, {"error": detail})
                raise StationError(route, exc.code, detail) from exc
            except (urllib.error.URLError, http.client.HTTPException, ConnectionError, TimeoutError) as exc:
                if attempt == 0:
                    time.sleep(2)
                    continue
                reason = getattr(exc, "reason", exc)
                if self.runlog:
                    self.runlog.station(route, 0, time.time() - start, request_summary, {"error": str(reason)})
                raise StationError(route, 0, f"network error: {reason}") from exc

    def health(self):
        last = None
        for attempt in range(3):
            req = urllib.request.Request(self.base_url + "/health", method="GET", headers={"User-Agent": "Mimforge/2.0"})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return resp.status, resp.read().decode()[:200]
            except Exception as exc:
                last = exc
                time.sleep(2)
        raise StationError("/health", 0, f"network error: {last}")

    def analyse_video(self, frames, duration_s, hints=""):
        payload = {"frames": [{"t": t, "jpeg_b64": b64} for t, b64 in frames],
                   "duration_s": duration_s}
        if hints:
            payload["hints"] = hints
        return self._post("/ai/analyse-video", payload,
                          f"frames={len(frames)} duration_s={duration_s}")

    def design(self, analysis, practical_family=""):
        payload = {"analysis": analysis}
        if practical_family:
            payload["practical_family"] = practical_family
        return self._post("/ai/design", payload,
                          f"steps={len(analysis.get('procedure_steps') or [])}")

    def rate_blueprint(self, frames, duration_s, analysis, blueprint_draft, design=None,
                       rating_round=1, previous_rating=None):
        payload = {"frames": [{"t": t, "jpeg_b64": b64} for t, b64 in frames],
                   "duration_s": duration_s, "analysis": analysis,
                   "blueprint_draft": blueprint_draft, "rating_round": rating_round}
        if design:
            payload["design"] = design
        if previous_rating:
            payload["previous_rating"] = previous_rating
        return self._post("/ai/rate-blueprint", payload, f"round={rating_round}")

    def review_correct(self, frames, duration_s, draft_analysis, draft_blueprint,
                       rating_feedback=None):
        payload = {"frames": [{"t": t, "jpeg_b64": b64} for t, b64 in frames],
                   "duration_s": duration_s, "draft_analysis": draft_analysis,
                   "draft_blueprint": draft_blueprint}
        if rating_feedback:
            payload["rating_feedback"] = rating_feedback
        return self._post("/ai/review-correct", payload, "correct draft against frames")

    def polish(self, sections):
        return self._post("/ai/polish-document", {"sections": sections},
                          f"sections={len(sections)}")
