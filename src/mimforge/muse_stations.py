"""Muse Stations: the four new Worker routes for Mimforge.

The Worker's ``/ai/*`` routes turn a demonstrated practical into a
machine configuration and answer questions about it:

``analyse-video``
    Sampled frames -> the apparatus and materials seen, the timed
    actions (controlled vocabulary only), a procedure summary, any
    quantities, per-section confidence, and the richer practical
    fields: practical title, subject, procedure steps, measured
    quantities, variation axes, readings (seen/heard), and a
    readability verdict. An unreadable verdict clears every
    content field and is reported as status ``unreadable`` with
    the plain reasons -- never as invented content. A reply in
    the old shape (no rich fields) still validates, with empty
    rich defaults and readability derived from whether any
    content survived validation.
``design``
    A video analysis -> a configuration of the standard bench
    gantry platform: modules from :data:`PLATFORM_MODULES`, one
    end effector from :data:`END_EFFECTORS`, dimensions, and a
    script of vocabulary actions.
``vary``
    A design plus requested parameter changes -> a revised plan.
    Range validation happens in Worker code AND again here, app
    side: a revised plan whose values fall outside the ORIGINAL
    design's ranges is ``invalid_response`` and is never applied.
``explain``
    A question plus the current project context -> a short
    grounded answer, labelled :data:`EXPLAIN_LABEL`.

Binding rules, mirroring :mod:`mimforge.checker` and
:mod:`mimforge.assisted_analysis`:

- The LOCAL result is always the official one. These stations
  advise and configure; they never override safety and never
  touch the safety kernel or its limits.
- Every Muse-produced artefact carries provenance
  :data:`PROVENANCE` (``"ASSISTED ANALYSIS"``), reused
  from :mod:`mimforge.assisted_analysis`.
- Frame sampling reuses :func:`assisted_analysis.sample_frames`;
  there is no second video reader here.
- Clients never raise: transport failure, a bad reply, or a
  reply that fails validation is a status (``unavailable`` /
  ``invalid_response``), never an exception. Only a completed
  call (status ``ok``) counts towards the shared daily usage
  count, via :meth:`checker.CheckerService.record_completed_call`.
  There is no cap (Prince, 2026-12-11).
- Validation is strict and mirrors the Worker's: an entry that
  fails a rule is dropped and counted, never silently repaired.
  A reply with nothing usable left is ``invalid_response``.
- All four routes need a Firebase ID token (``Authorization:
  Bearer <token>``). The token comes from the caller's
  ``token_provider`` callable; when it returns nothing, the
  request goes out without a token and the Worker answers 401,
  which the client reports as ``unavailable``. No token value is
  ever stored or logged here.

Timeout: 120 seconds per call attempt for all four routes --
the Worker budgets 45 seconds per provider attempt, and each
client-side attempt gets the full 120 s. A retryable failure
(5xx, timeout, network) is retried up to three attempts with
exponential backoff (see :mod:`mimforge.assisted_analysis`:
:data:`~mimforge.assisted_analysis.MAX_WORKER_ATTEMPTS`); a
4xx failure is never retried. A green health check does not
prove the station answers -- the 2026-12-11 sweep lost 8
videos to stations that failed the call and the one permitted
retry while health stayed green -- so the call itself is
retried, and an exhausted call is the honest ``unavailable``
status carrying the attempt count, never a silent loss.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Optional

from .assisted_analysis import (
    ACTION_VOCABULARY,
    MAX_WORKER_ATTEMPTS,
    PROVENANCE,
    RETRY_BACKOFF_S,
    SAMPLE_INTERVAL_S,
    SampledFrame,
    is_retryable_worker_error,
    normalise_provenance,
    sample_frames,
)
from .checker import WORKER_USER_AGENT, CheckerService
from .design import GantryParameters

__all__ = [
    "ACTION_VOCABULARY",
    "DEFAULT_TIMEOUT_S",
    "END_EFFECTORS",
    "EXPLAIN_LABEL",
    "PLATFORM_MODULES",
    "PROVENANCE",
    "STATIONS_PROVENANCE",
    "AnalysedApparatus",
    "AnalysedMaterial",
    "AnalysisReading",
    "AnalyseVideoClient",
    "AnalyseVideoResult",
    "AppliedChange",
    "DesignClient",
    "DesignResult",
    "ExplainClient",
    "ExplainResult",
    "MeasuredQuantity",
    "MuseStationsService",
    "POLISH_DOCUMENT_ROUTE",
    "PlatformDesign",
    "PolishDocumentClient",
    "PolishResult",
    "ProcedureStep",
    "Readability",
    "RejectedChange",
    "ScriptStep",
    "TimedAction",
    "VaryClient",
    "VaryOutcome",
    "VaryResult",
    "VariationAxis",
    "VideoAnalysis",
    "build_station_clients",
    "design_parameters_from_gantry",
    "validate_analyse_video_payload",
    "validate_design_payload",
    "validate_explain_payload",
    "validate_polish_payload",
    "validate_vary_payload",
    "worker_url_from_env",
]

#: Provenance carried by every Muse-produced artefact from these
#: stations -- the same string assisted analysis uses.
STATIONS_PROVENANCE = PROVENANCE

#: Label carried by every explain answer.
EXPLAIN_LABEL = (
    "ANSWER — FROM THE CURRENT PROJECT CONTEXT"
)

#: Timeout for all four station routes (seconds): the Worker
#: budgets 45 s per provider attempt, with up to
#: :data:`MAX_WORKER_ATTEMPTS` attempts; each client-side
#: attempt gets the full timeout.
DEFAULT_TIMEOUT_S = 120.0

#: The Worker routes, relative to the Worker base URL.
ANALYSE_VIDEO_ROUTE = "/ai/analyse-video"
DESIGN_ROUTE = "/ai/design"
VARY_ROUTE = "/ai/vary"
EXPLAIN_ROUTE = "/ai/explain"
POLISH_DOCUMENT_ROUTE = "/ai/polish-document"

#: Caps mirroring the Worker's own string bounds.
_MAX_NAME_CHARS = 120
_MAX_NOTES_CHARS = 300
_MAX_SEQUENCE_CHARS = 2000
_MAX_TITLE_CHARS = 160
_MAX_DETAIL_CHARS = 600
_MAX_MODULES = 20
_MAX_NOTES = 10
_MAX_WATCH_POINTS = 8
_MAX_EXPECTED_RESULTS_CHARS = 2000
#: Rich analyse-video caps, mirroring the Worker's validator.
_MAX_SUBJECT_CHARS = 80
_MAX_QUANTITY_NAME_CHARS = 80
_MAX_UNIT_CHARS = 40
_MAX_ROLE_CHARS = 120
_MAX_READING_LABEL_CHARS = 120
_MAX_REASON_CHARS = 300
_MAX_PROCEDURE_STEPS = 30
_MAX_MEASURED_QUANTITIES = 30
_MAX_VARIATION_AXES = 20
_MAX_VALUES_SEEN = 50
_MAX_READINGS = 100
_MAX_READABILITY_REASONS = 10
#: A step's visible effect is the Worker-side bound (300 chars).
_MAX_EFFECT_CHARS = 300
#: Hazards mirror the Worker's validator: at most 20, each a
#: plain string of at most 120 chars.
_MAX_HAZARDS = 20
_MAX_HAZARD_CHARS = 120
#: The Worker's plain reason when an unreadable verdict carries
#: no reasons of its own.
_UNREADABLE_DEFAULT_REASON = (
    "The video could not be read clearly enough to identify the practical."
)
#: The only sources a reading may claim.
_READING_SOURCES = frozenset({"seen", "heard"})
#: Longest accepted explain answer, in characters (the Worker
#: slices its own answers to this length).
MAX_EXPLAIN_CHARS = 4000
#: Longest accepted explain question (the Worker rejects longer).
MAX_QUESTION_CHARS = 1000
#: The polish contract: at most this many sections per call,
#: each polished text at most this many characters.
MAX_POLISH_SECTIONS = 24
MAX_POLISH_CHARS = 8000

# ------------------------------------------------------------- platform
#
# PLATFORM_MODULES is the catalogue Muse may configure from. It
# is built from the real platform only -- never invented:
#
# - The nine structural entries are the designed parts of the
#   bench gantry (``design.build_gantry`` part ids, platform
#   ``bench_gantry``): two uprights, the top beam, two base feet,
#   the travelling carriage, the spool drum, the release gate and
#   the sensor bracket.
# - The functional entries are named in the shipped templates'
#   ``machine_design_hint`` descriptions and control panels, all
#   mounted on that same gantry: motorised length adjustment,
#   the release, the optical timing gate, the motorised load
#   hanger, the optical scale, the tilt sensor, the motorised
#   mass carriage, the knife-edge pivot, the controller, and the
#   enclosed emergency-stop panel.
#
# Muse configures the standard platform; it never invents a new
# robot. A module outside this set is dropped and counted.

PLATFORM_MODULES: frozenset[str] = frozenset(
    {
        # Structural: the nine designed parts of the bench gantry.
        "upright_left",
        "upright_right",
        "top_beam",
        "foot_left",
        "foot_right",
        "carriage",
        "spool_drum",
        "release_gate",
        "sensor_bracket",
        # Functional: named in the shipped templates' machine
        # design hints, all mounted on the same gantry.
        "length_adjust",
        "release",
        "optical_gate",
        "load_hanger",
        "optical_scale",
        "tilt_sensor",
        "mass_carriage",
        "pivot",
        "controller",
        "emergency_stop",
    }
)

#: The end effectors the platform may carry. Each entry is
#: attested by the app's own data: the two-prong gripper is the
#: platform's gripper (drawn as two prongs in ``visuals``); the
#: electromagnet and the servo gate are the release effectors
#: named in the shipped templates' machine design hints; the
#: mass hanger carries the slotted masses the templates hang;
#: the clamp holds the suspension at the pivot.
END_EFFECTORS: frozenset[str] = frozenset(
    {
        "two_prong_gripper",
        "electromagnet",
        "servo_gate",
        "mass_hanger",
        "clamp",
    }
)

_BBOX_TOLERANCE = 1e-6
_TIME_TOLERANCE_S = 0.05
_VOCABULARY_SET = frozenset(ACTION_VOCABULARY)


# ------------------------------------------------------------- helpers


def _is_number(value) -> bool:
    """A finite JSON number. Booleans are never numbers."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _clamp_confidence(value) -> float:
    if not _is_number(value):
        return 0.0
    return min(1.0, max(0.0, float(value)))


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


