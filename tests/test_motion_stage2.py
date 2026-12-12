"""Wave 2-C motion / interactivity pass (Stage 2).

Button-wiring sweep over the six panels (Projects, Author, Design,
Simulate, Playback, Deliver) -- every button must reach a real
handler, and enabled/disabled states must be honest (replay off
with no trajectory, APPLY VARIATION off with no parameters, ASK off
with an empty question). Animation-advance assertions for the live
motion on each panel, honouring the MOTION: REDUCED toggle. Layout
non-overlap checks for the Stage 2 additions (Simulate vary group,
Author Muse button, Playback Q&A row).

Dialogs are never opened by these tests: the file dialogs the
import/export/attach paths would show are patched to the
user-cancelled answer before any click that could reach them.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="PySide6 not installed")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton  # noqa: E402

from mimforge.muse_stations import ExplainResult  # noqa: E402
from mimforge.playback import (  # noqa: E402
    LessonGraph,
    LessonPackage,
    LessonReplay,
    LessonStep,
)
from mimforge.ui.main_window import MainWindow, SECTIONS  # noqa: E402
from mimforge.ui.motion import motion_enabled, set_motion_enabled  # noqa: E402
from mimforge.ui.panels import (  # noqa: E402
    FitGraphView,
    GantryElevationView,
    SimulatePanel,
)
from mimforge.ui.playback import ReadingsGraphView, _StepDrawLine  # noqa: E402
from mimforge.verification import VerificationOutcome  # noqa: E402
from mimforge.visuals import MachineTimeline  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _restore_motion():
    yield
    set_motion_enabled(True)


@pytest.fixture(autouse=True)
def _cancel_dialogs(monkeypatch):
    """Every file dialog answers as a cancelled user: the click
    path still runs, no dialog ever opens."""
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName",
        lambda *a, **k: ("", ""),
    )
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName",
        lambda *a, **k: ("", ""),
    )
    monkeypatch.setattr(
        QFileDialog, "getExistingDirectory",
        lambda *a, **k: "",
    )


def _window(tmp_path) -> MainWindow:
    window = MainWindow(projects_dir=tmp_path / "projects")
    panel = window.projects_panel
    panel.template_combo.setCurrentIndex(
        panel.template_combo.findData("pendulum")
    )
    panel.title_edit.setText("Motion Stage 2 Class")
    panel.create_button.click()
    assert window.current_project is not None
    return window


def _load_lesson(window) -> None:
    lesson = LessonPackage(
        title="Pendulum",
        subject="Physics",
        template_id=window.current_template.id,
        steps=[
            LessonStep(
                order=1, title="Set up the stand",
                narration="Set up the stand.",
            ),
            LessonStep(
                order=2, title="Time twenty swings",
                narration="Time twenty swings.",
            ),
        ],
        graph=LessonGraph(
            points=[(0.5, 2.02), (0.6, 2.42), (0.7, 2.82)],
            slope=4.03, intercept=0.0, x_label="length", y_label="period",
        ),
        replay=LessonReplay.from_points(
            [(0.0, 0.0, 0.0), (1.0, 100.0, 50.0), (2.0, 200.0, 0.0)],
            label="demo replay",
            sample_hz=10.0,
            x_label="carriage (mm)",
            y_label="drop (mm)",
        ),
    )
    window.load_lesson(lesson)
    assert window.playback_panel.lesson is not None


def _outcome() -> VerificationOutcome:
    from types import SimpleNamespace

    rows = [
        {"length_m": 0.5, "period_sq_s2": 2.02},
        {"length_m": 0.6, "period_sq_s2": 2.42},
        {"length_m": 0.7, "period_sq_s2": 2.82},
        {"length_m": 0.8, "period_sq_s2": 3.22},
    ]
    return VerificationOutcome(
        template_id="pendulum",
        practical_id="pendulum",
        x_key="length_m",
        y_key="period_sq_s2",
        band_percent=5.0,
        expected_value=9.81,
        teacher_rows=rows,
        sim_rows=rows,
        teacher_fit={"slope": 4.03, "intercept": 0.0,
                     "recovered_value": 9.796},
        sim_fit={"slope": 4.03, "intercept": 0.0,
                 "recovered_value": 9.796},
        report=SimpleNamespace(passed=True, findings=[]),
    )


class _FakeStations:
    """Records explain() calls; returns a canned answer."""

    def __init__(self, configured: bool = True) -> None:
        self.configured = configured
        self.calls: list = []
        self.explain_result = ExplainResult(
            status="ok", answer="Because the length sets the period."
        )

    def explain(self, question, context=None):
        self.calls.append(("explain", question, context))
        return self.explain_result


# ------------------------------------------------------- button wiring

def _buttons(panel) -> list[QPushButton]:
    return panel.findChildren(QPushButton)


def test_every_button_on_each_panel_is_wired(app, tmp_path):
    """Each button on the six panels has at least one receiver on
    its clicked signal -- no button is wired to nothing."""
    window = _window(tmp_path)
    _load_lesson(window)
    panels = {
        "Projects": window.projects_panel,
        "Author": window.author_panel,
        "Design": window.design_panel,
        "Simulate": window.simulate_panel,
        "Playback": window.playback_panel,
        "Deliver": window.deliver_panel,
    }
    counts = {}
    for name, panel in panels.items():
        buttons = _buttons(panel)
        assert buttons, name
        counts[name] = len(buttons)
        for button in buttons:
            # PySide6's receivers() wants the normalised Qt
            # signature ("2" marks a signal, as in SIGNAL()).
            assert button.receivers("2clicked()") > 0, (
                name, button.text(),
            )
    # The sweep's own census (kept honest by the counts below).
    # Simulate and Playback each carry the machine view's four
    # view buttons (FRONT / SIDE / TOP / INTERNALS) as well.
    # Projects carries 11: the nine it always had, plus COPY
    # and DELETE (Fix C, 2026-12-11) -- both wired, both
    # counted, neither removed.
    # Author carries 15: the eleven it always had, plus the
    # four suggested-fit permission buttons (approve / decline
    # per fit, approve all, decline all; 2026-12-12) -- all
    # wired, all counted.
    assert counts == {
        "Projects": 11,
        "Author": 15,
        "Design": 7,
        "Simulate": 8,
        "Playback": 9,
        "Deliver": 4,
    }
    window.close()


def test_clicking_every_enabled_button_is_not_dead(app, tmp_path):
    """Drive every enabled button on the six panels (dialogs
    patched to cancel): none raises, and each click either moves
    the app (section, status, selection) or reports plainly.
    Disabled buttons are skipped -- their state is asserted in
    the honesty tests below, not clicked."""
    window = _window(tmp_path)
    _load_lesson(window)
    # A step selected so the Author voice buttons have a target;
    # the record button then reports "no microphone" plainly
    # instead of the no-step message -- either way it is wired.
    window.author_panel.step_list.setCurrentRow(0)
    panels = [
        window.projects_panel,
        window.author_panel,
        window.design_panel,
        window.simulate_panel,
        window.playback_panel,
        window.deliver_panel,
    ]
    clicked = 0
    for panel in panels:
        for button in _buttons(panel):
            if not button.isEnabled():
                continue
            button.click()
            app.processEvents()
            clicked += 1
            # The click must not have crashed the shell: the
            # window still answers. (BUILD IT leaves the stack on
            # the assembly guest page, which has no section name.)
            try:
                section = window.current_section()
            except IndexError:
                section = "Assembly"
            assert section in SECTIONS + ["Assembly"]
    assert clicked >= 30
    window.close()


def test_replay_button_honest_state(app, tmp_path):
    window = _window(tmp_path)
    panel = window.simulate_panel
    # No trajectory yet: off.
    assert not panel.replay_button.isEnabled()
    panel.set_replay_available(True)
    assert panel.replay_button.isEnabled()
    panel.set_replay_available(False)
    assert not panel.replay_button.isEnabled()
    window.close()


def test_vary_button_disabled_with_no_parameters(app, tmp_path):
    """APPLY VARIATION is off when the design has no varyable
    parameters, and on again as soon as one exists."""
    window = _window(tmp_path)
    panel = window.simulate_panel
    assert panel.vary_combo.count() >= 1
    assert panel.vary_button.isEnabled()
    # Empty the parameter set the way a failed derivation would.
    panel._vary_parameters = {}
    panel.vary_combo.blockSignals(True)
    panel.vary_combo.clear()
    panel.vary_combo.blockSignals(False)
    panel._on_vary_parameter_changed()
    assert panel.vary_combo.count() == 0
    assert not panel.vary_button.isEnabled()
    assert panel.vary_note_label.text() == ""
    # Restoring the parameters re-enables it.
    panel.refresh_vary_parameters()
    assert panel.vary_combo.count() >= 1
    assert panel.vary_button.isEnabled()
    window.close()


def test_ask_button_disabled_with_empty_question(app, tmp_path):
    """ASK is off with an empty question, on with one typed, and
    off again when the question is cleared. An empty question
    sends nothing even if the slot is invoked directly."""
    window = _window(tmp_path)
    _load_lesson(window)
    panel = window.playback_panel
    assert panel.robot_question_edit.text() == ""
    assert not panel.robot_ask_button.isEnabled()
    panel.robot_question_edit.setText("   ")
    app.processEvents()
    assert not panel.robot_ask_button.isEnabled()
    panel.robot_question_edit.setText("Why does the period change?")
    app.processEvents()
    assert panel.robot_ask_button.isEnabled()
    panel.robot_question_edit.clear()
    app.processEvents()
    assert not panel.robot_ask_button.isEnabled()
    window.close()


def test_ask_button_wired_to_the_robot(app, tmp_path):
    window = _window(tmp_path)
    _load_lesson(window)
    fake = _FakeStations()
    window.stations_service = fake
    panel = window.playback_panel
    panel.robot_question_edit.setText("Why does the period change?")
    app.processEvents()
    assert panel.robot_ask_button.isEnabled()
    panel.robot_ask_button.click()
    assert len(fake.calls) == 1
    assert fake.calls[0][0] == "explain"
    assert fake.calls[0][1] == "Why does the period change?"
    assert "Because the length sets the period." in (
        panel.robot_answer_label.text()
    )
    window.close()


def test_episode_verdict_buttons_honest_state(app, tmp_path):
    window = _window(tmp_path)
    panel = window.projects_panel
    # No episodes: both verdict buttons off.
    assert not panel.approve_button.isEnabled()
    assert not panel.needs_work_button.isEnabled()
    panel.show_episodes([(1, "EPISODE 1 — DEMONSTRATION IMPORTED")])
    panel.episode_list.setCurrentRow(0)
    app.processEvents()
    assert panel.approve_button.isEnabled()
    assert panel.needs_work_button.isEnabled()
    window.close()


def test_machine_view_buttons_switch_views(app, tmp_path):
    """The machine view's own buttons (inside Simulate and
    Playback) switch the view and stay in sync."""
    window = _window(tmp_path)
    for view_widget in (
        window.simulate_panel.machine_view,
        window.playback_panel.machine_view,
    ):
        for key in ("front", "side", "top", "internals"):
            view_widget.view_buttons[key].click()
            assert view_widget.current_view == key
            assert view_widget.view_buttons[key].isChecked()
    window.close()


def test_design_view_buttons_switch_views(app, tmp_path):
    window = _window(tmp_path)
    panel = window.design_panel
    for key in ("elevation", "wiring", "panel"):
        panel.view_buttons[key].click()
        assert panel.current_view == key
        assert panel.view_buttons[key].isChecked()
    window.close()


# ------------------------------------------------------------ animations

def test_elevation_swing_advances(app):
    view = GantryElevationView()
    view.resize(640, 260)
    from mimforge.design import GantryParameters

    view.set_params(GantryParameters())
    view.show()
    app.processEvents()
    assert view._timer.isActive()
    phase_before = view._phase
    view._advance()
    view._advance()
    assert view._phase != phase_before
    assert view._phase == pytest.approx((phase_before + 0.02) % 1.0)
    # The mass has moved along its arc.
    from mimforge.ui.panels import swing_mass_position

    before = swing_mass_position(320.0, 40.0, 200.0, phase_before)
    after = swing_mass_position(320.0, 40.0, 200.0, view._phase)
    assert before != after
    view.close()


def test_elevation_swing_rests_displaced_with_motion_reduced(app):
    """Reduced motion: the swing never advances, but the mass
    still sits visibly displaced on its arc -- never blank, never
    hanging at rest on a vertical line."""
    set_motion_enabled(False)
    view = GantryElevationView()
    view.resize(640, 260)
    from mimforge.design import GantryParameters

    view.set_params(GantryParameters())
    view.show()
    app.processEvents()
    assert view._phase == pytest.approx(0.125)
    view._advance()
    assert view._phase == pytest.approx(0.125)
    from mimforge.ui.panels import swing_mass_position

    x, _y = swing_mass_position(320.0, 40.0, 200.0, view._phase)
    assert x != pytest.approx(320.0)  # displaced from the vertical
    assert not view.grab().isNull()
    view.close()


def test_simulate_outcome_animation_counts_up(app, tmp_path):
    """The outcome sweep: graph progress and counted-up numbers
    advance tick by tick and land on the final values."""
    set_motion_enabled(True)
    window = _window(tmp_path)
    panel = window.simulate_panel
    # The sweep only starts on a visible panel: show the whole
    # window and navigate to Simulate (a bare panel.show() on a
    # child of a hidden window leaves isVisible() false).
    window.resize(1280, 900)
    window.show()
    app.processEvents()
    from mimforge.ui.main_window import BootIntro

    boot = window.findChild(BootIntro)
    if boot is not None:
        boot.finish()
        app.processEvents()
    window.nav.setCurrentRow(SECTIONS.index("Simulate"))
    app.processEvents()
    panel.show_outcome(_outcome())
    assert panel._anim_timer.isActive()
    assert panel.graph.progress == pytest.approx(0.0)
    for _ in range(11):
        panel._anim_tick()
    assert 0.0 < panel.graph.progress < 1.0
    for _ in range(11):
        panel._anim_tick()
    assert not panel._anim_timer.isActive()
    assert panel.graph.progress == pytest.approx(1.0)
    text = panel.results.toPlainText()
    assert "SLOPE ........ 4.030" in text
    assert "RECOVERED CONSTANT ... 9.796" in text
    assert "WITHIN TOLERANCE" in text
    window.close()


def test_simulate_outcome_final_at_once_with_motion_reduced(app, tmp_path):
    """Reduced motion: the same outcome renders complete at once
    -- no sweep, no blank, no half-counted numbers."""
    set_motion_enabled(False)
    window = _window(tmp_path)
    panel = window.simulate_panel
    panel.show_outcome(_outcome())
    assert not panel._anim_timer.isActive()
    assert panel.graph.progress == pytest.approx(1.0)
    text = panel.results.toPlainText()
    assert "SLOPE ........ 4.030" in text
    assert "RECOVERED CONSTANT ... 9.796" in text
    window.close()


def test_simulate_trajectory_replay_sweep_advances(app, tmp_path):
    panel = SimulatePanel(host=None)
    panel.show()
    app.processEvents()
    from mimforge.playback import LessonReplay

    replay = LessonReplay.from_points(
        [(0.0, 0.0, 0.0), (1.0, 100.0, 50.0), (2.0, 200.0, 0.0)],
        label="demo", sample_hz=10.0,
        x_label="carriage (mm)", y_label="drop (mm)",
    )

    class _Result:
        points = [(0.0, 0.0, 0.0), (1.0, 100.0, 50.0), (2.0, 200.0, 0.0)]
        timing_note = "RECORDED AT 1.0× SPEED"
        feasible_percent = 100.0
        clamped_points = 0
        total_points = 3
        deviation_mean_mm = 0.0
        deviation_max_mm = 0.0
        peak_speed_mm_s = 10.0
        cap_mm_s = 250.0

    set_motion_enabled(True)
    panel.show_trajectory(_Result(), replay)
    assert panel._traj_timer.isActive()
    assert panel.trajectory_view.progress == pytest.approx(0.0)
    for _ in range(20):
        panel._traj_tick()
    assert 0.0 < panel.trajectory_view.progress < 1.0
    for _ in range(20):
        panel._traj_tick()
    assert not panel._traj_timer.isActive()
    assert panel.trajectory_view.progress == pytest.approx(1.0)
    panel.close()


def test_step_draw_line_advances_and_completes(app):
    line = _StepDrawLine()
    line.show()
    app.processEvents()
    set_motion_enabled(True)
    line.animate()
    assert line.draw_active
    assert line.draw_progress == pytest.approx(0.0)
    for _ in range(3):
        line._advance()
    assert 0.0 < line.draw_progress < 1.0
    for _ in range(4):
        line._advance()
    assert line.draw_progress == pytest.approx(1.0)
    assert not line.draw_active
    line.close()


def test_step_draw_line_complete_at_once_with_motion_reduced(app):
    set_motion_enabled(False)
    line = _StepDrawLine()
    line.animate()
    assert line.draw_progress == pytest.approx(1.0)
    assert not line.draw_active
    line.close()


def test_readings_graph_sweep_advances(app):
    set_motion_enabled(True)
    view = ReadingsGraphView()
    view.resize(400, 220)
    view.show()
    app.processEvents()
    view.set_graph(LessonGraph(
        points=[(0.0, 0.0), (1.0, 1.0), (2.0, 2.1)],
        slope=1.0, intercept=0.0, x_label="x", y_label="y",
    ))
    assert view.sweep_active
    assert view.sweep_progress == pytest.approx(0.0)
    for _ in range(6):
        view._advance_sweep()
    assert 0.0 < view.sweep_progress < 1.0
    for _ in range(7):
        view._advance_sweep()
    assert view.sweep_progress == pytest.approx(1.0)
    assert not view.sweep_active
    view.close()


def test_readings_graph_complete_at_once_with_motion_reduced(app):
    set_motion_enabled(False)
    view = ReadingsGraphView()
    view.set_graph(LessonGraph(
        points=[(0.0, 0.0), (1.0, 1.0), (2.0, 2.1)],
        slope=1.0, intercept=0.0, x_label="x", y_label="y",
    ))
    assert view.sweep_progress == pytest.approx(1.0)
    assert not view.sweep_active
    view.close()


def test_section_fade_runs_and_lands(app, tmp_path):
    """Section switch with motion on: the 220 ms fade runs and
    the stack lands at full opacity."""
    set_motion_enabled(True)
    window = MainWindow(projects_dir=tmp_path / "projects")
    window.resize(1280, 900)
    window.show()
    app.processEvents()
    from mimforge.ui.main_window import BootIntro

    boot = window.findChild(BootIntro)
    if boot is not None:
        boot.finish()
        app.processEvents()
    window.nav.setCurrentRow(SECTIONS.index("Simulate"))
    app.processEvents()
    assert window._fade_anim.state() == window._fade_anim.State.Running
    # The 220 ms fade is wall-clock driven; under full-suite load
    # the event loop can starve briefly, so wait for the landing
    # with a deadline instead of a single fixed sleep — the test
    # still fails if the animation never finishes or never lands.
    deadline_ms = 2000
    waited_ms = 0
    while (
        window._fade_anim.state() == window._fade_anim.State.Running
        and waited_ms < deadline_ms
    ):
        QTest.qWait(50)
        waited_ms += 50
    assert window._fade_anim.state() != window._fade_anim.State.Running
    assert window._fade_effect.opacity() == pytest.approx(1.0)
    assert window.current_section() == "Simulate"
    window.close()


def test_section_switch_with_motion_reduced_has_no_fade(app, tmp_path):
    set_motion_enabled(False)
    window = MainWindow(projects_dir=tmp_path / "projects")
    window.resize(1280, 900)
    window.show()
    app.processEvents()
    window.nav.setCurrentRow(SECTIONS.index("Design"))
    app.processEvents()
    assert window._fade_anim.state() != window._fade_anim.State.Running
    assert window.current_section() == "Design"
    window.close()


def test_machine_view_play_advances_time(app, tmp_path):
    window = _window(tmp_path)
    view = window.simulate_panel.machine_view
    view.set_timeline(MachineTimeline.rest(view._params))
    assert not view.is_playing
    view.play()
    assert view.is_playing
    start = view.current_time
    view.advance_time(0.5)
    assert view.current_time == pytest.approx(start + 0.5)
    view.seek_fraction(0.5)
    duration = view.timeline.duration_s
    assert view.current_time == pytest.approx(
        view.timeline.start_s + 0.5 * duration
    )
    view.pause()
    assert not view.is_playing
    window.close()


def test_scan_line_advances_with_motion_on(app, tmp_path):
    set_motion_enabled(True)
    window = MainWindow(projects_dir=tmp_path / "projects")
    canvas = window.canvas
    before = canvas._scan_phase
    canvas._advance_scan()
    assert canvas._scan_phase != before
    set_motion_enabled(False)
    frozen = canvas._scan_phase
    canvas._advance_scan()
    assert canvas._scan_phase == frozen
    window.close()


# ---------------------------------------------------------------- layout

def _no_button_overlap(panel) -> list[str]:
    """Visible buttons on one panel whose rectangles intersect
    another visible button's rectangle."""
    bad = []
    buttons = [
        b for b in _buttons(panel)
        if b.isVisibleTo(panel)
    ]
    for i, first in enumerate(buttons):
        rect = first.rect().translated(
            first.mapTo(panel, first.rect().topLeft())
        )
        for second in buttons[i + 1:]:
            other = second.rect().translated(
                second.mapTo(panel, second.rect().topLeft())
            )
            if rect.intersects(other):
                bad.append(f"{first.text()!r} overlaps {second.text()!r}")
    return bad


