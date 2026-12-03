"""Workstream A: intricate robot actions + performer-driven cues.

Pins:
- each new action (lift / place / tilt / press / present) is a
  real posed motion: the solved hand (and, where the action calls
  for it, the grip) measurably changes across its segment -- no
  static poses;
- the primitive -> action map covers the new primitives;
- performer cues (built from a segmentation-derived performer
  track -- position / extent / coarse facing only, never a
  skeletal pose) change the robot's facing and gesture timing
  against the no-performer baseline;
- with no performer track, behaviour is exactly the pre-existing
  lesson / gate behaviour.
"""

from __future__ import annotations

import math

import pytest

from mimforge import visuals
from mimforge.design import GantryParameters

PARAMS = GantryParameters()
NEW_ACTIONS = ("lift", "place", "tilt", "press", "present")


def _timeline(action: str, duration: float = 2.0):
    # A 0.6 m suspension: the load hangs inside the robot's reach,
    # so the solved hand lands on its targets (no IK clamping
    # compressing the motion under test).
    points = [
        (0.0, 0.08, -0.6),
        (duration / 2, 0.0, -0.6),
        (duration, -0.08, -0.6),
    ]
    timeline = visuals.MachineTimeline.from_sim_track(points, PARAMS)
    timeline.action_segments = [(0.0, duration, action)]
    return timeline


def _hand_travel(timeline, samples: int = 9) -> float:
    start, end = timeline.action_segments[0][0], timeline.action_segments[0][1]
    hands = [
        timeline.robot_state_at(start + (end - start) * i / (samples - 1)).hand_m
        for i in range(samples)
    ]
    return sum(math.dist(a, b) for a, b in zip(hands, hands[1:]))


# ---------------------------------------------------------------
# Intricate actions: real motion, not static poses
# ---------------------------------------------------------------


@pytest.mark.parametrize("action", NEW_ACTIONS)
def test_new_action_moves_the_hand_across_its_segment(action):
    timeline = _timeline(action)
    assert _hand_travel(timeline) > 0.05, action
    poses = {
        timeline.robot_state_at(t).hand_m
        for t in (0.0, 0.5, 1.0, 1.5, 1.99)
    }
    assert len(poses) >= 4, action


def test_lift_raises_the_hand_and_keeps_the_grip_closed():
    timeline = _timeline("lift")
    start = timeline.robot_state_at(0.0)
    end = timeline.robot_state_at(1.99)
    assert end.hand_m[2] > start.hand_m[2] + 0.10
    assert start.grip_open < 0.1
    assert end.grip_open < 0.1


def test_place_descends_and_opens_the_grip_at_the_end():
    timeline = _timeline("place")
    start = timeline.robot_state_at(0.0)
    mid = timeline.robot_state_at(1.0)
    end = timeline.robot_state_at(1.99)
    assert start.hand_m[2] > end.hand_m[2] + 0.10
    assert mid.grip_open < 0.1  # still holding while it descends
    assert end.grip_open > 0.6  # set down, then let go


def test_tilt_swings_the_hand_through_an_arc_and_returns():
    timeline = _timeline("tilt")
    start = timeline.robot_state_at(0.0)
    middle = timeline.robot_state_at(1.0)
    end = timeline.robot_state_at(1.99)
    assert math.dist(start.hand_m, middle.hand_m) > 0.05
    # The arc returns: at the segment's end the hand is back at
    # its rest offset above the (travelling) load, while mid-arc
    # it sits well away from that offset.
    end_state = timeline.state_at(1.99)
    end_rest = (end_state.mass_x_m, 0.0, end_state.mass_z_m + 0.07)
    assert math.dist(end.hand_m, end_rest) < 0.03
    mid_state = timeline.state_at(1.0)
    mid_rest = (mid_state.mass_x_m, 0.0, mid_state.mass_z_m + 0.07)
    assert math.dist(middle.hand_m, mid_rest) > 0.05
    assert timeline.robot_state_at(1.0).grip_open < 0.1


def test_press_strokes_down_and_back_up():
    timeline = _timeline("press")
    start = timeline.robot_state_at(0.0)
    middle = timeline.robot_state_at(1.0)
    end = timeline.robot_state_at(1.99)
    assert middle.hand_m[2] < start.hand_m[2] - 0.05
    assert end.hand_m[2] == pytest.approx(start.hand_m[2], abs=0.02)


def test_present_reaches_first_then_presents_toward_the_audience():
    timeline = _timeline("present")
    layout = visuals.robot_layout(PARAMS)
    reached = timeline.robot_state_at(0.99)   # end of the reach phase
    presented = timeline.robot_state_at(1.99)  # end of the present phase
    state = timeline.state_at(0.99)
    load = (state.mass_x_m, 0.0, state.mass_z_m)
    # Phase one lands the hand on the load it is about to present.
    assert math.dist(reached.hand_m, load) < 0.03
    # Phase two turns toward the audience: the hand moves to the
    # robot's front (+Y) and rises, grip easing open.
    assert presented.hand_m[1] > reached.hand_m[1] + 0.08
    assert presented.hand_m[2] > reached.hand_m[2]
    assert presented.grip_open > reached.grip_open
    assert presented.hand_m[1] > layout.shoulder_y_m


