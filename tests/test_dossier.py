"""Stage 3 production document: the dossier carries the whole
virtual production in one self-contained HTML file, and it is
gated like the signed package -- a production document leaves
only after a teacher has signed the risk assessment.

Pins:
- every section is present (machine views, what it does, the
  coupling steps, wiring, panel, materials at all three tiers,
  safety, controller code);
- the document references nothing external (it must open
  offline, forever);
- an unsigned assessment refuses the export BEFORE any file is
  written, through the same risk gate as the signed package;
- machine images fall back to generated projections when no
  renderer is available, so the dossier never depends on one --
  and the drawings reach the document as PNG pictures, because
  phone and in-app viewers refuse SVG data URIs in <img> tags.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mimforge import dossier, risk
from mimforge.bom import TIERS, PartsDB, generate_bom
from mimforge.delivery import (
    build_assessment,
    fingerprint_design,
    generate_checked_code,
)
from mimforge.design import GantryParameters, build_gantry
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


def _build(assessment, **overrides):
    kwargs = dict(
        project_title="Pendulum Bench",
        template_data=TEMPLATE,
        params=PARAMS,
        tier_boms=_tier_boms(),
        assessment=assessment,
        code=generate_checked_code(TEMPLATE, PARAMS),
        images={},  # images are exercised separately; keep this fast
    )
    kwargs.update(overrides)
    return dossier.build_dossier_html(**kwargs)


SECTIONS = (
    "THE MACHINE — EVERY SIDE",
    "WHAT IT DOES",
    "HOW IT IS BUILT — STEP-BY-STEP COUPLING",
    "WIRING — HOW IT WORKS",
    "CONTROL PANEL",
    "MATERIALS — EVERYTHING NEEDED",
    "SAFETY — RISK ASSESSMENT",
    "CONTROLLER CODE",
)


def test_dossier_has_every_section():
    doc = _build(_signed_assessment())
    for heading in SECTIONS:
        assert heading in doc, heading
    # Materials carry all three tier totals.
    for total in ("₦69,500", "₦159,000", "₦359,500"):
        assert total in doc
    # The coupling sequence is in, step by step -- gantry
    # steps plus the practical's own apparatus steps (the
    # dossier threads the template through, like the
    # blueprint, so the pendulum's 6 apparatus fittings join
    # its 9 gantry steps).
    from mimforge.assembly import build_assembly_plan

    steps = len(
        build_assembly_plan(PARAMS, "prototype", template_data=TEMPLATE).steps
    )
    assert f"Step 1 of {steps}" in doc
    assert f"Step {steps} of {steps}" in doc
    # The sign-off is stated, with the teacher's name.
    assert "SIGNED BY Ada Teacher" in doc
    # The generated drawings are embedded.
    assert 'class="wiring"' in doc and 'class="panel"' in doc
    assert "CONTROLLER" in doc and "E-STOP" in doc


def test_dossier_is_fully_self_contained():
    doc = _build(_signed_assessment())
    assert "http://" not in doc
    assert "https://" not in doc
    assert 'src="data:' in doc or "<svg" in doc  # images are inline


def test_dossier_uses_the_lesson_when_one_exists():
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
    doc = _build(_signed_assessment(), lesson=lesson)
    assert "A very distinctive lesson step" in doc
    assert "Do the distinctive thing." in doc


def test_export_refuses_unsigned_before_writing(tmp_path):
    target = tmp_path / "production.html"
    with pytest.raises(risk.ExportBlocked):
        dossier.export_production_document(
            out_path=target,
            assessment=build_assessment(TEMPLATE),  # unsigned
            project_title="Pendulum Bench",
            template_data=TEMPLATE,
            params=PARAMS,
            tier_boms=_tier_boms(),
            code=generate_checked_code(TEMPLATE, PARAMS),
            images={},
        )
    assert not target.exists()


def test_export_writes_the_document_when_signed(tmp_path):
    target = tmp_path / "production.html"
    out = dossier.export_production_document(
        out_path=target,
        assessment=_signed_assessment(),
        project_title="Pendulum Bench",
        template_data=TEMPLATE,
        params=PARAMS,
        tier_boms=_tier_boms(),
        code=generate_checked_code(TEMPLATE, PARAMS),
        images={},
    )
    assert out == target and target.exists()
    text = target.read_text(encoding="utf-8")
    for heading in SECTIONS:
        assert heading in text


def test_robot_outline_svg_draws_the_circles():
    svg = dossier.robot_outline_svg(PARAMS)
    assert "<circle" in svg
    # Joints + wheels stroked, eyes + chest light filled: both
    # forms of the shared outline's circles reach the document.
    assert 'fill="#00E5FF"' in svg
    assert 'stroke="#00E5FF"' in svg
    # shoulder, elbow, wrist, two eyes, chest light, two wheels.
    assert svg.count("<circle") == 8


def test_machine_images_fall_back_to_png_projections():
    # No GL renderer: the views are the drafting projections,
    # and the internals the exploded drawing -- all of them
    # rasterized to PNG, because phone and in-app viewers show
    # SVG data URIs in <img> tags as broken pictures.
    images = dossier.machine_image_data_uris(PARAMS, use_renderer=False)
    assert set(images) == {"front", "side", "top", "internals"}
    for uri in images.values():
        assert uri.startswith("data:image/png;base64,")


def test_internals_view_is_a_png_picture():
    images = dossier.machine_image_data_uris(PARAMS, use_renderer=False)
    assert images["internals"].startswith("data:image/png;base64,")
    assert "data:image/svg+xml" not in images["internals"]


# ------------------------------------- density / optics / generated

GENERATED_LABEL = (
    "BUILT FROM THIS VIDEO — GENERATED PRACTICAL, TEACHER TO CONFIRM"
)


def test_as_bom_preserves_provisional_metadata():
    """A stored (bom_to_dict) provisional BOM round-trips through
    _as_bom with its unpriced lines intact: price status, note,
    apparatus key/quantity, is_provisional and total_note."""
    from mimforge.bom import bom_to_dict, generate_bom_for_template
    from mimforge.generated_practical import build_generated_practical

    result = build_generated_practical(
        {
            "apparatus": [
                {"name": "glass block", "quantity": 1},
                {"name": "optical pins", "quantity": 4},
                {"name": "mystery widget", "quantity": 2},
            ],
            "sequence": (
                "Place the glass block on the paper and trace round "
                "it. Push two optical pins into the paper along the "
                "incident line. Sight through the block and place "
                "two more pins in line with the images."
            ),
            "confidence": {"apparatus": 0.9, "overall": 0.86},
        },
        source_name="optics-demo.mp4",
        withheld_library_keys=("optics",),
    )
    assert result.status == "ok", result.reasons
    data = result.template_data
    from mimforge.blueprint3d import includes_suspended_load

    part_ids = build_gantry(
        PARAMS, include_suspended_load=includes_suspended_load(data)
    ).part_ids
    assert "spool_drum" not in part_ids
    bom = generate_bom_for_template(
        PartsDB(), "prototype", part_ids, data, include_robot=True
    )
    assert bom.is_provisional
    assert "mystery widget" in bom.unpriced_apparatus
    restored = dossier._as_bom(bom_to_dict(bom))
    assert restored is not None
    assert restored.is_provisional
    assert restored.unpriced_apparatus == bom.unpriced_apparatus
    assert restored.total_note == bom.total_note
    assert restored.total_ngn == bom.total_ngn
    for original, line in zip(bom.lines, restored.lines):
        assert line.apparatus_key == original.apparatus_key
        assert line.apparatus_quantity == original.apparatus_quantity
        assert line.price_status == original.price_status
        assert line.note == original.note
    table = dossier._bom_table(restored)
    assert "PROVISIONAL — PRICED ITEMS ONLY" in table
    assert bom.total_note in table
    assert "price to confirm" in table


def test_generated_dossier_carries_the_label():
    from mimforge.bom import generate_bom_for_template
    from mimforge.blueprint3d import includes_suspended_load
    from mimforge.generated_practical import build_generated_practical

    result = build_generated_practical(
        {
            "apparatus": [
                {"name": "spring balance", "quantity": 1},
                {"name": "beaker", "quantity": 2},
                {"name": "solid", "quantity": 1},
            ],
            "sequence": (
                "Hang the solid from the spring balance and read "
                "its weight in air. Lower the solid into the beaker "
                "of water and read the balance again."
            ),
            "confidence": {"apparatus": 0.9, "overall": 0.86},
        },
        source_name="density-demo.mp4",
        withheld_library_keys=("density",),
    )
    assert result.status == "ok", result.reasons
    data = result.template_data
    suspended = includes_suspended_load(data)
    part_ids = build_gantry(
        PARAMS, include_suspended_load=suspended
    ).part_ids
    tier_boms = {
        tier: generate_bom_for_template(
            PartsDB(), tier, part_ids, data, include_robot=True
        )
        for tier in TIERS
    }
    doc = dossier.build_dossier_html(
        project_title="Generated Bench",
        template_data=data,
        params=PARAMS,
        tier_boms=tier_boms,
        assessment=_signed_assessment(),
        code=generate_checked_code(
            data, PARAMS, include_suspended_load=suspended
        ),
        images={},
    )
    assert doc.count(GENERATED_LABEL) >= 2
    assert "HOST-VERIFIED, ON-TARGET PENDING" in doc
    assert "Spool drum" not in doc


def test_robot_outline_svg_labels_the_parts():
    svg = dossier.robot_outline_svg(PARAMS)
    for label in ("HEAD", "GEARBOX", "PANEL", "BATTERY", "PAD", "GRIPPER"):
        assert label in svg, label
    # The battery is drawn green, the gearboxes dark steel,
    # the arm thick -- the figure is a machine, not a stick figure.
    assert "#2e7d32" in svg
    assert "#4a5158" in svg
    # Still exactly eight circles: no new <circle> crept in.
    assert svg.count("<circle") == 8


def test_side_projection_draws_the_robot_profile():
    svg = dossier._projection_svg(PARAMS, "side")
    assert "SIDE VIEW" in svg
    # The robot's pads and battery reach the side drawing:
    # the profile is not the gantry alone.
    assert "#2e7d32" in svg
    assert "#4a5158" in svg


def test_internals_labels_never_overlap_and_stay_on_canvas():
    import re

    svg = dossier._internals_svg(PARAMS)
    ys = sorted(
        float(y)
        for y in re.findall(
            r'<text x="[\d.]+" y="([\d.]+)" fill="#D7DDE3"', svg
        )
    )
    assert len(ys) >= 20
    assert all(b - a >= 12.0 for a, b in zip(ys, ys[1:])), ys
    assert max(ys) <= 512.0
    # Every label carries a leader line back to its part.
    assert svg.count("<line") == len(ys)
    # The robot's own internals are in the drawing.
    for name in (
        "ROBOT — BATTERY", "ROBOT — BASE DECK",
        "ROBOT — DRIVE MOTOR, LEFT", "ROBOT — TORSO",
        "ROBOT CONTROLLER", "ROBOT — SHOULDER SERVO",
    ):
        assert name in svg, name


def test_internals_lists_derived_details_but_not_the_ray_lines():
    from mimforge.blueprint3d import scene_spec_from_params

    template = load_template_data("optics")
    spec = scene_spec_from_params(
        PARAMS,
        scene_props=template.get("scene_props"),
        template_data=template,
    )
    svg = dossier._internals_svg(
        PARAMS, apparatus=spec.get("apparatus_parts", [])
    )
    # The axis-aligned derived details are real parts and are
    # listed: the pin heads, the water surfaces, the tap.
    assert "OPTICAL PIN P1 HEAD" in svg
    assert "OPTICAL PIN P4 HEAD" in svg
    # The diagonal ray lines cannot be drawn as rects, so they
    # are left out rather than drawn as solid bars on the paper.
    assert "INCIDENT RAY" not in svg
    assert "REFRACTED RAY" not in svg
    assert "EMERGENT RAY" not in svg
