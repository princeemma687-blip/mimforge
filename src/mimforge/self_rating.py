"""The blueprint self-check loop: rate the draft, correct, re-rate.

After the generated practical is built (and before it is applied
or rendered), the app sends the sampled frames, the transcript,
the analysis, a summary of the blueprint draft and the design to
the Worker's ``/ai/rate-blueprint`` route. The route answers with
a rating over seven dimensions. The rating is re-checked LOCALLY
before anything is believed: every dimension is capped by a
deterministic ceiling computed from the draft's own metrics (a
draft with no recovered cause-and-effect cannot score highly on
cause-and-effect, whatever the reply claims), and the overall is
recomputed from the capped dimensions with fixed weights. The
reply's own overall is recorded, never trusted above the ceiling.

The loop runs at most :data:`MAX_RATING_ROUNDS` rating rounds.
A draft scoring at least :data:`RENDER_THRESHOLD` is rendered.
Below the bar, the rating's feedback (weakest dimensions,
correction targets, gaps) goes to the review route as
``rating_feedback`` and the corrected draft is rebuilt and
re-rated; when the design fit is the weakest dimension the
design station is asked again as well. The best-scoring draft
is kept: a correction that makes the draft worse never replaces
a better earlier draft. When the rounds run out below the bar,
the best draft is rendered with the honest record that it
rendered below the check bar, gaps listed.

No-fail rule: when the rating cannot be reached (transport
failure, route not deployed, no frames), the best available
draft is still rendered. The record says plainly that the
blueprint was not rated and why, and the gaps are listed --
a score is never invented for an unrated blueprint.

The wire contract (Worker A's route)::

    POST /ai/rate-blueprint
    {duration_s, frames, transcript, analysis, blueprint_draft,
     design, rating_round, previous_rating}
      -> {rating: {overall, dimension_scores{step_fidelity,
           cause_effect, readings, apparatus, hazards,
           design_fit, completeness}, dimension_notes,
           weakest_dimensions, gaps, correction_targets,
           confidence, round, render_ready}, meta}

The review route accepts an optional ``rating_feedback``
``{round, overall, weakest_dimensions, correction_targets,
gaps}``; :meth:`RatingService.correct_with_feedback` sends it
and validates the reply through exactly the same local
validator the plain review uses.

Every user-facing string on this path is plain and neutral:
the working screens say "BLUEPRINT CHECK", never naming the
underlying model or service.
"""

from __future__ import annotations

import copy
import json
import math
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Optional

from .assisted_analysis import (
    MAX_SAMPLED_FRAMES,
    MAX_WORKER_ATTEMPTS,
    SampledFrame,
    is_retryable_worker_error,
    sample_frames,
)
from .checker import WORKER_USER_AGENT

__all__ = [
    "DEFAULT_TIMEOUT_S",
    "DIMENSIONS",
    "DIMENSION_WEIGHTS",
    "MAX_RATING_ROUNDS",
    "PROGRESS_STAGES",
    "RATE_BLUEPRINT_ROUTE",
    "RENDER_THRESHOLD",
    "RatingClient",
    "RatingLoopOutcome",
    "RatingResult",
    "RatingService",
    "StageProgress",
    "apply_local_ceilings",
    "build_blueprint_draft_summary",
    "build_rating_client",
    "dimension_caps",
    "metrics_from_summary",
    "parse_rating_body",
    "rating_alignment_line",
    "run_rating_loop",
    "score_blueprint_metrics",
    "weighted_overall",
]

#: The Worker rating route, relative to the Worker base URL.
RATE_BLUEPRINT_ROUTE = "/ai/rate-blueprint"

#: Timeout per rating attempt (seconds), mirroring the review
#: route's budget: the Worker budgets its own provider retries,
#: so the client waits long enough for its honest answer.
DEFAULT_TIMEOUT_S = 150.0

#: Seconds slept between rating attempts (the review route's
#: backoff, mirrored).
RATING_RETRY_BACKOFF_S: tuple[float, ...] = (2.0, 6.0)

#: At most this many rating rounds run for one blueprint.
MAX_RATING_ROUNDS = 3

#: A draft scoring at least this renders without another round.
RENDER_THRESHOLD = 6.5

#: At most this many transcript characters travel with a rating.
MAX_TRANSCRIPT_CHARS = 8000

#: The seven rated dimensions, in report order.
DIMENSIONS: tuple[str, ...] = (
    "step_fidelity",
    "cause_effect",
    "readings",
    "apparatus",
    "hazards",
    "design_fit",
    "completeness",
)

#: The fixed weights the overall is recomputed from (sum 100).
DIMENSION_WEIGHTS: dict[str, float] = {
    "step_fidelity": 20.0,
    "cause_effect": 20.0,
    "readings": 15.0,
    "apparatus": 10.0,
    "hazards": 10.0,
    "design_fit": 15.0,
    "completeness": 10.0,
}

#: A teacher-confirm effect (inferred from the step wording,
#: not recovered from the video) counts this much of a
#: recovered one in the cause-and-effect ceiling.
TEACHER_CONFIRM_CE_WEIGHT = 0.35

#: The readings ceiling when no reading was expected at all
#: (the evidence carried no measured quantity): neutral-low,
#: because there is nothing measured to rate highly.
READINGS_NO_EXPECTED_CAP = 5.0

#: The completeness ceiling when the evidence signalled no
#: distinct tests to account for.
COMPLETENESS_NO_SIGNAL_CAP = 7.0

#: The design-fit ceiling for a present design with no
#: unaddressed physical limitation, and for one whose
#: capability record covers every step.
DESIGN_PRESENT_CAP = 8.5
DESIGN_FULL_COVERAGE_CAP = 9.5
DESIGN_MISSING_CAP = 4.0
DESIGN_IMPOSSIBLE_CAP = 3.0

#: Placeholder hazard wordings that are not a recovered hazard.
_HAZARD_PLACEHOLDERS = (
    "hazards not established",
    "teacher review required before use",
    "not known until",
)


# ------------------------------------------------------------- helpers