def _clean_text(value, max_chars: int) -> Optional[str]:
    """A non-empty string, trimmed and capped, or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return text[:max_chars]


def _string_list(value, max_items: int, max_chars: int) -> list[str]:
    """The Worker's string-list rule: non-empty strings only,
    trimmed and capped, at most ``max_items`` of them."""
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        text = _clean_text(item, max_chars)
        if text is not None:
            out.append(text)
        if len(out) >= max_items:
            break
    return out


def _normalise_module_name(value: str) -> str:
    """One identifier spelling: lower case, spaces and hyphens
    as underscores. This is spelling normalisation only -- the
    name must still be in the catalogue afterwards."""
    return re.sub(r"[\s\-]+", "_", value.strip().lower()).strip("_")


def _auth_headers(token_provider) -> dict:
    """The request headers, with a Bearer token when the
    provider supplies one. A failing provider means no token,
    never an exception."""
    headers = {
        "Content-Type": "application/json",
        "User-Agent": WORKER_USER_AGENT,
    }
    if token_provider is None:
        return headers
    try:
        token = token_provider()
    except Exception:
        return headers
    if isinstance(token, str) and token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"
    return headers


def _post_json_with_attempts(
    url: str,
    route: str,
    payload: dict,
    timeout_s: float,
    opener: Callable,
    token_provider,
    sleep: Optional[Callable[[float], None]] = None,
) -> tuple[Optional[dict], int]:
    """One POST to the Worker, retried on retryable failures.

    Returns ``(body, attempts)``: the parsed JSON object and
    how many attempts the call made, or ``(None, attempts)``
    for every failure: transport error, HTTP error status,
    unparsable body, a non-object body, or a body carrying an
    ``error`` key (the Worker's error shape). Never raises.

    Retry rule (2026-12-11 sweep fix): a retryable failure --
    a 5xx status, a timeout, or a network/transport failure
    (see :func:`is_retryable_worker_error`) -- is retried up
    to :data:`MAX_WORKER_ATTEMPTS` attempts with exponential
    backoff (:data:`RETRY_BACKOFF_S`). A 4xx status (auth,
    validation, not found) is NOT retried: the station has
    already decided. A reply that arrived but cannot be used
    (unparsable body, ``error`` body) is not retried either:
    it is a reply, not a lost call. A green health check does
    not prove the station answers -- the sweep lost 8 videos
    to stations that failed the call and the one permitted
    retry while health stayed green -- so the call itself is
    retried, and an exhausted call reports its attempt count
    to the caller instead of failing silently.
    """
    sleep = sleep or time.sleep
    data = json.dumps(payload).encode("utf-8")
    attempts = 0
    while attempts < MAX_WORKER_ATTEMPTS:
        attempts += 1
        request = urllib.request.Request(
            f"{url}{route}",
            data=data,
            headers=_auth_headers(token_provider),
            method="POST",
        )
        try:
            with opener(request, timeout=timeout_s) as resp:
                status = getattr(resp, "status", 200)
                raw = resp.read()
        except Exception as exc:
            if (
                is_retryable_worker_error(exc)
                and attempts < MAX_WORKER_ATTEMPTS
            ):
                sleep(RETRY_BACKOFF_S[attempts - 1])
                continue
            return None, attempts
        if isinstance(status, int) and status >= 500:
            if attempts < MAX_WORKER_ATTEMPTS:
                sleep(RETRY_BACKOFF_S[attempts - 1])
                continue
            return None, attempts
        if isinstance(status, int) and status >= 400:
            return None, attempts
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            return None, attempts
        if not isinstance(body, dict) or "error" in body:
            return None, attempts
        return body, attempts
    return None, attempts


def _post_json(
    url: str,
    route: str,
    payload: dict,
    timeout_s: float,
    opener: Callable,
    token_provider,
) -> Optional[dict]:
    """One POST to the Worker. Returns the parsed JSON object,
    or None for every failure: transport error, HTTP error
    status, unparsable body, a non-object body, or a body
    carrying an ``error`` key (the Worker's error shape). Never
    raises. Kept for callers that only need the body; clients
    use :func:`_post_json_with_attempts` for the attempt count."""
    body, _attempts = _post_json_with_attempts(
        url, route, payload, timeout_s, opener, token_provider
    )
    return body


def worker_url_from_env() -> str:
    """The owner's Worker address, from the ONE shared resolver
    (:func:`mimforge.resources.load_worker_url`): the
    ``MIMFORGE_WORKER_URL`` environment variable wins, then the
    bundled ``worker_config.json`` staged at packaging time,
    else ``""`` (NOT SET UP). Name kept for existing callers."""
    from .resources import load_worker_url

    return load_worker_url()


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


# ------------------------------------------------------------- data types


@dataclass(frozen=True)
class AnalysedApparatus:
    """One apparatus item Muse identified in the video."""

    name: str
    quantity: float = 1
    notes: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "quantity": self.quantity, "notes": self.notes}


@dataclass(frozen=True)
class AnalysedMaterial:
    """One material Muse identified in the video."""

    name: str
    notes: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "notes": self.notes}


@dataclass(frozen=True)
class TimedAction:
    """One timed action, labelled from the controlled
    vocabulary, with an optional normalised bbox."""

    t_seconds: float
    label: str
    bbox: Optional[tuple[float, float, float, float]] = None

    def to_dict(self) -> dict:
        out: dict = {"t_seconds": self.t_seconds, "label": self.label}
        if self.bbox is not None:
            out["bbox"] = list(self.bbox)
        return out


@dataclass(frozen=True)
class ProcedureStep:
    """One procedure step actually performed in the frames.

    ``action`` is a controlled-vocabulary label, or ``""`` when
    the step carries none (the Worker omits the key then).
    ``effect`` is the visible result of the step the Worker
    saw ("" when nothing was seen) -- carried verbatim, never
    invented here; the builder turns it into the step's
    recovered cause-effect."""

    title: str
    detail: str
    action: str = ""
    effect: str = ""

    def to_dict(self) -> dict:
        out: dict = {"title": self.title, "detail": self.detail}
        if self.action:
            out["action"] = self.action
        if self.effect:
            out["effect"] = self.effect
        return out


@dataclass(frozen=True)
class MeasuredQuantity:
    """One quantity actually measured or read in the frames,
    with its role in the practical."""

    name: str
    unit: str = ""
    role: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "unit": self.unit, "role": self.role}


@dataclass(frozen=True)
class VariationAxis:
    """One quantity visibly changed across the frames, with the
    values actually seen (finite, de-duplicated, in order)."""

    name: str
    unit: str = ""
    values_seen: tuple = ()

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "unit": self.unit,
            "values_seen": list(self.values_seen),
        }


@dataclass(frozen=True)
class AnalysisReading:
    """One numeric reading recovered from the video. ``source``
    is ``"seen"`` or ``"heard"`` -- nothing else is accepted."""

    label: str
    value: float
    unit: str = ""
    source: str = "seen"

    def to_dict(self) -> dict:
        return {
            "label": self.label,
            "value": self.value,
            "unit": self.unit,
            "source": self.source,
        }


@dataclass(frozen=True)
class Readability:
    """The readability verdict. ``readable`` False means every
    content field was cleared and ``reasons`` says why, in
    plain words; reasons may also note anything unclear when
    the video was readable."""

    readable: bool = True
    reasons: tuple = ()

    def to_dict(self) -> dict:
        return {"readable": self.readable, "reasons": list(self.reasons)}


@dataclass(frozen=True)
class VideoAnalysis:
    """A validated ``/ai/analyse-video`` reply.

    The rich fields (``practical_title`` .. ``readability``)
    default empty/readable, so an old-shape reply -- and any
    existing construction -- keeps working exactly; the
    validator fills them when the Worker sends them and
    derives readability when it does not.
    """

    apparatus: tuple = ()
    materials: tuple = ()
    actions: tuple = ()
    sequence: str = ""
    quantities: dict = field(default_factory=dict)
    confidence: dict = field(default_factory=dict)
    provenance: str = PROVENANCE
    practical_title: str = ""
    subject: str = ""
    procedure_steps: tuple = ()
    measured_quantities: tuple = ()
    variation_axes: tuple = ()
    readings: tuple = ()
    hazards: tuple = ()
    readability: Readability = field(default_factory=Readability)

    def to_dict(self) -> dict:
        """The wire/stored shape: old fields plus every rich
        field, so a stored demonstration record can feed the
        generated-practical builder and the design station."""
        return {
            "apparatus": [item.to_dict() for item in self.apparatus],
            "materials": [item.to_dict() for item in self.materials],
            "actions": [item.to_dict() for item in self.actions],
            "sequence": self.sequence,
            "quantities": dict(self.quantities),
            "confidence": dict(self.confidence),
            "provenance": self.provenance,
            "practical_title": self.practical_title,
            "subject": self.subject,
            "procedure_steps": [
                step.to_dict() for step in self.procedure_steps
            ],
            "measured_quantities": [
                item.to_dict() for item in self.measured_quantities
            ],
            "variation_axes": [
                axis.to_dict() for axis in self.variation_axes
            ],
            "readings": [reading.to_dict() for reading in self.readings],
            "hazards": list(self.hazards),
            "readability": self.readability.to_dict(),
        }

    @classmethod
    def from_dict(cls, data) -> Optional["VideoAnalysis"]:
        """Rehydrate a stored analysis dict (old or rich shape)
        through the same strict validator, or None when nothing
        usable survives. A stored unreadable verdict round-trips
        as the cleared analysis with its reasons. Action times
        are not re-checked against a clip length -- the stored
        record carries none -- but every other rule applies."""
        analysis, _dropped = _validate_analyse_video_payload(
            data, None, preserve_provenance=True
        )
        return analysis


@dataclass(frozen=True)
class ScriptStep:
    """One step of a designed machine script."""

    title: str
    action: str
    detail: str = ""

    def to_dict(self) -> dict:
        return {"title": self.title, "action": self.action, "detail": self.detail}


@dataclass(frozen=True)
class PlatformDesign:
    """A validated ``/ai/design`` reply: a configuration of
    the standard platform, never a new robot.

    ``parameters`` carries the design's varyable parameters in
    the Worker's shape -- ``{name: {value, min, max, unit}}`` --
    as built by :func:`design_parameters_from_gantry`. It is
    empty when the design was configured without parameters;
    :meth:`to_dict` always includes it, because ``/ai/vary``
    reads it.

    ``configuration`` is the catalogue configuration id the
    reply named (see
    :data:`mimforge.design.DESIGN_CONFIGURATIONS`): empty
    when the reply named none, or named one outside the
    catalogue (dropped, never passed through -- the builder
    then selects deterministically from the task evidence).
    ``required_motions`` are the catalogue motions the reply
    stated the task requires. ``capability_manifest`` is
    rebuilt from the catalogue for the named configuration
    -- the reply's own supported claims are never trusted --
    and is empty when no catalogue configuration was named.
    """

    modules: tuple = ()
    end_effector: str = ""
    dimensions_mm: dict = field(default_factory=dict)
    script_steps: tuple = ()
    notes: tuple = ()
    parameters: dict = field(default_factory=dict)
    provenance: str = PROVENANCE
    configuration: str = ""
    required_motions: tuple = ()
    capability_manifest: tuple = ()

    def to_dict(self) -> dict:
        return {
            "modules": list(self.modules),
            "end_effector": self.end_effector,
            "dimensions_mm": dict(self.dimensions_mm),
            "script_steps": [step.to_dict() for step in self.script_steps],
            "notes": list(self.notes),
            "parameters": dict(self.parameters),
            "provenance": self.provenance,
            "configuration": self.configuration,
            "required_motions": list(self.required_motions),
            "capability_manifest": [
                dict(entry) for entry in self.capability_manifest
            ],
        }


@dataclass(frozen=True)
class AppliedChange:
    """One change the Worker applied, in range."""

    parameter: str
    from_value: float
    to_value: float
    unit: str = ""

    def to_dict(self) -> dict:
        return {
            "parameter": self.parameter,
            "from": self.from_value,
            "to": self.to_value,
            "unit": self.unit,
        }


@dataclass(frozen=True)
class RejectedChange:
    """One change the Worker rejected, with the reason."""

    parameter: str
    requested: object = None
    reason: str = ""
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    unit: str = ""

    def to_dict(self) -> dict:
        out: dict = {
            "parameter": self.parameter,
            "requested": self.requested,
            "reason": self.reason,
        }
        if self.minimum is not None:
            out["min"] = self.minimum
        if self.maximum is not None:
            out["max"] = self.maximum
        if self.unit:
            out["unit"] = self.unit
        return out


@dataclass(frozen=True)
class VaryOutcome:
    """A validated ``/ai/vary`` reply: the revised plan plus
    what was applied, what was rejected, and the predictions
    for the applied changes."""

    revised_plan: dict = field(default_factory=dict)
    applied_changes: tuple = ()
    rejected_changes: tuple = ()
    expected_results: str = ""
    watch_points: tuple = ()
    provenance: str = PROVENANCE

    def to_dict(self) -> dict:
        return {
            "revised_plan": dict(self.revised_plan),
            "applied_changes": [c.to_dict() for c in self.applied_changes],
            "rejected_changes": [c.to_dict() for c in self.rejected_changes],
            "expected_results": self.expected_results,
            "watch_points": list(self.watch_points),
            "provenance": self.provenance,
        }


# ------------------------------------------------------------- validators


def _optional_text(value, max_chars: int) -> Optional[str]:
    """An optional string field, mirroring the Worker: absent
    or null becomes ``""``; a present non-string is None,
    which invalidates the entry carrying it."""
    if value is None:
        return ""
    if not isinstance(value, str):
        return None
    return value.strip()[:max_chars]


def validate_analyse_video_payload(
    payload, duration_s: float
) -> tuple[Optional[VideoAnalysis], dict]:
    """Validate a whole ``/ai/analyse-video`` reply.

    Returns ``(analysis, dropped)`` where ``dropped`` counts
    the entries dropped per section (apparatus, materials,
    actions, quantities, procedure_steps, measured_quantities,
    variation_axes, readings, hazards). ``analysis`` is None when the
    reply is not an object, the duration is unusable, or a
    readable reply carries nothing usable (no apparatus,
    materials, actions or procedure steps). An unreadable
    verdict is NOT None: it returns the cleared analysis --
    every content field empty, confidence zeroed,
    ``readability.readable`` False with plain reasons -- so
    the refusal and its reasons travel with the result and
    into any stored record, never invented content.

    Rules (mirroring the Worker): apparatus needs a non-empty
    name (a non-numeric quantity falls back to 1, a negative
    quantity drops the item); materials need a non-empty name;
    actions need a time inside the clip, a vocabulary label,
    and -- when a bbox is given -- a valid normalised bbox;
    quantities need numeric values; confidence is clamped to
    0..1, non-numeric to 0. Rich fields: practical_title
    (160 chars) and subject (80) are trimmed strings or ``""``;
    procedure steps (at most 30) need a title (160) and detail
    (600), with an optional vocabulary action and an optional
    visible effect (300 chars -- a malformed effect drops
    only the effect, never the step); measured
    quantities (at most 30) need a name (80), unit (40) and
    role (120) optional but strings when present; variation
    axes (at most 20) need a name (80), an optional unit (40),
    and at least one finite value in ``values_seen``
    (de-duplicated, at most 50); readings (at most 100) need
    a label (120), a finite numeric value, an optional unit
    (40), and a ``seen``/``heard`` source; hazards (at most
    20) are plain strings (120 chars each), malformed entries
    dropped and counted. Readability reasons
    are at most 10 strings of 300 chars. An old-shape reply
    (no rich fields) gets empty rich defaults and readability
    derived from whether any content survived: apparatus,
    materials, actions, procedure steps, sequence or a
    practical title.
    """
    if not _is_number(duration_s) or float(duration_s) <= 0:
        return None, _analyse_dropped()
    return _validate_analyse_video_payload(payload, float(duration_s))


def _analyse_dropped() -> dict:
    return {
        "apparatus": 0,
        "materials": 0,
        "actions": 0,
        "quantities": 0,
        "procedure_steps": 0,
        "measured_quantities": 0,
        "variation_axes": 0,
        "readings": 0,
        "hazards": 0,
    }


def _validate_analyse_video_payload(
    payload, duration: Optional[float], preserve_provenance: bool = False
) -> tuple[Optional[VideoAnalysis], dict]:
    """The validator core. ``duration`` None (stored records
    only) skips the action-time upper bound; every other rule
    is identical to the wire path."""
    dropped = _analyse_dropped()
    if not isinstance(payload, dict):
        return None, dropped

    apparatus: list[AnalysedApparatus] = []
    raw_apparatus = payload.get("apparatus")
    if isinstance(raw_apparatus, list):
        for item in raw_apparatus:
            if not isinstance(item, dict):
                dropped["apparatus"] += 1
                continue
            name = _clean_text(item.get("name"), _MAX_NAME_CHARS)
            if name is None:
                dropped["apparatus"] += 1
                continue
            quantity = item.get("quantity", 1)
            if not _is_number(quantity):
                quantity = 1
            if float(quantity) < 0:
                dropped["apparatus"] += 1
                continue
            notes = item.get("notes")
            apparatus.append(
                AnalysedApparatus(
                    name=name,
                    quantity=quantity,
                    notes=notes if isinstance(notes, str) else "",
                )
            )
    elif raw_apparatus is not None:
        dropped["apparatus"] += 1

    materials: list[AnalysedMaterial] = []
    raw_materials = payload.get("materials")
    if isinstance(raw_materials, list):
        for item in raw_materials:
            if not isinstance(item, dict):
                dropped["materials"] += 1
                continue
            name = _clean_text(item.get("name"), _MAX_NAME_CHARS)
            if name is None:
                dropped["materials"] += 1
                continue
            notes = item.get("notes")
            materials.append(
                AnalysedMaterial(
                    name=name,
                    notes=notes if isinstance(notes, str) else "",
                )
            )
    elif raw_materials is not None:
        dropped["materials"] += 1

    actions: list[TimedAction] = []
    raw_actions = payload.get("actions")
    if isinstance(raw_actions, list):
        for item in raw_actions:
            if not isinstance(item, dict):
                dropped["actions"] += 1
                continue
            t_raw = item.get("t_seconds")
            if not _is_number(t_raw):
                dropped["actions"] += 1
                continue
            t_seconds = float(t_raw)
            if t_seconds < 0 or (
                duration is not None
                and t_seconds > duration + _TIME_TOLERANCE_S
            ):
                dropped["actions"] += 1
                continue
            label_raw = item.get("label")
            if not isinstance(label_raw, str):
                dropped["actions"] += 1
                continue
            label = label_raw.strip().lower()
            if label not in _VOCABULARY_SET:
                dropped["actions"] += 1
                continue
            bbox = None
            if item.get("bbox") is not None:
                bbox = _valid_bbox(item.get("bbox"))
                if bbox is None:
                    dropped["actions"] += 1
                    continue
            actions.append(TimedAction(t_seconds=t_seconds, label=label, bbox=bbox))
    elif raw_actions is not None:
        dropped["actions"] += 1
    actions.sort(key=lambda action: action.t_seconds)

    sequence_raw = payload.get("sequence")
    sequence = sequence_raw[:_MAX_SEQUENCE_CHARS] if isinstance(sequence_raw, str) else ""

    quantities: dict = {}
    raw_quantities = payload.get("quantities")
    if isinstance(raw_quantities, dict):
        for name, spec in raw_quantities.items():
            if (
                isinstance(spec, dict)
                and _is_number(spec.get("value"))
                and isinstance(name, str)
                and name.strip()
            ):
                unit = spec.get("unit")
                quantities[name.strip()[:80]] = {
                    "value": spec["value"],
                    "unit": unit if isinstance(unit, str) else "",
                }
            else:
                dropped["quantities"] += 1
    elif raw_quantities is not None:
        dropped["quantities"] += 1

    raw_confidence = payload.get("confidence")
    confidence_source = raw_confidence if isinstance(raw_confidence, dict) else {}
    confidence = {
        key: _clamp_confidence(confidence_source.get(key))
        for key in ("apparatus", "materials", "actions", "overall")
    }

    # -- rich fields, mirroring the Worker's validator --------
    practical_title = _clean_text(
        payload.get("practical_title"), _MAX_TITLE_CHARS
    ) or ""
    subject = _clean_text(payload.get("subject"), _MAX_SUBJECT_CHARS) or ""

    procedure_steps: list[ProcedureStep] = []
    raw_steps = payload.get("procedure_steps")
    if isinstance(raw_steps, list):
        for item in raw_steps:
            if len(procedure_steps) >= _MAX_PROCEDURE_STEPS:
                dropped["procedure_steps"] += 1
                continue
            if not isinstance(item, dict):
                dropped["procedure_steps"] += 1
                continue
            title = _clean_text(item.get("title"), _MAX_TITLE_CHARS)
            detail = _clean_text(item.get("detail"), _MAX_DETAIL_CHARS)
            if title is None or detail is None:
                dropped["procedure_steps"] += 1
                continue
            action = ""
            if item.get("action") is not None:
                action_raw = item.get("action")
                action = (
                    action_raw.strip().lower()
                    if isinstance(action_raw, str)
                    else ""
                )
                if action not in _VOCABULARY_SET:
                    dropped["procedure_steps"] += 1
                    continue
            # The step's visible effect, when the Worker saw
            # one: a malformed effect drops only the effect,
            # never the step -- mirroring the Worker.
            effect = _optional_text(
                item.get("effect"), _MAX_EFFECT_CHARS
            )
            if effect is None:
                effect = ""
            procedure_steps.append(
                ProcedureStep(
                    title=title, detail=detail, action=action,
                    effect=effect,
                )
            )
    elif raw_steps is not None:
        dropped["procedure_steps"] += 1

    measured_quantities: list[MeasuredQuantity] = []
    raw_measured = payload.get("measured_quantities")
    if isinstance(raw_measured, list):
        for item in raw_measured:
            if len(measured_quantities) >= _MAX_MEASURED_QUANTITIES:
                dropped["measured_quantities"] += 1
                continue
            if not isinstance(item, dict):
                dropped["measured_quantities"] += 1
                continue
            name = _clean_text(item.get("name"), _MAX_QUANTITY_NAME_CHARS)
            unit = _optional_text(item.get("unit"), _MAX_UNIT_CHARS)
            role = _optional_text(item.get("role"), _MAX_ROLE_CHARS)
            if name is None or unit is None or role is None:
                dropped["measured_quantities"] += 1
                continue
            measured_quantities.append(
                MeasuredQuantity(name=name, unit=unit, role=role)
            )
    elif raw_measured is not None:
        dropped["measured_quantities"] += 1

    variation_axes: list[VariationAxis] = []
    raw_axes = payload.get("variation_axes")
    if isinstance(raw_axes, list):
        for item in raw_axes:
            if len(variation_axes) >= _MAX_VARIATION_AXES:
                dropped["variation_axes"] += 1
                continue
            if not isinstance(item, dict):
                dropped["variation_axes"] += 1
                continue
            name = _clean_text(item.get("name"), _MAX_QUANTITY_NAME_CHARS)
            unit = _optional_text(item.get("unit"), _MAX_UNIT_CHARS)
            values: list[float] = []
            raw_values = item.get("values_seen")
            if isinstance(raw_values, list):
                for value in raw_values:
                    if _is_number(value) and float(value) not in values:
                        values.append(float(value))
                    if len(values) >= _MAX_VALUES_SEEN:
                        break
            if name is None or unit is None or not values:
                dropped["variation_axes"] += 1
                continue
            variation_axes.append(
                VariationAxis(name=name, unit=unit, values_seen=tuple(values))
            )
    elif raw_axes is not None:
        dropped["variation_axes"] += 1

    readings: list[AnalysisReading] = []
    raw_readings = payload.get("readings")
    if isinstance(raw_readings, list):
        for item in raw_readings:
            if len(readings) >= _MAX_READINGS:
                dropped["readings"] += 1
                continue
            if not isinstance(item, dict):
                dropped["readings"] += 1
                continue
            label = _clean_text(item.get("label"), _MAX_READING_LABEL_CHARS)
            unit = _optional_text(item.get("unit"), _MAX_UNIT_CHARS)
            source_raw = item.get("source")
            source = (
                source_raw.strip().lower()
                if isinstance(source_raw, str)
                else ""
            )
            if (
                label is None
                or unit is None
                or not _is_number(item.get("value"))
                or source not in _READING_SOURCES
            ):
                dropped["readings"] += 1
                continue
            readings.append(
                AnalysisReading(
                    label=label,
                    value=float(item["value"]),
                    unit=unit,
                    source=source,
                )
            )
    elif raw_readings is not None:
        dropped["readings"] += 1

    # Visible hazards, mirroring the Worker: plain strings
    # (at most 20, each at most 120 chars); a malformed entry
    # is dropped and counted, never invented or repaired.
    hazards: list[str] = []
    raw_hazards = payload.get("hazards")
    if isinstance(raw_hazards, list):
        for item in raw_hazards:
            if len(hazards) >= _MAX_HAZARDS:
                dropped["hazards"] += 1
                continue
            if not isinstance(item, str):
                dropped["hazards"] += 1
                continue
            text = item.strip()[:_MAX_HAZARD_CHARS]
            if not text:
                dropped["hazards"] += 1
                continue
            hazards.append(text)
    elif raw_hazards is not None:
        dropped["hazards"] += 1

    raw_readability = payload.get("readability")
    readability_source = (
        raw_readability if isinstance(raw_readability, dict) else None
    )
    reasons = (
        _string_list(
            readability_source.get("reasons"),
            _MAX_READABILITY_REASONS,
            _MAX_REASON_CHARS,
        )
        if readability_source is not None
        else []
    )
    has_content = bool(
        apparatus
        or materials
        or actions
        or procedure_steps
        or sequence.strip()
        or practical_title
    )
    if readability_source is not None and isinstance(
        readability_source.get("readable"), bool
    ):
        readable = readability_source["readable"]
    else:
        readable = has_content
    if not readable and not reasons:
        reasons = [_UNREADABLE_DEFAULT_REASON]

    provenance = PROVENANCE
    if preserve_provenance:
        stored = _clean_text(payload.get("provenance"), _MAX_NAME_CHARS)
        if stored is not None:
            # Display/storage normalisation: an older saved
            # analysis may carry the legacy provenance string.
            provenance = normalise_provenance(stored)

    if not readable:
        # The refusal clears every content field: invented
        # apparatus, steps or readings never ride alongside it.
        return (
            VideoAnalysis(
                confidence={
                    key: 0.0
                    for key in ("apparatus", "materials", "actions", "overall")
                },
                provenance=provenance,
                readability=Readability(
                    readable=False, reasons=tuple(reasons)
                ),
            ),
            dropped,
        )

    if not apparatus and not materials and not actions and not procedure_steps:
        return None, dropped
    return (
        VideoAnalysis(
            apparatus=tuple(apparatus),
            materials=tuple(materials),
            actions=tuple(actions),
            sequence=sequence,
            quantities=quantities,
            confidence=confidence,
            provenance=provenance,
            practical_title=practical_title,
            subject=subject,
            procedure_steps=tuple(procedure_steps),
            measured_quantities=tuple(measured_quantities),
            variation_axes=tuple(variation_axes),
            readings=tuple(readings),
            hazards=tuple(hazards),
            readability=Readability(readable=True, reasons=tuple(reasons)),
        ),
        dropped,
    )


def validate_design_payload(
    payload,
) -> tuple[Optional[PlatformDesign], dict]:
    """Validate a whole ``/ai/design`` reply.

    Returns ``(design, dropped)``. Unknown modules are dropped
    and counted, never passed through -- Muse configures the
    standard platform, it never invents a new robot. An unknown
    end effector is dropped (the design keeps an empty effector
    and the drop is counted). Dimensions keep numeric values
    only. Script steps need a non-empty title and a vocabulary
    action. ``design`` is None when no module survived: a
    configuration with no modules is not a configuration.
    """
    dropped = {
        "modules": 0,
        "steps": 0,
        "end_effector": 0,
        "dimensions": 0,
        "notes": 0,
    }
    if not isinstance(payload, dict):
        return None, dropped

    modules: list[str] = []
    raw_modules = payload.get("modules")
    if isinstance(raw_modules, list):
        for raw in raw_modules[:_MAX_MODULES]:
            if not isinstance(raw, str):
                dropped["modules"] += 1
                continue
            name = _normalise_module_name(raw)
            if name in PLATFORM_MODULES:
                modules.append(name)
            else:
                dropped["modules"] += 1
    elif raw_modules is not None:
        dropped["modules"] += 1

    end_effector = ""
    raw_effector = payload.get("end_effector")
    if isinstance(raw_effector, str) and raw_effector.strip():
        name = _normalise_module_name(raw_effector)
        if name in END_EFFECTORS:
            end_effector = name
        else:
            dropped["end_effector"] += 1

    dimensions: dict = {}
    raw_dimensions = payload.get("dimensions_mm")
    if isinstance(raw_dimensions, dict):
        for name, value in raw_dimensions.items():
            if isinstance(name, str) and name.strip() and _is_number(value):
                dimensions[name.strip()[:80]] = value
            else:
                dropped["dimensions"] += 1
    elif raw_dimensions is not None:
        dropped["dimensions"] += 1

    steps: list[ScriptStep] = []
    raw_steps = payload.get("script_steps")
    if isinstance(raw_steps, list):
        for raw in raw_steps:
            if not isinstance(raw, dict):
                dropped["steps"] += 1
                continue
            title = _clean_text(raw.get("title"), _MAX_TITLE_CHARS)
            action_raw = raw.get("action")
            action = (
                action_raw.strip().lower()
                if isinstance(action_raw, str)
                else None
            )
            if title is None or action not in _VOCABULARY_SET:
                dropped["steps"] += 1
                continue
            detail = raw.get("detail")
            steps.append(
                ScriptStep(
                    title=title,
                    action=action,
                    detail=detail[:_MAX_DETAIL_CHARS]
                    if isinstance(detail, str)
                    else "",
                )
            )
    elif raw_steps is not None:
        dropped["steps"] += 1

    notes: list[str] = []
    raw_notes = payload.get("notes")
    if isinstance(raw_notes, list):
        for raw in raw_notes:
            text = _clean_text(raw, _MAX_NOTES_CHARS)
            if text is None:
                dropped["notes"] += 1
                continue
            notes.append(text)
            if len(notes) >= _MAX_NOTES:
                break
    elif raw_notes is not None:
        dropped["notes"] += 1

    # The task-shaped configuration: a catalogue id only.
    # An unknown configuration is dropped and counted (the
    # builder selects deterministically from the task
    # evidence instead); required motions keep catalogue
    # motions only. The capability manifest is rebuilt from
    # the catalogue -- a reply claiming support the
    # configuration does not have is never passed through.
    from .design import (
        capability_manifest as _catalogue_manifest,
    )
    from .design import catalogue_configuration, catalogue_motion

    configuration = ""
    raw_configuration = payload.get("configuration")
    if isinstance(raw_configuration, str) and raw_configuration.strip():
        resolved = catalogue_configuration(raw_configuration)
        if resolved is not None:
            configuration = resolved
        else:
            dropped["configuration"] = (
                dropped.get("configuration", 0) + 1
            )
    elif raw_configuration is not None:
        dropped["configuration"] = (
            dropped.get("configuration", 0) + 1
        )

    required_motions: list[str] = []
    raw_motions = payload.get("required_motions")
    if isinstance(raw_motions, list):
        for raw in raw_motions:
            resolved_motion = catalogue_motion(raw)
            if resolved_motion is None:
                dropped["required_motions"] = (
                    dropped.get("required_motions", 0) + 1
                )
            elif resolved_motion not in required_motions:
                required_motions.append(resolved_motion)
    elif raw_motions is not None:
        dropped["required_motions"] = (
            dropped.get("required_motions", 0) + 1
        )

    manifest: tuple = ()
    if configuration and required_motions:
        manifest = tuple(
            _catalogue_manifest(configuration, required_motions)
        )

    if not modules:
        return None, dropped
    return (
        PlatformDesign(
            modules=tuple(modules),
            end_effector=end_effector,
            dimensions_mm=dimensions,
            script_steps=tuple(steps),
            notes=tuple(notes),
            configuration=configuration,
            required_motions=tuple(required_motions),
            capability_manifest=manifest,
        ),
        dropped,
    )


def _design_parameters(design) -> dict:
    """The ``parameters`` map of a design, in whatever shape
    the caller holds it: a :class:`PlatformDesign`, a wire dict,
    or an object with a ``parameters`` attribute. Anything else
    is no parameters."""
    if isinstance(design, PlatformDesign):
        params = design.parameters
    elif isinstance(design, dict):
        params = design.get("parameters")
    else:
        params = getattr(design, "parameters", None)
    return params if isinstance(params, dict) else {}


def _design_to_wire(design) -> Optional[dict]:
    """A design as the JSON object the Worker expects, or None
    when the caller did not hand over a design at all."""
    if isinstance(design, PlatformDesign):
        return design.to_dict()
    if isinstance(design, dict):
        return design
    return None


def validate_vary_payload(
    payload, original_design
) -> tuple[Optional[VaryOutcome], dict]:
    """Validate a whole ``/ai/vary`` reply against the ORIGINAL
    design's parameter ranges -- defence in depth, app side.

    Returns ``(outcome, dropped)``. ``outcome`` is None (the
    reply is ``invalid_response``, never applied) when:

    - the reply or its ``revised_plan`` / ``parameters`` is not
      an object;
    - the revised parameters are not exactly the original
      parameters (a parameter added or lost);
    - any revised value is not a number, or falls outside the
      original parameter's ``min`` / ``max``;
    - the applied changes do not match the revised plan: every
      parameter whose value changed must appear in
      ``applied_changes`` with the same ``to`` value, and every
      applied change must match a changed parameter.

    Malformed entries inside ``applied_changes`` /
    ``rejected_changes`` / ``watch_points`` are dropped and
    counted instead; the plan itself is what must be exact.
    """
    dropped = {"applied": 0, "rejected": 0, "watch_points": 0}
    original_params = _design_parameters(original_design)
    if not isinstance(payload, dict):
        return None, dropped
    revised = payload.get("revised_plan")
    if not isinstance(revised, dict):
        return None, dropped
    revised_params = revised.get("parameters")
    if not isinstance(revised_params, dict):
        return None, dropped
    if set(revised_params) != set(original_params):
        return None, dropped
    for name, spec in revised_params.items():
        if not isinstance(spec, dict):
            return None, dropped
        value = spec.get("value")
        if not _is_number(value):
            return None, dropped
        original = original_params[name]
        if not isinstance(original, dict):
            return None, dropped
        minimum = original.get("min")
        maximum = original.get("max")
        if _is_number(minimum) and float(value) < float(minimum):
            return None, dropped
        if _is_number(maximum) and float(value) > float(maximum):
            return None, dropped

    applied: list[AppliedChange] = []
    raw_applied = payload.get("applied_changes")
    if isinstance(raw_applied, list):
        for raw in raw_applied:
            if not isinstance(raw, dict):
                dropped["applied"] += 1
                continue
            parameter = raw.get("parameter")
            to_value = raw.get("to")
            from_value = raw.get("from")
            if (
                not isinstance(parameter, str)
                or parameter not in original_params
                or not _is_number(to_value)
                or not _is_number(from_value)
            ):
                dropped["applied"] += 1
                continue
            unit = raw.get("unit")
            applied.append(
                AppliedChange(
                    parameter=parameter,
                    from_value=from_value,
                    to_value=to_value,
                    unit=unit if isinstance(unit, str) else "",
                )
            )
    elif raw_applied is not None:
        dropped["applied"] += 1

    # The applied list must agree with the plan: exactly the
    # parameters whose value changed, with matching values.
    changed = {
        name
        for name, spec in revised_params.items()
        if _is_number(original_params[name].get("value"))
        and float(spec["value"]) != float(original_params[name]["value"])
    }
    # A changed parameter whose original value was not a number
    # cannot be compared -- the plan is not checkable, reject it.
    for name, spec in revised_params.items():
        if not _is_number(original_params[name].get("value")):
            return None, dropped
    if {change.parameter for change in applied} != changed:
        return None, dropped
    for change in applied:
        if float(change.to_value) != float(
            revised_params[change.parameter]["value"]
        ):
            return None, dropped
        if float(change.from_value) != float(
            original_params[change.parameter]["value"]
        ):
            return None, dropped

    rejected: list[RejectedChange] = []
    raw_rejected = payload.get("rejected_changes")
    if isinstance(raw_rejected, list):
        for raw in raw_rejected:
            if not isinstance(raw, dict):
                dropped["rejected"] += 1
                continue
            parameter = raw.get("parameter")
            reason = _clean_text(raw.get("reason"), _MAX_NOTES_CHARS)
            if not isinstance(parameter, str) or not parameter.strip() or reason is None:
                dropped["rejected"] += 1
                continue
            minimum = raw.get("min")
            maximum = raw.get("max")
            unit = raw.get("unit")
            rejected.append(
                RejectedChange(
                    parameter=parameter.strip(),
                    requested=raw.get("requested"),
                    reason=reason,
                    minimum=minimum if _is_number(minimum) else None,
                    maximum=maximum if _is_number(maximum) else None,
                    unit=unit if isinstance(unit, str) else "",
                )
            )
    elif raw_rejected is not None:
        dropped["rejected"] += 1

    expected_raw = payload.get("expected_results")
    expected_results = (
        expected_raw[:_MAX_EXPECTED_RESULTS_CHARS]
        if isinstance(expected_raw, str)
        else ""
    )
    watch_points: list[str] = []
    raw_watch = payload.get("watch_points")
    if isinstance(raw_watch, list):
        for raw in raw_watch:
            text = _clean_text(raw, _MAX_NOTES_CHARS)
            if text is None:
                dropped["watch_points"] += 1
                continue
            watch_points.append(text)
            if len(watch_points) >= _MAX_WATCH_POINTS:
                break
    elif raw_watch is not None:
        dropped["watch_points"] += 1

    return (
        VaryOutcome(
            revised_plan=revised,
            applied_changes=tuple(applied),
            rejected_changes=tuple(rejected),
            expected_results=expected_results,
            watch_points=tuple(watch_points),
        ),
        dropped,
    )


def validate_explain_payload(payload) -> Optional[str]:
    """Validate a whole ``/ai/explain`` reply: the answer must
    be a non-empty string of at most :data:`MAX_EXPLAIN_CHARS`
    characters. Anything else is None (``invalid_response``)."""
    if not isinstance(payload, dict):
        return None
    answer = payload.get("answer")
    if not isinstance(answer, str):
        return None
    answer = answer.strip()
    if not answer or len(answer) > MAX_EXPLAIN_CHARS:
        return None
    return answer


def validate_polish_payload(payload, requested_ids) -> tuple[dict, dict]:
    """Validate a whole ``/ai/polish-document`` reply.

    Returns ``(sections, dropped)`` where ``sections`` maps a
    requested section id to its polished text. A payload that
    is not an object with a ``sections`` list is malformed:
    ``({}, {"malformed": 1})``. Each item must be an object
    with a string ``id`` present in ``requested_ids`` and a
    string ``text`` that is non-empty after stripping and at
    most :data:`MAX_POLISH_CHARS` characters. Unknown ids,
    duplicate ids and invalid items are dropped and counted,
    never silently repaired.
    """
    if not isinstance(payload, dict) or not isinstance(
        payload.get("sections"), list
    ):
        return {}, {"malformed": 1}
    try:
        requested = set(requested_ids or [])
    except TypeError:
        requested = set()
    sections: dict[str, str] = {}
    dropped = {"unknown": 0, "duplicate": 0, "invalid": 0}
    for item in payload["sections"]:
        if not isinstance(item, dict):
            dropped["invalid"] += 1
            continue
        section_id = item.get("id")
        if not isinstance(section_id, str):
            dropped["invalid"] += 1
            continue
        if section_id not in requested:
            dropped["unknown"] += 1
            continue
        if section_id in sections:
            dropped["duplicate"] += 1
            continue
        text = item.get("text")
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > MAX_POLISH_CHARS
        ):
            dropped["invalid"] += 1
            continue
        sections[section_id] = text
    return sections, dropped


# ------------------------------------------------------------- results


def _plain_gate(station: str, status: str, attempts: int = 0) -> str:
    """The one-line gate status, in the checker's plain style.
    An exhausted ``unavailable`` names its attempt count: the
    station was retried (up to :data:`MAX_WORKER_ATTEMPTS`)
    and still did not answer -- never a silent loss."""
    if status == "not_set_up":
        return f"{station}: NOT SET UP — THE LOCAL RESULT STANDS"
    if status == "off":
        return f"{station}: OFF — THE LOCAL RESULT STANDS"
    if status == "no_frames":
        return (
            f"{station}: NO FRAMES COULD BE SAMPLED — "
            "THE LOCAL RESULT STANDS"
        )
    if status == "invalid_response":
        return (
            f"{station}: THE REPLY COULD NOT BE USED — "
            "THE LOCAL RESULT STANDS"
        )
    if status == "unreadable":
        return (
            f"{station}: THE VIDEO COULD NOT BE READ "
            "CLEARLY ENOUGH TO IDENTIFY THE PRACTICAL — "
            "THE LOCAL RESULT STANDS"
        )
    if status == "unavailable" and attempts:
        word = "ATTEMPT" if attempts == 1 else "ATTEMPTS"
        return (
            f"{station}: NOT AVAILABLE AFTER "
            f"{attempts} {word} — THE LOCAL RESULT STANDS"
        )
    return f"{station}: NOT AVAILABLE — THE LOCAL RESULT STANDS"


@dataclass
class AnalyseVideoResult:
    """The outcome of one ``/ai/analyse-video`` request.

    ``status`` is one of: ``ok``, ``not_set_up``, ``off``,
    ``unavailable``, ``invalid_response``,
    ``no_frames``, ``unreadable``. ``unreadable`` is the honest
    refusal: ``analysis`` is the cleared analysis (no content)
    carrying ``readability.readable == False`` and the plain
    reasons, so the UI/coordinator can show why and a stored
    record refuses in the generated-practical builder. The
    local result is official in every case.
    """

    status: str
    analysis: Optional[VideoAnalysis] = None
    dropped: dict = field(default_factory=dict)
    sampled_frames: int = 0
    provenance: str = PROVENANCE
    checked_at: str = ""
    attempts: int = 0

    def plain(self) -> str:
        """The one-line status, in the checker's plain style."""
        if self.status == "ok" and self.analysis is not None:
            dropped_total = sum(int(v) for v in self.dropped.values())
            line = (
                "VIDEO ANALYSIS: COMPLETE — "
                f"{len(self.analysis.apparatus)} APPARATUS, "
                f"{len(self.analysis.materials)} MATERIALS, "
                f"{len(self.analysis.actions)} ACTIONS IDENTIFIED"
            )
            if dropped_total:
                line += f"; {dropped_total} DROPPED AS UNUSABLE"
            return line + "; THE LOCAL RESULT STANDS"
        if self.status == "unreadable" and self.analysis is not None:
            reasons = " ".join(self.analysis.readability.reasons)
            line = (
                "VIDEO ANALYSIS: THE VIDEO COULD NOT "
                "BE READ CLEARLY ENOUGH TO IDENTIFY THE PRACTICAL"
            )
            if reasons:
                line += f" — {reasons}"
            return line + "; THE LOCAL RESULT STANDS"
        return _plain_gate("VIDEO ANALYSIS", self.status, self.attempts)

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "provenance": self.provenance,
            "analysis": self.analysis.to_dict() if self.analysis else None,
            "dropped": dict(self.dropped),
            "sampled_frames": self.sampled_frames,
            "checked_at": self.checked_at,
            "attempts": self.attempts,
        }


@dataclass
class DesignResult:
    """The outcome of one ``/ai/design`` request.

    ``status`` is one of: ``ok``, ``not_set_up``, ``off``,
    ``unavailable``, ``invalid_response``.
    """

    status: str
    design: Optional[PlatformDesign] = None
    dropped: dict = field(default_factory=dict)
    provenance: str = PROVENANCE
    checked_at: str = ""
    attempts: int = 0

    def plain(self) -> str:
        """The one-line status, in the checker's plain style."""
        if self.status == "ok" and self.design is not None:
            dropped_total = sum(int(v) for v in self.dropped.values())
            line = (
                "DESIGN: COMPLETE — "
                f"{len(self.design.modules)} MODULES, "
                f"{len(self.design.script_steps)} SCRIPT STEPS"
            )
            if dropped_total:
                line += f"; {dropped_total} DROPPED AS UNUSABLE"
            return line + "; THE LOCAL RESULT STANDS"
        return _plain_gate("DESIGN", self.status, self.attempts)

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "provenance": self.provenance,
            "design": self.design.to_dict() if self.design else None,
            "dropped": dict(self.dropped),
            "checked_at": self.checked_at,
            "attempts": self.attempts,
        }


