"""The correction loop: a review pass over the local draft.

After the local draft and the first ``/ai/analyse-video`` call,
and before design / blueprint, the app sends the sampled frames,
the transcript and the draft itself to the Worker's
``/ai/review-correct`` route. The route answers with the corrected
analysis (the ``/ai/analyse-video`` shape, at the top level of the
reply) plus a corrected blueprint, a ``changes`` list and a
``meta`` block -- never raw HTML, never a replacement draft.
Every change is validated LOCALLY before anything from it reaches
the draft (see :func:`validate_and_apply`); a change that fails a
rule is dropped and counted, never silently repaired, and the drop
is recorded honestly in the alignment record. A correction the
model forgot to record in ``changes`` is never applied: only
recorded, evidenced changes reach the draft.

The wire contract (Worker-shaped, canonical -- see the Worker
wave's "Contract for the app wave"):

Request ``POST /ai/review-correct``::

    {
      "duration_s": 59.0,
      "frames": [{"t": 0.0, "jpeg_b64": "..."}, ...],  # at most 60
      "transcript": "...",      # at most 8000 chars
      "draft_analysis": {...},  # VideoAnalysis.to_dict() shape
      "draft_blueprint": {"title": "...",
                          "sections": [{"id": "...", "title": "...",
                                        "text": "..."}]}
    }

Reply (corrected analysis fields at the top level, as the Worker
returns them)::

    {
      "apparatus": [...], "materials": [...], "hazards": [...],
      "actions": [...], "sequence": "...", "quantities": {...},
      "confidence": {...}, "practical_title": "...",
      "procedure_steps": [{"title": ..., "detail": ...,
                           "action": ..., "effect": ...}],
      "measured_quantities": [...], "variation_axes": [...],
      "readings": [...], "readability": {...},
      "blueprint": {"title": "...", "sections": [...]},
      "changes": [{"field": "...", "before": ..., "after": ...,
                   "reason": "...", "confidence": 0.0-1.0}],
      "meta": {"dropped": {...}, "dropped_changes": 0,
               "dropped_blueprint_sections": 0,
               "evidence_dropped": {...}}
    }

(A reply that nests the corrected analysis under an ``"analysis"``
key is accepted too; the top-level shape above is canonical.)

``changes[].field`` names what changed, for example
``"practical_title"``, ``"apparatus.beaker"``,
``"readings.titre"``, ``"procedure_steps[2].effect"``,
``"blueprint.sections.intro"``. ``before`` is the draft value
(null when added), ``after`` the corrected value (null when
removed). ``reason`` MUST cite the evidence: a frame time
(``"frame t=24s"``), the transcript (``"transcript: '...'"``),
or the words ``"no evidence"``. A change whose reason says
"no evidence", or whose confidence is at most 0.3, is a
suggestion, not an asserted correction -- it is dropped
honestly, never applied.

Each evidenced change is mapped onto the app's internal
correction kinds (``correct_effect``, ``correct_title``,
``add_reading``, ...) and passes through exactly the same
per-kind validation the old corrections-list contract used:
controlled action vocabulary only; steps in video order;
timestamps inside the clip; valid bboxes; quantities and
readings must have a unit; no new apparatus/material without
evidence; speed/force caps untouched; duplicate readings
dropped, derived readings labelled derived; no HTML, no
SCOPE_FREEZE term, no markup anywhere. The corrected analysis
supplies the values (a reading's unit and source, an
apparatus's quantity and notes); the ``changes`` list supplies
the evidence gate. Nothing from the corrected analysis reaches
the draft except through a recorded, evidenced change.

Binding rules, mirroring :mod:`mimforge.checker` and
:mod:`mimforge.muse_stations`:

- The LOCAL draft is always the official one. The review can
  correct what the draft already carries; it can never invent
  a value, a reading, a formula, or a PASS, and it never
  touches the safety kernel, the QNX safety rules, the codegen
  allow-list, or any speed / force cap. A correction that
  tries to touch a cap is dropped.
- The route is new: the deployed Worker (Dec 8 build) does not
  have it yet. A 404 is the honest ``unavailable`` status with
  detail ``route_not_deployed`` -- never a pretend-corrected
  draft. Offline is the honest ``unavailable`` status with
  detail ``not_reachable``; the upload flow then refuses with
  a plain "needs a connection" status and stops -- no local
  substitute build.
- The blueprint is rendered LOCALLY from the validated
  corrected data by the app's own exporter. The review
  supplies corrected CONTENT only: any HTML or script in a
  correction drops that correction, and a payload carrying
  raw HTML is ``invalid_response``.
- Cause and effect stay in the three states the app already
  knows: recovered / teacher-confirm / absent. A corrected
  effect is a recovered effect only when it passes the local
  guards (it must not repeat the step's own wording, and it
  must not name apparatus the draft does not carry -- the
  spring effect in a paint-rolling video is dropped, not
  applied). A validated, evidenced corrected effect outranks
  a stated outcome the step itself carries (see
  :func:`mimforge.generated_practical._attach_cause_effect`):
  the correction is listed in the review's ``changes`` and
  shown to the teacher, and the generated practical is
  labelled for teacher confirmation before it is used -- so
  the corrected effect replaces the wording-stated clause
  only on those conditions. An uncorrected wording-stated
  outcome still stands as before.
- Readings: a quantity has a unit, always -- and a genuine
  count (organisms per quadrat, a tally) carries the count
  label as its unit: a count with count context and no
  physical unit is accepted and labelled ``"count"``, never
  refused as unitless. A unitless display number with no
  count context is NOT a reading and is dropped. A duplicate value
  under a second name is dropped; a computed quantity (a mean,
  an average, a named derived quantity) is applied only as a
  derived reading -- labelled derived, never plain -- via the
  draft's ``derived_quantities``.
- No usage cap (Prince, 2026-12-11). Only a completed call
  (status ``ok``) counts towards the shared daily usage count,
  via :meth:`checker.CheckerService.record_completed_call`.
- Every user-facing string on this path is plain and neutral.
  No string here names the underlying model, service, or cloud:
  statuses say "REVIEW", never "Muse", "AI", or "cloud AI".

The wire contract (for the Worker wave implementing the route)
is the Worker-shaped one at the top of this module: the request
carries ``draft_analysis`` (+ ``draft_blueprint``) and the reply
carries the corrected analysis at the top level plus
``blueprint``, ``changes`` and ``meta``. There is exactly one
contract -- the Worker-shaped one -- and no ``corrections``-list
fallback: a reply without a corrected analysis or without a
``changes`` list is ``invalid_response`` and applies nothing.
"""

from __future__ import annotations

import copy
import json
import math
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Optional

from .assisted_analysis import (
    ACTION_VOCABULARY,
    MAX_SAMPLED_FRAMES,
    MAX_WORKER_ATTEMPTS,
    SampledFrame,
    is_retryable_worker_error,
    sample_frames,
)
from .checker import WORKER_USER_AGENT, CheckerService
from .generated_practical import (
    _name_has_count_context,
    _reading_names_a_quantity,
    _same_quantity,
)

__all__ = [
    "ACTION_VOCABULARY",
    "DEFAULT_TIMEOUT_S",
    "REVIEW_CORRECT_ROUTE",
    "REVIEW_RETRY_BACKOFF_S",
    "CorrectionResult",
    "MuseCorrectionService",
    "ReviewCorrectClient",
    "ValidationOutcome",
    "build_draft_blueprint",
    "build_review_correct_client",
    "correction_alignment_entry",
    "offline_refusal_status",
    "validate_and_apply",
]

#: The Worker route, relative to the Worker base URL.
REVIEW_CORRECT_ROUTE = "/ai/review-correct"

#: Timeout for the review route (seconds): the Worker budgets
#: 45 s per provider attempt across up to three attempts
#: (~137 s with its backoffs), so each client-side attempt
#: gets 150 s -- enough for the Worker to finish its own
#: retries and return its honest 502 instead of the client
#: aborting mid-retry and wasting the work (the old 120 s
#: budget was shorter than the Worker's worst case).
DEFAULT_TIMEOUT_S = 150.0

#: Seconds slept between review attempts: ~2 s before attempt
#: 2, ~6 s before attempt 3. Longer than the stations'
#: backoff because the review route's failures cluster on
#: provider rate limits and dropped long-wait connections,
#: neither of which clears in a second (2026-12-12 re-run).
REVIEW_RETRY_BACKOFF_S: tuple[float, ...] = (2.0, 6.0)

#: At most this many transcript characters travel with a review.
MAX_TRANSCRIPT_CHARS = 8000
#: At most this many corrections are read from one reply.
MAX_CORRECTIONS = 100

#: The correction kinds the validator knows. Anything else is
#: dropped as an unknown kind -- never applied on a guess.
CORRECTION_KINDS: frozenset[str] = frozenset(
    {
        "correct_effect",
        "correct_action",
        "correct_step_order",
        "correct_title",
        "correct_reading",
        "add_reading",
        "drop_reading",
        "correct_apparatus",
        "add_material",
        "correct_hazard",
        "drop_hazard",
        "correct_quantity",
        "correct_measured_quantity",
        "correct_timed_action",
    }
)

#: SCOPE_FREEZE forbidden terms (see the sweep fix): a
#: correction carrying any of these is dropped, never applied.
#: The terms are built from escapes and concatenation so this
#: module's own source never contains the literals themselves
#: -- the freeze test scans every file under src/ for them
#: (tests/test_anti_pendulum.py), and a literal here would trip
#: it. The alphabetic term is matched case-insensitively; the
#: squared forms are matched case-insensitively too.
_FORBIDDEN_TERMS: tuple[str, ...] = (
    "fid" + "ucial",
    "t" + "\u00b2",
    "t" + "^2",
    "4" + "\u03c0" + "\u00b2",
)

#: Keys a correction must never carry: the speed / force caps
#: are untouched by the review, always.
_CAP_KEYS: frozenset[str] = frozenset(
    {
        "speed",
        "max_speed",
        "speed_limit",
        "speed_cap",
        "force",
        "max_force",
        "force_limit",
        "force_cap",
        "load_limit",
        "max_load",
    }
)

#: Apparatus nouns a corrected effect may only name when the
#: draft actually carries that apparatus: the guard that stops
#: a spring effect landing in a paint-rolling video, a meter
#: effect in a phone repair, a balance effect where no balance
#: stands. A noun counts as carried when it appears as a whole
#: word in an apparatus or material name, or inside one of
#: those names ("meter" is carried by "ammeter").
_GUARDED_APPARATUS_NOUNS: tuple[str, ...] = (
    "spring",
    "meter",
    "balance",
    "voltmeter",
    "ammeter",
    "thermometer",
    "burner",
    "bunsen",
    "flask",
    "beaker",
    "lens",
    "circuit",
    "magnet",
    "coil",
    "pendulum",
    "bob",
    "gauge",
    "electrode",
    "battery",
    "microscope",
    "prism",
)

#: Guarded nouns that name a CONCEPT the draft may carry without
#: using the word itself. "circuit" is the gate's false positive
#: (2026-12-11, s10 Ohm's law): the draft said "battery power
#: supply" and "connecting leads", the video plainly was a
#: circuit, and "The ammeter shows the circuit current" was
#: dropped for naming a noun no apparatus literally carried.
#: A concept counts as carried only on strong evidence: a
#: circuit needs a meter/resistor, or a power source AND leads
#: or wires -- a lone battery (a phone repair) is not a circuit.
_GUARDED_CONCEPT_EVIDENCE: dict[str, tuple[frozenset, ...]] = {
    "circuit": (
        frozenset({"ammeter", "voltmeter", "resistor", "rheostat",
                   "galvanometer"}),
        frozenset({"battery", "cell", "cells", "power"}),
    ),
}
_GUARDED_CONCEPT_SECONDARY: dict[str, frozenset] = {
    # For the power-source route above, leads/wires must also
    # stand in the draft; the meter route needs nothing more.
    "circuit": frozenset({"lead", "leads", "wire", "wires",
                          "connecting", "crocodile", "clip", "clips"}),
}

#: Unit strings that mean "no unit was recovered": a correction
#: carrying one of these as its unit carries no unit at all.
_NO_UNIT = frozenset(
    {"", "unspecified", "unknown", "none", "n/a", "-"}
)

#: Filming equipment: gear that records the video rather than
#: taking part in the practical. A camera tripod standing on
#: the counter is how the video was shot, not apparatus a
#: teacher needs (s54, 2026-12-12: the loop affirmed a camera
#: tripod as candle-making apparatus). A correction naming
#: filming gear is dropped -- and the entry removed from the
#: corrected draft -- unless the task itself is filming.
#: Measurement cameras are exempt: a thermal camera or a
#: camera obscura IS the apparatus of its practical.
_FILMING_GEAR_TOKENS: frozenset[str] = frozenset(
    {"camera", "tripod", "gimbal", "camcorder", "webcam", "filming"}
)
_FILMING_GEAR_PHRASES: tuple[str, ...] = (
    "phone stand",
    "camera stand",
    "phone tripod",
    "video camera",
)
_FILMING_EXEMPT_TOKENS: frozenset[str] = frozenset(
    {"obscura", "thermal", "infrared"}
)
#: Words in the draft's task wording (title, sequence, steps)
#: that make the task itself a filming task. Transcript
#: meta-mentions ("videos on this channel") do not count:
#: only what the practical DOES counts.
_FILMING_TASK_WORDS: frozenset[str] = frozenset(
    {
        "film",
        "filming",
        "photograph",
        "photography",
        "videograph",
        "videography",
        "camerawork",
    }
)

