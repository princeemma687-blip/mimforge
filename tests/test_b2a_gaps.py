"""Stage B2a tests: gaps 4 + 6 and structural fixes 1 + 2.

- FIX 1: the robot station rule accounts for the deck radius,
  so every valid height stations clear of the bench.
- FIX 2: a servo-gate / clamp gantry carries no spool drum or
  release gate, and wiring / assembly / BOM follow the parts.
- GAP 6: task plans are built from the manifest's own
  primitives (delivery.build_task_plan).
- GAP 4: per-template demo animations + a live inspector in
  the blueprint 3D section, with the inspector's JavaScript
  checked in Node against the Python arithmetic for every
  control combination.
"""

from __future__ import annotations

import itertools
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from mimforge.assembly import build_assembly_plan
from mimforge.blueprint import _SCENE_SCRIPT, _scene_section_html
from mimforge.blueprint3d import (
    INSPECTOR_SCRIPT,
    demo_spec_for_template,
    inspector_compute,
    inspector_spec_for_template,
    practical_key_for_template,
    scene_spec_from_params,
)
from mimforge.bom import PartsDB, generate_bom
from mimforge.delivery import (
    DeliveryError,
    bom_payload,
    build_task_plan,
    package_files,
)
from mimforge.design import GantryParameters, build_gantry, uses_spool_drum
from mimforge.generated_practical import build_generated_practical
from mimforge.manifest import manifest_from_design, validate_task_plan
from mimforge.robot_model import robot_proportions
from mimforge.templates import load_template_data
from mimforge.visuals import robot_layout
from mimforge.wiring import build_wiring_diagram

import proof_blueprints as _gen  # noqa: E402

HOOKE_PARAMS = GantryParameters(
    span_mm=700.0, height_mm=1100.0, section_mm=40.0,
    base_depth_mm=320.0, carriage_x_mm=0.0,
    suspension_range_mm=(300.0, 700.0),
)
MOMENTS_PARAMS = GantryParameters(
    span_mm=800.0, height_mm=1200.0, section_mm=40.0,
    base_depth_mm=340.0, carriage_x_mm=-100.0,
    suspension_range_mm=(350.0, 650.0),
)
PENDULUM_PARAMS = GantryParameters(
    span_mm=800.0, height_mm=1300.0, section_mm=50.0,
    base_depth_mm=360.0, foot_height_mm=24.0,
    carriage_width_mm=140.0, carriage_height_mm=70.0,
    spool_radius_mm=30.0, spool_length_mm=80.0,
    carriage_x_mm=120.0, suspension_range_mm=(600.0, 1100.0),
)
TITRATION_PARAMS = GantryParameters(
    span_mm=700.0, height_mm=1200.0, section_mm=40.0,
    base_depth_mm=400.0, carriage_x_mm=60.0,
    suspension_range_mm=(450.0, 900.0),
)
ELECTROLYSIS_PARAMS = GantryParameters(
    span_mm=750.0, height_mm=1200.0, section_mm=40.0,
    base_depth_mm=420.0, carriage_x_mm=200.0,
    suspension_range_mm=(800.0, 1000.0),
)

ALL_TEMPLATES = {
    "pendulum": (load_template_data("pendulum"), PENDULUM_PARAMS, None),
    "hooke": (load_template_data("hooke"), HOOKE_PARAMS, None),
    "moments": (load_template_data("moments"), MOMENTS_PARAMS, None),
    "titration": (
        _gen.TITRATION_TEMPLATE, TITRATION_PARAMS, "servo_gate",
    ),
    "electrolysis": (
        _gen.ELECTROLYSIS_TEMPLATE, ELECTROLYSIS_PARAMS, "clamp",
    ),
}

# Density: the working point (1200 - 800 = 400 mm) puts the
# scene's solid S3 immersed in the water beaker, as drawn.
DENSITY_PARAMS = GantryParameters(
    span_mm=800.0, height_mm=1200.0, section_mm=40.0,
    base_depth_mm=400.0, carriage_x_mm=0.0,
    suspension_range_mm=(700.0, 900.0),
)
OPTICS_PARAMS = GantryParameters(
    span_mm=800.0, height_mm=1100.0, section_mm=40.0,
    base_depth_mm=420.0, carriage_x_mm=0.0,
    suspension_range_mm=(800.0, 1000.0),
)
GENERATED_PARAMS = GantryParameters(
    span_mm=800.0, height_mm=1100.0, section_mm=40.0,
    base_depth_mm=400.0, carriage_x_mm=0.0,
    suspension_range_mm=(500.0, 700.0),
)

