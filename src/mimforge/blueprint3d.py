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
    "camera_frame_mm",
    "check_robot_placement",
    "default_camera_home_mm",
    "default_camera_target_mm",
    "demo_spec_for_template",
    "includes_suspended_load",
    "inspector_compute",
    "inspector_spec_for_template",
    "INSPECTOR_SCRIPT",
    "is_generated_template",
    "practical_key_for_template",
    "robot_base_footprint_mm",
    "robot_face_azimuth_rad",
    "scene_bbox_mm",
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


def _derived_apparatus_parts(parts: list[dict]) -> list[dict]:
    """The apparatus details the templates do not declare, derived
    from the resolved parts -- never invented, always computed
    from a part that is already there:

    - the Hooke spring is a coil (``helix``), not a solid bar:
      the declared cylinder's own diameter and length, 10 turns.
    - the burette is a glass tube (translucent, so the meniscus
      inside it can be seen) with a tap box on its front and a
      meniscus disc at the 0 mark; the titration demo lowers the
      meniscus as the titre runs in.
    - the beakers are glass too (translucent walls), with a water
      surface disc on the liquid's own top -- the liquid inside
      a solid opaque beaker is invisible, which is the whole
      point of the beaker.
    - the optics pins carry coloured heads (one colour per pin),
      and the three ray lines the pin-hole method draws: the
      incident ray from P1 through P2 to the block's entry face,
      the refracted ray straight across the block from entry to
      exit, and the emergent ray from the exit face through P3
      to P4 -- at paper level, under the pins, exactly as the
      practical draws them. The entry/exit points are the
      intersections of the pin lines with the block's own
      rectangle in plan; when a line misses the block (it never
      does for the placed pins) the ray simply runs pin to pin.

    Derived parts carry ``"derived": True``: the stage does not
    label them (the burette, the pins and the water already carry
    the labels), and the dossier's drawings skip the diagonal
    ray segments (a rect cannot draw a diagonal). The returned
    list is the input parts plus the derived ones, in that order.
    """
    by_name = {p.get("name"): p for p in parts}
    derived: list[dict] = []

    def _add(name, shape, size, position, colour, **extra):
        part = {
            "name": name,
            "shape": shape,
            "size_mm": [float(v) for v in size],
            "position_mm": [float(v) for v in position],
            "colour": colour,
            "derived": True,
        }
        part.update(extra)
        derived.append(part)
        return part

    spring = by_name.get("Spring")
    if spring is not None:
        spring["shape"] = "helix"
        spring["helix_turns"] = 10
    burette = by_name.get("Burette")
    if burette is not None:
        burette["opacity"] = 0.4
        bx, by, _bz = (float(v) for v in burette["position_mm"])
        _add(
            "Burette tap", "box", [12.0, 30.0, 12.0],
            [bx, by + 20.0, 150.0], "#4a5158",
        )
        _add(
            "Meniscus", "cylinder", [16.0, 16.0, 3.0],
            [bx, by, 540.0], "#1a5276",
        )
    for beaker_name, liquid_name, surface_colour in (
        ("Beaker of water", "Water", "#7fb3e0"),
        ("Beaker of liquid L", "Liquid L", "#eccf7d"),
    ):
        beaker = by_name.get(beaker_name)
        liquid = by_name.get(liquid_name)
        if beaker is not None:
            beaker["opacity"] = 0.35
        if liquid is not None:
            lx, ly, lz = (float(v) for v in liquid["position_mm"])
            top = lz + float(liquid["size_mm"][2]) / 2.0
            _add(
                f"{liquid_name} surface", "cylinder",
                [
                    float(liquid["size_mm"][0]),
                    float(liquid["size_mm"][1]),
                    2.0,
                ],
                [lx, ly, top], surface_colour,
            )
    pin_colours = {
        "Optical pin P1": "#d94d33",
        "Optical pin P2": "#2f6fb2",
        "Optical pin P3": "#2e7d32",
        "Optical pin P4": "#d9a441",
    }
    for pin_name, colour in pin_colours.items():
        pin = by_name.get(pin_name)
        if pin is None:
            continue
        px_, py_, pz = (float(v) for v in pin["position_mm"])
        top = pz + float(pin["size_mm"][2]) / 2.0
        _add(
            f"{pin_name} head", "sphere", [12.0, 12.0, 12.0],
            [px_, py_, top + 4.0], colour,
        )
    block = by_name.get("Glass block")
    p1 = by_name.get("Optical pin P1")
    p2 = by_name.get("Optical pin P2")
    p3 = by_name.get("Optical pin P3")
    p4 = by_name.get("Optical pin P4")
    if None not in (block, p1, p2, p3, p4):
        bx_, by_, _bz = (float(v) for v in block["position_mm"])
        half_x = float(block["size_mm"][0]) / 2.0
        half_y = float(block["size_mm"][1]) / 2.0
        rect = (
            bx_ - half_x, bx_ + half_x, by_ - half_y, by_ + half_y,
        )

        def _hit(p_from, p_to, beyond: bool):
            fx, fy = float(p_from["position_mm"][0]), float(
                p_from["position_mm"][1]
            )
            tx, ty = float(p_to["position_mm"][0]), float(
                p_to["position_mm"][1]
            )
            dx, dy = tx - fx, ty - fy
            best = None
            for t in (
                (rect[0] - fx) / dx if dx else None,
                (rect[1] - fx) / dx if dx else None,
                (rect[2] - fy) / dy if dy else None,
                (rect[3] - fy) / dy if dy else None,
            ):
                if t is None:
                    continue
                x, y = fx + dx * t, fy + dy * t
                if not (
                    rect[0] - 1e-9 <= x <= rect[1] + 1e-9
                    and rect[2] - 1e-9 <= y <= rect[3] + 1e-9
                ):
                    continue
                if beyond and t > 1.0 and (best is None or t < best):
                    best = t
                if not beyond and t < 0.0 and (
                    best is None or t > best
                ):
                    best = t
            if best is None:
                return None
            return [fx + dx * best, fy + dy * best]

        entry = _hit(p1, p2, beyond=True)
        exit_ = _hit(p4, p3, beyond=True)
        ray_z = 3.0
        rays = []
        if entry is not None:
            rays.append(("Incident ray", p1, entry))
            if exit_ is not None:
                rays.append(("Refracted ray", entry, exit_))
        else:
            rays.append(("Incident ray", p1, p2))
        if exit_ is not None:
            rays.append(("Emergent ray", exit_, p4))
        else:
            rays.append(("Emergent ray", p3, p4))
        for name, a, b in rays:
            ax, ay = (
                a[0] if isinstance(a, list) else float(
                    a["position_mm"][0]
                ),
                a[1] if isinstance(a, list) else float(
                    a["position_mm"][1]
                ),
            )
            bx2, by2 = (
                b[0] if isinstance(b, list) else float(
                    b["position_mm"][0]
                ),
                b[1] if isinstance(b, list) else float(
                    b["position_mm"][1]
                ),
            )
            length = math.dist((ax, ay), (bx2, by2))
            if length < 1.0:
                continue
            _add(
                name, "cylinder", [2.0, 2.0, length],
                [(ax + bx2) / 2.0, (ay + by2) / 2.0, ray_z],
                "#3a3f45",
                from_mm=[ax, ay, ray_z],
                to_mm=[bx2, by2, ray_z],
                # The paper starts blank: the rays are drawn by
                # the demo's "JOIN THE PIN HOLES" step, which
                # scales them from a dot to full length.
                initial_scale=[0.001, 0.001, 0.001],
            )
    return list(parts) + derived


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
    "waec-physics-density-upthrust": "density",
    "waec-physics-optics-glass-block": "optics",
}
_TEMPLATE_KEYS = {
    "waec-physics-hooke-law": "hooke",
    "waec-physics-moments-metre-rule": "moments",
    "waec-physics-simple-pendulum": "pendulum",
    "proof-chemistry-titration": "titration",
    "proof-chemistry-electrolysis": "electrolysis",
    "waec-physics-density-upthrust": "density",
    "waec-physics-optics-glass-block": "optics",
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

#: The density inspector's held weight in air, in N: the
#: worked S3 (slotted mass) row -- the solid the scene itself
#: hangs in the beaker. The solid/liquid relative-density
#: axes vary around that row, so the defaults reproduce it
#: exactly (Wa 3.90, Ww 3.40, WL 3.50 N).
_DENSITY_WORKED_WEIGHT_AIR_N = 3.90
_DENSITY_WORKED_SOLID_RD = 7.8
_DENSITY_WORKED_LIQUID_RD = 0.8

#: The optics inspector's worked refractive index (the
#: template's worked result) and the incidence angle the
#: scene's pins are placed for.
_OPTICS_WORKED_N = 1.50
_OPTICS_WORKED_I_DEG = 60.0

#: The generated inspector's machine-only limits: the
#: controller speed cap (``SafetyLimits`` default, mm/s --
#: the inspector never offers a speed above it) and the
#: nominal carriage travel allowance per generated step, in
#: mm, that the cycle estimate is built from. The estimate
#: is a machine plan, stated as such, never a practical
#: result.
_GENERATED_SPEED_CAP_MM_S = 250.0
_GENERATED_STEP_TRAVEL_MM = 200.0


def is_generated_template(template_data) -> bool:
    """Whether this template was generated from a video.

    The generated builder stamps ``generated_practical``
    metadata with ``built_from_video`` and gives both the
    template and practical ``generated-*`` ids. Any one of
    those marks is enough: a generated practical must never
    fall through to a library practical's machinery (above
    all, never to the pendulum's spool, release gate and
    suspension) just because one mark was lost in transit.
    """
    if not isinstance(template_data, dict):
        return False
    metadata = template_data.get("generated_practical")
    if isinstance(metadata, dict) and metadata.get("built_from_video"):
        return True
    if str(template_data.get("template_id", "") or "").startswith(
        "generated-"
    ):
        return True
    practical = template_data.get("practical")
    if isinstance(practical, dict) and str(
        practical.get("id", "") or ""
    ).startswith("generated-"):
        return True
    return False


def practical_key_for_template(template_data) -> str | None:
    """The demo/inspector key for one template's data.

    One of the seven known library practicals, ``"generated"``
    for a practical generated from a video, or None for a
    template that is neither (an unknown non-generated
    template gets no demo and no inspector -- nothing is
    invented for it). Generated wins over any library id the
    data might also carry: its machinery is the generic
    generated machinery, never a library practical's."""
    if not isinstance(template_data, dict):
        return None
    if is_generated_template(template_data):
        return "generated"
    practical = template_data.get("practical", {}) or {}
    if isinstance(practical, dict):
        key = _PRACTICAL_KEYS.get(str(practical.get("id", "") or ""))
        if key:
            return key
    return _TEMPLATE_KEYS.get(
        str(template_data.get("template_id", "") or "")
    )


def _explicit_suspended_load_flag(template_data) -> bool | None:
    """An explicit suspended-load flag in the template data,
    or None when the template does not state one. Checked on
    the template itself, its machine hint and its generated
    metadata, under the spellings those blocks use."""
    if not isinstance(template_data, dict):
        return None
    blocks = [
        template_data,
        template_data.get("machine_design_hint"),
        template_data.get("generated_practical"),
    ]
    for block in blocks:
        if not isinstance(block, dict):
            continue
        for name in (
            "includes_suspended_load",
            "suspended_load",
            "has_suspended_load",
        ):
            value = block.get(name)
            if isinstance(value, bool):
                return value
    return None


def includes_suspended_load(template_data) -> bool:
    """Whether this template's machine hangs a suspended
    load: True for the pendulum and for any template that is
    not one of the seven known practicals and not generated
    -- the generic gantry IS a pendulum-style machine, and an
    unknown legacy caller keeps exactly what it had. False
    for Hooke, moments, titration, electrolysis, density and
    optics, whose own apparatus is the load at the working
    point, and False for a generated practical, which must
    never inherit the pendulum's spool drum, release gate or
    suspension. The one override is an explicit template
    flag stating a suspended load (or stating none): the
    template's own declaration wins. The pendulum keeps all
    four parts; the others lose the suspension line, the
    suspended mass, the spool drum and the release gate --
    in the scene, the CAD, the BOM, the build steps, the
    wiring and the pictures alike, because every one of
    those derives from this one answer."""
    explicit = _explicit_suspended_load_flag(template_data)
    if explicit is not None:
        return explicit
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


def _part_extents_mm(part: dict) -> tuple[float, float, float, float, float, float] | None:
    """One scene part's axis-aligned extents in the design
    frame (X span, Y depth, Z up): from its centre and size
    for a box/cylinder/sphere, or from its segment endpoints
    for a from/to part (the arm segments), each widened by
    the segment's diameter. None when the part carries no
    usable geometry."""
    try:
        if part.get("from_mm") is not None and part.get("to_mm") is not None:
            xs = [float(part["from_mm"][0]), float(part["to_mm"][0])]
            ys = [float(part["from_mm"][1]), float(part["to_mm"][1])]
            zs = [float(part["from_mm"][2]), float(part["to_mm"][2])]
            size = part.get("size_mm") or [0.0, 0.0, 0.0]
            radius = float(size[0]) / 2.0 if size else 0.0
            return (
                min(xs) - radius, max(xs) + radius,
                min(ys) - radius, max(ys) + radius,
                min(zs) - radius, max(zs) + radius,
            )
        pos = part["position_mm"]
        size = part["size_mm"]
        return (
            float(pos[0]) - float(size[0]) / 2.0,
            float(pos[0]) + float(size[0]) / 2.0,
            float(pos[1]) - float(size[1]) / 2.0,
            float(pos[1]) + float(size[1]) / 2.0,
            float(pos[2]) - float(size[2]) / 2.0,
            float(pos[2]) + float(size[2]) / 2.0,
        )
    except (KeyError, TypeError, ValueError, IndexError):
        return None


def scene_bbox_mm(spec: dict) -> dict:
    """The scene's bounding box in the design frame, over the
    machine parts, the robot parts and the apparatus parts:
    the whole machine the camera must frame, not the gantry
    alone -- the robot stands beside the bench, and its pads
    reach past the bench feet. ``overall_mm`` alone cannot
    give it: it holds the gantry's span, depth and height,
    not the robot's station. An empty spec falls back to the
    overall extents centred on the origin."""
    overall = spec.get("overall_mm") or [0.0, 0.0, 0.0]
    mins = [float("inf")] * 3
    maxs = [float("-inf")] * 3
    found = False
    for part in (
        list(spec.get("parts", []) or [])
        + list(spec.get("robot_parts", []) or [])
        + list(spec.get("apparatus_parts", []) or [])
    ):
        extents = _part_extents_mm(part)
        if extents is None:
            continue
        found = True
        for axis in range(3):
            mins[axis] = min(mins[axis], extents[axis * 2])
            maxs[axis] = max(maxs[axis], extents[axis * 2 + 1])
    if not found:
        span, depth, height = (float(v) for v in overall)
        return {
            "min_mm": [-span / 2.0, -depth / 2.0, 0.0],
            "max_mm": [span / 2.0, depth / 2.0, height],
        }
    return {"min_mm": mins, "max_mm": maxs}


def default_camera_target_mm(spec: dict) -> list[float]:
    """The camera's look-at point, in millimetres in the
    scene script's world frame (X span, Y up, Z depth): the
    centre of the machine-plus-robot bounding box in X and
    Z (the design frame's Y depth maps to world -Z), at half
    the machine's top height in Y -- the middle of the thing
    being looked at, not the gantry's centre, so the robot
    standing beside the bench is in the picture too."""
    bbox = scene_bbox_mm(spec)
    lo, hi = bbox["min_mm"], bbox["max_mm"]
    return [
        (lo[0] + hi[0]) / 2.0,
        hi[2] / 2.0,
        -(lo[1] + hi[1]) / 2.0,
    ]


#: The scene script's vertical field of view, in radians:
#: the PerspectiveCamera is built at 45 degrees, so the
#: framing solver below must use the same half-angle the
#: browser will.
_CAMERA_HALF_FOV_RAD = math.radians(45.0 / 2.0)


def camera_frame_mm(spec: dict) -> tuple[float, float]:
    """The vertical frame the default camera sees at the
    target plane, in millimetres above the floor: (bottom,
    top). From the camera home and target and the script's
    45-degree field of view -- the top and bottom rays from
    the camera through the target plane. The framing is
    right when the bottom sits at or below the floor and the
    top clears the machine's top by its 50 mm margin."""
    home = default_camera_home_mm(spec)
    target = default_camera_target_mm(spec)
    dist_h = math.hypot(
        home[0] - target[0], home[2] - target[2]
    )
    look = math.atan2(target[1] - home[1], dist_h)
    return (
        home[1] + dist_h * math.tan(look - _CAMERA_HALF_FOV_RAD),
        home[1] + dist_h * math.tan(look + _CAMERA_HALF_FOV_RAD),
    )


def default_camera_home_mm(spec: dict) -> list[float]:
    """The default ISO camera position for the scene script,
    in millimetres in the script's world frame (X span, Y up,
    Z depth): on the side the robot teacher's face points,
    at the face azimuth plus the ISO obliquity, looking at
    the machine-plus-robot centre
    (:func:`default_camera_target_mm`). The distance is
    SOLVED, not fixed: the direct Hooke v2 framing pattern --
    bisect the horizontal distance until the asymmetric frame
    at the target plane spans the floor to 50 mm above the
    machine's top, at the script's 45-degree field of view,
    with the camera at 0.62 times the top height looking at
    half the top height. The old fixed home (span * 0.95,
    height * 1.05, depth * 2.4 + span * 0.55) cut the gantry
    top off and hid the robot, because it was sized for the
    gantry alone at no measured margin. Without a face to
    read, it is exactly the old home, so a hand-made scene
    still frames."""
    overall = spec["overall_mm"]
    span, depth, height = (float(v) for v in overall)
    face = robot_face_azimuth_rad(spec)
    if face is None:
        return [
            span * 0.95,
            height * 1.05,
            depth * 2.4 + span * 0.55,
        ]
    azimuth = face + _CAMERA_FACE_OBLIQUITY_RAD
    target = default_camera_target_mm(spec)
    bbox = scene_bbox_mm(spec)
    top_h = float(bbox["max_mm"][2])
    frame_top = top_h + 50.0
    cam_h = 0.62 * top_h
    target_h = 0.5 * top_h

    def frame_top_at(dist_h: float) -> float:
        look = math.atan2(target_h - cam_h, dist_h)
        return cam_h + dist_h * math.tan(look + _CAMERA_HALF_FOV_RAD)

    def frame_bottom_at(dist_h: float) -> float:
        look = math.atan2(target_h - cam_h, dist_h)
        return cam_h + dist_h * math.tan(look - _CAMERA_HALF_FOV_RAD)

    # Bisection: the frame top grows monotonically with the
    # distance, from the camera height at zero distance to
    # unbounded, so exactly one distance puts it on the
    # 50 mm margin. Sixty rounds pin it far tighter than a
    # millimetre.
    lo, hi = 50.0, 50000.0
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if frame_top_at(mid) < frame_top:
            lo = mid
        else:
            hi = mid
    dist_h = (lo + hi) / 2.0
    # The bottom must sit at or below the floor: if the
    # solved distance leaves it above the floor, step the
    # camera back until it does not (the top only gains
    # margin).
    while frame_bottom_at(dist_h) > 0.0:
        dist_h *= 1.1
    return [
        target[0] + dist_h * math.sin(azimuth),
        cam_h,
        target[2] + dist_h * math.cos(azimuth),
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
    grip_open: float | None = None,
) -> dict:
    """One demo keyframe: the absolute end state the scene
    eases to over ``duration_ms``, the readouts shown while it
    runs, and the hand target (the solved arm follows it) --
    ``None`` leaves the arm at its solved base pose. ``grip_open``
    is the gripper's opening at the end of the step, 0.0
    closed (holding) to 1.0 fully open; ``None`` leaves the
    gripper as it was. The hand target is the TRUE work point
    the step is about -- the burette tube, the pin, the bob --
    and the scene script clamps it to the closest point the
    arm can honestly reach, so a step that points at a distant
    reference reads as pointing, never as touching: the
    machine's own hardware (the pin-placement carriage, the
    burette servo gate, the swirl station) does the touching."""
    return {
        "label": label,
        "duration_ms": int(duration_ms),
        "readouts": dict(readouts),
        "moves": dict(moves or {}),
        "hand_mm": (
            [float(v) for v in hand_mm] if hand_mm is not None else None
        ),
        "grip_open": (
            None if grip_open is None else float(grip_open)
        ),
    }


def _demo_hooke(template_data: dict, spec: dict, params=None) -> dict | None:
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
                "CAUSE": "Set the pointer to zero",
                "EFFECT": "Pointer rests on the zero mark",
            },
            moves,
            hand,
            grip_open=0.0,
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
                    "CAUSE": f"Add {load_g:.0f} g load",
                    "EFFECT": (
                        "Spring extends to "
                        f"{extension_mm:.1f} mm"
                    ),
                },
                moves,
                hand,
                grip_open=0.0,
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
                "CAUSE": "Remove the load",
                "EFFECT": "Spring returns; pointer back at zero",
            },
            moves,
            hand,
            grip_open=0.0,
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
                "CAUSE": "Check the pointer at zero load",
                "EFFECT": "Pointer back at the zero mark",
            },
            moves,
            hand,
            grip_open=0.0,
        )
    )
    return {
        "key": "hooke",
        "title": "PLAY DEMO — HOOKE'S LAW",
        "steps": steps,
    }


