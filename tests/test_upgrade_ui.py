"""Wave 2 UI upgrades: filled buttons, both-line graphs, dual
(per-track) coverage reporting, photo import, the assisted-analysis
offer, and the upload-to-robot flow.

Stubs only at documented seams: the transcription engine, the
performer tracker function, the photo segmenter, and the assisted
service (a service with no client -- the honest NOT SET UP case).
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="PySide6 not installed")

from PySide6.QtWidgets import QApplication  # noqa: E402

from mimforge.assisted_analysis import AssistedService  # noqa: E402
from mimforge.narration import Transcript, TranscriptSegment  # noqa: E402
from mimforge.perception import PerformerFrame, PerformerTrack, TrackResult  # noqa: E402
from mimforge.playback import LessonGraph  # noqa: E402
from mimforge.ui.main_window import MainWindow, SECTIONS  # noqa: E402
from mimforge.ui.panels import FitGraphView  # noqa: E402
from mimforge.ui.playback import ReadingsGraphView  # noqa: E402

VIDEOS = (
    Path(__file__).resolve().parents[1]
    / "experiments" / "pendulum_proof" / "output" / "videos"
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
    panel.title_edit.setText("Upgrade Class")
    panel.create_button.click()
    assert window.current_project is not None
    return window


class _StubTranscriber:
    def transcribe(self, audio_path):
        return Transcript(
            segments=[
                TranscriptSegment(
                    0.0, 4.0,
                    "Set up the stand, clamp the thread and measure "
                    "the length from the pivot to the centre.",
                ),
                TranscriptSegment(
                    4.0, 8.0,
                    "Displace it through a small angle and release "
                    "without a push, then time twenty oscillations.",
                ),
            ],
            language="en", engine="stub", model="stub",
        )


def _clip_with_audio(tmp_path) -> Path:
    import subprocess

    target = tmp_path / "upgrade_demo.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-i", str(VIDEOS / "demo_L090cm.mp4"),
            "-f", "lavfi", "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-shortest", "-c:v", "copy", "-c:a", "aac",
            str(target),
        ],
        check=True, timeout=120,
    )
    return target


def _performer_dict(coverage=0.76):
    frames = []
    present = int(round(coverage * 100))
    for i in range(100):
        frames.append({
            "i": i, "t": i / 25.0, "present": i < present,
            "cx": 0.5, "cy": 0.5, "w": 0.2, "h": 0.6, "facing": 0,
        })
    return {
        "source": "sam", "fps": 25.0, "frames": frames,
        "coverage": coverage,
        "spans": [{"start_i": 0, "end_i": 99, "status": "tracked",
                   "reason": ""}],
    }


def _fake_performer(path, stride=1):
    track = PerformerTrack(source="sam", fps=25.0, frames=[
        PerformerFrame(i=i, t=i / 25.0, present=i < 76,
                       cx=0.5, cy=0.5, w=0.2, h=0.6)
        for i in range(100)
    ])
    return track


# ------------------------------------------------------------- buttons

def test_stylesheet_gives_buttons_a_fill_and_a_primary_rule(app, tmp_path):
    window = _window(tmp_path)
    sheet = window.styleSheet()
    assert "QPushButton {" in sheet
    assert "background:" in sheet.split("QPushButton {", 1)[1].split("}", 1)[0]
    assert "QPushButton#primary" in sheet
    assert "#00E5FF" in sheet
    assert window.author_panel.import_button.objectName() == "primary"
    assert window.author_panel.photo_button.objectName() == "primary"
    assert window.simulate_panel.run_button.objectName() == "primary"
    assert window.playback_panel.play_button.objectName() == "primary"
    assert window.deliver_panel.blueprint_button.objectName() == "primary"


# ------------------------------------------------------------- graphs

def test_both_graph_views_render_with_both_line_colours(app):
    fit = FitGraphView()
    fit.resize(400, 220)
    fit.set_data([(0.0, 0.0), (1.0, 1.0), (2.0, 2.1), (3.0, 2.9)], 1.0, 0.0)
    fit.show()
    app.processEvents()
    pix = fit.grab()
    assert not pix.isNull() and pix.width() > 0
    image = pix.toImage()
    colours = {image.pixelColor(x, y).name().lower()
               for x in range(0, image.width(), 7)
               for y in range(0, image.height(), 7)}
    assert fit.data_color.lower() in colours or "#00e5ff" in colours
    assert fit.fit_color == "#FFC857" and fit.data_color == "#00E5FF"

    readings = ReadingsGraphView()
    readings.resize(400, 220)
    readings.set_graph(LessonGraph(
        points=[(0.0, 0.0), (1.0, 1.0), (2.0, 2.1), (3.0, 2.9)],
        slope=1.0, intercept=0.0, x_label="x", y_label="y",
    ))
    readings.show()
    app.processEvents()
    pix2 = readings.grab()
    assert not pix2.isNull() and pix2.width() > 0
    assert readings.data_color == "#00E5FF"
    assert readings.fit_color == "#FFC857"
    assert readings.point_count == 4


# ------------------------------------------------------- dual reporting

def test_import_status_shows_per_track_figures_distinctly(app, tmp_path):
    window = _window(tmp_path)
    record = {
        "kind": "video",
        "source_name": "demo.mp4",
        "track": {
            "coverage": 0.92, "coverage_measured": 0.92,
            "times_s": [0.0, 1.0], "xs_px": [1.0, 2.0],
            "ys_px": [1.0, 2.0],
        },
        "performer_track": _performer_dict(0.76),
    }
    window.current_project.put_record("demonstration", "current", record)
    window.current_project.save()
    window._refresh_import_status()
    text = window.author_panel.import_status_label.text()
    assert "TRACKED 92%" in text
    assert "PERFORMER: FOLLOWED IN 76% OF THE RECORDING" in text
    window.refresh_demonstration_set()
    rows = [
        window.projects_panel.episode_list.item(r).text()
        for r in range(window.projects_panel.episode_list.count())
    ]
    assert any("PERFORMER: FOLLOWED IN 76%" in row for row in rows)


def test_no_performer_track_says_so_plainly(app, tmp_path):
    window = _window(tmp_path)
    # The tracker never ran for this record (no attempt recorded):
    # the line must say exactly that, never claim a separation was
    # attempted and failed.
    line = window._performer_line({"kind": "video", "track": {}})
    assert line == (
        "PERFORMER: NOT TRACKED — THE PERSON TRACKER "
        "DID NOT RUN FOR THIS IMPORT"
    )
    # Only a record whose import actually ran the person tracker
    # may report a failed separation.
    attempted = window._performer_line(
        {"kind": "video", "track": {}, "performer_attempted": True}
    )
    assert attempted == "PERFORMER: COULD NOT BE SEPARATED FROM THE SCENE"


def test_lesson_does_not_survive_a_project_switch(app, tmp_path):
    from mimforge.playback import LessonPackage, LessonStep

    window = _window(tmp_path)
    window.load_lesson(LessonPackage(
        title="First Project Lesson", subject="Physics",
        template_id="x",
        steps=[LessonStep(order=1, title="Only Step", narration="n")],
    ))
    assert window.playback_panel.lesson is not None
    panel = window.projects_panel
    panel.template_combo.setCurrentIndex(
        panel.template_combo.findData("pendulum")
    )
    panel.title_edit.setText("Second Project")
    panel.create_button.click()
    assert window.current_project.title == "Second Project"
    assert window.playback_panel.lesson is None
    assert window.playback_panel.step_title.text() == "NO LESSON LOADED"
    assert "NO LESSON LOADED" in window.playback_panel.status.text()


# ------------------------------------------------------------- photo

class _FakeSegmenter:
    """segment_probes seam of SamSegmenter: one solid mask."""

    def segment_probes(self, image, probes):
        masks = []
        for _ in probes:
            mask = np.zeros(image.shape[:2], dtype=np.uint8)
            h, w = image.shape[:2]
            mask[h // 4: 3 * h // 4, w // 4: 3 * w // 4] = 1
            masks.append(mask)
        return masks


def test_photo_import_stores_photo_record_and_replay_stays_off(app, tmp_path):
    import cv2

    window = _window(tmp_path)
    photo = tmp_path / "still.png"
    image = np.full((120, 160, 3), 40, dtype=np.uint8)
    assert cv2.imwrite(str(photo), image)
    draft = window.import_photo(photo, segmenter=_FakeSegmenter())
    assert draft is not None
    record = window.current_project.get_record("demonstration", "current")
    assert record["kind"] == "photo"
    assert record["motion"] is None
    assert record["regions"]
    status = window.author_panel.import_status_label.text()
    assert "REGIONS FOUND" in status
    assert "POSITION ONLY, NO MOVEMENT" in status
    assert not window.simulate_panel.replay_button.isEnabled()
    result, reason = window._retarget_current_demonstration()
    assert result is None and "PHOTO" in reason


# ------------------------------------------------------------- assisted

def _seed_low_coverage_record(window):
    record = {
        "kind": "video",
        "track": {"coverage": 0.92, "coverage_measured": 0.92,
                  "times_s": [0.0], "xs_px": [1.0], "ys_px": [1.0]},
        "performer_track": _performer_dict(0.76),
    }
    window.current_project.put_record("demonstration", "current", record)
    window.current_project.save()
    return record


def test_assisted_button_only_when_predicate_fires(app, tmp_path):
    window = _window(tmp_path)
    _seed_low_coverage_record(window)
    window._refresh_assisted_offer()
    assert not window.author_panel.assisted_button.isHidden()
    healthy = {
        "kind": "video",
        "track": {"coverage": 1.0, "coverage_measured": 1.0},
        "performer_track": _performer_dict(1.0),
    }
    window.current_project.put_record("demonstration", "current", healthy)
    window.current_project.save()
    window._refresh_assisted_offer()
    assert window.author_panel.assisted_button.isHidden()


def test_assisted_click_unconfigured_says_not_set_up(app, tmp_path):
    window = _window(tmp_path)
    _seed_low_coverage_record(window)
    window.assisted_service = AssistedService(
        tmp_path / "assisted-state.json", client=None
    )
    window._refresh_assisted_offer()
    assert not window.author_panel.assisted_button.isHidden()
    window.author_panel.assisted_button.click()
    assert window.author_panel.import_status_label.text() == (
        "ASSISTED ANALYSIS: NOT SET UP — THE LOCAL RESULT STANDS"
    )


def test_replay_refusal_stays_on_author_and_shows_reason(app, tmp_path):
    window = _window(tmp_path)
    window.nav.setCurrentRow(SECTIONS.index("Author"))
    assert window.current_section() == "Author"
    window.author_panel.show_import_status("DEMONSTRATION IMPORTED")
    # No demonstration record: the retarget refuses, plainly.
    result = window._present_imported_machine(object())
    assert result is None
    assert window.current_section() == "Author"
    assert "NO RECORDED DEMONSTRATION" in (
        window.author_panel.import_status_label.text()
    )


# --------------------------------------------------- upload -> robot

def test_video_import_lands_on_simulate_with_trajectory(app, tmp_path, monkeypatch):
    window = _window(tmp_path)
    window.transcriber = _StubTranscriber()
    clip = _clip_with_audio(tmp_path)

    def fake_sam(path, point, progress):
        times = np.linspace(0.0, 4.0, 9)
        return TrackResult(
            times=times, xs=np.linspace(100.0, 140.0, 9),
            ys=np.full(9, 60.0), fps=25.0, frames_total=10,
            frames_tracked=9, gaps=[],
        )

    draft = window.import_demonstration(
        clip, tracker="sam", sam_point=(120.0, 60.0),
        sam_tracker_fn=fake_sam, performer_tracker_fn=_fake_performer,
    )
    assert draft is not None
    record = window.current_project.get_record("demonstration", "current")
    assert record["performer_track"]["coverage"] == pytest.approx(0.76)
    assert record["track"] is not None
    assert window.current_section() == "Simulate"
    assert window.last_trajectory is not None
    assert "YOUR MACHINE FROM THIS VIDEO" in (
        window.simulate_panel.status_label.text()
    )


def test_design_views_get_real_space_and_do_not_overlap(app):
    """Regression (2026-12-03 screenshot audit): the Design panel's
    views stack must be allocated real height — the BUILD IT button
    and readout must never paint over the elevation/wiring/panel
    views. With the old QStackedLayout the stack reported a (0, 0)
    size hint, got zero height, and the machine drawing was hidden
    behind the widgets below it."""
    from PySide6.QtWidgets import QApplication

    from mimforge.ui.panels import DesignPanel

    panel = DesignPanel()
    panel.resize(1240, 850)
    panel.show()
    QApplication.processEvents()
    try:
        for key, view, min_h in (
            ("elevation", panel.elevation, 190),
            ("wiring", panel.wiring_view, 300),
            ("panel", panel.panel_view, 240),
        ):
            panel._set_view(key)
            QApplication.processEvents()
            assert panel.views.currentWidget() is view
            assert view.height() >= min_h, (key, view.height())
            view_rect = view.rect().translated(view.mapTo(panel, view.rect().topLeft()))
            button_rect = panel.build_it_button.rect().translated(
                panel.build_it_button.mapTo(panel, panel.build_it_button.rect().topLeft())
            )
            assert not view_rect.intersects(button_rect), key
    finally:
        panel.close()
