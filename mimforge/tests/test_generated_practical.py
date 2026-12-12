"""Generated practicals: the general path for an unknown practical.

A teacher adds ANY practical video; the analyse-video station
reports what it saw; ``build_generated_practical`` turns that report
into template data the existing machinery consumes. The rules under
test are the honesty rules: labelled built-from-this-video, no
fabricated readings / hazards / tracking / formula, teacher-confirm
verification, catalogue-only end effector, and a plain refusal when
the video cannot be read or is too thin to build from.

Payloads here are recorded-style: a density-like current station
payload (apparatus/materials/actions/sequence/quantities/confidence)
and an optics-like richer payload (title, procedure steps, measured
quantities, readings, variation axes). Neither is a library template
-- both are treated as unknown practicals, as a withheld-library
video would be.
"""

from __future__ import annotations

import json

from mimforge.assisted_analysis import ACTION_VOCABULARY
from mimforge.generated_practical import (
    GENERATED_LABEL,
    build_generated_practical,
)
from mimforge.variations import build_variations
from mimforge.muse_stations import END_EFFECTORS, PlatformDesign, VideoAnalysis
from mimforge.templates import template_from_data


def _density_payload(**overrides):
    payload = {
        "apparatus": [
            {"name": "retort stand with clamp", "quantity": 1,
             "notes": "heavy base"},
            {"name": "spring balance", "quantity": 1,
             "notes": "0-5 N"},
            {"name": "beaker", "quantity": 2, "notes": "1000 cm3"},
            # A repeated sighting of the same item: de-duplicated,
            # notes merged, quantity not doubled.
            {"name": "Beaker", "quantity": 1, "notes": "wide"},
            {"name": "solid", "quantity": 5, "notes": "with hanging loops"},
            {"name": "thread", "quantity": 1, "notes": "thin"},
        ],
        "materials": [
            {"name": "water", "notes": "enough to immerse the solid"},
            {"name": "liquid L", "notes": "labelled beaker"},
        ],
        "actions": [
            {"t_seconds": 4.0, "label": "grasp"},
            {"t_seconds": 18.0, "label": "translate"},
            {"t_seconds": 30.0, "label": "hold"},
            {"t_seconds": 34.0, "label": "read"},
            {"t_seconds": 52.0, "label": "translate"},
            {"t_seconds": 70.0, "label": "read"},
        ],
        "sequence": (
            "Clamp the spring balance from the retort stand over the "
            "beaker of water. Hang the solid from the spring balance "
            "by the thread and read its weight in air. Lower the "
            "solid into the water until it is fully immersed and "
            "read the spring balance again. Lift the solid out and "
            "lower it into liquid L and read the balance a third time."
        ),
        "quantities": {
            "weight in air": {"value": 2.6, "unit": "N"},
            "weight in water": {"value": 1.6, "unit": "N"},
        },
        "confidence": {
            "apparatus": 0.9, "materials": 0.85,
            "actions": 0.8, "overall": 0.86,
        },
    }
    payload.update(overrides)
    return payload


def _optics_payload(**overrides):
    payload = {
        "practical_title": "Refraction through a glass block",
        "subject": "Physics",
        "apparatus": [
            {"name": "glass block", "quantity": 1,
             "notes": "rectangular"},
            {"name": "optical pins", "quantity": 4, "notes": "P1 to P4"},
            {"name": "white paper", "quantity": 1},
            {"name": "protractor", "quantity": 1},
            {"name": "ruler", "quantity": 1},
        ],
        "materials": [],
        "procedure_steps": [
            {
                "title": "Trace the block",
                "narration": "Place the glass block on the white "
                             "paper and trace round it.",
                "action": "translate",
                "apparatus_refs": ["glass block", "white paper"],
            },
            {
                "title": "Place the incident pins",
                "narration": "Push two optical pins into the paper "
                             "along the incident line.",
                "action": "grasp",
                "apparatus_refs": ["optical pins"],
            },
            {
                "title": "Sight the emergent pins",
                "narration": "Sight through the glass block and "
                             "place two more optical pins in line "
                             "with the images.",
                "action": "read",
                "apparatus_refs": ["glass block", "optical pins"],
            },
            {
                "title": "Measure the angles",
                "narration": "Draw the ray lines with the ruler and "
                             "measure the angles with the protractor.",
                "action": "read",
                "apparatus_refs": ["ruler", "protractor"],
            },
        ],
        "measured_quantities": [
            {"name": "angle of incidence", "unit": "deg", "precision": 0},
            {"name": "angle of refraction", "unit": "deg", "precision": 0},
        ],
        "readings": [
            {"angle of incidence": 20, "angle of refraction": 13},
            {"angle of incidence": 40, "angle of refraction": 25},
            {"angle of incidence": 60, "angle of refraction": 35},
        ],
        "variation_axes": [
            {"name": "angle of incidence", "unit": "deg",
             "values": [20, 40, 60]},
        ],
        "confidence": {"overall": 0.92, "apparatus": 0.95},
    }
    payload.update(overrides)
    return payload


def _apparatus_by_name(template_data):
    return {
        item["name"]: item
        for item in template_data["practical"]["apparatus"]
    }


# ------------------------------------------------------------- density-like


def test_density_like_current_payload_builds():
    result = build_generated_practical(
        _density_payload(),
        source_name="density-demo.mp4",
        withheld_library_keys=("density",),
    )
    assert result.status == "ok", result.reasons
    data = result.template_data
    assert data is not None
    json.dumps(data)  # template data is plain JSON-shaped data

    # Generated identity and labelling.
    assert data["template_id"].startswith("generated-")
    assert data["practical"]["id"] == data["template_id"]
    assert data["template_id"] != "density"
    meta = data["generated_practical"]
    assert meta["built_from_video"] is True
    assert meta["label"] == GENERATED_LABEL
    assert meta["label"] == (
        "BUILT FROM THIS VIDEO — GENERATED PRACTICAL, "
        "TEACHER TO CONFIRM"
    )
    assert meta["source_name"] == "density-demo.mp4"
    assert meta["withheld_library_keys"] == ["density"]
    assert result.label == GENERATED_LABEL
    assert result.provenance in result.labels

    # Apparatus de-duplicated; materials are kept separate from
    # apparatus (water / liquid L are materials, never
    # apparatus), and recorded in the metadata.
    apparatus = _apparatus_by_name(data)
    assert apparatus["beaker"]["quantity"] == 2
    assert "1000 cm3" in apparatus["beaker"]["specification"]
    assert "wide" in apparatus["beaker"]["specification"]
    assert apparatus["spring balance"]["specification"] == "0-5 N"
    assert "water" not in apparatus
    assert "liquid L" not in apparatus
    assert {m["name"] for m in meta["materials"]} == {"water", "liquid L"}

    # No explicit title: a cautious generated title from the
    # ACTION (verb + object), never a word-salad join of
    # apparatus names; subject not invented.
    assert data["practical"]["title"].startswith("Generated practical")
    assert "Clamping spring balance" in data["practical"]["title"]
    assert "using" not in data["practical"]["title"]
    assert data["practical"]["subject"] == "Teacher to confirm"
    assert meta["title_source"] == "derived_from_action_in_video"

    # Steps from the sequence wording; primitives vocabulary-only;
    # every apparatus ref resolves.
    steps = data["steps"]
    assert len(steps) >= 4
    assert [s["order"] for s in steps] == list(range(1, len(steps) + 1))
    for step in steps:
        for primitive in step["motion_primitives"]:
            assert primitive["type"] in ACTION_VOCABULARY
        for ref in step["apparatus_refs"]:
            assert ref in apparatus
    assert any(
        "spring balance" in s["apparatus_refs"] for s in steps
    )

    # Quantities the station reported seeing become columns and one
    # recovered row -- and nothing beyond them.
    spec = data["observation_spec"]
    assert spec["verification_mode"] == "teacher_confirm"
    assert "worked_result" not in spec
    assert spec["derived_quantities"] == []
    assert spec["tolerance"] == {}
    columns = {c["label"]: c for c in spec["columns"]}
    assert columns["weight in air"]["unit"] == "N"
    assert spec["rows"] == [
        {"weight_in_air": 2.6, "weight_in_water": 1.6}
    ]
    recovered = {
        (r["name"], r["value"], r["unit"])
        for r in result.recovered_readings
    }
    assert recovered == {
        ("weight in air", 2.6, "N"),
        ("weight in water", 1.6, "N"),
    }

    # Machine: bench gantry, platform-default effector labelled as
    # a default (no design was supplied), generic panel and tiers.
    hint = data["machine_design_hint"]
    assert data["platform_id"] == "bench_gantry"
    assert hint["platform_id"] == "bench_gantry"
    assert hint["end_effector"] == "two_prong_gripper"
    assert hint["end_effector"] in END_EFFECTORS
    assert hint["end_effector_source"] == "platform_default_not_recovered"
    assert "platform default" in hint["description"]
    assert "stop" in hint["control_panel"]
    assert [t["tier"] for t in hint["bom_tiers"]] == [
        "prototype", "professional", "industrial",
    ]
    assert "modules" not in meta  # no design supplied

    # Variation axes are machine-only and labelled as such.
    assert result.variation_axes
    assert all(a["source"] == "machine_only" for a in result.variation_axes)
    assert all("MACHINE-ONLY" in a["label"] for a in result.variation_axes)

    # Honest unknowns: hazards, tracking, not-recovered list.
    hazard = data["practical"]["hazard_profile"]
    assert "unknown" in hazard["severity"]
    assert data["tracking"] == {}
    assert any("tracking" in item for item in result.not_recovered)
    assert any("worked result" in item for item in result.not_recovered)
    assert any("teacher" in p.lower() for p in data["precautions"])
    assert data["discrepancy_checks"]

    # The existing machinery accepts it, and rebuilding is identical.
    template = template_from_data(data)
    assert template.id == data["template_id"]
    assert template.practical.apparatus
    again = build_generated_practical(
        _density_payload(),
        source_name="density-demo.mp4",
        withheld_library_keys=("density",),
    )
    assert again.template_data == data


