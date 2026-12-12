"""The ONE robot definition (robot_model) tests.

Pins: every measurement derives from the RobotLayout (the
figure scales with the design, nothing is an absolute size),
the parts list reads as a robot (wheels, deck, column, torso,
head with visor and eyes, antenna, a posed working arm and a
rest arm), the working arm's joints sit exactly on the solved
pose's points, and the gripper straddles the hand point in Y
by the outline's spread rule.
"""

from __future__ import annotations

import math

import pytest

from mimforge.design import GantryParameters
from mimforge.robot_model import (
    ROBOT_COLOURS,
    ROBOT_PART_NAMES,
    robot_parts_3d,
    robot_proportions,
)
from mimforge.visuals import robot_layout, solve_robot_pose

PARAMS = GantryParameters(
    span_mm=800.0,
    height_mm=1300.0,
    section_mm=50.0,
    base_depth_mm=360.0,
    foot_height_mm=24.0,
    carriage_width_mm=140.0,
    carriage_height_mm=70.0,
    spool_radius_mm=30.0,
    spool_length_mm=80.0,
    carriage_x_mm=120.0,
    suspension_range_mm=(600.0, 1100.0),
)
TARGET_M = (0.12, 0.0, 0.45)  # the PARAMS design's working point


def _layout_pose(params=PARAMS, target=TARGET_M, grip=0.15):
    layout = robot_layout(params)
    return layout, solve_robot_pose(layout, target, grip, "hold")


def _part(parts, name):
    for part in parts:
        if part["name"] == name:
            return part
    raise AssertionError(f"no robot part named {name!r}")


def _parts_starting(parts, fragment):
    return [p for p in parts if fragment in p["name"]]


# ------------------------------------------------------- proportions


def test_colours_are_the_dossier_palette():
    assert ROBOT_COLOURS["panel"] == "#0094a8"  # teal
    assert ROBOT_COLOURS["accent"] == "#00e5ff"  # cyan
    for key in ("body", "body_dark", "panel", "accent", "joint", "gripper"):
        assert ROBOT_COLOURS[key].startswith("#")
        assert len(ROBOT_COLOURS[key]) == 7


def test_proportions_scale_with_the_layout():
    layout_a, _ = _layout_pose()
    taller = GantryParameters(
        **{**PARAMS.__dict__, "height_mm": 1950.0, "span_mm": 1200.0}
    )
    layout_b = robot_layout(taller)
    props_a = robot_proportions(layout_a)
    props_b = robot_proportions(layout_b)
    assert set(props_a) == set(props_b)
    ratio = layout_b.height_m / layout_a.height_m
    assert ratio != 1.0
    # Size measurements are proportions of the layout height:
    # they grow by exactly the height ratio.
    for key in (
        "wheel_radius_m",
        "wheel_width_m",
        "wheel_track_m",
        "deck_radius_m",
        "head_height_m",
        "shoulder_radius_m",
        "antenna_length_m",
    ):
        assert props_b[key] == pytest.approx(props_a[key] * ratio)
    # The pedestal fills the layout's own leg height, so it is
    # a layout difference, not a fixed size.
    assert props_a["pedestal_height_m"] > 0
    assert props_a["pedestal_centre_z_m"] + props_a["pedestal_height_m"] / 2 == (
        pytest.approx(layout_a.leg_height_m)
    )


# ------------------------------------------------------------ the figure


def test_parts_read_as_a_robot():
    layout, pose = _layout_pose()
    parts = robot_parts_3d(layout, pose)
    assert parts, "the robot has parts"
    for part in parts:
        assert part["name"].startswith("Robot — ")
        assert part["shape"] in ("box", "cylinder", "sphere")
        assert len(part["size_mm"]) == 3
        assert len(part["position_mm"]) == 3
        assert part["colour"] in ROBOT_COLOURS.values()
    names = [p["name"] for p in parts]
    for landmark in (
        "Robot — Base deck",
        "Robot — Pedestal column",
        "Robot — Pelvis",
        "Robot — Torso",
        "Robot — Chest panel",
        "Robot — Chest light",
        "Robot — Neck",
        "Robot — Head",
        "Robot — Visor",
        "Robot — Antenna",
        "Robot — Antenna tip",
        "Robot — Shoulder",
        "Robot — Upper arm",
        "Robot — Elbow",
        "Robot — Forearm",
        "Robot — Wrist",
        "Robot — Gripper palm",
        "Robot — Rest arm shoulder",
        "Robot — Rest arm upper",
        "Robot — Rest arm forearm",
    ):
        assert landmark in names, landmark
    assert len(_parts_starting(parts, "Wheel")) == 2
    assert len(_parts_starting(parts, "Eye")) == 2
    assert len(_parts_starting(parts, "Gripper prong")) == 2


