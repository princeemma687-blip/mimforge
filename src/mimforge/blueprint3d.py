"""Design -> 3D scene specification for the blueprint document.

The blueprint document (HTML) export carries an interactive 3D
view of the designed machine. That view must be REAL: built from
the design's actual dimensions, rendered in the exported file by
an inlined Three.js + OrbitControls pair, with zero external
references so the single file works fully offline.

This module is the pure half of that feature:

- :func:`scene_spec_from_params` turns one
  :class:`~mimforge.design.GantryParameters` into a plain,
  JSON-safe scene description -- a list of box parts with sizes,
  centre positions (millimetres, the design's own frame: X span,
  Y depth, Z up from the bench) and colours. Every structural
  number is derived from the parameters; nothing is echoed from
  the defaults, so a non-default design produces a different
  scene. The geometry mirrors the app's own machine rendering:
  the part centres and sizes are the ones
  :func:`mimforge.visuals.part_layout` / ``design.build_gantry``
  build (uprights inset by half a section from the outer faces,
  beam sitting on top of the uprights, carriage hanging below the
  beam's top, spool under the carriage), the suspension pivot
  sits under the carriage at the design's full height with the
  load at the mid suspension length (the rest state
  ``visuals.MachineTimeline.rest`` shows), and the colours are
  the dossier drawing palette (``dossier._PART_COLOURS``) so the
  3D view matches the document's own drawings.

- :func:`three_js_assets` returns the pinned Three.js and
  OrbitControls payloads that the exporter inlines into the
  document. The payloads live in ``mimforge/assets/`` beside this
  module in a source checkout and under ``mimforge/assets/`` in
  the frozen bundle (PyInstaller datas in ``mimforge.spec``),
  resolved the same way :mod:`mimforge.resources` resolves its
  bundled files: frozen bundle first via ``sys._MEIPASS``, then
  the source tree.

Generic by construction: the inputs are the platform's own
parameters and the outputs are boxes and bytes. Nothing here
knows what the machine carries or what practical it serves.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

from .design import GantryParameters, uses_spool_drum
from .robot_model import robot_parts_3d, robot_proportions
from .visuals import robot_layout, solve_robot_pose

__all__ = [
    "THREE_REVISION",
    "bench_footprint_mm",
    "check_robot_placement",
    "default_camera_home_mm",
    "demo_spec_for_template",
    "includes_suspended_load",
    "inspector_compute",
    "inspector_spec_for_template",
    "INSPECTOR_SCRIPT",
    "robot_base_footprint_mm",
    "robot_face_azimuth_rad",
    "scene_spec_from_params",
    "three_js_assets",
]

#: The pinned Three.js build in ``assets/three.min.js``: its
#: ``THREE.REVISION``, measured by loading the extracted library
#: (Node, 2026-12-04). The matching OrbitControls build in
#: ``assets/orbitcontrols.min.js`` is the global-``THREE`` script
#: of the same era. Both files were extracted byte-exactly from
#: the owner's TR-1 reference blueprint document; provenance and
#: SHA-256 hashes are recorded in ``docs/SBOM.md``.
THREE_REVISION = "128"

_THREE_NAME = "three.min.js"
_ORBIT_NAME = "orbitcontrols.min.js"

# Fittings whose size the app itself fixes (they are constants of
# ``design.build_gantry`` / ``visuals.part_layout``, not design
# parameters): the release gate box and its drop below the spool,
# and the sensor bracket box and its inset from the upright.
_GATE_SIZE_MM = (30.0, 20.0, 20.0)
_GATE_DROP_MM = 10.0
_SENSOR_SIZE_X_MM = 10.0
_SENSOR_SIZE_Z_MM = 80.0
_SENSOR_INSET_MM = 5.0

# The suspended load as the render model draws it
# (``visuals._RENDER_XML``): the line is a cylinder of radius
# 0.0016 m and the load a sphere of radius 0.021 m; the scene
# spec carries their bounding boxes, in millimetres.
_LINE_DIAMETER_MM = 3.2
_MASS_DIAMETER_MM = 42.0

# Part colours: the dossier drawing palette, in part order
# (``dossier._PART_COLOURS``), then the render model's line and
# load colours.
_COLOURS = {
    "upright_left": "#6b7580",
    "upright_right": "#7d8791",
    "top_beam": "#0094a8",
    "foot_left": "#8a929a",
    "foot_right": "#8a929a",
    "carriage": "#00b3c8",
    "spool_drum": "#bf993f",
    "release_gate": "#d94d33",
    "sensor_bracket": "#9aa3ab",
    "suspension_line": "#cccccc",
    "suspended_mass": "#00e5ff",
}


# ------------------------------------------------------------ assets


def _assets_dir() -> Path:
    """The directory holding the pinned JavaScript assets.

    Frozen bundle first (``sys._MEIPASS`` / ``mimforge/assets``,
    with the onedir ``_internal`` sibling as fallback, mirroring
    :func:`mimforge.resources.bundled_root`), then the source
    checkout (``assets/`` beside this module).
    """
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        candidates = []
        if meipass:
            candidates.append(Path(meipass) / "mimforge" / "assets")
        exe_dir = Path(sys.executable).resolve().parent
        candidates += [
            exe_dir / "_internal" / "mimforge" / "assets",
            exe_dir / "mimforge" / "assets",
        ]
        for candidate in candidates:
            if (candidate / _THREE_NAME).is_file():
                return candidate
    return Path(__file__).resolve().parent / "assets"


def three_js_assets() -> tuple[bytes, bytes]:
    """The pinned (Three.js, OrbitControls) payloads, as bytes.

    These are inlined verbatim into the exported blueprint
    document; they are never fetched, so the document works
    offline and the build is exactly the one recorded in
    ``docs/SBOM.md``.
    """
    root = _assets_dir()
    return (
        (root / _THREE_NAME).read_bytes(),
        (root / _ORBIT_NAME).read_bytes(),
    )


# ---------------------------------------------------------- scene spec


def _part(
    part_id: str,
    name: str,
    size_mm: tuple[float, float, float],
    position_mm: tuple[float, float, float],
) -> dict:
    return {
        "name": name,
        "size_mm": [float(v) for v in size_mm],
        "position_mm": [float(v) for v in position_mm],
        "colour": _COLOURS[part_id],
    }


_PROP_SHAPES = ("box", "cylinder", "sphere")
_PROP_BASES = ("working_point", "bench")


def _vec3(value) -> list[float] | None:
    """``value`` as a list of three finite floats, else None."""
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    out = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None
        number = float(item)
        if number != number or number in (float("inf"), float("-inf")):
            return None
        out.append(number)
    return out


def _apparatus_parts(scene_props, bases: dict) -> list[dict]:
    """Resolve apparatus prop declarations to scene parts.

    Each declaration is ``{"name", "shape", "size_mm",
    "colour", "at", "offset_mm"}`` (``offset_mm`` optional,
    default zero; ``axis`` optional for cylinders and passed
    through when it is a valid vector). ``at`` names a base
    point -- ``"working_point"`` (the suspended load's centre)
    or ``"bench"`` (directly below the carriage, on the bench)
    -- and the part's centre is base + offset, all in
    millimetres in the design frame. A declaration that is
    malformed in any way (not a dict, empty name, unknown
    shape or base, non-positive or malformed sizes, malformed
    offset, unusable colour) is dropped silently: one bad prop
    must never break the scene, and no prop is ever invented.
    """
    if not isinstance(scene_props, (list, tuple)):
        return []
    parts = []
    for entry in scene_props:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        shape = entry.get("shape")
        at = entry.get("at")
        size = _vec3(entry.get("size_mm"))
        offset = _vec3(entry.get("offset_mm", [0.0, 0.0, 0.0]))
        colour = entry.get("colour")
        if not isinstance(name, str) or not name.strip():
            continue
        if shape not in _PROP_SHAPES or at not in _PROP_BASES:
            continue
        if size is None or any(v <= 0 for v in size):
            continue
        if offset is None:
            continue
        if (
            not isinstance(colour, str)
            or len(colour) != 7
            or not colour.startswith("#")
        ):
            continue
        base = bases[at]
        part = {
            "name": name,
            "shape": shape,
            "size_mm": size,
            "position_mm": [b + o for b, o in zip(base, offset)],
            "colour": colour,
        }
        if shape == "cylinder":
            axis = _vec3(entry.get("axis")) if "axis" in entry else None
            if axis is not None and any(v != 0 for v in axis):
                part["axis"] = axis
        parts.append(part)
    return parts


def robot_base_footprint_mm(params: GantryParameters) -> dict:
    """The robot teacher's base footprint, in plan view (X span,
    Y depth), in millimetres: the centre of the wheeled base
    from :func:`mimforge.visuals.robot_layout` and its
    half-extents -- the deck disc's radius, which is wider than
    the wheels in both axes, so the bounding rectangle of the
    base is the deck's square. The arm is NOT in this rectangle:
    it reaches over the bench to the working point by design,
    and only the base must stand clear of the bench."""
    layout = robot_layout(params)
    proportions = robot_proportions(layout)
    radius = float(proportions["deck_radius_m"]) * 1000.0
    return {
        "centre_mm": [
            float(layout.station_x_m) * 1000.0,
            float(layout.station_y_m) * 1000.0,
        ],
        "half_extents_mm": [radius, radius],
    }


def bench_footprint_mm(params: GantryParameters) -> dict:
    """The gantry's own footprint, in plan view, in millimetres:
    the span by the base depth, centred on the design's origin."""
    return {
        "centre_mm": [0.0, 0.0],
        "half_extents_mm": [
            float(params.span_mm) / 2.0,
            float(params.base_depth_mm) / 2.0,
        ],
    }


