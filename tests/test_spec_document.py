"""The mandatory specification document (Prince's rule, 2026-12-04):
no creation export leaves without the machine's full
specification, so a builder is never "at a loss" about what a
robot is.

Pins:
- the specification builds from a real gantry design + BOM and
  carries every section with real numbers from local data only
  (no invented values);
- a specification built from missing data records the omissions
  honestly instead of filling them in;
- the specification gate refuses None / non-dict / missing-section
  specifications in plain words, before anything is written;
- both export paths refuse without a specification, and the
  signed package carries specification.json;
- the dossier HTML always carries the SPECIFICATION section.
"""

from __future__ import annotations

import json

import pytest

from mimforge import delivery, dossier, risk, signing
from mimforge.bom import TIERS, PartsDB, generate_bom
from mimforge.delivery import (
    assert_specification_ready,
    build_assessment,
    fingerprint_design,
    generate_checked_code,
)
from mimforge.design import GantryParameters, build_gantry
from mimforge.manifest import manifest_from_design
from mimforge.models import SafetyLimits
from mimforge.playback import LessonPackage, LessonStep
from mimforge.templates import load_template_data

PARAMS = GantryParameters()
TEMPLATE = load_template_data("pendulum")  # a template, as data


def _tier_boms():
    db = PartsDB()
    part_ids = build_gantry(PARAMS).part_ids
    return {tier: generate_bom(db, tier, part_ids) for tier in TIERS}


def _signed_assessment():
    assessment = build_assessment(TEMPLATE)
    assessment.design_fingerprint = fingerprint_design(PARAMS)
    risk.sign(assessment, "Ada Teacher")
    return assessment


def _code():
    return generate_checked_code(TEMPLATE, PARAMS)


def _spec(**overrides):
    kwargs = dict(
        project_title="Pendulum Bench",
        template_data=TEMPLATE,
        params=PARAMS,
        tier_boms=_tier_boms(),
        assessment=_signed_assessment(),
        code=_code(),
    )
    kwargs.update(overrides)
    return dossier.build_specification(**kwargs)


def _package_files(assessment, **overrides):
    kwargs = dict(
        project_id="p1",
        project_title="Demo",
        template_name="pendulum",
        template_data=TEMPLATE,
        draft=None,
        lesson=None,
        assessment=assessment,
        params=PARAMS,
        code=_code(),
    )
    kwargs.update(overrides)
    return delivery.package_files(**kwargs)


# ------------------------------------------------------------ the build


def test_spec_builds_from_real_design_with_real_numbers():
    manifest = manifest_from_design(PARAMS, SafetyLimits(), TEMPLATE)
    spec = _spec(manifest=manifest)
    assert spec["missing"] == []
    # Identity: title, practical, template, platform, end effector.
    identity = spec["what_it_is"]
    assert identity["project_title"] == "Pendulum Bench"
    assert identity["practical_title"] == TEMPLATE["practical"]["title"]
    assert identity["platform_id"] == "bench_gantry"
    assert identity["end_effector"] == "spool drum and release gate"
    assert identity["dimensions_mm"]["span_mm"] == 600.0
    assert identity["dimensions_mm"]["height_mm"] == 1100.0
    assert identity["dimensions_mm"]["suspension_range_mm"] == [
        500.0,
        1000.0,
    ]
    # What it does: the template's steps, in order, plus the
    # expected outcome the template states.
    task = spec["what_it_does"]
    assert len(task["steps"]) == 9
    assert task["steps"][0]["title"] == TEMPLATE["steps"][0]["title"]
    assert task["expected_outcome"] == (
        TEMPLATE["practical"]["outcome_spec"]
    )
    # Panels: the template's own controls, with the latching stop
    # named as a safety element.
    panels = spec["panels"]
    assert panels["face_mm"]["width_mm"] == 320.0
    labels = [c["label"] for c in panels["controls"]]
    assert "E-STOP — LATCHING" in labels
    assert any(e["kind"] == "estop" for e in panels["safety_elements"])
    # Wiring: the harness, from the wiring generator -- the
    # nine core nodes plus the robot band (battery, controller,
    # actuators, chest panel: the robot's own on-board wiring),
    # and the five robot runs with them.
    wiring = spec["wiring"]
    assert wiring["tier"] == "prototype"
    assert len(wiring["nodes"]) == 13
    assert len(wiring["runs"]) == 14
    assert any(n["role"] == "estop" for n in wiring["nodes"])
    assert {
        n["role"] for n in wiring["nodes"]
    } >= {
        "robot_battery", "robot_controller",
        "robot_actuators", "robot_chest",
    }
    # Materials: every tier itemised, with the real totals.
    materials = spec["materials"]["tiers"]
    assert set(materials) == set(TIERS)
    assert materials["prototype"]["total_ngn"] == 69500
    assert materials["professional"]["total_ngn"] == 159000
    assert materials["industrial"]["total_ngn"] == 359500
    # Limits: the SafetyLimits caps, the reach from the manifest
    # (half the span, less one section, less half the carriage)
    # and the QNX reference from the manifest.
    limits = spec["limits"]
    assert limits["max_tool_speed_mm_s"] == 250.0
    assert limits["reach_mm"] == 200.0
    assert limits["qnx_ref"]["monitor_priority"] == 60
    assert limits["qnx_ref"]["heartbeat_ms"] == 100
    # Capability manifest: the manifest itself, when supplied.
    assert spec["capability_manifest"]["platform_id"] == "bench_gantry"
    assert spec["capability_manifest"]["reach_mm"] == 200.0