# ---------------------------------------------------------------
# Primitive -> action mapping for the new primitives
# ---------------------------------------------------------------


@pytest.mark.parametrize(
    "primitive,action",
    [
        ("lift", "lift"),
        ("raise", "lift"),
        ("place", "place"),
        ("put", "place"),
        ("pour", "tilt"),
        ("tilt", "tilt"),
        ("press", "press"),
        ("push", "press"),
        ("present", "present"),
    ],
)
def test_new_primitive_mapping(primitive, action):
    assert visuals.robot_action_for_primitive(primitive) == action
    assert action in visuals.ROBOT_ACTIONS


def test_new_actions_are_in_the_vocabulary():
    for action in NEW_ACTIONS:
        assert action in visuals.ROBOT_ACTIONS


# ---------------------------------------------------------------
# Performer-driven performance
# ---------------------------------------------------------------


def _track(frames, fps: float = 10.0, source: str = "colour") -> dict:
    return {
        "source": source,
        "fps": fps,
        "frames": frames,
        "coverage": 1.0,
        "spans": [],
    }


def _frame(i, t, cx=0.5, cy=0.5, facing=0, present=True):
    return {
        "i": i, "t": t, "present": present,
        "cx": cx, "cy": cy, "w": 0.2, "h": 0.6, "facing": facing,
    }


def _still_track(facing: int = 1, seconds: float = 2.0) -> dict:
    frames = [
        _frame(i, i / 10.0, facing=facing) for i in range(int(seconds * 10) + 1)
    ]
    return _track(frames, source="sam")


def _moving_track(seconds: float = 2.0) -> dict:
    frames = [
        _frame(i, i / 10.0, cx=0.2 + 0.3 * (i / 10.0))
        for i in range(int(seconds * 10) + 1)
    ]
    return _track(frames)


def test_still_present_performer_builds_a_present_cue():
    cues = visuals.build_performer_cues(_still_track(), 2.0)
    assert len(cues) == 1
    assert cues[0].action == "present"
    assert cues[0].facing == 1
    assert cues[0].start_s == pytest.approx(0.0)
    assert cues[0].end_s <= 2.0


def test_moving_performer_builds_a_watch_cue():
    cues = visuals.build_performer_cues(_moving_track(), 2.0)
    assert cues
    assert all(c.action == "watch" for c in cues)


def test_absent_and_empty_tracks_build_no_cues():
    assert visuals.build_performer_cues(None, 2.0) == []
    assert visuals.build_performer_cues({}, 2.0) == []
    absent = _track([_frame(0, 0.0, present=False), _frame(1, 0.1, present=False)])
    assert visuals.build_performer_cues(absent, 2.0) == []


def test_performer_cues_change_facing_and_gesture_vs_baseline():
    timeline = _timeline("hold", duration=2.0)
    baseline = timeline.robot_state_at(1.0)
    assert baseline.action == "hold"

    timeline.set_performer_track(_still_track(facing=1))
    posed = timeline.robot_state_at(1.0)
    assert posed.action == "present"
    # The performer's facing turns the robot: a different yaw and
    # a different hand than the same cue facing the other way.
    timeline.set_performer_track(_still_track(facing=-1))
    posed_other = timeline.robot_state_at(1.0)
    assert posed_other.action == "present"
    assert posed.yaw_rad != pytest.approx(posed_other.yaw_rad, abs=0.05)
    assert math.dist(posed.hand_m, posed_other.hand_m) > 0.03


def test_moving_performer_is_tracked_across_the_span():
    timeline = _timeline("hold", duration=2.0)
    timeline.set_performer_track(_moving_track())
    early = timeline.robot_state_at(0.3)
    late = timeline.robot_state_at(1.7)
    assert early.action == "watch"
    assert late.action == "watch"
    # The hand follows the performer as they cross the frame.
    assert late.hand_m[0] > early.hand_m[0] + 0.05


def test_no_performer_track_behaviour_is_unchanged():
    timeline = _timeline("hold", duration=2.0)
    before = timeline.robot_state_at(1.0)
    timeline.set_performer_track(None)
    after = timeline.robot_state_at(1.0)
    assert timeline.performer_cues == []
    assert after == before
    assert after.action == "hold"
    # The gate-derived timeline (no segments, no performer) still
    # holds, releases and points exactly as before.
    gate = visuals.MachineTimeline.from_sim_track(
        [(0.0, 0.08, -0.6), (1.0, 0.0, -0.6), (2.0, -0.08, -0.6)], PARAMS
    )
    # A sim track releases at its first sample: the grip is shut
    # at the release instant, opens through it, then points.
    assert gate.robot_state_at(0.0).grip_open == pytest.approx(0.0)
    assert gate.robot_state_at(0.15).action == "release"
    assert gate.robot_state_at(1.0).action == "point"
    # A resting timeline holds forever.
    rest = visuals.MachineTimeline.rest(PARAMS)
    assert rest.robot_state_at(0.0).action == "hold"
    assert rest.robot_state_at(3600.0).action == "hold"