#: The seven known library practicals (ALL_TEMPLATES above
#: stays the five proof cases the task-plan tests pin).
KNOWN_TEMPLATES = {
    **ALL_TEMPLATES,
    "density": (load_template_data("density"), DENSITY_PARAMS, None),
    "optics": (load_template_data("optics"), OPTICS_PARAMS, None),
}


def _generated_template(*, with_axes=True):
    payload = {
        "practical_title": "Heating water",
        "subject": "Physics",
        "apparatus": [
            {"name": "beaker"}, {"name": "thermometer"},
            {"name": "heater"},
        ],
        "procedure_steps": [
            {
                "title": "Fill the beaker",
                "narration": "Fill the beaker with water.",
                "apparatus_refs": ["beaker"],
            },
            {
                "title": "Heat and read",
                "narration": "Heat the water and read the "
                             "thermometer.",
                "apparatus_refs": ["heater", "thermometer"],
            },
        ],
        "confidence": {"overall": 0.9},
    }
    if with_axes:
        payload["measured_quantities"] = [
            {"name": "temperature", "unit": "degC"}
        ]
        payload["readings"] = [
            {"temperature": 20}, {"temperature": 40},
        ]
        payload["variation_axes"] = [
            {"name": "temperature", "unit": "degC",
             "values": [20, 40, 60]},
        ]
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    return result.template_data


# ---------------------------------------------------------------- FIX 1


@pytest.mark.parametrize("height_mm", [800.0, 1100.0, 1300.0, 1950.0, 2500.0])
def test_station_rule_is_span_plus_deck_radius_plus_clearance(height_mm):
    params = GantryParameters(
        span_mm=700.0, height_mm=height_mm, base_depth_mm=320.0,
        suspension_range_mm=(300.0, 700.0),
    )
    layout = robot_layout(params)
    deck_radius = robot_proportions(layout)["deck_radius_m"]
    assert layout.station_x_m == pytest.approx(
        params.span_mm / 2000.0 + deck_radius + 0.02
    )
    # The deck edge stops exactly 20 mm short of the bench
    # edge, at every height -- the fixed 170 mm offset used
    # to put the deck over the bench above ~1369 mm.
    from mimforge.blueprint3d import (
        bench_footprint_mm,
        check_robot_placement,
        robot_base_footprint_mm,
    )

    check_robot_placement(params)  # must not raise
    robot = robot_base_footprint_mm(params)
    bench = bench_footprint_mm(params)
    gap = (
        abs(robot["centre_mm"][0])
        - robot["half_extents_mm"][0]
        - bench["half_extents_mm"][0]
    )
    assert gap == pytest.approx(20.0, abs=0.01)


def test_wrist_accuracy_unchanged_for_all_five_proofs():
    # The station moved; the solved wrist must still land on
    # the working point to <1 mm for every proof design.
    for _key, (_template, params, _ee) in ALL_TEMPLATES.items():
        spec = scene_spec_from_params(params)
        wrist = next(
            p for p in spec["robot_parts"] if p["name"] == "Robot — Wrist"
        )
        assert max(
            abs(a - b)
            for a, b in zip(
                wrist["position_mm"], spec["robot_pose"]["target_mm"]
            )
        ) < 1.0


# ---------------------------------------------------------------- FIX 2


@pytest.mark.parametrize(
    "end_effector,has_spool", [(None, True), ("servo_gate", False),
                               ("clamp", False), ("two_prong_gripper", True),
                               ("spool drum and release gate", True)]
)
def test_gantry_end_effector_decides_the_spool(end_effector, has_spool):
    assert uses_spool_drum(end_effector) is has_spool
    design = build_gantry(HOOKE_PARAMS, end_effector=end_effector)
    assert ("spool_drum" in design.part_ids) is has_spool
    assert ("release_gate" in design.part_ids) is has_spool
    assert len(design.part_ids) == (9 if has_spool else 7)


def test_servo_gate_assembly_has_no_spool_steps_and_renumbers():
    plan = build_assembly_plan(
        TITRATION_PARAMS, "prototype",
        template_data=_gen.TITRATION_TEMPLATE, end_effector="servo_gate",
    )
    gantry_ids = [
        s.part_id for s in plan.steps if not s.part_id.startswith("apparatus:")
    ]
    assert "spool_drum" not in gantry_ids
    assert "release_gate" not in gantry_ids
    assert [s.index for s in plan.steps] == list(
        range(1, len(plan.steps) + 1)
    )
    assert plan.steps[0].part_id == "foot_left"
    # The burette is still fitted as an apparatus step.
    assert any("burette" in s.part_name.lower() for s in plan.steps)