def test_spec_is_json_safe():
    spec = _spec(manifest=manifest_from_design(PARAMS))
    text = json.dumps(spec, indent=2, sort_keys=True)
    assert json.loads(text) == spec


def test_spec_uses_the_lesson_steps_when_one_exists():
    lesson = LessonPackage(
        title="Pendulum Bench",
        subject="Physics",
        template_id="pendulum",
        steps=[
            LessonStep(
                order=1,
                title="A very distinctive lesson step",
                narration="Do the distinctive thing.",
            )
        ],
    )
    spec = _spec(lesson=lesson)
    titles = [s["title"] for s in spec["what_it_does"]["steps"]]
    assert titles == ["A very distinctive lesson step"]


def test_spec_without_a_manifest_still_states_limits():
    spec = _spec()
    # No manifest supplied: the reach is still derived from the
    # design's own dimensions, and capability_manifest is recorded
    # missing rather than invented.
    assert spec["limits"]["reach_mm"] == 200.0
    assert "capability_manifest" in spec["missing"]
    assert "capability_manifest" not in spec


def test_spec_without_a_bom_records_materials_missing():
    spec = _spec(tier_boms={})
    assert "materials" in spec["missing"]
    assert "materials" not in spec
    # Wiring needs a tier BOM too, so it is missing as well --
    # recorded, not guessed.
    assert "wiring" in spec["missing"]
    assert "wiring" not in spec
    # Everything else still stands.
    assert spec["what_it_is"]["project_title"] == "Pendulum Bench"
    assert len(spec["what_it_does"]["steps"]) == 9
    assert spec["limits"]["reach_mm"] == 200.0


def test_spec_without_a_title_records_what_it_is_missing():
    spec = _spec(project_title="")
    assert "what_it_is" in spec["missing"]
    assert "what_it_is" not in spec


def test_spec_from_an_empty_template_states_no_steps_plainly():
    spec = _spec(template_data={})
    task = spec["what_it_does"]
    assert task["steps"] == []
    assert "expected_outcome" not in task


# ---------------------------------------------------------------- gate


@pytest.mark.parametrize(
    "bad_spec",
    [
        None,
        "not a specification",
        42,
        {"what_it_is": {}, "what_it_does": {}, "materials": {}},
        {
            "what_it_is": {"project_title": "x"},
            "what_it_does": {"steps": []},
            "materials": {"tiers": {}},
        },
    ],
)
def test_specification_gate_refuses_incomplete_specs(bad_spec):
    with pytest.raises(risk.ExportBlocked) as excinfo:
        assert_specification_ready(bad_spec)
    assert "NO SPECIFICATION YET" in str(excinfo.value)


def test_specification_gate_accepts_a_complete_spec():
    assert_specification_ready(_spec())


# ------------------------------------------------------- signed package


def test_export_signed_package_refuses_without_a_spec(tmp_path):
    assessment = _signed_assessment()
    private_pem, _public_pem = signing.generate_keypair()
    target = tmp_path / "pkg.tmachine"
    # No files at all: nothing to build a specification from.
    with pytest.raises(risk.ExportBlocked) as excinfo:
        delivery.export_signed_package(
            {}, assessment, target, private_pem
        )
    assert "NO SPECIFICATION YET" in str(excinfo.value)
    assert not target.exists()
    # An explicitly empty specification is refused the same way,
    # before anything is written.
    with pytest.raises(risk.ExportBlocked):
        delivery.export_signed_package(
            {}, assessment, target, private_pem, specification={}
        )
    assert not target.exists()


