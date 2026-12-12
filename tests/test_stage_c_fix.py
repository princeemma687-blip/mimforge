"""Stage C fix tests: no pendulum hardware in the four
non-pendulum blueprints, and the default 3D camera on the
robot teacher's face side.

Defect 1 (binding rule, Prince 2026-11-26): a pendulum bob
on a string in a Hooke / moments / titration / electrolysis
blueprint reads as a pendulum-only machine. The pendulum
sample keeps all four parts; the other four lose the
suspension line, the suspended mass, the spool drum and the
release gate -- in the scene spec, the CAD, the BOM, the
build steps, the wiring and the renders alike. The robot's
wrist target never moves with that decision: it is the
design's working point, not the mass part.

Defect 2: the old fixed ISO camera stood on the opposite
side from the robot's face, so the visor and eyes were never
visible in the default view. The default camera now stands
at the face azimuth, plus the ISO obliquity that keeps the
bench readable, derived from the visor in the scene itself.
"""

from __future__ import annotations

import math
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import proof_blueprints as proofgen  # noqa: E402

from mimforge.blueprint3d import (  # noqa: E402
    _CAMERA_FACE_OBLIQUITY_RAD,
    camera_frame_mm,
    default_camera_home_mm,
    default_camera_target_mm,
    includes_suspended_load,
    robot_face_azimuth_rad,
    scene_bbox_mm,
    scene_spec_from_params,
)
from mimforge.delivery import design_parameters  # noqa: E402
from mimforge.design import (  # noqa: E402
    GantryParameters,
    build_gantry,
)
from mimforge.manifest import manifest_from_design  # noqa: E402
from mimforge.templates import load_template_data  # noqa: E402
from mimforge.visuals import build_render_xml, part_layout  # noqa: E402

PENDULUM_PARAMS = GantryParameters(
    span_mm=800.0, height_mm=1300.0, section_mm=50.0,
    base_depth_mm=360.0, foot_height_mm=24.0,
    carriage_width_mm=140.0, carriage_height_mm=70.0,
    spool_radius_mm=30.0, spool_length_mm=80.0,
    carriage_x_mm=120.0, suspension_range_mm=(600.0, 1100.0),
)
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

#: (template data, params, end effector) per practical, the
#: proof generator's own cases.
CASES = {
    "pendulum": (load_template_data("pendulum"), PENDULUM_PARAMS, None),
    "hooke": (load_template_data("hooke"), HOOKE_PARAMS, None),
    "moments": (load_template_data("moments"), MOMENTS_PARAMS, None),
    "titration": (
        proofgen.TITRATION_TEMPLATE, TITRATION_PARAMS, "servo_gate",
    ),
    "electrolysis": (
        proofgen.ELECTROLYSIS_TEMPLATE, ELECTROLYSIS_PARAMS, "clamp",
    ),
}

#: The robot's wrist target per practical, in millimetres --
#: the design's working point, which must not move when the
#: suspended mass is taken away.
WRIST_TARGETS_MM = {
    "pendulum": [120.0, 0.0, 450.0],
    "hooke": [0.0, 0.0, 600.0],
    "moments": [-100.0, 0.0, 700.0],
    "titration": [60.0, 0.0, 525.0],
    "electrolysis": [200.0, 0.0, 300.0],
}

PENDULUM_PARTS = (
    "Suspension line", "Suspended mass", "Spool drum", "Release gate",
)


def _spec(key):
    template, params, effector = CASES[key]
    return scene_spec_from_params(
        params, scene_props=template.get("scene_props"),
        template_data=template, end_effector=effector,
    )


def _part_names(spec):
    return [part["name"] for part in spec["parts"]]


# ------------------------------------------------------------ defect 1