def _demo_moments(template_data: dict, spec: dict, params=None) -> dict | None:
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
                "CAUSE": "Balance the empty rule on the pivot",
                "EFFECT": (
                    "Rule balances level; centre mark at the pivot"
                ),
            },
            {
                "Metre rule": {"rotation": [0.0, 0.0, 0.0]},
                "Unknown mass": {"position_mm": unknown_pos},
            },
            unknown_pos,
            grip_open=0.0,
        ),
        _step(
            "SLIDING THE UNKNOWN MASS — RULE TIPS",
            1600,
            {
                "RUN STATE": "SLIDING",
                "DISTANCE a": "20.0 cm",
                "DISTANCE b": "12.5 cm",
                "TILT": "3.0°",
                "CAUSE": "Slide the unknown mass toward the pivot",
                "EFFECT": "Rule tips 3.0°",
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
            grip_open=0.0,
        ),
        _step(
            "BALANCED — RULE LEVEL",
            2000,
            {
                "RUN STATE": "BALANCED",
                "DISTANCE a": "20.0 cm",
                "DISTANCE b": "25.0 cm",
                "TILT": "0.0°",
                "CAUSE": "Slide the unknown mass to 25.0 cm",
                "EFFECT": "Rule balances level",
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
            grip_open=0.0,
        ),
    ]
    return {"key": "moments", "title": "PLAY DEMO — MOMENTS", "steps": steps}


def _demo_titration(template_data: dict, spec: dict, params=None) -> dict | None:
    flask = _spec_part(spec, "Conical flask")
    burette = _spec_part(spec, "Burette")
    if flask is None:
        return None
    flask_pos = [float(v) for v in flask["position_mm"]]
    flask_size = [float(v) for v in flask["size_mm"]]
    # The hand's true work points: the flask neck (the
    # swirl station turns the flask -- the hand points at
    # it, open) and the burette tube beside the tap (within
    # reach, so the hand closes on it to turn the tap).
    # The tube runs z 130..580 on the burette's own centre;
    # the neck is the flask's top.
    flask_neck = [
        flask_pos[0], flask_pos[1],
        flask_pos[2] + flask_size[2] / 2.0,
    ]
    if burette is not None:
        burette_pos = [float(v) for v in burette["position_mm"]]
        burette_tube = [burette_pos[0], burette_pos[1], 450.0]
    else:
        burette_tube = flask_neck
    # The meniscus falls as the titre runs in, on the tube's
    # own drawn scale (450 mm of graduations for 50 cm3, so
    # 9 mm per cm3): 540 at the 0 mark, then 429.3, 324.0 and
    # 318.6 mm for the three steps' titres. The meniscus is a
    # derived part -- when it is absent the steps simply do
    # not move it.
    meniscus = _spec_part(spec, "Meniscus")
    if meniscus is not None:
        meniscus_pos = [float(v) for v in meniscus["position_mm"]]

        def _level(titre_cm3: float) -> dict:
            return {
                "Meniscus": {
                    "position_mm": [
                        meniscus_pos[0],
                        meniscus_pos[1],
                        540.0 - 9.0 * titre_cm3,
                    ]
                }
            }

    else:

        def _level(titre_cm3: float) -> dict:
            return {}

    steps = [
        _step(
            "RUNNING IN THE ACID — FLASK SWIRLING",
            2000,
            {
                "RUN STATE": "POURING",
                "TITRE": "12.30 cm3",
                "COLOUR": "PINK",
                "CAUSE": "Run acid in from the burette while swirling",
                "EFFECT": "Titre reaches 12.30 cm3; flask turns pink",
            },
            {
                "Conical flask": {
                    "colour": "#f0a8c8",
                    "rotation": [0.0, 0.0, 0.15],
                },
                **_level(12.30),
            },
            flask_neck,
            grip_open=0.15,
        ),
        _step(
            "NEAR THE ENDPOINT — ADDING DROPWISE",
            2000,
            {
                "RUN STATE": "DROPWISE",
                "TITRE": "24.00 cm3",
                "COLOUR": "PALE PINK",
                "CAUSE": "Add acid dropwise near the endpoint",
                "EFFECT": "Titre reaches 24.00 cm3; pale pink",
            },
            {
                "Conical flask": {
                    "colour": "#eec3d3",
                    "rotation": [0.0, 0.0, -0.15],
                },
                **_level(24.00),
            },
            burette_tube,
            grip_open=0.0,
        ),
        _step(
            "ENDPOINT — PINK TO COLOURLESS, STAYS COLOURLESS",
            2400,
            {
                "RUN STATE": "ENDPOINT",
                "TITRE": "24.60 cm3",
                "COLOUR": "COLOURLESS",
                "CAUSE": "Add the last drops to the endpoint",
                "EFFECT": "Titre reaches 24.60 cm3; stays colourless",
            },
            {
                "Conical flask": {
                    "colour": "#e8ecec",
                    "rotation": [0.0, 0.0, 0.0],
                },
                **_level(24.60),
            },
            flask_neck,
            grip_open=0.15,
        ),
    ]
    return {
        "key": "titration",
        "title": "PLAY DEMO — TITRATION",
        "steps": steps,
    }


def _demo_electrolysis(template_data: dict, spec: dict, params=None) -> dict | None:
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
                "CAUSE": "Lower the cathode into the cell",
                "EFFECT": "Cathode immersed; no charge yet",
            },
            {"Cathode (-)": {"position_mm": lowered}},
            hand_lowered,
            grip_open=0.0,
        ),
        _step(
            "ELECTROLYSING — 0.50 A FOR 30 MINUTES",
            2400,
            {
                "RUN STATE": "RUNNING",
                "CHARGE": "900 C",
                "MASS GAIN": "0.296 g",
                "CAUSE": "Pass 0.50 A for 30 minutes",
                "EFFECT": "Charge reaches 900 C; mass gain 0.296 g",
            },
            {
                "Cathode (-)": {
                    "position_mm": lowered,
                    "colour": "#e08a7a",
                    "scale": [1.12, 1.12, 1.0],
                }
            },
            hand_lowered,
            grip_open=0.0,
        ),
        _step(
            "LIFTING THE CATHODE OUT — DEPOSIT INTACT",
            2000,
            {
                "RUN STATE": "LIFTING",
                "CHARGE": "900 C",
                "MASS GAIN": "0.296 g",
                "CAUSE": "Lift the cathode out of the cell",
                "EFFECT": "Deposit intact; mass gain stays 0.296 g",
            },
            {
                "Cathode (-)": {
                    "position_mm": base,
                    "colour": "#e08a7a",
                    "scale": [1.12, 1.12, 1.0],
                }
            },
            hand_base,
            grip_open=0.0,
        ),
    ]
    return {
        "key": "electrolysis",
        "title": "PLAY DEMO — ELECTROLYSIS",
        "steps": steps,
    }