def test_export_signed_package_accepts_a_supplied_spec(tmp_path):
    assessment = _signed_assessment()
    files = _package_files(assessment)
    private_pem, public_pem = signing.generate_keypair()
    target = tmp_path / "pkg.tmachine"
    out = delivery.export_signed_package(
        files, assessment, target, private_pem,
        specification=_spec(),
    )
    assert out == target and target.exists()
    payload = signing.load_verified_package(out, public_pem)
    assert "specification.json" in payload


def test_export_signed_package_builds_a_spec_from_its_files(tmp_path):
    """The UI path passes no specification: the package carries
    specification.json from package_files, and the export gate
    reads it there."""
    assessment = _signed_assessment()
    files = _package_files(assessment)
    private_pem, public_pem = signing.generate_keypair()
    target = tmp_path / "pkg.tmachine"
    out = delivery.export_signed_package(
        files, assessment, target, private_pem
    )
    assert out == target and target.exists()
    payload = signing.load_verified_package(out, public_pem)
    stored = json.loads(payload["specification.json"])
    assert stored["what_it_is"]["project_title"] == "Demo"
    # Whole-machine BOM (gantry + apparatus + robot), the same
    # total the blueprint prices for the pendulum bench.
    assert stored["materials"]["tiers"]["prototype"]["total_ngn"] == 320500
    assert stored["limits"]["reach_mm"] == 200.0


def test_package_files_carries_specification_json():
    files = _package_files(_signed_assessment())
    assert "specification.json" in files
    stored = json.loads(files["specification.json"])
    assert stored["missing"] == []
    assert stored["what_it_is"]["platform_id"] == "bench_gantry"
    assert stored["capability_manifest"]["platform_id"] == "bench_gantry"
    # It sits beside the capability manifest, not instead of it.
    assert "capability-manifest.json" in files


def test_package_files_carries_a_supplied_specification():
    supplied = _spec()
    files = _package_files(_signed_assessment(), specification=supplied)
    assert json.loads(files["specification.json"]) == supplied


# ------------------------------------------------- production document


def test_export_production_document_refuses_without_a_spec(tmp_path):
    target = tmp_path / "production.html"
    with pytest.raises(risk.ExportBlocked) as excinfo:
        dossier.export_production_document(
            out_path=target,
            assessment=_signed_assessment(),
            project_title="Pendulum Bench",
            template_data=TEMPLATE,
            params=PARAMS,
            tier_boms={},  # no BOM: no materials, no specification
            code=_code(),
            images={},
        )
    assert "NO SPECIFICATION YET" in str(excinfo.value)
    assert not target.exists()


def test_export_production_document_writes_with_a_spec(tmp_path):
    target = tmp_path / "production.html"
    out = dossier.export_production_document(
        out_path=target,
        assessment=_signed_assessment(),
        project_title="Pendulum Bench",
        template_data=TEMPLATE,
        params=PARAMS,
        tier_boms=_tier_boms(),
        code=_code(),
        images={},
    )
    assert out == target and target.exists()
    text = target.read_text(encoding="utf-8")
    assert "SPECIFICATION — WHAT THIS MACHINE IS" in text
    assert "₦69,500" in text


def test_dossier_html_contains_the_specification_section():
    doc = dossier.build_dossier_html(
        project_title="Pendulum Bench",
        template_data=TEMPLATE,
        params=PARAMS,
        tier_boms=_tier_boms(),
        assessment=_signed_assessment(),
        code=_code(),
        images={},
    )
    assert "SPECIFICATION — WHAT THIS MACHINE IS" in doc
    assert "WHAT IT IS" in doc
    assert "WHAT IT DOES" in doc
    assert "CONTROL PANEL" in doc
    assert "WIRING" in doc
    assert "MATERIALS" in doc
    assert "LIMITS" in doc
    assert "CAPABILITY MANIFEST" not in doc  # no manifest supplied
    # The specification's own materials table carries the totals.
    assert "₦69,500" in doc


