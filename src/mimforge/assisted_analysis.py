"""Claude-assisted video analysis (Prince's order, 2026-12-03).

When LOCAL perception cannot understand a video -- the performer
or the demonstrated action could not be followed well enough by
the on-computer trackers -- the app may OFFER the teacher a second,
assisted look: Muse identifies the performer and the action from
SAMPLED frames and returns strict JSON, which this module
validates entry by entry and turns into assisted track points.

Binding rules, mirroring the Muse double-checker
(:mod:`mimforge.checker`):

- The LOCAL result is always the official, measured result.
  Assisted points are a separate track, labelled with the
  provenance string :data:`PROVENANCE` and ``source``
  :data:`ASSISTED_SOURCE` everywhere they appear, and assisted
  coverage is computed and reported SEPARATELY -- never blended
  into the local measured figure (see
  :func:`combined_coverage_report`).
- This module NEVER sends anything on its own. The only sending
  entry point is :func:`request_assisted_analysis`, designed to be
  called from the future UI button "ASK CLAUDE TO ANALYSE THIS
  VIDEO". Sending frames off-computer requires the user's
  explicit tap on that button; the offer predicate
  (:func:`should_offer_assisted_analysis`) only decides whether
  the button may be SHOWN, it never calls out.
- Unconfigured endpoint, offline, timeout, error: each
  is a distinct honest status on the returned
  :class:`AssistedResult` -- never a fabricated result, never an
  exception escaping into the caller.

HONEST LIMITS (read before trusting an assisted track):

- Muse sees SAMPLED frames, not the full video. Anything that
  happens between samples is invisible to it, and the assisted
  coverage figures are coverage OF THE SAMPLED FRAMES ONLY.
- An object invisible in the sampled frames -- for example one
  camouflaged against the background behind it -- yields a partial
  assisted track: the frames where it was not identified are
  present-and-accounted ``present: False`` frames / failed spans,
  and the figures say so. A partial assisted track is the honest
  outcome, not an error.
- Assisted positions are Muse's reading of still frames. They
  are NOT measurements in the local trackers' sense and must
  never be presented as measured.

Transport contract (the Worker is Prince's to deploy later):

- Endpoint: the owner's Worker, configured exactly as the
  checker configures it -- the ``MIMFORGE_WORKER_URL``
  environment variable (see ``checker`` and the shell's
  ``_init_checker``). The API key lives only as a Worker secret.
- POST ``{worker_url}/assisted-analysis`` with a JSON body::

      {
        "duration_s": float,
        "fps": float,
        "sample_interval_s": float,
        "vocabulary": [str, ...],          # ACTION_VOCABULARY
        "frames": [
          {"t": float, "jpeg_b64": str},   # one sampled frame
          ...
        ]
      }

  Frames are JPEG images encoded with OpenCV at
  :data:`JPEG_QUALITY`, base64-encoded, sampled at a fixed stride
  (see :func:`sample_frames`).
- The Worker replies with the strict JSON schema documented on
  :func:`validate_assisted_payload`. Anything outside that schema
  is dropped and counted by the validator -- a misbehaving Worker
  can waste a call, never corrupt a track.
- Timeout reuses the checker's machinery value
  :data:`mimforge.checker.DEFAULT_TIMEOUT_S` (5 s), persisted
  with the same state-file shape the checker uses. The timeout
  is the one exception: :data:`DEFAULT_ASSISTED_TIMEOUT_S`
  (120 s) covers the Worker's own budget -- 45 s per provider
  attempt, with up to three attempts (see
  :data:`MAX_WORKER_ATTEMPTS`) -- so a real call is never cut
  off mid-flight by the client. The per-day call count is
  usage display only: there is no cap (Prince, 2026-12-11).
- Retries (2026-12-11 sweep fix): a station failure is retried
  up to :data:`MAX_WORKER_ATTEMPTS` attempts with exponential
  backoff, but ONLY for retryable failures -- a 5xx status, a
  timeout, or a network/transport failure. A 4xx status (auth,
  validation) is never retried: retrying it would burn calls
  on a failure the station has already decided. After the
  attempts are exhausted the result is the honest
  ``unavailable`` status carrying the attempt count -- never a
  silent loss, never fake content, never a service failure
  mislabelled "unreadable". A green health check does not prove
  the station answers: the sweep lost 8 videos to stations
  that failed the call and the one permitted retry while health
  stayed green.
- Transcript recovery (2026-12-11 sweep fix): readings and
  hazards the video STATES in plain words are recovered
  LOCALLY from the narration transcript (and any on-screen
  text the analysis already carries) by
  :mod:`mimforge.transcript_recovery` -- see
  :func:`attach_transcript_recovery`. The recovered items ride
  on the result as ``recovered_readings`` /
  ``recovered_hazards`` (each item carrying its source span);
  they are stated numbers and named hazards for the teacher to
  confirm, never measurements, and they are attached whatever
  the Worker did -- even when the station was unavailable.
"""

from __future__ import annotations

import base64
import http.client
import json
import math
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable, Optional

from .checker import WORKER_USER_AGENT
from .models import MotionPrimitiveType
from .transcript_recovery import recover_transcript_values
from .visuals import robot_action_for_primitive

__all__ = [
    "ACTION_VOCABULARY",
    "ASSISTED_SOURCE",
    "AssistedClient",
    "AssistedEntry",
    "AssistedResult",
    "AssistedService",
    "COVERAGE_HONESTY_THRESHOLD",
    "DEFAULT_ASSISTED_TIMEOUT_S",
    "JPEG_QUALITY",
    "MAX_FRAME_SIDE_PX",
    "MAX_SAMPLED_FRAMES",
    "MAX_WORKER_ATTEMPTS",
    "OfferDecision",
    "PROVENANCE",
    "PRIMITIVE_TO_ROBOT_ACTION",
    "RETRY_BACKOFF_S",
    "SAMPLE_INTERVAL_S",
    "SampledFrame",
    "attach_transcript_recovery",
    "build_assisted_client",
    "combined_coverage_report",
    "is_retryable_worker_error",
    "normalise_provenance",
    "plan_sample_times",
    "request_assisted_analysis",
    "sample_frames",
    "should_offer_assisted_analysis",
    "validate_assisted_payload",
    "worker_url_from_env",
]

