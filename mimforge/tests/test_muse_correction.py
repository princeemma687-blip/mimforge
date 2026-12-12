"""The correction loop: frames + transcript + local draft go to
``/ai/review-correct`` and only corrections that pass local
validation reach the draft.

The wire contract is the Worker's: the request carries
``draft_analysis`` (+ ``draft_blueprint``) and the reply carries
the corrected analysis at the top level plus ``blueprint``,
``changes`` and ``meta``. There is no ``corrections``-list
fallback -- a reply without a corrected analysis or without a
``changes`` list is ``invalid_response`` and applies nothing,
and a correction the model forgot to record in ``changes`` is
never applied.

A fake transport speaks the Worker's wire shape (the pattern of
``test_muse_stations.py``). NEVER a live call: every client here
is built over a stub opener or no opener at all, and the UI
tests use fake services at the documented seams.

The rules under test are the binding ones: a correction is
applied only when the evidence supports it; a correction that
invents a reading, an effect, or apparatus is dropped and
counted; a change whose reason cites no evidence (or whose
confidence is at most 0.3) is a suggestion, not an asserted
correction, and is dropped honestly; an absent route (the
deployed Worker predates it) is an honest ``unavailable`` with
detail ``route_not_deployed``, never a pretend-corrected draft;
offline is an honest ``unavailable`` after three attempts and
the upload flow refuses with a plain "needs a connection"
status; no workflow UI string on this path names the model, the
service, or the cloud; the blueprint renders locally from the
validated corrected data and passes export integrity.
"""

from __future__ import annotations

import copy
import io
import json
import os
import re
import urllib.error
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="PySide6 not installed")

from PySide6.QtWidgets import QApplication  # noqa: E402

from mimforge.assisted_analysis import SampledFrame  # noqa: E402
from mimforge.checker import CheckerService  # noqa: E402
from mimforge.generated_practical import (  # noqa: E402
    GENERATED_LABEL,
    _attach_cause_effect,
    _make_step,
    build_generated_practical,
)
from mimforge.muse_correction import (  # noqa: E402
    CorrectionResult,
    MuseCorrectionService,
    ReviewCorrectClient,
    build_draft_blueprint,
    correction_alignment_entry,
    offline_refusal_status,
    validate_and_apply,
)
from mimforge.muse_stations import (  # noqa: E402
    AnalyseVideoResult,
    DesignResult,
    PlatformDesign,
    ScriptStep,
    VideoAnalysis,
    AnalysedApparatus,
    AnalysedMaterial,
    ProcedureStep,
    TimedAction,
)
from mimforge.narration import Transcript, TranscriptSegment  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


# ------------------------------------------------------------- fakes


class _Response(io.BytesIO):
    def __init__(self, payload, status=200):
        super().__init__(payload)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def _opener_returning(payload, calls: list, status: int = 200):
    def opener(request, timeout=None):
        body = request.data.decode("utf-8") if request.data else ""
        calls.append(
            (request, timeout, json.loads(body) if body else {})
        )
        return _Response(json.dumps(payload).encode("utf-8"), status)

    return opener


def _opener_raising(exc, calls: list):
    def opener(request, timeout=None):
        calls.append((request, timeout))
        raise exc

    return opener


def _frames(n=3):
    return [
        SampledFrame(t=float(i), jpeg_b64="Zm9v", width=64, height=48)
        for i in range(n)
    ]


# ------------------------------------------------------------- drafts


def _paint_draft() -> dict:
    """Paint rolling: a roller and a tray, no spring anywhere.
    The transcript names the paint and the wall; the steps carry
    no stated outcome, so a corrected effect may land."""
    return {
        "apparatus": [
            {"name": "paint roller", "quantity": 1, "notes": ""},
            {"name": "paint tray", "quantity": 1, "notes": ""},
        ],
        "materials": [{"name": "paint", "notes": "blue"}],
        "actions": [
            {"t_seconds": 2.0, "label": "grasp"},
            {"t_seconds": 9.0, "label": "roll"},
        ],
        "sequence": "Load the roller with paint and roll it on the wall.",
        "quantities": {},
        "confidence": {"overall": 0.8},
        "practical_title": "Loading roller",
        "subject": "",
        "procedure_steps": [
            {
                "title": "Load the roller",
                "detail": "Dip the roller in the tray and load it with paint.",
                "action": "grasp",
                "effect": "",
            },
            {
                "title": "Roll the paint on the wall",
                "detail": "Roll the paint onto the wall in long strokes.",
                "action": "roll",
                "effect": "",
            },
        ],
        "measured_quantities": [],
        "variation_axes": [],
        "readings": [],
        "hazards": [],
        "readability": {"readable": True, "reasons": []},
    }


_PAINT_TRANSCRIPT = (
    "Load the roller with paint from the tray and roll it onto "
    "the wall in long strokes until the wall turns blue."
)


def _hooke_draft() -> dict:
    """Hooke's law: a real spring, real masses, one reading, one
    stated effect that must never be overwritten."""
    return {
        "apparatus": [
            {"name": "spiral spring", "quantity": 1, "notes": ""},
            {"name": "retort stand", "quantity": 1, "notes": ""},
            {"name": "slotted masses", "quantity": 1, "notes": ""},
            {"name": "metre rule", "quantity": 1, "notes": ""},
        ],
        "materials": [],
        "actions": [
            {"t_seconds": 3.0, "label": "hang"},
            {"t_seconds": 8.0, "label": "read"},
        ],
        "sequence": "Hang the mass on the spring and read the extension.",
        "quantities": {"force": {"value": 1.0, "unit": "N"}},
        "confidence": {"overall": 0.9},
        "practical_title": "Hooke's law",
        "subject": "Physics",
        "procedure_steps": [
            {
                "title": "Hang the mass",
                "detail": "Hang a 100 g mass on the spring.",
                "action": "hang",
                "effect": "",
            },
            {
                "title": "Read the extension",
                "detail": "Read the extension of the spring on the metre rule.",
                "action": "read",
                "effect": "The spring extends further",
            },
        ],
        "measured_quantities": [
            {"name": "extension", "unit": "cm", "role": "measured"},
            {"name": "force", "unit": "N", "role": "varied"},
        ],
        "variation_axes": [],
        "readings": [
            {
                "label": "Extension at 1.0 N",
                "value": 3.0,
                "unit": "cm",
                "source": "seen",
            }
        ],
        "hazards": [],
        "readability": {"readable": True, "reasons": []},
    }


# ------------------------------------------- Worker-shape reply builder
#
# The tests below still spell corrections in the old internal
# kinds (correct_effect, add_reading, ...) for readability, but
# every payload that reaches ``validate_and_apply`` or a client
# is a WORKER-shape reply: the corrected analysis at the top
# level, ``blueprint``, ``changes`` and ``meta``. ``_worker_reply``
# builds that reply from the internal kinds -- the corrected
# analysis carries each correction's result (as the model would
# return it) and ``changes`` records it with an evidenced
# reason -- so the validator is exercised on the real wire
# shape, never on the old corrections list.

_WORKER_META = {
    "dropped": {
        "apparatus": 0, "materials": 0, "hazards": 0, "actions": 0,
        "procedure_steps": 0, "measured_quantities": 0,
        "variation_axes": 0, "readings": 0, "effects": 0,
    },
    "dropped_changes": 0,
    "dropped_blueprint_sections": 0,
    "evidence_dropped": {
        "readings": 0, "effects": 0, "apparatus": 0,
        "materials": 0, "procedure_steps": 0,
    },
}


def _worker_change(corr: dict, draft: dict, reason: str) -> dict:
    """One internal-kind correction as a Worker ``changes``
    entry: ``{field, before, after, reason, confidence}``."""
    kind = corr.get("kind")
    confidence = corr.get("confidence", 0.9)
    if kind == "correct_effect":
        index = corr["step_index"]
        return {
            "field": f"procedure_steps[{index}].effect",
            "before": draft["procedure_steps"][index].get("effect") or None,
            "after": corr.get("effect"),
            "reason": reason, "confidence": confidence,
        }
    if kind == "correct_detail":
        index = corr["step_index"]
        return {
            "field": f"procedure_steps[{index}].detail",
            "before": draft["procedure_steps"][index].get("detail"),
            "after": corr.get("detail"),
            "reason": reason, "confidence": confidence,
        }
    if kind == "correct_action":
        return {
            "field": f"procedure_steps[{corr['step_index']}].action",
            "before": draft["procedure_steps"][corr["step_index"]].get("action"),
            "after": corr.get("action"),
            "reason": reason, "confidence": confidence,
        }
    if kind == "correct_step_order":
        return {
            "field": "procedure_steps", "before": None,
            "after": list(corr.get("order") or []),
            "reason": reason, "confidence": confidence,
        }
    if kind == "correct_title":
        return {
            "field": "practical_title",
            "before": draft.get("practical_title"),
            "after": corr.get("title"),
            "reason": reason, "confidence": confidence,
        }
    if kind in ("correct_reading", "add_reading"):
        label = corr.get("label")
        before = None
        if kind == "correct_reading":
            for item in draft.get("readings") or []:
                if item.get("label") == label:
                    before = item.get("value")
        return {
            "field": f"readings.{label}", "before": before,
            "after": corr.get("value"),
            "reason": reason, "confidence": confidence,
        }
    if kind == "drop_reading":
        return {
            "field": "readings", "before": corr.get("label"),
            "after": None, "reason": reason, "confidence": confidence,
        }
    if kind == "correct_apparatus":
        return {
            "field": f"apparatus.{corr.get('name')}",
            "before": None, "after": corr.get("name"),
            "reason": reason, "confidence": confidence,
        }
    if kind == "add_material":
        return {
            "field": f"materials.{corr.get('name')}",
            "before": None, "after": corr.get("name"),
            "reason": reason, "confidence": confidence,
        }
    if kind == "correct_hazard":
        return {
            "field": "hazards", "before": None,
            "after": corr.get("hazard"),
            "reason": reason, "confidence": confidence,
        }
    if kind == "drop_hazard":
        return {
            "field": "hazards", "before": corr.get("hazard"),
            "after": None, "reason": reason, "confidence": confidence,
        }
    if kind == "correct_quantity":
        after = {"value": corr.get("value"), "unit": corr.get("unit")}
        for key, value in corr.items():
            if key not in (
                "kind", "name", "value", "unit", "confidence",
            ):
                after[key] = value
        return {
            "field": f"quantities.{corr.get('name')}",
            "before": None, "after": after,
            "reason": reason, "confidence": confidence,
        }
    if kind == "correct_measured_quantity":
        return {
            "field": f"measured_quantities.{corr.get('name')}",
            "before": None,
            "after": {
                "name": corr.get("name"),
                "unit": corr.get("unit"),
                "role": corr.get("role"),
            },
            "reason": reason, "confidence": confidence,
        }
    if kind == "correct_timed_action":
        after = {
            "t_seconds": corr.get("t_seconds"),
            "label": corr.get("label"),
        }
        if corr.get("bbox") is not None:
            after["bbox"] = corr.get("bbox")
        return {
            "field": "actions", "before": None, "after": after,
            "reason": reason, "confidence": confidence,
        }
    # An unknown kind has no Worker field: it is recorded as a
    # change to a field the app does not know.
    return {
        "field": "everything", "before": None,
        "after": corr.get("title"),
        "reason": reason, "confidence": confidence,
    }


