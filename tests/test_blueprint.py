"""Blueprint export (Wave 2-A): the app's only end export is one
fully self-sufficient HTML document.

Pins:
- the embedded 3D scene is the design's real geometry: the scene
  JSON in the file equals blueprint3d.scene_spec_from_params for
  a NON-default design, exactly;
- the file references nothing external (no script/link src, no
  remote href/src, no @import) and carries the inlined Three.js
  + OrbitControls builds, so it works fully offline;
- every section is present, including the capability manifest,
  the task plans, the verification results and the QNX section
  with its honest host-verified label intact;
- absent task plans / verification render their plain honest
  lines instead of invented content;
- the 3D stage is never an empty box: it opens on the static
  front-view picture with a plain caption, and the scene script
  is guarded (WebGL feature test, try/catch, one antialias-off
  retry, pixel ratio capped at 2) and replaces the picture only
  after a first frame has actually rendered, swapping the
  caption to plain words when the 3D cannot start;
- every <img> picture in the file is a PNG -- the internals
  view included -- because phone and in-app viewers show SVG
  data URIs as broken pictures;
- the export gates fire in order (sign-off first, then the
  specification gate) and nothing is written when a gate refuses;
- the polishable-prose contract: unique stable ids, at most 24
  sections, each text at most 8000 chars, and a polished
  substitution changes exactly the targeted section's text.
"""

from __future__ import annotations

import html
import json
import os
import re

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mimforge import blueprint, risk
from mimforge.blueprint3d import (
    _generated_axis_controls,
    scene_spec_from_params,
)
from mimforge.generated_practical import build_generated_practical
from mimforge.bom import TIERS, PartsDB, generate_bom
from mimforge.delivery import (
    build_assessment,
    fingerprint_design,
    generate_checked_code,
)
from mimforge.design import GantryParameters, build_gantry
from mimforge.manifest import (
    manifest_digest,
    manifest_from_design,
    task_plan_payload,
)
from mimforge.templates import load_template_data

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


def _build(assessment=None, **overrides):
    kwargs = dict(
        project_title="Pendulum Bench",
        template_data=TEMPLATE,
        params=PARAMS,
        tier_boms=_tier_boms(),
        assessment=assessment or _signed_assessment(),
        code=generate_checked_code(TEMPLATE, PARAMS),
    )
    kwargs.update(overrides)
    return blueprint.build_blueprint_html(**kwargs)


def _kwargs(**overrides):
    kwargs = dict(
        project_title="Pendulum Bench",
        template_data=TEMPLATE,
        params=PARAMS,
        tier_boms=_tier_boms(),
        code=generate_checked_code(TEMPLATE, PARAMS),
    )
    kwargs.update(overrides)
    return kwargs


# ------------------------------------------------------- geometry truth


def test_embedded_scene_matches_the_design_exactly():
    doc = _build()
    match = re.search(
        r'id="scene-spec">(.*?)</script>', doc, flags=re.DOTALL
    )
    assert match, "the blueprint carries no embedded scene spec"
    embedded = json.loads(match.group(1))
    assert embedded == scene_spec_from_params(
        PARAMS, template_data=TEMPLATE
    )
    # A distinctive dimension of this non-default design is in
    # the file in plain sight (the header strip).
    assert "1300" in doc and "800" in doc


def test_scene_script_renders_the_robot_primitives():
    doc = _build()
    # Robot parts are spheres and cylinders, not just boxes:
    # the script builds them and orients cylinders both from an
    # axis and from joint-to-joint (from/to) endpoints.
    assert "SphereGeometry" in doc
    assert "CylinderGeometry" in doc
    assert "setFromUnitVectors" in doc
    assert "spec.robot_parts" in doc
    assert "from_mm" in doc and "to_mm" in doc
    # The embedded scene carries the robot, posed at the
    # design's working point.
    match = re.search(
        r'id="scene-spec">(.*?)</script>', doc, flags=re.DOTALL
    )
    embedded = json.loads(match.group(1))
    names = [p["name"] for p in embedded["robot_parts"]]
    assert "Robot — Head" in names and "Robot — Visor" in names
    assert embedded["robot_pose"]["action"] == "hold"