def test_includes_suspended_load_is_pendulum_only():
    assert includes_suspended_load(CASES["pendulum"][0]) is True
    for key in ("hooke", "moments", "titration", "electrolysis"):
        assert includes_suspended_load(CASES[key][0]) is False, key
    # Density and optics join the non-pendulum seven.
    for name in ("density", "optics"):
        assert includes_suspended_load(
            load_template_data(name)
        ) is False, name
    # A generated practical never inherits the pendulum's
    # spool/release/suspension, by any of its marks.
    assert includes_suspended_load(
        {"template_id": "generated-heating-water-abc123"}
    ) is False
    assert includes_suspended_load({
        "generated_practical": {"built_from_video": True},
        "template_id": "waec-physics-simple-pendulum",
    }) is False
    # ...unless the template explicitly declares a suspended
    # load of its own.
    assert includes_suspended_load({
        "template_id": "generated-heating-water-abc123",
        "includes_suspended_load": True,
    }) is True
    assert includes_suspended_load({
        "template_id": "generated-heating-water-abc123",
        "machine_design_hint": {"suspended_load": True},
    }) is True
    # Unknown / absent non-generated template keeps exactly
    # what it had: the generic gantry IS a pendulum-style
    # machine.
    assert includes_suspended_load(None) is True
    assert includes_suspended_load({}) is True
    assert includes_suspended_load({"template_id": "unknown"}) is True


def test_pendulum_scene_spec_still_carries_all_four_parts():
    names = _part_names(_spec("pendulum"))
    for name in PENDULUM_PARTS:
        assert name in names, name
    assert len(names) == 11


@pytest.mark.parametrize("key", ["hooke", "moments", "titration", "electrolysis"])
def test_non_pendulum_scene_specs_carry_no_pendulum_parts(key):
    names = _part_names(_spec(key))
    for name in PENDULUM_PARTS:
        assert name not in names, (key, name)
    # 6 gantry parts + sensor bracket: nothing else where
    # the spool drum, gate, line and mass used to sit.
    assert len(names) == 7, (key, names)


@pytest.mark.parametrize("key", sorted(CASES))
def test_wrist_target_unchanged_without_the_mass(key):
    spec = _spec(key)
    assert spec["robot_pose"]["target_mm"] == pytest.approx(
        WRIST_TARGETS_MM[key], abs=1e-9
    )
    # The wrist itself lands on it: the verifier's check, in
    # the suite, so a scene that moved the target cannot pass
    # here and pass there.
    wrist = next(
        part for part in spec["robot_parts"]
        if part["name"] == "Robot — Wrist"
    )
    assert wrist["position_mm"] == pytest.approx(
        WRIST_TARGETS_MM[key], abs=1.0
    )


def test_hooke_demo_holds_the_slotted_masses_not_a_suspended_mass():
    from mimforge.blueprint3d import demo_spec_for_template

    spec = _spec("hooke")
    demo = demo_spec_for_template(CASES["hooke"][0], spec)
    assert demo is not None
    names = set(_part_names(spec)) | {
        part["name"] for part in spec.get("apparatus_parts", [])
    }
    for step in demo["steps"]:
        for part_name in step["moves"]:
            assert part_name in names, part_name
            assert part_name not in (
                "Suspended mass", "Suspension line",
            ), part_name
    # The masses move in every step: the load the demo hangs
    # is the practical's own slotted masses.
    assert any(
        "Slotted masses" in step["moves"]
        for step in demo["steps"]
    )
    # One zero + five loads + unload + zero check.
    assert len(demo["steps"]) == 8


def test_pendulum_demo_still_swings_the_suspended_mass():
    from mimforge.blueprint3d import demo_spec_for_template

    spec = _spec("pendulum")
    demo = demo_spec_for_template(CASES["pendulum"][0], spec)
    assert demo is not None
    moved = set()
    for step in demo["steps"]:
        moved.update(step["moves"])
    assert "Suspended mass" in moved
    assert "Suspension line" in moved


def test_build_gantry_drops_the_spool_without_a_suspended_load():
    default = build_gantry(HOOKE_PARAMS)
    assert "spool_drum" in default.part_ids
    assert "release_gate" in default.part_ids
    assert len(default.part_ids) == 9
    bare = build_gantry(HOOKE_PARAMS, include_suspended_load=False)
    assert "spool_drum" not in bare.part_ids
    assert "release_gate" not in bare.part_ids
    assert len(bare.part_ids) == 7
    # A servo gate already dropped them; the flag changes
    # nothing there.
    assert "spool_drum" not in build_gantry(
        TITRATION_PARAMS, end_effector="servo_gate",
        include_suspended_load=False,
    ).part_ids