def test_default_assembly_is_unchanged_nine_steps():
    plan = build_assembly_plan(HOOKE_PARAMS, "prototype")
    assert len(plan.steps) == 9
    assert [s.part_id for s in plan.steps] == [
        "foot_left", "foot_right", "upright_left", "upright_right",
        "top_beam", "carriage", "spool_drum", "release_gate",
        "sensor_bracket",
    ]


def test_clamp_bom_and_wiring_carry_no_spool():
    payload = bom_payload(
        ELECTROLYSIS_PARAMS, end_effector="clamp"
    )
    for tier_lines in payload.values():
        names = [line["name"] for line in tier_lines["lines"]]
        assert not any("Spool drum" in n for n in names)
        assert not any("Release gate" in n for n in names)
    default = bom_payload(ELECTROLYSIS_PARAMS)
    names = [
        line["name"]
        for tier_lines in default.values()
        for line in tier_lines["lines"]
    ]
    assert any("Spool drum" in n for n in names)

    db = PartsDB()
    bom = generate_bom(
        db, "prototype",
        build_gantry(ELECTROLYSIS_PARAMS, end_effector="clamp").part_ids,
    )
    diagram = build_wiring_diagram(
        ELECTROLYSIS_PARAMS, bom, db=db,
        template_data=_gen.ELECTROLYSIS_TEMPLATE, end_effector="clamp",
    )
    roles = [node.role for node in diagram.nodes]
    assert "spool" not in roles and "release" not in roles


def test_scene_spec_omits_spool_for_servo_gate_and_clamp():
    for params, effector in (
        (TITRATION_PARAMS, "servo_gate"),
        (ELECTROLYSIS_PARAMS, "clamp"),
    ):
        spec = scene_spec_from_params(params, end_effector=effector)
        names = [p["name"] for p in spec["parts"]]
        assert "Spool drum" not in names
        assert "Release gate" not in names
        assert len(spec["parts"]) == 9
    spec = scene_spec_from_params(HOOKE_PARAMS)
    assert len(spec["parts"]) == 11


# ---------------------------------------------------------------- GAP 6

EXPECTED_PLAN_ACTIONS = {
    "pendulum": ["translate", "hold", "read", "release", "oscillate"],
    "hooke": ["translate", "hold", "read"],
    "moments": ["translate", "hold", "read"],
    "titration": ["translate", "hold", "pour", "grasp", "oscillate", "read"],
    "electrolysis": ["translate", "hold", "grasp", "read"],
}


@pytest.mark.parametrize("key", sorted(ALL_TEMPLATES))
def test_task_plan_uses_the_practicals_own_primitives(key):
    template, params, effector = ALL_TEMPLATES[key]
    manifest = manifest_from_design(
        params, template_data=template, end_effector=effector
    )
    plan = build_task_plan(
        template, manifest, title=f"{key} run", task_id=f"{key}-run-1"
    )
    assert [s["action"] for s in plan["steps"]] == EXPECTED_PLAN_ACTIONS[key]
    valid, reasons = validate_task_plan(plan, manifest)
    assert valid, reasons


def test_task_plan_falls_back_when_the_manifest_allows_less():
    # A titration manifest built without the template knows
    # only the gantry's primitives: pour/grasp/oscillate/read
    # are left out rather than written into a plan the
    # validator would refuse -- and the plan still validates.
    template = _gen.TITRATION_TEMPLATE
    manifest = manifest_from_design(TITRATION_PARAMS)
    plan = build_task_plan(template, manifest)
    actions = [s["action"] for s in plan["steps"]]
    assert actions == ["translate", "hold"]
    assert "pour" not in actions
    valid, reasons = validate_task_plan(plan, manifest)
    assert valid, reasons


def test_task_plan_with_no_template_primitives_is_the_gantry_plan():
    manifest = manifest_from_design(HOOKE_PARAMS)
    plan = build_task_plan({}, manifest, title="Empty", task_id="empty-1")
    assert [s["action"] for s in plan["steps"]] == [
        "translate", "hold", "release",
    ]


