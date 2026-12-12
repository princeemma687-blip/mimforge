"""Visualisation layer (next-stage plan, Stage 1): the living machine.

This module is the Qt-free half of the machine view. It turns
design parameters plus a performance track into *machine states*
(the view model), builds a render-oriented MuJoCo model of the
designed platform -- carriage, spool drum, release gate and the
suspended load, all actuated kinematically from those states --
and renders frames with MuJoCo's renderer when a GL backend is
available on the machine.

Nothing here steps physics: the motion comes from data the app
already trusts (the simulation track, or the retargeted
demonstration track), and this layer only *shows* it. The renderer
is driven kinematically, so the world-acceleration option is never
exercised and the model omits it entirely.

Generic by construction: inputs are ``GantryParameters`` and timed
tracks; outputs are states and pixels. If rendering is unavailable
(driver, frozen bundle, headless box), :func:`renderer_available`
says so and the UI falls back to the 2.5D canvas performance view
-- this module never raises at import time and never lets a
rendering failure escape into the shell.
"""

from __future__ import annotations

import bisect
import math
import os
import sys
import time
from dataclasses import dataclass, field

import numpy as np

from .design import GantryParameters

__all__ = [
    "ROBOT_ACTIONS",
    "VIEWS",
    "MachineRenderer",
    "MachineState",
    "MachineTimeline",
    "PartPlacement",
    "PerformerCue",
    "RobotLayout",
    "RobotState",
    "build_performer_cues",
    "frame_is_alive",
    "part_layout",
    "renderer_available",
    "robot_action_for_primitive",
    "robot_layout",
    "robot_outline",
    "robot_state_default",
    "solve_robot_pose",
]

#: Camera presets: name -> (azimuth_deg, elevation_deg).
VIEWS: dict[str, tuple[float, float]] = {
    "front": (90.0, -10.0),
    "side": (0.0, -8.0),
    "top": (90.0, -88.0),
}

_STATION_CLEARANCE_M = 0.02  # clear gap between the robot deck edge
# and the bench edge, metres -- part of the station rule in
# :func:`robot_layout`, never a magic number on its own.
_GATE_RAMP_S = 0.3  # seconds for the release gate to travel open
_REST_SWING_RAD = 0.30  # held displacement shown for a resting machine
_GESTURE_WINDOW_S = 1.2  # nominal phase window for open-ended actions
_LIFT_RISE_M = 0.18  # how far a lift raises the load clear, metres
_FACING_TURN_RAD = 0.30  # robot turn per unit of performer facing
_STILL_SPEED = 0.08  # performer centre speed (image units/s) = near-still
_PRESENT_MIN_S = 0.8  # a still beat at least this long reads as presenting


# ------------------------------------------------------------------ states


@dataclass(frozen=True)
class MachineState:
    """One instant of the machine, in metres and radians.

    ``carriage_x_m`` is the carriage centre along the beam (world
    X, 0 = beam centre); the pivot hangs under the carriage at the
    design's full height; the load sits ``length_m`` from the pivot
    at ``swing_rad`` from straight-down. ``gate_open`` is 0..1.
    """

    t_s: float
    carriage_x_m: float
    swing_rad: float
    length_m: float
    gate_open: float
    pivot_z_m: float

    @property
    def mass_x_m(self) -> float:
        return self.carriage_x_m + self.length_m * math.sin(self.swing_rad)

    @property
    def mass_z_m(self) -> float:
        return self.pivot_z_m - self.length_m * math.cos(self.swing_rad)