def _apply_old_kind(corrected: dict, corr: dict) -> None:
    """The correction's result, as the model would carry it in
    the corrected analysis."""
    kind = corr.get("kind")
    if kind == "correct_effect":
        corrected["procedure_steps"][corr["step_index"]]["effect"] = (
            corr.get("effect")
        )
    elif kind == "correct_detail":
        corrected["procedure_steps"][corr["step_index"]]["detail"] = (
            corr.get("detail")
        )
    elif kind == "correct_action":
        corrected["procedure_steps"][corr["step_index"]]["action"] = (
            corr.get("action")
        )
    elif kind == "correct_step_order":
        steps = corrected["procedure_steps"]
        corrected["procedure_steps"] = [
            steps[i] for i in corr.get("order") or []
        ]
    elif kind == "correct_title":
        corrected["practical_title"] = corr.get("title")
    elif kind == "correct_reading":
        for item in corrected["readings"]:
            if item.get("label") == corr.get("label"):
                item.update(
                    {
                        "value": corr.get("value"),
                        "unit": corr.get("unit"),
                        "source": corr.get("source"),
                    }
                )
    elif kind == "add_reading":
        corrected.setdefault("readings", []).append(
            {
                "label": corr.get("label"),
                "value": corr.get("value"),
                "unit": corr.get("unit"),
                "source": corr.get("source"),
            }
        )
    elif kind == "drop_reading":
        corrected["readings"] = [
            item for item in corrected.get("readings") or []
            if item.get("label") != corr.get("label")
        ]
    elif kind == "correct_apparatus":
        items = corrected.setdefault("apparatus", [])
        for item in items:
            if item.get("name") == corr.get("name"):
                item["quantity"] = corr.get("quantity", 1)
                return
        items.append(
            {
                "name": corr.get("name"),
                "quantity": corr.get("quantity", 1),
                "notes": corr.get("notes") or "",
            }
        )
    elif kind == "add_material":
        corrected.setdefault("materials", []).append(
            {"name": corr.get("name"), "notes": corr.get("notes") or ""}
        )
    elif kind == "correct_hazard":
        corrected.setdefault("hazards", []).append(corr.get("hazard"))
    elif kind == "drop_hazard":
        corrected["hazards"] = [
            item for item in corrected.get("hazards") or []
            if item != corr.get("hazard")
        ]
    elif kind == "correct_quantity":
        corrected.setdefault("quantities", {})[corr.get("name")] = {
            "value": corr.get("value"),
            "unit": corr.get("unit"),
        }
    elif kind == "correct_measured_quantity":
        items = corrected.setdefault("measured_quantities", [])
        for item in items:
            if item.get("name") == corr.get("name"):
                item.update(
                    {
                        "unit": corr.get("unit"),
                        "role": corr.get("role"),
                    }
                )
                return
        items.append(
            {
                "name": corr.get("name"),
                "unit": corr.get("unit"),
                "role": corr.get("role"),
            }
        )
    elif kind == "correct_timed_action":
        entry = {
            "t_seconds": corr.get("t_seconds"),
            "label": corr.get("label"),
        }
        if corr.get("bbox") is not None:
            entry["bbox"] = corr.get("bbox")
        corrected.setdefault("actions", []).append(entry)


def _worker_reply(draft, corrections, reasons=None):
    """A Worker-shape reply for ``corrections`` (internal
    kinds): the corrected analysis at the top level plus
    ``blueprint``, ``changes`` and ``meta``. ``reasons`` maps
    a correction's index to its change reason; the default
    reason cites a frame time."""
    corrected = copy.deepcopy(draft)
    changes = []
    reasons = reasons or {}
    for index, corr in enumerate(corrections):
        reason = reasons.get(index, "frame t=5s shows it")
        changes.append(_worker_change(corr, draft, reason))
        _apply_old_kind(corrected, corr)
    return {
        **corrected,
        "blueprint": {
            "title": corrected.get("practical_title", ""),
            "sections": [],
        },
        "changes": changes,
        "meta": copy.deepcopy(_WORKER_META),
    }


# ------------------------------------------------------- validator: effects


def test_correct_effect_applied_when_evidence_supports_it():
    """The wall visibly turning blue is the paint video's central
    result: the corrected effect names a change the step wording
    does not state, names no apparatus the draft lacks, and lands."""
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_effect",
                    "step_index": 1,
                    "effect": "The wall turns blue",
                }
            ],
        ),
        _paint_draft(),
        60.0,
        _PAINT_TRANSCRIPT,
    )
    assert not outcome.malformed
    assert outcome.corrected["procedure_steps"][1]["effect"] == (
        "The wall turns blue"
    )
    assert outcome.applied == [
        {"kind": "correct_effect", "detail": "The wall turns blue"}
    ]
    assert outcome.dropped == []


def test_spring_effect_in_paint_rolling_is_dropped():
    """The sweep's headline fault: a spring effect in a video
    with no spring. The guarded noun is absent from the draft,
    so the correction is dropped, never applied."""
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_effect",
                    "step_index": 0,
                    "effect": "The spring extends further",
                }
            ],
        ),
        _paint_draft(),
        60.0,
        _PAINT_TRANSCRIPT,
    )
    assert outcome.corrected["procedure_steps"][0]["effect"] == ""
    assert outcome.applied == []
    assert len(outcome.dropped) == 1
    assert "spring" in outcome.dropped[0]["reason"]
    assert "not in the video draft" in outcome.dropped[0]["reason"]


def _circuit_draft(apparatus_names) -> dict:
    """Ohm's law shape (gate s10): no apparatus is literally
    named "circuit" -- the draft carries the parts of one."""
    draft = _paint_draft()
    draft["apparatus"] = [
        {"name": name, "quantity": 1, "notes": ""}
        for name in apparatus_names
    ]
    draft["materials"] = []
    draft["practical_title"] = "Ohm's law"
    draft["procedure_steps"] = [
        {
            "title": "Switch on the supply",
            "detail": "Turn the dial up slowly.",
            "action": "turn",
            "effect": "",
        },
        {
            "title": "Read the meters",
            "detail": "Note both readings.",
            "action": "read",
            "effect": "",
        },
    ]
    return draft


def test_circuit_effect_stands_when_draft_carries_the_parts():
    """Gate 5f.3: "The ammeter shows the circuit current" was
    dropped because no apparatus is named "circuit", though
    the draft carries a battery power supply, connecting leads
    and an ammeter. The concept is carried; the effect lands."""
    draft = _circuit_draft(
        ["battery power supply", "connecting leads", "ammeter"]
    )
    outcome = validate_and_apply(
        _worker_reply(
            draft,
            [
                {
                    "kind": "correct_effect",
                    "step_index": 1,
                    "effect": "The ammeter shows the circuit current",
                }
            ],
        ),
        draft,
        60.0,
        "Turn the dial up and note both readings.",
    )
    assert outcome.corrected["procedure_steps"][1]["effect"] == (
        "The ammeter shows the circuit current"
    )
    assert outcome.dropped == []


def test_circuit_effect_dropped_for_a_lone_battery():
    """A phone repair carries a battery and no circuit: the
    power-source route alone must not carry the concept."""
    draft = _circuit_draft(["phone battery", "screwdriver"])
    outcome = validate_and_apply(
        _worker_reply(
            draft,
            [
                {
                    "kind": "correct_effect",
                    "step_index": 1,
                    "effect": "The circuit current rises",
                }
            ],
        ),
        draft,
        60.0,
        "Turn the dial up and note both readings.",
    )
    assert outcome.corrected["procedure_steps"][1]["effect"] == ""
    assert len(outcome.dropped) == 1
    assert "circuit" in outcome.dropped[0]["reason"]


def test_garbled_effect_repeating_step_wording_is_dropped():
    """The s27 fault: an effect that only repeats the step's own
    wording says nothing new. It is dropped, not carried as a
    recovered effect."""
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_effect",
                    "step_index": 1,
                    "effect": "Roll the paint onto the wall in long strokes",
                }
            ],
        ),
        _paint_draft(),
        60.0,
        _PAINT_TRANSCRIPT,
    )
    assert outcome.corrected["procedure_steps"][1]["effect"] == ""
    assert outcome.applied == []
    assert "only repeats" in outcome.dropped[0]["reason"]


def test_stated_outcome_is_never_overwritten():
    """A step that already states its own outcome keeps it: the
    builder never overwrites a stated outcome, so a corrected
    effect there would be a no-op dressed as a fix."""
    draft = _hooke_draft()
    draft["procedure_steps"][1]["expected_observation"] = (
        "The spring extends further"
    )
    outcome = validate_and_apply(
        _worker_reply(
            draft,
            [
                {
                    "kind": "correct_effect",
                    "step_index": 1,
                    "effect": "The spring stretches a little more",
                }
            ],
        ),
        draft,
        60.0,
        "Hang the mass and read the extension.",
    )
    assert (
        outcome.corrected["procedure_steps"][1]["effect"]
        == "The spring extends further"
    )
    assert outcome.applied == []
    assert "never overwritten" in outcome.dropped[0]["reason"]


def test_real_spring_effect_is_applied():
    """The same effect in a video WITH a spring is a genuine
    correction: the guard fires only on absent apparatus."""
    outcome = validate_and_apply(
        _worker_reply(
            _hooke_draft(),
            [
                {
                    "kind": "correct_effect",
                    "step_index": 0,
                    "effect": "The spring extends further",
                }
            ],
        ),
        _hooke_draft(),
        60.0,
        "Hang the mass and read the extension.",
    )
    assert outcome.corrected["procedure_steps"][0]["effect"] == (
        "The spring extends further"
    )
    assert len(outcome.applied) == 1


# ------------------------------------------- validator: no-evidence changes


def test_no_evidence_change_is_dropped_as_a_suggestion():
    """A change whose reason says "no evidence" is a suggestion,
    not an asserted correction: it is dropped honestly, never
    applied -- even when the corrected analysis carries it."""
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_effect",
                    "step_index": 1,
                    "effect": "The wall turns blue",
                }
            ],
            reasons={
                0: "no evidence — suggested from general knowledge"
            },
        ),
        _paint_draft(),
        60.0,
        _PAINT_TRANSCRIPT,
    )
    assert outcome.corrected["procedure_steps"][1]["effect"] == ""
    assert outcome.applied == []
    assert len(outcome.dropped) == 1
    assert "suggestion" in outcome.dropped[0]["reason"]


def test_low_confidence_change_is_dropped_as_a_suggestion():
    """A change with confidence at most 0.3 is a suggestion too:
    the Worker caps a no-evidence change at 0.3, and the app
    treats that cap as "not asserted"."""
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_effect",
                    "step_index": 1,
                    "effect": "The wall turns blue",
                    "confidence": 0.2,
                }
            ],
        ),
        _paint_draft(),
        60.0,
        _PAINT_TRANSCRIPT,
    )
    assert outcome.corrected["procedure_steps"][1]["effect"] == ""
    assert outcome.applied == []
    assert "suggestion" in outcome.dropped[0]["reason"]


def test_uncited_change_is_dropped():
    """A change whose reason cites neither a frame, nor the
    transcript, nor "no evidence" is not a recorded correction
    at all: it is dropped."""
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_title",
                    "title": "Painting a wall with a roller",
                }
            ],
            reasons={0: "just looks better"},
        ),
        _paint_draft(),
        60.0,
        _PAINT_TRANSCRIPT,
    )
    assert outcome.corrected["practical_title"] == "Loading roller"
    assert outcome.applied == []
    assert "no evidence" in outcome.dropped[0]["reason"]


def test_unrecorded_addition_is_not_applied():
    """A correction the model forgot to record in ``changes``
    never reaches the draft, even when the corrected analysis
    carries it: the corrected analysis supplies values, the
    ``changes`` list supplies the evidence gate."""
    draft = _paint_draft()
    reply = _worker_reply(draft, [])
    reply["apparatus"] = [
        *draft["apparatus"],
        {"name": "laser level", "quantity": 1, "notes": ""},
    ]
    reply["procedure_steps"][1]["effect"] = "The wall turns blue"
    outcome = validate_and_apply(reply, draft, 60.0, _PAINT_TRANSCRIPT)
    assert outcome.applied == []
    assert outcome.dropped == []
    assert outcome.corrected["procedure_steps"][1]["effect"] == ""
    assert not any(
        item["name"] == "laser level"
        for item in outcome.corrected["apparatus"]
    )