#: Provenance carried by every assisted track and report.
PROVENANCE = "ASSISTED ANALYSIS"
#: ``source`` value on every assisted track.
ASSISTED_SOURCE = "claude-assisted"

#: The provenance string older saved projects carry. It names the
#: service, so it must never reach a working screen again; see
#: :func:`normalise_provenance`.
_LEGACY_PROVENANCE = "CLAUDE-ASSISTED ANALYSIS"


def normalise_provenance(value: str) -> str:
    """Map a stored provenance value to the neutral wording.

    New records already carry :data:`PROVENANCE` ("ASSISTED
    ANALYSIS"). Older saved projects carry "CLAUDE-ASSISTED
    ANALYSIS": that string is returned as "ASSISTED ANALYSIS"
    so it never displays. Anything else passes through
    unchanged, and no saved file is rewritten here -- a
    load-then-save round trip picks the neutral value up
    naturally wherever the loader stores the normalised one.
    """
    if value == _LEGACY_PROVENANCE:
        return PROVENANCE
    return value

#: The honesty threshold for offering assisted analysis: the import
#: path's own plain-words coverage reporting already treats a
#: measured coverage below 98% as below target -- see
#: ``structuring.build_draft`` ("tracked-object coverage ... is
#: below the 98% target"), which the import flow feeds with the
#: track's measured coverage. Below this figure on EITHER local
#: track, the local result is honestly incomplete and the assisted
#: look may be offered.
COVERAGE_HONESTY_THRESHOLD = 0.98

#: Fixed sampling stride for assisted analysis, in seconds.
SAMPLE_INTERVAL_S = 1.0
#: Hard bound on frames sent in one analysis, however long the clip.
MAX_SAMPLED_FRAMES = 60
#: JPEG quality for sampled frames on the wire.
JPEG_QUALITY = 80
#: Longest side (pixels) a sampled frame is downscaled to before
#: encoding. The model reads sampled frames to identify apparatus
#: and actions; it gains nothing from 1080p/4K pixels, while the
#: payload cost is real: 60 native-resolution frames can exceed
#: the Worker's 20 MB body limit (a decided 413 the retry rule
#: correctly refuses to retry) and the long upload + long
#: provider wait is exactly where live connections dropped
#: (2026-12-12 re-run). 768 px keeps apparatus and on-screen
#: numbers legible at a fraction of the bytes.
MAX_FRAME_SIDE_PX = 768

#: The Worker route for assisted analysis (the checker's is /check).
ASSISTED_ROUTE = "/assisted-analysis"

#: Default client timeout for assisted analysis, in seconds: the
#: Worker allows 45 s per provider attempt, with up to three
#: attempts (see :data:`MAX_WORKER_ATTEMPTS`); each client-side
#: attempt gets the full timeout, so 120 s never cuts a real
#: call off mid-flight. The checker's 5 s default would cut a
#: real call off mid-flight.
DEFAULT_ASSISTED_TIMEOUT_S = 120.0

#: How many times a Worker call is attempted before the honest
#: ``unavailable`` status is returned (2026-12-11 sweep fix:
#: the old one-retry policy lost 8 videos to stations that
#: failed the call and the retry while health stayed green).
#: A green health check does not prove the station answers.
MAX_WORKER_ATTEMPTS = 3

#: Seconds slept between Worker attempts: ~1 s before attempt
#: 2, ~2 s before attempt 3 (exponential backoff, bounded).
#: Only retryable failures sleep and retry (see
#: :func:`is_retryable_worker_error`).
RETRY_BACKOFF_S: tuple[float, ...] = (1.0, 2.0)


def is_retryable_worker_error(exc: BaseException) -> bool:
    """True when a Worker call failure is worth another
    attempt: a 5xx HTTP status, a timeout, or a network /
    transport failure (``URLError`` / ``OSError``). A 4xx
    status -- auth, validation, not found -- is NOT retryable:
    the station has already decided, and retrying it only
    burns calls. A non-HTTP exception that is not a timeout
    or transport failure (a bad reply body, a programming
    error) is not retryable either.

    Two transient classes the live re-run (2026-12-12) proved
    were misclassified as decided failures, so 21 of 22
    correction-loop failures never retried:

    - HTTP 408 (request timeout) and 429 (rate limited) are
      transient by definition -- the edge or the provider is
      asking the caller to come back, not refusing the
      request. Other 4xx statuses stay non-retryable.
    - ``http.client`` transport failures (``IncompleteRead``,
      ``BadStatusLine`` -- the connection dropped or garbled
      mid-response during the Worker's long provider wait)
      are ``HTTPException``\\ s, not ``OSError``\\ s, so the
      old check let them fall through as non-retryable. A
      dropped connection is exactly what a retry is for."""
    if isinstance(exc, urllib.error.HTTPError):
        return (
            exc.code is None
            or exc.code >= 500
            or exc.code in (408, 429)
        )
    if isinstance(exc, urllib.error.URLError):
        return True
    if isinstance(exc, http.client.HTTPException):
        return True
    return isinstance(exc, (TimeoutError, OSError))

# ------------------------------------------------------------- vocabulary
#
# The controlled action vocabulary Muse may answer with. It is
# BUILT from the app's existing motion primitives --
# ``models.MotionPrimitiveType`` (the structuring primitive set) --
# so an assisted label always names a primitive the app already
# understands. Each primitive's robot-teacher action comes from
# ``visuals.robot_action_for_primitive`` (primitives it has no
# gesture for -- heat, mix -- map to its honest default, "watch").
# No free-form label is ever accepted: validation drops any entry
# whose action is not in this vocabulary.

ACTION_VOCABULARY: tuple[str, ...] = tuple(
    primitive.value for primitive in MotionPrimitiveType
)