def _demo_pendulum(template_data: dict, spec: dict, params=None) -> dict | None:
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
    if params is not None:
        # The release point must be within the arm's reach on
        # BOTH sides of the swing: the shoulder sits to one
        # side of the bob, so the far extreme is farther than
        # the release side. Cap the amplitude at the largest
        # value whose extremes stay 1 mm inside the reach --
        # the robot releases from a smaller angle it can
        # actually reach, rather than pointing at a release
        # point beyond its arm. The period does not depend on
        # the angle, so the readouts do not change. When even
        # the rest point is beyond reach the design itself
        # cannot reach its own working point, and no smaller
        # angle fixes that -- the amplitude is left alone so
        # the gap stays visible instead of being hidden.
        layout = robot_layout(params)
        shoulder = (
            layout.shoulder_x_m * 1000.0,
            layout.shoulder_y_m * 1000.0,
            layout.shoulder_z_m * 1000.0,
        )
        reach = (
            layout.upper_arm_m + layout.forearm_m + layout.gripper_m
        ) * 1000.0

        def _extreme_dist(amp: float) -> float:
            z = pivot[2] - math.sqrt(
                max(length_mm**2 - amp**2, 0.0)
            )
            return max(
                math.dist(
                    shoulder, [mass_pos[0] + amp, mass_pos[1], z]
                ),
                math.dist(
                    shoulder, [mass_pos[0] - amp, mass_pos[1], z]
                ),
            )

        if (
            _extreme_dist(0.0) <= reach - 1.0
            and _extreme_dist(amp_mm) > reach - 1.0
        ):
            lo, hi = 0.0, amp_mm
            for _ in range(50):
                mid = (lo + hi) / 2.0
                if _extreme_dist(mid) <= reach - 1.0:
                    lo = mid
                else:
                    hi = mid
            amp_mm = lo

    def swing(dx_mm: float):
        z = pivot[2] - math.sqrt(max(length_mm**2 - dx_mm**2, 0.0))
        point = [mass_pos[0] + dx_mm, mass_pos[1], z]
        return (
            {
                "Suspended mass": {"position_mm": point},
                "Suspension line": {"line_to_mm": point},
            },
            point,
        )

    # The hand follows the bob it released: closed on it at
    # the release point, open once it is swinging free. The
    # release point is within reach, so the hand is really
    # there at the start, not pointing at it from afar.
    moves, bob = swing(amp_mm)
    steps = [
        _step(
            "RELEASED AT A SMALL ANGLE",
            half_ms,
            {
                "RUN STATE": "RELEASED",
                "LENGTH": f"{length_mm / 1000.0:.2f} m",
                "PERIOD": f"{period_s:.2f} s",
                "CAUSE": "Displace the bob a small angle and release it",
                "EFFECT": f"Bob swings; period {period_s:.2f} s",
            },
            moves,
            bob,
            grip_open=0.0,
        ),
    ]
    _swing_effects = {
        "SWINGING THROUGH THE CENTRE": "Bob passes through the centre",
        "SWINGING TO THE OTHER SIDE": "Bob reaches the other side",
        "BACK AT THE CENTRE": "Bob back at the centre",
    }
    for label, dx in (
        ("SWINGING THROUGH THE CENTRE", 0.0),
        ("SWINGING TO THE OTHER SIDE", -amp_mm),
        ("BACK AT THE CENTRE", 0.0),
    ):
        moves, bob = swing(dx)
        steps.append(
            _step(
                label,
                half_ms,
                {
                    "RUN STATE": "SWINGING",
                    "LENGTH": f"{length_mm / 1000.0:.2f} m",
                    "PERIOD": f"{period_s:.2f} s",
                    "CAUSE": "Bob swings freely",
                    "EFFECT": _swing_effects[label],
                },
                moves,
                bob,
                grip_open=0.15,
            )
        )
    return {
        "key": "pendulum",
        "title": "PLAY DEMO — SIMPLE PENDULUM",
        "steps": steps,
    }


