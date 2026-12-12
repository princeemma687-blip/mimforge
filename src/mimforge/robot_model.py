"""The ONE robot definition for Mimforge.

This module is the single source of truth for what the robot
teacher looks like as a three-dimensional figure. The blueprint
scene (:mod:`mimforge.blueprint3d`) draws from it, and the
render model will draw from it later; no other module may invent
its own robot dimensions.

Everything here is derived from
:class:`mimforge.visuals.RobotLayout` -- the robot's station,
height, torso and arm lengths for one design -- so the figure
scales with the machine it stands at. There is no absolute
robot size anywhere in this module: every measurement in
:func:`robot_proportions` is a proportion of the layout (or a
difference between two layout fields), expressed in metres.

:func:`robot_parts_3d` returns the figure as plain, JSON-safe
3D primitives in MILLIMETRES in the design frame (X span, Y
depth, Z up from the bench) -- the same frame the blueprint
scene renders the machine in. Each part is a dict with
``name``, ``shape`` (``"box"`` / ``"cylinder"`` / ``"sphere"``),
``size_mm`` (the part's extents; for a sphere
``[diameter, diameter, diameter]``; for a cylinder
``[diameter, diameter, length]`` with the length measured along
its axis), ``position_mm`` (the part's CENTRE) and ``colour``.

Cylinders additionally carry ``axis``: the unit direction of
their axis in the design frame. Arm segments -- cylinders that
run between two joints -- instead carry ``from_mm`` and
``to_mm`` endpoints, with ``position_mm`` their midpoint and
``size_mm[2]`` the distance between the endpoints.

The robot's front is -X, matching
:func:`mimforge.visuals.robot_layout` / ``robot_outline``: the
visor, eyes and chest panel all sit on the head's / torso's
-X face. The working arm is the solved pose's arm (shoulder /
elbow / hand from :class:`mimforge.visuals.RobotState`); the
rest arm hangs statically on the opposite (+Y) side of the
torso, ending beside the pelvis.
"""

from __future__ import annotations

import math

from .visuals import RobotLayout, RobotState

__all__ = [
    "BATTERY_AVERAGE_DRAW_W",
    "BATTERY_CAPACITY_AH",
    "BATTERY_VOLTAGE_V",
    "ROBOT_COLOURS",
    "ROBOT_MASS_GROUPS",
    "ROBOT_PART_NAMES",
    "battery_runtime_hours",
    "robot_mass_model",
    "robot_parts_3d",
    "robot_proportions",
    "robot_stability_budget",
]

#: The robot's colours: the dossier palette's greys, its teal
#: and cyan accents, and a charcoal for the dark accents.
#: Motors and servos are copper (windings), the battery green:
#: the parts that move the robot and power it read as such in
#: the scene, not as more grey structure.
ROBOT_COLOURS = {
    "body": "#7d8791",       # steel
    "body_dark": "#23262c",  # charcoal, #17191D-ish family
    "panel": "#0094a8",      # teal
    "accent": "#00e5ff",     # cyan
    "joint": "#4a5158",      # joint steel, darker than the body
    "gripper": "#d94d33",    # the render model's gripper red
    "motor": "#b87333",      # copper -- servos and drive motors
    "battery": "#2e7d32",    # green -- the battery
}

_NAME_PREFIX = "Robot — "

#: The robot's 45 named parts, in build order, without the
#: "Robot — " prefix. :func:`robot_parts_3d` builds exactly
#: these names; the parts database (:mod:`mimforge.bom`) prices
#: the robot by covering every name here, so a part added to
#: the figure without a price is caught, not silently free.
#: The figure is a real machine now, not a stick figure: the
#: wheeled base carries a battery and two drive motors and
#: deploys four stabiliser pads; the torso carries the
#: on-board controller; every joint carries its servo and its
#: gearbox, so something in the figure can actually move it;
#: the servo leads run as cables from the controller, along
#: the arm, to the joints they drive.
ROBOT_PART_NAMES: tuple[str, ...] = (
    "Wheel, left",
    "Wheel, right",
    "Base deck",
    "Battery",
    "Drive motor, left",
    "Drive motor, right",
    "Stabiliser pad, front left",
    "Stabiliser pad, front right",
    "Stabiliser pad, rear left",
    "Stabiliser pad, rear right",
    "Pedestal column",
    "Pelvis",
    "Torso",
    "Chest panel",
    "Chest light",
    "Robot controller",
    "Cable, torso",
    "Neck",
    "Head",
    "Visor",
    "Eye, left",
    "Eye, right",
    "Antenna",
    "Antenna tip",
    "Shoulder",
    "Shoulder servo",
    "Gearbox, shoulder",
    "Upper arm",
    "Cable, upper arm",
    "Elbow",
    "Elbow servo",
    "Gearbox, elbow",
    "Forearm",
    "Cable, forearm",
    "Wrist",
    "Wrist servo",
    "Gearbox, wrist",
    "Gripper palm",
    "Gripper servo",
    "Gripper prong, left",
    "Gripper prong, right",
    "Rest arm shoulder",
    "Rest arm upper",
    "Rest arm forearm",
    "Rest arm hand",
)

