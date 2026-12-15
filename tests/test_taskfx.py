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


def test_kick_juggle_and_pass_move_the_ball():
    steps = [Step(title="Juggle ball", cause_effect="ball rises and stays in air", status="approved"),
             Step(title="Pass ball across circle", cause_effect="ball travels through air to other player", status="approved")]
    spec = parse_robot_spec(
        build_spec_from_steps("Football juggling", steps,
                              ["football", "cone_left", "cone_right"]),
        source="app-derived")
    retarget_motions(spec)
    ball = next(o for o in spec.objects if "ball" in o["name"].lower())
    # mid-juggle: the ball must be airborne above its rest height
    t_juggle = spec.motions[0].duration_s * 0.45
    st = state_at(spec, t_juggle)
    assert st["objects"][ball["name"]]["pos"][1] > ball["position_mm"][1] + 20
    assert "Juggling" in st["caption"]
    # end of pass: the ball must have travelled away from its start
    st_end = state_at(spec, spec.total_duration_s - 0.01)
    pos = st_end["objects"][ball["name"]]["pos"]
    moved = abs(pos[0] - ball["position_mm"][0]) + abs(pos[2] - ball["position_mm"][2])
    assert moved > 50


def _hoe_spec():
    """Earthwork spec mirroring the 2026-12-15 unseen irrigation
    proof (station design: bank/flow/hoe objects, push-pull
    keyframe notes)."""
    raw = {
        "name": "HoeBot", "summary": "hoe arm",
        "station": {"bench_mm": {"w": 800, "d": 400, "h": 40},
        "objects": [
            {"name": "bank", "kind": "tray", "position_mm": [-120, 20, 40],
             "size_mm": [200, 40, 100], "color": "#6b4a2b"},
            {"name": "flow", "kind": "bowl", "position_mm": [0, 15, 70],
             "size_mm": [400, 30, 60], "color": "#4a7a96"},
            {"name": "hoe", "kind": "generic", "position_mm": [0, 15, -20],
             "size_mm": [30, 20, 180], "color": "#8a5a2b"},
        ]},
        "arm": {"base_position_mm": [0, 0, -120],
                "link_lengths_mm": [150, 130, 80],
                "joint_limits_deg": {"base_yaw": [-180, 180], "shoulder": [-60, 150],
                                     "elbow": [-160, 160], "wrist": [-160, 160]}},
        "end_effector_spec": {"type": "generic_gripper",
                              "description": "two finger hoe gripper"},
        "parts": [],
        "motions": [
            {"step_title": "Grasp the hoe", "duration_s": 3.0,
             "cause_effect": "tool held in hand over muddy bank",
             "keyframes": [
                 {"t": 0.0, "base_yaw": 90, "shoulder": 90, "elbow": -97.6, "wrist": -45, "gripper": 0, "note": "reach hoe"},
                 {"t": 0.5, "base_yaw": 90, "shoulder": 90, "elbow": -122.5, "wrist": -45, "gripper": 0.2, "note": "align hoe"},
                 {"t": 1.0, "base_yaw": 90, "shoulder": 90, "elbow": -107.0, "wrist": -45, "gripper": 1, "note": "grasp hoe"}]},
            {"step_title": "Work mud with hoe", "duration_s": 5.0,
             "cause_effect": "mud and debris shifting in channel",
             "keyframes": [
                 {"t": 0.0, "base_yaw": 53.1, "shoulder": 65.7, "elbow": -40.4, "wrist": -45, "gripper": 1, "note": "reach bank_a push"},
                 {"t": 0.5, "base_yaw": 53.1, "shoulder": 70.8, "elbow": -73.5, "wrist": -45, "gripper": 1, "note": "pull bank_a mud"},
                 {"t": 1.0, "base_yaw": 53.1, "shoulder": 69.2, "elbow": -54.9, "wrist": -45, "gripper": 1, "note": "shift bank_a"}]},
            {"step_title": "Shape channel by hand and hoe", "duration_s": 4.0,
             "cause_effect": "channel bank reshaped and water directed",
             "keyframes": [
                 {"t": 0.0, "base_yaw": 22.8, "shoulder": 43.6, "elbow": -37.8, "wrist": -45, "gripper": 1, "note": "reach bank_b"},
                 {"t": 0.5, "base_yaw": 22.8, "shoulder": 36.5, "elbow": -37.8, "wrist": -45, "gripper": 1, "note": "press bank_b mud"},
                 {"t": 1.0, "base_yaw": 22.8, "shoulder": 41.2, "elbow": -37.8, "wrist": -45, "gripper": 1, "note": "hold bank_b shape"}]},
        ],
        "safety": {"max_tool_speed_mm_s": 200, "estop": "stop"},
        "mobile_base": {"type": "wheeled mobile base", "travel_mm": 260, "patches": 3},
    }
    spec = parse_robot_spec(raw, source="muse")
    retarget_motions(spec)
    return spec