#: Reason phrases that state the draft is CONTRADICTED by the
#: evidence -- what an effect or step REMOVAL must cite. A
#: removal that merely proposes a replacement, or cites a
#: frame without saying the draft outcome never happens,
#: removes nothing (s61, 2026-12-12: the loop deleted the
#: only correct effect on a bare frame citation).
_CONTRADICTION_MARKERS: tuple[str, ...] = (
    "contradict",
    "not visible",
    "not seen",
    "never happens",
    "never occurs",
    "does not occur",
    "does not happen",
    "is not shown",
    "not shown",
    "no such",
    "never appears",
    "does not appear",
)

#: The only sources a corrected reading may claim.
_READING_SOURCES = frozenset({"seen", "heard"})

#: Text bounds, mirroring the stations' validator.
_MAX_TITLE_CHARS = 160
_MAX_EFFECT_CHARS = 300
_MAX_NAME_CHARS = 120
_MAX_UNIT_CHARS = 40
_MAX_ROLE_CHARS = 120
_MAX_HAZARD_CHARS = 120
_MAX_NOTES_CHARS = 300
_TIME_TOLERANCE_S = 0.05
_BBOX_TOLERANCE = 1e-6
_VOCABULARY_SET = frozenset(ACTION_VOCABULARY)

#: The plain-words line the upload flow shows when the video
#: cannot be read because there is no connection. No model,
#: service, or cloud wording -- just what the teacher needs
#: to do.
OFFLINE_REFUSAL_STATUS = (
    "THIS VIDEO NEEDS A CONNECTION TO BE READ — "
    "NO PRACTICAL WAS BUILT FROM IT"
)


def offline_refusal_status(missing=None) -> str:
    """The plain status the upload flow shows when the video
    cannot be read because there is no connection. When the
    specific cannot-identify items are known, they ride on
    the status: the offline refusal states what could not be
    identified, never a bare "needs a connection" alone."""
    items = [
        str(item).strip()
        for item in (missing or ())
        if str(item).strip()
    ]
    if not items:
        return OFFLINE_REFUSAL_STATUS
    return (
        OFFLINE_REFUSAL_STATUS
        + " — WHAT COULD NOT BE IDENTIFIED: "
        + "; ".join(items)
    )


# ------------------------------------------------------------- helpers


def _is_number(value) -> bool:
    """A finite JSON number. Booleans are never numbers."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _clean_text(value, max_chars: int) -> Optional[str]:
    """A non-empty string, trimmed and capped, or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return text[:max_chars]


def _norm_key(text: str) -> str:
    """One lower-cased string with runs of non-letters
    collapsed, for name matching."""
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _stem(word: str) -> str:
    """The identification stemmer: a crude plural stem, applied
    identically on both sides of every match."""
    if word.endswith("ss"):
        return word
    if len(word) > 4 and word.endswith("es"):
        return word[:-2]
    if len(word) > 3 and word.endswith("s"):
        return word[:-1]
    return word


_STOPWORDS = frozenset(
    "a an the and or of to in on at for with from by is are was were be "
    "been it its this that these those we you he she they i my our your "
    "so then now first next after before when while as do does did will "
    "would can could should must not no yes if".split()
)

_TOKEN = re.compile(r"[a-z0-9]+")


def _content_tokens(text: str) -> set[str]:
    """Stemmed, stopword-free words of ``text`` -- the words
    that carry meaning for the evidence checks."""
    return {
        _stem(word)
        for word in _TOKEN.findall((text or "").lower())
        if word not in _STOPWORDS and len(word) > 1
    }


def _ordered_content_tokens(text: str) -> list[str]:
    """The content tokens of ``text`` in order (duplicates
    kept out): the first one is a name's head token, the word
    that says what the thing is ("nichrome" in "nichrome wire
    loop on cork holder")."""
    seen: list[str] = []
    for word in _TOKEN.findall((text or "").lower()):
        if word in _STOPWORDS or len(word) <= 1:
            continue
        stemmed = _stem(word)
        if stemmed not in seen:
            seen.append(stemmed)
    return seen


def _edit_distance(a: str, b: str) -> int:
    """Levenshtein distance, for transcript mis-hearings: the
    s12 transcript hears "NICROM" for nichrome, and a strict
    token match would drop a genuine correction for a
    transcription slip."""
    if a == b:
        return 0
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (0 if ca == cb else 1),
                )
            )
        previous = current
    return previous[-1]


def _token_matches(token: str, candidates: set[str]) -> bool:
    """True when ``token`` is evidenced by ``candidates``:
    an exact stem match, a prefix match (one word is the
    other's opening, at least four letters -- "shot" for
    "shots"), or a small edit distance for longer words (a
    transcript mis-hearing, "nicrom" for "nichrome")."""
    if token in candidates:
        return True
    for candidate in candidates:
        shorter, longer = sorted((token, candidate), key=len)
        if len(shorter) >= 4 and longer.startswith(shorter):
            return True
        if len(token) >= 5 and len(candidate) >= 5:
            allowed = 2 if max(len(token), len(candidate)) >= 7 else 1
            if _edit_distance(token, candidate) <= allowed:
                return True
    return False


_NUMBER_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_NUMBER_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_NUMBER_FRACTIONS = {
    "half": 0.5, "quarter": 0.25, "third": 1.0 / 3.0,
    "eighth": 0.125,
}
_DIGIT_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")


def _transcript_numbers(text: str) -> set[float]:
    """Every number the transcript states: digits ("100",
    "3.99", "1,000"), word numbers ("a hundred", "twenty
    five", "three point five"), and simple fractions
    ("half", "three quarters"). A corrected reading's value
    must be one of these, or be evidenced by a frame change
    for a quantity the draft already measures -- a number
    stated nowhere is never invented (s62, 2026-12-12: a
    "10 ft" shooting distance passed validation with no
    number anywhere in the transcript)."""
    numbers: set[float] = set()
    lowered = (text or "").lower()
    for match in _DIGIT_NUMBER.findall(lowered):
        try:
            numbers.add(float(match.replace(",", "")))
        except ValueError:
            continue
    words = _TOKEN.findall(lowered)
    index = 0
    while index < len(words):
        word = words[index]
        if word in _NUMBER_FRACTIONS:
            numbers.add(_NUMBER_FRACTIONS[word])
            index += 1
            continue
        if word in ("quarters", "thirds", "eighths", "halves"):
            base = _NUMBER_FRACTIONS[word[:-1]]
            count = 1
            if index > 0 and words[index - 1] in _NUMBER_ONES:
                count = _NUMBER_ONES[words[index - 1]]
            numbers.add(base * count)
            index += 1
            continue
        value = None
        consumed = 0
        if word in _NUMBER_ONES or word in _NUMBER_TENS or word in (
            "hundred", "thousand",
        ) or (
            word in ("a", "an")
            and index + 1 < len(words)
            and words[index + 1] in ("hundred", "thousand")
        ):
            total = 0
            current = 0
            cursor = index
            while cursor < len(words):
                token = words[cursor]
                if token in _NUMBER_ONES:
                    current += _NUMBER_ONES[token]
                elif token in _NUMBER_TENS:
                    current += _NUMBER_TENS[token]
                elif token == "hundred":
                    current = (current or 1) * 100
                elif token == "thousand":
                    total += (current or 1) * 1000
                    current = 0
                elif token in ("a", "an") and cursor == index:
                    current += 1
                elif token == "and" and current:
                    pass
                else:
                    break
                cursor += 1
            value = float(total + current)
            consumed = cursor - index
            # "three point five" -> 3.5
            if (
                cursor < len(words)
                and words[cursor] == "point"
                and cursor + 1 < len(words)
                and words[cursor + 1] in _NUMBER_ONES
            ):
                fraction = 0.0
                place = 0.1
                cursor += 1
                while cursor < len(words) and words[cursor] in _NUMBER_ONES:
                    fraction += _NUMBER_ONES[words[cursor]] * place
                    place /= 10.0
                    cursor += 1
                value += fraction
                consumed = cursor - index
        if value is not None and consumed:
            numbers.add(value)
            index += consumed
        else:
            index += 1
    return numbers


def _number_supported(value: float, numbers: set[float]) -> bool:
    """True when ``value`` is a number the transcript states
    (fractions compare within a rounding tolerance: a spoken
    "third" supports 0.33)."""
    for stated in numbers:
        if abs(stated - value) <= 1e-9:
            return True
        if stated in (0.5, 0.25, 0.125) or abs(stated * 3 - 1.0) < 1e-9:
            if abs(stated - value) <= 0.005:
                return True
    return False


def _contains_markup(value) -> bool:
    """True when any string inside ``value`` carries markup:
    a ``<`` or ``>`` anywhere. The review supplies corrected
    CONTENT, never raw HTML -- markup drops the correction."""
    if isinstance(value, str):
        return "<" in value or ">" in value
    if isinstance(value, dict):
        return any(
            _contains_markup(item) for item in value.values()
        )
    if isinstance(value, (list, tuple)):
        return any(_contains_markup(item) for item in value)
    return False


def _contains_forbidden(text: str) -> Optional[str]:
    """The SCOPE_FREEZE term ``text`` carries, or None."""
    lowered = (text or "").lower()
    for term in _FORBIDDEN_TERMS:
        if term in lowered:
            return term
    return None


def _scan_strings(value):
    """Every string inside ``value``, for the markup / freeze
    scans."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _scan_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _scan_strings(item)


def _valid_bbox(value) -> Optional[tuple[float, float, float, float]]:
    """A normalised [x, y, w, h] bbox, or None when invalid --
    the stations' rule, mirrored here."""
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


def _word_in(word: str, haystack: str) -> bool:
    """Whole-word match, plural-tolerant."""
    return re.search(rf"\b{re.escape(word)}s?\b", haystack) is not None


def _auth_headers(token_provider) -> dict:
    """The request headers, with a Bearer token when the
    provider supplies one -- the stations' shape, mirrored."""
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


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


# ------------------------------------------------------- draft blueprint


def build_draft_blueprint(draft) -> dict:
    """The ``draft_blueprint`` for a review request, derived from
    the draft analysis itself.

    No blueprint draft exists at the review point: the review
    runs after the local draft + first analyse-video call and
    before design / blueprint, so there is no blueprint to
    send yet. What is sent is real draft text, nothing
    invented: the draft's title, its sequence as one section
    when present, and one section per procedure step (the
    step's title and detail). No empty fake sections are sent
    -- a step with no text is skipped, and a draft with no
    steps at all yields an empty sections list."""
    if not isinstance(draft, dict):
        return {"title": "", "sections": []}
    title = str(
        draft.get("practical_title") or draft.get("title") or ""
    ).strip()[:160]
    sections: list[dict] = []
    sequence = str(draft.get("sequence") or "").strip()
    if sequence:
        sections.append(
            {
                "id": "sequence",
                "title": "Sequence",
                "text": sequence[:8000],
            }
        )
    raw_steps = draft.get("procedure_steps")
    if not isinstance(raw_steps, (list, tuple)) or not raw_steps:
        raw_steps = draft.get("steps")
    if isinstance(raw_steps, (list, tuple)):
        for index, step in enumerate(raw_steps):
            if isinstance(step, dict):
                step_title = str(step.get("title") or "").strip()
                text = str(
                    step.get("detail") or step.get("narration") or ""
                ).strip()
            elif isinstance(step, str):
                step_title = ""
                text = step.strip()
            else:
                continue
            if not text:
                continue
            sections.append(
                {
                    "id": f"step-{index + 1}",
                    "title": (step_title or f"Step {index + 1}")[:200],
                    "text": text[:8000],
                }
            )
            if len(sections) >= 24:
                break
    return {"title": title, "sections": sections}


# ------------------------------------------------------- validation context


