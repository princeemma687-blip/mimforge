import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mimforge_v2.backend.models import Project, Step, parse_robot_spec
from mimforge_v2.backend.specbuilder import build_spec_from_steps


def _steps():
    return [Step(title="Scrub bowl with sponge", cause_effect="dirt lifts", status="approved"),
            Step(title="Rinse plate under tap", cause_effect="soap washes away", status="approved")]


def test_specbuilder_is_task_shaped():
    spec = parse_robot_spec(build_spec_from_steps("Dishwashing", _steps(), ["sink", "tap", "sponge", "plate"]), source="app-derived")
    assert spec is not None
    kinds = {o["kind"] for o in spec.objects}
    assert {"sink", "tap", "sponge"} <= kinds
    assert spec.effector_type == "sponge_gripper"
    assert len(spec.motions) == 2


def test_effector_reaches_objects():
    spec = parse_robot_spec(build_spec_from_steps("Dishwashing", _steps(), ["sink", "tap", "sponge", "plate"]), source="app-derived")
    for m in spec.motions:
        pose = m.keyframes[1].pose()
        x, y, z = spec.effector_position(pose)
        assert y > 0, f"effector below bench: {y}"
        assert y < 600


def test_pose_interpolation_monotonic_time():
    spec = parse_robot_spec(build_spec_from_steps("Dishwashing", _steps(), ["sink"]), source="app-derived")
    pose, idx, local = spec.pose_at(spec.total_duration_s * 0.5)
    assert idx in (0, 1)
    assert set(pose) == {"base_yaw", "shoulder", "elbow", "wrist", "gripper"}


def test_parse_rejects_garbage():
    assert parse_robot_spec(None) is None
    assert parse_robot_spec({"motions": []}) is None
    assert parse_robot_spec({"station": {"objects": [{"name": "x"}]}, "motions": []}) is None


def test_parse_clamps_angles():
    spec = parse_robot_spec({
        "station": {"objects": [{"name": "sink", "kind": "sink"}]},
        "motions": [{"step_title": "s", "duration_s": 5, "keyframes": [{"t": 0, "shoulder": 999, "gripper": 5}]}]})
    kf = spec.motions[0].keyframes[0]
    assert kf.shoulder <= 150 and kf.gripper == 1.0


def test_fitted_step_inclusion_rules():
    s = Step(title="x", fitted=True)
    assert not s.included
    s.fit_decision = "approved"; s.status = "approved"
    assert s.included
    assert "teacher-approved" in s.label
    s.fit_decision = "declined"
    assert not s.included


def test_project_roundtrip():
    p = Project(title="t")
    p.steps = _steps()
    p.robot = parse_robot_spec(build_spec_from_steps("Dishwashing", _steps(), ["sink"]), source="app-derived")
    p2 = Project.from_json(p.to_json())
    assert p2.robot.name == p.robot.name
    assert len(p2.steps) == 2
    assert p2.robot.motions[0].keyframes[0].shoulder == p.robot.motions[0].keyframes[0].shoulder