def test_reply_without_changes_or_analysis_is_malformed():
    draft = _paint_draft()
    assert validate_and_apply(
        {"no": "corrections"}, draft, 60.0
    ).malformed
    reply = _worker_reply(draft, [])
    del reply["changes"]
    assert validate_and_apply(reply, draft, 60.0).malformed
    reply = _worker_reply(draft, [])
    for key in (
        "apparatus", "materials", "hazards", "actions", "sequence",
        "quantities", "confidence", "practical_title", "subject",
        "procedure_steps", "measured_quantities", "variation_axes",
        "readings", "readability",
    ):
        reply.pop(key, None)
    reply.pop("analysis", None)
    # Only blueprint/changes/meta remain: no corrected analysis.
    assert validate_and_apply(reply, draft, 60.0).malformed


def test_unreadable_corrected_analysis_keeps_the_draft():
    """The Worker note: when the corrected analysis comes back
    unreadable with empty content, the app keeps its draft --
    the review completes, nothing is applied, and the drop is
    recorded honestly."""
    draft = _paint_draft()
    reply = _worker_reply(draft, [])
    reply["readability"] = {"readable": False, "reasons": ["blurry"]}
    outcome = validate_and_apply(reply, draft, 60.0, _PAINT_TRANSCRIPT)
    assert not outcome.malformed
    assert outcome.applied == []
    assert len(outcome.dropped) == 1
    assert "unreadable" in outcome.dropped[0]["reason"]
    assert outcome.corrected["practical_title"] == "Loading roller"


# ------------------------------------------------------- validator: readings


def test_reading_with_unit_is_applied():
    outcome = validate_and_apply(
        _worker_reply(
            _hooke_draft(),
            [
                {
                    "kind": "add_reading",
                    "label": "Extension at 2.0 N",
                    "value": 6.0,
                    "unit": "cm",
                    "source": "seen",
                }
            ],
        ),
        _hooke_draft(),
        60.0,
        "",
    )
    assert len(outcome.applied) == 1
    assert {
        "label": "Extension at 2.0 N",
        "value": 6.0,
        "unit": "cm",
        "source": "seen",
    } in outcome.corrected["readings"]


def test_unitless_display_number_is_not_a_reading():
    """The s50 fault: a sewing-machine display's bare numbers
    are not readings. A correction without a unit is dropped."""
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "add_reading",
                    "label": "display left value",
                    "value": 1,
                    "unit": "",
                    "source": "seen",
                },
                {
                    "kind": "add_reading",
                    "label": "display upper value",
                    "value": 2.5,
                    "source": "seen",
                },
            ],
        ),
        _paint_draft(),
        60.0,
        "",
    )
    assert outcome.corrected["readings"] == []
    assert len(outcome.dropped) == 2
    assert all("no unit" in item["reason"] for item in outcome.dropped)


def test_display_only_label_is_dropped_even_with_a_unit():
    """A display number with a unit attached is still a display
    number, not a measurement."""
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "add_reading",
                    "label": "display left value",
                    "value": 1,
                    "unit": "cm",
                    "source": "seen",
                }
            ],
        ),
        _paint_draft(),
        60.0,
        "",
    )
    assert outcome.corrected["readings"] == []
    assert "bare display number" in outcome.dropped[0]["reason"]


def test_duplicate_reading_is_dropped():
    outcome = validate_and_apply(
        _worker_reply(
            _hooke_draft(),
            [
                {
                    "kind": "add_reading",
                    "label": "Extension at 1.0 N",
                    "value": 3.0,
                    "unit": "cm",
                    "source": "seen",
                }
            ],
        ),
        _hooke_draft(),
        60.0,
        "",
    )
    assert len(outcome.corrected["readings"]) == 1
    assert "already in the draft" in outcome.dropped[0]["reason"]


def test_same_value_under_a_second_name_is_dropped():
    """The cand06 fault: one value carried under two names is a
    single reading, not two. The voltmeter reading and the
    voltage reading are the same quantity by the builder's own
    rule (an instrument name stands for the quantity it
    measures), so the second name is dropped."""
    draft = _hooke_draft()
    draft["readings"] = [
        {"label": "voltmeter", "value": 1.9, "unit": "V", "source": "seen"}
    ]
    outcome = validate_and_apply(
        _worker_reply(
            draft,
            [
                {
                    "kind": "add_reading",
                    "label": "voltage",
                    "value": 1.9,
                    "unit": "V",
                    "source": "seen",
                }
            ],
        ),
        draft,
        60.0,
        "",
    )
    assert len(outcome.corrected["readings"]) == 1
    assert "another name" in outcome.dropped[0]["reason"]


def test_mean_reading_is_applied_as_derived_not_plain():
    """A mean is a computed quantity: it is applied, but only as
    a derived reading -- labelled derived, never plain."""
    outcome = validate_and_apply(
        _worker_reply(
            _hooke_draft(),
            [
                {
                    "kind": "add_reading",
                    "label": "Mean extension",
                    "value": 5.0,
                    "unit": "cm",
                    "source": "seen",
                }
            ],
        ),
        _hooke_draft(),
        60.0,
        "",
    )
    assert len(outcome.applied) == 1
    assert outcome.applied[0].get("derived") is True
    assert "Mean extension" in outcome.corrected["derived_quantities"]
    result = build_generated_practical(outcome.corrected)
    assert result.status == "ok"
    mean = next(
        reading
        for reading in result.recovered_readings
        if reading["name"] == "Mean extension"
    )
    # The builder labels it a derived result, never a plain
    # measurement: a mean listed under derived_quantities is a
    # result stated in the video, and the outcome text says so.
    assert mean["kind"].startswith(("derived", "seen_conclusion"))
    assert (
        "Mean extension = 5 cm (derived/worked result, not a "
        "measurement)" in result.template_data["practical"]["outcome_spec"]
    )


def test_drop_reading_removes_junk():
    outcome = validate_and_apply(
        _worker_reply(
            _hooke_draft(),
            [{"kind": "drop_reading", "label": "Extension at 1.0 N"}],
        ),
        _hooke_draft(),
        60.0,
        "",
    )
    assert outcome.corrected["readings"] == []
    assert len(outcome.applied) == 1


def _recovered_draft() -> dict:
    """A draft whose transcript recovery carried two counts
    of the same flowers under two names (the s73 shape):
    plain readings hold neither, so a validator reading only
    ``readings`` cannot see the duplicate at all."""
    draft = _hooke_draft()
    draft["readings"] = []
    draft["recovered_readings"] = [
        {
            "label": "count of daisies",
            "value": 6,
            "unit": "flowers",
            "source": "transcript",
            "span": "we counted six daisies in the quadrat",
        },
        {
            "label": "count of flowers",
            "value": 6,
            "unit": "flowers",
            "source": "transcript",
            "span": "six flowers in the square",
        },
    ]
    return draft


def test_drop_reading_removes_recovered_duplicate():
    """Gate 5f.5: a transcript-recovered duplicate is
    droppable by label, and the surviving recovered reading
    is the one the builder carries."""
    outcome = validate_and_apply(
        _worker_reply(
            _recovered_draft(),
            [{"kind": "drop_reading", "label": "count of flowers"}],
        ),
        _recovered_draft(),
        60.0,
        "we counted six daisies in the quadrat",
    )
    assert len(outcome.applied) == 1
    assert outcome.dropped == []
    kept = outcome.corrected["recovered_readings"]
    assert [item["label"] for item in kept] == ["count of daisies"]


def test_correct_reading_corrects_recovered_reading():
    """Gate 5f.5: correcting a recovered reading replaces it
    in place, keeping its transcript span; the Worker-shape
    change carries the old value as ``before`` (the Worker
    draft readings include the recovered ones)."""
    draft = _recovered_draft()
    corrected_analysis = copy.deepcopy(draft)
    corrected_analysis["readings"] = [
        {
            "label": "count of daisies",
            "value": 7,
            "unit": "flowers",
            "source": "heard",
        }
    ]
    reply = {
        **corrected_analysis,
        "blueprint": {"title": "Hooke's law", "sections": []},
        "changes": [
            {
                "field": "readings.count of daisies",
                "before": 6,
                "after": 7,
                "reason": "transcript: 'seven daisies in the quadrat'",
                "confidence": 0.9,
            }
        ],
        "meta": copy.deepcopy(_WORKER_META),
    }
    outcome = validate_and_apply(
        reply, draft, 60.0, "seven daisies in the quadrat"
    )
    assert len(outcome.applied) == 1
    assert outcome.dropped == []
    corrected = outcome.corrected["recovered_readings"][0]
    assert corrected["value"] == 7.0
    assert corrected["span"] == "we counted six daisies in the quadrat"


def test_add_reading_duplicating_recovered_value_is_dropped():
    """Gate 5f.5: adding the recovered count again under a
    third name is the same reading twice -- dropped."""
    outcome = validate_and_apply(
        _worker_reply(
            _recovered_draft(),
            [
                {
                    "kind": "add_reading",
                    "label": "number of flowers",
                    "value": 6,
                    "unit": "flowers",
                    "source": "heard",
                }
            ],
        ),
        _recovered_draft(),
        60.0,
        "six flowers in the square",
    )
    assert outcome.applied == []
    assert len(outcome.dropped) == 1
    assert outcome.corrected["readings"] == []


def test_drop_unknown_recovered_label_is_dropped_honestly():
    outcome = validate_and_apply(
        _worker_reply(
            _recovered_draft(),
            [{"kind": "drop_reading", "label": "count of roses"}],
        ),
        _recovered_draft(),
        60.0,
        "",
    )
    assert outcome.applied == []
    assert len(outcome.dropped) == 1
    assert len(outcome.corrected["recovered_readings"]) == 2


def test_reading_with_bad_source_is_dropped():
    outcome = validate_and_apply(
        _worker_reply(
            _hooke_draft(),
            [
                {
                    "kind": "add_reading",
                    "label": "Extension at 2.0 N",
                    "value": 6.0,
                    "unit": "cm",
                    "source": "guessed",
                }
            ],
        ),
        _hooke_draft(),
        60.0,
        "",
    )
    assert outcome.corrected["readings"] == [
        {
            "label": "Extension at 1.0 N",
            "value": 3.0,
            "unit": "cm",
            "source": "seen",
        }
    ]
    assert "seen" in outcome.dropped[0]["reason"]


# ------------------------------------------- validator: steps, title, actions


def test_step_reordering_in_video_order_is_applied():
    draft = _paint_draft()
    draft["procedure_steps"][0]["t_seconds"] = 2.0
    draft["procedure_steps"][1]["t_seconds"] = 9.0
    outcome = validate_and_apply(
        _worker_reply(
            draft,
            [{"kind": "correct_step_order", "order": [1, 0]}],
        ),
        draft,
        60.0,
        "",
    )
    # The reordering would run the 9 s step before the 2 s step:
    # steps must stay in video order, so it is dropped.
    assert outcome.applied == []
    assert "video order" in outcome.dropped[0]["reason"]
    assert outcome.corrected["procedure_steps"][0]["title"] == (
        "Load the roller"
    )


def test_step_reordering_without_timestamps_is_applied():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [{"kind": "correct_step_order", "order": [1, 0]}],
        ),
        _paint_draft(),
        60.0,
        "",
    )
    assert len(outcome.applied) == 1
    assert outcome.corrected["procedure_steps"][0]["title"] == (
        "Roll the paint on the wall"
    )