def test_wheels_and_deck_axes():
    layout, pose = _layout_pose()
    parts = robot_parts_3d(layout, pose)
    wheels = _parts_starting(parts, "Wheel")
    for wheel in wheels:
        assert wheel["shape"] == "cylinder"
        assert wheel["axis"] == [0.0, 1.0, 0.0]
        # The wheel's centre sits one radius off the bench.
        assert wheel["position_mm"][2] == pytest.approx(
            wheel["size_mm"][0] / 2
        )
    # The wheels are separated along Y (the track).
    ys = sorted(w["position_mm"][1] for w in wheels)
    assert ys[1] - ys[0] == pytest.approx(
        robot_proportions(layout)["wheel_track_m"] * 1000.0
    )
    deck = _part(parts, "Robot — Base deck")
    assert deck["shape"] == "cylinder" and deck["axis"] == [0.0, 0.0, 1.0]


def test_front_is_minus_x():
    layout, pose = _layout_pose()
    parts = robot_parts_3d(layout, pose)
    head = _part(parts, "Robot — Head")
    visor = _part(parts, "Robot — Visor")
    assert visor["position_mm"][0] < head["position_mm"][0]
    for eye in _parts_starting(parts, "Eye"):
        assert eye["position_mm"][0] < visor["position_mm"][0]
        assert eye["colour"] == ROBOT_COLOURS["accent"]
    torso = _part(parts, "Robot — Torso")
    panel = _part(parts, "Robot — Chest panel")
    light = _part(parts, "Robot — Chest light")
    assert panel["position_mm"][0] < torso["position_mm"][0]
    assert light["position_mm"][0] < panel["position_mm"][0]
    assert light["axis"] == [-1.0, 0.0, 0.0]
    assert light["colour"] == ROBOT_COLOURS["accent"]


def test_head_top_is_the_layout_height():
    layout, pose = _layout_pose()
    parts = robot_parts_3d(layout, pose)
    head = _part(parts, "Robot — Head")
    top = head["position_mm"][2] + head["size_mm"][2] / 2
    assert top == pytest.approx(layout.height_m * 1000.0)


# --------------------------------------------------------- the posed arm


def test_arm_joints_sit_on_the_solved_pose():
    layout, pose = _layout_pose()
    parts = robot_parts_3d(layout, pose)
    for name, point in (
        ("Robot — Shoulder", pose.shoulder_m),
        ("Robot — Elbow", pose.elbow_m),
        ("Robot — Wrist", pose.hand_m),
    ):
        part = _part(parts, name)
        assert part["shape"] == "sphere"
        assert part["position_mm"] == pytest.approx(
            [v * 1000.0 for v in point], abs=1e-6
        )
    upper = _part(parts, "Robot — Upper arm")
    assert upper["from_mm"] == pytest.approx(
        [v * 1000.0 for v in pose.shoulder_m], abs=1e-6
    )
    assert upper["to_mm"] == pytest.approx(
        [v * 1000.0 for v in pose.elbow_m], abs=1e-6
    )
    forearm = _part(parts, "Robot — Forearm")
    assert forearm["from_mm"] == pytest.approx(
        [v * 1000.0 for v in pose.elbow_m], abs=1e-6
    )
    assert forearm["to_mm"] == pytest.approx(
        [v * 1000.0 for v in pose.hand_m], abs=1e-6
    )
    for segment in (upper, forearm):
        assert segment["shape"] == "cylinder"
        assert segment["size_mm"][2] == pytest.approx(
            math.dist(segment["from_mm"], segment["to_mm"])
        )
        assert segment["position_mm"] == pytest.approx(
            [
                (a + b) / 2
                for a, b in zip(segment["from_mm"], segment["to_mm"])
            ]
        )


