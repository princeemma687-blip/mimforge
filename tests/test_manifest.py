"""Capability manifest + task-plan export (Stage 2, Wave 1-C).

The manifest states what one built machine body can do; the
task-plan validator refuses any plan that commands motion the body
cannot do, with plain-words reasons and never a silent clamp; the
export binds a validated plan to its manifest by digest; and the
signed delivery package carries both files.
"""

from __future__ import annotations

import json
import math

import pytest

from mimforge import delivery, risk, signing
from mimforge.design import GantryParameters, build_gantry
from mimforge.manifest import (
    CapabilityManifest,
    TaskPlanError,
    export_task_plan,
    manifest_digest,
    manifest_from_design,
    validate_task_plan,
)
from mimforge.models import MachineDesign, MotionPrimitiveType, SafetyLimits
from mimforge.templates import load_template_data


@pytest.fixture(scope="module")
def template_data():
    return load_template_data("pendulum")


def _design():
    return build_gantry(GantryParameters())


def _manifest(**kwargs):
    return manifest_from_design(_design(), SafetyLimits(), **kwargs)


def _plan(**overrides):
    plan = {
        "task_id": "t1",
        "title": "Move and release",
        "steps": [
            {"action": "reach", "target_mm": 100.0, "speed_mm_s": 50.0},
            {"action": "release"},
        ],
    }
    plan.update(overrides)
    return plan


# ------------------------------------------------------------ derivation


def test_manifest_derives_from_a_real_gantry_design():
    manifest = _manifest()
    assert manifest.platform_id == "bench_gantry"
    # Reach: half the 600 mm span, less one 40 mm upright section,
    # less half the 120 mm carriage width = 200 mm from the centre.
    assert manifest.reach_mm == 200.0
    assert manifest.max_tool_speed_mm_s == 250.0
    assert manifest.max_payload_kg is None
    assert manifest.axis_count == 2
    assert manifest.axes == ["carriage_x", "suspension_z"]
    assert manifest.end_effector == "spool drum and release gate"
    assert set(manifest.allowed_primitives) == {
        "reach",
        "translate",
        "hold",
        "release",
    }
    assert manifest.allowed_primitive_types == [
        MotionPrimitiveType.REACH,
        MotionPrimitiveType.TRANSLATE,
        MotionPrimitiveType.HOLD,
        MotionPrimitiveType.RELEASE,
    ]
    ranges = manifest.parameter_ranges
    assert ranges["tool_speed_mm_s"] == {
        "min": 0.0,
        "max": 250.0,
        "unit": "mm/s",
    }
    assert ranges["suspension_length_mm"] == {
        "min": 500.0,
        "max": 1000.0,
        "unit": "mm",
    }
    assert ranges["carriage_x_mm"] == {
        "min": -200.0,
        "max": 200.0,
        "unit": "mm",
    }
    assert manifest.qnx_ref == {
        "monitor_priority": 60,
        "controller_priority": 50,
        "heartbeat_priority": 51,
        "resmgr_priority": 40,
        "simulated_gate_priority": 45,
        "heartbeat_ms": 100,
        "heartbeat_deadline_ms": 300,
        "heartbeat_deadline_rule": (
            "3x the heartbeat interval declared in HELLO"
        ),
        "latching": (
            "first stop reason wins; only a deliberate RESET clears "
            "a latched stop; a stop never auto-resumes"
        ),
        "protocol": "safety_protocol.h",
        "protocol_version": 1,
        "speed_cap_um_s": 250000,
    }


def test_manifest_tracks_design_dimensions_and_limits():
    manifest = manifest_from_design(
        build_gantry(GantryParameters(span_mm=800.0)),
        SafetyLimits(max_tool_speed_mm_s=100.0, max_payload_kg=2.5),
    )
    assert manifest.reach_mm == 300.0
    assert manifest.max_tool_speed_mm_s == 100.0
    assert manifest.max_payload_kg == 2.5
    assert manifest.parameter_ranges["tool_speed_mm_s"]["max"] == 100.0
    assert manifest.parameter_ranges["carriage_x_mm"] == {
        "min": -300.0,
        "max": 300.0,
        "unit": "mm",
    }