@dataclass
class VaryResult:
    """The outcome of one ``/ai/vary`` request.

    ``status`` is one of: ``ok``, ``not_set_up``, ``off``,
    ``unavailable``, ``invalid_response``. A revised
    plan is only ever returned on ``ok`` -- an out-of-range
    value in the reply is ``invalid_response`` and nothing from
    it is applied.
    """

    status: str
    outcome: Optional[VaryOutcome] = None
    dropped: dict = field(default_factory=dict)
    provenance: str = PROVENANCE
    checked_at: str = ""
    attempts: int = 0

    def plain(self) -> str:
        """The one-line status, in the checker's plain style."""
        if self.status == "ok" and self.outcome is not None:
            return (
                "VARY: COMPLETE — "
                f"{len(self.outcome.applied_changes)} CHANGES APPLIED, "
                f"{len(self.outcome.rejected_changes)} REJECTED; "
                "THE LOCAL RESULT STANDS"
            )
        return _plain_gate("VARY", self.status, self.attempts)

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "provenance": self.provenance,
            "outcome": self.outcome.to_dict() if self.outcome else None,
            "dropped": dict(self.dropped),
            "checked_at": self.checked_at,
            "attempts": self.attempts,
        }


@dataclass
class ExplainResult:
    """The outcome of one ``/ai/explain`` request.

    ``status`` is one of: ``ok``, ``not_set_up``, ``off``,
    ``unavailable``, ``invalid_response``.
    """

    status: str
    answer: str = ""
    label: str = EXPLAIN_LABEL
    provenance: str = PROVENANCE
    checked_at: str = ""
    attempts: int = 0

    def plain(self) -> str:
        """The one-line status, in the checker's plain style."""
        if self.status == "ok":
            return "ANSWER READY"
        return _plain_gate("EXPLAIN", self.status, self.attempts)

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "provenance": self.provenance,
            "answer": self.answer,
            "label": self.label,
            "checked_at": self.checked_at,
            "attempts": self.attempts,
        }