@dataclass
class MachineTimeline:
    """A sampled performance: machine states over time.

    Built from a track the app already produced; ``state_at``
    interpolates linearly between samples (angles included -- the
    tracks are densely sampled, so linear interpolation is the
    honest rendering of the data, not a smoothing of it).

    The timeline also carries the design it performs on and,
    optionally, the lesson's action segments -- the robot
    teacher's cue sheet (see :func:`robot_state_at`). Segments
    are ``(start_s, end_s, action)`` in track time, action one of
    :data:`ROBOT_ACTIONS`.
    """

    samples: list[MachineState] = field(default_factory=list)
    label: str = ""
    release_time_s: float = 0.0
    params: GantryParameters = field(default_factory=GantryParameters)
    action_segments: list[tuple[float, float, str]] = field(
        default_factory=list
    )
    #: The raw performer track dict, when a demonstration record
    #: carries one (see :func:`build_performer_cues`), and the cues
    #: derived from it. Empty / ``None`` means no performer track:
    #: the robot then behaves exactly as the lesson cues and the
    #: release govern it, unchanged.
    performer_track: dict | None = None
    performer_cues: list["PerformerCue"] = field(default_factory=list)

    # ---------------------------------------------------------- builders

    @classmethod
    def rest(cls, params: GantryParameters) -> "MachineTimeline":
        """The machine at rest, held at its gate: one still state."""
        low, high = params.suspension_range_mm
        state = MachineState(
            t_s=0.0,
            carriage_x_m=params.carriage_x_mm / 1000.0,
            swing_rad=_REST_SWING_RAD,
            length_m=(low + high) / 2000.0,
            gate_open=0.0,
            pivot_z_m=params.height_mm / 1000.0,
        )
        return cls(samples=[state, MachineState(**{**state.__dict__, "t_s": 1.0})],
                   label="AT REST — NO PERFORMANCE LOADED",
                   release_time_s=float("inf"), params=params)

    @classmethod
    def from_sim_track(
        cls,
        points: list[tuple[float, float, float]],
        params: GantryParameters,
    ) -> "MachineTimeline":
        """From a simulation track: (t, x, y) metres relative to the
        pivot, y negative downward (``SimResult.track_points``)."""
        if len(points) < 2:
            raise ValueError("a performance needs at least 2 track points")
        pivot_z = params.height_mm / 1000.0
        carriage_x = params.carriage_x_mm / 1000.0
        samples = []
        for t, x, y in points:
            samples.append(
                MachineState(
                    t_s=float(t),
                    carriage_x_m=carriage_x,
                    swing_rad=math.atan2(float(x), -float(y)),
                    length_m=math.hypot(float(x), float(y)),
                    gate_open=0.0,  # filled by _with_gate below
                    pivot_z_m=pivot_z,
                )
            )
        timeline = cls(samples=samples, label="SIMULATION TRACK",
                       release_time_s=samples[0].t_s, params=params)
        return timeline._with_gate()

    @classmethod
    def from_retarget_points(
        cls,
        points: list[tuple[float, float, float]],
        params: GantryParameters,
    ) -> "MachineTimeline":
        """From retargeted demonstration points: (t, x_mm, y_mm) in
        the machine frame -- x along the carriage travel, y the
        drop below the suspension range's top (``RetargetResult``).
        The carriage follows the recorded path's x; the load hangs
        at the recorded drop, so the tool point traces the path."""
        from .retarget import workspace_envelope

        if len(points) < 2:
            raise ValueError("a performance needs at least 2 track points")
        travel_mm, _drop_mm = workspace_envelope(params)
        low, high = params.suspension_range_mm
        pivot_z = params.height_mm / 1000.0
        samples = []
        for t, x_mm, y_mm in points:
            length_m = min(max(low + float(y_mm), low), high) / 1000.0
            samples.append(
                MachineState(
                    t_s=float(t),
                    carriage_x_m=(float(x_mm) - travel_mm / 2.0) / 1000.0,
                    swing_rad=0.0,
                    length_m=length_m,
                    gate_open=0.0,
                    pivot_z_m=pivot_z,
                )
            )
        timeline = cls(
            samples=samples,
            label="DEMONSTRATION TRACK — MACHINE FOLLOWING THE RECORDING",
            release_time_s=samples[0].t_s,
            params=params,
        )
        return timeline._with_gate()

    # ------------------------------------------------------------ access

    @property
    def duration_s(self) -> float:
        if not self.samples:
            return 0.0
        return max(0.0, self.samples[-1].t_s - self.samples[0].t_s)

    @property
    def start_s(self) -> float:
        return self.samples[0].t_s if self.samples else 0.0

    def _with_gate(self) -> "MachineTimeline":
        """Fill each sample's gate opening from the release time:
        shut before release, travelling for a short ramp, open
        after -- the release is an event, shown as one."""
        out = []
        for s in self.samples:
            if math.isinf(self.release_time_s):
                gate = 0.0
            else:
                frac = (s.t_s - self.release_time_s) / _GATE_RAMP_S
                gate = min(1.0, max(0.0, frac))
            out.append(MachineState(**{**s.__dict__, "gate_open": gate}))
        self.samples = out
        return self

    def state_at(self, t_s: float) -> MachineState:
        """The machine state at an absolute track time (clamped)."""
        if not self.samples:
            raise ValueError("empty timeline has no states")
        times = [s.t_s for s in self.samples]
        if t_s <= times[0]:
            return self.samples[0]
        if t_s >= times[-1]:
            return self.samples[-1]
        idx = bisect.bisect_right(times, t_s) - 1
        a, b = self.samples[idx], self.samples[idx + 1]
        span = b.t_s - a.t_s
        frac = 0.0 if span <= 0 else (t_s - a.t_s) / span

        def lerp(x: float, y: float) -> float:
            return x + (y - x) * frac

        return MachineState(
            t_s=float(t_s),
            carriage_x_m=lerp(a.carriage_x_m, b.carriage_x_m),
            swing_rad=lerp(a.swing_rad, b.swing_rad),
            length_m=lerp(a.length_m, b.length_m),
            gate_open=lerp(a.gate_open, b.gate_open),
            pivot_z_m=a.pivot_z_m,
        )

    # ---------------------------------------------------- robot teacher

    def _action_at(self, t_s: float) -> tuple[str, float]:
        """The robot teacher's action at ``t_s``, and the time the
        current action began. With lesson segments, the segment
        that owns the instant governs; without them, the machine's
        own release governs: hold the load until the release,
        release with the gate, then point at the reference
        position while the machine performs."""
        action, began, _end = self._segment_at(t_s)
        return action, began

    def _segment_at(self, t_s: float) -> tuple[str, float, float | None]:
        """(action, began, ends) for the lesson segment owning
        ``t_s``; ``ends`` is ``None`` for the gate-derived actions,
        whose timing the release itself defines."""
        for start, end, action in self.action_segments:
            if start <= t_s < end:
                return action, start, end
        if self.action_segments:
            start, end, action = self.action_segments[-1]
            return action, start, end
        if math.isinf(self.release_time_s):
            return "hold", self.start_s, None
        if t_s < self.release_time_s:
            return "hold", self.start_s, None
        if t_s < self.release_time_s + _GATE_RAMP_S:
            return "release", self.release_time_s, None
        return "point", self.release_time_s + _GATE_RAMP_S, None

    # -------------------------------------------------- performer cues

    def set_performer_track(self, track: dict | None) -> None:
        """Attach a demonstration's performer track (or clear it
        with ``None``) and rebuild the performer cues from it.
        See :func:`build_performer_cues` for what the track is --
        and is not."""
        self.performer_track = track
        self.performer_cues = build_performer_cues(track, self.duration_s)

    def _performer_cue_at(self, t_s: float) -> "PerformerCue | None":
        if not self.performer_cues:
            return None
        rel = float(t_s) - self.start_s
        for cue in self.performer_cues:
            if cue.start_s <= rel < cue.end_s:
                return cue
        return None

    def _performer_frame_at(self, rel_s: float) -> dict | None:
        """The performer frame nearest ``rel_s`` (track-relative
        seconds), or ``None`` when the track has no present frame
        near it."""
        if not self.performer_track:
            return None
        frames = [
            f for f in self.performer_track.get("frames", []) if f.get("present")
        ]
        if not frames:
            return None
        return min(frames, key=lambda f: abs(float(f.get("t", 0.0)) - rel_s))

    def robot_state_at(self, t_s: float) -> "RobotState":
        """The robot teacher's pose at ``t_s``: its hand target and
        grip follow the action the timeline calls for at that
        instant and the machine's own state -- holding the load
        where the load is, letting go as the release runs,
        pointing at the load's reference position while readings
        are taken, working at the carriage for adjustments, and
        standing watch while the machine performs.

        When the timeline carries performer cues (a demonstration
        record's performer track), the cues govern instead while
        they cover the instant: the robot presents / points while
        the performer is present and near-still, and tracks the
        performer with a watch posture while the performer moves,
        its facing turned by the performer's coarse facing. With
        no performer cues the behaviour is exactly the lesson /
        gate behaviour above."""
        state = self.state_at(t_s)
        layout = robot_layout(self.params)
        cue = self._performer_cue_at(t_s)
        if cue is not None:
            return self._performer_pose(t_s, state, layout, cue)
        action, began, seg_end = self._segment_at(t_s)
        # Phase through the current segment, 0..1, eased. For the
        # gate-derived actions the segment is open-ended and the
        # phase runs over a nominal gesture window.
        if seg_end is not None and seg_end > began:
            frac = (t_s - began) / (seg_end - began)
        else:
            frac = (t_s - began) / _GESTURE_WINDOW_S
        frac = min(1.0, max(0.0, frac))
        ease = frac * frac * (3.0 - 2.0 * frac)
        load = (state.mass_x_m, 0.0, state.mass_z_m)
        rest_target = (
            layout.shoulder_x_m + 0.04,
            layout.shoulder_y_m,
            layout.shoulder_z_m
            - layout.upper_arm_m
            - layout.forearm_m
            - layout.gripper_m
            + 0.05,
        )
        if action == "hold":
            target = load
            grip = 0.0
        elif action == "release":
            if self.action_segments:
                rfrac = (t_s - began) / _GATE_RAMP_S
            else:
                rfrac = state.gate_open
            rfrac = min(1.0, max(0.0, rfrac))
            held = self.state_at(began)
            start = (held.mass_x_m, 0.0, held.mass_z_m)
            back = (
                layout.shoulder_x_m + 0.06,
                layout.shoulder_y_m,
                layout.shoulder_z_m - 0.10,
            )
            target = tuple(
                a + (b - a) * rfrac for a, b in zip(start, back)
            )
            grip = rfrac
        elif action == "point":
            target = (
                state.carriage_x_m,
                0.0,
                state.pivot_z_m - state.length_m,
            )
            grip = 0.2
        elif action == "adjust":
            target = (
                state.carriage_x_m,
                0.0,
                state.pivot_z_m - 0.07,
            )
            grip = 0.45
        elif action == "lift":
            # Take the load's weight and raise it clear: the hand
            # starts on the load and rises steadily, grip closed.
            target = (
                load[0] + 0.04 * ease,
                0.0,
                load[2] + _LIFT_RISE_M * ease,
            )
            grip = 0.05 * (1.0 - ease)
        elif action == "place":
            # The inverse of lift: start raised, descend onto the
            # reference position, and only open the grip once the
            # load is set down.
            target = (
                load[0] + 0.04 * (1.0 - ease),
                0.0,
                load[2] + _LIFT_RISE_M * (1.0 - ease),
            )
            grip = 0.85 * min(1.0, max(0.0, (frac - 0.6) / 0.4))
        elif action == "tilt":
            # A pour-style arc: the hand lifts the load a little
            # and swings it through a tipping arc, then returns.
            # The render arm has no wrist-roll joint, so the tilt
            # is honestly carried by the hand's arc itself.
            arc = math.sin(math.pi * frac)
            target = (
                load[0] + 0.10 * arc,
                0.0,
                load[2] + 0.07 + 0.05 * arc,
            )
            grip = 0.05
        elif action == "press":
            # Down onto the work, hold the pressure, and lift off:
            # a full down-and-back stroke inside one segment.
            stroke = math.sin(math.pi * frac)
            anchor = (
                state.carriage_x_m,
                0.0,
                state.pivot_z_m - state.length_m,
            )
            target = (
                anchor[0],
                0.0,
                anchor[2] + 0.13 * (1.0 - stroke),
            )
            grip = 0.5 - 0.3 * stroke
        elif action == "present":
            # Two phases in one segment: first reach to the load,
            # then turn and present it toward the audience (the
            # robot's front, +Y, raised, grip easing open).
            present_at = (
                layout.shoulder_x_m - 0.10,
                layout.shoulder_y_m + 0.16,
                layout.shoulder_z_m + 0.05,
            )
            if frac < 0.5:
                p = frac / 0.5
                p = p * p * (3.0 - 2.0 * p)
                target = tuple(
                    a + (b - a) * p for a, b in zip(rest_target, load)
                )
                grip = 0.3 - 0.3 * p
            else:
                p = (frac - 0.5) / 0.5
                p = p * p * (3.0 - 2.0 * p)
                target = tuple(
                    a + (b - a) * p for a, b in zip(load, present_at)
                )
                grip = 0.35 * p
        else:  # watch / rest -- hand low at its side, attending
            target = rest_target
            grip = 0.3
        return solve_robot_pose(layout, target, grip, action)

    def _performer_pose(
        self,
        t_s: float,
        state: MachineState,
        layout: "RobotLayout",
        cue: "PerformerCue",
    ) -> "RobotState":
        """The robot's pose under one performer cue. The cue's
        action is performed like the same lesson action, then the
        whole target is turned around the shoulder by the
        performer's coarse facing, so the solved yaw, elbow and
        hand all follow the facing consistently. A moving
        performer (a ``watch`` cue) is tracked: the hand's target
        follows the performer's image position across the
        machine's span."""
        span_m = self.params.span_mm / 1000.0
        if cue.action == "watch":
            frame = self._performer_frame_at(t_s - self.start_s)
            cx = float(frame.get("cx", 0.5)) if frame else 0.5
            target = (
                (cx - 0.5) * span_m * 0.8,
                0.0,
                state.pivot_z_m - state.length_m * 0.6,
            )
            grip = 0.3
            action = "watch"
        elif cue.action == "present":
            target = (
                layout.shoulder_x_m - 0.10,
                layout.shoulder_y_m + 0.16,
                layout.shoulder_z_m + 0.05,
            )
            grip = 0.35
            action = "present"
        else:  # point -- at the reference position, as a reading beat
            target = (
                state.carriage_x_m,
                0.0,
                state.pivot_z_m - state.length_m,
            )
            grip = 0.2
            action = "point"
        if cue.facing:
            angle = cue.facing * _FACING_TURN_RAD
            sx, sy = layout.shoulder_x_m, layout.shoulder_y_m
            dx, dy = target[0] - sx, target[1] - sy
            cos_a, sin_a = math.cos(angle), math.sin(angle)
            target = (
                sx + dx * cos_a - dy * sin_a,
                sy + dx * sin_a + dy * cos_a,
                target[2],
            )
        return solve_robot_pose(layout, target, grip, action)


# ------------------------------------------------------------------ robot

#: The robot teacher's action vocabulary -- the generic verbs of
#: a teacher standing at a bench machine. Lesson steps speak in
#: motion primitives (``models.MotionPrimitiveType``); the map
#: below is the whole translation, and it names no apparatus.
ROBOT_ACTIONS = (
    "rest", "hold", "release", "point", "adjust", "watch",
    "lift", "place", "tilt", "press", "present",
)

_PRIMITIVE_ACTIONS = {
    "reach": "adjust",
    "grasp": "hold",
    "release": "release",
    "translate": "adjust",
    "hold": "hold",
    "oscillate": "watch",
    "read": "point",
    "pour": "tilt",
    "tilt": "tilt",
    "rotate": "adjust",
    "cut": "adjust",
    "lift": "lift",
    "raise": "lift",
    "place": "place",
    "put": "place",
    "lower": "place",
    "press": "press",
    "push": "press",
    "present": "present",
    "show": "present",
}


@dataclass(frozen=True)
class PerformerCue:
    """One beat of performer-driven robot performance.

    Times are seconds relative to the timeline's start. ``action``
    is one of :data:`ROBOT_ACTIONS` (``present`` / ``point`` /
    ``watch`` in practice); ``facing`` is the performer's coarse
    facing over the beat, -1 / 0 / +1."""

    start_s: float
    end_s: float
    action: str
    facing: int = 0


