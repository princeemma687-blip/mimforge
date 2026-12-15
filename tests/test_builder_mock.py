import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mimforge_v2.backend.builder import Builder
from mimforge_v2.backend.models import Project
from mimforge_v2.backend.store import Store

ANALYSIS = {
    "practical_title": "Washing dishes",
    "sequence": "A person washes dishes with a sponge under a tap.",
    "apparatus": [{"name": "sink"}, {"name": "tap"}, {"name": "sponge"}],
    "confidence": {"overall": 0.9},
    "readability": {"readable": True, "reasons": []},
    "procedure_steps": [
        {"title": "Scrub bowl with sponge", "detail": "scrub", "effect": "dirt lifts", "action": "translate"},
        {"title": "Rinse bowl under tap", "detail": "rinse", "effect": "soap removed", "action": "hold"},
    ],
}

ROBOT = {
    "name": "DishBot", "summary": "Washes dishes at a sink.",
    "station": {"bench_mm": {"w": 900, "d": 520, "h": 40}, "objects": [
        {"name": "sink", "kind": "sink", "position_mm": [-210, 0, -70], "size_mm": [420, 160, 320], "color": "#3d454f"},
        {"name": "tap", "kind": "tap", "position_mm": [-75, 0, -70], "size_mm": [40, 220, 40], "color": "#9fb3c0"}]},
    "arm": {"base_position_mm": [250, 0, 30], "link_lengths_mm": [260, 240, 130],
            "joint_limits_deg": {"base_yaw": [-170, 170], "shoulder": [-10, 120], "elbow": [-140, 140], "wrist": [-120, 120]}},
    "end_effector_spec": {"type": "sponge_gripper", "description": "holds a sponge"},
    "parts": [{"name": "upper arm", "primitive": "box", "size_mm": [55, 260, 55], "attach": "link1", "color": "#8a929a", "material": "aluminium", "mass_g": 480}],
    "motions": [
        {"step_title": "Scrub bowl with sponge", "duration_s": 6, "cause_effect": "dirt lifts",
         "keyframes": [{"t": 0, "base_yaw": -20, "shoulder": 60, "elbow": -60, "wrist": 0, "gripper": 1},
                       {"t": 1, "base_yaw": -5, "shoulder": 55, "elbow": -65, "wrist": 0, "gripper": 1}]},
        {"step_title": "Rinse bowl under tap", "duration_s": 5, "cause_effect": "soap removed",
         "keyframes": [{"t": 0, "base_yaw": 10, "shoulder": 50, "elbow": -55, "wrist": 0, "gripper": 1},
                       {"t": 1, "base_yaw": 15, "shoulder": 48, "elbow": -50, "wrist": 0, "gripper": 0}]}],
    "safety": {"max_tool_speed_mm_s": 150, "workspace_mm": [900, 600, 520], "estop": "stop on heartbeat loss", "limits": ["speed"]},
}


class FakeStations:
    def __init__(self, rating=7.8):
        self.rating = rating
        self.calls = []

    def analyse_video(self, frames, duration_s, hints=""):
        self.calls.append("analyse"); return ANALYSIS

    def design(self, analysis, practical_family=""):
        self.calls.append("design")
        return {"modules": [], "end_effector": "", "dimensions_mm": {},
                "script_steps": [{"title": "Dry the bowl", "action": "hold", "detail": "extra"}],
                "notes": [], "robot": ROBOT}

    def rate_blueprint(self, frames, duration_s, analysis, draft, design=None, rating_round=1, previous_rating=None):
        self.calls.append(f"rate{rating_round}")
        self.last_draft = draft
        return {"overall": self.rating, "gaps": [{"detail": "minor gap"}], "correction_targets": []}

    def review_correct(self, frames, duration_s, draft_analysis, draft_blueprint, rating_feedback=None):
        self.calls.append("correct")
        return {"analysis": ANALYSIS}


def _builder(tmp_path, rating=7.8):
    store = Store(root=tmp_path / "projects")
    return Builder(FakeStations(rating), store), store


def test_full_flow_mocked(tmp_path):
    builder, store = _builder(tmp_path)
    p = Project(title="Dishwashing Robot Test", video_path="x.mp4")
    builder._apply_analysis(p, ANALYSIS, 58.0)
    assert p.task_name == "Washing dishes" and len(p.steps) == 2
    for s in p.steps:
        s.status = "approved"
    fitted = builder.build(p)
    assert p.robot is not None and p.robot.source == "muse"
    assert p.robot.name == "DishBot"
    assert p.rating == 7.8
    assert [f.title for f in fitted] == ["Dry the bowl"]  # design extra -> fitted candidate
    assert "DishBot" in p.blueprint_html
    exports = builder.export(p, tmp_path / "exports")
    assert exports["qnx_host_check"]["ok"]