def test_non_permutation_order_is_dropped():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [{"kind": "correct_step_order", "order": [0, 0]}],
        ),
        _paint_draft(),
        60.0,
        "",
    )
    assert outcome.applied == []
    assert "reordering" in outcome.dropped[0]["reason"]


def test_title_repeating_a_step_title_is_dropped():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_title",
                    "title": "Load the roller",
                }
            ],
        ),
        _paint_draft(),
        60.0,
        "",
    )
    assert outcome.corrected["practical_title"] == "Loading roller"
    assert "repeats a step title" in outcome.dropped[0]["reason"]


def test_task_title_is_applied():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_title",
                    "title": "Rolling a wall with paint",
                }
            ],
        ),
        _paint_draft(),
        60.0,
        "",
    )
    assert outcome.corrected["practical_title"] == (
        "Rolling a wall with paint"
    )
    assert len(outcome.applied) == 1


def test_non_vocabulary_action_is_dropped():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_action",
                    "step_index": 0,
                    "action": "frobnicate",
                }
            ],
        ),
        _paint_draft(),
        60.0,
        "",
    )
    assert outcome.applied == []
    assert "vocabulary" in outcome.dropped[0]["reason"]


def test_vocabulary_action_is_applied():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_action",
                    "step_index": 0,
                    "action": "pour",
                }
            ],
        ),
        _paint_draft(),
        60.0,
        "",
    )
    assert outcome.corrected["procedure_steps"][0]["action"] == "pour"


def test_timed_action_outside_the_clip_is_dropped():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_timed_action",
                    "t_seconds": 120.0,
                    "label": "pour",
                }
            ],
        ),
        _paint_draft(),
        60.0,
        "",
    )
    assert outcome.applied == []
    assert "outside the video" in outcome.dropped[0]["reason"]


def test_timed_action_with_bad_bbox_is_dropped():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_timed_action",
                    "t_seconds": 5.0,
                    "label": "pour",
                    "bbox": [0.8, 0.8, 0.5, 0.5],
                }
            ],
        ),
        _paint_draft(),
        60.0,
        "",
    )
    assert outcome.applied == []
    assert "bounding box" in outcome.dropped[0]["reason"]


# --------------------------------------- validator: apparatus, hazards, caps


def test_new_apparatus_with_transcript_evidence_is_applied():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_apparatus",
                    "name": "paint brush",
                    "quantity": 1,
                }
            ],
            reasons={
                0: "transcript: 'cut in the edges with a paint brush'"
            },
        ),
        _paint_draft(),
        60.0,
        "Cut in the edges with a paint brush before rolling.",
    )
    assert any(
        item["name"] == "paint brush"
        for item in outcome.corrected["apparatus"]
    )
    assert len(outcome.applied) == 1


def test_invented_apparatus_without_evidence_is_dropped():
    """A new apparatus with no evidence -- not in the transcript,
    not in the draft wording, no frame timestamp -- is dropped.
    The change reason cites the transcript (so the change is a
    recorded correction), but the transcript never names the
    apparatus and no frame time is cited."""
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_apparatus",
                    "name": "laser level",
                    "quantity": 1,
                }
            ],
            reasons={
                0: "transcript: 'roll the paint onto the wall in "
                "long strokes'"
            },
        ),
        _paint_draft(),
        60.0,
        _PAINT_TRANSCRIPT,
    )
    assert not any(
        item["name"] == "laser level"
        for item in outcome.corrected["apparatus"]
    )
    assert "no evidence" in outcome.dropped[0]["reason"]


def test_new_apparatus_with_frame_timestamp_is_applied():
    """A frame timestamp pointing at the frame that shows the
    apparatus is evidence too."""
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_apparatus",
                    "name": "laser level",
                    "quantity": 1,
                    "t_seconds": 12.0,
                }
            ],
            reasons={0: "frame t=12s shows a laser level on the bench"},
        ),
        _paint_draft(),
        60.0,
        _PAINT_TRANSCRIPT,
    )
    assert any(
        item["name"] == "laser level"
        for item in outcome.corrected["apparatus"]
    )


def test_markup_correction_is_dropped():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_effect",
                    "step_index": 1,
                    "effect": "The wall turns blue <script>alert(1)</script>",
                }
            ],
        ),
        _paint_draft(),
        60.0,
        _PAINT_TRANSCRIPT,
    )
    assert outcome.corrected["procedure_steps"][1]["effect"] == ""
    assert "markup" in outcome.dropped[0]["reason"]


def test_forbidden_term_correction_is_dropped():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_quantity",
                    "name": "period",
                    "value": 1.42,
                    "unit": "s",
                },
                {
                    "kind": "correct_title",
                    "title": "Period from T^2 fitting",
                },
            ],
        ),
        _paint_draft(),
        60.0,
        "",
    )
    assert outcome.corrected["quantities"]["period"] == {
        "value": 1.42,
        "unit": "s",
    }
    assert len(outcome.applied) == 1
    assert "forbidden term" in outcome.dropped[0]["reason"]


def test_cap_touching_correction_is_dropped():
    outcome = validate_and_apply(
        _worker_reply(
            _hooke_draft(),
            [
                {
                    "kind": "correct_quantity",
                    "name": "force",
                    "value": 10.0,
                    "unit": "N",
                    "max_force": 50.0,
                }
            ],
        ),
        _hooke_draft(),
        60.0,
        "",
    )
    assert outcome.applied == []
    assert "cap" in outcome.dropped[0]["reason"]
    assert outcome.corrected["quantities"]["force"] == {
        "value": 1.0,
        "unit": "N",
    }


def test_unknown_kind_is_dropped():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [{"kind": "rewrite_everything", "title": "New"}],
        ),
        _paint_draft(),
        60.0,
        "",
    )
    assert outcome.applied == []
    assert "unknown correction field" in outcome.dropped[0]["reason"]


def test_malformed_payloads():
    assert validate_and_apply(None, _paint_draft(), 60.0).malformed
    assert validate_and_apply(
        {"corrections": "not a list"}, _paint_draft(), 60.0
    ).malformed
    assert validate_and_apply(
        {"html": "<p>corrected</p>", "changes": []},
        _paint_draft(),
        60.0,
    ).malformed
    assert validate_and_apply(
        {"analysis": _paint_draft()}, _paint_draft(), 60.0
    ).malformed


def test_draft_is_never_mutated():
    draft = _paint_draft()
    before = json.dumps(draft, sort_keys=True)
    validate_and_apply(
        _worker_reply(
            draft,
            [
                {
                    "kind": "correct_effect",
                    "step_index": 1,
                    "effect": "The wall turns blue",
                },
                {
                    "kind": "correct_effect",
                    "step_index": 0,
                    "effect": "The spring extends further",
                },
            ],
        ),
        draft,
        60.0,
        _PAINT_TRANSCRIPT,
    )
    assert json.dumps(draft, sort_keys=True) == before


def test_quantity_without_unit_is_dropped():
    outcome = validate_and_apply(
        _worker_reply(
            _hooke_draft(),
            [
                {
                    "kind": "correct_quantity",
                    "name": "force",
                    "value": 2.0,
                    "unit": "",
                }
            ],
        ),
        _hooke_draft(),
        60.0,
        "",
    )
    assert outcome.applied == []
    assert "no unit" in outcome.dropped[0]["reason"]


def test_hazard_round_trip():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {"kind": "correct_hazard", "hazard": "Hot wax can burn skin"},
                {"kind": "correct_hazard", "hazard": "Hot wax can burn skin"},
                {"kind": "drop_hazard", "hazard": "Hot wax can burn skin"},
                {"kind": "drop_hazard", "hazard": "No such hazard"},
            ],
        ),
        _paint_draft(),
        60.0,
        "",
    )
    assert outcome.corrected["hazards"] == []
    assert len(outcome.applied) == 2
    assert len(outcome.dropped) == 2


def test_blueprint_section_change_is_recorded():
    """A blueprint-section change is applied to the recorded
    blueprint (which the app renders locally from the corrected
    draft) when the reply's blueprint carries that section."""
    draft = _paint_draft()
    reply = _worker_reply(draft, [])
    reply["blueprint"] = {
        "title": "Loading roller",
        "sections": [
            {
                "id": "intro",
                "title": "Introduction",
                "text": "Load the roller with paint.",
            }
        ],
    }
    reply["changes"] = [
        {
            "field": "blueprint.sections.intro",
            "before": "Melt butter in a wok.",
            "after": "Load the roller with paint.",
            "reason": "frame t=2s shows the roller loaded with paint",
            "confidence": 0.9,
        },
        {
            "field": "blueprint.sections.missing",
            "before": None,
            "after": "A section that is not in the blueprint.",
            "reason": "frame t=2s shows it",
            "confidence": 0.9,
        },
    ]
    outcome = validate_and_apply(reply, draft, 60.0, _PAINT_TRANSCRIPT)
    assert not outcome.malformed
    assert outcome.blueprint["sections"][0]["id"] == "intro"
    assert len(outcome.applied) == 1
    assert outcome.applied[0]["kind"] == "correct_blueprint_section"
    assert len(outcome.dropped) == 1


# ------------------------------------------------------------- client


def test_client_applies_a_valid_reply():
    calls: list = []
    draft = _paint_draft()
    payload = _worker_reply(
        draft,
        [
            {
                "kind": "correct_effect",
                "step_index": 1,
                "effect": "The wall turns blue",
            },
            {
                "kind": "correct_effect",
                "step_index": 0,
                "effect": "The spring extends further",
            },
        ],
    )
    client = ReviewCorrectClient(
        "https://worker.example",
        opener=_opener_returning(payload, calls),
        token_provider=lambda: "token-123",
        sleep=lambda seconds: None,
    )
    result = client.review(
        _frames(), 60.0, _PAINT_TRANSCRIPT, draft
    )
    assert result.status == "ok"
    assert result.attempts == 1
    assert result.corrected_analysis["procedure_steps"][1]["effect"] == (
        "The wall turns blue"
    )
    assert len(result.applied) == 1
    assert len(result.dropped) == 1
    assert result.corrected_blueprint is not None
    assert result.worker_meta is not None
    assert result.worker_meta["dropped_changes"] == 0
    request, _timeout, sent = calls[0]
    assert request.full_url.endswith("/ai/review-correct")
    assert request.get_header("User-agent") == "Mimforge/1.0 (desktop)"
    assert request.get_header("Authorization") == "Bearer token-123"
    assert sent["duration_s"] == 60.0
    assert len(sent["frames"]) == 3
    # The Worker contract: draft_analysis + draft_blueprint,
    # never the old "draft" key.
    assert "draft" not in sent
    assert sent["draft_analysis"]["practical_title"] == "Loading roller"
    assert sent["draft_blueprint"]["title"] == "Loading roller"
    assert sent["draft_blueprint"]["sections"]
    assert all(
        section["text"]
        for section in sent["draft_blueprint"]["sections"]
    )


def test_client_404_is_honest_unavailable_route_not_deployed():
    """The deployed Worker predates the route: a 404 is the honest
    unavailable status, never a pretend-corrected draft -- and a
    4xx is never retried."""
    calls: list = []
    client = ReviewCorrectClient(
        "https://worker.example",
        opener=_opener_returning(
            {"error": "not_found"}, calls, status=404
        ),
        sleep=lambda seconds: None,
    )
    result = client.review(_frames(), 60.0, "", _paint_draft())
    assert result.status == "unavailable"
    assert result.detail == "route_not_deployed"
    assert result.attempts == 1
    assert result.corrected_analysis is None
    assert len(calls) == 1
    assert "NOT DEPLOYED YET" in result.plain()