def _is_number(value) -> bool:
    """A finite JSON number. Booleans are never numbers."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _clamp10(value) -> float:
    if not _is_number(value):
        return 0.0
    return min(10.0, max(0.0, float(value)))


def _clean(value, max_chars: int = 300) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:max_chars].strip()


def _count(value) -> int:
    if _is_number(value):
        return max(0, int(value))
    return 0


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


def _http_failure_detail(status: int) -> str:
    """The honest detail for an HTTP failure status: a 404
    means the deployed Worker predates the route; a 401/403
    is not authorised; any other 4xx was rejected."""
    if status == 404:
        return "route_not_deployed"
    if status in (401, 403):
        return "not_authorised"
    return "rejected"


def _post_json(
    url: str,
    route: str,
    payload: dict,
    timeout_s: float,
    opener,
    token_provider,
    sleep: Optional[Callable[[float], None]] = None,
) -> tuple[Optional[dict], int, str]:
    """One POST to a Worker route, retried on retryable
    failures -- the review route's retry rule, mirrored so
    the honest reason survives: a 404 is
    ``route_not_deployed``; a transport failure is
    ``not_reachable``; an exhausted transient status
    (408/429/5xx) is ``service_error``; a 401/403 is
    ``not_authorised``; another 4xx is ``rejected``; an
    unparsable or error body is ``bad_reply``. Returns
    ``(body, attempts, detail)``; ``body`` is None for every
    failure. Never raises."""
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
                sleep(RATING_RETRY_BACKOFF_S[attempts - 1])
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
                sleep(RATING_RETRY_BACKOFF_S[attempts - 1])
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


def _wire_frames(frames) -> Optional[list]:
    """The frames in wire shape, or None when any frame is
    neither a :class:`SampledFrame` nor a wire dict."""
    wire: list[dict] = []
    for frame in frames or []:
        if isinstance(frame, SampledFrame):
            wire.append(frame.to_wire())
        elif (
            isinstance(frame, dict)
            and _is_number(frame.get("t"))
            and isinstance(frame.get("jpeg_b64"), str)
        ):
            wire.append(
                {"t": float(frame["t"]), "jpeg_b64": frame["jpeg_b64"]}
            )
        else:
            return None
    return wire


def _frame_time(frame) -> float:
    if isinstance(frame, SampledFrame):
        return float(frame.t)
    if isinstance(frame, dict) and _is_number(frame.get("t")):
        return float(frame["t"])
    return 0.0


# ------------------------------------------------- local ceilings / scorer


def _metrics(metrics) -> dict:
    """The metrics dict with every known key defaulted, so the
    ceiling code reads one shape whoever built the metrics."""
    raw = metrics if isinstance(metrics, dict) else {}
    out = {
        "steps_total": _count(raw.get("steps_total")),
        "steps_accounted": _count(raw.get("steps_accounted")),
        "ce_recovered": _count(raw.get("ce_recovered")),
        "ce_teacher_confirm": _count(raw.get("ce_teacher_confirm")),
        "ce_absent": _count(raw.get("ce_absent")),
        "readings_supported": _count(raw.get("readings_supported")),
        "readings_expected": _count(raw.get("readings_expected")),
        "apparatus_count": _count(raw.get("apparatus_count")),
        "apparatus_matched": _count(raw.get("apparatus_matched")),
        "apparatus_of": _count(raw.get("apparatus_of")),
        "hazards_real": _count(raw.get("hazards_real")),
        "hazards_fitted": _count(raw.get("hazards_fitted")),
        "design_present": bool(raw.get("design_present")),
        "design_full_coverage": bool(raw.get("design_full_coverage")),
        "physical_impossible_unaddressed": bool(
            raw.get("physical_impossible_unaddressed")
        ),
        "completeness_accounted": _count(
            raw.get("completeness_accounted")
        ),
        "completeness_total": _count(raw.get("completeness_total")),
        "cannot_identify_count": _count(
            raw.get("cannot_identify_count")
        ),
        "invented_actions": _count(raw.get("invented_actions")),
        "wrong_task": bool(raw.get("wrong_task")),
    }
    ce_total = _count(raw.get("ce_total"))
    if ce_total > 0:
        out["ce_total"] = ce_total
    else:
        out["ce_total"] = (
            out["ce_recovered"]
            + out["ce_teacher_confirm"]
            + out["ce_absent"]
        )
    return out


def dimension_caps(metrics) -> dict:
    """The deterministic ceiling for every dimension, computed
    from the draft's own metrics. A rating dimension may not
    score above its ceiling: the ceiling is what the recovered
    evidence can support, whatever a reply claims.

    - ``cause_effect``: recovered effects count in full,
      teacher-confirm inferences count
      :data:`TEACHER_CONFIRM_CE_WEIGHT`; an invented action
      caps the dimension at 3.
    - ``readings``: supported over expected; no supported
      reading caps at 2, and no expected reading at all caps
      at :data:`READINGS_NO_EXPECTED_CAP`.
    - ``completeness``: accounted over signalled tests; a
      wrong-task draft caps at 3.
    - ``step_fidelity``: accounted over total steps; an
      invented action caps at 4, a wrong-task draft at 5.
    - ``apparatus``: matched over carried, scaled by how
      much apparatus the draft actually carries (one item
      for a multi-step task is thin, however well matched).
    - ``hazards``: recovered hazards score by count; a
      fitted-only hazard scores lower; no established hazard
      scores 2.5 (honest, but weak).
    - ``design_fit``: a missing design caps at 4; an
      unaddressed physically impossible step caps at 3.
    """
    m = _metrics(metrics)
    caps: dict[str, float] = {}

    if m["ce_total"] > 0:
        ce_cap = 10.0 * (
            m["ce_recovered"]
            + TEACHER_CONFIRM_CE_WEIGHT * m["ce_teacher_confirm"]
        ) / m["ce_total"]
    else:
        ce_cap = 3.0
    if m["invented_actions"] > 0:
        ce_cap = min(ce_cap, 3.0)
    caps["cause_effect"] = round(min(10.0, ce_cap), 3)

    if m["readings_expected"] > 0:
        readings_cap = (
            10.0 * m["readings_supported"] / m["readings_expected"]
        )
        if m["readings_supported"] == 0:
            readings_cap = min(readings_cap, 2.0)
    else:
        readings_cap = READINGS_NO_EXPECTED_CAP
    caps["readings"] = round(min(10.0, readings_cap), 3)

    if m["completeness_total"] > 0:
        completeness_cap = (
            10.0
            * m["completeness_accounted"]
            / m["completeness_total"]
        )
    else:
        completeness_cap = COMPLETENESS_NO_SIGNAL_CAP
    if m["wrong_task"]:
        completeness_cap = min(completeness_cap, 3.0)
    caps["completeness"] = round(min(10.0, completeness_cap), 3)

    if m["steps_total"] > 0:
        steps_cap = 10.0 * m["steps_accounted"] / m["steps_total"]
    else:
        steps_cap = 2.0
    if m["invented_actions"] > 0:
        steps_cap = min(steps_cap, 4.0)
    if m["wrong_task"]:
        steps_cap = min(steps_cap, 5.0)
    caps["step_fidelity"] = round(min(10.0, steps_cap), 3)

    if m["apparatus_count"] <= 0:
        apparatus_cap = 1.0
    else:
        ratio = (
            m["apparatus_matched"] / m["apparatus_of"]
            if m["apparatus_of"] > 0
            else 1.0
        )
        adequacy = min(1.0, m["apparatus_count"] / 3.0)
        apparatus_cap = 10.0 * ratio * adequacy
    caps["apparatus"] = round(min(10.0, apparatus_cap), 3)

    if m["hazards_real"] >= 3:
        hazards_cap = 10.0
    elif m["hazards_real"] == 2:
        hazards_cap = 8.5
    elif m["hazards_real"] == 1:
        hazards_cap = 7.0
    elif m["hazards_fitted"] >= 1:
        hazards_cap = 6.0
    else:
        hazards_cap = 2.5
    caps["hazards"] = hazards_cap

    if not m["design_present"]:
        design_cap = DESIGN_MISSING_CAP
    elif m["physical_impossible_unaddressed"]:
        design_cap = DESIGN_IMPOSSIBLE_CAP
    elif m["design_full_coverage"]:
        design_cap = DESIGN_FULL_COVERAGE_CAP
    else:
        design_cap = DESIGN_PRESENT_CAP
    caps["design_fit"] = design_cap
    return caps


def weighted_overall(dimension_scores) -> float:
    """The overall recomputed from dimension scores with the
    fixed weights -- the only overall the app believes."""
    scores = dimension_scores if isinstance(dimension_scores, dict) else {}
    total = 0.0
    for name in DIMENSIONS:
        total += _clamp10(scores.get(name)) * DIMENSION_WEIGHTS[name]
    return round(total / 100.0, 3)


def apply_local_ceilings(server_scores, metrics) -> tuple:
    """Cap a reply's dimension scores by the local ceilings.

    Returns ``(capped_scores, overall, caps_applied)``: the
    capped scores, the overall recomputed from them, and the
    names of the dimensions the ceiling actually lowered."""
    caps = dimension_caps(metrics)
    raw = server_scores if isinstance(server_scores, dict) else {}
    capped: dict[str, float] = {}
    caps_applied: list[str] = []
    for name in DIMENSIONS:
        claimed = _clamp10(raw.get(name))
        capped[name] = round(min(claimed, caps[name]), 3)
        if claimed > caps[name] + 1e-9:
            caps_applied.append(name)
    return capped, weighted_overall(capped), caps_applied


def score_blueprint_metrics(metrics) -> dict:
    """The deterministic local scorer: dimension scores are the
    ceilings themselves (what the recovered evidence supports),
    and the overall is the weighted recompute. This mirrors
    the rating ceilings so a draft can be scored locally for
    calibration without any online call. It is a calibration
    and ceiling mirror, never presented to the teacher as a
    rating."""
    caps = dimension_caps(metrics)
    scores = {name: caps[name] for name in DIMENSIONS}
    weakest = sorted(DIMENSIONS, key=lambda name: scores[name])[:2]
    return {
        "overall": weighted_overall(scores),
        "dimension_scores": scores,
        "weakest_dimensions": weakest,
        "caps": caps,
        "metrics": _metrics(metrics),
    }


# ------------------------------------------------------- draft summary


def _result_field(result, name, default=None):
    if isinstance(result, dict):
        return result.get(name, default)
    return getattr(result, name, default)


def _names_from(items) -> list:
    names: list[str] = []
    for item in items or []:
        if isinstance(item, dict):
            name = _clean(item.get("name") or item.get("label"), 120)
        else:
            name = _clean(item, 120)
        if name and name not in names:
            names.append(name)
    return names


def _carried_reading_count(analysis) -> int:
    """Numeric readings the analysis itself carried: explicit
    readings, measured quantities with values, and quantities
    with values."""
    if not isinstance(analysis, dict):
        return 0
    count = 0
    for item in analysis.get("readings") or []:
        if isinstance(item, dict) and _is_number(item.get("value")):
            count += 1
    for item in analysis.get("measured_quantities") or []:
        if isinstance(item, dict) and _is_number(item.get("value")):
            count += 1
    quantities = analysis.get("quantities")
    if isinstance(quantities, dict):
        for value in quantities.values():
            if _is_number(value):
                count += 1
            elif isinstance(value, dict) and _is_number(
                value.get("value")
            ):
                count += 1
    return count


def _generic_design_block(*sources) -> dict:
    """The design summary, consumed generically: the design
    configuration, capability record, physical limitations
    and fitted alternatives are read from whichever source
    carries them (the design dict, the template metadata, the
    analysis), under their generic keys, so the rating works
    the same whatever produced them."""
    block: dict = {
        "design_configuration": None,
        "capability_manifest": None,
        "physical_limitations": None,
        "fitted_alternatives": None,
        "modules": [],
        "end_effector": "",
        "dimensions_mm": {},
        "present": False,
        "physical_impossible_unaddressed": False,
        "full_coverage": False,
    }
    for source in sources:
        if not isinstance(source, dict):
            continue
        for key in (
            "design_configuration",
            "capability_manifest",
            "physical_limitations",
            "fitted_alternatives",
        ):
            if block[key] is None and source.get(key) is not None:
                block[key] = copy.deepcopy(source.get(key))
        if not block["modules"] and source.get("modules"):
            block["modules"] = [
                _clean(item, 80)
                for item in source.get("modules") or []
                if _clean(item, 80)
            ]
        if not block["end_effector"] and source.get("end_effector"):
            block["end_effector"] = _clean(source.get("end_effector"), 80)
        if not block["dimensions_mm"] and isinstance(
            source.get("dimensions_mm"), dict
        ):
            block["dimensions_mm"] = copy.deepcopy(
                source.get("dimensions_mm")
            )
        for flag in (
            "physical_impossible_unaddressed",
            "impossible_unaddressed",
        ):
            if source.get(flag) is True:
                block["physical_impossible_unaddressed"] = True
    block["present"] = bool(
        block["design_configuration"] is not None
        or block["modules"]
        or block["end_effector"]
    )
    # An unaddressed physical limitation: an entry that says
    # the step cannot be done as designed and carries no
    # fitted alternative addressing it.
    limitations = block["physical_limitations"]
    if isinstance(limitations, (list, tuple)):
        for entry in limitations:
            if isinstance(entry, dict):
                status = _clean(entry.get("status"), 40).lower()
                if (
                    status in ("unaddressed", "impossible", "unresolved")
                    or entry.get("addressed") is False
                    or entry.get("impossible") is True
                ):
                    block["physical_impossible_unaddressed"] = True
            elif isinstance(entry, str) and entry.strip():
                block["physical_impossible_unaddressed"] = True
    manifest = block["capability_manifest"]
    if isinstance(manifest, (list, tuple)) and manifest:
        covered = True
        for entry in manifest:
            if isinstance(entry, dict):
                status = _clean(entry.get("status"), 40).lower()
                if status in ("cannot", "unsupported", "impossible",
                              "not_supported") or (
                    entry.get("supported") is False
                ):
                    covered = False
                    if not entry.get("fitted_alternative"):
                        block["physical_impossible_unaddressed"] = True
                elif entry.get("capable") is False:
                    covered = False
        block["full_coverage"] = covered and not block[
            "physical_impossible_unaddressed"
        ]
    # A limitation or unsupported motion that carries a fitted
    # alternative (per-entry or in the design's fitted
    # alternatives list) is addressed, not unaddressed: the
    # design is partial, never impossible-unaddressed. Only a
    # limitation with no fitted alternative anywhere stays
    # unaddressed.
    _alternatives = block.get("fitted_alternatives")
    _has_alternatives = bool(
        isinstance(_alternatives, (list, tuple)) and _alternatives
    ) or any(
        isinstance(entry, dict) and entry.get("fitted_alternative")
        for entry in (manifest or [])
        if isinstance(manifest, (list, tuple))
    )
    if _has_alternatives and block["physical_impossible_unaddressed"]:
        block["physical_impossible_unaddressed"] = False
        block["full_coverage"] = False
        block["limitations_addressed_by_fitted"] = True
    else:
        block["limitations_addressed_by_fitted"] = False
    # A plain-language statement of the design evidence, so a
    # reader (or a rating station) sees the feasibility facts
    # without having to interpret the manifest shape.
    manifest_entries = (
        manifest if isinstance(manifest, (list, tuple)) else []
    )
    supported_labels = []
    unsupported_labels = []
    for entry in manifest_entries:
        if not isinstance(entry, dict):
            continue
        label = _clean(
            entry.get("label") or entry.get("motion"), 120
        )
        if not label:
            continue
        if entry.get("supported") is True or _clean(
            entry.get("status"), 40
        ).lower() in ("supported", "capable", "yes"):
            supported_labels.append(label)
        elif entry.get("supported") is False or entry.get(
            "capable"
        ) is False or _clean(entry.get("status"), 40).lower() in (
            "cannot", "unsupported", "impossible", "not_supported",
        ):
            unsupported_labels.append(label)
    limitation_texts = []
    if isinstance(limitations, (list, tuple)):
        for entry in limitations:
            if isinstance(entry, str) and entry.strip():
                limitation_texts.append(_clean(entry, 240))
            elif isinstance(entry, dict):
                text = _clean(
                    entry.get("detail") or entry.get("text"), 240
                )
                if text:
                    limitation_texts.append(text)
    alternatives = block.get("fitted_alternatives")
    alt_count = (
        len(alternatives) if isinstance(alternatives, (list, tuple))
        else 0
    )
    config_name = _clean(block.get("design_configuration"), 80)
    if block["present"]:
        parts = [
            f"Configuration: {config_name or 'recorded'}."
        ]
        if supported_labels:
            parts.append(
                "Required motions supported: "
                + "; ".join(supported_labels) + "."
            )
        if unsupported_labels:
            parts.append(
                "Required motions not supported: "
                + "; ".join(unsupported_labels) + "."
            )
        if limitation_texts:
            parts.append(
                "Physical limitations recorded: "
                + " ".join(limitation_texts)
            )
        else:
            parts.append(
                "No physical limitation is recorded for this "
                "configuration on this task."
            )
        parts.append(
            f"Fitted alternatives offered for teacher "
            f"approval: {alt_count}."
        )
        block["statement"] = " ".join(parts)
    else:
        block["statement"] = (
            "No design configuration is recorded for this draft."
        )
    return block


def build_blueprint_draft_summary(
    result, *, analysis=None, design=None, template_data=None
) -> dict:
    """The ``blueprint_draft`` summary for one rating round,
    built from the generated practical result and its template
    data: steps with their cause-and-effect status counts,
    readings supported against expected, apparatus, hazards,
    what could not be identified, completeness accounted
    against total, the design configuration with its
    physical-impossibility flag, and fitted items approved
    against pending. The same summary carries the metrics
    the local ceilings read. Nothing here is invented: every
    count traces to the built draft."""
    data = template_data
    if not isinstance(data, dict):
        data = _result_field(result, "template_data")
    data = data if isinstance(data, dict) else {}
    metadata = data.get("generated_practical")
    metadata = metadata if isinstance(metadata, dict) else {}
    practical = data.get("practical")
    practical = practical if isinstance(practical, dict) else {}
    alignment = metadata.get("alignment")
    if not isinstance(alignment, dict):
        alignment = _result_field(result, "alignment_record") or {}
    alignment = alignment if isinstance(alignment, dict) else {}

    steps: list[dict] = []
    ce_counts = {"recovered": 0, "teacher_confirm": 0, "absent": 0}
    for step in data.get("steps") or []:
        if not isinstance(step, dict):
            continue
        pair = step.get("cause_effect")
        pair = pair if isinstance(pair, dict) else {}
        source = _clean(pair.get("source"), 40).lower()
        if source not in ce_counts:
            source = "absent"
        ce_counts[source] += 1
        steps.append(
            {
                "title": _clean(
                    step.get("title") or step.get("name"), 160
                ),
                "ce_status": source,
                "effect": _clean(pair.get("effect"), 300),
                "fitted": bool(step.get("fitted")),
            }
        )
    if not steps:
        for pair in _result_field(result, "cause_effect") or []:
            if not isinstance(pair, dict):
                continue
            source = _clean(pair.get("source"), 40).lower()
            if source not in ce_counts:
                source = "absent"
            ce_counts[source] += 1
            steps.append(
                {
                    "title": _clean(pair.get("cause"), 160),
                    "ce_status": source,
                    "effect": _clean(pair.get("effect"), 300),
                    "fitted": False,
                }
            )

    sequence_match = alignment.get("sequence_match")
    sequence_match = (
        sequence_match if isinstance(sequence_match, dict) else {}
    )
    steps_total = _count(sequence_match.get("of")) or len(steps)
    steps_accounted = _count(sequence_match.get("matched"))
    if not sequence_match:
        steps_accounted = len(steps)
    steps_accounted = min(steps_accounted, steps_total) if steps_total else 0

    behaviour = alignment.get("measured_behaviour_match")
    behaviour = behaviour if isinstance(behaviour, dict) else {}
    recovered_readings = _result_field(result, "recovered_readings") or []
    supported = _count(behaviour.get("matched"))
    if not behaviour:
        supported = len(
            [
                item
                for item in recovered_readings
                if isinstance(item, dict)
            ]
        )
    expected = max(
        _count(behaviour.get("of")),
        supported,
        _carried_reading_count(analysis),
    )
    reading_items = [
        {
            "name": _clean(item.get("name"), 120),
            "value": item.get("value"),
            "unit": _clean(item.get("unit"), 40),
        }
        for item in recovered_readings
        if isinstance(item, dict)
    ]

    apparatus = _names_from(practical.get("apparatus"))
    materials = _names_from(
        practical.get("materials") or metadata.get("materials")
    )
    apparatus_match = alignment.get("apparatus_match")
    apparatus_match = (
        apparatus_match if isinstance(apparatus_match, dict) else {}
    )

    hazard_profile = practical.get("hazard_profile")
    hazard_profile = (
        hazard_profile if isinstance(hazard_profile, dict) else {}
    )
    hazards_real: list[str] = []
    hazards_fitted: list[str] = []
    for hazard in hazard_profile.get("hazards") or []:
        text = _clean(hazard, 160)
        if not text:
            continue
        lowered = text.lower()
        if lowered.startswith("fitted"):
            hazards_fitted.append(text)
        elif any(marker in lowered for marker in _HAZARD_PLACEHOLDERS):
            continue
        else:
            hazards_real.append(text)

    cannot_identify = [
        _clean(item, 300)
        for item in (_result_field(result, "cannot_identify") or [])
        if _clean(item, 300)
    ]

    completeness_raw = _result_field(result, "completeness")
    if not isinstance(completeness_raw, dict):
        completeness_raw = metadata.get("completeness") or {}
    completeness_raw = (
        completeness_raw if isinstance(completeness_raw, dict) else {}
    )
    signalled = _count(completeness_raw.get("signalled"))
    accounted = _count(completeness_raw.get("accounted")) + len(
        completeness_raw.get("recovered_steps") or []
    )
    missing_tests = [
        _clean(item, 160)
        for item in (completeness_raw.get("missing") or [])
        if _clean(item, 160)
    ]
    completeness = {
        "accounted": min(accounted, signalled) if signalled else accounted,
        "total": signalled,
        "missing": missing_tests,
    }

    design_block = _generic_design_block(design, metadata, analysis)

    fit_proposals = _result_field(result, "fit_proposals") or []
    fitted_items = _result_field(result, "fitted_items") or []
    fitted = {
        "approved": len(
            [
                fit
                for fit in fit_proposals
                if isinstance(fit, dict)
                and fit.get("status") == "approved"
            ]
        )
        + len([item for item in fitted_items if isinstance(item, dict)]),
        "pending": len(
            [
                fit
                for fit in fit_proposals
                if isinstance(fit, dict)
                and fit.get("status") == "pending"
            ]
        ),
        "declined": len(
            [
                fit
                for fit in fit_proposals
                if isinstance(fit, dict)
                and fit.get("status") == "declined"
            ]
        ),
    }

    invented = 0
    for source in (metadata, analysis):
        if isinstance(source, dict):
            invented = max(
                invented,
                _count(source.get("invented_actions")),
                _count(source.get("invented_steps")),
            )
    metrics = {
        "steps_total": steps_total,
        "steps_accounted": steps_accounted,
        "ce_recovered": ce_counts["recovered"],
        "ce_teacher_confirm": ce_counts["teacher_confirm"],
        "ce_absent": ce_counts["absent"],
        "ce_total": sum(ce_counts.values()),
        "readings_supported": supported,
        "readings_expected": expected,
        "apparatus_count": len(apparatus),
        "apparatus_matched": _count(apparatus_match.get("matched")),
        "apparatus_of": _count(apparatus_match.get("of")),
        "hazards_real": len(hazards_real),
        "hazards_fitted": len(hazards_fitted),
        "design_present": design_block["present"],
        "design_full_coverage": design_block["full_coverage"],
        "physical_impossible_unaddressed": design_block[
            "physical_impossible_unaddressed"
        ],
        "completeness_accounted": completeness["accounted"],
        "completeness_total": completeness["total"],
        "cannot_identify_count": len(cannot_identify),
        "invented_actions": invented,
        "wrong_task": bool(missing_tests) and signalled > accounted,
    }
    return {
        "title": _clean(
            _result_field(result, "title") or practical.get("title"), 160
        ),
        "steps": steps,
        "ce_counts": ce_counts,
        "readings": {
            "supported": supported,
            "expected": expected,
            "items": reading_items,
        },
        "apparatus": apparatus,
        "materials": materials,
        "hazards": hazards_real,
        "hazards_fitted": hazards_fitted,
        "cannot_identify": cannot_identify,
        "completeness": completeness,
        "design": design_block,
        "fitted": fitted,
        "alignment_overall": _clean(alignment.get("overall"), 600),
        "metrics": metrics,
    }


def metrics_from_summary(summary) -> dict:
    """The metrics a draft summary carries (defaulted)."""
    if isinstance(summary, dict):
        return _metrics(summary.get("metrics"))
    return _metrics(None)


# ------------------------------------------------------------- rating result


@dataclass
class RatingResult:
    """The outcome of one rating round.

    ``status`` is one of: ``ok``, ``not_set_up``, ``off``,
    ``unavailable``, ``invalid_response``, ``no_frames``.
    ``overall`` is the locally recomputed overall (capped
    dimensions, fixed weights) and is None whenever the
    blueprint was not rated -- an unrated blueprint never
    carries a score. ``server_overall`` records what the
    reply claimed, for the record. ``render_ready`` is the
    local verdict: overall at least :data:`RENDER_THRESHOLD`.
    """

    status: str
    overall: Optional[float] = None
    server_overall: Optional[float] = None
    dimension_scores: dict = field(default_factory=dict)
    dimension_notes: dict = field(default_factory=dict)
    weakest_dimensions: list = field(default_factory=list)
    gaps: list = field(default_factory=list)
    correction_targets: list = field(default_factory=list)
    confidence: float = 0.0
    round: int = 0
    render_ready: bool = False
    attempts: int = 0
    detail: str = ""
    checked_at: str = ""
    meta: Optional[dict] = None
    caps_applied: list = field(default_factory=list)

    def plain(self) -> str:
        """The one-line status, in plain neutral words."""
        if self.status == "ok" and self.overall is not None:
            line = (
                f"BLUEPRINT CHECK — {self.overall:.1f}/10 "
                f"(ROUND {self.round} OF {MAX_RATING_ROUNDS})"
            )
            if self.render_ready:
                return line + " — READY TO RENDER"
            weakest = ", ".join(
                name.replace("_", " ")
                for name in self.weakest_dimensions
            )
            if weakest:
                line += f" — WEAKEST: {weakest.upper()}"
            return line
        if self.status == "not_set_up":
            return "BLUEPRINT CHECK — NOT SET UP — NOT RATED"
        if self.status == "off":
            return "BLUEPRINT CHECK — OFF — NOT RATED"
        if self.status == "no_frames":
            return (
                "BLUEPRINT CHECK — NO FRAMES COULD BE SAMPLED "
                "— NOT RATED"
            )
        if self.status == "invalid_response":
            return (
                "BLUEPRINT CHECK — THE REPLY COULD NOT BE USED "
                "— NOT RATED"
            )
        return "BLUEPRINT CHECK — NOT RATED (CONNECTION)"

    def rating_feedback(self) -> dict:
        """The feedback the review route accepts between
        rounds: what to correct, in the contract's shape."""
        return {
            "round": self.round,
            "overall": self.overall,
            "weakest_dimensions": list(self.weakest_dimensions),
            "correction_targets": [
                copy.deepcopy(target)
                for target in self.correction_targets
            ],
            "gaps": list(self.gaps),
        }

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "overall": self.overall,
            "server_overall": self.server_overall,
            "dimension_scores": dict(self.dimension_scores),
            "dimension_notes": dict(self.dimension_notes),
            "weakest_dimensions": list(self.weakest_dimensions),
            "gaps": list(self.gaps),
            "correction_targets": copy.deepcopy(
                self.correction_targets
            ),
            "confidence": self.confidence,
            "round": self.round,
            "render_ready": self.render_ready,
            "attempts": self.attempts,
            "detail": self.detail,
            "checked_at": self.checked_at,
            "meta": copy.deepcopy(self.meta),
            "caps_applied": list(self.caps_applied),
        }


