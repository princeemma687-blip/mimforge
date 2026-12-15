"""Pre-ship audit fixes: gcc-less export, Muse naming in generated
documents, QNX 8.0 APS wording, rating dimensions + unrated state,
pricing-stage honesty, and analyse no-fail hardening."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mimforge_v2.backend.builder import STAGES, Builder
from mimforge_v2.backend.frames import VIDEO_OPEN_MSG, VideoError
from mimforge_v2.backend.models import Project
from mimforge_v2.backend.qnxgen import generate_qnx_package, host_compile_check
from mimforge_v2.backend.stations import StationError
from mimforge_v2.backend.store import Store
from test_builder_mock import ANALYSIS, FakeStations


def _built_project(tmp_path, stations=None):
    store = Store(root=tmp_path / "projects")
    builder = Builder(stations or FakeStations(7.8), store)
    p = Project(title="Dishwashing", video_path="x.mp4")
    builder._apply_analysis(p, ANALYSIS, 58.0)
    for s in p.steps:
        s.status = "approved"
    builder.build(p)
    return builder, store, p


def test_export_completes_without_gcc(tmp_path, monkeypatch):
    builder, store, p = _built_project(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "no-compilers-here"))
    out = tmp_path / "exports"
    exports = builder.export(p, out)  # must not raise
    assert exports["blueprint"] and Path(exports["blueprint"]).is_file()
    assert exports["qnx_package"] and Path(exports["qnx_package"]).is_dir()
    check = exports["qnx_host_check"]
    assert check["ok"] is False and check["stage"] == "unavailable"
    assert "host compiler not found" in check["note"]
    # Registered on the saved project (Library lists it from exports).
    reloaded = store.load(p.id)
    assert reloaded.exports["qnx_package"] == exports["qnx_package"]


def test_host_compile_check_missing_gcc(tmp_path, monkeypatch):
    _, _, p = _built_project(tmp_path)
    pkg = generate_qnx_package(p.robot, tmp_path / "pkg")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    result = host_compile_check(pkg["dir"])
    assert result["stage"] == "unavailable" and result["ok"] is False


def test_generated_documents_never_name_claude(tmp_path):
    _, _, p = _built_project(tmp_path)
    html = p.blueprint_html
    assert "Muse" not in html.lower()
    assert "Mimforge design station" in html
    assert "station-designed spec" in html
    pkg = generate_qnx_package(p.robot, tmp_path / "pkg")
    spec_md = (Path(pkg["dir"]) / "ROBOT_SPEC.md").read_text()
    header = Path(pkg["header"]).read_text()
    assert "Muse" not in spec_md.lower()
    assert "Muse" not in header.lower()
    assert "Mimforge design station" in spec_md


def test_blueprint_qnx_wording_matches_qnx8(tmp_path):
    _, _, p = _built_project(tmp_path)
    html = p.blueprint_html
    assert "APS partitions guarantee" not in html
    assert "QNX 8.0 removed APS" in html
    assert "SCHED_SPORADIC" in html
    assert "APS-capable targets" in html


class DimensionStations(FakeStations):
    def rate_blueprint(self, *a, **kw):
        self.calls.append("rate")
        return {"overall": 7.8, "gaps": [{"detail": "minor gap"}],
                "correction_targets": [],
                "dimensions": {"step fidelity": 9,
                               "cause and effect": {"score": 8, "note": "clear effects"}},
                "dimension_notes": {"step fidelity": "faithful to the video"}}


def test_rating_dimensions_persisted_and_rendered(tmp_path):
    builder, store, p = _built_project(tmp_path, DimensionStations())
    assert p.rating == 7.8
    assert p.rating_dimensions["step fidelity"] == {
        "score": 9.0, "note": "faithful to the video"}
    assert p.rating_dimensions["cause and effect"]["score"] == 8.0
    reloaded = store.load(p.id)
    assert reloaded.rating_dimensions["step fidelity"]["score"] == 9.0
    assert "step fidelity: 9.0 / 10" in p.blueprint_html
    assert "faithful to the video" in p.blueprint_html


class RatingDownStations(FakeStations):
    def rate_blueprint(self, *a, **kw):
        self.calls.append("rate")
        raise StationError("/ai/rate-blueprint", 0, "network error: down")


def test_rating_failure_is_unrated_not_zero(tmp_path):
    stations = RatingDownStations()
    builder, store, p = _built_project(tmp_path, stations)
    assert p.robot is not None            # design kept
    assert p.rating is None               # never 0.0 masquerading
    assert p.rating_dimensions == {}
    assert "correct" not in stations.calls  # no correction on empty feedback
    assert "Rating unavailable" in p.blueprint_html
    assert "0.0 / 10" not in p.blueprint_html
    assert store.load(p.id).rating is None


def test_pricing_stage_is_honest():
    assert STAGES[2] == "Estimating Material Prices"


class AnalyseDownStations(FakeStations):
    def analyse_video(self, frames, duration_s, hints=""):
        raise StationError("/ai/analyse-video", 0, "network error: down")


def test_analyse_station_failure_leaves_honest_answer(tmp_path, monkeypatch):
    # A real (tiny) video so sampling succeeds and the station is reached.
    import cv2
    import numpy as np
    video = tmp_path / "task.mp4"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"mp4v"), 5, (64, 48))
    for _ in range(10):
        writer.write(np.zeros((48, 64, 3), dtype=np.uint8))
    writer.release()

    store = Store(root=tmp_path / "projects")
    builder = Builder(AnalyseDownStations(), store)
    p = Project(title="Offline task", video_path=str(video))
    store.save(p)
    with pytest.raises(StationError):
        builder.analyse(p)
    assert p.steps == []
    assert p.cannot_identify == (
        "Mimforge couldn't reach its analysis station — check your "
        "internet connection and press Analyze again. Your video "
        "and projects are safe on this device.")
    assert store.load(p.id).cannot_identify == p.cannot_identify


def test_analyse_bad_video_leaves_honest_answer(tmp_path):
    store = Store(root=tmp_path / "projects")
    builder = Builder(FakeStations(), store)
    p = Project(title="Bad video", video_path=str(tmp_path / "missing.mp4"))
    store.save(p)
    with pytest.raises(VideoError):
        builder.analyse(p)
    assert p.cannot_identify == VIDEO_OPEN_MSG
    assert p.steps == []
    assert store.load(p.id).cannot_identify == VIDEO_OPEN_MSG


def test_build_station_failure_keeps_approved_steps(tmp_path):
    class DesignDown(FakeStations):
        def design(self, analysis, practical_family=""):
            raise StationError("/ai/design", 400, "bad request")

    store = Store(root=tmp_path / "projects")
    builder = Builder(DesignDown(), store)
    p = Project(title="t", video_path="x.mp4")
    builder._apply_analysis(p, ANALYSIS, 58.0)
    for s in p.steps:
        s.status = "approved"
    store.save(p)
    with pytest.raises(StationError):
        builder.build(p)
    reloaded = store.load(p.id)
    assert len(reloaded.approved_steps()) == len(p.steps)
    assert reloaded.robot is None