def test_client_offline_retries_three_times_then_unavailable():
    calls: list = []
    client = ReviewCorrectClient(
        "https://worker.example",
        opener=_opener_raising(
            urllib.error.URLError("no connection"), calls
        ),
        sleep=lambda seconds: None,
    )
    result = client.review(_frames(), 60.0, "", _paint_draft())
    assert result.status == "unavailable"
    assert result.detail == "not_reachable"
    assert result.attempts == 3
    assert len(calls) == 3
    assert result.corrected_analysis is None


def test_client_500_is_service_error_after_three_attempts():
    calls: list = []
    client = ReviewCorrectClient(
        "https://worker.example",
        opener=_opener_returning(
            {"error": "boom"}, calls, status=500
        ),
        sleep=lambda seconds: None,
    )
    result = client.review(_frames(), 60.0, "", _paint_draft())
    assert result.status == "unavailable"
    assert result.detail == "service_error"
    assert result.attempts == 3


def test_client_bad_reply_is_invalid_response():
    calls: list = []

    def opener(request, timeout=None):
        calls.append(request)
        return _Response(b"not json")

    client = ReviewCorrectClient(
        "https://worker.example",
        opener=opener,
        sleep=lambda seconds: None,
    )
    result = client.review(_frames(), 60.0, "", _paint_draft())
    assert result.status == "unavailable"
    assert result.detail == "bad_reply"


def test_client_malformed_reply_is_invalid_response():
    calls: list = []
    client = ReviewCorrectClient(
        "https://worker.example",
        opener=_opener_returning({"no": "corrections"}, calls),
        sleep=lambda seconds: None,
    )
    result = client.review(_frames(), 60.0, "", _paint_draft())
    assert result.status == "invalid_response"
    assert result.corrected_analysis is None


def test_client_no_frames():
    client = ReviewCorrectClient("https://worker.example")
    result = client.review([], 60.0, "", _paint_draft())
    assert result.status == "no_frames"


def test_client_accepts_nested_analysis_shape():
    """The model-shaped reply (corrected analysis nested under
    ``"analysis"``) is accepted too; the top-level shape is
    canonical, the nested one is tolerated."""
    calls: list = []
    draft = _paint_draft()
    payload = _worker_reply(
        draft,
        [
            {
                "kind": "correct_title",
                "title": "Painting a wall with a roller",
            }
        ],
    )
    nested = {
        "analysis": {
            key: payload[key]
            for key in (
                "apparatus", "materials", "hazards", "actions",
                "sequence", "quantities", "confidence",
                "practical_title", "subject", "procedure_steps",
                "measured_quantities", "variation_axes", "readings",
                "readability",
            )
        },
        "blueprint": payload["blueprint"],
        "changes": payload["changes"],
        "meta": payload["meta"],
    }
    client = ReviewCorrectClient(
        "https://worker.example",
        opener=_opener_returning(nested, calls),
        sleep=lambda seconds: None,
    )
    result = client.review(_frames(), 60.0, "", draft)
    assert result.status == "ok"
    assert result.corrected_analysis["practical_title"] == (
        "Painting a wall with a roller"
    )


# ------------------------------------------------------------- service


def _checker_service(tmp_path, enabled=True):
    from mimforge.checker import CheckerClient

    service = CheckerService(
        tmp_path / "checker-state.json",
        client=CheckerClient(
            "https://worker.example", token_provider=lambda: "token"
        ),
    )
    service.set_enabled(enabled)
    return service


def test_service_gates_off_and_not_set_up(tmp_path):
    calls: list = []
    client = ReviewCorrectClient(
        "https://worker.example",
        opener=_opener_returning(
            _worker_reply(_paint_draft(), []), calls
        ),
        sleep=lambda seconds: None,
    )
    off = MuseCorrectionService(
        _checker_service(tmp_path, enabled=False),
        review_client=client,
    )
    assert off.review(
        sampled_frames=_frames(), duration_s=60.0, draft=_paint_draft()
    ).status == "off"
    assert calls == []

    unset = MuseCorrectionService(None, review_client=None)
    assert unset.review(
        sampled_frames=_frames(), duration_s=60.0, draft=_paint_draft()
    ).status == "not_set_up"


def test_service_counts_only_completed_calls(tmp_path):
    calls: list = []
    client = ReviewCorrectClient(
        "https://worker.example",
        opener=_opener_returning(
            _worker_reply(_paint_draft(), []), calls
        ),
        sleep=lambda seconds: None,
    )
    service = MuseCorrectionService(
        _checker_service(tmp_path), review_client=client
    )
    assert service.checker_service.calls_today == 0
    result = service.review(
        sampled_frames=_frames(), duration_s=60.0, draft=_paint_draft()
    )
    assert result.status == "ok"
    assert service.checker_service.calls_today == 1


def test_service_review_with_sampled_frames_needs_no_video(tmp_path):
    calls: list = []
    client = ReviewCorrectClient(
        "https://worker.example",
        opener=_opener_returning(
            _worker_reply(_paint_draft(), []), calls
        ),
        sleep=lambda seconds: None,
    )
    service = MuseCorrectionService(
        _checker_service(tmp_path), review_client=client
    )
    result = service.review(
        sampled_frames=_frames(),
        duration_s=60.0,
        transcript_text=_PAINT_TRANSCRIPT,
        draft=_paint_draft(),
    )
    assert result.status == "ok"
    assert result.corrected_analysis["practical_title"] == "Loading roller"
    # The draft blueprint travels with the request, derived
    # from the draft: title + one section per procedure step.
    _request, _timeout, sent = calls[0]
    assert sent["draft_blueprint"]["title"] == "Loading roller"
    assert [
        section["id"]
        for section in sent["draft_blueprint"]["sections"]
    ] == ["sequence", "step-1", "step-2"]


def test_build_draft_blueprint_derives_sections_from_the_draft():
    blueprint = build_draft_blueprint(_paint_draft())
    assert blueprint["title"] == "Loading roller"
    assert [section["id"] for section in blueprint["sections"]] == [
        "sequence", "step-1", "step-2",
    ]
    assert blueprint["sections"][1]["title"] == "Load the roller"
    assert "Dip the roller" in blueprint["sections"][1]["text"]
    # Nothing invented: every section text comes from the draft.
    assert build_draft_blueprint({}) == {"title": "", "sections": []}
    assert build_draft_blueprint(None) == {"title": "", "sections": []}


# ------------------------------------------------------- alignment + builder


def test_alignment_entry_is_honest_and_neutral():
    entry = correction_alignment_entry(
        CorrectionResult(
            status="ok",
            applied=[{"kind": "correct_effect", "detail": "x"}],
            dropped=[{"kind": "correct_effect", "detail": "y", "reason": "z"}],
        )
    )
    assert entry["applied"] == 1
    assert entry["dropped"] == 1
    assert entry["of"] == 2
    assert entry["overall"] == (
        "ALIGNED ON RECOVERED EVIDENCE: 1 of 2 review corrections "
        "applied; 1 dropped as unsupported."
    )
    assert "Muse" not in entry["overall"]
    assert "AI" not in entry["overall"]


def test_builder_merges_the_correction_record():
    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "correct_effect",
                    "step_index": 1,
                    "effect": "The wall turns blue",
                },
                {
                    "kind": "correct_effect",
                    "step_index": 0,
                    "effect": "The spring extends further",
                },
            ],
        ),
        _paint_draft(),
        60.0,
        _PAINT_TRANSCRIPT,
    )
    result = build_generated_practical(
        outcome.corrected,
        correction=correction_alignment_entry(
            CorrectionResult(
                status="ok",
                applied=outcome.applied,
                dropped=outcome.dropped,
            )
        ),
    )
    assert result.status == "ok"
    alignment = result.alignment_record
    assert alignment["correction"]["applied"] == 1
    assert alignment["correction"]["dropped"] == 1
    assert alignment["correction"]["of"] == 2
    assert (
        "ALIGNED ON RECOVERED EVIDENCE: 1 of 2 review corrections "
        "applied; 1 dropped as unsupported." in alignment["overall"]
    )
    # The corrected effect reaches the built steps as a recovered
    # cause-effect, not an invention.
    assert result.cause_effect[1]["effect"] == "The wall turns blue"
    assert result.cause_effect[1]["source"] == "recovered"


# ------------------------------------------- stated-outcome void (s12/s27)


def test_s12_corrected_effect_outranks_stated_outcome():
    """The s12 fault: the step wording states the flame colours
    reversed (orange-yellow then pink-red). A validated,
    evidenced corrected effect (pink-red first, then clear
    yellow) replaces the wording-stated clause."""
    step = _make_step(
        1,
        "Heat in flame and observe",
        "Heat the wire in the flame and observe. Flame turns "
        "orange-yellow then strong pink-red.",
        ["heat"],
        [],
        video_effect="Flame turns strong pink-red, then clear yellow",
        corrected_effect=True,
    )
    attached = _attach_cause_effect([step], [])
    assert attached[0]["cause_effect"]["effect"] == (
        "Flame turns strong pink-red, then clear yellow"
    )
    assert attached[0]["cause_effect"]["source"] == "recovered"


def _flame_draft() -> dict:
    draft = _paint_draft()
    draft["procedure_steps"][1] = {
        "title": "Heat in flame and observe",
        "detail": (
            "Heat the wire in the flame and observe. Flame turns "
            "orange-yellow then strong pink-red."
        ),
        "action": "heat",
        "effect": "Flame turns orange-yellow then strong pink-red",
    }
    return draft


def test_s12_detail_and_effect_corrections_both_land_either_order():
    """The s12 residual: correcting only the effect left the
    reversed flame order standing in the step detail prose.
    A detail correction alongside the effect correction must
    land too -- in either changes order. Detail-first is the
    sharp case: judged against the corrected detail, the
    effect would look like a repeat of the step wording and
    be dropped; it is judged against the original draft."""
    effect = {
        "kind": "correct_effect",
        "step_index": 1,
        "effect": "Flame turns strong pink-red, then clear yellow",
    }
    detail = {
        "kind": "correct_detail",
        "step_index": 1,
        "detail": (
            "Heat the wire in the flame and observe. Flame turns "
            "strong pink-red, then clear yellow."
        ),
    }
    for corrections in ([effect, detail], [detail, effect]):
        draft = _flame_draft()
        outcome = validate_and_apply(
            _worker_reply(draft, corrections),
            draft,
            60.0,
            "Heat the wire in the flame and watch the colour.",
        )
        assert outcome.dropped == [], outcome.dropped
        assert len(outcome.applied) == 2, outcome.applied
        step = outcome.corrected["procedure_steps"][1]
        assert step["effect"] == (
            "Flame turns strong pink-red, then clear yellow"
        )
        assert "orange-yellow" not in step["detail"]
        assert "strong pink-red, then clear yellow" in step["detail"]
        assert step.get("review_corrected_effect") is True


def test_detail_correction_with_markup_or_empty_is_dropped():
    """A detail correction is content, never markup, and never
    empty: both drop honestly and the draft detail stands."""
    for bad in ("Heat <b>the wire</b> in the flame.", "   "):
        draft = _flame_draft()
        outcome = validate_and_apply(
            _worker_reply(
                draft,
                [
                    {
                        "kind": "correct_detail",
                        "step_index": 1,
                        "detail": bad,
                    }
                ],
            ),
            draft,
            60.0,
            "Heat the wire in the flame.",
        )
        assert outcome.applied == [], outcome.applied
        assert len(outcome.dropped) == 1, outcome.dropped
        assert outcome.corrected["procedure_steps"][1]["detail"] == (
            draft["procedure_steps"][1]["detail"]
        )