def test_part_layout_and_render_xml_drop_the_spool_without_a_suspended_load():
    bare_ids = [p.part_id for p in part_layout(
        HOOKE_PARAMS, include_suspended_load=False)]
    assert "spool_drum" not in bare_ids
    assert "release_gate" not in bare_ids
    assert "spool_drum" in [
        p.part_id for p in part_layout(HOOKE_PARAMS)
    ]
    xml = build_render_xml(
        HOOKE_PARAMS, length_m=0.5, include_suspended_load=False,
    )
    for token in ('name="line"', 'name="mass"', 'material="brass"',
                  'material="red"', 'euler="1.5707963 0 0"'):
        assert token not in xml, token
    xml = build_render_xml(HOOKE_PARAMS, length_m=0.5)
    for token in ('name="line"', 'name="mass"', 'material="brass"'):
        assert token in xml, token
    # The qpos layout does not move: the spool, gate and
    # swing joints stay, so a saved trajectory still means
    # the same thing -- only their geoms are gone.
    import mujoco

    model = mujoco.MjModel.from_xml_string(xml)
    assert model.nq == 8
    model_bare = mujoco.MjModel.from_xml_string(
        build_render_xml(
            HOOKE_PARAMS, length_m=0.5, include_suspended_load=False,
        )
    )
    assert model_bare.nq == 8
    assert model_bare.ngeom < model.ngeom


def _tier_boms_with_flag(params, template_data, effector,
                         include_suspended_load):
    """The proof generator's _tier_boms with the suspended-load
    flag spelled out -- the old totals, before the fix, are
    this with True; the new totals are proofgen._tier_boms
    itself. Passing template_data=None would also drop the
    apparatus and the robot, so it cannot stand in for the
    old total."""
    from mimforge.bom import (
        TIERS, PartsDB, generate_bom_for_template,
    )

    db = PartsDB()
    part_ids = build_gantry(
        params, end_effector=effector,
        include_suspended_load=include_suspended_load,
    ).part_ids
    return {
        tier: generate_bom_for_template(
            db, tier, part_ids, template_data,
            include_robot=True,
        )
        for tier in TIERS
    }


def test_proof_bom_totals_drop_only_the_spool_lines():
    # Hooke and moments lose exactly the spool drum +
    # release servo lines, at every tier; titration and
    # electrolysis already priced neither, so theirs do not
    # move; the pendulum keeps both.
    from mimforge.bom import TIERS

    drops = {"prototype": 7_000, "professional": 26_000,
             "industrial": 63_000}
    for key in ("hooke", "moments"):
        template, params, effector = CASES[key]
        new = proofgen._tier_boms(params, template, effector)
        old = _tier_boms_with_flag(params, template, effector, True)
        for tier in TIERS:
            assert old[tier].total_ngn - new[tier].total_ngn == drops[tier], (
                key, tier,
            )
    assert proofgen._tier_boms(
        HOOKE_PARAMS, CASES["hooke"][0], None
    )["prototype"].total_ngn == 319_500
    assert proofgen._tier_boms(
        MOMENTS_PARAMS, CASES["moments"][0], None
    )["prototype"].total_ngn == 300_500
    for key in ("titration", "electrolysis", "pendulum"):
        template, params, effector = CASES[key]
        new = proofgen._tier_boms(params, template, effector)
        old = _tier_boms_with_flag(params, template, effector, True)
        for tier in TIERS:
            assert old[tier].total_ngn == new[tier].total_ngn, (key, tier)


# ------------------------------------------------------------ defect 2


@pytest.mark.parametrize("key", sorted(CASES))
def test_robot_face_azimuth_is_minus_x(key):
    # The visor sits on the head's -X face in every scene.
    assert robot_face_azimuth_rad(_spec(key)) == pytest.approx(
        -math.pi / 2, abs=1e-9
    )


