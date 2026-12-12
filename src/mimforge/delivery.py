"""Delivery orchestration: risk sign-off, checked code, signed export.

This module is the engine behind the shell's Deliver surface. It
composes the pieces the earlier phases built -- the risk assessment
and its teacher sign-off gate (``risk``), the controller / control
panel generator (``codegen``) with its static allow-list check
(``allowlist``), and the Ed25519-signed package export (``signing``)
-- into the three operations a teacher performs when handing a
machine design over:

1. review the risk assessment and sign it (a named teacher only --
   the gate in ``risk`` is used exactly as designed, never weakened);
2. generate the controller code, which is only handed over when the
   allow-list check passes for both artefacts;
3. export the signed ``.tmachine`` package, which the gate refuses
   until a valid sign-off exists -- and until the machine's full
   specification exists (``dossier.build_specification``), so a
   builder is never left at a loss about what the machine is.

Everything here is practical-agnostic: hazards, steps and wording all
arrive as template data. Failures raise :class:`DeliveryError` (or
propagate ``risk.ExportBlocked``) with plain-language messages the
shell can show as-is.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from . import risk, signing
from .allowlist import AllowlistReport, check_source
from .bom import (
    TIERS,
    PartsDB,
    bom_to_dict,
    generate_bom,
    generate_bom_for_template,
)
from .codegen import (
    QNX_REFERENCE_FILES,
    generate_control_panel,
    generate_controller,
    generate_qnx_control_package,
)
from .design import PLATFORM_ID, GantryParameters, build_gantry
from .manifest import (
    CapabilityManifest,
    manifest_from_design,
    task_plan_payload,
    validate_task_plan,
)
from .models import MotionPrimitiveType, SafetyLimits
from .risk import HazardEntry, RiskAssessment

__all__ = [
    "CodeBundle",
    "DeliveryError",
    "assessment_from_dict",
    "assessment_to_dict",
    "assert_specification_ready",
    "bom_payload",
    "build_assessment",
    "build_task_plan",
    "design_parameters",
    "export_signed_package",
    "fingerprint_design",
    "generate_checked_code",
    "load_or_create_keypair",
    "package_files",
    "package_manifest",
]

PRIVATE_KEY_NAME = "author_key.pem"
PUBLIC_KEY_NAME = "author_key.pub.pem"


class DeliveryError(Exception):
    """A delivery step failed in a way the user can act on."""


def _suspended_load(template_data: Any, caller_flag: bool = True) -> bool:
    """Whether this template's machine hangs a suspended load.

    The template's own answer (blueprint3d, the one derivation
    the scene, CAD, BOM and wiring all share) AND the caller's
    flag: a generic ``include_suspended_load=True`` from an
    older caller must not put a pendulum spool drum and release
    gate on a Hooke / moments / titration / electrolysis /
    density / optics / generated bench, and a caller stating
    False still wins for the pendulum. With no template data
    the caller's flag stands exactly as before."""
    if not isinstance(template_data, dict) or not template_data:
        return caller_flag
    from .blueprint3d import includes_suspended_load

    return bool(caller_flag and includes_suspended_load(template_data))


# ------------------------------------------------------------ assessment


def build_assessment(template_data: dict) -> RiskAssessment:
    """The risk assessment for a template: platform base hazards
    merged with the hazards the template itself declares (template
    data, as designed in ``risk.generate_risk_assessment``)."""
    practical = template_data.get("practical", {})
    hazard_profile = practical.get("hazard_profile", {}) or {}
    return risk.generate_risk_assessment(
        practical_id=str(practical.get("id", "")),
        platform_id=str(template_data.get("platform_id") or PLATFORM_ID),
        template_hazards=list(hazard_profile.get("hazards", []) or []),
        template_id=str(template_data.get("template_id", "")),
        template_severity=str(hazard_profile.get("severity", "") or ""),
    )