def build_performer_cues(
    track: dict | None, duration_s: float
) -> list[PerformerCue]:
    """Build robot performance cues from a demonstration record's
    performer track.

    Honest framing: the track is segmentation-derived -- per frame
    it carries only the performer's image position (``cx``/``cy``),
    extent (``w``/``h``), presence, and a coarse three-way facing.
    It is NOT a skeletal pose, and nothing here pretends otherwise:
    the cues use only presence, centre movement and facing.

    Rules: consecutive present frames are grouped by movement --
    a group whose centre moves at or above a small speed is a
    tracking beat (the robot watches, following the performer);
    a near-still group held for a while is a presenting beat;
    a shorter still group is a pointing beat. Absent frames make
    no cue -- the robot falls back to its lesson behaviour there.
    Cue times are clamped to ``duration_s``; an empty, malformed
    or absent track yields no cues at all."""
    if not track or not isinstance(track, dict):
        return []
    frames = [
        f for f in track.get("frames", [])
        if isinstance(f, dict) and f.get("present")
    ]
    if not frames:
        return []
    frames.sort(key=lambda f: float(f.get("t", 0.0)))
    try:
        fps = float(track.get("fps") or 0.0)
    except (TypeError, ValueError):
        fps = 0.0
    frame_dt = 1.0 / fps if fps > 0 else 0.1
    duration = max(0.0, float(duration_s))

    # Per-frame movement state: speed of the image centre between
    # this frame and the previous present frame.
    moving: list[bool] = [False]
    for prev, cur in zip(frames, frames[1:]):
        dt = float(cur.get("t", 0.0)) - float(prev.get("t", 0.0))
        dist = math.hypot(
            float(cur.get("cx", 0.5)) - float(prev.get("cx", 0.5)),
            float(cur.get("cy", 0.5)) - float(prev.get("cy", 0.5)),
        )
        speed = dist / dt if dt > 1e-9 else 0.0
        moving.append(speed >= _STILL_SPEED)
    if len(moving) > 1:
        moving[0] = moving[1]  # the first frame has no predecessor

    cues: list[PerformerCue] = []
    i = 0
    while i < len(frames):
        j = i
        while j + 1 < len(frames) and moving[j + 1] == moving[i]:
            j += 1
        group = frames[i:j + 1]
        start = float(group[0].get("t", 0.0))
        end = float(group[-1].get("t", 0.0)) + frame_dt
        if j + 1 < len(frames):
            end = min(end, float(frames[j + 1].get("t", end)))
        facings = [int(f.get("facing", 0)) for f in group]
        facing = max(set(facings), key=facings.count) if facings else 0
        facing = min(1, max(-1, facing))
        if moving[i]:
            action = "watch"
        elif end - start >= _PRESENT_MIN_S:
            action = "present"
        else:
            action = "point"
        start_c = min(max(start, 0.0), duration)
        end_c = min(max(end, 0.0), duration)
        if end_c > start_c:
            cues.append(PerformerCue(start_c, end_c, action, facing))
        i = j + 1
    return cues


def robot_action_for_primitive(name: str) -> str:
    """The robot action one motion primitive calls for. An
    unlisted primitive leaves the robot standing watch -- the
    honest default for an action it has no gesture for."""
    return _PRIMITIVE_ACTIONS.get(str(name).lower(), "watch")


@dataclass(frozen=True)
class RobotLayout:
    """The robot teacher's dimensions for one design, in metres.

    The robot is a constant of the app, not of any practical: the
    same figure stands at every machine, scaled to the bench it
    teaches at -- stationed at the machine's right-front corner,
    facing the machine, one arm long enough to hold the load at
    the design's mid suspension length.
    """

    station_x_m: float
    station_y_m: float
    height_m: float
    leg_height_m: float
    torso_base_m: float
    torso_height_m: float
    shoulder_x_m: float
    shoulder_y_m: float
    shoulder_z_m: float
    upper_arm_m: float
    forearm_m: float
    gripper_m: float


def robot_layout(params: GantryParameters) -> RobotLayout:
    """The robot teacher stationed at ``params``' machine.

    The station offset is NOT a fixed number: the robot's deck
    disc grows with the machine (its radius is 0.135 of the
    robot's height, which is 0.92 of the design height -- see
    :func:`mimforge.robot_model.robot_proportions`), so a fixed
    170 mm offset puts the deck over the bench on any machine
    taller than ~1369 mm. The station therefore stands half
    the span plus the deck radius plus a 20 mm clear gap from
    the bench edge: the base stands clear of the bench at
    every height, and the placement check in
    :mod:`mimforge.blueprint3d` never has to refuse a valid
    design for it. The 20 mm gap is a real clearance, not a
    touch: the deck edge stops 20 mm short of the bench edge.
    """
    params.validate()
    height = 0.92 * params.height_mm / 1000.0
    leg = 0.40 * height
    torso_h = 0.42 * height
    deck_radius_m = 0.135 * height
    station_x = (
        params.span_mm / 2000.0 + deck_radius_m + _STATION_CLEARANCE_M
    )
    station_y = 0.24
    return RobotLayout(
        station_x_m=station_x,
        station_y_m=station_y,
        height_m=height,
        leg_height_m=leg,
        torso_base_m=leg + 0.045,
        torso_height_m=torso_h,
        shoulder_x_m=station_x - 0.05,
        shoulder_y_m=station_y,
        shoulder_z_m=leg + torso_h - 0.04,
        upper_arm_m=0.30 * height,
        forearm_m=0.29 * height,
        gripper_m=0.055,
    )


@dataclass(frozen=True)
class RobotState:
    """One solved pose of the robot teacher.

    ``hand_m`` / ``elbow_m`` / ``shoulder_m`` are world-frame
    points (metres) every view draws from; ``yaw_rad`` /
    ``shoulder_rad`` / ``elbow_rad`` are the render model's joint
    angles that produce exactly those points; ``grip_open`` is
    0 (closed on the load) .. 1 (fully open).
    """

    action: str
    grip_open: float
    hand_m: tuple[float, float, float]
    elbow_m: tuple[float, float, float]
    shoulder_m: tuple[float, float, float]
    yaw_rad: float
    shoulder_rad: float
    elbow_rad: float


def _wrap_angle(angle: float) -> float:
    while angle > math.pi:
        angle -= 2 * math.pi
    while angle < -math.pi:
        angle += 2 * math.pi
    return angle


def solve_robot_pose(
    layout: RobotLayout,
    target: tuple[float, float, float],
    grip_open: float,
    action: str,
) -> RobotState:
    """Solve the two-link arm (plus station yaw) for a hand
    target. Unreachable targets are clamped along their own
    direction to the arm's full reach -- the hand goes as far
    toward the target as the arm honestly can, which is what
    pointing at a distant reference looks like. The elbow always
    trails behind the reach (the natural teaching arm), never
    folds forward through the machine."""
    sx, sy, sz = layout.shoulder_x_m, layout.shoulder_y_m, layout.shoulder_z_m
    dx, dy, dz = (
        float(target[0]) - sx,
        float(target[1]) - sy,
        float(target[2]) - sz,
    )
    rho = math.hypot(dx, dy)
    dist = math.hypot(rho, dz)
    # The hand the solver places is the grasp point: the forearm
    # plus the gripper that ends it, so a holding hand closes on
    # the target itself, not a gripper-length short of it.
    l1, l2 = layout.upper_arm_m, layout.forearm_m + layout.gripper_m
    if dist < 1e-9:
        dx, dy, dz, rho, dist = -1.0, 0.0, 0.0, 1.0, 1.0
    yaw = math.atan2(-dy, -dx)
    reach = min(max(dist, abs(l1 - l2) + 1e-4), (l1 + l2) * 0.999)
    scale = reach / dist
    hand = (sx + dx * scale, sy + dy * scale, sz + dz * scale)
    # In the arm's plane: forward along the reach, up is +Z. The
    # pitch of a link is measured from straight-down, the render
    # model's rest direction.
    fwd = reach * rho / dist
    up = reach * dz / dist
    theta_t = math.atan2(fwd, -up)
    cos_beta = (l1 * l1 + reach * reach - l2 * l2) / (2 * l1 * reach)
    beta = math.acos(min(1.0, max(-1.0, cos_beta)))

    def elbow_for(theta1: float) -> tuple[float, float]:
        return (l1 * math.sin(theta1), -l1 * math.cos(theta1))

    cand_a = elbow_for(theta_t - beta)
    cand_b = elbow_for(theta_t + beta)
    # The trailing elbow: the candidate whose elbow sits further
    # back along the reach direction.
    if cand_a[0] <= cand_b[0]:
        theta1, elbow_plane = theta_t - beta, cand_a
    else:
        theta1, elbow_plane = theta_t + beta, cand_b
    theta2 = math.atan2(
        fwd - elbow_plane[0], -(up - elbow_plane[1])
    )
    ux, uy = (dx / rho, dy / rho) if rho > 1e-9 else (-1.0, 0.0)
    elbow = (
        sx + ux * elbow_plane[0],
        sy + uy * elbow_plane[0],
        sz + elbow_plane[1],
    )
    return RobotState(
        action=action,
        grip_open=min(1.0, max(0.0, float(grip_open))),
        hand_m=hand,
        elbow_m=elbow,
        shoulder_m=(sx, sy, sz),
        yaw_rad=yaw,
        shoulder_rad=theta1,
        elbow_rad=_wrap_angle(theta2 - theta1),
    )


def robot_state_default(params: GantryParameters) -> RobotState:
    """The robot at rest beside a design: standing watch, hand
    low at its side. The pose renderers use when no timeline
    governs the instant."""
    layout = robot_layout(params)
    target = (
        layout.shoulder_x_m + 0.04,
        layout.shoulder_y_m,
        layout.shoulder_z_m
        - layout.upper_arm_m
        - layout.forearm_m
        - layout.gripper_m
        + 0.05,
    )
    return solve_robot_pose(layout, target, 0.3, "rest")


