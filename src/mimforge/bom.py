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
    #: For an apparatus line sold as a set (a pack of four
    #: optical pins, a pair of thread loops, the set of five
    #: density solids): how many apparatus items one purchase
    #: covers. The requested apparatus quantity buys whole
    #: sets, rounding up -- five pins buy two packs of four.
    #: 1 (the default) prices each item singly, so a request
    #: for two beakers buys two beakers.
    apparatus_covers_quantity: int = 1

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
    #: The apparatus key this line prices, when it prices
    #: apparatus (else ""). Renderers key apparatus steps and
    #: drawings off this, not off the display name.
    apparatus_key: str = ""
    #: How many apparatus items the template asked for, when
    #: this line prices apparatus. For a set line this differs
    #: from ``quantity`` (one pack of four pins: quantity 1,
    #: apparatus_quantity 4); for a singly-priced line the two
    #: agree (two beakers: 2 and 2).
    apparatus_quantity: int = 0
    #: "priced", or "unpriced" for generated-practical
    #: apparatus with no price in the database: such a line
    #: carries zero prices, is named price-to-confirm, and is
    #: excluded from the total -- never silently free.
    price_status: str = "priced"
    #: Plain-words note a renderer shows beside the line
    #: (the price-to-confirm wording for unpriced lines).
    note: str = ""

    @property
    def is_unpriced(self) -> bool:
        return self.price_status == "unpriced"


@dataclass
class Bom:
    tier: str
    lines: list[BomLine] = field(default_factory=list)

    @property
    def total_ngn(self) -> float:
        """The priced total. Unpriced generated apparatus
        lines contribute nothing and are named in
        :attr:`total_note`; the total never pretends to
        include them."""
        return sum(line.line_total_ngn for line in self.lines)

    @property
    def priced_total_ngn(self) -> float:
        """Alias of :attr:`total_ngn`, named for renderers
        that must label the figure as priced-items-only."""
        return self.total_ngn

    @property
    def unpriced_lines(self) -> list[BomLine]:
        return [line for line in self.lines if line.is_unpriced]

    @property
    def unpriced_apparatus(self) -> list[str]:
        """The apparatus keys with no price, in line order."""
        return [line.apparatus_key for line in self.unpriced_lines]

    @property
    def is_provisional(self) -> bool:
        """True when the total excludes unpriced apparatus
        and must be labelled provisional / price-to-confirm."""
        return bool(self.unpriced_lines)

    @property
    def total_note(self) -> str:
        """The plain-words label that must travel with the
        total: empty for a fully priced BOM, else the
        exclusion stated with the items named."""
        unpriced = self.unpriced_lines
        if not unpriced:
            return ""
        names = ", ".join(
            line.apparatus_key or line.name for line in unpriced
        )
        count = len(unpriced)
        noun = "item" if count == 1 else "items"
        return (
            f"Total excludes {count} unpriced apparatus {noun} "
            f"({names}) — price to confirm."
        )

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
                "apparatus_key": line.apparatus_key,
                "apparatus_quantity": line.apparatus_quantity,
                "price_status": line.price_status,
                "note": line.note,
            }
            for line in bom.lines
        ],
        "total_ngn": bom.total_ngn,
        # The provisional-total metadata, so a stored package
        # or a blueprint table can label the total honestly
        # without recomputing which lines were unpriced.
        "priced_total_ngn": bom.priced_total_ngn,
        "is_provisional": bom.is_provisional,
        "unpriced_apparatus": bom.unpriced_apparatus,
        "total_note": bom.total_note,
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
# template apparatus item -- (key, line name, prices) or
# (key, line name, prices, covers). A three-price row varies
# by tier, shaped by the template's own
# ``machine_design_hint.bom_tiers`` descriptions (a hand-worked
# burette tap at prototype, a servo-gate tap at professional,
# motorised refill at industrial); a single price is the same
# item at every tier (a white tile is a white tile). Items
# shared by practicals (retort stand, metre rule, marker disc)
# appear once and price identically everywhere. ``covers``
# (default 1) is how many apparatus items one purchase covers
# for a set line -- a pair of thread loops, a pack of four
# optical pins, the density set of five solids -- so the
# template's quantity buys whole sets instead of pricing a
# set once per item in it.
_APPARATUS_PRICES: tuple[tuple, ...] = (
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
    ("thread loops", "Thread loops for hanging masses, pair", 1000, 2),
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
    # Density and upthrust. The retort stand, thread and
    # marker disc are already priced above and shared. The
    # five solids S1-S5 are one set line covering quantity 5:
    # S3 is the slotted mass priced on its own line, so the
    # set price covers the other four solids and their loops
    # -- the machine is never charged twice for S3. Water and
    # liquid L are consumables: priced, bought, not fitted.
    ("spring balance",
     "Spring balance, 0-5 N graduated in 0.05 N", 8000),
    ("slotted mass",
     "Slotted mass, steel solid S3 about 400 g, with hanging loop",
     5000),
    ("solid s",
     "Solids S1-S5 with hanging loops, set of five "
     "(S3 is the slotted mass above; this price covers the "
     "other four)", 16000, 5),
    ("beaker", "Beaker, 1000 cm3, each", 5000),
    ("water",
     "Water, clean, enough to immerse the solid (consumable)",
     1000),
    ("liquid l",
     "Liquid L, labelled, enough to immerse the solid "
     "(consumable; identity not stated in the practical)",
     4000),
    # Optics: refraction through a glass block. The pins are
    # one pack covering quantity 4 (P1-P4); the paper and the
    # pencil are consumables: priced, bought, not fitted.
    ("glass block",
     "Glass block, rectangular with polished faces", 15000),
    ("optical pins",
     "Optical pins P1-P4 with high-contrast heads, pack of four",
     2000, 4),
    ("white paper",
     "White paper, plain sheets, small pack (consumable)", 500),
    ("ruler", "Ruler, 30 cm", 1000),
    ("protractor", "Protractor", 800),
    ("pencil", "Pencil, sharp (consumable)", 300),
)


