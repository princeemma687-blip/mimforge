"""Blueprint renders tracking identity (Stage D close-out).

Stage D proved every tracker can report high coverage while
following the wrong thing -- and the blueprint, until now, never
received the demonstration record, so it could only show the
coverage figure standing alone as if it were a success. These
tests pin the close-out:

- the verification section renders BOTH coverage AND identity
  per track, in plain words, with the plain reason when identity
  failed -- a failed-identity track is named FAILED, never left
  to read as a success;
- the proof verifier fails a blueprint that hides a failed
  identity (exported without the demonstration record);
- the three library templates state an expected object size,
  measured from their proof footage, and the size signal now
  actually checks: a Stage D-sized hand-assembly mask (17,775
  px) fails against the Hooke expectation while the true load
  (770 px) passes.

The titration / electrolysis project data carry tracking prompts
but NO expected size: no measured footage exists for them, so no
number was invented -- the size signal stays not-checked there
until a measurement exists.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import proof_blueprints as proofgen  # noqa: E402

from mimforge import blueprint, risk  # noqa: E402
from mimforge.bom import TIERS, PartsDB, generate_bom  # noqa: E402
from mimforge.delivery import (  # noqa: E402
    build_assessment,
    fingerprint_design,
    generate_checked_code,
)
from mimforge.design import GantryParameters, build_gantry  # noqa: E402
from mimforge.perception import TrackResult, assess_track_identity  # noqa: E402
from mimforge.templates import load_template_data  # noqa: E402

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
HOOKE = load_template_data("hooke")
# The picture band Stage D measured by frame inspection
# (rows 388-843 of the 1280-tall frame).
BAND = (388, 843)


def _signed_assessment(template_data):
    assessment = build_assessment(template_data)
    assessment.design_fingerprint = fingerprint_design(PARAMS)
    risk.sign(assessment, "Ada Teacher")
    return assessment


def _build(template_data, **overrides):
    kwargs = dict(
        project_title="Practical Bench",
        template_data=template_data,
        params=PARAMS,
        tier_boms={
            tier: generate_bom(
                PartsDB(), tier, build_gantry(PARAMS).part_ids
            )
            for tier in TIERS
        },
        assessment=_signed_assessment(template_data),
        code=generate_checked_code(template_data, PARAMS),
        verification={
            "title": "Worked-example fit",
            "summary": ["The template's worked table was fitted."],
            "fitted": [],
            "verdict": "PASS",
        },
    )
    kwargs.update(overrides)
    return blueprint.build_blueprint_html(**kwargs)


def _failed_identity(reason):
    return {
        "passed": False,
        "reason": reason,
        "checks": {
            "spatial": {
                "passed": False,
                "checked": True,
                "detail": reason,
            }
        },
    }


def _passed_identity():
    return {
        "passed": True,
        "reason": "",
        "checks": {
            "size": {
                "passed": True,
                "checked": True,
                "detail": "followed area ~704 px, expected ~750 px",
            }
        },
    }


def _demo(track_coverage=0.993, track_identity=None,
          performer_coverage=0.14, performer_identity=None,
          performer_attempted=True):
    """A Stage D-shaped demonstration record, hand-built so the
    renderer tests run anywhere (no clip needed)."""
    return {
        "kind": "video",
        "source_name": "demo.mp4",
        "tracker": "colour",
        "track": {
            "coverage": 1.0,
            "coverage_measured": track_coverage,
        },
        "track_identity": track_identity,
        "performer_track": {
            "coverage": performer_coverage,
            "coverage_measured": performer_coverage,
        },
        "performer_identity": performer_identity,
        "performer_attempted": performer_attempted,
        "periodic": None,
        "identification": None,
    }


def _sine_track(area=770.0, cy=500.0, amp=150.0):
    """A clean oscillation about the middle of the working area,
    with a stable mask area -- the shape a real demonstration
    track has. ``amp=0`` is the still load a static assessment
    needs: a sine track assessed as static would now (correctly)
    fail the spread check, so static assessments must use a
    track that actually stays in one place. The positions carry
    deterministic sub-pixel jitter, as a filmed object's
    centroid does -- an exactly constant track is a static
    graphic, and the footage identity check rightly fails it."""
    t = np.linspace(0, 20, 601)
    rng = np.random.default_rng(7)
    xs = (
        360.0
        + amp * np.sin(2 * np.pi * t / 1.9)
        + rng.uniform(-0.5, 0.5, t.size)
    )
    ys = np.full_like(t, cy) + rng.uniform(-0.5, 0.5, t.size)
    return TrackResult(
        times=t,
        xs=xs,
        ys=ys,
        fps=30.0,
        frames_total=len(t),
        frames_tracked=len(t),
        width_px=720,
        height_px=1280,
        areas_px=np.full_like(t, area, dtype=float),
    )


# ------------------------------------------------------- the lines


def test_failed_track_renders_coverage_and_identity():
    demo = _demo(
        track_identity=_failed_identity(
            "the track lives at the bottom edge of the picture "
            "(median y=797 px, working area ends at y=775 px) -- "
            "that is the bench edge, not the working area"
        ),
        performer_identity=_failed_identity(
            "only 0 of 59 frames the tracker called the performer "
            "look like a person"
        ),
    )
    lines = blueprint.tracking_identity_lines(demo)
    assert lines[0] == (
        "OBJECT TRACK — TRACKED IN 99% OF FRAMES — IDENTITY "
        "FAILED: the track lives at the bottom edge of the picture "
        "(median y=797 px, working area ends at y=775 px) -- that "
        "is the bench edge, not the working area"
    )
    assert lines[1] == (
        "PERFORMER TRACK — FOLLOWED IN 14% OF FRAMES — IDENTITY "
        "FAILED: only 0 of 59 frames the tracker called the "
        "performer look like a person"
    )
    assert any(
        "NO MEASUREMENT FROM THIS VIDEO'S TRACKING WAS USED"
        in line
        for line in lines
    )
    assert not any("IDENTITY CONFIRMED" in line for line in lines)


def test_passed_track_renders_confirmed_and_no_caveat():
    demo = _demo(track_identity=_passed_identity(),
                 performer_identity=_passed_identity())
    lines = blueprint.tracking_identity_lines(demo)
    assert lines[0] == (
        "OBJECT TRACK — TRACKED IN 99% OF FRAMES — IDENTITY "
        "CONFIRMED: THE FOLLOWED THING MATCHED THE OBJECT IT WAS "
        "ASKED FOR"
    )
    assert "IDENTITY CONFIRMED" in lines[1]
    assert not any("IDENTITY FAILED" in line for line in lines)
    assert not any("NO MEASUREMENT" in line for line in lines)


def test_unchecked_identity_says_so_and_never_passes():
    demo = _demo(track_identity=None, performer_identity=None)
    lines = blueprint.tracking_identity_lines(demo)
    assert "IDENTITY WAS NOT CHECKED" in lines[0]
    assert "IDENTITY WAS NOT CHECKED" in lines[1]
    assert not any("IDENTITY CONFIRMED" in line for line in lines)


def test_no_track_is_named_plainly():
    demo = _demo()
    demo["track"] = None
    demo["track_identity"] = None
    lines = blueprint.tracking_identity_lines(demo)
    assert lines[0].startswith("NO OBJECT TRACK WAS RECORDED")
    assert any(
        "NO MEASUREMENT FROM THIS VIDEO'S TRACKING WAS USED"
        in line
        for line in lines
    )


def test_photo_demonstration_and_malformed_input_render_nothing():
    assert blueprint.tracking_identity_lines(None) == []
    assert blueprint.tracking_identity_lines("not a record") == []
    assert blueprint.tracking_identity_lines(
        {"kind": "photo", "track": {"coverage": 1.0}}
    ) == []
    assert blueprint._tracking_identity_html(None) == ""
    assert blueprint._tracking_identity_html("not a record") == ""


def test_stage_d_record_renders_both_failures():
    """The real Stage D demonstration record, when it is on the
    machine: both tracks failed, and the lines say so with the
    measured figures."""
    record_path = (
        Path.home()
        / "workspace"
        / "goals"
        / "hackathon-and-competition-planning"
        / "hidden_files"
        / "stage-d"
        / "stage_d_demonstration.json"
    )
    if not record_path.is_file():
        pytest.skip("Stage D demonstration record not on this machine")
    demo = json.loads(record_path.read_text())
    lines = blueprint.tracking_identity_lines(demo)
    assert lines[0].startswith(
        "OBJECT TRACK — TRACKED IN 99% OF FRAMES — IDENTITY FAILED:"
    )
    assert "bench edge" in lines[0]
    assert "fragmenting clutter" in lines[0]
    assert lines[1].startswith(
        "PERFORMER TRACK — FOLLOWED IN 14% OF FRAMES — IDENTITY "
        "FAILED:"
    )
    assert "0 of 59" in lines[1]
    assert not any("IDENTITY CONFIRMED" in line for line in lines)


# ------------------------------------------------------- the document


def test_blueprint_renders_failed_identity():
    demo = _demo(
        track_identity=_failed_identity("the track lives at the "
                                        "bottom edge of the picture"),
        performer_identity=_failed_identity("only 0 of 59 frames "
                                            "look like a person"),
    )
    doc = _build(HOOKE, demonstration=demo)
    assert "TRACKING — COVERAGE AND IDENTITY" in doc
    assert "TRACKED IN 99% OF FRAMES — IDENTITY FAILED" in doc
    assert "FOLLOWED IN 14% OF FRAMES — IDENTITY FAILED" in doc
    assert "IDENTITY CONFIRMED" not in doc


def test_blueprint_without_demonstration_has_no_tracking_block():
    doc = _build(HOOKE)
    assert "TRACKING — COVERAGE AND IDENTITY" not in doc
    assert "IDENTITY FAILED" not in doc
    # The document itself is otherwise unchanged in shape: the
    # worked-example verdict still stands for the worked fit.
    assert "Verdict:</b> PASS" in doc


def test_blueprint_takes_identification_from_the_demonstration():
    """The export needs only the record: the identification block
    renders from the record's proposal when no explicit
    identification was passed."""
    demo = _demo(
        track_identity=_passed_identity(),
        performer_identity=_passed_identity(),
    )
    demo["identification"] = {
        "status": "proposed",
        "template_key": "hooke",
        "template_id": "waec-physics-hooke-law",
        "title": "Hooke's law: determination of the spring "
                 "constant from extension and load",
        "confidence": 0.76,
        "band": "HIGH",
        "evidence": ["The video analysis named the apparatus."],
        "reason": "Hooke leads the next match by 0.23.",
        "scores": [],
        "video_contributed_measurement": False,
        "worker_status": "refined",
    }
    doc = _build(HOOKE, demonstration=demo)
    assert "IDENTIFICATION — WHAT THE VIDEO SHOWS" in doc
    assert "0.76" in doc
    assert "The video contributed no measurement" in doc


# ------------------------------------------------------- the verifier


def _verification():
    return {
        "title": "Worked-example fit - extension against load",
        "summary": [
            "The template's worked table was fitted through the "
            "app's own verification.",
            "Recovered k = 25.09 N/m against the expected 25.0 N/m "
            "(+0.36%, inside the +/-5% band).",
        ],
        "fitted": [
            {"name": "Recovered spring constant k",
             "value": 25.09, "unit": "N/m"},
        ],
        "verdict": "PASS",
        "tolerance": "within 5 percent of the expected value",
    }


def _stage_d_demo():
    return _demo(
        track_identity=_failed_identity(
            "the track lives at the bottom edge of the picture "
            "(median y=797 px, working area ends at y=775 px) -- "
            "that is the bench edge, not the working area; "
            "temporal: the followed area keeps changing size "
            "(variation 1.40) -- fragmenting clutter, not one "
            "object"
        ),
        performer_identity=_failed_identity(
            "only 0 of 59 frames the tracker called the performer "
            "look like a person: 5 frames cover the whole frame "
            "-- scenery, not a person; 54 frames frozen for 8.8 s "
            "(from 16.5 s) -- one unmoving shape, not a person"
        ),
    )


def test_verifier_passes_document_carrying_failed_identity(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(proofgen, "OUT_DIR", tmp_path)
    out = proofgen.export_project(
        "mimforge-blueprint-hooke-identity.html",
        "Hooke's Law Bench — identity check",
        HOOKE,
        proofgen.HOOKE_PARAMS,
        _verification(),
        "Load hanger step and hold",
        "hooke-run-1",
        demonstration=_stage_d_demo(),
    )
    assert proofgen.verify(
        out,
        ("Spring", "Scale (metre rule)", "Pointer", "Slotted masses"),
        demonstration=_stage_d_demo(),
    )


def test_verifier_fails_document_hiding_failed_identity(
    tmp_path, monkeypatch
):
    """The same demonstration, exported WITHOUT threading the
    record: the blueprint hides the failed identity, so the
    verifier must refuse it -- the coverage figure alone must
    never pass as a success."""
    monkeypatch.setattr(proofgen, "OUT_DIR", tmp_path)
    out = proofgen.export_project(
        "mimforge-blueprint-hooke-hidden.html",
        "Hooke's Law Bench — identity hidden",
        HOOKE,
        proofgen.HOOKE_PARAMS,
        _verification(),
        "Load hanger step and hold",
        "hooke-run-1",
    )
    assert not proofgen.verify(
        out,
        ("Spring", "Scale (metre rule)", "Pointer", "Slotted masses"),
        demonstration=_stage_d_demo(),
    )


# ------------------------------------------------------- expected sizes


def test_templates_state_an_expected_object_size():
    expected = {"pendulum": 600, "hooke": 750, "moments": 530}
    for name, value in expected.items():
        tracking = load_template_data(name)["tracking"]
        assert tracking["expected_area_px"] == value, name
        note = tracking.get("expected_area_note", "")
        assert "proof" in note.lower(), name
        assert "px" in note, name


def test_hooke_size_rejects_the_hand_assembly_and_accepts_the_load():
    """Stage D, as a regression: the 17,775 px hand-assembly mask
    must fail the size check against the Hooke expectation, and
    the true 770 px load must pass it."""
    expected = HOOKE["tracking"]["expected_area_px"]
    oversized = assess_track_identity(
        _sine_track(area=17775.0, amp=0.0),
        expected_area_px=expected,
        expected_motion=None,
        picture_band=BAND,
    )
    assert not oversized.passed
    assert not oversized.checks["size"].passed
    assert "17775" in oversized.checks["size"].detail
    load = assess_track_identity(
        _sine_track(area=770.0, amp=0.0),
        expected_area_px=expected,
        expected_motion=None,
        picture_band=BAND,
    )
    assert load.passed, load.reason
    assert load.checks["size"].passed
    assert "770" in load.checks["size"].detail


def test_pendulum_size_accepts_both_proof_cases():
    """The pendulum expectation's 4x band covers both proof
    measurements: the synthetic renders' ~254 px bob and the
    real blocked-pendulum clip's 1,584 px ball."""
    expected = load_template_data("pendulum")["tracking"][
        "expected_area_px"
    ]
    for area in (254.0, 1584.0):
        result = assess_track_identity(
            _sine_track(area=area),
            expected_area_px=expected,
            picture_band=BAND,
        )
        assert result.checks["size"].passed, (area, result.reason)