def robot_outline(
    layout: RobotLayout, pose: RobotState, plane: str = "front"
) -> dict:
    """The robot as drafting geometry in one plane (metres):
    body rectangles, the arm as a jointed polyline through
    the solved shoulder / elbow / hand points, and the
    gripper as two prongs at the hand. The Qt elevations, the
    canvas fallback and the dossier's SVG all draw from this
    one description, so the robot is the same figure
    everywhere.

    ``plane`` is "front" (X-Z, the default -- the view the
    drawing sheet and the dossier's robot figure use) or
    "side" (Y-Z, the profile: the rest arm, which hangs on
    the +Y side and hides behind the torso in the front
    plane, shows in full). The body rectangles' sizes come
    from :func:`mimforge.robot_model.robot_proportions` in
    both planes -- the torso is 0.082 of the robot's height
    wide in X and 0.087 in Y, the head 0.064 by 0.067 -- never
    a hardcoded width that drifts from the model. The six
    ``rects`` and the eight ``circles`` keep exactly their
    old meanings (the tests pin both counts); the pads, the
    battery, the thick arm segments, the rest arm, the
    gearbox housings, the servo-lead cable and the part
    labels travel in their own keys, so a caller that only
    reads ``rects`` / ``circles`` / ``arm`` / ``gripper`` /
    ``visor`` sees the figure it always saw.
    The visor is a face symbol, not a projection: it is the
    visor's own Y-by-Z size from the proportions, centred on
    the head's -X edge. In the side plane there is no visor
    to draw -- the face is edge-on there -- so ``visor`` is
    None, and the eyes and chest light stay as the dots they
    are (the eyes are separated in Y, so the profile shows
    both; the chest light sits on the torso's centre line).
    """
    # Local import: robot_model imports this module, so the
    # shared proportions are fetched at call time, not load time.
    from .robot_model import robot_proportions

    if plane not in ("front", "side"):
        raise ValueError(
            f"unknown outline plane: {plane!r} (expected 'front' or 'side')"
        )
    p = robot_proportions(layout)
    sx = layout.station_x_m
    sy = layout.station_y_m
    # The horizontal axis: design X in the front plane,
    # design Y in the profile.
    haxis = 0 if plane == "front" else 1
    sh = sx if plane == "front" else sy
    leg = layout.leg_height_m
    torso_base = layout.torso_base_m
    torso_top = torso_base + layout.torso_height_m
    head_bottom = layout.height_m - 0.0875
    pelvis_x, pelvis_y, pelvis_h = p["pelvis_size_m"]
    torso_x, torso_y, _torso_z = p["torso_size_m"]
    head_x, head_y, head_z = p["head_size_m"]
    pelvis_w = pelvis_x if plane == "front" else pelvis_y
    torso_w = torso_x if plane == "front" else torso_y
    head_w = head_x if plane == "front" else head_y
    rects = [
        # (centre_h, centre_z, width, height, kind) -- the wheeled
        # base: a deck disc and the pedestal column, not a legs
        # block (the wheels themselves are circles, below).
        (sh, p["deck_centre_z_m"], 2.0 * p["deck_radius_m"],
         p["deck_height_m"], "deck"),
        (sh, p["pedestal_centre_z_m"], 2.0 * p["pedestal_radius_m"],
         p["pedestal_height_m"], "column"),
        (sh, leg + pelvis_h / 2.0, pelvis_w, pelvis_h, "pelvis"),
        (sh, (torso_base + torso_top) / 2, torso_w,
         layout.torso_height_m, "torso"),
        (sh, (torso_top + head_bottom) / 2, 2.0 * p["neck_radius_m"],
         p["neck_height_m"], "neck"),
        (sh, p["head_centre_z_m"], head_w, head_z, "head"),
    ]
    hx, hy, hz = pose.hand_m
    spread = 0.006 + 0.014 * pose.grip_open
    if plane == "front":
        gripper = [
            ((hx - spread, hz + 0.012), (hx - spread, hz - 0.034)),
            ((hx + spread, hz + 0.012), (hx + spread, hz - 0.034)),
        ]
        arm = [
            (pose.shoulder_m[0], pose.shoulder_m[2]),
            (pose.elbow_m[0], pose.elbow_m[2]),
            (hx, hz),
        ]
    else:
        gripper = [
            ((hy - spread, hz + 0.012), (hy - spread, hz - 0.034)),
            ((hy + spread, hz + 0.012), (hy + spread, hz - 0.034)),
        ]
        arm = [
            (pose.shoulder_m[1], pose.shoulder_m[2]),
            (pose.elbow_m[1], pose.elbow_m[2]),
            (hy, hz),
        ]
    head_cz = p["head_centre_z_m"]
    eye_r = p["eye_diameter_m"] / 2.0
    eye_dx = p["eye_separation_m"] / 2.0
    chest_z = torso_base + 0.55 * layout.torso_height_m
    chest_x = sx - p["torso_size_m"][0] / 2.0 - p["chest_panel_size_m"][0] / 2.0
    circles = [
        # (centre_h, centre_z, radius, kind)
        (pose.shoulder_m[haxis], pose.shoulder_m[2],
         p["shoulder_radius_m"], "shoulder"),
        (pose.elbow_m[haxis], pose.elbow_m[2],
         p["elbow_radius_m"], "elbow"),
        (hx if plane == "front" else hy, hz, p["wrist_radius_m"], "wrist"),
        (sh - eye_dx, head_cz, eye_r, "eye"),
        (sh + eye_dx, head_cz, eye_r, "eye"),
        (chest_x if plane == "front" else sh, chest_z,
         p["chest_light_diameter_m"] / 2.0, "chest_light"),
        # The Y-axis wheels project to circles in the front plane;
        # both wheels share this centre and radius. In the profile
        # they separate along Y, one per wheel.
        (sh, p["wheel_radius_m"], p["wheel_radius_m"], "wheel"),
        (sh, p["wheel_radius_m"], p["wheel_radius_m"], "wheel"),
    ]
    if plane == "side":
        circles[6] = (
            sy - p["wheel_track_m"] / 2.0,
            p["wheel_radius_m"], p["wheel_radius_m"], "wheel",
        )
        circles[7] = (
            sy + p["wheel_track_m"] / 2.0,
            p["wheel_radius_m"], p["wheel_radius_m"], "wheel",
        )
    # The visor, from its own proportions: Y-by-Z size, centred
    # on the head's -X edge. None in the profile -- the face is
    # edge-on there, so there is no visor to draw.
    visor_x, visor_y, visor_z = p["visor_size_m"]
    if plane == "front":
        visor = (
            sx - head_x / 2.0,
            head_cz,
            visor_y,
            visor_z,
        )
    else:
        visor = None
    # -- the new parts, in their own keys. The pads: two
    #    rectangles in this plane (front/rear in X, left/right
    #    in Y), sitting on the floor at the deployed rectangle's
    #    corners. The battery: the box low in the base.
    pad_sx, pad_sy, pad_sz = p["pad_size_m"]
    if plane == "front":
        pad_half = p["pad_half_x_m"]
        pad_centres = (
            sx - (pad_half - pad_sx / 2.0),
            sx + (pad_half - pad_sx / 2.0),
        )
        pad_w = pad_sx
    else:
        pad_half = p["pad_half_y_m"]
        pad_centres = (
            sy - (pad_half - pad_sy / 2.0),
            sy + (pad_half - pad_sy / 2.0),
        )
        pad_w = pad_sy
    pads = [
        (centre, p["pad_centre_z_m"], pad_w, pad_sz)
        for centre in pad_centres
    ]
    battery_size = p["battery_size_m"]
    battery = (
        sh,
        p["battery_centre_z_m"],
        battery_size[haxis],
        battery_size[2],
    )
    # -- the arm as thick segments, not a 2 px line: the
    #    upper arm and forearm at their own radii from the
    #    proportions, and the rest arm hanging on the +Y side.
    arm_segments = [
        (
            arm[0][0], arm[0][1], arm[1][0], arm[1][1],
            p["upper_arm_radius_m"],
        ),
        (
            arm[1][0], arm[1][1], arm[2][0], arm[2][1],
            p["forearm_radius_m"],
        ),
    ]
    rest_y = sy + torso_y / 2.0 + p["rest_arm_cap_radius_m"] * 0.6
    rest_shoulder_z = float(layout.shoulder_z_m)
    rest_elbow_z = rest_shoulder_z - 0.90 * float(layout.upper_arm_m)
    rest_hand_z = (
        float(layout.leg_height_m) + 0.40 * p["pelvis_height_m"]
    )
    if plane == "front":
        rest_arm = [
            (sx, rest_shoulder_z),
            (sx, rest_elbow_z),
            (sx, rest_hand_z),
        ]
    else:
        rest_arm = [
            (rest_y, rest_shoulder_z),
            (rest_y, rest_elbow_z),
            (rest_y, rest_hand_z),
        ]
    # -- the joint gearboxes: squares on their joints, the
    #    machined housings the servos drive through (the
    #    housing is what you see from the front -- the copper
    #    motor body sits inside it). The shoulder gearbox
    #    never moves; the elbow and wrist gearboxes ride the arm.
    gearbox = 1.35
    servo_rects = [
        (
            pose.shoulder_m[haxis], pose.shoulder_m[2],
            p["shoulder_servo_diameter_m"] * gearbox, "shoulder gearbox",
        ),
        (
            pose.elbow_m[haxis], pose.elbow_m[2],
            p["elbow_servo_diameter_m"] * gearbox, "elbow gearbox",
        ),
        (
            hx if plane == "front" else hy, hz,
            p["wrist_servo_diameter_m"] * gearbox, "wrist gearbox",
        ),
    ]
    # -- the servo leads: one run from the controller to the
    #    shoulder, then one clipped alongside the arm, offset
    #    off the arm's centreline (the offset's Z component
    #    shows in both planes, its Y component only in the
    #    profile). Two polylines, in the plane's own (h, z).
    off = p["cable_offset_m"]
    off_h = 0.0 if plane == "front" else off[1]
    off_z = off[2]
    ctrl_h = (
        sx + torso_x / 2.0 + p["controller_size_m"][0] / 2.0
        if plane == "front" else sy
    )
    ctrl_z = torso_base + 0.55 * layout.torso_height_m
    cable = [
        [
            (ctrl_h, ctrl_z),
            (arm[0][0] + off_h, arm[0][1] + off_z),
        ],
        [
            (arm[0][0] + off_h, arm[0][1] + off_z),
            (arm[1][0] + off_h, arm[1][1] + off_z),
            (arm[2][0] + off_h, arm[2][1] + off_z),
        ],
    ]
    # -- part labels: (text, anchor_h, anchor_z, anchor) --
    #    "start" draws the text right of the anchor, "end"
    #    left of it, so each label sits in the empty space
    #    beside its part instead of across the figure.
    hand_h = hx if plane == "front" else hy
    pad_rear = pad_centres[1] + pad_w / 2.0
    labels = [
        ("HEAD", sh + head_w / 2.0 + 0.01, head_cz, "start"),
        (
            "GEARBOX",
            pose.shoulder_m[haxis]
            - p["shoulder_servo_diameter_m"] * 1.35 / 2.0 - 0.01,
            pose.shoulder_m[2],
            "end",
        ),
        (
            "PANEL",
            (chest_x - 0.01) if plane == "front" else (sh - 0.06),
            chest_z,
            "end",
        ),
        ("BATTERY", sh + p["deck_radius_m"] + 0.01,
         p["battery_centre_z_m"], "start"),
        ("PAD", pad_rear + 0.01, p["pad_centre_z_m"], "start"),
        ("GRIPPER", hand_h + 0.02, hz - 0.05, "start"),
    ]
    return {
        "rects": rects,
        "circles": circles,
        "arm": arm,
        "gripper": gripper,
        "visor": visor,
        "height_m": layout.height_m,
        "station_x_m": sx,
        "station_y_m": sy,
        "action": pose.action,
        "plane": plane,
        "pads": pads,
        "battery": battery,
        "arm_segments": arm_segments,
        "rest_arm": rest_arm,
        "servo_rects": servo_rects,
        "cable": cable,
        "labels": labels,
    }