PRIMITIVE_TO_ROBOT_ACTION: dict[str, str] = {
    name: robot_action_for_primitive(name) for name in ACTION_VOCABULARY
}

_VOCABULARY_SET = frozenset(ACTION_VOCABULARY)


# ------------------------------------------------------------- offer model


@dataclass
class OfferDecision:
    """Whether assisted analysis may be OFFERED for one video.

    ``offered`` is only ever an offer: showing the "ASK CLAUDE TO
    ANALYSE THIS VIDEO" button. Nothing is sent until the user
    taps it and :func:`request_assisted_analysis` is called.
    """

    offered: bool
    reasons: list[str] = field(default_factory=list)
    threshold: float = COVERAGE_HONESTY_THRESHOLD
    performer_coverage: Optional[float] = None
    action_coverage: Optional[float] = None
    separation_failed: bool = False


def _measured_coverage_of(track) -> Optional[float]:
    """The measured coverage of a local track, in whatever shape
    the caller holds it: a serialised track dict (``coverage_measured``
    / nested ``coverage_report``), a coverage-report dict
    (``measured_pct``), a :class:`~mimforge.perception.TrackResult`
    (``measured_coverage``), or a bare number. None when the track
    carries no usable figure (bool and non-finite values rejected)."""
    if track is None:
        return None
    if isinstance(track, bool):
        return None
    if isinstance(track, (int, float)):
        value = float(track)
        return value if math.isfinite(value) else None
    if isinstance(track, dict):
        nested = track.get("coverage_report")
        if isinstance(nested, dict):
            found = _measured_coverage_of(nested)
            if found is not None:
                return found
        for key in ("coverage_measured", "measured_pct", "measured_coverage"):
            if key in track:
                found = _measured_coverage_of(track[key])
                if found is not None:
                    return found
        return None
    value = getattr(track, "measured_coverage", None)
    if value is None:
        value = getattr(track, "measured_pct", None)
    return _measured_coverage_of(value)


def _has_failed_span(track) -> bool:
    """True when a track (dict or object) carries a failed span."""
    if track is None:
        return False
    if isinstance(track, dict):
        nested = track.get("coverage_report")
        if isinstance(nested, dict) and _has_failed_span(nested):
            return True
        spans = track.get("spans") or []
    else:
        spans = getattr(track, "spans", None) or []
    for span in spans:
        if isinstance(span, dict):
            kind = span.get("kind", span.get("status", ""))
        else:
            kind = getattr(span, "kind", getattr(span, "status", ""))
        if str(kind) == "failed":
            return True
    return False


def should_offer_assisted_analysis(
    performer_track=None,
    action_track=None,
    *,
    performer_coverage: Optional[float] = None,
    action_coverage: Optional[float] = None,
    separation_failed: bool = False,
    threshold: float = COVERAGE_HONESTY_THRESHOLD,
) -> OfferDecision:
    """Decide whether assisted analysis may be OFFERED.

    The offer fires when local perception honestly fell short:

    - either track's MEASURED coverage is below ``threshold``
      (default :data:`COVERAGE_HONESTY_THRESHOLD`, the import
      path's 98% honesty target), or
    - performer/action SEPARATION failed (the two local tracks
      could not be told apart -- ``separation_failed``), or
    - either track carries a failed span (a part of the recording
      the local tracker names as not followed).

    A track whose coverage cannot be read at all counts as fallen
    short -- missing evidence is not health. Healthy local tracks
    (both measured coverages at or above the threshold, no failed
    spans, separation intact) are NOT offered assistance: the
    local result stands on its own and no frames leave the
    computer. Coverages may be given directly or read from the
    tracks (serialised dicts, coverage reports, or TrackResults).
    """
    if performer_coverage is None:
        performer_coverage = _measured_coverage_of(performer_track)
    if action_coverage is None:
        action_coverage = _measured_coverage_of(action_track)

    reasons: list[str] = []
    if separation_failed:
        reasons.append(
            "performer and action could not be separated locally"
        )
    for label, coverage, track in (
        ("performer", performer_coverage, performer_track),
        ("action", action_coverage, action_track),
    ):
        if coverage is None:
            if track is not None:
                reasons.append(f"no measured {label} coverage was recorded")
        elif coverage < threshold:
            reasons.append(
                f"{label} measured coverage {coverage:.0%} is below "
                f"the {threshold:.0%} honesty threshold"
            )
        if _has_failed_span(track):
            reasons.append(f"the {label} track has a part that could not be followed")
    return OfferDecision(
        offered=bool(reasons),
        reasons=reasons,
        threshold=float(threshold),
        performer_coverage=performer_coverage,
        action_coverage=action_coverage,
        separation_failed=bool(separation_failed),
    )


# ------------------------------------------------------------- sampling


@dataclass(frozen=True)
class SampledFrame:
    """One frame sampled for transport: its timestamp and the
    base64-encoded JPEG bytes (the wire contract's frame shape)."""

    t: float
    jpeg_b64: str
    width: int = 0
    height: int = 0

    def to_wire(self) -> dict:
        return {"t": round(float(self.t), 3), "jpeg_b64": self.jpeg_b64}


def plan_sample_times(
    duration_s: float,
    interval_s: float = SAMPLE_INTERVAL_S,
    max_frames: int = MAX_SAMPLED_FRAMES,
) -> list[float]:
    """The timestamps sampled from a clip of ``duration_s``: every
    ``interval_s`` from 0, at most ``max_frames`` of them. When the
    cap binds, the stride widens so the samples still span the
    whole clip rather than only its opening."""
    if duration_s <= 0 or interval_s <= 0 or max_frames < 1:
        return []
    count = int(duration_s / interval_s) + 1
    if count <= max_frames:
        return [round(i * interval_s, 3) for i in range(count)]
    stride = duration_s / max(1, max_frames - 1)
    return [round(i * stride, 3) for i in range(max_frames)]