def test_package_files_carries_the_practical_plan(tmp_path):
    from mimforge.delivery import build_assessment, generate_checked_code
    from mimforge.risk import sign

    template, params, effector = ALL_TEMPLATES["titration"]
    manifest = manifest_from_design(
        params, template_data=template, end_effector=effector
    )
    plan = build_task_plan(template, manifest, task_id="titration-run-1")
    assessment = build_assessment(template)
    assessment.design_fingerprint = "test-fingerprint"
    sign(assessment, "Ada Teacher")
    code = generate_checked_code(template, params)
    files = package_files(
        project_id="proof", project_title="Titration Bench",
        template_name="titration", template_data=template,
        draft=None, lesson=None, assessment=assessment,
        params=params, code=code, manifest=manifest, task_plan=plan,
    )
    payload = json.loads(files["task-plan.json"])
    assert [s["action"] for s in payload["task_plan"]["steps"]] == (
        EXPECTED_PLAN_ACTIONS["titration"]
    )
    # And a plan the manifest cannot run is refused, not packed.
    with pytest.raises(DeliveryError, match="refused"):
        package_files(
            project_id="proof", project_title="Titration Bench",
            template_name="titration", template_data=template,
            draft=None, lesson=None, assessment=assessment,
            params=params, code=code, manifest=manifest,
            task_plan={
                "task_id": "bad", "title": "Bad",
                "steps": [{"action": "cut"}],
            },
        )


# ---------------------------------------------------------------- GAP 4


@pytest.mark.parametrize("key", sorted(KNOWN_TEMPLATES))
def test_demo_spec_present_for_every_practical(key):
    template, params, effector = KNOWN_TEMPLATES[key]
    spec = scene_spec_from_params(
        params, scene_props=template.get("scene_props"),
        template_data=template, end_effector=effector,
    )
    # The fresh build must use the same params the spec was
    # built with: the demo clamps out-of-reach hands to the
    # arm's reach (recording the true point as work_point_mm),
    # so a build without params would carry the true points
    # and differ from the spec's clamped demo.
    demo = demo_spec_for_template(template, spec, params=params)
    assert demo is not None
    assert demo["key"] == key
    assert spec.get("demo") == demo
    assert len(demo["steps"]) >= 3
    assert all(step["duration_ms"] > 0 for step in demo["steps"])
    assert all(step["readouts"] for step in demo["steps"])


def test_demo_steps_reference_only_parts_in_the_scene():
    cases = {
        **KNOWN_TEMPLATES,
        "generated": (_generated_template(), GENERATED_PARAMS, None),
    }
    for key, (template, params, effector) in cases.items():
        spec = scene_spec_from_params(
            params, scene_props=template.get("scene_props"),
            template_data=template, end_effector=effector,
        )
        known = {
            p["name"]
            for p in (
                spec["parts"]
                + spec.get("apparatus_parts", [])
                + spec["robot_parts"]
            )
        }
        for step in spec["demo"]["steps"]:
            for name in step["moves"]:
                assert name in known, (key, name)


def test_demo_hand_targets_stay_within_arm_reach():
    for key, (template, params, effector) in ALL_TEMPLATES.items():
        spec = scene_spec_from_params(
            params, scene_props=template.get("scene_props"),
            template_data=template, end_effector=effector,
        )
        layout = robot_layout(params)
        shoulder = (
            layout.shoulder_x_m * 1000.0,
            layout.shoulder_y_m * 1000.0,
            layout.shoulder_z_m * 1000.0,
        )
        reach = (
            (layout.upper_arm_m + layout.forearm_m + layout.gripper_m)
            * 1000.0
        )
        for step in spec["demo"]["steps"]:
            hand = step["hand_mm"]
            if hand is None:
                continue
            dist = math.dist(shoulder, hand)
            assert dist <= reach, (key, step["label"], dist, reach)


def test_hooke_demo_extensions_match_the_worked_table():
    template, params, _ee = ALL_TEMPLATES["hooke"]
    spec = scene_spec_from_params(
        params, scene_props=template.get("scene_props"),
        template_data=template,
    )
    rows = template["observation_spec"]["rows"]
    load_steps = spec["demo"]["steps"][1:6]
    assert len(load_steps) == len(rows)
    for step, row in zip(load_steps, rows):
        assert step["readouts"]["LOAD"] == f"{row['mass_g']:.0f} g"
        assert step["readouts"]["EXTENSION"] == (
            f"{row['extension_cm'] * 10:.1f} mm"
        )
    assert spec["demo"]["steps"][-1]["label"].startswith("ZERO CHECK")


def test_unknown_template_gets_no_demo_and_no_inspector():
    spec = scene_spec_from_params(HOOKE_PARAMS)
    assert "demo" not in spec
    assert demo_spec_for_template({}, spec) is None
    assert inspector_spec_for_template({}) is None
    assert practical_key_for_template({}) is None
    assert practical_key_for_template(
        {"template_id": "no-such-template"}
    ) is None


def test_density_and_optics_route_to_their_own_keys():
    for key in ("density", "optics"):
        template = KNOWN_TEMPLATES[key][0]
        assert practical_key_for_template(template) == key
        assert practical_key_for_template(
            {"template_id": template["template_id"]}
        ) == key
        assert practical_key_for_template(
            {"practical": {"id": template["practical"]["id"]}}
        ) == key
    assert len(KNOWN_TEMPLATES) == 7


