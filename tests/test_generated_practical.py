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

    # Apparatus de-duplicated; materials are consumables AND kept
    # separately in the metadata.
    apparatus = _apparatus_by_name(data)
    assert apparatus["beaker"]["quantity"] == 2
    assert "1000 cm3" in apparatus["beaker"]["specification"]
    assert "wide" in apparatus["beaker"]["specification"]
    assert apparatus["spring balance"]["specification"] == "0-5 N"
    assert apparatus["water"]["consumable"] is True
    assert apparatus["liquid L"]["consumable"] is True
    assert {m["name"] for m in meta["materials"]} == {"water", "liquid L"}

    # No explicit title: a cautious generated title from the
    # apparatus actually seen; subject not invented.
    assert data["practical"]["title"].startswith("Generated practical")
    assert "retort stand with clamp" in data["practical"]["title"]
    assert data["practical"]["subject"] == "Teacher to confirm"
    assert meta["title_source"] == "derived_from_apparatus_seen_in_video"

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
        # Too thin: one apparatus item, no procedure.
        {"apparatus": [{"name": "beaker", "quantity": 1}],
         "sequence": "Pour the water. Read the scale.",
         "confidence": {"overall": 0.9}},
        _density_payload(sequence="", actions=[]),
        # Generic names identify nothing.
        {"apparatus": [{"name": "object"}, {"name": "equipment"}],
         "sequence": "Move the object. Read the scale.",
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


def test_transcript_is_procedure_fallback_and_readings_not_parsed():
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
    # The heard number is NOT parsed into a reading by this builder.
    assert result.recovered_readings == ()
    assert result.template_data["observation_spec"]["rows"] == []
    assert any("transcript" in item for item in result.not_recovered)