def test_moments_size_accepts_the_proof_disc():
    expected = load_template_data("moments")["tracking"][
        "expected_area_px"
    ]
    result = assess_track_identity(
        _sine_track(area=528.0, amp=0.0),
        expected_area_px=expected,
        expected_motion=None,
        picture_band=BAND,
    )
    assert result.passed, result.reason
    assert result.checks["size"].passed


def test_titration_and_electrolysis_state_no_invented_size():
    """Their project data carry tracking prompts but no measured
    footage exists for them, so no expected size was invented:
    the size signal stays not-checked there until a measurement
    exists."""
    for template in (
        proofgen.TITRATION_TEMPLATE,
        proofgen.ELECTROLYSIS_TEMPLATE,
    ):
        assert "tracking" in template
        assert "expected_area_px" not in template["tracking"]


# ------------------------------------------------------- the app export


@pytest.fixture(scope="module")
def app():
    pytest.importorskip("PySide6", reason="PySide6 not installed")
    from PySide6.QtWidgets import QApplication

    application = QApplication.instance() or QApplication([])
    yield application


def test_app_export_carries_the_failed_identity(app, tmp_path, monkeypatch):
    """The gated export in the app: a demonstration record stored
    by an import reaches the document, so the exported blueprint
    names the failed identity instead of showing coverage alone."""
    pytest.importorskip("PySide6", reason="PySide6 not installed")
    from PySide6.QtWidgets import QFileDialog

    from mimforge.ui.main_window import MainWindow

    window = MainWindow(projects_dir=tmp_path / "projects")
    panel = window.projects_panel
    panel.template_combo.setCurrentIndex(
        panel.template_combo.findData("pendulum")
    )
    panel.title_edit.setText("Identity Export Bench")
    panel.create_button.click()
    assert window.current_project is not None
    window.current_project.put_record(
        "demonstration", "current", _stage_d_demo()
    )
    window.current_project.save()
    deliver = window.deliver_panel
    deliver.teacher_edit.setText("A Teacher")
    deliver.sign_button.click()
    target = tmp_path / "blueprint.html"
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        staticmethod(lambda *a, **k: (str(target), "")),
    )
    deliver.blueprint_button.click()
    assert target.exists()
    text = target.read_text(encoding="utf-8")
    assert "TRACKING — COVERAGE AND IDENTITY" in text
    assert "TRACKED IN 99% OF FRAMES — IDENTITY FAILED" in text
    assert "FOLLOWED IN 14% OF FRAMES — IDENTITY FAILED" in text
    assert "IDENTITY CONFIRMED" not in text
    assert "BLUEPRINT SAVED" in deliver.status_label.text()
    window.close()
