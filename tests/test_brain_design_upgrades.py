"""Brain/design/completeness upgrades (Worker B).

Covers the random-20 evidence fixes:

- transcript cause-effect merge: narration-stated
  cause -> effect pairs are recovered deterministically
  with spans and merged into step cause_effect as
  recovered -- including transcript-only effects the frames
  never showed -- without overwriting review-corrected
  effects, and with the liquid-level guard intact;
- spoken readings: word-number masses ("two pounds" -> a
  wax mass in lb), spoken diagnostic quantities (psi,
  spoken decimals), and analysis-carried legible readings
  whose evidence span states the value surviving the
  builder gates;
- task-shaped design configurations (bench gantry, mobile
  base, overhead frame, floor station, projectile
  enclosure) with a capability manifest listing every
  required motion and whether the configuration supports
  it; the 250 mm/s speed limit stated plainly where it
  prevents true-speed execution, with a fitted
  demonstration mode offered -- the limit never raised;
- cannot-identify lists derived from the task's actual
  gaps (missing effects named by step, dropped readings,
  unmatched apparatus, unaccounted tests, design
  limitations) with no template filler;
- local fit proposals on every gapped build when the
  review is absent or silent, all permission-gated and
  guarded, deduped against review fits;
- the blueprint rendering the configuration, manifest,
  limitations and fitted alternatives plainly.
"""

from __future__ import annotations

from mimforge.blueprint import _design_configuration_html
from mimforge.design import (
    DESIGN_CONFIGURATIONS,
    SPEED_CAP_MM_S,
    capability_manifest,
    design_configuration_record,
    required_motions_for_text,
    select_design_configuration,
)
from mimforge.generated_practical import build_generated_practical
from mimforge.muse_stations import validate_design_payload
from mimforge.transcript_recovery import (
    recover_transcript_cause_effects,
    recover_transcript_values,
)


def _pendulum_analysis(**overrides):
    payload = {
        "practical_title": "Pendulum swings",
        "apparatus": [
            {"name": "pendulum bob"},
            {"name": "retort stand"},
            {"name": "stopwatch"},
        ],
        "procedure_steps": [
            {
                "title": "Release the bob",
                "narration": "Release the pendulum bob from the stand.",
                "action": "release",
                "apparatus_refs": ["pendulum bob"],
            },
            {
                "title": "Time the swings",
                "narration": "Time ten swings with the stopwatch.",
                "action": "read",
                "apparatus_refs": ["stopwatch"],
            },
        ],
    }
    payload.update(overrides)
    return payload


def _free_throw_analysis(**overrides):
    payload = {
        "practical_title": "Free throw shooting",
        "apparatus": [{"name": "basketball"}, {"name": "hoop"}],
        "procedure_steps": [
            {
                "title": "Hold the ball",
                "narration": "Hold the basketball with both hands.",
                "action": "grasp",
                "apparatus_refs": ["basketball"],
            },
            {
                "title": "Shoot the free throw",
                "narration": "Shoot the basketball toward the hoop.",
                "action": "release",
                "apparatus_refs": ["basketball", "hoop"],
            },
            {
                "title": "Watch the flight",
                "narration": "Watch the ball flight to the hoop.",
                "action": "hold",
                "apparatus_refs": ["basketball"],
            },
        ],
    }
    payload.update(overrides)
    return payload


# ------------------------------------------------- transcript cause-effect


def test_transcript_cause_effect_patterns_carry_spans():
    transcript = (
        "When you release the bob, it swings back and forth. "
        "Because we heated the water, it boils. "
        "Add the flour, then the mixture thickens. "
        "Then stir the mixture gently."
    )
    found = recover_transcript_cause_effects(transcript)
    effects = [item["effect"] for item in found]
    assert "It swings back and forth" in effects
    assert "It boils" in effects
    assert "The mixture thickens" in effects
    # "Then stir the mixture" is the next instruction, not
    # an effect: sequence never extracts as cause-effect.
    assert not any("stir" in effect.lower() for effect in effects)
    for item in found:
        assert item["span"] in transcript
        assert item["source"] == "transcript"