def test_blueprint_with_scene_props_names_the_apparatus():
    props = [
        {
            "name": "Electrolytic cell",
            "shape": "box",
            "size_mm": [180.0, 120.0, 90.0],
            "colour": "#9aa3ab",
            "at": "bench",
            "offset_mm": [0.0, 0.0, 45.0],
        },
        {
            "name": "Anode",
            "shape": "cylinder",
            "size_mm": [12.0, 12.0, 140.0],
            "colour": "#bf993f",
            "at": "bench",
            "offset_mm": [-40.0, 0.0, 110.0],
        },
        {
            "name": "Cathode",
            "shape": "cylinder",
            "size_mm": [12.0, 12.0, 140.0],
            "colour": "#6b7580",
            "at": "bench",
            "offset_mm": [40.0, 0.0, 110.0],
        },
    ]
    template = {**TEMPLATE, "scene_props": props}
    doc = _build(template_data=template)
    # The section-01 intro gains the one data-driven sentence
    # listing the apparatus, names from the spec itself.
    assert (
        "Also in the scene, from the practical's own apparatus: "
        "Electrolytic cell, Anode, Cathode."
    ) in doc
    # The embedded scene carries the resolved apparatus parts,
    # and the script renders them through the shaped-part path.
    match = re.search(
        r'id="scene-spec">(.*?)</script>', doc, flags=re.DOTALL
    )
    embedded = json.loads(match.group(1))
    assert embedded == scene_spec_from_params(
        PARAMS, scene_props=props, template_data=template
    )
    assert [p["name"] for p in embedded["apparatus_parts"]] == [
        "Electrolytic cell",
        "Anode",
        "Cathode",
    ]
    assert "spec.apparatus_parts" in doc
    assert "renderShapedPart" in doc


def test_blueprint_without_scene_props_has_no_apparatus_sentence():
    doc = _build()
    assert "Also in the scene" not in doc
    match = re.search(
        r'id="scene-spec">(.*?)</script>', doc, flags=re.DOTALL
    )
    embedded = json.loads(match.group(1))
    assert "apparatus_parts" not in embedded


# -------------------------------------------------------- single file


def test_blueprint_is_a_single_self_sufficient_file():
    doc = _build()
    assert "<script src" not in doc
    assert "<link" not in doc
    assert 'href="http' not in doc
    assert 'src="http' not in doc
    assert "@import" not in doc
    # The inlined 3D libraries ARE present.
    assert "WebGLRenderer" in doc  # Three.js
    assert "OrbitControls" in doc
    assert "AUTO-ROTATE" in doc and "RESET VIEW" in doc


# ------------------------------------------------------------ sections


SECTION_MARKERS = (
    "INTERACTIVE 3D",
    "DRAWING SHEET",
    "SPECIFICATION",
    "CONTROL PANELS",
    "WIRING",
    "MATERIALS",
    "BUILD STEPS",
    "CAPABILITY MANIFEST",
    "TASK PLANS",
    "VERIFICATION RESULTS",
    "VARIATIONS",
    "ROBOT ARCHITECTURE",
    "TIME AND SPACE",
    "HOST-VERIFIED, ON-TARGET PENDING",
    "CONTROLLER CODE",
)


def test_blueprint_has_every_section():
    doc = _build()
    for marker in SECTION_MARKERS:
        assert marker in doc, marker
    # Materials carry every tier.
    for tier in TIERS:
        assert tier.upper() in doc
    # The checked controller code is in the file.
    assert "CONTROLLER SOURCE" in doc


# ------------------------------------- 3D stage fallback + pictures


def _stage_segment(doc: str) -> str:
    start = doc.index('id="blueprint-3d"')
    end = doc.index('id="btn-rotate"')
    return doc[start:end]


def test_3d_stage_opens_on_the_static_front_view():
    # The container is never empty: before any script runs it
    # holds the front-view picture (the drawing sheet's own
    # render) and a plain caption saying what it is.
    segment = _stage_segment(_build())
    assert '<img class="fallback-view" src="data:image/png;base64,' in segment
    assert 'alt="Front view of the machine"' in segment
    assert 'id="blueprint-3d-caption"' in segment
    assert "FRONT VIEW OF THE MACHINE" in segment