# ------------------------------------------------------------------ layout


@dataclass(frozen=True)
class PartPlacement:
    """Where one designed part sits, assembled and exploded.

    Centres and sizes in millimetres, in the design's own frame
    (X span, Y depth, Z up). ``exploded_center_mm`` separates the
    parts along plain mechanical directions so the internals view
    can show the machine taken apart with every part labelled.
    """

    part_id: str
    name: str
    center_mm: tuple[float, float, float]
    size_mm: tuple[float, float, float]
    exploded_center_mm: tuple[float, float, float]


def part_layout(
    params: GantryParameters, end_effector: str | None = None,
    *, include_suspended_load: bool = True,
) -> list[PartPlacement]:
    """Placements for the platform's parts, mirroring the solids
    ``design.build_gantry`` fuses (same ids, same names, same
    centres) -- the internals view draws from this, so what it
    labels is what the CAD and the materials list contain.

    ``end_effector`` is the fitted hardware's own: a servo
    gate or a clamp replaces the spool drum and release gate,
    so those two placements are left out exactly as
    ``build_gantry`` leaves the solids out. With no end
    effector stated the layout is exactly what it was before,
    so existing callers are unaffected.

    ``include_suspended_load`` is False for a machine whose
    practical hangs no suspended load: the spool drum and
    release gate are the pendulum release mechanism, so they
    leave the layout with the CAD parts. True (the default)
    keeps the pendulum layout exactly as before."""
    from .design import uses_spool_drum

    params.validate()
    s = params.section_mm
    half_span = params.span_mm / 2.0
    upright_x = half_span - s / 2.0
    h = params.height_mm
    spool_z = h - params.carriage_height_mm - params.spool_radius_mm
    gate_z = spool_z - params.spool_radius_mm - 10.0
    cx = params.carriage_x_mm
    spread = 90.0  # mm of separation in the exploded presentation

    def placed(pid, name, center, size, explode):
        ex = tuple(c + e for c, e in zip(center, explode))
        return PartPlacement(pid, name, center, size, ex)

    parts = [
        placed("upright_left", "Upright, left",
               (-upright_x, 0, h / 2), (s, s, h), (-spread, 0, 0)),
        placed("upright_right", "Upright, right",
               (upright_x, 0, h / 2), (s, s, h), (spread, 0, 0)),
        placed("top_beam", "Top beam",
               (0, 0, h + s / 2), (params.span_mm, s, s), (0, 0, spread)),
        placed("foot_left", "Base foot, left",
               (-upright_x, 0, params.foot_height_mm / 2),
               (s, params.base_depth_mm, params.foot_height_mm),
               (-spread, 0, -spread / 2)),
        placed("foot_right", "Base foot, right",
               (upright_x, 0, params.foot_height_mm / 2),
               (s, params.base_depth_mm, params.foot_height_mm),
               (spread, 0, -spread / 2)),
        placed("carriage", "Travelling carriage",
               (cx, 0, h - params.carriage_height_mm / 2),
               (params.carriage_width_mm, s, params.carriage_height_mm),
               (0, spread, spread / 2)),
    ]
    if uses_spool_drum(end_effector) and include_suspended_load:
        parts += [
            placed("spool_drum", "Spool drum",
                   (cx, 0, spool_z),
                   (params.spool_length_mm, params.spool_radius_mm * 2,
                    params.spool_radius_mm * 2),
                   (0, 2 * spread, spread / 2)),
            placed("release_gate", "Release gate",
                   (cx, 0, gate_z), (30, 20, 20),
                   (0, 3 * spread, spread / 2)),
        ]
    parts.append(
        placed("sensor_bracket", "Sensor bracket",
               (half_span - s - 5, 0, h / 2), (10, s, 80),
               (2 * spread, 0, 0)),
    )
    return parts


# ------------------------------------------------------------------ render


def _ensure_gl_backend() -> None:
    """Backstop for the GL backend choice: the real selection
    happens in the package init (it must precede any MuJoCo
    import); this only mirrors it for a caller that somehow
    reaches the renderer first. Headless Linux prefers EGL --
    see the package init for why OSMesa is frozen-unsafe."""
    if os.environ.get("MUJOCO_GL"):
        return
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        if getattr(sys, "frozen", False):
            try:
                import ctypes

                ctypes.CDLL("libEGL.so.1")
                os.environ["MUJOCO_GL"] = "egl"
            except OSError:
                pass
        else:
            os.environ["MUJOCO_GL"] = "osmesa"


