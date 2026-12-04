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

import sys
from pathlib import Path

from .design import GantryParameters

__all__ = [
    "THREE_REVISION",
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


def scene_spec_from_params(params: GantryParameters) -> dict:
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
    """
    params.validate()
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
        # The spool drum's axis runs along Y (depth), as in
        # ``design.build_gantry``'s rotated cylinder and the
        # render model's cylinder: its size is therefore
        # (diameter, length, diameter).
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
        _part(
            "sensor_bracket", "Sensor bracket",
            (_SENSOR_SIZE_X_MM, s, _SENSOR_SIZE_Z_MM),
            (half_span - s - _SENSOR_INSET_MM, 0.0, h / 2.0),
        ),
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
    return {
        "parts": parts,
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