def test_transcript_only_effect_is_recovered_on_its_step():
    result = build_generated_practical(
        _pendulum_analysis(),
        transcript_text=(
            "When you release the bob, it swings back and forth."
        ),
    )
    assert result.status == "ok", result.reasons
    pair = result.cause_effect[0]
    assert pair["source"] == "recovered"
    assert pair["effect"] == "It swings back and forth"
    assert pair["evidence"].startswith("transcript states:")


def test_transcript_effect_beats_frame_only_effect():
    analysis = _pendulum_analysis()
    analysis["procedure_steps"][0]["effect"] = "the bob is stationary"
    result = build_generated_practical(
        analysis,
        transcript_text=(
            "When you release the bob, it swings back and forth."
        ),
    )
    assert result.status == "ok", result.reasons
    pair = result.cause_effect[0]
    assert pair["source"] == "recovered"
    assert pair["effect"] == "It swings back and forth"
    assert pair["evidence"].startswith("transcript states:")


def test_transcript_effect_never_overwrites_corrected_effect():
    analysis = {
        "practical_title": "Flame test",
        "apparatus": [{"name": "Bunsen burner"}, {"name": "sample"}],
        "procedure_steps": [
            {
                "title": "Heat the sample",
                "narration": "Heat the sample in the flame.",
                "action": "heat",
                "apparatus_refs": ["Bunsen burner"],
                "effect": "flame shows yellow colour",
                "review_corrected_effect": True,
            },
            {
                "title": "Record the colour",
                "narration": "Record the flame colour.",
                "action": "read",
                "apparatus_refs": [],
            },
        ],
    }
    result = build_generated_practical(
        analysis,
        transcript_text=(
            "When you heat the sample, the flame turns crimson."
        ),
    )
    assert result.status == "ok", result.reasons
    pair = result.cause_effect[0]
    assert pair["effect"] == "flame shows yellow colour"
    assert pair["evidence"] == "video analysis"


def test_liquid_level_transcript_effect_guarded_for_solids():
    analysis = {
        "practical_title": "Filling a tray with sand",
        "apparatus": [{"name": "tray"}, {"name": "jug"}],
        "materials": [{"name": "sand"}],
        "procedure_steps": [
            {
                "title": "Pour the sand",
                "narration": "Pour the sand into the tray.",
                "action": "pour",
                "apparatus_refs": ["tray"],
            },
            {
                "title": "Level the sand",
                "narration": "Level the sand surface in the tray.",
                "action": "translate",
                "apparatus_refs": ["tray"],
            },
        ],
    }
    result = build_generated_practical(
        analysis,
        transcript_text=(
            "When you pour the sand, the liquid level rises "
            "in the tray."
        ),
    )
    assert result.status == "ok", result.reasons
    for pair in result.cause_effect:
        assert "liquid level rises" not in pair["effect"].lower() or (
            pair["source"] != "recovered"
        )


# ------------------------------------------------------- spoken readings


def test_two_pounds_is_a_wax_mass_in_lb():
    found = recover_transcript_values(
        "We melt two pounds of wax in the saucepan."
    )
    readings = found["readings"]
    assert len(readings) == 1
    reading = readings[0]
    assert reading["label"] == "wax mass"
    assert reading["value"] == 2
    assert reading["unit"] == "lb"
    assert reading["span"] == "two pounds"


def test_spoken_diagnostic_quantities_recovered():
    found = recover_transcript_values(
        "The pressure reads 32 psi and the voltage is "
        "four point two volts. The scale shows forty-five "
        "degrees."
    )
    by_label = {r["label"]: r for r in found["readings"]}
    assert by_label["pressure"]["value"] == 32
    assert by_label["pressure"]["unit"] == "psi"
    assert by_label["voltage"]["value"] == 4.2
    assert by_label["voltage"]["unit"] == "V"
    assert any(
        r["value"] == 45 and r["unit"] == "°"
        for r in found["readings"]
    )
    for reading in found["readings"]:
        assert reading["span"]