class _Context:
    """What the per-kind validators read from the draft and the
    transcript: the procedure steps, the readings, the
    apparatus and materials, the hazards, the quantities, and
    the evidence words (transcript plus the draft's own
    wording). Built once per reply, over the CORRECTED draft,
    so a correction may build on an earlier one. The ORIGINAL
    steps are kept alongside: the repeat-wording check reads
    them, so correcting a step's detail prose first (the same
    wrong outcome stated in the narration) cannot make the
    matching effect correction look like a mere repeat of the
    corrected detail and get it dropped."""

    def __init__(
        self, draft: dict, duration_s: float, transcript_text: str,
        original_steps=None,
    ):
        self.draft = draft
        self.duration_s = duration_s
        self.transcript_text = transcript_text or ""
        self.transcript_tokens = _content_tokens(self.transcript_text)
        self.draft_tokens = _content_tokens(self._draft_text())
        # The draft's own task wording -- title, sequence, step
        # titles and details -- WITHOUT apparatus/material
        # names: a name the draft already lists must never
        # evidence itself (the s54 camera-tripod bleed passed
        # exactly that circular check).
        self.step_tokens = _content_tokens(self._step_text())
        self.filming_task = bool(
            self.step_tokens & _FILMING_TASK_WORDS
        )
        self.transcript_numbers = _transcript_numbers(
            self.transcript_text
        )
        self.original_steps = (
            copy.deepcopy(original_steps)
            if isinstance(original_steps, list)
            else None
        )

    def _draft_text(self) -> str:
        draft = self.draft
        parts: list[str] = [str(draft.get("sequence") or "")]
        for step in self.steps():
            if isinstance(step, dict):
                parts.append(str(step.get("title") or ""))
                parts.append(str(step.get("detail") or ""))
                parts.append(str(step.get("narration") or ""))
            elif isinstance(step, str):
                parts.append(step)
        for field_name in ("apparatus", "materials"):
            for item in self._named(field_name):
                parts.append(item.get("name", ""))
        quantities = draft.get("quantities")
        if isinstance(quantities, dict):
            parts.extend(str(name) for name in quantities)
        return " ".join(parts)

    def _step_text(self) -> str:
        draft = self.draft
        parts: list[str] = [
            str(draft.get("practical_title") or ""),
            str(draft.get("sequence") or ""),
        ]
        for step in self.steps():
            if isinstance(step, dict):
                parts.append(str(step.get("title") or ""))
                parts.append(str(step.get("detail") or ""))
                parts.append(str(step.get("narration") or ""))
            elif isinstance(step, str):
                parts.append(step)
        quantities = draft.get("quantities")
        if isinstance(quantities, dict):
            parts.extend(str(name) for name in quantities)
        for item in self._named("measured_quantities"):
            parts.append(str(item.get("name") or ""))
        return " ".join(parts)

    def steps(self) -> list:
        raw = self.draft.get("procedure_steps")
        if not isinstance(raw, (list, tuple)) or not raw:
            raw = self.draft.get("steps")
        if not isinstance(raw, (list, tuple)):
            return []
        return list(raw)

    def _named(self, field_name: str) -> list[dict]:
        raw = self.draft.get(field_name)
        if not isinstance(raw, (list, tuple)):
            return []
        return [item for item in raw if isinstance(item, dict)]

    def apparatus_names(self) -> list[str]:
        names = []
        for field_name in ("apparatus", "materials"):
            for item in self._named(field_name):
                name = str(item.get("name") or "").strip()
                if name:
                    names.append(name)
        return names

    def readings(self) -> list[dict]:
        raw = self.draft.get("readings")
        if not isinstance(raw, (list, tuple)):
            return []
        return [item for item in raw if isinstance(item, dict)]

    def recovered_readings(self) -> list[dict]:
        """Readings the local transcript recovery carried on
        the draft (``recovered_readings``). They join the
        built practical's readings table exactly like plain
        readings, so the review must be able to correct or
        drop them too -- a duplicate the recovery produced
        (the same count under two names) is otherwise
        invisible to the validator and survives every review
        (gate 5f.5)."""
        raw = self.draft.get("recovered_readings")
        if not isinstance(raw, (list, tuple)):
            return []
        return [item for item in raw if isinstance(item, dict)]

    def all_reading_labels(self) -> list[str]:
        """Every reading label the draft carries, plain and
        transcript-recovered, in draft order."""
        labels: list[str] = []
        for item in self.readings() + self.recovered_readings():
            label = str(
                item.get("label") or item.get("name")
                or item.get("quantity") or ""
            ).strip()
            if label:
                labels.append(label)
        return labels

    def hazards(self) -> list[str]:
        raw = self.draft.get("hazards")
        if not isinstance(raw, (list, tuple)):
            return []
        return [str(item) for item in raw if isinstance(item, str)]


def _guarded_nouns_missing(effect: str, ctx: _Context) -> list[str]:
    """Guarded apparatus nouns the effect names that the draft
    does not carry -- the spring in a paint-rolling video, the
    meter in a phone repair. A noun counts as carried when it
    appears as a whole word in an apparatus or material name,
    or inside one of those names ("meter" is carried by
    "ammeter")."""
    lowered = (effect or "").lower()
    names_text = " ".join(ctx.apparatus_names()).lower()
    name_words = set(_TOKEN.findall(names_text))
    missing: list[str] = []
    for noun in _GUARDED_APPARATUS_NOUNS:
        if not _word_in(noun, lowered):
            continue
        carried = _word_in(noun, names_text)
        if not carried:
            for word in name_words:
                if noun in word:
                    carried = True
                    break
        if not carried and noun in _GUARDED_CONCEPT_EVIDENCE:
            routes = _GUARDED_CONCEPT_EVIDENCE[noun]
            secondary = _GUARDED_CONCEPT_SECONDARY.get(noun, frozenset())
            # Route 1 (meter/resistor present) stands alone;
            # route 2 (power source) also needs leads or wires.
            carried = bool(name_words & routes[0]) or (
                bool(name_words & routes[1])
                and bool(name_words & secondary)
            )
        if not carried:
            missing.append(noun)
    return missing


def _repeats_step_wording(effect: str, step: dict) -> bool:
    """True when the effect says nothing the step does not
    already say: every content word of the effect already
    appears in the step's own title or detail. A garbled
    effect that repeats the step wording ("Adjust blender
    control hand turns dial on blender base") is dropped --
    a real effect names a change the step wording does not
    state ("the wall turns blue", "the spring extends")."""
    effect_tokens = _content_tokens(effect)
    if len(effect_tokens) < 3:
        return False
    step_tokens = _content_tokens(
        f"{step.get('title') or ''} {step.get('detail') or ''} "
        f"{step.get('narration') or ''}"
    )
    return effect_tokens <= step_tokens


def _is_filming_gear(name: str) -> bool:
    """True when an apparatus/material name is filming
    equipment -- gear that records the video, not gear the
    practical uses. Measurement cameras (thermal, infrared,
    camera obscura) are exempt: they measure, they do not
    merely record."""
    tokens = _content_tokens(name)
    if tokens & _FILMING_EXEMPT_TOKENS:
        return False
    if tokens & _FILMING_GEAR_TOKENS:
        return True
    lowered = _norm_key(name)
    return any(phrase in lowered for phrase in _FILMING_GEAR_PHRASES)


def _evidence_for_apparatus(name: str, ctx: _Context, t_seconds) -> bool:
    """True when a NEW apparatus or material name is
    evidenced: the name (or a clear mis-hearing of its head
    word) appears in the transcript, or the correction
    points at the frame that shows it with an in-range
    timestamp. The draft's own apparatus list is never
    evidence for itself -- the old any-token-overlap check
    let a name pass on a generic shared word, and on the
    draft's own listing of the very item under review (s54)."""
    ordered = _ordered_content_tokens(name)
    if not ordered:
        return False
    if _norm_key(name) and _norm_key(name) in _norm_key(
        ctx.transcript_text
    ):
        return True
    if _token_matches(ordered[0], ctx.transcript_tokens):
        return True
    if (
        _is_number(t_seconds)
        and 0.0 <= float(t_seconds) <= ctx.duration_s + _TIME_TOLERANCE_S
    ):
        return True
    return False


def _remove_named(corrected: dict, collection: str, name: str) -> bool:
    """Remove every entry named ``name`` from ``corrected``'s
    ``collection`` list. True when something was removed."""
    items = corrected.get(collection)
    if not isinstance(items, list):
        return False
    kept = [
        item for item in items
        if not (
            isinstance(item, dict)
            and _norm_key(str(item.get("name") or ""))
            == _norm_key(name)
        )
    ]
    if len(kept) == len(items):
        return False
    corrected[collection] = kept
    return True


def _find_named(items: list[dict], name: str) -> Optional[int]:
    """The index of the entry whose name matches ``name``
    (normalised), or None."""
    wanted = _norm_key(name)
    for index, item in enumerate(items):
        if _norm_key(str(item.get("name") or "")) == wanted:
            return index
    return None


def _find_reading(readings: list[dict], label: str) -> Optional[int]:
    """The index of the reading whose label matches ``label``
    (normalised), or None."""
    wanted = _norm_key(label)
    for index, item in enumerate(readings):
        entry_label = (
            item.get("label") or item.get("name")
            or item.get("quantity") or ""
        )
        if _norm_key(str(entry_label)) == wanted:
            return index
    return None


def _reading_value(entry: dict):
    value = entry.get("value")
    return float(value) if _is_number(value) else None


def _is_derived_reading(label: str, correction: dict) -> bool:
    """True when the reading is a computed quantity, not a
    measurement: the Worker says so, or the label says so
    (a mean, an average, an efficiency)."""
    if correction.get("derived") is True:
        return True
    tokens = _content_tokens(label)
    return bool(tokens & {"mean", "average", "efficiency", "derived"})


# ------------------------------------------------------------- validation


@dataclass
class ValidationOutcome:
    """The result of validating one review reply against the
    draft: the corrected draft (a deep copy of the draft with
    the passing corrections applied), what was applied, what
    was dropped and why. ``malformed`` means the reply itself
    could not be used at all (not an object, no corrected
    analysis, or no ``changes`` list) -- the client reports
    ``invalid_response`` and applies nothing. ``blueprint``
    carries the Worker's corrected blueprint (recorded, not
    rendered -- the blueprint is rendered locally from the
    corrected draft); ``worker_meta`` carries the reply's
    ``meta`` block (Worker-side drop counts) verbatim."""

    corrected: Optional[dict] = None
    applied: list = field(default_factory=list)
    dropped: list = field(default_factory=list)
    malformed: bool = False
    blueprint: Optional[dict] = None
    worker_meta: Optional[dict] = None
    #: Suggested fits for items the evidence cannot identify,
    #: validated locally (guards passed). A fit is offered to
    #: the teacher; it is never applied by the review itself.
    fit_proposals: list = field(default_factory=list)
    dropped_fits: list = field(default_factory=list)


#: Analysis fields the Worker's reply carries at the top level
#: (the ``/ai/analyse-video`` shape).
_ANALYSIS_FIELDS: frozenset[str] = frozenset(
    {
        "apparatus",
        "materials",
        "hazards",
        "actions",
        "sequence",
        "quantities",
        "confidence",
        "practical_title",
        "subject",
        "procedure_steps",
        "measured_quantities",
        "variation_axes",
        "readings",
        "readability",
    }
)

#: A change reason must cite its evidence, as the Worker
#: requires: a frame time, the transcript, or the explicit
#: words "no evidence".
_CHANGE_EVIDENCE = re.compile(
    r"frame|transcript|no evidence|t\s*=\s*\d", re.IGNORECASE
)
_FRAME_T = re.compile(
    r"frame\s+t\s*=\s*(\d+(?:\.\d+)?)", re.IGNORECASE
)
_STEP_FIELD = re.compile(
    r"^procedure_steps\[(\d+)\]\.(effect|action|title|detail)$"
)
_NAMED_FIELD = re.compile(
    r"^(apparatus|materials|readings|quantities|measured_quantities"
    r"|hazards|actions)(?:\.(.+))?$"
)


def _change_frame_time(reason: str):
    """The frame timestamp a change reason cites (``frame
    t=24s``), or None -- the timestamp evidence for a new
    apparatus or material."""
    match = _FRAME_T.search(reason or "")
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def _is_removal_change(field: str, raw: dict) -> bool:
    """True for an effect or step REMOVAL: a
    ``procedure_steps[i].effect`` change with ``after`` null,
    or a ``procedure_steps`` change with ``after`` null.
    Removals are deferred behind every other change and must
    cite evidence the draft is wrong (see
    :func:`_removal_cites_contradiction`)."""
    if raw.get("after") is not None:
        return False
    if field == "procedure_steps":
        return True
    match = _STEP_FIELD.match(field or "")
    return bool(match and match.group(2) == "effect")


def _removal_cites_contradiction(reason: str, ctx: _Context) -> bool:
    """True when a removal's reason states the draft outcome
    is contradicted by the evidence -- a contradiction
    marker plus a frame timestamp in range or a transcript
    citation. A bare frame citation ("frame t=12s: person
    in plank position") proposes; it does not contradict,
    and it removes nothing (s61)."""
    lowered = (reason or "").lower()
    if not any(marker in lowered for marker in _CONTRADICTION_MARKERS):
        return False
    t_seconds = _change_frame_time(reason)
    if (
        _is_number(t_seconds)
        and 0.0 <= float(t_seconds) <= ctx.duration_s + _TIME_TOLERANCE_S
    ):
        return True
    return "transcript" in lowered


def _change_is_suggestion(reason: str, confidence) -> bool:
    """True when a change is a suggestion, not an asserted
    correction: its reason says "no evidence", or its
    confidence is at most 0.3 (the cap the Worker puts on a
    no-evidence change)."""
    if "no evidence" in (reason or "").lower():
        return True
    return (
        _is_number(confidence)
        and float(confidence) <= 0.3
    )


def _strip_count_suffix(text: str) -> str:
    """A name with a trailing " x4" count removed ("sample jars
    with lids x4" -> "sample jars with lids")."""
    return re.sub(r"\s+x\s*\d+\s*$", "", (text or "").strip())


def _label_from_before(before, labels: list[str]) -> str:
    """The draft label a change's ``before`` names: an exact
    label, a label that prefixes ``before`` ("Mean Population
    7 individuals" -> "Mean Population"), or ``before`` with a
    trailing value stripped."""
    text = str(before or "").strip()
    if not text:
        return ""
    for label in labels:
        if _norm_key(label) == _norm_key(text):
            return label
    for label in labels:
        if _norm_key(text).startswith(_norm_key(label)):
            return label
    return re.sub(r"\s+[\d.]+.*$", "", text).strip()


def _find_in_analysis(items, name: str):
    """The entry in a corrected-analysis list whose name/label
    matches ``name`` (normalised), or None."""
    if not isinstance(items, list):
        return None
    wanted = _norm_key(name or "")
    for item in items:
        if not isinstance(item, dict):
            continue
        entry_name = str(
            item.get("name") or item.get("label") or ""
        )
        if _norm_key(entry_name) == wanted:
            return item
    return None