def _worked_row(template_data: dict, *required: str) -> dict | None:
    """The first observation row carrying every required
    numeric field, or None."""
    rows = ((template_data.get("observation_spec") or {}).get("rows") or [])
    for row in rows:
        if not isinstance(row, dict):
            continue
        if all(
            isinstance(row.get(name), (int, float))
            and not isinstance(row.get(name), bool)
            for name in required
        ):
            return row
    return None


def _demo_density(template_data: dict, spec: dict, params=None) -> dict | None:
    # The scene hangs solid S3 (the slotted mass) in the water
    # beaker, so the demo runs that worked row when the
    # template carries it, else the first complete row. Every
    # readout is that row's own numbers.
    rows = ((template_data.get("observation_spec") or {}).get("rows") or [])
    row = next(
        (
            r for r in rows
            if isinstance(r, dict)
            and "S3" in str(r.get("solid", ""))
            and isinstance(r.get("weight_air_N"), (int, float))
        ),
        None,
    ) or _worked_row(
        template_data,
        "weight_air_N", "weight_water_N", "weight_liquid_N",
    )
    if row is None:
        return None
    balance = _spec_part(spec, "Spring balance")
    thread = _spec_part(spec, "Thread")
    marker = _spec_part(spec, "Marker disc")
    solid = next(
        (
            p for p in spec.get("apparatus_parts", [])
            if "solid" in str(p.get("name", "")).lower()
            or "slotted mass" in str(p.get("name", "")).lower()
        ),
        None,
    )
    beaker_water = _spec_part(spec, "Beaker of water")
    water = _spec_part(spec, "Water")
    beaker_liquid = _spec_part(spec, "Beaker of liquid L")
    liquid = _spec_part(spec, "Liquid L")
    water_surface = _spec_part(spec, "Water surface")
    liquid_surface = _spec_part(spec, "Liquid L surface")
    if None in (
        balance, thread, marker, solid,
        beaker_water, water, beaker_liquid, liquid,
    ):
        return None
    wa = float(row["weight_air_N"])
    ww = float(row["weight_water_N"])
    wl = float(row["weight_liquid_N"])
    u_w = float(row.get("upthrust_water_N", wa - ww))
    u_l = float(row.get("upthrust_liquid_N", wa - wl))
    rd_solid = float(
        row.get("relative_density_solid", wa / u_w if u_w else 0.0)
    )
    rd_liquid = float(
        row.get(
            "relative_density_liquid_row",
            u_l / u_w if u_w else 0.0,
        )
    )
    solid_name = str(row.get("solid", "solid"))
    working = [float(v) for v in spec["robot_pose"]["target_mm"]]
    assembly = [balance, thread, marker, solid]
    base = {
        p["name"]: [float(v) for v in p["position_mm"]]
        for p in assembly + [beaker_water, water, beaker_liquid, liquid]
        + [p for p in (water_surface, liquid_surface) if p is not None]
    }
    # The hanging assembly -- balance, thread, marker disc and
    # solid -- rises and lowers as one piece, so the thread
    # length and the marker's place on it never change; the
    # beakers slide on the bench to swap which liquid sits
    # under the solid. The lift clears the beaker rim from
    # the immersed rest state the scene opens in.
    lift_mm = 140.0

    def state(dz: float, swapped: bool):
        moves = {}
        for part in assembly:
            pos = base[part["name"]]
            moves[part["name"]] = {
                "position_mm": [pos[0], pos[1], pos[2] + dz]
            }
        water_x = base[beaker_liquid["name"]][0] if swapped else (
            base[beaker_water["name"]][0]
        )
        liquid_x = base[beaker_water["name"]][0] if swapped else (
            base[beaker_liquid["name"]][0]
        )
        for part, x in (
            (beaker_water, water_x), (water, water_x),
            (beaker_liquid, liquid_x), (liquid, liquid_x),
            (water_surface, water_x), (liquid_surface, liquid_x),
        ):
            if part is None:
                continue
            pos = base[part["name"]]
            moves[part["name"]] = {
                "position_mm": [x, pos[1], pos[2]]
            }
        hand = [working[0], working[1], working[2] + dz]
        return moves, hand

    def readouts(state_name: str, cause="", effect="", **extra: str) -> dict:
        out = {"RUN STATE": state_name, "Wa": f"{wa:.2f} N"}
        if cause:
            out["CAUSE"] = cause
        if effect:
            out["EFFECT"] = effect
        out.update(extra)
        return out

    steps = []
    moves, hand = state(lift_mm, False)
    steps.append(_step(
        f"WEIGH {solid_name.upper()} IN AIR — BALANCE AT REST",
        1800,
        readouts(
            "WEIGHING IN AIR",
            cause="Hang the solid in air",
            effect=f"Balance reads {wa:.2f} N",
        ),
        moves, hand,
        grip_open=0.0,
    ))
    moves, hand = state(0.0, False)
    steps.append(_step(
        "LOWERING THE SOLID INTO THE WATER — FULLY IMMERSED, "
        "TOUCHING NEITHER SIDE NOR BOTTOM",
        1800,
        readouts(
            "LOWERING INTO WATER",
            cause="Lower the solid into the water",
            effect=f"Apparent weight falls to {ww:.2f} N",
            Ww=f"{ww:.2f} N",
        ),
        moves, hand,
        grip_open=0.0,
    ))
    steps.append(_step(
        "HOLD STILL — READ THE BALANCE IN WATER",
        2000,
        readouts(
            "READING IN WATER",
            cause="Hold still and read the balance",
            effect=(
                f"Reading {ww:.2f} N; upthrust {u_w:.2f} N"
            ),
            Ww=f"{ww:.2f} N",
            U_w=f"{u_w:.2f} N",
            **{"RD SOLID": f"{rd_solid:.2f}"},
        ),
        moves, hand,
        grip_open=0.0,
    ))
    moves, hand = state(lift_mm, False)
    steps.append(_step(
        "LIFTING THE SOLID CLEAR OF THE WATER",
        1600,
        readouts(
            "LIFTING CLEAR",
            cause="Lift the solid clear of the water",
            effect=f"Balance returns toward {wa:.2f} N",
            Ww=f"{ww:.2f} N",
        ),
        moves, hand,
        grip_open=0.0,
    ))
    moves, hand = state(lift_mm, True)
    steps.append(_step(
        "SLIDING LIQUID L UNDER THE SOLID — WATER BEAKER ASIDE",
        1600,
        readouts(
            "CHANGING BEAKER",
            cause="Slide liquid L under the solid",
            effect="Liquid L sits under the solid",
        ),
        moves, hand,
        grip_open=0.0,
    ))
    moves, hand = state(0.0, True)
    steps.append(_step(
        "LOWERING THE SOLID INTO LIQUID L — FULLY IMMERSED",
        1800,
        readouts(
            "LOWERING INTO LIQUID L",
            cause="Lower the solid into liquid L",
            effect=f"Apparent weight falls to {wl:.2f} N",
            WL=f"{wl:.2f} N",
        ),
        moves, hand,
        grip_open=0.0,
    ))
    steps.append(_step(
        "HOLD STILL — READ THE BALANCE IN LIQUID L",
        2000,
        readouts(
            "READING IN LIQUID L",
            cause="Hold still and read the balance",
            effect=(
                f"Reading {wl:.2f} N; upthrust {u_l:.2f} N"
            ),
            WL=f"{wl:.2f} N",
            U_L=f"{u_l:.2f} N",
            **{"RD LIQUID L": f"{rd_liquid:.2f}"},
        ),
        moves, hand,
        grip_open=0.0,
    ))
    moves, hand = state(lift_mm, True)
    steps.append(_step(
        "LIFTING CLEAR — RELATIVE DENSITIES FROM THE THREE "
        "WEIGHINGS",
        2000,
        readouts(
            "COMPLETE",
            cause="Lift clear and compare the three weighings",
            effect=(
                f"Relative densities {rd_solid:.2f} (solid) and "
                f"{rd_liquid:.2f} (liquid L)"
            ),
            Ww=f"{ww:.2f} N",
            WL=f"{wl:.2f} N",
            U_w=f"{u_w:.2f} N",
            U_L=f"{u_l:.2f} N",
            **{
                "RD SOLID": f"{rd_solid:.2f}",
                "RD LIQUID L": f"{rd_liquid:.2f}",
            },
        ),
        moves, hand,
        grip_open=0.0,
    ))
    return {
        "key": "density",
        "title": "PLAY DEMO — DENSITY AND UPTHRUST",
        "steps": steps,
    }


