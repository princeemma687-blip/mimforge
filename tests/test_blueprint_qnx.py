import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mimforge_v2.backend.blueprint import build_blueprint_html, estimate_costs, spec_dimensions
from mimforge_v2.backend.models import Project, Step, parse_robot_spec
from mimforge_v2.backend.qnxgen import generate_qnx_package, host_compile_check
from mimforge_v2.backend.specbuilder import build_spec_from_steps


def _project():
    steps = [Step(title="Scrub bowl with sponge", cause_effect="dirt lifts", status="approved"),
             Step(title="Rinse plate under tap", cause_effect="soap washes away", status="approved"),
             Step(title="Dry plate", fitted=True, fit_decision="approved", status="approved")]
    spec = parse_robot_spec(build_spec_from_steps("Dishwashing", steps, ["sink", "tap", "sponge", "plate"]), source="app-derived")
    p = Project(title="Dishwashing Robot Test", task_name="Dishwashing")
    p.steps = steps; p.robot = spec; p.rating = 7.4
    p.video_sha256 = "abc123"
    return p


def test_blueprint_contains_real_content():
    html = build_blueprint_html(_project(), run_id="t1", generated_at="now")
    assert "Scrub bowl with sponge" in html
    assert "fitted — teacher-approved" in html
    assert "SIDE VIEW" in html and "TOP VIEW" in html
    assert "QNX" in html and "100 ms" in html
    assert "Estimates only" in html
    assert "robot.move" in html
    assert "4.004" in html  # honest QEMU timing note


def test_dimensions_from_spec():
    p = _project()
    d = spec_dimensions(p.robot)
    assert d["reach_mm"] == round(sum(p.robot.link_lengths_mm))
    assert d["height_mm"] > d["reach_mm"]


def test_cost_tiers_ordered():
    c = estimate_costs(_project().robot)
    assert c["tiers"]["Basic"] < c["tiers"]["Standard"] < c["tiers"]["Premium"]
    assert c["material_ngn"] > 0


def test_qnx_package_host_compiles(tmp_path):
    pkg = generate_qnx_package(_project().robot, tmp_path / "qnx")
    check = host_compile_check(pkg["dir"])
    assert check["ok"], check["output"]
    header = Path(pkg["header"]).read_text()
    assert "ROBOT_KEYFRAMES" in header and "Scrub_bowl_with_sponge" in header
    mk = (Path(pkg["dir"]) / "Makefile.qnx").read_text()
    assert "robot_task.c" in mk


def test_retarget_respects_tight_joint_limits(tmp_path):
    from mimforge_v2.backend.specbuilder import retarget_motions
    raw = {
        "name": "TightBot",
        "station": {"objects": [{"name": "sink", "kind": "sink", "position_mm": [-150, 0, 50], "size_mm": [420, 160, 320]}]},
        "arm": {"base_position_mm": [0, 0, -180], "link_lengths_mm": [200, 180, 120],
                "joint_limits_deg": {"base_yaw": [-180, 180], "shoulder": [-10, 80], "elbow": [-120, 0], "wrist": [-90, 90]}},
        "motions": [{"step_title": "Scrub bowl", "duration_s": 5, "keyframes": [
            {"t": 0, "base_yaw": 0, "shoulder": 110, "elbow": -30, "wrist": 0, "gripper": 1, "note": "reach sink"},
            {"t": 1, "base_yaw": 0, "shoulder": 115, "elbow": -20, "wrist": 0, "gripper": 1, "note": "scrub sink"}]}],
    }
    spec = parse_robot_spec(raw, source="muse")
    retarget_motions(spec)
    pkg = generate_qnx_package(spec, tmp_path / "qnx2")
    check = host_compile_check(pkg["dir"])
    assert check["ok"], check["output"]