@pytest.mark.parametrize("key", sorted(CASES))
def test_default_camera_home_is_on_the_face_side(key):
    spec = _spec(key)
    home = spec["camera_home_mm"]
    assert home is not None
    # On the face side, not the back: negative X.
    assert home[0] < 0
    # At the face azimuth plus the ISO obliquity, exactly --
    # measured from the target, because the home stands off
    # from the machine-plus-robot centre, not from the origin.
    face = robot_face_azimuth_rad(spec)
    target0 = default_camera_target_mm(spec)
    azimuth = math.atan2(
        home[0] - target0[0], home[2] - target0[2]
    )
    assert azimuth == pytest.approx(
        face + _CAMERA_FACE_OBLIQUITY_RAD, abs=0.01
    )
    assert home == pytest.approx(
        default_camera_home_mm(spec), abs=1e-9
    )
    # The distance is SOLVED, not the old fixed home: the
    # frame at the target plane spans the floor to 50 mm
    # above the machine's top (see test_camera_frame_*).
    target = default_camera_target_mm(spec)
    assert spec["camera_target_mm"] == pytest.approx(target, abs=1e-9)
    top = scene_bbox_mm(spec)["max_mm"][2]
    assert target[1] == pytest.approx(top / 2.0, abs=1e-9)
    assert home[1] == pytest.approx(0.62 * top, abs=1e-9)
    bottom, frame_top = camera_frame_mm(spec)
    assert frame_top == pytest.approx(top + 50.0, abs=1.0)
    assert bottom <= 0.0


def test_default_camera_home_without_a_face_is_the_old_home():
    spec = {
        "overall_mm": [800.0, 360.0, 1350.0],
        "robot_parts": [],
    }
    assert default_camera_home_mm(spec) == pytest.approx(
        [800.0 * 0.95, 1350.0 * 1.05, 360.0 * 2.4 + 800.0 * 0.55],
        abs=1e-9,
    )


# ------------------------------------------------- the whole document