def test_stage2_additions_do_not_overlap(app, tmp_path):
    """The Stage 2 additions sit in their own rows: the Simulate
    vary group, the Author Muse button, and the Playback Q&A row
    do not overlap or crush their neighbours."""
    window = _window(tmp_path)
    _load_lesson(window)
    window.resize(1280, 900)
    window.show()
    app.processEvents()
    try:
        # Simulate: navigate there first so the panel is laid out
        # with real geometry, then check the vary row and the
        # machine view / graph below it.
        window.nav.setCurrentRow(SECTIONS.index("Simulate"))
        app.processEvents()
        sim = window.simulate_panel
        assert sim.vary_combo.width() > 100
        assert sim.vary_spin.width() > 40
        assert sim.vary_button.width() > 40
        combo_y = sim.vary_combo.mapTo(window, sim.vary_combo.rect().topLeft()).y()
        spin_y = sim.vary_spin.mapTo(window, sim.vary_spin.rect().topLeft()).y()
        assert combo_y == spin_y
        machine_top = sim.machine_view.mapTo(window, sim.machine_view.rect().topLeft()).y()
        vary_bottom = sim.vary_note_label.mapTo(window, sim.vary_note_label.rect().bottomLeft()).y()
        assert machine_top > vary_bottom
        assert sim.machine_view.height() > 100
        assert sim.graph.height() >= 170
        assert sim.trajectory_view.height() >= 100
        assert _no_button_overlap(sim) == []
        # Author: the Muse row sits below the (hidden) assisted
        # row and above the step list, with real height.
        window.nav.setCurrentRow(SECTIONS.index("Author"))
        app.processEvents()
        author = window.author_panel
        assert author.muse_analysis_button.height() > 20
        muse_top = author.muse_analysis_button.mapTo(window, author.muse_analysis_button.rect().topLeft()).y()
        import_bottom = author.import_button.mapTo(window, author.import_button.rect().bottomLeft()).y()
        assert muse_top > import_bottom
        steps_top = author.step_list.mapTo(window, author.step_list.rect().topLeft()).y()
        muse_bottom = author.muse_analysis_button.mapTo(window, author.muse_analysis_button.rect().bottomLeft()).y()
        assert steps_top > muse_bottom
        assert _no_button_overlap(author) == []
        # Playback: the Q&A row sits below the lesson scroll area
        # and above the status strip.
        window.nav.setCurrentRow(SECTIONS.index("Playback"))
        app.processEvents()
        play = window.playback_panel
        ask_top = play.robot_question_edit.mapTo(window, play.robot_question_edit.rect().topLeft()).y()
        scroll_bottom = play._scroll.mapTo(window, play._scroll.rect().bottomLeft()).y()
        assert ask_top > scroll_bottom
        answer_bottom = play.robot_answer_label.mapTo(window, play.robot_answer_label.rect().bottomLeft()).y()
        progress_top = play.progress_label.mapTo(window, play.progress_label.rect().topLeft()).y()
        assert answer_bottom <= progress_top
        assert _no_button_overlap(play) == []
        # The remaining panels, each navigated to in turn.
        for section, panel in (
            ("Projects", window.projects_panel),
            ("Design", window.design_panel),
            ("Deliver", window.deliver_panel),
        ):
            window.nav.setCurrentRow(SECTIONS.index(section))
            app.processEvents()
            assert _no_button_overlap(panel) == []
    finally:
        window.close()


