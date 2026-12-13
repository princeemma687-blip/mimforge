"""Parametric bench-gantry platform library (plan Phase 3.1).

The platform is generic: a bench gantry is two uprights, a top beam, base
feet, a travelling carriage, a spool drum, a release gate and a sensor
bracket. Nothing here knows what the gantry will carry, what it
suspends, or what practical it serves -- those specifics live in
template data and in the caller-supplied parameters.

Geometry is built with build123d (Apache-2.0, see docs/SBOM.md) and
exported as STEP/STL. All dimensions are millimetres. Coordinate system:
X = span (left-right across the bench), Y = depth (front-back),
Z = up from the bench surface.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

PLATFORM_ID = "bench_gantry"

#: The platform tool-speed limit, in mm/s. It is a safety
#: limit of the machine and is never raised by a design, a
#: fit, or a configuration: a task whose true execution
#: needs more than this speed is stated plainly as beyond
#: true-speed execution, with a fitted demonstration mode
#: offered for teacher approval instead.
SPEED_CAP_MM_S = 250.0


@dataclass(frozen=True)
class GantryParameters:
    """All dimensions of one gantry configuration."""

    span_mm: float = 600.0  # outer-face to outer-face distance, uprights
    height_mm: float = 1100.0  # bench surface to top of uprights
    # (must clear the longest suspension length + the beam section)
    section_mm: float = 40.0  # square section of uprights and top beam
    base_depth_mm: float = 300.0  # foot length along Y
    foot_height_mm: float = 20.0
    carriage_width_mm: float = 120.0
    carriage_height_mm: float = 60.0
    spool_radius_mm: float = 25.0
    spool_length_mm: float = 60.0
    carriage_x_mm: float = 0.0  # carriage position along the beam
    # Range of suspension lengths this configuration serves, in mm.
    suspension_range_mm: tuple[float, float] = (500.0, 1000.0)

    def validate(self) -> None:
        """Reject nonsense before any CAD is built."""
        if self.span_mm <= 2 * self.section_mm:
            raise ValueError("span must exceed twice the section size")
        if self.height_mm <= 0 or self.section_mm <= 0:
            raise ValueError("height and section must be positive")
        for name in (
            "foot_height_mm",
            "carriage_width_mm",
            "carriage_height_mm",
            "spool_radius_mm",
            "spool_length_mm",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if self.base_depth_mm <= self.section_mm:
            raise ValueError("base depth must exceed the section size")
        if abs(self.carriage_x_mm) + self.carriage_width_mm / 2 > (
            self.span_mm / 2 - self.section_mm
        ):
            raise ValueError("carriage does not fit between the uprights")
        low, high = self.suspension_range_mm
        if not (0 < low < high <= self.height_mm):
            raise ValueError(
                "suspension range must sit inside (0, height]"
            )


@dataclass
class GantryPart:
    """One solid in the generated model, for BOM tracing."""

    part_id: str
    name: str
    material_note: str = ""


@dataclass
class GantryDesign:
    """A built gantry: its solid, its parts, and its parameters."""

    parameters: GantryParameters
    solid: object  # build123d Part/Compound; typed loosely to avoid
    # importing the heavy CAD kernel at module import time for callers
    # that only need the parameter types.
    parts: list[GantryPart] = field(default_factory=list)
    # The beam and upright sub-solids, kept unfused so measurements
    # can be read back from the geometry itself, not the parameters.
    beam_solid: object = None
    uprights_solid: object = None

    @property
    def part_ids(self) -> list[str]:
        return [p.part_id for p in self.parts]


#: End effectors whose fitted hardware replaces the spool
#: drum and release gate instead of adding to it: a servo gate
#: works a burette tap, a clamp holds a rod or a balance, and
#: a mass hanger carries the load itself, so none of those
#: machines suspends a load from a spool. ``none_fitted`` is
#: the manifest's plain statement that no effector is fitted
#: (see :mod:`mimforge.manifest`); it must not resurrect the
#: spool set when a caller passes it back in. Every other end
#: effector (including ``None`` -- no effector stated, and a
#: gripper, which can hold a bob while a spool sets its
#: length) keeps the spool drum and release gate, exactly as
#: before -- unless the caller states
#: ``include_suspended_load=False``, which always wins: a
#: mass-hanger or gripper machine with no suspended load
#: never regains a spool through its effector's name.
_NO_SPOOL_END_EFFECTORS: frozenset[str] = frozenset(
    {"servo_gate", "clamp", "mass_hanger", "none_fitted"}
)


def _normalise_effector(end_effector: object) -> str:
    """An end-effector name as a catalogue key: lower-cased,
    with spaces and hyphens as underscores, so "mass hanger",
    "mass-hanger" and "mass_hanger" are one effector."""
    if not isinstance(end_effector, str):
        return ""
    return "_".join(end_effector.strip().lower().replace("-", " ").split())


def uses_spool_drum(end_effector: str | None) -> bool:
    """Whether a machine with this end effector carries the
    spool drum and release gate. ``None`` (or anything that is
    not a servo gate, a clamp, a mass hanger or the manifest's
    "none fitted") keeps them; those replace them."""
    if not isinstance(end_effector, str):
        return True
    return _normalise_effector(end_effector) not in _NO_SPOOL_END_EFFECTORS


# ------------------------------------------------- template classification
#
# Which practical a template data dict describes, for the
# machinery that must not invent hardware for it (assembly,
# wiring, manifest, BOM). The density and optics library
# templates hang no suspended load -- the density solid hangs
# from a spring balance the carriage lowers, and the optics
# pins sit on paper -- and a generated practical (built from
# a video, ``generated_practical`` metadata) hangs none
# either, unless its design hint explicitly states the spool
# hardware. A caller's generic ``include_suspended_load``
# flag, derived for the older library practicals, must not
# put a pendulum spool on those benches.


def is_generated_template(template_data: object) -> bool:
    """Whether this template data is a generated practical:
    it carries the ``generated_practical`` metadata block, or
    its template / practical id carries the generated prefix.
    A generated practical's apparatus is arbitrary -- seen in
    a video, teacher to confirm -- so machinery that prices
    or fits apparatus treats it differently from a library
    template, whose apparatus list is known and strict."""
    if not isinstance(template_data, dict):
        return False
    if isinstance(template_data.get("generated_practical"), dict):
        return True
    practical = template_data.get("practical")
    ids = [template_data.get("template_id")]
    if isinstance(practical, dict):
        ids.append(practical.get("id"))
    return any(
        isinstance(value, str) and value.strip().lower().startswith("generated-")
        for value in ids
    )


def template_practical_key(template_data: object) -> str | None:
    """The library practical key for density / optics template
    data, ``"generated"`` for a generated practical, else
    ``None``. Generated wins over the title words: a generated
    density-like practical is still generated, with arbitrary
    apparatus and a catalogue end effector from its hint, not
    the library density machine."""
    if not isinstance(template_data, dict):
        return None
    if is_generated_template(template_data):
        return "generated"
    practical = template_data.get("practical")
    ids = [str(template_data.get("template_id") or "")]
    if isinstance(practical, dict):
        ids.append(str(practical.get("id") or ""))
    joined = " ".join(ids).lower()
    if "density" in joined:
        return "density"
    if "optics" in joined or "glass-block" in joined or "glass_block" in joined:
        return "optics"
    return None


def explicit_suspended_load(template_data: object) -> bool:
    """Whether the template's own design hint explicitly
    states suspended-load hardware: the spool drum or release
    gate among its catalogue modules, or an explicit
    suspended-load flag. Step wording alone (release,
    oscillate) is not hardware and does not count."""
    if not isinstance(template_data, dict):
        return False
    hint = template_data.get("machine_design_hint")
    if not isinstance(hint, dict):
        return False
    if hint.get("suspended_load") is True:
        return True
    if hint.get("include_suspended_load") is True:
        return True
    modules = hint.get("modules")
    if isinstance(modules, (list, tuple)):
        names = {_normalise_effector(module) for module in modules}
        return bool(names & {"spool_drum", "release_gate"})
    return False


#: The catalogue end effectors the platform may carry -- the
#: same set :data:`mimforge.muse_stations.END_EFFECTORS`
#: offers the design station, stated here so the manifest
#: and wiring can validate a generated practical's hint
#: without importing the station clients. Keep the two in
#: step: an effector outside this set is not platform
#: hardware and is never claimed as fitted.
END_EFFECTOR_CATALOGUE: frozenset[str] = frozenset({
    "two_prong_gripper",
    "electromagnet",
    "servo_gate",
    "mass_hanger",
    "clamp",
})


def catalogue_end_effector(value: object) -> str | None:
    """``value`` as a catalogue end-effector key, or ``None``
    when it names no catalogue hardware ("mass hanger" and
    "mass_hanger" both resolve; "laser gripper" does not)."""
    key = _normalise_effector(value)
    return key if key in END_EFFECTOR_CATALOGUE else None


def template_has_no_suspended_load(template_data: object) -> bool:
    """Whether this template's machine must carry no spool
    drum / release gate: density, optics and generated
    practicals, unless the hint explicitly states the spool
    hardware (see :func:`explicit_suspended_load`)."""
    if template_practical_key(template_data) not in (
        "density", "optics", "generated",
    ):
        return False
    return not explicit_suspended_load(template_data)


def build_gantry(
    params: GantryParameters, end_effector: str | None = None,
    *, include_suspended_load: bool = True,
) -> GantryDesign:
    """Build the gantry solid from parameters. Units: mm.

    ``end_effector`` is the fitted hardware's own (a design
    payload's, when the design came from the catalogue): a
    servo gate or a clamp replaces the spool drum and release
    gate, so those two parts -- solid and part list alike --
    are left out and nothing downstream that derives from the
    parts (BOM, wiring, build steps) can fit them. With no
    end effector stated the gantry is exactly what it was
    before, so existing callers are unaffected.

    ``include_suspended_load`` is False for a machine whose
    practical hangs no suspended load: the spool drum and
    release gate are the pendulum release mechanism, and a
    Hooke / moments / titration / electrolysis / density /
    optics / generated machine has no business carrying them
    -- the practical's own apparatus is the load at the
    working point. False always wins over the end effector's
    name: a mass hanger or a two-prong gripper fitted to a
    no-suspended-load machine does not reintroduce the spool.
    True (the default) keeps the pendulum machine exactly as
    before, so existing callers are unaffected."""
    from build123d import Box, Cylinder, Pos, Rot

    params.validate()
    s = params.section_mm
    half_span = params.span_mm / 2.0
    upright_x = half_span - s / 2.0
    h = params.height_mm

    uprights = (
        Pos(-upright_x, 0, h / 2) * Box(s, s, h)
        + Pos(upright_x, 0, h / 2) * Box(s, s, h)
    )
    beam = Pos(0, 0, h + s / 2) * Box(params.span_mm, s, s)
    feet = (
        Pos(-upright_x, 0, params.foot_height_mm / 2)
        * Box(s, params.base_depth_mm, params.foot_height_mm)
        + Pos(upright_x, 0, params.foot_height_mm / 2)
        * Box(s, params.base_depth_mm, params.foot_height_mm)
    )
    carriage = Pos(params.carriage_x_mm, 0, h - params.carriage_height_mm / 2) * Box(
        params.carriage_width_mm, s, params.carriage_height_mm
    )
    spool_z = h - params.carriage_height_mm - params.spool_radius_mm
    sensor = Pos(half_span - s - 5, 0, h / 2) * Box(10, s, 80)

    solid = uprights + beam + feet + carriage + sensor
    parts = [
        GantryPart("upright_left", "Upright, left"),
        GantryPart("upright_right", "Upright, right"),
        GantryPart("top_beam", "Top beam"),
        GantryPart("foot_left", "Base foot, left"),
        GantryPart("foot_right", "Base foot, right"),
        GantryPart("carriage", "Travelling carriage"),
        GantryPart("sensor_bracket", "Sensor bracket"),
    ]
    if uses_spool_drum(end_effector) and include_suspended_load:
        spool = Pos(params.carriage_x_mm, 0, spool_z) * Rot(90, 0, 0) * Cylinder(
            params.spool_radius_mm, params.spool_length_mm
        )
        gate = Pos(params.carriage_x_mm, 0, spool_z - params.spool_radius_mm - 10) * Box(
            30, 20, 20
        )
        solid = solid + spool + gate
        parts[6:6] = [
            GantryPart("spool_drum", "Spool drum"),
            GantryPart("release_gate", "Release gate"),
        ]
    return GantryDesign(
        parameters=params,
        solid=solid,
        parts=parts,
        beam_solid=beam,
        uprights_solid=uprights,
    )


# ------------------------------------------------------- assembly table


@dataclass(frozen=True)
class AssemblyEntry:
    """One row of the platform assembly table (plan, Stage 3).

    The assembly sequence is platform data, like the geometry:
    it says, for one designed part, when it is fitted (``order``),
    how it travels into place (``approach`` -- a key the views
    animate: ``lower`` from above, ``slide`` along the beam,
    ``side`` in from its own side, ``rise`` from below), what must
    already be in place before it can be fitted (``requires`` --
    the sequence is buildable by construction, and the assembly
    engine proves it), and what fastens it (``fastener_bom_ids``
    are lines of the parts database, ``fastener_count`` is how
    many pieces of the fasteners kit this step uses). ``action``
    is the step's instruction wording -- teacher-editable text,
    like every step the app generates.
    """

    part_id: str
    order: int
    approach: str
    action: str
    requires: tuple[str, ...] = ()
    fastener_bom_ids: tuple[str, ...] = ()
    fastener_count: int = 0


#: Approach keys the assembly views know how to animate, with the
#: plain-words form the step card and the narration use.
APPROACH_TEXT: dict[str, str] = {
    "lower": "lowered from above",
    "slide": "slid along the beam",
    "side": "offered in from the side",
    "rise": "lifted in from below",
}

#: The bench-gantry assembly sequence: feet first (the machine
#: stands on them), uprights onto the feet, the beam across the
#: uprights, then everything the beam carries, in the order a
#: builder actually works. Nine rows for the nine designed parts;
#: a second platform brings its own table.
ASSEMBLY_TABLE: tuple[AssemblyEntry, ...] = (
    AssemblyEntry(
        "foot_left", 1, "lower",
        "Set the left base foot flat on the bench, centred under "
        "where the left upright will stand",
    ),
    AssemblyEntry(
        "foot_right", 2, "lower",
        "Set the right base foot flat on the bench, one span from "
        "the left foot",
    ),
    AssemblyEntry(
        "upright_left", 3, "lower",
        "Stand the left upright on its foot and bolt it through",
        requires=("foot_left",),
        fastener_bom_ids=("fasteners",), fastener_count=4,
    ),
    AssemblyEntry(
        "upright_right", 4, "lower",
        "Stand the right upright on its foot and bolt it through",
        requires=("foot_right",),
        fastener_bom_ids=("fasteners",), fastener_count=4,
    ),
    AssemblyEntry(
        "top_beam", 5, "lower",
        "Lift the top beam across both uprights and bolt it down "
        "at both ends",
        requires=("upright_left", "upright_right"),
        fastener_bom_ids=("fasteners",), fastener_count=4,
    ),
    AssemblyEntry(
        "carriage", 6, "slide",
        "Slide the travelling carriage onto the top beam from "
        "the left-hand end",
        requires=("top_beam",),
        fastener_bom_ids=("fasteners",), fastener_count=2,
    ),
    AssemblyEntry(
        "spool_drum", 7, "lower",
        "Drop the spool drum into the carriage cradle and fit "
        "its retaining pin",
        requires=("carriage",),
        fastener_bom_ids=("fasteners",), fastener_count=1,
    ),
    AssemblyEntry(
        "release_gate", 8, "rise",
        "Fit the release gate under the spool and connect its "
        "actuator lead",
        requires=("spool_drum",),
        fastener_bom_ids=("fasteners",), fastener_count=2,
    ),
    AssemblyEntry(
        "sensor_bracket", 9, "side",
        "Clip the sensor bracket onto the right upright at "
        "mid-height and plug in its lead",
        requires=("upright_right",),
        fastener_bom_ids=("fasteners",), fastener_count=2,
    ),
)


def assembly_entry(part_id: str) -> AssemblyEntry:
    """The assembly-table row for one designed part."""
    for entry in ASSEMBLY_TABLE:
        if entry.part_id == part_id:
            return entry
    raise KeyError(f"no assembly entry for part {part_id!r}")


@dataclass
class GantryMeasurements:
    """Key dimensions read back from the built solid (test T3.1)."""

    overall_span_mm: float
    overall_height_mm: float
    overall_depth_mm: float
    beam_length_mm: float
    upright_height_mm: float
    suspension_range_mm: tuple[float, float]


def measure_gantry(design: GantryDesign) -> GantryMeasurements:
    """Measure the built solid: overall dimensions from the fused
    solid's bounding box, beam length and upright height from the
    kept beam / upright sub-solids' own bounding boxes -- read
    back from the geometry, never echoed from the parameters (a
    design assembled by hand without sub-solids falls back to the
    overall extents for the beam and the parameter for the
    uprights, the only honest options left there)."""
    box = design.solid.bounding_box()
    size = box.size
    beam_length = (
        float(design.beam_solid.bounding_box().size.X)
        if design.beam_solid is not None
        else float(size.X)
    )
    upright_height = (
        float(design.uprights_solid.bounding_box().size.Z)
        if design.uprights_solid is not None
        else design.parameters.height_mm
    )
    return GantryMeasurements(
        overall_span_mm=float(size.X),
        overall_height_mm=float(size.Z),
        overall_depth_mm=float(size.Y),
        beam_length_mm=beam_length,
        upright_height_mm=upright_height,
        suspension_range_mm=design.parameters.suspension_range_mm,
    )


def export_cad(design: GantryDesign, path: str | Path) -> Path:
    """Export the solid as STEP (``.step``/``.stp``) or STL (``.stl``)."""
    from build123d import export_step, export_stl

    out = Path(path)
    suffix = out.suffix.lower()
    if suffix in (".step", ".stp"):
        export_step(design.solid, str(out))
    elif suffix == ".stl":
        export_stl(design.solid, str(out))
    else:
        raise ValueError(f"unsupported CAD export suffix: {suffix!r}")
    return out


def read_step_dimensions(path: str | Path) -> GantryMeasurements:
    """Re-import an exported STEP file and measure it (proves it opens)."""
    from build123d import import_step

    solid = import_step(str(path))
    box = solid.bounding_box()
    size = box.size
    return GantryMeasurements(
        overall_span_mm=float(size.X),
        overall_height_mm=float(size.Z),
        overall_depth_mm=float(size.Y),
        beam_length_mm=float(size.X),
        upright_height_mm=0.0,  # not recoverable from a bare STEP file
        suspension_range_mm=(0.0, 0.0),
    )


# --------------------------------------------- design configurations
#
# A generated practical's machine is a CONFIGURATION of the
# platform, shaped to the task the video shows -- not always
# a bench gantry. The catalogue below is the whole set: the
# design station may name one of these ids, and an id outside
# the catalogue is dropped in favour of the deterministic
# selection from the task evidence. Each configuration states
# the motions it supports; the capability manifest for a task
# lists every motion the task requires and whether the chosen
# configuration supports it. A required motion no
# configuration supports at true speed (a projectile launch
# above the 250 mm/s platform speed limit) is stated plainly
# as a physical limitation, with a fitted demonstration mode
# offered for teacher approval -- the limit itself never
# moves.

#: Motion keys a task may require, with their plain-words
#: form for the manifest and the blueprint.
MOTION_LABELS: dict[str, str] = {
    "traverse_x": "move side to side across the work area",
    "traverse_y": "move front to back across the work area",
    "lift_z": "raise and lower the tool or load",
    "rotate": "rotate the tool or load",
    "grip": "grip and hold an object",
    "release": "release an object or load",
    "pour": "pour or dispense a liquid",
    "stir": "stir or mix",
    "press": "press down with controlled force",
    "cut": "cut or slice",
    "measure": "take or present a measurement",
    "hold_steady": "hold position steady during observation",
    "travel_floor": "travel across the floor to the work",
    "work_at_floor": "work at floor level",
    "reach_overhead": "work overhead, above bench height",
    "launch_projectile": "launch a projectile",
}

#: The configuration catalogue. ``motions`` is the set of
#: motion keys the configuration supports; ``workspace`` is
#: where the work happens, in plain words.
DESIGN_CONFIGURATIONS: dict[str, dict] = {
    "bench_gantry": {
        "name": "Bench gantry",
        "description": (
            "Two uprights and a top beam over a bench, with a "
            "travelling carriage working on the bench "
            "apparatus below it."
        ),
        "workspace": "bench",
        "motions": frozenset({
            "traverse_x", "traverse_y", "lift_z", "rotate",
            "grip", "release", "pour", "stir", "press", "cut",
            "measure", "hold_steady",
        }),
    },
    "mobile_base": {
        "name": "Mobile base",
        "description": (
            "A wheeled base that travels across the floor to "
            "the work, carrying a mast and arm that grip, "
            "lift and place at floor and low-shelf height."
        ),
        "workspace": "floor, travelling",
        "motions": frozenset({
            "traverse_x", "traverse_y", "lift_z", "rotate",
            "grip", "release", "press", "measure",
            "hold_steady", "travel_floor", "work_at_floor",
        }),
    },
    "overhead_frame": {
        "name": "Overhead frame",
        "description": (
            "A tall frame whose carriage works overhead, "
            "reaching ceiling fittings and high work from "
            "below with the operator clear of the drop zone."
        ),
        "workspace": "overhead",
        "motions": frozenset({
            "traverse_x", "traverse_y", "lift_z", "rotate",
            "grip", "release", "press", "measure",
            "hold_steady", "reach_overhead",
        }),
    },
    "floor_station": {
        "name": "Floor station",
        "description": (
            "A low, fixed station at floor level: a wide "
            "stable base and short mast working on floor-level "
            "and body-scale tasks where a bench is the wrong "
            "height."
        ),
        "workspace": "floor level",
        "motions": frozenset({
            "traverse_x", "traverse_y", "lift_z", "rotate",
            "grip", "release", "pour", "stir", "press", "cut",
            "measure", "hold_steady", "work_at_floor",
        }),
    },
    "projectile_enclosure": {
        "name": "Projectile enclosure",
        "description": (
            "A launch frame inside a closed safety enclosure: "
            "the projectile is loaded, launched and caught "
            "inside the enclosure, and nothing leaves it "
            "during a run."
        ),
        "workspace": "enclosed launch bay",
        "motions": frozenset({
            "traverse_x", "traverse_y", "lift_z", "rotate",
            "grip", "release", "measure", "hold_steady",
            "launch_projectile",
        }),
    },
}

#: Keyword evidence for each required motion: (motion,
#: pattern). Matched on the task's own wording (title, steps,
#: apparatus, narration). A motion is required only when the
#: wording states it -- never assumed from the task family.
_MOTION_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("launch_projectile",
     r"\b(?:projectile|catapult|launch(?:es|ed|ing)?|"
     r"throw(?:s|n|ing)?|thrown|shoot(?:s|ing)?|shot|"
     r"free\s+throw|basketball|ball\s+flight|trajectory)\b"),
    ("reach_overhead",
     r"\b(?:ceiling|overhead|above\s+(?:the\s+)?head|roof|"
     r"light\s+fitting|high\s+shelf|top\s+shelf|"
     r"hang(?:s|ing)?\s+from\s+above)\b"),
    ("travel_floor",
     r"\b(?:warehouse|aisle|pallet|forklift|across\s+the\s+"
     r"floor|around\s+the\s+room|deliver(?:s|y|ing)?\s+to|"
     r"carton|trolley|wheel(?:s|ed|ing)?\s+(?:the|a|to))\b"),
    ("work_at_floor",
     r"\b(?:floor|ground|body|patient|exercise|"
     r"stretch(?:es|ing)?|cartwheel|push[\s\-]?up|"
     r"squat(?:s|ting)?|kneel(?:s|ing)?|lying|seated|"
     r"footwork|shoe|mat|carpet|tile|mop|broom|"
     r"sweep(?:s|ing)?)\b"),
    ("pour",
     r"\b(?:pour(?:s|ed|ing)?|pipette|burette|dispens\w*|"
     r"decant\w*|fill(?:s|ed|ing)?\s+(?:the|a))\b"),
    ("stir",
     r"\b(?:stir(?:s|red|ring)?|mix(?:es|ed|ing)?|"
     r"whisk(?:s|ed|ing)?|blend(?:s|ed|ing)?)\b"),
    ("cut",
     r"\b(?:cut(?:s|ting)?|slice(?:s|d)?|slicing|"
     r"chop(?:s|ped|ping)?|trim(?:s|med|ming)?|"
     r"scissors|knife|blade)\b"),
    ("press",
     r"\b(?:press(?:es|ed|ing)?|compress\w*|squeeze\w*|"
     r"push(?:es|ed|ing)?\s+down|stamp(?:s|ed|ing)?)\b"),
    ("rotate",
     r"\b(?:rotat\w*|spin(?:s|ning)?|turn(?:s|ed|ing)?\s+"
     r"(?:the|it|round|around)|twist\w*|screw(?:s|ed|ing)?)\b"),
    ("release",
     r"\b(?:release(?:s|d)?|releasing|let\s+go|"
     r"drop(?:s|ped|ping)?|discharge\w*)\b"),
    ("measure",
     r"\b(?:measure(?:s|d|ment)?|measuring|read(?:s|ing)?\s+"
     r"(?:the|a|off)|record(?:s|ed|ing)?|weigh(?:s|ed|ing)?|"
     r"meter|gauge|scale|thermometer|stopwatch|ruler|"
     r"protractor|clinometer)\b"),
    ("grip",
     r"\b(?:grip(?:s|ped|ping)?|grasp\w*|hold(?:s|ing)?|"
     r"pick(?:s|ed|ing)?\s+up|lift(?:s|ed|ing)?|"
     r"carry|carries|carrying|place(?:s|d)?|placing|"
     r"move(?:s|d)?|moving)\b"),
    ("lift_z",
     r"\b(?:lift(?:s|ed|ing)?|raise(?:s|d)?|raising|"
     r"lower(?:s|ed|ing)?|hang(?:s|ing)?|suspend\w*)\b"),
    ("hold_steady",
     r"\b(?:observe(?:s|d)?|observing|watch(?:es|ed|ing)?|"
     r"steady|hold\s+still|keep\s+still)\b"),
)

#: Motions every task needs the platform to perform at all:
#: reaching the work and presenting the outcome. They are
#: required by construction, and every catalogue
#: configuration supports them.
_BASE_MOTIONS = ("traverse_x", "traverse_y")


def catalogue_configuration(value: object) -> str | None:
    """``value`` as a catalogue configuration id, or None
    when it names no catalogue configuration ("mobile base"
    and "mobile_base" both resolve; "flying gantry" does
    not)."""
    if not isinstance(value, str):
        return None
    key = "_".join(
        value.strip().lower().replace("-", " ").split()
    )
    return key if key in DESIGN_CONFIGURATIONS else None


def catalogue_motion(value: object) -> str | None:
    """``value`` as a catalogue motion key, or None."""
    if not isinstance(value, str):
        return None
    key = "_".join(
        value.strip().lower().replace("-", " ").split()
    )
    return key if key in MOTION_LABELS else None


def required_motions_for_text(text: object) -> list:
    """The motions a task's own wording requires, in
    catalogue order: the base motions plus every motion the
    wording states. Deterministic keyword evidence only --
    a motion the wording never states is not required."""
    haystack = str(text or "").lower()
    required = set(_BASE_MOTIONS)
    for motion, pattern in _MOTION_KEYWORDS:
        if re.search(pattern, haystack):
            required.add(motion)
    return [motion for motion in MOTION_LABELS if motion in required]


def select_design_configuration(
    text: object, required_motions=None
) -> str:
    """The deterministic configuration for a task, from its
    required motions: a projectile task gets the enclosure,
    overhead work the overhead frame, floor-travelling work
    the mobile base, floor-level and body work the floor
    station, and everything else the bench gantry."""
    motions = (
        list(required_motions)
        if required_motions is not None
        else required_motions_for_text(text)
    )
    motion_set = set(motions)
    if "launch_projectile" in motion_set:
        return "projectile_enclosure"
    if "reach_overhead" in motion_set:
        return "overhead_frame"
    if "travel_floor" in motion_set:
        return "mobile_base"
    if "work_at_floor" in motion_set:
        return "floor_station"
    return "bench_gantry"


def capability_manifest(
    configuration: str, required_motions
) -> list:
    """The capability manifest for a task on a configuration:
    one entry per required motion, stating whether the
    configuration supports it. The manifest lists the motions
    the TASK requires -- a required motion is never silently
    dropped because the platform lacks it; it is listed as
    not supported, with the reason in plain words."""
    config = DESIGN_CONFIGURATIONS.get(configuration) or {}
    supported_motions = config.get("motions") or frozenset()
    name = config.get("name") or configuration
    manifest: list = []
    for motion in required_motions or ():
        if motion not in MOTION_LABELS:
            continue
        supported = motion in supported_motions
        entry = {
            "motion": motion,
            "label": MOTION_LABELS[motion],
            "required": True,
            "supported": supported,
        }
        if motion == "launch_projectile" and supported:
            entry["note"] = (
                "Supported inside the enclosure at or below "
                f"the {SPEED_CAP_MM_S:g} mm/s platform speed "
                "limit; true-speed launch is beyond the "
                "limit (see physical limitations)."
            )
        elif not supported:
            entry["note"] = (
                f"The {name} does not support this motion; "
                "the task step that needs it cannot be run "
                "as shown and needs a teacher-approved "
                "alternative."
            )
        manifest.append(entry)
    return manifest


def physical_limitations_for(
    configuration: str, required_motions
) -> list:
    """Plain statements of what the chosen configuration
    physically cannot do for this task: required motions it
    does not support, and -- for a projectile task -- the
    250 mm/s platform speed limit, which prevents true-speed
    execution of any real launch. The limit is stated, never
    raised."""
    limitations: list = []
    config = DESIGN_CONFIGURATIONS.get(configuration) or {}
    supported_motions = config.get("motions") or frozenset()
    name = config.get("name") or configuration
    for motion in required_motions or ():
        if motion not in MOTION_LABELS:
            continue
        if motion not in supported_motions:
            limitations.append(
                f"The {name} cannot {MOTION_LABELS[motion]}: "
                "this required motion is not supported by "
                "the chosen configuration."
            )
    if "launch_projectile" in set(required_motions or ()):
        limitations.append(
            f"The platform speed limit is {SPEED_CAP_MM_S:g} "
            "mm/s. A true projectile launch needs release "
            "speeds far above that limit, so this machine "
            "cannot reproduce the launch at true speed. The "
            "speed limit is a safety limit and is not "
            "raised."
        )
    return limitations


def fitted_alternatives_for(
    configuration: str, required_motions
) -> list:
    """Fitted alternatives offered for teacher approval where
    the configuration cannot do the task as shown. Every
    alternative is labelled fitted: it enters the practical
    only with the teacher's permission and is never
    presented as recovered from the video."""
    alternatives: list = []
    config = DESIGN_CONFIGURATIONS.get(configuration) or {}
    supported_motions = config.get("motions") or frozenset()
    for motion in required_motions or ():
        if motion not in MOTION_LABELS:
            continue
        if motion not in supported_motions:
            alternatives.append(
                "Fitted alternative (teacher approval "
                f"required): demonstrate the step that must "
                f"{MOTION_LABELS[motion]} by hand, or "
                "re-stage it inside this configuration's "
                "workspace, labelled fitted -- not recovered "
                "from the video."
            )
    if "launch_projectile" in set(required_motions or ()):
        alternatives.append(
            "Fitted demonstration mode (teacher approval "
            "required): launch the projectile inside the "
            f"enclosure at or below {SPEED_CAP_MM_S:g} mm/s "
            "to show the trajectory shape at reduced, "
            "scaled speed. This is a fitted demonstration, "
            "not true-speed execution, and is not recovered "
            "from the video."
        )
    return alternatives


def design_configuration_record(
    text: object,
    *,
    design_configuration: object = None,
    design_required_motions=None,
) -> dict:
    """The full design-configuration record for a task:
    configuration id, required motions, capability
    manifest, physical limitations and fitted alternatives.

    ``design_configuration`` is the design station's named
    configuration: it is used only when it is in the
    catalogue AND it supports the task's required motions at
    least as well as the deterministic selection -- a station
    reply naming a bench gantry for a projectile task does
    not force the gantry onto it. An unknown configuration
    is dropped to the deterministic selection.
    ``design_required_motions`` are motions the station
    named: catalogue motions among them join the required
    set (the station may see a motion the wording missed);
    unknown motions are dropped."""
    required = set(required_motions_for_text(text))
    for motion in design_required_motions or ():
        resolved = catalogue_motion(motion)
        if resolved:
            required.add(resolved)
    required_motions = [
        motion for motion in MOTION_LABELS if motion in required
    ]
    deterministic = select_design_configuration(
        text, required_motions
    )
    named = catalogue_configuration(design_configuration)
    configuration = deterministic
    selection_source = "deterministic_from_task_evidence"
    if named is not None:
        named_supported = DESIGN_CONFIGURATIONS[named]["motions"]
        deterministic_supported = DESIGN_CONFIGURATIONS[
            deterministic
        ]["motions"]
        named_missing = [
            motion for motion in required_motions
            if motion not in named_supported
        ]
        deterministic_missing = [
            motion for motion in required_motions
            if motion not in deterministic_supported
        ]
        if len(named_missing) <= len(deterministic_missing):
            configuration = named
            selection_source = "design_station_catalogue"
    return {
        "configuration": configuration,
        "configuration_name": DESIGN_CONFIGURATIONS[
            configuration
        ]["name"],
        "configuration_description": DESIGN_CONFIGURATIONS[
            configuration
        ]["description"],
        "selection_source": selection_source,
        "required_motions": required_motions,
        "capability_manifest": capability_manifest(
            configuration, required_motions
        ),
        "physical_limitations": physical_limitations_for(
            configuration, required_motions
        ),
        "fitted_alternatives": fitted_alternatives_for(
            configuration, required_motions
        ),
        "speed_cap_mm_s": SPEED_CAP_MM_S,
    }