@dataclass
class PolishResult:
    """The outcome of one ``/ai/polish-document`` request.

    ``status`` is one of: ``ok``, ``not_set_up``, ``off``,
    ``unavailable``, ``invalid_response``,
    ``no_sections``. Nothing is applied until the user
    approves the polished text; the local document stands in
    every other case.

    Copy rule: this feature's user-facing wording never names
    the underlying model -- the product calls it "our cloud AI
    service" -- so :meth:`plain` does NOT use ``_plain_gate``
    (which carries the forbidden word).
    """

    status: str
    sections: dict = field(default_factory=dict)
    dropped: dict = field(default_factory=dict)
    provenance: str = PROVENANCE
    checked_at: str = ""
    attempts: int = 0

    def plain(self) -> str:
        """The one-line status, in plain style."""
        if self.status == "ok":
            return (
                "FINAL TOUCHES — POLISHED TEXT READY — "
                f"{len(self.sections)} SECTIONS; NOTHING IS APPLIED "
                "UNTIL YOU APPROVE IT"
            )
        if self.status == "not_set_up":
            return (
                "FINAL TOUCHES — NOT SET UP — THE SERVICE "
                "IS NOT CONNECTED IN THIS COPY"
            )
        if self.status == "off":
            return "FINAL TOUCHES — TURNED OFF"
        if self.status == "unavailable":
            attempts = (
                f" AFTER {self.attempts} "
                f"{'ATTEMPT' if self.attempts == 1 else 'ATTEMPTS'}"
                if self.attempts
                else ""
            )
            return (
                "FINAL TOUCHES — THE SERVICE DID NOT "
                f"ANSWER{attempts} — YOUR LOCAL DOCUMENT STANDS"
            )
        if self.status == "invalid_response":
            return (
                "FINAL TOUCHES — THE SERVICE SENT BACK TEXT THE APP "
                "COULD NOT USE — YOUR LOCAL DOCUMENT STANDS"
            )
        if self.status == "no_sections":
            return "FINAL TOUCHES — THIS BLUEPRINT HAS NO POLISHABLE TEXT"
        return (
            "FINAL TOUCHES — THE SERVICE DID NOT ANSWER — "
            "YOUR LOCAL DOCUMENT STANDS"
        )

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "provenance": self.provenance,
            "sections": dict(self.sections),
            "dropped": dict(self.dropped),
            "checked_at": self.checked_at,
            "attempts": self.attempts,
        }


