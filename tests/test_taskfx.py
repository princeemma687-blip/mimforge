"""The robot must visibly perform the task: contact, effects, state change."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mimforge_v2.backend.models import Step, parse_robot_spec
from mimforge_v2.backend.specbuilder import build_spec_from_steps, retarget_motions
from mimforge_v2.backend.taskfx import contact_frames, state_at


def _spec():
    steps = [Step(title="Apply soap to sponge", cause_effect="soap dispensed onto sponge", status="approved"),
             Step(title="Scrub bowl with sponge", cause_effect="bowl covered in suds", status="approved"),
             Step(title="Rinse bowl under tap", cause_effect="bowl becomes clean", status="approved"),
             Step(title="Place bowl in rack", cause_effect="bowl dries in rack", status="approved")]
    spec = parse_robot_spec(
        build_spec_from_steps("Dishwashing", steps,
                              ["sink", "tap", "sponge", "bowl", "soap bottle", "rack"]),
        source="app-derived")
    retarget_motions(spec)
    return spec


def test_scrub_contact_and_foam():
    spec = _spec()
    # mid scrub step (step 2 starts after step 1)
    t = spec.motions[0].duration_s + spec.motions[1].duration_s * 0.58
    st = state_at(spec, t)
    assert st["effects"]["scrubbing"] is True
    assert "sponge on" in st["effects"]["contact"]
    bowl = st["objects"]["bowl"]
    assert bowl["foam"] > 0.3 and bowl["clean"] > 0.2
    assert "Scrubbing" in st["caption"]


def test_soap_stream_and_sponge_foam():
    spec = _spec()
    st = state_at(spec, spec.motions[0].duration_s * 0.6)
    assert st["effects"]["soapStream"] is True
    assert st["objects"]["sponge"]["foam"] > 0.2


def test_rinse_water_on_foam_washes_away():
    spec = _spec()
    t_scrub_end = spec.motions[0].duration_s + spec.motions[1].duration_s * 0.95
    foam_before = state_at(spec, t_scrub_end)["objects"]["bowl"]["foam"]
    t_rinse = sum(m.duration_s for m in spec.motions[:2]) + spec.motions[2].duration_s * 0.6
    st = state_at(spec, t_rinse)
    assert st["effects"]["waterOn"] is True
    assert st["objects"]["bowl"]["foam"] < foam_before
    assert st["objects"]["bowl"]["clean"] > 0.7


def test_place_moves_item_to_rack():
    spec = _spec()
    st = state_at(spec, spec.total_duration_s - 0.01)
    rack = next(o for o in spec.objects if o["kind"] == "rack")
    pos = st["objects"]["bowl"]["pos"]
    assert abs(pos[0] - rack["position_mm"][0]) < 1
    assert abs(pos[2] - rack["position_mm"][2]) < 1
    assert st["objects"]["bowl"]["held"] is False


def test_contact_frames_three_per_step():
    spec = _spec()
    frames = contact_frames(spec)
    assert len(frames) == 3 * len(spec.motions)
    for t in frames:
        st = state_at(spec, t)
        assert st["phase"] == "contact", (t, st["phase"])


def test_retarget_inserts_scrub_strokes_and_contact_height():
    spec = _spec()
    scrub = spec.motions[1]
    notes = [k.note for k in scrub.keyframes]
    assert any("scrub stroke" in n for n in notes)
    # contact keyframes must put the tool near the bowl surface, not 200mm above
    bowl = next(o for o in spec.objects if o["kind"] == "bowl")
    contact_kf = [k for k in scrub.keyframes if "scrub stroke" in k.note][0]
    eff = spec.effector_position(contact_kf.pose())
    assert abs(eff[1] - (bowl["position_mm"][1] + bowl["size_mm"][1])) < 110


def _sweep_spec():
    steps = [Step(title="Grasp the broom", cause_effect="the broom is held firmly and ready",
                  action="grasp", status="approved"),
             Step(title="Sweep dirt surface",
                  cause_effect="brush strokes move dust and loose debris across the ground, clearing the patch",
                  action="oscillate", status="approved"),
             Step(title="Move to the next patch",
                  cause_effect="the robot reaches a fresh section of the workspace",
                  action="translate", status="approved"),
             Step(title="Sweep dirt surface",
                  cause_effect="brush strokes move dust and loose debris across the ground, clearing the patch",
                  action="oscillate", status="approved")]
    raw = build_spec_from_steps("Sweeping a yard", steps, ["broom", "dirt ground"])
    raw["mobile_base"] = {"type": "wheeled mobile base", "travel_mm": 260, "patches": 3}
    spec = parse_robot_spec(raw, source="app-derived")
    retarget_motions(spec)
    return spec


def test_dry_sweep_has_dust_not_suds():
    spec = _sweep_spec()
    t = spec.motions[0].duration_s + spec.motions[1].duration_s * 0.58
    st = state_at(spec, t)
    assert st["effects"]["dusting"] is True
    assert "Sweeping the" in st["caption"]
    assert "suds" not in st["caption"].lower()
    assert "dirt_ground" not in st["caption"]
    assert "dirt ground" in st["caption"]
    ground = next(o for o in spec.objects if "ground" in o["name"])
    gst = st["objects"][ground["name"]]
    assert gst["foam"] == 0.0 and gst["wet"] is False
    assert gst["dust"] < 0.6 and gst["debris"] > 0.2
    for o in st["objects"].values():
        assert o["foam"] == 0.0


def test_mobile_base_repositions_between_patches():
    spec = _sweep_spec()
    t_move = sum(m.duration_s for m in spec.motions[:2]) + spec.motions[2].duration_s * 0.9
    st = state_at(spec, t_move)
    assert st["effects"]["mobileBase"] is True
    assert st["effects"]["baseOffset"][0] > 200
    assert "Moving to the next patch" in st["caption"]
    # sweep strokes exist in the motion program
    notes = [k.note for k in spec.motions[1].keyframes]
    assert any("sweep stroke" in n for n in notes)


def test_step_splitting_from_detected_actions():
    from mimforge_v2.backend.builder import Builder
    analysis = {
        "practical_title": "Sweeping a yard",
        "apparatus": [{"name": "broom"}],
        "actions": [{"t_seconds": 0.53, "label": "grasp"},
                    {"t_seconds": 1.6, "label": "oscillate"},
                    {"t_seconds": 3.73, "label": "oscillate"},
                    {"t_seconds": 6.97, "label": "translate"},
                    {"t_seconds": 8.03, "label": "oscillate"}],
        "procedure_steps": [{"title": "Sweep dirt surface",
                             "detail": "Bend over, grasp broom and sweep back and forth",
                             "effect": "brush oscillates moves debris to pile"}],
    }
    b = Builder.__new__(Builder)
    steps = b._steps_from_analysis(analysis, 12.88)
    assert len(steps) >= 3
    titles = [s.title for s in steps]
    assert any("Grasp" in t for t in titles)
    assert any("Move to the next patch" in t for t in titles)
    assert all(s.cause_effect for s in steps)
    assert all("pile" not in s.cause_effect.lower() for s in steps)
    assert Builder.locomotion_detected(analysis, steps) is True


def test_clean_renderer_fallback_note():
    from mimforge_v2.backend.render3d import render_action
    spec = _spec()
    import mimforge_v2.backend.render3d as r3
    orig = r3._render_qt
    def boom(*a, **k):
        raise RuntimeError("ModuleNotFoundError: mimforge_v2 secret-traceback-text")
    r3._render_qt = boom
    try:
        out = render_action(spec)
    finally:
        r3._render_qt = orig
    assert out["method"] == "software"
    assert "ModuleNotFoundError" not in out["note"]
    assert "secret-traceback-text" not in out["note"]
    assert "software renderer" in out["note"]
