"""Step-by-step coupling (next-stage plan, Stage 3): the BUILD IT
sequence, generated from the design itself.

The sequence is *generated*, not authored: the platform assembly
table in :mod:`mimforge.design` says in what order the designed
parts are fitted, how each travels into place, what must already
stand before it, and what fastens it; the parts database
(:mod:`mimforge.bom`) says what each step's materials are called
and what they cost in the selected tier. Change the design or a
price and the sequence's cards follow, because nothing here is a
second copy of that data.

Buildability is proved, not assumed: :func:`validate_assembly`
walks the sequence in order and refuses a table in which a part
is fitted before the parts it stands on. Every designed part
appears exactly once -- a part the table forgot fails the build
here, in tests, and in the Gate v2 probe, never silently in the
player.

Narration reuses the Stage 2 speech layer: the steps are shimmed
through a lesson package so the coupling sequence is rendered by
the same engines, with the same per-step fallback and the same
plain-words voice labels, at BUILD IT open time.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Optional

from .bom import (
    Bom,
    BomLine,
    PartsDB,
    _apparatus_key,
    generate_bom_for_template,
)
from .design import (
    APPROACH_TEXT,
    ASSEMBLY_TABLE,
    AssemblyEntry,
    GantryDesign,
    GantryParameters,
    build_gantry,
    template_has_no_suspended_load,
)

__all__ = [
    "AssemblyPlan",
    "AssemblyStep",
    "build_assembly_plan",
    "narrate_assembly_steps",
    "validate_assembly",
]


def _money(value: float) -> str:
    return f"₦{value:,.0f}"


# ------------------------------------------------------------------ steps


@dataclass
class AssemblyStep:
    """One coupling step: one designed part, fitted once.

    ``bom_lines`` are the selected tier's purchasable lines that
    ARE this part (traced through the BOM's CAD part ids);
    ``fastener_lines`` are the consumable lines that fasten it,
    with ``fastener_count`` pieces used at this step. A line that
    covers several designed parts (a pair sold as one line) is
    listed on each of its parts' steps and marked ``shared`` --
    it is still one purchase, and the plan's total is always the
    tier BOM's own total, never a sum over steps.
    """

    index: int  # 1-based, in fitting order
    total: int
    part_id: str
    part_name: str
    action: str
    approach: str
    approach_text: str
    requires: tuple[str, ...] = ()
    fastener_count: int = 0
    bom_lines: list[BomLine] = field(default_factory=list)
    fastener_lines: list[BomLine] = field(default_factory=list)
    shared: bool = False
    audio: object = None  # speech.StepAudio once narrated

    @property
    def need_text(self) -> str:
        """The step's shopping line: what the builder picks up
        before starting this step, with the tier's prices."""
        items: list[str] = []
        for line in self.bom_lines:
            if line.is_unpriced:
                # Generated apparatus nobody has priced: the
                # step still fits it, but no ₦0 "price" is
                # ever shown as if it were free.
                display = line.name.split(" — price to confirm")[0]
                items.append(
                    f"{display} ×{line.quantity} — price to "
                    "confirm (excluded from the total)"
                )
                continue
            note = " (one purchase covers both)" if self.shared else ""
            items.append(
                f"{line.name} ×{line.quantity} — {_money(line.line_total_ngn)}{note}"
            )
        for line in self.fastener_lines:
            items.append(
                f"{line.name} — use {self.fastener_count} pieces "
                f"(kit {_money(line.line_total_ngn)}, shared across steps)"
            )
        return "; ".join(items) if items else "nothing to buy — it is already on the bench"

    @property
    def text(self) -> str:
        """The full step instruction, in the plan's pattern."""
        return (
            f"Step {self.index} of {self.total}: {self.action}. "
            f"You need: {self.need_text}."
        )

    @property
    def narration(self) -> str:
        """What the voice reads for this step: the instruction,
        with the approach named so a builder listening with their
        hands full hears how the part travels."""
        return (
            f"Step {self.index} of {self.total}. {self.action}. "
            f"The part is {self.approach_text}. "
            f"You need: {self.need_text}."
        )

    @property
    def lines_total_ngn(self) -> float:
        """This step's own materials at the tier's prices (the
        fasteners kit is a shared purchase and is not summed in --
        it is priced on the card as a kit, once)."""
        return sum(line.line_total_ngn for line in self.bom_lines)


@dataclass
class AssemblyPlan:
    """A whole coupling sequence for one design at one tier."""

    params: GantryParameters
    tier: str
    steps: list[AssemblyStep] = field(default_factory=list)
    bom: Optional[Bom] = None

    @property
    def total_ngn(self) -> float:
        """The build's materials total: the tier BOM's own total
        (a shared line is one purchase, counted once). For a
        generated practical this is the priced total only;
        :attr:`total_note` states what it excludes."""
        return self.bom.total_ngn if self.bom is not None else 0.0

    @property
    def is_provisional(self) -> bool:
        """True when the total excludes unpriced generated
        apparatus and must be labelled price-to-confirm."""
        return bool(self.bom is not None and self.bom.is_provisional)

    @property
    def total_note(self) -> str:
        """The label that must travel with :attr:`total_ngn`:
        empty when fully priced, else the BOM's own exclusion
        note naming the unpriced apparatus."""
        return self.bom.total_note if self.bom is not None else ""

    def step_for_part(self, part_id: str) -> AssemblyStep:
        for step in self.steps:
            if step.part_id == part_id:
                return step
        raise KeyError(f"no assembly step for part {part_id!r}")


# -------------------------------------------------------------- validation


def validate_assembly(
    design: GantryDesign,
    table: tuple[AssemblyEntry, ...] = ASSEMBLY_TABLE,
) -> None:
    """Prove a table against a built design: every designed part
    appears exactly once, orders are 1..N in fitting order, every
    approach is one the views can animate, and the sequence is
    buildable -- a part is never fitted before the parts it
    requires. Raises ValueError naming the first defect found."""
    part_ids = design.part_ids
    seen: list[str] = []
    for entry in table:
        if entry.part_id in seen:
            raise ValueError(f"assembly table fits {entry.part_id!r} twice")
        seen.append(entry.part_id)
    missing = [pid for pid in part_ids if pid not in seen]
    if missing:
        raise ValueError(f"assembly table never fits: {missing}")
    extra = [pid for pid in seen if pid not in part_ids]
    if extra:
        raise ValueError(f"assembly table fits parts the design lacks: {extra}")
    ordered = sorted(table, key=lambda e: e.order)
    if [e.order for e in ordered] != list(range(1, len(table) + 1)):
        raise ValueError("assembly orders must run 1..N with no gaps")
    placed: set[str] = set()
    for entry in ordered:
        if entry.approach not in APPROACH_TEXT:
            raise ValueError(
                f"part {entry.part_id!r}: unknown approach {entry.approach!r}"
            )
        unmet = [req for req in entry.requires if req not in placed]
        if unmet:
            raise ValueError(
                f"part {entry.part_id!r} is fitted before its supports: {unmet}"
            )
        placed.add(entry.part_id)


# -------------------------------------------------------------- generation


def build_assembly_plan(
    params: GantryParameters,
    tier: str,
    db: PartsDB | None = None,
    design: GantryDesign | None = None,
    template_data: dict | None = None,
    end_effector: str | None = None,
    include_suspended_load: bool = True,
) -> AssemblyPlan:
    """Generate the coupling sequence for one design at one tier.

    The step for a part carries the tier's BOM lines traced to
    that part (so a tier switch re-prices every card from the
    same database the Design panel reads), and the consumable
    lines the table says fasten it. With ``template_data`` the
    sequence is practical-aware: the gantry coupling steps
    keep their structure, and the practical's own fitted
    apparatus follows as further steps, in the order the
    template's steps first use each item, each carrying its own
    tier BOM lines at the template's stated quantities -- so a
    titration build fits the burette, an electrolysis build
    fits the cell and its electrodes, a density build fits the
    spring balance and both beakers, and an optics build fits
    the glass block and the pack of four pins. Consumables
    (water, liquid L, white paper, a pencil, reagents, and
    anything a generated practical marks consumable) are
    priced in the BOM but take no coupling step: they are
    bought, not fitted. A generated practical's unpriced
    apparatus still takes its step, carrying a
    price-to-confirm line excluded from the total, so the
    sequence never crashes on apparatus nobody has priced
    yet. The plan's total is then the tier BOM's own total
    for the whole machine (gantry + apparatus + robot);
    without template data the plan is exactly the gantry
    alone, as before.

    ``end_effector`` is the fitted hardware's own: when the
    design carries a servo gate or a clamp instead of the spool
    drum and release gate (see :func:`mimforge.design.
    build_gantry`), the coupling sequence drops those two steps
    and renumbers the rest 1..N -- a titration build never fits
    a spool drum. With no end effector stated the sequence is
    exactly the nine gantry steps, as before.

    ``include_suspended_load`` is False for a machine whose
    practical hangs no suspended load: the spool drum and
    release gate steps leave the sequence with the parts, so a
    Hooke build never fits a pendulum release mechanism. True
    (the default) keeps the pendulum sequence exactly as
    before. Density, optics and generated practicals hang no
    suspended load by their own template data (see
    :func:`mimforge.design.template_has_no_suspended_load`):
    for those, the template wins over a generic caller flag
    and no spool step appears -- a mass hanger or gripper
    effector does not reintroduce one -- unless the design
    hint explicitly states the spool hardware. A
    caller-supplied ``design`` already carries its own parts,
    so the flag only shapes the gantry built here."""
    if template_has_no_suspended_load(template_data):
        include_suspended_load = False
    design = (
        design
        if design is not None
        else build_gantry(
            params, end_effector=end_effector,
            include_suspended_load=include_suspended_load,
        )
    )
    ordered = tuple(
        dataclasses.replace(entry, order=index + 1)
        for index, entry in enumerate(
            sorted(
                (
                    entry
                    for entry in ASSEMBLY_TABLE
                    if entry.part_id in set(design.part_ids)
                ),
                key=lambda e: e.order,
            )
        )
    )
    validate_assembly(design, table=ordered)
    db = db if db is not None else PartsDB()
    bom = generate_bom_for_template(
        db,
        tier,
        design.part_ids,
        template_data,
        include_robot=template_data is not None,
    )
    by_part: dict[str, list[BomLine]] = {}
    by_apparatus: dict[str, list[BomLine]] = {}
    for line in bom.lines:
        traced = _line_cad_parts(db, line)
        for cad_id in traced:
            by_part.setdefault(cad_id, []).append(line)
        # The line's own apparatus key, not the parts DB's:
        # an unpriced generated line has no DB entry, and its
        # step must still carry it.
        if line.apparatus_key:
            by_apparatus.setdefault(line.apparatus_key, []).append(line)
    by_id = {line.part_id: line for line in bom.lines}
    names = {part.part_id: part.name for part in design.parts}
    fitted = _fitted_apparatus(template_data)
    fitted.sort(
        key=lambda item: _apparatus_step_order(
            template_data, str(item.get("name", ""))
        )
    )
    total = len(ordered) + len(fitted)
    steps: list[AssemblyStep] = []
    for entry in ordered:
        lines = list(by_part.get(entry.part_id, []))
        shared = any(len(_line_cad_parts(db, line)) > 1 for line in lines)
        fastener_lines = [
            by_id[fid] for fid in entry.fastener_bom_ids if fid in by_id
        ]
        steps.append(
            AssemblyStep(
                index=entry.order,
                total=total,
                part_id=entry.part_id,
                part_name=names.get(entry.part_id, entry.part_id),
                action=entry.action,
                approach=entry.approach,
                approach_text=APPROACH_TEXT[entry.approach],
                requires=tuple(entry.requires),
                fastener_count=entry.fastener_count,
                bom_lines=lines,
                fastener_lines=fastener_lines,
                shared=shared,
            )
        )
    for position, item in enumerate(fitted):
        name = str(item.get("name", ""))
        key = _apparatus_key(name)
        steps.append(
            AssemblyStep(
                index=len(ordered) + position + 1,
                total=total,
                part_id=f"apparatus:{key}",
                part_name=name,
                action=_apparatus_action(template_data, item),
                approach="lower",
                approach_text=APPROACH_TEXT["lower"],
                bom_lines=list(by_apparatus.get(key, [])),
            )
        )
    return AssemblyPlan(params=params, tier=tier, steps=steps, bom=bom)


# Apparatus that is bought, not fitted, takes no coupling
# step (it still takes a BOM line): reagents and solutions,
# the density liquids, and the optics paper and pencil. An
# item the template itself marks ``consumable`` -- generated
# practicals mark their materials so -- is never fitted,
# whatever it is called. The name match is careful: exact
# keys for the liquids and stationery (a "beaker of water"
# is still a beaker to fit, and a wash bottle is fitted),
# word matches only for reagent vocabulary that never names
# hardware.
_NON_FITTED_KEYS = frozenset({
    "water",
    "distilled water",
    "liquid l",
    "white paper",
    "paper",
    "pencil",
})
_NON_FITTED_WORDS = (
    "acid", "alkali", "solution", "indicator", "sulfate",
    "reagent",
)


def _is_consumable_apparatus(item: dict) -> bool:
    """Whether one apparatus item is a consumable: marked so
    by the template, or named as a liquid / reagent /
    stationery consumable. Consumables are priced in the BOM
    and never fitted as a coupling step."""
    if item.get("consumable"):
        return True
    name = item.get("name")
    if not isinstance(name, str):
        return False
    if _apparatus_key(name) in _NON_FITTED_KEYS:
        return True
    lowered = name.lower()
    return any(word in lowered for word in _NON_FITTED_WORDS)


def _fitted_apparatus(template_data: dict | None) -> list[dict]:
    """The template's apparatus items that take a build step, in
    apparatus-list order: every item except consumables. A
    repeated item fits once (its BOM line carries the
    quantity: both beakers, the pack of four pins). A template
    with no apparatus list fits nothing beyond the gantry."""
    practical = (template_data or {}).get("practical", {}) or {}
    items = []
    seen: dict[str, dict] = {}
    for item in practical.get("apparatus", []) or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        key = _apparatus_key(name)
        if key in seen:
            # A repeated entry marked consumable makes the
            # item a consumable, however the first entry read.
            if _is_consumable_apparatus(item) and seen[key] in items:
                items.remove(seen[key])
            continue
        seen[key] = item
        if _is_consumable_apparatus(item):
            continue
        items.append(item)
    return items


def _apparatus_step_order(template_data: dict | None, name: str) -> int:
    """The order of the first template step that uses this
    apparatus item -- the set-up order the build steps follow.
    An item no step names sorts after every named one."""
    steps = ((template_data or {}).get("steps") or [])
    best = None
    for step in steps:
        if not isinstance(step, dict):
            continue
        refs = step.get("apparatus_refs", []) or []
        if name in refs:
            order = step.get("order")
            if isinstance(order, (int, float)):
                best = order if best is None else min(best, order)
    return int(best) if best is not None else 10**6


def _apparatus_action(template_data: dict | None, item: dict) -> str:
    """The fitting instruction for one apparatus item: the
    template's own words from the first step that uses it, or a
    plain fitting instruction when no step names it."""
    name = str(item.get("name", ""))
    steps = ((template_data or {}).get("steps") or [])
    for step in sorted(
        (s for s in steps if isinstance(s, dict)),
        key=lambda s: s.get("order", 0),
    ):
        refs = step.get("apparatus_refs", []) or []
        if name in refs and isinstance(step.get("narration"), str):
            return step["narration"]
    specification = item.get("specification")
    detail = f" ({specification})" if isinstance(specification, str) else ""
    return f"Fit the {name}{detail} in place on the bench."


def _line_cad_parts(db: PartsDB, line: BomLine) -> tuple[str, ...]:
    """The CAD part ids a BOM line traces to (via the parts DB)."""
    part = db.parts.get(line.part_id)
    return tuple(part.cad_part_ids) if part is not None else ()


# --------------------------------------------------------------- narration


def narrate_assembly_steps(plan: AssemblyPlan, *, progress=None):
    """Render the coupling steps' voices through the Stage 2
    speech layer (preferred engine, per-step fallback, plain-words
    labels) and attach the audio to the steps. Returns the speech
    layer's report. Silent-safe exactly like a lesson: a step no
    engine can render simply stays silent and keeps its text."""
    from . import speech
    from .playback import LessonPackage, LessonStep

    shim = LessonPackage(
        title="Assembly — step-by-step coupling",
        subject="Machine assembly",
        template_id="assembly",
        steps=[
            LessonStep(
                order=step.index,
                title=step.action,
                narration=step.narration,
            )
            for step in plan.steps
        ],
    )
    report = speech.attach_narration(shim, progress=progress)
    audio_by_order = {step.order: step.audio for step in shim.steps}
    for step in plan.steps:
        step.audio = audio_by_order.get(step.index)
    return report