def test_s27_garbled_effect_is_replaced_by_corrected_effect():
    """The s27 fault: the step wording states a garbled clause
    ("Adjust blender control hand turns dial on blender
    base"). A validated, evidenced corrected effect replaces
    it with a clean effect."""
    step = _make_step(
        1,
        "Adjust blender control",
        "Adjust blender control hand turns dial on blender base.",
        ["turn"],
        [],
        video_effect="The blender speed changes as the dial turns",
        corrected_effect=True,
    )
    attached = _attach_cause_effect([step], [])
    assert attached[0]["cause_effect"]["effect"] == (
        "The blender speed changes as the dial turns"
    )
    assert attached[0]["cause_effect"]["source"] == "recovered"


def test_uncorrected_stated_outcome_still_stands():
    """The control: without a review correction, a wording-
    stated outcome still stands -- the rule for non-corrected
    effects is unchanged."""
    step = _make_step(
        1,
        "Heat in flame and observe",
        "Heat the wire in the flame and observe. Flame turns "
        "orange-yellow then strong pink-red.",
        ["heat"],
        [],
        video_effect="Flame turns orange-yellow then strong pink-red",
        corrected_effect=False,
    )
    attached = _attach_cause_effect([step], [])
    assert attached[0]["cause_effect"]["effect"] == (
        "Flame turns orange-yellow then strong pink-red"
    )
    assert attached[0]["cause_effect"]["evidence"].startswith(
        "wording states"
    )


def test_corrected_effect_flag_comes_only_from_the_review():
    """The flag is set only when the validator applies an
    evidenced correct_effect change -- never by the draft
    itself, and never for a dropped (no-evidence) change."""
    draft = _paint_draft()
    outcome = validate_and_apply(
        _worker_reply(
            draft,
            [
                {
                    "kind": "correct_effect",
                    "step_index": 1,
                    "effect": "The wall turns blue",
                }
            ],
        ),
        draft,
        60.0,
        _PAINT_TRANSCRIPT,
    )
    assert outcome.corrected["procedure_steps"][1].get(
        "review_corrected_effect"
    ) is True
    assert outcome.corrected["procedure_steps"][0].get(
        "review_corrected_effect"
    ) is None
    dropped = validate_and_apply(
        _worker_reply(
            draft,
            [
                {
                    "kind": "correct_effect",
                    "step_index": 1,
                    "effect": "The wall turns blue",
                }
            ],
            reasons={
                0: "no evidence — suggested from general knowledge"
            },
        ),
        draft,
        60.0,
        _PAINT_TRANSCRIPT,
    )
    assert dropped.corrected["procedure_steps"][1].get(
        "review_corrected_effect"
    ) is None


# ------------------------------------------------------- UI strings: neutral


_FORBIDDEN_UI = (
    re.compile(r"\bmuse\b", re.IGNORECASE),
    re.compile(r"\bai\b", re.IGNORECASE),
    re.compile(r"cloud ai", re.IGNORECASE),
)


def _assert_neutral(*texts: str) -> None:
    for text in texts:
        for pattern in _FORBIDDEN_UI:
            assert not pattern.search(text), f"{pattern.pattern!r} in {text!r}"


def test_correction_status_strings_are_neutral():
    for status in (
        "ok",
        "unavailable",
        "invalid_response",
        "not_set_up",
        "off",
        "no_frames",
    ):
        result = CorrectionResult(
            status=status,
            applied=[{"kind": "correct_effect", "detail": "x"}],
            dropped=[{"kind": "correct_effect", "detail": "y"}],
            attempts=3,
            detail=(
                "route_not_deployed" if status == "unavailable" else ""
            ),
        )
        _assert_neutral(result.plain())
    _assert_neutral(offline_refusal_status())
    assert "NEEDS A CONNECTION" in offline_refusal_status()


def test_workflow_buttons_are_neutral(app, tmp_path):
    from mimforge.ui.main_window import MainWindow

    window = MainWindow(projects_dir=tmp_path / "projects")
    _assert_neutral(
        window.author_panel.muse_analysis_button.text(),
        window.author_panel.muse_analysis_note_label.text(),
        window.deliver_panel.touches_button.text(),
        window.deliver_panel.touches_caption.text(),
        window.deliver_panel.blueprint_button.text(),
        window.deliver_panel.blueprint_caption.text(),
    )
    assert (
        window.author_panel.muse_analysis_button.text()
        == "BUILD FROM THIS VIDEO"
    )
    assert (
        window.deliver_panel.touches_button.text()
        == "✦  POLISH THIS BLUEPRINT"
    )
    window.close()


# ------------------------------------------------------- UI wiring


def _window(tmp_path):
    from mimforge.ui.main_window import MainWindow

    window = MainWindow(projects_dir=tmp_path / "projects")
    panel = window.projects_panel
    panel.template_combo.setCurrentIndex(
        panel.template_combo.findData("pendulum")
    )
    panel.title_edit.setText("Correction Class")
    panel.create_button.click()
    assert window.current_project is not None
    return window


class _FakeStations:
    def __init__(self, analysis=None):
        self.configured = True
        self.calls: list = []
        self.analyse_result = AnalyseVideoResult(
            status="ok", analysis=analysis, dropped={}, sampled_frames=3
        )
        self.design_result = DesignResult(
            status="ok",
            design=PlatformDesign(
                modules=(
                    "upright_left",
                    "upright_right",
                    "top_beam",
                    "carriage",
                ),
                end_effector="clamp",
                dimensions_mm={"span_mm": 700.0},
                script_steps=(
                    ScriptStep(title="Work the step", action="translate"),
                ),
            ),
        )

    def analyse_video(self, video_path=None, **kwargs):
        self.calls.append(("analyse_video", video_path))
        return self.analyse_result

    def design(self, analysis, practical_family=None):
        self.calls.append(("design", analysis, practical_family))
        return self.design_result


class _FakeCorrection:
    """A correction service at the documented seam:
    ``MainWindow.correction_service``."""

    def __init__(self, result):
        self.result = result
        self.calls: list = []

    def review(self, video_path=None, **kwargs):
        self.calls.append((video_path, kwargs))
        return self.result


def _seed_demo(window):
    record = {
        "source_name": "practical.mp4",
        "track": None,
        "identification": {"status": "cannot_tell"},
    }
    window.current_project.put_record("demonstration", "current", record)
    window.current_project.save()
    return record


def _unknown_analysis() -> VideoAnalysis:
    """Unknown to the library: an immersion heater, a thermometer
    and a joulemeter name no library template at HIGH."""
    return VideoAnalysis(
        apparatus=(
            AnalysedApparatus(name="metal block", quantity=1),
            AnalysedApparatus(name="immersion heater", quantity=1),
            AnalysedApparatus(name="thermometer", quantity=1),
            AnalysedApparatus(name="joulemeter", quantity=1),
            AnalysedApparatus(name="insulating jacket", quantity=1),
        ),
        actions=(TimedAction(t_seconds=4.0, label="grasp"),),
        procedure_steps=(
            ProcedureStep(
                title="Set the block in its jacket",
                detail="Place the metal block inside the insulating "
                "jacket and push the immersion heater and the "
                "thermometer into the holes in the block.",
                action="translate",
            ),
            ProcedureStep(
                title="Record the starting temperature",
                detail="Read the thermometer and record the starting "
                "temperature of the block.",
                action="read",
            ),
        ),
        practical_title="Specific heat capacity of a metal block",
        subject="Physics",
        confidence={"apparatus": 0.9, "overall": 0.86},
    )


def _click_build(window, tmp_path):
    window._last_import_path = tmp_path / "demo.mp4"
    window.author_panel.muse_analysis_button.click()
    return window.author_panel.import_status_label.text()


def test_build_applies_a_corrected_draft(app, tmp_path):
    """The loop runs after the first analyse-video call and before
    design/blueprint: the corrected title reaches the generated
    practical, and the review line is in the status."""
    window = _window(tmp_path)
    _seed_demo(window)
    window.stations_service = _FakeStations(_unknown_analysis())
    corrected = _unknown_analysis().to_dict()
    corrected["practical_title"] = "Corrected task name"
    window.correction_service = _FakeCorrection(
        CorrectionResult(
            status="ok",
            corrected_analysis=corrected,
            applied=[
                {
                    "kind": "correct_title",
                    "detail": "Corrected task name",
                }
            ],
            dropped=[],
        )
    )
    status = _click_build(window, tmp_path)
    assert [call[0] for call in window.stations_service.calls] == [
        "analyse_video",
        "design",
    ]
    assert len(window.correction_service.calls) == 1
    assert window.current_template_name.startswith("generated:")
    assert "CORRECTED TASK NAME" in status
    assert GENERATED_LABEL in status
    assert "REVIEW — 1 CORRECTION APPLIED" in status
    _assert_neutral(status)
    demo = window.current_project.get_record("demonstration", "current")
    assert demo["correction"]["status"] == "ok"
    assert demo["correction"]["applied"] == [
        {"kind": "correct_title", "detail": "Corrected task name"}
    ]
    window.close()


def test_build_stands_uncorrected_when_the_route_is_absent(app, tmp_path):
    """Old deployed Worker: the review answers unavailable with
    route_not_deployed, and the generated practical is still
    built from the local draft -- uncorrected, recorded honestly."""
    window = _window(tmp_path)
    _seed_demo(window)
    window.stations_service = _FakeStations(_unknown_analysis())
    window.correction_service = _FakeCorrection(
        CorrectionResult(
            status="unavailable",
            detail="route_not_deployed",
            attempts=1,
        )
    )
    status = _click_build(window, tmp_path)
    assert window.current_template_name.startswith("generated:")
    assert "SPECIFIC HEAT CAPACITY OF A METAL BLOCK" in status
    assert "REVIEW — NOT AVAILABLE — THE REVIEW STEP IS NOT DEPLOYED YET" in status
    _assert_neutral(status)
    demo = window.current_project.get_record("demonstration", "current")
    assert demo["correction"]["status"] == "unavailable"
    assert demo["correction"]["detail"] == "route_not_deployed"
    window.close()


def test_offline_upload_refuses_with_needs_a_connection(app, tmp_path):
    """Offline: the analyse step cannot answer, so the upload path
    refuses with a plain needs-a-connection status and stops --
    no local substitute build."""
    window = _window(tmp_path)
    _seed_demo(window)
    fake = _FakeStations(_unknown_analysis())
    fake.analyse_result = AnalyseVideoResult(status="unavailable")
    window.stations_service = fake
    status = _click_build(window, tmp_path)
    assert window.current_template_name == "pendulum"
    assert "THIS VIDEO NEEDS A CONNECTION TO BE READ" in status
    assert "NO PRACTICAL WAS BUILT FROM IT" in status
    _assert_neutral(status)
    window.close()


def test_library_path_still_works_offline(app, tmp_path):
    """The library path is untouched: a HIGH local identification
    applies the known template with nothing sent, offline."""
    window = _window(tmp_path)
    record = _seed_demo(window)
    record["track"] = None
    window.current_project.put_record("demonstration", "current", record)
    window.current_project.save()
    clip = _tiny_video(tmp_path)
    window.import_demonstration(
        clip,
        transcriber=_StubTranscriber(
            "We do the experiment and take the readings carefully."
        ),
    )
    assert window.current_template_name == "pendulum"
    status = window.author_panel.import_status_label.text()
    assert "NOTHING WAS SENT" in status
    assert "BUILD FROM THIS VIDEO" in status
    _assert_neutral(status)
    window.close()


class _StubTranscriber:
    def __init__(self, text: str = ""):
        self.text = text

    def transcribe(self, audio_path):
        segments = (
            [TranscriptSegment(0.0, 4.0, self.text)]
            if self.text.strip()
            else []
        )
        return Transcript(
            segments=segments, language="en", engine="stub", model="stub"
        )