def test_no_quantities_means_no_fabricated_rows():
    payload = _density_payload()
    del payload["quantities"]
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    spec = result.template_data["observation_spec"]
    assert spec["columns"] == []
    assert spec["rows"] == []
    assert "worked_result" not in spec
    assert result.recovered_readings == ()
    assert any(
        "measured quantities" in item for item in result.not_recovered
    )
    template_from_data(result.template_data)


def test_measured_quantities_without_readings_have_empty_rows():
    payload = _optics_payload()
    del payload["readings"]
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    spec = result.template_data["observation_spec"]
    assert [c["label"] for c in spec["columns"]] == [
        "angle of incidence", "angle of refraction",
    ]
    assert spec["rows"] == []
    assert result.recovered_readings == ()
    assert any("readings" in item for item in result.not_recovered)


# -------------------------------------------------------------- optics-like


def test_optics_like_richer_payload_builds_with_design():
    design = PlatformDesign(
        modules=("upright_left", "upright_right", "top_beam",
                 "carriage", "controller", "emergency_stop"),
        end_effector="two_prong_gripper",
        dimensions_mm={"span_mm": 900},
        script_steps=(),
        notes=(),
        parameters={},
    )
    result = build_generated_practical(
        _optics_payload(), design=design, source_name="optics.mp4"
    )
    assert result.status == "ok", result.reasons
    data = result.template_data
    meta = data["generated_practical"]

    # Explicit title/subject used, still marked generated.
    assert data["practical"]["title"] == (
        "Generated practical: Refraction through a glass block"
    )
    assert data["practical"]["subject"] == "Physics"
    assert meta["title_source"] == "explicit_from_video_analysis"

    apparatus = _apparatus_by_name(data)
    assert apparatus["optical pins"]["quantity"] == 4
    assert apparatus["glass block"]["quantity"] == 1

    # Explicit steps preserved, refs resolving, primitives in vocab.
    assert [s["title"] for s in data["steps"]] == [
        "Trace the block",
        "Place the incident pins",
        "Sight the emergent pins",
        "Measure the angles",
    ]
    for step in data["steps"]:
        assert step["motion_primitives"][0]["type"] in ACTION_VOCABULARY
        for ref in step["apparatus_refs"]:
            assert ref in apparatus

    # Explicit readings preserved exactly -- no derived column, no
    # worked result, no invented fourth row.
    spec = data["observation_spec"]
    assert spec["verification_mode"] == "teacher_confirm"
    assert "worked_result" not in spec
    assert spec["rows"] == [
        {"angle_of_incidence": 20, "angle_of_refraction": 13},
        {"angle_of_incidence": 40, "angle_of_refraction": 25},
        {"angle_of_incidence": 60, "angle_of_refraction": 35},
    ]
    assert len(result.recovered_readings) == 6

    # Explicit variation axis kept and labelled teacher-confirm.
    assert len(result.variation_axes) == 1
    axis = result.variation_axes[0]
    assert axis["name"] == "angle of incidence"
    assert axis["source"] == "explicit_from_video_analysis"
    assert axis["values"] == [20, 40, 60]

    # Design effector/modules carried through, catalogue-validated.
    hint = data["machine_design_hint"]
    assert hint["end_effector"] == "two_prong_gripper"
    assert hint["end_effector_source"] == "design"
    assert result.end_effector_source == "design"
    assert meta["modules"] == list(design.modules)
    assert meta["dimensions_mm"] == {"span_mm": 900}

    template_from_data(data)


def test_scene_props_are_schematic_bench_boxes_without_library_parts():
    for payload in (_density_payload(), _optics_payload()):
        result = build_generated_practical(payload)
        assert result.status == "ok", result.reasons
        props = result.template_data["scene_props"]
        assert props
        apparatus_names = set(_apparatus_by_name(result.template_data))
        for prop in props:
            assert prop["at"] == "bench"
            assert prop["shape"] == "box"
            assert prop["name"] in apparatus_names
            lowered = prop["name"].lower()
            assert "pendulum" not in lowered
            assert "bob" not in lowered
            assert "spool" not in lowered
            assert "release gate" not in lowered
        assert (
            result.template_data["generated_practical"][
                "scene_props_are_schematic"
            ]
            is True
        )


def test_video_analysis_object_input():
    from mimforge.muse_stations import (
        AnalysedApparatus,
        AnalysedMaterial,
        TimedAction,
    )

    analysis = VideoAnalysis(
        apparatus=(
            AnalysedApparatus("beaker", 2, "1000 cm3"),
            AnalysedApparatus("spring balance", 1, "0-5 N"),
            AnalysedApparatus("solid", 1, ""),
        ),
        materials=(AnalysedMaterial("water", ""),),
        actions=(
            TimedAction(2.0, "grasp"),
            TimedAction(9.0, "translate"),
            TimedAction(15.0, "read"),
        ),
        sequence=(
            "Hang the solid from the spring balance. Lower the "
            "solid into the beaker of water. Read the spring balance."
        ),
        quantities={"weight in air": {"value": 2.6, "unit": "N"}},
        # All-zero confidence is the validator's "not reported"
        # spelling; it must not refuse an otherwise readable video.
        confidence={"apparatus": 0.0, "materials": 0.0,
                    "actions": 0.0, "overall": 0.0},
    )
    result = build_generated_practical(analysis)
    assert result.status == "ok", result.reasons
    assert result.template_data["observation_spec"]["rows"] == [
        {"weight_in_air": 2.6}
    ]
    template_from_data(result.template_data)


