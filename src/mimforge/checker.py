"""Muse Spark double-checker: an advisory second opinion.

Prince's direction (2026-11-26): when the machine is online, Muse
Spark double-checks what the app built at each major step. The
binding rule comes from his own products: the LOCAL result is
always the official one. The checker can agree, or flag plain-words
concerns for the teacher to see; it can never change, block, or
override anything, and it never touches the safety kernel. A flag
is stored with the project record; the teacher decides.

What travels: a STRUCTURED summary of the step's own result (step
counts, fitted values, verdicts) -- never raw video, never
personal data. The endpoint is the owner's Worker (the same
``MIMFORGE_WORKER_URL`` configuration the drafting advisor uses);
the API key lives only as a Worker secret, never in the app.

Offline, endpoint missing, timeout, cap reached, toggle off, or
any error: the step proceeds exactly as it would without the
checker, and the returned verdict says which of those it was --
CHECKER NOT AVAILABLE / NOT SET UP / OFF / DAILY CAP -- never a
failure, never more than a short timeout of delay.

A per-day call cap (default 50) is kept in a small state file so
credits cannot burn silently; the shell shows the day's count.

Two deeper steps joined the original five on 2026-12-03:

``transcript``
    The draft is reviewed AGAINST the narration transcript.
    :func:`build_transcript_summary` sends step titles and counts
    plus transcript-derived keywords and lengths, and -- because
    the transcript is the teacher's own narration text -- a
    bounded excerpt of each step's narration: at most
    ``TRANSCRIPT_EXCERPT_CHARS_PER_STEP`` characters per step, for
    at most ``MAX_TRANSCRIPT_STEPS`` steps. Raw video never
    travels; the full transcript never travels either.
``import``
    A second opinion on the import (tracking) analysis.
    :func:`build_import_summary` sends the structured coverage
    result -- coverage, measured fraction, span counts and span
    reasons, and which tracker produced it. The local analysis
    stays official exactly as with every other step.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable, Optional

#: The build steps the checker reviews.
CHECK_STEPS = (
    "draft",
    "verification",
    "code",
    "lesson",
    "risk",
    "transcript",
    "import",
)

STEP_LABELS = {
    "draft": "DRAFT",
    "verification": "VERIFICATION",
    "code": "GENERATED CODE",
    "lesson": "LESSON",
    "risk": "RISK ASSESSMENT",
    "transcript": "TRANSCRIPT",
    "import": "IMPORT ANALYSIS",
}

DEFAULT_DAILY_CAP = 50
# The Worker gives /check 20 s per attempt plus one retry (up to
# ~40 s server-side), so the client timeout must cover the full
# two-attempt budget with margin: 5 s cut real checks off
# mid-flight, the same bug the assisted/fallback 120 s fix cured
# (Stage 2 Wave 1-A finding; raised 2026-12-04).
DEFAULT_TIMEOUT_S = 60.0

#: Every request any Mimforge client sends to the owner's Worker
#: carries this User-Agent. Cloudflare's edge rejects the
#: Python-urllib default agent outright (error 1010) BEFORE the
#: request reaches the Worker, so a request without it never gets
#: a verdict at all -- verified live 2026-12-05: the same signed
#: request succeeds with this header and 403s without it. One
#: shared constant, imported by every Worker client (checker,
#: assisted analysis, fallback visuals, muse stations, drafting
#: advisor), so the spelling can never drift between clients.
WORKER_USER_AGENT = "Mimforge/1.0 (desktop)"

#: Transcript step bound: at most this many characters of a step's
#: own narration text travel in a ``transcript`` check summary.
TRANSCRIPT_EXCERPT_CHARS_PER_STEP = 200
#: Transcript step bound: at most this many steps are summarised.
MAX_TRANSCRIPT_STEPS = 50
#: At most this many transcript-derived keywords travel.
MAX_TRANSCRIPT_KEYWORDS = 15
#: Import step bound: at most this many distinct span reasons travel.
MAX_IMPORT_SPAN_REASONS = 10


def _field(item, *names, default=""):
    """Read the first present field from a dict or an object."""
    for name in names:
        if isinstance(item, dict):
            if item.get(name) not in (None, ""):
                return item[name]
        else:
            value = getattr(item, name, None)
            if value not in (None, ""):
                return value
    return default


_STOPWORDS = frozenset(
    "the and for with this that from then than into your you are was "
    "were will would can could should have has had not but all any "
    "its it's our their they them when what which while about".split()
)


def _transcript_keywords(text: str, limit: int = MAX_TRANSCRIPT_KEYWORDS) -> list[str]:
    words = [
        w
        for w in re.findall(r"[a-z][a-z0-9']{3,}", text.lower())
        if w not in _STOPWORDS
    ]
    ranked = sorted(Counter(words).items(), key=lambda kv: (-kv[1], kv[0]))
    return [word for word, _count in ranked[:limit]]


def build_transcript_summary(steps, transcript=None) -> dict:
    """The structured summary for a ``transcript`` check: the draft
    steps reviewed against the narration transcript.

    ``steps`` is an iterable of draft steps (dicts or objects with
    a ``title`` and narration text under ``narration``/``text``).
    ``transcript`` is a narration transcript (object with
    ``segments``, a dict with ``segments``, or plain text); each
    segment contributes its text/length only.

    Bounds (what travels): step titles, per-step narration lengths,
    at most ``TRANSCRIPT_EXCERPT_CHARS_PER_STEP`` excerpt characters
    per step for at most ``MAX_TRANSCRIPT_STEPS`` steps, transcript
    segment count / total characters / duration, the transcript
    engine name, and at most ``MAX_TRANSCRIPT_KEYWORDS``
    transcript-derived keywords. Never raw video, never the full
    transcript.
    """
    step_list = list(steps or [])
    step_rows = []
    for step in step_list[:MAX_TRANSCRIPT_STEPS]:
        narration = str(_field(step, "narration", "text"))
        step_rows.append(
            {
                "title": str(_field(step, "title")),
                "narration_chars": len(narration),
                "narration_excerpt": narration[
                    :TRANSCRIPT_EXCERPT_CHARS_PER_STEP
                ],
            }
        )

    segments: list = []
    engine = ""
    duration_s = 0.0
    if isinstance(transcript, str):
        segments = [{"text": transcript}]
    elif transcript is not None:
        raw_segments = _field(transcript, "segments", default=[])
        if isinstance(raw_segments, (list, tuple)):
            segments = list(raw_segments)
        engine = str(_field(transcript, "engine"))
        try:
            duration_s = float(_field(transcript, "duration_s", default=0.0))
        except (TypeError, ValueError):
            duration_s = 0.0
    seg_texts = [str(_field(seg, "text")) for seg in segments]
    full_text = " ".join(t.strip() for t in seg_texts if t.strip())
    if not duration_s and segments:
        ends = []
        for seg in segments:
            try:
                ends.append(float(_field(seg, "end_s", default=0.0)))
            except (TypeError, ValueError):
                pass
        duration_s = max(ends) if ends else 0.0

    return {
        "step_count": len(step_list),
        "steps": step_rows,
        "transcript": {
            "engine": engine,
            "segments": len(segments),
            "chars": len(full_text),
            "duration_s": round(duration_s, 3),
            "keywords": _transcript_keywords(full_text),
        },
    }


def build_import_summary(report, tracker: str = "") -> dict:
    """The structured summary for an ``import`` check: a second
    opinion on the local import (tracking) analysis.

    ``report`` is the local coverage result -- a
    ``perception.coverage_report`` dict, a dict wrapping one under
    ``coverage_report``, or a track-result object with the same
    fields as attributes. ``tracker`` names the tracker that
    produced it (a report field of the same name wins when set).

    What travels: coverage, the measured fraction, frame counts,
    span counts by kind, at most ``MAX_IMPORT_SPAN_REASONS``
    distinct span reasons, and the tracker name. The local
    analysis stays official; Muse may only flag concerns.
    """
    if isinstance(report, dict) and isinstance(
        report.get("coverage_report"), dict
    ):
        nested_tracker = report.get("tracker", "")
        report = report["coverage_report"]
        tracker = tracker or str(nested_tracker or "")

    spans_raw = _field(report, "spans", default=[])
    spans = list(spans_raw) if isinstance(spans_raw, (list, tuple)) else []
    span_counts: dict[str, int] = {}
    reasons: list[str] = []
    for span in spans:
        kind = str(_field(span, "kind", default="unknown"))
        span_counts[kind] = span_counts.get(kind, 0) + 1
        reason = str(_field(span, "reason")).strip()
        if reason and reason not in reasons:
            reasons.append(reason[:120])

    def _num(*names, default=0.0):
        try:
            return float(_field(report, *names, default=default))
        except (TypeError, ValueError):
            return float(default)

    return {
        "tracker": str(tracker or _field(report, "tracker")),
        "frames_examined": int(_num("frames_examined", "frames_total")),
        "frames_measured": int(_num("frames_measured")),
        "frames_bridged": int(_num("frames_bridged")),
        "measured_fraction": round(
            _num("measured_pct", "measured_coverage"), 4
        ),
        "coverage_with_bridged": round(
            _num("with_bridged_pct", "coverage"), 4
        ),
        "span_counts": span_counts,
        "span_reasons": reasons[:MAX_IMPORT_SPAN_REASONS],
        "summary": str(_field(report, "summary"))[:300],
    }


@dataclass
class CheckVerdict:
    """One second opinion. ``verdict`` is one of: agree, flag,
    unavailable, not_set_up, off, capped."""

    step: str
    verdict: str
    concerns: list[str] = field(default_factory=list)
    checked_at: str = ""

    def plain(self) -> str:
        """The one-line status the shell shows."""
        label = STEP_LABELS.get(self.step, self.step.upper())
        if self.verdict == "agree":
            return f"MUSE CHECK — {label}: AGREES WITH THE LOCAL RESULT"
        if self.verdict == "flag":
            first = self.concerns[0] if self.concerns else "SEE THE PROJECT RECORD"
            return f"MUSE CHECK — {label}: FLAGGED — {first}"
        if self.verdict == "unavailable":
            return "MUSE CHECK: NOT AVAILABLE — THE LOCAL RESULT STANDS"
        if self.verdict == "not_set_up":
            return "MUSE CHECK: NOT SET UP — THE LOCAL RESULT STANDS"
        if self.verdict == "off":
            return "MUSE CHECK: OFF — THE LOCAL RESULT STANDS"
        if self.verdict == "capped":
            return "MUSE CHECK: DAILY CAP REACHED — THE LOCAL RESULT STANDS"
        return "MUSE CHECK: THE LOCAL RESULT STANDS"

    def to_dict(self) -> dict:
        return {
            "step": self.step,
            "verdict": self.verdict,
            "concerns": list(self.concerns),
            "checked_at": self.checked_at,
        }


class CheckerClient:
    """One POST to the owner's Worker per check. Never raises:
    every failure is the ``unavailable`` verdict.

    ``token_provider`` is an optional callable returning the
    current Firebase ID token (or None when signed out). It is
    called fresh on EVERY request -- tokens expire, so nothing
    is cached at construction -- and the token value is never
    logged. Without a token the request goes out unauthenticated
    and the Worker answers 401, which is the same ``unavailable``
    verdict as any other failure."""

    def __init__(
        self,
        url: str,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        opener: Optional[Callable] = None,
        token_provider: Optional[Callable[[], Optional[str]]] = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.timeout_s = timeout_s
        self._opener = opener or urllib.request.urlopen
        self._token_provider = token_provider

    def _auth_headers(self) -> dict:
        """The Authorization header for this request, or nothing.
        A provider that fails or returns nothing yields no
        header -- never a raise, never a logged token."""
        if self._token_provider is None:
            return {}
        try:
            token = self._token_provider()
        except Exception:
            return {}
        if not isinstance(token, str) or not token.strip():
            return {}
        return {"Authorization": f"Bearer {token.strip()}"}

    def check(self, step: str, summary: dict) -> CheckVerdict:
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        payload = json.dumps({"step": step, "summary": summary}).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": WORKER_USER_AGENT,
        }
        headers.update(self._auth_headers())
        request = urllib.request.Request(
            f"{self.url}/check",
            data=payload,
            headers=headers,
            method="POST",
        )
        try:
            with self._opener(request, timeout=self.timeout_s) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except Exception:  # offline, timeout, bad reply -- all the same
            return CheckVerdict(step, "unavailable", [], stamp)
        if not isinstance(body, dict):
            return CheckVerdict(step, "unavailable", [], stamp)
        verdict = body.get("verdict")
        if verdict not in ("agree", "flag"):
            return CheckVerdict(step, "unavailable", [], stamp)
        concerns = body.get("concerns") or []
        if not isinstance(concerns, list):
            concerns = []
        concerns = [str(c) for c in concerns if str(c).strip()]
        if verdict == "flag" and not concerns:
            concerns = ["The checker raised a concern without details."]
        return CheckVerdict(step, verdict, concerns, stamp)


class CheckerService:
    """Enablement + the daily cap + the call counter, persisted in
    one small JSON state file beside the projects folder."""

    def __init__(
        self,
        state_path: str | Path,
        client: CheckerClient | None = None,
        daily_cap: int = DEFAULT_DAILY_CAP,
        today: Optional[Callable[[], str]] = None,
    ) -> None:
        self.state_path = Path(state_path)
        self.client = client
        self.daily_cap = daily_cap
        self._today = today or (lambda: date.today().isoformat())
        self._state = self._load()

    # -- state -----------------------------------------------------------

    def _load(self) -> dict:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("state is not an object")
        except (OSError, ValueError):
            data = {}
        if data.get("date") != self._today():
            data = {"date": self._today(), "count": 0,
                    "enabled": data.get("enabled", True)}
        data.setdefault("count", 0)
        data.setdefault("enabled", True)
        return data

    def _save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps(self._state), encoding="utf-8"
            )
        except OSError:
            pass  # the checker must never break the app over its own file

    @property
    def enabled(self) -> bool:
        return bool(self._state.get("enabled", True))

    def set_enabled(self, on: bool) -> None:
        self._state["enabled"] = bool(on)
        self._save()

    @property
    def calls_today(self) -> int:
        if self._state.get("date") != self._today():
            self._state = {"date": self._today(), "count": 0,
                           "enabled": self.enabled}
        return int(self._state.get("count", 0))

    @property
    def configured(self) -> bool:
        return self.client is not None

    # -- the check ---------------------------------------------------------

    def check(self, step: str, summary: dict) -> CheckVerdict:
        """Run one double-check under the toggle and the cap. Only
        a completed call (agree or flag) counts against the cap."""
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        if not self.enabled:
            return CheckVerdict(step, "off", [], stamp)
        if self.client is None:
            return CheckVerdict(step, "not_set_up", [], stamp)
        if self.calls_today >= self.daily_cap:
            return CheckVerdict(step, "capped", [], stamp)
        verdict = self.client.check(step, summary)
        if verdict.verdict in ("agree", "flag"):
            self.record_completed_call()
        return verdict

    def record_completed_call(self) -> None:
        """Count one completed Worker call against the shared daily
        cap. Used by :meth:`check` for agree/flag verdicts, and by
        the fallback-visuals service (``fallback_visuals``) for a
        completed fallback fetch, so every Muse call the app makes
        draws from the same cap and the same counter. Callers gate
        on :attr:`enabled`, :attr:`configured` and
        :attr:`calls_today` first; this only records."""
        self._state["count"] = self.calls_today + 1
        self._state["date"] = self._today()
        self._save()