#: The robot's STATED mass model, for the stability budget
#: (:func:`robot_stability_budget`). The robot has no weighed
#: prototype, so these masses are the design's stated
#: assumptions -- grouped by the parts above, with each
#: group's centre height taken from
#: :func:`robot_proportions`, never asserted -- and the
#: budget is computed from them, never from a claimed safety
#: factor. If the built robot weighs differently, the budget
#: must be recomputed from the real masses: the numbers in
#: the blueprint are only as true as this model. Every one
#: of the 45 parts belongs to exactly one group, so the
#: groups sum to the whole robot. The battery is its own
#: group: 2.6 kg for a 12 V 7 Ah sealed lead-acid battery,
#: the stated capacity behind the runtime in the blueprint's
#: time-and-space section. The old "Base + battery + drive"
#: 8.0 kg group never contained a battery part, so it is
#: split honestly into battery 2.6 + base and drive 5.4,
#: keeping 8.0; the stabiliser pads are new physical parts
#: (aluminium outriggers, 0.35 kg each), so they add their
#: own 1.4 kg group and the whole robot is 19.9 kg.
#:
#: (group name, part names, mass in kg, centre-height key)
#: -- the centre height is a key of
#: :func:`robot_proportions` (a height in metres) or a
#: layout field name, resolved by :func:`robot_mass_model`.
ROBOT_MASS_GROUPS: tuple[tuple[str, tuple[str, ...], float, str], ...] = (
    (
        "Battery",
        ("Battery",),
        2.6,
        "battery_centre_z_m",
    ),
    (
        "Base + drive",
        (
            "Wheel, left", "Wheel, right", "Base deck",
            "Drive motor, left", "Drive motor, right",
        ),
        5.4,
        "deck_centre_z_m",
    ),
    (
        "Stabiliser pads",
        (
            "Stabiliser pad, front left",
            "Stabiliser pad, front right",
            "Stabiliser pad, rear left",
            "Stabiliser pad, rear right",
        ),
        1.4,
        "pad_centre_z_m",
    ),
    (
        "Pedestal column",
        ("Pedestal column",),
        2.0,
        "pedestal_centre_z_m",
    ),
    (
        "Pelvis + torso + chest",
        (
            "Pelvis", "Torso", "Chest panel", "Chest light",
            "Neck", "Robot controller",
        ),
        4.0,
        "torso_mid_z_m",
    ),
    (
        "Arms + gripper",
        (
            "Shoulder", "Shoulder servo", "Gearbox, shoulder",
            "Upper arm", "Cable, upper arm",
            "Elbow", "Elbow servo", "Gearbox, elbow",
            "Forearm", "Cable, forearm",
            "Wrist", "Wrist servo", "Gearbox, wrist",
            "Gripper palm", "Gripper servo",
            "Gripper prong, left", "Gripper prong, right",
            "Cable, torso",
            "Rest arm shoulder", "Rest arm upper",
            "Rest arm forearm", "Rest arm hand",
        ),
        3.0,
        "shoulder_z_m",
    ),
    (
        "Head",
        ("Head", "Visor", "Eye, left", "Eye, right", "Antenna",
         "Antenna tip"),
        1.5,
        "head_centre_z_m",
    ),
)

#: Gravity, m/s^2 -- the same 9.81 the inspector and the
#: worked examples use, so the budget agrees with them.
_G = 9.81

#: The torso-plus-head lean allowance in the overturning
#: budget, in metres: the direct Hooke v2 budget's 40 mm,
#: stated here as the same allowance for a robot that leans
#: toward its work.
_LEAN_ALLOWANCE_M = 0.04


def robot_mass_model(layout: RobotLayout) -> list[dict]:
    """The stated mass model for ``layout``: one row per group
    of :data:`ROBOT_MASS_GROUPS` -- ``group``, the part
    ``parts``, ``mass_kg``, the group's centre height
    ``centre_z_m`` (from the layout's own proportions) and the
    ``mh`` product (kg·m) the centre of gravity is computed
    from. The rows cover all 45 robot parts exactly once."""
    proportions = robot_proportions(layout)
    torso_mid = float(layout.torso_base_m) + float(
        layout.torso_height_m
    ) / 2.0
    heights = dict(proportions)
    heights["torso_mid_z_m"] = torso_mid
    heights["shoulder_z_m"] = float(layout.shoulder_z_m)
    rows = []
    for group, parts, mass_kg, height_key in ROBOT_MASS_GROUPS:
        centre_z = float(heights[height_key])
        rows.append(
            {
                "group": group,
                "parts": list(parts),
                "mass_kg": float(mass_kg),
                "centre_z_m": centre_z,
                "mh": float(mass_kg) * centre_z,
            }
        )
    return rows


#: The battery's stated electrical numbers, for the
#: blueprint's time-and-space section: a 12 V 7 Ah sealed
#: lead-acid battery (84 Wh). The runtime is the honest
#: division of that capacity by the robot's stated average
#: draw while demonstrating -- 30 W for the controller,
#: servos and drive -- about two and three-quarter hours,
#: stated as "about 2.5 hours" to leave margin, never as a
#: measured run time (no prototype has been run flat).
BATTERY_VOLTAGE_V = 12.0
BATTERY_CAPACITY_AH = 7.0
BATTERY_AVERAGE_DRAW_W = 30.0


def battery_runtime_hours() -> float:
    """The battery's stated runtime, in hours: capacity over
    average draw, rounded down to the nearest half hour so
    the blueprint states "about" a number with margin in
    it, never the raw division."""
    raw = (
        BATTERY_VOLTAGE_V * BATTERY_CAPACITY_AH
        / BATTERY_AVERAGE_DRAW_W
    )
    return math.floor(raw * 2.0) / 2.0