def test_3d_startup_is_guarded_and_fails_in_plain_words():
    doc = _build()
    # The failure caption, in plain words, is the script's own.
    assert (
        "INTERACTIVE 3D COULD NOT START ON THIS DEVICE "
        "— SHOWING THE FRONT VIEW"
    ) in doc
    # A WebGL context is feature-tested before anything is built.
    assert "getContext('webgl')" in doc
    # Renderer creation is guarded, with one cheaper retry.
    assert "new THREE.WebGLRenderer({ antialias: true })" in doc
    assert "new THREE.WebGLRenderer({ antialias: false })" in doc
    assert "catch" in doc
    # The pixel ratio is capped at 2 for weak devices.
    assert "setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))" in doc
    # The fallback picture is replaced only after a frame has
    # actually rendered: the proof render precedes the swap.
    assert doc.index("renderer.render(scene, camera)") < doc.index(
        "container.innerHTML = ''"
    )


def test_every_picture_is_a_png_including_internals():
    doc = _build()
    # No SVG data URI anywhere in the document.
    assert "data:image/svg+xml" not in doc
    imgs = re.findall(r'<img[^>]+src="(data:image/[a-z+]+)', doc)
    assert len(imgs) >= 5  # the stage fallback + the four views
    assert all(kind == "data:image/png" for kind in imgs)
    internals = re.search(r'<img src="([^"]+)" alt="internals view"', doc)
    assert internals, "the drawing sheet carries no internals view"
    assert internals.group(1).startswith("data:image/png;base64,")


# ------------------------------------------- manifest, plans, checks


def _manifest_and_plan():
    manifest = manifest_from_design(PARAMS)
    plan = {
        "task_id": "bench-run-1",
        "title": "Carriage sweep and hold",
        "steps": [
            {"action": "translate", "target_mm": 100.0, "speed_mm_s": 100.0},
            {"action": "hold"},
            {"action": "release"},
        ],
    }
    return manifest, task_plan_payload(plan, manifest)


def test_manifest_and_task_plan_render():
    manifest, payload = _manifest_and_plan()
    doc = _build(manifest=manifest, task_plans=[payload])
    assert manifest_digest(manifest) in doc
    assert "Carriage sweep and hold" in doc
    assert "bench-run-1" in doc
    # The manifest's own facts are stated.
    assert "translate" in doc and "release" in doc


def test_absent_plans_and_verification_state_so_plainly():
    doc = _build()
    assert (
        "NO TASK PLANS SAVED FOR THIS PROJECT YET — TASK PLANS ARE "
        "VALIDATED AGAINST THE CAPABILITY MANIFEST BEFORE USE"
    ) in doc
    assert "NO VERIFICATION RUN RECORDED FOR THIS PROJECT YET" in doc


def test_provided_verification_renders_its_values():
    verification = {
        "title": "Fit check on the worked readings",
        "summary": ["The worked table was fitted.", "All rows used."],
        "fitted": [
            {"name": "Recovered constant", "value": 4.25, "unit": "units"},
            {"name": "Intercept", "value": 0.5, "unit": "mm"},
        ],
        "verdict": "PASS",
        "tolerance": "within 5 percent of the expected value",
    }
    doc = _build(verification=verification)
    assert "Fit check on the worked readings" in doc
    assert "Recovered constant" in doc and "4.25" in doc
    assert "PASS" in doc and "within 5 percent" in doc
    assert "NO VERIFICATION RUN RECORDED" not in doc


# ---------------------------------------------------------------- gates


def test_export_refuses_unsigned_before_writing(tmp_path):
    target = tmp_path / "blueprint.html"
    with pytest.raises(risk.ExportBlocked):
        blueprint.export_blueprint_document(
            out_path=target,
            assessment=build_assessment(TEMPLATE),  # unsigned
            **_kwargs(),
        )
    assert not target.exists()


def test_export_refuses_an_incomplete_specification(tmp_path):
    target = tmp_path / "blueprint.html"
    with pytest.raises(risk.ExportBlocked):
        blueprint.export_blueprint_document(
            out_path=target,
            assessment=_signed_assessment(),
            specification={"what_it_is": {"project_title": "x"}},
            **_kwargs(),
        )
    assert not target.exists()


def test_export_writes_the_blueprint_when_signed(tmp_path):
    target = tmp_path / "blueprint.html"
    out = blueprint.export_blueprint_document(
        out_path=target,
        assessment=_signed_assessment(),
        **_kwargs(),
    )
    assert out == target and target.exists()
    text = target.read_text(encoding="utf-8")
    for marker in SECTION_MARKERS:
        assert marker in text, marker