def test_manifest_accepts_bare_parameters_and_machine_design():
    from_params = manifest_from_design(GantryParameters())
    assert from_params.reach_mm == 200.0
    machine = MachineDesign(
        platform_id="bench_gantry",
        parameters={
            "span_mm": 600.0,
            "section_mm": 40.0,
            "carriage_width_mm": 120.0,
            "suspension_low_mm": 500.0,
            "suspension_high_mm": 1000.0,
        },
        end_effectors=["gripper"],
    )
    from_machine = manifest_from_design(machine, SafetyLimits())
    assert from_machine.reach_mm == 200.0
    assert from_machine.end_effector == "gripper"
    assert "grasp" in from_machine.allowed_primitives
    # A fitted gripper adds grasp; it never removes the platform set.
    assert "release" in from_machine.allowed_primitives


def test_reach_is_null_with_a_plain_reason_when_dimensions_missing():
    machine = MachineDesign(platform_id="bench_gantry", parameters={})
    manifest = manifest_from_design(machine, SafetyLimits())
    assert manifest.reach_mm is None
    assert "span_mm" in manifest.reach_note
    assert "cannot be stated" in manifest.reach_note
    assert "carriage_x_mm" not in manifest.parameter_ranges


def test_manifest_refuses_a_nonsensical_speed_cap():
    with pytest.raises(ValueError):
        manifest_from_design(
            _design(), SafetyLimits(max_tool_speed_mm_s=0.0)
        )
    with pytest.raises(ValueError):
        manifest_from_design(
            _design(), SafetyLimits(max_tool_speed_mm_s=float("nan"))
        )


def test_manifest_round_trip_is_json_safe():
    manifest = _manifest()
    data = manifest.to_dict()
    json.dumps(data)  # must not raise: JSON-safe
    restored = CapabilityManifest.from_dict(data)
    assert restored == manifest
    assert restored.to_dict() == data
    assert manifest_digest(restored) == manifest_digest(manifest)


def test_manifest_round_trip_keeps_an_unknown_reach():
    machine = MachineDesign(platform_id="bench_gantry", parameters={})
    manifest = manifest_from_design(machine, SafetyLimits())
    restored = CapabilityManifest.from_dict(manifest.to_dict())
    assert restored.reach_mm is None
    assert restored.reach_note == manifest.reach_note


def test_manifest_from_dict_rejects_an_unknown_primitive():
    data = _manifest().to_dict()
    data["allowed_primitives"] = ["fly"]
    with pytest.raises(ValueError):
        CapabilityManifest.from_dict(data)


# ------------------------------------------------------------ validation


def test_valid_plan_passes():
    valid, reasons = validate_task_plan(_plan(), _manifest())
    assert valid
    assert reasons == []


def test_validation_rejects_an_action_the_body_cannot_do():
    plan = _plan(steps=[{"action": "cut", "speed_mm_s": 10.0}])
    valid, reasons = validate_task_plan(plan, _manifest())
    assert not valid
    assert any("cut" in r and "cannot do" in r for r in reasons)


def test_validation_rejects_a_speed_over_the_cap():
    plan = _plan(steps=[{"action": "reach", "speed_mm_s": 251.0}])
    valid, reasons = validate_task_plan(plan, _manifest())
    assert not valid
    assert any("251.0 mm/s" in r and "250.0 mm/s" in r for r in reasons)


def test_validation_accepts_a_speed_exactly_at_the_cap():
    plan = _plan(steps=[{"action": "reach", "speed_mm_s": 250.0}])
    valid, _ = validate_task_plan(plan, _manifest())
    assert valid


def test_validation_rejects_a_target_beyond_reach():
    plan = _plan(steps=[{"action": "reach", "target_mm": 201.0}])
    valid, reasons = validate_task_plan(plan, _manifest())
    assert not valid
    assert any("201.0 mm" in r and "200.0 mm" in r for r in reasons)