# ------------------------------------------------------------- clients


class AnalyseVideoClient:
    """One POST of sampled frames to ``/ai/analyse-video``.
    Never raises: every transport failure is ``unavailable``,
    and every reply passes through the strict validator."""

    def __init__(
        self,
        url: str,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        opener: Optional[Callable] = None,
        token_provider: Optional[Callable[[], Optional[str]]] = None,
        sleep: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.timeout_s = timeout_s
        self._opener = opener or urllib.request.urlopen
        self.token_provider = token_provider
        self._sleep = sleep or time.sleep

    def analyse(
        self,
        frames,
        duration_s: float,
        hints: Optional[str] = None,
    ) -> AnalyseVideoResult:
        stamp = _stamp()
        frames = list(frames or [])
        if not frames:
            return AnalyseVideoResult(status="no_frames", checked_at=stamp)
        if not _is_number(duration_s) or float(duration_s) <= 0:
            return AnalyseVideoResult(
                status="invalid_response",
                sampled_frames=len(frames),
                checked_at=stamp,
            )
        wire_frames: list[dict] = []
        for frame in frames:
            if isinstance(frame, SampledFrame):
                wire_frames.append(frame.to_wire())
            elif (
                isinstance(frame, dict)
                and _is_number(frame.get("t"))
                and isinstance(frame.get("jpeg_b64"), str)
            ):
                wire_frames.append(
                    {"t": float(frame["t"]), "jpeg_b64": frame["jpeg_b64"]}
                )
            else:
                return AnalyseVideoResult(
                    status="invalid_response",
                    sampled_frames=len(frames),
                    checked_at=stamp,
                )
        payload: dict = {
            "duration_s": float(duration_s),
            "frames": wire_frames,
        }
        if hints is not None:
            payload["hints"] = str(hints)[:500]
        body, attempts = _post_json_with_attempts(
            self.url,
            ANALYSE_VIDEO_ROUTE,
            payload,
            self.timeout_s,
            self._opener,
            self.token_provider,
            self._sleep,
        )
        if body is None:
            return AnalyseVideoResult(
                status="unavailable",
                sampled_frames=len(frames),
                checked_at=stamp,
                attempts=attempts,
            )
        analysis, dropped = validate_analyse_video_payload(
            body, float(duration_s)
        )
        if analysis is None:
            return AnalyseVideoResult(
                status="invalid_response",
                dropped=dropped,
                sampled_frames=len(frames),
                checked_at=stamp,
            )
        if not analysis.readability.readable:
            return AnalyseVideoResult(
                status="unreadable",
                analysis=analysis,
                dropped=dropped,
                sampled_frames=len(frames),
                checked_at=stamp,
            )
        return AnalyseVideoResult(
            status="ok",
            analysis=analysis,
            dropped=dropped,
            sampled_frames=len(frames),
            checked_at=stamp,
            attempts=attempts,
        )


class DesignClient:
    """One POST of a video analysis to ``/ai/design``. Never
    raises: every transport failure is ``unavailable``, and
    every reply passes through the strict validator."""

    def __init__(
        self,
        url: str,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        opener: Optional[Callable] = None,
        token_provider: Optional[Callable[[], Optional[str]]] = None,
        sleep: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.timeout_s = timeout_s
        self._opener = opener or urllib.request.urlopen
        self.token_provider = token_provider
        self._sleep = sleep or time.sleep

    def design(
        self,
        analysis,
        practical_family: Optional[str] = None,
    ) -> DesignResult:
        stamp = _stamp()
        if isinstance(analysis, VideoAnalysis):
            analysis_wire = analysis.to_dict()
        elif isinstance(analysis, dict):
            analysis_wire = analysis
        else:
            return DesignResult(status="invalid_response", checked_at=stamp)
        payload: dict = {"analysis": analysis_wire}
        if isinstance(practical_family, str) and practical_family.strip():
            payload["practical_family"] = practical_family.strip()[:100]
        body, attempts = _post_json_with_attempts(
            self.url,
            DESIGN_ROUTE,
            payload,
            self.timeout_s,
            self._opener,
            self.token_provider,
            self._sleep,
        )
        if body is None:
            return DesignResult(
                status="unavailable", checked_at=stamp, attempts=attempts
            )
        design, dropped = validate_design_payload(body)
        if design is None:
            return DesignResult(
                status="invalid_response", dropped=dropped, checked_at=stamp
            )
        return DesignResult(
            status="ok",
            design=design,
            dropped=dropped,
            checked_at=stamp,
            attempts=attempts,
        )


class VaryClient:
    """One POST of a design plus changes to ``/ai/vary``. Never
    raises: every transport failure is ``unavailable``, and
    every reply is re-validated against the ORIGINAL design's
    ranges before anything from it is returned."""

    def __init__(
        self,
        url: str,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        opener: Optional[Callable] = None,
        token_provider: Optional[Callable[[], Optional[str]]] = None,
        sleep: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.timeout_s = timeout_s
        self._opener = opener or urllib.request.urlopen
        self.token_provider = token_provider
        self._sleep = sleep or time.sleep

    def vary(self, design, changes: dict) -> VaryResult:
        stamp = _stamp()
        design_wire = _design_to_wire(design)
        if design_wire is None:
            return VaryResult(status="invalid_response", checked_at=stamp)
        if not isinstance(changes, dict) or not changes:
            return VaryResult(status="invalid_response", checked_at=stamp)
        body, attempts = _post_json_with_attempts(
            self.url,
            VARY_ROUTE,
            {"design": design_wire, "changes": changes},
            self.timeout_s,
            self._opener,
            self.token_provider,
            self._sleep,
        )
        if body is None:
            return VaryResult(
                status="unavailable", checked_at=stamp, attempts=attempts
            )
        outcome, dropped = validate_vary_payload(body, design)
        if outcome is None:
            return VaryResult(
                status="invalid_response", dropped=dropped, checked_at=stamp
            )
        return VaryResult(
            status="ok",
            outcome=outcome,
            dropped=dropped,
            checked_at=stamp,
            attempts=attempts,
        )


class ExplainClient:
    """One POST of a question to ``/ai/explain``. Never raises:
    every transport failure is ``unavailable``, and an answer
    outside the contract is ``invalid_response``."""

    def __init__(
        self,
        url: str,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        opener: Optional[Callable] = None,
        token_provider: Optional[Callable[[], Optional[str]]] = None,
        sleep: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.timeout_s = timeout_s
        self._opener = opener or urllib.request.urlopen
        self.token_provider = token_provider
        self._sleep = sleep or time.sleep

    def explain(
        self,
        question: str,
        context=None,
    ) -> ExplainResult:
        stamp = _stamp()
        if (
            not isinstance(question, str)
            or not question.strip()
            or len(question) > MAX_QUESTION_CHARS
        ):
            return ExplainResult(status="invalid_response", checked_at=stamp)
        if context is not None and not isinstance(context, dict):
            return ExplainResult(status="invalid_response", checked_at=stamp)
        payload: dict = {"question": question.strip()}
        if isinstance(context, dict):
            payload["context"] = context
        body, attempts = _post_json_with_attempts(
            self.url,
            EXPLAIN_ROUTE,
            payload,
            self.timeout_s,
            self._opener,
            self.token_provider,
            self._sleep,
        )
        if body is None:
            return ExplainResult(
                status="unavailable", checked_at=stamp, attempts=attempts
            )
        answer = validate_explain_payload(body)
        if answer is None:
            return ExplainResult(status="invalid_response", checked_at=stamp)
        return ExplainResult(
            status="ok", answer=answer, checked_at=stamp, attempts=attempts
        )


class PolishDocumentClient:
    """One POST of prose sections to ``/ai/polish-document``.
    Never raises: every transport failure is ``unavailable``,
    and every reply passes through the strict validator."""

    def __init__(
        self,
        url: str,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        opener: Optional[Callable] = None,
        token_provider: Optional[Callable[[], Optional[str]]] = None,
        sleep: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.timeout_s = timeout_s
        self._opener = opener or urllib.request.urlopen
        self.token_provider = token_provider
        self._sleep = sleep or time.sleep

    def polish(self, sections) -> PolishResult:
        stamp = _stamp()
        if not sections:
            return PolishResult(status="no_sections", checked_at=stamp)
        if not isinstance(sections, (list, tuple)) or not (
            1 <= len(sections) <= MAX_POLISH_SECTIONS
        ):
            return PolishResult(status="invalid_response", checked_at=stamp)
        wire_sections: list[dict] = []
        requested_ids: list[str] = []
        for item in sections:
            if not isinstance(item, dict):
                return PolishResult(
                    status="invalid_response", checked_at=stamp
                )
            section_id = item.get("id")
            text = item.get("text")
            if (
                not isinstance(section_id, str)
                or not section_id.strip()
                or not isinstance(text, str)
            ):
                return PolishResult(
                    status="invalid_response", checked_at=stamp
                )
            title = item.get("title")
            wire_sections.append(
                {
                    "id": section_id,
                    "title": title if isinstance(title, str) else "",
                    "text": text,
                }
            )
            requested_ids.append(section_id)
        body, attempts = _post_json_with_attempts(
            self.url,
            POLISH_DOCUMENT_ROUTE,
            {"sections": wire_sections},
            self.timeout_s,
            self._opener,
            self.token_provider,
            self._sleep,
        )
        if body is None:
            return PolishResult(
                status="unavailable", checked_at=stamp, attempts=attempts
            )
        polished, dropped = validate_polish_payload(body, requested_ids)
        if not polished:
            return PolishResult(
                status="invalid_response", dropped=dropped, checked_at=stamp
            )
        return PolishResult(
            status="ok",
            sections=polished,
            dropped=dropped,
            checked_at=stamp,
            attempts=attempts,
        )


def build_station_clients(
    url: str,
    opener: Optional[Callable] = None,
    token_provider: Optional[Callable[[], Optional[str]]] = None,
    sleep: Optional[Callable[[float], None]] = None,
) -> tuple[AnalyseVideoClient, DesignClient, VaryClient, ExplainClient]:
    """The four station clients over one Worker address, sharing
    one opener and one token provider. ``sleep`` is the retry
    backoff sleeper passed to each client (tests pass a no-op)."""
    return (
        AnalyseVideoClient(url, opener=opener, token_provider=token_provider, sleep=sleep),
        DesignClient(url, opener=opener, token_provider=token_provider, sleep=sleep),
        VaryClient(url, opener=opener, token_provider=token_provider, sleep=sleep),
        ExplainClient(url, opener=opener, token_provider=token_provider, sleep=sleep),
    )


# ------------------------------------------------------------- service


class MuseStationsService:
    """The gated stations path: the toggle and the shared daily
    usage counter come from the :class:`~mimforge.checker.CheckerService`
    (the same counter the checker and the fallback visuals
    draw from); the four clients do the calls. Only a
    completed call (status ``ok``) counts towards the usage
    count. There is no cap (Prince, 2026-12-11).

    Clients may be injected (tests); otherwise one of each is
    built over the checker client's Worker URL. A
    ``token_provider`` given here is passed to any client built
    this way.
    """

    def __init__(
        self,
        checker_service: Optional[CheckerService],
        analyse_client: Optional[AnalyseVideoClient] = None,
        design_client: Optional[DesignClient] = None,
        vary_client: Optional[VaryClient] = None,
        explain_client: Optional[ExplainClient] = None,
        polish_client: Optional[PolishDocumentClient] = None,
        token_provider: Optional[Callable[[], Optional[str]]] = None,
    ) -> None:
        self.checker_service = checker_service
        self.token_provider = token_provider
        url = None
        if (
            checker_service is not None
            and checker_service.client is not None
        ):
            url = checker_service.client.url

        def _build(cls, given):
            if given is not None:
                return given
            if url:
                return cls(url, token_provider=token_provider)
            return None

        self.analyse_client = _build(AnalyseVideoClient, analyse_client)
        self.design_client = _build(DesignClient, design_client)
        self.vary_client = _build(VaryClient, vary_client)
        self.explain_client = _build(ExplainClient, explain_client)
        self.polish_client = _build(PolishDocumentClient, polish_client)

    @property
    def configured(self) -> bool:
        """True when all four station clients are present."""
        return (
            self.analyse_client is not None
            and self.design_client is not None
            and self.vary_client is not None
            and self.explain_client is not None
        )

    # -- gating ------------------------------------------------------

    def _gate(self, client) -> Optional[str]:
        """The gate status, or None when the call may proceed:
        toggle off first, then unconfigured -- the checker's own
        order. There is no cap (Prince, 2026-12-11)."""
        service = self.checker_service
        if service is not None and not service.enabled:
            return "off"
        if service is None or client is None:
            return "not_set_up"
        return None

    def _finish(self, result):
        """Count a completed call towards the shared usage count."""
        if (
            result.status == "ok"
            and self.checker_service is not None
        ):
            self.checker_service.record_completed_call()
        return result

    # -- stations ----------------------------------------------------

    def analyse_video(
        self,
        video_path=None,
        *,
        sampled_frames=None,
        duration_s: Optional[float] = None,
        hints: Optional[str] = None,
        sample_interval_s: float = SAMPLE_INTERVAL_S,
    ) -> AnalyseVideoResult:
        """Analyse a video's sampled frames.

        With ``video_path``, frames are sampled locally first
        (:func:`assisted_analysis.sample_frames`); callers that
        already hold sampled frames may pass ``sampled_frames``
        with ``duration_s`` instead. Sending frames
        off-computer is the caller's decision (a future UI
        button); this method never sends on its own initiative
        beyond the call itself.
        """
        stamp = _stamp()
        frames = sampled_frames
        if frames is None:
            if video_path is None:
                return AnalyseVideoResult(status="no_frames", checked_at=stamp)
            from .perception import probe_video

            info = probe_video(video_path)
            duration_s = info.duration_s
            frames = sample_frames(video_path, interval_s=sample_interval_s)
        if not frames:
            return AnalyseVideoResult(status="no_frames", checked_at=stamp)
        if duration_s is None:
            duration_s = max(_frame_time(frame) for frame in frames)
        gate = self._gate(self.analyse_client)
        if gate is not None:
            return AnalyseVideoResult(
                status=gate, sampled_frames=len(frames), checked_at=stamp
            )
        return self._finish(
            self.analyse_client.analyse(frames, float(duration_s), hints)
        )

    def design(
        self,
        analysis,
        practical_family: Optional[str] = None,
    ) -> DesignResult:
        """Configure the standard platform from a video analysis
        (a :class:`VideoAnalysis` or its wire dict)."""
        stamp = _stamp()
        gate = self._gate(self.design_client)
        if gate is not None:
            return DesignResult(status=gate, checked_at=stamp)
        return self._finish(
            self.design_client.design(analysis, practical_family)
        )

    def vary(self, design, changes: dict) -> VaryResult:
        """Revise a design by the requested changes. ``design``
        is a :class:`PlatformDesign` or its wire dict, carrying
        its ``parameters``; the reply is re-validated against
        those parameters' ranges before anything is returned."""
        stamp = _stamp()
        gate = self._gate(self.vary_client)
        if gate is not None:
            return VaryResult(status=gate, checked_at=stamp)
        return self._finish(self.vary_client.vary(design, changes))

    def explain(
        self,
        question: str,
        context=None,
    ) -> ExplainResult:
        """Answer a question from the current project context."""
        stamp = _stamp()
        gate = self._gate(self.explain_client)
        if gate is not None:
            return ExplainResult(status=gate, checked_at=stamp)
        return self._finish(self.explain_client.explain(question, context))

    def polish_document(self, sections) -> PolishResult:
        """Polish a blueprint's prose sections. Nothing is
        applied by this call -- the caller shows the polished
        text for approval first."""
        stamp = _stamp()
        gate = self._gate(self.polish_client)
        if gate is not None:
            return PolishResult(status=gate, checked_at=stamp)
        return self._finish(self.polish_client.polish(sections))


def _frame_time(frame) -> float:
    """The timestamp of a sampled frame, in either shape the
    service accepts: a :class:`SampledFrame` or a wire dict."""
    if isinstance(frame, SampledFrame):
        return float(frame.t)
    if isinstance(frame, dict) and _is_number(frame.get("t")):
        return float(frame["t"])
    return 0.0


# ------------------------------------------------------------- vary ranges
#
# design_parameters_from_gantry builds the parameter dict the
# /ai/vary route needs -- {name: {value, min, max, unit}} -- from
# a GantryParameters plus template data. Every bound is derived,
# never invented:
#
# - span: must exceed twice the section (GantryParameters
#   validation), so min = 2 x section; no honest maximum, so
#   max is None.
# - height: must clear the longest suspension length plus the
#   beam section (the parameter's own documented rule), so
#   min = longest suspension + section; no honest maximum.
# - section: span must exceed twice the section, so
#   max = span / 2; no honest minimum.
# - base depth: must exceed the section, so min = section.
# - carriage width: the carriage must fit between the uprights
#   at centre, so max = span - 2 x section.
# - carriage height: the spool centre must stay above the bench,
#   so max = height - spool radius.
# - spool radius: same fit, so max = height - carriage height.
# - carriage position: it must fit between the uprights, so the
#   range is +/- (span/2 - section - carriage width/2).
# - suspension length: the range this configuration serves
#   (GantryParameters.suspension_range_mm), narrowed by the
#   template's own measured-length column when the template
#   carries one.
#
# A parameter with no bound on either side is omitted: its range
# cannot be stated honestly. A bound of None means that side is
# unbounded -- the Worker treats a missing bound as no limit on
# that side.

_GANTRY_FIELDS = (
    "span_mm",
    "height_mm",
    "section_mm",
    "base_depth_mm",
    "foot_height_mm",
    "carriage_width_mm",
    "carriage_height_mm",
    "spool_radius_mm",
    "spool_length_mm",
    "carriage_x_mm",
    "suspension_range_mm",
)


def _template_length_range_mm(template_data) -> Optional[tuple[float, float]]:
    """The min/max of a template's measured-length column, in
    mm, or None when the template carries no such column.

    The column is found generically: an observation column
    whose key is the length variable (``L`` with a unit suffix)
    and whose unit is cm, m or mm, with numeric rows. The first
    such column wins; its rows give the range.
    """
    if template_data is None:
        return None
    spec = None
    if isinstance(template_data, dict):
        spec = template_data.get("observation_spec")
    else:
        spec = getattr(template_data, "observation_spec", None)
    if not isinstance(spec, dict):
        return None
    columns = spec.get("columns")
    rows = spec.get("rows")
    if not isinstance(columns, list) or not isinstance(rows, list):
        return None
    for column in columns:
        if not isinstance(column, dict):
            continue
        key = column.get("key")
        unit = column.get("unit")
        if not isinstance(key, str) or not isinstance(unit, str):
            continue
        key_norm = key.strip().lower()
        if key_norm != "l" and not key_norm.startswith("l_"):
            continue
        factor = {"cm": 10.0, "m": 1000.0, "mm": 1.0}.get(unit.strip().lower())
        if factor is None:
            continue
        values = [
            float(row[key]) * factor
            for row in rows
            if isinstance(row, dict) and _is_number(row.get(key))
        ]
        if values:
            return (min(values), max(values))
    return None


def design_parameters_from_gantry(params, template_data=None) -> dict:
    """The ``{name: {value, min, max, unit}}`` parameter dict
    for ``/ai/vary``, from a :class:`GantryParameters` (or a
    dict of its fields) plus optional template data.

    Ranges come from the template's own measurement table where
    present (the suspension length is narrowed to the
    template's measured-length range), else from the
    parameters' physical meaning as documented above. A
    parameter that cannot be bounded on either side is omitted
    -- foot height and spool length carry only a positivity
    rule, which is not a range.
    """
    if isinstance(params, dict):
        defaults = GantryParameters()
        values = {
            name: params.get(name, getattr(defaults, name))
            for name in _GANTRY_FIELDS
        }
    elif isinstance(params, GantryParameters):
        values = {name: getattr(params, name) for name in _GANTRY_FIELDS}
    else:
        raise TypeError(
            "design_parameters_from_gantry needs a GantryParameters "
            f"or a dict of its fields; got {type(params).__name__}"
        )
    span = float(values["span_mm"])
    height = float(values["height_mm"])
    section = float(values["section_mm"])
    base_depth = float(values["base_depth_mm"])
    carriage_width = float(values["carriage_width_mm"])
    carriage_height = float(values["carriage_height_mm"])
    spool_radius = float(values["spool_radius_mm"])
    carriage_x = float(values["carriage_x_mm"])
    suspension_range = values["suspension_range_mm"]
    try:
        susp_low, susp_high = (float(suspension_range[0]), float(suspension_range[1]))
    except (TypeError, ValueError, IndexError):
        susp_low, susp_high = (500.0, 1000.0)

    susp_low_final, susp_high_final = susp_low, susp_high
    template_range = _template_length_range_mm(template_data)
    if template_range is not None:
        narrowed_low = max(susp_low, template_range[0])
        narrowed_high = min(susp_high, template_range[1])
        if narrowed_low <= narrowed_high:
            susp_low_final, susp_high_final = narrowed_low, narrowed_high

    carriage_travel = span / 2.0 - section - carriage_width / 2.0

    candidates: dict[str, dict] = {
        "span_mm": {
            "value": span,
            "min": 2.0 * section,
            "max": None,
            "unit": "mm",
        },
        "height_mm": {
            "value": height,
            "min": susp_high + section,
            "max": None,
            "unit": "mm",
        },
        "section_mm": {
            "value": section,
            "min": None,
            "max": span / 2.0,
            "unit": "mm",
        },
        "base_depth_mm": {
            "value": base_depth,
            "min": section,
            "max": None,
            "unit": "mm",
        },
        "carriage_width_mm": {
            "value": carriage_width,
            "min": None,
            "max": span - 2.0 * section,
            "unit": "mm",
        },
        "carriage_height_mm": {
            "value": carriage_height,
            "min": None,
            "max": height - spool_radius,
            "unit": "mm",
        },
        "spool_radius_mm": {
            "value": spool_radius,
            "min": None,
            "max": height - carriage_height,
            "unit": "mm",
        },
        "carriage_x_mm": {
            "value": carriage_x,
            "min": -carriage_travel,
            "max": carriage_travel,
            "unit": "mm",
        },
        "suspension_length_mm": {
            "value": (susp_low_final + susp_high_final) / 2.0,
            "min": susp_low_final,
            "max": susp_high_final,
            "unit": "mm",
        },
    }
    parameters: dict[str, dict] = {}
    for name, spec in candidates.items():
        minimum = spec["min"]
        maximum = spec["max"]
        if minimum is None and maximum is None:
            continue  # unboundable on both sides: omitted, not invented
        if (
            minimum is not None
            and maximum is not None
            and not minimum < maximum
        ):
            continue  # degenerate bounds: omitted, not invented
        parameters[name] = spec
    return parameters
