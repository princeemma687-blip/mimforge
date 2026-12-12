"""Cause-effect extraction + simulation alignment (Worker 12).

Every procedure action carries an explicit cause -> effect:
the cause is the step's own action wording; the effect is the
visible change the video evidence states (wording, a
recovered reading, or a library template's expected
observation), a teacher-confirm inference from the action
wording plus the apparatus alone, or absent -- never invented.
The 3D demo shows the chain per step, in the video's order,
and the alignment record states sequence / apparatus /
measured-behaviour coverage as fractions of what was
recovered, with unrecovered items listed -- never a bare
"100%".
"""

from __future__ import annotations

import pytest

from mimforge.blueprint3d import demo_spec_for_template
from mimforge.design import GantryParameters
from mimforge.generated_practical import build_generated_practical
from mimforge.identification import (
    CauseEffect,
    cause_effect_for_step,
    cause_effect_summary,
    extract_cause_effect,
)
from mimforge.templates import load_template_data, template_from_data

PARAMS = GantryParameters(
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


def _demo_spec(key: str) -> dict:
    from mimforge.blueprint3d import scene_spec_from_params

    template = load_template_data(key)
    return scene_spec_from_params(
        PARAMS,
        scene_props=template.get("scene_props"),
        template_data=template,
    )


# ------------------------------------------------------- extraction: recovered


def test_spring_extends_further_is_recovered_from_wording():
    pair = extract_cause_effect(
        title="Add mass to increase to 1.0 N",
        wording="Hands place a mass on hanger, spring extends further",
    )
    assert pair.source == "recovered"
    assert pair.cause == "Add mass to increase to 1.0 N"
    assert pair.effect == "Spring extends further"


def test_table_update_is_recovered_from_wording():
    pair = extract_cause_effect(
        title="Record extension for 1.0 N",
        wording="Table updates to show 3 cm extension",
        readings=(
            {"name": "Extension at 1.0 N", "value": 3.0, "unit": "cm"},
        ),
    )
    assert pair.source == "recovered"
    assert pair.effect == "Table updates to show 3 cm extension"


def test_bubbles_and_cloudy_mixture_are_recovered():
    assert extract_cause_effect(
        title="Place electrodes and power",
        wording="two metal spoons placed in solution and connected "
        "to battery, bubbles form on spoon",
    ).effect == "Bubbles form on spoon"
    assert extract_cause_effect(
        title="Stir mixture",
        wording="stirred with metal spoon until cloudy",
    ).effect == "The mixture turns cloudy"


def test_meters_return_to_zero_is_recovered():
    pair = extract_cause_effect(
        title="Disconnect and reposition",
        wording="Release contact, meters return to zero, "
        "reposition clips for different length",
    )
    assert pair.source == "recovered"
    assert pair.effect == "Meters return to zero"


def test_oscillation_is_recovered_with_grammar():
    pair = extract_cause_effect(
        title="Observe oscillation",
        wording="Watch suspended blue block oscillate and rotate "
        "under counter",
        apparatus_refs=("pendulum bob",),
    )
    assert pair.source == "recovered"
    assert pair.effect == "Block oscillates"


def test_reading_links_by_quantity_name_not_position():
    # The reading links because the wording names "extension";
    # a step that names no quantity links nothing, even when
    # readings exist -- position is never used to guess.
    linked = extract_cause_effect(
        title="Record initial extension with hanger",
        wording="Spring with mass hanger positioned by ruler, "
        "table shows 0.5 N gives 1 cm extension",
        readings=(
            {"name": "Extension at 0.5 N", "value": 1.0, "unit": "cm"},
        ),
    )
    assert linked.source == "recovered"
    assert linked.effect == "The reading is Extension at 0.5 N = 1 cm"
    unlinked = extract_cause_effect(
        title="Record weights on table",
        wording="Write weight in air, in water and in kerosene "
        "for 50g, 100g, 150g masses on whiteboard",
        readings=(
            {"name": "Refractive index", "value": 1.5, "unit": ""},
        ),
    )
    # The refractive-index reading names no quantity this step
    # names, so nothing links -- even though a reading exists.
    # The write-down inference fires instead, teacher-confirm.
    assert unlinked.source == "teacher_confirm"
    assert "written down" in unlinked.effect


def test_displayed_value_is_recovered_without_the_action_verb():
    pair = extract_cause_effect(
        title="Show voltmeter",
        wording="Show digital school meter displaying 0.00 with "
        "holders in foreground",
    )
    assert pair.source == "recovered"
    # The clause starts at the device, not at "Show".
    assert pair.effect == "Meter displaying 0.00"


def test_library_step_effect_is_its_expected_observation():
    pair = cause_effect_for_step(
        {
            "title": "Displace and release without a push",
            "narration": "Displace the bob through a small angle, "
            "about ten degrees, and release it without pushing, "
            "so it swings in one plane.",
            "motion_primitives": [{"type": "release"}],
            "expected_observation": "Planar swing at small amplitude.",
        }
    )
    assert pair["source"] == "recovered"
    assert pair["effect"] == "Planar swing at small amplitude"
    assert pair["cause"] == "Displace and release without a push"


def test_generic_teacher_confirm_placeholder_is_not_an_effect():
    pair = cause_effect_for_step(
        {
            "title": "Hold the mass still",
            "narration": "The mass is held still while the person "
            "observes it.",
            "motion_primitives": [{"type": "hold"}],
            "expected_observation": "Teacher to confirm what "
            "should be observed at this step; it was not "
            "recovered from the video analysis.",
        }
    )
    # The placeholder states nothing about the step's effect,
    # and a bare hold names no change: absent, not the
    # placeholder text.
    assert pair["source"] == "absent"
    assert pair["effect"] == ""


# --------------------------------------------- extraction: teacher-confirm


@pytest.mark.parametrize(
    "title,wording,refs,effect",
    [
        (
            "Pour water into beaker",
            "clear liquid poured into graduated beaker",
            ("beaker",),
            "The liquid level rises in the receiving vessel",
        ),
        (
            "Immerse weight in kerosene and read balance",
            "Lower beaker or weight so weight is submerged in "
            "brown liquid, observe spring balance reading",
            ("spring balance", "beaker"),
            "The apparent weight falls — upthrust acts on the "
            "immersed weight",
        ),
        (
            "Heat for thirty minutes",
            "Time for thirty minutes",
            ("immersion heater", "beaker"),
            "The temperature rises",
        ),
        (
            "Release to test balance",
            "hands removed and rule left to balance on pivot",
            ("metre rule", "pivot"),
            "The rule balances or tips on the pivot",
        ),
        (
            "Suspend weight from spring balance",
            "Attach metal weight to hook of clamped spring balance",
            ("spring balance",),
            "The weight hangs from the balance",
        ),
        (
            "Add mass to increase to 1.5 N",
            "Hands place further mass on hanger",
            ("helical spring",),
            "The spring extends further",
        ),
    ],
)
def test_inferred_effect_is_teacher_confirm(title, wording, refs, effect):
    pair = extract_cause_effect(
        title=title, wording=wording, apparatus_refs=refs
    )
    assert pair.source == "teacher_confirm"
    assert pair.effect == effect


def test_hang_on_a_balance_is_not_a_spring_extension():
    # The add-mass rule must not swallow the hang rule: hanging
    # a mass on a balance hangs it, it does not extend a spring.
    pair = extract_cause_effect(
        title="Hang mass on spring balance",
        wording="hand attaches small mass to hook of spring "
        "balance on stand and releases it to hang",
        apparatus_refs=("spring balance",),
    )
    assert pair.effect == "The weight hangs from the balance"


# --------------------------------------------------------- extraction: absent


@pytest.mark.parametrize(
    "title,wording",
    [
        (
            "Explain instructions on board",
            "Person points to and discusses handwritten practical "
            "instructions on whiteboard",
        ),
        (
            "Show drawn rectangle",
            "Paper pinned to board shows hand-drawn rectangle "
            "labeled A, B, C with line below",
        ),
        (
            "Handle ruler on paper",
            "hands position blue ruler on paper next to beaker",
        ),
    ],
)
def test_show_and_explain_steps_have_no_effect(title, wording):
    pair = extract_cause_effect(title=title, wording=wording)
    assert pair.source == "absent"
    assert pair.effect == ""
    assert pair.cause == title


def test_no_cause_is_absent():
    pair = extract_cause_effect()
    assert pair == CauseEffect(cause="", effect="", source="absent")


def test_reading_link_takes_the_unique_best_not_the_first():
    # "Immerse in kerosene" must link the kerosene weight, not
    # the air weight that happens to come first.
    pair = extract_cause_effect(
        action="read",
        title="Immerse weight in kerosene and read balance",
        wording="Lower beaker or weight so weight is submerged "
        "in brown liquid, observe spring balance reading",
        readings=(
            {"name": "weight_air_N", "value": 1.0, "unit": "N"},
            {"name": "weight_water_N", "value": 0.87, "unit": "N"},
            {"name": "weight_kerosene_N", "value": 0.9, "unit": "N"},
        ),
    )
    assert pair.source == "recovered"
    assert pair.effect == "The reading is weight_kerosene_N = 0.9 N"


def test_reading_link_uses_the_number_in_the_wording():
    # "for 200g mass" names the 200 g reading, not the 50 g one.
    pair = extract_cause_effect(
        action="read",
        title="Repeat with larger mass",
        wording="Attach weight and read spring balance in air "
        "again for 200g mass",
        readings=(
            {"name": "Mass 50 W1", "value": 1.0, "unit": "N"},
            {"name": "Mass 200 W1", "value": 4.0, "unit": "N"},
        ),
    )
    assert pair.source == "recovered"
    assert pair.effect == "The reading is Mass 200 W1 = 4 N"


def test_tied_readings_link_nothing():
    # The step records several weights; linking one of them
    # would guess which value belongs to this step.
    pair = extract_cause_effect(
        action="read",
        title="Record weights on table",
        wording="Write weight in air, in water and in kerosene "
        "for 50g, 100g, 150g masses on whiteboard",
        readings=(
            {"name": "Mass 50 W1", "value": 1.0, "unit": "N"},
            {"name": "Mass 100 W1", "value": 2.0, "unit": "N"},
            {"name": "Mass 150 W1", "value": 3.0, "unit": "N"},
        ),
    )
    assert pair.source == "teacher_confirm"
    assert "written down" in pair.effect


def test_qualifier_words_never_link_a_reading():
    # "Read final temperature" must not link "joulemeter
    # final" on the word "final" -- no temperature reading
    # was recovered for this step.
    pair = extract_cause_effect(
        action="read",
        title="Read final temperature",
        wording="Read final temperature of the oil",
        readings=(
            {"name": "joulemeter final", "value": 87258.0, "unit": "J"},
            {"name": "energy", "value": 87258.0, "unit": "J"},
        ),
    )
    assert pair.source == "absent"
    assert pair.effect == ""


def test_only_a_reading_step_may_link_a_reading():
    # Wrapping the beaker mentions "energy" in passing, but
    # the step takes no reading -- it must not claim the
    # energy value.
    pair = extract_cause_effect(
        title="Wrap beaker in insulating foam",
        wording="Wrap beaker in insulating foam to reduce "
        "thermal energy transfer",
        readings=(
            {"name": "energy", "value": 87258.0, "unit": "J"},
        ),
    )
    assert pair.source == "absent"


def test_unitless_reading_is_shown_without_a_unit():
    pair = extract_cause_effect(
        action="read",
        title="Add oil and record mass",
        wording="Add oil to beaker, diagram shows 950.00",
        readings=(
            {"name": "oil mass", "value": 950.0, "unit": "unspecified"},
        ),
    )
    assert pair.source == "recovered"
    assert pair.effect == "The reading is oil mass = 950"
    assert "unspecified" not in pair.effect


def test_summary_counts_sources():
    items = [
        {"source": "recovered"},
        {"source": "recovered"},
        {"source": "teacher_confirm"},
        {"source": "absent"},
    ]
    assert cause_effect_summary(items) == {
        "total": 4,
        "recovered": 2,
        "fitted": 0,
        "teacher_confirm": 1,
        "absent": 1,
    }


# ------------------------------------------------------------- generated build


_HOOKE_ANALYSIS = {
    "practical_title": "Hooke's law",
    "subject": "Physics",
    "apparatus": [
        {"name": "retort stand"},
        {"name": "helical spring"},
        {"name": "ruler"},
        {"name": "mass hanger with slotted masses"},
    ],
    "materials": [],
    "actions": [
        {"label": "read", "t_seconds": 1.0},
        {"label": "grasp", "t_seconds": 8.0},
        {"label": "release", "t_seconds": 10.0},
        {"label": "read", "t_seconds": 15.0},
    ],
    "sequence": "A spring is hung from a clamp with a ruler "
    "alongside and a mass hanger attached. Masses are added "
    "stepwise to increase force, the spring stretches further "
    "each time, and extension values are recorded in a Force "
    "vs Extension table.",
    "procedure_steps": [
        {
            "action": "read",
            "title": "Record initial extension with hanger",
            "detail": "Spring with mass hanger positioned by "
            "ruler, table shows 0.5 N gives 1 cm extension",
        },
        {
            "action": "grasp",
            "title": "Add mass to increase to 1.0 N",
            "detail": "Hands place a mass on hanger, spring "
            "extends further",
        },
        {
            "action": "read",
            "title": "Record extension for 1.0 N",
            "detail": "Table updates to show 3 cm extension",
        },
    ],
    "readings": [
        {"label": "Extension at 0.5 N", "unit": "cm", "value": 1.0},
        {"label": "Extension at 1.0 N", "unit": "cm", "value": 3.0},
    ],
    "quantities": {
        "Extension": {"unit": "cm", "value": 3.0},
        "Force": {"unit": "N", "value": 1.0},
    },
    "measured_quantities": [
        {"name": "Extension", "unit": "cm",
         "role": "dependent variable measured with ruler"},
    ],
    "variation_axes": [
        {"name": "Force", "unit": "N", "values_seen": [0.5, 1.0]}
    ],
    "confidence": {"overall": 0.9, "apparatus": 0.9},
}


def test_generated_steps_carry_cause_effect_in_order():
    result = build_generated_practical(_HOOKE_ANALYSIS)
    assert result.status == "ok"
    steps = result.template_data["steps"]
    assert len(steps) == 3
    assert [s["cause_effect"]["cause"] for s in steps] == [
        "Record initial extension with hanger",
        "Add mass to increase to 1.0 N",
        "Record extension for 1.0 N",
    ]
    assert [s["cause_effect"]["source"] for s in steps] == [
        "recovered",
        "recovered",
        "recovered",
    ]
    assert steps[1]["cause_effect"]["effect"] == (
        "Spring extends further"
    )
    assert steps[2]["cause_effect"]["effect"] == (
        "Table updates to show 3 cm extension"
    )
    # The template contract still passes with the new key.
    template_from_data(result.template_data)
    assert result.cause_effect == tuple(
        s["cause_effect"] for s in steps
    )


def test_generated_alignment_is_fractions_not_a_fake_100():
    result = build_generated_practical(_HOOKE_ANALYSIS)
    alignment = result.alignment_record
    assert alignment["sequence_match"]["coverage"] == "3/3"
    assert alignment["apparatus_match"]["coverage"] == "4/4"
    assert alignment["measured_behaviour_match"]["coverage"] == "4/4"
    assert alignment["sequence_match"]["unmatched"] == []
    assert alignment["apparatus_match"]["unmatched"] == []
    assert alignment["measured_behaviour_match"]["unmatched"] == []
    assert "100%" not in alignment["overall"]
    assert alignment["overall"].startswith(
        "ALIGNED ON RECOVERED EVIDENCE: 11 of 11"
    )
    metadata = result.template_data["generated_practical"]
    assert metadata["alignment"] == alignment
    assert metadata["cause_effect"]["coverage"] == {
        "total": 3,
        "recovered": 3,
        "fitted": 0,
        "teacher_confirm": 0,
        "absent": 0,
    }


def test_alignment_lists_unrecovered_items():
    analysis = dict(_HOOKE_ANALYSIS)
    # A dropped apparatus item (no quantity) and a procedure
    # list longer than the step cap both surface as unmatched.
    analysis["apparatus"] = list(_HOOKE_ANALYSIS["apparatus"]) + [
        {"name": "stopwatch", "quantity": 0},
    ]
    analysis["procedure_steps"] = [
        {"action": "read", "title": f"Step {n}",
         "detail": "Read the ruler and note the extension."}
        for n in range(1, 26)
    ]
    result = build_generated_practical(analysis)
    assert result.status == "ok"
    alignment = result.alignment_record
    assert alignment["sequence_match"]["matched"] == 24
    assert alignment["sequence_match"]["of"] == 25
    assert alignment["sequence_match"]["unmatched"] == ["Step 25"]
    assert "stopwatch" in alignment["apparatus_match"]["unmatched"]
    assert "100%" not in alignment["overall"]


def test_alignment_with_no_readings_is_not_a_percentage():
    analysis = dict(_HOOKE_ANALYSIS)
    analysis["readings"] = []
    analysis["quantities"] = {}
    analysis["measured_quantities"] = []
    result = build_generated_practical(analysis)
    assert result.status == "ok"
    behaviour = result.alignment_record["measured_behaviour_match"]
    assert behaviour["coverage"] == "0/0"
    assert behaviour["note"].startswith(
        "No measured behaviour was recovered"
    )
    assert "100%" not in result.alignment_record["overall"]


def test_refused_practical_carries_no_cause_effect():
    result = build_generated_practical(None)
    assert result.status == "refused"
    assert result.cause_effect == ()
    assert result.alignment_record == {}


# ------------------------------------------------------------------- demos


def test_generated_demo_shows_the_chain_in_video_order():
    from mimforge.blueprint3d import scene_spec_from_params

    result = build_generated_practical(_HOOKE_ANALYSIS)
    assert result.status == "ok"
    spec = scene_spec_from_params(
        PARAMS,
        scene_props=result.template_data.get("scene_props"),
        template_data=result.template_data,
    )
    demo = demo_spec_for_template(result.template_data, spec)
    assert demo is not None
    steps = demo["steps"]
    assert len(steps) == 3
    # Same order as the video's procedure.
    assert [s["label"] for s in steps] == [
        "Record initial extension with hanger",
        "Add mass to increase to 1.0 N",
        "Record extension for 1.0 N",
    ]
    for step in steps:
        readouts = step["readouts"]
        assert readouts["CAUSE"]
        assert readouts["EFFECT"]
    assert steps[1]["readouts"]["CAUSE"] == (
        "Add mass to increase to 1.0 N"
    )
    assert steps[1]["readouts"]["EFFECT"] == (
        "Spring extends further (recovered from the video)"
    )
    assert steps[2]["readouts"]["EFFECT"] == (
        "Table updates to show 3 cm extension "
        "(recovered from the video)"
    )


def test_generated_demo_labels_absent_effects_honestly():
    analysis = dict(_HOOKE_ANALYSIS)
    analysis["procedure_steps"] = [
        {
            "action": "read",
            "title": "Explain instructions on board",
            "detail": "Person points to and discusses handwritten "
            "practical instructions on whiteboard",
        },
        {
            "action": "grasp",
            "title": "Add mass to increase to 1.0 N",
            "detail": "Hands place a mass on hanger, spring "
            "extends further",
        },
    ]
    result = build_generated_practical(analysis)
    assert result.status == "ok"
    from mimforge.blueprint3d import scene_spec_from_params

    spec = scene_spec_from_params(
        PARAMS,
        scene_props=result.template_data.get("scene_props"),
        template_data=result.template_data,
    )
    demo = demo_spec_for_template(result.template_data, spec)
    first = demo["steps"][0]["readouts"]
    assert first["EFFECT"] == "Not recovered — teacher to confirm"
    assert demo["steps"][1]["readouts"]["EFFECT"].endswith(
        "(recovered from the video)"
    )


@pytest.mark.parametrize(
    "key",
    ("hooke", "moments", "titration", "electrolysis",
     "pendulum", "density", "optics"),
)
def test_library_demo_steps_name_cause_and_effect(key):
    spec = _demo_spec(key)
    assert spec["demo"]["steps"], key
    for step in spec["demo"]["steps"]:
        readouts = step["readouts"]
        assert readouts.get("CAUSE"), (key, step["label"])
        assert readouts.get("EFFECT"), (key, step["label"])


def test_library_demo_chains_match_the_animated_change():
    hooke = _demo_spec("hooke")["demo"]["steps"]
    assert hooke[1]["readouts"]["CAUSE"] == "Add 100 g load"
    assert hooke[1]["readouts"]["EFFECT"].startswith(
        "Spring extends to"
    )
    pendulum = _demo_spec("pendulum")["demo"]["steps"]
    assert pendulum[0]["readouts"]["CAUSE"] == (
        "Displace the bob a small angle and release it"
    )
    assert pendulum[0]["readouts"]["EFFECT"].startswith("Bob swings")
    titration = _demo_spec("titration")["demo"]["steps"]
    assert titration[2]["readouts"]["EFFECT"] == (
        "Titre reaches 24.60 cm3; stays colourless"
    )
    density = _demo_spec("density")["demo"]["steps"]
    assert density[1]["readouts"]["EFFECT"].startswith(
        "Apparent weight falls to"
    )


# -------------------------------------------------------------- simulation


def test_simulation_result_carries_its_causal_chain():
    from mimforge.design import GantryParameters as Params
    from mimforge.simulation import simulate_suspension

    result = simulate_suspension(
        Params(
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
        ),
        length_m=0.9,
        release_deg=10.0,
        world_constant=9.81,
        duration_s=4.0,
    )
    pair = result.cause_effect
    assert pair["cause"] == "Release the load from 10°"
    assert pair["effect"] == (
        f"The load swings with period {result.period_s:.2f} s"
    )
    assert pair["source"] == "simulated"
    assert result.engine in ("mujoco", "rk4-ode-fallback")