def check_robot_placement(
    params: GantryParameters | None = None,
    *,
    robot_centre_mm=None,
    robot_half_extents_mm=None,
    bench_half_extents_mm=None,
) -> None:
    """Refuse a robot that stands in the bench.

    The robot's base footprint rectangle must not intersect the
    bench/gantry footprint rectangle: a robot whose base overlaps
    the bench would be drawn -- and built -- standing through the
    bench top, the exact defect found in the direct Hooke v2
    blueprint (robot centred at (-190, 190) inside a bench of
    x ±750, z ±350). An intersection raises ValueError with a
    plain-words reason; the export is refused, never silently
    clamped or moved, because moving the robot would move the
    solved wrist off its working point. Rectangles that merely
    touch at an edge do not intersect.

    With ``params`` the footprints come from the design itself;
    the explicit rectangles (plan-view centre and half-extents,
    in millimetres) let a caller check any other placement --
    including the direct build's numbers -- against any bench.
    """
    if params is not None:
        robot = robot_base_footprint_mm(params)
        bench = bench_footprint_mm(params)
        robot_centre = robot["centre_mm"]
        robot_half = robot["half_extents_mm"]
        bench_half = bench["half_extents_mm"]
    else:
        if (
            robot_centre_mm is None
            or robot_half_extents_mm is None
            or bench_half_extents_mm is None
        ):
            raise ValueError(
                "check_robot_placement needs a design or all three "
                "explicit rectangles"
            )
        robot_centre = [float(v) for v in robot_centre_mm]
        robot_half = [float(v) for v in robot_half_extents_mm]
        bench_half = [float(v) for v in bench_half_extents_mm]
    overlap_x = abs(robot_centre[0]) < robot_half[0] + bench_half[0]
    overlap_y = abs(robot_centre[1]) < robot_half[1] + bench_half[1]
    if overlap_x and overlap_y:
        raise ValueError(
            "the robot teacher stands in the bench: its base "
            f"(centre {robot_centre[0]:.0f}, {robot_centre[1]:.0f} mm, "
            f"half-size {robot_half[0]:.0f} x {robot_half[1]:.0f} mm) "
            f"overlaps the bench footprint "
            f"(half-size {bench_half[0]:.0f} x {bench_half[1]:.0f} mm). "
            "Move the robot clear of the bench before exporting."
        )


# ------------------------------------------- demo + inspector (gap 4)
#
# The blueprint's 3D scene used to be a static diorama: the
# app's solved wrist pose, but no motion. The demo below gives
# each practical its own animation, driven by the template's
# own data -- its observation rows and its worked numbers --
# and by the scene spec's real geometry, never by copied joint
# angles: the solved wrist pose stays the base pose, and the
# demo animates the apparatus around it (the arm follows the
# working point through the scene script's own two-link solve,
# which starts from that solved pose). The inspector beside it
# recomputes the plan from the worked formulas, live, for
# every control combination; its JavaScript
# (:data:`INSPECTOR_SCRIPT`) is the same arithmetic as
# :func:`inspector_compute` here, and the tests run both
# against each other for every combination.

#: Template identity -> demo/inspector key. Both the
#: practical id and the template id are accepted, because the
#: two chemistry proofs are authored as project data with
#: their own template ids.
_PRACTICAL_KEYS = {
    "waec-physics-hooke-law": "hooke",
    "waec-physics-moments-metre-rule": "moments",
    "waec-physics-pendulum-g": "pendulum",
    "titration-acid-base": "titration",
    "electrolysis-copper-sulfate": "electrolysis",
}
_TEMPLATE_KEYS = {
    "waec-physics-hooke-law": "hooke",
    "waec-physics-moments-metre-rule": "moments",
    "waec-physics-simple-pendulum": "pendulum",
    "proof-chemistry-titration": "titration",
    "proof-chemistry-electrolysis": "electrolysis",
}

#: The working extension limit for a Hooke demo/inspector, in
#: mm -- the direct Hooke v2's working limit: the load range
#: is cut when the next load would stretch past it.
_HOOKE_LIMIT_MM = 300.0

#: Faraday's constants for the electrolysis inspector, as the
#: template's own derived quantities state them.
_FARADAY_C_PER_MOL = 96485.0
_COPPER_MOLAR_MASS_G = 63.5
_COPPER_ELECTRONS = 2


def practical_key_for_template(template_data) -> str | None:
    """The demo/inspector key for one template's data, or None
    when the template is not one of the five known practicals
    (an unknown template gets no demo and no inspector --
    nothing is invented for it)."""
    if not isinstance(template_data, dict):
        return None
    practical = template_data.get("practical", {}) or {}
    if isinstance(practical, dict):
        key = _PRACTICAL_KEYS.get(str(practical.get("id", "") or ""))
        if key:
            return key
    return _TEMPLATE_KEYS.get(
        str(template_data.get("template_id", "") or "")
    )


def includes_suspended_load(template_data) -> bool:
    """Whether this template's machine hangs a suspended
    load: True for the pendulum and for any template that is
    not one of the five known practicals -- the generic
    gantry IS a pendulum-style machine, and an unknown caller
    keeps exactly what it had. False for Hooke, moments,
    titration and electrolysis, whose own apparatus is the
    load at the working point: a Hooke bench must not carry a
    pendulum bob on a string beside its spring, and a
    titration bench must not carry a spool drum and release
    gate. The pendulum keeps all four parts; the other four
    lose the suspension line, the suspended mass, the spool
    drum and the release gate -- in the scene, the CAD, the
    BOM, the build steps, the wiring and the pictures alike,
    because every one of those derives from this one answer."""
    key = practical_key_for_template(template_data)
    return key is None or key == "pendulum"