def _apparatus_parts() -> list[Part]:
    """The apparatus price list, as PartsDB entries."""
    parts: list[Part] = []
    for row in _APPARATUS_PRICES:
        key, name, prices = row[0], row[1], row[2]
        covers = int(row[3]) if len(row) > 3 else 1
        slug = _apparatus_key(key).replace(" ", "_").replace("(", "").replace(")", "").replace(",", "")
        if isinstance(prices, tuple):
            for tier, price in zip(TIERS, prices):
                parts.append(
                    Part(f"app_{slug}_{tier[:4]}", name, price, 1,
                         (tier,), (), "", _apparatus_key(key), (),
                         covers)
                )
        else:
            parts.append(
                Part(f"app_{slug}", name, prices, 1, TIERS, (), "",
                     _apparatus_key(key), (), covers)
            )
    return parts


# Robot prices (editable estimates, NGN): the robot teacher as
# ten priced assemblies, one row per tier, covering all 45
# named parts in :data:`mimforge.robot_model.ROBOT_PART_NAMES`
# between them -- the machine in the picture is costed whole,
# not as a gantry alone. The battery, the pads, the actuators
# and the on-board controller are their own assemblies: they
# are the parts a builder buys separately, so they are priced
# separately, and the wheeled base no longer hides a battery
# it never contained. The gearboxes ride with the actuators
# (a joint's drive train is servo plus gearbox), and the
# servo leads ride with the controller (the board plus its
# wiring); neither changes an assembly's price -- the
# assemblies are priced whole, not per part.
_ROBOT_PRICES: tuple[tuple[str, str, tuple[float, float, float], tuple[str, ...]], ...] = (
    ("base", "Robot wheeled base — deck, pedestal and wheels",
     (45000, 75000, 140000),
     ("Wheel, left", "Wheel, right", "Base deck", "Pedestal column")),
    ("battery", "Robot battery — 12 V 7 Ah sealed lead-acid",
     (15000, 20000, 28000),
     ("Battery",)),
    ("pads", "Robot stabiliser pads — four aluminium outriggers",
     (12000, 18000, 30000),
     ("Stabiliser pad, front left", "Stabiliser pad, front right",
      "Stabiliser pad, rear left", "Stabiliser pad, rear right")),
    ("actuators", "Robot actuators — four joint servos, two drive motors",
     (35000, 55000, 90000),
     ("Shoulder servo", "Elbow servo", "Wrist servo",
      "Gripper servo", "Drive motor, left", "Drive motor, right",
      "Gearbox, shoulder", "Gearbox, elbow", "Gearbox, wrist")),
    ("controller", "Robot controller — on-board board on the torso rear",
     (20000, 30000, 45000),
     ("Robot controller", "Cable, torso", "Cable, upper arm",
      "Cable, forearm")),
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
            apparatus_covers_quantity=old.apparatus_covers_quantity,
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
                    "apparatus_covers_quantity": p.apparatus_covers_quantity,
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
                    apparatus_covers_quantity=int(
                        row.get("apparatus_covers_quantity", 1) or 1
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


def _apparatus_quantity(value: object) -> int:
    """One apparatus item's quantity as a positive count.
    Template data is data: a missing, non-numeric or
    non-positive quantity is one item, never a crash and
    never zero items silently dropped."""
    if isinstance(value, bool):
        return 1
    if isinstance(value, (int, float)):
        return max(1, int(round(value)))
    return 1


def apparatus_items_for_template(template_data: dict) -> list[dict]:
    """The template's apparatus as priced items, in list
    order: ``{name, key, quantity, consumable}`` per distinct
    apparatus key. A repeated entry adds its quantity to the
    first (two beaker entries are two beakers); a stated
    quantity is honoured (two beakers, five solids, four
    pins). This is the quantity-aware form of
    :func:`apparatus_keys_for_template`, which stays as the
    unique-keys view existing callers use."""
    practical = (template_data or {}).get("practical", {}) or {}
    items: list[dict] = []
    by_key: dict[str, dict] = {}
    for item in practical.get("apparatus", []) or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        key = _apparatus_key(name)
        if not key:
            continue
        quantity = _apparatus_quantity(item.get("quantity", 1))
        if key in by_key:
            by_key[key]["quantity"] += quantity
            by_key[key]["consumable"] = bool(
                by_key[key]["consumable"] or item.get("consumable")
            )
            continue
        entry = {
            "name": name.strip(),
            "key": key,
            "quantity": quantity,
            "consumable": bool(item.get("consumable")),
        }
        by_key[key] = entry
        items.append(entry)
    return items


def apparatus_keys_for_template(template_data: dict) -> list[str]:
    """The apparatus keys a template's own apparatus list asks
    for, in list order -- the keys :func:`generate_bom` prices.
    A template with no apparatus list asks for none. Quantities
    live in :func:`apparatus_items_for_template`; this view is
    unique keys only, exactly as before."""
    return [item["key"] for item in apparatus_items_for_template(template_data)]


def apparatus_quantities_for_template(
    template_data: dict,
) -> dict[str, int]:
    """Apparatus key -> requested quantity for one template,
    the ``apparatus_quantities`` mapping :func:`generate_bom`
    prices."""
    return {
        item["key"]: item["quantity"]
        for item in apparatus_items_for_template(template_data)
    }


def generate_bom(
    db: PartsDB,
    tier: str,
    cad_part_ids: list[str],
    apparatus_keys: list[str] | None = None,
    include_robot: bool = False,
    apparatus_quantities: dict[str, int] | None = None,
    allow_unpriced_apparatus: bool = False,
    apparatus_names: dict[str, str] | None = None,
) -> Bom:
    """Build one tier's BOM. Every line must trace to a CAD part,
    an apparatus item, robot parts or a declared consumable, and
    every CAD part must be covered by a line.

    ``apparatus_keys`` prices the template's own apparatus (the
    apparatus names, as listed in the template data) on top of
    the gantry: every requested key must have a line at this
    tier, or the BOM is refused rather than silently short.
    Quantities: a key repeated in ``apparatus_keys`` asks for
    that many items, and ``apparatus_quantities`` (key ->
    count, the form :func:`apparatus_quantities_for_template`
    returns) states counts directly and wins over repeats.
    A singly-priced item multiplies (two beakers cost twice
    one beaker); a set line buys whole sets, rounding up
    (four optical pins buy one pack of four, five buy two).
    With no quantities stated every item is one, exactly as
    before, so existing totals do not move -- the moments
    thread loops, a pair covering quantity 2, still price
    once.

    ``allow_unpriced_apparatus`` is for generated practicals
    only, whose apparatus is arbitrary (seen in a video,
    teacher to confirm): an apparatus key with no price in
    the database becomes a clearly labelled price-to-confirm
    line at zero, excluded from the total, with the exclusion
    stated in :attr:`Bom.total_note` -- the BOM is provisional
    rather than refused, and no price is invented for an item
    nobody has priced. Known templates never pass it: their
    missing price stays a refusal. ``apparatus_names`` gives
    the display name for such a line (the template's own
    words); without it the key is shown.

    ``include_robot`` adds the robot teacher's priced assemblies
    (ten lines covering all 39 named robot parts). With neither
    apparatus nor robot -- the historical call -- the BOM is
    exactly the gantry alone, so existing totals do not move."""
    if tier not in TIERS:
        raise ValueError(f"unknown tier: {tier!r} (expected one of {TIERS})")
    wanted: dict[str, int] = {}
    for key in apparatus_keys or []:
        normalised = _apparatus_key(key)
        if normalised:
            wanted[normalised] = wanted.get(normalised, 0) + 1
    for key, quantity in (apparatus_quantities or {}).items():
        normalised = _apparatus_key(key)
        if not normalised:
            continue
        if (
            isinstance(quantity, bool)
            or not isinstance(quantity, (int, float))
            or int(quantity) != quantity
            or quantity < 1
        ):
            raise ValueError(
                f"apparatus quantity for {normalised!r} must be a "
                f"positive whole number, got {quantity!r}"
            )
        wanted[normalised] = int(quantity)
    display_names = {
        _apparatus_key(key): str(name).strip()
        for key, name in (apparatus_names or {}).items()
        if str(name).strip()
    }
    lines: list[BomLine] = []
    covered: set[str] = set()
    covered_apparatus: set[str] = set()
    covered_robot: set[str] = set()
    for part in db.parts.values():
        if tier not in part.tiers:
            continue
        if part.apparatus_key and part.apparatus_key not in wanted:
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
        covered_robot.update(part.robot_part_names)
        if part.apparatus_key:
            covered_apparatus.add(part.apparatus_key)
            requested = wanted[part.apparatus_key]
            covers = max(1, int(part.apparatus_covers_quantity or 1))
            sets = -(-requested // covers)  # whole sets, rounding up
            quantity = part.quantity * sets
            lines.append(
                BomLine(
                    part_id=part.part_id,
                    name=part.name,
                    quantity=quantity,
                    unit_price_ngn=part.unit_price_ngn,
                    line_total_ngn=part.unit_price_ngn * quantity,
                    trace=trace,
                    apparatus_key=part.apparatus_key,
                    apparatus_quantity=requested,
                )
            )
        else:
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
    missing_apparatus = sorted(set(wanted) - covered_apparatus)
    if missing_apparatus and not allow_unpriced_apparatus:
        raise ValueError(
            f"apparatus items with no BOM line for tier {tier}: "
            f"{missing_apparatus}"
        )
    for key in missing_apparatus:
        # Generated apparatus nobody has priced: listed, named
        # price-to-confirm, excluded from the total. The slug
        # keeps the line id stable for renderers and storage.
        slug = key.replace(" ", "_").replace("(", "").replace(")", "").replace(",", "")
        display = display_names.get(key) or key
        lines.append(
            BomLine(
                part_id=f"app_unpriced_{slug}",
                name=f"{display} — price to confirm (unpriced apparatus)",
                quantity=wanted[key],
                unit_price_ngn=0.0,
                line_total_ngn=0.0,
                trace=f"apparatus:{key}",
                apparatus_key=key,
                apparatus_quantity=wanted[key],
                price_status="unpriced",
                note=(
                    "No price in the parts database for this "
                    "generated apparatus item — price to confirm; "
                    "excluded from the total."
                ),
            )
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


def generate_bom_for_template(
    db: PartsDB,
    tier: str,
    cad_part_ids: list[str],
    template_data: dict | None,
    include_robot: bool = False,
) -> Bom:
    """One tier's BOM for a whole template: its apparatus at
    its stated quantities, plus the gantry (and the robot
    when asked). This is the call blueprint / dossier /
    assembly renderers should make, so quantity and
    generated-practical handling can never drift between
    surfaces: a generated practical's unpriced apparatus
    becomes price-to-confirm lines with a provisional total,
    while a library template's missing price is refused, as
    strict as ever. With no template data the BOM is the
    gantry alone, exactly the historical call."""
    if not template_data:
        return generate_bom(
            db, tier, cad_part_ids, include_robot=include_robot
        )
    from .design import is_generated_template

    items = apparatus_items_for_template(template_data)
    return generate_bom(
        db,
        tier,
        cad_part_ids,
        apparatus_keys=[item["key"] for item in items],
        include_robot=include_robot,
        apparatus_quantities={
            item["key"]: item["quantity"] for item in items
        },
        allow_unpriced_apparatus=is_generated_template(template_data),
        apparatus_names={item["key"]: item["name"] for item in items},
    )