def parse_rating_body(body, *, metrics=None, rating_round: int = 1):
    """Validate one ``/ai/rate-blueprint`` reply and re-check
    it locally. Returns a :class:`RatingResult` with status
    ``ok``, or None when the reply carries no usable rating
    (the client then reports ``invalid_response`` and no
    score is recorded)."""
    if not isinstance(body, dict):
        return None
    rating = body.get("rating")
    if not isinstance(rating, dict):
        return None
    raw_scores = rating.get("dimension_scores")
    if not isinstance(raw_scores, dict):
        return None
    if any(not _is_number(raw_scores.get(name)) for name in DIMENSIONS):
        return None
    capped, overall, caps_applied = apply_local_ceilings(
        raw_scores, metrics
    )
    notes_raw = rating.get("dimension_notes")
    notes = {}
    if isinstance(notes_raw, dict):
        for name in DIMENSIONS:
            note = _clean(notes_raw.get(name), 300)
            if note:
                notes[name] = note
    weakest_raw = rating.get("weakest_dimensions")
    weakest = [
        name
        for name in (weakest_raw or [])
        if name in DIMENSIONS
    ]
    if not weakest:
        weakest = sorted(DIMENSIONS, key=lambda name: capped[name])[:2]
    gaps = [
        _clean(item, 300)
        for item in (rating.get("gaps") or [])
        if _clean(item, 300)
    ]
    targets = []
    for target in rating.get("correction_targets") or []:
        if isinstance(target, dict):
            targets.append(copy.deepcopy(target))
        elif _clean(target, 300):
            targets.append({"target": _clean(target, 300)})
    confidence = rating.get("confidence")
    round_value = rating.get("round")
    server_overall = rating.get("overall")
    meta = body.get("meta")
    return RatingResult(
        status="ok",
        overall=overall,
        server_overall=(
            float(server_overall) if _is_number(server_overall) else None
        ),
        dimension_scores=capped,
        dimension_notes=notes,
        weakest_dimensions=weakest,
        gaps=gaps,
        correction_targets=targets,
        confidence=(
            min(1.0, max(0.0, float(confidence)))
            if _is_number(confidence)
            else 0.0
        ),
        round=(
            int(round_value)
            if _is_number(round_value)
            else int(rating_round)
        ),
        render_ready=overall >= RENDER_THRESHOLD,
        meta=copy.deepcopy(meta) if isinstance(meta, dict) else None,
        caps_applied=caps_applied,
    )