def test_readings_entry_shape_grouped_without_invention():
    payload = _optics_payload(
        readings=[
            {"name": "angle of incidence", "value": 20, "unit": "deg"},
            {"name": "angle of refraction", "value": 13, "unit": "deg"},
            {"name": "angle of incidence", "value": 40, "unit": "deg"},
            {"name": "angle of refraction", "value": 25, "unit": "deg"},
        ]
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    assert result.template_data["observation_spec"]["rows"] == [
        {"angle_of_incidence": 20, "angle_of_refraction": 13},
        {"angle_of_incidence": 40, "angle_of_refraction": 25},
    ]


def test_mentioned_formula_is_recorded_not_wired():
    payload = _optics_payload(
        derived_quantities=["n = sin i / sin r"]
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    spec = result.template_data["observation_spec"]
    assert spec["derived_quantities"] == []
    assert spec["graph_spec"] is None
    meta = result.template_data["generated_practical"]
    assert meta["unconfirmed_formula"] == ["n = sin i / sin r"]


# ------------------------------------------------------------------ refusals


def test_unreadable_and_thin_analyses_refuse_plainly():
    cases = [
        # Explicit unreadable signals.
        _density_payload(readable=False),
        _density_payload(readability="unreadable - too dark"),
        _density_payload(readability={"readable": False}),
        _density_payload(
            refusal_reasons=["The bench is out of frame throughout."]
        ),
        # Confidence too low to build from.
        _density_payload(confidence={"overall": 0.1, "apparatus": 0.9}),
        _density_payload(confidence={"overall": 0.8, "apparatus": 0.1}),
        # Too thin: one apparatus item and no procedure (a
        # single sentence). Note the apparatus gate no longer
        # refuses: one apparatus item plus a complete procedure
        # now builds; thinness means no procedure to follow.
        {"apparatus": [{"name": "beaker", "quantity": 1}],
         "sequence": "Pour the water.",
         "confidence": {"overall": 0.9}},
        _density_payload(sequence="", actions=[]),
        # Generic names identify nothing, and the wording is a
        # single step, not a procedure.
        {"apparatus": [{"name": "object"}, {"name": "equipment"}],
         "sequence": "Move the object.",
         "confidence": {"overall": 0.9}},
        # Offline / unavailable: cannot tell, never guess.
        {"status": "unavailable"},
    ]
    for payload in cases:
        result = build_generated_practical(payload)
        assert result.status == "refused", payload
        assert result.template_data is None
        assert result.reasons
        assert result.recovered_readings == ()

    result = build_generated_practical(None)
    assert result.status == "refused"
    assert "cannot tell" in result.reasons[0]


def test_refusal_reasons_are_carried_plainly():
    result = build_generated_practical(
        _density_payload(
            refusal_reasons=["The bench is out of frame throughout."]
        )
    )
    assert result.status == "refused"
    assert "The bench is out of frame throughout." in result.reasons


# ------------------------------------------------------- design validation


def test_invalid_effector_dropped_and_default_labelled():
    design = {
        "modules": ["carriage", "controller", "laser_array"],
        "end_effector": "laser gripper",
        "dimensions_mm": {"span_mm": 900, "bogus": "wide"},
    }
    result = build_generated_practical(_density_payload(), design=design)
    assert result.status == "ok", result.reasons
    hint = result.template_data["machine_design_hint"]
    assert hint["end_effector"] == "two_prong_gripper"
    assert hint["end_effector"] in END_EFFECTORS
    assert hint["end_effector_source"] == (
        "invalid_design_effector_dropped_platform_default"
    )
    assert "platform default" in hint["description"]
    assert hint["modules"] == ["carriage", "controller"]
    assert hint["dimensions_mm"] == {"span_mm": 900}
    assert any("laser gripper" in w for w in result.warnings)
    assert any("laser_array" in w for w in result.warnings)
    template_from_data(result.template_data)


def test_catalogue_effector_from_design_dict_is_used():
    design = {"modules": ["carriage"], "end_effector": "mass hanger"}
    result = build_generated_practical(_density_payload(), design=design)
    assert result.status == "ok", result.reasons
    assert result.end_effector == "mass_hanger"
    assert result.end_effector_source == "design"


def test_invalid_step_primitives_and_refs_are_dropped():
    payload = _optics_payload()
    payload["procedure_steps"][0]["action"] = "teleport"
    payload["procedure_steps"][0]["apparatus_refs"] = [
        "glass block", "laser",
    ]
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    first = result.template_data["steps"][0]
    assert first["motion_primitives"][0]["type"] in ACTION_VOCABULARY
    assert first["apparatus_refs"] == ["glass block"]
    assert any("laser" in w for w in result.warnings)


# ---------------------------------------------------------------- transcript


def test_transcript_is_procedure_fallback_and_stated_readings_recovered():
    """The transcript is the procedure fallback, and a number
    the narration states plainly ("42 newtons") is recovered
    locally with its source span (s73 fix wave: the builder
    used to parse no readings from the transcript, so counts
    the station refused were lost even though the narration
    stated them). A bare number with no unit and no counted
    noun still recovers nothing."""
    payload = _density_payload(sequence="", actions=[])
    del payload["quantities"]
    transcript = (
        "First hang the solid from the spring balance. "
        "Then lower the solid into the beaker of water. "
        "The reading was 42 newtons at that point."
    )
    result = build_generated_practical(
        payload, transcript_text=transcript
    )
    assert result.status == "ok", result.reasons
    meta = result.template_data["generated_practical"]
    assert meta["procedure_source"] == "transcript"
    # The heard number is recovered, attributed to its span.
    assert len(result.recovered_readings) == 1
    heard = result.recovered_readings[0]
    assert heard["value"] == 42.0 and heard["unit"] == "N"
    assert heard["source"] == "transcript"
    assert heard["span"] == "42 newtons"
    assert result.template_data["observation_spec"]["rows"] == [
        {"force": 42.0}
    ]
    # A bare display number in the narration recovers nothing.
    bare = build_generated_practical(
        payload,
        transcript_text=(
            "First hang the solid from the spring balance. "
            "Then lower the solid into the beaker of water. "
            "The screen shows 42."
        ),
    )
    assert bare.status == "ok", bare.reasons
    assert bare.recovered_readings == ()
    assert bare.template_data["observation_spec"]["rows"] == []


# ------------------------------------------------------- F8 primitives


def test_primitives_whole_word_matching():
    """F8: primitives match on WHOLE WORDS. "Filter the mixture"
    is pouring (filtering), not mixing -- "mix" must not fire on
    "mixture", and "drop" must not fire on "dropwise". "Focus
    the image" is translating (moving the lens), not reading.
    "It is already mixed" names no action at all -- "read" must
    not fire on "already", and "mixed" is not "mix" -- so the
    step holds."""
    from mimforge.generated_practical import _primitives_for_text

    assert _primitives_for_text("Filter the mixture") == ["pour"]
    assert _primitives_for_text("Titrate the acid dropwise") == [
        "pour"
    ]
    assert _primitives_for_text("Add the solution drop by drop") == [
        "pour"
    ]
    assert _primitives_for_text("Focus the image") == ["translate"]
    assert _primitives_for_text("Release the bob") == ["release"]
    assert _primitives_for_text("It is already mixed") == ["hold"]


def test_primitives_dropwise_suppresses_bare_drop_release():
    """Adding liquid dropwise is pouring, not releasing: a
    "release" fired by the bare word "drop" alone is suppressed
    when a dropwise phrase matched -- unless "release" was also
    named another way ("let go"), in which case both stand."""
    from mimforge.generated_practical import _primitives_for_text

    assert _primitives_for_text("Add the acid dropwise") == ["pour"]
    assert _primitives_for_text(
        "Add the acid dropwise, then remove the mass"
    ) == ["pour", "release"]


# ------------------------------------------------- F6 period + verification


def test_period_carried_as_teacher_confirm_reading():
    """F6: a period genuinely recovered from the video's tracked
    motion is carried as a labelled teacher-confirm reading --
    source tracked_motion, never a worked result -- and the
    verification outcome stays NOT VERIFIED, never a PASS. The
    motion signature is recorded in the metadata as context,
    never as a measurement."""
    result = build_generated_practical(
        _density_payload(),
        period_s=1.9,
        motion="periodic",
    )
    assert result.ok
    period = [
        r
        for r in result.recovered_readings
        if r["name"] == "period of oscillation"
    ]
    assert len(period) == 1
    assert period[0]["value"] == 1.9
    assert period[0]["unit"] == "s"
    assert period[0]["source"] == "tracked_motion"
    assert "teacher to confirm" in period[0]["kind"]
    metadata = result.template_data["generated_practical"]
    assert metadata["period_s"] == 1.9
    assert metadata["period_source"] == "tracked_motion"
    assert metadata["motion"] == "periodic"
    assert result.verification_outcome["status"] == "teacher_confirm"
    assert (
        result.verification_outcome["outcome"]
        == "NOT VERIFIED — TEACHER TO CONFIRM"
    )
    assert "PASS" not in result.verification_outcome["outcome"]
    assert (
        "NOT VERIFIED — TEACHER TO CONFIRM"
        in result.template_data["practical"]["outcome_spec"]
    )


def test_period_from_track_record_and_bad_period_ignored():
    """A period passed as a {"mean_period_s": ...} track record
    is carried the same way; a zero or negative period is not
    carried at all -- a junk period must never become a reading."""
    result = build_generated_practical(
        _density_payload(), period_s={"mean_period_s": 2.5}
    )
    assert result.ok
    assert any(
        r["name"] == "period of oscillation"
        and r["value"] == 2.5
        for r in result.recovered_readings
    )
    refused = build_generated_practical(
        _density_payload(), period_s=0
    )
    assert refused.ok
    assert not any(
        r["name"] == "period of oscillation"
        for r in refused.recovered_readings
    )


# ------------------------------------------------------ reading flags


def test_diagram_readings_flagged_not_measurements():
    """A worked example shown on a slide: every reading is
    flagged diagram_illustration -- the numbers come from
    something drawn on screen, not from a measurement of the
    practical. Nothing is dropped; the flag is the honesty."""
    payload = _density_payload(
        readability={"reasons": ["worked example on a slide"]}
    )
    result = build_generated_practical(payload)
    assert result.ok
    metadata = result.template_data["generated_practical"]
    assert metadata["reading_flags"]["diagram_illustration"] is True
    for reading in result.recovered_readings:
        assert reading["kind"].startswith("diagram_illustration")
    assert any(
        "diagram" in warning for warning in result.warnings
    )


def test_derived_reading_flagged_seen_conclusion():
    """A reading named as a derived result -- refractive index --
    is flagged seen_conclusion: a result stated in the video,
    not a measurement taken in it."""
    payload = _optics_payload(
        readings=[
            {"refractive index": 1.5},
            {"angle of incidence": 40, "angle of refraction": 25},
        ]
    )
    result = build_generated_practical(payload)
    assert result.ok
    flagged = [
        r
        for r in result.recovered_readings
        if r["name"] == "refractive index"
    ]
    assert len(flagged) == 1
    assert flagged[0]["kind"].startswith("seen_conclusion")
    metadata = result.template_data["generated_practical"]
    assert "refractive index" in metadata["reading_flags"][
        "seen_conclusions"
    ]


def test_unitless_reading_flagged_and_listed():
    """A reading recovered without a unit gains a note and is
    listed: a unit must never slip through silently. (A count
    is not unitless in this sense: it is labelled as a count
    -- see the s73 count tests.)"""
    payload = _density_payload(
        quantities={
            "weight in air": {"value": 2.6, "unit": "N"},
            "extension": {"value": 20},
        }
    )
    result = build_generated_practical(payload)
    assert result.ok
    unitless = [
        r for r in result.recovered_readings if not r["unit"]
    ]
    assert [r["name"] for r in unitless] == ["extension"]
    assert "No unit was recovered" in unitless[0]["note"]
    metadata = result.template_data["generated_practical"]
    assert "extension" in metadata["reading_flags"]["unitless_readings"]


# -------------------------------------------------------- valueless axes


def test_valueless_explicit_axis_named_teacher_to_set():
    """F11: an explicit variation axis with no recovered values
    is named as teacher-to-set, never silently dropped. A
    string-form axis always carries the note; a dict-form axis
    without values/options/range carries it too."""
    from mimforge.generated_practical import _variation_axes

    axes = _variation_axes(
        {
            "variation_axes": [
                "length of thread",
                {"name": "mass", "unit": "g"},
                {
                    "name": "angle of incidence",
                    "unit": "deg",
                    "values": [20, 40, 60],
                },
            ]
        },
        None,
    )
    by_name = {axis["name"]: axis for axis in axes}
    assert (
        "No range was recovered — teacher to set the values."
        in by_name["length of thread"]["note"]
    )
    assert (
        "No range was recovered — teacher to set the values."
        in by_name["mass"]["note"]
    )
    assert "note" not in by_name["angle of incidence"]


def test_valueless_axis_survives_into_the_built_practical():
    """The same note, carried into the built practical's
    variation axes -- the teacher sees the axis the video named
    and that its values are theirs to set."""
    payload = _optics_payload(
        variation_axes=[
            {"name": "angle of incidence", "unit": "deg"},
        ]
    )
    result = build_generated_practical(payload)
    assert result.ok
    assert len(result.variation_axes) == 1
    assert (
        "No range was recovered — teacher to set the values."
        in result.variation_axes[0]["note"]
    )

# ------------------------------------------------- sweep-100 fix wave:
# builder patterns 3, 6, 8, 9, 10.


def _craft_payload(**overrides):
    """A hand-only craft (s55 basket weaving / s58
    embroidery shape): complete steps, no apparatus named."""
    payload = {
        "apparatus": [],
        "materials": [],
        "procedure_steps": [
            {
                "title": "Start the base",
                "narration": "Weave the strands over and under "
                             "to start the round base.",
                "action": "translate",
            },
            {
                "title": "Build the sides",
                "narration": "Bend the strands up and weave round "
                             "the sides.",
                "action": "rotate",
            },
            {
                "title": "Finish the rim",
                "narration": "Tuck the ends in and trim the rim.",
                "action": "cut",
            },
        ],
        "confidence": {"overall": 0.9},
    }
    payload.update(overrides)
    return payload


def test_hand_only_craft_builds_with_hands_apparatus():
    """Pattern 3 (s55/s58): a readable, complete analysis is
    never refused for having 0 named apparatus. The practical
    builds with an explicit hands entry, labelled unconfirmed,
    and keeps the GENERATED PRACTICAL, TEACHER TO CONFIRM
    labelling."""
    result = build_generated_practical(_craft_payload())
    assert result.status == "ok", result.reasons
    data = result.template_data
    names = [a["name"] for a in data["practical"]["apparatus"]]
    assert names == ["hands / hand tools — teacher to confirm"]
    assert data["generated_practical"]["label"] == GENERATED_LABEL
    assert any(
        "No apparatus was named" in w for w in result.warnings
    )
    assert len(data["steps"]) == 3
    template_from_data(data)


def test_tools_named_in_steps_become_the_apparatus():
    """Pattern 3: when the steps name tools (s58's needle),
    those tools are the apparatus -- still labelled
    unconfirmed, never presented as recovered apparatus."""
    payload = _craft_payload(
        procedure_steps=[
            {
                "title": "Thread the needle",
                "narration": "Thread the needle and tie a knot "
                             "with your fingers.",
                "action": "grasp",
            },
            {
                "title": "Sew the first stitch",
                "narration": "Push the needle through the fabric "
                             "and pull it back up.",
                "action": "translate",
            },
            {
                "title": "Knot off",
                "narration": "Tie a knot with the needle to "
                             "finish the stitch.",
                "action": "grasp",
            },
        ]
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    names = [a["name"] for a in result.template_data["practical"]["apparatus"]]
    assert "needle" in names
    assert "hands / hand tools — teacher to confirm" not in names
    needle = next(
        a for a in result.template_data["practical"]["apparatus"]
        if a["name"] == "needle"
    )
    assert "teacher to confirm" in needle["specification"]


def test_nothing_to_build_from_still_refuses():
    """Pattern 3: refusal remains for genuinely nothing -- no
    procedure, no apparatus and no readings."""
    result = build_generated_practical(
        {"apparatus": [], "materials": [], "sequence": "",
         "confidence": {"overall": 0.9}}
    )
    assert result.status == "refused"
    assert result.template_data is None


def test_materials_are_not_apparatus():
    """Pattern 6a: consumables / substrates (soil, clay,
    water, tree, grey fabric, trapped water, wall) go to
    materials, never apparatus -- even when the analysis
    lists them as apparatus. A vessel holding one ("beaker
    of water") stays apparatus."""
    payload = _density_payload(
        apparatus=[
            {"name": "soil"},
            {"name": "clay"},
            {"name": "water"},
            {"name": "tree"},
            {"name": "grey fabric"},
            {"name": "trapped water"},
            {"name": "wall"},
            {"name": "beaker of water"},
            {"name": "beaker"},
        ]
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    names = {
        a["name"]
        for a in result.template_data["practical"]["apparatus"]
    }
    assert names == {"beaker of water", "beaker"}
    material_names = {
        m["name"]
        for m in result.template_data["generated_practical"]["materials"]
    }
    for material in (
        "soil", "clay", "water", "tree", "grey fabric",
        "trapped water", "wall", "liquid L",
    ):
        assert material in material_names
        assert material not in names


def test_materials_carried_as_template_data_and_counted_aligned():
    """Gate 5f.6/5f.7: materials are first-class template
    data beside the apparatus (so the blueprint renders
    them), and the alignment record counts a correctly
    placed material as carried, never as unmatched."""
    result = build_generated_practical(_density_payload())
    assert result.status == "ok", result.reasons
    practical_materials = {
        m["name"]
        for m in result.template_data["practical"]["materials"]
    }
    assert practical_materials == {"water", "liquid L"}
    alignment = result.template_data["generated_practical"][
        "alignment"
    ]
    apparatus_match = alignment["apparatus_match"]
    assert "water" not in apparatus_match["unmatched"]
    assert "liquid L" not in apparatus_match["unmatched"]
    assert apparatus_match["matched"] == apparatus_match["of"]


def test_title_comes_from_the_action_not_the_apparatus():
    """Pattern 6b: with no explicit title, the title is the
    ACTION (verb + object) -- never a join of apparatus /
    material names. No "Generated practical using X, Y and
    Z" word-salad."""
    payload = _craft_payload(
        procedure_steps=[
            {
                "title": "Pound the yam",
                "narration": "Pound the yam pieces in the mortar "
                             "until they are smooth.",
                "action": "translate",
            },
            {
                "title": "Serve the pounded yam",
                "narration": "Scoop the pounded yam into a bowl.",
                "action": "translate",
            },
        ],
        apparatus=[{"name": "mortar"}, {"name": "pestle"}],
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    title = result.template_data["practical"]["title"]
    assert "Pounding yam" in title
    assert "Generated practical using" not in title
    assert "mortar" not in title
    meta = result.template_data["generated_practical"]
    assert meta["title_source"] == "derived_from_action_in_video"


def test_microscope_title_comes_from_focusing():
    """Pattern 6b (s71): "Focusing a microscope", not a
    list of focus knobs."""
    payload = _craft_payload(
        procedure_steps=[
            {
                "title": "Focus the microscope",
                "narration": "Focus the microscope using the "
                             "coarse knob until the image is sharp.",
                "action": "translate",
            },
            {
                "title": "Change the magnification",
                "narration": "Turn the nosepiece to the 40X "
                             "objective.",
                "action": "rotate",
            },
        ],
        apparatus=[{"name": "microscope"}],
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    title = result.template_data["practical"]["title"]
    assert "Focusing microscope" in title
    assert "Generated practical using" not in title


def test_same_apparatus_different_tasks_get_different_titles():
    """Pattern 6b (cand12/cand14): two practicals that share
    an apparatus list must not share a title."""
    first = build_generated_practical(
        _optics_payload(practical_title="Refraction through a prism")
    )
    second = build_generated_practical(
        _optics_payload(
            practical_title="Refraction through a glass block"
        )
    )
    assert first.template_data["practical"]["title"] != (
        second.template_data["practical"]["title"]
    )
    no_title_first = build_generated_practical(
        _craft_payload(
            procedure_steps=[
                {"title": "Pound the yam",
                 "narration": "Pound the yam pieces.",
                 "action": "translate"},
                {"title": "Serve",
                 "narration": "Scoop the yam into a bowl.",
                 "action": "translate"},
            ],
            apparatus=[{"name": "mortar"}],
        )
    )
    no_title_second = build_generated_practical(
        _craft_payload(
            procedure_steps=[
                {"title": "Focus the microscope",
                 "narration": "Focus the microscope.",
                 "action": "translate"},
                {"title": "Change the lens",
                 "narration": "Turn the nosepiece.",
                 "action": "rotate"},
            ],
            apparatus=[{"name": "mortar"}],
        )
    )
    assert no_title_first.template_data["practical"]["title"] != (
        no_title_second.template_data["practical"]["title"]
    )


def test_same_value_under_two_names_is_one_reading():
    """Pattern 8a (cand11/cand12/cand14/new07): one value
    under two names is ONE reading -- the second name does
    not create a second reading or an empty column."""
    cases = [
        # cand11: one 3.04 V meter display, two names.
        [{"voltmeter display": 3.04, "e.m.f E": 3.04}],
        # cand12: i = 25 degrees, two names.
        [{"i": 25, "angle of incidence i": 25}],
        # cand14: beta = 70 degrees, two names.
        [{"β": 70, "angle beta": 70}],
        # new07: one 87258 J energy, two names.
        [{"joulemeter final": 87258, "energy": 87258}],
    ]
    for readings in cases:
        payload = _optics_payload(
            readings=readings, measured_quantities=[],
        )
        result = build_generated_practical(payload)
        assert result.status == "ok", result.reasons
        assert len(result.recovered_readings) == 1, readings
        spec = result.template_data["observation_spec"]
        assert len(spec["rows"]) == 1
        assert len(spec["columns"]) == 1
        assert list(spec["rows"][0].values()) == [
            list(readings[0].values())[0]
        ]


def test_derived_results_are_labelled_not_plain_readings():
    """Pattern 8b (cand10/cand15b): efficiency and focal
    length are derived/worked results, never plain measured
    readings -- flagged, listed in derived_quantities, and
    out of the readings table."""
    payload = _optics_payload(
        readings=[
            {
                "angle of incidence": 40,
                "focal length": 15,
                "efficiency": 1.5,
            },
        ],
        measured_quantities=[
            {"name": "angle of incidence", "unit": "deg"},
        ],
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    by_name = {
        r["name"]: r for r in result.recovered_readings
    }
    assert by_name["focal length"]["kind"].startswith(
        "seen_conclusion"
    )
    assert by_name["efficiency"]["kind"].startswith(
        "derived/worked-result"
    )
    spec = result.template_data["observation_spec"]
    derived = {d["name"] for d in spec["derived_quantities"]}
    assert derived == {"focal length", "efficiency"}
    assert [c["label"] for c in spec["columns"]] == [
        "angle of incidence"
    ]
    assert spec["rows"] == [{"angle_of_incidence": 40}]
    flags = result.template_data["generated_practical"][
        "reading_flags"
    ]
    assert "focal length" in flags["seen_conclusions"]
    assert "efficiency" in flags["derived_results"]


def test_mean_is_a_worked_result_not_a_reading():
    """Pattern 8b (s73): a mean is a worked result, not a
    reading."""
    payload = _optics_payload(
        readings=[{"count": n} for n in (5, 6, 7, 8, 9)],
        measured_quantities=[
            {"name": "count", "unit": ""},
        ],
        quantities={"mean count": {"value": 7.0, "unit": ""}},
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    mean = next(
        r for r in result.recovered_readings
        if r["name"] == "mean count"
    )
    assert mean["kind"].startswith("derived/worked-result")
    spec = result.template_data["observation_spec"]
    assert "mean count" in {
        d["name"] for d in spec["derived_quantities"]
    }
    assert "mean count" not in {
        c["label"] for c in spec["columns"]
    }


def test_diagram_flag_needs_readings_from_a_diagram():
    """Pattern 8c (cand13 vs new07): a real meter reading is
    NOT flagged as a diagram just because a diagram is
    visible in the video; readings from slides only ARE."""
    real = build_generated_practical(
        _density_payload(
            readability={
                "reasons": [
                    "circuit diagram and instruction overlay "
                    "partly legible"
                ]
            },
            quantities={
                "voltage": {"value": 0.0, "unit": "V"},
            },
        )
    )
    assert real.status == "ok", real.reasons
    flags = real.template_data["generated_practical"][
        "reading_flags"
    ]
    assert flags["diagram_illustration"] is False
    voltage = next(
        r for r in real.recovered_readings if r["name"] == "voltage"
    )
    assert "diagram" not in str(voltage.get("kind", ""))

    slides = build_generated_practical(
        _density_payload(
            readability={"reasons": ["slides only"]},
        )
    )
    assert slides.status == "ok", slides.reasons
    assert slides.template_data["generated_practical"][
        "reading_flags"
    ]["diagram_illustration"] is True


def test_all_variation_axes_survive():
    """Pattern 9: no cap on variation axes -- 5 axes in, 5
    axes out -- and a range stated only as values_seen is
    normalised to values (cand06/new02)."""
    from mimforge.generated_practical import _variation_axes

    axes = _variation_axes(
        {
            "variation_axes": [
                {"name": f"axis {n}", "values": [1, 2]}
                for n in range(5)
            ]
        },
        None,
    )
    assert [a["name"] for a in axes] == [
        f"axis {n}" for n in range(5)
    ]
    seen = _variation_axes(
        {
            "variation_axes": [
                {
                    "name": "Force", "unit": "N",
                    "values_seen": [0.5, 1.0, 1.5, 2.0, 2.5],
                }
            ]
        },
        None,
    )
    assert seen[0]["values"] == [0.5, 1.0, 1.5, 2.0, 2.5]


def test_variations_show_every_axis_and_every_reading():
    """Pattern 9 (s71/s73): the variations section shows ALL
    recovered axes and ALL recovered readings -- the
    magnification axis, and all 11 quadrat counts, not the
    first 3."""
    payload = _optics_payload(
        readings=[{"count": n} for n in range(1, 12)],
        measured_quantities=[{"name": "count", "unit": ""}],
        variation_axes=[
            {
                "name": "Force", "unit": "N",
                "values_seen": [0.5, 1.0, 1.5, 2.0, 2.5],
            },
            {"name": "mass", "unit": "g", "range": [50, 200]},
            {
                "name": "magnification", "unit": "X",
                "values": [10, 20, 40],
            },
            {
                "name": "angle of incidence", "unit": "deg",
                "values": [20, 40, 60],
            },
            {"name": "length", "unit": "cm", "values": [10, 20, 30]},
        ],
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    assert len(result.variation_axes) == 5
    variations = build_variations(result.template_data)
    assert variations is not None
    shown = [
        (row["cells"][0], row["cells"][1])
        for row in variations["rows"]
    ]
    for axis in (
        "Force", "mass", "magnification",
        "angle of incidence", "length",
    ):
        assert any(axis in variation for variation, _ in shown), axis
    assert any(
        "magnification" in variation and setting.startswith("40")
        for variation, setting in shown
    )
    count_settings = {
        setting for variation, setting in shown
        if "count" in variation
    }
    assert count_settings == {str(n) for n in range(1, 12)}


def test_show_and_explain_steps_are_not_procedure_steps():
    """Pattern 10a: "Show the voltmeter" / "Explain the
    instructions on the board" are presentation notes, never
    machine procedure steps."""
    payload = _optics_payload(
        procedure_steps=[
            {
                "title": "Show the voltmeter",
                "narration": "Show the voltmeter to the class.",
                "action": "hold",
            },
            {
                "title": "Explain the instructions",
                "narration": "Explain the instructions on the board.",
                "action": "hold",
            },
            {
                "title": "Trace the block",
                "narration": "Place the glass block on the white "
                             "paper and trace round it.",
                "action": "translate",
            },
            {
                "title": "Measure the angles",
                "narration": "Draw the ray lines with the ruler and "
                             "measure the angles with the protractor.",
                "action": "read",
            },
        ]
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    assert [s["title"] for s in result.template_data["steps"]] == [
        "Trace the block", "Measure the angles",
    ]
    notes = result.template_data["generated_practical"][
        "presentation_notes"
    ]
    assert len(notes) == 2
    assert any("Show the voltmeter" in n for n in notes)
    assert any("Explain the instructions" in n for n in notes)


def test_demonstrate_with_a_real_action_is_kept():
    """Pattern 10a: a demonstrate step that names a real
    action ("Demonstrate how to focus the microscope") IS a
    procedure step -- only show/explain with no action is
    dropped."""
    payload = _optics_payload(
        procedure_steps=[
            {
                "title": "Demonstrate focusing",
                "narration": "Demonstrate how to focus the "
                             "microscope with the coarse knob.",
                "action": "translate",
            },
            {
                "title": "Measure the angles",
                "narration": "Draw the ray lines with the ruler and "
                             "measure the angles with the protractor.",
                "action": "read",
            },
        ]
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    assert [s["title"] for s in result.template_data["steps"]] == [
        "Demonstrate focusing", "Measure the angles",
    ]


def test_step_order_is_the_video_order():
    """Pattern 10b (s12): steps stay in the analysis's
    sequence order, never re-sorted -- crimson before yellow,
    as the video shows them."""
    payload = _optics_payload(
        procedure_steps=[
            {
                "title": "Crimson flame",
                "narration": "Hold the wire in the flame and watch "
                             "the crimson colour.",
                "action": "hold",
            },
            {
                "title": "Yellow flame",
                "narration": "Hold the wire in the flame and watch "
                             "the yellow colour.",
                "action": "hold",
            },
        ]
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    assert [s["title"] for s in result.template_data["steps"]] == [
        "Crimson flame", "Yellow flame",
    ]
    assert [s["order"] for s in result.template_data["steps"]] == [
        1, 2,
    ]


def test_technique_notes_are_carried_not_invented():
    """Pattern 10c: technique the analysis supplies (claw
    grip, half-inside counting) is carried into the
    procedure steps' notes and the metadata -- and no
    technique is invented for steps that carry none."""
    steps = _optics_payload()["procedure_steps"]
    steps[0] = {
        **steps[0],
        "technique_notes": ["Use the claw grip when cutting."],
    }
    payload = _optics_payload(
        procedure_steps=steps,
        technique_notes=[
            "Count a square only if half or more is inside."
        ],
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    built = result.template_data["steps"]
    # The step's own technique note, plus the top-level note
    # carried on the first step.
    assert "Use the claw grip when cutting." in built[0]["notes"]
    assert (
        "Count a square only if half or more is inside."
        in built[0]["notes"]
    )
    assert "notes" not in built[1]
    assert "notes" not in built[2]
    carried = result.template_data["generated_practical"][
        "technique_notes"
    ]
    assert "Use the claw grip when cutting." in carried
    assert (
        "Count a square only if half or more is inside."
        in carried
    )


# ------------------------------------------------- integration wave
# (transcript recovery + Worker fields consumed by the builder)


def _tea_payload(**overrides):
    """A tea / clinometer payload whose numbers come from the
    transcript recovery, in its shape: label, value or range,
    unit, source span, source."""
    payload = {
        "practical_title": "Making tea",
        "apparatus": [
            {"name": "kettle"},
            {"name": "clinometer"},
            {"name": "tape measure"},
        ],
        "procedure_steps": [
            {
                "title": "Boil the water",
                "narration": "Boil the water in the kettle until it "
                             "reaches a hundred degree Celsius.",
                "action": "heat",
            },
            {
                "title": "Measure the angle",
                "narration": "Hold the clinometer at 45 degrees and "
                             "measure the height 2.5 m away.",
                "action": "read",
                "apparatus_refs": ["clinometer", "tape measure"],
            },
        ],
        "recovered_readings": [
            {
                "label": "temperature", "kind": "temperature",
                "value": 100, "unit": "°C", "range": None,
                "span": "a hundred degree Celsius",
                "source": "transcript",
            },
            {
                "label": "angle", "kind": "angle",
                "value": 45, "unit": "°", "range": None,
                "span": "45 degrees", "source": "transcript",
            },
            {
                "label": "length", "kind": "length",
                "value": 2.5, "unit": "m", "range": None,
                "span": "2.5 m", "source": "transcript",
            },
        ],
    }
    payload.update(overrides)
    return payload


def test_transcript_recovered_readings_join_the_table():
    """GAP 1a (s23 tea, s72 clinometer): recovered readings
    land in the readings table with their value, unit and
    source attribution -- the table holds what the transcript
    stated, for the teacher to confirm."""
    result = build_generated_practical(_tea_payload())
    assert result.status == "ok", result.reasons
    spec = result.template_data["observation_spec"]
    assert [(c["label"], c["unit"]) for c in spec["columns"]] == [
        ("temperature", "°C"),
        ("angle", "°"),
        ("length", "m"),
    ]
    assert spec["rows"] == [
        {"temperature": 100, "angle": 45, "length": 2.5}
    ]
    by_name = {r["name"]: r for r in result.recovered_readings}
    assert by_name["temperature"]["source"] == "transcript"
    assert (
        by_name["temperature"]["span"]
        == "a hundred degree Celsius"
    )
    assert by_name["angle"]["value"] == 45
    assert by_name["length"]["value"] == 2.5
    assert "temperature = 100 °C" in (
        result.template_data["practical"]["outcome_spec"]
    )
    assert "transcript" in spec["precision_notes"]
    assert (
        result.template_data["generated_practical"][
            "readings_row_source"
        ]
        == "readings recovered from the transcript"
    )


def test_transcript_reading_already_carried_is_one_reading():
    """GAP 1a: a recovered reading the analysis already
    carries is one reading, not two -- the same value under
    the same name, under two names, or with the unit the
    table left out."""
    cases = [
        # Same name, value and unit.
        (
            [{"name": "temperature", "value": 100, "unit": "°C"}],
            {"label": "temperature", "value": 100, "unit": "°C"},
            "temperature",
            "°C",
        ),
        # Two names for one angle (symbol + full name): the
        # carried entry's name and unit stand.
        (
            [{"name": "angle of incidence i", "value": 45,
              "unit": "°"}],
            {"label": "i", "value": 45, "unit": "°"},
            "angle of incidence i",
            "°",
        ),
        # The table left the unit out; the transcript states it,
        # so the kept entry carries the stated unit.
        (
            [{"temperature": 100}],
            {"label": "temperature", "value": 100, "unit": "°C"},
            "temperature",
            "°C",
        ),
    ]
    for readings, recovered, name, unit in cases:
        payload = _tea_payload(
            readings=readings,
            recovered_readings=[
                {
                    **recovered, "kind": "temperature",
                    "range": None,
                    "span": "stated in the transcript",
                    "source": "transcript",
                }
            ],
        )
        result = build_generated_practical(payload)
        assert result.status == "ok", result.reasons
        assert len(result.recovered_readings) == 1, (
            readings, recovered
        )
        kept = result.recovered_readings[0]
        assert kept["name"] == name
        assert kept["value"] == recovered["value"]
        assert kept["unit"] == unit
        spec = result.template_data["observation_spec"]
        assert len(spec["columns"]) == 1
        assert len(spec["rows"]) == 1


def test_transcript_range_reading_is_a_table_value():
    """GAP 1a: a transcript range (5-6 s) is one reading in
    the table, shown as its range -- never a single invented
    value, and the outcome spec states the range plainly."""
    payload = _tea_payload(
        recovered_readings=[
            {
                "label": "time", "kind": "time",
                "value": None, "unit": "s", "range": [5, 6],
                "span": "5-6 s", "source": "transcript",
            }
        ],
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    spec = result.template_data["observation_spec"]
    assert spec["rows"] == [{"time": "5–6"}]
    assert "time = 5–6 s" in (
        result.template_data["practical"]["outcome_spec"]
    )


def test_transcript_recovered_hazards_replace_not_established():
    """GAP 1b (s37 Li-ion, s22 knife): recovered hazards are
    listed in the hazard profile with their evidence, and no
    "not established" wording survives anywhere the hazards
    are stated."""
    payload = _tea_payload(
        recovered_hazards=[
            {
                "hazard": "lithium-ion battery fire warning",
                "evidence": "do not puncture",
                "source": "transcript",
            },
            {
                "hazard": "sharp knife or blade",
                "evidence": "knife",
                "source": "transcript",
            },
        ],
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    data = result.template_data
    profile = data["practical"]["hazard_profile"]
    assert profile["hazards"] == [
        "lithium-ion battery fire warning",
        "sharp knife or blade",
    ]
    assert "not established" not in profile["notes"].lower()
    assert "not established" not in " ".join(
        data["precautions"]
    ).lower()
    assert not any(
        "hazard" in item.lower()
        for item in data["generated_practical"]["not_recovered"]
    )
    assert data["generated_practical"]["recovered_hazards"] == [
        {
            "hazard": "lithium-ion battery fire warning",
            "evidence": "do not puncture",
            "source": "transcript",
        },
        {
            "hazard": "sharp knife or blade",
            "evidence": "knife",
            "source": "transcript",
        },
    ]
    assert "lithium-ion battery fire warning" in (
        data["steps"][0]["safety_notes"][0]
    )


def test_worker_hazards_reach_the_blueprint():
    """GAP 2: the Worker's visible hazards (plain strings)
    reach the hazard profile the same way, and never read as
    "not established"."""
    payload = _tea_payload(
        hazards=["sharp knife or blade", "hot oil"],
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    profile = result.template_data["practical"]["hazard_profile"]
    assert profile["hazards"] == ["sharp knife or blade", "hot oil"]
    assert "not established" not in " ".join(
        result.template_data["precautions"]
    ).lower()
    assert result.template_data["generated_practical"][
        "recovered_hazards"
    ] == [
        {"hazard": "sharp knife or blade", "evidence": "",
         "source": "video analysis"},
        {"hazard": "hot oil", "evidence": "",
         "source": "video analysis"},
    ]


def test_no_recovered_hazard_still_says_not_established():
    """The honest fallback is unchanged: with no hazard
    evidence anywhere, the profile still says plainly that
    hazards were not established."""
    result = build_generated_practical(_tea_payload())
    assert result.status == "ok", result.reasons
    profile = result.template_data["practical"]["hazard_profile"]
    assert profile["hazards"] == [
        "Hazards not established from the video analysis — "
        "teacher review required before use"
    ]


def test_worker_step_effect_survives_as_recovered_cause_effect():
    """GAP 2c: the Worker's visible step effect becomes the
    step's recovered cause-effect (evidence "video analysis")
    -- a generic inferred effect never overwrites it."""
    payload = {
        "practical_title": "Filling a beaker",
        "apparatus": [
            {"name": "beaker"},
            {"name": "jug of water"},
        ],
        "procedure_steps": [
            {
                "title": "Pour the water",
                "detail": "Pour the water from the jug into the "
                          "beaker.",
                "action": "pour",
                "apparatus_refs": ["beaker"],
                "effect": "The beaker fills to the mark.",
            },
            {
                "title": "Read the scale",
                "detail": "Read the water level in the beaker.",
                "action": "read",
                "apparatus_refs": ["beaker"],
            },
        ],
    }
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    step = result.template_data["steps"][0]
    assert step["cause_effect"] == {
        "cause": "Pour the water",
        "effect": "The beaker fills to the mark.",
        "source": "recovered",
        "evidence": "video analysis",
    }
    # The generic inference ("liquid level rises") did not win.
    assert "liquid level" not in step["cause_effect"]["effect"]
    assert result.cause_effect[0]["effect"] == (
        "The beaker fills to the mark."
    )


def test_worker_effect_does_not_overwrite_a_stated_outcome():
    """GAP 2c: a stated outcome the step itself carries (its
    expected observation) is never overwritten by the
    Worker's step effect."""
    payload = {
        "practical_title": "Loading a spring",
        "apparatus": [{"name": "spring"}, {"name": "mass"}],
        "procedure_steps": [
            {
                "title": "Watch the spring",
                "detail": "Watch the spring as the load is added.",
                "action": "read",
                "apparatus_refs": ["spring", "mass"],
                "expected_observation": "The spring extends further.",
                "effect": "The mass hangs still.",
            },
            {
                "title": "Read the extension",
                "detail": "Read the extension on the scale.",
                "action": "read",
                "apparatus_refs": ["spring"],
            },
        ],
    }
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    assert result.template_data["steps"][0]["cause_effect"] == {
        "cause": "Watch the spring",
        "effect": "The spring extends further",
        "source": "recovered",
        "evidence": "template expected observation",
    }


def test_worker_fields_survive_the_station_validator():
    """GAP 2 end to end: a Worker reply carrying hazards and
    a step effect passes the station validator, round-trips
    through its dict, and reaches the builder intact."""
    from mimforge.muse_stations import (
        validate_analyse_video_payload,
    )

    reply = {
        "apparatus": [{"name": "beaker"}],
        "procedure_steps": [
            {
                "title": "Pour the water",
                "detail": "Pour the water into the beaker.",
                "action": "pour",
                "effect": "The beaker fills to the mark.",
            },
            {
                "title": "Read the level",
                "detail": "Read the water level.",
                "action": "read",
            },
        ],
        "hazards": ["sharp knife or blade"],
        "readability": {"readable": True, "reasons": []},
    }
    analysis, dropped = validate_analyse_video_payload(reply, 10.0)
    assert analysis is not None
    assert dropped["hazards"] == 0
    stored = analysis.to_dict()
    assert stored["hazards"] == ["sharp knife or blade"]
    assert stored["procedure_steps"][0]["effect"] == (
        "The beaker fills to the mark."
    )
    result = build_generated_practical(stored)
    assert result.status == "ok", result.reasons
    assert result.template_data["practical"]["hazard_profile"][
        "hazards"
    ] == ["sharp knife or blade"]
    assert result.template_data["steps"][0]["cause_effect"] == {
        "cause": "Pour the water",
        "effect": "The beaker fills to the mark.",
        "source": "recovered",
        "evidence": "video analysis",
    }


# ------------------------------------------------- sweep-100 fix wave:
# blocker 2 (degenerate transcript fallback) + fault 3 (bare
# display readings). Recorded transcripts below are the exact
# full_text of the sweep's transcript.json files.


_TRANSCRIPT_S52 = '… … … … … ... … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … …… … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … … …'

_TRANSCRIPT_S59 = "I have for you are ball mastery training. These are great for a few reasons, firstly they will help you improve your ball control and dribbling as well as your footwork or coordination. They're excellent for improving your ability to manipulate the ball in tight spaces also fairly low effort this means that you can hop into them with very little warm up first I'd recommend maybe running a lap or two around the field, Or doing a dynamic warm up before this. And you can do some extra stretching in between sets too I have four ball mastery drills to show You The first one was V touches with the outside of your foot and now we're doing This same thing with the inside Of our foot This is great for getting lots of touches With the soles laces And inside Of our foot Next up We are going to make a box Around the square Do this by taking a touch across The bottom with the outside of your foot Then up with the inside Of it Then roll it across the top With the same foot Before pulling back with the opposite"

_TRANSCRIPT_S61 = "forearm. The angle you can achieve is going to really depend on your wrist mobility, so if you have poor wrist mobility it's going to affect whether or not you can do a push up for your head and neck position You don't want to be drooping your head down like this you don't want me looking up like this unintentionally which I'll get too later you wanna pick a spot on the floor that helps you keep your head and neck in line with the rest of your spine usually thats gonna mean looking somewhere between your hands maybe draw an imaginary line between your thumbs and stare at that line tucking your chin and pulling the back of your head up towards the ceiling next you want to keep your abs on your glutes on in your thigh muscles so that you're engaged with the floor Your abs are firing, your low back is stable what you don't wanna do Is this why dont you wanna do this? because when you start doing push ups like you're gonna also start to feel like your low back is getting crunched because it is"

_TRANSCRIPT_S51 = '1 tbc 1 tbc 1 tbc 1 tbc 1 tbc 1 tbc 1 tbc 1 tbc 1 tbc 1 tbc 1 tbc 1 tbc 1 tbc 1 tbc 1 tbc'


def _empty_readable_analysis():
    """An empty-but-readable analysis: no steps, no sequence,
    no apparatus, no readings -- the shape the fixed Worker
    validator returns for the s51/s52/s59/s61 videos (readable
    overruled, content empty). The builder may only fall back
    to the transcript."""
    return {"readability": {"readable": True, "reasons": ["visible task"]}}


def test_degenerate_transcript_refuses_plainly():
    """Blocker 2 (s52, s51): a degenerate transcript can never
    become a blueprint. s52 is music-only ellipses; s51 is a
    looped Whisper fragment ("1 tbc" x 15). Both refuse with
    the plain reason, and no steps, titles, or apparatus are
    invented from them."""
    for transcript in (_TRANSCRIPT_S52, _TRANSCRIPT_S51):
        result = build_generated_practical(
            _empty_readable_analysis(), transcript_text=transcript
        )
        assert result.status == "refused", result
        assert result.template_data is None
        assert result.title == ""
        assert any(
            "not enough usable transcript/steps to build from"
            in reason.lower()
            for reason in result.reasons
        )


def test_narration_transcript_refuses_plainly():
    """Blocker 2 (s59, s61): intro narration is not a
    procedure. s59 opens with presenter intro ("I have for
    you are ball mastery training") and s61 with form-cue
    narration ("The angle you can achieve ...") -- neither
    transcript opens with a procedure action, so no steps
    are built from them and no gibberish title ("Iing have",
    "Thing angle you can") is ever emitted."""
    for transcript in (_TRANSCRIPT_S59, _TRANSCRIPT_S61):
        result = build_generated_practical(
            _empty_readable_analysis(), transcript_text=transcript
        )
        assert result.status == "refused", result
        assert result.template_data is None
        assert result.title == ""
        assert "Iing have" not in result.title
        assert "Thing angle you can" not in result.title
        assert any(
            "not enough usable transcript/steps to build from"
            in reason.lower()
            for reason in result.reasons
        )


def test_transcript_degeneracy_gate():
    """Blocker 2: the degenerate-transcript gate itself."""
    from mimforge.generated_practical import _transcript_is_degenerate

    assert _transcript_is_degenerate("")[0] is True
    assert _transcript_is_degenerate("   ")[0] is True
    assert _transcript_is_degenerate(_TRANSCRIPT_S52)[0] is True
    assert _transcript_is_degenerate(_TRANSCRIPT_S51)[0] is True
    assert _transcript_is_degenerate(_TRANSCRIPT_S59)[0] is False
    assert _transcript_is_degenerate(_TRANSCRIPT_S61)[0] is False
    assert _transcript_is_degenerate(
        "First hang the solid from the spring balance. Then "
        "lower the solid into the beaker of water."
    )[0] is False


def test_transcript_sentence_must_be_action_led():
    """Blocker 2: only sentences that open with a procedure
    action become steps from a transcript."""
    from mimforge.generated_practical import _sentence_is_action_led

    assert _sentence_is_action_led(
        "First hang the solid from the spring balance."
    )
    assert _sentence_is_action_led(
        "Then lower the solid into the beaker of water."
    )
    assert _sentence_is_action_led("Pour the water into the beaker.")
    assert _sentence_is_action_led(
        "Demonstrate how to focus the microscope."
    )
    assert not _sentence_is_action_led(
        "I have for you are ball mastery training."
    )
    assert not _sentence_is_action_led(
        "These are great for a few reasons, firstly they will help you."
    )
    assert not _sentence_is_action_led(
        "The angle you can achieve is going to really depend on "
        "your wrist mobility."
    )
    assert not _sentence_is_action_led(
        "And you can do some extra stretching in between sets too."
    )
    assert not _sentence_is_action_led(
        "Because when you start doing push ups like you're going to feel it."
    )


def test_action_title_rejects_gibberish_first_words():
    """Blocker 2: a title is only ever built from a real verb.
    "I" gerunds to "Iing" and "the" to "thing", so a first
    word outside the verb set yields no title at all -- never
    "Iing have" or "Thing angle you can". A pronoun-only
    object ("Doing this") is likewise no usable action
    wording."""
    from mimforge.generated_practical import _action_title

    assert _action_title("I have for you are ball mastery training") == ""
    assert _action_title("The angle you can achieve is going to") == ""
    assert _action_title("Do this by taking a touch across") == ""
    assert _action_title("Pound the yam into pieces") == "Pounding yam"
    assert (
        _action_title("Focus the microscope using the coarse knob")
        == "Focusing microscope"
    )
    assert _action_title("Melting butter in the wok") == "Melting butter"


def test_untitled_fallback_when_no_usable_action_wording():
    """Blocker 2: with no real title and no usable action
    wording, the title is the plain untitled fallback -- never
    a title built from gibberish fragments or from the first
    sentence's words."""
    payload = _craft_payload(
        procedure_steps=[
            {
                "title": "The angle you can achieve",
                "narration": "The angle you can achieve is going "
                             "to really depend on your wrist mobility.",
                "action": "hold",
            },
            {
                "title": "Because when you start",
                "narration": "Because when you start doing push ups "
                             "like you're going to feel it.",
                "action": "hold",
            },
        ],
    )
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    assert (
        result.template_data["practical"]["title"]
        == "Untitled task from video — teacher to confirm"
    )
    assert result.template_data["generated_practical"][
        "title_source"
    ] == "untitled_from_video"


def test_bare_display_readings_dropped_not_presented():
    """Fault 3 (s50): sewing-machine display values 1 / 2.5 / 0
    -- unitless numbers naming no quantity -- are dropped,
    never presented as readings. A real reading WITH a unit
    (0.00 V) stays, and a named quantity with a stated value
    but a missing unit ("counts" 20) stays, labelled as a
    count."""
    payload = {
        # The voltage reading is a real instrument reading:
        # its voltmeter is part of the evidence (a unit-stated
        # value with no instrument measuring it is dropped
        # as unsupported -- see test_builder_evidence_gates).
        "apparatus": [
            {"name": "sewing machine"},
            {"name": "voltmeter"},
        ],
        "procedure_steps": [
            {
                "title": "Fold fabric",
                "narration": "Fold fabric.",
                "action": "translate",
            },
            {
                "title": "Sew fabric",
                "narration": "Sew fabric.",
                "action": "hold",
            },
        ],
        "readings": [
            {
                "label": "sewing machine display left value",
                "source": "seen", "unit": "", "value": 1.0,
            },
            {
                "label": "sewing machine display upper value",
                "source": "seen", "unit": "", "value": 2.5,
            },
            {
                "label": "sewing machine display lower value",
                "source": "seen", "unit": "", "value": 0.0,
            },
            {
                "label": "voltage",
                "source": "seen", "unit": "V", "value": 0.0,
            },
        ],
        "quantities": {"counts": {"value": 20}},
    }
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    junk = (
        "sewing machine display left value",
        "sewing machine display upper value",
        "sewing machine display lower value",
    )
    names = [r["name"] for r in result.recovered_readings]
    for name in junk:
        assert name not in names
    spec = result.template_data["observation_spec"]
    labels = [c["label"] for c in spec["columns"]]
    for name in junk:
        assert name not in labels
    assert "sewing machine display" not in str(spec["rows"])
    assert "display left value" not in (
        result.template_data["practical"]["outcome_spec"]
    )
    # The real unit-stated reading stays.
    voltage = next(r for r in result.recovered_readings if r["name"] == "voltage")
    assert voltage["value"] == 0.0 and voltage["unit"] == "V"
    assert "voltage" in labels
    assert spec["rows"] == [{"voltage": 0.0}]
    # The count quantity stays, labelled as a count (a
    # legitimate unitless reading, not a missing unit).
    counts = next(r for r in result.recovered_readings if r["name"] == "counts")
    assert counts["value"] == 20 and counts["unit"] == "count"
    assert "labelled as a count" in counts["note"]
    flags = result.template_data["generated_practical"]["reading_flags"]
    assert "counts" in flags["count_readings"]
    assert "counts" not in flags["unitless_readings"]
    # The dropped readings are recorded, warned about, and
    # listed as not recovered -- never silently dropped.
    assert list(flags["dropped_bare_display_readings"]) == list(junk)
    assert any("dropped" in w for w in result.warnings)
    assert any(
        "dropped" in item and "display" in item
        for item in result.not_recovered
    )
    assert "were dropped" in spec["precision_notes"]


def test_legacy_provenance_normalised_on_load():
    # An older saved practical carries "CLAUDE-ASSISTED ANALYSIS"
    # as its stored provenance; it must never reach a screen or a
    # record again — loading normalises it to the neutral wording.
    result = build_generated_practical(
        _density_payload(provenance="CLAUDE-ASSISTED ANALYSIS"),
        source_name="density-demo.mp4",
        withheld_library_keys=("density",),
    )
    assert result.status == "ok", result.reasons
    assert result.provenance == "ASSISTED ANALYSIS"
    assert "CLAUDE" not in result.provenance
    assert result.template_data["generated_practical"]["provenance"] == (
        "ASSISTED ANALYSIS"
    )