_RENDER_XML = """<mujoco model="mimforge_machine_view">
  <option timestep="0.001"/>
  <visual>
    <headlight diffuse="0.55 0.55 0.55" ambient="0.35 0.35 0.35"
               specular="0.35 0.35 0.35"/>
    <rgba haze="0.12 0.14 0.18 1"/>
    <quality shadowsize="1024" offsamples="2"/>
    <map shadowclip="0.6"/>
  </visual>
  <asset>
    <texture name="ground_grid" type="2d" builtin="checker"
             rgb1="0.085 0.085 0.095" rgb2="0.125 0.125 0.14"
             width="256" height="256" mark="edge"
             markrgb="0.19 0.19 0.21"/>
    <material name="ground" texture="ground_grid" texrepeat="8 8"
              texuniform="true" specular="0.12"
              shininess="0.15"/>
    <material name="bench" rgba="0.13 0.14 0.16 1"
              specular="0.25" shininess="0.3"/>
    <material name="steel" rgba="0.42 0.46 0.52 1"
              specular="0.65" shininess="0.6"/>
    <material name="steel_dark" rgba="0.36 0.39 0.44 1" specular="0.5" shininess="0.45"/>
    <material name="steel_light" rgba="0.55 0.58 0.62 1" specular="0.7" shininess="0.65"/>
    <material name="teal" rgba="0.0 0.55 0.65 1"
              specular="0.55" shininess="0.5"/>
    <material name="brass" rgba="0.75 0.6 0.25 1"
              specular="0.85" shininess="0.8"/>
    <material name="red" rgba="0.85 0.3 0.2 1"
              specular="0.45" shininess="0.4"/>
    <material name="line_mat" rgba="0.8 0.8 0.8 1"
              specular="0.3" shininess="0.3"/>
    <material name="cyan_glow" rgba="0.0 0.898 1.0 1"
              specular="0.4" shininess="0.4" emission="0.3"/>
    <!-- Robot materials, mapped 1:1 from robot_model.ROBOT_COLOURS
         (the ONE robot definition): robot_body = body #7d8791,
         robot_dark = body_dark #23262c, robot_panel = panel
         #0094a8, cyan_glow = accent #00e5ff, robot_joint = joint
         #4a5158, robot_gripper = gripper #d94d33. -->
    <material name="robot_body" rgba="0.490 0.529 0.569 1"
              specular="0.65" shininess="0.6"/>
    <material name="robot_dark" rgba="0.137 0.149 0.173 1"
              specular="0.5" shininess="0.45"/>
    <material name="robot_panel" rgba="0.0 0.580 0.659 1"
              specular="0.55" shininess="0.5"/>
    <material name="robot_joint" rgba="0.290 0.318 0.345 1"
              specular="0.6" shininess="0.55"/>
    <material name="robot_gripper" rgba="0.851 0.302 0.200 1"
              specular="0.45" shininess="0.4"/>
{apparatus_materials}  </asset>
  <worldbody>
    <light name="key_light" pos="0.8 -0.9 1.6" dir="-0.3 0.35 -1"
           diffuse="0.75 0.73 0.70" specular="0.3 0.3 0.3"
           castshadow="true"/>
    <light name="fill_light" pos="-0.9 0.7 1.1" dir="0.4 -0.3 -1"
           diffuse="0.30 0.32 0.36" specular="0.1 0.1 0.1"
           castshadow="false"/>
    <geom type="plane" size="4 4 0.1" pos="0 0 -0.021" material="ground"/>
    <geom type="box" size="{bench_half_x} 0.26 0.01" pos="0 0 -0.01"
          material="bench"/>
    <geom type="box" size="{section_half} {section_half} {upright_half_height}"
          pos="{upright_x} 0 {upright_half_height}" material="steel"/>
    <geom type="box" size="{section_half} {section_half} {upright_half_height}"
          pos="-{upright_x} 0 {upright_half_height}" material="steel"/>
    <geom type="box" size="{section_half} {base_half_depth} {foot_half_height}"
          pos="{upright_x} 0 {foot_half_height}" material="steel_dark"/>
    <geom type="box" size="{section_half} {base_half_depth} {foot_half_height}"
          pos="-{upright_x} 0 {foot_half_height}" material="steel_dark"/>
    <geom type="box" size="{beam_half} {section_half} {section_half}"
          pos="0 0 {beam_z}" material="steel"/>
    <geom type="box" size="0.005 {section_half} 0.04"
          pos="{sensor_x} 0 {sensor_z}" material="steel_light"/>
    <body pos="{carriage_x} 0 0">
      <joint name="carriage_x" type="slide" axis="1 0 0"
             range="-{travel_half} {travel_half}"/>
      <geom type="box"
            size="{carriage_half_x} {section_half} {carriage_half_height}"
            pos="0 0 {carriage_z}" material="teal"/>
      <body pos="0 0 {spool_z}">
        <joint name="spool_rot" type="hinge" axis="0 1 0"/>
{spool_geom}      </body>
      <body pos="0 0 {gate_z}">
        <joint name="gate_x" type="slide" axis="1 0 0" range="0 0.06"/>
{gate_geom}      </body>
      <body pos="0 0 {pivot_z}">
        <joint name="swing" type="hinge" axis="0 1 0" range="-1.2 1.2"/>
{suspension_geoms}      </body>
    </body>
    <body name="robot" pos="{robot_x} {robot_y} 0">
      <!-- Wheeled base, from robot_proportions: two Y-axis wheels
           (cylinders rolled 90 degrees about X), hub caps where
           the old feet stood, a deck disc and a pedestal column
           (the old leg boxes slimmed to twin struts around it). -->
      <geom name="robot_wheel_left" type="cylinder"
            size="{robot_wheel_radius} {robot_wheel_half_width}"
            pos="0 {robot_wheel_track_half} {robot_wheel_radius}"
            quat="0.7071068 0.7071068 0 0" material="robot_dark"/>
      <geom name="robot_wheel_right" type="cylinder"
            size="{robot_wheel_radius} {robot_wheel_half_width}"
            pos="0 -{robot_wheel_track_half} {robot_wheel_radius}"
            quat="0.7071068 0.7071068 0 0" material="robot_dark"/>
      <geom name="robot_foot_l" type="cylinder"
            size="{robot_hub_radius} {robot_hub_half_width}"
            pos="0 {robot_wheel_track_half} {robot_wheel_radius}"
            quat="0.7071068 0.7071068 0 0" material="robot_joint"/>
      <geom name="robot_foot_r" type="cylinder"
            size="{robot_hub_radius} {robot_hub_half_width}"
            pos="0 -{robot_wheel_track_half} {robot_wheel_radius}"
            quat="0.7071068 0.7071068 0 0" material="robot_joint"/>
      <geom name="robot_base_deck" type="cylinder"
            size="{robot_deck_radius} {robot_deck_half_height}"
            pos="0 0 {robot_deck_centre_z}" material="robot_body"/>
      <geom name="robot_column" type="cylinder"
            size="{robot_pedestal_radius} {robot_pedestal_half}"
            pos="0 0 {robot_pedestal_centre_z}" material="robot_dark"/>
      <geom name="robot_leg_l" type="cylinder"
            size="{robot_strut_radius} {robot_pedestal_half}"
            pos="0 {robot_strut_y} {robot_pedestal_centre_z}"
            material="robot_dark"/>
      <geom name="robot_leg_r" type="cylinder"
            size="{robot_strut_radius} {robot_pedestal_half}"
            pos="0 -{robot_strut_y} {robot_pedestal_centre_z}"
            material="robot_dark"/>
      <geom name="robot_pelvis" type="box"
            size="{robot_pelvis_half_x} {robot_pelvis_half_y} {robot_pelvis_half_z}"
            pos="0 0 {robot_pelvis_z}" material="robot_body"/>
      <geom name="robot_torso" type="box"
            size="{robot_torso_half_x} {robot_torso_half_y} {robot_torso_half}"
            pos="0 0 {robot_torso_z}" material="robot_body"/>
      <geom name="robot_chest" type="box"
            size="{robot_chest_half_x} {robot_chest_half_y} {robot_chest_half_z}"
            pos="{robot_chest_x} 0 {robot_chest_z}" material="robot_panel"/>
      <geom name="robot_chest_light" type="cylinder"
            size="{robot_chest_light_radius} {robot_chest_light_half}"
            pos="{robot_chest_light_x} 0 {robot_chest_z}"
            quat="0.7071068 0 0.7071068 0" material="cyan_glow"/>
      <geom name="robot_neck" type="cylinder"
            size="{robot_neck_radius} {robot_neck_half}"
            pos="0 0 {robot_neck_z}" material="robot_dark"/>
      <geom name="robot_head" type="box"
            size="{robot_head_half_x} {robot_head_half_y} {robot_head_half_z}"
            pos="0 0 {robot_head_z}" material="robot_body"/>
      <geom name="robot_visor" type="box"
            size="{robot_visor_half_x} {robot_visor_half_y} {robot_visor_half_z}"
            pos="{robot_visor_x} 0 {robot_head_z}" material="cyan_glow"/>
      <geom name="robot_eye_left" type="sphere" size="{robot_eye_radius}"
            pos="{robot_eye_x} {robot_eye_half_sep} {robot_head_z}"
            material="cyan_glow"/>
      <geom name="robot_eye_right" type="sphere" size="{robot_eye_radius}"
            pos="{robot_eye_x} -{robot_eye_half_sep} {robot_head_z}"
            material="cyan_glow"/>
      <geom name="robot_antenna" type="cylinder"
            size="{robot_antenna_radius} {robot_antenna_half}"
            pos="{robot_antenna_x} 0 {robot_antenna_z}"
            material="robot_dark"/>
      <geom name="robot_antenna_tip" type="sphere"
            size="{robot_antenna_tip_radius}"
            pos="{robot_antenna_x} 0 {robot_antenna_tip_z}"
            material="cyan_glow"/>
      <body name="robot_arm_yaw" pos="{robot_shoulder_rel_x} 0 {robot_shoulder_z}">
        <joint name="robot_yaw" type="hinge" axis="0 0 1"/>
        <inertial pos="0 0 -0.05" mass="0.05"
                  diaginertia="0.001 0.001 0.001"/>
        <body name="robot_arm_pitch">
          <joint name="robot_shoulder" type="hinge" axis="0 1 0"
                 range="-2.6 2.6"/>
          <geom name="robot_shoulder_joint" type="sphere"
                size="{robot_shoulder_radius}" pos="0 0 0"
                material="robot_joint"/>
          <geom name="robot_upper_arm" type="capsule"
                size="{robot_upper_arm_radius} {robot_l1_half}"
                pos="0 0 -{robot_l1_half}" material="robot_body"/>
          <body name="robot_forearm" pos="0 0 -{robot_l1}">
            <joint name="robot_elbow" type="hinge" axis="0 1 0"
                   range="-2.8 2.8"/>
            <geom name="robot_elbow_joint" type="sphere"
                  size="{robot_elbow_radius}" pos="0 0 0"
                  material="robot_joint"/>
            <geom name="robot_forearm_geom" type="capsule"
                  size="{robot_forearm_radius} {robot_l2_half}"
                  pos="0 0 -{robot_l2_half}" material="robot_body"/>
            <geom name="robot_gripper_base" type="box"
                  size="{robot_palm_half_x} {robot_palm_half_y} {robot_palm_half_z}"
                  pos="0 0 -{robot_grip_base_z}" material="robot_gripper"/>
            <geom name="robot_finger_fixed" type="box"
                  size="{robot_prong_half_x} {robot_prong_half_y} {robot_prong_half_z}"
                  pos="0 0.014 -{robot_finger_z}" material="robot_gripper"/>
            <body name="robot_finger" pos="0 -0.014 -{robot_l2}">
              <joint name="robot_grip" type="slide" axis="0 1 0"
                     range="-0.02 0"/>
              <geom name="robot_finger_geom" type="box"
                    size="{robot_prong_half_x} {robot_prong_half_y} {robot_prong_half_z}"
                    pos="0 0 -{robot_prong_half_z}" material="robot_gripper"/>
            </body>
          </body>
        </body>
      </body>
    </body>
{apparatus_geoms}  </worldbody>
</mujoco>"""

# qpos layout of the render model, in XML body order: the machine's
# four actuated axes, then the robot teacher's four.
_Q_CARRIAGE, _Q_SPOOL, _Q_GATE, _Q_SWING = 0, 1, 2, 3
_Q_ROBOT_YAW, _Q_ROBOT_SHOULDER, _Q_ROBOT_ELBOW, _Q_ROBOT_GRIP = 4, 5, 6, 7


