"""Tiered bill of materials (plan Phase 3.2).

Prices are editable local-market estimates in naira, stored in the parts
database -- never hard-coded claims. Three tiers (plan section 5.1):
``prototype`` (prove the sequence in a classroom), ``professional``
(durable school rig), ``industrial`` (hardened, safety-relay path).
All tiers run the same generated controller logic and the same lesson;
tier changes materials, accuracy and durability, never the pedagogy.

Traceability rule: every BOM line traces to a CAD part id from
:mod:`mimforge.design`, to a template apparatus item, to robot
parts from :mod:`mimforge.robot_model`, or to a declared
consumable. Totals are always recomputed from the database --
a price edit changes every tier that uses the part.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TIERS = ("prototype", "professional", "industrial")


@dataclass
class Part:
    """One purchasable line in the parts database."""

    part_id: str
    name: str
    unit_price_ngn: float
    quantity: int = 1
    tiers: tuple[str, ...] = TIERS
    cad_part_ids: tuple[str, ...] = ()
    consumable: str = ""  # non-empty => declared consumable, not a CAD part
    #: Non-empty => prices one template apparatus item (the
    #: apparatus name, lower-cased); the line is included only
    #: when the caller asks for that apparatus key, so one
    #: practical's burette never lands in another's BOM.
    apparatus_key: str = ""
    #: Non-empty => prices robot parts, by their short names in
    #: :data:`mimforge.robot_model.ROBOT_PART_NAMES`; the line
    #: is included only when the caller asks for the robot.
    robot_part_names: tuple[str, ...] = ()

    def trace(self) -> str:
        """Where this line comes from: a CAD part, an apparatus
        item, robot parts, or a consumable."""
        if self.cad_part_ids:
            return "cad:" + ",".join(self.cad_part_ids)
        if self.apparatus_key:
            return "apparatus:" + self.apparatus_key
        if self.robot_part_names:
            return "robot:" + ",".join(self.robot_part_names)
        if self.consumable:
            return "consumable:" + self.consumable
        return "untraced"


@dataclass
class BomLine:
    part_id: str
    name: str
    quantity: int
    unit_price_ngn: float
    line_total_ngn: float
    trace: str


@dataclass
class Bom:
    tier: str
    lines: list[BomLine] = field(default_factory=list)

    @property
    def total_ngn(self) -> float:
        return sum(line.line_total_ngn for line in self.lines)

    def untraced_lines(self) -> list[BomLine]:
        return [line for line in self.lines if line.trace == "untraced"]


def bom_to_dict(bom: Bom) -> dict[str, Any]:
    """JSON-safe form of one tier's BOM: every itemised line plus
    the tier total -- the same lines the Design panel shows and the
    delivery package carries, so the two can never drift apart."""
    return {
        "tier": bom.tier,
        "lines": [
            {
                "part_id": line.part_id,
                "name": line.name,
                "quantity": line.quantity,
                "unit_price_ngn": line.unit_price_ngn,
                "line_total_ngn": line.line_total_ngn,
                "trace": line.trace,
            }
            for line in bom.lines
        ],
        "total_ngn": bom.total_ngn,
    }


def default_parts() -> list[Part]:
    """The Phase 3 parts database (editable estimates, NGN)."""
    return [
        # Frame -- one line per tier, same CAD parts, different material.
        Part("frame_uprights_proto", "Upright pair, MDF/plywood cut",
             8000, 1, ("prototype",), ("upright_left", "upright_right")),
        Part("frame_uprights_pro", "Upright pair, 2020 aluminium extrusion",
             24000, 1, ("professional",), ("upright_left", "upright_right")),
        Part("frame_uprights_ind", "Upright pair, anodised extrusion + steel",
             48000, 1, ("industrial",), ("upright_left", "upright_right")),
        Part("frame_beam_proto", "Top beam, MDF/plywood cut",
             5000, 1, ("prototype",), ("top_beam",)),
        Part("frame_beam_pro", "Top beam, 2020 aluminium extrusion",
             14000, 1, ("professional",), ("top_beam",)),
        Part("frame_beam_ind", "Top beam, anodised extrusion + steel",
             30000, 1, ("industrial",), ("top_beam",)),
        Part("frame_feet_proto", "Base feet pair, plywood",
             3000, 1, ("prototype",), ("foot_left", "foot_right")),
        Part("frame_feet_pro", "Base feet pair, extrusion + end plates",
             9000, 1, ("professional",), ("foot_left", "foot_right")),
        Part("frame_feet_ind", "Base feet pair, steel plate",
             20000, 1, ("industrial",), ("foot_left", "foot_right")),
        # Carriage + spool + release.
        Part("carriage_proto", "Carriage block, plywood + bushings",
             4500, 1, ("prototype",), ("carriage",)),
        Part("carriage_pro", "Carriage, extrusion + linear rail",
             22000, 1, ("professional",), ("carriage",)),
        Part("carriage_ind", "Carriage, machined + encoded drive",
             55000, 1, ("industrial",), ("carriage",)),
        Part("spool_proto", "Spool drum, 3D-printed PLA",
             2500, 1, ("prototype",), ("spool_drum",)),
        Part("spool_pro", "Spool drum, aluminium",
             8000, 1, ("professional",), ("spool_drum",)),
        Part("spool_ind", "Spool drum, steel + bearing",
             18000, 1, ("industrial",), ("spool_drum",)),
        Part("release_proto", "Release servo, SG90-class",
             4500, 1, ("prototype",), ("release_gate",)),
        Part("release_pro", "Release stepper + lead screw",
             18000, 1, ("professional",), ("release_gate",)),
        Part("release_ind", "Release, encoded motor",
             45000, 1, ("industrial",), ("release_gate",)),
        # Sensing + control + stop.
        Part("sensor_proto", "Timing camera, USB webcam",
             12000, 1, ("prototype",), ("sensor_bracket",)),
        Part("sensor_pro", "Timing sensor, optical fork",
             9500, 1, ("professional",), ("sensor_bracket",)),
        Part("sensor_ind", "Timing sensors, redundant pair",
             28000, 1, ("industrial",), ("sensor_bracket",)),
        Part("controller_proto", "Controller board, Arduino-class",
             15000, 1, ("prototype",), (),
             consumable="controller-board"),
        Part("controller_pro", "Controller board, microcontroller",
             28000, 1, ("professional",), (),
             consumable="controller-board"),
        Part("controller_ind", "Controller + safety relay",
             65000, 1, ("industrial",), (),
             consumable="controller-board"),
        Part("estop_proto", "Stop panel, latching switch + printed plate",
             6500, 1, ("prototype",), (),
             consumable="estop-panel"),
        Part("estop_pro", "Stop panel, enclosed",
             18000, 1, ("professional",), (),
             consumable="estop-panel"),
        Part("estop_ind", "Stop panel + safety relay",
             42000, 1, ("industrial",), (),
             consumable="estop-panel"),
        # Shared consumables (all tiers).
        Part("fasteners", "Fasteners kit (bolts, nuts, brackets)",
             5000, 1, TIERS, (), "fasteners-kit"),
        Part("suspension_line", "Suspension line, braided, 10 m",
             1500, 1, TIERS, (), "suspension-line"),
        Part("printed_scale", "Printed scale + labels",
             2000, 1, TIERS, (), "printed-scale"),
    ] + _apparatus_parts() + _robot_parts()


def _apparatus_key(name: str) -> str:
    """One apparatus item's key: its template name, lower-cased
    and whitespace-normalised, so "Burette" and "burette" price
    the same line."""
    return " ".join(str(name).strip().lower().split())


# Apparatus prices (editable estimates, NGN): one row per
# template apparatus item -- (key, line name, prices). A
# three-price row varies by tier, shaped by the template's own
# ``machine_design_hint.bom_tiers`` descriptions (a hand-worked
# burette tap at prototype, a servo-gate tap at professional,
# motorised refill at industrial); a single price is the same
# item at every tier (a white tile is a white tile). Items
# shared by practicals (retort stand, metre rule, marker disc)
# appear once and price identically everywhere.
_APPARATUS_PRICES: tuple[tuple[str, str, tuple[float, float, float] | float], ...] = (
    # Pendulum.
    ("retort stand with clamp", "Retort stand with clamp", 12000),
    ("split cork", "Split cork", 1000),
    ("thread", "Thread, inextensible, 1.2 m", 1500),
    ("pendulum bob", "Pendulum bob, painted high-contrast",
     (6000, 10000, 18000)),
    ("metre rule", "Metre rule", 2500),
    ("stopwatch", "Stopwatch", 8000),
    # Hooke's law.
    ("spiral spring", "Spiral spring, steel, with pointer",
     (6000, 12000, 25000)),
    ("slotted masses with hanger", "Slotted masses with hanger, 5 x 100 g",
     (15000, 25000, 45000)),
    ("marker disc", "Marker disc, painted high-contrast", 1500),
    # Moments.
    ("pivot wedge", "Pivot wedge, knife-edge",
     (4000, 8000, 18000)),
    ("known mass", "Known mass, 100 g, stamped", 5000),
    ("unknown mass", "Unknown mass with hanging loop", 4000),
    ("thread loops", "Thread loops for hanging masses, pair", 1000),
    # Titration.
    ("burette", "Burette, 50 cm3, graduated to 0.1 cm3",
     (9000, 32000, 65000)),
    ("pipette", "Pipette, 25 cm3, with pipette filler",
     (7000, 15000, 30000)),
    ("conical flask", "Conical flask, 250 cm3", 3500),
    ("white tile", "White tile", 1500),
    ("standard hydrochloric acid",
     "Standard hydrochloric acid, 0.100 mol/dm3, 500 cm3", 6000),
    ("sodium hydroxide solution",
     "Sodium hydroxide solution, 500 cm3", 5000),
    ("phenolphthalein indicator", "Phenolphthalein indicator, 25 cm3",
     4000),
    ("wash bottle", "Wash bottle, distilled water", 2000),
    # Electrolysis.
    ("electrolytic cell (beaker)", "Electrolytic cell, glass beaker 250 cm3",
     4000),
    ("copper(ii) sulfate solution",
     "Copper(II) sulfate solution, 1.0 mol/dm3, 500 cm3", 6000),
    ("copper anode", "Copper anode rod", (5000, 8000, 12000)),
    ("copper cathode", "Copper cathode rod, cleaned",
     (5000, 8000, 12000)),
    ("dc power supply", "DC power supply, 0-12 V, with ammeter",
     (25000, 55000, 120000)),
    ("connecting leads with crocodile clips",
     "Connecting leads with crocodile clips, set of 4", 3000),
    ("balance", "Balance, to 0.01 g", (18000, 35000, 80000)),
    ("stop clock", "Stop clock", 4000),
)


def _apparatus_parts() -> list[Part]:
    """The apparatus price list, as PartsDB entries."""
    parts: list[Part] = []
    for key, name, prices in _APPARATUS_PRICES:
        slug = _apparatus_key(key).replace(" ", "_").replace("(", "").replace(")", "").replace(",", "")
        if isinstance(prices, tuple):
            for tier, price in zip(TIERS, prices):
                parts.append(
                    Part(f"app_{slug}_{tier[:4]}", name, price, 1,
                         (tier,), (), "", _apparatus_key(key))
                )
        else:
            parts.append(
                Part(f"app_{slug}", name, prices, 1, TIERS, (), "",
                     _apparatus_key(key))
            )
    return parts


# Robot prices (editable estimates, NGN): the robot teacher as
# six priced assemblies, one row per tier, covering all 27
# named parts in :data:`mimforge.robot_model.ROBOT_PART_NAMES`
# between them -- the machine in the picture is costed whole,
# not as a gantry alone.
_ROBOT_PRICES: tuple[tuple[str, str, tuple[float, float, float], tuple[str, ...]], ...] = (
    ("base", "Robot wheeled base — deck, pedestal and wheels",
     (45000, 75000, 140000),
     ("Wheel, left", "Wheel, right", "Base deck", "Pedestal column")),
    ("torso", "Robot torso — pelvis, torso, chest panel and light",
     (25000, 40000, 70000),
     ("Pelvis", "Torso", "Chest panel", "Chest light")),
    ("head", "Robot head — neck, head, visor, eyes and antenna",
     (18000, 30000, 55000),
     ("Neck", "Head", "Visor", "Eye, left", "Eye, right", "Antenna",
      "Antenna tip")),
    ("arm", "Robot working arm — shoulder, upper arm, elbow, forearm, wrist",
     (30000, 55000, 95000),
     ("Shoulder", "Upper arm", "Elbow", "Forearm", "Wrist")),
    ("gripper", "Robot gripper — palm and two prongs",
     (12000, 20000, 35000),
     ("Gripper palm", "Gripper prong, left", "Gripper prong, right")),
    ("rest_arm", "Robot rest arm — shoulder, upper arm, forearm, hand",
     (8000, 12000, 22000),
     ("Rest arm shoulder", "Rest arm upper", "Rest arm forearm",
      "Rest arm hand")),
)


def _robot_parts() -> list[Part]:
    """The robot price list, as PartsDB entries."""
    parts: list[Part] = []
    for slug, name, prices, covered in _ROBOT_PRICES:
        for tier, price in zip(TIERS, prices):
            parts.append(
                Part(f"robot_{slug}_{tier[:4]}", name, price, 1,
                     (tier,), (), "", "", covered)
            )
    return parts


class PartsDB:
    """Editable parts database (JSON on disk, in-memory for tests)."""

    def __init__(self, parts: list[Part] | None = None):
        self.parts: dict[str, Part] = {
            p.part_id: p for p in (parts if parts is not None else default_parts())
        }

    def set_price(self, part_id: str, new_price_ngn: float) -> None:
        """Edit one price; every tier total recomputes from this DB."""
        if part_id not in self.parts:
            raise KeyError(f"unknown part: {part_id}")
        if new_price_ngn < 0:
            raise ValueError("price cannot be negative")
        old = self.parts[part_id]
        self.parts[part_id] = Part(
            part_id=old.part_id,
            name=old.name,
            unit_price_ngn=float(new_price_ngn),
            quantity=old.quantity,
            tiers=old.tiers,
            cad_part_ids=old.cad_part_ids,
            consumable=old.consumable,
            apparatus_key=old.apparatus_key,
            robot_part_names=old.robot_part_names,
        )

    def to_json(self) -> str:
        return json.dumps(
            [
                {
                    "part_id": p.part_id,
                    "name": p.name,
                    "unit_price_ngn": p.unit_price_ngn,
                    "quantity": p.quantity,
                    "tiers": list(p.tiers),
                    "cad_part_ids": list(p.cad_part_ids),
                    "consumable": p.consumable,
                    "apparatus_key": p.apparatus_key,
                    "robot_part_names": list(p.robot_part_names),
                }
                for p in self.parts.values()
            ],
            indent=2,
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, text: str) -> "PartsDB":
        parts = []
        for row in json.loads(text):
            parts.append(
                Part(
                    part_id=row["part_id"],
                    name=row["name"],
                    unit_price_ngn=float(row["unit_price_ngn"]),
                    quantity=int(row.get("quantity", 1)),
                    tiers=tuple(row.get("tiers", TIERS)),
                    cad_part_ids=tuple(row.get("cad_part_ids", ())),
                    consumable=row.get("consumable", ""),
                    apparatus_key=row.get("apparatus_key", ""),
                    robot_part_names=tuple(
                        row.get("robot_part_names", ())
                    ),
                )
            )
        return cls(parts)

    def save(self, path: str | Path) -> Path:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(self.to_json(), encoding="utf-8")
        return out

    @classmethod
    def load(cls, path: str | Path) -> "PartsDB":
        return cls.from_json(Path(path).read_text(encoding="utf-8"))


def apparatus_keys_for_template(template_data: dict) -> list[str]:
    """The apparatus keys a template's own apparatus list asks
    for, in list order -- the keys :func:`generate_bom` prices.
    A template with no apparatus list asks for none."""
    practical = (template_data or {}).get("practical", {}) or {}
    keys: list[str] = []
    for item in practical.get("apparatus", []) or []:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            key = _apparatus_key(item["name"])
            if key and key not in keys:
                keys.append(key)
    return keys


def generate_bom(
    db: PartsDB,
    tier: str,
    cad_part_ids: list[str],
    apparatus_keys: list[str] | None = None,
    include_robot: bool = False,
) -> Bom:
    """Build one tier's BOM. Every line must trace to a CAD part,
    an apparatus item, robot parts or a declared consumable, and
    every CAD part must be covered by a line.

    ``apparatus_keys`` prices the template's own apparatus (the
    apparatus names, as listed in the template data) on top of
    the gantry: every requested key must have a line at this
    tier, or the BOM is refused rather than silently short.
    ``include_robot`` adds the robot teacher's priced assemblies
    (six lines covering all 27 named robot parts). With neither
    -- the historical call -- the BOM is exactly the gantry
    alone, so existing totals do not move."""
    if tier not in TIERS:
        raise ValueError(f"unknown tier: {tier!r} (expected one of {TIERS})")
    wanted_apparatus = {
        _apparatus_key(key) for key in (apparatus_keys or [])
    }
    lines: list[BomLine] = []
    covered: set[str] = set()
    covered_apparatus: set[str] = set()
    covered_robot: set[str] = set()
    for part in db.parts.values():
        if tier not in part.tiers:
            continue
        if part.apparatus_key and part.apparatus_key not in wanted_apparatus:
            continue
        if part.robot_part_names and not include_robot:
            continue
        # A CAD-traced line is priced only when its part is in
        # the design: a servo-gate or clamp machine carries no
        # spool drum or release gate, so their lines leave the
        # BOM with the parts (a line covering several parts
        # stays while any of its parts is in the design).
        if part.cad_part_ids and not (
            set(part.cad_part_ids) & set(cad_part_ids)
        ):
            continue
        trace = part.trace()
        if trace == "untraced":
            raise ValueError(f"part {part.part_id} has no trace (no CAD part, no apparatus item, no robot parts, no consumable)")
        covered.update(part.cad_part_ids)
        if part.apparatus_key:
            covered_apparatus.add(part.apparatus_key)
        covered_robot.update(part.robot_part_names)
        lines.append(
            BomLine(
                part_id=part.part_id,
                name=part.name,
                quantity=part.quantity,
                unit_price_ngn=part.unit_price_ngn,
                line_total_ngn=part.unit_price_ngn * part.quantity,
                trace=trace,
            )
        )
    missing = [cid for cid in cad_part_ids if cid not in covered]
    if missing:
        raise ValueError(f"CAD parts with no BOM line for tier {tier}: {missing}")
    missing_apparatus = sorted(wanted_apparatus - covered_apparatus)
    if missing_apparatus:
        raise ValueError(
            f"apparatus items with no BOM line for tier {tier}: "
            f"{missing_apparatus}"
        )
    if include_robot:
        from .robot_model import ROBOT_PART_NAMES

        missing_robot = [
            name for name in ROBOT_PART_NAMES if name not in covered_robot
        ]
        if missing_robot:
            raise ValueError(
                f"robot parts with no BOM line for tier {tier}: "
                f"{missing_robot}"
            )
    return Bom(tier=tier, lines=sorted(lines, key=lambda line: line.part_id))
