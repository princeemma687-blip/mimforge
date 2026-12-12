"""Every video gets an answer (Prince, 2026-12-12).

The no-fail rule: every video returns a structured answer -- a
blueprint with its gaps listed, or a specific cannot-identify
statement naming what is missing. There is no fail verdict.
What the evidence cannot identify is fitted in only with the
teacher's permission first: suggested fits are offered, enter
the blueprint only when approved, and render labelled
"FITTED — TEACHER APPROVED", never as recovered.

These tests sweep every exit path of the from-video flow
(provider exhausted, degenerate transcript, unreadable frames,
builder-refusal inputs, task-free video, internal builder
failure) and assert an answer is always produced, then pin
the fit permission flow, the recovered-vs-fitted labelling,
the cannot-identify section, and the s12 two-flame-test
completeness regression against the saved s12 record.

Mocked throughout: zero live calls.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from mimforge.assisted_analysis import attach_transcript_recovery
from mimforge.generated_practical import build_generated_practical
from mimforge.video_answer import (
    answer_for_video,
    build_recovered_analysis,
    completeness_check,
    transcript_step_clauses,
    validate_fit_proposals,
)

_SAVED = (
    Path.home()
    / "workspace/goals/hackathon-and-competition-planning"
    / "hidden_files/muse-correction-loop/live-rerun/records"
)
_SWEEP = (
    Path.home()
    / "workspace/goals/hackathon-and-competition-planning"
    / "hidden_files/sweep-100"
)

_S75_TRANSCRIPT = (
    "And place the stopper ensuring no bubbles are trapped "
    "inside. Now remove the stopper and add 10 drops of DO1 "
    "reagent followed by 10 drops of DO2 reagent. Place "
    "stopper back again and mix well. Allow it to stand for "
    "20 minutes. After the desired time, there will be a "
    "precipitate at the bottom. Now add 10-12 drops of DO3 "
    "reagent."
)
_S32_TRANSCRIPT = "1 tbc " * 8
_S06_TRANSCRIPT = (
    "So, 1 varnier scale division is equal to 49 by 50 main "
    "scale divisions. Since the least count is defined as "
    "difference between one main scale division and one "
    "varnier scale division, least count is equal to 1 main "
    "scale division minus 1 varnier scale division. Now, let "
    "me take you through the step-best procedure to perform "
    "experiment first and foremost we need to find the height "
    "of the capillary rise in the capillary tube. To do so, "
    "take"
)
_S07_TRANSCRIPT = (
    "that can the actual transfer of energy from the metal "
    "into our coffee cup calorimeter be up to you to make "
    "that determination but i'm going do some measure out "
    "precise amount of my metal get that mass again i "
    "started this where it was a tear scale so i had already "
    "tear it zeroed with the weigh boat next trial try add "
    "a little bit more use a little less"
)

_FORBIDDEN_WORDING = (
    re.compile(r"\bmuse\b", re.IGNORECASE),
    re.compile(r"\bclaude\b", re.IGNORECASE),
    re.compile(r"\bai\b", re.IGNORECASE),
)


def _assert_neutral(text):
    for pattern in _FORBIDDEN_WORDING:
        assert not pattern.search(text), (
            f"{pattern.pattern!r} in {text[:200]!r}"
        )


def _degraded_answer(transcript, worker_status, attempts=3, **kwargs):
    """The main-window degraded path: recovered analysis from
    whatever evidence stands, then the structured answer."""
    recovered, _discernible, _reasons = build_recovered_analysis(
        kwargs.pop("partial_analysis", None),
        transcript,
        readability_reasons=kwargs.pop("readability_reasons", ()),
    )
    recovered = attach_transcript_recovery(recovered, transcript)
    return answer_for_video(
        recovered,
        transcript_text=transcript,
        worker_status=worker_status,
        attempts=attempts,
        stations_exhausted=[
            {
                "station": "online analysis",
                "attempts": attempts,
                "detail": worker_status,
            }
        ],
        **kwargs,
    )


def _flame_analysis(**overrides):
    analysis = {
        "practical_title": "Flame tests",
        "subject": "Chemistry",
        "apparatus": [
            {"name": "Bunsen burner", "quantity": 1},
            {"name": "wire loop on cork holder", "quantity": 1},
            {"name": "glass beaker", "quantity": 1},
        ],
        "materials": [
            {"name": "lithium chloride powder"},
            {"name": "sodium chloride powder"},
        ],
        "procedure_steps": [
            {
                "title": "Prepare wire in liquid",
                "detail": (
                    "Place the wire loop end into the beaker "
                    "of clear liquid."
                ),
                "action": "translate",
            },
            {
                "title": "Collect sample on wire",
                "detail": (
                    "Dip the wire loop into the powder to "
                    "pick up a sample."
                ),
                "action": "grasp",
                "effect": "blue sample adheres to wire loop",
            },
            {
                "title": "Heat sample in Bunsen flame",
                "detail": (
                    "Hold the wire with the sample in the "
                    "edge of the Bunsen flame."
                ),
                "action": "heat",
                "effect": "flame turns crimson-red around sample",
            },
        ],
        "sequence": (
            "Prepare the wire, collect the sample, heat it "
            "in the flame and observe the colour."
        ),
        "confidence": {"apparatus": 0.9, "overall": 0.86},
    }
    analysis.update(overrides)
    return analysis


_S12_TRANSCRIPT = (
    "seeing this crimson colour indicates lithium, all "
    "right I am getting a beautiful yellow colour here, "
    "now that yellow"
)

_SECOND_TEST_FIT = {
    "kind": "test",
    "target": "second flame test",
    "item": {
        "title": "Heat further sample in Bunsen flame",
        "detail": (
            "Hold the wire loop in the Bunsen flame for "
            "the second sample."
        ),
        "effect": "flame turns yellow",
    },
    "rationale": (
        "A second flame test is plausible for this task; "
        "it was not observed in the frames"
    ),
    "confidence": 0.6,
}


def _validated(raw_fits, draft):
    valid, dropped = validate_fit_proposals(raw_fits, draft=draft)
    assert not dropped, dropped
    return valid


# ------------------------------------------------- exit-path sweep


def test_exit_path_sweep_always_answers():
    """Every exit path of the from-video flow produces a
    structured answer: blueprint-with-gaps where a task is
    discernible, otherwise a specific cannot-identify
    statement. FAIL (no answer at all) must be 0."""
    answers = {}

    # Provider exhausted (unavailable) with a discernible task:
    # s75-style transcript still builds a blueprint.
    answers["s75_exhausted"] = _degraded_answer(
        _S75_TRANSCRIPT, "unavailable"
    )
    # Provider exhausted (invalid_response, s07-style
    # commentary transcript): no usable steps, specific
    # cannot-identify.
    answers["s07_invalid"] = _degraded_answer(
        _S07_TRANSCRIPT, "invalid_response"
    )
    # Degenerate transcript (s32): cannot-identify.
    answers["s32_degenerate"] = _degraded_answer(
        _S32_TRANSCRIPT, "unavailable"
    )
    # Unreadable frames, truncated intro (s06): cannot-identify.
    answers["s06_unreadable"] = _degraded_answer(
        _S06_TRANSCRIPT,
        "unreadable",
        attempts=1,
        readability_reasons=(
            "frames are blurred for most of video",
            "no hands manipulating apparatus shown",
            "no procedure can be discerned",
        ),
    )
    # Offline with no transcript at all.
    answers["offline_empty"] = _degraded_answer("", "unavailable")
    # Not set up.
    answers["not_set_up"] = _degraded_answer("", "not_set_up", attempts=0)
    # Builder-refusal inputs of every shape.
    answers["none_analysis"] = answer_for_video(None)
    answers["empty_analysis"] = answer_for_video({})
    answers["unavailable_analysis"] = answer_for_video(
        {"status": "unavailable"}
    )
    answers["readable_false"] = answer_for_video(
        _flame_analysis(
            readability={
                "readable": False,
                "reasons": ["the bench is out of frame"],
            }
        )
    )
    answers["thin_analysis"] = answer_for_video(
        {
            "apparatus": [{"name": "beaker", "quantity": 1}],
            "sequence": "Pour the water.",
            "confidence": {"overall": 0.9},
        }
    )
    answers["task_free"] = answer_for_video(
        {}, transcript_text="hello and welcome back everyone"
    )

    fails = 0
    for name, answer in answers.items():
        if not (
            answer.answered
            and answer.status in ("blueprint", "cannot_identify")
            and answer.plain()
        ):
            fails += 1
        assert answer.answered, name
        assert answer.status in (
            "blueprint",
            "cannot_identify",
        ), name
        assert answer.plain().startswith("ANSWERED"), name
        assert answer.cannot_identify, name
        for item in answer.cannot_identify:
            assert "not identified" in item, (name, item)
        _assert_neutral(answer.plain())
    assert fails == 0

    assert answers["s75_exhausted"].status == "blueprint"
    assert any(
        "online analysis" in item
        for item in answers["s75_exhausted"].cannot_identify
    )
    for name in (
        "s07_invalid",
        "s32_degenerate",
        "s06_unreadable",
        "offline_empty",
        "not_set_up",
        "none_analysis",
        "empty_analysis",
        "unavailable_analysis",
        "readable_false",
        "thin_analysis",
        "task_free",
    ):
        assert answers[name].status == "cannot_identify", name
        assert "CANNOT IDENTIFY" in answers[name].plain(), name
    # The unreadable answer names the frames specifically.
    assert any(
        "frames" in item
        for item in answers["s06_unreadable"].cannot_identify
    )
    # The exhausted answers name the attempts.
    assert any(
        "3 attempts" in item
        for item in answers["s07_invalid"].cannot_identify
    )
    # No fits are invented for a task that is not there.
    assert answers["s06_unreadable"].fit_proposals == ()
    assert answers["task_free"].fit_proposals == ()


def test_internal_builder_failure_still_answers(monkeypatch):
    """An unexpected builder exception is caught and answered
    with the specific cannot-identify statement -- never an
    error surface."""
    import mimforge.generated_practical as generated

    def _boom(*args, **kwargs):
        raise RuntimeError("synthetic builder failure")

    monkeypatch.setattr(generated, "build_generated_practical", _boom)
    answer = answer_for_video(
        _flame_analysis(), transcript_text=_S12_TRANSCRIPT
    )
    assert answer.answered
    assert answer.status == "cannot_identify"
    assert any(
        "could not be assembled" in item
        for item in answer.cannot_identify
    )


def test_transcript_clauses_reject_definitions_and_commentary():
    """Definitional and commentary narration never becomes a
    step; real instructions do."""
    assert transcript_step_clauses(_S06_TRANSCRIPT) == []
    assert transcript_step_clauses(_S07_TRANSCRIPT) == []
    assert transcript_step_clauses(_S32_TRANSCRIPT) == []
    clauses = transcript_step_clauses(_S75_TRANSCRIPT)
    titles = [clause["title"] for clause in clauses]
    assert any("stopper" in title for title in titles)
    assert any("DO1" in clause["evidence_span"] for clause in clauses)
    assert any("stand for 20 minutes" in title for title in titles)


# ------------------------------------------------- cannot-identify section


def _render_blueprint(template_data):
    """One blueprint document through the real builder (the
    proof generator's path, as in test_blueprint)."""
    import proof_blueprints as proofgen

    from mimforge import blueprint, risk
    from mimforge.blueprint3d import includes_suspended_load
    from mimforge.delivery import (
        build_assessment,
        fingerprint_design,
        generate_checked_code,
    )
    from mimforge.design import GantryParameters
    from mimforge.manifest import manifest_from_design
    from mimforge.templates import load_template_data

    params = GantryParameters(
        span_mm=800.0,
        height_mm=1300.0,
        section_mm=50.0,
        base_depth_mm=360.0,
        foot_height_mm=24.0,
        carriage_width_mm=140.0,
        carriage_height_mm=70.0,
        spool_radius_mm=30.0,
        spool_length_mm=80.0,
        carriage_x_mm=120.0,
        suspension_range_mm=(600.0, 1100.0),
    )
    assessment = build_assessment(load_template_data("pendulum"))
    assessment.design_fingerprint = fingerprint_design(params)
    risk.sign(assessment, "Ada Teacher")
    manifest = manifest_from_design(
        params,
        template_data=template_data,
        include_suspended_load=includes_suspended_load(template_data),
    )
    return blueprint.build_blueprint_html(
        project_title="Practical Bench",
        template_data=template_data,
        params=params,
        tier_boms=proofgen._tier_boms(params, template_data, None),
        assessment=assessment,
        code=generate_checked_code(
            template_data,
            params,
            include_suspended_load=includes_suspended_load(
                template_data
            ),
        ),
        manifest=manifest,
        task_plans=[],
        verification={
            "title": "Worked-example fit",
            "summary": ["The template's worked table was fitted."],
            "fitted": [],
            "verdict": "PASS",
        },
    )


def test_cannot_identify_section_renders_in_blueprint():
    result = build_generated_practical(
        _flame_analysis(), transcript_text=_S12_TRANSCRIPT
    )
    assert result.status == "ok"
    assert result.cannot_identify
    for item in result.cannot_identify:
        assert "not identified — teacher to confirm" in item
    metadata = result.template_data["generated_practical"]
    assert metadata["cannot_identify"] == list(result.cannot_identify)
    identified = metadata["identified"]
    assert "Bunsen burner" in identified["apparatus"]
    assert identified["steps"]

    document = _render_blueprint(result.template_data)
    assert "WHAT WAS IDENTIFIED AND FITTED" in document
    assert "WHAT COULD NOT BE IDENTIFIED" in document
    assert "not identified — teacher to confirm" in document
    assert "Bunsen burner" in document
    assert "Recovered" in document
    # Neutral wording is judged on the visible text: scripts
    # and styles are not wording a teacher reads.
    text = re.sub(
        r"<script.*?</script>", " ", document, flags=re.DOTALL
    )
    text = re.sub(
        r"<style.*?</style>", " ", text, flags=re.DOTALL
    )
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    text = re.sub(r"<[^>]+>", " ", text)
    _assert_neutral(text)


def test_degraded_blueprint_carries_cannot_identify_section():
    answer = _degraded_answer(_S75_TRANSCRIPT, "unavailable")
    assert answer.status == "blueprint"
    result = answer.generated_result
    assert any(
        "online analysis" in item for item in result.cannot_identify
    )
    document = _render_blueprint(result.template_data)
    assert "WHAT COULD NOT BE IDENTIFIED" in document
    assert "online analysis" in document


# ------------------------------------------------- s12 completeness


def _s12_saved():
    record_path = _SAVED / "s12.json"
    if not record_path.exists():
        pytest.skip("saved s12 record not present")
    record = json.loads(record_path.read_text())
    transcript_path = next(
        iter(_SWEEP.glob("**/s12/transcript.json")), None
    )
    transcript = ""
    if transcript_path is not None:
        payload = json.loads(transcript_path.read_text())
        transcript = (
            payload.get("text")
            or payload.get("transcript")
            or payload.get("full_text")
            or ""
        )
    return record, transcript


def test_s12_two_flame_tests_both_accounted():
    """The saved s12 record: the draft kept one flame test,
    the dropped procedure_steps[5] correction carried the
    second. Completeness must account both -- recovered from
    the transcript/corrected-blueprint evidence, never
    silently missing."""
    record, transcript = _s12_saved()
    correction = record["correction"]
    corrected = correction["corrected_analysis"]
    steps = corrected["procedure_steps"]
    assert len(steps) == 5

    check = completeness_check(
        steps=steps,
        transcript_text=transcript,
        sequence=corrected.get("sequence") or "",
        corrected_blueprint=correction.get("corrected_blueprint"),
        dropped_changes=correction.get("dropped"),
        apparatus_names=[
            item.get("name") or ""
            for item in corrected.get("apparatus") or []
        ],
    )
    assert check["signalled"] >= 2
    assert check["accounted"] == 1
    assert check["recovered_steps"], check
    recovered = check["recovered_steps"][0]
    assert "yellow" in (
        recovered["title"] + recovered["effect"]
    ).lower()

    result = build_generated_practical(
        corrected,
        transcript_text=transcript,
        correction={
            "corrected_blueprint": correction.get(
                "corrected_blueprint"
            ),
            "dropped_changes": correction.get("dropped"),
        },
    )
    assert result.status == "ok"
    assert result.completeness["signalled"] >= 2
    step_titles = list(
        result.template_data["generated_practical"]["identified"][
            "steps"
        ]
    )
    assert any("yellow" in title.lower() for title in step_titles)
    assert not any(
        "second flame test" in item
        for item in result.cannot_identify
    )


def test_s12_missing_test_listed_when_no_evidence_recovers_it():
    """Without the yellow outcome in the evidence, the second
    flame test is listed in cannot-identify -- and a pending
    test fit names the suggested fit awaiting approval."""
    analysis = _flame_analysis()
    transcript = "seeing this crimson colour indicates lithium"
    fits = _validated([_SECOND_TEST_FIT], analysis)

    result = build_generated_practical(
        analysis, transcript_text=transcript, fit_proposals=fits
    )
    assert result.status == "ok"
    assert any(
        "second flame test" in item
        and "suggested fit awaits teacher approval" in item
        for item in result.cannot_identify
    )
    titles = result.template_data["generated_practical"][
        "identified"
    ]["steps"]
    assert not any("further sample" in t.lower() for t in titles)


# ------------------------------------------------- fit permission flow


def test_fit_permission_gate_approve_and_decline():
    analysis = _flame_analysis()
    transcript = "seeing this crimson colour indicates lithium"
    fits = _validated([_SECOND_TEST_FIT], analysis)
    fit_id = fits[0]["id"]

    pending = build_generated_practical(
        analysis, transcript_text=transcript, fit_proposals=fits
    )
    pending_metadata = pending.template_data["generated_practical"]
    assert pending_metadata["fit_counts"]["fitted_approved"] == 0
    assert pending_metadata["fitted_items"] == []

    approved = build_generated_practical(
        analysis,
        transcript_text=transcript,
        fit_proposals=fits,
        approved_fit_ids=[fit_id],
    )
    metadata = approved.template_data["generated_practical"]
    assert metadata["fit_counts"]["fitted_approved"] == 1
    assert metadata["fitted_items"][0]["status"] == "approved"
    # The fitted step is never counted as recovered.
    assert not any(
        "further sample" in title.lower()
        for title in metadata["identified"]["steps"]
    )
    assert "fitted (teacher approved) 1" in (
        approved.alignment_record["overall"]
    )
    # The fitted effect's cause-effect source is fitted, never
    # recovered.
    per_step = metadata["cause_effect"]["per_step"]
    fitted_rows = [
        row for row in per_step if row["source"] == "fitted"
    ]
    assert len(fitted_rows) == 1
    assert "yellow" in fitted_rows[0]["effect"]
    assert fitted_rows[0]["evidence"] == "fitted — teacher approved"
    assert metadata["cause_effect"]["coverage"]["fitted"] == 1
    assert not any(
        "second flame test" in item
        for item in approved.cannot_identify
    )

    declined_fits = [dict(fits[0], status="declined")]
    declined = build_generated_practical(
        analysis,
        transcript_text=transcript,
        fit_proposals=declined_fits,
    )
    declined_metadata = declined.template_data["generated_practical"]
    assert declined_metadata["fit_counts"]["fitted_approved"] == 0
    assert declined_metadata["fitted_items"] == []
    assert any(
        "second flame test" in item
        and "declined" in item
        for item in declined.cannot_identify
    )
    assert not any(
        "further sample" in title.lower()
        for title in declined_metadata["identified"]["steps"]
    )


def test_approve_all_and_decline_all_fits():
    analysis = _flame_analysis()
    transcript = "seeing this crimson colour indicates lithium"
    raw = [
        _SECOND_TEST_FIT,
        {
            "kind": "hazard",
            "target": "hazard: open flame",
            "item": {"hazard": "open flame from Bunsen burner"},
            "rationale": "Bunsen burner in use; not recorded",
            "confidence": 0.8,
        },
        {
            "kind": "reading",
            "target": "flame temperature",
            "item": {
                "label": "flame temperature",
                "value": 1500,
                "unit": "deg C",
            },
            "rationale": "Suggested value; not measured",
            "confidence": 0.3,
        },
    ]
    fits = _validated(raw, analysis)
    assert len(fits) == 3

    approved = build_generated_practical(
        analysis,
        transcript_text=transcript,
        fit_proposals=fits,
        approved_fit_ids=[fit["id"] for fit in fits],
    )
    metadata = approved.template_data["generated_practical"]
    assert metadata["fit_counts"]["fitted_approved"] == 3
    assert len(metadata["fitted_items"]) == 3
    # The fitted reading is labelled fitted, never recovered.
    assert metadata["fitted_readings"][0]["source"] == (
        "fitted — teacher approved"
    )
    assert not any(
        "flame temperature" in str(reading)
        for reading in metadata["identified"]["readings"]
    )
    # The fitted hazard renders labelled fitted.
    assert metadata["fitted_hazards"][0]["hazard"] == (
        "open flame from Bunsen burner"
    )
    assert metadata["fitted_hazards"][0]["source"] == "fitted"

    declined = build_generated_practical(
        analysis,
        transcript_text=transcript,
        fit_proposals=[
            dict(fit, status="declined") for fit in fits
        ],
    )
    declined_metadata = declined.template_data["generated_practical"]
    assert declined_metadata["fit_counts"]["fitted_approved"] == 0
    assert declined_metadata["fitted_items"] == []
    assert declined_metadata["fitted_readings"] == []
    for target in (
        "second flame test",
        "hazard: open flame",
        "flame temperature",
    ):
        assert any(
            target in item for item in declined.cannot_identify
        ), target


def test_fitted_items_render_labelled_in_blueprint():
    analysis = _flame_analysis()
    transcript = "seeing this crimson colour indicates lithium"
    fits = _validated(
        [
            _SECOND_TEST_FIT,
            {
                "kind": "hazard",
                "target": "hazard: open flame",
                "item": {"hazard": "open flame from Bunsen burner"},
                "rationale": "Bunsen burner in use; not recorded",
                "confidence": 0.8,
            },
        ],
        analysis,
    )
    result = build_generated_practical(
        analysis,
        transcript_text=transcript,
        fit_proposals=fits,
        approved_fit_ids=[fit["id"] for fit in fits],
    )
    document = _render_blueprint(result.template_data)
    assert "FITTED — TEACHER APPROVED" in document
    assert "Heat further sample in Bunsen flame" in document
    assert "open flame from Bunsen burner" in document
    # Pending fits render as suggestions awaiting approval.
    pending = build_generated_practical(
        analysis, transcript_text=transcript, fit_proposals=fits
    )
    pending_document = _render_blueprint(pending.template_data)
    assert "SUGGESTED FITS — APPROVE TO INCLUDE" in pending_document
    assert "SUGGESTED FIT — APPROVE TO INCLUDE" in pending_document


# ------------------------------------------------- fit guards


def test_fit_guard_rejections():
    paint_draft = {
        "practical_title": "Sorting wooden blocks by size",
        "apparatus": [{"name": "sorting tray"}],
        "materials": [{"name": "wooden blocks"}],
        "procedure_steps": [
            {
                "title": "Sort the blocks",
                "detail": "Sort the wooden blocks by size.",
            }
        ],
    }
    raw = [
        {
            "kind": "apparatus",
            "target": "spring balance",
            "item": {"name": "spring balance"},
            "rationale": "fitted",
            "confidence": 0.5,
        },
        {
            "kind": "effect",
            "target": "liquid level",
            "item": {"effect": "liquid level rises"},
            "rationale": "fitted",
            "confidence": 0.5,
        },
        {
            "kind": "effect",
            "target": "meter effect",
            "item": {"effect": "meter readings change"},
            "rationale": "fitted",
            "confidence": 0.5,
        },
        {
            "kind": "reading",
            "target": "temperature",
            "item": {"label": "temperature", "value": 25, "unit": ""},
            "rationale": "fitted",
            "confidence": 0.5,
        },
        {
            "kind": "apparatus",
            "target": "tripod",
            "item": {"name": "camera tripod"},
            "rationale": "fitted",
            "confidence": 0.5,
        },
        {
            "kind": "reading",
            "target": "tool speed",
            "item": {
                "label": "tool speed",
                "value": 10,
                "unit": "mm/s",
                "max_speed": 999,
            },
            "rationale": "fitted",
            "confidence": 0.5,
        },
        {
            "kind": "hazard",
            "target": "mains",
            "item": {"hazard": "mains electricity"},
            "rationale": "fitted",
            "confidence": 0.5,
        },
    ]
    valid, dropped = validate_fit_proposals(raw, draft=paint_draft)
    assert valid == []
    assert len(dropped) == len(raw)
    reasons = " | ".join(entry["reason"] for entry in dropped)
    assert "spring" in reasons
    assert "liquid-level" in reasons
    assert "meter" in reasons
    assert "no unit" in reasons
    assert "filming" in reasons
    assert "cap" in reasons
    assert "no referent" in reasons

    # A meter fit for a circuit task passes the guard.
    circuit_draft = {
        "practical_title": "Measuring current in a circuit",
        "apparatus": [
            {"name": "battery pack"},
            {"name": "connecting leads"},
            {"name": "resistor"},
        ],
        "materials": [],
        "procedure_steps": [
            {
                "title": "Connect the circuit",
                "detail": "Connect the resistor in the circuit.",
            }
        ],
    }
    valid, dropped = validate_fit_proposals(
        [
            {
                "kind": "apparatus",
                "target": "current meter",
                "item": {"name": "ammeter"},
                "rationale": (
                    "The circuit measures current; the meter "
                    "was not identified"
                ),
                "confidence": 0.5,
            }
        ],
        draft=circuit_draft,
    )
    assert len(valid) == 1, dropped


def test_s73_suggested_counts_need_approval():
    """Visual counts the evidence could not identify are
    suggested counts needing approval; approved, they render
    as fitted readings and never join the recovered readings."""
    analysis = {
        "practical_title": "Counting daisies with a quadrat",
        "subject": "Biology",
        "apparatus": [
            {"name": "quadrat frame", "quantity": 1},
            {"name": "tape measure", "quantity": 1},
        ],
        "materials": [],
        "procedure_steps": [
            {
                "title": "Place the quadrat",
                "detail": (
                    "Place the quadrat frame on the grass "
                    "at the first position."
                ),
                "action": "translate",
            },
            {
                "title": "Count the daisies",
                "detail": (
                    "Count the daisies inside the quadrat "
                    "and record the count."
                ),
                "action": "read",
            },
            {
                "title": "Move the quadrat",
                "detail": (
                    "Move the quadrat to the next position "
                    "and count again."
                ),
                "action": "translate",
            },
        ],
        "readings": [
            {
                "label": "daisies in quadrat 1",
                "value": 6,
                "unit": "count",
                "source": "heard",
            }
        ],
        "sequence": (
            "Place the quadrat, count the daisies, move "
            "the quadrat and count again."
        ),
        "confidence": {"apparatus": 0.9, "overall": 0.85},
    }
    fits = _validated(
        [
            {
                "kind": "reading",
                "target": "visual count of daisies in quadrat 2",
                "item": {
                    "label": "count of daisies in quadrat 2",
                    "value": 8,
                    "unit": "",
                },
                "rationale": (
                    "Suggested count; no legible count was "
                    "recorded for this quadrat"
                ),
                "confidence": 0.4,
            }
        ],
        analysis,
    )
    assert fits[0]["item"]["unit"] == "count"

    pending = build_generated_practical(
        analysis, fit_proposals=fits
    )
    pending_metadata = pending.template_data["generated_practical"]
    assert pending_metadata["fitted_readings"] == []
    assert any(
        "visual count of daisies in quadrat 2" in item
        for item in pending.cannot_identify
    )

    approved = build_generated_practical(
        analysis,
        fit_proposals=fits,
        approved_fit_ids=[fits[0]["id"]],
    )
    metadata = approved.template_data["generated_practical"]
    assert metadata["fitted_readings"][0]["name"] == (
        "count of daisies in quadrat 2"
    )
    assert metadata["fitted_readings"][0]["source"] == (
        "fitted — teacher approved"
    )
    recovered_labels = [
        str(reading) for reading in metadata["identified"]["readings"]
    ]
    assert not any(
        "quadrat 2" in label for label in recovered_labels
    )
    assert any("quadrat 1" in label for label in recovered_labels)


# ------------------------------------------------- retry budget (stations)


def test_analyse_full_retry_budget_then_degraded_answer():
    """s07-style exhaustion simulated by mocking provider
    failure: invalid_response twice, then ok on the third
    logical attempt; and three failures still answer from
    recovered evidence."""
    from mimforge.muse_stations import (
        AnalyseVideoResult,
        AnalysedApparatus,
        ProcedureStep,
        VideoAnalysis,
    )
    from mimforge.identification import (
        IdentificationEvidence,
        refine_with_worker,
    )

    def _ok_analysis():
        return AnalyseVideoResult(
            status="ok",
            analysis=VideoAnalysis(
                apparatus=(
                    AnalysedApparatus(name="flask"),
                    AnalysedApparatus(name="stopper"),
                ),
                procedure_steps=(
                    ProcedureStep(
                        title="Place the stopper",
                        detail="Place the stopper in the flask.",
                        action="translate",
                    ),
                    ProcedureStep(
                        title="Add the reagent",
                        detail="Add 10 drops of DO1 reagent.",
                        action="pour",
                    ),
                ),
                practical_title="Testing dissolved oxygen",
                confidence={"apparatus": 0.9, "overall": 0.85},
            ),
        )

    class _FlakyStations:
        def __init__(self, results):
            self.results = list(results)
            self.calls = 0

        def analyse_video(self, video_path=None, **kwargs):
            self.calls += 1
            return self.results.pop(0)

    evidence = IdentificationEvidence(
        transcript_text=_S75_TRANSCRIPT, motion="static"
    )
    flaky = _FlakyStations(
        [
            AnalyseVideoResult(status="invalid_response"),
            AnalyseVideoResult(status="invalid_response"),
            _ok_analysis(),
        ]
    )
    refined = refine_with_worker(
        evidence,
        video_path="demo.mp4",
        stations_service=flaky,
    )
    assert flaky.calls == 3
    assert refined.worker_status == "ok"
    assert refined.worker_attempts == 3

    dead = _FlakyStations(
        [AnalyseVideoResult(status="unavailable")] * 3
    )
    refined = refine_with_worker(
        evidence,
        video_path="demo.mp4",
        stations_service=dead,
    )
    assert dead.calls == 3
    assert refined.worker_status == "unavailable"
    assert refined.worker_attempts == 3
    # The exhausted station still answers from recovered
    # evidence: the s75 transcript builds a blueprint.
    answer = _degraded_answer(
        _S75_TRANSCRIPT,
        refined.worker_status,
        attempts=refined.worker_attempts,
    )
    assert answer.status == "blueprint"
    assert answer.answered


def test_nominal_presentation_steps_are_not_a_procedure():
    """s06 live regression (2026-12-12): nominal presentation
    steps ("Instrument shown...", "Presenter stands... no
    manipulation shown") must demote to presentation notes,
    leaving a specific cannot-identify answer, never a
    blueprint built on presentation."""
    from mimforge.generated_practical import _is_show_explain_only

    assert _is_show_explain_only(
        "Instrument shown on table with on-screen text "
        "explaining vernier constant"
    )
    assert _is_show_explain_only(
        "Presenter stands behind table with no manipulation shown"
    )
    assert not _is_show_explain_only(
        "Heat the wire in the Bunsen flame until it glows"
    )
    analysis = {
        "readability": {
            "readable": True,
            "reasons": [
                "no hands-on procedure performed in frames",
                "task name not discernible",
            ],
        },
        "procedure_steps": [
            {"title": "Instrument shown on table with on-screen "
                      "text explaining vernier constant"},
            {"title": "Presenter stands behind table with no "
                      "manipulation shown"},
        ],
        "apparatus": [{"name": "travelling microscope"}],
    }
    answer = answer_for_video(analysis, transcript_text="")
    assert answer.status == "cannot_identify"
    assert answer.answered
    assert answer.cannot_identify
