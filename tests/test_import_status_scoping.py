"""Walk finding (2026-11-29): the Author import-status label was
stale across project switches -- it kept the last import's text
("NO SPEECH COULD BE READ ... TRACKED 92% ...") when the user
opened another project, so it read as evidence about a project it
had nothing to do with. The label is now scoped to the open
project: on every project switch it is re-derived from that
project's own stored episode set (latest episode's own summary, or
a plain "none yet" line), so it can never describe another
project's import.

Stubs, and only these: the OS file dialog (it cannot open
offscreen) and the transcription engine for the success path (the
real engine keeps its Phase 2 tests; here a prepared transcript
proves the wiring). The tracker, the episode store and the project
switch are all real.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="PySide6 not installed")

from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

from mimforge.narration import Transcript, TranscriptSegment  # noqa: E402
from mimforge.projects import open_project as store_open  # noqa: E402
from mimforge.ui.main_window import MainWindow  # noqa: E402

VIDEOS = (
    Path(__file__).resolve().parents[1]
    / "experiments"
    / "pendulum_proof"
    / "output"
    / "videos"
)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _window(tmp_path, **kwargs) -> MainWindow:
    return MainWindow(projects_dir=tmp_path / "projects", **kwargs)


def _create_via_clicks(window: MainWindow, title: str = "Pendulum Class"):
    panel = window.projects_panel
    panel.template_combo.setCurrentIndex(
        panel.template_combo.findData("pendulum")
    )
    panel.title_edit.setText(title)
    panel.create_button.click()
    assert window.current_project is not None
    return window.current_project


def _open_dialog(monkeypatch, target: Path) -> None:
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        staticmethod(lambda *a, **k: (str(target), "")),
    )


class _StubTranscriber:
    """Prepared transcript: the wiring, not the speech model, is
    under test here (the real engine keeps its Phase 2 tests)."""

    def transcribe(self, audio_path):
        return Transcript(
            segments=[
                TranscriptSegment(
                    0.0,
                    4.0,
                    "Set up the stand, clamp the thread and measure "
                    "the length from the pivot to the centre.",
                ),
                TranscriptSegment(
                    4.0,
                    8.0,
                    "Displace it through a small angle and release "
                    "without a push, then time twenty oscillations.",
                ),
            ],
            language="en",
            engine="stub",
            model="stub",
        )


def _clip_with_audio(tmp_path) -> Path:
    """The reference clip with an audio track muxed in (silent
    tone): the import's success path needs a video whose audio can
    be extracted -- the reference clips are silent by design."""
    target = tmp_path / "demo_with_audio.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-i", str(VIDEOS / "demo_L090cm.mp4"),
            "-f", "lavfi", "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-shortest", "-c:v", "copy", "-c:a", "aac",
            str(target),
        ],
        check=True,
        timeout=120,
    )
    return target


def _import_episode(window, tmp_path, monkeypatch):
    """One successful demonstration import; returns the clip path."""
    window.transcriber = _StubTranscriber()
    clip = _clip_with_audio(tmp_path)
    _open_dialog(monkeypatch, clip)
    window.author_panel.import_button.click()
    assert "DEMONSTRATION IMPORTED" in (
        window.author_panel.import_status_label.text()
    )
    return clip


def _import_label(window) -> str:
    return window.author_panel.import_status_label.text()


# ------------------------------------------------------------ the scoping


def test_new_project_shows_no_demonstration_yet(app, tmp_path):
    """A project with no import says so plainly instead of
    inheriting whatever the label showed before it existed."""
    window = _window(tmp_path)
    _create_via_clicks(window)
    assert _import_label(window) == (
        "NO DEMONSTRATION IMPORTED FOR THIS PROJECT YET"
    )


def test_import_status_follows_the_open_project(
    app, tmp_path, monkeypatch
):
    """The walk finding, reproduced: import in project A, open
    project B (no import), open A again. The label must describe
    the project that is open -- A's episode summary in A, the
    "none yet" line in B -- never A's text in B."""
    window = _window(tmp_path)
    project_a = _create_via_clicks(window, "Pendulum A")
    clip = _import_episode(window, tmp_path, monkeypatch)
    status_a = _import_label(window)
    assert "DEMONSTRATION IMPORTED" in status_a
    assert "EPISODE 1" in status_a
    # The live import line reports the tracking note and the
    # episode number, not the clip name -- the name appears in
    # the re-derived per-project summary below.
    assert "TRACKING:" in status_a

    project_b = _create_via_clicks(window, "Pendulum B")
    assert _import_label(window) == (
        "NO DEMONSTRATION IMPORTED FOR THIS PROJECT YET"
    )

    assert window.open_project(project_a.project_id) is not None
    status_back = _import_label(window)
    assert "DEMONSTRATION IMPORTED" in status_back
    assert "EPISODE 1" in status_back
    assert "TRACKED" in status_back
    assert clip.name in status_back

    assert window.open_project(project_b.project_id) is not None
    assert _import_label(window) == (
        "NO DEMONSTRATION IMPORTED FOR THIS PROJECT YET"
    )