def test_validation_accepts_a_target_exactly_at_reach():
    plan = _plan(steps=[{"action": "reach", "target_mm": -200.0}])
    valid, _ = validate_task_plan(plan, _manifest())
    assert valid


def test_validation_rejects_a_target_when_reach_is_unknown():
    machine = MachineDesign(platform_id="bench_gantry", parameters={})
    manifest = manifest_from_design(machine, SafetyLimits())
    plan = _plan(steps=[{"action": "reach", "target_mm": 10.0}])
    valid, reasons = validate_task_plan(plan, manifest)
    assert not valid
    assert any("reach is unknown" in r for r in reasons)


def test_validation_rejects_a_parameter_change_outside_its_range():
    plan = _plan(
        steps=[
            {
                "action": "hold",
                "parameter_changes": {"suspension_length_mm": 1200.0},
            }
        ]
    )
    valid, reasons = validate_task_plan(plan, _manifest())
    assert not valid
    assert any(
        "suspension_length_mm" in r and "500.0 to 1000.0" in r
        for r in reasons
    )


def test_validation_accepts_a_parameter_change_inside_its_range():
    plan = _plan(
        steps=[
            {
                "action": "hold",
                "parameter_changes": {"suspension_length_mm": 750.0},
            }
        ]
    )
    valid, _ = validate_task_plan(plan, _manifest())
    assert valid


def test_validation_rejects_an_unknown_parameter():
    plan = _plan(
        steps=[
            {
                "action": "hold",
                "parameter_changes": {"mystery_knob": 3.0},
            }
        ]
    )
    valid, reasons = validate_task_plan(plan, _manifest())
    assert not valid
    assert any("mystery_knob" in r for r in reasons)


def test_validation_rejects_unknown_fields():
    plan = _plan(surprise=True)
    valid, reasons = validate_task_plan(plan, _manifest())
    assert not valid
    assert any("surprise" in r for r in reasons)
    plan = _plan(steps=[{"action": "hold", "wiggle": 1.0}])
    valid, reasons = validate_task_plan(plan, _manifest())
    assert not valid
    assert any("wiggle" in r for r in reasons)


def test_validation_rejects_a_malformed_plan_shape():
    manifest = _manifest()
    for bad in (None, [], "run it", _plan(task_id=""), _plan(title="  ")):
        valid, reasons = validate_task_plan(bad, manifest)
        assert not valid
        assert reasons
    for bad_steps in (None, "steps", [], [{"action": "hold"}, "nope"]):
        valid, reasons = validate_task_plan(
            _plan(steps=bad_steps), manifest
        )
        assert not valid
        assert reasons


def test_validation_rejects_negative_and_non_finite_speeds():
    manifest = _manifest()
    for bad_speed in (-1.0, float("nan"), float("inf"), "fast"):
        plan = _plan(
            steps=[{"action": "reach", "speed_mm_s": bad_speed}]
        )
        valid, reasons = validate_task_plan(plan, manifest)
        assert not valid
        assert reasons


def test_validation_collects_every_failure_at_once():
    plan = {
        "task_id": "t9",
        "title": "Bad in every way",
        "steps": [
            {"action": "cut", "speed_mm_s": 999.0, "target_mm": 999.0},
            {
                "action": "hold",
                "parameter_changes": {"suspension_length_mm": 5.0},
            },
        ],
    }
    valid, reasons = validate_task_plan(plan, _manifest())
    assert not valid
    assert len(reasons) == 4  # unknown action + speed + target + range


def test_digest_binds_the_plan_to_the_body_it_was_checked_against():
    fast = _manifest()
    slow = manifest_from_design(
        _design(), SafetyLimits(max_tool_speed_mm_s=100.0)
    )
    assert manifest_digest(fast) != manifest_digest(slow)
    plan = _plan(steps=[{"action": "reach", "speed_mm_s": 150.0}])
    assert validate_task_plan(plan, fast)[0]
    valid, reasons = validate_task_plan(plan, slow)
    assert not valid
    assert any("150.0 mm/s" in r for r in reasons)