def test_dig_step_digs_with_held_hoe_not_holds_flow():
    spec = _hoe_spec()
    t = spec.motions[0].duration_s + spec.motions[1].duration_s * 0.58
    st = state_at(spec, t)
    assert st["effects"]["digging"] is True
    assert st["effects"]["heldTool"] == "hoe"
    assert st["effects"]["heldItem"] == ""
    assert "Digging" in st["caption"] and "hoe" in st["caption"]
    assert "Holding" not in st["caption"]
    assert st["objects"]["flow"]["held"] is False
    assert st["objects"]["bank"]["held"] is False
    assert st["objects"]["bank"]["debris"] > 0.2
    assert "bank" in st["effects"]["contact"]


def test_grasp_hoe_targets_tool_not_bank():
    spec = _hoe_spec()
    st = state_at(spec, spec.motions[0].duration_s * 0.76)
    assert st["effects"]["heldTool"] == "hoe"
    assert "hoe" in st["caption"].lower()
    assert st["objects"]["hoe"]["held"] is True


def test_shape_channel_caption_and_dig_strokes():
    spec = _hoe_spec()
    notes = [k.note for k in spec.motions[1].keyframes]
    assert any("dig stroke" in n for n in notes)
    t = sum(m.duration_s for m in spec.motions[:2]) + spec.motions[2].duration_s * 0.58
    st = state_at(spec, t)
    assert st["effects"]["digging"] is True
    assert "Shaping" in st["caption"]
    assert st["effects"]["heldTool"] == "hoe"


def test_place_and_pack_mud_is_packing_not_placing_bank_in_bank():
    # Run2 unseen proof caption bug: "Placing the mud bank in the
    # mud bank" — place with target == destination is packing.
    spec = _hoe_spec()
    spec.motions[2].step_title = "Place and pack mud"
    t = sum(m.duration_s for m in spec.motions[:2]) + spec.motions[2].duration_s * 0.58
    st = state_at(spec, t)
    assert "Placing" not in st["caption"]
    assert st["effects"]["digging"] is True
    assert st["objects"]["bank"]["held"] is False


def test_tool_fixture_suffix_not_in_caption():
    # Station named the tool object "hoe_stand" (the fixture);
    # captions must say "the hoe", not "the hoe stand".
    spec = _hoe_spec()
    for o in spec.objects:
        if o["name"] == "hoe":
            o["name"] = "hoe_stand"
    t = spec.motions[0].duration_s + spec.motions[1].duration_s * 0.58
    st = state_at(spec, t)
    assert "hoe stand" not in st["caption"]
    assert "with the hoe" in st["caption"]