def _full_build(template_data, end_effector=None):
    """One blueprint document through the real builder, the
    proof generator's path -- the place a leftover spool
    string would actually reach Prince."""
    from mimforge import blueprint, risk
    from mimforge.delivery import (
        build_assessment, fingerprint_design, generate_checked_code,
    )
    from mimforge.manifest import manifest_from_design

    params = PENDULUM_PARAMS
    manifest = manifest_from_design(
        params, template_data=template_data, end_effector=end_effector,
        include_suspended_load=includes_suspended_load(template_data),
    )
    assessment = build_assessment(template_data)
    assessment.design_fingerprint = fingerprint_design(params)
    risk.sign(assessment, "Ada Teacher")
    return blueprint.build_blueprint_html(
        project_title="Practical Bench",
        template_data=template_data,
        params=params,
        tier_boms=proofgen._tier_boms(params, template_data, end_effector),
        assessment=assessment,
        code=generate_checked_code(
            template_data, params,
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


@pytest.mark.parametrize("key", ["hooke", "moments"])
def test_non_pendulum_blueprint_names_no_spool_part(key):
    template, _params, effector = CASES[key]
    doc = _full_build(template, end_effector=effector)
    for token in ("Spool drum", "SPOOL DRUM", "Release gate",
                  "RELEASE GATE"):
        assert token not in doc, (key, token)
    # The intro names the working point, not a suspended load.
    assert "suspended load at the mid suspension length" not in doc
    assert "holding the working point" in doc
    # The residue (gap 6) is gone: no "spool" string anywhere in
    # the whole document -- not in the specification table, the
    # manifest inside it, section 08, the design-parameters
    # table, or the controller source dump. The manifest states
    # the absence plainly instead of naming a part that was
    # never fitted: "none fitted", rendered three times (the
    # specification table, the manifest inside it, section 08).
    assert "spool" not in doc.lower(), key
    assert "spool drum and release gate" not in doc
    assert doc.count("none fitted") == 3, key
    # The positioning axes are untouched: the carriage still
    # travels the beam and the working point is still held in
    # the suspension axis, so the axes row still reads the same.
    assert "carriage_x, suspension_z" in doc


def test_pendulum_blueprint_still_names_its_spool():
    doc = _full_build(CASES["pendulum"][0])
    assert "Spool drum" in doc
    assert "suspended load at the mid suspension length" in doc
    # The pendulum keeps its end effector and its spool
    # dimensions: the dump still lists them, because the part
    # exists on this machine.
    assert "spool drum and release gate" in doc
    assert "spool_length_mm" in doc
    assert "spool_radius_mm" in doc


# ------------------------------------------------- the manifest
# Residue (gap 6): the manifest's declared end effector named
# the spool default for Hooke / moments, whose scene, BOM,
# wiring and build steps no longer contain any spool -- and the
# design-parameters dump listed spool dimensions for a part
# that was never fitted. No part name is invented to fill the
# gap: the manifest states "none fitted", and the dump drops
# the spool keys.


def test_manifest_with_no_end_effector_or_suspended_load():
    template, params, _effector = CASES["hooke"]
    manifest = manifest_from_design(
        params, template_data=template,
        include_suspended_load=False,
    )
    assert manifest.end_effector == "none fitted"
    # The same answer from the built gantry: its parts carry
    # no spool drum and no release gate.
    built = manifest_from_design(
        build_gantry(params, include_suspended_load=False),
        include_suspended_load=False,
    )
    assert built.end_effector == "none fitted"
    # The allowed motions do not change with the wording: the
    # base primitives belong to the platform, not the spool.
    assert set(manifest.allowed_primitives) >= {
        "reach", "translate", "hold", "release",
    }


def test_manifest_keeps_the_spool_for_the_pendulum():
    template, params, _effector = CASES["pendulum"]
    manifest = manifest_from_design(params, template_data=template)
    assert manifest.end_effector == "spool drum and release gate"


def test_manifest_declared_end_effector_wins_over_no_spool():
    # Titration and electrolysis declare their own hardware;
    # the flag never overrides a declaration.
    template, params, effector = CASES["titration"]
    manifest = manifest_from_design(
        params, template_data=template, end_effector=effector,
        include_suspended_load=False,
    )
    assert manifest.end_effector == "servo_gate"
    template, params, effector = CASES["electrolysis"]
    manifest = manifest_from_design(
        params, template_data=template, end_effector=effector,
        include_suspended_load=False,
    )
    assert manifest.end_effector == "clamp"
    # An explicit end effector wins even for a Hooke bench.
    template, params, _effector = CASES["hooke"]
    manifest = manifest_from_design(
        params, template_data=template, end_effector="servo_gate",
        include_suspended_load=False,
    )
    assert manifest.end_effector == "servo_gate"


def test_design_parameters_drop_the_spool_without_a_suspended_load():
    dumped = design_parameters(
        HOOKE_PARAMS, include_suspended_load=False
    )
    assert "spool_length_mm" not in dumped
    assert "spool_radius_mm" not in dumped
    # Every other dimension is still there, unchanged.
    assert dumped["span_mm"] == 700.0
    assert dumped["suspension_low_mm"] == 300.0
    # The default keeps the dump whole, and the pendulum's own
    # spool dimensions survive: the shared dataclass defaults
    # were not changed for the pendulum path.
    assert "spool_length_mm" in design_parameters(HOOKE_PARAMS)
    pendulum_dumped = design_parameters(PENDULUM_PARAMS)
    assert pendulum_dumped["spool_length_mm"] == 80.0
    assert pendulum_dumped["spool_radius_mm"] == 30.0


def test_density_optics_generated_scenes_carry_no_pendulum_parts():
    cases = [
        (
            load_template_data("density"),
            GantryParameters(
                span_mm=800.0, height_mm=1200.0,
                base_depth_mm=400.0, carriage_x_mm=0.0,
                suspension_range_mm=(700.0, 900.0),
            ),
        ),
        (
            load_template_data("optics"),
            GantryParameters(
                span_mm=800.0, height_mm=1100.0,
                base_depth_mm=420.0, carriage_x_mm=0.0,
                suspension_range_mm=(800.0, 1000.0),
            ),
        ),
        (
            {
                "template_id": "generated-heating-water-abc123",
                "practical": {"id": "generated-heating-water-abc123"},
                "generated_practical": {"built_from_video": True},
                "steps": [
                    {"order": 1, "title": "Fill the beaker",
                     "apparatus_refs": ["beaker"]},
                ],
                "scene_props": [
                    {
                        "name": "beaker", "shape": "box",
                        "size_mm": [120, 80, 60],
                        "colour": "#8a929a", "at": "bench",
                        "offset_mm": [0, 0, 30],
                    }
                ],
            },
            HOOKE_PARAMS,
        ),
    ]
    for template, params in cases:
        spec = scene_spec_from_params(
            params, scene_props=template.get("scene_props"),
            template_data=template,
        )
        names = _part_names(spec)
        for part in PENDULUM_PARTS:
            assert part not in names, (template["template_id"], part)
        assert len(names) == 7, names
        assert "demo" in spec, template["template_id"]
        for step in spec["demo"]["steps"]:
            for moved in step["moves"]:
                assert moved not in PENDULUM_PARTS
