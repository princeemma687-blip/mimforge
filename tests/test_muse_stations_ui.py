"""Muse stations wired into the UI: the video-first flow
(create from video -> add the video -> identified or generated
practical), Author build-from-video, Design generation,
Simulate vary-the-conditions, and Playback robot Q&A.

Fake stations only at the documented seam: ``MainWindow.
stations_service`` is replaced with a stub whose methods record
their calls and return canned result objects built from the real
``muse_stations`` dataclasses. NEVER a live call, and no frames
are ever sampled -- the fake analysis returns its canned result
for whatever path it is handed. Import tests use a tiny local
clip so probe / save / stored-media resolution are real.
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
    ProcedureStep,
    Readability,
    RejectedChange,
    ScriptStep,
    TimedAction,
    VaryOutcome,
    VaryResult,
    VideoAnalysis,
    design_parameters_from_gantry,
)
from mimforge.playback import LessonPackage, LessonStep  # noqa: E402
from mimforge.generated_practical import GENERATED_LABEL  # noqa: E402
from mimforge.narration import Transcript, TranscriptSegment  # noqa: E402
from mimforge.ui.main_window import (  # noqa: E402
    FROM_VIDEO_PICKER_LABEL,
    FROM_VIDEO_TEMPLATE_NAME,
    MainWindow,
)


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


def _from_video_window(tmp_path, title="Any Practical Class") -> MainWindow:
    window = MainWindow(projects_dir=tmp_path / "projects")
    panel = window.projects_panel
    panel.template_combo.setCurrentIndex(
        panel.template_combo.findData(FROM_VIDEO_TEMPLATE_NAME)
    )
    panel.title_edit.setText(title)
    panel.create_button.click()
    assert window.current_project is not None
    return window


class _StubTranscriber:
    """Transcription seam: canned narration, or empty speech."""

    def __init__(self, text: str = "") -> None:
        self.text = text

    def transcribe(self, audio_path):
        segments = (
            [TranscriptSegment(0.0, 4.0, self.text)]
            if self.text.strip()
            else []
        )
        return Transcript(
            segments=segments, language="en",
            engine="stub", model="stub",
        )


def _tiny_video(tmp_path, name="practical.mp4"):
    """A tiny real clip with a silent audio track, so probe,
    audio extraction, saving into the project store and
    stored-media resolution all run for real."""
    import subprocess

    import cv2
    import numpy as np

    raw = tmp_path / f"raw-{name}"
    writer = cv2.VideoWriter(
        str(raw), cv2.VideoWriter_fourcc(*"mp4v"), 5.0, (160, 120)
    )
    assert writer.isOpened()
    for index in range(10):
        frame = np.full((120, 160, 3), 40 + index * 10, dtype=np.uint8)
        writer.write(frame)
    writer.release()
    target = tmp_path / name
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y", "-i", str(raw),
            "-f", "lavfi", "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-shortest", "-c:v", "copy", "-c:a", "aac", str(target),
        ],
        check=True, timeout=60,
    )
    return target


def _density_unknown_analysis() -> VideoAnalysis:
    """Specific-heat-capacity apparatus (immersion heater in a
    metal block) and sequence: no library template carries an
    immersion heater, a thermometer, a joulemeter or a metal
    block, and the wording names none of them, so the
    identification score stays below the HIGH bar: treated as
    unknown, so the generated practical is built (labelled)
    instead of a library template being claimed."""
    return VideoAnalysis(
        apparatus=(
            AnalysedApparatus(name="metal block", quantity=1),
            AnalysedApparatus(name="immersion heater", quantity=1),
            AnalysedApparatus(name="thermometer", quantity=1),
            AnalysedApparatus(name="joulemeter", quantity=1),
            AnalysedApparatus(name="insulating jacket", quantity=1),
        ),
        actions=(
            TimedAction(t_seconds=4.0, label="grasp"),
            TimedAction(t_seconds=18.0, label="translate"),
            TimedAction(t_seconds=30.0, label="read"),
            TimedAction(t_seconds=34.0, label="read"),
        ),
        procedure_steps=(
            ProcedureStep(
                title="Set the block in its jacket",
                detail="Place the metal block inside the "
                "insulating jacket and push the immersion "
                "heater and the thermometer into the holes "
                "in the block.",
                action="translate",
            ),
            ProcedureStep(
                title="Record the starting temperature",
                detail="Read the thermometer and record the "
                "starting temperature of the block.",
                action="read",
            ),
            ProcedureStep(
                title="Heat for a timed run",
                detail="Switch the heater on and heat the "
                "block for the timed run.",
                action="read",
            ),
            ProcedureStep(
                title="Record the final temperature",
                detail="Switch the heater off, read the "
                "joulemeter, and read the final temperature "
                "of the block.",
                action="read",
            ),
        ),
        practical_title="Specific heat capacity of a metal block",
        subject="Physics",
        confidence={"apparatus": 0.9, "overall": 0.86},
    )


def _optics_unknown_analysis() -> VideoAnalysis:
    """Focal-length-of-a-lens apparatus with no sequence
    wording: no library template carries a converging lens, a
    lens holder, an illuminated object, a white screen, a tape
    measure or a candle, so the identification score stays
    below HIGH, and a generated practical is built rather
    than the library optics template being claimed. Six
    apparatus items, as the count assertions expect."""
    return VideoAnalysis(
        apparatus=(
            AnalysedApparatus(name="converging lens", quantity=1),
            AnalysedApparatus(name="lens holder", quantity=1),
            AnalysedApparatus(name="illuminated object", quantity=1),
            AnalysedApparatus(name="white screen", quantity=1),
            AnalysedApparatus(name="tape measure", quantity=1),
            AnalysedApparatus(name="candle", quantity=1),
        ),
        procedure_steps=(
            ProcedureStep(
                title="Set the lens on the bench",
                detail="Stand the converging lens in its holder "
                "on the bench between the illuminated object "
                "and the white screen.",
                action="translate",
            ),
            ProcedureStep(
                title="Light the object",
                detail="Light the candle behind the illuminated "
                "object so its shape shows clearly.",
                action="grasp",
            ),
            ProcedureStep(
                title="Find the sharp image",
                detail="Move the white screen back and forth "
                "until a sharp image of the object appears "
                "on it.",
                action="translate",
            ),
            ProcedureStep(
                title="Measure the distances",
                detail="Measure the distance from the object to "
                "the lens and from the lens to the screen "
                "with the tape measure.",
                action="read",
            ),
        ),
        practical_title="Focal length of a converging lens",
        subject="Physics",
        confidence={"apparatus": 0.95, "overall": 0.92},
    )


def _optics_known_analysis() -> VideoAnalysis:
    """The recorded optics evidence shape: apparatus plus the
    procedure summary the station named, which scores optics
    at HIGH against the library."""
    return VideoAnalysis(
        apparatus=tuple(
            AnalysedApparatus(name=name, quantity=1)
            for name in (
                "glass block", "optical pins", "white paper",
                "ruler", "protractor", "pencil",
            )
        ),
        sequence=(
            "place glass block on paper and align pins around "
            "it for sighting, adjust pins and observe alignment, "
            "remove block and pins, then use protractor and "
            "ruler with pencil to draw and measure lines on paper"
        ),
        confidence={"apparatus": 0.95, "overall": 0.9},
    )


def _fake_with_analysis(analysis, design=None) -> _FakeStations:
    fake = _FakeStations()
    fake.analyse_result = AnalyseVideoResult(
        status="ok", analysis=analysis, dropped={}, sampled_frames=3
    )
    fake.design_result = DesignResult(
        status="ok",
        design=design
        or PlatformDesign(
            modules=("upright_left", "upright_right", "top_beam",
                     "carriage"),
            end_effector="clamp",
            dimensions_mm={"span_mm": 700.0},
            script_steps=(
                ScriptStep(title="Work the step", action="translate"),
            ),
        ),
        dropped={},
    )
    return fake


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
    monkeypatch.setenv("MIMFORGE_WORKER_URL", "")  # explicit disable
    window = MainWindow(projects_dir=tmp_path / "projects")
    assert window.stations_service is not None
    assert not window.stations_service.configured
    assert window.fallback_service is not None
    assert window.fallback_service.client is None


# -------------------------------------------------------- author station


def test_muse_analysis_button_exists_and_is_wired(app, tmp_path):
    """The explicit tap analyses, then designs, then builds the
    generated practical for an unknown video."""
    window = _window(tmp_path)
    record = _seed_demo(window)
    record["track"] = None
    window.current_project.put_record("demonstration", "current", record)
    window.current_project.save()
    window._last_import_path = tmp_path / "demo.mp4"
    fake = _fake_with_analysis(_optics_unknown_analysis())
    window.stations_service = fake
    assert window.author_panel.muse_analysis_button.text() == (
        "BUILD FROM THIS VIDEO"
    )
    window.author_panel.muse_analysis_button.click()
    assert [call[0] for call in fake.calls] == [
        "analyse_video", "design",
    ]
    assert fake.calls[0][1] == tmp_path / "demo.mp4"
    assert window.current_template_name.startswith("generated:")
    assert GENERATED_LABEL in (
        window.author_panel.import_status_label.text()
    )


def test_muse_analysis_ok_stores_record_and_shows_counts(app, tmp_path):
    window = _window(tmp_path)
    record = _seed_demo(window)
    record["track"] = None
    window.current_project.put_record("demonstration", "current", record)
    window.current_project.save()
    window._last_import_path = tmp_path / "demo.mp4"
    fake = _fake_with_analysis(_optics_unknown_analysis())
    fake.analyse_result.dropped = {"apparatus": 1}
    window.stations_service = fake
    window.author_panel.muse_analysis_button.click()
    record = window.current_project.get_record("demonstration", "current")
    analysis = record["muse_analysis"]
    assert len(analysis["apparatus"]) == 6
    assert analysis["provenance"] == "ASSISTED ANALYSIS"
    assert record["generated_practical"]["label"] == GENERATED_LABEL
    assert record["muse_design"]["end_effector"] == "clamp"
    template_record = window.current_project.get_record(
        "template", "current"
    )
    assert template_record["generated"] is True
    assert template_record["data"]["generated_practical"]["label"] == (
        GENERATED_LABEL
    )
    status = window.author_panel.import_status_label.text()
    assert "6 APPARATUS" in status
    assert "OVERALL CONFIDENCE 92%" in status
    assert "1 DROPPED AS UNUSABLE" in status
    assert GENERATED_LABEL in status
    assert "TEACHER TO CONFIRM" in status


def test_muse_analysis_not_set_up_sends_nothing(app, tmp_path):
    window = _window(tmp_path)
    _seed_demo(window)
    window._last_import_path = tmp_path / "demo.mp4"
    fake = _FakeStations(configured=False)
    window.stations_service = fake
    window.author_panel.muse_analysis_button.click()
    assert fake.calls == []
    status = window.author_panel.import_status_label.text()
    assert status.startswith("CANNOT TELL WHICH PRACTICAL THIS IS")
    assert "NOT SET UP" in status
    assert "NOTHING WAS BUILT OR CHANGED" in status
    # The library template stands.
    assert window.current_template_name == "pendulum"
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
    assert "SHOWING NEW DESIGN" in status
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
        "STATUS: READ THE VIDEO FIRST — NO VIDEO ANALYSIS "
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
    assert "VARY: NOT SET UP" in (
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


# ------------------------------------------------- video-first flow


def test_picker_neutral_from_video_beside_library_equals(app, tmp_path):
    """Neutral prompt first, FROM VIDEO beside the library
    equals, nothing pre-selected; creating from video claims
    no practical and Author import is the next step."""
    window = MainWindow(projects_dir=tmp_path / "projects")
    panel = window.projects_panel
    assert panel.template_combo.currentIndex() == 0
    assert panel.template_combo.currentData() is None
    assert panel.template_combo.itemText(1) == FROM_VIDEO_PICKER_LABEL
    assert panel.template_combo.itemData(1) == FROM_VIDEO_TEMPLATE_NAME
    library = [
        panel.template_combo.itemData(i)
        for i in range(2, panel.template_combo.count())
    ]
    assert {"density", "optics", "pendulum"} <= set(library)
    assert panel.title_edit.text() == ""
    panel.create_button.click()
    assert window.current_project is None
    assert "CHOOSE A PRACTICAL" in panel.status_label.text()

    panel.template_combo.setCurrentIndex(
        panel.template_combo.findData(FROM_VIDEO_TEMPLATE_NAME)
    )
    assert panel.title_edit.text() == ""
    panel.title_edit.setText("Tuesday Practical")
    panel.create_button.click()
    assert window.current_project is not None
    assert window.current_template_name == FROM_VIDEO_TEMPLATE_NAME
    record = window.current_project.get_record("template", "current")
    assert record["origin"] == "from_video"
    assert record["awaiting_video"] is True
    assert "AWAITING PROJECT VIDEO" in (
        record["data"]["practical"]["title"]
    )
    assert record["data"]["practical"]["apparatus"] == []
    assert "generated_practical" not in record["data"]
    # Draft and panels open without crashing; import is next.
    assert window.author_panel.step_list.count() == 1
    assert "ONLINE ANALYSIS" in window.author_panel.import_button.text()
    status = window.author_panel.import_status_label.text()
    assert "AWAITING PROJECT VIDEO" in status
    assert "ADD THE PROJECT VIDEO IN AUTHOR" in status
    assert "CONSENT" in status
    assert window.current_section() == "Author"
    # No spool is claimed for a practical not yet known.
    labels = [n.label for n in window.current_wiring_diagram().nodes]
    assert "SPOOL DRUM" not in labels


@pytest.mark.parametrize(
    "analysis_factory",
    [_density_unknown_analysis, _optics_unknown_analysis],
    ids=["specific-heat-unknown", "lens-unknown"],
)
def test_from_video_unknown_builds_generated_empty_speech(
    app, tmp_path, analysis_factory
):
    """Adding the video (empty speech) does the needful: local
    cannot-tell, online analysis, design, generated practical
    applied and labelled, draft rebuilt."""
    window = _from_video_window(tmp_path)
    fake = _fake_with_analysis(analysis_factory())
    window.stations_service = fake
    clip = _tiny_video(tmp_path)
    draft = window.import_demonstration(
        clip, transcriber=_StubTranscriber("")
    )
    assert draft is not None
    assert [call[0] for call in fake.calls] == [
        "analyse_video", "design",
    ]
    # Analysis read the copy sealed in the project store.
    analysed_path = fake.calls[0][1]
    assert window.current_project.root in analysed_path.parents
    assert window.current_template_name == (
        f"generated:{window.current_project.project_id}"
    )
    data = window.current_template_data
    assert data["generated_practical"]["label"] == GENERATED_LABEL
    assert window.author_panel.step_list.count() == len(draft.steps)
    assert len(draft.steps) >= 2
    status = window.author_panel.import_status_label.text()
    assert "SPEECH CAME OUT EMPTY" in status
    assert "EVIDENCE ONLY" in status
    assert GENERATED_LABEL in status
    assert "TEACHER TO CONFIRM" in status
    record = window.current_project.get_record(
        "demonstration", "current"
    )
    assert record["stored_media"]
    assert record["muse_analysis"]["apparatus"]
    assert record["generated_practical"]["label"] == GENERATED_LABEL
    template_record = window.current_project.get_record(
        "template", "current"
    )
    assert template_record["origin"] == "from_video"
    # Generated BOM: unpriced apparatus is provisional, no spool.
    bom = dict(window.bom_tables())["prototype"]
    assert bom.is_provisional
    assert "price to confirm" in bom.total_note.lower()
    assert "PROVISIONAL" in window.design_panel.bom_note_label.text()
    labels = [n.label for n in window.current_wiring_diagram().nodes]
    assert "SPOOL DRUM" not in labels


def test_from_video_known_high_applies_library(app, tmp_path):
    """A HIGH identification after analysis applies the library
    practical; no design/generated build, no measurement
    claimed from the video."""
    window = _from_video_window(tmp_path)
    fake = _fake_with_analysis(_optics_known_analysis())
    window.stations_service = fake
    clip = _tiny_video(tmp_path)
    draft = window.import_demonstration(
        clip,
        transcriber=_StubTranscriber(
            "p3 we cover the two images of p1 and p2, place p4 "
            "to cover the images of p3 and p4"
        ),
    )
    assert draft is not None
    assert [call[0] for call in fake.calls] == ["analyse_video"]
    assert window.current_template_name == "optics"
    assert "generated_practical" not in window.current_template_data
    status = window.author_panel.import_status_label.text()
    assert "IDENTIFIED FROM THIS VIDEO" in status
    assert "HIGH CONFIDENCE" in status
    assert "LIBRARY PRACTICAL APPLIED" in status
    assert "NO MEASUREMENT WAS TAKEN FROM THE VIDEO" in status
    record = window.current_project.get_record(
        "demonstration", "current"
    )
    assert record["template_applied"]["kind"] == "library"
    assert record["template_applied"]["band"] == "HIGH"
    # Optics BOM/wiring: apparatus priced, no spool set.
    bom = dict(window.bom_tables())["prototype"]
    assert not bom.is_provisional
    assert any(
        "glass block" in line.name.lower() for line in bom.lines
    )
    labels = [n.label for n in window.current_wiring_diagram().nodes]
    assert "SPOOL DRUM" not in labels


def test_from_video_offline_cannot_tell_preserves_placeholder(
    app, tmp_path
):
    window = _from_video_window(tmp_path)
    fake = _FakeStations()
    fake.analyse_result = AnalyseVideoResult(status="unavailable")
    window.stations_service = fake
    clip = _tiny_video(tmp_path)
    draft = window.import_demonstration(
        clip, transcriber=_StubTranscriber("")
    )
    assert draft is not None
    # "unavailable" uses the full retry budget inside
    # refine_with_worker (Prince, 2026-12-12: every video
    # gets an answer), so the station is asked
    # MAX_WORKER_ATTEMPTS times before the answer is built
    # from recovered evidence.
    assert [call[0] for call in fake.calls] == [
        "analyse_video", "analyse_video", "analyse_video",
    ]
    assert window.current_template_name == FROM_VIDEO_TEMPLATE_NAME
    assert "awaiting_video" in window.current_template_data
    status = window.author_panel.import_status_label.text()
    assert "CANNOT TELL WHICH PRACTICAL THIS IS" in status
    # Offline: the upload path refuses with a plain
    # needs-a-connection status, not a service code word.
    assert "THIS VIDEO NEEDS A CONNECTION TO BE READ" in status
    assert "NO PRACTICAL WAS BUILT FROM IT" in status
    assert "NOTHING WAS BUILT OR CHANGED" in status
    record = window.current_project.get_record(
        "demonstration", "current"
    )
    assert record["stored_media"]
    assert record["muse_analysis_status"] == "unavailable"
    assert "generated_practical" not in record
    # The offline refusal is still an answer: a specific
    # cannot-identify statement naming what is missing.
    assert "CANNOT IDENTIFY" in status
    assert "not identified" in status
    assert record["video_answer"]["status"] == "cannot_identify"
    assert record["video_answer"]["answered"] is True
    assert record["video_answer"]["cannot_identify"]


def test_from_video_unconfigured_cannot_tell_sends_nothing(
    app, tmp_path
):
    window = _from_video_window(tmp_path)
    fake = _FakeStations(configured=False)
    window.stations_service = fake
    clip = _tiny_video(tmp_path)
    window.import_demonstration(clip, transcriber=_StubTranscriber(""))
    assert fake.calls == []
    assert window.current_template_name == FROM_VIDEO_TEMPLATE_NAME
    status = window.author_panel.import_status_label.text()
    assert "CANNOT TELL" in status
    assert "NOT SET UP" in status


def test_from_video_unreadable_plain_refusal(app, tmp_path):
    window = _from_video_window(tmp_path)
    fake = _FakeStations()
    fake.analyse_result = AnalyseVideoResult(
        status="unreadable",
        analysis=VideoAnalysis(
            readability=Readability(
                readable=False,
                reasons=("The frames are too dark to read.",),
            )
        ),
    )
    window.stations_service = fake
    clip = _tiny_video(tmp_path)
    window.import_demonstration(clip, transcriber=_StubTranscriber(""))
    assert window.current_template_name == FROM_VIDEO_TEMPLATE_NAME
    status = window.author_panel.import_status_label.text()
    assert "CANNOT TELL WHICH PRACTICAL THIS IS" in status
    assert "COULD NOT BE READ CLEARLY ENOUGH" in status
    assert "too dark" in status
    assert GENERATED_LABEL not in status
    record = window.current_project.get_record(
        "demonstration", "current"
    )
    assert record["muse_analysis_status"] == "unreadable"
    assert "generated_practical" not in record


def test_from_video_exhausted_station_answers_from_transcript(
    app, tmp_path
):
    """Provider exhausted after the full retry budget: the
    video still gets an answer -- a blueprint built from the
    recovered transcript evidence, with the exhausted station
    named in its not-identified list. Never a bare fail."""
    window = _from_video_window(tmp_path)
    fake = _FakeStations()
    fake.analyse_result = AnalyseVideoResult(status="unavailable")
    window.stations_service = fake
    clip = _tiny_video(tmp_path)
    draft = window.import_demonstration(
        clip,
        transcriber=_StubTranscriber(
            "And place the stopper ensuring no bubbles are "
            "trapped inside. Now remove the stopper and add "
            "10 drops of DO1 reagent followed by 10 drops of "
            "DO2 reagent. Place stopper back again and mix "
            "well. Allow it to stand for 20 minutes. Now "
            "add 10-12 drops of DO3 reagent."
        ),
    )
    assert draft is not None
    assert [call[0] for call in fake.calls].count(
        "analyse_video"
    ) == 3
    assert window.current_template_name.startswith("generated:")
    status = window.author_panel.import_status_label.text()
    assert GENERATED_LABEL in status
    assert "ANSWER BUILT FROM RECOVERED EVIDENCE" in status
    record = window.current_project.get_record(
        "demonstration", "current"
    )
    assert record["video_answer"]["status"] == "blueprint"
    assert record["video_answer"]["answered"] is True
    assert any(
        "online analysis" in item
        for item in record["video_answer"]["cannot_identify"]
    )
    window.close()


def _flame_unknown_analysis() -> VideoAnalysis:
    return VideoAnalysis(
        apparatus=(
            AnalysedApparatus(name="Bunsen burner", quantity=1),
            AnalysedApparatus(
                name="wire loop on cork holder", quantity=1
            ),
            AnalysedApparatus(name="glass beaker", quantity=1),
        ),
        materials=(
            AnalysedMaterial(name="lithium chloride powder"),
            AnalysedMaterial(name="sodium chloride powder"),
        ),
        actions=(TimedAction(t_seconds=4.0, label="grasp"),),
        procedure_steps=(
            ProcedureStep(
                title="Prepare wire in liquid",
                detail=(
                    "Place the wire loop end into the beaker "
                    "of clear liquid."
                ),
                action="translate",
            ),
            ProcedureStep(
                title="Collect sample on wire",
                detail=(
                    "Dip the wire loop into the powder to "
                    "pick up a sample."
                ),
                action="grasp",
                effect="blue sample adheres to wire loop",
            ),
            ProcedureStep(
                title="Heat sample in Bunsen flame",
                detail=(
                    "Hold the wire with the sample in the "
                    "edge of the Bunsen flame."
                ),
                action="heat",
                effect="flame turns crimson-red around sample",
            ),
        ),
        sequence=(
            "Prepare the wire, collect the sample, heat it "
            "in the flame and observe the colour."
        ),
        practical_title="Flame tests",
        subject="Chemistry",
        confidence={"apparatus": 0.9, "overall": 0.86},
    )


class _FakeCorrection:
    """A correction service at the documented seam:
    ``MainWindow.correction_service``."""

    def __init__(self, result):
        self.result = result
        self.calls: list = []

    def review(self, video_path=None, **kwargs):
        self.calls.append((video_path, kwargs))
        return self.result


def _window_with_suggested_fit(tmp_path):
    from mimforge.muse_correction import CorrectionResult
    from mimforge.video_answer import validate_fit_proposals

    window = _from_video_window(tmp_path)
    fake = _fake_with_analysis(_flame_unknown_analysis())
    window.stations_service = fake
    draft = _flame_unknown_analysis().to_dict()
    fits, dropped = validate_fit_proposals(
        [
            {
                "kind": "test",
                "target": "second flame test",
                "item": {
                    "title": "Heat further sample in Bunsen flame",
                    "detail": (
                        "Hold the wire loop in the Bunsen "
                        "flame for the second sample."
                    ),
                    "effect": "flame turns yellow",
                },
                "rationale": (
                    "A second flame test is plausible for "
                    "this task; it was not observed"
                ),
                "confidence": 0.6,
            }
        ],
        draft=draft,
    )
    assert not dropped
    window.correction_service = _FakeCorrection(
        CorrectionResult(
            status="ok",
            corrected_analysis=draft,
            applied=[],
            dropped=[],
            fit_proposals=fits,
        )
    )
    clip = _tiny_video(tmp_path)
    window.import_demonstration(
        clip,
        transcriber=_StubTranscriber(
            "seeing this crimson colour indicates lithium"
        ),
    )
    return window


def test_suggested_fit_waits_for_teacher_approval(app, tmp_path):
    """Permission first: a suggested fit is offered in the
    panel and stays out of the blueprint until the teacher
    approves it; approved, it renders fitted."""
    window = _window_with_suggested_fit(tmp_path)
    assert window.current_template_name.startswith("generated:")
    panel = window.author_panel
    # Local gap fits (hazards for this flame task) are now
    # offered alongside the review's second-flame-test fit;
    # every one waits for teacher approval.
    assert panel.fit_list.count() >= 1
    fit_rows = [
        panel.fit_list.item(i).text()
        for i in range(panel.fit_list.count())
    ]
    assert all(
        "SUGGESTED FIT — APPROVE TO INCLUDE" in text
        for text in fit_rows
    )
    flame_row = next(
        i for i, text in enumerate(fit_rows)
        if "second flame test" in text.lower()
        or "Heat further sample" in text
    )
    record = window.current_project.get_record(
        "demonstration", "current"
    )
    assert record["generated_practical"]["fitted_items"] == []
    assert any(
        "second flame test" in item
        for item in record["generated_practical"][
            "cannot_identify"
        ]
    )

    panel.fit_approve_all_button.click()
    status = panel.import_status_label.text()
    assert "FITTED" in status
    record = window.current_project.get_record(
        "demonstration", "current"
    )
    fitted = record["generated_practical"]["fitted_items"]
    assert len(fitted) == panel.fit_list.count()
    assert all(f["status"] == "approved" for f in fitted)
    assert "FITTED — TEACHER APPROVED" in panel.fit_list.item(
        flame_row
    ).text()
    assert not any(
        "second flame test" in item
        for item in record["generated_practical"][
            "cannot_identify"
        ]
    )
    window.close()


def test_declined_fit_stays_not_identified(app, tmp_path):
    """Declining a suggested fit keeps the gap listed as not
    identified and builds nothing fitted."""
    window = _window_with_suggested_fit(tmp_path)
    panel = window.author_panel
    flame_row = next(
        i for i in range(panel.fit_list.count())
        if "second flame test" in panel.fit_list.item(i).text().lower()
        or "Heat further sample" in panel.fit_list.item(i).text()
    )
    panel.fit_list.setCurrentRow(flame_row)
    panel.fit_decline_button.click()
    record = window.current_project.get_record(
        "demonstration", "current"
    )
    assert record["generated_practical"]["fitted_items"] == []
    assert any(
        "second flame test" in item and "declined" in item
        for item in record["generated_practical"][
            "cannot_identify"
        ]
    )
    assert "stays not identified" in panel.fit_list.item(flame_row).text()
    window.close()


def test_library_import_no_auto_send_then_explicit_build(
    app, tmp_path
):
    """Library import stays local: cannot-tell offers the tap,
    sends nothing; the tap then builds the generated
    practical."""
    window = _window(tmp_path)
    fake = _fake_with_analysis(_density_unknown_analysis())
    window.stations_service = fake
    clip = _tiny_video(tmp_path)
    window.import_demonstration(
        clip,
        transcriber=_StubTranscriber(
            "We do the experiment and take the readings carefully."
        ),
    )
    assert fake.calls == []
    assert window.current_template_name == "pendulum"
    status = window.author_panel.import_status_label.text()
    assert "NOTHING WAS SENT" in status
    assert "BUILD FROM THIS VIDEO" in status
    window.author_panel.muse_analysis_button.click()
    assert [call[0] for call in fake.calls] == [
        "analyse_video", "design",
    ]
    assert window.current_template_name.startswith("generated:")
    assert GENERATED_LABEL in (
        window.author_panel.import_status_label.text()
    )


def test_reopened_project_analyses_stored_media(app, tmp_path):
    """A reopened cannot-tell project analyses the video copy
    sealed in its store, not a session path."""
    window = _from_video_window(tmp_path)
    fake = _FakeStations()
    fake.analyse_result = AnalyseVideoResult(status="unavailable")
    window.stations_service = fake
    clip = _tiny_video(tmp_path)
    window.import_demonstration(clip, transcriber=_StubTranscriber(""))
    project_id = window.current_project.project_id
    stored = window.current_project.get_record(
        "demonstration", "current"
    )["stored_media"]

    reopened = MainWindow(projects_dir=tmp_path / "projects")
    assert reopened._last_import_path is None
    reopened.open_project(project_id)
    assert reopened.current_template_name == FROM_VIDEO_TEMPLATE_NAME
    fake2 = _fake_with_analysis(_optics_unknown_analysis())
    reopened.stations_service = fake2
    reopened.author_panel.muse_analysis_button.click()
    assert fake2.calls[0][0] == "analyse_video"
    assert fake2.calls[0][1] == (
        reopened.current_project.root / stored
    )
    assert reopened.current_template_name.startswith("generated:")
    assert GENERATED_LABEL in (
        reopened.author_panel.import_status_label.text()
    )


def test_sync_payload_carries_generated_and_pull_applies(
    app, tmp_path
):
    """Generated definition/provenance/version travel in sync;
    a pull applies it into an awaiting project and never
    overwrites a different practical. Library sync is
    metadata-only, stated plainly."""
    window = _from_video_window(tmp_path)
    fake = _fake_with_analysis(_optics_unknown_analysis())
    window.stations_service = fake
    clip = _tiny_video(tmp_path)
    window.import_demonstration(clip, transcriber=_StubTranscriber(""))
    payload = window._project_sync_payload()
    assert payload["template_kind"] == "generated"
    assert payload["generated_definition_version"] == 1
    assert payload["generated_provenance"]["label"] == GENERATED_LABEL
    assert payload["template_data"]["generated_practical"]["label"] == (
        GENERATED_LABEL
    )
    assert "DEFINITION INCLUDED" in payload["sync_note"]

    # The same project, still awaiting on another computer:
    # the received definition is applied, not lost.
    other = MainWindow(projects_dir=tmp_path / "other-projects")
    panel = other.projects_panel
    panel.template_combo.setCurrentIndex(
        panel.template_combo.findData(FROM_VIDEO_TEMPLATE_NAME)
    )
    panel.title_edit.setText(window.current_project.title)
    panel.create_button.click()
    # Force the same project id the payload was pushed under by
    # seeding the backend under this project's id.
    from mimforge.sync import MemoryBackend, MetadataSync, SyncConfig

    backend = MemoryBackend()
    backend.push(
        "projects", other.current_project.project_id, payload
    )
    other._metadata_sync = MetadataSync(
        SyncConfig(enabled=True, backend=backend)
    )
    other._sync_on = True
    result = other.pull_sync_metadata()
    assert result.status == "synced"
    assert other.current_template_name.startswith("generated:")
    assert other.current_template_data["generated_practical"][
        "label"
    ] == GENERATED_LABEL
    assert "GENERATED PRACTICAL RECEIVED" in other._last_sync_pull_note

    library = _window(tmp_path / "library-home")
    library_payload = library._project_sync_payload()
    assert library_payload["template_kind"] == "library"
    assert "template_data" not in library_payload
    assert "METADATA ONLY" in library_payload["sync_note"]


def test_density_bom_and_wiring_no_spool(app, tmp_path):
    window = MainWindow(projects_dir=tmp_path / "projects")
    window.create_project("density", "Density Class")
    bom = dict(window.bom_tables())["prototype"]
    assert bom.total_ngn == 121500.0
    assert any(
        "spring balance" in line.name.lower() for line in bom.lines
    )
    labels = [n.label for n in window.current_wiring_diagram().nodes]
    assert "SPOOL DRUM" not in labels
    assert "RELEASE ACTUATOR" not in labels