def robot_stability_budget(
    layout: RobotLayout, payload_kg: float = 0.0
) -> dict:
    """The no-fall budget for the robot at ``layout``,
    computed from the stated mass model -- never asserted.

    The worst case is the working arm at full reach holding
    ``payload_kg`` (the heaviest mass the practical's worked
    data has the arm carry; 0 when the practical gives the
    arm no load), tipping about the edge of the support
    polygon. The overturning terms follow the direct Hooke v2
    pattern: each term is a mass times gravity times its
    horizontal offset from the base centre (the payload at
    full reach, the arm pair with its centre swung half a
    reach forward, the torso and head leaned 40 mm toward
    the work). The restoring moment is the whole robot's
    weight times the support half-width, computed for two
    configurations: **on pads** -- the working configuration,
    the four deployed stabiliser pads, pad half-width
    forward (reach direction) and sideways -- and **on
    wheels** -- the drive-in configuration, deck edge
    forward and wheel line sideways, the support the robot
    has while it drives to its station with the pads stowed.
    The safety factor is restoring over overturning, and the
    static tip angle is atan(half-width / centre-of-gravity
    height), computed separately for the forward and sideways
    directions in each configuration; ``binding`` is the
    smaller safety factor of the working (on-pads)
    configuration, ``binding_wheels`` the smaller of the
    drive-in one. The pads are what the machine works on:
    the binding factor the blueprint states is the on-pads
    one, and the on-wheels numbers are shown beside it so
    nobody mistakes the drive-in support for the working
    support.
    """
    model = robot_mass_model(layout)
    total_kg = sum(row["mass_kg"] for row in model)
    sum_mh = sum(row["mh"] for row in model)
    cog_m = sum_mh / total_kg
    proportions = robot_proportions(layout)
    reach_m = (
        float(layout.upper_arm_m)
        + float(layout.forearm_m)
        + float(layout.gripper_m)
    )
    arm_kg = next(
        row["mass_kg"] for row in model if row["group"] == "Arms + gripper"
    )
    torso_kg = next(
        row["mass_kg"]
        for row in model
        if row["group"] == "Pelvis + torso + chest"
    )
    head_kg = next(
        row["mass_kg"] for row in model if row["group"] == "Head"
    )
    payload_kg = max(0.0, float(payload_kg))
    overturning = [
        {
            "term": "Payload at full reach",
            "working": (
                f"{payload_kg:.3f} kg × {_G} × {reach_m:.3f} m"
            ),
            "moment_n_m": payload_kg * _G * reach_m,
        },
        {
            "term": "Arm pair, centres swung half a reach forward",
            "working": (
                f"{arm_kg:.1f} kg × {_G} × {reach_m / 2.0:.3f} m"
            ),
            "moment_n_m": arm_kg * _G * reach_m / 2.0,
        },
        {
            "term": "Torso + head lean allowance",
            "working": (
                f"{torso_kg + head_kg:.1f} kg × {_G} × "
                f"{_LEAN_ALLOWANCE_M:.2f} m"
            ),
            "moment_n_m": (torso_kg + head_kg) * _G * _LEAN_ALLOWANCE_M,
        },
    ]
    overturning_total = sum(t["moment_n_m"] for t in overturning)
    deck_radius_m = float(proportions["deck_radius_m"])
    track_half_m = float(proportions["wheel_track_m"]) / 2.0
    pad_half_x_m = float(proportions["pad_half_x_m"])
    pad_half_y_m = float(proportions["pad_half_y_m"])
    directions = []
    for configuration, name, half_width_m in (
        ("pads", "forward, about the pad edge (pads deployed)",
         pad_half_x_m),
        ("pads", "sideways, about the pad edge (pads deployed)",
         pad_half_y_m),
        ("wheels", "forward, about the deck edge (on wheels)",
         deck_radius_m),
        ("wheels", "sideways, about the wheel line (on wheels)",
         track_half_m),
    ):
        restoring = total_kg * _G * half_width_m
        directions.append(
            {
                "configuration": configuration,
                "direction": name,
                "half_width_m": half_width_m,
                "restoring_n_m": restoring,
                "safety_factor": (
                    restoring / overturning_total
                    if overturning_total > 0
                    else float("inf")
                ),
                "tip_angle_deg": math.degrees(
                    math.atan2(half_width_m, cog_m)
                ),
            }
        )
    pads_directions = [
        d for d in directions if d["configuration"] == "pads"
    ]
    wheels_directions = [
        d for d in directions if d["configuration"] == "wheels"
    ]
    return {
        "mass_model": model,
        "total_mass_kg": total_kg,
        "sum_mh": sum_mh,
        "cog_height_m": cog_m,
        "reach_m": reach_m,
        "payload_kg": payload_kg,
        "overturning": overturning,
        "overturning_total_n_m": overturning_total,
        "directions": directions,
        "binding": min(
            pads_directions, key=lambda d: d["safety_factor"]
        ),
        "binding_wheels": min(
            wheels_directions, key=lambda d: d["safety_factor"]
        ),
    }