def test_density_demo_runs_the_worked_s3_row_without_pendulum_parts():
    template, params, _ee = KNOWN_TEMPLATES["density"]
    spec = scene_spec_from_params(
        params, scene_props=template.get("scene_props"),
        template_data=template,
    )
    names = [p["name"] for p in spec["parts"]]
    for pendulum_part in (
        "Spool drum", "Release gate",
        "Suspension line", "Suspended mass",
    ):
        assert pendulum_part not in names
    steps = spec["demo"]["steps"]
    labels = [step["label"] for step in steps]
    assert "IN AIR" in labels[0]
    assert any("INTO THE WATER" in label for label in labels)
    assert any("INTO LIQUID L" in label for label in labels)
    final = steps[-1]["readouts"]
    assert final["Wa"] == "3.90 N"
    assert final["Ww"] == "3.40 N"
    assert final["WL"] == "3.50 N"
    assert final["U_w"] == "0.50 N"
    assert final["U_L"] == "0.40 N"
    assert final["RD SOLID"] == "7.80"
    assert final["RD LIQUID L"] == "0.80"
    moved = set()
    for step in steps:
        moved.update(step["moves"])
    for prop in (
        "Spring balance", "Thread", "Marker disc",
        "Beaker of water", "Beaker of liquid L", "Water",
        "Liquid L",
    ):
        assert prop in moved, prop
    assert any("solid S3" in name for name in moved)
    # The beakers swap places for liquid L; the assembly
    # lowers back to its immersed rest height.
    liquid_step = steps[6]
    assert liquid_step["moves"]["Beaker of liquid L"][
        "position_mm"
    ][0] == 0.0
    assert liquid_step["moves"]["Beaker of water"][
        "position_mm"
    ][0] == 185.0


def test_optics_demo_places_sights_removes_and_measures():
    template, params, _ee = KNOWN_TEMPLATES["optics"]
    spec = scene_spec_from_params(
        params, scene_props=template.get("scene_props"),
        template_data=template,
    )
    names = [p["name"] for p in spec["parts"]]
    for pendulum_part in (
        "Spool drum", "Release gate",
        "Suspension line", "Suspended mass",
    ):
        assert pendulum_part not in names
    steps = spec["demo"]["steps"]
    labels = " | ".join(step["label"] for step in steps)
    for phrase in (
        "TRACE ITS OUTLINE", "P1 AND P2", "SIGHT THROUGH",
        "REMOVE THE BLOCK AND PINS", "JOIN THE PIN HOLES",
        "MEASURE r",
    ):
        assert phrase in labels, phrase
    final = steps[-1]["readouts"]
    assert final["i"] == "60°"
    assert final["r"] == "35°"
    assert final["n"] == "1.51"
    assert final["sin i"] == "0.866"
    assert final["sin r"] == "0.574"
    # Pins start raised, P1/P2 land before P3/P4, and all
    # four lift out for the removal; the ray lines are the
    # pin-hole method's own drawn lines (derived from the pins
    # and the block, at paper level) -- they stay hidden until
    # the JOIN THE PIN HOLES step draws them.
    base = {
        p["name"]: p["position_mm"]
        for p in spec["apparatus_parts"]
    }
    pin = "Optical pin P1"
    assert steps[0]["moves"][pin]["position_mm"][2] > base[pin][2]
    assert steps[2]["moves"][pin]["position_mm"] == base[pin]
    assert steps[2]["moves"]["Optical pin P3"][
        "position_mm"
    ][2] > base["Optical pin P3"][2]
    assert steps[3]["moves"]["Optical pin P3"][
        "position_mm"
    ] == base["Optical pin P3"]
    assert steps[4]["moves"]["Glass block"][
        "position_mm"
    ][2] > base["Glass block"][2]
    for step in steps[:5]:
        for name in ("Incident ray", "Refracted ray", "Emergent ray"):
            assert step["moves"][name]["scale"] == [0.001, 0.001, 0.001]
    for step in steps[5:]:
        for name in ("Incident ray", "Refracted ray", "Emergent ray"):
            assert step["moves"][name]["scale"][1] > 1.0