def test_two_pounds_survives_into_built_readings():
    analysis = {
        "practical_title": "Making a wax candle",
        "apparatus": [{"name": "saucepan"}, {"name": "mould"}],
        "materials": [{"name": "wax"}],
        "procedure_steps": [
            {
                "title": "Melt the wax",
                "narration": "Melt the wax in the saucepan.",
                "action": "heat",
                "apparatus_refs": ["saucepan"],
            },
            {
                "title": "Pour into mould",
                "narration": "Pour the melted wax into the mould.",
                "action": "pour",
                "apparatus_refs": ["mould"],
            },
        ],
    }
    result = build_generated_practical(
        analysis,
        transcript_text="We melt two pounds of wax in the saucepan.",
    )
    assert result.status == "ok", result.reasons
    wax = [
        r for r in result.recovered_readings
        if r.get("name") == "wax mass"
    ]
    assert wax and wax[0]["value"] == 2.0 and wax[0]["unit"] == "lb"


def _legible_reading_analysis(with_span: bool):
    reading = {
        "name": "shooting distance",
        "value": 10,
        "unit": "ft",
    }
    if with_span:
        reading["span"] = "the on-screen table shows 10 ft"
    return {
        "practical_title": "Shooting practice",
        "apparatus": [{"name": "target"}],
        "procedure_steps": [
            {
                "title": "Aim at the target",
                "narration": "Aim at the target on the range.",
                "action": "hold",
                "apparatus_refs": ["target"],
            },
            {
                "title": "Take the shot",
                "narration": "Take the shot at the target.",
                "action": "release",
                "apparatus_refs": ["target"],
            },
        ],
        "readings": [reading],
    }


def test_legible_reading_with_span_survives_builder_gates():
    kept = build_generated_practical(
        _legible_reading_analysis(with_span=True)
    )
    assert kept.status == "ok", kept.reasons
    assert any(
        r.get("name") == "shooting distance" and r.get("value") == 10
        for r in kept.recovered_readings
    )
    dropped = build_generated_practical(
        _legible_reading_analysis(with_span=False)
    )
    assert dropped.status == "ok", dropped.reasons
    assert not any(
        r.get("name") == "shooting distance"
        for r in dropped.recovered_readings
    )
    # The dropped reading is named, never silently lost.
    assert any(
        "shooting distance" in item
        for item in dropped.cannot_identify
    )


# ------------------------------------------------- design configurations


def test_configuration_selection_per_task_type():
    cases = {
        "bench_gantry": "Heat the beaker and read the thermometer",
        "mobile_base": "Carry the carton down the warehouse aisle",
        "overhead_frame": "Replace the ceiling light fitting overhead",
        "floor_station": "Stretch on the exercise mat on the floor",
        "projectile_enclosure": "Shoot the free throw basketball",
    }
    for expected, text in cases.items():
        assert select_design_configuration(text) == expected, text
        record = design_configuration_record(text)
        assert record["configuration"] == expected


def test_capability_manifest_lists_required_motions():
    record = design_configuration_record(
        "Shoot the free throw basketball toward the hoop"
    )
    motions = {e["motion"]: e for e in record["capability_manifest"]}
    assert "launch_projectile" in record["required_motions"]
    assert motions["launch_projectile"]["required"] is True
    assert motions["launch_projectile"]["supported"] is True
    # Every required motion is listed -- none silently dropped.
    assert set(motions) == set(record["required_motions"])


def test_unsupported_required_motion_is_listed_not_dropped():
    manifest = capability_manifest(
        "bench_gantry", ["traverse_x", "launch_projectile"]
    )
    by_motion = {e["motion"]: e for e in manifest}
    assert by_motion["launch_projectile"]["supported"] is False
    assert "does not support" in by_motion["launch_projectile"]["note"]


def test_speed_cap_impossibility_stated_with_fitted_alternative():
    result = build_generated_practical(_free_throw_analysis())
    assert result.status == "ok", result.reasons
    assert result.design_configuration == "projectile_enclosure"
    limitations = " ".join(result.physical_limitations)
    assert "250 mm/s" in limitations
    assert "cannot reproduce the launch at true speed" in limitations
    alternatives = " ".join(result.fitted_alternatives)
    assert "demonstration mode" in alternatives.lower()
    assert "teacher approval" in alternatives.lower()
    # The cap is never raised anywhere in the record.
    metadata = result.template_data["generated_practical"]
    assert metadata["speed_cap_mm_s"] == SPEED_CAP_MM_S == 250.0
    assert metadata["design_configuration"] == "projectile_enclosure"
    assert metadata["capability_manifest"]
    assert metadata["physical_limitations"]
    assert metadata["fitted_alternatives"]
    # The demonstration mode is offered as a permission-gated fit.
    demo = [
        f for f in result.fit_proposals
        if f["id"] == "fit-local-demonstration-mode"
    ]
    assert demo and demo[0]["status"] == "pending"