def _obbattu_spec():
    raw = {
        "name": "FlatbreadBot", "summary": "Presses and cooks flatbread.",
        "station": {"bench_mm": {"w": 900, "d": 520, "h": 40}, "objects": [
            {"name": "dough press slab", "kind": "generic", "position_mm": [-160, 0, 40], "size_mm": [220, 30, 180], "color": "#b8a88a"},
            {"name": "flat griddle", "kind": "generic", "position_mm": [60, 0, 60], "size_mm": [300, 24, 220], "color": "#8a7a5a"},
            {"name": "metal tray", "kind": "tray", "position_mm": [240, 0, -60], "size_mm": [160, 20, 120], "color": "#9fb3c0"}]},
        "arm": {"base_position_mm": [0, 0, -120], "link_lengths_mm": [260, 240, 130],
                "joint_limits_deg": {"base_yaw": [-170, 170], "shoulder": [-10, 120], "elbow": [-140, 140], "wrist": [-120, 120]}},
        "end_effector_spec": {"type": "generic_gripper", "description": "two finger gripper"},
        "parts": [],
        "motions": [
            {"step_title": "Grasp dough for pressing", "duration_s": 3, "cause_effect": "dough held under hands on slab",
             "keyframes": [{"t": 0, "base_yaw": -20, "shoulder": 60, "elbow": -60, "wrist": 0, "gripper": 1},
                           {"t": 1, "base_yaw": -18, "shoulder": 58, "elbow": -62, "wrist": 0, "gripper": 1}]},
            {"step_title": "Flatten dough by pressing", "duration_s": 5, "cause_effect": "dough becomes flat sheet",
             "keyframes": [{"t": 0, "base_yaw": -18, "shoulder": 58, "elbow": -62, "wrist": 0, "gripper": 0.2},
                           {"t": 1, "base_yaw": -16, "shoulder": 56, "elbow": -60, "wrist": 0, "gripper": 0.2}]},
            {"step_title": "Place and cook on griddle", "duration_s": 5, "cause_effect": "flatbreads cook on hot surface",
             "keyframes": [{"t": 0, "base_yaw": 10, "shoulder": 55, "elbow": -55, "wrist": 0, "gripper": 1},
                           {"t": 1, "base_yaw": 12, "shoulder": 53, "elbow": -53, "wrist": 0, "gripper": 0}]},
            {"step_title": "Set down the flat griddle", "duration_s": 3, "cause_effect": "the flat griddle rests clear of the work area",
             "keyframes": [{"t": 0, "base_yaw": 12, "shoulder": 53, "elbow": -53, "wrist": 0, "gripper": 1},
                           {"t": 1, "base_yaw": 20, "shoulder": 50, "elbow": -50, "wrist": 0, "gripper": 0}]}],
        "safety": {"max_tool_speed_mm_s": 150, "workspace_mm": [900, 600, 520], "estop": "stop", "limits": []},
    }
    spec = parse_robot_spec(raw, source="muse")
    assert spec is not None
    retarget_motions(spec)
    return spec


def test_press_step_presses_with_contact_and_strokes():
    spec = _obbattu_spec()
    notes = [k.note for k in spec.motions[1].keyframes]
    assert any("press stroke" in n for n in notes)
    t = spec.motions[0].duration_s + spec.motions[1].duration_s * 0.58
    st = state_at(spec, t)
    assert "Pressing the dough flat" in st["caption"]
    assert "pressing" in st["effects"]["contact"]
    assert st["objects"]["dough press slab"]["clean"] > 0.3


def test_cook_step_steams_on_griddle():
    spec = _obbattu_spec()
    t = sum(m.duration_s for m in spec.motions[:2]) + spec.motions[2].duration_s * 0.58
    st = state_at(spec, t)
    assert st["effects"]["steam"] is True
    assert "Cooking on the flat griddle" in st["caption"]


def test_fixed_griddle_is_never_carried():
    spec = _obbattu_spec()
    st = state_at(spec, spec.total_duration_s - 0.01)
    assert st["objects"]["flat griddle"]["held"] is False
    assert st["effects"]["heldItem"] != "flat griddle"