# ------------------------------------------------------------- client


class RatingClient:
    """One POST of frames + transcript + analysis + blueprint
    draft + design to ``/ai/rate-blueprint``. Never raises:
    every transport failure is ``unavailable`` with its honest
    detail, and every reply passes the local ceiling re-check
    before its score is believed."""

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

    def rate(
        self,
        frames,
        duration_s: float,
        transcript_text: str = "",
        analysis=None,
        blueprint_draft=None,
        design=None,
        rating_round: int = 1,
        previous_rating=None,
        metrics=None,
    ) -> RatingResult:
        stamp = _stamp()
        frames = list(frames or [])
        if not frames:
            return RatingResult(
                status="no_frames", round=rating_round, checked_at=stamp
            )
        if not _is_number(duration_s) or float(duration_s) <= 0:
            return RatingResult(
                status="invalid_response",
                round=rating_round,
                checked_at=stamp,
            )
        wire_frames = _wire_frames(frames)
        if wire_frames is None:
            return RatingResult(
                status="invalid_response",
                round=rating_round,
                checked_at=stamp,
            )
        if isinstance(previous_rating, RatingResult):
            previous = previous_rating.to_dict()
        elif isinstance(previous_rating, dict):
            previous = previous_rating
        else:
            previous = None
        payload = {
            "duration_s": float(duration_s),
            "frames": wire_frames,
            "transcript": str(transcript_text or "")[
                :MAX_TRANSCRIPT_CHARS
            ],
            "analysis": analysis if isinstance(analysis, dict) else {},
            "blueprint_draft": (
                blueprint_draft
                if isinstance(blueprint_draft, dict)
                else {}
            ),
            "design": design if isinstance(design, dict) else {},
            "rating_round": int(rating_round),
            "previous_rating": previous,
        }
        body, attempts, detail = _post_json(
            self.url,
            RATE_BLUEPRINT_ROUTE,
            payload,
            self.timeout_s,
            self._opener,
            self.token_provider,
            self._sleep,
        )
        if body is None:
            return RatingResult(
                status="unavailable",
                round=rating_round,
                checked_at=stamp,
                attempts=attempts,
                detail=detail,
            )
        parsed = parse_rating_body(
            body, metrics=metrics, rating_round=rating_round
        )
        if parsed is None:
            return RatingResult(
                status="invalid_response",
                round=rating_round,
                checked_at=stamp,
                attempts=attempts,
            )
        parsed.attempts = attempts
        parsed.checked_at = stamp
        return parsed