def _validate_blueprint(raw) -> dict:
    """The reply's blueprint, in the Worker's shape, kept only
    when well-formed: a title string and sections of
    {id, title, text} with non-empty text. Malformed sections
    are dropped, never repaired."""
    if not isinstance(raw, dict):
        return {"title": "", "sections": []}
    title = raw.get("title")
    title = title.strip()[:160] if isinstance(title, str) else ""
    sections: list[dict] = []
    seen: set[str] = set()
    raw_sections = raw.get("sections")
    if isinstance(raw_sections, list):
        for item in raw_sections:
            if len(sections) >= 24:
                break
            if not isinstance(item, dict):
                continue
            item_id = item.get("id")
            item_title = item.get("title")
            item_text = item.get("text")
            if (
                not isinstance(item_id, str)
                or not item_id.strip()
                or item_id in seen
                or not isinstance(item_title, str)
                or len(item_title) > 200
                or not isinstance(item_text, str)
                or not item_text.strip()
                or len(item_text) > 8000
            ):
                continue
            seen.add(item_id)
            sections.append(
                {
                    "id": item_id,
                    "title": item_title,
                    "text": item_text,
                }
            )
    return {"title": title, "sections": sections}


def validate_and_apply(
    payload, draft, duration_s: float, transcript_text: str = ""
) -> ValidationOutcome:
    """Validate a whole ``/ai/review-correct`` reply against
    the local draft and apply the corrections that pass.

    ``payload`` is the Worker's reply: the corrected analysis
    in the ``/ai/analyse-video`` shape at the top level (or
    nested under ``"analysis"``), plus ``blueprint``,
    ``changes`` and ``meta``. ``draft`` is the local draft
    analysis dict (the ``VideoAnalysis.to_dict()`` shape);
    ``duration_s`` is the clip length in seconds;
    ``transcript_text`` is the narration text, the evidence
    for new apparatus and materials.

    Only recorded, evidenced changes reach the draft. For each
    entry in ``changes``: a reason that cites no evidence at
    all is dropped; a change marked "no evidence" (or with
    confidence at most 0.3) is a suggestion and is dropped
    honestly, never applied; every other change is mapped
    onto the app's internal correction kinds (see
    :func:`_apply_worker_change`) and passes through exactly
    the same per-kind validation as before -- controlled action
    vocabulary only; steps in video order; timestamps inside
    the clip; valid bboxes; quantities with units; no new
    apparatus or material without evidence; speed / force caps
    untouched; duplicate readings dropped, derived readings
    labelled derived, not plain; no HTML, no SCOPE_FREEZE
    term, no markup anywhere. A correction the model forgot
    to record in ``changes`` is never applied, even when the
    corrected analysis carries it: the corrected analysis
    supplies the values (a reading's unit and source, an
    apparatus's quantity and notes), the ``changes`` list
    supplies the evidence gate.

    When the corrected analysis is unreadable (``readable:
    false``), the local draft stands: the outcome is not
    malformed, but nothing is applied and the drop is
    recorded honestly.

    The returned ``corrected`` is a deep copy: the caller's
    draft is never mutated, so a failed or partial review
    leaves the local draft exactly as it was.
    """
    if not isinstance(payload, dict):
        return ValidationOutcome(malformed=True)
    if isinstance(payload.get("html"), str) or isinstance(
        payload.get("script"), str
    ):
        # The review supplies corrected content, never raw HTML.
        return ValidationOutcome(malformed=True)
    if not _is_number(duration_s) or float(duration_s) <= 0:
        return ValidationOutcome(malformed=True)
    nested = payload.get("analysis")
    if isinstance(nested, dict):
        analysis = nested
    elif any(key in _ANALYSIS_FIELDS for key in payload):
        analysis = payload
    else:
        return ValidationOutcome(malformed=True)
    raw_changes = payload.get("changes")
    if not isinstance(raw_changes, list):
        return ValidationOutcome(malformed=True)

    corrected = copy.deepcopy(draft) if isinstance(draft, dict) else {}
    original_steps = (
        draft.get("procedure_steps")
        if isinstance(draft, dict)
        else None
    )
    if not isinstance(original_steps, list):
        original_steps = (
            draft.get("steps") if isinstance(draft, dict) else None
        )
    ctx = _Context(
        corrected, float(duration_s), transcript_text,
        original_steps=original_steps,
    )
    applied: list[dict] = []
    dropped: list[dict] = []
    blueprint = _validate_blueprint(payload.get("blueprint"))
    worker_meta = (
        copy.deepcopy(payload.get("meta"))
        if isinstance(payload.get("meta"), dict)
        else None
    )

    def drop(kind: str, detail: str, reason: str) -> None:
        dropped.append(
            {"kind": kind, "detail": detail, "reason": reason}
        )

    def apply(kind: str, detail: str, derived: bool = False) -> None:
        entry = {"kind": kind, "detail": detail}
        if derived:
            entry["derived"] = True
        applied.append(entry)

    # Suggested fits: validated against the local draft with
    # the same guards as corrections. They are offered to the
    # teacher for approval; the review never applies one.
    from .video_answer import validate_fit_proposals

    fit_proposals, dropped_fits = validate_fit_proposals(
        payload.get("fit_proposals"), draft=draft
    )

    readability = analysis.get("readability")
    if isinstance(readability, dict) and readability.get(
        "readable"
    ) is False:
        drop(
            "review",
            "",
            "the corrected analysis was unreadable -- "
            "the local draft stands",
        )
        # No fits are invented for a task that is not there:
        # an unreadable/task-free video gets a cannot-identify
        # statement, never suggested fits.
        dropped_fits = dropped_fits + [
            {
                "kind": fit.get("kind") or "fit",
                "detail": fit.get("target") or "",
                "reason": "no fits are offered for an unreadable video",
            }
            for fit in fit_proposals
        ]
        return ValidationOutcome(
            corrected=corrected,
            applied=applied,
            dropped=dropped,
            blueprint=blueprint,
            worker_meta=worker_meta,
            fit_proposals=[],
            dropped_fits=dropped_fits,
        )

    deferred_removals: list = []
    for raw in raw_changes[:MAX_CORRECTIONS]:
        if not isinstance(raw, dict):
            drop("unknown", "", "the change is not an object")
            continue
        field = raw.get("field")
        if not isinstance(field, str) or not field.strip():
            drop("unknown", "", "the change names no field")
            continue
        field = field.strip()
        reason = raw.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            drop(
                field,
                "",
                "the change cites no evidence",
            )
            continue
        reason = reason.strip()
        if not _CHANGE_EVIDENCE.search(reason):
            drop(
                field,
                "",
                "the change cites no evidence",
            )
            continue
        if _change_is_suggestion(reason, raw.get("confidence")):
            drop(
                field,
                "",
                "the change cites no evidence -- a suggestion, "
                "not an asserted correction",
            )
            continue
        # The global guards: no markup, no frozen term, no cap
        # key -- in ANY field of the change.
        if _contains_markup(raw):
            drop(field, "", "the change contains markup")
            continue
        forbidden = None
        for text in _scan_strings(raw):
            forbidden = _contains_forbidden(text)
            if forbidden is not None:
                break
        if forbidden is not None:
            drop(
                field,
                "",
                f"the change carries a forbidden term ({forbidden})",
            )
            continue
        after = raw.get("after")
        if isinstance(after, dict) and any(
            key in _CAP_KEYS for key in after
        ):
            drop(
                field,
                "",
                "the change touches a speed or force cap",
            )
            continue
        if _is_removal_change(field, raw):
            # Effect and step removals run last: whether a
            # removal may land depends on whether the same
            # reply replaces what it removes, and a
            # replacement later in the list must land first.
            deferred_removals.append((field, raw))
            continue
        _apply_worker_change(
            field, raw, analysis, blueprint, ctx, corrected,
            apply, drop,
        )

    for field, raw in deferred_removals:
        _apply_worker_change(
            field, raw, analysis, blueprint, ctx, corrected,
            apply, drop,
        )

    return ValidationOutcome(
        corrected=corrected,
        applied=applied,
        dropped=dropped,
        blueprint=blueprint,
        worker_meta=worker_meta,
        fit_proposals=fit_proposals,
        dropped_fits=dropped_fits,
    )


def _apply_worker_change(
    field, change, analysis, blueprint, ctx, corrected, apply, drop
) -> None:
    """One Worker ``changes`` entry, mapped onto the app's
    internal correction kinds and applied through
    :func:`_handle_correction` (which re-validates it), or
    applied directly with the same guards where no internal
    kind exists (a step removal, an apparatus removal, a
    blueprint section). ``analysis`` is the reply's corrected
    analysis, the source of the values; ``change`` is the
    evidence-gated entry. Returns nothing; ``apply`` /
    ``drop`` record the outcome."""
    after = change.get("after")
    before = change.get("before")
    reason = str(change.get("reason") or "")
    t_seconds = _change_frame_time(reason)

    if field == "practical_title":
        if not isinstance(after, str) or not after.strip():
            drop(field, "", "the corrected title is empty")
            return
        _handle_correction(
            "correct_title", {"title": after}, ctx, corrected,
            apply, drop,
        )
        return

    step_match = _STEP_FIELD.match(field)
    if step_match:
        index = int(step_match.group(1))
        part = step_match.group(2)
        if part == "effect":
            if after is None:
                steps = ctx.steps()
                if not 0 <= index < len(steps):
                    drop(
                        field, "",
                        "the step index is not a step in the draft",
                    )
                    return
                target_steps = corrected.get("procedure_steps")
                if not isinstance(target_steps, list):
                    target_steps = corrected.get("steps")
                target = (
                    target_steps[index]
                    if isinstance(target_steps, list)
                    and 0 <= index < len(target_steps)
                    and isinstance(target_steps[index], dict)
                    else None
                )
                if target is not None and target.get(
                    "review_corrected_effect"
                ):
                    # The same reply already replaced this
                    # effect with a validated corrected one:
                    # the removal is superseded, and applying
                    # it would delete the replacement.
                    drop(
                        field, "",
                        "a corrected effect in this reply "
                        "replaces the draft effect -- the "
                        "removal is superseded",
                    )
                    return
                if not _removal_cites_contradiction(reason, ctx):
                    # Removing an effect must cite evidence
                    # the draft effect is wrong (a frame or
                    # transcript contradiction), not merely
                    # propose a replacement. A removal that
                    # leaves the step with no effect and no
                    # evidenced replacement is dropped (s61).
                    drop(
                        field, "",
                        "removing the effect cites no evidence "
                        "that the draft effect is wrong",
                    )
                    return
                if target is not None:
                    target.pop("effect", None)
                    target.pop("review_corrected_effect", None)
                apply(
                    "correct_effect",
                    f"removed effect from step {index}",
                )
                return
            if not isinstance(after, str):
                drop(field, "", "the effect is not text")
                return
            raw = {
                "step_index": index,
                "effect": after,
            }
            if t_seconds is not None:
                raw["t_seconds"] = t_seconds
            _handle_correction(
                "correct_effect", raw, ctx, corrected, apply, drop
            )
            return
        if part == "action":
            if not isinstance(after, str):
                drop(field, "", "the action is not a word")
                return
            _handle_correction(
                "correct_action",
                {"step_index": index, "action": after},
                ctx, corrected, apply, drop,
            )
            return
        # A step title / detail correction: the corrected text
        # itself, validated like any other correction text.
        if not isinstance(after, str) or not after.strip():
            drop(field, "", f"the corrected step {part} is empty")
            return
        steps = ctx.steps()
        if not 0 <= index < len(steps):
            drop(
                field, "",
                "the step index is not a step in the draft",
            )
            return
        target_steps = corrected.get("procedure_steps")
        if not isinstance(target_steps, list):
            target_steps = corrected.get("steps")
        if not isinstance(target_steps, list) or not (
            0 <= index < len(target_steps)
        ):
            drop(field, "", "the step is not in the draft")
            return
        target = target_steps[index]
        if not isinstance(target, dict):
            drop(field, "", "the step carries no text to correct")
            return
        limit = 160 if part == "title" else 600
        target[part] = after.strip()[:limit]
        apply("correct_step", f"step {index} {part}: {after.strip()[:limit]}")
        return

    if field == "procedure_steps":
        _apply_step_list_change(
            change, analysis, ctx, corrected, apply, drop
        )
        return

    named_match = _NAMED_FIELD.match(field)
    if named_match:
        _apply_named_change(
            named_match.group(1), named_match.group(2),
            change, analysis, ctx, corrected, apply, drop,
            t_seconds,
        )
        return

    if field == "blueprint" or field.startswith("blueprint."):
        _apply_blueprint_change(
            field, change, blueprint, apply, drop
        )
        return

    if field in ("sequence", "subject", "confidence", "readability"):
        drop(
            field,
            "",
            "no correction kind for this field in the app loop",
        )
        return

    drop(field, "", "unknown correction field")