def build_render_xml(
    params: GantryParameters,
    *,
    length_m: float,
    apparatus=None,
    include_suspended_load: bool = True,
) -> str:
    """The render model for one design at one suspension length.

    The line and load are baked at ``length_m``; the renderer
    re-sizes them per frame through the model's own arrays, so a
    performance whose length changes never rebuilds the model.
    Kinematic only -- the model is posed, never stepped.

    ``apparatus`` optionally adds the practical's own
    apparatus parts (the resolved list from
    :mod:`mimforge.blueprint3d`) as static geoms, so the
    drawing sheet's renders show the spring, the rule, the
    burette and the cell -- not just the gantry. With none,
    the model is exactly what it was before.

    ``include_suspended_load`` is False for a machine whose
    practical hangs no suspended load: the suspension line and
    its load, and the spool drum and release gate that work
    them, leave the picture -- a Hooke bench must not render
    a pendulum bob on a string beside its spring, and a
    titration bench must not render a spool drum. The swing
    body's joint stays (the model's joint layout, and the
    renderer's qpos indices, never move), only the four geoms
    go. True (the default) keeps the pendulum render exactly
    as before, so existing callers are unaffected."""
    params.validate()
    if length_m <= 0:
        raise ValueError("suspension length must be positive")
    s_mm = params.section_mm
    height_m = params.height_mm / 1000.0
    spool_z = (
        params.height_mm
        - params.carriage_height_mm
        - params.spool_radius_mm
    ) / 1000.0
    gate_z = spool_z - (params.spool_radius_mm + 10.0) / 1000.0
    travel_half = (
        params.span_mm / 2.0 - s_mm - params.carriage_width_mm / 2.0
    ) / 1000.0
    robot = robot_layout(params)
    torso_top = robot.torso_base_m + robot.torso_height_m
    head_bottom = robot.height_m - 0.0875
    # The robot's measurements come from the ONE shared robot
    # definition (local import: robot_model imports this module).
    from .robot_model import robot_proportions

    rp = robot_proportions(robot)
    torso_x, torso_y, _torso_z = rp["torso_size_m"]
    pelvis_x, pelvis_y, pelvis_h = rp["pelvis_size_m"]
    panel_x, panel_y, panel_z = rp["chest_panel_size_m"]
    head_x, head_y, _head_z = rp["head_size_m"]
    visor_x, visor_y, visor_z = rp["visor_size_m"]
    palm_x, palm_y, palm_z = rp["gripper_palm_size_m"]
    prong_x, prong_y, prong_z = rp["gripper_prong_size_m"]
    chest_x = -(torso_x / 2.0 + panel_x / 2.0)
    light_len = rp["chest_light_length_m"]
    visor_cx = -(head_x / 2.0 + visor_x / 2.0)
    return _RENDER_XML.format(
        bench_half_x=max(
            params.span_mm / 2000.0 + 0.15, robot.station_x_m + 0.17
        ),
        robot_x=robot.station_x_m,
        robot_y=robot.station_y_m,
        robot_wheel_radius=rp["wheel_radius_m"],
        robot_wheel_half_width=rp["wheel_width_m"] / 2.0,
        robot_wheel_track_half=rp["wheel_track_m"] / 2.0,
        robot_hub_radius=rp["wheel_radius_m"] * 0.35,
        robot_hub_half_width=rp["wheel_width_m"] / 2.0 + 0.002,
        robot_deck_radius=rp["deck_radius_m"],
        robot_deck_half_height=rp["deck_height_m"] / 2.0,
        robot_deck_centre_z=rp["deck_centre_z_m"],
        robot_pedestal_radius=rp["pedestal_radius_m"],
        robot_pedestal_half=rp["pedestal_height_m"] / 2.0,
        robot_pedestal_centre_z=rp["pedestal_centre_z_m"],
        robot_strut_radius=rp["pedestal_radius_m"] * 0.45,
        robot_strut_y=rp["pedestal_radius_m"] * 0.9,
        robot_pelvis_half_x=pelvis_x / 2.0,
        robot_pelvis_half_y=pelvis_y / 2.0,
        robot_pelvis_half_z=pelvis_h / 2.0,
        robot_pelvis_z=robot.leg_height_m + pelvis_h / 2.0,
        robot_torso_half_x=torso_x / 2.0,
        robot_torso_half_y=torso_y / 2.0,
        robot_torso_half=robot.torso_height_m / 2.0,
        robot_torso_z=robot.torso_base_m + robot.torso_height_m / 2.0,
        robot_chest_half_x=panel_x / 2.0,
        robot_chest_half_y=panel_y / 2.0,
        robot_chest_half_z=panel_z / 2.0,
        robot_chest_x=chest_x,
        robot_chest_z=robot.torso_base_m + robot.torso_height_m * 0.55,
        robot_chest_light_radius=rp["chest_light_diameter_m"] / 2.0,
        robot_chest_light_half=light_len / 2.0,
        robot_chest_light_x=(
            chest_x - panel_x / 2.0 - light_len / 2.0
            + 0.002 * robot.height_m
        ),
        robot_neck_radius=rp["neck_radius_m"],
        robot_neck_half=max(head_bottom - torso_top, 0.0) / 2.0,
        robot_neck_z=(torso_top + head_bottom) / 2.0,
        robot_head_half_x=head_x / 2.0,
        robot_head_half_y=head_y / 2.0,
        robot_head_half_z=rp["head_height_m"] / 2.0,
        robot_head_z=rp["head_centre_z_m"],
        robot_visor_half_x=visor_x / 2.0,
        robot_visor_half_y=visor_y / 2.0,
        robot_visor_half_z=visor_z / 2.0,
        robot_visor_x=visor_cx,
        robot_eye_radius=rp["eye_diameter_m"] / 2.0,
        robot_eye_x=(
            visor_cx - visor_x / 2.0 - rp["eye_diameter_m"] / 4.0
        ),
        robot_eye_half_sep=rp["eye_separation_m"] / 2.0,
        robot_antenna_radius=rp["antenna_radius_m"],
        robot_antenna_half=rp["antenna_length_m"] / 2.0,
        robot_antenna_x=head_x * 0.25,
        robot_antenna_z=robot.height_m + rp["antenna_length_m"] / 2.0,
        robot_antenna_tip_radius=rp["antenna_tip_diameter_m"] / 2.0,
        robot_antenna_tip_z=robot.height_m + rp["antenna_length_m"],
        robot_shoulder_radius=rp["shoulder_radius_m"],
        robot_elbow_radius=rp["elbow_radius_m"],
        robot_upper_arm_radius=rp["upper_arm_radius_m"],
        robot_forearm_radius=rp["forearm_radius_m"],
        robot_palm_half_x=palm_x / 2.0,
        robot_palm_half_y=palm_y / 2.0,
        robot_palm_half_z=palm_z / 2.0,
        robot_prong_half_x=prong_x / 2.0,
        robot_prong_half_y=prong_y / 2.0,
        robot_prong_half_z=prong_z / 2.0,
        robot_shoulder_rel_x=robot.shoulder_x_m - robot.station_x_m,
        robot_shoulder_z=robot.shoulder_z_m,
        robot_l1=robot.upper_arm_m,
        robot_l1_half=robot.upper_arm_m / 2.0,
        robot_l2=robot.forearm_m,
        robot_l2_half=robot.forearm_m / 2.0,
        robot_grip_base_z=robot.forearm_m + robot.gripper_m / 2.0,
        robot_finger_z=robot.forearm_m + prong_z / 2.0,
        section_half=s_mm / 2000.0,
        upright_half_height=height_m / 2.0,
        upright_x=(params.span_mm - s_mm) / 2000.0,
        base_half_depth=params.base_depth_mm / 2000.0,
        foot_half_height=params.foot_height_mm / 2000.0,
        beam_half=params.span_mm / 2000.0,
        beam_z=height_m + s_mm / 2000.0,
        sensor_x=(params.span_mm / 2.0 - s_mm - 5.0) / 1000.0,
        sensor_z=height_m / 2.0,
        carriage_x=params.carriage_x_mm / 1000.0,
        travel_half=max(travel_half, 0.01),
        carriage_half_x=params.carriage_width_mm / 2000.0,
        carriage_half_height=params.carriage_height_mm / 2000.0,
        carriage_z=height_m - params.carriage_height_mm / 2000.0,
        spool_z=spool_z,
        spool_radius=params.spool_radius_mm / 1000.0,
        spool_half_length=params.spool_length_mm / 2000.0,
        gate_z=gate_z,
        pivot_z=height_m,
        line_half=length_m / 2.0,
        length=length_m,
        spool_geom=(
            f'        <geom type="cylinder" size="'
            f"{params.spool_radius_mm / 1000.0} "
            f"{params.spool_length_mm / 2000.0}"
            '"\n'
            '              euler="1.5707963 0 0" material="brass"/>\n'
            if include_suspended_load
            # A body with no geom has no mass: without this the
            # model fails to load ("mass and inertia of moving
            # bodies must be larger than mjMINVAL"). The spool
            # body keeps its joint and its place in the qpos
            # layout, with a negligible stated inertia and
            # nothing to draw.
            else '        <inertial pos="0 0 0" mass="0.001" '
                 'diaginertia="1e-6 1e-6 1e-6"/>\n'
        ),
        gate_geom=(
            '        <geom type="box" size="0.015 0.01 0.01" '
            'material="red"/>\n'
            if include_suspended_load
            else '        <inertial pos="0 0 0" mass="0.001" '
                 'diaginertia="1e-6 1e-6 1e-6"/>\n'
        ),
        suspension_geoms=(
            f'        <geom name="line" type="cylinder" size="0.0016 '
            f"{length_m / 2.0}"
            '"\n'
            f'              pos="0 0 -{length_m / 2.0}" '
            'material="line_mat"/>\n'
            '        <geom name="mass" type="sphere" size="0.021"\n'
            f'              pos="0 0 -{length_m}" material="cyan_glow"/>\n'
            if include_suspended_load
            else '        <inertial pos="0 0 0" mass="0.001" '
                 'diaginertia="1e-6 1e-6 1e-6"/>\n'
        ),
        apparatus_materials=_apparatus_materials_xml(apparatus),
        apparatus_geoms=_apparatus_geoms_xml(apparatus),
    )


def _apparatus_xml(apparatus) -> tuple[str, str]:
    """The render-model XML for the practical's apparatus
    parts, as (materials, geoms): one material per part, from
    the part's own ``colour`` hex, and one geom per part -- a
    box at half extents, a sphere at its radius, or a cylinder
    (radius, half length) standing upright in the design
    frame. A helix spring renders as its bounding cylinder
    (the coarse render draws envelopes, not coils).
    ``apparatus`` is the resolved list from
    :mod:`mimforge.blueprint3d` (``name``, ``shape``,
    ``size_mm``, ``position_mm``, ``colour``, optional
    ``axis``); a part that is malformed in any way, a
    cylinder whose axis is neither Z nor X nor Y, or a
    diagonal from/to segment (a ray line: the coarse render
    has no diagonal geoms, and a 2 mm line on the paper is
    invisible at render scale) is left out rather than drawn
    wrong. Empty when there is no apparatus."""
    materials: list[str] = []
    geoms: list[str] = []
    if not isinstance(apparatus, (list, tuple)):
        return "", ""
    for index, part in enumerate(apparatus):
        if not isinstance(part, dict):
            continue
        shape = part.get("shape")
        size = part.get("size_mm")
        position = part.get("position_mm")
        colour = part.get("colour")
        if shape not in ("box", "cylinder", "sphere", "helix"):
            continue
        if shape == "cylinder" and (
            part.get("from_mm") is not None
            and part.get("to_mm") is not None
        ):
            continue
        if (
            not isinstance(size, (list, tuple)) or len(size) != 3
            or not all(isinstance(v, (int, float)) and v > 0 for v in size)
            or not isinstance(position, (list, tuple)) or len(position) != 3
            or not all(isinstance(v, (int, float)) for v in position)
            or not isinstance(colour, str) or len(colour) != 7
            or not colour.startswith("#")
        ):
            continue
        try:
            red = int(colour[1:3], 16) / 255.0
            green = int(colour[3:5], 16) / 255.0
            blue = int(colour[5:7], 16) / 255.0
        except ValueError:
            continue
        name = f"apparatus_{index}"
        materials.append(
            f'    <material name="{name}" '
            f'rgba="{red:.3f} {green:.3f} {blue:.3f} 1" '
            f'specular="0.4" shininess="0.4"/>'
        )
        x, y, z = (float(v) / 1000.0 for v in position)
        if shape == "box":
            hx, hy, hz = (float(v) / 2000.0 for v in size)
            geoms.append(
                f'    <geom name="{name}" type="box" '
                f'size="{hx:.4f} {hy:.4f} {hz:.4f}" '
                f'pos="{x:.4f} {y:.4f} {z:.4f}" material="{name}"/>'
            )
            continue
        if shape == "sphere":
            radius = float(size[0]) / 2000.0
            geoms.append(
                f'    <geom name="{name}" type="sphere" '
                f'size="{radius:.4f}" '
                f'pos="{x:.4f} {y:.4f} {z:.4f}" material="{name}"/>'
            )
            continue
        radius = float(size[0]) / 2000.0
        half = float(size[2]) / 2000.0
        axis = part.get("axis") or [0, 0, 1]
        if list(axis) == [0, 0, 1]:
            euler = ""
        elif list(axis) == [1, 0, 0]:
            euler = ' euler="0 1.5707963 0"'
        elif list(axis) == [0, 1, 0]:
            euler = ' euler="1.5707963 0 0"'
        else:
            continue
        geoms.append(
            f'    <geom name="{name}" type="cylinder" '
            f'size="{radius:.4f} {half:.4f}" '
            f'pos="{x:.4f} {y:.4f} {z:.4f}"{euler} material="{name}"/>'
        )
    return "\n".join(materials), "\n".join(geoms)