def _downscale_frame(cv2, frame):
    """``frame`` shrunk so its longest side is at most
    :data:`MAX_FRAME_SIDE_PX` (aspect kept, never enlarged).
    The recorded width/height are the encoded frame's own, so
    a downscaled frame never claims pixels it does not carry."""
    height, width = int(frame.shape[0]), int(frame.shape[1])
    longest = max(width, height)
    if longest <= MAX_FRAME_SIDE_PX or longest == 0:
        return frame
    scale = MAX_FRAME_SIDE_PX / longest
    return cv2.resize(
        frame,
        (max(1, round(width * scale)), max(1, round(height * scale))),
        interpolation=cv2.INTER_AREA,
    )


def sample_frames(
    path: str | Path,
    interval_s: float = SAMPLE_INTERVAL_S,
    max_frames: int = MAX_SAMPLED_FRAMES,
) -> list[SampledFrame]:
    """Sample frames from a video at a fixed stride, JPEG-encoded
    for transport.

    Frame extraction reuses the app's existing path --
    :func:`mimforge.perception.iter_frames` (OpenCV over the
    bundled ffmpeg toolchain resolved by :mod:`mimforge.resources`)
    and :func:`mimforge.perception.probe_video` for the timing --
    never a second, improvised reader.
    """
    import cv2  # local: the same optional engine perception requires

    from .perception import iter_frames, probe_video

    info = probe_video(path)
    fps = info.fps or 30.0
    times = plan_sample_times(info.duration_s, interval_s, max_frames)
    if not times:
        return []
    wanted = {int(round(t * fps)): t for t in times}
    stride = max(1, min(wanted))
    sampled: list[SampledFrame] = []
    for index, _t, frame in iter_frames(path, stride=stride):
        if index not in wanted:
            continue
        frame = _downscale_frame(cv2, frame)
        ok, encoded = cv2.imencode(
            ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY]
        )
        if not ok:
            continue
        sampled.append(
            SampledFrame(
                t=wanted[index],
                jpeg_b64=base64.b64encode(encoded.tobytes()).decode("ascii"),
                width=int(frame.shape[1]),
                height=int(frame.shape[0]),
            )
        )
        if len(sampled) >= len(times):
            break
    return sampled


# ------------------------------------------------------------- validation
#
# The strict response schema, validated in the spirit of
# ``allowlist.py``: every rule is syntactic and total -- an entry
# either satisfies the whole schema or is dropped and counted.
#
# Response shape::
#
#     {
#       "duration_s": float,                # optional echo
#       "entries": [
#         {
#           "t": float,                     # seconds, 0..duration,
#                                           # strictly increasing
#           "performer": {"bbox": [x, y, w, h],
#                          "facing": -1|0|1} | null,
#           "action_object": {"bbox": [x, y, w, h]} | null,
#           "action": <ACTION_VOCABULARY label> | null
#         }, ...
#       ]
#     }
#
# bbox components are normalised: x, y in [0, 1]; w, h in (0, 1];
# x + w and y + h at most 1 (within a small float tolerance).
# ``performer: null`` means the performer is not visible in that
# sampled frame -- a VALID entry (it becomes a present: False
# frame). ``action_object`` and ``action`` travel together: one
# without the other is invalid. A non-null ``action`` outside the
# controlled vocabulary is invalid. Booleans are never numbers.


@dataclass(frozen=True)
class AssistedEntry:
    """One validated response entry, ready for track conversion."""

    t: float
    performer_bbox: Optional[tuple[float, float, float, float]]
    facing: int = 0
    action_bbox: Optional[tuple[float, float, float, float]] = None
    action: Optional[str] = None


_BBOX_TOLERANCE = 1e-6
_TIME_TOLERANCE_S = 0.05