def test_failed_import_text_does_not_survive_a_switch(
    app, tmp_path, monkeypatch
):
    """A failed import (silent clip: no speech could be read)
    leaves no episode behind, so its failure text must not
    survive a project switch either -- reopening the project
    shows the "none yet" line, not the stale failure."""
    window = _window(tmp_path)
    project_a = _create_via_clicks(window, "Pendulum A")
    _open_dialog(monkeypatch, VIDEOS / "demo_L090cm.mp4")
    window.author_panel.import_button.click()
    assert "NO SPEECH COULD BE READ" in _import_label(window)

    _create_via_clicks(window, "Pendulum B")
    assert _import_label(window) == (
        "NO DEMONSTRATION IMPORTED FOR THIS PROJECT YET"
    )

    assert window.open_project(project_a.project_id) is not None
    assert _import_label(window) == (
        "NO DEMONSTRATION IMPORTED FOR THIS PROJECT YET"
    )


def test_corrupt_episode_set_leaves_the_label_blank(
    app, tmp_path, monkeypatch
):
    """A set record that cannot be read leaves the import line
    blank on open -- the Projects panel already shows that
    problem row, and the label must not fall back to stale text
    from another project."""
    window = _window(tmp_path)
    project = _create_via_clicks(window)
    _import_episode(window, tmp_path, monkeypatch)
    stored = store_open(window.projects_dir, project.project_id)
    stored.put_record("episodes", "set", {"version": 99, "episodes": []})
    stored.save()
    window.close()

    fresh = _window(tmp_path)
    assert fresh.open_project(project.project_id) is not None
    assert _import_label(fresh) == ""
    lines = [
        fresh.projects_panel.episode_list.item(row).text()
        for row in range(fresh.projects_panel.episode_list.count())
    ]
    assert lines and "COULD NOT BE READ" in lines[0]


def test_legacy_demonstration_adopts_as_episode_one(
    app, tmp_path, monkeypatch
):
    """A pre-episode project (demonstration record, no set record)
    adopts its recording as episode 1, and the label shows that
    adoption -- the project's own import, not another's."""
    window = _window(tmp_path)
    project = _create_via_clicks(window)
    clip = _import_episode(window, tmp_path, monkeypatch)
    stored = store_open(window.projects_dir, project.project_id)
    assert stored.get_record("demonstration", "current") is not None
    stored.delete_record("episodes", "set")
    stored.save()
    window.close()

    fresh = _window(tmp_path)
    assert fresh.open_project(project.project_id) is not None
    status = _import_label(fresh)
    assert "DEMONSTRATION IMPORTED" in status
    assert "EPISODE 1" in status
    assert clip.name in status
    assert "TRACKED" in status