#: The default ISO camera's obliquity off the robot's face
#: azimuth, in radians. The camera sits this far around the
#: machine from the direction the face points, so the bench
#: -- which spans the same axis the face points along -- stays
#: readable instead of edge-on: an exact match would put the
#: camera on the face axis itself, where the two uprights
#: collapse onto each other and the span stops reading. At
#: 0.65 rad (about 37 deg) off the face normal the visor and
#: eyes are plainly visible while the span still reads -- the
#: direct builds could match exactly only because their head
#: yaw turns their faces diagonal; this robot's face is
#: exactly -X, so the obliquity is the honest form of the
#: same fix, and the screenshots are the proof either way.
_CAMERA_FACE_OBLIQUITY_RAD = 0.65


def robot_face_azimuth_rad(spec: dict) -> float | None:
    """The azimuth the robot teacher's face points, in
    radians, in the scene script's world frame -- atan2(x, z)
    of the visor's offset from the head's centre, with the
    design frame's Y depth mapped to world -Z (the scene
    group's -90 deg X rotation). The face is the visor: the
    head's -X face, so a scene whose visor sits -X of its
    head reads -pi/2. None when the spec carries no head and
    visor to read it from."""
    robot = spec.get("robot_parts") or []
    head = next(
        (p for p in robot if p.get("name") == "Robot — Head"), None
    )
    visor = next(
        (p for p in robot if p.get("name") == "Robot — Visor"), None
    )
    if head is None or visor is None:
        return None
    dx = float(visor["position_mm"][0]) - float(head["position_mm"][0])
    dy = float(visor["position_mm"][1]) - float(head["position_mm"][1])
    if dx == 0.0 and dy == 0.0:
        return None
    return math.atan2(dx, -dy)


def default_camera_home_mm(spec: dict) -> list[float]:
    """The default ISO camera position for the scene script,
    in millimetres in the script's world frame (X span, Y up,
    Z depth): on the side the robot teacher's face points,
    at the face azimuth plus the ISO obliquity, at the same
    horizontal distance and height the old fixed home used --
    so the framing of the whole machine does not move, only
    the side it is seen from. Without a face to read, it is
    exactly the old home (span * 0.95, height * 1.05,
    depth * 2.4 + span * 0.55)."""
    overall = spec["overall_mm"]
    span, depth, height = (float(v) for v in overall)
    dist_h = math.hypot(span * 0.95, depth * 2.4 + span * 0.55)
    face = robot_face_azimuth_rad(spec)
    if face is None:
        azimuth = math.atan2(span * 0.95, depth * 2.4 + span * 0.55)
    else:
        azimuth = face + _CAMERA_FACE_OBLIQUITY_RAD
    return [
        dist_h * math.sin(azimuth),
        height * 1.05,
        dist_h * math.cos(azimuth),
    ]


def _spec_part(spec: dict, name: str) -> dict | None:
    """One scene part by name, machine or apparatus."""
    for part in spec.get("parts", []) + spec.get("apparatus_parts", []):
        if part.get("name") == name:
            return part
    return None


def _step(
    label: str,
    duration_ms: int,
    readouts: dict,
    moves: dict | None = None,
    hand_mm: list | None = None,
) -> dict:
    """One demo keyframe: the absolute end state the scene
    eases to over ``duration_ms``, the readouts shown while it
    runs, and the hand target (the solved arm follows it) --
    ``None`` leaves the arm at its solved base pose."""
    return {
        "label": label,
        "duration_ms": int(duration_ms),
        "readouts": dict(readouts),
        "moves": dict(moves or {}),
        "hand_mm": (
            [float(v) for v in hand_mm] if hand_mm is not None else None
        ),
    }