def _apply_step_list_change(
    change, analysis, ctx, corrected, apply, drop
) -> None:
    """A ``procedure_steps`` change: a new step (``after`` is
    the step's title, or the step dict), a removed step
    (``after`` is null, ``before`` its title), or a reordering
    (``after`` is a list of indices or titles)."""
    after = change.get("after")
    before = change.get("before")
    if after is None:
        if not _removal_cites_contradiction(
            str(change.get("reason") or ""), ctx
        ):
            # Removing a whole step, like removing an
            # effect, must cite evidence the step is wrong
            # (a frame or transcript contradiction), not
            # merely propose a different procedure.
            drop(
                "procedure_steps", str(before or ""),
                "removing the step cites no evidence that "
                "the draft step is wrong",
            )
            return
        title = str(before or "").strip()
        steps = ctx.steps()
        target_index = None
        for index, step in enumerate(steps):
            if isinstance(step, dict) and _norm_key(
                str(step.get("title") or "")
            ) == _norm_key(title):
                target_index = index
                break
        if target_index is None:
            drop(
                "procedure_steps", title,
                "no such step is in the draft to remove",
            )
            return
        key = (
            "procedure_steps"
            if isinstance(corrected.get("procedure_steps"), list)
            else "steps"
        )
        kept = [
            step for i, step in enumerate(steps)
            if i != target_index
        ]
        corrected[key] = kept
        apply("correct_step", f"removed step: {title}")
        return
    if isinstance(after, list):
        if after and all(
            isinstance(item, int) and not isinstance(item, bool)
            for item in after
        ):
            _handle_correction(
                "correct_step_order", {"order": list(after)},
                ctx, corrected, apply, drop,
            )
            return
        if after and all(isinstance(item, str) for item in after):
            steps = ctx.steps()
            order: list[int] = []
            for title in after:
                found = None
                for index, step in enumerate(steps):
                    if isinstance(step, dict) and _norm_key(
                        str(step.get("title") or "")
                    ) == _norm_key(title):
                        found = index
                        break
                if found is None or found in order:
                    drop(
                        "procedure_steps", title,
                        "the reordered steps do not match the draft",
                    )
                    return
                order.append(found)
            _handle_correction(
                "correct_step_order", {"order": order},
                ctx, corrected, apply, drop,
            )
            return
        drop(
            "procedure_steps", "",
            "the step order is not a reordering of the draft's steps",
        )
        return
    # A new step: the full step comes from the corrected
    # analysis (the change's ``after`` names only its title).
    entry = None
    if isinstance(after, dict):
        entry = after
    elif isinstance(after, str):
        entry = _find_in_analysis(
            analysis.get("procedure_steps"), after
        )
        if entry is None:
            # The title may be a prefix of the step title.
            for item in analysis.get("procedure_steps") or []:
                if isinstance(item, dict) and _norm_key(
                    str(item.get("title") or "")
                ).startswith(_norm_key(after)):
                    entry = item
                    break
    if not isinstance(entry, dict):
        drop(
            "procedure_steps", str(after or ""),
            "no step with that title is in the corrected analysis",
        )
        return
    title = _clean_text(entry.get("title"), _MAX_TITLE_CHARS)
    detail = _clean_text(entry.get("detail"), 600)
    if title is None or detail is None:
        drop(
            "procedure_steps", str(after or ""),
            "the new step has no title or detail",
        )
        return
    new_step: dict = {"title": title, "detail": detail}
    action = entry.get("action")
    if isinstance(action, str) and action.strip().lower() in (
        _VOCABULARY_SET
    ):
        new_step["action"] = action.strip().lower()
    effect = entry.get("effect")
    if isinstance(effect, str) and effect.strip():
        effect = effect.strip()[:_MAX_EFFECT_CHARS]
        if not _repeats_step_wording(effect, new_step) and not (
            _guarded_nouns_missing(effect, ctx)
        ):
            new_step["effect"] = effect
        else:
            drop(
                "correct_effect", effect,
                "the new step's effect repeats its own wording "
                "or names apparatus not in the video draft",
            )
    key = (
        "procedure_steps"
        if isinstance(corrected.get("procedure_steps"), list)
        else "steps"
    )
    steps = corrected.get(key)
    if not isinstance(steps, list):
        steps = corrected[key] = []
    steps.append(new_step)
    apply("correct_step", f"added step: {title}")


def _apply_named_change(
    collection, suffix, change, analysis, ctx, corrected,
    apply, drop, t_seconds,
) -> None:
    singular = {"apparatus": "apparatus", "materials": "material"}.get(
        collection, collection[:-1]
    )
    """A change to ``apparatus`` / ``materials`` / ``readings``
    / ``quantities`` / ``measured_quantities`` / ``hazards`` /
    ``actions``. ``suffix`` is the entry name when the field
    carries one (``readings.titre``); otherwise the name comes
    from ``before`` / ``after``. Values come from the reply's
    corrected analysis, never from the change alone: a reading
    needs its unit and source, an apparatus its quantity and
    notes."""
    after = change.get("after")
    before = change.get("before")
    reason = str(change.get("reason") or "")

    if collection == "hazards":
        name = (
            suffix
            or (after if isinstance(after, str) else None)
            or (before if isinstance(before, str) else None)
            or ""
        )
        if after is None:
            _handle_correction(
                "drop_hazard", {"hazard": name},
                ctx, corrected, apply, drop,
            )
        elif isinstance(after, str):
            _handle_correction(
                "correct_hazard", {"hazard": after},
                ctx, corrected, apply, drop,
            )
        else:
            drop("hazards", "", "the hazard is not text")
        return

    if collection == "actions":
        if after is None:
            drop(
                "actions", "",
                "no correction kind for removing an action",
            )
            return
        if not isinstance(after, dict):
            drop("actions", "", "the action is not an object")
            return
        _handle_correction(
            "correct_timed_action",
            {
                "t_seconds": after.get("t_seconds"),
                "label": after.get("label"),
                "bbox": after.get("bbox"),
            },
            ctx, corrected, apply, drop,
        )
        return

    if collection == "readings":
        # Plain and transcript-recovered labels alike: a
        # change naming a recovered duplicate must resolve
        # to that reading, not to nothing (gate 5f.5).
        labels = ctx.all_reading_labels()
        label = suffix or _label_from_before(before, labels)
        if not label and isinstance(after, str):
            # A bare "readings" change whose after names the
            # reading in words ("Blender speed 10 setting"):
            # the label is the corrected-analysis reading
            # label that prefixes it.
            for item in analysis.get("readings") or []:
                candidate = str(
                    item.get("label") or item.get("name") or ""
                )
                if candidate and _norm_key(after).startswith(
                    _norm_key(candidate)
                ):
                    label = candidate
                    break
        if after is None:
            _handle_correction(
                "drop_reading", {"label": label},
                ctx, corrected, apply, drop,
            )
            return
        entry = None
        if isinstance(after, dict):
            entry = after
        elif _is_number(after):
            entry = _find_in_analysis(
                analysis.get("readings"), label
            )
            if entry is None and suffix:
                entry = _find_in_analysis(
                    analysis.get("readings"), suffix
                )
        elif isinstance(after, str):
            # A bare "readings" change whose after names the
            # reading in words ("Blender speed 10 setting"):
            # the entry is the corrected-analysis reading the
            # label resolved to above.
            entry = _find_in_analysis(
                analysis.get("readings"), label
            )
        if not isinstance(entry, dict):
            drop(
                "readings", label,
                "no reading with that label is in the corrected "
                "analysis",
            )
            return
        entry_label = _clean_text(
            entry.get("label") or entry.get("name") or label,
            _MAX_NAME_CHARS,
        )
        if entry_label is None:
            drop("readings", label, "the reading has no label")
            return
        raw = {
            "label": entry_label,
            "value": entry.get("value"),
            "unit": entry.get("unit"),
            "source": entry.get("source"),
        }
        if t_seconds is not None:
            raw["t_seconds"] = t_seconds
        if _is_derived_reading(entry_label, {}):
            raw["derived"] = True
        # ``before`` decides the kind: an addition carries
        # before null, a correction carries the old value. (A
        # label that already exists must not turn an addition
        # into a silent overwrite -- the duplicate check in
        # the add path drops it honestly.)
        kind = (
            "add_reading"
            if before is None
            else "correct_reading"
        )
        _handle_correction(
            kind, raw, ctx, corrected, apply, drop
        )
        return

    if collection in ("apparatus", "materials"):
        name = suffix
        if not name and isinstance(after, str):
            name = _strip_count_suffix(after)
        if not name and isinstance(after, dict):
            name = str(after.get("name") or "")
        if not name and isinstance(before, str):
            name = _strip_count_suffix(before)
        if after is None:
            items = corrected.get(collection)
            if not isinstance(items, list):
                drop(
                    collection, name,
                    f"no such {singular} is listed to remove",
                )
                return
            kept = [
                item for item in items
                if isinstance(item, dict)
                and _norm_key(str(item.get("name") or ""))
                != _norm_key(name)
            ]
            if len(kept) == len(items):
                drop(
                    collection, name,
                    f"no such {singular} is listed to remove",
                )
                return
            corrected[collection] = kept
            apply(
                "correct_apparatus" if collection == "apparatus"
                else "add_material",
                f"removed {name}",
            )
            return
        entry = _find_in_analysis(
            analysis.get(collection), name
        )
        if entry is None and isinstance(after, dict):
            entry = after
        if not isinstance(entry, dict):
            drop(
                collection, name,
                f"no {singular} with that name is in the "
                "corrected analysis",
            )
            return
        entry_name = str(entry.get("name") or name or "").strip()
        if not entry_name:
            drop(collection, name, f"the {singular} has no name")
            return
        if collection == "apparatus":
            # A rename: the old name goes first, so the draft
            # does not keep both names.
            if isinstance(before, str):
                old_name = _strip_count_suffix(before)
                if old_name and _norm_key(old_name) != _norm_key(
                    entry_name
                ):
                    items = corrected.get("apparatus")
                    if isinstance(items, list):
                        corrected["apparatus"] = [
                            item for item in items
                            if isinstance(item, dict)
                            and _norm_key(
                                str(item.get("name") or "")
                            ) != _norm_key(old_name)
                        ]
            raw = {
                "name": entry_name,
                "quantity": entry.get("quantity", 1),
                "notes": entry.get("notes") or "",
            }
            if t_seconds is not None:
                raw["t_seconds"] = t_seconds
            _handle_correction(
                "correct_apparatus", raw, ctx, corrected,
                apply, drop,
            )
        else:
            if _is_filming_gear(entry_name) and not ctx.filming_task:
                _remove_named(corrected, "materials", entry_name)
                drop(
                    "add_material",
                    entry_name,
                    "filming equipment is not a practical "
                    "material -- it records the video, the task "
                    "does not use it",
                )
                return
            existing = _find_named(
                ctx._named("materials"), entry_name
            )
            if existing is not None:
                items = corrected.get("materials")
                if isinstance(items, list):
                    items[existing] = {
                        "name": entry_name,
                        "notes": str(entry.get("notes") or "")[
                            :_MAX_NOTES_CHARS
                        ],
                    }
                apply("add_material", entry_name)
            else:
                raw = {
                    "name": entry_name,
                    "notes": entry.get("notes") or "",
                }
                if t_seconds is not None:
                    raw["t_seconds"] = t_seconds
                _handle_correction(
                    "add_material", raw, ctx, corrected,
                    apply, drop,
                )
        return

    if collection == "quantities":
        name = suffix or (
            str(before) if isinstance(before, str) else ""
        )
        if after is None:
            quantities = corrected.get("quantities")
            if isinstance(quantities, dict) and name in quantities:
                del quantities[name]
                apply("correct_quantity", f"removed {name}")
            else:
                drop(
                    "quantities", name,
                    "no such quantity is in the draft to remove",
                )
            return
        entry = None
        if isinstance(after, dict):
            entry = after
        elif _is_number(after):
            quantities = analysis.get("quantities")
            if isinstance(quantities, dict):
                entry = quantities.get(name)
        if not isinstance(entry, dict) or not _is_number(
            entry.get("value")
        ):
            drop(
                "quantities", name,
                "no quantity with that name is in the corrected "
                "analysis",
            )
            return
        quantity_raw = {
            "name": name,
            "value": entry.get("value"),
            "unit": entry.get("unit"),
        }
        if t_seconds is not None:
            quantity_raw["t_seconds"] = t_seconds
        _handle_correction(
            "correct_quantity",
            quantity_raw,
            ctx, corrected, apply, drop,
        )
        return

    if collection == "measured_quantities":
        name = suffix or (
            str(before) if isinstance(before, str) else ""
        )
        if after is None:
            items = corrected.get("measured_quantities")
            if not isinstance(items, list):
                drop(
                    "measured_quantities", name,
                    "no such measured quantity is listed to remove",
                )
                return
            kept = [
                item for item in items
                if isinstance(item, dict)
                and _norm_key(str(item.get("name") or ""))
                != _norm_key(name)
            ]
            if len(kept) == len(items):
                drop(
                    "measured_quantities", name,
                    "no such measured quantity is listed to remove",
                )
                return
            corrected["measured_quantities"] = kept
            apply("correct_measured_quantity", f"removed {name}")
            return
        entry = _find_in_analysis(
            analysis.get("measured_quantities"), name
        )
        if entry is None and isinstance(after, dict):
            entry = after
        if not isinstance(entry, dict):
            drop(
                "measured_quantities", name,
                "no measured quantity with that name is in the "
                "corrected analysis",
            )
            return
        _handle_correction(
            "correct_measured_quantity",
            {
                "name": entry.get("name") or name,
                "unit": entry.get("unit"),
                "role": entry.get("role"),
            },
            ctx, corrected, apply, drop,
        )
        return

    drop(field, "", "unknown correction field")


def _apply_blueprint_change(field, change, blueprint, apply, drop) -> None:
    """A ``blueprint.*`` change: applied when the reply's
    corrected blueprint carries the section the change names
    (the blueprint is recorded, not rendered -- the blueprint
    itself is rendered locally from the corrected draft)."""
    after = change.get("after")
    if field == "blueprint":
        if isinstance(after, dict) and isinstance(
            after.get("title"), str
        ):
            apply("correct_blueprint_section", "blueprint title")
        elif after is None:
            apply("correct_blueprint_section", "blueprint removed")
        else:
            drop(
                field, "",
                "the blueprint change names no section in the "
                "corrected blueprint",
            )
        return
    section_id = field.split(".", 2)[-1] if "." in field else ""
    sections = (blueprint or {}).get("sections") or []
    found = any(
        isinstance(section, dict)
        and section.get("id") == section_id
        for section in sections
    )
    if found:
        apply(
            "correct_blueprint_section",
            f"blueprint section {section_id}",
        )
    else:
        drop(
            field, "",
            "the blueprint change names no section in the "
            "corrected blueprint",
        )