def test_dossier_html_states_missing_sections_plainly():
    # No manifest supplied: the dossier still builds, and its
    # specification section says plainly what it does not state.
    doc = dossier.build_dossier_html(
        project_title="Pendulum Bench",
        template_data=TEMPLATE,
        params=PARAMS,
        tier_boms=_tier_boms(),
        assessment=_signed_assessment(),
        code=_code(),
        images={},
    )
    assert "SPECIFICATION — WHAT THIS MACHINE IS" in doc
    assert "NOT STATED" in doc
    assert "capability_manifest" in doc


def test_generated_specification_carries_label_and_provisional_bom():
    from mimforge.bom import generate_bom_for_template
    from mimforge.blueprint3d import includes_suspended_load
    from mimforge.generated_practical import build_generated_practical

    result = build_generated_practical(
        {
            "apparatus": [
                {"name": "spring balance", "quantity": 1},
                {"name": "beaker", "quantity": 2},
                {"name": "mystery widget", "quantity": 1},
            ],
            "sequence": (
                "Hang the solid from the spring balance and read "
                "its weight in air. Lower it into the beaker of "
                "water and read the balance again."
            ),
            "confidence": {"apparatus": 0.9, "overall": 0.86},
        },
        source_name="density-demo.mp4",
        withheld_library_keys=("density",),
    )
    assert result.status == "ok", result.reasons
    data = result.template_data
    suspended = includes_suspended_load(data)
    manifest = manifest_from_design(
        PARAMS, template_data=data, include_suspended_load=suspended
    )
    part_ids = build_gantry(
        PARAMS, end_effector=manifest.end_effector,
        include_suspended_load=suspended,
    ).part_ids
    tier_boms = {
        tier: generate_bom_for_template(
            PartsDB(), tier, part_ids, data, include_robot=True
        )
        for tier in TIERS
    }
    spec = dossier.build_specification(
        project_title="Generated Bench",
        template_data=data,
        params=PARAMS,
        tier_boms=tier_boms,
        assessment=_signed_assessment(),
        code=generate_checked_code(
            data, PARAMS, include_suspended_load=suspended
        ),
        manifest=manifest,
    )
    assert spec["missing"] == []
    identity = spec["what_it_is"]
    assert identity["generated_label"] == (
        "BUILT FROM THIS VIDEO — GENERATED PRACTICAL, "
        "TEACHER TO CONFIRM"
    )
    assert identity["verification_mode"] == "teacher_confirm"
    assert identity["not_recovered"]
    for tier in TIERS:
        tier_data = spec["materials"]["tiers"][tier]
        assert tier_data["is_provisional"] is True
        assert "mystery widget" in tier_data["unpriced_apparatus"]
        assert "price to confirm" in tier_data["total_note"]
    html = dossier.specification_section_html(spec)
    assert identity["generated_label"] in html
    assert "PROVISIONAL — PRICED ITEMS ONLY" in html
    json.dumps(spec)


def test_density_optics_specification_totals_and_effectors():
    from mimforge.bom import generate_bom_for_template
    from mimforge.blueprint3d import includes_suspended_load

    expected = {
        "density": ("clamp", [341500, 547000, 965500]),
        "optics": ("two_prong_gripper", [302100, 507600, 926100]),
    }
    for name, (effector, totals) in expected.items():
        data = load_template_data(name)
        suspended = includes_suspended_load(data)
        assert suspended is False
        manifest = manifest_from_design(
            PARAMS, template_data=data,
            include_suspended_load=suspended,
        )
        assert manifest.end_effector == effector
        assert "grasp" in manifest.allowed_primitives
        assert "read" in manifest.allowed_primitives
        part_ids = build_gantry(
            PARAMS, end_effector=effector,
            include_suspended_load=suspended,
        ).part_ids
        assert "spool_drum" not in part_ids
        assert "release_gate" not in part_ids
        tier_boms = {
            tier: generate_bom_for_template(
                PartsDB(), tier, part_ids, data, include_robot=True
            )
            for tier in TIERS
        }
        assert [tier_boms[t].total_ngn for t in TIERS] == totals
        spec = dossier.build_specification(
            project_title="Bench",
            template_data=data,
            params=PARAMS,
            tier_boms=tier_boms,
            assessment=_signed_assessment(),
            code=generate_checked_code(
                data, PARAMS, include_suspended_load=suspended
            ),
            manifest=manifest,
        )
        assert spec["missing"] == []
        assert spec["what_it_is"]["end_effector"] == effector
        assert "generated_label" not in spec["what_it_is"]