def _is_number(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _valid_bbox(value) -> Optional[tuple[float, float, float, float]]:
    """A normalised [x, y, w, h] bbox, or None when invalid."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    if not all(_is_number(component) for component in value):
        return None
    x, y, w, h = (float(component) for component in value)
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        return None
    if not (0.0 < w <= 1.0 and 0.0 < h <= 1.0):
        return None
    if x + w > 1.0 + _BBOX_TOLERANCE or y + h > 1.0 + _BBOX_TOLERANCE:
        return None
    return (x, y, w, h)


def _validate_entry(
    raw, duration_s: float, last_t: Optional[float]
) -> Optional[AssistedEntry]:
    """One entry against the schema, or None (the caller counts
    the drop). ``last_t`` is the previous ACCEPTED entry's time:
    timestamps must strictly increase across accepted entries."""
    if not isinstance(raw, dict):
        return None
    t_raw = raw.get("t")
    if not _is_number(t_raw):
        return None
    t = float(t_raw)
    if t < 0.0 or t > duration_s + _TIME_TOLERANCE_S:
        return None
    if last_t is not None and t <= last_t:
        return None  # non-monotonic: dropped, never reordered silently

    performer_raw = raw.get("performer")
    performer_bbox: Optional[tuple[float, float, float, float]] = None
    facing = 0
    if performer_raw is not None:
        if not isinstance(performer_raw, dict):
            return None
        performer_bbox = _valid_bbox(performer_raw.get("bbox"))
        if performer_bbox is None:
            return None
        facing_raw = performer_raw.get("facing", 0)
        if (
            not isinstance(facing_raw, int)
            or isinstance(facing_raw, bool)
            or facing_raw not in (-1, 0, 1)
        ):
            return None
        facing = int(facing_raw)

    action_raw = raw.get("action")
    object_raw = raw.get("action_object")
    action_bbox: Optional[tuple[float, float, float, float]] = None
    action: Optional[str] = None
    if (action_raw is None) != (object_raw is None):
        return None  # a label with no object, or an object with no label
    if action_raw is not None:
        if not isinstance(action_raw, str):
            return None
        action = action_raw.strip().lower()
        if action not in _VOCABULARY_SET:
            return None  # free-form labels are never accepted
        if not isinstance(object_raw, dict):
            return None
        action_bbox = _valid_bbox(object_raw.get("bbox"))
        if action_bbox is None:
            return None
    return AssistedEntry(
        t=t,
        performer_bbox=performer_bbox,
        facing=facing,
        action_bbox=action_bbox,
        action=action,
    )


def validate_assisted_payload(
    payload, duration_s: float
) -> tuple[list[AssistedEntry], int, int]:
    """Validate a whole Worker reply against the strict schema.

    Returns ``(valid_entries, dropped_count, total_entries)``.
    A payload that is not an object with an ``entries`` list
    yields no valid entries and counts every claimed entry (or
    the payload itself, when it claims none) as dropped -- the
    caller turns an all-dropped reply into the honest
    ``invalid_response`` status rather than an empty track.
    """
    if not isinstance(payload, dict):
        return [], 1, 1
    entries_raw = payload.get("entries")
    if not isinstance(entries_raw, list):
        return [], 1, 1
    valid: list[AssistedEntry] = []
    dropped = 0
    last_t: Optional[float] = None
    for raw in entries_raw:
        entry = _validate_entry(raw, duration_s, last_t)
        if entry is None:
            dropped += 1
            continue
        valid.append(entry)
        last_t = entry.t
    return valid, dropped, len(entries_raw)


# ------------------------------------------------------------- conversion


def _centre(bbox: tuple[float, float, float, float]) -> tuple[float, float]:
    x, y, w, h = bbox
    return x + w / 2.0, y + h / 2.0


def entries_to_performer_track(
    entries: list[AssistedEntry], fps: float
) -> dict:
    """Validated entries as a performer track in the SAME
    serialised shape as the local performer track (``source``,
    ``fps``, per-frame ``i``/``t``/``present``/``cx``/``cy``/``w``/
    ``h``/``facing``, ``coverage``, ``spans``) -- with provenance
    marked: ``source`` is :data:`ASSISTED_SOURCE` and the record
    carries :data:`PROVENANCE`.

    ``coverage`` is the fraction of the VALID SAMPLED entries in
    which the performer was identified -- sampled coverage only
    (see the module's honest limits). Spans partition the sampled
    frames: runs of identified frames are ``tracked``; runs of
    not-visible frames are ``failed`` with a plain reason.
    """
    frames: list[dict] = []
    for entry in entries:
        index = int(round(entry.t * fps)) if fps > 0 else 0
        if entry.performer_bbox is None:
            frames.append(
                {
                    "i": index,
                    "t": round(entry.t, 3),
                    "present": False,
                    "cx": 0.0,
                    "cy": 0.0,
                    "w": 0.0,
                    "h": 0.0,
                    "facing": 0,
                }
            )
        else:
            cx, cy = _centre(entry.performer_bbox)
            _x, _y, w, h = entry.performer_bbox
            frames.append(
                {
                    "i": index,
                    "t": round(entry.t, 3),
                    "present": True,
                    "cx": round(cx, 4),
                    "cy": round(cy, 4),
                    "w": round(w, 4),
                    "h": round(h, 4),
                    "facing": int(entry.facing),
                }
            )
    present = sum(1 for frame in frames if frame["present"])
    coverage = present / len(frames) if frames else 0.0

    spans: list[dict] = []
    run_start: Optional[int] = None
    run_present: Optional[bool] = None
    for position, frame in enumerate(frames):
        if run_present is None or frame["present"] != run_present:
            if run_start is not None:
                spans.append(
                    _performer_span(frames, run_start, position - 1, bool(run_present))
                )
            run_start, run_present = position, frame["present"]
    if run_start is not None:
        spans.append(
            _performer_span(frames, run_start, len(frames) - 1, bool(run_present))
        )
    return {
        "source": ASSISTED_SOURCE,
        "provenance": PROVENANCE,
        "fps": float(fps),
        "frames": frames,
        "coverage": float(coverage),
        "spans": spans,
    }


def _performer_span(
    frames: list[dict], start_pos: int, end_pos: int, present: bool
) -> dict:
    return {
        "start_i": int(frames[start_pos]["i"]),
        "end_i": int(frames[end_pos]["i"]),
        "status": "tracked" if present else "failed",
        "reason": (
            ""
            if present
            else "the performer was not visible in the sampled frames here"
        ),
    }


def entries_to_action_track(
    entries: list[AssistedEntry], fps: float
) -> dict:
    """Validated entries as an assisted ACTION track, in the
    action track's serialised point shape (parallel ``times_s`` /
    point arrays plus coverage and spans, mirroring
    ``perception.serialise_track``) -- except coordinates stay
    NORMALISED (0..1), as Muse reported them; no pixel size is
    invented for them. Each point carries its controlled
    ``action`` label (a motion primitive) and the robot action it
    maps to via :data:`PRIMITIVE_TO_ROBOT_ACTION`.

    Only entries where Muse identified an action object appear
    as points; the spans account for the rest, so a partial
    assisted action track is visible as partial.
    """
    points: list[dict] = []
    for entry in entries:
        if entry.action_bbox is None or entry.action is None:
            continue
        cx, cy = _centre(entry.action_bbox)
        _x, _y, w, h = entry.action_bbox
        points.append(
            {
                "t": round(entry.t, 3),
                "cx": round(cx, 4),
                "cy": round(cy, 4),
                "w": round(w, 4),
                "h": round(h, 4),
                "action": entry.action,
                "primitive": entry.action,
                "robot_action": PRIMITIVE_TO_ROBOT_ACTION[entry.action],
            }
        )
    coverage = len(points) / len(entries) if entries else 0.0
    spans: list[dict] = []
    run_start: Optional[int] = None
    run_has: Optional[bool] = None
    for position, entry in enumerate(entries):
        has = entry.action_bbox is not None
        if run_has is None or has != run_has:
            if run_start is not None:
                spans.append(
                    _action_span(entries, run_start, position - 1, bool(run_has), fps)
                )
            run_start, run_has = position, has
    if run_start is not None:
        spans.append(
            _action_span(entries, run_start, len(entries) - 1, bool(run_has), fps)
        )
    return {
        "source": ASSISTED_SOURCE,
        "provenance": PROVENANCE,
        "fps": float(fps),
        "times_s": [point["t"] for point in points],
        "xs": [point["cx"] for point in points],
        "ys": [point["cy"] for point in points],
        "points": points,
        "coverage": float(coverage),
        "spans": spans,
    }


def _action_span(
    entries: list[AssistedEntry],
    start_pos: int,
    end_pos: int,
    has_action: bool,
    fps: float,
) -> dict:
    return {
        "start_i": int(round(entries[start_pos].t * fps)) if fps > 0 else start_pos,
        "end_i": int(round(entries[end_pos].t * fps)) if fps > 0 else end_pos,
        "status": "tracked" if has_action else "failed",
        "reason": (
            ""
            if has_action
            else "no action object was identified in the sampled frames here"
        ),
    }


# ------------------------------------------------------------- result


@dataclass
class AssistedResult:
    """The outcome of one assisted-analysis request.

    ``status`` is one of: ``ok`` (valid assisted tracks returned),
    ``not_set_up`` (no Worker endpoint configured -- nothing was
    sent), ``off`` (the checker toggle is off), ``unavailable``
    (offline / timeout / transport or Worker error), ``no_frames``
    (no frames could be sampled -- nothing was sent),
    ``invalid_response`` (a reply arrived but no entry survived
    validation). The local result is official in every case.
    ``attempts`` is how many Worker attempts the call made (1
    for a first-try success or a non-retryable failure, up to
    :data:`MAX_WORKER_ATTEMPTS` for an exhausted retryable
    failure). ``recovered_readings`` / ``recovered_hazards``
    are the locally recovered transcript items (see
    :func:`attach_transcript_recovery`): stated numbers and
    named hazards, each carrying its source span -- attached
    whatever the Worker did, even on ``unavailable``.
    """

    status: str
    performer_track: Optional[dict] = None
    action_track: Optional[dict] = None
    dropped_count: int = 0
    valid_count: int = 0
    total_entries: int = 0
    sampled_frames: int = 0
    provenance: str = PROVENANCE
    checked_at: str = ""
    attempts: int = 0
    recovered_readings: tuple = ()
    recovered_hazards: tuple = ()

    def plain(self) -> str:
        """The one-line status, in the checker's plain style."""
        # Display-only normalisation: an instance rehydrated
        # from an older saved project may still carry the legacy
        # provenance string; it must never reach the screen.
        provenance = normalise_provenance(self.provenance)
        if self.status == "ok":
            return (
                f"{provenance}: COMPLETE — {self.valid_count} SAMPLED "
                "MOMENTS IDENTIFIED; THE LOCAL RESULT STANDS AS THE "
                "MEASURED RECORD"
            )
        if self.status == "not_set_up":
            return (
                f"{provenance}: NOT SET UP — THE LOCAL RESULT STANDS"
            )
        if self.status == "off":
            return f"{provenance}: OFF — THE LOCAL RESULT STANDS"
        if self.status == "no_frames":
            return (
                f"{provenance}: NO FRAMES COULD BE SAMPLED — "
                "THE LOCAL RESULT STANDS"
            )
        if self.status == "invalid_response":
            return (
                f"{provenance}: THE REPLY COULD NOT BE USED — "
                "THE LOCAL RESULT STANDS"
            )
        if self.status == "unavailable":
            attempts = (
                f" AFTER {self.attempts} "
                f"{'ATTEMPT' if self.attempts == 1 else 'ATTEMPTS'}"
                if self.attempts
                else ""
            )
            return (
                f"{provenance}: NOT AVAILABLE{attempts} — "
                "THE LOCAL RESULT STANDS"
            )
        return f"{provenance}: NOT AVAILABLE — THE LOCAL RESULT STANDS"

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "provenance": self.provenance,
            "performer_track": self.performer_track,
            "action_track": self.action_track,
            "dropped_count": self.dropped_count,
            "valid_count": self.valid_count,
            "total_entries": self.total_entries,
            "sampled_frames": self.sampled_frames,
            "checked_at": self.checked_at,
            "attempts": self.attempts,
            "recovered_readings": [dict(item) for item in self.recovered_readings],
            "recovered_hazards": [dict(item) for item in self.recovered_hazards],
        }