# ---------------------------------------------------------------- export


def test_export_writes_a_valid_plan_with_its_manifest_digest(tmp_path):
    manifest = _manifest()
    plan = _plan()
    out = export_task_plan(plan, manifest, tmp_path / "plan.json")
    assert out == tmp_path / "plan.json"
    stored = json.loads(out.read_text(encoding="utf-8"))
    assert stored["task_plan"] == plan
    assert stored["manifest_digest"] == manifest_digest(manifest)
    assert stored["qnx"] == manifest.qnx_ref


def test_export_refuses_an_invalid_plan_and_writes_nothing(tmp_path):
    manifest = _manifest()
    plan = _plan(steps=[{"action": "reach", "speed_mm_s": 999.0}])
    out = tmp_path / "plan.json"
    with pytest.raises(TaskPlanError) as excinfo:
        export_task_plan(plan, manifest, out)
    assert "999.0 mm/s" in str(excinfo.value)
    assert "250.0 mm/s" in str(excinfo.value)
    assert excinfo.value.reasons
    assert not out.exists()


# -------------------------------------------------------------- delivery


def _package_kwargs(template_data, **extra):
    kwargs = dict(
        project_id="p1",
        project_title="Demo",
        template_name="pendulum",
        template_data=template_data,
        draft=None,
        lesson=None,
        assessment=delivery.build_assessment(template_data),
        params=GantryParameters(),
        code=delivery.generate_checked_code(
            template_data, GantryParameters()
        ),
    )
    kwargs.update(extra)
    return kwargs


def test_package_always_carries_the_capability_manifest(template_data):
    files = delivery.package_files(**_package_kwargs(template_data))
    assert "capability-manifest.json" in files
    stored = json.loads(files["capability-manifest.json"])
    assert stored["platform_id"] == "bench_gantry"
    assert stored["reach_mm"] == 200.0
    assert stored["max_tool_speed_mm_s"] == 250.0
    # No task plan for this project: no task-plan file.
    assert "task-plan.json" not in files


def test_package_carries_a_validated_task_plan(template_data, tmp_path):
    manifest = manifest_from_design(
        build_gantry(GantryParameters()), SafetyLimits()
    )
    plan = _plan()
    files = delivery.package_files(
        **_package_kwargs(
            template_data, manifest=manifest, task_plan=plan
        )
    )
    assert "capability-manifest.json" in files
    assert "task-plan.json" in files
    stored = json.loads(files["task-plan.json"])
    assert stored["task_plan"] == plan
    assert stored["manifest_digest"] == manifest_digest(manifest)


def test_package_refuses_an_invalid_task_plan(template_data):
    plan = _plan(steps=[{"action": "reach", "speed_mm_s": 999.0}])
    with pytest.raises(delivery.DeliveryError) as excinfo:
        delivery.package_files(
            **_package_kwargs(template_data, task_plan=plan)
        )
    assert "999.0 mm/s" in str(excinfo.value)


def test_package_uses_a_supplied_manifest(template_data):
    manifest = manifest_from_design(
        build_gantry(GantryParameters(span_mm=800.0)),
        SafetyLimits(max_tool_speed_mm_s=100.0),
    )
    files = delivery.package_files(
        **_package_kwargs(template_data, manifest=manifest)
    )
    stored = json.loads(files["capability-manifest.json"])
    assert stored["reach_mm"] == 300.0
    assert stored["max_tool_speed_mm_s"] == 100.0