def test_approved_demonstration_mode_enters_labelled_fitted():
    result = build_generated_practical(
        _free_throw_analysis(),
        approved_fit_ids=["fit-local-demonstration-mode"],
    )
    assert result.status == "ok", result.reasons
    titles = [s["title"] for s in result.template_data["steps"]]
    assert "Demonstration mode — scaled launch" in titles
    fitted_pairs = [
        c for c in result.cause_effect if c["source"] == "fitted"
    ]
    assert fitted_pairs
    assert "250 mm/s" in " ".join(result.physical_limitations)


def test_design_station_configuration_validated_against_catalogue():
    payload = {
        "modules": ["top_beam", "carriage"],
        "end_effector": "two_prong_gripper",
        "configuration": "mobile_base",
        "required_motions": ["travel_floor", "grip", "teleport"],
    }
    design, dropped = validate_design_payload(payload)
    assert design is not None
    assert design.configuration == "mobile_base"
    assert list(design.required_motions) == ["travel_floor", "grip"]
    assert dropped.get("required_motions") == 1
    manifest = {e["motion"]: e for e in design.capability_manifest}
    assert manifest["travel_floor"]["supported"] is True

    payload["configuration"] = "flying_gantry"
    design, dropped = validate_design_payload(payload)
    assert design is not None
    assert design.configuration == ""
    assert dropped.get("configuration") == 1


def test_station_bench_gantry_does_not_force_onto_projectile_task():
    design = {
        "modules": ["top_beam", "carriage"],
        "end_effector": "two_prong_gripper",
        "configuration": "bench_gantry",
    }
    result = build_generated_practical(
        _free_throw_analysis(), design=design
    )
    assert result.status == "ok", result.reasons
    assert result.design_configuration == "projectile_enclosure"
    assert result.template_data["generated_practical"][
        "design_selection_source"
    ] == "deterministic_from_task_evidence"


def test_station_catalogue_configuration_used_when_it_fits():
    analysis = {
        "practical_title": "Moving cartons in a warehouse",
        "apparatus": [{"name": "carton"}, {"name": "pallet"}],
        "procedure_steps": [
            {
                "title": "Pick up carton",
                "narration": "Pick up the carton from the pallet.",
                "action": "grasp",
                "apparatus_refs": ["carton", "pallet"],
            },
            {
                "title": "Carry down the aisle",
                "narration": "Carry the carton down the warehouse aisle.",
                "action": "translate",
                "apparatus_refs": ["carton"],
            },
        ],
    }
    design = {
        "modules": ["carriage", "controller"],
        "end_effector": "two_prong_gripper",
        "configuration": "mobile_base",
        "required_motions": ["travel_floor"],
    }
    result = build_generated_practical(analysis, design=design)
    assert result.status == "ok", result.reasons
    assert result.design_configuration == "mobile_base"
    assert result.template_data["generated_practical"][
        "design_selection_source"
    ] == "design_station_catalogue"


def test_required_motions_come_from_task_wording():
    motions = required_motions_for_text(
        "Pour the water and stir the mixture, then read the meter"
    )
    assert "pour" in motions
    assert "stir" in motions
    assert "measure" in motions
    assert "launch_projectile" not in motions


# ------------------------------------------------- cannot-identify lists