def attach_transcript_recovery(
    result,
    transcript: str = "",
    extra_texts=None,
    recovered: Optional[dict] = None,
):
    """Attach locally recovered transcript readings/hazards to
    a result.

    ``result`` is an :class:`AssistedResult` (its
    ``recovered_readings`` / ``recovered_hazards`` fields are
    set in place and it is returned) or a plain analysis-payload
    dict (a copy is returned carrying the clearly-named keys
    ``recovered_readings`` / ``recovered_hazards`` -- the
    payload has no existing ``readings`` / ``hazards`` keys to
    reuse). ``recovered`` is a precomputed
    :func:`mimforge.transcript_recovery.recover_transcript_values`
    result; when None it is computed from ``transcript`` /
    ``extra_texts`` here. The recovery is LOCAL and
    deterministic: every item carries its source span, nothing
    is invented, and a text stating nothing recovers nothing.
    It is attached whatever the Worker did -- a station
    ``unavailable`` never loses the numbers the video itself
    stated.
    """
    if recovered is None:
        recovered = recover_transcript_values(transcript, extra_texts)
    readings = tuple(recovered.get("readings") or ())
    hazards = tuple(recovered.get("hazards") or ())
    if isinstance(result, AssistedResult):
        result.recovered_readings = readings
        result.recovered_hazards = hazards
        return result
    if isinstance(result, dict):
        out = dict(result)
        out["recovered_readings"] = [dict(item) for item in readings]
        out["recovered_hazards"] = [dict(item) for item in hazards]
        return out
    return result


# ------------------------------------------------------------- transport


def worker_url_from_env() -> str:
    """The owner's Worker address, from the ONE shared resolver
    (:func:`mimforge.resources.load_worker_url`): the
    ``MIMFORGE_WORKER_URL`` environment variable wins, then the
    bundled ``worker_config.json`` staged at packaging time,
    else ``""`` (NOT SET UP). Name kept for existing callers."""
    from .resources import load_worker_url

    return load_worker_url()