def test_signed_package_carries_both_json_files(
    template_data, tmp_path
):
    assessment = delivery.build_assessment(template_data)
    risk.sign(assessment, "Mrs A. Teacher")
    files = delivery.package_files(
        **_package_kwargs(
            template_data,
            assessment=assessment,
            task_plan=_plan(),
        )
    )
    private_pem, public_pem = signing.generate_keypair()
    out = delivery.export_signed_package(
        files, assessment, tmp_path / "pkg.tmachine", private_pem
    )
    verified = signing.verify_package(out, public_pem)
    assert "capability-manifest.json" in verified["files"]
    assert "task-plan.json" in verified["files"]
    payload = signing.load_verified_package(out, public_pem)
    manifest = json.loads(payload["capability-manifest.json"])
    plan = json.loads(payload["task-plan.json"])
    assert plan["manifest_digest"] == manifest_digest(
        CapabilityManifest.from_dict(manifest)
    )


# ------------------------------------------------- gap 2: end effector

_TITRATION_TEMPLATE = {
    "practical": {"title": "Titration"},
    "steps": [
        {"id": "pour", "order": 1, "title": "Run in the acid",
         "motion_primitives": [{"type": "pour"}, {"type": "oscillate"},
                               {"type": "read"}]},
        {"id": "pipette", "order": 2, "title": "Pipette the alkali",
         "motion_primitives": [{"type": "grasp"}, {"type": "pour"}]},
    ],
}

_ELECTROLYSIS_TEMPLATE = {
    "practical": {"title": "Electrolysis"},
    "steps": [
        {"id": "weigh", "order": 1, "title": "Weigh the cathode",
         "motion_primitives": [{"type": "grasp"}, {"type": "read"}]},
        {"id": "run", "order": 2, "title": "Electrolyse",
         "motion_primitives": [{"type": "hold"}, {"type": "read"}]},
    ],
}


def test_manifest_takes_the_design_payload_end_effector():
    # The old fault: every blueprint declared "spool drum and
    # release gate", even the titration (servo_gate) and the
    # electrolysis (clamp) designs.
    titration = manifest_from_design(
        _design(), SafetyLimits(),
        template_data=_TITRATION_TEMPLATE, end_effector="servo_gate",
    )
    assert titration.end_effector == "servo_gate"
    assert "pour" in titration.allowed_primitives
    assert set(_TITRATION_TEMPLATE["steps"][0]["motion_primitives"][i]["type"]
               for i in range(3)) <= set(titration.allowed_primitives)
    for primitive in ("pour", "oscillate", "read", "grasp"):
        assert primitive in titration.allowed_primitives, primitive

    electrolysis = manifest_from_design(
        _design(), SafetyLimits(),
        template_data=_ELECTROLYSIS_TEMPLATE, end_effector="clamp",
    )
    assert electrolysis.end_effector == "clamp"
    assert "grasp" in electrolysis.allowed_primitives
    assert "read" in electrolysis.allowed_primitives


def test_manifest_end_effector_from_a_template_hint():
    template = dict(_TITRATION_TEMPLATE)
    template["machine_design_hint"] = {"end_effector": "servo_gate"}
    manifest = manifest_from_design(
        _design(), SafetyLimits(), template_data=template
    )
    assert manifest.end_effector == "servo_gate"
    assert "pour" in manifest.allowed_primitives


def test_manifest_refuses_a_blank_explicit_end_effector():
    with pytest.raises(ValueError, match="end_effector must be"):
        manifest_from_design(
            _design(), SafetyLimits(), end_effector="   "
        )


def test_manifest_without_an_end_effector_keeps_the_default():
    manifest = manifest_from_design(_design(), SafetyLimits())
    assert manifest.end_effector == "spool drum and release gate"
    assert set(manifest.allowed_primitives) == {
        "reach", "translate", "hold", "release",
    }


def test_template_primitives_do_not_widen_an_unrelated_manifest():
    # The union only applies when template data is actually
    # supplied: a bare design still refuses a pour.
    manifest = manifest_from_design(_design(), SafetyLimits())
    plan = _plan(steps=[{"action": "pour"}])
    valid, reasons = validate_task_plan(plan, manifest)
    assert not valid
    assert any("pour" in reason for reason in reasons)


# ------------------------------------- density / optics / generated