def _tiny_video(tmp_path, name="practical.mp4"):
    import subprocess

    import cv2
    import numpy as np

    raw = tmp_path / f"raw-{name}"
    writer = cv2.VideoWriter(
        str(raw), cv2.VideoWriter_fourcc(*"mp4v"), 5.0, (160, 120)
    )
    assert writer.isOpened()
    for index in range(10):
        frame = np.full((120, 160, 3), 40 + index * 10, dtype=np.uint8)
        writer.write(frame)
    writer.release()
    target = tmp_path / name
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y", "-i", str(raw),
            "-f", "lavfi", "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-shortest", "-c:v", "copy", "-c:a", "aac", str(target),
        ],
        check=True, timeout=60,
    )
    return target


# ------------------------------------------------------- export integrity


def _hooke_analysis_dict() -> dict:
    """A Hooke draft the builder accepts, with apparatus the
    blueprint's scene can draw."""
    return {
        "apparatus": [
            {"name": "spiral spring", "quantity": 1, "notes": ""},
            {"name": "retort stand", "quantity": 1, "notes": ""},
            {"name": "slotted masses", "quantity": 1, "notes": ""},
            {"name": "metre rule", "quantity": 1, "notes": ""},
        ],
        "materials": [],
        "actions": [
            {"t_seconds": 3.0, "label": "hang"},
            {"t_seconds": 8.0, "label": "read"},
        ],
        "sequence": "Hang the mass on the spring and read the extension.",
        "quantities": {"force": {"value": 1.0, "unit": "N"}},
        "confidence": {"overall": 0.9},
        "practical_title": "Hooke's law",
        "subject": "Physics",
        "procedure_steps": [
            {
                "title": "Hang the mass",
                "detail": "Hang a 100 g mass on the spring.",
                "action": "hang",
                "effect": "",
            },
            {
                "title": "Read the extension",
                "detail": "Read the extension of the spring on the metre rule.",
                "action": "read",
                "effect": "",
            },
        ],
        "measured_quantities": [
            {"name": "extension", "unit": "cm", "role": "measured"},
            {"name": "force", "unit": "N", "role": "varied"},
        ],
        "variation_axes": [],
        "readings": [
            {
                "label": "Extension at 1.0 N",
                "value": 3.0,
                "unit": "cm",
                "source": "seen",
            }
        ],
        "hazards": [],
        "readability": {"readable": True, "reasons": []},
    }


def test_blueprint_from_corrected_data_passes_export_integrity(tmp_path, monkeypatch):
    """The blueprint renders LOCALLY from the validated corrected
    data through the app's own gated export: 13 sections plus the
    QNX section, a spec JSON with at least 20 parts that parses
    with no NaN/Infinity, no external script or link, the
    generated label, and the corrected content in place."""
    import proof_blueprints as proof

    monkeypatch.setattr(proof, "OUT_DIR", tmp_path)
    outcome = validate_and_apply(
        _worker_reply(
            _hooke_analysis_dict(),
            [
                {
                    "kind": "correct_effect",
                    "step_index": 0,
                    "effect": "The spring extends further",
                },
                {
                    "kind": "add_reading",
                    "label": "Extension at 2.0 N",
                    "value": 6.0,
                    "unit": "cm",
                    "source": "seen",
                },
                {
                    "kind": "correct_effect",
                    "step_index": 1,
                    "effect": "The spring extends further",
                },
            ],
        ),
        _hooke_analysis_dict(),
        60.0,
        "Hang the mass on the spring and read the extension.",
    )
    assert len(outcome.applied) == 3
    result = build_generated_practical(
        outcome.corrected,
        correction=correction_alignment_entry(
            CorrectionResult(
                status="ok",
                applied=outcome.applied,
                dropped=outcome.dropped,
            )
        ),
    )
    assert result.status == "ok", result.reasons
    assert result.alignment_record["correction"]["applied"] == 3

    from mimforge.design import GantryParameters

    out = proof.export_project(
        "mimforge-blueprint-corrected-hooke.html",
        "Corrected Hooke Bench (from video)",
        result.template_data,
        GantryParameters(
            carriage_x_mm=60.0, suspension_range_mm=(450.0, 900.0)
        ),
        {"verdict": "PASS", "summary": ["caller-supplied fit"]},
        "Generated steps from video",
        "corrected-hooke-run-1",
    )
    doc = out.read_text(encoding="utf-8")
    headings = [
        re.sub(r"<[^>]+>", "", heading).strip()
        for heading in re.findall(r"<h2>(.*?)</h2>", doc, flags=re.DOTALL)
    ]
    # 13 numbered sections plus the QNX section.
    assert len(headings) == 14, headings
    assert any("QNX" in heading for heading in headings)
    assert "SPECIFICATION" in " | ".join(headings)
    for token in (
        "<script src",
        "<link",
        'href="http',
        'src="http',
        "@import",
        "url(http",
    ):
        assert token not in doc, token
    match = re.search(
        r'id="scene-spec">(.*?)</script>', doc, flags=re.DOTALL
    )
    assert match is not None
    spec_text = match.group(1)
    assert "NaN" not in spec_text
    assert "Infinity" not in spec_text
    spec = json.loads(spec_text)
    total_parts = (
        len(spec.get("parts", []))
        + len(spec.get("apparatus_parts", []))
        + len(spec.get("robot_parts", []))
    )
    assert total_parts >= 20, total_parts
    assert len(spec.get("robot_parts", [])) >= 20
    assert GENERATED_LABEL in doc
    # The corrected content is in the document: the corrected
    # effect and the corrected reading.
    assert "The spring extends further" in doc
    assert "6.0" in doc and "cm" in doc
    assert proof.verify(out, expect_generated=True)


# --------------------------------- reliability + validation tightening
#
# 2026-12-12 live re-run follow-up. Reliability: 22 of 37
# correction calls were unavailable, 21 of them without ever
# retrying -- real urllib raises HTTPError instead of returning
# a status, and the exception branch both misclassified
# transient failures (408/429, http.client drops) and
# mislabelled every HTTP failure not_reachable. Validation:
# three loop losses (s54 camera-tripod bleed, s61 correct
# effect removed, s62 unsupported "10 ft") are pinned here
# from the saved live records, alongside the genuine wins
# that must keep landing (s35, s12, s23, s69, new09).


def _opener_http_error(code, calls: list):
    def opener(request, timeout=None):
        calls.append((request, timeout))
        raise urllib.error.HTTPError(
            request.full_url, code, "error", None, None
        )

    return opener


def test_client_http_502_retries_then_service_error():
    """Real urllib raises HTTPError for a 502 (the Worker's
    provider_unavailable shape): three attempts, honest
    service_error detail -- never not_reachable."""
    calls: list = []
    sleeps: list = []
    client = ReviewCorrectClient(
        "https://worker.example",
        opener=_opener_http_error(502, calls),
        sleep=sleeps.append,
    )
    result = client.review(_frames(), 60.0, "", _paint_draft())
    assert result.status == "unavailable"
    assert result.detail == "service_error"
    assert result.attempts == 3
    assert len(calls) == 3
    assert sleeps == [2.0, 6.0]


@pytest.mark.parametrize("code", [408, 429])
def test_client_transient_http_errors_are_retried(code):
    calls: list = []
    client = ReviewCorrectClient(
        "https://worker.example",
        opener=_opener_http_error(code, calls),
        sleep=lambda seconds: None,
    )
    result = client.review(_frames(), 60.0, "", _paint_draft())
    assert result.status == "unavailable"
    assert result.detail == "service_error"
    assert result.attempts == 3


@pytest.mark.parametrize(
    "code,detail",
    [(401, "not_authorised"), (403, "not_authorised"),
     (404, "route_not_deployed"), (400, "rejected"),
     (413, "rejected")],
)
def test_client_decided_http_errors_are_not_retried(code, detail):
    """A decided 4xx through the real HTTPError path: one
    attempt, its honest detail."""
    calls: list = []
    client = ReviewCorrectClient(
        "https://worker.example",
        opener=_opener_http_error(code, calls),
        sleep=lambda seconds: None,
    )
    result = client.review(_frames(), 60.0, "", _paint_draft())
    assert result.status == "unavailable"
    assert result.detail == detail
    assert result.attempts == 1
    assert len(calls) == 1


def test_client_dropped_connection_is_retried():
    """An IncompleteRead (connection cut mid-response during
    the Worker's long provider wait) is retried, then the
    honest not_reachable after the budget."""
    import http.client

    calls: list = []

    def opener(request, timeout=None):
        calls.append(request)
        raise http.client.IncompleteRead(b"")

    client = ReviewCorrectClient(
        "https://worker.example",
        opener=opener,
        sleep=lambda seconds: None,
    )
    result = client.review(_frames(), 60.0, "", _paint_draft())
    assert result.status == "unavailable"
    assert result.detail == "not_reachable"
    assert result.attempts == 3
    assert len(calls) == 3


def _candle_draft() -> dict:
    """s54 shape: candle making whose draft already carries a
    camera tripod (analyse-video bleed) on the counter."""
    draft = _paint_draft()
    draft["practical_title"] = "Making candles"
    draft["apparatus"] = [
        {"name": "glass jars", "quantity": 8, "notes": ""},
        {"name": "candle wicks", "quantity": 8, "notes": ""},
        {"name": "camera tripod", "quantity": 1, "notes": ""},
    ]
    draft["procedure_steps"] = [
        {"title": "Place wicks in jars",
         "detail": "Place one wick upright in each glass jar",
         "action": "translate", "effect": "jars contain upright wicks"},
    ]
    draft["sequence"] = "Place a wick in each glass jar and secure it."
    return draft


def test_camera_tripod_correction_is_dropped_and_removed():
    """s54: filming equipment is not practical apparatus.
    The correction is dropped and the entry removed, so
    bleed the draft already carries does not survive on the
    loop's affirmation."""
    outcome = validate_and_apply(
        _worker_reply(
            _candle_draft(),
            [{"kind": "correct_apparatus", "name": "camera tripod",
              "quantity": 1}],
        ),
        _candle_draft(),
        60.0,
        "Secure your wick to your jar, then measure and melt your wax.",
    )
    assert outcome.applied == []
    assert len(outcome.dropped) == 1
    assert "filming equipment" in outcome.dropped[0]["reason"]
    names = [a["name"] for a in outcome.corrected["apparatus"]]
    assert "camera tripod" not in names
    assert "glass jars" in names


def test_new_camera_apparatus_is_dropped_without_draft_entry():
    """A NEW camera/tripod addition is dropped the same way,
    frame citation or not."""
    outcome = validate_and_apply(
        _worker_reply(
            _candle_draft(),
            [{"kind": "correct_apparatus", "name": "tripod",
              "quantity": 1}],
        ),
        _candle_draft(),
        60.0,
        "",
    )
    assert outcome.applied == []
    assert "filming equipment" in outcome.dropped[0]["reason"]


def test_filming_task_may_carry_a_tripod():
    """When the task itself is filming, the tripod is the
    apparatus and the correction lands."""
    draft = _candle_draft()
    draft["practical_title"] = "Filming a candle tutorial"
    draft["procedure_steps"] = [
        {"title": "Film the wick placement",
         "detail": "Film the wick being placed in the jar",
         "action": "translate", "effect": ""},
    ]
    draft["apparatus"] = [
        {"name": "glass jars", "quantity": 8, "notes": ""},
    ]
    outcome = validate_and_apply(
        _worker_reply(
            draft,
            [{"kind": "correct_apparatus", "name": "camera tripod",
              "quantity": 1}],
        ),
        draft,
        60.0,
        "",
    )
    assert len(outcome.applied) == 1
    names = [a["name"] for a in outcome.corrected["apparatus"]]
    assert "camera tripod" in names