class AssistedClient:
    """One POST of sampled frames to the owner's Worker. Never
    raises: every transport failure is the ``unavailable`` status,
    and every reply passes through the strict validator.

    A retryable failure (5xx, timeout, network -- see
    :func:`is_retryable_worker_error`) is retried up to
    :data:`MAX_WORKER_ATTEMPTS` attempts with exponential
    backoff (:data:`RETRY_BACKOFF_S`); a 4xx failure is not
    retried. A green health check does not prove the station
    answers, so the call itself is retried -- the sweep lost 8
    videos to stations that failed while health stayed green.
    ``sleep`` is the backoff sleeper (injectable so tests never
    wait); it defaults to :func:`time.sleep`.

    ``token_provider`` is an optional callable returning the
    current Firebase ID token (or None when signed out). It is
    called fresh on EVERY request -- tokens expire, so nothing
    is cached at construction -- and the token value is never
    logged. Without a token the request goes out unauthenticated
    and the Worker answers 401, which is the same ``unavailable``
    status as any other failure."""

    def __init__(
        self,
        url: str,
        timeout_s: float = DEFAULT_ASSISTED_TIMEOUT_S,
        opener: Optional[Callable] = None,
        token_provider: Optional[Callable[[], Optional[str]]] = None,
        sleep: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.timeout_s = timeout_s
        self._opener = opener or urllib.request.urlopen
        self._token_provider = token_provider
        self._sleep = sleep or time.sleep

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

    def analyse(
        self,
        frames: list[SampledFrame],
        duration_s: float,
        fps: float,
        interval_s: float = SAMPLE_INTERVAL_S,
    ) -> AssistedResult:
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        payload = json.dumps(
            {
                "duration_s": float(duration_s),
                "fps": float(fps),
                "sample_interval_s": float(interval_s),
                "vocabulary": list(ACTION_VOCABULARY),
                "frames": [frame.to_wire() for frame in frames],
            }
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": WORKER_USER_AGENT,
        }
        headers.update(self._auth_headers())
        request = urllib.request.Request(
            f"{self.url}{ASSISTED_ROUTE}",
            data=payload,
            headers=headers,
            method="POST",
        )
        body = None
        attempts = 0
        while attempts < MAX_WORKER_ATTEMPTS:
            attempts += 1
            try:
                with self._opener(request, timeout=self.timeout_s) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                break
            except Exception as exc:
                # Retryable only (5xx / timeout / network): a
                # 4xx or a bad reply body is decided, not
                # transient, and is never retried.
                if (
                    is_retryable_worker_error(exc)
                    and attempts < MAX_WORKER_ATTEMPTS
                ):
                    self._sleep(RETRY_BACKOFF_S[attempts - 1])
                    continue
                return AssistedResult(
                    status="unavailable",
                    sampled_frames=len(frames),
                    checked_at=stamp,
                    attempts=attempts,
                )
        if body is None:
            return AssistedResult(
                status="unavailable",
                sampled_frames=len(frames),
                checked_at=stamp,
                attempts=attempts,
            )
        valid, dropped, total = validate_assisted_payload(body, duration_s)
        if not valid:
            return AssistedResult(
                status="invalid_response",
                dropped_count=dropped,
                total_entries=total,
                sampled_frames=len(frames),
                checked_at=stamp,
                attempts=attempts,
            )
        return AssistedResult(
            status="ok",
            performer_track=entries_to_performer_track(valid, fps),
            action_track=entries_to_action_track(valid, fps),
            dropped_count=dropped,
            valid_count=len(valid),
            total_entries=total,
            sampled_frames=len(frames),
            checked_at=stamp,
            attempts=attempts,
        )


class AssistedService:
    """Enablement + the usage counter for assisted analysis,
    persisted in the same state-file shape as the checker's
    service: ``{date, count, enabled}`` beside the projects
    folder. Only a completed analysis (status ``ok``) counts.
    There is no cap (Prince, 2026-12-11)."""

    def __init__(
        self,
        state_path: str | Path,
        client: AssistedClient | None = None,
        today: Optional[Callable[[], str]] = None,
    ) -> None:
        self.state_path = Path(state_path)
        self.client = client
        self._today = today or (lambda: date.today().isoformat())
        self._state = self._load()

    def _load(self) -> dict:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("state is not an object")
        except (OSError, ValueError):
            data = {}
        if data.get("date") != self._today():
            data = {
                "date": self._today(),
                "count": 0,
                "enabled": data.get("enabled", True),
            }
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
            pass  # assisted analysis must never break the app over its file

    @property
    def enabled(self) -> bool:
        return bool(self._state.get("enabled", True))

    def set_enabled(self, on: bool) -> None:
        self._state["enabled"] = bool(on)
        self._save()

    @property
    def calls_today(self) -> int:
        if self._state.get("date") != self._today():
            self._state = {
                "date": self._today(),
                "count": 0,
                "enabled": self.enabled,
            }
        return int(self._state.get("count", 0))

    @property
    def configured(self) -> bool:
        return self.client is not None

    def analyse(
        self,
        frames: list[SampledFrame],
        duration_s: float,
        fps: float,
        interval_s: float = SAMPLE_INTERVAL_S,
    ) -> AssistedResult:
        """Run one assisted analysis under the toggle. There is no
        cap (Prince, 2026-12-11); a completed call still counts
        towards the daily usage count."""
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        if not self.enabled:
            return AssistedResult(
                status="off", sampled_frames=len(frames), checked_at=stamp
            )
        if self.client is None:
            return AssistedResult(
                status="not_set_up",
                sampled_frames=len(frames),
                checked_at=stamp,
            )
        result = self.client.analyse(frames, duration_s, fps, interval_s)
        if result.status == "ok":
            self._state["count"] = self.calls_today + 1
            self._state["date"] = self._today()
            self._save()
        return result


def build_assisted_client(
    opener: Optional[Callable] = None,
    token_provider: Optional[Callable[[], Optional[str]]] = None,
) -> Optional[AssistedClient]:
    """An :class:`AssistedClient` over the configured Worker
    address, or None when no endpoint is configured -- exactly the
    checker's configuration rule. ``token_provider`` is passed
    through untouched: the client calls it fresh per request."""
    url = worker_url_from_env()
    if not url:
        return None
    return AssistedClient(url, opener=opener, token_provider=token_provider)


# ------------------------------------------------------------- entry point


def request_assisted_analysis(
    video_path: str | Path | None = None,
    *,
    sampled_frames: Optional[list[SampledFrame]] = None,
    duration_s: Optional[float] = None,
    fps: Optional[float] = None,
    client: Optional[AssistedClient] = None,
    service: Optional[AssistedService] = None,
    sample_interval_s: float = SAMPLE_INTERVAL_S,
    transcript: str = "",
    extra_texts=None,
) -> AssistedResult:
    """THE only sending entry point for assisted analysis.

    Designed to be called from the future UI button "ASK CLAUDE
    TO ANALYSE THIS VIDEO": sending sampled frames off-computer
    requires the user's explicit tap on that button. Nothing else
    in the app may call this, and this module never calls it
    itself.

    With ``video_path``, frames are sampled locally first
    (:func:`sample_frames`); callers that already hold sampled
    frames (tests, a future preview flow) may pass
    ``sampled_frames`` with ``duration_s``/``fps`` instead. When a
    ``service`` is given it governs the toggle and the daily cap;
    otherwise a bare ``client`` is used; with neither, the client
    is built from the environment and an unconfigured endpoint is
    the honest ``not_set_up`` status -- nothing is sent.

    ``transcript`` / ``extra_texts`` are the narration
    transcript and any on-screen text the analysis already
    carries: they are recovered LOCALLY (see
    :func:`attach_transcript_recovery`) and attached to the
    returned result as ``recovered_readings`` /
    ``recovered_hazards`` whatever the Worker did -- a station
    ``unavailable`` never loses the numbers the video itself
    stated. Nothing in them is ever sent.
    """
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    recovered = None
    if transcript or extra_texts:
        recovered = recover_transcript_values(transcript, extra_texts)

    def _with_recovery(result: AssistedResult) -> AssistedResult:
        if recovered is None:
            return result
        return attach_transcript_recovery(result, recovered=recovered)

    frames = sampled_frames
    if frames is None:
        if video_path is None:
            return _with_recovery(
                AssistedResult(status="no_frames", checked_at=stamp)
            )
        from .perception import probe_video

        info = probe_video(video_path)
        duration_s = info.duration_s
        fps = info.fps or 30.0
        frames = sample_frames(
            video_path, interval_s=sample_interval_s
        )
    if not frames:
        return _with_recovery(
            AssistedResult(status="no_frames", checked_at=stamp)
        )
    if duration_s is None:
        duration_s = max(frame.t for frame in frames)
    if not fps:
        fps = 30.0

    if service is not None:
        return _with_recovery(
            service.analyse(
                frames, float(duration_s), float(fps), sample_interval_s
            )
        )
    if client is None:
        client = build_assisted_client()
        if client is None:
            return _with_recovery(
                AssistedResult(
                    status="not_set_up",
                    sampled_frames=len(frames),
                    checked_at=stamp,
                )
            )
    return _with_recovery(
        client.analyse(
            frames, float(duration_s), float(fps), sample_interval_s
        )
    )


# ------------------------------------------------------------- reporting


def combined_coverage_report(
    local_performer=None,
    local_action=None,
    assisted: Optional[AssistedResult | dict] = None,
) -> dict:
    """A coverage report that keeps MEASURED and ASSISTED figures
    DISTINCT, always.

    ``measured`` holds the local tracks' measured coverages (the
    official figures); ``assisted`` holds the assisted tracks'
    sampled-frame coverages under :data:`PROVENANCE`. There is
    deliberately NO combined/blended coverage number anywhere in
    this report: adding assisted identifications to a measured
    figure would present Muse's reading of sampled stills as a
    measurement, which it is not.
    """
    if isinstance(assisted, AssistedResult):
        assisted_dict = assisted.to_dict()
    else:
        assisted_dict = assisted or {}
    performer_track = assisted_dict.get("performer_track") or {}
    action_track = assisted_dict.get("action_track") or {}
    measured_performer = _measured_coverage_of(local_performer)
    measured_action = _measured_coverage_of(local_action)
    return {
        "measured": {
            "performer_coverage": measured_performer,
            "action_coverage": measured_action,
            "source": "local",
        },
        "assisted": {
            "performer_coverage": performer_track.get("coverage"),
            "action_coverage": action_track.get("coverage"),
            "source": ASSISTED_SOURCE,
            "provenance": PROVENANCE,
            "status": assisted_dict.get("status", ""),
            "dropped_count": assisted_dict.get("dropped_count", 0),
            "valid_count": assisted_dict.get("valid_count", 0),
        },
        "provenance": PROVENANCE,
        "note": (
            "Measured (local) and assisted figures are reported "
            "separately and are never blended: the local measured "
            "coverage is the official figure; assisted coverage "
            "counts only the sampled frames Muse was shown."
        ),
        "summary": _combined_summary(
            measured_performer, measured_action, performer_track, action_track
        ),
    }


def _combined_summary(
    measured_performer, measured_action, performer_track, action_track
) -> str:
    def pct(value) -> str:
        return "not recorded" if value is None else f"{float(value):.0%}"

    parts = [
        f"Measured locally: performer {pct(measured_performer)}, "
        f"action {pct(measured_action)}."
    ]
    if performer_track or action_track:
        parts.append(
            f"{PROVENANCE} (sampled frames only): performer "
            f"{pct(performer_track.get('coverage'))}, action "
            f"{pct(action_track.get('coverage'))}."
        )
    parts.append("The two sets of figures are kept separate, never blended.")
    return " ".join(parts)
