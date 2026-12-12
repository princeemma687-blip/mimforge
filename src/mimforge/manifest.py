"""Capability manifest + task-plan export (plan Stage 2).

The robot instruction layer in generated form: a
:class:`CapabilityManifest` states, as data, exactly what one built
machine body can do -- its reach, its speed cap, its axes, its end
effector, the motion primitives the hardware can actually perform,
and the parameter ranges the design allows -- plus the QNX safety
reference the body runs under (priorities and heartbeat mirrored
from ``qnx/``, never invented).

A task plan is a JSON instruction list for that body. It is checked
against the manifest by :func:`validate_task_plan` before it is ever
written or packaged: a plan that commands motion the body cannot do
-- an unknown primitive, a speed over the cap, a target beyond the
reach, a parameter outside its range -- is refused with plain-words
reasons, never clamped silently (clamping would hide a teacher's
intent). :func:`export_task_plan` binds a validated plan to the exact
body it was checked against with a SHA-256 digest of the manifest.

The manifest never overrides :class:`mimforge.models.SafetyLimits`:
validation is *against* the limits. Nothing here knows what the
machine carries or which practical it serves -- those specifics live
in template data and in the design parameters it is built from.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .design import (
    PLATFORM_ID,
    GantryDesign,
    GantryParameters,
    catalogue_end_effector,
    is_generated_template,
    template_has_no_suspended_load,
    template_practical_key,
)
from .models import MachineDesign, MotionPrimitiveType, SafetyLimits

__all__ = [
    "CapabilityManifest",
    "TaskPlanError",
    "export_task_plan",
    "manifest_digest",
    "manifest_from_design",
    "task_plan_payload",
    "validate_task_plan",
]


# ------------------------------------------------------------------ qnx
# Mirrored from qnx/ (read-only here; these values are quoted, never
# invented):
#   - safety_protocol.h: MF_DEFAULT_SPEED_CAP_UM_S 250000,
#     MF_DEFAULT_HEARTBEAT_MS 100, MF_PROTOCOL_VERSION 1.
#   - main_monitor_qnx.c: the monitor runs at SCHED_FIFO priority 60.
#   - main_controller_qnx.c: HEARTBEAT_INTERVAL_MS 100, the heartbeat
#     thread runs at SCHED_FIFO 51 and the control thread at 50; the
#     resource-manager thread at 40 and the simulated-gate thread at
#     45 (start_thread call order: resmgr 40, gate 45, heartbeat 51,
#     control 50).
#   - safety_monitor.h: the heartbeat deadline is 3x the declared
#     interval (300 ms at the 100 ms default).
#   - safety_monitor.c: the latch -- first stop reason wins; only a
#     deliberate RESET clears a latched stop; a stop never
#     auto-resumes.
# Nothing else from qnx/ is needed here, so nothing else is listed.

QNX_REF: dict[str, Any] = {
    "monitor_priority": 60,
    "controller_priority": 50,
    "heartbeat_priority": 51,
    "resmgr_priority": 40,
    "simulated_gate_priority": 45,
    "heartbeat_ms": 100,
    "heartbeat_deadline_ms": 300,
    "heartbeat_deadline_rule": (
        "3x the heartbeat interval declared in HELLO"
    ),
    "latching": (
        "first stop reason wins; only a deliberate RESET clears "
        "a latched stop; a stop never auto-resumes"
    ),
    "protocol": "safety_protocol.h",
    "protocol_version": 1,
    "speed_cap_um_s": 250000,
}


# ------------------------------------------------------- allowed motion
# What the bench gantry itself can do, whatever it carries: the
# travelling carriage moves along the beam (reach / translate), the
# spool holds a suspended load still (hold), and the release gate
# lets it go (release). No other primitive is claimed for the bare
# platform: there is no gripper, cutter, heater, mixer, rotating
# stage or reader fitted, so no plan may command one.
BASE_PRIMITIVES: tuple[MotionPrimitiveType, ...] = (
    MotionPrimitiveType.REACH,
    MotionPrimitiveType.TRANSLATE,
    MotionPrimitiveType.HOLD,
    MotionPrimitiveType.RELEASE,
)

#: Extra primitives an end effector earns the body, keyed by words in
#: its name. The base set above always applies for the gantry
#: platform; these only ever add to it, and only when the fitted
#: hardware says so. A servo gate pours (it works a tap); a clamp
#: grasps (it holds a rod or a mass).
_END_EFFECTOR_PRIMITIVES: tuple[tuple[str, MotionPrimitiveType], ...] = (
    ("grip", MotionPrimitiveType.GRASP),
    ("clamp", MotionPrimitiveType.GRASP),
    ("mass_hanger", MotionPrimitiveType.GRASP),
    ("mass hanger", MotionPrimitiveType.GRASP),
    ("electromagnet", MotionPrimitiveType.GRASP),
    ("cut", MotionPrimitiveType.CUT),
    ("blade", MotionPrimitiveType.CUT),
    ("heat", MotionPrimitiveType.HEAT),
    ("mix", MotionPrimitiveType.MIX),
    ("stir", MotionPrimitiveType.MIX),
    ("pour", MotionPrimitiveType.POUR),
    ("servo_gate", MotionPrimitiveType.POUR),
    ("rotat", MotionPrimitiveType.ROTATE),
    ("read", MotionPrimitiveType.READ),
    ("sensor", MotionPrimitiveType.READ),
    ("camera", MotionPrimitiveType.READ),
    ("oscillat", MotionPrimitiveType.OSCILLATE),
)

#: The end effector the bench gantry carries by definition (design.py:
#: the spool drum and release gate are among the designed parts).
DEFAULT_END_EFFECTOR = "spool drum and release gate"

#: What the manifest declares when the design fits no end
#: effector at all: no part name is invented -- the blueprint's
#: "anything not stated here is not known, not guessed"
#: discipline forbids guessing one, so the absence is stated
#: plainly instead.
NO_END_EFFECTOR = "none fitted"

#: Library-practical end-effector fallbacks, used only when
#: neither the caller nor the template hint declares one.
#: The density and optics hints name their working hardware
#: in prose but carry no ``end_effector`` field (the
#: templates are another worker's to edit), so the manifest
#: states the effector that prose describes, principled by
#: practical key rather than guessed per call: the density
#: carriage carries the spring balance in a clamp (the
#: template's own apparatus: "clamp holds the spring balance
#: vertically over the beaker"), and the optics
#: pin-placement carriage sets P1-P4 with the platform's
#: two-prong gripper. Any other practical keeps the existing
#: behaviour -- no fallback is invented for it.
_PRACTICAL_END_EFFECTOR_FALLBACK: dict[str, str] = {
    "density": "clamp",
    "optics": "two_prong_gripper",
}

#: Extra primitives catalogue modules earn the body, keyed by
#: module name. Only modules that sense or hold earn one:
#: an optical scale / gate or a tilt sensor reads, a load
#: hanger grasps. Structural modules (uprights, carriage,
#: spool drum) earn nothing beyond the base set, and a
#: module outside the catalogue earns nothing at all.
_MODULE_PRIMITIVES: dict[str, MotionPrimitiveType] = {
    "optical_scale": MotionPrimitiveType.READ,
    "optical_gate": MotionPrimitiveType.READ,
    "tilt_sensor": MotionPrimitiveType.READ,
    "sensor_bracket": MotionPrimitiveType.READ,
    "load_hanger": MotionPrimitiveType.GRASP,
    "mass_carriage": MotionPrimitiveType.TRANSLATE,
}


def _primitives_for_end_effector(end_effector: str) -> list[MotionPrimitiveType]:
    """The primitives this body can perform, from its end effector."""
    found = list(BASE_PRIMITIVES)
    lowered = end_effector.lower()
    for word, primitive in _END_EFFECTOR_PRIMITIVES:
        if word in lowered and primitive not in found:
            found.append(primitive)
    return found


def _hint_modules(template_data: Optional[dict]) -> list[str]:
    """The design hint's catalogue modules, normalised."""
    hint = (template_data or {}).get("machine_design_hint") or {}
    modules = hint.get("modules") if isinstance(hint, dict) else None
    if not isinstance(modules, (list, tuple)):
        return []
    return [
        "_".join(str(module).strip().lower().replace("-", " ").split())
        for module in modules
        if isinstance(module, str) and module.strip()
    ]