def robot_proportions(layout: RobotLayout) -> dict:
    """Every named robot measurement for ``layout``, in metres.

    Each value is derived from the layout's own fields -- a
    proportion of ``layout.height_m``, one of the layout's arm
    lengths, or a difference between two layout heights -- so a
    bigger design's robot is a bigger robot in every part.
    """
    h = float(layout.height_m)
    leg = float(layout.leg_height_m)
    torso_base = float(layout.torso_base_m)
    torso_h = float(layout.torso_height_m)

    wheel_radius = 0.062 * h
    deck_height = 0.028 * h
    deck_bottom = 1.15 * wheel_radius
    deck_top = deck_bottom + deck_height
    # Stabiliser pads: four outriggers on a rectangle long
    # in the reach direction -- X span 0.71*h, Y span
    # 0.62*h, about 720 x 630 mm at the Hooke height -- the
    # TR-1T 720 x 560 footprint widened in both directions,
    # because this robot is 19.9 kg against TR-1T's 26 kg
    # and its arm mass sits high: on TR-1T's exact footprint
    # the binding safety factor would sit just under 3.5,
    # and on a 0.59*h Y span it would sit just under 4.0.
    # Each pad is a 90 mm square, 15 mm tall, sitting on
    # the floor at its corner of the rectangle.
    pad_span_x = 0.71 * h
    pad_span_y = 0.62 * h
    pad_size = 0.089 * h
    pad_height = 0.015 * h
    # Battery: a box low in the base, spanning most of the
    # deck diameter, its top at the deck's underside and its
    # bottom clear of the floor -- the lowest mass in the
    # machine, as TR-1T draws it.
    battery_size = (0.22 * h, 0.13 * h, pad_height)
    battery_centre_z = deck_bottom - pad_height / 2.0
    pelvis_height = torso_base - leg
    head_height = 0.071 * h
    head_bottom = h - head_height
    torso_top = torso_base + torso_h

    return {
        # Wheeled base.
        "wheel_radius_m": wheel_radius,
        "wheel_width_m": 0.030 * h,
        "wheel_track_m": 0.200 * h,
        "deck_radius_m": 0.135 * h,
        "deck_height_m": deck_height,
        "deck_centre_z_m": deck_bottom + deck_height / 2.0,
        # Battery, low in the base.
        "battery_size_m": battery_size,
        "battery_centre_z_m": battery_centre_z,
        # Drive motors: hub motors coaxial with the wheels,
        # just inboard of them.
        "drive_motor_diameter_m": 0.70 * 2.0 * wheel_radius,
        "drive_motor_length_m": 0.025 * h,
        # Stabiliser pads: the deployed support polygon.
        "pad_span_x_m": pad_span_x,
        "pad_span_y_m": pad_span_y,
        "pad_half_x_m": pad_span_x / 2.0,
        "pad_half_y_m": pad_span_y / 2.0,
        "pad_size_m": (pad_size, pad_size, pad_height),
        "pad_centre_z_m": pad_height / 2.0,
        # Pedestal column, deck top up to the pelvis.
        "pedestal_radius_m": 0.042 * h,
        "pedestal_height_m": leg - deck_top,
        "pedestal_centre_z_m": deck_top + (leg - deck_top) / 2.0,
        # Pelvis and torso.
        "pelvis_height_m": pelvis_height,
        "pelvis_size_m": (0.082 * h, 0.090 * h, pelvis_height),
        "torso_size_m": (0.082 * h, 0.087 * h, torso_h),
        "torso_top_m": torso_top,
        "chest_panel_size_m": (0.008 * h, 0.056 * h, 0.50 * torso_h),
        "chest_light_diameter_m": 0.022 * h,
        "chest_light_length_m": 0.012 * h,
        # On-board controller: a board on the torso's rear
        # (+X) face, where it can be serviced without opening
        # the torso.
        "controller_size_m": (0.008 * h, 0.060 * h, 0.30 * torso_h),
        # Neck and head.
        "neck_radius_m": 0.016 * h,
        "neck_height_m": head_bottom - torso_top,
        "head_size_m": (0.064 * h, 0.067 * h, head_height),
        "head_height_m": head_height,
        "head_centre_z_m": h - head_height / 2.0,
        "visor_size_m": (0.008 * h, 0.047 * h, 0.026 * h),
        "eye_diameter_m": 0.011 * h,
        "eye_separation_m": 0.026 * h,
        "antenna_radius_m": 0.004 * h,
        "antenna_length_m": 0.070 * h,
        "antenna_tip_diameter_m": 0.013 * h,
        # Arms and joints.
        "shoulder_radius_m": 0.032 * h,
        "elbow_radius_m": 0.027 * h,
        "wrist_radius_m": 0.022 * h,
        "upper_arm_radius_m": 0.021 * h,
        "forearm_radius_m": 0.018 * h,
        "rest_arm_radius_m": 0.016 * h,
        "rest_arm_cap_radius_m": 0.028 * h,
        # Servos: housings on the pitch axis at each joint,
        # a little wider than the joint they drive; the
        # gripper servo rides on the palm.
        "shoulder_servo_diameter_m": 2.0 * 0.032 * h * 1.15,
        "shoulder_servo_length_m": 0.050 * h,
        "elbow_servo_diameter_m": 2.0 * 0.027 * h * 1.15,
        "elbow_servo_length_m": 0.042 * h,
        "wrist_servo_diameter_m": 2.0 * 0.022 * h * 1.15,
        "wrist_servo_length_m": 0.036 * h,
        # Gearboxes: the machined housings the servos drive
        # through -- wider than the motor body (1.35x its
        # diameter) and shorter (0.55x its length), offset
        # along the pitch axis so they read as one housing
        # with the motor, the way a UR5e joint or a Panda
        # joint module does: a motor is a cylinder, a joint
        # is a motor plus its gearbox. The housing is what
        # the outline draws at each joint.
        "shoulder_gearbox_diameter_m": 2.0 * 0.032 * h * 1.15 * 1.35,
        "shoulder_gearbox_length_m": 0.050 * h * 0.55,
        "elbow_gearbox_diameter_m": 2.0 * 0.027 * h * 1.15 * 1.35,
        "elbow_gearbox_length_m": 0.042 * h * 0.55,
        "wrist_gearbox_diameter_m": 2.0 * 0.022 * h * 1.15 * 1.35,
        "wrist_gearbox_length_m": 0.036 * h * 0.55,
        # Cables: the servo leads run externally, clipped
        # alongside the arm (hobby servos have external leads;
        # the reference cobots route theirs inside the arm,
        # which is a later refinement, not a claim made here).
        # One cable run, offset diagonally off the arm's
        # centreline by the upper-arm radius plus a 5 mm
        # standoff, so the cable sits just clear of the arm's
        # surface in both planes.
        "cable_diameter_m": 0.006,
        "cable_offset_m": (
            0.0,
            (0.021 * h + 0.005) / math.sqrt(2.0),
            (0.021 * h + 0.005) / math.sqrt(2.0),
        ),
        "gripper_servo_size_m": (0.020 * h, 0.020 * h, 0.015 * h),
        # Gripper.
        "gripper_palm_size_m": (0.030 * h, 0.034 * h, 0.020 * h),
        "gripper_prong_size_m": (
            0.007 * h,
            0.007 * h,
            0.90 * float(layout.gripper_m),
        ),
        "gripper_spread_base_m": 0.006,
        "gripper_spread_per_open_m": 0.014,
    }