def test_gripper_straddles_the_hand_by_the_spread_rule():
    layout, pose = _layout_pose(grip=0.15)
    parts = robot_parts_3d(layout, pose)
    palm = _part(parts, "Robot — Gripper palm")
    assert palm["position_mm"] == pytest.approx(
        [v * 1000.0 for v in pose.hand_m], abs=1e-6
    )
    spread_mm = (0.006 + 0.014 * pose.grip_open) * 1000.0
    prongs = _parts_starting(parts, "Gripper prong")
    ys = sorted(p["position_mm"][1] for p in prongs)
    hand_y = pose.hand_m[1] * 1000.0
    assert ys[0] == pytest.approx(hand_y - spread_mm)
    assert ys[1] == pytest.approx(hand_y + spread_mm)
    for prong in prongs:
        # Prongs hang -Z from the hand: their top is the hand.
        assert prong["position_mm"][2] + prong["size_mm"][2] / 2 == (
            pytest.approx(pose.hand_m[2] * 1000.0)
        )
        assert prong["position_mm"][0] == pytest.approx(
            pose.hand_m[0] * 1000.0
        )
    # A wider grip opens the prongs wider.
    _, pose_open = _layout_pose(grip=0.9)
    open_ys = sorted(
        p["position_mm"][1]
        for p in _parts_starting(robot_parts_3d(layout, pose_open), "Gripper prong")
    )
    assert open_ys[1] - open_ys[0] > ys[1] - ys[0]


def test_rest_arm_hangs_beside_the_pelvis_on_the_other_side():
    layout, pose = _layout_pose()
    parts = robot_parts_3d(layout, pose)
    hand = _part(parts, "Robot — Rest arm hand")
    # Ends beside the pelvis: its height is inside the pelvis
    # band, and it sits on the +Y side of the station.
    assert (
        layout.leg_height_m * 1000.0
        <= hand["position_mm"][2]
        <= layout.torso_base_m * 1000.0
    )
    assert hand["position_mm"][1] > layout.station_y_m * 1000.0
    upper = _part(parts, "Robot — Rest arm upper")
    forearm = _part(parts, "Robot — Rest arm forearm")
    assert upper["to_mm"] == forearm["from_mm"]
    assert forearm["to_mm"] == pytest.approx(hand["position_mm"], abs=1e-6)


def test_robot_scales_with_the_design():
    layout_a, pose_a = _layout_pose()
    parts_a = robot_parts_3d(layout_a, pose_a)
    bigger = GantryParameters(
        **{**PARAMS.__dict__, "height_mm": 1950.0, "span_mm": 1200.0}
    )
    layout_b = robot_layout(bigger)
    low, high = bigger.suspension_range_mm
    target_b = (
        bigger.carriage_x_mm / 1000.0,
        0.0,
        (bigger.height_mm - (low + high) / 2) / 1000.0,
    )
    pose_b = solve_robot_pose(layout_b, target_b, 0.15, "hold")
    parts_b = robot_parts_3d(layout_b, pose_b)
    head_a = _part(parts_a, "Robot — Head")
    head_b = _part(parts_b, "Robot — Head")
    assert head_b["size_mm"][2] > head_a["size_mm"][2]
    assert head_b["position_mm"][0] > head_a["position_mm"][0]
    wheel_a = _part(parts_a, "Robot — Wheel, left")
    wheel_b = _part(parts_b, "Robot — Wheel, left")
    assert wheel_b["size_mm"][0] > wheel_a["size_mm"][0]


def test_part_names_match_the_priced_list_exactly():
    # ROBOT_PART_NAMES is the list the parts database prices
    # the robot by: it must name exactly the figure's parts,
    # in build order, or a part is unpriced or a price is orphaned.
    layout, pose = _layout_pose()
    parts = robot_parts_3d(layout, pose)
    assert len(parts) == 45
    assert [p["name"][len("Robot — "):] for p in parts] == list(
        ROBOT_PART_NAMES
    )
    assert len(set(ROBOT_PART_NAMES)) == len(ROBOT_PART_NAMES)


# ------------------------------------------------------- robot realism


def test_every_joint_carries_a_gearbox_beside_its_servo():
    layout, pose = _layout_pose()
    parts = robot_parts_3d(layout, pose)
    props = robot_proportions(layout)
    for joint, servo_key in (
        ("shoulder", "shoulder_servo"),
        ("elbow", "elbow_servo"),
        ("wrist", "wrist_servo"),
    ):
        servo = _part(parts, f"Robot — {joint.capitalize()} servo")
        gearbox = _part(parts, f"Robot — Gearbox, {joint}")
        # The housing is wider than the motor body (1.35x)
        # and shorter (0.55x): a joint is a motor plus its
        # gearbox, the way a UR5e joint or a Panda joint
        # module is -- not a bare sphere or a bare cylinder.
        assert gearbox["size_mm"][0] == pytest.approx(
            servo["size_mm"][0] * 1.35
        )
        assert gearbox["size_mm"][2] == pytest.approx(
            servo["size_mm"][2] * 0.55
        )
        # Coaxial with the servo: the same pitch axis.
        assert gearbox["axis"] == servo["axis"]
        # Offset along that axis toward the bench (-Y from
        # the station), overlapping the motor body by a fifth
        # of its own length -- one housing, not a floating disc.
        joint_part = _part(parts, f"Robot — {joint.capitalize()}")
        offset = [
            g - j
            for g, j in zip(
                gearbox["position_mm"], joint_part["position_mm"]
            )
        ]
        assert offset[1] < 0.0
        assert math.isclose(
            math.dist(offset, (0.0, 0.0, 0.0)),
            servo["size_mm"][2] / 2.0
            + gearbox["size_mm"][2] / 2.0
            - 0.20 * gearbox["size_mm"][2],
            rel_tol=0.02,
        )
        assert gearbox["colour"] == ROBOT_COLOURS["joint"]
        assert gearbox["finish"] == "metal"
        assert servo["finish"] == "motor"