# ---------------------------------------------------------------- prose


def test_prose_sections_obey_the_polish_contract():
    sections = blueprint.blueprint_prose_sections(
        template_data=TEMPLATE,
        params=PARAMS,
        tier_boms=_tier_boms(),
        assessment=_signed_assessment(),
        code=generate_checked_code(TEMPLATE, PARAMS),
    )
    assert sections, "the document has polishable prose"
    assert len(sections) <= 24
    ids = [s["id"] for s in sections]
    assert len(ids) == len(set(ids)), "prose ids must be unique"
    for section in sections:
        assert section["title"]
        assert 0 < len(section["text"]) <= 8000


def test_polished_prose_changes_exactly_the_targeted_section():
    sections = blueprint.blueprint_prose_sections(
        template_data=TEMPLATE,
        params=PARAMS,
        tier_boms=_tier_boms(),
        assessment=_signed_assessment(),
        code=generate_checked_code(TEMPLATE, PARAMS),
    )
    target = next(
        s for s in sections if s["id"].startswith("build:step:")
    )
    other = next(
        s for s in sections if s["id"] != target["id"]
    )
    marker = "POLISHED WORDING FOR THIS ONE STEP ONLY"
    doc = _build(polished_prose={target["id"]: marker})
    assert marker in doc
    assert target["text"] not in doc
    # An untargeted section keeps its own words (rendered
    # escaped, as the document escapes all prose).
    assert html.escape(other["text"], quote=True) in doc


# ------------------------------------------------- prose changes summary


def _summary_sections():
    return [
        {
            "id": "spec:description",
            "title": "Specification — what the machine does",
            "text": "The frame costs ₦69,500 and spans 250 mm.",
        },
        {
            "id": "build:step:1",
            "title": "Build step 1 — Top beam",
            "text": "Fit 3 rods, each 250 mm long, by hand.",
        },
    ]


def test_changes_summary_unchanged_text_yields_no_entry():
    sections = _summary_sections()
    # Identical polished text is not a change.
    assert (
        blueprint.prose_changes_summary(
            sections, {"spec:description": sections[0]["text"]}
        )
        == []
    )
    # A section absent from the polished map is unchanged too.
    assert blueprint.prose_changes_summary(sections, {}) == []
    assert blueprint.prose_changes_summary(sections, None) == []


def test_changes_summary_wording_only_change_has_no_figure_change():
    sections = _summary_sections()
    polished = {
        "spec:description": "The frame, spanning 250 mm, costs ₦69,500 in all."
    }
    entries = blueprint.prose_changes_summary(sections, polished)
    assert len(entries) == 1
    entry = entries[0]
    assert entry["id"] == "spec:description"
    assert entry["title"] == "Specification — what the machine does"
    assert entry["figures_changed"] is False
    assert entry["figures_before"] == []
    assert entry["figures_after"] == []


def test_changes_summary_changed_measurements_are_flagged():
    sections = _summary_sections()
    polished = {
        "spec:description": "The frame costs ₦72,000 and spans 300 mm."
    }
    entries = blueprint.prose_changes_summary(sections, polished)
    assert len(entries) == 1
    entry = entries[0]
    assert entry["figures_changed"] is True
    assert set(entry["figures_before"]) == {"₦69,500", "250 mm"}
    assert set(entry["figures_after"]) == {"₦72,000", "300 mm"}
    # Both lists are sorted.
    assert entry["figures_before"] == sorted(entry["figures_before"])
    assert entry["figures_after"] == sorted(entry["figures_after"])


def test_changes_summary_removed_figure_is_flagged():
    sections = _summary_sections()
    polished = {"build:step:1": "Fit the rods by hand."}
    entries = blueprint.prose_changes_summary(sections, polished)
    assert len(entries) == 1
    entry = entries[0]
    assert entry["id"] == "build:step:1"
    assert entry["figures_changed"] is True
    assert set(entry["figures_before"]) == {"3", "250 mm"}
    assert entry["figures_after"] == []


# ------------------------------------------- gaps 1-3: the practical export

import sys
from pathlib import Path