def _apparatus_materials_xml(apparatus) -> str:
    return _apparatus_xml(apparatus)[0]


def _apparatus_geoms_xml(apparatus) -> str:
    return _apparatus_xml(apparatus)[1]


def frame_is_alive(frame: np.ndarray) -> bool:
    """A rendered frame carries a scene, not a blank field: more
    than a handful of distinct colours and some lit pixels."""
    if frame is None or frame.size == 0:
        return False
    colours = np.unique(frame.reshape(-1, frame.shape[-1]), axis=0)
    return len(colours) > 6 and int(frame.max()) > 0


class MachineRenderer:
    """Poses the render model from machine states and renders
    frames offscreen. Construction raises on any GL/model failure;
    callers use :func:`renderer_available` or catch and fall back.
    """

    def __init__(
        self,
        params: GantryParameters,
        *,
        width: int = 640,
        height: int = 480,
        length_m: float | None = None,
        show_robot: bool = True,
        apparatus=None,
        include_suspended_load: bool = True,
    ) -> None:
        _ensure_gl_backend()
        import mujoco

        self._mujoco = mujoco
        self.params = params
        self._show_robot = bool(show_robot)
        self._include_suspended_load = bool(include_suspended_load)
        if length_m is None:
            low, high = params.suspension_range_mm
            length_m = (low + high) / 2000.0
        xml = build_render_xml(
            params, length_m=length_m, apparatus=apparatus,
            include_suspended_load=include_suspended_load,
        )
        self._model = mujoco.MjModel.from_xml_string(xml)
        self._data = mujoco.MjData(self._model)
        self._line_id = mujoco.mj_name2id(
            self._model, mujoco.mjtObj.mjOBJ_GEOM, "line"
        )
        self._mass_id = mujoco.mj_name2id(
            self._model, mujoco.mjtObj.mjOBJ_GEOM, "mass"
        )
        # The robot teacher's geoms, for the visibility toggle the
        # Gate probe's negative control uses (robot removed must
        # change the picture -- and be detectable when it does not).
        self._robot_geom_ids = [
            i
            for i in range(self._model.ngeom)
            if (mujoco.mj_id2name(self._model, mujoco.mjtObj.mjOBJ_GEOM, i)
                or "").startswith("robot_")
        ]
        self._robot_rgba = {
            i: tuple(self._model.geom_rgba[i]) for i in self._robot_geom_ids
        }
        self._robot_body_id = mujoco.mj_name2id(
            self._model, mujoco.mjtObj.mjOBJ_BODY, "robot"
        )
        self._robot_body_pos = tuple(self._model.body_pos[self._robot_body_id])
        self._default_robot: RobotState | None = None
        self._width, self._height = int(width), int(height)
        self._renderer = mujoco.Renderer(self._model, self._height, self._width)
        self._camera = mujoco.MjvCamera()
        height_m = params.height_mm / 1000.0
        span_m = params.span_mm / 1000.0
        robot = robot_layout(params)
        # Frame the WHOLE scene with margin: the look-at point sits
        # between the machine's centre and the robot teacher's
        # station (the robot stands at the right-front corner and
        # belongs inside the picture, not at its edge), and the
        # distance covers the wider of the span-plus-robot extent
        # and the height, with headroom.
        extent_m = max(span_m + 0.34, height_m, robot.station_x_m + 0.30)
        self._camera.lookat[:] = [
            robot.station_x_m * 0.32, 0.0, height_m * 0.44,
        ]
        self._camera.distance = 1.55 * extent_m + 0.45
        # Shadows where the GL backend can afford them: the
        # shadow render flag is probed here and switched off for
        # the software (OSMesa) backend, where a shadow pass costs
        # whole frames, and whenever the backend rejects the flag
        # -- a render must never fail, or crawl, because of an
        # optional shadow pass. GPU backends (EGL / native GL)
        # keep shadows from the key light.
        self._shadows_enabled = False
        try:
            software = os.environ.get("MUJOCO_GL", "").lower() == "osmesa"
            flag = mujoco.mjtRndFlag.mjRND_SHADOW
            self._renderer.scene.flags[flag] = 0 if software else 1
            self._shadows_enabled = not software
        except Exception:
            self._shadows_enabled = False
        self.last_frame_ms = 0.0

    @property
    def shadows_enabled(self) -> bool:
        """Whether the shadow pass is active on this machine's
        GL backend (off under software rendering, by probe)."""
        return self._shadows_enabled

    @property
    def width(self) -> int:
        return self._width

    @property
    def height(self) -> int:
        return self._height

    # ------------------------------------------------------------ posing

    def _pose(self, state: MachineState, robot: RobotState | None = None) -> None:
        mujoco = self._mujoco
        data = self._data
        base_x = self.params.carriage_x_mm / 1000.0
        data.qpos[_Q_CARRIAGE] = state.carriage_x_m - base_x
        spool_r = self.params.spool_radius_mm / 1000.0
        data.qpos[_Q_SPOOL] = state.length_m / max(spool_r, 1e-6)
        data.qpos[_Q_GATE] = 0.045 * state.gate_open
        data.qpos[_Q_SWING] = state.swing_rad
        # The robot teacher, posed by the solved joint angles.
        # Without an explicit pose it stands at rest beside the
        # machine -- it is part of the scene, never an overlay.
        if robot is None:
            if self._default_robot is None:
                self._default_robot = robot_state_default(self.params)
            robot = self._default_robot
        data.qpos[_Q_ROBOT_YAW] = robot.yaw_rad
        data.qpos[_Q_ROBOT_SHOULDER] = robot.shoulder_rad
        data.qpos[_Q_ROBOT_ELBOW] = robot.elbow_rad
        data.qpos[_Q_ROBOT_GRIP] = -0.02 * robot.grip_open
        for geom_id in self._robot_geom_ids:
            rgba = self._robot_rgba[geom_id]
            self._model.geom_rgba[geom_id] = (
                rgba if self._show_robot else (rgba[0], rgba[1], rgba[2], 0.0)
            )
        # Hidden means absent, belt and braces: the whole figure
        # also moves far below the bench, so no transparency
        # semantic can leave it in the picture.
        bx, by, bz = self._robot_body_pos
        self._model.body_pos[self._robot_body_id] = (
            bx, by, bz if self._show_robot else bz - 50.0
        )
        # The line and the load follow the state's length through
        # the model's own arrays -- no rebuild, ever. A machine
        # with no suspended load has no such geoms (their ids are
        # -1), so the writes are skipped rather than landing on
        # the wrong geom.
        if self._line_id >= 0:
            self._model.geom_size[self._line_id] = (
                0.0016,
                state.length_m / 2.0,
                0.0,
            )
            self._model.geom_pos[self._line_id] = (
                0.0, 0.0, -state.length_m / 2.0
            )
        if self._mass_id >= 0:
            self._model.geom_pos[self._mass_id] = (
                0.0, 0.0, -state.length_m
            )
        mujoco.mj_forward(self._model, data)

    # ----------------------------------------------------------- render

    def render(
        self,
        state: MachineState,
        view: str = "front",
        robot: RobotState | None = None,
    ) -> np.ndarray:
        """One RGB frame of the machine in ``state`` from ``view``
        (a key of :data:`VIEWS`), with the robot teacher in
        ``robot``'s pose (at rest beside the machine when no pose
        is given). Records the frame's cost in ``last_frame_ms``
        -- the number the adaptive pacing and the Gate v2 probe
        report, measured, never estimated."""
        if view not in VIEWS:
            raise ValueError(f"unknown view {view!r}; expected one of {sorted(VIEWS)}")
        azimuth, elevation = VIEWS[view]
        self._camera.azimuth = azimuth
        self._camera.elevation = elevation
        started = time.perf_counter()
        self._pose(state, robot)
        self._renderer.update_scene(self._data, self._camera)
        frame = self._renderer.render()
        self.last_frame_ms = (time.perf_counter() - started) * 1000.0
        return frame

    def measure_median_frame_ms(
        self, state: MachineState, frames: int = 15, view: str = "front"
    ) -> float:
        """Median render cost over ``frames`` renders of one state."""
        costs = []
        for _ in range(max(1, frames)):
            self.render(state, view)
            costs.append(self.last_frame_ms)
        costs.sort()
        return costs[len(costs) // 2]

    def close(self) -> None:
        try:
            self._renderer.close()
        except Exception:
            pass


_AVAILABLE: bool | None = None


def renderer_available() -> bool:
    """Probe once: can this machine build the render model and
    produce a living frame, offscreen, right now? The answer is
    cached for the process -- GL backends do not come and go."""
    global _AVAILABLE
    if _AVAILABLE is not None:
        return _AVAILABLE
    try:
        probe = MachineRenderer(
            GantryParameters(), width=96, height=72
        )
        frame = probe.render(
            MachineTimeline.rest(GantryParameters()).state_at(0.0), "front"
        )
        _AVAILABLE = frame_is_alive(frame)
        probe.close()
    except Exception:
        _AVAILABLE = False
    return _AVAILABLE