def _capability_primitives(
    end_effector: str, template_data: Optional[dict]
) -> list[MotionPrimitiveType]:
    """What the fitted hardware can do: the base platform
    set, plus what the end effector earns, plus what the
    hint's catalogue modules earn. This is the ceiling a
    generated practical's step primitives are intersected
    with -- steps cannot widen it."""
    found = _primitives_for_end_effector(end_effector)
    for module in _hint_modules(template_data):
        primitive = _MODULE_PRIMITIVES.get(module)
        if primitive is not None and primitive not in found:
            found.append(primitive)
    return found


# ------------------------------------------------------------- manifest


@dataclass
class CapabilityManifest:
    """What one built machine body can do, as data.

    ``reach_mm`` is the furthest the tool can be positioned from the
    centre of the beam, in millimetres -- the carriage travel the
    design allows, not the overall span of the frame. A task-plan
    target is a position along the beam measured from the centre, so
    it is reachable exactly when ``abs(target_mm) <= reach_mm``.
    When the design gives no usable dimensions the field is None and
    ``reach_note`` says so in plain words; no number is ever guessed.
    """

    platform_id: str
    reach_mm: Optional[float]
    max_tool_speed_mm_s: float
    max_payload_kg: Optional[float]
    axes: list[str] = field(default_factory=list)
    end_effector: str = DEFAULT_END_EFFECTOR
    allowed_primitives: list[str] = field(default_factory=list)
    parameter_ranges: dict[str, dict[str, Any]] = field(default_factory=dict)
    qnx_ref: dict[str, Any] = field(default_factory=lambda: dict(QNX_REF))
    reach_note: str = ""

    @property
    def axis_count(self) -> int:
        return len(self.axes)

    @property
    def allowed_primitive_types(self) -> list[MotionPrimitiveType]:
        return [MotionPrimitiveType(value) for value in self.allowed_primitives]

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe form (round-trips through :meth:`from_dict`)."""
        return {
            "platform_id": self.platform_id,
            "reach_mm": self.reach_mm,
            "reach_note": self.reach_note,
            "max_tool_speed_mm_s": self.max_tool_speed_mm_s,
            "max_payload_kg": self.max_payload_kg,
            "axes": list(self.axes),
            "axis_count": self.axis_count,
            "end_effector": self.end_effector,
            "allowed_primitives": list(self.allowed_primitives),
            "parameter_ranges": json.loads(
                json.dumps(self.parameter_ranges)
            ),
            "qnx_ref": dict(self.qnx_ref),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CapabilityManifest":
        """Rebuild a manifest from :meth:`to_dict` output."""
        primitives = []
        for value in data.get("allowed_primitives", []) or []:
            try:
                primitives.append(MotionPrimitiveType(str(value)).value)
            except ValueError:
                raise ValueError(
                    f"unknown motion primitive in capability manifest: "
                    f"{value!r}"
                ) from None
        return cls(
            platform_id=str(data.get("platform_id", "")),
            reach_mm=data.get("reach_mm"),
            max_tool_speed_mm_s=float(data["max_tool_speed_mm_s"]),
            max_payload_kg=data.get("max_payload_kg"),
            axes=[str(name) for name in data.get("axes", []) or []],
            end_effector=str(
                data.get("end_effector", "") or DEFAULT_END_EFFECTOR
            ),
            allowed_primitives=primitives,
            parameter_ranges=dict(data.get("parameter_ranges", {}) or {}),
            qnx_ref=dict(data.get("qnx_ref", {}) or {}),
            reach_note=str(data.get("reach_note", "") or ""),
        )


def manifest_digest(manifest: CapabilityManifest) -> str:
    """SHA-256 of the canonical manifest JSON: the value a task plan
    is bound to, so a plan validated against one body cannot quietly
    be run against a different one."""
    canonical = json.dumps(
        manifest.to_dict(), sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ------------------------------------------------------- derivation
# The design arrives in one of three shapes: a built GantryDesign, a
# bare GantryParameters, or a generic MachineDesign whose parameters
# dict carries the gantry dimensions by name. All three are read the
# same way; a missing dimension leaves the reach unknown rather
# than guessed.


def _design_parameters(
    design: GantryDesign | GantryParameters | MachineDesign,
) -> tuple[dict[str, Any], str, list[str]]:
    """Return (parameters by name, platform_id, end_effectors).

    ``parameters`` uses the GantryParameters field names; a
    MachineDesign stored through ``delivery.design_parameters`` has
    its suspension range split into ``suspension_low_mm`` /
    ``suspension_high_mm`` instead of ``suspension_range_mm``, and
    that split form is accepted here too.
    """
    if isinstance(design, GantryParameters):
        return {
            "span_mm": design.span_mm,
            "section_mm": design.section_mm,
            "carriage_width_mm": design.carriage_width_mm,
            "suspension_range_mm": design.suspension_range_mm,
        }, PLATFORM_ID, []
    if isinstance(design, GantryDesign):
        params = _design_parameters(design.parameters)[0]
        return params, PLATFORM_ID, [
            p.part_id for p in design.parts
        ]
    if isinstance(design, MachineDesign):
        params = dict(design.parameters or {})
        return params, design.platform_id or PLATFORM_ID, list(
            design.end_effectors or []
        )
    raise TypeError(
        "manifest_from_design needs a GantryDesign, "
        "GantryParameters or MachineDesign, "
        f"got {type(design).__name__}"
    )


def _suspension_range(
    params: dict[str, Any],
) -> Optional[tuple[float, float]]:
    """The (low, high) suspension range in mm, if the design states
    one, in either stored form."""
    if "suspension_range_mm" in params:
        low, high = params["suspension_range_mm"]
        return float(low), float(high)
    if (
        "suspension_low_mm" in params
        and "suspension_high_mm" in params
    ):
        return (
            float(params["suspension_low_mm"]),
            float(params["suspension_high_mm"]),
        )
    return None


def _derive_reach(
    params: dict[str, Any],
) -> tuple[Optional[float], str]:
    """The tool's reach from the gantry dimensions.

    The carriage centre can travel between the uprights: half the
    span, less one upright section, less half the carriage width.
    That is the furthest the tool can be positioned from the centre
    of the beam. A missing dimension leaves the reach unknown with
    a plain reason; a design with no usable travel says so too.
    """
    missing = [
        name
        for name in ("span_mm", "section_mm", "carriage_width_mm")
        if params.get(name) is None
    ]
    if missing:
        return None, (
            "the reach cannot be stated: the design gives no "
            + ", ".join(missing)
        )
    reach = (
        float(params["span_mm"]) / 2.0
        - float(params["section_mm"])
        - float(params["carriage_width_mm"]) / 2.0
    )
    if not math.isfinite(reach) or reach <= 0:
        return None, (
            "the reach cannot be stated: the dimensions give the "
            "carriage no usable travel along the beam"
        )
    return reach, (
        "furthest the tool can be positioned from the centre of "
        "the beam: half the span, less one upright section, less "
        "half the carriage width"
    )


def _derive_parameter_ranges(
    params: dict[str, Any],
    limits: SafetyLimits,
    reach_mm: Optional[float],
    template_data: Optional[dict] = None,
) -> dict[str, dict[str, Any]]:
    """The adjustable parameters and their allowed ranges.

    Design-derived ranges are authoritative: the tool speed from the
    safety limits, the suspension length from the design's suspension
    range, the carriage position from the travel the reach allows.
    A template may add ranges for parameters of its own, but only
    for names the design does not already cover, and only when they
    are well-formed -- template data never widens a design range.
    """
    ranges: dict[str, dict[str, Any]] = {
        "tool_speed_mm_s": {
            "min": 0.0,
            "max": float(limits.max_tool_speed_mm_s),
            "unit": "mm/s",
        },
    }
    suspension = _suspension_range(params)
    if suspension is not None:
        low, high = suspension
        if math.isfinite(low) and math.isfinite(high) and 0 < low < high:
            ranges["suspension_length_mm"] = {
                "min": low,
                "max": high,
                "unit": "mm",
            }
    if reach_mm is not None:
        ranges["carriage_x_mm"] = {
            "min": -reach_mm,
            "max": reach_mm,
            "unit": "mm",
        }
    declared = (template_data or {}).get("parameter_ranges") or {}
    if isinstance(declared, dict):
        for name, band in declared.items():
            if name in ranges or not isinstance(band, dict):
                continue
            try:
                low = float(band["min"])
                high = float(band["max"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (math.isfinite(low) and math.isfinite(high)):
                continue
            if low > high:
                continue
            ranges[str(name)] = {
                "min": low,
                "max": high,
                "unit": str(band.get("unit", "")),
            }
    return ranges


def _template_primitives(template_data: Optional[dict]) -> list[MotionPrimitiveType]:
    """The motion primitives a template's own steps declare, in
    first-use order. These are the practical's own vocabulary --
    the motions its steps ask for (pour, oscillate, read, grasp)
    -- so a template-driven build's manifest allows them
    alongside what the fitted end effector earns. An entry that
    is not a known primitive is ignored, never invented into
    one; with no template data the list is empty."""
    found: list[MotionPrimitiveType] = []
    steps = ((template_data or {}).get("steps") or [])
    if not isinstance(steps, list):
        return found
    for step in steps:
        if not isinstance(step, dict):
            continue
        for entry in step.get("motion_primitives", []) or []:
            kind = entry.get("type") if isinstance(entry, dict) else entry
            if not isinstance(kind, str):
                continue
            try:
                primitive = MotionPrimitiveType(kind.strip().lower())
            except ValueError:
                continue
            if primitive not in found:
                found.append(primitive)
    return found


def manifest_from_design(
    design: GantryDesign | GantryParameters | MachineDesign,
    limits: Optional[SafetyLimits] = None,
    template_data: Optional[dict] = None,
    end_effector: Optional[str] = None,
    *,
    include_suspended_load: bool = True,
) -> CapabilityManifest:
    """Build the manifest for one designed machine body.

    The speed cap and payload come from ``limits`` (defaulting to
    the project's :class:`SafetyLimits`); the reach, axes and
    parameter ranges come from the design's own dimensions. A
    nonsensical cap fails loudly here, exactly as the safety kernel
    refuses one at startup -- a manifest must never quietly carry
    an inverted limit.

    The end effector is the fitted hardware's, never the generic
    default when the caller knows better: an explicit
    ``end_effector`` wins, then a ``machine_design_hint`` that
    declares one, then the density / optics fallback their
    hint prose describes (clamp / two-prong gripper -- see
    ``_PRACTICAL_END_EFFECTOR_FALLBACK``), then the design's
    own effectors (a :class:`MachineDesign`'s list, or a built
    gantry's spool drum + release gate), and only then the
    default. An explicit end effector must be a non-empty
    string -- anything else is refused, not silently replaced
    by the default.

    A generated practical's effector must be catalogue
    hardware: a hint (or explicit) effector outside the
    platform catalogue is not claimed as fitted -- the
    manifest states "none fitted" instead of inventing a
    part -- and its allowed primitives are the fitted
    hardware's capability (base platform + effector +
    catalogue modules) intersected with what its steps ask
    for, so step wording can never widen the machine beyond
    its hardware: a generated step that says "heat" on a
    gripper machine stays uncommandable, and a task plan
    asking for it is refused with reasons. Library templates
    keep the existing union: their steps are the practical's
    own verified vocabulary.

    ``include_suspended_load`` is False for a machine whose
    practical hangs no suspended load: when nothing declares an
    end effector and the machine carries none, the manifest
    states "none fitted" instead of the spool default -- a Hooke
    or moments bench has no spool drum and release gate, so
    naming them would claim hardware the machine does not
    carry. Density, optics and generated practicals hang no
    suspended load by their own template data, so for those
    the template wins over a generic caller flag (a mass
    hanger or gripper does not reintroduce a spool) unless
    the hint explicitly states the spool hardware. True (the
    default) keeps the pendulum machine and every existing
    caller exactly as before.
    """
    limits = limits or SafetyLimits()
    cap = limits.max_tool_speed_mm_s
    if not math.isfinite(cap) or cap <= 0:
        raise ValueError(
            "safety limit max_tool_speed_mm_s must be a positive "
            f"finite number, got {cap!r}"
        )
    if end_effector is not None:
        if not isinstance(end_effector, str) or not end_effector.strip():
            raise ValueError(
                "end_effector must be a non-empty string, "
                f"got {end_effector!r}"
            )
        end_effector = end_effector.strip()
    params, platform_id, effector_names = _design_parameters(design)
    reach_mm, reach_note = _derive_reach(params)
    generated = is_generated_template(template_data)
    if template_has_no_suspended_load(template_data):
        include_suspended_load = False
    if generated and end_effector is not None:
        # Catalogue hardware only: a generated practical must
        # not claim an effector the platform does not carry.
        catalogue = catalogue_end_effector(end_effector)
        if catalogue is not None:
            end_effector = catalogue
        elif end_effector.strip().lower() != NO_END_EFFECTOR:
            end_effector = NO_END_EFFECTOR
    if end_effector is None:
        hint = (template_data or {}).get("machine_design_hint") or {}
        hinted = hint.get("end_effector") if isinstance(hint, dict) else None
        if isinstance(hinted, str) and hinted.strip():
            if generated:
                # An invalid hinted effector is dropped, not
                # claimed; the generated fallback below states
                # "none fitted" plainly.
                end_effector = catalogue_end_effector(hinted)
            else:
                end_effector = hinted.strip()
    if end_effector is None and not generated:
        end_effector = _PRACTICAL_END_EFFECTOR_FALLBACK.get(
            template_practical_key(template_data) or ""
        )
    if end_effector is None and generated and not include_suspended_load:
        end_effector = NO_END_EFFECTOR
    if end_effector is None:
        if isinstance(design, GantryDesign) and design.parts:
            part_ids = {p.part_id for p in design.parts}
            if {"spool_drum", "release_gate"} <= part_ids:
                end_effector = DEFAULT_END_EFFECTOR
            elif not include_suspended_load:
                end_effector = NO_END_EFFECTOR
            else:
                end_effector = ", ".join(
                    p.name for p in design.parts
                )
        elif effector_names:
            end_effector = ", ".join(effector_names)
        elif not include_suspended_load:
            end_effector = NO_END_EFFECTOR
        else:
            end_effector = DEFAULT_END_EFFECTOR
    primitives = _capability_primitives(end_effector, template_data)
    if generated:
        # Intersect, never widen: allowed is exactly the
        # fitted hardware's capability. Step primitives inside
        # it are commandable; step primitives outside it (a
        # "heat" step on a gripper machine) stay uncommandable
        # and task-plan validation refuses them by name.
        pass
    else:
        for primitive in _template_primitives(template_data):
            if primitive not in primitives:
                primitives.append(primitive)
    return CapabilityManifest(
        platform_id=platform_id,
        reach_mm=reach_mm,
        reach_note=reach_note,
        max_tool_speed_mm_s=float(cap),
        max_payload_kg=limits.max_payload_kg,
        axes=["carriage_x", "suspension_z"],
        end_effector=end_effector,
        allowed_primitives=[p.value for p in primitives],
        parameter_ranges=_derive_parameter_ranges(
            params, limits, reach_mm, template_data
        ),
        qnx_ref=dict(QNX_REF),
    )


# ------------------------------------------------------------ task plan


class TaskPlanError(Exception):
    """A task plan was refused: it commands something the body
    cannot do. Carries the plain-words reasons; nothing was written."""

    def __init__(self, reasons: list[str]) -> None:
        self.reasons = list(reasons)
        super().__init__(
            "the task plan was refused: " + "; ".join(self.reasons)
        )


_PLAN_FIELDS = {"task_id", "title", "steps"}
_STEP_FIELDS = {"action", "target_mm", "speed_mm_s", "parameter_changes"}


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def validate_task_plan(
    plan: Any, manifest: CapabilityManifest
) -> tuple[bool, list[str]]:
    """Check a task plan against a manifest. Total and syntactic,
    allow-list style: every failure is collected as a plain-words
    reason and returned, never raised -- the caller decides what a
    refusal means. A plan that would command motion the body cannot
    do is invalid; nothing here clamps a value into range, because
    clamping would hide what the teacher asked for.
    """
    reasons: list[str] = []
    if not isinstance(plan, dict):
        return False, ["the task plan must be a JSON object"]
    for field in sorted(set(plan) - _PLAN_FIELDS):
        reasons.append(f"unknown field in the task plan: {field!r}")
    task_id = plan.get("task_id")
    if not isinstance(task_id, str) or not task_id.strip():
        reasons.append("the task plan needs a task_id (a non-empty name)")
    title = plan.get("title")
    if not isinstance(title, str) or not title.strip():
        reasons.append("the task plan needs a title (a non-empty name)")
    steps = plan.get("steps")
    if not isinstance(steps, list):
        reasons.append("the task plan needs a steps list")
        return False, reasons
    if not steps:
        reasons.append("the task plan has no steps to run")
    allowed = set(manifest.allowed_primitives)
    for index, step in enumerate(steps):
        where = f"step {index + 1}"
        if not isinstance(step, dict):
            reasons.append(f"{where} is not a JSON object")
            continue
        for field in sorted(set(step) - _STEP_FIELDS):
            reasons.append(f"{where} has an unknown field: {field!r}")
        action = step.get("action")
        if not isinstance(action, str):
            reasons.append(f"{where} needs an action (a motion name)")
            continue
        if action not in allowed:
            reasons.append(
                f"{where} asks for {action!r}, which this machine "
                f"cannot do (it can do: "
                + ", ".join(sorted(allowed))
                + ")"
            )
        speed = step.get("speed_mm_s")
        if speed is not None:
            if not _is_number(speed):
                reasons.append(
                    f"{where} has a speed that is not a number: "
                    f"{speed!r}"
                )
            elif speed < 0:
                reasons.append(
                    f"{where} asks for a negative speed "
                    f"({speed} mm/s), which is not a motion"
                )
            elif speed > manifest.max_tool_speed_mm_s:
                reasons.append(
                    f"{where} asks for {speed} mm/s, above the "
                    f"machine's speed cap of "
                    f"{manifest.max_tool_speed_mm_s} mm/s"
                )
        target = step.get("target_mm")
        if target is not None:
            if not _is_number(target):
                reasons.append(
                    f"{where} has a target that is not a number: "
                    f"{target!r}"
                )
            elif manifest.reach_mm is None:
                reasons.append(
                    f"{where} sets a target of {target} mm, but "
                    f"this machine's reach is unknown "
                    f"({manifest.reach_note}), so the target "
                    f"cannot be checked"
                )
            elif abs(target) > manifest.reach_mm:
                reasons.append(
                    f"{where} sets a target of {target} mm, beyond "
                    f"the machine's reach of "
                    f"{manifest.reach_mm} mm from the centre of "
                    f"the beam"
                )
        changes = step.get("parameter_changes")
        if changes is not None:
            if not isinstance(changes, dict):
                reasons.append(
                    f"{where} has parameter_changes that are not a "
                    f"JSON object"
                )
            else:
                for name, value in changes.items():
                    band = manifest.parameter_ranges.get(str(name))
                    if band is None:
                        reasons.append(
                            f"{where} changes {name!r}, which is not "
                            f"an adjustable parameter of this machine"
                        )
                        continue
                    if not _is_number(value):
                        reasons.append(
                            f"{where} sets {name!r} to a value that "
                            f"is not a number: {value!r}"
                        )
                    elif value < band["min"] or value > band["max"]:
                        reasons.append(
                            f"{where} sets {name!r} to {value} "
                            f"{band.get('unit', '')}, outside its "
                            f"allowed range of {band['min']} to "
                            f"{band['max']} {band.get('unit', '')}"
                        )
    return (not reasons), reasons


def task_plan_payload(
    plan: dict, manifest: CapabilityManifest
) -> dict[str, Any]:
    """The validated plan as it travels: the plan itself, the digest
    of the manifest it was checked against, and the QNX reference
    that body runs under."""
    return {
        "manifest_digest": manifest_digest(manifest),
        "task_plan": plan,
        "qnx": dict(manifest.qnx_ref),
    }


def export_task_plan(
    plan: dict, manifest: CapabilityManifest, path: str | Path
) -> Path:
    """Validate a task plan and write it as JSON.

    An invalid plan raises :class:`TaskPlanError` carrying the
    plain-words reasons and writes nothing -- a bad plan never
    reaches disk. A valid plan is written with the digest of the
    manifest it was checked against, binding the plan to that exact
    body.
    """
    valid, reasons = validate_task_plan(plan, manifest)
    if not valid:
        raise TaskPlanError(reasons)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            task_plan_payload(plan, manifest), indent=2, sort_keys=True
        )
        + "\n",
        encoding="utf-8",
    )
    return out