def build_rating_client(opener=None, token_provider=None):
    """A :class:`RatingClient` over the configured Worker
    address, or None when no endpoint is configured -- exactly
    the review client's configuration rule."""
    from .resources import load_worker_url

    url = load_worker_url()
    if not url:
        return None
    return RatingClient(url, opener=opener, token_provider=token_provider)


# ------------------------------------------------------------- service


class RatingService:
    """The gated rating path: the toggle and the shared daily
    usage counter come from the checker service (the same
    counter the checker, stations and review draw from); the
    client does the call. Only a completed call (status
    ``ok``) counts towards the usage count. There is no cap.

    The service also carries the between-rounds correction:
    :meth:`correct_with_feedback` posts the review route with
    the rating's ``rating_feedback`` and validates the reply
    through the review's own local validator, so a correction
    driven by a rating passes exactly the same guards as any
    other correction."""

    def __init__(
        self,
        checker_service=None,
        rating_client: Optional[RatingClient] = None,
        token_provider: Optional[Callable[[], Optional[str]]] = None,
        opener: Optional[Callable] = None,
        sleep: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.checker_service = checker_service
        self.token_provider = token_provider
        self._opener = opener or urllib.request.urlopen
        self._sleep = sleep or time.sleep
        url = None
        if (
            checker_service is not None
            and getattr(checker_service, "client", None) is not None
        ):
            url = checker_service.client.url
        if rating_client is not None:
            self.rating_client = rating_client
            self._url = rating_client.url
        elif url:
            self.rating_client = RatingClient(
                url, token_provider=token_provider, opener=opener,
                sleep=sleep,
            )
            self._url = url.rstrip("/")
        else:
            self.rating_client = None
            self._url = ""

    @property
    def configured(self) -> bool:
        """True when a rating client is present."""
        return self.rating_client is not None

    def _gate(self) -> Optional[str]:
        service = self.checker_service
        if service is not None and not service.enabled:
            return "off"
        if service is None or self.rating_client is None:
            return "not_set_up"
        return None

    def _finish(self, result: RatingResult) -> RatingResult:
        if result.status == "ok" and self.checker_service is not None:
            self.checker_service.record_completed_call()
        return result

    def _sample(self, video_path, sampled_frames, duration_s):
        """(frames, duration) for one call: the caller's frames
        when supplied, else frames sampled from the video path
        with the shared frame sampling helpers."""
        frames = sampled_frames
        if frames is None:
            if video_path is None:
                return None, None
            from .perception import probe_video

            try:
                info = probe_video(video_path)
                duration_s = info.duration_s
            except Exception:
                return None, None
            try:
                frames = sample_frames(
                    video_path, max_frames=MAX_SAMPLED_FRAMES
                )
            except Exception:
                return None, None
        if not frames:
            return None, None
        if duration_s is None:
            duration_s = max(_frame_time(frame) for frame in frames)
        return frames, duration_s

    def rate(
        self,
        video_path=None,
        *,
        sampled_frames=None,
        duration_s: Optional[float] = None,
        transcript_text: str = "",
        analysis=None,
        blueprint_draft=None,
        design=None,
        rating_round: int = 1,
        previous_rating=None,
        metrics=None,
    ) -> RatingResult:
        """Rate one blueprint draft against the video's frames
        and transcript. With ``video_path``, frames are sampled
        locally first; callers that already hold sampled frames
        may pass ``sampled_frames`` with ``duration_s`` instead
        (the loop samples once and reuses the frames every
        round)."""
        stamp = _stamp()
        gate = self._gate()
        if gate is not None:
            return RatingResult(
                status=gate, round=rating_round, checked_at=stamp
            )
        frames, duration_s = self._sample(
            video_path, sampled_frames, duration_s
        )
        if not frames:
            return RatingResult(
                status="no_frames", round=rating_round, checked_at=stamp
            )
        if metrics is None and isinstance(blueprint_draft, dict):
            metrics = blueprint_draft.get("metrics")
        return self._finish(
            self.rating_client.rate(
                frames,
                float(duration_s),
                transcript_text,
                analysis=analysis,
                blueprint_draft=blueprint_draft,
                design=design,
                rating_round=rating_round,
                previous_rating=previous_rating,
                metrics=metrics,
            )
        )

    def correct_with_feedback(
        self,
        video_path=None,
        *,
        sampled_frames=None,
        duration_s: Optional[float] = None,
        transcript_text: str = "",
        draft=None,
        rating_feedback=None,
    ):
        """The between-rounds correction: the review route with
        the rating's feedback attached. Returns a
        :class:`~mimforge.muse_correction.CorrectionResult` --
        the corrected draft when the reply passes the review's
        local validation, the local draft standing (corrected
        analysis None) whenever it does not. Never raises."""
        from .muse_correction import (
            MAX_TRANSCRIPT_CHARS as REVIEW_MAX_TRANSCRIPT_CHARS,
        )
        from .muse_correction import (
            REVIEW_CORRECT_ROUTE,
            CorrectionResult,
            build_draft_blueprint,
            validate_and_apply,
        )

        stamp = _stamp()
        if not isinstance(draft, dict) and not (
            hasattr(draft, "to_dict") and callable(draft.to_dict)
        ):
            return CorrectionResult(
                status="invalid_response", checked_at=stamp
            )
        gate = self._gate()
        if gate is not None:
            return CorrectionResult(status=gate, checked_at=stamp)
        frames, duration_s = self._sample(
            video_path, sampled_frames, duration_s
        )
        if not frames:
            return CorrectionResult(
                status="no_frames", checked_at=stamp
            )
        wire_frames = _wire_frames(frames)
        if wire_frames is None:
            return CorrectionResult(
                status="invalid_response", checked_at=stamp
            )
        if isinstance(draft, dict):
            draft_dict = draft
        else:
            try:
                draft_dict = draft.to_dict()
            except Exception:
                draft_dict = None
        if not isinstance(draft_dict, dict):
            return CorrectionResult(
                status="invalid_response", checked_at=stamp
            )
        feedback = (
            rating_feedback.rating_feedback()
            if isinstance(rating_feedback, RatingResult)
            else rating_feedback
        )
        payload = {
            "duration_s": float(duration_s),
            "frames": wire_frames,
            "transcript": str(transcript_text or "")[
                :REVIEW_MAX_TRANSCRIPT_CHARS
            ],
            "draft_analysis": draft_dict,
            "draft_blueprint": build_draft_blueprint(draft_dict),
            "rating_feedback": (
                copy.deepcopy(feedback)
                if isinstance(feedback, dict)
                else {}
            ),
        }
        body, attempts, detail = _post_json(
            self._url,
            REVIEW_CORRECT_ROUTE,
            payload,
            DEFAULT_TIMEOUT_S,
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
        result = CorrectionResult(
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
        if self.checker_service is not None:
            self.checker_service.record_completed_call()
        return result


# ------------------------------------------------------------- the loop


@dataclass
class RatingLoopOutcome:
    """The outcome of the rating loop: the draft to render
    (the best-scoring one), its rating, every round's record,
    and whether it renders below the check bar. ``rated`` is
    False when no round produced a rating -- the draft then
    renders unrated, with the gaps listed and no score."""

    draft: object = None
    rating: Optional[RatingResult] = None
    rounds: list = field(default_factory=list)
    rated: bool = False
    rendered_below_threshold: bool = False
    exhausted: bool = False
    not_rated_detail: str = ""

    @property
    def final_overall(self) -> Optional[float]:
        return self.rating.overall if self.rating is not None else None

    def record(self, gaps=()) -> dict:
        """The ``self_rating`` record stored with the answer:
        every round, the final overall (None when not rated),
        whether the rendered draft is below the check bar,
        and the gaps. The wording is plain: a blueprint that
        was not rated says so and names the connection as the
        reason when the rating could not be reached."""
        final_gaps = list(gaps or [])
        if self.rating is not None and self.rating.gaps:
            final_gaps = list(self.rating.gaps)
        out = {
            "status": "rated" if self.rated else "not_rated",
            "rounds": [dict(entry) for entry in self.rounds],
            "final_overall": self.final_overall,
            "rendered_below_threshold": bool(
                self.rendered_below_threshold
            ),
            "threshold": RENDER_THRESHOLD,
            "max_rounds": MAX_RATING_ROUNDS,
            "gaps": final_gaps,
        }
        if not self.rated:
            out["not_rated_reason"] = (
                "not rated due to connection"
                if self.not_rated_detail
                in ("not_reachable", "service_error", "bad_reply", "")
                else f"not rated ({self.not_rated_detail})"
            )
        elif self.rendered_below_threshold:
            out["note"] = (
                "rendered below the blueprint check bar after "
                f"{len(self.rounds)} round(s); the gaps are "
                "listed for the teacher"
            )
        return out


def _round_record(rating: RatingResult) -> dict:
    return {
        "round": rating.round,
        "status": rating.status,
        "overall": rating.overall,
        "dimension_scores": dict(rating.dimension_scores),
        "weakest_dimensions": list(rating.weakest_dimensions),
        "gaps": list(rating.gaps),
        "correction_targets": copy.deepcopy(rating.correction_targets),
        "confidence": rating.confidence,
        "render_ready": rating.render_ready,
        "detail": rating.detail,
        "attempts": rating.attempts,
    }


def run_rating_loop(
    initial_draft,
    *,
    rate_fn,
    correct_fn=None,
    redesign_fn=None,
    max_rounds: int = MAX_RATING_ROUNDS,
    threshold: float = RENDER_THRESHOLD,
    on_round=None,
) -> RatingLoopOutcome:
    """The pure rating loop over an opaque draft.

    ``rate_fn(draft, round_no, previous_rating)`` returns a
    :class:`RatingResult`. ``correct_fn(draft, feedback)``
    returns the corrected draft, or None when no correction
    could be made. ``redesign_fn(draft, feedback)`` returns a
    redesigned draft and runs before the correction when
    ``design_fit`` is among the weakest dimensions. Between
    rounds the correction receives the rating's
    ``rating_feedback``. The best-scoring draft is kept; a
    draft at or above ``threshold`` ends the loop ready to
    render. A rating that cannot be reached ends the loop
    with the best available draft and no invented score --
    the no-fail rule. ``on_round(round_no, rating)`` fires
    as each round starts (rating None) and completes, for
    progress reporting. Nothing here raises: a callback that
    fails ends the loop with the best draft standing."""
    draft = initial_draft
    best_draft = initial_draft
    best_rating: Optional[RatingResult] = None
    rounds: list[dict] = []
    previous: Optional[RatingResult] = None
    not_rated_detail = ""
    exhausted = False

    for round_no in range(1, max_rounds + 1):
        if on_round is not None:
            try:
                on_round(round_no, None)
            except Exception:
                pass
        try:
            rating = rate_fn(draft, round_no, previous)
        except Exception:
            rating = RatingResult(
                status="unavailable",
                round=round_no,
                detail="not_reachable",
            )
        if not isinstance(rating, RatingResult):
            rating = RatingResult(
                status="invalid_response", round=round_no
            )
        if rating.round != round_no:
            rating.round = round_no
        rounds.append(_round_record(rating))
        if on_round is not None:
            try:
                on_round(round_no, rating)
            except Exception:
                pass
        if rating.status != "ok" or rating.overall is None:
            not_rated_detail = rating.detail or rating.status
            exhausted = best_rating is not None
            break
        previous = rating
        if (
            best_rating is None
            or rating.overall > (best_rating.overall or 0.0)
        ):
            best_rating = rating
            best_draft = draft
        if rating.overall >= threshold:
            break
        if round_no >= max_rounds:
            exhausted = True
            break
        feedback = rating.rating_feedback()
        next_draft = draft
        if (
            "design_fit" in rating.weakest_dimensions
            and redesign_fn is not None
        ):
            try:
                redesigned = redesign_fn(next_draft, feedback)
            except Exception:
                redesigned = None
            if redesigned is not None:
                next_draft = redesigned
        if correct_fn is not None:
            try:
                corrected = correct_fn(next_draft, feedback)
            except Exception:
                corrected = None
            if corrected is not None:
                next_draft = corrected
        if next_draft is draft:
            exhausted = True
            break
        draft = next_draft

    rated = best_rating is not None
    return RatingLoopOutcome(
        draft=best_draft,
        rating=best_rating,
        rounds=rounds,
        rated=rated,
        rendered_below_threshold=bool(
            rated and (best_rating.overall or 0.0) < threshold
        ),
        exhausted=exhausted,
        not_rated_detail=not_rated_detail,
    )


def rating_alignment_line(self_rating) -> str:
    """The one plain sentence appended to the alignment
    record's overall line: the blueprint check result, or
    the honest not-rated statement with its reason."""
    record = self_rating if isinstance(self_rating, dict) else {}
    overall = record.get("final_overall")
    rounds = record.get("rounds") or []
    if record.get("status") == "rated" and _is_number(overall):
        line = (
            f"Blueprint check: {float(overall):.1f}/10 after "
            f"{len(rounds)} round(s)."
        )
        if record.get("rendered_below_threshold"):
            line += (
                " Rendered below the 6.5 check bar; the gaps "
                "are listed for the teacher."
            )
        return line
    reason = _clean(record.get("not_rated_reason"), 120)
    if reason.startswith("not rated"):
        return (
            f"Blueprint check: {reason}; the gaps are listed "
            "for the teacher."
        )
    return (
        "Blueprint check: not rated; the gaps are listed "
        "for the teacher."
    )


# ------------------------------------------------------------- progress


#: The staged progress of one from-video build: (stage id,
#: the plain label the teacher reads, the stage's share of
#: the bar). The bar fills from completed stages only --
#: never from a timer.
PROGRESS_STAGES: tuple = (
    ("analysing", "Mimforge is analyzing your video", 30),
    ("robotics", "Mimforge is creating robotics", 20),
    ("prices", "Mimforge is analyzing prices of materials", 10),
    ("checking", "Mimforge is checking the blueprint", 25),
    ("rendering", "Mimforge is rendering your blueprint", 15),
)

_STAGE_WEIGHTS = {stage: weight for stage, _label, weight in PROGRESS_STAGES}
_STAGE_LABELS = {stage: label for stage, label, _w in PROGRESS_STAGES}


class StageProgress:
    """The staged progress of one build, as completed-stage
    arithmetic: the percentage is the sum of the weights of
    the stages that have actually completed (the checking
    stage fills by completed rating rounds), so the bar
    never claims work that has not happened."""

    def __init__(self, max_rounds: int = MAX_RATING_ROUNDS) -> None:
        self.max_rounds = max(1, int(max_rounds))
        self.completed: set = set()
        self.checking_rounds_done = 0
        self.current_stage: Optional[str] = None
        self.current_round = 0
        self.history: list = []

    def percent(self) -> int:
        total = sum(
            _STAGE_WEIGHTS[stage] for stage in self.completed
        )
        if "checking" not in self.completed:
            total += (
                _STAGE_WEIGHTS["checking"]
                * self.checking_rounds_done
                / self.max_rounds
            )
        return min(100, int(round(total)))

    def label(self) -> str:
        stage = self.current_stage
        if stage is None:
            return ""
        text = _STAGE_LABELS[stage]
        if stage == "checking" and self.current_round:
            text += (
                f" (round {self.current_round} of {self.max_rounds})"
            )
        return text

    def _record(self) -> tuple:
        entry = (self.current_stage, self.label(), self.percent())
        self.history.append(entry)
        return entry

    def begin(self, stage: str, round_no: Optional[int] = None) -> tuple:
        """Start a stage: the label shows, the percentage
        still counts only completed stages."""
        if stage not in _STAGE_WEIGHTS:
            return self._record()
        self.current_stage = stage
        if stage == "checking" and round_no:
            self.current_round = int(round_no)
        return self._record()

    def complete(self, stage: str) -> tuple:
        """Mark a stage completed: its weight joins the bar."""
        if stage in _STAGE_WEIGHTS:
            self.completed.add(stage)
            if stage == "checking":
                self.checking_rounds_done = self.max_rounds
        return self._record()

    def checking_round_done(self, round_no: int) -> tuple:
        """One rating round finished: the checking stage
        fills by that round's share."""
        self.checking_rounds_done = min(
            self.max_rounds, max(self.checking_rounds_done, int(round_no))
        )
        self.current_stage = "checking"
        self.current_round = int(round_no)
        return self._record()

    def finish(self) -> tuple:
        """Every stage completed: the bar stands at 100."""
        self.completed = set(_STAGE_WEIGHTS)
        self.checking_rounds_done = self.max_rounds
        self.current_stage = "rendering"
        return self._record()