# ------------------------------------------------------------- helpers


def _mm(point_m) -> list[float]:
    return [float(v) * 1000.0 for v in point_m]


def _box(name, size_m, centre_m, colour, finish=None) -> dict:
    part = {
        "name": _NAME_PREFIX + name,
        "shape": "box",
        "size_mm": _mm(size_m),
        "position_mm": _mm(centre_m),
        "colour": colour,
    }
    if finish is not None:
        part["finish"] = finish
    return part


def _sphere(name, diameter_m, centre_m, colour, finish=None) -> dict:
    part = {
        "name": _NAME_PREFIX + name,
        "shape": "sphere",
        "size_mm": _mm((diameter_m, diameter_m, diameter_m)),
        "position_mm": _mm(centre_m),
        "colour": colour,
    }
    if finish is not None:
        part["finish"] = finish
    return part


def _cylinder(name, diameter_m, length_m, centre_m, colour, axis, finish=None) -> dict:
    part = {
        "name": _NAME_PREFIX + name,
        "shape": "cylinder",
        "size_mm": _mm((diameter_m, diameter_m, length_m)),
        "position_mm": _mm(centre_m),
        "colour": colour,
        "axis": [float(v) for v in axis],
    }
    if finish is not None:
        part["finish"] = finish
    return part


def _segment(name, diameter_m, from_m, to_m, colour, finish=None) -> dict:
    length = math.dist(from_m, to_m)
    centre = tuple((a + b) / 2.0 for a, b in zip(from_m, to_m))
    part = {
        "name": _NAME_PREFIX + name,
        "shape": "cylinder",
        "size_mm": _mm((diameter_m, diameter_m, length)),
        "position_mm": _mm(centre),
        "colour": colour,
        "from_mm": _mm(from_m),
        "to_mm": _mm(to_m),
    }
    if finish is not None:
        part["finish"] = finish
    return part


# ------------------------------------------------------------ the figure


