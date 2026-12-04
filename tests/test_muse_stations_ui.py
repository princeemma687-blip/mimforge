"""Muse stations wired into the UI (Wave 2-A): Author video
analysis, Design generation, Simulate vary-the-conditions, and
Playback robot Q&A.

Fake stations only at the documented seam: ``MainWindow.
stations_service`` is replaced with a stub whose methods record
their calls and return canned result objects built from the real
``muse_stations`` dataclasses. NEVER a live call, and no video
file is ever read -- the fake analysis never samples frames.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="PySide6 not installed")

from PySide6.QtWidgets import QApplication  # noqa: E402

from mimforge.muse_stations import (  # noqa: E402
    EXPLAIN_LABEL,
    AnalysedApparatus,
    AnalysedMaterial,
    AnalyseVideoResult,
    AppliedChange,
    DesignResult,
    ExplainResult,
    PlatformDesign,
    RejectedChange,
    ScriptStep,
    TimedAction,
    VaryOutcome,
    VaryResult,
    VideoAnalysis,
    design_parameters_from_gantry,
)
from mimforge.playback import LessonPackage, LessonStep  # noqa: E402
from mimforge.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _window(tmp_path) -> MainWindow:
    window = MainWindow(projects_dir=tmp_path / "projects")
    panel = window.projects_panel
    panel.template_combo.setCurrentIndex(
        panel.template_combo.findData("pendulum")
    )
    panel.title_edit.setText("Muse Stations Class")
    panel.create_button.click()
    assert window.current_project is not None
    return window


class _FakeStations:
    """A stations service that records calls and returns canned
    results. ``configured=False`` models the no-endpoint shell:
    the window must then report NOT SET UP and call nothing."""

    def __init__(self, configured: bool = True) -> None:
        self.configured = configured
        self.calls: list = []
        self.analyse_result = AnalyseVideoResult(status="not_set_up")
        self.design_result = DesignResult(status="not_set_up")
        self.vary_result = VaryResult(status="not_set_up")
        self.explain_result = ExplainResult(status="not_set_up")

    def analyse_video(self, video_path=None, **kwargs):
        self.calls.append(("analyse_video", video_path))
        return self.analyse_result

    def design(self, analysis, practical_family=None):
        self.calls.append(("design", analysis, practical_family))
        return self.design_result

    def vary(self, design, changes):
        self.calls.append(("vary", design, changes))
        return self.vary_result

    def explain(self, question, context=None):
        self.calls.append(("explain", question, context))
        return self.explain_result


def _ok_analysis() -> VideoAnalysis:
    return VideoAnalysis(
        apparatus=(
            AnalysedApparatus(name="retort stand", quantity=1),
            AnalysedApparatus(name="bob", quantity=1),
        ),
        materials=(AnalysedMaterial(name="thread"),),
        actions=(TimedAction(t_seconds=1.0, label="release"),),
        sequence="Set up, displace and release.",
        quantities={"length": {"value": 90, "unit": "cm"}},
        confidence={
            "apparatus": 0.9,
            "materials": 0.8,
            "actions": 0.85,
            "overall": 0.82,
        },
    )


def _seed_demo(window, with_analysis: bool = False):
    record = {
        "kind": "video",
        "track": {
            "coverage": 0.92,
            "coverage_measured": 0.92,
            "times_s": [0.0],
            "xs_px": [1.0],
            "ys_px": [1.0],
        },
    }
    if with_analysis:
        record["muse_analysis"] = _ok_analysis().to_dict()
    window.current_project.put_record("demonstration", "current", record)
    window.current_project.save()
    return record


def _load_lesson(window) -> None:
    lesson = LessonPackage(
        title="Pendulum",
        subject="Physics",
        template_id=window.current_template.id,
        steps=[
            LessonStep(order=1, title="Set up the stand"),
            LessonStep(order=2, title="Time twenty swings"),
        ],
    )
    window.load_lesson(lesson)
    assert window.playback_panel.lesson is not None


# ------------------------------------------------------------- services


def test_stations_and_fallback_services_exist_unconfigured(
    app, tmp_path, monkeypatch
):
    """Without a Worker address both services exist and report
    unconfigured -- the shell never breaks for want of an
    endpoint."""
    monkeypatch.delenv("MIMFORGE_WORKER_URL", raising=False)
    window = MainWindow(projects_dir=tmp_path / "projects")
    assert window.stations_service is not None
    assert not window.stations_service.configured
    assert window.fallback_service is not None
    assert window.fallback_service.client is None


# -------------------------------------------------------- author station


def test_muse_analysis_button_exists_and_is_wired(app, tmp_path):
    window = _window(tmp_path)
    _seed_demo(window)
    window._last_import_path = tmp_path / "demo.mp4"
    fake = _FakeStations()
    fake.analyse_result = AnalyseVideoResult(
        status="ok",
        analysis=_ok_analysis(),
        dropped={"apparatus": 1, "materials": 0, "actions": 0,
                 "quantities": 0},
        sampled_frames=3,
    )
    window.stations_service = fake
    window.author_panel.muse_analysis_button.click()
    assert len(fake.calls) == 1
    assert fake.calls[0][0] == "analyse_video"
    assert fake.calls[0][1] == tmp_path / "demo.mp4"


def test_muse_analysis_ok_stores_record_and_shows_counts(app, tmp_path):
    window = _window(tmp_path)
    _seed_demo(window)
    window._last_import_path = tmp_path / "demo.mp4"
    fake = _FakeStations()
    fake.analyse_result = AnalyseVideoResult(
        status="ok",
        analysis=_ok_analysis(),
        dropped={"apparatus": 1, "materials": 0, "actions": 0,
                 "quantities": 0},
        sampled_frames=3,
    )
    window.stations_service = fake
    window.author_panel.muse_analysis_button.click()
    record = window.current_project.get_record("demonstration", "current")
    analysis = record["muse_analysis"]
    assert len(analysis["apparatus"]) == 2
    assert len(analysis["materials"]) == 1
    assert analysis["provenance"] == "CLAUDE-ASSISTED ANALYSIS"
    status = window.author_panel.import_status_label.text()
    assert "2 APPARATUS" in status
    assert "1 MATERIALS" in status
    assert "1 ACTIONS" in status
    assert "OVERALL CONFIDENCE 82%" in status
    assert "1 DROPPED AS UNUSABLE" in status


def test_muse_analysis_not_set_up_sends_nothing(app, tmp_path):
    window = _window(tmp_path)
    _seed_demo(window)
    window._last_import_path = tmp_path / "demo.mp4"
    fake = _FakeStations(configured=False)
    window.stations_service = fake
    window.author_panel.muse_analysis_button.click()
    assert fake.calls == []
    assert window.author_panel.import_status_label.text() == (
        "MUSE VIDEO READING: NOT SET UP — THE LOCAL RESULT STANDS"
    )
    record = window.current_project.get_record("demonstration", "current")
    assert "muse_analysis" not in record


def test_muse_analysis_without_demonstration_sends_nothing(app, tmp_path):
    window = _window(tmp_path)
    fake = _FakeStations()
    window.stations_service = fake
    window.author_panel.muse_analysis_button.click()
    assert fake.calls == []
    assert "NO DEMONSTRATION IMPORTED" in (
        window.author_panel.import_status_label.text()
    )


def test_muse_analysis_without_project_sends_nothing(app, tmp_path):
    window = MainWindow(projects_dir=tmp_path / "projects")
    fake = _FakeStations()
    window.stations_service = fake
    window.author_panel.muse_analysis_button.click()
    assert fake.calls == []
    assert "OPEN A PROJECT" in window.author_panel.import_status_label.text()


# -------------------------------------------------------- design station


def _ok_design(dimensions=None) -> PlatformDesign:
    return PlatformDesign(
        modules=("upright_left", "upright_right", "top_beam", "carriage"),
        end_effector="mass_hanger",
        dimensions_mm=dimensions or {"span_mm": 700.0, "height_mm": 1200.0},
        script_steps=(
            ScriptStep(title="Release the bob", action="release"),
        ),
        notes=("Configured from the video analysis",),
    )


def test_generate_design_button_exists_and_is_wired(app, tmp_path):
    window = _window(tmp_path)
    _seed_demo(window, with_analysis=True)
    fake = _FakeStations()
    fake.design_result = DesignResult(
        status="ok", design=_ok_design(), dropped={}
    )
    window.stations_service = fake
    window.design_panel.muse_design_button.click()
    assert len(fake.calls) == 1
    assert fake.calls[0][0] == "design"
    assert fake.calls[0][2] == window.current_template_name
    assert window.current_params().span_mm == 700.0
    assert window.current_params().height_mm == 1200.0


def test_generate_design_ok_stores_config_and_refreshes(app, tmp_path):
    window = _window(tmp_path)
    _seed_demo(window, with_analysis=True)
    fake = _FakeStations()
    fake.design_result = DesignResult(
        status="ok", design=_ok_design(), dropped={}
    )
    window.stations_service = fake
    window.design_panel.muse_design_button.click()
    record = window.current_project.get_record("muse_design", "current")
    assert record["modules"] == [
        "upright_left", "upright_right", "top_beam", "carriage",
    ]
    assert record["end_effector"] == "mass_hanger"
    assert record["script_steps"][0]["title"] == "Release the bob"
    assert record["notes"] == ["Configured from the video analysis"]
    assert "SPAN" in window.design_panel.readout.toPlainText()
    assert "700" in window.design_panel.readout.toPlainText()
    status = window.design_panel.status_label.text()
    assert "SHOWING MUSE DESIGN" in status
    assert "4 MODULES" in status


def test_generate_design_ignores_unknown_dimensions(app, tmp_path):
    window = _window(tmp_path)
    _seed_demo(window, with_analysis=True)
    fake = _FakeStations()
    fake.design_result = DesignResult(
        status="ok",
        design=_ok_design(
            {
                "span_mm": 700.0,
                "wing_span_mm": 999.0,
                "mystery_mm": 5.0,
            }
        ),
        dropped={},
    )
    window.stations_service = fake
    window.design_panel.muse_design_button.click()
    assert window.current_params().span_mm == 700.0
    status = window.design_panel.status_label.text()
    assert "wing_span_mm" in status
    assert "mystery_mm" in status
    record = window.current_project.get_record("muse_design", "current")
    assert record["ignored_dimensions"] == ["mystery_mm", "wing_span_mm"]
    assert record["applied_dimensions"] == ["span_mm"]


def test_generate_design_keeps_old_design_on_validation_failure(
    app, tmp_path
):
    window = _window(tmp_path)
    _seed_demo(window, with_analysis=True)
    fake = _FakeStations()
    fake.design_result = DesignResult(
        status="ok",
        design=_ok_design({"span_mm": 10.0}),  # span must exceed 2 x 40
        dropped={},
    )
    window.stations_service = fake
    window.design_panel.muse_design_button.click()
    assert window.current_params().span_mm == 600.0
    assert window.current_project.get_record("muse_design", "current") is None
    status = window.design_panel.status_label.text()
    assert "DO NOT FIT TOGETHER" in status
    assert "CURRENT DESIGN STANDS" in status


def test_generate_design_without_analysis_sends_nothing(app, tmp_path):
    window = _window(tmp_path)
    _seed_demo(window, with_analysis=False)
    fake = _FakeStations()
    window.stations_service = fake
    window.design_panel.muse_design_button.click()
    assert fake.calls == []
    assert window.design_panel.status_label.text() == (
        "STATUS: ASK MUSE TO READ THE VIDEO FIRST — NO VIDEO ANALYSIS "
        "FOR THIS PROJECT YET"
    )


def test_generate_design_not_set_up_sends_nothing(app, tmp_path):
    window = _window(tmp_path)
    _seed_demo(window, with_analysis=True)
    fake = _FakeStations(configured=False)
    window.stations_service = fake
    window.design_panel.muse_design_button.click()
    assert fake.calls == []
    assert "NOT SET UP" in window.design_panel.status_label.text()
    assert window.current_params().span_mm == 600.0


# ------------------------------------------------------- simulate station


def _vary_params(window, changed_name, changed_value):
    params = design_parameters_from_gantry(
        window.current_params(), window.current_template_data
    )
    revised = {
        name: dict(spec)
        for name, spec in params.items()
    }
    revised[changed_name] = dict(revised[changed_name])
    revised[changed_name]["value"] = changed_value
    return revised


def test_vary_controls_exist_and_are_bounded(app, tmp_path):
    window = _window(tmp_path)
    panel = window.simulate_panel
    assert panel.vary_combo.count() >= 1
    names = [
        panel.vary_combo.itemData(i)
        for i in range(panel.vary_combo.count())
    ]
    assert "span_mm" in names
    assert "suspension_length_mm" in names
    index = panel.vary_combo.findData("span_mm")
    panel.vary_combo.setCurrentIndex(index)
    # Span must exceed twice the section (80 mm): the entry is
    # bounded by the parameter's own range.
    assert panel.vary_spin.minimum() == 80.0
    assert panel.vary_spin.value() == 600.0
    assert "RANGE" in panel.vary_note_label.text()


def test_vary_ok_applies_revises_and_reverifies(app, tmp_path):
    window = _window(tmp_path)
    panel = window.simulate_panel
    fake = _FakeStations()
    revised = _vary_params(window, "span_mm", 700.0)
    fake.vary_result = VaryResult(
        status="ok",
        outcome=VaryOutcome(
            revised_plan={"parameters": revised},
            applied_changes=(
                AppliedChange(
                    parameter="span_mm", from_value=600.0,
                    to_value=700.0, unit="mm",
                ),
            ),
            rejected_changes=(
                RejectedChange(
                    parameter="height_mm", requested=5000,
                    reason="OUTSIDE THE RANGE",
                    minimum=1000.0, maximum=None, unit="mm",
                ),
            ),
            expected_results="The period grows slightly.",
            watch_points=("Watch the uprights for flex.",),
        ),
    )
    window.stations_service = fake
    panel.vary_combo.setCurrentIndex(panel.vary_combo.findData("span_mm"))
    panel.vary_spin.setValue(700.0)
    panel.vary_button.click()
    assert len(fake.calls) == 1
    assert fake.calls[0][0] == "vary"
    assert fake.calls[0][2] == {"span_mm": 700.0}
    assert window.current_params().span_mm == 700.0
    assert window.last_verification is not None
    text = panel.results.toPlainText()
    assert "APPLIED: span_mm 600 → 700 mm" in text
    assert "EXPECTED: The period grows slightly." in text
    assert "WATCH: Watch the uprights for flex." in text
    # Rejected changes are shown, never silently dropped.
    assert "REJECTED: height_mm" in text
    assert "ASKED 5000" in text
    assert "OUTSIDE THE RANGE" in text


def test_vary_not_set_up_sends_nothing(app, tmp_path):
    window = _window(tmp_path)
    fake = _FakeStations(configured=False)
    window.stations_service = fake
    window.simulate_panel.vary_button.click()
    assert fake.calls == []
    assert "MUSE STATIONS — VARY: NOT SET UP" in (
        window.simulate_panel.results.toPlainText()
    )
    assert window.current_params().span_mm == 600.0


def test_vary_without_project_sends_nothing(app, tmp_path):
    window = MainWindow(projects_dir=tmp_path / "projects")
    fake = _FakeStations()
    window.stations_service = fake
    window.simulate_panel.vary_button.click()
    assert fake.calls == []


# ------------------------------------------------------- playback station


def test_robot_qa_button_exists_and_is_wired(app, tmp_path):
    window = _window(tmp_path)
    _load_lesson(window)
    fake = _FakeStations()
    fake.explain_result = ExplainResult(
        status="ok", answer="The bob swings because gravity pulls it back."
    )
    window.stations_service = fake
    panel = window.playback_panel
    panel.robot_question_edit.setText("Why does the bob swing?")
    panel.robot_ask_button.click()
    assert len(fake.calls) == 1
    assert fake.calls[0][0] == "explain"
    assert fake.calls[0][1] == "Why does the bob swing?"
    context = fake.calls[0][2]
    assert context["practical"] == window.current_template_name
    assert context["steps"] == [
        "Set up the stand", "Time twenty swings",
    ]
    answer = panel.robot_answer_label.text()
    assert answer.startswith(EXPLAIN_LABEL)
    assert "gravity pulls it back" in answer


def test_robot_qa_empty_question_sends_nothing(app, tmp_path):
    window = _window(tmp_path)
    _load_lesson(window)
    fake = _FakeStations()
    window.stations_service = fake
    panel = window.playback_panel
    panel.robot_question_edit.setText("   ")
    panel.robot_ask_button.click()
    assert fake.calls == []
    assert panel.robot_answer_label.text() == ""


def test_robot_qa_not_set_up_sends_nothing(app, tmp_path):
    window = _window(tmp_path)
    _load_lesson(window)
    fake = _FakeStations(configured=False)
    window.stations_service = fake
    panel = window.playback_panel
    panel.robot_question_edit.setText("Why does the bob swing?")
    panel.robot_ask_button.click()
    assert fake.calls == []
    assert panel.robot_answer_label.text() == (
        "ROBOT ANSWERS: NOT SET UP — ASK YOUR TEACHER INSTEAD"
    )


def test_robot_qa_without_lesson_sends_nothing(app, tmp_path):
    window = _window(tmp_path)
    fake = _FakeStations()
    window.stations_service = fake
    panel = window.playback_panel
    panel.robot_question_edit.setText("Why does the bob swing?")
    panel.robot_ask_button.click()
    assert fake.calls == []
    assert "BUILD A LESSON" in panel.robot_answer_label.text()
