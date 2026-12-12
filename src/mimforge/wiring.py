"""Wiring schematic + control-panel layout (Prince's virtual
production spec, 2026-11-26 18:14): the machine must show HOW IT
WORKS -- its wiring and its paneling -- as generated views, from
the same data the rest of the app runs on.

Both drawings are *generated*, never drawn by hand:

- The wiring diagram's nodes are the machine's electrical roles,
  and every node that is a purchasable thing takes its name from
  the selected tier's BOM line (the servo a prototype buys is not
  the stepper a professional buys, and the schematic says which).
  The runs between them are the platform's electrical story --
  power in, the monitored-stop chain, drive and timing signals --
  and the safety notes repeat the risk assessment's own words:
  extra-low voltage only, current-limited supply, no mains parts
  in any tier.
- The panel layout places the very controls the generated
  control panel (``codegen.generate_control_panel``) builds --
  the template's ``control_panel`` list, read from the same two
  places codegen reads it -- on a dimensioned panel face, with
  the same guarantee codegen makes: a stop control exists even
  when the template's list forgot to ask for one.

Positions are data: the Qt views in ``ui.drawings`` and the SVG
renderers below (which the production dossier embeds) draw the
same numbers, so the app and the exported document can never
show two different wirings.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field

from .bom import Bom, BomLine, PartsDB
from .design import (
    GantryParameters,
    catalogue_end_effector,
    explicit_suspended_load,
    is_generated_template,
    template_has_no_suspended_load,
    template_practical_key,
)
from .manifest import DEFAULT_END_EFFECTOR

__all__ = [
    "PanelControl",
    "PanelLayout",
    "WireNode",
    "WireRun",
    "WiringDiagram",
    "build_panel_layout",
    "build_wiring_diagram",
    "panel_svg",
    "wiring_svg",
]

# Schematic palette (the drafting style, extended by run kind).
_RUN_COLOURS = {
    "power": "#E5484D",
    "safety": "#FFB020",
    "signal": "#00E5FF",
    "mechanical": "#7A838D",
}
_BG = "#101216"
_BOX = "#1B1E24"
_TEXT = "#D7DDE3"
_MUTED = "#7A838D"
_ACCENT = "#00E5FF"


def _esc(text) -> str:
    return html.escape(str(text), quote=True)


# ------------------------------------------------------------------ wiring


@dataclass(frozen=True)
class WireNode:
    """One box on the schematic. ``x``/``y``/``w``/``h`` are in
    schematic units (the canvas is 100 wide; 70 tall for the
    bench alone, 88 with the robot band below it); ``role`` is
    the platform role key, ``label`` the drawn name, ``detail``
    the smaller line under it (a BOM line name, or the platform
    standard's words)."""

    role: str
    label: str
    detail: str
    x: float
    y: float
    w: float
    h: float


@dataclass(frozen=True)
class WireRun:
    """One connection between two nodes. ``kind`` is power,
    safety, signal or mechanical (a physical link, drawn dashed).
    """

    from_role: str
    to_role: str
    label: str
    kind: str


@dataclass
class WiringDiagram:
    title: str
    tier: str
    nodes: list[WireNode] = field(default_factory=list)
    runs: list[WireRun] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def node(self, role: str) -> WireNode:
        for node in self.nodes:
            if node.role == role:
                return node
        raise KeyError(f"no wiring node for role {role!r}")


def _line_for(bom: Bom, db: PartsDB, *, cad: str = "", consumable: str = "") -> BomLine | None:
    """The tier's BOM line traced to one CAD part or consumable."""
    for line in bom.lines:
        part = db.parts.get(line.part_id)
        if part is None:
            continue
        if cad and cad in part.cad_part_ids:
            return line
        if consumable and part.consumable == consumable:
            return line
    return None


def _apparatus_line_for(bom: Bom, db: PartsDB, key: str) -> BomLine | None:
    """The tier's BOM line pricing one apparatus item, by key.
    The line's own apparatus key wins (an unpriced generated
    line has no parts-DB entry); the DB is the fallback for
    lines built before the key travelled on the line. An
    unpriced line never names a node: its price-to-confirm
    wording is not a part name."""
    for line in bom.lines:
        if line.is_unpriced:
            continue
        if line.apparatus_key == key:
            return line
        part = db.parts.get(line.part_id)
        if part is not None and part.apparatus_key == key:
            return line
    return None


# Practical wiring nodes, read off the template's own words:
# (keyword in the control panel / design-hint text, role, label,
# plain-words detail, apparatus key whose BOM line names it when
# the tier carries one). A keyword match here is a claim about
# the practical's hardware, so each entry names hardware the
# template itself describes -- nothing is invented for a
# practical whose hint never mentions it.
_PRACTICAL_NODE_RULES: tuple[tuple[str, str, str, str, str], ...] = (
    ("burette", "burette_gate", "BURETTE SERVO GATE",
     "servo gate works the tap — run, trickle, single drop",
     "burette"),
    ("endpoint camera", "endpoint_camera", "ENDPOINT CAMERA",
     "colour endpoint sensor over the flask", ""),
    ("swirl", "swirl_station", "SWIRL STATION",
     "swirls the flask during the titration", ""),
    ("current control", "dc_supply", "DC POWER SUPPLY",
     "regulated DC supply, 0–12 V, with ammeter",
     "dc power supply"),
    ("current control", "current_control", "CURRENT CONTROL",
     "rheostat + run timer, holds the current steady", ""),
)

# Where each practical node is wired: (from_role, to_role, label, kind).
# A role missing from this table is driven by the controller
# with a plain "control signal" run.
_PRACTICAL_RUNS: dict[str, tuple[tuple[str, str, str, str], ...]] = {
    "burette_gate": (
        ("carriage", "burette_gate",
         "mechanical", "mechanical"),
        ("controller", "burette_gate",
         "gate command", "signal"),
    ),
    "endpoint_camera": (
        ("endpoint_camera", "controller", "colour signal", "signal"),
    ),
    "swirl_station": (
        ("controller", "swirl_station", "swirl drive", "signal"),
    ),
    "dc_supply": (
        ("psu", "dc_supply", "bench feed", "power"),
        ("controller", "dc_supply", "current setpoint",
         "signal"),
    ),
    "current_control": (
        ("dc_supply", "current_control", "current-limited",
         "power"),
        ("current_control", "controller", "current feedback", "signal"),
    ),
    "lowering_carriage": (
        ("carriage", "lowering_carriage",
         "mechanical",
         "mechanical"),
        ("controller", "lowering_carriage",
         "lower / raise", "signal"),
    ),
    "balance_reader": (
        ("balance_reader", "controller",
         "pointer reading", "signal"),
    ),
    "camera": (
        ("camera", "controller",
         "marker-disc signal", "signal"),
    ),
    "pin_placement_carriage": (
        ("carriage", "pin_placement_carriage",
         "mechanical",
         "mechanical"),
        ("controller", "pin_placement_carriage",
         "pin position", "signal"),
    ),
    "overhead_camera": (
        ("overhead_camera", "controller",
         "pin-hole signal", "signal"),
    ),
    "end_effector": (
        ("carriage", "end_effector",
         "mechanical",
         "mechanical"),
        ("controller", "end_effector", "effector command", "signal"),
    ),
}

# The spool set's slots on the 100 x 70 canvas: practical nodes
# take the same places first, so a practical schematic keeps the
# core layout and never overlaps the core nodes. The later
# slots are the canvas's other free places, for a practical
# with more of its own hardware (density's three nodes, a
# generated effector beside its camera, or an explicitly
# stated spool set beside practical nodes).
_PRACTICAL_SLOTS: tuple[tuple[float, float, float, float], ...] = (
    (74.0, 26.0, 22.0, 12.0),
    (74.0, 48.0, 22.0, 12.0),
    (47.0, 52.0, 17.0, 12.0),
    (23.0, 52.0, 17.0, 12.0),
    (2.0, 52.0, 15.0, 12.0),
    (2.0, 4.0, 15.0, 12.0),
)

#: Catalogue end-effector labels for a generated practical's
#: wiring node. Only catalogue hardware is ever drawn; an
#: effector outside the catalogue gets no node, exactly as
#: the manifest refuses to claim it.
_EFFECTOR_LABELS: dict[str, str] = {
    "two_prong_gripper": "TWO-PRONG GRIPPER",
    "electromagnet": "ELECTROMAGNET",
    "servo_gate": "SERVO GATE",
    "mass_hanger": "MASS HANGER",
    "clamp": "CLAMP",
}

#: Functional catalogue modules that can stand as a generated
#: machine's working node when no catalogue effector is
#: stated, with their plain-words details. Structural
#: modules (uprights, beam, feet) are already core nodes and
#: never reappear here.
_MODULE_NODES: dict[str, tuple[str, str]] = {
    "load_hanger": ("LOAD HANGER", "motorised load hanger from the design"),
    "mass_carriage": (
        "MASS CARRIAGE", "motorised mass carriage from the design",
    ),
    "optical_scale": ("OPTICAL SCALE", "optical scale from the design"),
    "optical_gate": ("OPTICAL GATE", "optical timing gate from the design"),
    "tilt_sensor": ("TILT SENSOR", "tilt sensor from the design"),
    "length_adjust": (
        "LENGTH ADJUST", "motorised length adjustment from the design",
    ),
    "pivot": ("KNIFE-EDGE PIVOT", "knife-edge pivot from the design"),
}


def _practical_nodes(
    template_data: dict | None,
    end_effector: str | None = None,
) -> list[tuple[str, str, str, str]]:
    """The practical's own wiring nodes, from its control panel
    and design hint -- (role, label, detail, apparatus key).
    Empty for a template that describes no practical hardware
    of its own: such a machine keeps the spool set.

    The words read are the hint's own: its control panel, its
    description, its per-tier BOM descriptions (where the
    density lowering carriage and camera, and the optics
    overhead camera, are stated), and the apparatus names.
    A node is drawn only for hardware those words name --
    density's lowering carriage, balance reader and camera;
    optics' pin-placement carriage and overhead camera; a
    generated practical's catalogue end effector (or, failing
    that, a functional catalogue module) from its hint, with
    its source stated in the detail. Nothing is invented for
    a practical whose hint never mentions it, and an effector
    outside the catalogue gets no node."""
    template_data = template_data if isinstance(template_data, dict) else {}
    hint = template_data.get("machine_design_hint", {}) or {}
    if not isinstance(hint, dict):
        hint = {}
    words: list[str] = []
    for source in (
        hint.get("control_panel") or [],
        template_data.get("control_panel") or [],
    ):
        if isinstance(source, list):
            words.extend(str(c).lower() for c in source)
    description = hint.get("description", "")
    if isinstance(description, str):
        words.append(description.lower())
    for tier_row in hint.get("bom_tiers") or []:
        if isinstance(tier_row, dict) and isinstance(
            tier_row.get("description"), str
        ):
            words.append(tier_row["description"].lower())
    practical = template_data.get("practical") or {}
    if isinstance(practical, dict):
        for item in practical.get("apparatus") or []:
            if isinstance(item, dict) and isinstance(item.get("name"), str):
                words.append(item["name"].lower())
    text = " | ".join(words)
    key = template_practical_key(template_data)
    found: list[tuple[str, str, str, str]] = []

    def add(role: str, label: str, detail: str, apparatus_key: str = ""):
        if all(existing != role for existing, _, _, _ in found):
            found.append((role, label, detail, apparatus_key))

    # Density: the carriage lowers the balance and solid into
    # the beakers, the balance pointer is read optically, and
    # a phone/webcam camera reads the marker disc. Each node
    # is one the hint states; the camera is scoped to density
    # so a marker disc elsewhere does not invent one here.
    if "lowering carriage" in text or (
        key == "density" and "lower into" in text
    ):
        add(
            "lowering_carriage", "LOWERING CARRIAGE",
            "carries the spring balance and solid; lowers it "
            "into the beaker without touching the sides",
        )
    if "spring balance" in text and (
        "balance reading" in text
        or "balance pointer" in text
        or "reads the balance" in text
        or "reading the balance" in text
    ):
        add(
            "balance_reader", "BALANCE READER",
            "optical scale reading the spring-balance pointer",
            "spring balance",
        )
    if key == "density" and ("webcam" in text or "camera" in text):
        add(
            "camera", "CAMERA",
            "phone/webcam reading the marker disc position",
        )
    # Optics: the pin-placement carriage sets P1-P4 and the
    # overhead camera reads the pin holes and outline. A
    # generated hint that states an overhead camera in its
    # tier descriptions gets the same node, teacher to
    # confirm, beside its effector node below.
    if (
        "pin-placement" in text
        or "pin placement" in text
        or "place pins" in text
    ):
        add(
            "pin_placement_carriage", "PIN-PLACEMENT CARRIAGE",
            "sets the four optical pins P1-P4 around the glass block",
            "optical pins",
        )
    if "overhead camera" in text:
        add(
            "overhead_camera", "OVERHEAD CAMERA",
            "reads the pin holes, outline and ray lines from above"
            if key == "optics"
            else "overhead camera from the design hint — teacher to confirm",
        )
    for keyword, role, label, detail, apparatus_key in _PRACTICAL_NODE_RULES:
        if keyword in text:
            add(role, label, detail, apparatus_key)
    if is_generated_template(template_data):
        effector = catalogue_end_effector(end_effector) or (
            catalogue_end_effector(hint.get("end_effector"))
        )
        modules = [
            "_".join(str(module).strip().lower().replace("-", " ").split())
            for module in (hint.get("modules") or [])
            if isinstance(module, str) and module.strip()
        ]
        if effector is not None:
            source = str(hint.get("end_effector_source") or "")
            if source == "design":
                detail = "catalogue end effector from the supplied design"
            elif source:
                detail = (
                    "platform-default catalogue end effector — "
                    "teacher to confirm"
                )
            else:
                detail = "catalogue end effector from the design hint"
            if modules:
                detail += "; modules: " + ", ".join(modules[:4])
            add("end_effector", _EFFECTOR_LABELS[effector], detail)
        else:
            for module in modules:
                node = _MODULE_NODES.get(module)
                if node is not None:
                    add("end_effector", node[0], node[1])
                    break
    return found


def build_wiring_diagram(
    params: GantryParameters,
    bom: Bom,
    db: PartsDB | None = None,
    template_data: dict | None = None,
    end_effector: str | None = None,
) -> WiringDiagram:
    """The machine's wiring, generated for one tier's BOM.

    Node names for purchasable things come from the tier's own
    lines; the travel note is computed from the design's
    parameters, so the schematic follows the design. The
    practical's own nodes come from its template -- the control
    panel and design hint name the hardware (a burette servo
    gate, an endpoint camera, a DC supply, density's lowering
    carriage / balance reader / camera, optics' pin-placement
    carriage / overhead camera, a generated practical's
    catalogue end effector), and the spool drum, release gate
    and timing sensor appear only on a machine that actually
    carries them: a template with practical nodes of its own,
    an end effector other than the spool default, or a
    practical with no suspended load never shows the spool
    set -- a Hooke, density, optics or generated bench's
    wiring must not name a pendulum release mechanism its
    machine does not carry, and a mass hanger or gripper
    effector does not reintroduce one. The one exception is
    explicit: a hint that states the spool drum / release
    gate among its modules wires the spool set beside the
    practical nodes, because that machine was designed with
    a suspended load."""
    from .blueprint3d import includes_suspended_load

    db = db if db is not None else PartsDB()
    controller = _line_for(bom, db, consumable="controller-board")
    estop = _line_for(bom, db, consumable="estop-panel")
    carriage = _line_for(bom, db, cad="carriage")
    spool = _line_for(bom, db, cad="spool_drum")
    release = _line_for(bom, db, cad="release_gate")
    sensor = _line_for(bom, db, cad="sensor_bracket")

    def detail(line: BomLine | None, fallback: str) -> str:
        return line.name if line is not None else fallback

    def robot_detail(slug: str, fallback: str) -> str:
        """The tier's BOM line for one robot assembly, by its
        ``robot_<slug>_<tier>`` part id -- the battery, the
        controller and the actuators are purchasable robot
        assemblies, so the schematic names the tier's own line
        for them, exactly as it does for the gantry's
        purchasable nodes. A BOM built without the robot falls
        back to the design's plain words."""
        for line in bom.lines:
            if line.part_id.startswith(f"robot_{slug}_"):
                part = db.parts.get(line.part_id)
                if part is not None:
                    return part.name
                return line.name
        return fallback

    travel_mm = (
        params.span_mm - 2 * params.section_mm - params.carriage_width_mm
    )
    nodes = [
        WireNode("power_inlet", "BENCH POWER INLET",
                 "extra-low voltage only", 2, 30, 15, 12),
        WireNode("psu", "POWER SUPPLY",
                 "current-limited, short-circuit cut-off", 23, 30, 16, 12),
        WireNode("estop", "E-STOP PANEL",
                 detail(estop, "latching stop panel"), 23, 4, 16, 12),
        WireNode("limits", "TRAVEL LIMIT SWITCHES",
                 "one at each end of the beam", 47, 4, 17, 12),
        WireNode("controller", "CONTROLLER",
                 detail(controller, "controller board"), 47, 30, 17, 12),
        WireNode("carriage", "CARRIAGE",
                 detail(carriage, "travelling carriage"), 74, 4, 22, 12),
    ]
    runs = [
        WireRun("power_inlet", "psu", "bench feed", "power"),
        WireRun("psu", "controller", "power", "power"),
        WireRun("psu", "estop", "stop-chain feed", "power"),
        WireRun("estop", "controller",
                "monitored stop", "safety"),
        WireRun("limits", "controller", "travel-end signals", "signal"),
        WireRun("controller", "carriage", "drive + position", "signal"),
    ]
    # -- the robot's own wiring, as a band below the bench
    #    schematic: the battery in the base powers the
    #    on-board controller, which drives the arm and drive
    #    servos and the chest-panel display; the bench supply
    #    charges the battery between demonstrations. The
    #    monitored-stop chain breaks the servo enable too, so
    #    the E-stop stops the robot as well as the gantry.
    #    The stabiliser pads carry no wiring -- they are
    #    mechanical outriggers, deployed by hand before the
    #    arm moves -- so they have no node here.
    nodes += [
        WireNode("robot_battery", "ROBOT BATTERY",
                 robot_detail(
                     "battery", "12 V 7 Ah sealed lead-acid",
                 ),
                 2, 76, 15, 12),
        WireNode("robot_controller", "ROBOT CONTROLLER",
                 robot_detail(
                     "controller",
                     "on-board board on the torso rear",
                 ),
                 23, 76, 16, 12),
        WireNode("robot_actuators", "ARM + DRIVE SERVOS",
                 robot_detail(
                     "actuators",
                     "four joint servos + two drive motors",
                 ),
                 47, 76, 22, 12),
        WireNode("robot_chest", "CHEST PANEL",
                 "chest panel + light — live status display",
                 74, 76, 22, 12),
    ]
    runs += [
        WireRun("psu", "robot_battery", "charge feed", "power"),
        WireRun("robot_battery", "robot_controller", "12 V power",
                "power"),
        WireRun("estop", "robot_controller",
                "servo enable", "safety"),
        WireRun("robot_controller", "robot_actuators", "servo drive",
                "signal"),
        WireRun("robot_controller", "robot_chest", "status signal",
                "signal"),
    ]
    practical = _practical_nodes(template_data, end_effector)
    explicit_spool = explicit_suspended_load(template_data)
    spool_set = (
        not practical
        and not template_has_no_suspended_load(template_data)
        and (
            explicit_spool
            or includes_suspended_load(template_data)
        )
        and (
            end_effector is None
            or end_effector == DEFAULT_END_EFFECTOR
            or explicit_spool
        )
    )
    if spool_set:
        nodes += [
            WireNode("spool", "SPOOL DRUM",
                     detail(spool, "spool drum"), 74, 26, 22, 12),
            WireNode("release", "RELEASE ACTUATOR",
                     detail(release, "release gate actuator"), 74, 48, 22, 12),
            WireNode("sensor", "TIMING SENSOR",
                     detail(sensor, "timing sensor"), 47, 52, 17, 12),
        ]
        runs += [
            WireRun("carriage", "spool",
                    "mechanical", "mechanical"),
            WireRun("controller", "release", "release command", "signal"),
            WireRun("sensor", "controller", "timing pulses", "signal"),
        ]
    else:
        placed = list(practical)
        if explicit_spool:
            # The hint explicitly states the spool hardware:
            # wire it beside the practical nodes rather than
            # dropping stated hardware from the schematic.
            placed += [
                ("spool", "SPOOL DRUM", "spool drum", ""),
                ("release", "RELEASE ACTUATOR",
                 "release gate actuator", ""),
                ("sensor", "TIMING SENSOR", "timing sensor", ""),
            ]
        spool_details = {
            "spool": detail(spool, "spool drum"),
            "release": detail(release, "release gate actuator"),
            "sensor": detail(sensor, "timing sensor"),
        }
        for (role, label, plain_detail, key), (x, y, w, h) in zip(
            placed, _PRACTICAL_SLOTS
        ):
            line = (
                _apparatus_line_for(bom, db, key) if key else None
            )
            node_detail = spool_details.get(
                role, detail(line, plain_detail)
            )
            nodes.append(
                WireNode(role, label, node_detail, x, y, w, h)
            )
        spool_runs = {
            "spool": (
                ("carriage", "spool",
                 "mechanical",
                 "mechanical"),
            ),
            "release": (
                ("controller", "release", "release command", "signal"),
            ),
            "sensor": (
                ("sensor", "controller", "timing pulses", "signal"),
            ),
        }
        for role, _, _, _ in placed[: len(_PRACTICAL_SLOTS)]:
            for run in _PRACTICAL_RUNS.get(
                role,
                spool_runs.get(
                    role,
                    (("controller", role, "control signal", "signal"),),
                ),
            ):
                runs.append(WireRun(*run))
    notes = [
        "Extra-low voltage only; current-limited supply; "
        "short-circuit cut-off; no mains parts in any tier.",
        "The monitored stop chain (E-stop panel to controller) "
        "breaks the drive enable; the safety kernel latches the "
        "stop until a teacher resets it deliberately.",
        "The robot's own wiring sits in the band below: battery, "
        "on-board controller, servos and chest panel. The "
        "monitored-stop chain breaks the servo enable as well as "
        "the drive enable, so the E-stop stops the robot too. "
        "The stabiliser pads are mechanical outriggers with no "
        "wiring — deploy them before the arm moves.",
        f"Carriage travel between the limit switches: "
        f"{travel_mm:.0f} mm on this design.",
        "Colours: red = power, amber = safety chain, cyan = "
        "signal, grey dashed = mechanical link.",
    ]
    return WiringDiagram(
        title="WIRING — HOW THE MACHINE IS CONNECTED",
        tier=bom.tier,
        nodes=nodes,
        runs=runs,
        notes=notes,
    )


# ------------------------------------------------------------------- panel


@dataclass(frozen=True)
class PanelControl:
    """One control on the panel face. Position and size in
    millimetres on the face; ``shape`` is "rect" or "round"
    (the latching stop is drawn as the round switch it is).
    ``options`` carries what a selector chooses between (the
    distinct values of the first observation column, the same
    derivation the generated panel code uses) or a table's
    column headers; ``detail`` carries a readout's sample
    value with its unit, a graph's axis labels, or a table's
    sample rows; ``points`` carries a graph's plotted points,
    normalised 0..1 in both axes. A control drawn without
    these would be an empty box -- the panel must show what
    each control actually does."""

    control_id: str
    label: str
    kind: str
    x: float
    y: float
    w: float
    h: float
    shape: str = "rect"
    options: tuple[str, ...] = ()
    detail: str = ""
    points: tuple[tuple[float, float], ...] = ()


def _observation_columns(template_data: dict) -> list[dict]:
    """The observation spec's columns, as dicts with key /
    label / unit, or an empty list when the template states
    none."""
    obs = template_data.get("observation_spec", {}) or {}
    if not isinstance(obs, dict):
        return []
    columns = obs.get("columns", []) or []
    return [c for c in columns if isinstance(c, dict)]


def _observation_rows(template_data: dict) -> list[dict]:
    obs = template_data.get("observation_spec", {}) or {}
    if not isinstance(obs, dict):
        return []
    rows = obs.get("rows", []) or []
    return [r for r in rows if isinstance(r, dict)]


def _selector_options(template_data: dict) -> list[str]:
    """The selector options, by the generated panel code's
    own derivation: the distinct values of the first
    observation column across the template's example rows,
    in row order (whatever that column is)."""
    columns = _observation_columns(template_data)
    rows = _observation_rows(template_data)
    if not columns or not rows:
        return []
    first_key = str(columns[0].get("key", ""))
    if not first_key:
        return []
    seen: list[str] = []
    for row in rows:
        if first_key in row:
            value = str(row[first_key])
            if value not in seen:
                seen.append(value)
    return seen


def _readout_detail(name: str, template_data: dict) -> str:
    """What a readout shows, from the observation spec: a
    live count/time control shows the generated panel's own
    live line; a camera view shows that it is a live view
    (no number is invented for a picture); any other reading
    shows the first row's value of the column its name
    matches -- the extension reading shows the extension --
    or, when no column matches its name, the first column
    that carries a unit (a balance reading shows a weight in
    newtons). An empty string when the template states no
    observation at all."""
    key = name.lower()
    if "count" in key or "time" in key or "live" in key:
        return "Count: 0 · Time: 0.0 s"
    if "view" in key or "camera" in key:
        return "live view"
    columns = _observation_columns(template_data)
    rows = _observation_rows(template_data)
    if not columns or not rows:
        return ""
    words = {
        w.strip(".,;:()")
        for w in key.replace("-", " ").split()
        if len(w) >= 4 and w not in ("reading", "readings")
    }
    chosen = None
    for column in columns:
        text = (
            str(column.get("key", ""))
            + " "
            + str(column.get("label", ""))
        ).lower()
        if words and any(word in text for word in words):
            chosen = column
            break
    if chosen is None:
        for column in columns:
            if str(column.get("unit", "")).strip():
                chosen = column
                break
    if chosen is None:
        chosen = columns[0]
    ckey = str(chosen.get("key", ""))
    if ckey not in rows[0]:
        return ""
    value = rows[0][ckey]
    unit = str(chosen.get("unit", "")).strip()
    return f"{value} {unit}".strip()


def _table_data(template_data: dict) -> tuple[list[str], str]:
    """A readings table's headers and sample rows: the
    observation columns' labels (at most four, so the face
    stays readable) and the first two rows' values for them,
    joined as "a · b · c" per row and " | " between rows."""
    columns = _observation_columns(template_data)[:4]
    rows = _observation_rows(template_data)[:2]
    headers = [
        str(c.get("label", c.get("key", ""))) for c in columns
    ]
    keys = [str(c.get("key", "")) for c in columns]
    rendered = []
    for row in rows:
        rendered.append(
            " · ".join(
                str(row.get(key, "—")) for key in keys
            )
        )
    return headers, " | ".join(rendered)


def _graph_data(
    template_data: dict,
) -> tuple[str, tuple[tuple[float, float], ...]]:
    """A graph's axis labels and plotted points: the first
    two observation columns are the axes, and the rows are
    plotted when both columns are numeric -- otherwise the
    axes are drawn with no line, rather than a line invented
    from non-numeric values."""
    columns = _observation_columns(template_data)
    rows = _observation_rows(template_data)
    if len(columns) < 2:
        return "", ()
    x_label = str(columns[0].get("label", columns[0].get("key", "")))
    y_label = str(columns[1].get("label", columns[1].get("key", "")))
    detail = f"{x_label} · {y_label}"
    xs: list[float] = []
    ys: list[float] = []
    for row in rows:
        try:
            xs.append(float(row[columns[0].get("key", "")]))
            ys.append(float(row[columns[1].get("key", "")]))
        except (KeyError, TypeError, ValueError):
            return detail, ()
    if not xs or not ys:
        return detail, ()
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if x1 == x0 or y1 == y0:
        return detail, ()
    points = tuple(
        ((x - x0) / (x1 - x0), (y - y0) / (y1 - y0))
        for x, y in zip(xs, ys)
    )
    return detail, points


@dataclass
class PanelLayout:
    title: str
    width_mm: float
    height_mm: float
    controls: list[PanelControl] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def control(self, control_id: str) -> PanelControl:
        for control in self.controls:
            if control.control_id == control_id:
                return control
        raise KeyError(f"no panel control {control_id!r}")


def _control_kind(name: str) -> str:
    """The kind of one control from the template's list, by
    the action its name states: a selector chooses, a button
    acts (release, weigh, lower, place pins, run / next step,
    teacher confirm), a readout shows (a balance or extension
    reading, a camera view, a live count), and table / graph
    / stop keep their kinds. An action control drawn as a
    plain label would misstate the panel -- the density
    "lower into water" and optics "place pins" controls are
    buttons the operator presses, and "balance reading" /
    "camera view" are readouts, not captions."""
    key = name.lower()
    if "selector" in key:
        return "selector"
    if "stop" in key:
        return "estop"
    if "table" in key:
        return "table"
    if "graph" in key:
        return "graph"
    if (
        "count" in key
        or "time" in key
        or "live" in key
        or "reading" in key
        or "camera view" in key
        or "view" in key
    ):
        return "readout"
    if any(
        word in key
        for word in (
            "release", "weigh", "lower", "place", "run step",
            "next step", "confirm", "apply", "slide",
        )
    ):
        return "button"
    return "label"


# Face size and per-kind footprints (mm). The face is a standard
# enclosure front; wide kinds (readout, table, graph) take a row.
_PANEL_W, _PANEL_H = 320.0, 216.0
_KIND_SIZE = {
    "selector": (150.0, 18.0),
    "button": (110.0, 20.0),
    "readout": (210.0, 18.0),
    "table": (296.0, 52.0),
    "graph": (296.0, 52.0),
    "label": (150.0, 16.0),
    "estop": (48.0, 48.0),
}


def build_panel_layout(template_data: dict) -> PanelLayout:
    """The control-panel face for one template, generated from
    the same control list the generated panel code is built
    from. The latching stop sits at the top-right corner, big
    and round; the rest flow in rows beneath the title strip.
    A stop control is guaranteed (codegen's rule, kept here):
    a panel without one is not finished."""
    practical = template_data.get("practical", {}) or {}
    title = str(practical.get("title", "Untitled practical"))
    controls_in = template_data.get("control_panel", []) or []
    if not controls_in:
        controls_in = (
            template_data.get("machine_design_hint", {}).get(
                "control_panel", []
            )
            or []
        )
    names = [str(c) for c in controls_in]
    if not any("stop" in n.lower() for n in names):
        names.append("stop")

    placed: list[PanelControl] = []
    estop_rect = (
        _PANEL_W - 12.0 - _KIND_SIZE["estop"][0],
        30.0,
        _KIND_SIZE["estop"][0],
        _KIND_SIZE["estop"][1],
    )
    flow: list[tuple[str, str, str]] = []  # (id, label, kind)
    used_ids: set[str] = set()
    for name in names:
        kind = _control_kind(name)
        cid = name.lower().replace(" ", "_")
        if cid in used_ids:
            cid = f"{cid}_{len(used_ids)}"
        used_ids.add(cid)
        if kind == "estop":
            placed.append(
                PanelControl(
                    cid, "E-STOP — LATCHING", kind,
                    estop_rect[0], estop_rect[1],
                    estop_rect[2], estop_rect[3], shape="round",
                )
            )
        else:
            flow.append((cid, name.upper(), kind))

    x, y = 12.0, 30.0
    row_h = 0.0
    # The stop's corner (inflated) is out of bounds for the flow:
    # a control that would crowd it starts a fresh row below it.
    corner_x = estop_rect[0] - 4
    corner_bottom = estop_rect[1] + estop_rect[3] + 4
    selector_options = _selector_options(template_data)
    for cid, label, kind in flow:
        w, h = _KIND_SIZE[kind]
        if x + w > _PANEL_W - 12:
            x, y, row_h = 12.0, y + row_h + 8, 0.0
        if y < corner_bottom and x + w > corner_x:
            x, y, row_h = 12.0, corner_bottom + 4, 0.0
        # What the control shows, from the template's own
        # observation spec -- a selector lists its options, a
        # readout its sample value, a table its headers and
        # sample rows, a graph its axes and plotted points.
        options: tuple[str, ...] = ()
        detail = ""
        points: tuple[tuple[float, float], ...] = ()
        if kind == "selector":
            options = tuple(selector_options)
        elif kind == "readout":
            detail = _readout_detail(label, template_data)
        elif kind == "table":
            options, detail = _table_data(template_data)
        elif kind == "graph":
            detail, points = _graph_data(template_data)
        placed.append(
            PanelControl(
                cid, label, kind, x, y, w, h,
                options=options, detail=detail, points=points,
            )
        )
        x += w + 10
        row_h = max(row_h, h)
    height = max(_PANEL_H, y + row_h + 12)
    notes = [
        "Panel face 320 mm wide; the latching stop is the round "
        "switch at the top right, reachable without looking.",
        "Release and Stop act only through the safety kernel; "
        "the stop latches until a teacher resets it.",
        "Every control drawn here is one the generated control "
        "panel builds -- same list, same order.",
    ]
    return PanelLayout(
        title=title,
        width_mm=_PANEL_W,
        height_mm=height,
        controls=placed,
        notes=notes,
    )


# -------------------------------------------------------------- SVG output
#
# The dossier's drawings. Inline SVG (no namespace declaration --
# inline SVG in HTML does not need one, and the dossier asserts
# it carries no external reference of any kind).


def _svg_open(width: float, height: float, css_class: str) -> list[str]:
    return [
        f'<svg class="{css_class}" width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="0 0 {width:.0f} {height:.0f}">',
        f'<rect x="0" y="0" width="{width:.0f}" height="{height:.0f}" fill="{_BG}"/>',
    ]


def wiring_svg(diagram: WiringDiagram, *, width: float = 920.0) -> str:
    """The wiring diagram as a self-contained SVG drawing.

    The canvas height is computed from the content -- the
    lowest node bottom, plus the notes -- never a fixed 70
    units, so the robot band below the bench schematic is
    drawn, not cut off. Run labels are short (the full
    wording lives in the node details and the notes); two
    labels that would land on the same spot are stepped
    apart. A node detail longer than its box is truncated
    with an ellipsis, and the full text is repeated in the
    notes under the drawing, so nothing is lost to the
    truncation."""
    scale = width / 100.0
    # The lowest node bottom sets the drawing height; the
    # bench alone is 70 units, the robot band ends at 88.
    content_bottom = 70.0
    for node in diagram.nodes:
        content_bottom = max(content_bottom, node.y + node.h)
    band_y = None
    for node in diagram.nodes:
        if node.y >= 70.0 and (band_y is None or node.y < band_y):
            band_y = node.y
    notes = list(diagram.notes)
    # Which details truncate is computed first, so a
    # truncated detail's full text is counted in the height
    # from the start.
    truncated: list[tuple[str, str]] = []
    for node in diagram.nodes:
        max_chars = max(8, int((node.w * scale - 10.0) / 4.4))
        if len(node.detail) > max_chars:
            truncated.append((node.label, node.detail))
    if truncated:
        notes = notes + [
            f"{label} — {detail}" for label, detail in truncated
        ]
    height = content_bottom * scale + 22.0 + 13.0 * len(notes)
    out = _svg_open(width, height, "wiring")
    by_role = {node.role: node for node in diagram.nodes}

    def px(v: float) -> float:
        return v * scale

    if band_y is not None:
        out.append(
            f'<text x="2" y="{px(band_y - 4.0):.1f}" fill="{_ACCENT}" '
            f'font-size="9.5" font-weight="bold">ROBOT — ON-BOARD '
            f'WIRING</text>'
        )
    # Runs first (under the boxes): orthogonal elbows from the
    # source's edge to the target's edge.
    used_labels: dict[tuple[int, int], int] = {}
    for run in diagram.runs:
        a, b = by_role[run.from_role], by_role[run.to_role]
        ax, ay = px(a.x + a.w), px(a.y + a.h / 2)
        bx, by = px(b.x), px(b.y + b.h / 2)
        if run.kind == "mechanical":
            ax, ay = px(a.x + a.w / 2), px(a.y + a.h)
            bx, by = px(b.x + b.w / 2), px(b.y)
        mid_x = (ax + bx) / 2
        colour = _RUN_COLOURS[run.kind]
        dash = ' stroke-dasharray="5 4"' if run.kind == "mechanical" else ""
        out.append(
            f'<path d="M {ax:.1f} {ay:.1f} L {mid_x:.1f} {ay:.1f} '
            f'L {mid_x:.1f} {by:.1f} L {bx:.1f} {by:.1f}" fill="none" '
            f'stroke="{colour}" stroke-width="1.6"{dash}/>'
        )
        label_x, label_y = mid_x + 3.0, (ay + by) / 2 - 3.0
        key = (int(label_x // 12), int(label_y // 12))
        step = used_labels.get(key, 0)
        used_labels[key] = step + 1
        out.append(
            f'<text x="{label_x:.1f}" y="{label_y + 10.0 * step:.1f}" '
            f'fill="{_MUTED}" font-size="8.5">{_esc(run.label)}</text>'
        )
    for node in diagram.nodes:
        x, y, w, h = px(node.x), px(node.y), px(node.w), px(node.h)
        stroke = _ACCENT if node.role in ("controller", "estop") else "#4A5158"
        out.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" '
            f'fill="{_BOX}" stroke="{stroke}" stroke-width="1.2"/>'
        )
        out.append(
            f'<text x="{x + 5:.1f}" y="{y + 13:.1f}" fill="{_TEXT}" '
            f'font-size="9.5" font-weight="bold">{_esc(node.label)}</text>'
        )
        max_chars = max(8, int((w - 10.0) / 4.4))
        shown = node.detail
        if len(shown) > max_chars:
            shown = shown[: max_chars - 1].rstrip() + "…"
        out.append(
            f'<text x="{x + 5:.1f}" y="{y + 25:.1f}" fill="{_MUTED}" '
            f'font-size="8">{_esc(shown)}</text>'
        )
    note_y = content_bottom * scale + 16.0
    for note in notes:
        out.append(
            f'<text x="2" y="{note_y:.1f}" fill="{_MUTED}" '
            f'font-size="9">{_esc(note)}</text>'
        )
        note_y += 13.0
    out.append("</svg>")
    return "\n".join(out)



def _fit_text(text: str, width_px: float, char_px: float = 4.7) -> str:
    """Truncate ``text`` to ``width_px`` at ``char_px`` per
    character, with an ellipsis -- a control's content must
    never run past its own box."""
    max_chars = max(4, int(width_px / char_px))
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def panel_svg(layout: PanelLayout, *, width: float = 760.0) -> str:
    """The panel face as a self-contained SVG drawing, with
    dimension lines for the face width and height. Every kind
    is drawn as what it is, from the data the layout carries:
    a selector lists its options with the default marked, a
    button is raised, a readout shows its sample value with
    its unit, a table is ruled with its headers and sample
    rows, a graph has axes and its plotted line -- never an
    empty box with a caption."""
    scale = width / (layout.width_mm + 36.0)
    height = (layout.height_mm + 30.0) * scale
    ox, oy = 4.0, 4.0
    out = _svg_open(width, height, "panel")

    def px(v: float) -> float:
        return ox + v * scale

    def py(v: float) -> float:
        return oy + v * scale

    out.append(
        f'<rect x="{px(0):.1f}" y="{py(0):.1f}" '
        f'width="{layout.width_mm * scale:.1f}" '
        f'height="{layout.height_mm * scale:.1f}" fill="{_BOX}" '
        f'stroke="{_ACCENT}" stroke-width="1.4"/>'
    )
    out.append(
        f'<text x="{px(12):.1f}" y="{py(20):.1f}" fill="{_ACCENT}" '
        f'font-size="11" font-weight="bold">CONTROL PANEL — '
        f'{_esc(layout.title.upper())}</text>'
    )
    for control in layout.controls:
        x, y = px(control.x), py(control.y)
        w, h = control.w * scale, control.h * scale
        if control.shape == "round":
            out.append(
                f'<circle cx="{x + w / 2:.1f}" cy="{y + h / 2:.1f}" '
                f'r="{min(w, h) / 2:.1f}" fill="#5C1A1A" '
                f'stroke="#E5484D" stroke-width="2"/>'
            )
            out.append(
                f'<text x="{x + w / 2:.1f}" y="{y + h + 12:.1f}" '
                f'fill="{_TEXT}" font-size="8.5" text-anchor="middle">'
                f'{_esc(control.label)}</text>'
            )
            continue
        inner = w - 10.0
        if control.kind == "button":
            # Raised: a darker base with the face lifted off it.
            out.append(
                f'<rect x="{x:.1f}" y="{y + 2:.1f}" width="{w:.1f}" '
                f'height="{h:.1f}" fill="#14161A" stroke="#4A5158" '
                f'stroke-width="1"/>'
            )
            out.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" '
                f'height="{h:.1f}" fill="#2A4A55" stroke="{_ACCENT}" '
                f'stroke-width="1.1"/>'
            )
            out.append(
                f'<line x1="{x + 2:.1f}" y1="{y + 1.5:.1f}" '
                f'x2="{x + w - 2:.1f}" y2="{y + 1.5:.1f}" '
                f'stroke="#7AD9E8" stroke-width="1"/>'
            )
            out.append(
                f'<text x="{x + w / 2:.1f}" y="{y + h / 2 + 3:.1f}" '
                f'fill="{_TEXT}" font-size="8.5" text-anchor="middle" '
                f'font-weight="bold">{_esc(control.label)}</text>'
            )
            continue
        fill = "#22252B"
        stroke = _ACCENT if control.kind in ("button", "selector") else "#4A5158"
        out.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.1"/>'
        )
        out.append(
            f'<text x="{x + 5:.1f}" y="{y + 13:.1f}" fill="{_TEXT}" '
            f'font-size="8.5" font-weight="bold">'
            f'{_esc(_fit_text(control.label, inner))}</text>'
        )
        if control.kind == "selector":
            # Every option, in order, the default marked --
            # truncated to the box width when the list is long,
            # never silently cut to three.
            options_text = "  ".join(
                f"[{o}]" if i == 0 else o
                for i, o in enumerate(control.options)
            )
            out.append(
                f'<text x="{x + 5:.1f}" y="{y + h - 4:.1f}" '
                f'fill="{_MUTED}" font-size="8">'
                f'{_esc(_fit_text(options_text, inner, 4.4))}</text>'
            )
        elif control.kind == "readout":
            out.append(
                f'<text x="{x + 5:.1f}" y="{y + h - 4:.1f}" '
                f'fill="{_ACCENT}" font-size="8.5" '
                f'font-family="monospace">'
                f'{_esc(_fit_text(control.detail, inner, 5.1))}</text>'
            )
        elif control.kind == "table":
            header = "  |  ".join(control.options)
            out.append(
                f'<text x="{x + 5:.1f}" y="{y + 24:.1f}" '
                f'fill="{_MUTED}" font-size="7.5">'
                f'{_esc(_fit_text(header, inner, 4.2))}</text>'
            )
            out.append(
                f'<line x1="{x + 3:.1f}" y1="{y + 28:.1f}" '
                f'x2="{x + w - 3:.1f}" y2="{y + 28:.1f}" '
                f'stroke="#4A5158" stroke-width="0.8"/>'
            )
            row_y = y + 39.0
            for row in control.detail.split(" | ")[:2]:
                out.append(
                    f'<text x="{x + 5:.1f}" y="{row_y:.1f}" '
                    f'fill="{_TEXT}" font-size="7.5">'
                    f'{_esc(_fit_text(row, inner, 4.2))}</text>'
                )
                row_y += 10.0
        elif control.kind == "graph":
            axes = control.detail.split(" · ")
            pad_l, pad_b = 8.0, 14.0
            gx0, gy0 = x + pad_l, y + 14.0
            gx1, gy1 = x + w - 4.0, y + h - pad_b
            out.append(
                f'<line x1="{gx0:.1f}" y1="{gy0:.1f}" '
                f'x2="{gx0:.1f}" y2="{gy1:.1f}" stroke="{_MUTED}" '
                f'stroke-width="1"/>'
            )
            out.append(
                f'<line x1="{gx0:.1f}" y1="{gy1:.1f}" '
                f'x2="{gx1:.1f}" y2="{gy1:.1f}" stroke="{_MUTED}" '
                f'stroke-width="1"/>'
            )
            if len(axes) == 2:
                out.append(
                    f'<text x="{gx0 + 2:.1f}" y="{gy0 + 8:.1f}" '
                    f'fill="{_MUTED}" font-size="7">'
                    f'{_esc(_fit_text(axes[1], gx1 - gx0 - 4, 3.9))}'
                    f'</text>'
                )
                out.append(
                    f'<text x="{(gx0 + gx1) / 2:.1f}" '
                    f'y="{gy1 + 9:.1f}" fill="{_MUTED}" font-size="7" '
                    f'text-anchor="middle">'
                    f'{_esc(_fit_text(axes[0], gx1 - gx0, 3.9))}</text>'
                )
            if len(control.points) >= 2:
                pts = " ".join(
                    f"{gx0 + pxn * (gx1 - gx0):.1f},"
                    f"{gy1 - pyn * (gy1 - gy0):.1f}"
                    for pxn, pyn in control.points
                )
                out.append(
                    f'<polyline points="{pts}" fill="none" '
                    f'stroke="{_ACCENT}" stroke-width="1.4"/>'
                )
    # Dimension lines: width under the face, height at its right.
    dim_y = py(layout.height_mm) + 16
    out.append(
        f'<line x1="{px(0):.1f}" y1="{dim_y:.1f}" x2="{px(layout.width_mm):.1f}" '
        f'y2="{dim_y:.1f}" stroke="{_MUTED}" stroke-width="1"/>'
    )
    out.append(
        f'<text x="{px(layout.width_mm / 2):.1f}" y="{dim_y + 11:.1f}" '
        f'fill="{_MUTED}" font-size="9" text-anchor="middle">'
        f'{layout.width_mm:.0f} mm</text>'
    )
    dim_x = px(layout.width_mm) + 14
    out.append(
        f'<line x1="{dim_x:.1f}" y1="{py(0):.1f}" x2="{dim_x:.1f}" '
        f'y2="{py(layout.height_mm):.1f}" stroke="{_MUTED}" stroke-width="1"/>'
    )
    out.append(
        f'<text x="{dim_x + 10:.1f}" y="{py(layout.height_mm / 2):.1f}" '
        f'fill="{_MUTED}" font-size="9">{layout.height_mm:.0f} mm</text>'
    )
    out.append("</svg>")
    return "\n".join(out)