def robot_parts_3d(layout: RobotLayout, pose: RobotState) -> list[dict]:
    """The full robot as 3D primitives (millimetres, design frame).

    ``pose`` is the solved working-arm pose: its shoulder, elbow
    and hand points place the arm segments, the joint spheres
    and their servos, the wrist and the gripper. The gripper's
    prongs hang -Z from the hand, separated in Y by the
    outline's spread rule (``0.006 + 0.014 * pose.grip_open``
    metres either side of the hand), so a holding gripper
    straddles the load it holds. The rest of the machine --
    wheels, deck, battery, drive motors and pads, column,
    torso, controller, head -- is placed from the layout and
    the proportions alone. The result is the 45 named parts
    of :data:`ROBOT_PART_NAMES`, in that order.

    Every joint carries its servo AND its gearbox: the servo
    is the copper motor body on the pitch axis, the gearbox
    the wider, shorter machined housing it drives through,
    offset along the axis so the two read as one joint
    housing -- the way a UR5e joint or a Panda joint module
    does. The servo leads run as cables from the controller,
    clipped alongside the arm: the torso cable from the
    controller to the shoulder, then one run along the upper
    arm and one along the forearm, offset diagonally off the
    arm's centreline (``cable_offset_m``) so the cable sits
    just clear of the arm's surface. Each cable part carries
    its ``cable_offset_mm`` so the demo script can re-solve
    the cable with the arm it rides.
    """
    p = robot_proportions(layout)
    sx = float(layout.station_x_m)
    sy = float(layout.station_y_m)
    h = float(layout.height_m)
    torso_base = float(layout.torso_base_m)
    torso_h = float(layout.torso_height_m)
    torso_top = p["torso_top_m"]
    torso_x, torso_y, _torso_z = p["torso_size_m"]
    head_x, head_y, head_z = p["head_size_m"]
    head_cz = p["head_centre_z_m"]
    shoulder = tuple(float(v) for v in pose.shoulder_m)
    elbow = tuple(float(v) for v in pose.elbow_m)
    hand = tuple(float(v) for v in pose.hand_m)
    cable_off = tuple(float(v) for v in p["cable_offset_m"])

    parts: list[dict] = []

    # -- wheeled base: two side wheels, the deck, the column.
    wheel_r = p["wheel_radius_m"]
    for label, sign in (("left", -1.0), ("right", 1.0)):
        parts.append(
            _cylinder(
                f"Wheel, {label}",
                2.0 * wheel_r,
                p["wheel_width_m"],
                (sx, sy + sign * p["wheel_track_m"] / 2.0, wheel_r),
                ROBOT_COLOURS["body_dark"],
                (0.0, 1.0, 0.0),
                finish="rubber",
            )
        )
    parts.append(
        _cylinder(
            "Base deck",
            2.0 * p["deck_radius_m"],
            p["deck_height_m"],
            (sx, sy, p["deck_centre_z_m"]),
            ROBOT_COLOURS["body"],
            (0.0, 0.0, 1.0),
            finish="metal",
        )
    )
    # -- battery: a box low in the base, spanning most of the
    #    deck diameter, its top at the deck's underside -- the
    #    lowest mass in the machine, and the reason the
    #    centre of gravity sits low.
    parts.append(
        _box(
            "Battery",
            p["battery_size_m"],
            (sx, sy, p["battery_centre_z_m"]),
            ROBOT_COLOURS["battery"],
            finish="plastic",
        )
    )
    # -- drive motors: hub motors coaxial with the wheels,
    #    just inboard of them.
    for label, sign in (("left", -1.0), ("right", 1.0)):
        parts.append(
            _cylinder(
                f"Drive motor, {label}",
                p["drive_motor_diameter_m"],
                p["drive_motor_length_m"],
                (
                    sx,
                    sy
                    + sign
                    * (
                        p["wheel_track_m"] / 2.0
                        - p["wheel_width_m"] / 2.0
                        - p["drive_motor_length_m"] / 2.0
                    ),
                    wheel_r,
                ),
                ROBOT_COLOURS["motor"],
                (0.0, 1.0, 0.0),
                finish="motor",
            )
        )
    # -- stabiliser pads: four outriggers at the corners of
    #    the deployed support rectangle, sitting on the floor.
    #    "Front" is toward the machine (-X); "left" is -Y,
    #    the same side as the left wheel.
    pad_sx, pad_sy, pad_sz = p["pad_size_m"]
    for x_label, x_sign in (("front", -1.0), ("rear", 1.0)):
        for y_label, y_sign in (("left", -1.0), ("right", 1.0)):
            parts.append(
                _box(
                    f"Stabiliser pad, {x_label} {y_label}",
                    (pad_sx, pad_sy, pad_sz),
                    (
                        sx
                        + x_sign
                        * (p["pad_half_x_m"] - pad_sx / 2.0),
                        sy
                        + y_sign
                        * (p["pad_half_y_m"] - pad_sy / 2.0),
                        p["pad_centre_z_m"],
                    ),
                    ROBOT_COLOURS["body_dark"],
                    finish="metal",
                )
            )
    parts.append(
        _cylinder(
            "Pedestal column",
            2.0 * p["pedestal_radius_m"],
            p["pedestal_height_m"],
            (sx, sy, p["pedestal_centre_z_m"]),
            ROBOT_COLOURS["body_dark"],
            (0.0, 0.0, 1.0),
            finish="metal",
        )
    )

    # -- pelvis and torso, with the chest panel and light on
    #    the -X (front) face.
    pelvis_x, pelvis_y, pelvis_h = p["pelvis_size_m"]
    parts.append(
        _box(
            "Pelvis",
            (pelvis_x, pelvis_y, pelvis_h),
            (sx, sy, float(layout.leg_height_m) + pelvis_h / 2.0),
            ROBOT_COLOURS["body"],
            finish="plastic",
        )
    )
    parts.append(
        _box(
            "Torso",
            p["torso_size_m"],
            (sx, sy, torso_base + torso_h / 2.0),
            ROBOT_COLOURS["body"],
            finish="plastic",
        )
    )
    panel_x, panel_y, panel_z = p["chest_panel_size_m"]
    panel_centre_x = sx - torso_x / 2.0 - panel_x / 2.0
    panel_centre_z = torso_base + 0.55 * torso_h
    parts.append(
        _box(
            "Chest panel",
            (panel_x, panel_y, panel_z),
            (panel_centre_x, sy, panel_centre_z),
            ROBOT_COLOURS["panel"],
            finish="plastic",
        )
    )
    light_len = p["chest_light_length_m"]
    parts.append(
        _cylinder(
            "Chest light",
            p["chest_light_diameter_m"],
            light_len,
            (
                panel_centre_x - panel_x / 2.0 - light_len / 2.0
                + 0.002 * h,
                sy,
                panel_centre_z,
            ),
            ROBOT_COLOURS["accent"],
            (-1.0, 0.0, 0.0),
        )
    )
    # -- on-board controller: a board on the torso's rear
    #    (+X) face, where it can be serviced without opening
    #    the torso. It is the robot's own controller -- the
    #    gantry controller in the wiring diagram is a
    #    different box.
    ctrl_x, ctrl_y, ctrl_z = p["controller_size_m"]
    ctrl_centre = (
        sx + torso_x / 2.0 + ctrl_x / 2.0,
        sy,
        torso_base + 0.55 * torso_h,
    )
    parts.append(
        _box(
            "Robot controller",
            (ctrl_x, ctrl_y, ctrl_z),
            ctrl_centre,
            ROBOT_COLOURS["panel"],
            finish="plastic",
        )
    )
    # -- the torso cable: the servo leads' run from the
    #    controller to the shoulder, where the arm's own
    #    cable run takes over. It carries its cable offset so
    #    the demo script can re-solve it with the arm.
    torso_cable = _segment(
        "Cable, torso",
        p["cable_diameter_m"],
        ctrl_centre,
        tuple(s + o for s, o in zip(shoulder, cable_off)),
        ROBOT_COLOURS["body_dark"],
        finish="rubber",
    )
    torso_cable["cable_offset_mm"] = [v * 1000.0 for v in cable_off]
    parts.append(torso_cable)

    # -- neck, head, visor, eyes, antenna: the front is -X.
    parts.append(
        _cylinder(
            "Neck",
            2.0 * p["neck_radius_m"],
            p["neck_height_m"],
            (sx, sy, torso_top + p["neck_height_m"] / 2.0),
            ROBOT_COLOURS["body_dark"],
            (0.0, 0.0, 1.0),
            finish="plastic",
        )
    )
    parts.append(
        _box(
            "Head",
            p["head_size_m"],
            (sx, sy, head_cz),
            ROBOT_COLOURS["body"],
            finish="plastic",
        )
    )
    visor_x, visor_y, visor_z = p["visor_size_m"]
    visor_centre_x = sx - head_x / 2.0 - visor_x / 2.0
    parts.append(
        _box(
            "Visor",
            (visor_x, visor_y, visor_z),
            (visor_centre_x, sy, head_cz),
            ROBOT_COLOURS["accent"],
        )
    )
    eye_d = p["eye_diameter_m"]
    eye_x = visor_centre_x - visor_x / 2.0 - eye_d / 4.0
    for label, sign in (("left", -1.0), ("right", 1.0)):
        parts.append(
            _sphere(
                f"Eye, {label}",
                eye_d,
                (eye_x, sy + sign * p["eye_separation_m"] / 2.0, head_cz),
                ROBOT_COLOURS["accent"],
            )
        )
    antenna_len = p["antenna_length_m"]
    antenna_x = sx + head_x * 0.25
    parts.append(
        _cylinder(
            "Antenna",
            2.0 * p["antenna_radius_m"],
            antenna_len,
            (antenna_x, sy, h + antenna_len / 2.0),
            ROBOT_COLOURS["body_dark"],
            (0.0, 0.0, 1.0),
            finish="metal",
        )
    )
    parts.append(
        _sphere(
            "Antenna tip",
            p["antenna_tip_diameter_m"],
            (antenna_x, sy, h + antenna_len),
            ROBOT_COLOURS["accent"],
        )
    )

    # -- the working arm, from the solved pose. Each joint
    #    carries its servo: a housing on the joint's pitch
    #    axis (the horizontal axis perpendicular to the
    #    arm's plane), so the figure shows what moves it.
    #    The pitch axis is the arm-plane normal: for a reach
    #    direction (dx, dy) it is (dy, -dx) normalised; a
    #    straight-down arm falls back to +Y. Each servo drives
    #    through its gearbox -- the wider, shorter housing
    #    offset along the pitch axis toward the bench, so the
    #    two read as one joint housing -- and the servo leads
    #    run as cables clipped alongside the arm, offset off
    #    its centreline.
    def _pitch_axis(from_point, to_point) -> tuple[float, float, float]:
        dx = float(to_point[0]) - float(from_point[0])
        dy = float(to_point[1]) - float(from_point[1])
        rho = math.hypot(dx, dy)
        if rho < 1e-9:
            return (0.0, 1.0, 0.0)
        return (dy / rho, -dx / rho, 0.0)

    def _gearbox_centre(
        joint, axis, servo_length_m, gearbox_length_m
    ) -> tuple[float, float, float]:
        # Toward the bench (-Y from the station): the housing
        # sits on the joint's working side, not buried in the
        # torso. The overlap (a fifth of the gearbox length)
        # joins it to the motor body.
        direction = axis
        if direction[1] > 0:
            direction = tuple(-v for v in direction)
        offset = (
            servo_length_m / 2.0
            + gearbox_length_m / 2.0
            - 0.20 * gearbox_length_m
        )
        return tuple(
            j + direction[i] * offset for i, j in enumerate(joint)
        )

    def _offset(point):
        return tuple(a + b for a, b in zip(point, cable_off))

    parts.append(
        _sphere(
            "Shoulder",
            2.0 * p["shoulder_radius_m"],
            shoulder,
            ROBOT_COLOURS["joint"],
            finish="metal",
        )
    )
    parts.append(
        _cylinder(
            "Shoulder servo",
            p["shoulder_servo_diameter_m"],
            p["shoulder_servo_length_m"],
            shoulder,
            ROBOT_COLOURS["motor"],
            _pitch_axis(shoulder, elbow),
            finish="motor",
        )
    )
    parts.append(
        _cylinder(
            "Gearbox, shoulder",
            p["shoulder_gearbox_diameter_m"],
            p["shoulder_gearbox_length_m"],
            _gearbox_centre(
                shoulder,
                _pitch_axis(shoulder, elbow),
                p["shoulder_servo_length_m"],
                p["shoulder_gearbox_length_m"],
            ),
            ROBOT_COLOURS["joint"],
            _pitch_axis(shoulder, elbow),
            finish="metal",
        )
    )
    parts.append(
        _segment(
            "Upper arm",
            2.0 * p["upper_arm_radius_m"],
            shoulder,
            elbow,
            ROBOT_COLOURS["body"],
            finish="metal",
        )
    )
    upper_cable = _segment(
        "Cable, upper arm",
        p["cable_diameter_m"],
        _offset(shoulder),
        _offset(elbow),
        ROBOT_COLOURS["body_dark"],
        finish="rubber",
    )
    upper_cable["cable_offset_mm"] = [v * 1000.0 for v in cable_off]
    parts.append(upper_cable)
    parts.append(
        _sphere(
            "Elbow",
            2.0 * p["elbow_radius_m"],
            elbow,
            ROBOT_COLOURS["joint"],
            finish="metal",
        )
    )
    parts.append(
        _cylinder(
            "Elbow servo",
            p["elbow_servo_diameter_m"],
            p["elbow_servo_length_m"],
            elbow,
            ROBOT_COLOURS["motor"],
            _pitch_axis(elbow, hand),
            finish="motor",
        )
    )
    parts.append(
        _cylinder(
            "Gearbox, elbow",
            p["elbow_gearbox_diameter_m"],
            p["elbow_gearbox_length_m"],
            _gearbox_centre(
                elbow,
                _pitch_axis(elbow, hand),
                p["elbow_servo_length_m"],
                p["elbow_gearbox_length_m"],
            ),
            ROBOT_COLOURS["joint"],
            _pitch_axis(elbow, hand),
            finish="metal",
        )
    )
    parts.append(
        _segment(
            "Forearm",
            2.0 * p["forearm_radius_m"],
            elbow,
            hand,
            ROBOT_COLOURS["body"],
            finish="metal",
        )
    )
    fore_cable = _segment(
        "Cable, forearm",
        p["cable_diameter_m"],
        _offset(elbow),
        _offset(hand),
        ROBOT_COLOURS["body_dark"],
        finish="rubber",
    )
    fore_cable["cable_offset_mm"] = [v * 1000.0 for v in cable_off]
    parts.append(fore_cable)
    parts.append(
        _sphere(
            "Wrist",
            2.0 * p["wrist_radius_m"],
            hand,
            ROBOT_COLOURS["joint"],
            finish="metal",
        )
    )
    parts.append(
        _cylinder(
            "Wrist servo",
            p["wrist_servo_diameter_m"],
            p["wrist_servo_length_m"],
            hand,
            ROBOT_COLOURS["motor"],
            _pitch_axis(elbow, hand),
            finish="motor",
        )
    )
    parts.append(
        _cylinder(
            "Gearbox, wrist",
            p["wrist_gearbox_diameter_m"],
            p["wrist_gearbox_length_m"],
            _gearbox_centre(
                hand,
                _pitch_axis(elbow, hand),
                p["wrist_servo_length_m"],
                p["wrist_gearbox_length_m"],
            ),
            ROBOT_COLOURS["joint"],
            _pitch_axis(elbow, hand),
            finish="metal",
        )
    )

    # -- gripper: palm at the hand, two prongs hanging -Z,
    #    straddling the hand in Y by the outline's spread rule.
    parts.append(
        _box(
            "Gripper palm",
            p["gripper_palm_size_m"],
            hand,
            ROBOT_COLOURS["gripper"],
            finish="plastic",
        )
    )
    servo_sx, servo_sy, servo_sz = p["gripper_servo_size_m"]
    parts.append(
        _box(
            "Gripper servo",
            (servo_sx, servo_sy, servo_sz),
            (
                hand[0],
                hand[1],
                hand[2]
                + p["gripper_palm_size_m"][2] / 2.0
                + servo_sz / 2.0,
            ),
            ROBOT_COLOURS["motor"],
            finish="motor",
        )
    )
    spread = (
        p["gripper_spread_base_m"]
        + p["gripper_spread_per_open_m"] * float(pose.grip_open)
    )
    prong_x, prong_y, prong_z = p["gripper_prong_size_m"]
    for label, sign in (("left", -1.0), ("right", 1.0)):
        parts.append(
            _box(
                f"Gripper prong, {label}",
                (prong_x, prong_y, prong_z),
                (hand[0], hand[1] + sign * spread, hand[2] - prong_z / 2.0),
                ROBOT_COLOURS["gripper"],
                finish="metal",
            )
        )

    # -- the rest arm: a slim arm hanging on the opposite (+Y)
    #    side of the torso, ending beside the pelvis. Static --
    #    its points come from the layout proportions alone.
    rest_y = sy + torso_y / 2.0 + p["rest_arm_cap_radius_m"] * 0.6
    rest_shoulder = (sx, rest_y, float(layout.shoulder_z_m))
    rest_elbow = (
        sx,
        rest_y,
        float(layout.shoulder_z_m) - 0.90 * float(layout.upper_arm_m),
    )
    rest_hand = (
        sx,
        rest_y,
        float(layout.leg_height_m) + 0.40 * p["pelvis_height_m"],
    )
    parts.append(
        _sphere(
            "Rest arm shoulder",
            2.0 * p["rest_arm_cap_radius_m"],
            rest_shoulder,
            ROBOT_COLOURS["joint"],
            finish="metal",
        )
    )
    parts.append(
        _segment(
            "Rest arm upper",
            2.0 * p["rest_arm_radius_m"],
            rest_shoulder,
            rest_elbow,
            ROBOT_COLOURS["body_dark"],
            finish="metal",
        )
    )
    parts.append(
        _segment(
            "Rest arm forearm",
            2.0 * p["rest_arm_radius_m"],
            rest_elbow,
            rest_hand,
            ROBOT_COLOURS["body_dark"],
            finish="metal",
        )
    )
    parts.append(
        _sphere(
            "Rest arm hand",
            2.0 * p["rest_arm_radius_m"],
            rest_hand,
            ROBOT_COLOURS["joint"],
            finish="metal",
        )
    )

    return parts