def test_cannot_identify_is_task_specific_no_template_filler():
    analysis = {
        "practical_title": "Sorting wooden blocks",
        "apparatus": [{"name": "sorting tray"}],
        "materials": [{"name": "wooden blocks"}],
        "procedure_steps": [
            {
                "title": "Sort the blocks",
                "narration": "Sort the wooden blocks by size in the tray.",
                "action": "translate",
                "apparatus_refs": ["sorting tray"],
            },
            {
                "title": "Stack the blocks",
                "narration": "Stack the sorted blocks in piles.",
                "action": "place",
                "apparatus_refs": ["sorting tray"],
            },
        ],
    }
    result = build_generated_practical(analysis)
    assert result.status == "ok", result.reasons
    joined = " ".join(result.cannot_identify).lower()
    # No readings, no tracked motion, no syllabus tie: the
    # template filler items do not appear.
    assert "syllabus" not in joined
    assert "tolerance band" not in joined
    assert "worked result" not in joined
    # The task's actual gaps are named: missing effects by
    # step title, missing measured quantities, hazards.
    assert "effect for step 1 (sort the blocks)" in joined
    assert "measured quantities" in joined
    assert "hazards" in joined


def test_cannot_identify_names_unmatched_apparatus():
    analysis = _pendulum_analysis()
    # Filming gear named as apparatus is dropped by the
    # builder; the cannot-identify list names it as
    # apparatus the build could not carry.
    analysis["apparatus"].append({"name": "camera tripod"})
    result = build_generated_practical(analysis)
    assert result.status == "ok", result.reasons
    assert any(
        "camera tripod" in item
        for item in result.cannot_identify
    )


# ------------------------------------------------------- local fit proposals


def test_local_fits_generated_when_review_absent():
    analysis = {
        "practical_title": "Making a wax candle",
        "apparatus": [{"name": "saucepan"}, {"name": "mould"}],
        "materials": [{"name": "wax"}],
        "procedure_steps": [
            {
                "title": "Melt the wax",
                "narration": "Melt the wax in the saucepan.",
                "action": "heat",
                "apparatus_refs": ["saucepan"],
            },
            {
                "title": "Pour into mould",
                "narration": "Pour the melted wax into the mould.",
                "action": "pour",
                "apparatus_refs": ["mould"],
            },
        ],
    }
    result = build_generated_practical(analysis)
    assert result.status == "ok", result.reasons
    assert result.fit_proposals
    assert all(
        f["status"] == "pending" for f in result.fit_proposals
    )
    kinds = {f["kind"] for f in result.fit_proposals}
    # A hazard with a referent (saucepan / melted wax) and
    # guarded effect fits are offered locally.
    assert "hazard" in kinds
    assert "effect" in kinds
    # Nothing fitted enters the practical unapproved.
    assert result.fitted_items == ()


def test_local_effect_fit_is_guarded_for_solids():
    analysis = {
        "practical_title": "Filling a tray with sand",
        "apparatus": [{"name": "tray"}],
        "materials": [{"name": "sand"}],
        "procedure_steps": [
            {
                "title": "Pour the sand",
                "narration": "Pour the sand into the tray.",
                "action": "pour",
                "apparatus_refs": ["tray"],
            },
            {
                "title": "Smooth the sand",
                "narration": "Smooth the sand surface.",
                "action": "translate",
                "apparatus_refs": ["tray"],
            },
        ],
    }
    result = build_generated_practical(analysis)
    assert result.status == "ok", result.reasons
    for fit in result.fit_proposals:
        assert "liquid level" not in str(
            fit.get("display") or ""
        ).lower()


def test_local_test_fit_for_signalled_missing_test():
    analysis = {
        "practical_title": "Flame tests",
        "apparatus": [{"name": "Bunsen burner"}, {"name": "samples"}],
        "procedure_steps": [
            {
                "title": "Heat the first sample",
                "narration": "Heat the first sample in the Bunsen flame.",
                "action": "heat",
                "apparatus_refs": ["Bunsen burner"],
            },
            {
                "title": "Record the result",
                "narration": "Record the result in the table.",
                "action": "read",
                "apparatus_refs": [],
            },
        ],
    }
    result = build_generated_practical(
        analysis,
        transcript_text=(
            "We will do two tests with the flame. Heat the "
            "first sample in the flame."
        ),
    )
    assert result.status == "ok", result.reasons
    test_fits = [
        f for f in result.fit_proposals if f["kind"] == "test"
    ]
    assert test_fits, result.fit_proposals
    assert test_fits[0]["status"] == "pending"