def _demo_hooke(template_data: dict, spec: dict) -> dict | None:
    rows = ((template_data.get("observation_spec") or {}).get("rows") or [])
    spring = _spec_part(spec, "Spring")
    pointer = _spec_part(spec, "Pointer")
    masses = _spec_part(spec, "Slotted masses")
    if (
        not rows
        or spring is None
        or pointer is None
        or masses is None
    ):
        return None
    readings = []
    for row in rows:
        try:
            readings.append(
                (
                    float(row["mass_g"]),
                    float(row["extension_cm"]) * 10.0,
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    if not readings:
        return None
    spring_len = float(spring["size_mm"][2])
    spring_pos = [float(v) for v in spring["position_mm"]]
    pointer_pos = [float(v) for v in pointer["position_mm"]]
    masses_pos = [float(v) for v in masses["position_mm"]]
    working = [float(v) for v in spec["robot_pose"]["target_mm"]]
    masses_top = masses_pos[2] + float(masses["size_mm"][2]) / 2.0

    def state(extension_mm: float, loads: int):
        scale_z = max(0.02, loads / 5.0)
        # The load at the working point is the practical's own
        # slotted masses, not a suspended mass: the stack grows
        # down from the spring's lower end as loads are added,
        # and the whole stack descends with the extension, so
        # it stays hung from the spring at every load.
        return {
            "Spring": {
                "scale": [1.0, 1.0, 1.0 + extension_mm / spring_len],
                "position_mm": [
                    spring_pos[0],
                    spring_pos[1],
                    spring_pos[2] - extension_mm / 2.0,
                ],
            },
            "Pointer": {
                "position_mm": [
                    pointer_pos[0],
                    pointer_pos[1],
                    pointer_pos[2] - extension_mm,
                ]
            },
            "Slotted masses": {
                "scale": [1.0, 1.0, scale_z],
                "position_mm": [
                    masses_pos[0],
                    masses_pos[1],
                    masses_top - extension_mm - 45.0 * scale_z,
                ],
            },
        }, [working[0], working[1], working[2] - extension_mm]

    steps = []
    moves, hand = state(0.0, 0)
    steps.append(
        _step(
            "ZERO — POINTER ON THE ZERO MARK",
            1200,
            {
                "RUN STATE": "ZERO",
                "LOAD": "0 g",
                "EXTENSION": "0.0 mm",
            },
            moves,
            hand,
        )
    )
    for index, (load_g, extension_mm) in enumerate(readings):
        moves, hand = state(extension_mm, index + 1)
        steps.append(
            _step(
                f"LOAD {load_g:.0f} g — POINTER AT REST",
                1600,
                {
                    "RUN STATE": "LOADING",
                    "LOAD": f"{load_g:.0f} g",
                    "EXTENSION": f"{extension_mm:.1f} mm",
                },
                moves,
                hand,
            )
        )
    moves, hand = state(0.0, 0)
    steps.append(
        _step(
            "UNLOADED — BACK TO ZERO LOAD",
            1600,
            {
                "RUN STATE": "UNLOADING",
                "LOAD": "0 g",
                "EXTENSION": "0.0 mm",
            },
            moves,
            hand,
        )
    )
    steps.append(
        _step(
            "ZERO CHECK — POINTER BACK AT ZERO",
            2400,
            {
                "RUN STATE": "ZERO CHECK",
                "LOAD": "0 g",
                "EXTENSION": "0.0 mm",
            },
            moves,
            hand,
        )
    )
    return {
        "key": "hooke",
        "title": "PLAY DEMO — HOOKE'S LAW",
        "steps": steps,
    }


def _demo_moments(template_data: dict, spec: dict) -> dict | None:
    rule = _spec_part(spec, "Metre rule")
    unknown = _spec_part(spec, "Unknown mass")
    if rule is None or unknown is None:
        return None
    pivot_x = float(rule["position_mm"][0])
    unknown_pos = [float(v) for v in unknown["position_mm"]]
    # The inspector's own defaults: known 100 g, unknown 80 g,
    # distance a 20 cm -- balance at b = M x a / X = 25 cm.
    balance_x = pivot_x + 250.0
    halfway_x = pivot_x + 125.0
    steps = [
        _step(
            "EMPTY RULE BALANCES — CENTRE MARK AT THE PIVOT",
            1400,
            {
                "RUN STATE": "BALANCE CHECK",
                "DISTANCE a": "20.0 cm",
                "DISTANCE b": "—",
                "TILT": "0.0°",
            },
            {
                "Metre rule": {"rotation": [0.0, 0.0, 0.0]},
                "Unknown mass": {"position_mm": unknown_pos},
            },
            unknown_pos,
        ),
        _step(
            "SLIDING THE UNKNOWN MASS — RULE TIPS",
            1600,
            {
                "RUN STATE": "SLIDING",
                "DISTANCE a": "20.0 cm",
                "DISTANCE b": "12.5 cm",
                "TILT": "3.0°",
            },
            {
                "Metre rule": {"rotation": [0.0, 0.052, 0.0]},
                "Unknown mass": {
                    "position_mm": [
                        halfway_x,
                        unknown_pos[1],
                        unknown_pos[2],
                    ]
                },
            },
            [halfway_x, unknown_pos[1], unknown_pos[2]],
        ),
        _step(
            "BALANCED — RULE LEVEL",
            2000,
            {
                "RUN STATE": "BALANCED",
                "DISTANCE a": "20.0 cm",
                "DISTANCE b": "25.0 cm",
                "TILT": "0.0°",
            },
            {
                "Metre rule": {"rotation": [0.0, 0.0, 0.0]},
                "Unknown mass": {
                    "position_mm": [
                        balance_x,
                        unknown_pos[1],
                        unknown_pos[2],
                    ]
                },
            },
            [balance_x, unknown_pos[1], unknown_pos[2]],
        ),
    ]
    return {"key": "moments", "title": "PLAY DEMO — MOMENTS", "steps": steps}


def _demo_titration(template_data: dict, spec: dict) -> dict | None:
    flask = _spec_part(spec, "Conical flask")
    if flask is None:
        return None
    flask_pos = [float(v) for v in flask["position_mm"]]
    working = [float(v) for v in spec["robot_pose"]["target_mm"]]
    steps = [
        _step(
            "RUNNING IN THE ACID — FLASK SWIRLING",
            2000,
            {
                "RUN STATE": "POURING",
                "TITRE": "12.30 cm3",
                "COLOUR": "PINK",
            },
            {
                "Conical flask": {
                    "colour": "#f0a8c8",
                    "rotation": [0.0, 0.0, 0.15],
                }
            },
            working,
        ),
        _step(
            "NEAR THE ENDPOINT — ADDING DROPWISE",
            2000,
            {
                "RUN STATE": "DROPWISE",
                "TITRE": "24.00 cm3",
                "COLOUR": "PALE PINK",
            },
            {
                "Conical flask": {
                    "colour": "#eec3d3",
                    "rotation": [0.0, 0.0, -0.15],
                }
            },
            working,
        ),
        _step(
            "ENDPOINT — PINK TO COLOURLESS, STAYS COLOURLESS",
            2400,
            {
                "RUN STATE": "ENDPOINT",
                "TITRE": "24.60 cm3",
                "COLOUR": "COLOURLESS",
            },
            {
                "Conical flask": {
                    "colour": "#e8ecec",
                    "rotation": [0.0, 0.0, 0.0],
                }
            },
            working,
        ),
    ]
    return {
        "key": "titration",
        "title": "PLAY DEMO — TITRATION",
        "steps": steps,
    }


def _demo_electrolysis(template_data: dict, spec: dict) -> dict | None:
    cathode = _spec_part(spec, "Cathode (-)")
    if cathode is None:
        return None
    base = [float(v) for v in cathode["position_mm"]]
    working = [float(v) for v in spec["robot_pose"]["target_mm"]]
    # The cathode lowers only 20 mm: the gripper holds the rod
    # at the working point, and the arm's reach (706 mm on this
    # design) cannot follow it further down -- a deeper lower
    # would leave the hand clamped short of the rod, not on it.
    lowered = [base[0], base[1], base[2] - 20.0]
    hand_lowered = [working[0], working[1], working[2] - 20.0]
    hand_base = working
    steps = [
        _step(
            "LOWERING THE CATHODE INTO THE CELL",
            1600,
            {
                "RUN STATE": "LOWERING",
                "CHARGE": "0 C",
                "MASS GAIN": "0.000 g",
            },
            {"Cathode (-)": {"position_mm": lowered}},
            hand_lowered,
        ),
        _step(
            "ELECTROLYSING — 0.50 A FOR 30 MINUTES",
            2400,
            {
                "RUN STATE": "RUNNING",
                "CHARGE": "900 C",
                "MASS GAIN": "0.296 g",
            },
            {
                "Cathode (-)": {
                    "position_mm": lowered,
                    "colour": "#e08a7a",
                    "scale": [1.12, 1.12, 1.0],
                }
            },
            hand_lowered,
        ),
        _step(
            "LIFTING THE CATHODE OUT — DEPOSIT INTACT",
            2000,
            {
                "RUN STATE": "LIFTING",
                "CHARGE": "900 C",
                "MASS GAIN": "0.296 g",
            },
            {
                "Cathode (-)": {
                    "position_mm": base,
                    "colour": "#e08a7a",
                    "scale": [1.12, 1.12, 1.0],
                }
            },
            hand_base,
        ),
    ]
    return {
        "key": "electrolysis",
        "title": "PLAY DEMO — ELECTROLYSIS",
        "steps": steps,
    }


def _demo_pendulum(template_data: dict, spec: dict) -> dict | None:
    mass = _spec_part(spec, "Suspended mass")
    if mass is None:
        return None
    import math

    length_mm = float(spec["suspension_length_mm"])
    pivot = [float(v) for v in spec["pivot_mm"]]
    mass_pos = [float(v) for v in mass["position_mm"]]
    period_s = 2.0 * math.pi * math.sqrt(length_mm / 1000.0 / 9.81)
    half_ms = int(period_s * 500.0)
    amp_mm = length_mm * math.sin(math.radians(10.0))

    def swing(dx_mm: float):
        z = pivot[2] - math.sqrt(max(length_mm**2 - dx_mm**2, 0.0))
        point = [mass_pos[0] + dx_mm, mass_pos[1], z]
        return {
            "Suspended mass": {"position_mm": point},
            "Suspension line": {"line_to_mm": point},
        }

    steps = [
        _step(
            "RELEASED AT A SMALL ANGLE",
            half_ms,
            {
                "RUN STATE": "RELEASED",
                "LENGTH": f"{length_mm / 1000.0:.2f} m",
                "PERIOD": f"{period_s:.2f} s",
            },
            swing(amp_mm),
        ),
        _step(
            "SWINGING THROUGH THE CENTRE",
            half_ms,
            {
                "RUN STATE": "SWINGING",
                "LENGTH": f"{length_mm / 1000.0:.2f} m",
                "PERIOD": f"{period_s:.2f} s",
            },
            swing(0.0),
        ),
        _step(
            "SWINGING TO THE OTHER SIDE",
            half_ms,
            {
                "RUN STATE": "SWINGING",
                "LENGTH": f"{length_mm / 1000.0:.2f} m",
                "PERIOD": f"{period_s:.2f} s",
            },
            swing(-amp_mm),
        ),
        _step(
            "BACK AT THE CENTRE",
            half_ms,
            {
                "RUN STATE": "SWINGING",
                "LENGTH": f"{length_mm / 1000.0:.2f} m",
                "PERIOD": f"{period_s:.2f} s",
            },
            swing(0.0),
        ),
    ]
    return {
        "key": "pendulum",
        "title": "PLAY DEMO — SIMPLE PENDULUM",
        "steps": steps,
    }


_DEMO_BUILDERS = {
    "hooke": _demo_hooke,
    "moments": _demo_moments,
    "titration": _demo_titration,
    "electrolysis": _demo_electrolysis,
    "pendulum": _demo_pendulum,
}


def demo_spec_for_template(template_data, spec: dict) -> dict | None:
    """The demo animation for one template, as data for the
    scene script: the key, the PLAY DEMO title and the
    keyframe steps (absolute end states, durations, readouts,
    hand target). None when the template is unknown or its
    data/parts cannot support a demo -- the scene then has no
    demo, exactly as before, rather than a guessed one."""
    key = practical_key_for_template(template_data)
    if key is None:
        return None
    builder = _DEMO_BUILDERS.get(key)
    if builder is None:
        return None
    try:
        return builder(template_data or {}, spec)
    except Exception:
        return None


# ------------------------------------------------------------ inspector
#
# The inspector's controls and arithmetic, in Python, mirrored
# by INSPECTOR_SCRIPT in JavaScript (same formulas, same
# limits). ``inspector_compute`` is the Python side the tests
# run the JavaScript against for every control combination.


def inspector_spec_for_template(template_data) -> dict | None:
    """The inspector panel for one template: its key, title and
    controls (id, label, options with value + label, default).
    None for an unknown template."""
    key = practical_key_for_template(template_data)
    if key is None:
        return None
    specs = {
        "hooke": {
            "title": "INSPECTOR — HOOKE'S LAW",
            "controls": [
                {
                    "id": "sel-k",
                    "label": "Spring",
                    "options": [
                        {"value": "15", "label": "k = 15 N/m"},
                        {"value": "25", "label": "k = 25 N/m"},
                        {"value": "40", "label": "k = 40 N/m"},
                    ],
                    "default": "25",
                },
                {
                    "id": "sel-arr",
                    "label": "Arrangement",
                    "options": [
                        {"value": "single", "label": "Single spring"},
                        {"value": "series", "label": "Two in series"},
                        {"value": "parallel", "label": "Two in parallel"},
                    ],
                    "default": "single",
                },
            ],
        },
        "moments": {
            "title": "INSPECTOR — MOMENTS",
            "controls": [
                {
                    "id": "sel-known",
                    "label": "Known mass M",
                    "options": [
                        {"value": "100", "label": "100 g"},
                        {"value": "200", "label": "200 g"},
                    ],
                    "default": "100",
                },
                {
                    "id": "sel-unknown",
                    "label": "Unknown mass X",
                    "options": [
                        {"value": "80", "label": "80 g"},
                        {"value": "160", "label": "160 g"},
                    ],
                    "default": "80",
                },
                {
                    "id": "sel-a",
                    "label": "Distance a",
                    "options": [
                        {"value": str(a), "label": f"{a} cm"}
                        for a in (12, 16, 20, 24, 28)
                    ],
                    "default": "20",
                },
            ],
        },
        "titration": {
            "title": "INSPECTOR — TITRATION",
            "controls": [
                {
                    "id": "sel-indicator",
                    "label": "Indicator",
                    "options": [
                        {
                            "value": "phenolphthalein",
                            "label": "Phenolphthalein",
                        },
                        {
                            "value": "methyl orange",
                            "label": "Methyl orange",
                        },
                    ],
                    "default": "phenolphthalein",
                },
                {
                    "id": "sel-acid",
                    "label": "Acid concentration",
                    "options": [
                        {"value": "0.05", "label": "0.05 mol/dm3"},
                        {"value": "0.10", "label": "0.10 mol/dm3"},
                        {"value": "0.20", "label": "0.20 mol/dm3"},
                    ],
                    "default": "0.10",
                },
                {
                    "id": "sel-alkali",
                    "label": "Alkali concentration",
                    "options": [
                        {"value": "0.05", "label": "0.05 mol/dm3"},
                        {"value": "0.0984", "label": "0.0984 mol/dm3"},
                        {"value": "0.10", "label": "0.10 mol/dm3"},
                        {"value": "0.15", "label": "0.15 mol/dm3"},
                    ],
                    "default": "0.0984",
                },
                {
                    "id": "sel-alkali-vol",
                    "label": "Alkali volume",
                    "options": [
                        {"value": "10", "label": "10 cm3"},
                        {"value": "25", "label": "25 cm3"},
                    ],
                    "default": "25",
                },
            ],
        },
        "electrolysis": {
            "title": "INSPECTOR — ELECTROLYSIS",
            "controls": [
                {
                    "id": "sel-current",
                    "label": "Current",
                    "options": [
                        {"value": "0.25", "label": "0.25 A"},
                        {"value": "0.50", "label": "0.50 A"},
                        {"value": "1.00", "label": "1.00 A"},
                    ],
                    "default": "0.50",
                },
                {
                    "id": "sel-time",
                    "label": "Run time",
                    "options": [
                        {"value": "900", "label": "15 minutes"},
                        {"value": "1800", "label": "30 minutes"},
                        {"value": "3600", "label": "60 minutes"},
                    ],
                    "default": "1800",
                },
            ],
        },
        "pendulum": {
            "title": "INSPECTOR — SIMPLE PENDULUM",
            "controls": [
                {
                    "id": "sel-length",
                    "label": "Length L",
                    "options": [
                        {"value": f"{L:.1f}", "label": f"{L:.1f} m"}
                        for L in (0.5, 0.6, 0.7, 0.8, 0.9)
                    ],
                    "default": "0.9",
                }
            ],
        },
    }
    config = specs.get(key)
    if config is None:
        return None
    return {"key": key, "title": config["title"], "controls": config["controls"]}


def inspector_compute(key: str, inputs: dict) -> dict | None:
    """The inspector's recompute, in Python: the plan/results
    for one practical key and one set of control inputs. The
    JavaScript in :data:`INSPECTOR_SCRIPT` computes the same
    numbers from the same inputs; the tests compare the two
    for every control combination. None for an unknown key."""
    import math

    if key == "hooke":
        try:
            k = float(inputs.get("sel-k", 25))
            arr = str(inputs.get("sel-arr", "single"))
        except (TypeError, ValueError):
            return None
        keff = k / 2.0 if arr == "series" else (k * 2.0 if arr == "parallel" else k)
        rows = []
        loads = []
        for load_g in (100, 200, 300, 400, 500):
            extension_mm = (load_g / 1000.0 * 9.81) / keff * 1000.0
            if extension_mm > _HOOKE_LIMIT_MM:
                continue
            loads.append(load_g)
            rows.append(
                {
                    "load_g": load_g,
                    "force_n": load_g / 1000.0 * 9.81,
                    "extension_mm": extension_mm,
                }
            )
        if not loads:
            loads = [100]
            rows = [
                {
                    "load_g": 100,
                    "force_n": 0.981,
                    "extension_mm": (0.100 * 9.81) / keff * 1000.0,
                }
            ]
        return {
            "key": "hooke",
            "k": k,
            "arrangement": arr,
            "keff": keff,
            "loads": loads,
            "rows": rows,
            "e_max_mm": rows[-1]["extension_mm"],
            "cut": len(loads) < 5,
        }
    if key == "moments":
        try:
            known = float(inputs.get("sel-known", 100))
            unknown = float(inputs.get("sel-unknown", 80))
            a_cm = float(inputs.get("sel-a", 20))
        except (TypeError, ValueError):
            return None
        if unknown == 0:
            return None
        return {
            "key": "moments",
            "known_g": known,
            "unknown_g": unknown,
            "a_cm": a_cm,
            "b_cm": known * a_cm / unknown,
            "slope": known / unknown,
        }
    if key == "titration":
        try:
            acid = float(inputs.get("sel-acid", 0.10))
            alkali = float(inputs.get("sel-alkali", 0.0984))
            volume = float(inputs.get("sel-alkali-vol", 25))
        except (TypeError, ValueError):
            return None
        if acid == 0:
            return None
        indicator = str(
            inputs.get("sel-indicator", "phenolphthalein")
        )
        titre = alkali * volume / acid
        return {
            "key": "titration",
            "indicator": indicator,
            "acid_conc": acid,
            "alkali_conc": alkali,
            "alkali_vol_cm3": volume,
            "titre_cm3": titre,
            "moles_mol": acid * titre / 1000.0,
            "endpoint": (
                "pink to colourless"
                if indicator == "phenolphthalein"
                else "yellow to orange"
            ),
        }
    if key == "electrolysis":
        try:
            current = float(inputs.get("sel-current", 0.50))
            time_s = float(inputs.get("sel-time", 1800))
        except (TypeError, ValueError):
            return None
        charge = current * time_s
        return {
            "key": "electrolysis",
            "current_a": current,
            "time_s": time_s,
            "charge_c": charge,
            "mass_g": (
                _COPPER_MOLAR_MASS_G
                * charge
                / (_COPPER_ELECTRONS * _FARADAY_C_PER_MOL)
            ),
        }
    if key == "pendulum":
        try:
            length = float(inputs.get("sel-length", 0.9))
        except (TypeError, ValueError):
            return None
        if length <= 0:
            return None
        period = 2.0 * math.pi * math.sqrt(length / 9.81)
        return {
            "key": "pendulum",
            "length_m": length,
            "period_s": period,
            "period2_s2": period * period,
        }
    return None


#: The inspector's JavaScript, inlined into the blueprint's
#: 3D section by :mod:`mimforge.blueprint`. It is the same
#: arithmetic as :func:`inspector_compute` -- same formulas,
#: same 300 mm Hooke working limit, same Faraday constants --
#: as a pure ``compute(key, inputs)`` plus a ``wire(doc, key)``
#: that reads the panel's controls and renders the plan. The
#: tests run ``compute`` in Node against
#: :func:`inspector_compute` for every control combination,
#: and drive ``wire`` against a DOM stub.
INSPECTOR_SCRIPT = r"""
var MimforgeInspector = (function () {
  'use strict';
  var G = 9.81, LIMIT_MM = 300, FARADAY = 96485, MOLAR_MASS_CU = 63.5,
      ELECTRONS_CU = 2;
  var CONTROLS = {
    hooke: ['sel-k', 'sel-arr'],
    moments: ['sel-known', 'sel-unknown', 'sel-a'],
    titration: ['sel-indicator', 'sel-acid', 'sel-alkali', 'sel-alkali-vol'],
    electrolysis: ['sel-current', 'sel-time'],
    pendulum: ['sel-length']
  };
  function num(value, fallback) {
    var n = parseFloat(value);
    return isFinite(n) ? n : fallback;
  }
  function compute(key, inputs) {
    inputs = inputs || {};
    if (key === 'hooke') {
      var k = num(inputs['sel-k'], 25);
      var arr = String(inputs['sel-arr'] || 'single');
      var keff = arr === 'series' ? k / 2 : (arr === 'parallel' ? k * 2 : k);
      var rows = [], loads = [];
      [100, 200, 300, 400, 500].forEach(function (loadG) {
        var e = (loadG / 1000 * G) / keff * 1000;
        if (e > LIMIT_MM) { return; }
        loads.push(loadG);
        rows.push({ load_g: loadG, force_n: loadG / 1000 * G, extension_mm: e });
      });
      if (!loads.length) {
        loads = [100];
        rows = [{ load_g: 100, force_n: 0.981,
                  extension_mm: (0.100 * G) / keff * 1000 }];
      }
      return { key: 'hooke', k: k, arrangement: arr, keff: keff,
               loads: loads, rows: rows,
               e_max_mm: rows[rows.length - 1].extension_mm,
               cut: loads.length < 5 };
    }
    if (key === 'moments') {
      var known = num(inputs['sel-known'], 100);
      var unknown = num(inputs['sel-unknown'], 80);
      var a = num(inputs['sel-a'], 20);
      if (!unknown) { return null; }
      return { key: 'moments', known_g: known, unknown_g: unknown,
               a_cm: a, b_cm: known * a / unknown,
               slope: known / unknown };
    }
    if (key === 'titration') {
      var acid = num(inputs['sel-acid'], 0.10);
      var alkali = num(inputs['sel-alkali'], 0.0984);
      var vol = num(inputs['sel-alkali-vol'], 25);
      if (!acid) { return null; }
      var indicator = String(inputs['sel-indicator'] || 'phenolphthalein');
      var titre = alkali * vol / acid;
      return { key: 'titration', indicator: indicator, acid_conc: acid,
               alkali_conc: alkali, alkali_vol_cm3: vol,
               titre_cm3: titre, moles_mol: acid * titre / 1000,
               endpoint: indicator === 'phenolphthalein'
                 ? 'pink to colourless' : 'yellow to orange' };
    }
    if (key === 'electrolysis') {
      var current = num(inputs['sel-current'], 0.50);
      var timeS = num(inputs['sel-time'], 1800);
      var charge = current * timeS;
      return { key: 'electrolysis', current_a: current, time_s: timeS,
               charge_c: charge,
               mass_g: MOLAR_MASS_CU * charge / (ELECTRONS_CU * FARADAY) };
    }
    if (key === 'pendulum') {
      var length = num(inputs['sel-length'], 0.9);
      if (!(length > 0)) { return null; }
      var period = 2 * Math.PI * Math.sqrt(length / G);
      return { key: 'pendulum', length_m: length, period_s: period,
               period2_s2: period * period };
    }
    return null;
  }
  function readControls(key, doc) {
    var inputs = {};
    (CONTROLS[key] || []).forEach(function (id) {
      var el = doc.getElementById(id);
      if (el) { inputs[id] = el.value; }
    });
    return inputs;
  }
  function render(key, result, doc) {
    var out = doc.getElementById('plan-out');
    var table = doc.getElementById('plan-table');
    if (!out || !result) { return; }
    var html = '', rows = '';
    if (key === 'hooke') {
      var arrTxt = result.arrangement === 'single' ? 'single spring'
        : (result.arrangement === 'series' ? 'two in series'
                                            : 'two in parallel');
      html = '<dt>Spring</dt><dd>k = ' + result.k.toFixed(0) + ' N/m, ' + arrTxt + '</dd>'
        + '<dt>Effective k</dt><dd>' + result.keff.toFixed(1) + ' N/m</dd>'
        + '<dt>Load range</dt><dd>' + result.loads[0] + ' to '
        + result.loads[result.loads.length - 1] + ' g in 100 g steps</dd>'
        + '<dt>Max extension</dt><dd>' + result.e_max_mm.toFixed(1) + ' mm</dd>'
        + '<dt>Graph slope</dt><dd>F/e = ' + result.keff.toFixed(1)
        + ' N/m, through the origin</dd>'
        + '<dt>Range</dt><dd>' + (result.cut
          ? 'CUT BY THE WORKING LIMIT — the next load would pass 300 mm'
          : 'FULL RANGE INSIDE THE 300 mm WORKING LIMIT') + '</dd>';
      rows = result.rows.map(function (r) {
        return '<tr><td>' + r.load_g + ' g</td><td class="num">'
          + r.force_n.toFixed(3) + '</td><td class="num">'
          + r.extension_mm.toFixed(1) + '</td></tr>';
      }).join('');
      if (table) {
        table.innerHTML = '<h3>Expected extensions</h3>'
          + '<table><tr><th>Load</th><th class="num">F (N)</th>'
          + '<th class="num">e (mm)</th></tr>' + rows + '</table>';
      }
    } else if (key === 'moments') {
      html = '<dt>Known mass M</dt><dd>' + result.known_g.toFixed(0) + ' g</dd>'
        + '<dt>Unknown mass X</dt><dd>' + result.unknown_g.toFixed(0) + ' g</dd>'
        + '<dt>Distance a</dt><dd>' + result.a_cm.toFixed(1) + ' cm</dd>'
        + '<dt>Balance distance b</dt><dd>' + result.b_cm.toFixed(1) + ' cm</dd>'
        + '<dt>Graph slope b/a</dt><dd>' + result.slope.toFixed(4)
        + ' (M/X)</dd>';
      if (table) {
        var trows = [12, 16, 20, 24, 28].map(function (a) {
          return '<tr><td>' + a + ' cm</td><td class="num">'
            + (result.known_g * a / result.unknown_g).toFixed(1)
            + '</td></tr>';
        }).join('');
        table.innerHTML = '<h3>Balance distances</h3>'
          + '<table><tr><th>a</th><th class="num">b (cm)</th></tr>'
          + trows + '</table>';
      }
    } else if (key === 'titration') {
      html = '<dt>Indicator</dt><dd>' + result.indicator + ' — endpoint '
        + result.endpoint + '</dd>'
        + '<dt>Acid</dt><dd>' + result.acid_conc.toFixed(3) + ' mol/dm3</dd>'
        + '<dt>Alkali</dt><dd>' + result.alkali_conc.toFixed(4)
        + ' mol/dm3 in ' + result.alkali_vol_cm3.toFixed(0) + ' cm3</dd>'
        + '<dt>Expected titre</dt><dd>' + result.titre_cm3.toFixed(2)
        + ' cm3</dd>'
        + '<dt>Moles of acid</dt><dd>' + result.moles_mol.toFixed(5)
        + ' mol</dd>';
      if (table) {
        table.innerHTML = '<h3>Expected titre</h3>'
          + '<table><tr><th>Quantity</th><th class="num">Value</th></tr>'
          + '<tr><td>Titre</td><td class="num">'
          + result.titre_cm3.toFixed(2) + ' cm3</td></tr>'
          + '<tr><td>n(HCl)</td><td class="num">'
          + result.moles_mol.toFixed(5) + ' mol</td></tr></table>';
      }
    } else if (key === 'electrolysis') {
      html = '<dt>Current</dt><dd>' + result.current_a.toFixed(2) + ' A</dd>'
        + '<dt>Run time</dt><dd>' + result.time_s.toFixed(0) + ' s</dd>'
        + '<dt>Charge passed</dt><dd>' + result.charge_c.toFixed(0) + ' C</dd>'
        + '<dt>Predicted copper mass</dt><dd>' + result.mass_g.toFixed(3)
        + ' g</dd>';
      if (table) {
        table.innerHTML = '<h3>Predicted mass</h3>'
          + '<table><tr><th>Quantity</th><th class="num">Value</th></tr>'
          + '<tr><td>Charge Q = I x t</td><td class="num">'
          + result.charge_c.toFixed(0) + ' C</td></tr>'
          + '<tr><td>Mass = M x Q / (n x F)</td><td class="num">'
          + result.mass_g.toFixed(3) + ' g</td></tr></table>';
      }
    } else if (key === 'pendulum') {
      html = '<dt>Length L</dt><dd>' + result.length_m.toFixed(1) + ' m</dd>'
        + '<dt>Period T</dt><dd>' + result.period_s.toFixed(2) + ' s</dd>'
        + '<dt>T squared</dt><dd>' + result.period2_s2.toFixed(2)
        + ' s2</dd>'
        + '<dt>g from the slope</dt><dd>4 pi2 / slope, slope = T2 / L = '
        + (result.period2_s2 / result.length_m).toFixed(2) + ' s2/m</dd>';
      if (table) {
        var prows = [0.5, 0.6, 0.7, 0.8, 0.9].map(function (L) {
          var T = 2 * Math.PI * Math.sqrt(L / G);
          return '<tr><td>' + L.toFixed(1) + ' m</td><td class="num">'
            + T.toFixed(2) + '</td><td class="num">'
            + (T * T).toFixed(2) + '</td></tr>';
        }).join('');
        table.innerHTML = '<h3>Period against length</h3>'
          + '<table><tr><th>L</th><th class="num">T (s)</th>'
          + '<th class="num">T2 (s2)</th></tr>' + prows + '</table>';
      }
    }
    out.innerHTML = html;
  }
  function wire(doc, key) {
    if (!doc || !CONTROLS[key]) { return; }
    var recompute = function () {
      render(key, compute(key, readControls(key, doc)), doc);
    };
    CONTROLS[key].forEach(function (id) {
      var el = doc.getElementById(id);
      if (el && el.addEventListener) {
        el.addEventListener('change', recompute);
      }
    });
    recompute();
  }
  return { compute: compute, wire: wire, render: render,
           readControls: readControls };
})();
if (typeof module !== 'undefined' && module.exports) {
  module.exports = MimforgeInspector;
}
"""


def scene_spec_from_params(
    params: GantryParameters,
    scene_props=None,
    template_data=None,
    end_effector: str | None = None,
) -> dict:
    """The gantry machine as a 3D scene specification.

    Pure: the same parameters always give the same spec, and
    every structural dimension in it is computed from
    ``params`` -- span, height, section, base depth, foot
    height, carriage size, spool size, carriage position and
    the suspension range. Positions are part CENTRES in
    millimetres, in the design's frame (X span, Y depth, Z up
    from the bench surface), exactly as
    :func:`mimforge.visuals.part_layout` places the parts the
    app itself draws.

    The returned dict is JSON-safe: ``parts`` (each with
    ``name``, ``size_mm``, ``position_mm`` and ``colour``), the
    ``pivot_mm`` the load hangs from, the shown
    ``suspension_length_mm`` (the mid suspension length, the
    app's rest state), the ``suspension_range_mm`` and the
    machine's ``overall_mm`` extents.

    It also carries ``robot_parts``: the robot teacher, from
    the ONE robot definition in :mod:`mimforge.robot_model`,
    posed doing the design's task. The pose source is the
    design's working point at the mid suspension length (the
    rest state): the target is the working point in metres,
    ``(carriage_x, 0, height - mid_suspension_length)``,
    solved with
    :func:`mimforge.visuals.solve_robot_pose` at action
    ``"hold"`` with the gripper nearly closed
    (``grip_open`` 0.15) -- the robot is holding the load at
    its working point. ``robot_pose`` records that action,
    grip and target for traceability. Robot parts are kept
    OUT of ``parts``: machine parts keep exactly their four
    keys, and robot parts carry their own richer shape keys.

    ``scene_props`` optionally declares the practical's own
    apparatus (see :func:`_apparatus_parts` for the contract):
    when at least one declaration resolves, the spec gains
    ``apparatus_parts`` in the same shape as ``robot_parts``.
    With no props -- or none that resolve -- there is NO
    ``apparatus_parts`` key at all, so an apparatus-free
    design's spec is exactly what it was before props existed.

    ``end_effector`` is the fitted hardware's own: a servo
    gate or a clamp leaves the spool drum and release gate out
    of ``parts`` (see :func:`mimforge.design.uses_spool_drum`).
    ``template_data`` is the practical's template: when it is
    one of the five known practicals the spec also gains a
    ``demo`` key (see :func:`demo_spec_for_template`) -- the
    demo animation for the scene script, built from the
    template's worked data and this spec's own geometry.
    It also decides whether the machine hangs a suspended
    load (see :func:`includes_suspended_load`): the pendulum
    keeps the suspension line, the suspended mass, the spool
    drum and the release gate; the other four practicals lose
    all four -- their own apparatus is the load at the
    working point. The robot's wrist target never moves with
    that decision: it is the design's working point, not the
    mass part, so ``robot_pose`` still records the same
    coordinates and the wrist still lands on them.

    The spec also carries ``camera_home_mm``: the default ISO
    camera position for the scene script, on the side the
    robot teacher's face points (see
    :func:`default_camera_home_mm`) -- the old fixed home
    looked at the back of the robot's head, so the visor and
    eyes were never visible in the default view.
    """
    params.validate()
    # The robot's base must stand clear of the bench: a design
    # whose base footprint overlaps the bench is refused here,
    # with a plain-words reason, rather than drawn -- and built
    # -- standing through the bench top.
    check_robot_placement(params)
    suspended = includes_suspended_load(template_data)
    s = float(params.section_mm)
    half_span = float(params.span_mm) / 2.0
    upright_x = half_span - s / 2.0
    h = float(params.height_mm)
    cx = float(params.carriage_x_mm)
    spool_z = h - float(params.carriage_height_mm) - float(
        params.spool_radius_mm
    )
    gate_z = spool_z - float(params.spool_radius_mm) - _GATE_DROP_MM
    low, high = (float(v) for v in params.suspension_range_mm)
    length = (low + high) / 2.0
    pivot_z = h

    parts = [
        _part(
            "upright_left", "Upright, left",
            (s, s, h), (-upright_x, 0.0, h / 2.0),
        ),
        _part(
            "upright_right", "Upright, right",
            (s, s, h), (upright_x, 0.0, h / 2.0),
        ),
        _part(
            "top_beam", "Top beam",
            (float(params.span_mm), s, s), (0.0, 0.0, h + s / 2.0),
        ),
        _part(
            "foot_left", "Base foot, left",
            (s, float(params.base_depth_mm),
             float(params.foot_height_mm)),
            (-upright_x, 0.0, float(params.foot_height_mm) / 2.0),
        ),
        _part(
            "foot_right", "Base foot, right",
            (s, float(params.base_depth_mm),
             float(params.foot_height_mm)),
            (upright_x, 0.0, float(params.foot_height_mm) / 2.0),
        ),
        _part(
            "carriage", "Travelling carriage",
            (float(params.carriage_width_mm), s,
             float(params.carriage_height_mm)),
            (cx, 0.0, h - float(params.carriage_height_mm) / 2.0),
        ),
    ]
    # The spool drum's axis runs along Y (depth), as in
    # ``design.build_gantry``'s rotated cylinder and the
    # render model's cylinder: its size is therefore
    # (diameter, length, diameter). A servo gate or a clamp
    # replaces the spool drum and release gate (see
    # ``design.uses_spool_drum``) -- and so does a practical
    # with no suspended load: the drum and gate are the
    # pendulum release mechanism, and a Hooke / moments /
    # titration / electrolysis machine carries neither.
    if uses_spool_drum(end_effector) and suspended:
        parts += [
            _part(
                "spool_drum", "Spool drum",
                (2.0 * float(params.spool_radius_mm),
                 float(params.spool_length_mm),
                 2.0 * float(params.spool_radius_mm)),
                (cx, 0.0, spool_z),
            ),
            _part(
                "release_gate", "Release gate",
                _GATE_SIZE_MM, (cx, 0.0, gate_z),
            ),
        ]
    parts.append(
        _part(
            "sensor_bracket", "Sensor bracket",
            (_SENSOR_SIZE_X_MM, s, _SENSOR_SIZE_Z_MM),
            (half_span - s - _SENSOR_INSET_MM, 0.0, h / 2.0),
        ),
    )
    # The suspension line and the suspended mass belong to the
    # pendulum alone. Every other practical's load at the
    # working point is its own apparatus -- the spring's
    # slotted masses, the rule's masses, the flask, the
    # cathode -- so a line and a cyan cube hanging beside them
    # would read as a pendulum the machine was never built to
    # demonstrate. The wrist target below stays at the same
    # working-point coordinates either way.
    if suspended:
        parts += [
            _part(
                "suspension_line", "Suspension line",
                (_LINE_DIAMETER_MM, _LINE_DIAMETER_MM, length),
                (cx, 0.0, pivot_z - length / 2.0),
            ),
            _part(
                "suspended_mass", "Suspended mass",
                (_MASS_DIAMETER_MM, _MASS_DIAMETER_MM, _MASS_DIAMETER_MM),
                (cx, 0.0, pivot_z - length),
            ),
        ]
    # The robot, posed holding the working point (see the
    # docstring): the load centre at the mid suspension
    # length, straight below the carriage.
    layout = robot_layout(params)
    target_m = (cx / 1000.0, 0.0, (h - length) / 1000.0)
    pose = solve_robot_pose(layout, target_m, 0.15, "hold")
    spec = {
        "parts": parts,
        "robot_parts": robot_parts_3d(layout, pose),
        "robot_pose": {
            "action": "hold",
            "grip_open": 0.15,
            "target_mm": [float(v) * 1000.0 for v in target_m],
        },
        "pivot_mm": [cx, 0.0, pivot_z],
        "suspension_length_mm": length,
        "suspension_range_mm": [low, high],
        "overall_mm": [
            float(params.span_mm),
            float(params.base_depth_mm),
            h + s,
        ],
        "units": "mm",
    }
    # The default ISO camera, on the side the robot teacher's
    # face points -- the scene script reads this instead of
    # the old fixed home, which looked at the back of the
    # robot's head.
    spec["camera_home_mm"] = default_camera_home_mm(spec)
    apparatus = _apparatus_parts(
        scene_props,
        {
            "working_point": [cx, 0.0, h - length],
            "bench": [cx, 0.0, 0.0],
        },
    )
    if apparatus:
        spec["apparatus_parts"] = apparatus
    # The demo animation for this practical, when the template
    # is one of the known five: keyframe steps built from the
    # template's own worked data and this spec's real geometry.
    # With no template, or an unknown one, there is NO "demo"
    # key at all, so a demo-free design's spec is exactly what
    # it was before demos existed.
    demo = demo_spec_for_template(template_data, spec)
    if demo is not None:
        spec["demo"] = demo
    return spec