def fingerprint_design(params: GantryParameters) -> str:
    """A stable fingerprint of one design's parameters: the value
    a risk sign-off is bound to, so a sign-off made for one design
    cannot quietly cover a changed one."""
    import hashlib

    canonical = json.dumps(
        design_parameters(params), sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def assessment_to_dict(assessment: RiskAssessment) -> dict[str, Any]:
    """JSON-safe form of an assessment (for project records)."""
    return asdict(assessment)


def assessment_from_dict(data: dict[str, Any]) -> RiskAssessment:
    """Rebuild an assessment from :func:`assessment_to_dict` output."""
    return RiskAssessment(
        practical_id=str(data.get("practical_id", "")),
        platform_id=str(data.get("platform_id", "")),
        hazards=[
            HazardEntry(
                id=str(h.get("id", "")),
                description=str(h.get("description", "")),
                severity=str(h.get("severity", "")),
                likelihood=str(h.get("likelihood", "")),
                mitigation=str(h.get("mitigation", "")),
                source=str(h.get("source", "")),
            )
            for h in data.get("hazards", []) or []
        ],
        generated_at=str(data.get("generated_at", "")),
        signed_by=data.get("signed_by"),
        signed_at=data.get("signed_at"),
        signoff_hash=data.get("signoff_hash"),
        design_fingerprint=str(data.get("design_fingerprint", "") or ""),
    )


# --------------------------------------------------------- specification
# Prince's rule (2026-12-04): no creation export leaves without the
# machine's full specification. The gate mirrors the sign-off gate
# in ``risk``: it runs before any file is written, and refuses in
# plain words. The specification itself is built by
# ``dossier.build_specification`` from local data only (design,
# parts database, wiring/panel generators, capability manifest);
# this module only checks that one exists and says what the
# machine is, what it does, its materials and its limits.

#: The specification sections an export cannot leave without.
REQUIRED_SPECIFICATION_SECTIONS = (
    "what_it_is",
    "what_it_does",
    "materials",
    "limits",
)


def assert_specification_ready(spec: Any) -> None:
    """Gate: refuse export until a complete specification exists.

    A specification is complete when it is a JSON object carrying
    what_it_is, what_it_does, materials and limits. Anything less
    leaves a builder at a loss about what the machine is, so the
    export is refused -- in plain words, before anything is
    written -- exactly as an unsigned risk assessment refuses it.
    """
    if spec is None:
        raise risk.ExportBlocked(
            "NO SPECIFICATION YET — export blocked: this machine has "
            "no specification. Build the specification first -- what "
            "the machine is, what it does, its materials and its "
            "limits -- before exporting."
        )
    if not isinstance(spec, dict):
        raise risk.ExportBlocked(
            "NO SPECIFICATION YET — export blocked: the specification "
            "is not a specification document (it must be a JSON "
            "object with what_it_is, what_it_does, materials and "
            "limits)."
        )
    missing = [
        name
        for name in REQUIRED_SPECIFICATION_SECTIONS
        if not spec.get(name)
    ]
    if missing:
        raise risk.ExportBlocked(
            "NO SPECIFICATION YET — export blocked: the specification "
            "is missing " + ", ".join(missing) + ". A specification "
            "without those sections does not say what the machine "
            "is, so it cannot be exported."
        )


# ------------------------------------------------------------------ code


def _require_gantry_parameters(params: Any) -> GantryParameters:
    """The design parameters, or a plain refusal: a caller that
    passes a dict (or anything that is not the design step's
    ``GantryParameters``) gets a message it can act on, never
    the dataclasses ``asdict()`` TypeError from three calls down
    (D5, sprint 2026-12-11)."""
    if not isinstance(params, GantryParameters):
        raise DeliveryError(
            "the design parameters are not a machine design: "
            f"expected GantryParameters, got {type(params).__name__} "
            "-- pass the GantryParameters the design step built"
        )
    return params


def design_parameters(
    params: GantryParameters, *, include_suspended_load: bool = True
) -> dict[str, Any]:
    """The design's numeric parameters as plain data for codegen.

    ``include_suspended_load`` is False for a machine whose
    practical hangs no suspended load: the spool's dimensions
    describe a part that machine does not carry, so they leave
    the dump with the part -- a Hooke dump must not list a spool
    radius and length for a drum that was never fitted. True
    (the default) keeps the pendulum dump and every existing
    caller exactly as before. The shared
    :class:`GantryParameters` defaults are untouched: the
    pendulum path still carries its own spool dimensions.
    """
    data = asdict(_require_gantry_parameters(params))
    low, high = data.pop("suspension_range_mm")
    data["suspension_low_mm"] = low
    data["suspension_high_mm"] = high
    if not include_suspended_load:
        data.pop("spool_radius_mm", None)
        data.pop("spool_length_mm", None)
    return data


@dataclass
class CodeBundle:
    """Generated code plus the allow-list verdict for each artefact."""

    controller: str
    control_panel: str
    controller_report: AllowlistReport
    panel_report: AllowlistReport
    #: The full QNX control-system files for this machine
    #: (name -> text), generated by ``codegen`` alongside the
    #: controller: controller + independent safety-monitor
    #: configurations, the safety-protocol definitions, the
    #: priority table and the Makefile.qnx build/run route.
    qnx_files: dict[str, str] | None = None

    @property
    def passed(self) -> bool:
        return self.controller_report.passed and self.panel_report.passed

    @property
    def violations(self) -> list[str]:
        found = []
        for label, report in (
            ("controller", self.controller_report),
            ("control panel", self.panel_report),
        ):
            for violation in report.violations:
                found.append(f"{label}: {violation}")
        return found


def generate_checked_code(
    template_data: dict, params: GantryParameters,
    *, include_suspended_load: bool = True,
) -> CodeBundle:
    """Generate both artefacts and run the allow-list check on each.

    Raises :class:`DeliveryError` naming every violation when either
    artefact fails -- failing code is never handed to the caller as
    usable output. Wrong-typed ``params`` are refused up front in
    plain words (see :func:`_require_gantry_parameters`), never
    with the dataclasses ``asdict()`` TypeError (D5, sprint
    2026-12-11).

    ``include_suspended_load`` is False for a machine whose
    practical hangs no suspended load: the generated controller's
    embedded parameter dump then carries no spool dimensions,
    exactly as the document's design-parameters table carries
    none -- the dump describes the fitted machine, not the
    generic gantry. The template's own answer is ANDed with the
    flag (see :func:`_suspended_load`), so a density, optics or
    generated practical's code carries no spool dimensions even
    when a caller passes the generic default; the pendulum and
    unknown templates keep every existing caller exactly as
    before.
    """
    _require_gantry_parameters(params)
    suspended = _suspended_load(template_data, include_suspended_load)
    controller = generate_controller(
        template_data,
        design_parameters(params, include_suspended_load=suspended),
    )
    panel = generate_control_panel(template_data)
    bundle = CodeBundle(
        controller=controller,
        control_panel=panel,
        controller_report=check_source(controller, "controller"),
        panel_report=check_source(panel, "panel"),
        qnx_files=generate_qnx_control_package(
            template_data,
            design_parameters(
                params, include_suspended_load=suspended
            ),
        ),
    )
    if not bundle.passed:
        raise DeliveryError(
            "the generated code failed its safety check and was not "
            "saved: " + "; ".join(bundle.violations)
        )
    return bundle


# --------------------------------------------------------------- package


def bom_payload(
    params: GantryParameters,
    db: PartsDB | None = None,
    end_effector: str | None = None,
    template_data: dict | None = None,
    include_robot: bool | None = None,
) -> dict[str, Any]:
    """The itemised bill of materials for every tier, priced from
    the parts database: each tier's lines (part, quantity, unit
    price, line total) plus its total. This is the platform spec's
    "tell the user the necessary materials" in data form -- the
    Design panel renders the same lines, and the exported package
    carries them, so what the teacher sees is what the receiver
    gets. ``db`` lets the caller price from the same (possibly
    edited) parts database the panel used. ``end_effector`` is
    the fitted hardware's own: a servo gate or a clamp drops the
    spool drum and release gate lines, exactly as
    :func:`mimforge.design.build_gantry` drops the parts.

    With ``template_data`` the BOM is the whole machine the
    blueprint prices -- gantry (no spool drum or release gate
    for a practical that hangs no suspended load: Hooke,
    moments, titration, electrolysis, density, optics and
    generated practicals), the template's own apparatus at its
    stated quantities and the robot teacher -- built through
    :func:`mimforge.bom.generate_bom_for_template`, so a
    generated practical's unpriced apparatus becomes
    price-to-confirm lines with a provisional total
    (``is_provisional`` / ``unpriced_apparatus`` / ``total_note``
    in every tier) instead of a refusal or an invented price,
    while a library template's missing price is still refused.
    ``include_robot`` defaults to True with a template (the
    machine in the picture, priced whole) and False without
    one; with no template the payload is the gantry alone,
    exactly the historical call."""
    db = db if db is not None else PartsDB()
    if template_data is None:
        part_ids = build_gantry(
            params, end_effector=end_effector
        ).part_ids
        return {
            tier: bom_to_dict(
                generate_bom(
                    db, tier, part_ids,
                    include_robot=bool(include_robot),
                )
            )
            for tier in TIERS
        }
    suspended = _suspended_load(template_data)
    part_ids = build_gantry(
        params, end_effector=end_effector,
        include_suspended_load=suspended,
    ).part_ids
    return {
        tier: bom_to_dict(
            generate_bom_for_template(
                db, tier, part_ids, template_data,
                include_robot=(
                    True if include_robot is None else include_robot
                ),
            )
        )
        for tier in TIERS
    }


def package_manifest(
    params: GantryParameters,
    template_data: dict,
    limits: SafetyLimits | None = None,
    manifest: CapabilityManifest | dict | None = None,
) -> CapabilityManifest:
    """The capability manifest for one delivery package.

    The caller may supply the project's own manifest (as a
    :class:`CapabilityManifest` or its :meth:`to_dict` form); otherwise
    one is derived from the design parameters and the safety limits
    (defaulting to the project's :class:`SafetyLimits`), so the
    package always carries the manifest of the body it describes.
    """
    if isinstance(manifest, dict):
        return CapabilityManifest.from_dict(manifest)
    if manifest is not None:
        return manifest
    return manifest_from_design(
        params, limits, template_data,
        include_suspended_load=_suspended_load(template_data),
    )


def build_task_plan(
    template_data: dict,
    manifest: CapabilityManifest,
    *,
    title: str | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    """The task plan for one template, in the manifest's own
    vocabulary.

    The steps are the template's own motion primitives, in
    first-use order across its steps -- so a titration plan
    says pour / oscillate / read, an electrolysis plan says
    grasp / hold / read, and a Hooke or moments plan says
    translate / hold / read -- never the generic
    translate / hold / release for every practical. Only
    primitives the manifest actually allows are used: a
    template primitive the body cannot perform is left out
    rather than written into a plan the validator would refuse
    (a manifest built from the same template always allows
    them all, so nothing is lost in the normal path). A
    template that declares no primitives at all falls back to
    the gantry's own translate / hold / release, limited to
    what the manifest allows.

    A ``translate`` / ``reach`` step carries a target of
    0.0 mm (the centre of the beam, inside every reach) at
    100 mm/s (inside every speed cap); every other step
    carries its action alone. The plan is validated against
    the manifest before it is returned: an invalid plan
    raises :class:`DeliveryError` naming every reason, and
    nothing unvalidated is handed to a caller.

    One honest limit, stated here because the plan schema has
    no duration field: the electrolysis hold step IS the
    timed run (the cathode held at the working point for the
    run's 30 minutes), but the 30 minutes itself is a run
    parameter, recorded in the plan's title -- the step says
    "hold", not "hold for 1800 s", because no field in the
    validated schema can carry a duration."""
    template_data = template_data if isinstance(template_data, dict) else {}
    allowed = list(manifest.allowed_primitives)
    allowed_set = set(allowed)
    found: list[str] = []
    steps_data = template_data.get("steps") or []
    if isinstance(steps_data, list):
        for step in steps_data:
            if not isinstance(step, dict):
                continue
            for entry in step.get("motion_primitives", []) or []:
                kind = (
                    entry.get("type")
                    if isinstance(entry, dict)
                    else entry
                )
                if not isinstance(kind, str):
                    continue
                try:
                    primitive = MotionPrimitiveType(kind.strip().lower())
                except ValueError:
                    continue
                if (
                    primitive.value in allowed_set
                    and primitive.value not in found
                ):
                    found.append(primitive.value)
    if not found:
        for name in ("translate", "hold", "release"):
            if name in allowed_set:
                found.append(name)
    if not found:
        raise DeliveryError(
            "no task plan can be built: the manifest allows no "
            "motion primitive this template can use "
            f"(it allows: {', '.join(sorted(allowed_set)) or 'none'})"
        )
    speed = min(100.0, float(manifest.max_tool_speed_mm_s))
    plan_steps: list[dict[str, Any]] = []
    for action in found:
        if action == "translate":
            plan_steps.append(
                {
                    "action": "translate",
                    "target_mm": 0.0,
                    "speed_mm_s": speed,
                }
            )
        elif action == "reach":
            plan_steps.append({"action": "reach", "target_mm": 0.0})
        else:
            plan_steps.append({"action": action})
    practical = template_data.get("practical", {}) or {}
    if title is None:
        title = str(
            practical.get("title", "")
            or template_data.get("template_id", "")
            or "Task plan"
        )
    from .design import is_generated_template

    if is_generated_template(template_data):
        # The plan schema has no label field, so the exact
        # generated label travels in the title: a generated
        # practical's task plan never reads as a verified
        # library plan.
        label = (
            "BUILT FROM THIS VIDEO — GENERATED PRACTICAL, "
            "TEACHER TO CONFIRM"
        )
        if label not in title:
            title = f"{title} — {label}"
    if task_id is None:
        template_id = str(template_data.get("template_id", "") or "")
        task_id = f"{template_id}-run-1" if template_id else "task-plan-1"
    plan = {"task_id": task_id, "title": title, "steps": plan_steps}
    valid, reasons = validate_task_plan(plan, manifest)
    if not valid:
        raise DeliveryError(
            "the task plan was refused and was not built: "
            + "; ".join(reasons)
        )
    return plan


def package_files(
    *,
    project_id: str,
    project_title: str,
    template_name: str,
    template_data: dict,
    draft: dict | None,
    lesson: dict | None,
    assessment: RiskAssessment,
    params: GantryParameters,
    code: CodeBundle,
    parts_db: PartsDB | None = None,
    episodes: dict | None = None,
    limits: SafetyLimits | None = None,
    manifest: CapabilityManifest | dict | None = None,
    task_plan: dict | None = None,
    specification: dict | None = None,
) -> dict[str, bytes]:
    """The payload files of one delivery package, as name -> bytes.

    ``episodes`` is the project's demonstration set as stored
    (``episodes.DemonstrationSet.to_dict``) when the project holds
    one: it travels as ``episodes.json`` so the receiver can see
    which demonstrations the machine was built from and what each
    one measured. A project with no episodes simply carries no
    such file -- the gate and the signature are unchanged either
    way.

    The package always carries ``capability-manifest.json`` -- the
    manifest of the body it describes, supplied by the caller or
    derived from the design and the safety limits. It also always
    carries ``specification.json`` -- the machine's mandatory
    specification, supplied by the caller or built here from the
    same arguments (design, template, BOM, manifest) by
    ``dossier.build_specification``, so a package never leaves
    without one. When the project holds a validated task plan
    (``task_plan``), it travels as ``task-plan.json`` bound to that
    manifest by digest; a plan that fails validation against the
    manifest is refused here with a :class:`DeliveryError` naming
    every reason, and no ``task-plan.json`` is included. Inclusion
    happens here, in the file assembly; the sign-off gate itself
    still runs untouched in :func:`export_signed_package` before
    anything is signed, with the specification gate right after it.
    """
    manifest = package_manifest(params, template_data, limits, manifest)
    suspended = _suspended_load(template_data)
    bom_data = bom_payload(
        params, parts_db, end_effector=manifest.end_effector,
        template_data=template_data,
    )

    def as_json(payload: Any) -> bytes:
        return json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")

    project_data: dict[str, Any] = {
        "project_id": project_id,
        "title": project_title,
        "template_name": template_name,
        "template_id": template_data.get("template_id", ""),
    }
    from .design import is_generated_template

    if is_generated_template(template_data):
        project_data["generated_label"] = (
            "BUILT FROM THIS VIDEO — GENERATED PRACTICAL, "
            "TEACHER TO CONFIRM"
        )
        project_data["verification_mode"] = "teacher_confirm"
    files = {
        "project.json": as_json(project_data),
        "template.json": as_json(template_data),
        "risk_assessment.json": as_json(assessment_to_dict(assessment)),
        "design.json": as_json(
            design_parameters(
                params, include_suspended_load=suspended
            )
        ),
        "bom.json": as_json(bom_data),
        "controller.py": code.controller.encode("utf-8"),
        "control_panel.py": code.control_panel.encode("utf-8"),
    }
    # The full QNX control system for this machine, following the
    # same name -> bytes rule as every other payload file: the
    # generated configurations/protocol/build instructions from the
    # checked code bundle (or regenerated here when a caller built
    # its bundle elsewhere), plus the qnx/ reference-implementation
    # sources verbatim under qnx/reference/ when the repository
    # tree is present beside the app source.
    qnx_files = code.qnx_files
    if qnx_files is None:
        qnx_files = generate_qnx_control_package(
            template_data,
            design_parameters(
                params, include_suspended_load=suspended
            ),
        )
    for name, text in qnx_files.items():
        files[name] = text.encode("utf-8")
    qnx_root = Path(__file__).resolve().parents[2] / "qnx"
    for rel in QNX_REFERENCE_FILES:
        source = qnx_root / rel
        if source.is_file():
            files[f"qnx/reference/{rel}"] = source.read_bytes()
    if draft is not None:
        files["draft.json"] = as_json(draft)
    if lesson is not None:
        files["lesson.json"] = as_json(lesson)
    if episodes is not None:
        files["episodes.json"] = as_json(episodes)
    files["capability-manifest.json"] = as_json(manifest.to_dict())
    # The mandatory specification, in the same position as the
    # capability manifest: supplied by the caller when given, else
    # built here from the same arguments (the lazy import is the
    # pattern the codebase uses for local imports -- dossier
    # imports this module, so a top-level import would cycle).
    if specification is None:
        from .dossier import build_specification

        specification = build_specification(
            project_title=project_title,
            template_data=template_data,
            params=params,
            tier_boms=bom_data,
            assessment=assessment,
            code=code,
            manifest=manifest,
            lesson=lesson,
        )
    if specification is not None:
        files["specification.json"] = as_json(specification)
    if task_plan is not None:
        valid, reasons = validate_task_plan(task_plan, manifest)
        if not valid:
            raise DeliveryError(
                "the task plan was refused and was not included in "
                "the package: " + "; ".join(reasons)
            )
        files["task-plan.json"] = as_json(
            task_plan_payload(task_plan, manifest)
        )
    return files


def load_or_create_keypair(directory: str | Path) -> tuple[bytes, bytes]:
    """The author's signing keypair, created on first use and kept
    in ``directory``. Returns (private_pem, public_pem). The private
    key never leaves the author's machine through this module."""
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    private_path = folder / PRIVATE_KEY_NAME
    public_path = folder / PUBLIC_KEY_NAME
    if private_path.is_file() and public_path.is_file():
        return private_path.read_bytes(), public_path.read_bytes()
    private_pem, public_pem = signing.generate_keypair()
    private_path.write_bytes(private_pem)
    public_path.write_bytes(public_pem)
    return private_pem, public_pem


def _json_from_file(raw: Any) -> Any:
    """Parse one package file (bytes or text) as JSON."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return json.loads(raw)


def _parameters_from_design_json(data: dict[str, Any]) -> GantryParameters:
    """Rebuild GantryParameters from :func:`design_parameters`
    output (which splits the suspension range into low/high)."""
    known = {field.name for field in fields(GantryParameters)}
    values = {key: value for key, value in data.items() if key in known}
    low = data.get("suspension_low_mm")
    high = data.get("suspension_high_mm")
    if low is not None and high is not None:
        values["suspension_range_mm"] = (float(low), float(high))
    elif isinstance(values.get("suspension_range_mm"), list):
        values["suspension_range_mm"] = tuple(
            values["suspension_range_mm"]
        )
    return GantryParameters(**values)


def _specification_for_package(
    files: dict[str, bytes],
    assessment: RiskAssessment,
    specification: Any,
) -> Any:
    """The specification an export is gated on: the caller's own
    when supplied, the specification.json the package carries when
    it has one, else a specification rebuilt from the package's
    own template/design/BOM files. None when no specification can
    be found or built -- the gate then refuses the export."""
    if specification is not None:
        return specification
    raw = files.get("specification.json")
    if raw is not None:
        try:
            parsed = _json_from_file(raw)
        except (ValueError, UnicodeDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None
    try:
        template_data = _json_from_file(files["template.json"])
        design_data = _json_from_file(files["design.json"])
        bom_data = _json_from_file(files["bom.json"])
        params = _parameters_from_design_json(design_data)
        manifest = None
        if "capability-manifest.json" in files:
            manifest = _json_from_file(files["capability-manifest.json"])
        project_title = ""
        if "project.json" in files:
            project_title = str(
                _json_from_file(files["project.json"]).get("title", "")
            )
        lesson = None
        if "lesson.json" in files:
            lesson = _json_from_file(files["lesson.json"])
    except (KeyError, TypeError, ValueError, UnicodeDecodeError):
        return None
    try:
        from .dossier import build_specification

        return build_specification(
            project_title=project_title,
            template_data=template_data,
            params=params,
            tier_boms=bom_data,
            assessment=assessment,
            code=None,
            manifest=manifest,
            lesson=lesson,
        )
    except Exception:
        return None


def export_signed_package(
    files: dict[str, bytes],
    assessment: RiskAssessment,
    out_path: str | Path,
    private_key_pem: bytes,
    specification: Any = None,
) -> Path:
    """Write the signed package. The sign-off gate runs first,
    exactly as designed: ``risk.ExportBlocked`` propagates until a
    named teacher's valid sign-off exists. The specification gate
    runs right after it, before any file is written: when
    ``specification`` is None it is taken from the package's own
    specification.json, or rebuilt from the package's template /
    design / BOM files -- and an export with no specification, or
    with one missing what_it_is, what_it_does, materials or
    limits, is refused."""
    risk.assert_export_ready(assessment)
    assert_specification_ready(
        _specification_for_package(files, assessment, specification)
    )
    return signing.export_package(files, out_path, private_key_pem)