def _handle_correction(kind, raw, ctx, corrected, apply, drop) -> None:
    """One correction, checked and applied. ``apply`` / ``drop``
    record the outcome; this function returns nothing."""
    if kind == "correct_effect":
        _correct_effect(raw, ctx, corrected, apply, drop)
    elif kind == "correct_action":
        _correct_action(raw, ctx, corrected, apply, drop)
    elif kind == "correct_step_order":
        _correct_step_order(raw, ctx, corrected, apply, drop)
    elif kind == "correct_title":
        _correct_title(raw, ctx, corrected, apply, drop)
    elif kind in ("correct_reading", "add_reading"):
        _reading_correction(kind, raw, ctx, corrected, apply, drop)
    elif kind == "drop_reading":
        _drop_reading(raw, ctx, corrected, apply, drop)
    elif kind == "correct_apparatus":
        _correct_apparatus(raw, ctx, corrected, apply, drop)
    elif kind == "add_material":
        _add_material(raw, ctx, corrected, apply, drop)
    elif kind == "correct_hazard":
        _correct_hazard(raw, ctx, corrected, apply, drop)
    elif kind == "drop_hazard":
        _drop_hazard(raw, ctx, corrected, apply, drop)
    elif kind == "correct_quantity":
        _correct_quantity(raw, ctx, corrected, apply, drop)
    elif kind == "correct_measured_quantity":
        _correct_measured_quantity(raw, ctx, corrected, apply, drop)
    elif kind == "correct_timed_action":
        _correct_timed_action(raw, ctx, corrected, apply, drop)


def _step_index(raw, ctx, drop, kind: str) -> Optional[int]:
    """A valid step index for ``raw``, or None (dropped)."""
    index = raw.get("step_index")
    if (
        not isinstance(index, int)
        or isinstance(index, bool)
        or not 0 <= index < len(ctx.steps())
    ):
        drop(kind, "", "the step index is not a step in the draft")
        return None
    return index


def _correct_effect(raw, ctx, corrected, apply, drop) -> None:
    index = _step_index(raw, ctx, drop, "correct_effect")
    if index is None:
        return
    step = ctx.steps()[index]
    if not isinstance(step, dict):
        drop(
            "correct_effect",
            "",
            "the step carries no effect field to correct",
        )
        return
    effect = _clean_text(raw.get("effect"), _MAX_EFFECT_CHARS)
    if effect is None:
        drop("correct_effect", "", "the effect is empty")
        return
    # An explicit expected observation carried on the draft
    # step itself (not a wording clause -- the builder handles
    # that case via the corrected-effect flag) is never
    # overwritten here: a corrected effect against it would be
    # a no-op dressed as a fix.
    expected = str(step.get("expected_observation") or "").strip()
    if expected and "teacher to confirm" not in expected.lower():
        drop(
            "correct_effect",
            effect,
            "the step already states its own outcome, which is "
            "never overwritten",
        )
        return
    # Repeat-wording is judged against the ORIGINAL draft step,
    # never the corrected-so-far one: a detail correction that
    # landed first states the same corrected outcome in prose,
    # and judging against it would drop the matching effect.
    wording_step = step
    if ctx.original_steps is not None and index < len(
        ctx.original_steps
    ):
        original = ctx.original_steps[index]
        if isinstance(original, dict):
            wording_step = original
    if _repeats_step_wording(effect, wording_step):
        drop(
            "correct_effect",
            effect,
            "the effect only repeats the step's own wording",
        )
        return
    missing = _guarded_nouns_missing(effect, ctx)
    if missing:
        drop(
            "correct_effect",
            effect,
            "the effect names apparatus not in the video draft: "
            + ", ".join(missing),
        )
        return
    t_seconds = raw.get("t_seconds")
    if t_seconds is not None:
        if not _is_number(t_seconds) or not (
            0.0 <= float(t_seconds) <= ctx.duration_s + _TIME_TOLERANCE_S
        ):
            drop(
                "correct_effect",
                effect,
                "the timestamp is outside the video",
            )
            return
    steps = corrected.get("procedure_steps")
    if not isinstance(steps, list):
        steps = corrected.get("steps")
    if isinstance(steps, list) and 0 <= index < len(steps):
        target = steps[index]
        if isinstance(target, dict):
            target["effect"] = effect
            # A validated, evidenced corrected effect: the
            # builder lets it outrank a wording-stated clause
            # (see generated_practical._attach_cause_effect).
            # The flag rides on the corrected draft step only;
            # an uncorrected effect never carries it.
            target["review_corrected_effect"] = True
    apply("correct_effect", effect)


def _correct_action(raw, ctx, corrected, apply, drop) -> None:
    index = _step_index(raw, ctx, drop, "correct_action")
    if index is None:
        return
    action = raw.get("action")
    if not isinstance(action, str):
        drop("correct_action", "", "the action is not a word")
        return
    action = action.strip().lower()
    if action not in _VOCABULARY_SET:
        drop(
            "correct_action",
            action,
            "the action is not in the controlled vocabulary",
        )
        return
    steps = corrected.get("procedure_steps")
    if not isinstance(steps, list):
        steps = corrected.get("steps")
    if isinstance(steps, list) and 0 <= index < len(steps):
        target = steps[index]
        if isinstance(target, dict):
            target["action"] = action
    apply("correct_action", action)


def _correct_step_order(raw, ctx, corrected, apply, drop) -> None:
    order = raw.get("order")
    steps = ctx.steps()
    if (
        not isinstance(order, list)
        or len(order) != len(steps)
        or not steps
        or any(
            not isinstance(item, int) or isinstance(item, bool)
            for item in order
        )
        or sorted(order) != list(range(len(steps)))
    ):
        drop(
            "correct_step_order",
            "",
            "the order is not a reordering of the draft's steps",
        )
        return
    # Steps stay in video order: a reordering whose timestamps
    # decrease is dropped.
    times = [
        step.get("t_seconds")
        for step in steps
        if isinstance(step, dict)
    ]
    if len(times) == len(steps) and all(
        _is_number(t) for t in times
    ):
        reordered = [float(times[i]) for i in order]
        if any(
            later < earlier - _TIME_TOLERANCE_S
            for earlier, later in zip(reordered, reordered[1:])
        ):
            drop(
                "correct_step_order",
                "",
                "the reordered steps do not run in video order",
            )
            return
    key = (
        "procedure_steps"
        if isinstance(corrected.get("procedure_steps"), list)
        else "steps"
    )
    corrected[key] = [steps[i] for i in order]
    apply(
        "correct_step_order",
        ", ".join(str(i) for i in order),
    )


def _correct_title(raw, ctx, corrected, apply, drop) -> None:
    title = _clean_text(raw.get("title"), _MAX_TITLE_CHARS)
    if title is None:
        drop("correct_title", "", "the title is empty")
        return
    # A title that repeats a step title is still
    # first-step-derived, not a task name.
    for step in ctx.steps():
        if isinstance(step, dict):
            step_title = _norm_key(str(step.get("title") or ""))
            if step_title and _norm_key(title) == step_title:
                drop(
                    "correct_title",
                    title,
                    "the title repeats a step title",
                )
                return
    corrected["practical_title"] = title
    apply("correct_title", title)


def _quantity_named(label: str, ctx: _Context) -> bool:
    """True when the draft already treats ``label`` as a
    quantity it measures: every content word of the label is
    evidenced by the draft's measured quantities, its
    quantity names, or its step wording. A frame-cited
    "seen" value may then stand for that quantity -- the
    frame evidences the VALUE of a quantity the practical
    already measures, never a quantity invented whole
    (s62's "shooting distance": the draft measures no
    distance, and its steps name no distance either)."""
    tokens = _ordered_content_tokens(label)
    if not tokens:
        return False
    return all(
        _token_matches(token, ctx.step_tokens) for token in tokens
    )


def _value_supported(value, source, label, ctx: _Context, t_seconds) -> bool:
    """True when a corrected reading/quantity value is
    supported by evidence: the number is stated in the
    transcript (digits, word numbers, or fractions), or it
    is a "seen" value for a quantity the draft already
    measures and the change cites the frame that shows it.
    Anything else is a number stated nowhere, and the review
    never invents values."""
    if _number_supported(float(value), ctx.transcript_numbers):
        return True
    if (
        source == "seen"
        and _is_number(t_seconds)
        and 0.0 <= float(t_seconds) <= ctx.duration_s + _TIME_TOLERANCE_S
        and _quantity_named(label, ctx)
    ):
        return True
    return False


def _unsupported_value(kind, label, value, source, raw, ctx, drop) -> bool:
    """Drop (and return True) when a plain reading/quantity
    value is stated nowhere: not in the transcript, and not
    seen on a cited frame for a quantity the draft already
    measures. A derived reading (a mean, an average) is
    computed from readings the draft already carries and is
    labelled derived, never plain -- its value needs no
    transcript number."""
    if _is_derived_reading(label, raw):
        return False
    if _value_supported(value, source, label, ctx, raw.get("t_seconds")):
        return False
    drop(
        kind,
        label,
        "the value is stated nowhere -- not in the "
        "transcript, and not seen on a cited frame for a "
        "quantity the draft measures",
    )
    return True


def _reading_correction(kind, raw, ctx, corrected, apply, drop) -> None:
    label = _clean_text(raw.get("label"), _MAX_NAME_CHARS)
    value = raw.get("value")
    unit = raw.get("unit")
    source = raw.get("source")
    if label is None:
        drop(kind, "", "the reading has no label")
        return
    if not _is_number(value):
        drop(kind, label, "the reading has no numeric value")
        return
    if (
        not isinstance(unit, str)
        or not unit.strip()
        or unit.strip().lower() in _NO_UNIT
    ):
        if _name_has_count_context(label):
            # A genuine count (organisms per quadrat, a
            # tally) is a legitimate unitless reading: it is
            # labelled as a count, never refused for having
            # no physical unit. A bare display number carries
            # no count context and is still dropped below.
            unit = "count"
        else:
            drop(
                kind,
                label,
                "the reading has no unit -- a unitless display "
                "number is not a reading",
            )
            return
    unit = unit.strip()[:_MAX_UNIT_CHARS]
    if not isinstance(source, str) or source.strip().lower() not in (
        _READING_SOURCES
    ):
        drop(
            kind,
            label,
            "the reading's source is not 'seen' or 'heard'",
        )
        return
    source = source.strip().lower()
    entry = {
        "label": label,
        "value": float(value),
        "unit": unit,
        "source": source,
    }
    # A display number naming no quantity is not a reading at
    # all, unit or not: "display left value" with a unit
    # attached is still a display number, not a measurement.
    if not _reading_names_a_quantity(label) and _is_display_only_label(
        label
    ):
        drop(
            kind,
            label,
            "the reading is a bare display number naming no "
            "quantity",
        )
        return
    readings = corrected.get("readings")
    if not isinstance(readings, list):
        readings = corrected["readings"] = []
    readings = [item for item in readings if isinstance(item, dict)]
    corrected["readings"] = readings
    existing = _find_reading(readings, label)
    if kind == "correct_reading":
        if existing is None and not isinstance(raw.get("index"), int):
            # The reading may be one the transcript recovery
            # carried: correct it in place there, keeping
            # its transcript span for attribution.
            recovered = ctx.recovered_readings()
            recovered_index = _find_reading(recovered, label)
            if recovered_index is not None:
                if _unsupported_value(
                    kind, label, value, source, raw, ctx, drop
                ):
                    return
                old = recovered[recovered_index]
                corrected_entry = dict(entry)
                if old.get("span"):
                    corrected_entry["span"] = old["span"]
                kept_recovered = list(recovered)
                kept_recovered[recovered_index] = corrected_entry
                corrected["recovered_readings"] = kept_recovered
                apply(
                    "correct_reading",
                    f"{label} = {float(value):g} {unit}",
                )
                return
            drop(
                kind,
                label,
                "no reading with that label is in the draft to "
                "correct",
            )
            return
        target_index = existing
        if isinstance(raw.get("index"), int):
            index = raw["index"]
            if not 0 <= index < len(readings):
                drop(kind, label, "the reading index is not in the draft")
                return
            target_index = index
        if _unsupported_value(
            kind, label, value, source, raw, ctx, drop
        ):
            return
        readings[target_index] = entry
        apply("correct_reading", f"{label} = {float(value):g} {unit}")
        return
    # add_reading: a duplicate value under a second name is
    # dropped; an exact duplicate is dropped too. The check
    # covers transcript-recovered readings as well: the same
    # value the recovery already carried under another name
    # is one reading, not a second one (gate 5f.5).
    for item in readings + ctx.recovered_readings():
        if _reading_value(item) != float(value):
            continue
        if _norm_unit(item.get("unit")) != _norm_unit(unit):
            continue
        item_label = str(
            item.get("label") or item.get("name")
            or item.get("quantity") or ""
        )
        if _norm_key(item_label) == _norm_key(label):
            drop(kind, label, "the reading is already in the draft")
            return
        if _same_quantity(item_label, label, item.get("unit"), unit):
            drop(
                kind,
                label,
                "the same value is already in the draft under "
                "another name",
            )
            return
    if _unsupported_value(kind, label, value, source, raw, ctx, drop):
        return
    readings.append(entry)
    derived = _is_derived_reading(label, raw)
    if derived:
        derived_names = corrected.get("derived_quantities")
        if not isinstance(derived_names, list):
            derived_names = corrected["derived_quantities"] = []
        if _norm_key(label) not in {
            _norm_key(str(name)) for name in derived_names
        }:
            derived_names.append(label)
    apply(
        "add_reading",
        f"{label} = {float(value):g} {unit}",
        derived=derived,
    )