def test_generated_demo_visits_schematic_props_in_step_order():
    template = _generated_template()
    assert practical_key_for_template(template) == "generated"
    spec = scene_spec_from_params(
        GENERATED_PARAMS, scene_props=template.get("scene_props"),
        template_data=template,
    )
    names = [p["name"] for p in spec["parts"]]
    for pendulum_part in (
        "Spool drum", "Release gate",
        "Suspension line", "Suspended mass",
    ):
        assert pendulum_part not in names
    demo = spec["demo"]
    assert demo["key"] == "generated"
    assert [step["label"] for step in demo["steps"]] == [
        "Fill the beaker", "Heat and read",
    ]
    props = {
        p["name"]: p["position_mm"]
        for p in spec["apparatus_parts"]
    }
    # The hand visits the beaker, then the heater (the first
    # apparatus each step names), hovering over each prop: the
    # TRUE work point is the prop's own position -- recorded
    # as work_point_mm when the prop is beyond the arm's
    # reach and the hand is clamped to its closest approach,
    # and the hand itself when the prop is within reach.
    # Either way the hand stays inside the arm's reach.
    import math as _math

    from mimforge.visuals import robot_layout as _robot_layout

    layout = _robot_layout(GENERATED_PARAMS)
    reach = (
        layout.upper_arm_m + layout.forearm_m + layout.gripper_m
    ) * 1000.0
    shoulder_mm = [
        layout.shoulder_x_m * 1000.0,
        layout.shoulder_y_m * 1000.0,
        layout.shoulder_z_m * 1000.0,
    ]
    for step, prop_name in zip(
        demo["steps"], ("beaker", "heater")
    ):
        target = step.get("work_point_mm") or step["hand_mm"]
        assert target[:2] == props[prop_name][:2]
        assert _math.dist(step["hand_mm"], shoulder_mm) <= reach
    for step in demo["steps"]:
        assert step["readouts"]["STATUS"] == (
            "GENERATED — TEACHER TO CONFIRM"
        )
        # No fabricated readings: only step/action/apparatus
        # plus the step's cause -> effect chain.
        assert set(step["readouts"]) == {
            "STEP", "ACTION", "APPARATUS", "CAUSE", "EFFECT",
            "STATUS",
        }


@pytest.mark.parametrize(
    "key,defaults,expected",
    [
        ("hooke", {"sel-k": "25", "sel-arr": "single"},
         {"keff": 25.0, "loads": [100, 200, 300, 400, 500],
          "e_max_mm": 196.2, "cut": False}),
        ("moments", {"sel-known": "100", "sel-unknown": "80", "sel-a": "20"},
         {"b_cm": 25.0, "slope": 1.25}),
        ("titration", {"sel-indicator": "phenolphthalein",
                       "sel-acid": "0.10", "sel-alkali": "0.0984",
                       "sel-alkali-vol": "25"},
         {"titre_cm3": 24.60, "moles_mol": 0.00246}),
        ("electrolysis", {"sel-current": "0.50", "sel-time": "1800"},
         {"charge_c": 900.0, "mass_g": 0.296}),
        ("pendulum", {"sel-length": "0.9"},
         {"period_s": 1.90, "period2_s2": 3.63}),
        ("density", {"sel-solid-rd": "7.8", "sel-liquid-rd": "0.8"},
         {"weight_air_n": 3.90, "weight_water_n": 3.40,
          "weight_liquid_n": 3.50, "upthrust_water_n": 0.50,
          "upthrust_liquid_n": 0.40}),
        ("optics", {"sel-incidence": "60",
                    "sel-refractive-index": "1.5"},
         {"sin_i": 0.866, "sin_r": 0.577, "r_deg": 35.26,
          "n_check": 1.50}),
        ("generated", {"sel-repeat": "1", "sel-speed": "100",
                       "sel-step-count": "2"},
         {"cycle_estimate_s": 4.0, "speed_cap_mm_s": 250.0}),
    ],
)
def test_inspector_defaults_match_the_worked_numbers(
    key, defaults, expected
):
    result = inspector_compute(key, defaults)
    assert result is not None
    for name, value in expected.items():
        assert result[name] == pytest.approx(value, rel=1e-2)


def test_inspector_spec_covers_every_control_combination():
    cases = {
        **KNOWN_TEMPLATES,
        "generated": (_generated_template(), GENERATED_PARAMS, None),
        "generated-machine-only": (
            _generated_template(with_axes=False),
            GENERATED_PARAMS, None,
        ),
    }
    for key, (template, _params, _ee) in cases.items():
        key = "generated" if key.startswith("generated") else key
        spec = inspector_spec_for_template(template)
        assert spec is not None and spec["key"] == key
        assert spec["controls"]
        for control in spec["controls"]:
            assert control["options"]
            assert control["default"] in [
                o["value"] for o in control["options"]
            ]