def test_low_rating_triggers_correction(tmp_path):
    builder, store = _builder(tmp_path, rating=5.0)
    p = Project(title="t", video_path="x.mp4")
    builder._apply_analysis(p, ANALYSIS, 58.0)
    for s in p.steps:
        s.status = "approved"
    builder.build(p)
    assert "correct" in builder.stations.calls
    assert builder.stations.calls.count("design") == 3  # 3 rounds max
    assert p.rating == 5.0  # best kept, honestly below threshold


def test_build_requires_approved_step(tmp_path):
    builder, store = _builder(tmp_path)
    p = Project(title="t", video_path="x.mp4")
    builder._apply_analysis(p, ANALYSIS, 58.0)
    try:
        builder.build(p)
        raise AssertionError("should have raised")
    except ValueError as exc:
        assert "Approve at least one step" in str(exc)


def test_rating_draft_states_evidence_accounting(tmp_path):
    # The rater scores readings/apparatus/hazards dimensions: the
    # draft must state plainly what the video evidences (unseen
    # irrigation proof, 2026-12-15: readings scored 2/10 because the
    # draft never said "no readings are claimed").
    builder, store = _builder(tmp_path)
    p = Project(title="Dishwashing Robot Test", video_path="x.mp4")
    builder._apply_analysis(p, ANALYSIS, 58.0)
    for s in p.steps:
        s.status = "approved"
    builder.build(p)
    draft = builder.stations.last_draft
    assert draft["apparatus_evidence"] == ["sink", "tap", "sponge"]
    assert "no values are claimed" in draft["readings"]
    assert "No hazards were identified" in draft["hazards"]


def test_patch_variant_objects_collapse(tmp_path):
    # channel_patch1/2 are base positions, not separate apparatus.
    import copy
    robot = copy.deepcopy(ROBOT)
    robot["station"]["objects"] = [
        {"name": "hoe_stand", "kind": "generic", "position_mm": [0, 0, -120], "size_mm": [30, 20, 180], "color": "#8a5a2b"},
        {"name": "channel_patch1", "kind": "sink", "position_mm": [0, 0, 70], "size_mm": [400, 30, 60], "color": "#4a7a96"},
        {"name": "channel_patch2", "kind": "sink", "position_mm": [0, 0, 70], "size_mm": [400, 30, 60], "color": "#4a7a96"},
        {"name": "mud_bank", "kind": "tray", "position_mm": [-120, 20, 40], "size_mm": [200, 40, 100], "color": "#6b4a2b"}]
    builder, store = _builder(tmp_path)
    builder.stations.design = lambda analysis, practical_family="": {
        "modules": [], "end_effector": "", "dimensions_mm": {},
        "script_steps": [], "notes": [], "robot": robot}
    p = Project(title="Channel", video_path="x.mp4")
    builder._apply_analysis(p, ANALYSIS, 58.0)
    for s in p.steps:
        s.status = "approved"
    builder.build(p)
    names = [o["name"] for o in p.robot.objects]
    assert names.count("channel") == 1 and "channel_patch1" not in names
    assert "mud_bank" in names and "hoe_stand" in names


def test_cannot_identify_is_honest(tmp_path):
    builder, store = _builder(tmp_path)
    p = Project(title="t", video_path="x.mp4")
    builder._apply_analysis(p, {"readability": {"readable": False, "reasons": ["too dark"]},
                                "procedure_steps": []}, 10.0)
    assert "could not identify" in p.cannot_identify


def test_weak_dimension_triggers_correction_despite_passing_overall(tmp_path):
    # Obbattu unseen proof: overall 6.95 passed, but design_fit 4/10
    # (invented step) shipped uncorrected. A failed dimension must
    # trigger correction rounds too.
    builder, store = _builder(tmp_path, rating=7.0)
    orig_rate = builder.stations.rate_blueprint

    def rate_with_weak_dim(frames, duration_s, analysis, draft, design=None,
                           rating_round=1, previous_rating=None):
        out = orig_rate(frames, duration_s, analysis, draft, design,
                        rating_round, previous_rating)
        out["dimension_scores"] = {"design_fit": 4.0, "step_fidelity": 8.0}
        return out

    builder.stations.rate_blueprint = rate_with_weak_dim
    p = Project(title="t", video_path="x.mp4")
    builder._apply_analysis(p, ANALYSIS, 58.0)
    for s in p.steps:
        s.status = "approved"
    builder.build(p)
    assert "correct" in builder.stations.calls
    assert p.rating == 7.0  # best overall kept