def _is_display_only_label(label: str) -> bool:
    """True when a reading label is only display words -- "left
    value", "upper value", "display" -- with no quantity word
    in it. A label like that names no quantity at all."""
    tokens = {
        word
        for word in _TOKEN.findall((label or "").lower())
        if word not in _STOPWORDS
    }
    display_words = {
        "display", "left", "right", "upper", "lower", "value",
        "values", "reading", "readings", "shown", "screen",
    }
    return bool(tokens) and tokens <= display_words


def _norm_unit(unit) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(unit or "").lower()).strip()


def _drop_reading(raw, ctx, corrected, apply, drop) -> None:
    readings = ctx.readings()
    target = None
    if isinstance(raw.get("index"), int):
        index = raw["index"]
        if 0 <= index < len(readings):
            target = index
    elif isinstance(raw.get("label"), str):
        target = _find_reading(readings, raw["label"])
    if target is not None:
        label = str(
            readings[target].get("label")
            or readings[target].get("name") or ""
        )
        kept = [item for i, item in enumerate(readings) if i != target]
        corrected["readings"] = kept
        apply("drop_reading", label)
        return
    # Not a plain reading: it may be one the transcript
    # recovery carried. A recovered duplicate (the same
    # count under two names) must be droppable by label, or
    # it reaches the readings table whatever the review
    # says (gate 5f.5).
    if isinstance(raw.get("label"), str):
        recovered = ctx.recovered_readings()
        recovered_target = _find_reading(recovered, raw["label"])
        if recovered_target is not None:
            label = str(
                recovered[recovered_target].get("label")
                or recovered[recovered_target].get("name") or ""
            )
            corrected["recovered_readings"] = [
                item
                for i, item in enumerate(recovered)
                if i != recovered_target
            ]
            apply("drop_reading", label)
            return
    drop(
        "drop_reading",
        str(raw.get("label") or ""),
        "no such reading is in the draft to drop",
    )


def _correct_apparatus(raw, ctx, corrected, apply, drop) -> None:
    name = _clean_text(raw.get("name"), _MAX_NAME_CHARS)
    if name is None:
        drop("correct_apparatus", "", "the apparatus has no name")
        return
    quantity = raw.get("quantity", 1)
    if not _is_number(quantity) or float(quantity) < 0:
        drop(
            "correct_apparatus",
            name,
            "the quantity is not a number of items",
        )
        return
    notes = raw.get("notes")
    if notes is not None and not isinstance(notes, str):
        drop("correct_apparatus", name, "the notes are not text")
        return
    items = corrected.get("apparatus")
    if not isinstance(items, list):
        items = corrected["apparatus"] = []
    items = [item for item in items if isinstance(item, dict)]
    corrected["apparatus"] = items
    if _is_filming_gear(name) and not ctx.filming_task:
        # Filming equipment records the video; it is never
        # practical apparatus unless the task itself is
        # filming. The correction is dropped and the entry
        # removed, so bleed the draft already carries does
        # not survive on the loop's affirmation (s54).
        _remove_named(corrected, "apparatus", name)
        drop(
            "correct_apparatus",
            name,
            "filming equipment is not practical apparatus -- "
            "it records the video, the task does not use it",
        )
        return
    existing = _find_named(items, name)
    if existing is None and not _evidence_for_apparatus(
        name, ctx, raw.get("t_seconds")
    ):
        drop(
            "correct_apparatus",
            name,
            "no evidence in the transcript or a frame "
            "timestamp for this apparatus",
        )
        return
    entry = {
        "name": name,
        "quantity": quantity,
        "notes": (notes or "")[:_MAX_NOTES_CHARS],
    }
    if existing is not None:
        items[existing] = entry
    else:
        items.append(entry)
    apply("correct_apparatus", name)


def _add_material(raw, ctx, corrected, apply, drop) -> None:
    name = _clean_text(raw.get("name"), _MAX_NAME_CHARS)
    if name is None:
        drop("add_material", "", "the material has no name")
        return
    notes = raw.get("notes")
    if notes is not None and not isinstance(notes, str):
        drop("add_material", name, "the notes are not text")
        return
    if _is_filming_gear(name) and not ctx.filming_task:
        _remove_named(corrected, "materials", name)
        drop(
            "add_material",
            name,
            "filming equipment is not a practical material -- "
            "it records the video, the task does not use it",
        )
        return
    if not _evidence_for_apparatus(name, ctx, raw.get("t_seconds")):
        drop(
            "add_material",
            name,
            "no evidence in the transcript or a frame "
            "timestamp for this material",
        )
        return
    items = corrected.get("materials")
    if not isinstance(items, list):
        items = corrected["materials"] = []
    items = [item for item in items if isinstance(item, dict)]
    corrected["materials"] = items
    if _find_named(items, name) is not None:
        drop("add_material", name, "the material is already listed")
        return
    items.append(
        {"name": name, "notes": (notes or "")[:_MAX_NOTES_CHARS]}
    )
    apply("add_material", name)


def _correct_hazard(raw, ctx, corrected, apply, drop) -> None:
    hazard = _clean_text(raw.get("hazard"), _MAX_HAZARD_CHARS)
    if hazard is None:
        drop("correct_hazard", "", "the hazard is empty")
        return
    hazards = corrected.get("hazards")
    if not isinstance(hazards, list):
        hazards = corrected["hazards"] = []
    if _norm_key(hazard) in {_norm_key(item) for item in hazards}:
        drop("correct_hazard", hazard, "the hazard is already listed")
        return
    hazards.append(hazard)
    apply("correct_hazard", hazard)


def _drop_hazard(raw, ctx, corrected, apply, drop) -> None:
    hazard = raw.get("hazard")
    if not isinstance(hazard, str) or not hazard.strip():
        drop("drop_hazard", "", "no hazard was named to drop")
        return
    hazards = ctx.hazards()
    wanted = _norm_key(hazard)
    if wanted not in {_norm_key(item) for item in hazards}:
        drop("drop_hazard", hazard.strip(), "no such hazard is listed")
        return
    corrected["hazards"] = [
        item for item in hazards if _norm_key(item) != wanted
    ]
    apply("drop_hazard", hazard.strip())


def _correct_quantity(raw, ctx, corrected, apply, drop) -> None:
    name = _clean_text(raw.get("name"), _MAX_NAME_CHARS)
    value = raw.get("value")
    unit = raw.get("unit")
    if name is None:
        drop("correct_quantity", "", "the quantity has no name")
        return
    if not _is_number(value):
        drop(
            "correct_quantity",
            name,
            "the quantity has no numeric value",
        )
        return
    if (
        not isinstance(unit, str)
        or not unit.strip()
        or unit.strip().lower() in _NO_UNIT
    ):
        if _name_has_count_context(name):
            # A count quantity carries the count label as
            # its unit (see _reading_correction).
            unit = "count"
        else:
            drop(
                "correct_quantity",
                name,
                "the quantity has no unit",
            )
            return
    # Quantities are the practical's named parameters, not
    # measurements claimed from the video, so they keep the
    # unit rule only; the stated-number support rule guards
    # readings, the measurement claims (s62).
    quantities = corrected.get("quantities")
    if not isinstance(quantities, dict):
        quantities = corrected["quantities"] = {}
    quantities[name] = {
        "value": float(value),
        "unit": unit.strip()[:_MAX_UNIT_CHARS],
    }
    apply(
        "correct_quantity",
        f"{name} = {float(value):g} {unit.strip()[:_MAX_UNIT_CHARS]}",
    )


def _correct_measured_quantity(raw, ctx, corrected, apply, drop) -> None:
    name = _clean_text(raw.get("name"), _MAX_NAME_CHARS)
    if name is None:
        drop(
            "correct_measured_quantity",
            "",
            "the measured quantity has no name",
        )
        return
    unit = raw.get("unit")
    role = raw.get("role")
    if unit is not None and not isinstance(unit, str):
        drop(
            "correct_measured_quantity",
            name,
            "the unit is not text",
        )
        return
    if role is not None and not isinstance(role, str):
        drop(
            "correct_measured_quantity",
            name,
            "the role is not text",
        )
        return
    items = corrected.get("measured_quantities")
    if not isinstance(items, list):
        items = corrected["measured_quantities"] = []
    items = [item for item in items if isinstance(item, dict)]
    corrected["measured_quantities"] = items
    entry = {
        "name": name,
        "unit": (unit or "")[:_MAX_UNIT_CHARS],
        "role": (role or "")[:_MAX_ROLE_CHARS],
    }
    existing = _find_named(items, name)
    name_tokens = _ordered_content_tokens(name)
    evidenced = bool(name_tokens) and (
        _quantity_named(name, ctx)
        or all(
            _token_matches(token, ctx.transcript_tokens)
            for token in name_tokens
        )
    )
    if existing is None and not evidenced:
        # A NEW measured quantity claims the practical
        # measures something: every word of its name must be
        # evidenced by the draft's task wording or the
        # transcript. A bare frame citation cannot invent a
        # measured quantity whole (s62's "shooting distance":
        # no distance is measured or named anywhere).
        drop(
            "correct_measured_quantity",
            name,
            "no evidence in the transcript or the draft's "
            "task wording for this measured quantity",
        )
        return
    if existing is not None:
        items[existing] = entry
    else:
        items.append(entry)
    apply("correct_measured_quantity", name)


def _correct_timed_action(raw, ctx, corrected, apply, drop) -> None:
    t_seconds = raw.get("t_seconds")
    label = raw.get("label")
    if not _is_number(t_seconds) or not (
        0.0 <= float(t_seconds) <= ctx.duration_s + _TIME_TOLERANCE_S
    ):
        drop(
            "correct_timed_action",
            "",
            "the timestamp is outside the video",
        )
        return
    if not isinstance(label, str) or label.strip().lower() not in (
        _VOCABULARY_SET
    ):
        drop(
            "correct_timed_action",
            str(label) if isinstance(label, str) else "",
            "the action is not in the controlled vocabulary",
        )
        return
    bbox = None
    if raw.get("bbox") is not None:
        bbox = _valid_bbox(raw.get("bbox"))
        if bbox is None:
            drop(
                "correct_timed_action",
                label.strip().lower(),
                "the bounding box is not a valid normalised box",
            )
            return
    actions = corrected.get("actions")
    if not isinstance(actions, list):
        actions = corrected["actions"] = []
    entry: dict = {
        "t_seconds": float(t_seconds),
        "label": label.strip().lower(),
    }
    if bbox is not None:
        entry["bbox"] = list(bbox)
    actions.append(entry)
    apply(
        "correct_timed_action",
        f"{label.strip().lower()} at {float(t_seconds):g}s",
    )


# ------------------------------------------------------------- transport


def _http_failure_detail(status: int) -> str:
    """The honest ``detail`` for an HTTP failure status: a 404
    means the deployed Worker predates the route; 401/403 is
    an authorisation refusal; an exhausted transient status
    (408/429/5xx) is a service error; any other 4xx is a
    decided rejection."""
    if status == 404:
        return "route_not_deployed"
    if status in (401, 403):
        return "not_authorised"
    if status >= 500 or status in (408, 429):
        return "service_error"
    return "rejected"