def test_scene_section_carries_demo_button_and_inspector():
    template, params, _ee = ALL_TEMPLATES["hooke"]
    html = _scene_section_html(
        params, "", template.get("scene_props"), template_data=template,
    )
    assert 'id="btn-demo"' in html
    assert 'id="sel-k"' in html and 'id="sel-arr"' in html
    assert 'id="plan-out"' in html and 'id="plan-table"' in html
    assert "MimforgeInspector.wire(document, \"hooke\")" in html
    assert '"demo"' in html and "PLAY DEMO" in html
    # The scene-spec JSON is ensure_ascii, so the em dash in
    # the demo title travels escaped.
    assert "PLAY DEMO \\u2014 HOOKE" in html


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_scene_and_inspector_scripts_parse_clean(tmp_path):
    for name, script in (
        ("scene.js", _SCENE_SCRIPT),
        ("inspector.js", INSPECTOR_SCRIPT),
    ):
        path = tmp_path / name
        path.write_text(script, encoding="utf-8")
        proc = subprocess.run(
            ["node", "--check", str(path)],
            capture_output=True, text=True, timeout=60,
        )
        assert proc.returncode == 0, proc.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_inspector_js_matches_python_for_every_combination(tmp_path):
    # Every control combination, both sides: the JavaScript
    # compute (run in Node) against inspector_compute here.
    script_path = tmp_path / "inspector.js"
    script_path.write_text(INSPECTOR_SCRIPT, encoding="utf-8")
    cases = []
    templates = [
        (key, template)
        for key, (template, _params, _ee) in KNOWN_TEMPLATES.items()
    ] + [
        ("generated", _generated_template()),
        ("generated", _generated_template(with_axes=False)),
    ]
    for key, template in templates:
        spec = inspector_spec_for_template(template)
        option_lists = [
            [o["value"] for o in c["options"]] for c in spec["controls"]
        ]
        ids = [c["id"] for c in spec["controls"]]
        for values in itertools.product(*option_lists):
            cases.append(
                {"key": key, "inputs": dict(zip(ids, values))}
            )
    # hooke/moments/titr/elect/pend/density/optics, then the
    # generated axis panel (3x4x5x1) and machine-only panel
    # (5x4x5x1).
    assert len(cases) == 9 + 20 + 48 + 9 + 5 + 20 + 20 + 60 + 100
    # The cases travel in a FILE, never on the command line: 291
    # cases are ~32k of JSON, which busts the Windows CreateProcess
    # command-line limit (32,767 chars) -- CI run #16 died here
    # with WinError 206 while Linux, with no such limit, passed.
    cases_path = tmp_path / "cases.json"
    cases_path.write_text(json.dumps(cases), encoding="utf-8")
    harness = tmp_path / "harness.js"
    harness.write_text(
        "const fs = require('fs');\n"
        "const insp = require(process.argv[2]);\n"
        "const cases = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));\n"
        "const out = cases.map(function (c) {\n"
        "  return insp.compute(c.key, c.inputs);\n"
        "});\n"
        "process.stdout.write(JSON.stringify(out));\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        ["node", str(harness), str(script_path), str(cases_path)],
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    results = json.loads(proc.stdout)
    assert len(results) == len(cases)
    for case, result in zip(cases, results):
        expected = inspector_compute(case["key"], case["inputs"])
        assert result is not None and expected is not None
        assert set(result) == set(expected), case
        for name, value in expected.items():
            if isinstance(value, str):
                assert result[name] == value, (case, name)
            elif isinstance(value, list):
                assert result[name] == value, (case, name)
            elif isinstance(value, bool) or value is None:
                assert result[name] is value, (case, name)
            else:
                assert result[name] == pytest.approx(
                    value, rel=1e-9, abs=1e-12
                ), (case, name)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_inspector_wire_recomputes_on_a_dom_stub(tmp_path):
    # The wire() path: controls read, plan rendered, and a
    # change event recomputes -- against a stub document.
    script_path = tmp_path / "inspector.js"
    script_path.write_text(INSPECTOR_SCRIPT, encoding="utf-8")
    harness = tmp_path / "wire.js"
    harness.write_text(
        "const insp = require(process.argv[2]);\n"
        "function el(value) {\n"
        "  return { value: value, innerHTML: '', handlers: {},\n"
        "    addEventListener: function (ev, fn) { this.handlers[ev] = fn; } };\n"
        "}\n"
        "const doc = { _els: {},\n"
        "  getElementById: function (id) { return this._els[id] || null; } };\n"
        "doc._els['sel-k'] = el('40');\n"
        "doc._els['sel-arr'] = el('parallel');\n"
        "doc._els['plan-out'] = el('');\n"
        "doc._els['plan-table'] = el('');\n"
        "insp.wire(doc, 'hooke');\n"
        "const first = { out: doc._els['plan-out'].innerHTML,\n"
        "  table: doc._els['plan-table'].innerHTML };\n"
        "doc._els['sel-k'].value = '15';\n"
        "doc._els['sel-k'].handlers['change']();\n"
        "process.stdout.write(JSON.stringify({ first: first,\n"
        "  second: doc._els['plan-out'].innerHTML }));\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        ["node", str(harness), str(script_path)],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    # k = 40 parallel -> effective k 80 N/m; then k = 15
    # parallel -> effective k 30 N/m.
    assert "80.0 N/m" in data["first"]["out"]
    assert "Expected extensions" in data["first"]["table"]
    assert "30.0 N/m" in data["second"]


def test_generated_inspector_axis_and_machine_only_panels():
    axis_spec = inspector_spec_for_template(_generated_template())
    ids = [c["id"] for c in axis_spec["controls"]]
    assert ids == [
        "sel-axis-0", "sel-repeat", "sel-speed", "sel-step-count",
    ]
    assert "teacher to confirm" in axis_spec["controls"][0]["label"]
    assert [
        o["value"] for o in axis_spec["controls"][0]["options"]
    ] == ["20", "40", "60"]
    result = inspector_compute(
        "generated",
        {c["id"]: c["default"] for c in axis_spec["controls"]},
    )
    assert result["selected_axes"] == [
        {"id": "sel-axis-0", "value": 20.0}
    ]
    assert result["practical_result"] is None
    assert result["machine_only"] is True
    # Speed is clamped to the cap, never above it.
    fast = inspector_compute(
        "generated", {"sel-speed": "999", "sel-step-count": "2"}
    )
    assert fast["speed_mm_s"] == 250.0

    machine_spec = inspector_spec_for_template(
        _generated_template(with_axes=False)
    )
    ids = [c["id"] for c in machine_spec["controls"]]
    assert ids == [
        "sel-carriage", "sel-repeat", "sel-speed",
        "sel-step-count",
    ]
    for control in machine_spec["controls"][:3]:
        assert "machine-only" in control["label"]
    result = inspector_compute(
        "generated",
        {c["id"]: c["default"] for c in machine_spec["controls"]},
    )
    assert result["carriage_position_mm"] == 0.0
    assert result["selected_axes"] == []
    assert result["cycle_estimate_s"] == pytest.approx(4.0)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_generated_inspector_wire_discovers_axis_controls(tmp_path):
    # The generated axis controls are template-specific, so
    # wire() discovers the panel's sel-* selects from the
    # document; the stub provides querySelectorAll the way a
    # browser does.
    script_path = tmp_path / "inspector.js"
    script_path.write_text(INSPECTOR_SCRIPT, encoding="utf-8")
    harness = tmp_path / "wire_generated.js"
    harness.write_text(
        "const insp = require(process.argv[2]);\n"
        "function el(id, value) {\n"
        "  return { id: id, value: value, innerHTML: '',"
        " handlers: {},\n"
        "    addEventListener: function (ev, fn) {"
        " this.handlers[ev] = fn; } };\n"
        "}\n"
        "const doc = { _els: {},\n"
        "  getElementById: function (id) {"
        " return this._els[id] || null; },\n"
        "  querySelectorAll: function () {\n"
        "    return Object.values(this._els).filter(\n"
        "      function (e) { return e.id.indexOf('sel-') === 0; });\n"
        "  } };\n"
        "doc._els['sel-axis-0'] = el('sel-axis-0', '40');\n"
        "doc._els['sel-repeat'] = el('sel-repeat', '2');\n"
        "doc._els['sel-speed'] = el('sel-speed', '100');\n"
        "doc._els['sel-step-count'] = el('sel-step-count', '2');\n"
        "doc._els['plan-out'] = el('plan-out', '');\n"
        "doc._els['plan-table'] = el('plan-table', '');\n"
        "insp.wire(doc, 'generated');\n"
        "const first = { out: doc._els['plan-out'].innerHTML,\n"
        "  table: doc._els['plan-table'].innerHTML };\n"
        "doc._els['sel-axis-0'].value = '60';\n"
        "doc._els['sel-axis-0'].handlers['change']();\n"
        "process.stdout.write(JSON.stringify({ first: first,\n"
        "  second: doc._els['plan-table'].innerHTML }));\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        ["node", str(harness), str(script_path)],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert "machine-only" in data["first"]["out"]
    assert "Not stated" in data["first"]["out"]
    assert "40" in data["first"]["table"]
    assert "60" in data["second"]
