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
    "ROBOT_COLOURS",
    "ROBOT_MASS_GROUPS",
    "ROBOT_PART_NAMES",
    "robot_mass_model",
    "robot_parts_3d",
    "robot_proportions",
    "robot_stability_budget",
]

#: The robot's colours: the dossier palette's greys, its teal
#: and cyan accents, and a charcoal for the dark accents.
ROBOT_COLOURS = {
    "body": "#7d8791",       # steel
    "body_dark": "#23262c",  # charcoal, #17191D-ish family
    "panel": "#0094a8",      # teal
    "accent": "#00e5ff",     # cyan
    "joint": "#4a5158",      # joint steel, darker than the body
    "gripper": "#d94d33",    # the render model's gripper red
}

_NAME_PREFIX = "Robot — "

#: The robot's 27 named parts, in build order, without the
#: "Robot — " prefix. :func:`robot_parts_3d` builds exactly
#: these names; the parts database (:mod:`mimforge.bom`) prices
#: the robot by covering every name here, so a part added to
#: the figure without a price is caught, not silently free.
ROBOT_PART_NAMES: tuple[str, ...] = (
    "Wheel, left",
    "Wheel, right",
    "Base deck",
    "Pedestal column",
    "Pelvis",
    "Torso",
    "Chest panel",
    "Chest light",
    "Neck",
    "Head",
    "Visor",
    "Eye, left",
    "Eye, right",
    "Antenna",
    "Antenna tip",
    "Shoulder",
    "Upper arm",
    "Elbow",
    "Forearm",
    "Wrist",
    "Gripper palm",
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
#: of the 27 parts belongs to exactly one group, so the
#: groups sum to the whole robot.
#:
#: (group name, part names, mass in kg, centre-height key)
#: -- the centre height is a key of
#: :func:`robot_proportions` (a height in metres) or a
#: layout field name, resolved by :func:`robot_mass_model`.
ROBOT_MASS_GROUPS: tuple[tuple[str, tuple[str, ...], float, str], ...] = (
    (
        "Base + battery + drive",
        ("Wheel, left", "Wheel, right", "Base deck"),
        8.0,
        "deck_centre_z_m",
    ),
    (
        "Pedestal column",
        ("Pedestal column",),
        2.0,
        "pedestal_centre_z_m",
    ),
    (
        "Pelvis + torso + chest",
        ("Pelvis", "Torso", "Chest panel", "Chest light", "Neck"),
        4.0,
        "torso_mid_z_m",
    ),
    (
        "Arms + gripper",
        (
            "Shoulder", "Upper arm", "Elbow", "Forearm", "Wrist",
            "Gripper palm", "Gripper prong, left",
            "Gripper prong, right",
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
    from. The rows cover all 27 robot parts exactly once."""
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
    weight times the support half-width -- the deck radius
    forward, half the wheel track sideways -- because the
    app's robot has no stabiliser pads: its support polygon
    is its wheeled base, and the budget says so. The safety
    factor is restoring over overturning, and the static tip
    angle is atan(half-width / centre-of-gravity height),
    computed separately for the forward and sideways
    directions; the smaller safety factor is the binding one.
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
    directions = []
    for name, half_width_m in (
        ("forward, about the deck edge", deck_radius_m),
        ("sideways, about the wheel line", track_half_m),
    ):
        restoring = total_kg * _G * half_width_m
        directions.append(
            {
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


def _box(name, size_m, centre_m, colour) -> dict:
    return {
        "name": _NAME_PREFIX + name,
        "shape": "box",
        "size_mm": _mm(size_m),
        "position_mm": _mm(centre_m),
        "colour": colour,
    }


def _sphere(name, diameter_m, centre_m, colour) -> dict:
    return {
        "name": _NAME_PREFIX + name,
        "shape": "sphere",
        "size_mm": _mm((diameter_m, diameter_m, diameter_m)),
        "position_mm": _mm(centre_m),
        "colour": colour,
    }


def _cylinder(name, diameter_m, length_m, centre_m, colour, axis) -> dict:
    return {
        "name": _NAME_PREFIX + name,
        "shape": "cylinder",
        "size_mm": _mm((diameter_m, diameter_m, length_m)),
        "position_mm": _mm(centre_m),
        "colour": colour,
        "axis": [float(v) for v in axis],
    }


def _segment(name, diameter_m, from_m, to_m, colour) -> dict:
    length = math.dist(from_m, to_m)
    centre = tuple((a + b) / 2.0 for a, b in zip(from_m, to_m))
    return {
        "name": _NAME_PREFIX + name,
        "shape": "cylinder",
        "size_mm": _mm((diameter_m, diameter_m, length)),
        "position_mm": _mm(centre),
        "colour": colour,
        "from_mm": _mm(from_m),
        "to_mm": _mm(to_m),
    }


# ------------------------------------------------------------ the figure


def robot_parts_3d(layout: RobotLayout, pose: RobotState) -> list[dict]:
    """The full robot as 3D primitives (millimetres, design frame).

    ``pose`` is the solved working-arm pose: its shoulder, elbow
    and hand points place the arm segments, the joint spheres,
    the wrist and the gripper. The gripper's prongs hang -Z from
    the hand, separated in Y by the outline's spread rule
    (``0.006 + 0.014 * pose.grip_open`` metres either side of the
    hand), so a holding gripper straddles the load it holds.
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
        )
    )
    parts.append(
        _box(
            "Torso",
            p["torso_size_m"],
            (sx, sy, torso_base + torso_h / 2.0),
            ROBOT_COLOURS["body"],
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

    # -- neck, head, visor, eyes, antenna: the front is -X.
    parts.append(
        _cylinder(
            "Neck",
            2.0 * p["neck_radius_m"],
            p["neck_height_m"],
            (sx, sy, torso_top + p["neck_height_m"] / 2.0),
            ROBOT_COLOURS["body_dark"],
            (0.0, 0.0, 1.0),
        )
    )
    parts.append(
        _box(
            "Head",
            p["head_size_m"],
            (sx, sy, head_cz),
            ROBOT_COLOURS["body"],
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

    # -- the working arm, from the solved pose.
    shoulder = tuple(float(v) for v in pose.shoulder_m)
    elbow = tuple(float(v) for v in pose.elbow_m)
    hand = tuple(float(v) for v in pose.hand_m)
    parts.append(
        _sphere(
            "Shoulder",
            2.0 * p["shoulder_radius_m"],
            shoulder,
            ROBOT_COLOURS["joint"],
        )
    )
    parts.append(
        _segment(
            "Upper arm",
            2.0 * p["upper_arm_radius_m"],
            shoulder,
            elbow,
            ROBOT_COLOURS["body"],
        )
    )
    parts.append(
        _sphere(
            "Elbow",
            2.0 * p["elbow_radius_m"],
            elbow,
            ROBOT_COLOURS["joint"],
        )
    )
    parts.append(
        _segment(
            "Forearm",
            2.0 * p["forearm_radius_m"],
            elbow,
            hand,
            ROBOT_COLOURS["body"],
        )
    )
    parts.append(
        _sphere(
            "Wrist",
            2.0 * p["wrist_radius_m"],
            hand,
            ROBOT_COLOURS["joint"],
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
        )
    )
    parts.append(
        _segment(
            "Rest arm upper",
            2.0 * p["rest_arm_radius_m"],
            rest_shoulder,
            rest_elbow,
            ROBOT_COLOURS["body_dark"],
        )
    )
    parts.append(
        _segment(
            "Rest arm forearm",
            2.0 * p["rest_arm_radius_m"],
            rest_elbow,
            rest_hand,
            ROBOT_COLOURS["body_dark"],
        )
    )
    parts.append(
        _sphere(
            "Rest arm hand",
            2.0 * p["rest_arm_radius_m"],
            rest_hand,
            ROBOT_COLOURS["joint"],
        )
    )

    return parts
