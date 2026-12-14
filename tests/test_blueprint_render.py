import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mimforge_v2.backend.blueprint import build_blueprint_html
from mimforge_v2.backend.models import Project, Step, parse_robot_spec
from mimforge_v2.backend.render3d import load_render, render_action, save_render
from mimforge_v2.backend.specbuilder import build_spec_from_steps

ASSETS = Path(__file__).resolve().parents[1] / "src" / "mimforge_v2" / "assets"


def _project():
    steps = [Step(title="Scrub bowl with sponge", cause_effect="dirt lifts", status="approved"),
             Step(title="Rinse plate under tap", cause_effect="soap washes away", status="approved")]
    spec = parse_robot_spec(build_spec_from_steps("Dishwashing", steps, ["sink", "tap", "sponge", "plate"]),
                            source="app-derived")
    p = Project(title="Dishwashing Robot Test", task_name="Dishwashing")
    p.steps = steps; p.robot = spec; p.rating = 7.4; p.video_sha256 = "abc123"
    return p


def test_logo_assets_exist_and_valid():
    svg = (ASSETS / "mimforge-logo.svg").read_text(encoding="utf-8")
    assert "mf-grad" in svg and "<path" in svg
    ico = (ASSETS / "mimforge.ico").read_bytes()
    assert ico[:2] == b"\x00\x00" and ico[2:4] == b"\x01\x00"  # ICO header
    from PIL import Image
    assert Image.open(ASSETS / "mimforge-logo.png").size == (512, 512)
    assert Image.open(ASSETS / "mimforge-logo-256.png").size == (256, 256)
    assert Image.open(ASSETS / "mimforge-icon.png").size == (512, 512)


def test_render_action_produces_gif_and_stills():
    p = _project()
    render = render_action(p.robot, prefer_qt=False)
    assert render["method"] == "software"
    assert render["gif_bytes"][:4] == b"GIF8"
    assert len(render["stills"]) == 3 * len(p.robot.motions) == 6  # 3 contact moments per step
    for s in render["stills"]:
        assert s["jpeg_bytes"][:2] == b"\xff\xd8"  # JPEG
        assert s["title"] in ("Scrub bowl with sponge", "Rinse plate under tap")
        assert s["moment"] in (1, 2, 3)


def test_blueprint_embeds_render_and_logo():
    p = _project()
    render = render_action(p.robot, prefer_qt=False)
    html = build_blueprint_html(p, run_id="t1", generated_at="now", render=render)
    assert 'id="action-render"' in html
    assert "data:image/gif;base64," in html
    assert html.count("data:image/jpeg;base64,") == 6
    assert "Step 1 — Scrub bowl with sponge" in html
    assert "contact moment" in html
    assert "Scrubbing" in html or "dirt lifts" in html  # mid-action caption
    assert 'class="logo"' in html and "mf-grad" in html  # Mimforge logo in header
    assert len(html.encode()) < 4_500_000  # self-contained but reasonable


def test_blueprint_without_render_still_builds():
    html = build_blueprint_html(_project(), run_id="t1", generated_at="now")
    assert "3D Action Render" in html  # honest unavailable note, no crash


def test_render_save_load_roundtrip(tmp_path):
    p = _project()
    render = render_action(p.robot, prefer_qt=False)
    meta = save_render(tmp_path / "render", render)
    assert meta["method"] == "software" and meta["frames"] > 0
    loaded = load_render(tmp_path / "render")
    assert loaded["gif_bytes"] == render["gif_bytes"]
    assert len(loaded["stills"]) == 6
    html = build_blueprint_html(p, run_id="t1", generated_at="now", render=loaded)
    assert "data:image/gif;base64," in html