def test_thermal_camera_is_measurement_apparatus_not_filming_gear():
    """A thermal camera measures; the filming-gear rule must
    not drop measurement cameras."""
    draft = _candle_draft()
    draft["apparatus"] = [
        {"name": "glass jars", "quantity": 8, "notes": ""},
    ]
    outcome = validate_and_apply(
        _worker_reply(
            draft,
            [{"kind": "correct_apparatus", "name": "thermal camera",
              "quantity": 1}],
        ),
        draft,
        60.0,
        "",
    )
    assert len(outcome.applied) == 1


def test_apparatus_named_only_in_draft_listing_is_not_evidence():
    """The circular check is gone: a new apparatus whose
    only 'evidence' is a generic word shared with the
    draft's own listing, with no transcript head word and
    no frame citation, is dropped."""
    draft = _hooke_draft()
    reply = _worker_reply(
        draft,
        [{"kind": "correct_apparatus", "name": "spring scale",
          "quantity": 1}],
        reasons={0: "transcript: 'hang the mass and read it'"},
    )
    outcome = validate_and_apply(reply, draft, 60.0, "hang the mass")
    # "spring" is the head word and IS in the transcript
    # route only when the transcript states it; here the
    # transcript does not, and no frame is cited.
    assert outcome.applied == []
    assert "no evidence" in outcome.dropped[0]["reason"]


def test_apparatus_head_word_mishearing_still_lands():
    """s12: the transcript hears "NICROM" for nichrome. The
    head-word fuzzy match keeps the genuine rename."""
    draft = _hooke_draft()
    draft["apparatus"] = [
        {"name": "wire loop on cork holder", "quantity": 1, "notes": ""},
    ]
    reply = _worker_reply(
        draft,
        [{"kind": "correct_apparatus",
          "name": "nichrome wire loop on cork holder", "quantity": 1}],
        reasons={0: "transcript: 'dip the NICROM loop into powder'"},
    )
    outcome = validate_and_apply(
        reply, draft, 60.0,
        "I'll then dip the NICROM loop into powder and hopefully "
        "some of the powder should stick",
    )
    assert len(outcome.applied) == 1


def _plank_draft() -> dict:
    """s61 shape: one correct effect, three steps without."""
    draft = _paint_draft()
    draft["practical_title"] = "Plank hold"
    draft["apparatus"] = []
    draft["materials"] = []
    draft["procedure_steps"] = [
        {"title": "Move into high plank",
         "detail": "Move from kneeling to straight-body plank",
         "action": "translate", "effect": "body is straight in plank"},
        {"title": "Hold plank",
         "detail": "Hold straight plank position",
         "action": "hold", "effect": ""},
    ]
    draft["sequence"] = "Person moves from kneeling to high plank."
    return draft


def test_effect_removal_without_contradiction_is_dropped():
    """s61: a bare frame citation proposes, it does not
    contradict. Removing the only correct effect with no
    replacement and no contradiction evidence is dropped;
    the effect stands."""
    draft = _plank_draft()
    reply = _worker_reply(
        draft,
        [{"kind": "correct_effect", "step_index": 0, "effect": None}],
        reasons={0: "frame t=12s: person in plank position"},
    )
    outcome = validate_and_apply(reply, draft, 60.0, "")
    assert outcome.applied == []
    assert "cites no evidence" in outcome.dropped[0]["reason"]
    assert (
        outcome.corrected["procedure_steps"][0]["effect"]
        == "body is straight in plank"
    )


def test_effect_removal_with_contradiction_is_applied():
    """A removal that states the draft outcome never happens,
    citing the frame that contradicts it, lands."""
    draft = _plank_draft()
    reply = _worker_reply(
        draft,
        [{"kind": "correct_effect", "step_index": 0, "effect": None}],
        reasons={0: "frame t=12s: the body is not straight -- "
                    "the draft effect does not occur"},
    )
    outcome = validate_and_apply(reply, draft, 60.0, "")
    assert len(outcome.applied) == 1
    assert "effect" not in outcome.corrected["procedure_steps"][0]


def test_effect_removal_superseded_by_replacement_is_dropped():
    """When the same reply replaces the effect with a
    validated corrected one, the removal is superseded --
    applying it would delete the replacement."""
    draft = _plank_draft()
    reply = _worker_reply(
        draft,
        [
            {"kind": "correct_effect", "step_index": 0,
             "effect": "body is straight and supported on hands"},
            {"kind": "correct_effect", "step_index": 0,
             "effect": None},
        ],
        reasons={
            0: "frame t=12s: body straight, supported on hands",
            1: "frame t=12s: the draft effect does not occur",
        },
    )
    outcome = validate_and_apply(reply, draft, 60.0, "")
    assert len(outcome.applied) == 1
    assert len(outcome.dropped) == 1
    assert "superseded" in outcome.dropped[0]["reason"]
    assert (
        outcome.corrected["procedure_steps"][0]["effect"]
        == "body is straight and supported on hands"
    )


def test_step_removal_without_contradiction_is_dropped():
    draft = _plank_draft()
    corrected = copy.deepcopy(draft)
    reply = {
        **corrected,
        "blueprint": {"title": "Plank hold", "sections": []},
        "changes": [
            {"field": "procedure_steps", "before": "Hold plank",
             "after": None,
             "reason": "frame t=20s: person holding plank",
             "confidence": 0.9},
        ],
        "meta": copy.deepcopy(_WORKER_META),
    }
    outcome = validate_and_apply(reply, draft, 60.0, "")
    assert outcome.applied == []
    assert "cites no evidence" in outcome.dropped[0]["reason"]
    assert len(outcome.corrected["procedure_steps"]) == 2


def _drill_draft() -> dict:
    """s62 shape: a basketball drill measuring nothing."""
    draft = _paint_draft()
    draft["practical_title"] = "Ball pick ups"
    draft["apparatus"] = [
        {"name": "basketball", "quantity": 1, "notes": ""},
        {"name": "basketball hoop", "quantity": 1, "notes": ""},
    ]
    draft["materials"] = []
    draft["procedure_steps"] = [
        {"title": "Pick up ball with right-hand dribble",
         "detail": "Bounce ball hard and bring it into shooting pocket",
         "action": "grasp", "effect": "ball is controlled"},
        {"title": "Shoot jump shot",
         "detail": "Raise ball overhead and release toward hoop",
         "action": "release", "effect": ""},
    ]
    draft["sequence"] = "Person dribbles into a jump shot."
    draft["measured_quantities"] = []
    return draft


_DRILL_TRANSCRIPT = (
    "And make sure after I smash it, bring to my shooting pocket "
    "the shooting form and mechanics. Once you shot a few reps "
    "then let's switch over to the other side."
)


def test_unsupported_distance_reading_is_dropped():
    """s62: "10 ft" stated nowhere -- no number in the
    transcript, and the draft measures no distance. A bare
    frame citation cannot invent the quantity."""
    outcome = validate_and_apply(
        _worker_reply(
            _drill_draft(),
            [{"kind": "add_reading", "label": "shooting distance",
              "value": 10.0, "unit": "ft", "source": "seen"}],
        ),
        _drill_draft(),
        60.0,
        _DRILL_TRANSCRIPT,
    )
    assert outcome.applied == []
    assert "stated nowhere" in outcome.dropped[0]["reason"]
    assert outcome.corrected["readings"] == []


def test_invented_measured_quantity_is_dropped():
    """s62: a new measured quantity whose name is evidenced
    nowhere in the transcript or task wording is dropped."""
    outcome = validate_and_apply(
        _worker_reply(
            _drill_draft(),
            [{"kind": "correct_measured_quantity",
              "name": "shooting distance", "unit": "ft",
              "role": "target"}],
        ),
        _drill_draft(),
        60.0,
        _DRILL_TRANSCRIPT,
    )
    assert outcome.applied == []
    assert "no evidence" in outcome.dropped[0]["reason"]


def test_transcript_word_numbers_support_readings():
    """s23: "a hundred degree Celsius" and "a minimum of
    three minutes" support 100 and 3 -- word numbers count."""
    draft = _paint_draft()
    draft["practical_title"] = "Making tea"
    transcript = (
        "It should reach a hundred degree Celsius for the tea "
        "to brew properly. You must give it a minimum of "
        "three minutes."
    )
    outcome = validate_and_apply(
        _worker_reply(
            draft,
            [
                {"kind": "add_reading", "label": "water temperature",
                 "value": 100.0, "unit": "degree Celsius",
                 "source": "heard"},
                {"kind": "add_reading", "label": "brew time minimum",
                 "value": 3.0, "unit": "minutes", "source": "heard"},
            ],
            reasons={
                0: "transcript: 'a hundred degree Celsius'",
                1: "transcript: 'a minimum of three minutes'",
            },
        ),
        draft,
        60.0,
        transcript,
    )
    assert len(outcome.applied) == 2
    assert outcome.dropped == []


def test_seen_reading_for_measured_quantity_lands_on_frame_citation():
    """A seen value for a quantity the draft already
    measures, citing the frame that shows it, lands --
    the frame evidences the value, not the quantity."""
    outcome = validate_and_apply(
        _worker_reply(
            _hooke_draft(),
            [{"kind": "add_reading", "label": "Extension at 2.0 N",
              "value": 6.0, "unit": "cm", "source": "seen"}],
        ),
        _hooke_draft(),
        60.0,
        "",
    )
    assert len(outcome.applied) == 1


def test_seen_reading_without_frame_citation_is_dropped():
    """The same seen value citing only the transcript (which
    states no number) is stated nowhere and drops."""
    outcome = validate_and_apply(
        _worker_reply(
            _hooke_draft(),
            [{"kind": "add_reading", "label": "Extension at 2.0 N",
              "value": 6.0, "unit": "cm", "source": "seen"}],
            reasons={0: "transcript: 'read the extension'"},
        ),
        _hooke_draft(),
        60.0,
        "read the extension",
    )
    assert outcome.applied == []
    assert "stated nowhere" in outcome.dropped[0]["reason"]


def test_genuine_wins_still_land():
    """The live wins, replayed in miniature: s35 effects,
    s69 effect, new09 frame-visible apparatus."""
    # s35: both effects rewritten correct.
    draft = _paint_draft()
    draft["procedure_steps"][0]["effect"] = "the wall turns blue"
    draft["procedure_steps"][1]["effect"] = "the wall turns blue"
    outcome = validate_and_apply(
        _worker_reply(
            draft,
            [
                {"kind": "correct_effect", "step_index": 0,
                 "effect": "roller sleeve coated in blue paint"},
                {"kind": "correct_effect", "step_index": 1,
                 "effect": "unpainted wall area becomes covered "
                           "in blue paint"},
            ],
        ),
        draft,
        60.0,
        _PAINT_TRANSCRIPT,
    )
    assert len(outcome.applied) == 2
    # new09: spring + slotted mass, frame-visible, transcript
    # states neither -- the frame route carries them.
    draft = _hooke_draft()
    draft["apparatus"] = [
        {"name": "retort stand", "quantity": 1, "notes": ""},
        {"name": "clamp", "quantity": 1, "notes": ""},
    ]
    outcome = validate_and_apply(
        _worker_reply(
            draft,
            [
                {"kind": "correct_apparatus", "name": "helical spring",
                 "quantity": 1},
                {"kind": "correct_apparatus", "name": "slotted mass",
                 "quantity": 1},
            ],
        ),
        draft,
        60.0,
        "1, 2, 3, 4, 5, 6, 7, 8, 9, 10",
    )
    assert len(outcome.applied) == 2
    names = [a["name"] for a in outcome.corrected["apparatus"]]
    assert "helical spring" in names and "slotted mass" in names