def _demo_optics(template_data: dict, spec: dict, params=None) -> dict | None:
    # The scene's pins stand for the largest incidence angle
    # in the worked table (i = 60 degrees in the template),
    # so the demo runs that row; every readout is the row's
    # own i, r and n. The ray lines are derived props (the
    # pin lines joined across the block's own faces, at paper
    # level): the paper starts blank, and the demo's "JOIN
    # THE PIN HOLES" step draws them -- the ruler and pencil
    # do the drawing, the protractor the measuring, exactly
    # as on the bench. The pin heads ride their pins when a
    # pin is lifted.
    rows = [
        r for r in (
            (template_data.get("observation_spec") or {}).get("rows")
            or []
        )
        if isinstance(r, dict)
        and isinstance(r.get("i_deg"), (int, float))
        and isinstance(r.get("r_deg"), (int, float))
    ]
    if not rows:
        return None
    row = max(rows, key=lambda r: float(r["i_deg"]))
    i_deg = float(row["i_deg"])
    r_deg = float(row["r_deg"])
    sin_i = float(row.get("sin_i", math.sin(math.radians(i_deg))))
    sin_r = float(row.get("sin_r", math.sin(math.radians(r_deg))))
    n_row = float(row.get("n_row", sin_i / sin_r if sin_r else 0.0))
    names = (
        "White paper", "Glass block",
        "Optical pin P1", "Optical pin P2",
        "Optical pin P3", "Optical pin P4",
        "Protractor", "Ruler", "Pencil",
    )
    parts = {name: _spec_part(spec, name) for name in names}
    if any(part is None for part in parts.values()):
        return None
    base = {
        name: [float(v) for v in parts[name]["position_mm"]]
        for name in names
    }
    pin_half_height = float(parts["Optical pin P1"]["size_mm"][2]) / 2.0
    pin_top = lambda pin: [pin[0], pin[1], pin[2] + pin_half_height]
    pin_names = [f"Optical pin P{n}" for n in (1, 2, 3, 4)]
    head_names = [f"{name} head" for name in pin_names]
    heads = {name: _spec_part(spec, name) for name in head_names}
    head_base = {
        name: [float(v) for v in part["position_mm"]]
        for name, part in heads.items() if part is not None
    }
    ray_names = ("Incident ray", "Refracted ray", "Emergent ray")
    rays = {name: _spec_part(spec, name) for name in ray_names}
    ray_len = {
        name: float(part["size_mm"][2])
        for name, part in rays.items() if part is not None
    }
    # The incident/emergent pin lines' direction on the paper,
    # from the pins' own placed positions: the ruler turns to
    # lie along the line it is drawing.
    p1, p2 = base["Optical pin P1"], base["Optical pin P2"]
    line_angle = math.atan2(p2[1] - p1[1], p2[0] - p1[0])
    incident_mid = [(p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0]
    p3, p4 = base["Optical pin P3"], base["Optical pin P4"]
    emergent_mid = [(p3[0] + p4[0]) / 2.0, (p3[1] + p4[1]) / 2.0]
    block = base["Glass block"]
    # The hand's true work points, step by step: the pencil
    # where it draws, the pin where it is placed, the block
    # where it is lifted, the protractor where it measures.
    # The pins stand on the paper, far from the shoulder, so
    # the solved hand points at them from its closest
    # approach -- the pin-placement carriage does the
    # placing, the hand never claims to touch what it only
    # points at. A closed grip (0.0) means holding; an open
    # grip (0.15) means pointing.
    pencil_z = base["Pencil"][2] + 10.0
    hand_at_pencil = lambda xy: [xy[0], xy[1], pencil_z]

    def state(
        *,
        pins_up: tuple = (),
        block_up: float = 0.0,
        ruler_at=None,
        ruler_angle: float = 0.0,
        pencil_at=None,
        protractor_at=None,
        rays_shown: bool = False,
    ):
        moves = {}
        for name in names:
            pos = list(base[name])
            rotation = [0.0, 0.0, 0.0]
            if name in pins_up:
                pos[2] += 70.0
            if name == "Glass block":
                pos[2] += block_up
            if name == "Ruler" and ruler_at is not None:
                pos = [ruler_at[0], ruler_at[1], pos[2] + 6.0]
                rotation = [0.0, 0.0, ruler_angle]
            if name == "Pencil" and pencil_at is not None:
                pos = [pencil_at[0], pencil_at[1], pos[2] + 10.0]
                rotation = [0.0, 0.0, ruler_angle]
            if name == "Protractor" and protractor_at is not None:
                pos = [
                    protractor_at[0], protractor_at[1], pos[2] + 8.0,
                ]
            moves[name] = {
                "position_mm": pos, "rotation": rotation,
            }
        # The pin heads ride their pins; the ray lines grow
        # from a dot to full length only when the step draws
        # them (the paper starts blank).
        for pin_name, head_name in zip(pin_names, head_names):
            if head_name not in head_base:
                continue
            pos = list(head_base[head_name])
            if pin_name in pins_up:
                pos[2] += 70.0
            moves[head_name] = {
                "position_mm": pos, "rotation": [0.0, 0.0, 0.0],
            }
        for ray_name, length in ray_len.items():
            moves[ray_name] = {
                "scale": [1.0, length, 1.0] if rays_shown
                else [0.001, 0.001, 0.001],
            }
        return moves

    def readouts(state_name: str, i="—", r="—", n="—", cause="",
                 effect="", **extra):
        out = {
            "RUN STATE": state_name,
            "i": i, "r": r, "n": n,
        }
        if cause:
            out["CAUSE"] = cause
        if effect:
            out["EFFECT"] = effect
        out.update(extra)
        return out

    i_text = f"{i_deg:.0f}°"
    steps = [
        _step(
            "GLASS BLOCK ON THE PAPER — TRACE ITS OUTLINE",
            1800,
            readouts(
                "TRACING OUTLINE",
                cause="Place the block on the paper",
                effect="Block outline traced on the paper",
            ),
            state(
                pins_up=tuple(pin_names),
                pencil_at=[block[0] + 55.0, block[1]],
            ),
            hand_at_pencil([block[0] + 55.0, block[1]]),
            grip_open=0.0,
        ),
        _step(
            f"DRAW THE NORMAL AND INCIDENT LINE AT i = {i_text}",
            1800,
            readouts(
                "DRAWING",
                i=i_text,
                cause=f"Draw the normal and incident line at i = {i_text}",
                effect=f"Incident line at {i_text} on the paper",
            ),
            state(
                pins_up=tuple(pin_names),
                ruler_at=incident_mid,
                ruler_angle=line_angle,
                pencil_at=p2[:2],
            ),
            hand_at_pencil(p2[:2]),
            grip_open=0.0,
        ),
        _step(
            "STICK PINS P1 AND P2 ON THE INCIDENT LINE, WELL "
            "SEPARATED",
            1800,
            readouts(
                "PLACING P1 P2",
                i=i_text,
                cause="Stick pins P1 and P2 on the incident line",
                effect="Pins stand on the incident line, well separated",
            ),
            state(pins_up=("Optical pin P3", "Optical pin P4")),
            pin_top(p2),
            grip_open=0.0,
        ),
        _step(
            "SIGHT THROUGH THE BLOCK — P3 AND P4 COVER THE "
            "IMAGES OF P1 AND P2",
            2200,
            readouts(
                "SIGHTING",
                i=i_text,
                cause="Sight through the block",
                effect="P3 and P4 cover the images of P1 and P2",
            ),
            state(),
            pin_top(p3),
            grip_open=0.15,
        ),
        _step(
            "REMOVE THE BLOCK AND PINS — PIN HOLES STAY IN THE "
            "PAPER",
            1800,
            readouts(
                "REMOVING",
                i=i_text,
                cause="Remove the block and pins",
                effect="Pin holes stay in the paper",
            ),
            state(pins_up=tuple(pin_names), block_up=90.0),
            [block[0], block[1], block[2] + 90.0],
            grip_open=0.0,
        ),
        _step(
            "JOIN THE PIN HOLES — INCIDENT, REFRACTED AND "
            "EMERGENT LINES",
            2000,
            readouts(
                "DRAWING RAYS",
                i=i_text,
                cause="Join the pin holes with the ruler",
                effect="Incident, refracted and emergent rays appear",
            ),
            state(
                pins_up=tuple(pin_names),
                block_up=90.0,
                ruler_at=emergent_mid,
                ruler_angle=line_angle,
                pencil_at=p3[:2],
                rays_shown=True,
            ),
            hand_at_pencil(p3[:2]),
            grip_open=0.0,
        ),
        _step(
            "MEASURE r FROM THE NORMAL WITH THE PROTRACTOR",
            2200,
            readouts(
                "MEASURING",
                i=i_text,
                r=f"{r_deg:.0f}°",
                n=f"{n_row:.2f}",
                cause="Measure r from the normal with the protractor",
                effect=f"r = {r_deg:.0f}°; n = {n_row:.2f}",
                **{
                    "sin i": f"{sin_i:.3f}",
                    "sin r": f"{sin_r:.3f}",
                },
            ),
            state(
                pins_up=tuple(pin_names),
                block_up=90.0,
                protractor_at=[block[0], block[1]],
                rays_shown=True,
            ),
            [block[0], block[1], base["Protractor"][2] + 8.0],
            grip_open=0.15,
        ),
    ]
    return {
        "key": "optics",
        "title": "PLAY DEMO — REFRACTION THROUGH A GLASS BLOCK",
        "steps": steps,
    }


def _normalised_name(value) -> str:
    return " ".join(
        "".join(
            ch if ch.isalnum() else " "
            for ch in str(value or "").lower()
        ).split()
    )


def _demo_generated(template_data: dict, spec: dict, params=None) -> dict:
    """The generic generated demo: the robot hand visits the
    schematic apparatus props in the generated steps' own
    order, captioned with the steps' own titles. Each demo
    step shows the step's cause -> effect chain: the cause is
    the step's action as worded in the video, the effect is
    the visible change the video evidence states (labelled
    recovered), a teacher-confirm inference (labelled as
    such), or -- when nothing was recovered -- stated as not
    recovered for the teacher to confirm. A step that names
    no apparatus the scene carries leaves the hand at the
    working point rather than visiting a guessed prop."""
    apparatus = list(spec.get("apparatus_parts", []) or [])
    working = [float(v) for v in spec["robot_pose"]["target_mm"]]
    raw_steps = [
        s for s in (template_data.get("steps") or [])
        if isinstance(s, dict) and str(s.get("title", "")).strip()
    ]
    raw_steps.sort(
        key=lambda s: s.get("order", 0)
        if isinstance(s.get("order"), (int, float)) else 0
    )

    def match_prop(refs, text: str):
        wanted = [_normalised_name(ref) for ref in refs]
        wanted = [w for w in wanted if w]
        for w in wanted:
            for prop in apparatus:
                name = _normalised_name(prop.get("name"))
                if name and (name == w or name in w or w in name):
                    return prop
        normalised_text = _normalised_name(text)
        for prop in apparatus:
            name = _normalised_name(prop.get("name"))
            if name and name in normalised_text:
                return prop
        return None

    steps = []
    total = len(raw_steps)
    for index, raw in enumerate(raw_steps):
        title = str(raw.get("title", "")).strip()
        refs = [
            str(ref) for ref in (raw.get("apparatus_refs") or [])
            if str(ref).strip()
        ]
        actions = []
        for primitive in raw.get("motion_primitives") or []:
            if isinstance(primitive, dict) and primitive.get("type"):
                actions.append(str(primitive["type"]))
            elif isinstance(primitive, str) and primitive.strip():
                actions.append(primitive.strip())
        if not actions and raw.get("action"):
            actions = [str(raw["action"])]
        prop = match_prop(
            refs, f"{title} {raw.get('narration', '')}"
        )
        if prop is not None:
            pos = [float(v) for v in prop["position_mm"]]
            top = pos[2] + float(prop["size_mm"][2]) / 2.0
            hand = [
                pos[0], pos[1],
                max(working[2], top + 60.0),
            ]
            apparatus_text = str(prop["name"])
        else:
            hand = list(working)
            apparatus_text = (
                ", ".join(refs) if refs else "not recovered"
            )
        # The grip follows the action: a grasping, holding
        # or placing step closes the gripper, a visit or a
        # look just points, open.
        grip = 0.15
        if any(
            word in " ".join(actions).lower()
            for word in (
                "grasp", "hold", "pick", "place", "insert",
                "attach", "lift", "lower", "pour",
            )
        ):
            grip = 0.0
        pair = raw.get("cause_effect") or {}
        cause = str(pair.get("cause") or "").strip()
        effect = str(pair.get("effect") or "").strip()
        source = str(pair.get("source") or "absent")
        if source == "recovered":
            effect_text = (
                f"{effect} (recovered from the video)"
                if effect else
                "Not recovered — teacher to confirm"
            )
        elif source == "teacher_confirm":
            effect_text = (
                f"{effect} (teacher to confirm)"
                if effect else
                "Not recovered — teacher to confirm"
            )
        else:
            effect_text = "Not recovered — teacher to confirm"
        steps.append(_step(
            title,
            1600,
            {
                "STEP": f"{index + 1} of {total}",
                "ACTION": (
                    ", ".join(actions)
                    if actions else "teacher to confirm"
                ),
                "APPARATUS": apparatus_text,
                "CAUSE": cause or "Not recovered",
                "EFFECT": effect_text[:160],
                "STATUS": "GENERATED — TEACHER TO CONFIRM",
            },
            {},
            hand,
            grip_open=grip,
        ))
    if not steps:
        # No generated steps survived: the machine still runs
        # its schematic apparatus in order, captioned as what
        # it is -- a visit, not a recovered method.
        for index, prop in enumerate(apparatus):
            pos = [float(v) for v in prop["position_mm"]]
            top = pos[2] + float(prop["size_mm"][2]) / 2.0
            steps.append(_step(
                f"Visit schematic apparatus: {prop['name']} "
                "(teacher to confirm)",
                1600,
                {
                    "STEP": f"{index + 1} of {len(apparatus)}",
                    "ACTION": "teacher to confirm",
                    "APPARATUS": str(prop["name"]),
                    "CAUSE": "Visit the apparatus",
                    "EFFECT": "Not recovered — teacher to confirm",
                    "STATUS": "GENERATED — TEACHER TO CONFIRM",
                },
                {},
                [pos[0], pos[1], max(working[2], top + 60.0)],
            ))
    if not steps:
        steps.append(_step(
            "Generated practical — teacher to confirm the "
            "apparatus and steps",
            1600,
            {
                "STEP": "1 of 1",
                "ACTION": "teacher to confirm",
                "APPARATUS": "not recovered",
                "CAUSE": "Not recovered",
                "EFFECT": "Not recovered — teacher to confirm",
                "STATUS": "GENERATED — TEACHER TO CONFIRM",
            },
            {},
            working,
        ))
    return {
        "key": "generated",
        "title": "PLAY DEMO — GENERATED PRACTICAL "
        "(TEACHER TO CONFIRM)",
        "steps": steps,
    }


_DEMO_BUILDERS = {
    "hooke": _demo_hooke,
    "moments": _demo_moments,
    "titration": _demo_titration,
    "electrolysis": _demo_electrolysis,
    "pendulum": _demo_pendulum,
    "density": _demo_density,
    "optics": _demo_optics,
    "generated": _demo_generated,
}


def demo_spec_for_template(
    template_data, spec: dict, params=None
) -> dict | None:
    """The demo animation for one template, as data for the
    scene script: the key, the PLAY DEMO title and the
    keyframe steps (absolute end states, durations, readouts,
    hand target). None when the template is unknown (and not
    generated) or its data/parts cannot support a demo --
    the scene then has no demo, exactly as before, rather
    than a guessed one. A generated practical always gets
    its generic demo: the hand visits the schematic props
    in the generated steps' order. ``params`` is the design
    the scene was built from: the pendulum demo uses it to
    cap its release amplitude inside the arm's reach."""
    key = practical_key_for_template(template_data)
    if key is None:
        return None
    builder = _DEMO_BUILDERS.get(key)
    if builder is None:
        return None
    try:
        demo = builder(template_data or {}, spec, params)
    except Exception:
        return None
    return _clamp_demo_hands_to_reach(demo, params)


def _clamp_demo_hands_to_reach(demo: dict | None, params=None) -> dict | None:
    """Clamp every demo hand target inside the arm's reach.

    The builders declare the TRUE work point for each step --
    the flask neck, the pin, the bob -- because that is what
    the step is about. But a hand target beyond the arm is a
    target the machine cannot honestly reach: the scene
    script would clamp it to the closest approach anyway, so
    the emitted demo states the wrist point the arm can
    actually reach, and records the true work point beside it
    as ``work_point_mm`` (None when the hand IS the work
    point -- the step's narration must not claim the hand
    touches what it only points at; the machine's own hardware
    does the touching). The clamp leaves 1 mm of margin inside
    the reach (upper arm + forearm + gripper), on the ray from
    the shoulder through the true point. The pendulum's own
    amplitude cap keeps its hand ON the bob, so the clamp is a
    no-op there; without ``params`` there is no reach to clamp
    to, and the true points stand.
    """
    if demo is None or params is None:
        return demo
    layout = robot_layout(params)
    shoulder = (
        layout.shoulder_x_m * 1000.0,
        layout.shoulder_y_m * 1000.0,
        layout.shoulder_z_m * 1000.0,
    )
    reach = (
        layout.upper_arm_m + layout.forearm_m + layout.gripper_m
    ) * 1000.0
    limit = reach - 1.0
    for step in demo.get("steps", []):
        hand = step.get("hand_mm")
        if hand is None:
            continue
        dist = math.dist(shoulder, hand)
        if dist <= limit:
            continue
        scale = limit / dist
        step["work_point_mm"] = [float(v) for v in hand]
        step["hand_mm"] = [
            shoulder[i] + (hand[i] - shoulder[i]) * scale
            for i in range(3)
        ]
    return demo


# ------------------------------------------------------------ inspector
#
# The inspector's controls and arithmetic, in Python, mirrored
# by INSPECTOR_SCRIPT in JavaScript (same formulas, same
# limits). ``inspector_compute`` is the Python side the tests
# run the JavaScript against for every control combination.


def _is_number(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and value == value
        and value not in (float("inf"), float("-inf"))
    )


def _option_value(value: float) -> str:
    number = float(value)
    if number == int(number):
        return str(int(number))
    return f"{number:.6g}"


def _density_inspector_spec(template_data: dict) -> dict:
    rows = [
        r for r in (
            (template_data.get("observation_spec") or {}).get("rows")
            or []
        )
        if isinstance(r, dict)
        and _is_number(r.get("relative_density_solid"))
    ]
    solid_options = []
    seen = set()
    for row in rows:
        rd = float(row["relative_density_solid"])
        if rd in seen:
            continue
        seen.add(rd)
        solid = str(row.get("solid", "")).strip()
        label = f"{rd:.2f}" + (f" ({solid})" if solid else "")
        solid_options.append(
            {"value": _option_value(rd), "label": label}
        )
    if not solid_options:
        solid_options = [
            {
                "value": _option_value(_DENSITY_WORKED_SOLID_RD),
                "label": f"{_DENSITY_WORKED_SOLID_RD:.2f}",
            }
        ]
    worked = (
        (template_data.get("observation_spec") or {}).get(
            "worked_result"
        )
        or {}
    )
    liquid_default = worked.get("relative_density_liquid")
    if not _is_number(liquid_default):
        liquid_default = _DENSITY_WORKED_LIQUID_RD
    liquid_values = [0.6, 0.8, 1.0, 1.2]
    if float(liquid_default) not in liquid_values:
        liquid_values.append(float(liquid_default))
        liquid_values.sort()
    return {
        "key": "density",
        "title": "INSPECTOR — DENSITY AND UPTHRUST",
        "controls": [
            {
                "id": "sel-solid-rd",
                "label": "Solid relative density",
                "options": solid_options,
                "default": _option_value(
                    _DENSITY_WORKED_SOLID_RD
                    if _DENSITY_WORKED_SOLID_RD in seen
                    else float(solid_options[0]["value"])
                ),
            },
            {
                "id": "sel-liquid-rd",
                "label": "Liquid L relative density",
                "options": [
                    {
                        "value": _option_value(v),
                        "label": f"{v:.2f}",
                    }
                    for v in liquid_values
                ],
                "default": _option_value(float(liquid_default)),
            },
        ],
    }


def _optics_inspector_spec(template_data: dict) -> dict:
    rows = [
        r for r in (
            (template_data.get("observation_spec") or {}).get("rows")
            or []
        )
        if isinstance(r, dict) and _is_number(r.get("i_deg"))
    ]
    angles = []
    for row in rows:
        angle = float(row["i_deg"])
        if angle not in angles:
            angles.append(angle)
    if not angles:
        angles = [20.0, 30.0, 40.0, 50.0, 60.0]
    worked = (
        (template_data.get("observation_spec") or {}).get(
            "worked_result"
        )
        or {}
    )
    n_default = worked.get("derived_constant")
    if not _is_number(n_default):
        n_default = _OPTICS_WORKED_N
    n_values = [1.33, 1.40, 1.50, 1.60]
    if float(n_default) not in n_values:
        n_values.append(float(n_default))
        n_values.sort()
    return {
        "key": "optics",
        "title": "INSPECTOR — REFRACTION THROUGH A GLASS BLOCK",
        "controls": [
            {
                "id": "sel-incidence",
                "label": "Angle of incidence i",
                "options": [
                    {
                        "value": _option_value(a),
                        "label": f"{a:.0f}°",
                    }
                    for a in angles
                ],
                "default": _option_value(
                    _OPTICS_WORKED_I_DEG
                    if _OPTICS_WORKED_I_DEG in angles
                    else max(angles)
                ),
            },
            {
                "id": "sel-refractive-index",
                "label": "Refractive index n",
                "options": [
                    {
                        "value": _option_value(v),
                        "label": f"{v:.2f}",
                    }
                    for v in n_values
                ],
                "default": _option_value(float(n_default)),
            },
        ],
    }


def _axis_numeric_options(axis: dict) -> list[float]:
    """The numeric settings one variation axis offers, from
    its stated values/options or its stated range. Empty
    when the axis states no numbers -- none are invented."""
    for field in ("values", "options"):
        raw = axis.get(field)
        if isinstance(raw, (list, tuple)):
            values = []
            for item in raw:
                if _is_number(item) and float(item) not in values:
                    values.append(float(item))
            if values:
                return values
    low = high = step = None
    raw_range = axis.get("range")
    if isinstance(raw_range, (list, tuple)) and len(raw_range) >= 2:
        if _is_number(raw_range[0]) and _is_number(raw_range[1]):
            low, high = float(raw_range[0]), float(raw_range[1])
            if len(raw_range) >= 3 and _is_number(raw_range[2]):
                step = float(raw_range[2])
    elif isinstance(raw_range, dict):
        if _is_number(raw_range.get("min")) and _is_number(
            raw_range.get("max")
        ):
            low = float(raw_range["min"])
            high = float(raw_range["max"])
            if _is_number(raw_range.get("step")):
                step = float(raw_range["step"])
    if low is None and _is_number(axis.get("min")) and _is_number(
        axis.get("max")
    ):
        low, high = float(axis["min"]), float(axis["max"])
        if _is_number(axis.get("step")):
            step = float(axis["step"])
    if low is None or high is None or high < low:
        return []
    if high == low:
        return [low]
    if step and step > 0:
        values = []
        value = low
        while value <= high + 1e-9 and len(values) < 64:
            values.append(round(value, 6))
            value += step
        if values and values[-1] != high:
            values.append(high)
        return values
    return [
        round(low + (high - low) * index / 4.0, 6)
        for index in range(5)
    ]


def _generated_axis_controls(template_data: dict) -> list[dict]:
    """Numeric controls from the generated practical's own
    variation axes, topped up from its measured quantities'
    recovered values. There is NO cap on how many axes or
    values are shown: every recovered axis appears, in the
    template's order, and every recovered value is a setting
    -- a dropped axis here is a variation the video named
    that the teacher never sees. Every setting is labelled
    teacher-to-confirm or machine-only, as its source says.
    """
    metadata = template_data.get("generated_practical") or {}
    axes = []
    for source in (
        metadata.get("variation_axes")
        if isinstance(metadata, dict) else None,
        template_data.get("variation_axes"),
    ):
        if isinstance(source, (list, tuple)) and source:
            axes = [a for a in source if isinstance(a, dict)]
            break
    controls = []
    covered = set()
    for axis in axes:
        name = str(
            axis.get("name") or axis.get("axis")
            or axis.get("parameter") or ""
        ).strip()
        values = _axis_numeric_options(axis)
        if not name or not values:
            continue
        unit = str(axis.get("unit", "") or "").strip()
        machine_only = axis.get("source") == "machine_only"
        suffix = (
            " (machine-only)" if machine_only
            else " (teacher to confirm)"
        )
        default = axis.get("value", axis.get("default"))
        default_value = (
            float(default)
            if _is_number(default) and float(default) in values
            else values[len(values) // 2]
            if len(values) > 2 and axis.get("range") is not None
            else values[0]
        )
        controls.append({
            "id": f"sel-axis-{len(controls)}",
            "label": name + suffix,
            "options": [
                {
                    "value": _option_value(v),
                    "label": (
                        f"{v:g} {unit}".strip()
                    ),
                }
                for v in values
            ],
            "default": _option_value(default_value),
        })
        covered.add(_normalised_name(name))
    spec = template_data.get("observation_spec") or {}
    columns = [
        c for c in (spec.get("columns") or [])
        if isinstance(c, dict)
    ]
    rows = [
        r for r in (spec.get("rows") or [])
        if isinstance(r, dict)
    ]
    for column in columns:
        key = column.get("key")
        label = str(column.get("label", key or "")).strip()
        if not key or not label:
            continue
        if _normalised_name(label) in covered or (
            _normalised_name(key) in covered
        ):
            continue
        values = []
        for row in rows:
            if _is_number(row.get(key)) and float(
                row[key]
            ) not in values:
                values.append(float(row[key]))
        if not values:
            continue
        unit = str(column.get("unit", "") or "").strip()
        controls.append({
            "id": f"sel-axis-{len(controls)}",
            "label": (
                f"{label} (recovered values — "
                "teacher to confirm)"
            ),
            "options": [
                {
                    "value": _option_value(v),
                    "label": f"{v:g} {unit}".strip(),
                }
                for v in values
            ],
            "default": _option_value(values[0]),
        })
        covered.add(_normalised_name(label))
    return controls


def _generated_inspector_spec(template_data: dict) -> dict:
    """The generated inspector: numeric axis settings when
    the generated data states them, and always the live
    machine-only plan -- step repeat count and carriage
    speed within the safety cap, with a cycle estimate.
    When no numeric axis was recovered, a carriage-position
    control stands in, labelled machine-only. No control
    here computes a practical result, because none was
    recovered."""
    axis_controls = _generated_axis_controls(template_data)
    step_count = len([
        s for s in (template_data.get("steps") or [])
        if isinstance(s, dict)
    ]) or 1
    controls = list(axis_controls)
    if not axis_controls:
        controls.append({
            "id": "sel-carriage",
            "label": "Carriage position (machine-only)",
            "options": [
                {"value": str(v), "label": f"{v:+d} mm"}
                for v in (-200, -100, 0, 100, 200)
            ],
            "default": "0",
        })
    controls += [
        {
            "id": "sel-repeat",
            "label": "Step repeat count (machine-only)",
            "options": [
                {"value": str(v), "label": f"{v}×"}
                for v in (1, 2, 3, 5)
            ],
            "default": "1",
        },
        {
            "id": "sel-speed",
            "label": "Carriage speed (machine-only)",
            "options": [
                {
                    "value": str(v),
                    "label": f"{v} mm/s",
                }
                for v in (50, 100, 150, 200, 250)
            ],
            "default": "100",
        },
        {
            "id": "sel-step-count",
            "label": "Generated steps in one pass",
            "options": [
                {
                    "value": str(step_count),
                    "label": f"{step_count} steps",
                }
            ],
            "default": str(step_count),
        },
    ]
    return {
        "key": "generated",
        "title": "INSPECTOR — GENERATED PRACTICAL "
        "(TEACHER TO CONFIRM)",
        "controls": controls,
    }


def inspector_spec_for_template(template_data) -> dict | None:
    """The inspector panel for one template: its key, title and
    controls (id, label, options with value + label, default).
    None for an unknown non-generated template. Density and
    optics controls come from the template's own rows; the
    generated panel comes from its variation axes / measured
    quantities when they state numbers, and always carries
    the machine-only repeat/speed plan."""
    key = practical_key_for_template(template_data)
    if key is None:
        return None
    if key == "density":
        return _density_inspector_spec(template_data)
    if key == "optics":
        return _optics_inspector_spec(template_data)
    if key == "generated":
        return _generated_inspector_spec(template_data)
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
    if key == "density":
        try:
            solid_rd = float(
                inputs.get("sel-solid-rd", _DENSITY_WORKED_SOLID_RD)
            )
            liquid_rd = float(
                inputs.get("sel-liquid-rd", _DENSITY_WORKED_LIQUID_RD)
            )
        except (TypeError, ValueError):
            return None
        if solid_rd <= 0 or liquid_rd < 0:
            return None
        # Wa is held at the worked S3 row; the upthrust in
        # water follows from the solid's relative density
        # (RD = Wa / Uw), and liquid L's upthrust is the
        # liquid's relative density times the water upthrust
        # for the same immersed volume.
        weight_air = _DENSITY_WORKED_WEIGHT_AIR_N
        upthrust_water = weight_air / solid_rd
        upthrust_liquid = liquid_rd * upthrust_water
        return {
            "key": "density",
            "solid_rd": solid_rd,
            "liquid_rd": liquid_rd,
            "weight_air_n": weight_air,
            "upthrust_water_n": upthrust_water,
            "weight_water_n": weight_air - upthrust_water,
            "upthrust_liquid_n": upthrust_liquid,
            "weight_liquid_n": weight_air - upthrust_liquid,
            "relative_density_solid": solid_rd,
            "relative_density_liquid": liquid_rd,
        }
    if key == "optics":
        try:
            i_deg = float(
                inputs.get("sel-incidence", _OPTICS_WORKED_I_DEG)
            )
            n = float(
                inputs.get("sel-refractive-index", _OPTICS_WORKED_N)
            )
        except (TypeError, ValueError):
            return None
        if not (0.0 <= i_deg <= 90.0) or n <= 0:
            return None
        sin_i = math.sin(math.radians(i_deg))
        sin_r = sin_i / n
        if sin_r > 1.0:
            return None
        return {
            "key": "optics",
            "i_deg": i_deg,
            "n": n,
            "sin_i": sin_i,
            "sin_r": sin_r,
            "r_deg": math.degrees(math.asin(sin_r)),
            "n_check": sin_i / sin_r if sin_r else n,
        }
    if key == "generated":
        try:
            repeat = int(float(inputs.get("sel-repeat", 1)))
            speed = float(inputs.get("sel-speed", 100))
            step_count = int(float(inputs.get("sel-step-count", 1)))
        except (TypeError, ValueError):
            return None
        if speed <= 0:
            return None
        # The speed is clamped to the controller cap, never
        # offered above it; repeat and step count are bounded
        # to the plan the panel can state.
        speed = min(speed, _GENERATED_SPEED_CAP_MM_S)
        repeat = max(1, min(repeat, 20))
        step_count = max(1, min(step_count, 100))
        carriage = None
        if inputs.get("sel-carriage") is not None:
            try:
                carriage = float(inputs["sel-carriage"])
            except (TypeError, ValueError):
                return None
        selected_axes = []
        axis_ids = sorted(
            (
                name for name in inputs
                if isinstance(name, str)
                and name.startswith("sel-axis-")
            ),
            key=lambda name: (
                int(name.rsplit("-", 1)[-1])
                if name.rsplit("-", 1)[-1].isdigit() else 999
            ),
        )
        for axis_id in axis_ids:
            try:
                value = float(inputs[axis_id])
            except (TypeError, ValueError):
                return None
            selected_axes.append({"id": axis_id, "value": value})
        return {
            "key": "generated",
            "repeat_count": repeat,
            "speed_mm_s": speed,
            "speed_cap_mm_s": _GENERATED_SPEED_CAP_MM_S,
            "step_count": step_count,
            "carriage_position_mm": carriage,
            "cycle_estimate_s": (
                repeat * step_count
                * _GENERATED_STEP_TRAVEL_MM / speed
            ),
            "selected_axes": selected_axes,
            "axis_count": len(selected_axes),
            "machine_only": True,
            "practical_result": None,
            "result_status": "not_stated_teacher_to_confirm",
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
    pendulum: ['sel-length'],
    density: ['sel-solid-rd', 'sel-liquid-rd'],
    optics: ['sel-incidence', 'sel-refractive-index'],
    generated: ['sel-carriage', 'sel-repeat', 'sel-speed',
                'sel-step-count']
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
    if (key === 'density') {
      var solidRd = num(inputs['sel-solid-rd'], 7.8);
      var liquidRd = num(inputs['sel-liquid-rd'], 0.8);
      if (!(solidRd > 0) || liquidRd < 0) { return null; }
      var weightAir = 3.90;
      var upthrustWater = weightAir / solidRd;
      var upthrustLiquid = liquidRd * upthrustWater;
      return { key: 'density', solid_rd: solidRd,
               liquid_rd: liquidRd, weight_air_n: weightAir,
               upthrust_water_n: upthrustWater,
               weight_water_n: weightAir - upthrustWater,
               upthrust_liquid_n: upthrustLiquid,
               weight_liquid_n: weightAir - upthrustLiquid,
               relative_density_solid: solidRd,
               relative_density_liquid: liquidRd };
    }
    if (key === 'optics') {
      var iDeg = num(inputs['sel-incidence'], 60);
      var n = num(inputs['sel-refractive-index'], 1.50);
      if (!(iDeg >= 0 && iDeg <= 90) || !(n > 0)) { return null; }
      var sinI = Math.sin(iDeg * Math.PI / 180);
      var sinR = sinI / n;
      if (sinR > 1) { return null; }
      return { key: 'optics', i_deg: iDeg, n: n, sin_i: sinI,
               sin_r: sinR,
               r_deg: Math.asin(sinR) * 180 / Math.PI,
               n_check: sinR ? sinI / sinR : n };
    }
    if (key === 'generated') {
      var repeat = Math.floor(num(inputs['sel-repeat'], 1));
      var speed = num(inputs['sel-speed'], 100);
      var stepCount = Math.floor(num(inputs['sel-step-count'], 1));
      if (!(speed > 0)) { return null; }
      speed = Math.min(speed, 250);
      repeat = Math.max(1, Math.min(repeat, 20));
      stepCount = Math.max(1, Math.min(stepCount, 100));
      var carriage = null;
      if (inputs['sel-carriage'] !== undefined
          && inputs['sel-carriage'] !== null) {
        carriage = parseFloat(inputs['sel-carriage']);
        if (!isFinite(carriage)) { return null; }
      }
      var axisIds = Object.keys(inputs).filter(function (id) {
        return id.indexOf('sel-axis-') === 0;
      }).sort(function (a, b) {
        var na = parseInt(a.split('-').pop(), 10);
        var nb = parseInt(b.split('-').pop(), 10);
        return (isFinite(na) ? na : 999) - (isFinite(nb) ? nb : 999);
      });
      var selectedAxes = [];
      for (var ai = 0; ai < axisIds.length; ai++) {
        var axisValue = parseFloat(inputs[axisIds[ai]]);
        if (!isFinite(axisValue)) { return null; }
        selectedAxes.push({ id: axisIds[ai], value: axisValue });
      }
      return { key: 'generated', repeat_count: repeat,
               speed_mm_s: speed, speed_cap_mm_s: 250,
               step_count: stepCount,
               carriage_position_mm: carriage,
               cycle_estimate_s: repeat * stepCount * 200 / speed,
               selected_axes: selectedAxes,
               axis_count: selectedAxes.length,
               machine_only: true, practical_result: null,
               result_status: 'not_stated_teacher_to_confirm' };
    }
    return null;
  }
  function controlIds(key, doc) {
    var ids = (CONTROLS[key] || []).slice();
    if (doc && doc.querySelectorAll) {
      var found = doc.querySelectorAll('select[id^="sel-"]');
      for (var i = 0; i < found.length; i++) {
        if (found[i].id && ids.indexOf(found[i].id) < 0) {
          ids.push(found[i].id);
        }
      }
    }
    return ids;
  }
  function readControls(key, doc) {
    var inputs = {};
    controlIds(key, doc).forEach(function (id) {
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
    } else if (key === 'density') {
      html = '<dt>Solid relative density</dt><dd>'
        + result.solid_rd.toFixed(2) + '</dd>'
        + '<dt>Liquid L relative density</dt><dd>'
        + result.liquid_rd.toFixed(2) + '</dd>'
        + '<dt>Weight in air Wa (worked S3 row, held)</dt><dd>'
        + result.weight_air_n.toFixed(2) + ' N</dd>'
        + '<dt>Upthrust in water U_w = Wa / RD solid</dt><dd>'
        + result.upthrust_water_n.toFixed(2) + ' N</dd>'
        + '<dt>Weight in water Ww</dt><dd>'
        + result.weight_water_n.toFixed(2) + ' N</dd>'
        + '<dt>Upthrust in liquid L U_L</dt><dd>'
        + result.upthrust_liquid_n.toFixed(2) + ' N</dd>'
        + '<dt>Weight in liquid L WL</dt><dd>'
        + result.weight_liquid_n.toFixed(2) + ' N</dd>';
      if (table) {
        table.innerHTML = '<h3>Expected weighings</h3>'
          + '<table><tr><th>Weighing</th>'
          + '<th class="num">Reading (N)</th></tr>'
          + '<tr><td>In air, Wa</td><td class="num">'
          + result.weight_air_n.toFixed(2) + '</td></tr>'
          + '<tr><td>In water, Ww</td><td class="num">'
          + result.weight_water_n.toFixed(2) + '</td></tr>'
          + '<tr><td>In liquid L, WL</td><td class="num">'
          + result.weight_liquid_n.toFixed(2) + '</td></tr></table>';
      }
    } else if (key === 'optics') {
      html = '<dt>Angle of incidence i</dt><dd>'
        + result.i_deg.toFixed(0) + ' deg</dd>'
        + '<dt>Refractive index n</dt><dd>'
        + result.n.toFixed(2) + '</dd>'
        + '<dt>sin i</dt><dd>' + result.sin_i.toFixed(3) + '</dd>'
        + '<dt>sin r = sin i / n</dt><dd>'
        + result.sin_r.toFixed(3) + '</dd>'
        + '<dt>Angle of refraction r</dt><dd>'
        + result.r_deg.toFixed(1) + ' deg</dd>'
        + '<dt>n check, sin i / sin r</dt><dd>'
        + result.n_check.toFixed(2) + '</dd>';
      if (table) {
        var orows = [20, 30, 40, 50, 60].map(function (iDeg) {
          var sinI = Math.sin(iDeg * Math.PI / 180);
          var sinR = sinI / result.n;
          var rDeg = Math.asin(sinR) * 180 / Math.PI;
          return '<tr><td>' + iDeg + ' deg</td><td class="num">'
            + sinI.toFixed(3) + '</td><td class="num">'
            + sinR.toFixed(3) + '</td><td class="num">'
            + rDeg.toFixed(1) + '</td></tr>';
        }).join('');
        table.innerHTML = '<h3>Expected refraction at n = '
          + result.n.toFixed(2) + '</h3>'
          + '<table><tr><th>i</th><th class="num">sin i</th>'
          + '<th class="num">sin r</th><th class="num">r (deg)</th>'
          + '</tr>' + orows + '</table>';
      }
    } else if (key === 'generated') {
      html = '<dt>Machine plan (machine-only)</dt><dd>'
        + result.step_count + ' generated steps, repeated '
        + result.repeat_count + 'x</dd>'
        + '<dt>Carriage speed</dt><dd>'
        + result.speed_mm_s.toFixed(0) + ' mm/s (cap '
        + result.speed_cap_mm_s.toFixed(0) + ' mm/s)</dd>'
        + (result.carriage_position_mm === null ? ''
          : '<dt>Carriage position (machine-only)</dt><dd>'
            + result.carriage_position_mm.toFixed(0) + ' mm</dd>')
        + '<dt>Cycle estimate (machine-only)</dt><dd>'
        + result.cycle_estimate_s.toFixed(1)
        + ' s at a nominal 200 mm of carriage travel per step</dd>'
        + '<dt>Practical result</dt><dd>Not stated — no worked '
        + 'result was recovered; a teacher must confirm the '
        + 'readings and the method. This panel plans the '
        + 'machine only.</dd>';
      if (table) {
        var grows = result.selected_axes.map(function (axis) {
          return '<tr><td>' + axis.id + '</td><td class="num">'
            + axis.value + '</td></tr>';
        }).join('');
        table.innerHTML = '<h3>Axis settings (teacher to '
          + 'confirm)</h3>'
          + (grows
            ? '<table><tr><th>Axis control</th>'
              + '<th class="num">Setting</th></tr>' + grows
              + '</table>'
            : '<p>No numeric variation axis was recovered; '
              + 'the machine-only controls above are the whole '
              + 'plan.</p>');
      }
    }
    out.innerHTML = html;
  }
  function wire(doc, key) {
    if (!doc || !CONTROLS[key]) { return; }
    var recompute = function () {
      render(key, compute(key, readControls(key, doc)), doc);
    };
    controlIds(key, doc).forEach(function (id) {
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
    one of the seven known practicals, or a generated
    practical, the spec also gains a ``demo`` key (see
    :func:`demo_spec_for_template`) -- the demo animation
    for the scene script, built from the template's worked
    data (or, for a generated practical, its generated
    steps and schematic props) and this spec's own geometry.
    It also decides whether the machine hangs a suspended
    load (see :func:`includes_suspended_load`): the pendulum
    keeps the suspension line, the suspended mass, the spool
    drum and the release gate; the other six practicals and
    every generated practical lose all four -- their own
    apparatus is the load at the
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
    # titration / electrolysis / density / optics / generated
    # machine carries neither.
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
    apparatus = _derived_apparatus_parts(
        _apparatus_parts(
            scene_props,
            {
                "working_point": [cx, 0.0, h - length],
                "bench": [cx, 0.0, 0.0],
            },
        )
    )
    if apparatus:
        spec["apparatus_parts"] = apparatus
    # The default ISO camera, on the side the robot teacher's
    # face points -- the scene script reads this instead of
    # the old fixed home, which looked at the back of the
    # robot's head. The target is the machine-plus-robot
    # centre, and the floor grid is centred on it, sized to
    # the whole machine's footprint, so the grid reaches the
    # robot's pads instead of stopping at the bench. This
    # runs AFTER the apparatus parts are added: the bounding
    # box they extend is the box the camera frames, so the
    # camera must be solved from the finished spec, not from
    # the gantry alone.
    spec["camera_home_mm"] = default_camera_home_mm(spec)
    spec["camera_target_mm"] = default_camera_target_mm(spec)
    bbox = scene_bbox_mm(spec)
    spec["grid_size_mm"] = (
        max(
            bbox["max_mm"][0] - bbox["min_mm"][0],
            bbox["max_mm"][1] - bbox["min_mm"][1],
        )
        * 1.3
    )
    spec["grid_centre_mm"] = [
        spec["camera_target_mm"][0],
        spec["camera_target_mm"][2],
    ]
    # The demo animation for this practical, when the template
    # is one of the known seven or a generated practical:
    # keyframe steps built from the template's own data and
    # this spec's real geometry. With no template, or an
    # unknown non-generated one, there is NO "demo"
    # key at all, so a demo-free design's spec is exactly what
    # it was before demos existed.
    demo = demo_spec_for_template(template_data, spec, params)
    if demo is not None:
        spec["demo"] = demo
    return spec