import proof_blueprints as proofgen  # noqa: E402
from mimforge.manifest import manifest_from_design  # noqa: E402


def _full_build(template_data, end_effector=None):
    """One blueprint document through the real builder, with the
    practical's own apparatus + robot BOMs and its own end
    effector on the manifest -- the proof generator's path."""
    from mimforge.blueprint3d import includes_suspended_load

    manifest = manifest_from_design(
        PARAMS, template_data=template_data, end_effector=end_effector,
        include_suspended_load=includes_suspended_load(template_data),
    )
    return blueprint.build_blueprint_html(
        project_title="Practical Bench",
        template_data=template_data,
        params=PARAMS,
        tier_boms=proofgen._tier_boms(PARAMS, template_data, end_effector),
        assessment=_signed_assessment(),
        code=generate_checked_code(
            template_data, PARAMS,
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


def test_worked_example_tokens_appear_in_each_blueprint():
    # The comparison's tokens: none of these appeared anywhere
    # in the old app blueprints.
    moments = _full_build(load_template_data("moments"))
    for token in ("15.1", "1.2475", "80.16"):
        assert token in moments, token
    pendulum = _full_build(load_template_data("pendulum"))
    assert "4.03" in pendulum
    hooke = _full_build(load_template_data("hooke"))
    assert "0.981" in hooke and "4.905" in hooke
    titration = _full_build(
        proofgen.TITRATION_TEMPLATE, end_effector="servo_gate"
    )
    for token in ("24.90", "24.60", "0.00246", "0.0984"):
        assert token in titration, token
    electrolysis = _full_build(
        proofgen.ELECTROLYSIS_TEMPLATE, end_effector="clamp"
    )
    for token in ("12.44", "12.73", "900 C", "0.296"):
        assert token in electrolysis, token


def _wiring_section(doc):
    """Section 05 (WIRING) of a blueprint document, on its own:
    the gantry coupling steps still fit the spool drum, so a
    whole-document search for it proves nothing -- the wiring
    must not show it."""
    import re

    match = re.search(
        r'<span class="secno">05</span>WIRING</h2>(.*?)</section>',
        doc, flags=re.DOTALL,
    )
    assert match is not None
    return match.group(1)


def test_titration_blueprint_declares_its_servo_gate():
    doc = _full_build(
        proofgen.TITRATION_TEMPLATE, end_effector="servo_gate"
    )
    assert "servo_gate" in doc
    assert "spool drum and release gate" not in doc
    assert "pour" in doc
    assert "BURETTE SERVO GATE" in doc
    assert "ENDPOINT CAMERA" in doc
    assert "SWIRL STATION" in doc
    assert "SPOOL DRUM" not in _wiring_section(doc)
    # 7 gantry steps (the spool drum and release gate are not
    # fitted on a servo-gate machine) + 6 apparatus steps.
    assert "STEP 10 OF 13" in doc
    assert "BURETTE" in doc


def test_electrolysis_blueprint_declares_its_clamp():
    doc = _full_build(
        proofgen.ELECTROLYSIS_TEMPLATE, end_effector="clamp"
    )
    assert "clamp" in doc
    assert "spool drum and release gate" not in doc
    assert "DC POWER SUPPLY" in doc
    assert "CURRENT CONTROL" in doc
    assert "SPOOL DRUM" not in _wiring_section(doc)
    assert "ELECTROLYTIC CELL" in doc or "electrolytic cell" in doc


def test_blueprint_bom_totals_differ_per_practical():
    hooke = _full_build(load_template_data("hooke"))
    moments = _full_build(load_template_data("moments"))
    titration = _full_build(
        proofgen.TITRATION_TEMPLATE, end_effector="servo_gate"
    )
    assert "₦319,500" in hooke
    assert "₦300,500" in moments
    # ₦319,500, not ₦326,500, and ₦300,500, not ₦307,500:
    # the Hooke / moments BOMs no longer price the spool
    # drum (₦2,500) or the release servo (₦4,500) of a
    # pendulum release mechanism neither machine carries.
    # ₦332,500, not ₦339,500: the servo-gate titration BOM no
    # longer prices the spool drum (₦2,500) or the release
    # servo (₦4,500) it does not carry.
    assert "₦332,500" in titration
    assert "₦69,500" not in titration


# ------------------------------------- density / optics / generated

GENERATED_LABEL = (
    "BUILT FROM THIS VIDEO — GENERATED PRACTICAL, TEACHER TO CONFIRM"
)


def _generated_density_data():
    """A density-like practical built from recorded apparatus /
    sequence evidence with the library density template
    withheld: generated, teacher-confirm, no readings recovered
    (none are fabricated), one apparatus item nobody has priced
    so its BOM total is provisional."""
    from mimforge.generated_practical import build_generated_practical

    result = build_generated_practical(
        {
            "apparatus": [
                {"name": "retort stand with clamp", "quantity": 1},
                {"name": "spring balance", "quantity": 1},
                {"name": "beaker", "quantity": 2},
                {"name": "solid", "quantity": 5},
                {"name": "thread", "quantity": 1},
                {"name": "mystery widget", "quantity": 1},
            ],
            "materials": [{"name": "water"}, {"name": "liquid L"}],
            "sequence": (
                "Clamp the spring balance over the beaker of water. "
                "Hang the solid from the spring balance and read its "
                "weight in air. Lower the solid into the water and "
                "read again. Lift it out and lower it into liquid L "
                "and read a third time."
            ),
            "confidence": {"apparatus": 0.9, "overall": 0.86},
        },
        source_name="density-demo.mp4",
        withheld_library_keys=("density",),
    )
    assert result.status == "ok", result.reasons
    return result.template_data


def test_density_and_optics_blueprints_carry_their_own_machine():
    density = _full_build(load_template_data("density"))
    # Tier totals: gantry (no spool) + apparatus + robot.
    for total in ("₦341,500", "₦547,000", "₦965,500"):
        assert total in density, total
    assert "clamp" in density  # manifest end effector
    assert "Spring balance" in density
    assert "Spool drum" not in density
    assert "spool_radius" not in density
    assert "INSPECTOR — DENSITY" in density
    assert '"demo"' in density
    assert "HOST-VERIFIED, ON-TARGET PENDING" in density
    assert GENERATED_LABEL not in density

    optics = _full_build(load_template_data("optics"))
    for total in ("₦302,100", "₦507,600", "₦926,100"):
        assert total in optics, total
    assert "two_prong_gripper" in optics
    assert "Glass block" in optics
    assert "Spool drum" not in optics
    assert "spool_radius" not in optics
    assert "INSPECTOR — REFRACTION" in optics or "INSPECTOR" in optics
    assert '"demo"' in optics
    assert GENERATED_LABEL not in optics


def test_generated_blueprint_is_labelled_teacher_confirm_everywhere():
    data = _generated_density_data()
    # Even a caller-supplied PASS verdict must not render: a
    # teacher-confirm practical has no verified worked result.
    doc = _full_build(data)
    assert doc.count(GENERATED_LABEL) >= 6, doc.count(GENERATED_LABEL)
    # Header, scene/demo-inspector, specification, verification,
    # identification, worked and variations each carry it; the
    # count above is the floor, the headings below name them.
    assert "INSPECTOR — GENERATED PRACTICAL (TEACHER TO CONFIRM)" in doc
    assert "VARIATIONS — GENERATED PRACTICAL (TEACHER TO CONFIRM)" in doc
    assert "IDENTIFICATION — WHAT THE VIDEO SHOWS" in doc
    assert "No library practical was applied to this video" in doc
    # Verification: plain not-verified / not-recovered, never PASS
    # as a verdict (the word may appear only in "no PASS to state").
    assert "Verification: NOT VERIFIED — TEACHER TO CONFIRM" in doc
    assert "Verdict:</b> PASS" not in doc
    # Worked section: not headed as worked readings, no result.
    assert "WORKED EXAMPLE — THE READINGS" not in doc
    assert (
        "WORKED EXAMPLE — TEACHER TO CONFIRM "
        "(NO WORKED RESULT RECOVERED)" in doc
    )
    assert "no worked result was recovered" in doc.lower()
    # BOM: provisional total, unpriced apparatus named.
    assert "PROVISIONAL — PRICED ITEMS ONLY" in doc
    assert "Total excludes" in doc
    assert "price to confirm" in doc
    assert "mystery widget" in doc
    # No pendulum hardware on a generated bench.
    assert "Spool drum" not in doc
    assert "spool_radius" not in doc
    assert '"demo"' in doc


def test_generated_blueprint_renders_materials_and_alignment():
    """Gate 5f.6/5f.7: the practical's consumables reach the
    blueprint's materials section (price to confirm, outside
    the machine total), and the alignment record renders in
    the verification section instead of living only in the
    project. A library blueprint carries neither block."""
    doc = _full_build(_generated_density_data())
    assert (
        "PRACTICAL MATERIALS — CONSUMABLES THE PRACTICAL "
        "WORKS ON" in doc
    )
    assert ">water<" in doc
    assert ">liquid L<" in doc
    assert "Supplied per run — price to confirm" in doc
    assert "ALIGNMENT — BUILT FROM THE VIDEO EVIDENCE" in doc
    assert "ALIGNED ON RECOVERED EVIDENCE" in doc
    assert "APPARATUS AND MATERIALS" in doc

    library_doc = _full_build(load_template_data("density"))
    assert "PRACTICAL MATERIALS" not in library_doc
    assert "ALIGNMENT — BUILT FROM THE VIDEO EVIDENCE" not in library_doc
    assert "HOST-VERIFIED, ON-TARGET PENDING" in doc


# ------------------------------------- stage labels, views, inspect (Fix B)


def test_stage_carries_front_side_top_buttons_and_inspect_readout():
    doc = _build()
    for button_id in ("btn-front", "btn-side", "btn-top"):
        assert f'id="{button_id}"' in doc
    assert 'id="inspect-readout"' in doc
    # The script wires the three fixed views and the
    # click-to-inspect raycast.
    assert "setView(entry[1], entry[2], entry[3])" in doc
    assert "THREE.Raycaster" in doc
    assert "INSPECT — " in doc


def test_stage_labels_and_chest_screen_are_in_the_script():
    doc = _build()
    # One sprite per named part, above the part; sprites never
    # intercept clicks.
    assert "THREE.Sprite" in doc
    assert "sprite.raycast = function () {}" in doc
    assert "Robot — Stabiliser pad, front left" in doc
    # The chest panel carries a live screen mirroring the demo
    # readouts, drawn on a canvas texture.
    assert "drawChestScreen" in doc
    assert "THREE.CanvasTexture" in doc
    assert "Robot — Chest panel" in doc


def test_demo_arm_moves_the_joint_servos():
    # The elbow servo rides the solved elbow; the wrist and
    # gripper servos ride the solved hand, with the palm and
    # prongs -- the demo must move the servos with the arm,
    # not leave them floating at the base pose.
    doc = _build()
    assert "Robot — Elbow servo" in doc
    assert "elbowServo.position.set(solved.elbow[0]" in doc
    assert "Robot — Wrist servo" in doc
    assert "Robot — Gripper servo" in doc


def test_stage_script_uses_the_spec_camera_target():
    doc = _build()
    assert "spec.camera_target_mm" in doc
    assert "spec.grid_centre_mm" in doc


def test_blueprint_numbers_the_specification_section_03():
    html = _build()
    assert (
        '<span class="secno">03</span>SPECIFICATION' in html
    ), "spec section must be numbered 03 in the blueprint"
    # ...while the dossier's own document keeps no numbering.
    from mimforge.dossier import build_dossier_html

    from mimforge.bom import TIERS, PartsDB, generate_bom
    from mimforge.design import build_gantry

    part_ids = build_gantry(PARAMS).part_ids
    dossier_html = build_dossier_html(
        project_title="Pendulum Bench",
        template_data=TEMPLATE,
        params=PARAMS,
        tier_boms={
            tier: generate_bom(PartsDB(), tier, part_ids)
            for tier in TIERS
        },
        assessment=_signed_assessment(),
        code=generate_checked_code(TEMPLATE, PARAMS),
        images={},
    )
    assert '<span class="secno">03</span>' not in dossier_html


def test_demo_script_renders_finishes_cables_gearboxes_and_pads():
    from mimforge.blueprint import _SCENE_SCRIPT

    # The realism wave's script plumbing: surface finishes
    # by part, the servo-lead cables re-solved with the arm,
    # the gearboxes riding their joints, and the gripper's
    # rubber pads as children of the prongs.
    assert "finishes = { metal: [0.7, 0.35]" in _SCENE_SCRIPT
    assert "finishes[part.finish]" in _SCENE_SCRIPT
    assert "cableMeshes" in _SCENE_SCRIPT
    assert "moveCable(cableMeshes['Robot — Cable, upper arm']" in _SCENE_SCRIPT
    assert "moveCable(cableMeshes['Robot — Cable, forearm']" in _SCENE_SCRIPT
    assert "userData.cableOffset" in _SCENE_SCRIPT
    assert "userData.jointOffset" in _SCENE_SCRIPT
    assert "meshByName['Robot — Gearbox, elbow']" in _SCENE_SCRIPT
    assert "meshByName['Robot — Gearbox, wrist']" in _SCENE_SCRIPT
    assert "Gripper prong, left" in _SCENE_SCRIPT
    assert "new THREE.BoxGeometry(size[0] * 0.9, 4, 12)" in _SCENE_SCRIPT


# ------------------------------------------------------- integration wave
# (generated-practical notes render; inspector axes uncapped)


def _method_section(doc):
    """The METHOD block of a blueprint document, on its own:
    the procedure section, up to the next heading."""
    match = re.search(
        r"METHOD — THE STEPS THE MACHINE PERFORMS(.*?)<h3>",
        doc,
        flags=re.DOTALL,
    )
    assert match is not None
    return match.group(1)


def test_generated_blueprint_renders_technique_and_presentation_notes():
    """GAP 3d: step technique notes render in the procedure
    section, and presentation notes render as labelled notes
    -- never as procedure steps."""
    payload = {
        "practical_title": "Making tea",
        "apparatus": [{"name": "kettle"}, {"name": "knife"}],
        "procedure_steps": [
            {
                "title": "Cut the lemon",
                "detail": "Cut the lemon with the knife using the "
                          "claw grip.",
                "action": "grasp",
                "technique_notes": [
                    "Use the claw grip when cutting."
                ],
            },
            {
                "title": "Show the voltmeter",
                "detail": "Show the voltmeter to the class.",
                "action": "read",
            },
            {
                "title": "Boil the water",
                "detail": "Boil the water in the kettle.",
                "action": "heat",
            },
        ],
        "technique_notes": [
            "Count a square only if half or more is inside."
        ],
    }
    result = build_generated_practical(payload)
    assert result.status == "ok", result.reasons
    doc = _full_build(result.template_data)
    method = _method_section(doc)
    # The step's own technique note, and the top-level note
    # the builder carried onto the first step, both render
    # with their step in the procedure section.
    assert "Use the claw grip when cutting." in method
    assert "Count a square only if half or more is inside." in method
    # The show/explain step is a presentation note: it is in
    # the document, labelled as not a procedure step, and it
    # is not in the method's procedure list.
    assert "PRESENTATION NOTES — NOT PROCEDURE STEPS" in doc
    assert "Show the voltmeter" in doc
    method_list = re.search(
        r"<ol>(.*?)</ol>", method, flags=re.DOTALL
    ).group(1)
    assert "Show the voltmeter" not in method_list


def test_generated_inspector_controls_are_uncapped():
    """GAP 3e (pattern 9): the inspector panel no longer caps
    at 3 controls -- 5 recovered variation axes in, 5
    controls out."""
    template_data = {
        "generated_practical": {
            "variation_axes": [
                {
                    "name": f"axis {i}",
                    "unit": "g",
                    "values": [10 * i, 20 * i],
                }
                for i in range(1, 6)
            ],
        },
    }
    controls = _generated_axis_controls(template_data)
    assert len(controls) == 5
    assert [c["label"] for c in controls] == [
        f"axis {i} (teacher to confirm)" for i in range(1, 6)
    ]


def test_generated_inspector_shows_every_recovered_value():
    """GAP 3e (s73): the readings top-up is uncapped too --
    all 11 recovered counts appear as settings, not the
    first 8."""
    template_data = {
        "generated_practical": {"variation_axes": []},
        "observation_spec": {
            "columns": [
                {"key": "count", "label": "count", "unit": ""}
            ],
            "rows": [{"count": n} for n in range(5, 16)],
        },
    }
    controls = _generated_axis_controls(template_data)
    assert len(controls) == 1
    assert len(controls[0]["options"]) == 11
    assert controls[0]["options"][-1]["label"] == "15"