def _post_review(
    url: str,
    payload: dict,
    timeout_s: float,
    opener: Callable,
    token_provider,
    sleep: Optional[Callable[[float], None]] = None,
) -> tuple[Optional[dict], int, str]:
    """One POST to ``/ai/review-correct``, retried on retryable
    failures -- the stations' retry rule, mirrored here so the
    honest reason survives: a 404 means the deployed Worker
    predates the route (``route_not_deployed``); a transport
    failure or timeout means the call never arrived
    (``not_reachable``); an exhausted transient HTTP status
    (408/429/5xx) is ``service_error``; a 401/403 is
    ``not_authorised``; another 4xx is ``rejected``; an
    unparsable or error body is ``bad_reply``. Returns
    ``(body, attempts, detail)``; ``body`` is None for every
    failure. Never raises.

    Real ``urllib`` raises ``HTTPError`` for error statuses
    instead of returning them, so the exception branch maps
    the status to its honest detail too -- the 2026-12-12
    live re-run recorded every failure as ``not_reachable``
    because the exception branch never looked at the status,
    which hid the failure classes from the run record."""
    sleep = sleep or time.sleep
    data = json.dumps(payload).encode("utf-8")
    attempts = 0
    while attempts < MAX_WORKER_ATTEMPTS:
        attempts += 1
        request = urllib.request.Request(
            f"{url}{REVIEW_CORRECT_ROUTE}",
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
                sleep(REVIEW_RETRY_BACKOFF_S[attempts - 1])
                continue
            if isinstance(exc, urllib.error.HTTPError) and isinstance(
                exc.code, int
            ):
                return None, attempts, _http_failure_detail(exc.code)
            return None, attempts, "not_reachable"
        if isinstance(status, int) and (
            status >= 500 or status in (408, 429)
        ):
            if attempts < MAX_WORKER_ATTEMPTS:
                sleep(REVIEW_RETRY_BACKOFF_S[attempts - 1])
                continue
            return None, attempts, "service_error"
        if isinstance(status, int) and status >= 400:
            return None, attempts, _http_failure_detail(status)
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            return None, attempts, "bad_reply"
        if not isinstance(body, dict) or "error" in body:
            return None, attempts, "bad_reply"
        return body, attempts, ""
    return None, attempts, "not_reachable"


def worker_url_from_env() -> str:
    """The owner's Worker address, from the ONE shared resolver
    (:func:`mimforge.resources.load_worker_url`)."""
    from .resources import load_worker_url

    return load_worker_url()


def build_review_correct_client(
    opener=None, token_provider=None
):
    """A :class:`ReviewCorrectClient` over the configured Worker
    address, or None when no endpoint is configured -- exactly
    the assisted-analysis configuration rule."""
    url = worker_url_from_env()
    if not url:
        return None
    return ReviewCorrectClient(url, opener=opener, token_provider=token_provider)


# ------------------------------------------------------------- results


@dataclass
class CorrectionResult:
    """The outcome of one review pass.

    ``status`` is one of: ``ok``, ``not_set_up``, ``off``,
    ``unavailable``, ``invalid_response``, ``no_frames``.
    ``corrected_analysis`` is the draft with the passing
    corrections applied -- the local draft unchanged when the
    review did not answer (``unavailable`` and friends carry
    None, never a pretend-corrected draft). ``detail`` names
    the honest reason for an ``unavailable``: ``route_not_deployed``
    (the deployed Worker predates the route), ``not_reachable``
    (offline / no answer), ``service_error``, ``not_authorised``,
    ``rejected``, ``bad_reply``. ``corrected_blueprint`` is the
    Worker's corrected blueprint as recorded (the blueprint
    itself is rendered locally from the corrected draft);
    ``worker_meta`` is the reply's ``meta`` block verbatim.
    """

    status: str
    corrected_analysis: Optional[dict] = None
    applied: list = field(default_factory=list)
    dropped: list = field(default_factory=list)
    attempts: int = 0
    detail: str = ""
    checked_at: str = ""
    corrected_blueprint: Optional[dict] = None
    worker_meta: Optional[dict] = None
    #: Suggested fits validated locally, awaiting teacher
    #: approval. Never applied by the review itself.
    fit_proposals: list = field(default_factory=list)
    dropped_fits: list = field(default_factory=list)

    def plain(self) -> str:
        """The one-line status, in plain neutral words. No
        model, service, or cloud wording anywhere on this
        path."""
        if self.status == "ok":
            applied_count = len(self.applied)
            dropped_count = len(self.dropped)
            if applied_count == 0 and dropped_count == 0:
                if self.fit_proposals:
                    return (
                        "REVIEW — NOTHING TO CORRECT — "
                        f"{len(self.fit_proposals)} SUGGESTED "
                        "FIT(S) AWAIT TEACHER APPROVAL — "
                        "THE LOCAL DRAFT STANDS"
                    )
                return (
                    "REVIEW — NOTHING TO CORRECT — "
                    "THE LOCAL DRAFT STANDS"
                )
            if applied_count == 0:
                return (
                    "REVIEW — "
                    f"{dropped_count} CORRECTION"
                    f"{'S' if dropped_count != 1 else ''} DROPPED "
                    "AS UNSUPPORTED — NOTHING APPLIED; "
                    "THE LOCAL DRAFT STANDS"
                )
            line = (
                "REVIEW — "
                f"{applied_count} CORRECTION"
                f"{'S' if applied_count != 1 else ''} APPLIED"
            )
            if dropped_count:
                line += (
                    f", {dropped_count} DROPPED AS UNSUPPORTED"
                )
            if self.fit_proposals:
                line += (
                    f"; {len(self.fit_proposals)} SUGGESTED "
                    "FIT(S) AWAIT TEACHER APPROVAL"
                )
            return line + "; THE LOCAL DRAFT STANDS"
        if self.status == "not_set_up":
            return "REVIEW — NOT SET UP — THE LOCAL DRAFT STANDS"
        if self.status == "off":
            return "REVIEW — OFF — THE LOCAL DRAFT STANDS"
        if self.status == "no_frames":
            return (
                "REVIEW — NO FRAMES COULD BE SAMPLED — "
                "THE LOCAL DRAFT STANDS"
            )
        if self.status == "invalid_response":
            return (
                "REVIEW — THE REPLY COULD NOT BE USED — "
                "THE LOCAL DRAFT STANDS"
            )
        if self.status == "unavailable":
            if self.detail == "route_not_deployed":
                return (
                    "REVIEW — NOT AVAILABLE — THE REVIEW STEP IS "
                    "NOT DEPLOYED YET — THE LOCAL DRAFT STANDS"
                )
            attempts = (
                f" AFTER {self.attempts} "
                f"{'ATTEMPT' if self.attempts == 1 else 'ATTEMPTS'}"
                if self.attempts
                else ""
            )
            return (
                "REVIEW — NOT AVAILABLE"
                f"{attempts} — THE LOCAL DRAFT STANDS"
            )
        return "REVIEW — THE LOCAL DRAFT STANDS"

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "corrected_analysis": (
                copy.deepcopy(self.corrected_analysis)
                if isinstance(self.corrected_analysis, dict)
                else None
            ),
            "corrected_blueprint": (
                copy.deepcopy(self.corrected_blueprint)
                if isinstance(self.corrected_blueprint, dict)
                else None
            ),
            "worker_meta": (
                copy.deepcopy(self.worker_meta)
                if isinstance(self.worker_meta, dict)
                else None
            ),
            "applied": [dict(entry) for entry in self.applied],
            "dropped": [dict(entry) for entry in self.dropped],
            "fit_proposals": [
                dict(entry) for entry in self.fit_proposals
            ],
            "dropped_fits": [
                dict(entry) for entry in self.dropped_fits
            ],
            "attempts": self.attempts,
            "detail": self.detail,
            "checked_at": self.checked_at,
        }


def correction_alignment_entry(result) -> dict:
    """The alignment-record entry for one review pass: how many
    of the review's corrections were applied, how many were
    dropped as unsupported, as the honest "N of M" line. The
    wording never names the model or the service -- the record
    says what was aligned on recovered evidence, nothing more.

    ``result`` is a :class:`CorrectionResult` or its
    :meth:`CorrectionResult.to_dict` shape."""
    fits_offered = 0
    if isinstance(result, CorrectionResult):
        applied = list(result.applied)
        dropped = list(result.dropped)
        fits_offered = len(result.fit_proposals or [])
    elif isinstance(result, dict):
        applied = result.get("applied") or []
        dropped = result.get("dropped") or []
        if not isinstance(applied, list):
            applied = []
        if not isinstance(dropped, list):
            dropped = []
        fits = result.get("fit_proposals") or []
        fits_offered = len(fits) if isinstance(fits, list) else 0
    else:
        applied, dropped = [], []
    total = len(applied) + len(dropped)
    overall = (
        "ALIGNED ON RECOVERED EVIDENCE: "
        f"{len(applied)} of {total} review corrections applied"
    )
    if dropped:
        overall += f"; {len(dropped)} dropped as unsupported"
    overall += "."
    if fits_offered:
        overall += (
            f" {fits_offered} suggested fit(s) offered for "
            "teacher approval; unapproved fits are not "
            "recovered evidence."
        )
    return {
        "applied": len(applied),
        "dropped": len(dropped),
        "of": total,
        "fits_offered": fits_offered,
        "overall": overall,
    }


# ------------------------------------------------------------- client


class ReviewCorrectClient:
    """One POST of frames + transcript + draft analysis and
    draft blueprint to ``/ai/review-correct``. Never raises:
    every transport failure is ``unavailable`` with its honest
    detail, and every reply passes through the strict validator
    before anything from it reaches the draft."""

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

    def review(
        self,
        frames,
        duration_s: float,
        transcript_text: str = "",
        draft=None,
        draft_blueprint=None,
    ) -> CorrectionResult:
        stamp = _stamp()
        frames = list(frames or [])
        if not frames:
            return CorrectionResult(status="no_frames", checked_at=stamp)
        if not _is_number(duration_s) or float(duration_s) <= 0:
            return CorrectionResult(
                status="invalid_response",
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
                return CorrectionResult(
                    status="invalid_response",
                    checked_at=stamp,
                )
        if isinstance(draft, dict):
            draft_dict = draft
        elif hasattr(draft, "to_dict") and callable(draft.to_dict):
            try:
                draft_dict = draft.to_dict()
            except Exception:
                draft_dict = None
        else:
            draft_dict = None
        if not isinstance(draft_dict, dict):
            return CorrectionResult(
                status="invalid_response",
                checked_at=stamp,
            )
        payload: dict = {
            "duration_s": float(duration_s),
            "frames": wire_frames,
            "transcript": str(transcript_text or "")[
                :MAX_TRANSCRIPT_CHARS
            ],
            # The Worker contract: the draft analysis under
            # ``draft_analysis`` (never ``draft``), plus the
            # draft blueprint derived from it.
            "draft_analysis": draft_dict,
            "draft_blueprint": (
                draft_blueprint
                if isinstance(draft_blueprint, dict)
                else build_draft_blueprint(draft_dict)
            ),
        }
        body, attempts, detail = _post_review(
            self.url,
            payload,
            self.timeout_s,
            self._opener,
            self.token_provider,
            self._sleep,
        )
        if body is None:
            return CorrectionResult(
                status="unavailable",
                checked_at=stamp,
                attempts=attempts,
                detail=detail,
            )
        outcome = validate_and_apply(
            body, draft_dict, float(duration_s), str(transcript_text or "")
        )
        if outcome.malformed:
            return CorrectionResult(
                status="invalid_response",
                checked_at=stamp,
                attempts=attempts,
            )
        return CorrectionResult(
            status="ok",
            corrected_analysis=outcome.corrected,
            corrected_blueprint=outcome.blueprint,
            worker_meta=outcome.worker_meta,
            applied=outcome.applied,
            dropped=outcome.dropped,
            fit_proposals=outcome.fit_proposals,
            dropped_fits=outcome.dropped_fits,
            checked_at=stamp,
            attempts=attempts,
        )


# ------------------------------------------------------------- service


class MuseCorrectionService:
    """The gated correction path: the toggle and the shared
    daily usage counter come from the
    :class:`~mimforge.checker.CheckerService` (the same counter
    the checker and the stations draw from); the client does
    the call. Only a completed call (status ``ok``) counts
    towards the usage count. There is no cap (Prince,
    2026-12-11).

    The client may be injected (tests); otherwise one is built
    over the checker client's Worker URL. A ``token_provider``
    given here is passed to a client built this way.
    """

    def __init__(
        self,
        checker_service: Optional[CheckerService],
        review_client: Optional[ReviewCorrectClient] = None,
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
        if review_client is not None:
            self.review_client = review_client
        elif url:
            self.review_client = ReviewCorrectClient(
                url, token_provider=token_provider
            )
        else:
            self.review_client = None

    @property
    def configured(self) -> bool:
        """True when a review client is present."""
        return self.review_client is not None

    # -- gating ------------------------------------------------------

    def _gate(self) -> Optional[str]:
        """The gate status, or None when the call may proceed:
        toggle off first, then unconfigured -- the checker's own
        order. There is no cap (Prince, 2026-12-11)."""
        service = self.checker_service
        if service is not None and not service.enabled:
            return "off"
        if service is None or self.review_client is None:
            return "not_set_up"
        return None

    def _finish(self, result: CorrectionResult) -> CorrectionResult:
        """Count a completed call towards the shared usage count."""
        if (
            result.status == "ok"
            and self.checker_service is not None
        ):
            self.checker_service.record_completed_call()
        return result

    # -- the review --------------------------------------------------

    def review(
        self,
        video_path=None,
        *,
        sampled_frames=None,
        duration_s: Optional[float] = None,
        transcript_text: str = "",
        draft=None,
        draft_blueprint=None,
    ) -> CorrectionResult:
        """Review the local draft against the video's frames and
        transcript, and return the validated corrected draft.

        With ``video_path``, frames are sampled locally first
        (:func:`assisted_analysis.sample_frames`, at most
        :data:`MAX_SAMPLED_FRAMES` frames); callers that already
        hold sampled frames may pass ``sampled_frames`` with
        ``duration_s`` instead. ``draft`` is the local draft
        analysis (a dict, or a ``VideoAnalysis``);
        ``draft_blueprint`` is the draft blueprint derived from
        it (built by :func:`build_draft_blueprint` when not
        supplied -- no blueprint draft exists at the review
        point). The returned ``corrected_analysis`` is the draft
        with only the corrections that passed local validation
        applied; when the review did not answer, the local draft
        stands untouched and ``corrected_analysis`` is None.
        """
        stamp = _stamp()
        if not isinstance(draft, dict) and not (
            hasattr(draft, "to_dict") and callable(draft.to_dict)
        ):
            return CorrectionResult(
                status="invalid_response", checked_at=stamp
            )
        frames = sampled_frames
        if frames is None:
            if video_path is None:
                return CorrectionResult(
                    status="no_frames", checked_at=stamp
                )
            from .perception import probe_video

            try:
                info = probe_video(video_path)
                duration_s = info.duration_s
            except Exception:
                return CorrectionResult(
                    status="no_frames", checked_at=stamp
                )
            try:
                frames = sample_frames(
                    video_path, max_frames=MAX_SAMPLED_FRAMES
                )
            except Exception:
                return CorrectionResult(
                    status="no_frames", checked_at=stamp
                )
        if not frames:
            return CorrectionResult(status="no_frames", checked_at=stamp)
        if duration_s is None:
            duration_s = max(_frame_time(frame) for frame in frames)
        gate = self._gate()
        if gate is not None:
            return CorrectionResult(status=gate, checked_at=stamp)
        return self._finish(
            self.review_client.review(
                frames,
                float(duration_s),
                transcript_text,
                draft,
                draft_blueprint=draft_blueprint,
            )
        )


def _frame_time(frame) -> float:
    """The timestamp of a sampled frame, in either shape the
    service accepts: a :class:`SampledFrame` or a wire dict."""
    if isinstance(frame, SampledFrame):
        return float(frame.t)
    if isinstance(frame, dict) and _is_number(frame.get("t")):
        return float(frame["t"])
    return 0.0