def test_simulate_machine_view_fills_its_frame(app, tmp_path):
    """The Simulate machine render fills the view (scaled
    contents), as Playback's already does -- no small stamp in a
    large black frame."""
    window = _window(tmp_path)
    assert window.simulate_panel.machine_view.image_label.hasScaledContents()
    assert window.playback_panel.machine_view.image_label.hasScaledContents()
    window.close()


def test_readings_graph_legend_and_readout_do_not_collide(app):
    """Regression (Stage 2 screenshot audit): at the inspector's
    narrow width the SLOPE/INTERCEPT readout collided with the
    MEASURED/FIT legend on the graph's top line. The readout now
    lives on the bottom line: the top strip left of the legend
    must be bare background, with the legend still present on
    the right and the readout present at the bottom-left."""
    set_motion_enabled(False)
    view = ReadingsGraphView()
    view.resize(230, 150)
    view.set_graph(LessonGraph(
        points=[(0.0, 0.0), (1.0, 1.0), (2.0, 2.1), (3.0, 2.9)],
        slope=4.03, intercept=0.008, x_label="L_m", y_label="T2_s2",
    ))
    view.show()
    app.processEvents()
    image = view.grab().toImage()
    background = "#101216"
    for x in range(0, 46):
        for y in range(4, 16):
            assert image.pixelColor(x, y).name().lower() == background, (x, y)
    assert any(
        image.pixelColor(x, y).name().lower() != background
        for x in range(48, 230)
        for y in range(4, 16)
    )
    assert any(
        image.pixelColor(x, y).name().lower() != background
        for x in range(34, 120)
        for y in range(130, 148)
    )
    view.close()


