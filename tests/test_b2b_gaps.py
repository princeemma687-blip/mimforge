"""Stage B2b tests: gaps 5 + 7 and the two leftover
spool-blind paths.

- GAP 5: variations with computed expected results, the
  time-and-space section, and the robot architecture section
  with its stability budget computed from a stated mass
  model; the worked-example section also carries the method
  summary, precautions and discrepancy checks.
- GAP 7: the drawing sheet draws the practical's own
  apparatus into the front elevation (and the internals
  view), from the same resolved apparatus the 3D scene
  carries.
- SPOOL-BLIND (1): visuals.part_layout is end-effector
  aware, like build_gantry.
- SPOOL-BLIND (2): dossier.build_dossier_html threads the
  end effector through its manifest, build steps and wiring,
  so a production dossier cannot show spool steps for a
  servo-gate / clamp machine.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mimforge import blueprint, dossier, risk
from mimforge.blueprint3d import (
    includes_suspended_load,
    inspector_compute,
    scene_spec_from_params,
)
from mimforge.bom import TIERS, PartsDB, generate_bom
from mimforge.delivery import (
    build_assessment,
    fingerprint_design,
    generate_checked_code,
)
from mimforge.design import GantryParameters, build_gantry
from mimforge.dossier import (
    _internals_svg,
    _projection_svg,
    machine_image_data_uris,
)
from mimforge.manifest import manifest_from_design
from mimforge.robot_model import (
    ROBOT_MASS_GROUPS,
    ROBOT_PART_NAMES,
    robot_mass_model,
    robot_stability_budget,
)
from mimforge.templates import load_template_data
from mimforge.variations import build_variations, payload_for_template
from mimforge import visuals
from mimforge.visuals import (
    build_render_xml,
    part_layout,
    robot_layout,
)
from mimforge.worked_example import build_worked_example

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
PENDULUM_PARAMS = GantryParameters(
    span_mm=800.0, height_mm=1300.0, section_mm=50.0,
    base_depth_mm=360.0, foot_height_mm=24.0,
    carriage_width_mm=140.0, carriage_height_mm=70.0,
    spool_radius_mm=30.0, spool_length_mm=80.0,
    carriage_x_mm=120.0, suspension_range_mm=(600.0, 1100.0),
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

# The apparatus each practical's drawing sheet must name,
# from its own scene props.
EXPECTED_APPARATUS = {
    "hooke": ("Spring", "Scale (metre rule)", "Pointer", "Slotted masses"),
    "moments": (
        "Metre rule", "Knife-edge pivot", "Known mass (100 g)",
        "Unknown mass",
    ),
    "titration": ("Conical flask", "Burette"),
    "electrolysis": (
        "Electrolytic cell", "Anode (+)", "Cathode (-)",
        "DC power supply",
    ),
    "pendulum": (),
}


def _apparatus_parts(key):
    template, params, effector = ALL_TEMPLATES[key]
    spec = scene_spec_from_params(
        params, scene_props=template.get("scene_props"),
        template_data=template, end_effector=effector,
    )
    return spec.get("apparatus_parts", [])


# ------------------------------------------------------------ GAP 5(a)


def _cells(key):
    variations = build_variations(ALL_TEMPLATES[key][0])
    assert variations is not None
    return {
        tuple(row["cells"]): row for row in variations["rows"]
    }, variations


def test_hooke_variations_are_hand_computed():
    # e = F / k, F = 0.500 x 9.81 = 4.905 N at the 500 g top
    # load; series halves k, parallel doubles it.
    rows, variations = _cells("hooke")
    assert len(rows) == 9
    assert rows[("40", "single", "40", "122.6", "yes")]
    assert rows[("15", "single", "15", "327", "no — range cut")]
    assert rows[("25", "series", "12.5", "392.4", "no — range cut")]
    assert rows[("25", "parallel", "50", "98.1", "yes")]
    assert rows[("40", "series", "20", "245.3", "yes")]
    assert rows[("40", "parallel", "80", "61.3", "yes")]
    worked = [r for r in variations["rows"] if r["worked"]]
    assert [r["cells"] for r in worked] == [
        ["25", "single", "25", "196.2", "yes"]
    ]


def test_moments_variations_are_hand_computed():
    # slope = M / X; b = M x 20 / X at a = 20 cm.
    rows, variations = _cells("moments")
    assert len(rows) == 4
    assert rows[("100", "80", "1.25", "25")]
    assert rows[("100", "160", "0.625", "12.5")]
    assert rows[("200", "80", "2.5", "50")]
    assert rows[("200", "160", "1.25", "25")]
    assert [r["cells"] for r in variations["rows"] if r["worked"]] == [
        ["100", "80", "1.25", "25"]
    ]


def test_titration_variations_are_hand_computed():
    # titre = 0.0984 x 25.0 / c(acid); the indicator changes
    # only the endpoint colour, never the titre.
    rows, variations = _cells("titration")
    assert rows[("0.05", "phenolphthalein", "49.20", "0.00246")]
    assert rows[("0.10", "phenolphthalein", "24.60", "0.00246")]
    assert rows[("0.20", "phenolphthalein", "12.30", "0.00246")]
    assert rows[("2.00", "phenolphthalein", "1.23", "0.00246")]
    assert rows[
        ("0.10", "methyl orange (yellow to orange)", "24.60", "0.00246")
    ]
    assert [r["cells"] for r in variations["rows"] if r["worked"]] == [
        ["0.10", "phenolphthalein", "24.60", "0.00246"]
    ]


def test_electrolysis_variations_are_hand_computed():
    # Q = I x t; mass = 63.5 x Q / (2 x 96485).
    rows, variations = _cells("electrolysis")
    assert rows[("0.25", "900", "225", "0.074")]
    assert rows[("0.25", "1800", "450", "0.148")]
    assert rows[("0.50", "1800", "900", "0.296")]
    assert rows[("1.00", "1800", "1800", "0.592")]
    assert [r["cells"] for r in variations["rows"] if r["worked"]] == [
        ["0.50", "1800", "900", "0.296"]
    ]


def test_pendulum_variations_are_hand_computed():
    # T = 2 pi sqrt(L / 9.81); L = 1.10 m -> T = 2.10 s.
    rows, variations = _cells("pendulum")
    assert len(rows) == 7
    assert rows[("50", "1.42", "2.01")]
    assert rows[("90", "1.90", "3.62")]
    assert rows[("100", "2.01", "4.02")]
    assert rows[("110", "2.10", "4.43")]
    assert [r["cells"] for r in variations["rows"] if r["worked"]] == [
        ["90", "1.90", "3.62"]
    ]


def test_variations_agree_with_the_inspector():
    # The variations section and the live inspector are the
    # same arithmetic: every variations row must equal what
    # inspector_compute returns for the same controls.
    hooke = build_variations(ALL_TEMPLATES["hooke"][0])
    for row in hooke["rows"]:
        k, arrangement, keff, extension, _within = row["cells"]
        result = inspector_compute(
            "hooke", {"sel-k": k, "sel-arr": arrangement}
        )
        assert result is not None
        assert result["keff"] == pytest.approx(float(keff))
        assert (0.500 * 9.81) / result["keff"] * 1000.0 == pytest.approx(
            float(extension), abs=0.05
        )
    moments = build_variations(ALL_TEMPLATES["moments"][0])
    for row in moments["rows"]:
        known, unknown, slope, b_cm = row["cells"]
        result = inspector_compute(
            "moments",
            {"sel-known": known, "sel-unknown": unknown, "sel-a": 20},
        )
        assert result["slope"] == pytest.approx(float(slope))
        assert result["b_cm"] == pytest.approx(float(b_cm))
    electrolysis = build_variations(ALL_TEMPLATES["electrolysis"][0])
    for row in electrolysis["rows"]:
        current, time_s, charge, mass = row["cells"]
        result = inspector_compute(
            "electrolysis",
            {"sel-current": current, "sel-time": time_s},
        )
        assert result["charge_c"] == pytest.approx(float(charge))
        assert result["mass_g"] == pytest.approx(float(mass), abs=0.001)


def test_variations_unknown_template_is_none():
    assert build_variations({}) is None
    assert build_variations({"template_id": "no-such-template"}) is None


# ------------------------------------------------------------ GAP 5(c)


def test_mass_model_covers_all_45_parts_exactly_once():
    parts = []
    for _group, names, _mass, _key in ROBOT_MASS_GROUPS:
        parts.extend(names)
    assert sorted(parts) == sorted(ROBOT_PART_NAMES)
    assert len(parts) == 45
    total = sum(mass for _g, _n, mass, _k in ROBOT_MASS_GROUPS)
    assert total == pytest.approx(19.9)


def test_payload_for_template_per_practical():
    assert payload_for_template(ALL_TEMPLATES["hooke"][0]) == pytest.approx(
        0.5
    )
    assert payload_for_template(ALL_TEMPLATES["moments"][0]) == pytest.approx(
        0.1
    )
    assert payload_for_template(ALL_TEMPLATES["electrolysis"][0]) == (
        pytest.approx(0.01273)
    )
    assert payload_for_template(ALL_TEMPLATES["pendulum"][0]) == 0.0
    assert payload_for_template(ALL_TEMPLATES["titration"][0]) == 0.0
    assert payload_for_template({}) == 0.0
    # Density: the heaviest solid S4, Wa 4.50 N / 9.81.
    assert payload_for_template(
        load_template_data("density")
    ) == pytest.approx(4.50 / 9.81)
    # Optics: no block/pin mass is stated, none is invented.
    assert payload_for_template(load_template_data("optics")) == 0.0
    # A declared carrier mass is used when the template
    # states one.
    optics = load_template_data("optics")
    optics["machine_design_hint"]["carrier_mass_kg"] = 0.25
    assert payload_for_template(optics) == pytest.approx(0.25)


def test_stability_budget_is_hand_computed_for_hooke():
    # Hand arithmetic for the Hooke design (robot height
    # 1.012 m): group centres from robot_proportions --
    # battery 64.6 mm, deck 86.3 mm, pads 7.6 mm, column
    # 252.6 mm, torso 662.3 mm, arms 789.8 mm, head 976.1 mm
    # -- so sum(mh) = 7.633 kg.m and CoG = 383.6 mm for the
    # 19.9 kg robot; reach 652.1 mm; overturning 14.95 N.m;
    # restoring on pads 70.13 N.m forward (pad half-width
    # 359.3 mm) and 61.24 N.m sideways (313.7 mm), and on
    # wheels 26.67 N.m forward (deck radius 136.6 mm) and
    # 19.76 N.m sideways (half track 101.2 mm).
    layout = robot_layout(HOOKE_PARAMS)
    budget = robot_stability_budget(layout, payload_kg=0.5)
    assert budget["total_mass_kg"] == pytest.approx(19.9)
    assert budget["sum_mh"] == pytest.approx(7.6328, abs=0.001)
    assert budget["cog_height_m"] * 1000.0 == pytest.approx(383.6, abs=0.2)
    assert budget["reach_m"] * 1000.0 == pytest.approx(652.1, abs=0.2)
    terms = {
        t["term"]: t["moment_n_m"] for t in budget["overturning"]
    }
    assert terms["Payload at full reach"] == pytest.approx(3.198, abs=0.01)
    assert terms[
        "Arm pair, centres swung half a reach forward"
    ] == pytest.approx(9.595, abs=0.01)
    assert terms["Torso + head lean allowance"] == pytest.approx(
        2.158, abs=0.01
    )
    assert budget["overturning_total_n_m"] == pytest.approx(14.95, abs=0.02)
    directions = {
        d["direction"]: d for d in budget["directions"]
    }
    assert len(directions) == 4
    pads_forward = directions[
        "forward, about the pad edge (pads deployed)"
    ]
    assert pads_forward["configuration"] == "pads"
    assert pads_forward["restoring_n_m"] == pytest.approx(70.13, abs=0.05)
    assert pads_forward["safety_factor"] == pytest.approx(4.69, abs=0.01)
    assert pads_forward["tip_angle_deg"] == pytest.approx(43.1, abs=0.1)
    pads_sideways = directions[
        "sideways, about the pad edge (pads deployed)"
    ]
    assert pads_sideways["configuration"] == "pads"
    assert pads_sideways["restoring_n_m"] == pytest.approx(61.24, abs=0.05)
    assert pads_sideways["safety_factor"] == pytest.approx(4.10, abs=0.01)
    assert pads_sideways["tip_angle_deg"] == pytest.approx(39.3, abs=0.1)
    wheels_forward = directions[
        "forward, about the deck edge (on wheels)"
    ]
    assert wheels_forward["configuration"] == "wheels"
    assert wheels_forward["restoring_n_m"] == pytest.approx(26.67, abs=0.05)
    assert wheels_forward["safety_factor"] == pytest.approx(1.78, abs=0.01)
    assert wheels_forward["tip_angle_deg"] == pytest.approx(19.6, abs=0.1)
    wheels_sideways = directions[
        "sideways, about the wheel line (on wheels)"
    ]
    assert wheels_sideways["configuration"] == "wheels"
    assert wheels_sideways["restoring_n_m"] == pytest.approx(19.76, abs=0.05)
    assert wheels_sideways["safety_factor"] == pytest.approx(1.32, abs=0.01)
    assert wheels_sideways["tip_angle_deg"] == pytest.approx(14.8, abs=0.1)
    # The pads are what the machine works on: the binding
    # direction is the on-pads minimum (sideways), and the
    # drive-in (on-wheels) numbers are shown beside it, not
    # hidden -- the wheels bind far earlier, which is why
    # the pads are deployed before the arm moves.
    assert budget["binding"]["direction"] == (
        "sideways, about the pad edge (pads deployed)"
    )
    assert budget["binding"]["safety_factor"] == pytest.approx(
        4.10, abs=0.01
    )
    assert budget["binding_wheels"]["direction"] == (
        "sideways, about the wheel line (on wheels)"
    )
    assert budget["binding_wheels"]["safety_factor"] == pytest.approx(
        1.32, abs=0.01
    )
    assert (
        budget["binding"]["safety_factor"]
        > budget["binding_wheels"]["safety_factor"]
    )


def test_stability_budget_mass_model_centres_come_from_proportions():
    # Moments design (robot height 1.104 m): battery centre
    # 70.4 mm, deck centre 94.2 mm, pads centre 8.3 mm, head
    # centre 1064.8 mm, from robot_proportions.
    layout = robot_layout(MOMENTS_PARAMS)
    model = robot_mass_model(layout)
    by_group = {row["group"]: row for row in model}
    assert by_group["Battery"]["centre_z_m"] == pytest.approx(
        0.0704, abs=0.001
    )
    assert by_group["Base + drive"]["centre_z_m"] == (
        pytest.approx(0.0942, abs=0.001)
    )
    assert by_group["Stabiliser pads"]["centre_z_m"] == pytest.approx(
        0.0083, abs=0.001
    )
    assert by_group["Head"]["centre_z_m"] == pytest.approx(
        1.0648, abs=0.001
    )
    for row in model:
        assert row["mh"] == pytest.approx(
            row["mass_kg"] * row["centre_z_m"]
        )


# ------------------------------------------------------------ GAP 5(d)


def test_worked_example_carries_method_precautions_discrepancies():
    for key, (template, _params, _ee) in ALL_TEMPLATES.items():
        example = build_worked_example(template)
        assert example is not None, key
        assert len(example["method"]) == 9, key
        assert len(example["precautions"]) >= 2, key
        assert len(example["discrepancy_checks"]) >= 3, key
        for check in example["discrepancy_checks"]:
            assert check["detects"] and check["diagnosis"]
    hooke = build_worked_example(ALL_TEMPLATES["hooke"][0])
    assert hooke["method"][0] == "Set up the spring and scale"
    assert hooke["method"][-1] == "State two precautions"
    assert any("elastic limit" in p for p in hooke["precautions"])
    assert any(
        "zero error" in c["diagnosis"].lower()
        for c in hooke["discrepancy_checks"]
    )


def test_worked_example_html_renders_method_and_checks():
    html = blueprint._worked_example_html(ALL_TEMPLATES["hooke"][0])
    assert "METHOD — THE STEPS THE MACHINE PERFORMS" in html
    assert "Set up the spring and scale" in html
    assert "PRECAUTIONS" in html
    assert "elastic limit" in html
    assert "DISCREPANCY CHECKS" in html
    assert "Zero error" in html


# ------------------------------------------------------------ GAP 5(b)


def _blueprint_doc(key):
    template, params, effector = ALL_TEMPLATES[key]
    db = PartsDB()
    tier_boms = {
        tier: generate_bom(
            db, tier,
            build_gantry(
                params, end_effector=effector,
                include_suspended_load=includes_suspended_load(template),
            ).part_ids,
        )
        for tier in TIERS
    }
    manifest = manifest_from_design(
        params, template_data=template, end_effector=effector
    )
    assessment = build_assessment(template)
    assessment.design_fingerprint = fingerprint_design(params)
    risk.sign(assessment, "Ada Teacher")
    return blueprint.build_blueprint_html(
        project_title=f"{key.title()} Bench",
        template_data=template,
        params=params,
        tier_boms=tier_boms,
        assessment=assessment,
        code=generate_checked_code(template, params),
        manifest=manifest,
        verification={"title": f"{key} verification", "verdict": "PASS"},
    )


@pytest.mark.parametrize("key", sorted(ALL_TEMPLATES))
def test_blueprint_carries_the_three_new_sections(key):
    doc = _blueprint_doc(key)
    for marker in (
        "VARIATIONS — WHAT CHANGES, AND WHAT TO EXPECT",
        "ROBOT ARCHITECTURE",
        "TIME AND SPACE",
    ):
        assert marker in doc, (key, marker)
    # The controller code moved to 13 behind the new sections.
    assert '<span class="secno">13</span>CONTROLLER CODE' in doc
    assert "BENCH FOOTPRINT" in doc
    assert "ROBOT PARKING BAY" in doc
    assert "BUILD TIME" in doc
    assert "estimate only" in doc
    assert "POWER" in doc
    assert "Not stated" in doc
    # The stability budget is computed, never asserted.
    assert "SAFETY FACTOR" in doc
    assert "about 5" not in doc.lower()


def test_blueprint_time_and_space_figures_come_from_the_design():
    doc = _blueprint_doc("hooke")
    # Hooke bench: span 700 x base depth 320; build time from
    # the coupling steps (7 gantry + 5 apparatus = 12 steps at
    # 30 minutes = 6.0 hours -- the gantry is 7, not 9, since
    # a Hooke bench carries no spool drum or release gate).
    assert "700 × 320 mm" in doc
    assert "6.0 hours" in doc
    assert "12 coupling steps" in doc


def test_blueprint_architecture_names_the_binding_direction():
    doc = _blueprint_doc("hooke")
    assert "sideways, about the pad edge (pads deployed)" in doc
    assert "is the binding one" in doc
    assert "stabiliser pads" in doc
    assert "on wheels" in doc
    assert "No tilt cut is claimed here" in doc


# ------------------------------------------------------------ GAP 7


@pytest.mark.parametrize("key", sorted(EXPECTED_APPARATUS))
def test_drawing_sheet_front_elevation_names_the_apparatus(key):
    apparatus = _apparatus_parts(key)
    svg = _projection_svg(ALL_TEMPLATES[key][1], "front", apparatus)
    for name in EXPECTED_APPARATUS[key]:
        assert name.upper() in svg, (key, name)


def test_drawing_sheet_front_without_apparatus_names_none():
    svg = _projection_svg(HOOKE_PARAMS, "front")
    for name in EXPECTED_APPARATUS["hooke"]:
        assert name.upper() not in svg


@pytest.mark.parametrize("key", sorted(EXPECTED_APPARATUS))
def test_drawing_sheet_internals_lists_the_apparatus(key):
    template, params, effector = ALL_TEMPLATES[key]
    svg = _internals_svg(
        params,
        apparatus=_apparatus_parts(key),
        end_effector=effector,
    )
    for name in EXPECTED_APPARATUS[key]:
        assert name.upper() in svg, (key, name)


def test_render_model_carries_the_apparatus():
    apparatus = _apparatus_parts("hooke")
    xml = build_render_xml(HOOKE_PARAMS, length_m=0.5, apparatus=apparatus)
    for index in range(len(apparatus)):
        assert f"apparatus_{index}" in xml
    xml_plain = build_render_xml(HOOKE_PARAMS, length_m=0.5)
    assert "apparatus_0" not in xml_plain


@pytest.mark.skipif(
    not visuals.renderer_available(),
    reason="no GL renderer on this machine",
)
def test_render_with_apparatus_draws_a_live_frame():
    from mimforge.visuals import MachineRenderer, MachineTimeline, frame_is_alive

    apparatus = _apparatus_parts("titration")
    renderer = MachineRenderer(
        TITRATION_PARAMS, width=320, height=240, apparatus=apparatus
    )
    try:
        state = MachineTimeline.rest(TITRATION_PARAMS).state_at(0.0)
        frame = renderer.render(state, "front")
        assert frame.shape == (240, 320, 3)
        assert frame_is_alive(frame)
    finally:
        renderer.close()


def test_machine_images_carry_apparatus_in_the_fallback():
    apparatus = _apparatus_parts("electrolysis")
    images = machine_image_data_uris(
        ELECTROLYSIS_PARAMS,
        use_renderer=False,
        apparatus_parts=apparatus,
        end_effector="clamp",
    )
    assert set(images) == {"front", "side", "top", "internals"}
    assert all(v.startswith("data:image/") for v in images.values())
    # The internals drawing is the SVG form rasterized: its
    # labels survive as drawn text, so check the SVG itself.
    svg = _internals_svg(
        ELECTROLYSIS_PARAMS, apparatus=apparatus, end_effector="clamp"
    )
    assert "SPOOL DRUM" not in svg
    assert "ELECTROLYTIC CELL" in svg


# ------------------------------------------------- SPOOL-BLIND (1)


@pytest.mark.parametrize(
    "end_effector,has_spool", [(None, True), ("servo_gate", False),
                               ("clamp", False), ("two_prong_gripper", True)]
)
def test_part_layout_follows_the_end_effector(end_effector, has_spool):
    parts = part_layout(HOOKE_PARAMS, end_effector=end_effector)
    ids = [p.part_id for p in parts]
    assert ("spool_drum" in ids) is has_spool
    assert ("release_gate" in ids) is has_spool
    assert len(ids) == (9 if has_spool else 7)


def test_part_layout_default_is_the_nine_part_gantry():
    ids = [p.part_id for p in part_layout(HOOKE_PARAMS)]
    assert ids == [
        "upright_left", "upright_right", "top_beam",
        "foot_left", "foot_right", "carriage",
        "spool_drum", "release_gate", "sensor_bracket",
    ]


# ------------------------------------------------- SPOOL-BLIND (2)


def _dossier_doc(key, **overrides):
    template, params, effector = ALL_TEMPLATES[key]
    db = PartsDB()
    tier_boms = {
        tier: generate_bom(
            db, tier,
            build_gantry(
                params, end_effector=effector,
                include_suspended_load=includes_suspended_load(template),
            ).part_ids,
        )
        for tier in TIERS
    }
    assessment = build_assessment(template)
    assessment.design_fingerprint = fingerprint_design(params)
    risk.sign(assessment, "Ada Teacher")
    kwargs = dict(
        project_title=f"{key.title()} Bench",
        template_data=template,
        params=params,
        tier_boms=tier_boms,
        assessment=assessment,
        code=generate_checked_code(
            template, params,
            include_suspended_load=includes_suspended_load(template),
        ),
        images={},  # images are exercised separately; keep this fast
        end_effector=effector,
    )
    kwargs.update(overrides)
    return dossier.build_dossier_html(**kwargs)


def test_dossier_servo_gate_shows_no_spool_anywhere():
    doc = _dossier_doc("titration")
    assert "Spool drum" not in doc
    assert "SPOOL DRUM" not in doc
    assert "Release gate" not in doc
    assert "RELEASE GATE" not in doc
    assert "END EFFECTOR" in doc
    assert "servo_gate" in doc


def test_dossier_clamp_shows_no_spool_anywhere():
    doc = _dossier_doc("electrolysis")
    assert "Spool drum" not in doc
    assert "SPOOL DRUM" not in doc
    assert "Release gate" not in doc
    assert "RELEASE GATE" not in doc
    assert "clamp" in doc


def test_dossier_pendulum_still_shows_the_spool():
    # The pendulum IS the spool machine: its dossier still
    # prices and builds the spool drum and release gate.
    doc = _dossier_doc("pendulum")
    assert "Spool drum" in doc
    assert "RELEASE GATE" in doc


def test_dossier_hooke_shows_no_spool_parts():
    # Stage C fix: a Hooke bench carries no pendulum release
    # mechanism, so no part, step or price in its dossier may
    # name the spool drum or the release gate.
    doc = _dossier_doc("hooke")
    assert "Spool drum" not in doc
    assert "SPOOL DRUM" not in doc
    assert "Release gate" not in doc
    assert "RELEASE GATE" not in doc
    # Residue (gap 6) closed: the manifest's declared end
    # effector no longer names the spool default either -- it
    # states "none fitted", and the design-parameters dump
    # lists no spool dimensions. (The generic platform hazard
    # in risk.py still names "the line or spool" -- that is the
    # shared gantry hazard wording, true of the pendulum that
    # carries one, not a claim about this machine's fitted
    # hardware -- so the dossier is not asserted spool-free
    # as a whole; the blueprint, which carries no hazard
    # table, is.)
    assert "spool drum and release gate" not in doc
    assert "none fitted" in doc


def test_dossier_manifest_follows_the_end_effector():
    derived = dossier._derive_manifest(
        TITRATION_PARAMS, _gen.TITRATION_TEMPLATE,
        end_effector="servo_gate",
    )
    assert derived is not None
    assert derived["end_effector"] == "servo_gate"
    default = dossier._derive_manifest(
        TITRATION_PARAMS, _gen.TITRATION_TEMPLATE
    )
    assert default is not None
    assert "spool" in str(default["end_effector"]).lower()


# ------------------------------------------- density / optics / generated


def test_density_variations_are_hand_computed():
    # Wa held at the worked S3 row (3.90 N): U_w = Wa / RD
    # solid, U_L = RD liquid x U_w, Ww/WL = Wa - U.
    variations = build_variations(load_template_data("density"))
    assert variations is not None and variations["key"] == "density"
    rows = {tuple(r["cells"]): r for r in variations["rows"]}
    assert len(rows) == 20  # five solids x four liquids
    assert rows[("7.80", "0.80", "3.90", "0.50", "3.40",
                 "0.40", "3.50")]
    assert rows[("2.60", "0.80", "3.90", "1.50", "2.40",
                 "1.20", "2.70")]
    assert rows[("7.80", "1.20", "3.90", "0.50", "3.40",
                 "0.60", "3.30")]
    assert [r["cells"] for r in variations["rows"] if r["worked"]] == [
        ["7.80", "0.80", "3.90", "0.50", "3.40", "0.40", "3.50"]
    ]
    for row in variations["rows"]:
        solid_rd, liquid_rd = row["cells"][0], row["cells"][1]
        result = inspector_compute(
            "density",
            {"sel-solid-rd": solid_rd, "sel-liquid-rd": liquid_rd},
        )
        assert result["weight_water_n"] == pytest.approx(
            float(row["cells"][4]), abs=0.005
        )
        assert result["weight_liquid_n"] == pytest.approx(
            float(row["cells"][6]), abs=0.005
        )


def test_optics_variations_are_hand_computed():
    # Snell: sin r = sin i / n. i = 60, n = 1.50 -> sin r
    # 0.577, r 35.3 degrees (worked table: 35, n_row 1.51).
    variations = build_variations(load_template_data("optics"))
    assert variations is not None and variations["key"] == "optics"
    rows = {tuple(r["cells"]): r for r in variations["rows"]}
    assert len(rows) == 20  # five angles x four indices
    assert rows[("60", "1.50", "0.866", "0.577", "35.3")]
    assert rows[("20", "1.50", "0.342", "0.228", "13.2")]
    assert rows[("60", "1.33", "0.866", "0.651", "40.6")]
    assert [r["cells"] for r in variations["rows"] if r["worked"]] == [
        ["60", "1.50", "0.866", "0.577", "35.3"]
    ]
    assert any(
        "no optics mass is invented" in note
        for note in variations["notes"]
    )
    for row in variations["rows"]:
        result = inspector_compute(
            "optics",
            {
                "sel-incidence": row["cells"][0],
                "sel-refractive-index": row["cells"][1],
            },
        )
        assert result["r_deg"] == pytest.approx(
            float(row["cells"][4]), abs=0.05
        )
        assert result["n_check"] == pytest.approx(
            float(row["cells"][1])
        )


def _generated_template(*, with_axes=True):
    from mimforge.generated_practical import (
        build_generated_practical,
    )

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


def test_generated_variations_state_axes_not_results():
    variations = build_variations(_generated_template())
    assert variations is not None
    assert variations["key"] == "generated"
    assert [r["cells"][1] for r in variations["rows"]] == [
        "20 degC", "40 degC", "60 degC",
    ]
    assert not any(r["worked"] for r in variations["rows"])
    for row in variations["rows"]:
        assert "teacher to confirm" in row["cells"][0]
        assert "no practical result" in row["cells"][5]
    assert any(
        "machine-only" in note for note in variations["notes"]
    )


def test_generated_variations_machine_only_without_axes():
    variations = build_variations(_generated_template(with_axes=False))
    assert variations is not None
    assert variations["key"] == "generated"
    assert len(variations["rows"]) == 12  # 4 repeats x 3 positions
    for row in variations["rows"]:
        assert "machine-only" in row["cells"][0]
        assert "not a practical variation" in row["cells"][5]
    assert not any(r["worked"] for r in variations["rows"])
    assert any(
        "No numeric variation axis was recovered" in note
        for note in variations["notes"]
    )


def test_generated_payload_from_declared_carrier_and_rows():
    template = _generated_template()
    assert payload_for_template(template) == 0.0
    template["generated_practical"]["carrier_mass_kg"] = 0.4
    assert payload_for_template(template) == pytest.approx(0.4)
    template = _generated_template()
    template["observation_spec"]["columns"].append(
        {"key": "mass_g", "label": "mass", "unit": "g",
         "precision": 0}
    )
    for row, mass in zip(
        template["observation_spec"]["rows"], (250, 500)
    ):
        row["mass_g"] = mass
    assert payload_for_template(template) == pytest.approx(0.5)


def test_density_optics_worked_examples_carry_the_whole_practical():
    density = build_worked_example(load_template_data("density"))
    assert density is not None
    assert len(density["method"]) == 10
    assert len(density["precautions"]) >= 2
    assert len(density["discrepancy_checks"]) >= 3
    joined = " ".join(density["steps"])
    assert "Relative density of liquid L" in joined
    optics = build_worked_example(load_template_data("optics"))
    assert optics is not None
    assert len(optics["method"]) == 11
    joined = " ".join(optics["steps"])
    assert "Refractive index n" in joined