def test_local_reading_fit_carries_spoken_span_basis():
    analysis = _legible_reading_analysis(with_span=False)
    result = build_generated_practical(
        analysis,
        transcript_text=(
            "Aim at the target. The target stands at 10 on "
            "the range. Take the shot."
        ),
    )
    assert result.status == "ok", result.reasons
    reading_fits = [
        f for f in result.fit_proposals if f["kind"] == "reading"
    ]
    assert reading_fits
    assert "10" in reading_fits[0]["rationale"]
    assert reading_fits[0]["item"]["value"] == 10.0


def test_declined_review_fit_is_not_resurrected_locally():
    analysis = {
        "practical_title": "Making a wax candle",
        "apparatus": [{"name": "saucepan"}, {"name": "mould"}],
        "materials": [{"name": "wax"}],
        "procedure_steps": [
            {
                "title": "Melt the wax",
                "narration": "Melt the wax in the saucepan.",
                "action": "heat",
                "apparatus_refs": ["saucepan"],
            },
            {
                "title": "Pour into mould",
                "narration": "Pour the melted wax into the mould.",
                "action": "pour",
                "apparatus_refs": ["mould"],
            },
        ],
    }
    declined = {
        "id": "fit-hazard-hot",
        "kind": "hazard",
        "target": "hazard: hot liquid or surface — scalds and burns",
        "item": {"hazard": "hot liquid or surface — scalds and burns"},
        "rationale": "Saucepan of melted wax; not recorded",
        "confidence": 0.8,
        "status": "declined",
    }
    result = build_generated_practical(
        analysis, fit_proposals=[declined]
    )
    assert result.status == "ok", result.reasons
    hot_fits = [
        f for f in result.fit_proposals
        if "hot liquid" in str(f.get("target") or "")
    ]
    assert len(hot_fits) == 1
    assert hot_fits[0]["status"] == "declined"


# ------------------------------------------------------------- blueprint


def test_blueprint_renders_configuration_manifest_and_limitations():
    result = build_generated_practical(_free_throw_analysis())
    assert result.status == "ok", result.reasons
    html = _design_configuration_html(result.template_data)
    assert "DESIGN CONFIGURATION" in html
    assert "Projectile enclosure" in html
    assert "launch a projectile" in html
    assert "SUPPORTED" in html
    assert "PHYSICAL LIMITATIONS" in html
    assert "250 mm/s" in html
    assert "true speed" in html
    assert "FITTED ALTERNATIVES" in html
    assert "demonstration mode" in html.lower()
    # Working screens never name the model or the service.
    assert "Muse" not in html
    assert " AI " not in html


def test_blueprint_configuration_block_absent_for_library_template():
    assert _design_configuration_html({"practical": {}}) == ""
    assert _design_configuration_html({}) == ""


def test_full_blueprint_renders_configuration_and_stays_neutral():
    """The whole exported document carries the design
    configuration section and names no model or service."""
    import re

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

    result = build_generated_practical(
        _free_throw_analysis(),
        transcript_text=(
            "When you release the ball, it travels through "
            "the air toward the hoop."
        ),
    )
    assert result.status == "ok", result.reasons
    template_data = result.template_data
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
    document = blueprint.build_blueprint_html(
        project_title="Free throw",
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
        manifest=manifest_from_design(
            params,
            template_data=template_data,
            include_suspended_load=includes_suspended_load(
                template_data
            ),
        ),
        task_plans=[],
    )
    assert "DESIGN CONFIGURATION" in document
    assert "Projectile enclosure" in document
    assert "PHYSICAL LIMITATIONS" in document
    assert "250 mm/s" in document
    assert "FITTED ALTERNATIVES" in document
    assert "demonstration mode" in document.lower()
    # Neutral wording on the working surface: scan the
    # visible text (script blocks carry minified library
    # code whose class names are not wording).
    visible = re.sub(
        r"<script.*?</script>", "", document, flags=re.DOTALL
    )
    for pattern in (r"\bmuse\b", r"\bclaude\b", r"\bai\b"):
        assert not re.search(pattern, visible, re.IGNORECASE), (
            pattern
        )


def test_catalogue_covers_all_five_configurations():
    assert set(DESIGN_CONFIGURATIONS) == {
        "bench_gantry",
        "mobile_base",
        "overhead_frame",
        "floor_station",
        "projectile_enclosure",
    }