def test_servo_leads_run_as_cables_along_the_arm():
    layout, pose = _layout_pose()
    parts = robot_parts_3d(layout, pose)
    props = robot_proportions(layout)
    off = [v * 1000.0 for v in props["cable_offset_m"]]
    assert off[0] == 0.0
    assert off[1] == pytest.approx(off[2])
    assert off[1] > 0.0
    # The offset clears the upper arm's own surface by 5 mm.
    assert math.hypot(off[1], off[2]) == pytest.approx(
        props["upper_arm_radius_m"] * 1000.0 + 5.0
    )
    for name, from_name, to_name in (
        ("Cable, torso", "Robot controller", "Shoulder"),
        ("Cable, upper arm", "Shoulder", "Elbow"),
        ("Cable, forearm", "Elbow", "Wrist"),
    ):
        cable = _part(parts, f"Robot — {name}")
        assert cable["shape"] == "cylinder"
        assert cable["size_mm"][0] == pytest.approx(6.0)
        assert cable["finish"] == "rubber"
        assert cable["cable_offset_mm"] == pytest.approx(off)
        # Each end is its joint (or the controller), shifted
        # by the cable's own offset off the arm's centreline.
        from_part = _part(parts, f"Robot — {from_name}")
        to_part = _part(parts, f"Robot — {to_name}")
        assert cable["from_mm"] == pytest.approx(
            [f + o for f, o in zip(from_part["position_mm"], off)]
            if name != "Cable, torso"
            else from_part["position_mm"],
            abs=0.5,
        )
        assert cable["to_mm"] == pytest.approx(
            [t + o for t, o in zip(to_part["position_mm"], off)],
            abs=0.5,
        )


def test_robot_parts_carry_their_material_finish():
    layout, pose = _layout_pose()
    parts = robot_parts_3d(layout, pose)
    finishes = {
        "Robot — Upper arm": "metal",
        "Robot — Forearm": "metal",
        "Robot — Base deck": "metal",
        "Robot — Torso": "plastic",
        "Robot — Head": "plastic",
        "Robot — Wheel, left": "rubber",
        "Robot — Wheel, right": "rubber",
        "Robot — Shoulder servo": "motor",
        "Robot — Drive motor, left": "motor",
        "Robot — Battery": "plastic",
    }
    for name, finish in finishes.items():
        assert _part(parts, name)["finish"] == finish, name
    # The glowing parts (visor, eyes, chest light, antenna
    # tip) carry no finish: the script lights them by name.
    for name in ("Robot — Visor", "Robot — Eye, left",
                 "Robot — Chest light", "Robot — Antenna tip"):
        assert "finish" not in _part(parts, name), name


def test_robot_sits_in_the_reference_cobots_mass_and_reach_class():
    # The documented references: Universal Robots UR5e
    # (technical specifications: 6-axis cobot, 5 kg payload,
    # 850 mm reach, 20.6 kg arm, aluminium/plastic/steel)
    # and Franka Emika Panda (datasheet May 2019: 7 axes,
    # 3 kg payload, 855 mm reach, ~17.8 kg arm, torque
    # sensors in all 7 axes, parallel gripper). Mimforge's
    # robot is a 3-pitch-joint teaching arm on a wheeled
    # mobile base, not a 6/7-axis cobot -- so the comparison
    # is class, not identity: the whole mobile machine
    # (19.9 kg) weighs about what a UR5e arm alone weighs,
    # between the Panda and the UR5e; its arm segments carry
    # the same proportions (upper a little longer than
    # forearm, ratio within 5% of the UR5e's 425/392).
    from mimforge.robot_model import robot_mass_model

    layout, _pose = _layout_pose()
    total = sum(
        row["mass_kg"] for row in robot_mass_model(layout)
    )
    assert 17.8 <= total <= 20.7
    ratio = layout.upper_arm_m / layout.forearm_m
    assert abs(ratio - 425.0 / 392.0) / (425.0 / 392.0) < 0.05