def test_density_and_optics_manifest_fallback_effectors():
    # The templates' hints name the working hardware in prose
    # but carry no end_effector field, so the manifest states
    # the principled fallback by practical key: density's
    # clamp holding the spring balance, optics' two-prong
    # gripper placing the pins. Neither claims a spool, even
    # on the default suspended-load flag.
    density = manifest_from_design(
        _design(), SafetyLimits(),
        template_data=load_template_data("density"),
    )
    assert density.end_effector == "clamp"
    assert {"grasp", "read", "translate", "hold"} <= set(
        density.allowed_primitives
    )
    optics = manifest_from_design(
        _design(), SafetyLimits(),
        template_data=load_template_data("optics"),
    )
    assert optics.end_effector == "two_prong_gripper"
    assert {"grasp", "read", "translate", "hold"} <= set(
        optics.allowed_primitives
    )
    # A hint that does declare an effector still wins.
    hinted = load_template_data("density")
    hinted["machine_design_hint"]["end_effector"] = "mass_hanger"
    manifest = manifest_from_design(
        _design(), SafetyLimits(), template_data=hinted
    )
    assert manifest.end_effector == "mass_hanger"
    assert "grasp" in manifest.allowed_primitives


def _generated_template(effector="two_prong_gripper", modules=None):
    return {
        "template_id": "generated-widget-1",
        "generated_practical": {"label": "generated"},
        "practical": {"title": "Widget practical"},
        "machine_design_hint": {
            "end_effector": effector,
            "modules": modules or ["carriage"],
        },
        "steps": [
            {"order": 1, "motion_primitives": [
                {"type": "grasp"}, {"type": "heat"},
                {"type": "read"}, {"type": "translate"},
            ]},
        ],
    }


def test_generated_manifest_intersects_steps_with_capability():
    # Step primitives cannot widen beyond the fitted
    # hardware: a gripper + optical-scale machine grasps and
    # reads, but its "heat" step stays uncommandable and a
    # task plan asking for heat is refused by name, while a
    # capable plan still validates.
    manifest = manifest_from_design(
        GantryParameters(), SafetyLimits(),
        template_data=_generated_template(
            modules=["carriage", "optical_scale"]
        ),
    )
    assert manifest.end_effector == "two_prong_gripper"
    assert "grasp" in manifest.allowed_primitives
    assert "read" in manifest.allowed_primitives
    assert "heat" not in manifest.allowed_primitives
    valid, reasons = validate_task_plan(
        _plan(steps=[{"action": "grasp"}, {"action": "read"}]),
        manifest,
    )
    assert valid and reasons == []
    valid, reasons = validate_task_plan(
        _plan(steps=[{"action": "heat"}]), manifest
    )
    assert not valid
    assert any("heat" in reason for reason in reasons)


def test_generated_manifest_rejects_non_catalogue_effector():
    # An effector outside the platform catalogue is not
    # claimed as fitted, from the hint or explicitly.
    manifest = manifest_from_design(
        GantryParameters(), SafetyLimits(),
        template_data=_generated_template(effector="laser gripper"),
    )
    assert manifest.end_effector == "none fitted"
    assert "grasp" not in manifest.allowed_primitives
    explicit = manifest_from_design(
        GantryParameters(), SafetyLimits(),
        template_data=_generated_template(),
        end_effector="laser gripper",
    )
    assert explicit.end_effector == "none fitted"


def test_mass_hanger_and_gripper_do_not_reintroduce_spool():
    # With no suspended load, neither effector brings the
    # spool drum / release gate back into the design.
    for effector in ("mass_hanger", "two_prong_gripper", "clamp"):
        design = build_gantry(
            GantryParameters(), end_effector=effector,
            include_suspended_load=False,
        )
        assert "spool_drum" not in design.part_ids
        assert "release_gate" not in design.part_ids
    # A mass hanger replaces the spool even on its own; the
    # manifest's "none fitted" never resurrects it either.
    for effector in ("mass_hanger", "mass hanger", "none fitted"):
        design = build_gantry(
            GantryParameters(), end_effector=effector
        )
        assert "spool_drum" not in design.part_ids