def test_author_status_reports_built_lesson(app, tmp_path):
    """After a successful build the Author panel says LESSON
    BUILT, not the last in-progress RENDERING VOICE line."""
    window = _window(tmp_path)
    author = window.author_panel
    for row in range(author.step_list.count()):
        author.step_list.setCurrentRow(row)
        author.approve_button.click()
    window.simulate_panel.run_button.click()
    app.processEvents()
    author.build_lesson_button.click()
    app.processEvents()
    assert window.playback_panel.lesson is not None
    assert author.status_label.text().startswith("STATUS: LESSON BUILT")
    window.close()


def test_simulate_machine_view_not_crushed_at_window_minimum(
    app, tmp_path
):
    """Regression (Stage 2 screenshot audit): at the window's
    minimum size the Simulate machine view was squeezed to 82 px
    against a 324 px hint, its pages clipping below their own
    minimum. The panel now scrolls, so the machine keeps its
    full height at any window size."""
    window = _window(tmp_path)
    window.resize(1100, 700)
    window.show()
    app.processEvents()
    window.nav.setCurrentRow(SECTIONS.index("Simulate"))
    app.processEvents()
    sim = window.simulate_panel
    assert sim.machine_view.height() >= 300
    assert sim.graph.height() >= 170
    assert sim.trajectory_view.height() >= 100
    assert sim._scroll.verticalScrollBar().isVisible()
    window.close()


def test_panels_render_nonblank_at_window_size(app, tmp_path):
    """Every section grabs to a non-null pixmap with real painted
    content -- a panel that renders blank in the real window is
    a defect, whatever the code says."""
    window = _window(tmp_path)
    _load_lesson(window)
    window.simulate_panel.run_button.click()
    app.processEvents()
    window.resize(1280, 900)
    window.show()
    app.processEvents()
    from mimforge.ui.main_window import BootIntro

    boot = window.findChild(BootIntro)
    if boot is not None:
        boot.finish()
        app.processEvents()
    try:
        for index, name in enumerate(SECTIONS):
            window.nav.setCurrentRow(index)
            app.processEvents()
            QTest.qWait(260)
            panel = window.stack.widget(index)
            pixmap = panel.grab()
            assert not pixmap.isNull(), name
            assert pixmap.width() > 400 and pixmap.height() > 300, name
            image = pixmap.toImage()
            colours = {
                image.pixelColor(x, y).name().lower()
                for x in range(0, image.width(), 11)
                for y in range(0, image.height(), 11)
            }
            # More than bare background: text, accent or panel
            # fills are actually painted.
            assert len(colours) > 3, (name, colours)
    finally:
        window.close()
