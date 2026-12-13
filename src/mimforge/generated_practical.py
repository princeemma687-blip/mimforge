"""Build a project-specific practical definition from a video analysis.

This is the general path for a practical that is NOT in the known
library: a teacher adds any practical video, the Muse
``analyse-video`` station (see :mod:`mimforge.muse_stations`) reports
what it saw, and this module turns that report into template data in
exactly the shape the existing machinery already consumes
(:func:`mimforge.templates.template_from_data` and everything
downstream of it: blueprint, worked example, variations, BOM,
control panel, scene props).

The builder is pure and deterministic: no network, no clock, no
randomness, no file access. The same analysis always builds the same
template data, including the same generated id.

Honesty rules (binding, mirroring the stations' own rules):

- The result is always labelled :data:`GENERATED_LABEL` -- built from
  this video, generated, teacher to confirm. It never claims to be a
  library practical, a syllabus practical, or a verified method.
- Nothing unseen is fabricated. Readings appear only when the
  analysis actually carries them (``readings``, or the numeric
  ``quantities`` the station reported seeing). When no readings were
  recovered the observation rows are empty and the worked result is
  absent -- never filled with plausible numbers. A bare unitless
  display number naming no quantity (a sewing machine display's
  "left value 1") is not a reading at all: it is dropped from the
  table and the recovered readings, named as dropped, never
  presented as a reading. A named quantity with a stated value
  but a missing unit stays, flagged unitless. A genuine count
  (organisms per quadrat, a tally) is a legitimate unitless
  reading: it stays, labelled as a count with its source span
  when one was recovered, and a mean of counts is shown only
  as a derived result. Readings and hazards the narration
  states in plain words are recovered locally from the
  transcript (see :mod:`mimforge.transcript_recovery`) and
  merged in, so a station reply that dropped them cannot lose
  the numbers the video itself stated.
- The transcript is a last-resort procedure source only, and only
  when it carries usable procedure wording: a degenerate
  transcript (empty, mostly punctuation or ellipses, fewer than
  four usable words, or no verb-bearing sentence) is refused
  plainly, and only sentences that open with a procedure action
  become steps -- intro narration never does. When there is no
  real title and no usable action wording, the title is the plain
  "Untitled task from video — teacher to confirm", never a title
  built from gibberish fragments.
- No derived formula, graph, expected value, or tolerance is
  invented. Verification is ``teacher_confirm``: a teacher confirms
  the apparatus, the steps, and any readings before the practical is
  trusted. A formula the analysis happened to mention is recorded in
  the metadata as unconfirmed, not wired into the machinery.
- Hazards are not guessed. When the analysis carries hazards
  with evidence -- the Worker's visible hazards, or hazards
  the transcript recovery named with their matched span --
  they are listed in the hazard profile with that evidence;
  otherwise the profile says plainly that hazards were not
  established from the video and a teacher must review them.
  No practical-specific hazard is claimed without evidence
  in the analysis.
- Tracking colour and expected area are not invented: the tracking
  block is empty and the metadata says why.
- Every step carries its cause -> effect: the cause is the step's
  own action wording, the effect is the visible change the video
  evidence states (wording, a recovered reading, or the
  template's expected observation), a teacher-confirm inference
  from the action wording plus the apparatus alone, or absent --
  never a plausible change invented for the step. The alignment
  record states sequence, apparatus and measured-behaviour
  coverage as fractions of what was recovered, with unrecovered
  items listed -- never a bare "100%".
- The machine is a task-shaped configuration of the platform
  (``bench_gantry``, ``mobile_base``, ``overhead_frame``,
  ``floor_station`` or ``projectile_enclosure`` -- see
  :data:`mimforge.design.DESIGN_CONFIGURATIONS`), selected
  deterministically from the task evidence or named by the
  design station when its catalogue configuration supports
  the task at least as well. The metadata exposes the
  configuration, the capability manifest (motions the task
  requires, each with whether the configuration supports
  it), the physical limitations, and the fitted
  alternatives. Where the 250 mm/s platform speed limit
  makes a task impossible at true speed (a projectile
  launch), the limitation is stated plainly and a fitted
  demonstration mode is offered for teacher approval; the
  limit is never raised. The end effector is the design's
  own only when it is in the catalogue
  (:data:`mimforge.muse_stations.END_EFFECTORS`); an unknown
  effector is dropped and counted as a warning, and the platform
  default is used only as a labelled platform default -- never
  presented as recovered from the video.
- Scene props are generic schematic boxes on the bench, one per
  apparatus item. They are placeholders for layout, not measured
  geometry, and no parts from any library practical are injected.
- When the analysis is missing, unreadable, or too thin to build
  from, the builder refuses plainly with reasons and returns no
  template data. Offline / no analysis means "cannot tell", never a
  guessed practical.

Two analysis shapes are accepted:

Current station payload (``VideoAnalysis`` or its dict):
``apparatus`` / ``materials`` / ``actions`` / ``sequence`` /
``quantities`` / ``confidence``.

Forward-compatible richer payload (dict, or an object carrying the
attributes): any of ``practical_title`` / ``title``, ``subject``,
``procedure_steps`` / ``steps``, ``measured_quantities``,
``variation_axes``, ``readings``, ``readability`` / ``readable`` /
``refusal_reasons``. Richer fields are used when present and ignored
when absent; they are never required.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from .assisted_analysis import ACTION_VOCABULARY, PROVENANCE, normalise_provenance
from .design import (
    catalogue_configuration,
    catalogue_motion,
    design_configuration_record,
)
from .identification import (
    cause_effect_for_step,
    cause_effect_summary,
    transcript_effect_match,
)
from .muse_stations import END_EFFECTORS, PLATFORM_MODULES

__all__ = [
    "GENERATED_LABEL",
    "GENERATED_PREFIX",
    "PLATFORM_DEFAULT_END_EFFECTOR",
    "GeneratedPracticalResult",
    "build_generated_practical",
]

#: The exact label every generated practical carries.
GENERATED_LABEL = (
    "BUILT FROM THIS VIDEO — GENERATED PRACTICAL, TEACHER TO CONFIRM"
)

#: Prefix on every generated practical / template id, so a generated
#: practical can never collide with (or masquerade as) a library one.
GENERATED_PREFIX = "generated-"

#: The standard platform's gripper. Used only when no valid design
#: effector was supplied, and always labelled as a platform default.
PLATFORM_DEFAULT_END_EFFECTOR = "two_prong_gripper"

_PLATFORM_ID = "bench_gantry"
_VOCABULARY = frozenset(ACTION_VOCABULARY)

#: Confidence floors. A reported overall confidence below the first
#: floor, or a reported apparatus confidence below the second, means
#: the analysis itself says the video could not be read well enough
#: to build from. A confidence dict of all zeros is how the station
#: validator spells "not reported", so zeros alone never refuse.
_MIN_OVERALL_CONFIDENCE = 0.35
_MIN_APPARATUS_CONFIDENCE = 0.25
_LOW_CONFIDENCE_WARNING = 0.6

_MAX_APPARATUS = 24
_MAX_STEPS = 24
_MAX_COLUMNS = 16
_MAX_ROWS = 64
_MAX_SCENE_PROPS = 12
_MAX_TEXT = 600

#: Names that identify nothing. An "apparatus" list of these is not
#: evidence of a practical.
_GENERIC_NAMES = frozenset(
    {
        "object",
        "objects",
        "item",
        "items",
        "equipment",
        "apparatus",
        "thing",
        "things",
        "material",
        "materials",
        "unknown",
        "unknown object",
        "other",
    }
)

#: Names that are materials / substrates / consumables, never
#: apparatus: a "soil" or "clay" entry names what the practical
#: works on, not a piece of equipment, and a material carried as
#: apparatus becomes the apparatus of every step (and the title).
#: An apparatus entry whose name is one of these -- or ends in
#: one, e.g. "grey fabric", "trapped water" -- is moved to the
#: materials list instead. A vessel holding one ("beaker of
#: water") is still apparatus: the head noun is the vessel.
_MATERIAL_NAMES = frozenset(
    {
        "soil", "clay", "water", "yarn", "fabric", "cloth",
        "wood", "tree", "sand", "wax", "dough", "yam", "oil",
        "paint", "glue", "dye", "wool", "cotton", "leather",
        "salt", "sugar", "flour", "rice", "leaf", "leaves",
        "branch", "wall", "floor", "ground",
    }
)

_VESSEL_HEADS = frozenset(
    {
        "beaker", "flask", "bottle", "cup", "bowl", "jug",
        "pot", "container", "glass", "tank", "tray", "dish",
        "tube", "jar", "bucket",
    }
)


def _is_material_name(name: str) -> bool:
    """True when ``name`` names a material/substrate rather than
    a piece of apparatus (see ``_MATERIAL_NAMES``)."""
    key = _norm_key(name)
    if key in _MATERIAL_NAMES:
        return True
    words = key.split()
    if len(words) <= 3 and words and words[-1] in _MATERIAL_NAMES:
        # "grey fabric", "trapped water" -- but "beaker of
        # water" is a vessel holding water, not water itself.
        if words[0] not in _VESSEL_HEADS:
            return True
    return False


_UNREADABLE_WORDS = (
    "unreadable",
    "not readable",
    "cannot read",
    "could not read",
    "too dark",
    "too blurry",
    "blurry",
    "out of focus",
    "obscured",
    "no practical",
    "not a practical",
)

# Keyword -> motion primitive, for steps whose wording is explicit
# but which carry no vocabulary action. Every value is in
# ACTION_VOCABULARY by construction; the mapping only ever chooses
# among the platform's own primitives. Matching is on WHOLE WORDS
# (see _primitives_for_text): "mix" must not fire on "mixture",
# and "drop" must not fire on "dropwise" -- a bare substring
# match lets any short word hide inside a longer one.
_PRIMITIVE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("pour", ("pour", "decant", "add drop", "drip", "titrate",
              "titration", "dropwise", "drop by drop",
              "drop-by-drop", "filter")),
    ("heat", ("heat", "warm", "boil", "burner", "flame")),
    ("mix", ("mix", "stir", "shake", "swirl")),
    ("cut", ("cut", "trim", "slice")),
    ("read", ("read", "record", "measure", "note the", "observe",
              "sight", "count", "time the", "weigh")),
    ("release", ("release", "drop", "let go", "remove the mass")),
    ("grasp", ("grasp", "pick up", "grip", "clamp", "attach",
               "hang", "fix")),
    ("rotate", ("rotate", "turn", "twist", "roll")),
    ("oscillate", ("oscillate", "swing", "vibrate")),
    ("hold", ("hold", "keep still", "wait", "steady")),
    ("translate", ("move", "lower", "raise", "lift", "place",
                   "slide", "position", "put", "set", "bring",
                   "return", "replace", "trace", "draw", "focus")),
    ("reach", ("reach",)),
)

#: Phrases that name pouring drop by drop. When one of these
#: matched, a bare "drop" must not ALSO fire "release": adding
#: liquid dropwise is pouring, not releasing an object.
_DROPWISE_PHRASES = ("dropwise", "drop by drop", "drop-by-drop")


# ---------------------------------------------------------------- result


@dataclass(frozen=True)
class GeneratedPracticalResult:
    """The outcome of one :func:`build_generated_practical` call.

    ``status`` is ``"ok"`` (``template_data`` is built and passes
    ``templates.template_from_data``) or ``"refused"``
    (``template_data`` is None and ``reasons`` says plainly why).
    ``warnings`` carries non-fatal honesty notes on an ``"ok"``
    result: dropped entries, a defaulted end effector, low
    confidence. ``recovered_readings`` is every numeric value the
    analysis actually carried, as ``{name, value, unit, source}``
    dicts; ``variation_axes`` is the axes the template declares,
    each labelled with its source. ``verification_outcome`` is
    the explicit verification outcome for the generated
    practical: ``{"status": "teacher_confirm", "outcome":
    "NOT VERIFIED — TEACHER TO CONFIRM", ...}`` -- never a PASS,
    because no worked result was recovered from the video.
    ``cause_effect`` is the per-step cause -> effect pairs
    (see :func:`mimforge.identification.extract_cause_effect`):
    each step's cause is its own action wording and its effect
    is the visible change the video evidence states, a
    teacher-confirm inference from the action wording alone,
    or absent -- never invented. ``alignment_record`` is the
    alignment of the built practical against the video
    evidence it was built from (sequence, apparatus,
    measured behaviour), as fractions of what was recovered,
    with unrecovered items listed -- never a bare "100%".
    """

    status: str
    template_data: Optional[dict] = None
    reasons: tuple = ()
    warnings: tuple = ()
    label: str = GENERATED_LABEL
    provenance: str = PROVENANCE
    source_name: str = ""
    title: str = ""
    practical_id: str = ""
    end_effector: str = ""
    end_effector_source: str = ""
    confidence: dict = field(default_factory=dict)
    recovered_readings: tuple = ()
    not_recovered: tuple = ()
    variation_axes: tuple = ()
    verification_outcome: dict = field(default_factory=dict)
    cause_effect: tuple = ()
    alignment_record: dict = field(default_factory=dict)
    #: Every item the video evidence could not identify, in
    #: the plain "not identified — teacher to confirm" form.
    #: Present on every result, built or refused: a refusal is
    #: a cannot-identify answer, never a bare failure.
    cannot_identify: tuple = ()
    #: What WAS recovered (apparatus, steps, readings, effects,
    #: hazards), for the answer's identified half.
    identified: dict = field(default_factory=dict)
    #: Suggested fits offered to the teacher (validated,
    #: status pending/approved/declined). An unapproved fit
    #: never enters the practical.
    fit_proposals: tuple = ()
    #: Fits the teacher approved and that were applied, each
    #: labelled fitted -- never recovered.
    fitted_items: tuple = ()
    #: The distinct-tests completeness record (signalled vs
    #: accounted, recovered tests, missing tests).
    completeness: dict = field(default_factory=dict)
    #: The task-shaped design configuration id (catalogue:
    #: bench_gantry / mobile_base / overhead_frame /
    #: floor_station / projectile_enclosure).
    design_configuration: str = ""
    #: Motions the task requires, each with whether the
    #: chosen configuration supports it.
    capability_manifest: tuple = ()
    #: Plain statements of what the configuration cannot do
    #: for this task (including the 250 mm/s speed limit
    #: where it prevents true-speed execution).
    physical_limitations: tuple = ()
    #: Fitted alternatives offered for teacher approval
    #: where the configuration cannot do the task as shown.
    fitted_alternatives: tuple = ()

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def labels(self) -> tuple:
        """Every label the artefact carries, generated label first."""
        return (self.label, self.provenance)

    def plain(self) -> str:
        """The one-line status, in the stations' plain style.
        A refusal is a cannot-identify ANSWER naming what is
        missing -- never a bare failure."""
        if self.ok:
            line = (
                "GENERATED PRACTICAL: BUILT FROM THIS VIDEO — "
                "TEACHER TO CONFIRM"
            )
            if self.cannot_identify:
                line += (
                    f" — {len(self.cannot_identify)} ITEM(S) "
                    "NOT IDENTIFIED, LISTED FOR THE TEACHER"
                )
            pending = [
                fit for fit in self.fit_proposals
                if fit.get("status") == "pending"
            ]
            if pending:
                line += (
                    f"; {len(pending)} SUGGESTED FIT(S) AWAIT "
                    "TEACHER APPROVAL"
                )
            return line
        detail = "; ".join(self.reasons) or "the video could not be read"
        missing = "; ".join(self.cannot_identify)
        line = (
            "ANSWERED — CANNOT IDENTIFY FROM THIS VIDEO: "
            f"NO BLUEPRINT COULD BE BUILT — {detail}"
        )
        if missing:
            line += f". WHAT COULD NOT BE IDENTIFIED: {missing}"
        return line

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "template_data": self.template_data,
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
            "label": self.label,
            "labels": list(self.labels),
            "provenance": self.provenance,
            "source_name": self.source_name,
            "title": self.title,
            "practical_id": self.practical_id,
            "end_effector": self.end_effector,
            "end_effector_source": self.end_effector_source,
            "confidence": dict(self.confidence),
            "recovered_readings": [dict(r) for r in self.recovered_readings],
            "not_recovered": list(self.not_recovered),
            "variation_axes": [dict(a) for a in self.variation_axes],
            "verification_outcome": dict(self.verification_outcome),
            "cause_effect": [dict(c) for c in self.cause_effect],
            "alignment_record": dict(self.alignment_record),
            "cannot_identify": list(self.cannot_identify),
            "identified": copy.deepcopy(self.identified),
            "fit_proposals": [dict(f) for f in self.fit_proposals],
            "fitted_items": [dict(f) for f in self.fitted_items],
            "completeness": copy.deepcopy(self.completeness),
            "design_configuration": self.design_configuration,
            "capability_manifest": [
                dict(entry) for entry in self.capability_manifest
            ],
            "physical_limitations": list(self.physical_limitations),
            "fitted_alternatives": list(self.fitted_alternatives),
        }


# ---------------------------------------------------------------- helpers


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _clean(value: Any, max_chars: int = _MAX_TEXT) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:max_chars].strip()


def _norm_key(name: str) -> str:
    return " ".join(str(name).strip().lower().split())


def _slug(text: str, max_chars: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    if len(slug) > max_chars:
        slug = slug[:max_chars].rsplit("-", 1)[0].strip("-")
    return slug or "practical"


def _column_key(name: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_")
    if not key:
        key = "quantity"
    if key[0].isdigit():
        key = f"q_{key}"
    return key[:64]


_ANALYSIS_FIELDS = (
    "apparatus", "materials", "actions", "sequence", "quantities",
    "confidence", "provenance", "practical_title", "title",
    "task_name", "video_title", "subject",
    "procedure_steps", "steps", "measured_quantities",
    "variation_axes", "readings", "readability", "readable",
    "refusal_reasons", "derived_quantities", "formula", "graph_spec",
    "status", "technique_notes", "teaching_points", "tips",
)

_DESIGN_FIELDS = (
    "modules", "end_effector", "dimensions_mm", "script_steps",
    "notes", "parameters", "provenance",
    "configuration", "required_motions", "capability_manifest",
)


def _as_dict(obj: Any, fields: tuple) -> Optional[dict]:
    """``obj`` as a plain dict: a dict passes through (copied), a
    station dataclass goes through its ``to_dict``, and any richer
    attributes the object carries are merged over the top so a
    forward-compatible analysis object keeps its extra fields."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return dict(obj)
    out: dict = {}
    to_dict = getattr(obj, "to_dict", None)
    if callable(to_dict):
        try:
            produced = to_dict()
        except Exception:
            produced = None
        if isinstance(produced, dict):
            out.update(produced)
    for name in fields:
        if name in out:
            continue
        if hasattr(obj, name):
            value = getattr(obj, name)
            if value is not None:
                out[name] = value
    return out or None


def _entry_dict(entry: Any) -> Optional[dict]:
    """One list entry (apparatus, material, action, step) as a dict.
    A bare string is a name; a dataclass entry goes through its
    ``to_dict`` / attributes; anything else is unusable."""
    if isinstance(entry, dict):
        return entry
    if isinstance(entry, str):
        return {"name": entry} if entry.strip() else None
    to_dict = getattr(entry, "to_dict", None)
    if callable(to_dict):
        try:
            produced = to_dict()
        except Exception:
            produced = None
        if isinstance(produced, dict):
            return produced
    out = {}
    for name in (
        "name", "quantity", "notes", "specification", "consumable",
        "label", "t_seconds", "title", "narration", "detail",
        "action", "apparatus_refs", "unit", "role", "value",
        "source", "values_seen", "readable", "reasons",
    ):
        if hasattr(entry, name):
            out[name] = getattr(entry, name)
    return out or None


def _string_list(value: Any, max_items: int = 16) -> list:
    if isinstance(value, str):
        text = _clean(value)
        return [text] if text else []
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for item in value:
        text = _clean(item)
        if text:
            out.append(text)
        if len(out) >= max_items:
            break
    return out


# ------------------------------------------------------- refusal evidence


def _refusal_evidence(data: dict) -> list:
    """Plain refusal reasons the analysis itself carries: explicit
    refusal reasons, an unreadable flag, an unavailable status, or
    confidence too low to build from."""
    reasons: list = []

    status = _clean(data.get("status")).lower()
    if status in (
        "unavailable", "offline", "not_set_up", "off", "capped",
        "invalid_response", "no_frames", "refused", "unreadable",
    ):
        reasons.append(
            "No usable video analysis is available, so we cannot "
            "tell what practical this video shows."
        )

    for reason in _string_list(data.get("refusal_reasons")):
        reasons.append(reason)

    if data.get("readable") is False:
        reasons.append(
            "The video analysis reports that this video could not "
            "be read clearly enough to build a practical from it."
        )

    readability = data.get("readability")
    if isinstance(readability, bool):
        if readability is False:
            reasons.append(
                "The video analysis reports that this video could "
                "not be read clearly enough to build a practical "
                "from it."
            )
    elif _is_number(readability):
        if float(readability) < _MIN_OVERALL_CONFIDENCE:
            reasons.append(
                "The video analysis reports readability too low to "
                "build a practical from this video."
            )
    elif isinstance(readability, str):
        lowered = readability.strip().lower()
        if any(word in lowered for word in _UNREADABLE_WORDS):
            reasons.append(
                "The video analysis reports that this video could "
                "not be read clearly enough to build a practical "
                "from it."
            )
    elif isinstance(readability, dict):
        if readability.get("readable") is False:
            reasons.append(
                "The video analysis reports that this video could "
                "not be read clearly enough to build a practical "
                "from it."
            )
        label = _clean(
            readability.get("status") or readability.get("label") or ""
        ).lower()
        if any(word in label for word in _UNREADABLE_WORDS):
            reasons.append(
                "The video analysis reports that this video could "
                "not be read clearly enough to build a practical "
                "from it."
            )
        score = readability.get("score", readability.get("confidence"))
        if _is_number(score) and float(score) < _MIN_OVERALL_CONFIDENCE:
            reasons.append(
                "The video analysis reports readability too low to "
                "build a practical from this video."
            )
        if readability.get("readable") is False:
            for reason in _string_list(readability.get("reasons")):
                reasons.append(reason)

    confidence = _normalise_confidence(data.get("confidence"))
    reported = {k: v for k, v in confidence.items() if v > 0}
    if reported:
        overall = reported.get("overall")
        effective = overall if overall is not None else max(reported.values())
        if effective < _MIN_OVERALL_CONFIDENCE:
            reasons.append(
                "The video analysis confidence is too low to build "
                "a practical from this video."
            )
        apparatus_conf = reported.get("apparatus")
        if (
            apparatus_conf is not None
            and apparatus_conf < _MIN_APPARATUS_CONFIDENCE
        ):
            reasons.append(
                "The apparatus in this video could not be identified "
                "confidently enough to build a practical from it."
            )

    # De-duplicate, preserving order.
    seen: set = set()
    unique = []
    for reason in reasons:
        if reason not in seen:
            seen.add(reason)
            unique.append(reason)
    return unique


def _normalise_confidence(value: Any) -> dict:
    if _is_number(value):
        return {"overall": min(1.0, max(0.0, float(value)))}
    if not isinstance(value, dict):
        return {}
    out = {}
    for key, item in value.items():
        if isinstance(key, str) and _is_number(item):
            out[key.strip().lower()] = min(1.0, max(0.0, float(item)))
    return out


# ------------------------------------------------------------- apparatus



#: Filming equipment: gear that records the video rather than
#: taking part in the practical (mirrors the correction
#: validator's rule in muse_correction). Measurement cameras
#: are exempt: a thermal camera IS the apparatus.
_FILMING_GEAR_TOKENS = frozenset(
    {"camera", "tripod", "gimbal", "camcorder", "webcam", "filming"}
)
_FILMING_GEAR_PHRASES = (
    "phone stand",
    "camera stand",
    "phone tripod",
    "video camera",
)
_FILMING_EXEMPT_TOKENS = frozenset({"obscura", "thermal", "infrared"})
_FILMING_TASK_WORDS = frozenset(
    {
        "film",
        "filming",
        "photograph",
        "photography",
        "videograph",
        "videography",
        "camerawork",
    }
)


def _is_filming_gear_name(name: str) -> bool:
    tokens = set(re.findall(r"[a-z]+", str(name or "").lower()))
    if tokens & _FILMING_EXEMPT_TOKENS:
        return False
    if tokens & _FILMING_GEAR_TOKENS:
        return True
    lowered = _norm_key(name)
    return any(phrase in lowered for phrase in _FILMING_GEAR_PHRASES)


def _is_filming_task(data: dict) -> bool:
    """True when the practical itself is filming/photography,
    judged from its own task wording (title, sequence, step
    titles/details) -- never from transcript meta-mentions."""
    texts = [
        str(data.get("practical_title") or data.get("title") or ""),
        str(data.get("sequence") or ""),
    ]
    for step in data.get("procedure_steps") or []:
        if isinstance(step, dict):
            texts.append(str(step.get("title") or ""))
            texts.append(str(step.get("detail") or ""))
    tokens = set(re.findall(r"[a-z]+", " ".join(texts).lower()))
    return bool(tokens & _FILMING_TASK_WORDS)


def _normalise_apparatus(data: dict, warnings: list) -> tuple:
    """(apparatus list, materials list) for the template.

    Apparatus entries are de-duplicated case-insensitively (the
    larger stated quantity wins -- a repeated sighting of the same
    item is not a second item; notes from every sighting are kept).
    Materials are kept separate from apparatus: entries the
    analysis lists under ``materials`` go to the materials list
    only, and an ``apparatus`` entry that names a material or
    substrate (soil, clay, water, yarn, fabric, wood, tree, ...)
    is moved to materials too -- a material carried as apparatus
    becomes the apparatus of every step and the title. The
    distinction the analysis made is recorded in the generated
    metadata, so nothing is lost, only placed correctly."""
    apparatus: list = []
    by_key: dict = {}
    materials: list = []

    def add_material(name, notes):
        if _norm_key(name) not in {_norm_key(m["name"]) for m in materials}:
            materials.append({"name": name, "notes": notes})

    def add(name, quantity, specification, consumable):
        key = _norm_key(name)
        if key in by_key:
            existing = by_key[key]
            existing["quantity"] = max(existing["quantity"], quantity)
            existing["consumable"] = bool(
                existing["consumable"] or consumable
            )
            if specification and specification not in existing["specification"]:
                existing["specification"] = (
                    f"{existing['specification']}; {specification}"
                    if existing["specification"]
                    else specification
                )
            return existing
        entry = {
            "name": name,
            "quantity": quantity,
            "specification": specification,
            "consumable": bool(consumable),
        }
        by_key[key] = entry
        apparatus.append(entry)
        return entry

    raw_apparatus = data.get("apparatus")
    if isinstance(raw_apparatus, (list, tuple)):
        for raw in raw_apparatus:
            entry = _entry_dict(raw)
            if entry is None:
                warnings.append("An unusable apparatus entry was dropped.")
                continue
            name = _clean(entry.get("name"), 120)
            if not name or _norm_key(name) in _GENERIC_NAMES:
                warnings.append(
                    "An apparatus entry that named nothing specific "
                    "was dropped."
                )
                continue
            specification = _clean(
                entry.get("specification")
                or entry.get("spec")
                or entry.get("notes")
                or ""
            )
            if _is_filming_gear_name(name) and not _is_filming_task(data):
                # Filming gear records the video; it is not
                # apparatus the practical uses (s54: a camera
                # tripod carried as candle-making apparatus).
                # The correction validator strips it when a
                # correction names it; the builder is the last
                # gate for analyse-side bleed and for reviews
                # that never answered, so it strips it here
                # too -- recorded, never silent.
                warnings.append(
                    f"'{name}' is filming equipment, not "
                    "apparatus for this practical, so it was "
                    "dropped."
                )
                continue
            if _is_material_name(name):
                # A material named as apparatus: it is what the
                # practical works on, not equipment.
                add_material(name, specification)
                warnings.append(
                    f"'{name}' is a material, not apparatus, so it "
                    "was listed under materials instead."
                )
                continue
            quantity_raw = entry.get("quantity", 1)
            if _is_number(quantity_raw):
                if float(quantity_raw) <= 0:
                    warnings.append(
                        f"Apparatus '{name}' was dropped: the analysis "
                        "gave it no quantity."
                    )
                    continue
                quantity = max(1, int(round(float(quantity_raw))))
            else:
                quantity = 1
            add(name, quantity, specification,
                bool(entry.get("consumable")))

    raw_materials = data.get("materials")
    if isinstance(raw_materials, (list, tuple)):
        for raw in raw_materials:
            entry = _entry_dict(raw)
            if entry is None:
                continue
            name = _clean(entry.get("name"), 120)
            if not name or _norm_key(name) in _GENERIC_NAMES:
                continue
            notes = _clean(entry.get("notes") or entry.get("specification") or "")
            add_material(name, notes)

    for entry in apparatus:
        if not entry["specification"]:
            entry["specification"] = (
                "Seen in the video; specification not recovered — "
                "teacher to confirm."
            )
    return apparatus[:_MAX_APPARATUS], materials


# ----------------------------------------------------------------- steps


def _primitives_for_text(text: str) -> list:
    """Vocabulary primitives the wording names, in the order the
    wording names them (a step that lowers and then reads carries
    both). ``hold`` when the wording names no action. Matching is
    on WHOLE WORDS (word boundaries): "mix" does not fire on
    "mixture" -- filtering a mixture is pouring, not mixing --
    "drop" does not fire on "dropwise", and "read" does not fire
    on "already". A step that pours drop by drop carries "pour"
    only: when a dropwise phrase matched, a "release" fired by
    the bare word "drop" alone is suppressed (adding liquid
    dropwise is pouring, not releasing an object) -- unless
    "release" was also named some other way ("let go",
    "remove the mass")."""
    lowered = f" {text.lower()} "
    found: list = []
    for primitive, keywords in _PRIMITIVE_KEYWORDS:
        hits: list = []
        matched: list = []
        for keyword in keywords:
            match = re.search(
                rf"\b{re.escape(keyword.strip())}\b", lowered
            )
            if match is not None:
                hits.append(match.start())
                matched.append(keyword)
        if hits:
            found.append((min(hits), primitive, matched))
    if any(
        re.search(rf"\b{re.escape(phrase)}\b", lowered)
        for phrase in _DROPWISE_PHRASES
    ):
        found = [
            (position, primitive, matched)
            for position, primitive, matched in found
            if not (
                primitive == "release" and matched == ["drop"]
            )
        ]
    if not found:
        return ["hold"]
    found.sort()
    return [primitive for _, primitive, _ in found[:3]]


def _valid_primitives(value: Any) -> list:
    """Vocabulary motion primitives from an explicit step field:
    strings, or ``{type: ...}`` dicts. Anything outside the
    vocabulary is dropped, never passed through."""
    out: list = []
    if isinstance(value, str):
        candidates = [value]
    elif isinstance(value, (list, tuple)):
        candidates = list(value)
    else:
        candidates = []
    for candidate in candidates:
        if isinstance(candidate, dict):
            candidate = candidate.get("type") or candidate.get("action")
        if isinstance(candidate, str):
            name = candidate.strip().lower()
            if name in _VOCABULARY and name not in out:
                out.append(name)
    return out


def _resolve_refs(refs: Any, apparatus: list, warnings: list) -> list:
    """Apparatus refs that resolve to a real apparatus entry,
    rewritten to that entry's exact name. Unresolvable refs are
    dropped with a warning -- a step never points at apparatus the
    template does not list."""
    by_key = {_norm_key(a["name"]): a["name"] for a in apparatus}
    out: list = []
    for ref in _string_list(refs, max_items=24):
        resolved = by_key.get(_norm_key(ref))
        if resolved is None:
            # A ref naming part of an apparatus name ("beaker" for
            # "beaker of water") resolves only when it is unambiguous.
            matches = [
                name for key, name in by_key.items()
                if _norm_key(ref) in key or key in _norm_key(ref)
            ]
            if len(matches) == 1:
                resolved = matches[0]
        if resolved is None:
            warnings.append(
                f"A step referred to '{ref}', which is not in the "
                "apparatus list; that reference was dropped."
            )
        elif resolved not in out:
            out.append(resolved)
    return out


def _refs_mentioned(text: str, apparatus: list) -> list:
    """Apparatus items the step wording actually mentions."""
    lowered = text.lower()
    out = []
    for entry in apparatus:
        name = entry["name"].lower()
        if name in lowered:
            out.append(entry["name"])
            continue
        # The head noun of a qualified name ("spring balance" in
        # "read the balance") counts only when it is distinctive.
        head = name.split()[-1]
        if len(head) >= 5 and re.search(rf"\b{re.escape(head)}\b", lowered):
            owners = [
                a for a in apparatus
                if a["name"].lower().split()[-1] == head
            ]
            if len(owners) == 1:
                out.append(entry["name"])
    return out


def _step_title(text: str, fallback: str) -> str:
    words = _clean(text, 200).rstrip(".").split()
    if not words:
        return fallback
    title = " ".join(words[:9])
    if len(words) > 9:
        title += "…"
    return title[0].upper() + title[1:]


#: First verbs that make a step a presentation note, not a
#: machine procedure step: "Show the voltmeter", "Explain the
#: instructions on the board", "Display the results". Such a
#: step names no action the machine can do -- it is dropped
#: from the procedure (and listed as a presentation note in
#: the metadata), never carried as a procedure step. A
#: "demonstrate" step that names a real action ("Demonstrate
#: how to focus the microscope") is kept: it carries a
#: vocabulary primitive, so the filter below does not fire.
_SHOW_EXPLAIN_VERBS = (
    "show", "explain", "display", "describe", "present",
    "demonstrate", "write", "note", "state", "tell", "discuss",
    "introduce", "outline",
)


def _is_show_explain_only(text: str) -> bool:
    """True when a step's wording is only a show/explain/
    display instruction with no action in it."""
    cleaned = re.sub(r"^\s*(step\s*)?\d{1,2}[.)]\s*", "", _clean(text))
    if not cleaned:
        return False
    # Nominal presentation steps ("Instrument shown on table
    # with on-screen text explaining...", "Presenter stands
    # behind table with no manipulation shown") carry no
    # machine action either: presentation markers plus no
    # manipulation primitive means presentation, not procedure.
    lowered = cleaned.lower()
    presentation_markers = (
        "shown on", "on-screen text", "on screen text",
        "presenter stands", "stands behind", "no manipulation",
        "explaining", "is shown", "are shown",
    )
    if any(marker in lowered for marker in presentation_markers):
        if _primitives_for_text(cleaned) == ["hold"]:
            return True
    first = cleaned.split()[0].strip(".,:;").lower()
    if first not in _SHOW_EXPLAIN_VERBS:
        return False
    return _primitives_for_text(cleaned) == ["hold"]


#: Hand tools a hand-only craft's steps may name. When no
#: apparatus was named in the analysis, tools named in the
#: steps become the apparatus (labelled unconfirmed); when
#: no tool is named either, the hands entry stands in.
_HAND_TOOLS = (
    "needle", "crochet hook", "knitting needle", "loom",
    "reed", "scissors", "paintbrush", "brush", "pencil",
    "knife", "hammer", "saw", "screwdriver", "chisel",
    "trowel", "spatula", "whisk", "rolling pin", "hook",
)


def _tools_named_in_steps(steps: list) -> list:
    """Hand-tool names the procedure wording itself mentions,
    in first-mention order."""
    found: list = []
    for step in steps:
        text = f"{step.get('title', '')} {step.get('narration', '')}"
        lowered = text.lower()
        for tool in _HAND_TOOLS:
            if tool in found:
                continue
            if re.search(rf"\b{re.escape(tool)}\b", lowered):
                found.append(tool)
    return found


def _technique_notes_for_entry(entry: dict) -> list:
    """Technique notes the analysis supplied for one step --
    carried, never invented. A step entry may carry them as
    ``notes`` / ``technique_notes`` / ``teaching_points`` /
    ``tips``."""
    notes: list = []
    for field_name in (
        "technique_notes", "teaching_points", "tips", "notes",
    ):
        notes.extend(_string_list(entry.get(field_name), max_items=8))
    seen: set = set()
    unique = []
    for note in notes:
        if note not in seen:
            seen.add(note)
            unique.append(note)
    return unique


def _make_step(order, title, narration, primitives, refs,
               expected="", check="", safety=None, notes=None,
               video_effect="", corrected_effect=False) -> dict:
    if (
        not expected
        and "pour" in primitives
        and re.search(r"\bfilter\b", narration.lower())
    ):
        # The "filter" wording was read as a pour (filtering is
        # pouring through a filter). That reading is a guess
        # about the wording, so it is named here -- but only
        # when no explicit expected observation was supplied:
        # an explicit observation is the analysis speaking, and
        # it is never overwritten with a guess about the wording.
        expected = (
            "Teacher to confirm: this step was read as pouring "
            "(filtering) from the video wording; confirm what "
            "should be observed at this step."
        )
    step = {
        "id": f"step-{order}",
        "order": order,
        "title": title,
        "narration": narration,
        "motion_primitives": [{"type": p} for p in primitives],
        "apparatus_refs": refs,
        "expected_observation": expected or (
            "Teacher to confirm what should be observed at this "
            "step; it was not recovered from the video analysis."
        ),
        "check_question": check,
        "safety_notes": list(safety or []),
    }
    if notes:
        # Technique the analysis supplied for this step
        # (claw grip, bevel orientation, ...), carried
        # verbatim -- never invented here.
        step["notes"] = list(notes)
    if video_effect:
        # The visible result the video analysis itself saw
        # for this step (the Worker's step effect), carried
        # verbatim: the cause-effect attach turns it into the
        # step's recovered effect, never overwritten by a
        # generic inference.
        step["video_effect"] = video_effect
    if corrected_effect:
        # The review corrected this effect, with frame or
        # transcript evidence cited in the review's changes
        # list: the cause-effect attach lets it outrank a
        # wording-stated clause (see _attach_cause_effect).
        # The flag rides only on steps the review actually
        # corrected; an uncorrected effect never carries it,
        # so an uncorrected wording-stated outcome still
        # stands as before.
        step["corrected_effect"] = True
    return step


def _explicit_steps(data: dict, apparatus: list, warnings: list,
                    dropped: Optional[list] = None) -> list:
    """Explicit procedure steps, in the analysis's own order --
    never re-sorted. A step whose wording is only a show /
    explain / display instruction is a presentation note, not
    a machine procedure step: it is dropped from the steps
    (recorded in ``dropped`` and warned about) and never
    becomes a procedure step."""
    raw = data.get("procedure_steps")
    if not isinstance(raw, (list, tuple)) or not raw:
        raw = data.get("steps")
    if not isinstance(raw, (list, tuple)):
        return []
    steps = []
    for item in raw:
        if isinstance(item, str):
            text = _clean(item)
            if not text:
                continue
            if _is_show_explain_only(text):
                if dropped is not None:
                    dropped.append(text)
                warnings.append(
                    "A show/explain step ('"
                    + _clean(text, 80)
                    + "') is a presentation note, not a machine "
                    "procedure step; it was not carried as a step."
                )
                continue
            steps.append(_make_step(
                len(steps) + 1,
                _step_title(text, f"Step {len(steps) + 1}"),
                text,
                _primitives_for_text(text),
                _refs_mentioned(text, apparatus),
            ))
            continue
        entry = _entry_dict(item)
        if entry is None:
            continue
        narration = _clean(
            entry.get("narration")
            or entry.get("detail")
            or entry.get("description")
            or entry.get("text")
            or ""
        )
        title = _clean(entry.get("title") or "", 160)
        if not narration and not title:
            continue
        if not narration:
            narration = title
        if not title:
            title = _step_title(narration, f"Step {len(steps) + 1}")
        if _is_show_explain_only(
            f"{title}. {narration}" if title != narration else narration
        ):
            dropped_text = title if title else narration
            if dropped is not None:
                dropped.append(dropped_text)
            warnings.append(
                "A show/explain step ('"
                + _clean(dropped_text, 80)
                + "') is a presentation note, not a machine "
                "procedure step; it was not carried as a step."
            )
            continue
        primitives = _valid_primitives(
            entry.get("motion_primitives")
            or entry.get("action")
            or entry.get("actions")
        )
        if not primitives:
            primitives = _primitives_for_text(f"{title} {narration}")
        refs_raw = entry.get("apparatus_refs") or entry.get("apparatus")
        refs = (
            _resolve_refs(refs_raw, apparatus, warnings)
            if refs_raw
            else _refs_mentioned(f"{title} {narration}", apparatus)
        )
        steps.append(_make_step(
            len(steps) + 1,
            title,
            narration,
            primitives,
            refs,
            expected=_clean(entry.get("expected_observation") or ""),
            check=_clean(entry.get("check_question") or ""),
            safety=_string_list(entry.get("safety_notes")),
            notes=_technique_notes_for_entry(entry),
            video_effect=_clean(entry.get("effect") or "", 300),
            corrected_effect=bool(
                entry.get("review_corrected_effect")
            ),
        ))
        if len(steps) >= _MAX_STEPS:
            break
    return steps


#: Base-form verbs that can anchor a procedure step, for the
#: transcript fallback only. The robot vocabulary's own action
#: words (single words from :data:`_PRIMITIVE_KEYWORDS`), plus
#: ordinary procedure verbs the robot vocabulary does not name
#: (crafts, cooking, sport, bench work). Show/explain verbs
#: ("show", "explain", "display", ...) are deliberately NOT
#: here: "Show the voltmeter" names no action the machine can
#: do. Vague verbs ("have", "get", "be") are not here either:
#: "I have for you ..." is narration, not a step.
_TRANSCRIPT_ACTION_VERBS = frozenset(
    {
        # Robot-vocabulary action words.
        "pour", "decant", "drip", "titrate", "filter",
        "heat", "warm", "boil", "mix", "stir", "shake", "swirl",
        "cut", "trim", "slice", "read", "record", "measure",
        "observe", "count", "weigh", "release", "drop",
        "grasp", "pick", "grip", "clamp", "attach", "hang",
        "fix", "rotate", "turn", "twist", "roll", "oscillate",
        "swing", "vibrate", "hold", "wait", "move", "lower",
        "raise", "lift", "place", "slide", "position", "put",
        "set", "bring", "return", "replace", "trace", "draw",
        "focus", "reach",
        # Ordinary procedure verbs.
        "fold", "sew", "stitch", "thread", "tie", "weave",
        "knit", "crochet", "knot", "knead", "whisk", "beat",
        "paint", "drill", "screw", "hammer", "nail", "glue",
        "tape", "wrap", "peel", "grate", "chop", "dice",
        "mince", "fry", "bake", "grill", "roast", "melt",
        "freeze", "steam", "spread", "sprinkle", "scoop",
        "serve", "plug", "switch", "start", "stop", "open",
        "close", "lock", "unlock", "connect", "disconnect",
        "press", "squeeze", "push", "pull", "bend", "stretch",
        "jump", "run", "walk", "kick", "throw", "catch",
        "dribble", "bounce", "balance", "breathe", "tuck",
        "stare", "look", "choose", "repeat", "continue",
        "finish", "check", "test", "try", "watch", "clean",
        "wash", "rinse", "dry", "wipe", "cover", "remove",
        "add", "fill", "empty", "light", "carry", "fetch",
        "take", "make", "do", "keep", "give", "change",
        "adjust", "select", "insert", "fit", "mount",
        "tighten", "loosen", "calibrate", "zero", "reset",
        "load", "charge", "ignite", "manipulate", "hop",
        "step", "stand", "sit", "lean",
        "pound", "grind", "crush", "build", "assemble",
        "construct", "create", "prepare", "perform",
        "conduct", "apply", "detach", "separate", "extract",
        "collect", "gather", "transfer", "displace",
        "extinguish", "suspend", "immerse", "submerge",
        "dip", "soak", "drain", "vent", "seal", "label",
        "mark", "fasten", "secure", "wind", "spin", "tap",
        "strike", "rub", "polish", "pump", "spray", "inject",
        "sample", "plot", "calculate", "compute",
    }
)

#: Words that open a transcript sentence without starting the
#: action itself ("First hang ...", "Then lower ...",
#: "And you can ..."): skipped when looking for the sentence's
#: leading verb.
_TRANSCRIPT_DISCOURSE_MARKERS = frozenset(
    {
        "first", "then", "next", "and", "so", "now", "also",
        "finally", "once", "afterwards", "afterward",
        "meanwhile", "before", "after",
    }
)

#: Second words after "I / you / we" that make the sentence
#: hedged advice or commentary, not a direct instruction:
#: "you can ...", "you want to ...", "I'd recommend ...".
#: A bare action verb there ("You put ...", "I pour ...")
#: is a direct instruction and counts.
_TRANSCRIPT_HEDGED_SECONDS = frozenset(
    {
        "can", "could", "will", "would", "want", "wanna",
        "may", "might", "should", "need", "going", "got",
        "gotta", "have", "has", "had", "are", "were", "was",
        "is", "am", "do", "does", "did", "seem", "like",
        "love", "think", "know", "mean", "say", "said",
    }
)

#: Object words that carry no meaning in an action title:
#: "Doing this", "Taking that" name nothing. A title whose
#: object is only such words has no usable action wording.
_TITLE_PRONOUN_OBJECTS = frozenset(
    {
        "this", "that", "it", "them", "these", "those",
        "one", "ones", "something", "anything", "everything",
        "nothing", "him", "her", "us", "me", "you",
    }
)


def _verb_stem_forms(word: str) -> set:
    """Candidate base forms of a word: itself, plus -ing /
    -ed / -es / -s stripped forms (doubling consonants and
    -ie handled: "running" -> "run", "taking" -> "take",
    "tying" -> "tie", "dribbling" -> "dribble")."""
    word = word.lower()
    forms = {word}
    if len(word) > 4 and word.endswith("ing"):
        base = word[:-3]
        forms.add(base)
        forms.add(base + "e")
        if len(base) >= 2 and base[-1] == base[-2]:
            forms.add(base[:-1])
        if word.endswith("ying"):
            forms.add(word[:-4] + "ie")
    elif len(word) > 3 and word.endswith("ed"):
        base = word[:-2]
        forms.add(base)
        forms.add(base + "e")
        if len(base) >= 2 and base[-1] == base[-2]:
            forms.add(base[:-1])
    elif len(word) > 3 and word.endswith("es"):
        forms.add(word[:-2])
        forms.add(word[:-1])
    elif len(word) > 2 and word.endswith("s"):
        forms.add(word[:-1])
    return forms


def _is_action_verb(word: str) -> bool:
    """True when a word is (a form of) an action verb from
    :data:`_TRANSCRIPT_ACTION_VERBS`."""
    cleaned = word.strip(".,:;!?").lower()
    if not cleaned.isalpha():
        return False
    return bool(_verb_stem_forms(cleaned) & _TRANSCRIPT_ACTION_VERBS)


def _sentence_is_action_led(sentence: str) -> bool:
    """True when a transcript sentence opens with a procedure
    action -- a base-form or gerund action verb, a direct
    second-person instruction ("You put ...", "I pour ..."),
    or a show/explain verb that names a real action later
    ("Demonstrate how to focus ..."). Intro narration ("I
    have for you ...", "These are great ...", "The angle you
    can achieve ...") and hedged advice ("you can ...", "you
    want to ...", "I'd recommend ...") never count: the
    sentence carries no step the machine can perform."""
    cleaned = re.sub(
        r"^\s*(step\s*)?\d{1,2}[.)]\s*", "", _clean(sentence)
    )
    tokens = [
        word.strip(".,:;!?").lower()
        for word in cleaned.split()
    ]
    tokens = [token for token in tokens if token]
    index = 0
    while (
        index < len(tokens)
        and tokens[index] in _TRANSCRIPT_DISCOURSE_MARKERS
    ):
        index += 1
    if index >= len(tokens):
        return False
    first = tokens[index]
    if _is_action_verb(first):
        return True
    if first in ("i", "you", "we") and index + 1 < len(tokens):
        second = tokens[index + 1]
        if second in _TRANSCRIPT_HEDGED_SECONDS:
            return False
        return _is_action_verb(second)
    if first in _SHOW_EXPLAIN_VERBS:
        return any(
            _is_action_verb(token) for token in tokens[index + 1:]
        )
    return False


def _transcript_is_degenerate(text: str) -> tuple:
    """(is_degenerate, reason) for a transcript: empty /
    whitespace-only, mostly punctuation or ellipses, fewer
    than four distinct usable words, or no verb-bearing
    sentence. A degenerate transcript can never become a
    procedure -- the builder refuses honestly instead."""
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        return True, "the transcript is empty"
    usable = {
        word
        for word in re.findall(r"[a-z]+", cleaned.lower())
        if len(word) >= 2
    }
    if len(usable) < 4:
        return True, "fewer than four usable words in the transcript"
    non_space = re.sub(r"\s+", "", cleaned)
    alpha = sum(1 for char in non_space if char.isalpha())
    if non_space and alpha / len(non_space) < 0.25:
        return True, "the transcript is mostly punctuation"
    sentences = _split_sequence(cleaned)
    for sentence in sentences:
        words = re.findall(r"[a-z]+", sentence.lower())
        if any(_is_action_verb(word) for word in words):
            return False, ""
    return True, "no verb-bearing sentence in the transcript"


def _split_sequence(text: str) -> list:
    """Procedure sentences from free sequence / transcript wording."""
    cleaned = " ".join(str(text).split())
    if not cleaned:
        return []
    parts = re.split(r"(?<=[.!?])\s+|;\s*|\n+", cleaned)
    sentences: list = []
    for part in parts:
        part = part.strip(" .")
        # Strip a leading list number ("1. ...", "2) ...").
        part = re.sub(r"^\d{1,2}[.)]\s*", "", part)
        if len(part.split()) < 3:
            continue
        # One long sentence chained with "then" is several steps.
        subparts = re.split(r",?\s+then\s+", part)
        for sub in subparts:
            sub = sub.strip(" ,.")
            if len(sub.split()) >= 3:
                sentences.append(sub[0].upper() + sub[1:] + ".")
    return sentences[:_MAX_STEPS]


def _sequence_steps(sentences: list, apparatus: list, actions: list,
                    dropped: Optional[list] = None,
                    warnings: Optional[list] = None) -> list:
    """Sequence sentences as steps, in the sentences' own order
    -- never re-sorted. Show/explain-only sentences are
    presentation notes, not procedure steps (see
    :func:`_explicit_steps`)."""
    steps = []
    for index, sentence in enumerate(sentences):
        if _is_show_explain_only(sentence):
            if dropped is not None:
                dropped.append(sentence)
            if warnings is not None:
                warnings.append(
                    "A show/explain step ('"
                    + _clean(sentence, 80)
                    + "') is a presentation note, not a machine "
                    "procedure step; it was not carried as a step."
                )
            continue
        primitives = _primitives_for_text(sentence)
        # Where the wording names no action, the timed action the
        # station saw at the same point in the sequence is the
        # honest primitive; both are vocabulary-only.
        if primitives == ["hold"] and index < len(actions):
            label = actions[index].get("label")
            if label in _VOCABULARY:
                primitives = [label]
        steps.append(_make_step(
            len(steps) + 1,
            _step_title(sentence, f"Step {len(steps) + 1}"),
            sentence,
            primitives,
            _refs_mentioned(sentence, apparatus),
        ))
    return steps


def _normalise_actions(data: dict) -> list:
    raw = data.get("actions")
    if not isinstance(raw, (list, tuple)):
        return []
    actions = []
    for item in raw:
        entry = _entry_dict(item)
        if entry is None:
            continue
        label = _clean(entry.get("label") or entry.get("action") or "").lower()
        if label not in _VOCABULARY:
            continue
        t_value = entry.get("t_seconds", entry.get("t"))
        actions.append({
            "label": label,
            "t_seconds": float(t_value) if _is_number(t_value) else None,
        })
    actions.sort(
        key=lambda a: (a["t_seconds"] is None, a["t_seconds"] or 0.0)
    )
    return actions


def _action_steps(actions: list, apparatus: list) -> list:
    """Steps from timed actions alone, consecutive repeats grouped.
    The narration says only what was seen: an action at a time."""
    grouped: list = []
    for action in actions:
        if grouped and grouped[-1]["label"] == action["label"]:
            grouped[-1]["count"] += 1
        else:
            grouped.append({**action, "count": 1})
    steps = []
    for index, group in enumerate(grouped[:_MAX_STEPS]):
        label = group["label"]
        when = (
            f" at about {group['t_seconds']:g} seconds"
            if group["t_seconds"] is not None
            else ""
        )
        repeat = (
            f" It is seen {group['count']} times in a row."
            if group["count"] > 1
            else ""
        )
        steps.append(_make_step(
            index + 1,
            f"{label.capitalize()} (seen in the video)",
            f"The video shows a '{label}' action{when}.{repeat} "
            "Teacher to confirm what this step does in the practical.",
            [label],
            [],
        ))
    return steps


# ------------------------------------------------------- quantities / rows


#: Greek / symbol names for quantities, expanded to words so a
#: symbol and its full name canonicalise together ("β" and
#: "angle beta", "i" and "angle of incidence").
_SYMBOL_EXPANSIONS: dict = {
    "i": ("angle", "incidence"),
    "r": ("angle", "refraction"),
    "β": ("angle", "beta"),
    "beta": ("angle", "beta"),
    "η": ("efficiency",),
    "eta": ("efficiency",),
    "θ": ("angle", "theta"),
    "theta": ("angle", "theta"),
    "α": ("angle", "alpha"),
    "alpha": ("angle", "alpha"),
    "λ": ("wavelength",),
    "lambda": ("wavelength",),
    "φ": ("angle", "phi"),
    "phi": ("angle", "phi"),
    "ρ": ("density",),
    "rho": ("density",),
}

#: Instrument names that stand for the quantity they measure:
#: a "voltmeter display" reading and an "e.m.f" reading of the
#: same value are the same voltage, not two readings.
_INSTRUMENT_QUANTITIES: dict = {
    "voltmeter": "voltage",
    "joulemeter": "energy",
    "ammeter": "current",
    "thermometer": "temperature",
    "barometer": "pressure",
    "emf": "voltage",
    "e.m.f": "voltage",
}

#: Words in a reading name that say where the number was seen,
#: not what it measures -- stripped before canonicalising.
_GENERIC_READING_WORDS = frozenset(
    {
        "the", "of", "a", "an", "in", "on", "for", "per", "at",
        "to", "by", "with", "from", "display", "overlay",
        "reading", "value", "measured", "final", "initial",
        "shown", "screen", "observed", "recorded",
        # Count-source words: "count of flowers" and "number
        # of flowers" name the same quantity as "flowers"
        # (gate 5f.5 -- without this, the same count under
        # two names never dedupes).
        "count", "number", "no",
        # Unit words that leak into a name ("i = 25 deg").
        "deg", "cm", "mm", "km", "kg", "mg", "cm3", "dm3",
        "kpa", "pa",
    }
)

#: Whole-unit spellings that mean the same unit, for dedupe.
_UNIT_ALIASES: dict = {
    "°": "deg", "degrees": "deg", "degree": "deg",
    "deg.": "deg", "volts": "v", "volt": "v",
    "amps": "a", "amp": "a", "amperes": "a", "ampere": "a",
    "seconds": "s", "second": "s", "minutes": "min",
    "minute": "min", "grams": "g", "gram": "g",
    "kilograms": "kg", "kilogram": "kg", "metres": "m",
    "meters": "m", "metre": "m", "meter": "m",
    "newtons": "n", "newton": "n", "joules": "j",
    "joule": "j",
}


def _norm_unit(unit: Any) -> str:
    """A unit reduced to its dedupe form, or "" when none."""
    text = str(unit or "").strip().lower()
    if not text:
        return ""
    return _UNIT_ALIASES.get(text, text.replace("°", "deg"))


def _canonical_quantity(name: str, unit: Any = "") -> tuple:
    """(canonical tokens, symbolic) for a reading name.

    Tokens are lower-cased words with symbols expanded, generic
    source words stripped, and instrument names replaced by the
    quantity they measure -- so "i", "angle of incidence i",
    "voltmeter display" and "e.m.f E" canonicalise to the same
    quantity as their full names. ``symbolic`` is True when the
    name was a symbol or an instrument name (a single-token
    quantity that may stand for a fuller name); it gates the
    subset merge in :func:`_same_quantity` so a plain word like
    "mass" never silently merges with "mass of oil"."""
    raw = str(name or "").strip().lower()
    raw = raw.replace("e.m.f.", "emf").replace("e.m.f", "emf")
    for symbol, expansion in (
        ("β", " beta "), ("η", " eta "), ("θ", " theta "),
        ("α", " alpha "), ("λ", " lambda "), ("φ", " phi "),
        ("ρ", " rho "), ("°", " deg "),
    ):
        raw = raw.replace(symbol, expansion)
    tokens: list = []
    symbolic = False
    for token in re.split(r"[^a-z0-9]+", raw):
        if not token:
            continue
        if token in _SYMBOL_EXPANSIONS:
            tokens.extend(_SYMBOL_EXPANSIONS[token])
            symbolic = True
            continue
        if token in _INSTRUMENT_QUANTITIES:
            tokens.append(_INSTRUMENT_QUANTITIES[token])
            symbolic = True
            continue
        if token in _GENERIC_READING_WORDS:
            continue
        if len(token) == 1 and token.isalpha():
            # A bare letter that is not a known symbol carries
            # no quantity meaning ("E" in "e.m.f E").
            continue
        tokens.append(token)
    return frozenset(tokens), symbolic


def _same_quantity(
    name_a: str, name_b: str, unit_a: Any = "", unit_b: Any = ""
) -> bool:
    """True when two reading names name the same quantity: the
    same canonical tokens, or one a subset of the other where
    the shorter name was symbolic (a symbol / instrument name
    standing for the fuller name). Different non-empty units
    never match."""
    unit_a_norm = _norm_unit(unit_a)
    unit_b_norm = _norm_unit(unit_b)
    if unit_a_norm and unit_b_norm and unit_a_norm != unit_b_norm:
        return False
    tokens_a, symbolic_a = _canonical_quantity(name_a, unit_a)
    tokens_b, symbolic_b = _canonical_quantity(name_b, unit_b)
    if not tokens_a or not tokens_b:
        return False
    if tokens_a == tokens_b:
        return True
    if tokens_a < tokens_b and symbolic_a:
        return True
    if tokens_b < tokens_a and symbolic_b:
        return True
    return False


#: Words that name a quantity, for the bare-display rule: a
#: unitless reading whose name carries one of these words (or
#: a plural of one) names a quantity with a stated value but
#: a missing unit, so it stays, flagged unitless. A unitless
#: reading with none of them names no quantity at all. The
#: derived-result names live here too (mean, index, constant,
#: ...): a stated result is a quantity, never a bare display
#: number.
_QUANTITY_WORDS = frozenset(
    {
        "temperature", "temp", "length", "width", "height",
        "depth", "distance", "mass", "weight", "time",
        "period", "frequency", "angle", "voltage", "current",
        "resistance", "resistivity", "force", "pressure",
        "speed", "velocity", "count", "number", "extension",
        "volume", "capacity", "area", "density", "energy",
        "power", "charge", "wavelength", "efficiency",
        "index", "ph", "mean", "average", "median", "mode",
        "total", "ratio", "rate", "gradient", "slope",
        "magnification", "thickness", "diameter", "radius",
        "circumference", "amplitude", "acceleration",
        "gravity", "constant", "heat", "size", "amount",
        "level", "position", "duration", "interval",
    }
)


#: Unit spellings that label a count. A count is a legitimate
#: unitless reading (organisms per quadrat, tallies): its
#: "unit" is the count label itself, never a missing physical
#: unit, and it is never a bare display number.
_COUNT_UNITS = frozenset(
    {
        "count", "counts", "individual", "individuals",
        "organism", "organisms", "tally", "tallies",
    }
)

#: Words that give a reading name count context: a count label
#: ("population", "tally") or a counted noun ("daisies",
#: "flowers"). Checked against the RAW name words, because
#: canonicalisation strips "count" / "number" as generic
#: source words -- "count of flowers" must still read as the
#: count it is, not as a bare display number.
_COUNT_CONTEXT_WORDS = frozenset(
    {
        "count", "counts", "tally", "tallies", "population",
        "daisy", "daisies", "flower", "flowers", "organism",
        "organisms", "individual", "individuals", "plant",
        "plants", "seed", "seeds", "seedling", "seedlings",
        "colony", "colonies", "cell", "cells", "egg", "eggs",
        "chick", "chicks", "snail", "snails", "worm", "worms",
        "insect", "insects", "tree", "trees", "sprout",
        "sprouts", "leaf", "leaves", "item", "items", "piece",
        "pieces",
    }
)


def _name_has_count_context(name: str) -> bool:
    """True when a reading name carries count context: a count
    label or a counted noun among its raw words ("count of
    flowers", "Position (5,15) Population", "mean count of
    daisies"). A display label ("sewing machine display left
    value") and a bare number carry none."""
    words = re.findall(r"[a-z]+", str(name or "").lower())
    return any(word in _COUNT_CONTEXT_WORDS for word in words)


def _is_count_reading(entry: dict) -> bool:
    """True when a reading entry is a count: its kind is
    ``"count"`` (transcript recovery), its unit is a count
    label, or its name / source span carries count context.
    A count is a legitimate unitless reading, labelled as a
    count -- never dropped as a bare display number and never
    flagged as a missing physical unit."""
    if not isinstance(entry, dict):
        return False
    if str(entry.get("kind") or "").strip().lower() == "count":
        return True
    if _norm_unit(entry.get("unit")) in _COUNT_UNITS:
        return True
    if _name_has_count_context(str(entry.get("name") or "")):
        return True
    span = str(entry.get("span") or "")
    return bool(span) and _name_has_count_context(span)


def _reading_names_a_quantity(name: str) -> bool:
    """True when a reading name carries quantity meaning: a
    quantity word (or its plural) among its canonical tokens,
    a symbol / instrument name that expands to a quantity
    ("i" -> angle of incidence, "voltmeter" -> voltage), a
    single-letter symbol ("V"), or count context -- a count
    label or counted noun ("count of flowers", "population")
    names the count quantity. Anything else -- "sewing
    machine display left value", "display", a bare number --
    names no quantity."""
    if _name_has_count_context(name):
        return True
    tokens, symbolic = _canonical_quantity(name)
    if symbolic:
        return True
    for token in tokens:
        if token in _QUANTITY_WORDS:
            return True
        if (
            token.endswith("s")
            and len(token) > 3
            and token[:-1] in _QUANTITY_WORDS
        ):
            return True
    raw = str(name or "").strip().lower()
    if re.fullmatch(r"[a-z]", raw):
        return True
    return False


def _is_bare_display_reading(entry: dict) -> bool:
    """True when a reading is a bare unitless display number:
    no unit, and a name carrying no quantity meaning. A real
    reading WITH a unit stays whatever its name; a named
    quantity with a stated value but a missing unit stays,
    flagged unitless; a count (kind / count unit / count
    context) stays, labelled as a count -- only bare display
    numbers are dropped."""
    if not isinstance(entry, dict):
        return False
    if _is_count_reading(entry):
        return False
    if str(entry.get("unit") or "").strip():
        return False
    return not _reading_names_a_quantity(str(entry.get("name") or ""))


def _dedupe_readings(entries: list) -> list:
    """Reading entries with one value under two names collapsed
    to one: entries that name the same quantity (see
    :func:`_same_quantity`) with the same value and unit are a
    single reading, kept under the first name seen. Entries with
    the same name repeated (separate trials of one quantity)
    are kept -- a repeated trial is not a duplicate."""
    kept: list = []
    for entry in entries:
        if not isinstance(entry, dict) or not _is_number(
            entry.get("value")
        ):
            kept.append(entry)
            continue
        duplicate = False
        for existing in kept:
            if not isinstance(existing, dict) or not _is_number(
                existing.get("value")
            ):
                continue
            if float(existing["value"]) != float(entry["value"]):
                continue
            if _norm_unit(existing.get("unit")) != _norm_unit(
                entry.get("unit")
            ):
                continue
            if _norm_key(str(existing.get("name") or "")) == _norm_key(
                str(entry.get("name") or "")
            ):
                continue
            if _same_quantity(
                str(existing.get("name") or ""),
                str(entry.get("name") or ""),
                existing.get("unit"),
                entry.get("unit"),
            ):
                duplicate = True
                break
        if not duplicate:
            kept.append(entry)
    return kept


def _quantity_definitions(data: dict) -> list:
    """Measured-quantity definitions: [{name, unit, precision}].
    A definition may also carry a value the analysis saw; that
    value is returned separately as a recovered reading."""
    definitions: list = []
    values: list = []

    def add(name, unit, precision, value, span=""):
        name = _clean(name, 120)
        if not name:
            return
        if _norm_key(name) not in {_norm_key(d["name"]) for d in definitions}:
            definitions.append({
                "name": name,
                "unit": _clean(unit, 40),
                "precision": (
                    int(precision)
                    if _is_number(precision) and 0 <= float(precision) <= 10
                    else None
                ),
            })
        if _is_number(value):
            entry = {
                "name": name,
                "value": value,
                "unit": _clean(unit, 40),
                "source": "measured_quantities",
            }
            # A legible reading's own evidence span (the
            # words or figures the analysis read it from) is
            # kept with the value: it is what lets a genuine
            # seen reading survive the evidence gates below.
            cleaned_span = _clean(span, 200)
            if cleaned_span:
                entry["span"] = cleaned_span
            values.append(entry)

    raw = data.get("measured_quantities")
    if isinstance(raw, dict):
        for name, spec in raw.items():
            if isinstance(spec, dict):
                add(name, spec.get("unit", ""), spec.get("precision"),
                    spec.get("value"),
                    spec.get("span") or spec.get("evidence") or "")
            elif _is_number(spec):
                add(name, "", None, spec)
            else:
                add(name, "", None, None)
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, str):
                add(item, "", None, None)
            elif isinstance(item, dict):
                add(
                    item.get("name") or item.get("label")
                    or item.get("quantity") or item.get("key") or "",
                    item.get("unit", ""),
                    item.get("precision"),
                    item.get("value"),
                    item.get("span") or item.get("evidence") or "",
                )
    return definitions, values


def _quantities_values(data: dict) -> tuple:
    """The current payload's ``quantities``: definitions plus the
    numeric values the station reported seeing."""
    definitions: list = []
    values: list = []
    raw = data.get("quantities")
    if not isinstance(raw, dict):
        return definitions, values
    for name, spec in raw.items():
        clean_name = _clean(name, 120)
        if not clean_name:
            continue
        if isinstance(spec, dict):
            unit = _clean(spec.get("unit", ""), 40)
            value = spec.get("value")
            precision = spec.get("precision")
        elif _is_number(spec):
            unit, value, precision = "", spec, None
        else:
            continue
        definitions.append({
            "name": clean_name,
            "unit": unit,
            "precision": (
                int(precision)
                if _is_number(precision) and 0 <= float(precision) <= 10
                else None
            ),
        })
        if _is_number(value):
            entry = {
                "name": clean_name,
                "value": value,
                "unit": unit,
                "source": "quantities",
            }
            if isinstance(spec, dict):
                cleaned_span = _clean(
                    spec.get("span") or spec.get("evidence") or "",
                    200,
                )
                if cleaned_span:
                    entry["span"] = cleaned_span
            values.append(entry)
    return definitions, values


def _readings(data: dict) -> tuple:
    """Explicit readings: (rows, values, column definitions).

    Accepted shapes: a list of row dicts (``{quantity: value}``), a
    list of ``{name/quantity, value, unit}`` entries (grouped into
    rows by an explicit trial/row field when present, otherwise one
    row per pass over the quantities), or a dict of
    ``{quantity: value}`` / ``{quantity: [values]}``. Only values
    actually present are returned -- nothing is interpolated,
    averaged, or completed."""
    rows: list = []
    values: list = []
    definitions: list = []

    def note_definition(name, unit=""):
        name = _clean(name, 120)
        if name and _norm_key(name) not in {
            _norm_key(d["name"]) for d in definitions
        }:
            definitions.append(
                {"name": name, "unit": _clean(unit, 40), "precision": None}
            )
        return name

    raw = data.get("readings")
    if isinstance(raw, dict):
        row: dict = {}
        for name, value in raw.items():
            clean_name = note_definition(name)
            if not clean_name:
                continue
            if isinstance(value, (list, tuple)):
                for index, item in enumerate(value):
                    if _is_number(item) or isinstance(item, str):
                        while len(rows) <= index:
                            rows.append({})
                        rows[index][clean_name] = item
                        if _is_number(item):
                            values.append({
                                "name": clean_name, "value": item,
                                "unit": "", "source": "readings",
                            })
            elif _is_number(value) or isinstance(value, str):
                row[clean_name] = value
                if _is_number(value):
                    values.append({
                        "name": clean_name, "value": value,
                        "unit": "", "source": "readings",
                    })
        if row:
            rows.insert(0, row)
        return rows[:_MAX_ROWS], values, definitions

    if not isinstance(raw, (list, tuple)):
        return rows, values, definitions

    entry_rows: dict = {}
    entry_order: list = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = _clean(
            item.get("name") or item.get("quantity")
            or item.get("label") or "",
            120,
        )
        if name and "value" in item:
            unit = _clean(item.get("unit", ""), 40)
            if not unit and _name_has_count_context(name):
                # A count reading that arrived without a unit
                # label (a quadrat tally, organisms counted)
                # is labelled as a count, never refused or
                # left blank as if a unit were missing.
                unit = "count"
            note_definition(name, unit)
            value = item.get("value")
            if not (_is_number(value) or isinstance(value, str)):
                continue
            group = item.get(
                "trial", item.get("row", item.get("index", item.get("set")))
            )
            if group is None:
                # No grouping stated: a repeated quantity starts a
                # new row rather than overwriting the last reading.
                group = 0
                while (
                    group in entry_rows
                    and name in entry_rows[group]
                ):
                    group += 1
            if group not in entry_rows:
                entry_rows[group] = {}
                entry_order.append(group)
            entry_rows[group][name] = value
            if _is_number(value):
                entry = {
                    "name": name, "value": value, "unit": unit,
                    "source": "readings",
                }
                # Keep the legible evidence the analysis read
                # this value from (its span / evidence text):
                # a reading whose own span states its value
                # is evidenced and survives the gates below.
                cleaned_span = _clean(
                    item.get("span") or item.get("evidence") or "",
                    200,
                )
                if cleaned_span:
                    entry["span"] = cleaned_span
                values.append(entry)
            continue
        # A row dict: {quantity: value, ...}. Keys that are
        # bookkeeping, not quantities, are skipped.
        row = {}
        for key, value in item.items():
            if _norm_key(str(key)) in (
                "trial", "row", "index", "set", "unit", "units",
                "notes", "source",
            ):
                continue
            if _is_number(value) or (
                isinstance(value, str) and value.strip()
            ):
                clean_name = note_definition(str(key))
                if clean_name:
                    row[clean_name] = value
                    if _is_number(value):
                        values.append({
                            "name": clean_name, "value": value,
                            "unit": "", "source": "readings",
                        })
        if row:
            rows.append(row)

    for group in entry_order:
        if entry_rows[group]:
            rows.append(entry_rows[group])
    return rows[:_MAX_ROWS], values, definitions


#: Reading names that are DERIVED results, not measurements: a
#: value under one of these names is a conclusion the video
#: states (or a table in it states), never a reading taken in
#: the practical.
_DERIVED_READING_NAMES = (
    "refractive index",
    "focal length",
    "spring constant",
    "acceleration due to gravity",
    "relative density",
    "density",
    "resistance",
    "resistivity",
    "magnification",
    "specific heat capacity",
    "latent heat",
)

#: Reading names that are WORKED results computed from the
#: readings, never measurements themselves: an efficiency, a
#: mean or an average. (A single "energy" reading is NOT in
#: this list -- a joulemeter measures energy; energy counts as
#: derived only when the analysis lists it under
#: ``derived_quantities``.)
_WORKED_RESULT_TOKENS = ("efficiency", "mean", "average")


def _derived_names_from_data(data: dict) -> set:
    """Reading names the analysis itself lists under
    ``derived_quantities`` (structured ``{name, ...}`` entries,
    or bare strings naming a reading). A formula string such
    as "n = sin i / sin r" names no reading and is ignored
    here -- it stays an unconfirmed formula, not a reading."""
    names: set = set()
    raw = data.get("derived_quantities")
    if isinstance(raw, dict):
        raw = [{"name": key, **(spec if isinstance(spec, dict) else {})}
               for key, spec in raw.items()]
    if not isinstance(raw, (list, tuple)):
        return names
    for item in raw:
        if isinstance(item, dict):
            name = _clean(item.get("name") or item.get("quantity") or "")
            if name:
                names.add(_norm_key(name))
        elif isinstance(item, str):
            text = _clean(item)
            if text and "=" not in text:
                names.add(_norm_key(text))
    return names


def _derived_reading_kind(name: str, data: dict) -> str | None:
    """The non-measurement kind for a derived/worked reading
    name, or None when the name is a plain measurement."""
    name_norm = _norm_key(name)
    tokens, _symbolic = _canonical_quantity(name)
    if (
        name_norm in _derived_names_from_data(data)
        or any(phrase in name_norm for phrase in _DERIVED_READING_NAMES)
    ):
        return (
            "seen_conclusion — a result stated in the video, "
            "not a measurement"
        )
    if tokens & set(_WORKED_RESULT_TOKENS):
        return (
            "derived/worked-result — a result computed from "
            "the readings, not a measurement"
        )
    return None


def _transcript_recovered_entries(data: dict) -> list:
    """Recovered readings the analysis carries under
    ``recovered_readings`` (see
    :mod:`mimforge.transcript_recovery`): each item has a
    label, a value or a range, a unit, its source span and
    its source. Converted to the builder's reading-entry
    shape -- name / value / unit / source -- with the range
    and the span kept for attribution, so the readings table
    can show them. Nothing is invented: an item with no
    label, or with neither a value nor a range, is skipped."""
    raw = data.get("recovered_readings")
    if not isinstance(raw, (list, tuple)):
        return []
    entries: list = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = _clean(
            item.get("label") or item.get("name") or "", 120
        )
        if not name:
            continue
        value = item.get("value")
        range_values = item.get("range")
        range_pair = None
        if (
            isinstance(range_values, (list, tuple))
            and len(range_values) == 2
            and _is_number(range_values[0])
            and _is_number(range_values[1])
        ):
            range_pair = [
                float(range_values[0]), float(range_values[1])
            ]
        if not _is_number(value) and range_pair is None:
            continue
        entry = {
            "name": name,
            "value": float(value) if _is_number(value) else None,
            "unit": _clean(item.get("unit", ""), 40),
            "source": (
                _clean(item.get("source", ""), 40) or "transcript"
            ),
            "span": _clean(item.get("span") or "", 200),
        }
        if not entry["unit"] and (
            _clean(item.get("kind") or "", 80).lower() == "count"
            or _name_has_count_context(name)
        ):
            # A count recovered without a unit label is
            # labelled as a count here, so its table column
            # carries the count label instead of a blank unit.
            entry["unit"] = "count"
        if range_pair is not None:
            entry["range"] = range_pair
        kind = _clean(item.get("kind") or "", 80)
        if kind:
            entry["kind"] = kind
        entries.append(entry)
    return entries


def _transcript_duplicate_of(entry: dict, existing: list):
    """The entry in ``existing`` that states the same reading
    as a transcript-recovered ``entry`` -- the same quantity
    (normalised name: one value under two names is one
    reading), the same value or range -- or None. A unit the
    carried entry lacks does not block the match: the
    transcript may state the unit the table left out.
    Different non-empty units never match. A re-statement of
    a stated number is not a second trial, so the same name
    counts as a duplicate here -- unlike the plain-readings
    dedupe, where a repeated name is a trial of the same
    quantity."""
    for other in existing:
        if not isinstance(other, dict):
            continue
        if not _same_quantity(
            str(entry.get("name") or ""),
            str(other.get("name") or ""),
            entry.get("unit"),
            other.get("unit"),
        ):
            continue
        if _is_number(entry.get("value")) and _is_number(
            other.get("value")
        ):
            if float(entry["value"]) == float(other["value"]):
                return other
            continue
        entry_range = entry.get("range")
        other_range = other.get("range")
        if (
            isinstance(entry_range, (list, tuple))
            and isinstance(other_range, (list, tuple))
            and len(entry_range) == 2
            and len(other_range) == 2
            and _is_number(entry_range[0])
            and _is_number(entry_range[1])
            and _is_number(other_range[0])
            and _is_number(other_range[1])
            and float(entry_range[0]) == float(other_range[0])
            and float(entry_range[1]) == float(other_range[1])
        ):
            return other
    return None


def _reading_display_value(entry: dict):
    """The value a reading entry shows in a table row: its
    numeric value, or its range as a "lo–hi" string (a
    transcript range reading has no single value)."""
    if _is_number(entry.get("value")):
        return entry["value"]
    range_values = entry.get("range")
    if (
        isinstance(range_values, (list, tuple))
        and len(range_values) == 2
        and _is_number(range_values[0])
        and _is_number(range_values[1])
    ):
        return (
            f"{float(range_values[0]):g}–{float(range_values[1]):g}"
        )
    return ""


def _recovered_hazards(data: dict) -> list:
    """Hazards the analysis carries with evidence: the
    Worker's visible hazards (``hazards`` -- plain strings)
    and the transcript recovery's named hazards
    (``recovered_hazards`` -- ``{hazard, evidence, source}``
    dicts). One entry per hazard label, in first-seen order,
    as ``{"hazard", "evidence", "source"}`` -- evidence and
    source empty for a plain Worker string, which claims the
    video analysis as its source. Nothing is invented: an
    entry with no hazard text is skipped."""
    found: list = []
    seen: set = set()

    def add(hazard, evidence="", source=""):
        text = _clean(hazard, 120)
        if not text:
            return
        key = _norm_key(text)
        if key in seen:
            return
        seen.add(key)
        found.append({
            "hazard": text,
            "evidence": _clean(evidence, 200),
            "source": _clean(source, 40),
        })

    raw = data.get("hazards")
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, str):
                add(item, source="video analysis")
            elif isinstance(item, dict):
                add(
                    item.get("hazard") or item.get("name") or "",
                    item.get("evidence") or "",
                    item.get("source") or "video analysis",
                )
    raw = data.get("recovered_hazards")
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, str):
                add(item, source="transcript")
            elif isinstance(item, dict):
                add(
                    item.get("hazard") or item.get("name") or "",
                    item.get("evidence") or "",
                    item.get("source") or "transcript",
                )
    return found



#: Apparatus words naming a measuring instrument. A plain
#: reading with a physical unit, taken on an instrument the
#: analysis itself lists, is a genuine seen reading (a spring
#: balance series, a multimeter table) even when the
#: narration never states its numbers.
_INSTRUMENT_TOKENS = frozenset(
    {
        "balance",
        "scale",
        "meter",
        "multimeter",
        "ammeter",
        "voltmeter",
        "ohmmeter",
        "thermometer",
        "ruler",
        "stopwatch",
        "timer",
        "clock",
        "burette",
        "pipette",
        "cylinder",
        "gauge",
        "sensor",
        "probe",
        "clinometer",
        "protractor",
        "caliper",
        "micrometer",
        "joulemeter",
        "wattmeter",
        "dynamometer",
        "manometer",
        "hygrometer",
        "barometer",
    }
)
_COUNTING_WORDS = frozenset(
    {"count", "counts", "counted", "counting", "tally", "tallies"}
)


def _stated_numbers(text: str) -> set:
    """Numbers a text states: digits and simple word numbers.
    Used only to SUPPORT a reading value the analysis already
    carries -- a number stated nowhere supports nothing."""
    numbers: set = set()
    lowered = str(text or "").lower()
    for match in re.findall(r"\d+(?:\.\d+)?", lowered):
        try:
            numbers.add(float(match))
        except ValueError:
            continue
    ones = {
        "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
        "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
        "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
        "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
        "seventy": 70, "eighty": 80, "ninety": 90,
        "hundred": 100, "half": 0.5, "quarter": 0.25,
    }
    for token in re.findall(r"[a-z]+", lowered):
        if token in ones:
            numbers.add(float(ones[token]))
    return numbers


def _reading_value_supported(entry: dict, support: dict) -> bool:
    """True when a plain analysis reading's value is evidenced
    by the video's own record: the number is stated (step
    wording, quantities, or a transcript-recovered value);
    the analysis declares the quantity measured; it is an
    instrument reading (a measuring instrument in the
    apparatus or named in the reading's own label, a
    physical unit, and either a same-unit series or the
    quantity named in the step/apparatus wording); the
    steps measure that quantity; or it is a count in a
    counting practical. A value evidenced nowhere -- a
    shooting distance in feet with no number stated and no
    instrument measuring it (s62) -- is not a reading; it
    is dropped, named, never kept."""
    value = entry.get("value")
    if not _is_number(value):
        return True
    value = float(value)
    for stated in support["numbers"]:
        if abs(stated - value) <= 1e-9:
            return True
        if stated in (0.5, 0.25) and abs(stated - value) <= 0.005:
            return True
    if _is_count_reading(entry):
        if support["counting"]:
            return True
        # A count whose name carries a count label ("stitch
        # count", "count of flowers") and whose counted noun
        # the steps themselves name is a counting practical
        # for that quantity, even when no step uses a count
        # verb: the crochet steps say "add further stitches",
        # so the evidenced 74-stitch target stands. A count
        # of things the steps never mention stays dropped.
        _raw_words = re.findall(
            r"[a-z]+", str(entry.get("name") or "").lower()
        )
        if set(_raw_words) & {
            "count", "counts", "tally", "tallies", "number",
            "total",
        }:
            _nouns = set()
            for _word in _raw_words:
                if _word in {
                    "count", "counts", "tally", "tallies",
                    "number", "total", "of", "mean", "the",
                }:
                    continue
                _nouns.add(_word)
                _nouns.add(_word + "s")
                _nouns.add(_word + "es")
                if _word.endswith("s") and len(_word) > 3:
                    _nouns.add(_word[:-1])
                if _word.endswith("es") and len(_word) > 4:
                    _nouns.add(_word[:-2])
            if _nouns & support["wording_canonical"]:
                return True
        return False
    entry_tokens, _sym = _canonical_quantity(
        str(entry.get("name") or "")
    )
    # A declared measured quantity supports its readings
    # only when the quantity itself is evidenced in the
    # task wording: its head word (the last content word of
    # its name) appears in the steps, apparatus, or title.
    # The station declaring "shooting distance" while no
    # step mentions distance and nothing measures it is
    # the station evidencing itself (s62).
    _name_words = [
        w
        for w in re.findall(
            r"[a-z]+", str(entry.get("name") or "").lower()
        )
        if len(w) > 1
    ]
    _head = _name_words[-1] if _name_words else ""
    if _head.endswith("s") and len(_head) > 3:
        _head = _head[:-1]
    _head_evidenced = bool(
        _head and _head in support["wording_canonical"]
    )
    for measured_tokens in support["measured_tokens"]:
        if entry_tokens and (
            entry_tokens <= measured_tokens
            or measured_tokens <= entry_tokens
        ):
            if _head_evidenced or support["instrument"]:
                # The head word is in the task wording, or a
                # measuring instrument in the apparatus
                # evidences the declared quantity (a ruler
                # for extension, a protractor for angles).
                return True
            break
    unit = _norm_unit(entry.get("unit")) or support[
        "unit_by_name"
    ].get(_norm_key(str(entry.get("name") or "")), "")
    name_tokens = set(
        re.findall(r"[a-z]+", str(entry.get("name") or "").lower())
    )
    if name_tokens & _INSTRUMENT_TOKENS:
        # The reading is named by its instrument ("voltmeter
        # display", "joulemeter final"): the analysis saw
        # that meter, and the value is its display.
        return True
    instrument = support["instrument"]
    if unit and unit not in _COUNT_UNITS and instrument:
        if support["unit_counts"].get(unit, 0) >= 2:
            return True
        if entry_tokens & support["wording_canonical"]:
            return True
        if name_tokens & support["wording_tokens"]:
            return True
    if support["measuring"] and (
        entry_tokens & support["wording_canonical"]
    ):
        return True
    # Presented information: a step shows printed size data
    # (fan packaging: "indicate size information") and the
    # analysis transcribed it. A same-unit series of three
    # or more distinct values whose quantity head word the
    # steps name is a transcribed table, not an invented
    # pair (s62's low/high feet pair has two values and a
    # head word -- distance -- no step names, so it stays
    # dropped). A single presented value stands when two
    # or more of its quantity words are named in the steps
    # ("52 inch fan size": fan + size); one shared word
    # ("shooting distance": shooting only) does not.
    if _head_evidenced and len(
        support["unit_values"].get(unit, ())
    ) >= 3:
        return True
    if len(entry_tokens & support["wording_canonical"]) >= 2:
        return True
    return False


def _entry_span_supports(entry: dict) -> bool:
    """True when a reading entry's own evidence span states
    its value: a legible reading the analysis read from the
    video (a meter face, an on-screen table, a spoken value)
    carries the words or figures it was read from, and a
    span stating the value is evidence for it. A span that
    states some other number supports nothing, and an entry
    with no span is unsupported here -- spans are required,
    never assumed."""
    value = entry.get("value")
    if not _is_number(value):
        return False
    span = str(entry.get("span") or "")
    if not span.strip():
        return False
    return any(
        abs(stated - float(value)) <= 1e-9
        for stated in _stated_numbers(span)
    )


def _observation(data: dict) -> tuple:
    """(observation_spec dict, recovered readings, columns).

    Columns come from measured quantities, then quantities, then
    whatever the readings themselves name, then the labels of
    transcript-recovered readings. Rows come only from explicit
    readings; when the analysis carried quantities with values
    but no readings table, those seen values form a single row,
    labelled as such in the metadata -- and transcript-recovered
    readings join that row (or their own row, when a readings
    table already exists), with their value, unit and source
    span. When nothing numeric was recovered, rows are empty --
    never fabricated."""
    measured_defs, measured_values = _quantity_definitions(data)
    quantity_defs, quantity_values = _quantities_values(data)
    reading_rows, reading_values, reading_defs = _readings(data)

    # Readings the transcript recovery stated (a hundred
    # degrees Celsius, a 45-degree clinometer angle, ...):
    # they join the readings table with their value, unit and
    # source span. A number the analysis already carries
    # under any name for the same value and unit is one
    # reading, not two -- a re-statement is not a trial. When
    # the carried entry has no unit and the transcript states
    # one, the unit comes from the transcript span (stated,
    # not invented) and the span is kept for attribution;
    # the column definitions keep every transcript label, so
    # a stated unit still reaches the table.
    transcript_values = _transcript_recovered_entries(data)
    carried_values = (
        reading_values + measured_values + quantity_values
    )
    # A transcript count ("count of flowers" 6) is the value
    # of the count quantity the analysis itself named
    # ("population within quadrat", unit count) when exactly
    # one such measured count quantity exists: its value
    # lands in that column instead of opening a second,
    # duplicate count column beside an empty one. The
    # recovered reading keeps its own name and span; only
    # the column mapping merges. With no single measured
    # count quantity, counts keep their own columns.
    measured_count_defs = [
        definition
        for definition in measured_defs + quantity_defs
        if _norm_unit(definition["unit"]) in _COUNT_UNITS
    ]
    single_count_def = (
        measured_count_defs[0]
        if len(measured_count_defs) == 1
        else None
    )
    transcript_defs = [
        {
            "name": entry["name"],
            "unit": entry["unit"],
            "precision": None,
        }
        for entry in transcript_values
        if not (
            single_count_def is not None
            and _is_count_reading(entry)
        )
    ]
    kept_transcript: list = []
    for entry in transcript_values:
        match = _transcript_duplicate_of(entry, carried_values)
        if match is not None:
            if (
                not str(match.get("unit") or "").strip()
                and entry.get("unit")
            ):
                match["unit"] = entry["unit"]
            if not str(match.get("span") or "") and entry.get(
                "span"
            ):
                match["span"] = entry["span"]
            continue
        if _transcript_duplicate_of(entry, kept_transcript) is None:
            kept_transcript.append(entry)
    transcript_values = kept_transcript

    definitions: list = []
    for definition in (
        measured_defs + quantity_defs + reading_defs + transcript_defs
    ):
        existing = next(
            (d for d in definitions
             if _norm_key(d["name"]) == _norm_key(definition["name"])),
            None,
        )
        if existing is None:
            # The same quantity under two names ("i" and "angle
            # of incidence i") is one column, not two -- the
            # second name merges into the first, so its values
            # land in the column instead of leaving it empty.
            tokens, _sym = _canonical_quantity(definition["name"])
            for candidate in definitions:
                candidate_tokens, _c = _canonical_quantity(
                    candidate["name"]
                )
                if not tokens or not candidate_tokens:
                    continue
                if tokens != candidate_tokens:
                    continue
                if (
                    candidate["unit"]
                    and definition["unit"]
                    and _norm_unit(candidate["unit"])
                    != _norm_unit(definition["unit"])
                ):
                    continue
                existing = candidate
                break
        if existing is None:
            definitions.append(dict(definition))
        else:
            if not existing["unit"] and definition["unit"]:
                existing["unit"] = definition["unit"]
            if existing["precision"] is None:
                existing["precision"] = definition["precision"]
    definitions = definitions[:_MAX_COLUMNS]

    columns = []
    used_keys: set = set()
    key_by_name: dict = {}
    key_by_canonical: dict = {}
    for definition in definitions:
        key = _column_key(definition["name"])
        base = key
        suffix = 2
        while key in used_keys:
            key = f"{base}_{suffix}"
            suffix += 1
        used_keys.add(key)
        key_by_name[_norm_key(definition["name"])] = key
        tokens, _sym = _canonical_quantity(definition["name"])
        if tokens:
            key_by_canonical.setdefault(tokens, key)
        columns.append({
            "key": key,
            "label": definition["name"],
            "unit": definition["unit"],
            "precision": definition["precision"],
        })

    def remap(row: dict) -> dict:
        out = {}
        for name, value in row.items():
            key = key_by_name.get(_norm_key(str(name)))
            if key is None:
                tokens, _sym = _canonical_quantity(str(name))
                key = key_by_canonical.get(tokens) if tokens else None
            if key is not None:
                out[key] = value
        return out

    def _entry_key(entry: dict):
        """The table column a recovered entry lands in: its
        own column, or -- for a count, when the analysis
        named exactly one measured count quantity -- that
        quantity's column (see ``single_count_def``)."""
        if single_count_def is not None and _is_count_reading(entry):
            key = key_by_name.get(
                _norm_key(single_count_def["name"])
            )
            if key is not None:
                return key
        key = key_by_name.get(_norm_key(entry["name"]))
        if key is None:
            tokens, _sym = _canonical_quantity(entry["name"])
            key = key_by_canonical.get(tokens) if tokens else None
        return key

    rows = [remap(row) for row in reading_rows]
    rows = [row for row in rows if row]

    recovered = reading_values + measured_values + quantity_values
    # One value under two names is ONE reading: the same
    # quantity (symbol/full name, instrument/display name)
    # with the same value and unit collapses to a single
    # recovered reading. A repeated trial of one quantity
    # (same name, same value) is kept.
    unique_recovered = _dedupe_readings(
        recovered + transcript_values
    )

    row_source = "readings" if rows else ""
    if not rows:
        seen_values = (
            measured_values + quantity_values + transcript_values
        )
        if seen_values:
            row = {}
            for entry in seen_values:
                key = _entry_key(entry)
                if key is not None and key not in row:
                    row[key] = _reading_display_value(entry)
            if row:
                rows = [row]
                if transcript_values:
                    if not measured_values and not quantity_values:
                        row_source = (
                            "readings recovered from the transcript"
                        )
                    else:
                        row_source = (
                            "quantities and readings recovered from "
                            "the video analysis and transcript"
                        )
                else:
                    row_source = "quantities reported by the video analysis"
    elif transcript_values:
        # Transcript readings that are not already in the
        # table get their own row: a recovered number must
        # appear in the readings table, not only in the
        # metadata.
        present = {
            (key, value)
            for row in rows
            for key, value in row.items()
        }
        extra_row: dict = {}
        for entry in transcript_values:
            key = _entry_key(entry)
            if key is None or key in extra_row:
                continue
            display = _reading_display_value(entry)
            if (key, display) not in present:
                extra_row[key] = display
        if extra_row:
            rows.append(extra_row)

    # Bare unitless display numbers naming no quantity (a
    # sewing machine display's "left value 1", "upper value
    # 2.5", "lower value 0") are NOT readings: they leave the
    # table and the recovered readings, recorded as dropped
    # by _flag_recovered_readings. A named quantity with a
    # stated value but a missing unit stays, flagged
    # unitless -- only bare display numbers are dropped. A
    # column is removed only when no kept reading maps to
    # it, so a unit-stated reading sharing the column keeps
    # it.
    dropped_bare = [
        entry for entry in unique_recovered
        if _is_bare_display_reading(entry)
    ]
    if dropped_bare:
        dropped_tokens = {
            _canonical_quantity(str(entry.get("name") or ""))[0]
            for entry in dropped_bare
        }
        kept_tokens = {
            _canonical_quantity(str(entry.get("name") or ""))[0]
            for entry in unique_recovered
            if entry not in dropped_bare
        }
        dropped_keys = set()
        for column in columns:
            tokens, _sym = _canonical_quantity(column["label"])
            if (
                tokens
                and tokens in dropped_tokens
                and tokens not in kept_tokens
            ):
                dropped_keys.add(column["key"])
        if dropped_keys:
            columns = [
                c for c in columns if c["key"] not in dropped_keys
            ]
            rows = [
                {
                    k: v for k, v in row.items()
                    if k not in dropped_keys
                }
                for row in rows
            ]
            rows = [row for row in rows if row]
            if not rows:
                row_source = ""
        unique_recovered = [
            entry for entry in unique_recovered
            if entry not in dropped_bare
        ]


    # Plain readings whose values are evidenced nowhere in
    # the video's own record leave the table and the
    # recovered readings, named in the precision notes: the
    # analyse station can state a value no frame, transcript
    # number, quantity, or instrument supports (s62: "10 ft"
    # shooting distances, no number stated, nothing measuring
    # distance). Transcript-recovered entries carry their
    # spans and are exempt, as is any analysis-carried
    # legible reading whose own evidence span states its
    # value (see _entry_span_supports); derived results are
    # handled below. Genuine instrument series and stated
    # numbers stay (see _reading_value_supported).
    _step_texts = []
    for _step in data.get("procedure_steps") or []:
        if isinstance(_step, dict):
            _step_texts.append(str(_step.get("title") or ""))
            _step_texts.append(str(_step.get("detail") or ""))
    _apparatus_names = []
    for _item in data.get("apparatus") or []:
        if isinstance(_item, dict):
            _apparatus_names.append(str(_item.get("name") or ""))
        elif isinstance(_item, str):
            _apparatus_names.append(_item)
    _support_numbers: set = set()
    for _text in _step_texts:
        _support_numbers |= _stated_numbers(_text)
    for _entry in transcript_values:
        if _is_number(_entry.get("value")):
            _support_numbers.add(float(_entry["value"]))
    for _entry in measured_values + quantity_values:
        if _is_number(_entry.get("value")):
            _support_numbers.add(float(_entry["value"]))
    # Every transcript-recovered entry the analysis carried,
    # including one deduplicated into a carried reading: its
    # stated value supports that reading.
    for _raw in data.get("recovered_readings") or []:
        if isinstance(_raw, dict):
            if _is_number(_raw.get("value")):
                _support_numbers.add(float(_raw["value"]))
            _support_numbers |= _stated_numbers(
                str(_raw.get("span") or "")
            )
    _wording_tokens = set(
        re.findall(
            r"[a-z]+",
            " ".join(_step_texts + _apparatus_names).lower(),
        )
    )
    _wording_canonical: set = set()
    for _token in _wording_tokens:
        _wording_canonical.add(_token)
        if _token.endswith("s") and len(_token) > 3:
            _wording_canonical.add(_token[:-1])
    for _name in _apparatus_names:
        _tokens, _sym = _canonical_quantity(_name)
        _wording_canonical |= set(_tokens)
    _unit_counts: dict = {}
    _unit_values: dict = {}
    _unit_by_name: dict = {}
    for _definition in definitions:
        if _definition["unit"]:
            _unit_by_name[_norm_key(_definition["name"])] = (
                _norm_unit(_definition["unit"])
            )
    for _entry in unique_recovered:
        _unit = _norm_unit(_entry.get("unit")) or _unit_by_name.get(
            _norm_key(str(_entry.get("name") or "")), ""
        )
        if _unit:
            _unit_counts[_unit] = _unit_counts.get(_unit, 0) + 1
            if _is_number(_entry.get("value")):
                _unit_values.setdefault(_unit, set()).add(
                    float(_entry["value"])
                )
    _support = {
        "numbers": _support_numbers,
        "instrument": bool(_wording_tokens & _INSTRUMENT_TOKENS),
        "unit_counts": _unit_counts,
        "unit_values": _unit_values,
        "unit_by_name": _unit_by_name,
        "wording_tokens": _wording_tokens,
        "wording_canonical": _wording_canonical,
        "measured_tokens": [
            _canonical_quantity(d["name"])[0]
            for d in measured_defs + quantity_defs
        ],
        "measuring": bool(
            _wording_tokens
            & {
                "measure",
                "measured",
                "measuring",
                "read",
                "reading",
                "record",
                "recorded",
                "note",
                "observe",
                "observed",
            }
        ),
        "counting": bool(
            _wording_tokens & _COUNTING_WORDS
            or any(
                _is_count_reading(_e)
                for _e in transcript_values
            )
        ),
    }
    dropped_unsupported = [
        entry
        for entry in unique_recovered
        if str(entry.get("source") or "") != "transcript"
        and _derived_reading_kind(str(entry.get("name") or ""), data)
        is None
        and not _entry_span_supports(entry)
        and not _reading_value_supported(entry, _support)
    ]
    if dropped_unsupported:
        _drop_tokens = {
            _canonical_quantity(str(entry.get("name") or ""))[0]
            for entry in dropped_unsupported
        }
        _kept_tokens = {
            _canonical_quantity(str(entry.get("name") or ""))[0]
            for entry in unique_recovered
            if entry not in dropped_unsupported
        }
        _drop_keys = set()
        for column in columns:
            _tokens, _sym = _canonical_quantity(column["label"])
            if (
                _tokens
                and _tokens in _drop_tokens
                and _tokens not in _kept_tokens
            ):
                _drop_keys.add(column["key"])
        if _drop_keys:
            columns = [
                c for c in columns if c["key"] not in _drop_keys
            ]
            rows = [
                {
                    k: v for k, v in row.items()
                    if k not in _drop_keys
                }
                for row in rows
            ]
            rows = [row for row in rows if row]
            if not rows:
                row_source = ""
        unique_recovered = [
            entry
            for entry in unique_recovered
            if entry not in dropped_unsupported
        ]

    # Derived / worked results are not plain readings: they
    # leave the readings table and are listed separately in
    # derived_quantities, labelled for what they are. The
    # table keeps only measurements.
    derived_entries: list = []
    for entry in unique_recovered:
        kind = _derived_reading_kind(str(entry.get("name") or ""), data)
        if kind is not None:
            derived_entries.append({
                "name": entry["name"],
                "value": entry["value"],
                "unit": entry.get("unit", ""),
                "kind": kind,
                "source": entry.get("source", ""),
            })
    if derived_entries:
        derived_keys: set = set()
        for entry in derived_entries:
            tokens, _sym = _canonical_quantity(str(entry["name"]))
            key = key_by_canonical.get(tokens) if tokens else None
            if key is not None:
                derived_keys.add(key)
        if derived_keys:
            columns = [
                c for c in columns if c["key"] not in derived_keys
            ]
            rows = [
                {k: v for k, v in row.items() if k not in derived_keys}
                for row in rows
            ]
            rows = [row for row in rows if row]

    # Identical rows (the same reading carried twice under two
    # names) collapse to one.
    unique_rows: list = []
    seen_rows: set = set()
    for row in rows:
        marker = tuple(sorted(row.items(), key=lambda kv: kv[0]))
        if marker not in seen_rows:
            seen_rows.add(marker)
            unique_rows.append(row)
    rows = unique_rows

    if columns and rows:
        precision_notes = (
            "Columns are the quantities the video analysis named. "
            "Rows hold only readings actually recovered from the "
            "video; no reading has been invented, averaged, or "
            "completed. A teacher must confirm every value before "
            "it is used as a worked example."
        )
    elif columns:
        precision_notes = (
            "Columns are the quantities the video analysis named, "
            "but no readings were recovered from the video, so the "
            "rows are empty. A teacher supplies the readings; none "
            "have been invented."
        )
    else:
        precision_notes = (
            "No measured quantities were recovered from the video, "
            "so no readings table could be built. A teacher "
            "supplies the quantities and readings; none have been "
            "invented."
        )

    if dropped_unsupported:
        precision_notes += (
            " Readings whose values are evidenced nowhere in "
            "the video (no stated number, no instrument "
            "measuring them) were dropped, not kept: "
            + ", ".join(
                f"{entry['name']} = "
                f"{_reading_display_value(entry)}"
                + (f" {entry['unit']}" if entry.get("unit") else "")
                for entry in dropped_unsupported
            )
            + "."
        )

    if derived_entries:
        precision_notes += (
            " Derived or worked results ("
            + ", ".join(
                str(entry["name"]) for entry in derived_entries
            )
            + ") are listed separately as derived quantities, "
            "not as readings."
        )

    if transcript_values:
        sources = sorted({
            str(entry.get("source") or "")
            for entry in transcript_values
            if str(entry.get("source") or "")
        })
        spans = [
            f"{entry['name']} = "
            f"{_reading_display_value(entry)}"
            + (f" {entry['unit']}" if entry.get("unit") else "")
            + f" ({entry.get('source') or 'transcript'}: "
            f"“{entry['span']}”)"
            for entry in transcript_values
            if str(entry.get("span") or "").strip()
        ]
        precision_notes += (
            " Readings recovered from "
            + (", ".join(sources) if sources else "the transcript")
            + " are included with their source spans in the "
            "recovered readings"
            + (": " + "; ".join(spans) + "." if spans else ".")
            + " A teacher confirms them against the video."
        )

    spec = {
        "kind": "table",
        "columns": columns,
        "derived_quantities": derived_entries,
        "graph_spec": None,
        "tolerance": {},
        "precision_notes": precision_notes,
        "rows": rows,
        "verification_mode": "teacher_confirm",
        # worked_result is deliberately ABSENT: no derived constant
        # is stated for a generated practical. Recovered values
        # live in the rows and the generated metadata, for a
        # teacher to confirm.
    }
    return spec, unique_recovered, columns, row_source


# ------------------------------------------------------------ variations


def _variation_axes(data: dict, design: Optional[dict]) -> list:
    """Explicit variation axes when the analysis states them;
    otherwise machine-only axes, labelled as such. A machine-only
    axis is a platform movement, never presented as a practical
    variation recovered from the video, and carries no invented
    numeric range."""
    axes: list = []
    raw = data.get("variation_axes")
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, str):
                name = _clean(item, 120)
                if name:
                    axes.append({
                        "name": name,
                        "source": "explicit_from_video_analysis",
                        "label": (
                            "VARIATION NAMED IN THE VIDEO ANALYSIS — "
                            "TEACHER TO CONFIRM"
                        ),
                        "teacher_confirm": True,
                        # A named axis with no recovered range is
                        # named as teacher-to-set, never silently
                        # dropped: the video named the variation
                        # but no values for it, so a teacher sets
                        # them. (The inspector controls only ever
                        # render axes WITH values; without this
                        # note the axis would vanish from the
                        # practical without a trace.)
                        "note": (
                            "No range was recovered — teacher to "
                            "set the values."
                        ),
                    })
            elif isinstance(item, dict):
                name = _clean(
                    item.get("name") or item.get("axis")
                    or item.get("parameter") or "",
                    120,
                )
                if not name:
                    continue
                axis = {
                    "name": name,
                    "source": "explicit_from_video_analysis",
                    "label": (
                        "VARIATION NAMED IN THE VIDEO ANALYSIS — "
                        "TEACHER TO CONFIRM"
                    ),
                    "teacher_confirm": True,
                }
                for field_name in ("values", "values_seen", "options",
                                   "range", "unit", "note", "notes"):
                    value = item.get(field_name)
                    if value is not None and value != "":
                        axis[field_name] = value
                if axis.get("values_seen") and not axis.get("values"):
                    # The values the video showed, under the name
                    # the axis builder reads: a range stated only
                    # as values_seen would otherwise never appear
                    # as a variation setting.
                    axis["values"] = axis["values_seen"]
                if not any(
                    axis.get(field_name)
                    for field_name in (
                        "values", "values_seen", "options", "range"
                    )
                ) and not axis.get("note") and not axis.get("notes"):
                    axis["note"] = (
                        "No range was recovered — teacher to set "
                        "the values."
                    )
                axes.append(axis)
    if axes:
        # No cap: every recovered axis is returned, in the
        # analysis's order. A cap here silently dropped the
        # real axis (mass 50-200 g, Force 0.5-2.5 N) whenever
        # more than a few were recovered.
        return axes

    parameters = (design or {}).get("parameters")
    if isinstance(parameters, dict):
        for name, spec in parameters.items():
            clean_name = _clean(name, 120)
            if not clean_name or not isinstance(spec, dict):
                continue
            axis = {
                "name": clean_name,
                "source": "machine_only",
                "label": (
                    "MACHINE-ONLY VARIATION — NOT A PRACTICAL "
                    "VARIATION RECOVERED FROM THE VIDEO"
                ),
                "teacher_confirm": True,
            }
            for field_name in ("value", "min", "max", "unit"):
                if _is_number(spec.get(field_name)) or (
                    field_name == "unit" and spec.get(field_name)
                ):
                    axis[field_name] = spec[field_name]
            axes.append(axis)
    if axes:
        # No cap here either: machine-only axes are not
        # truncated.
        return axes

    return [
        {
            "name": "carriage position along the bench",
            "source": "machine_only",
            "label": (
                "MACHINE-ONLY VARIATION — NOT A PRACTICAL "
                "VARIATION RECOVERED FROM THE VIDEO"
            ),
            "teacher_confirm": True,
            "note": (
                "No practical variation was recovered from the "
                "video. The bench gantry carriage can be "
                "repositioned; a teacher sets any range."
            ),
        },
        {
            "name": "step repeat count",
            "source": "machine_only",
            "label": (
                "MACHINE-ONLY VARIATION — NOT A PRACTICAL "
                "VARIATION RECOVERED FROM THE VIDEO"
            ),
            "teacher_confirm": True,
            "note": (
                "The generated steps can be repeated for further "
                "readings once a teacher confirms the method."
            ),
        },
    ]


# ---------------------------------------------------------------- design


def _normalise_design(design: Any, warnings: list) -> tuple:
    """(end_effector, source, modules, dimensions, script_steps,
    parameters, configuration_inputs).

    The effector is the design's only when it is in the platform
    catalogue; anything else is dropped with a warning and the
    platform default is used, labelled as a default. Modules are
    likewise catalogue-only. ``configuration_inputs`` carries
    the design's named configuration and required motions,
    catalogue-validated: an unknown configuration is dropped
    with a warning (the builder then selects deterministically
    from the task evidence), and unknown motions are dropped.
    The design's own capability claims are never carried --
    the manifest is rebuilt from the catalogue."""
    data = _as_dict(design, _DESIGN_FIELDS)
    if not data:
        return (
            PLATFORM_DEFAULT_END_EFFECTOR,
            "platform_default_not_recovered",
            [],
            {},
            [],
            {},
            {"configuration": "", "required_motions": []},
        )

    raw_effector = data.get("end_effector")
    effector = ""
    source = ""
    if isinstance(raw_effector, str) and raw_effector.strip():
        candidate = re.sub(
            r"[\s\-]+", "_", raw_effector.strip().lower()
        ).strip("_")
        if candidate in END_EFFECTORS:
            effector = candidate
            source = "design"
        else:
            warnings.append(
                f"The design named end effector '{raw_effector.strip()}', "
                "which is not in the platform catalogue; it was "
                "dropped and the platform default is used instead."
            )
            effector = PLATFORM_DEFAULT_END_EFFECTOR
            source = "invalid_design_effector_dropped_platform_default"
    if not effector:
        effector = PLATFORM_DEFAULT_END_EFFECTOR
        source = "platform_default_not_recovered"

    modules: list = []
    raw_modules = data.get("modules")
    if isinstance(raw_modules, (list, tuple)):
        for raw in raw_modules:
            if not isinstance(raw, str):
                continue
            name = re.sub(r"[\s\-]+", "_", raw.strip().lower()).strip("_")
            if name in PLATFORM_MODULES:
                if name not in modules:
                    modules.append(name)
            elif name:
                warnings.append(
                    f"The design named module '{raw.strip()}', which "
                    "is not in the platform catalogue; it was dropped."
                )

    dimensions: dict = {}
    raw_dimensions = data.get("dimensions_mm")
    if isinstance(raw_dimensions, dict):
        for name, value in raw_dimensions.items():
            if isinstance(name, str) and name.strip() and _is_number(value):
                dimensions[name.strip()[:80]] = value

    script_steps: list = []
    raw_steps = data.get("script_steps")
    if isinstance(raw_steps, (list, tuple)):
        for raw in raw_steps:
            entry = _entry_dict(raw)
            if entry is None:
                continue
            title = _clean(entry.get("title") or "", 160)
            action = _clean(
                entry.get("action") or entry.get("label") or ""
            ).lower()
            if title and action in _VOCABULARY:
                script_steps.append({
                    "title": title,
                    "action": action,
                    "detail": _clean(entry.get("detail") or ""),
                })

    parameters = data.get("parameters")

    configuration = ""
    raw_configuration = data.get("configuration")
    if isinstance(raw_configuration, str) and raw_configuration.strip():
        resolved = catalogue_configuration(raw_configuration)
        if resolved is not None:
            configuration = resolved
        else:
            warnings.append(
                f"The design named configuration "
                f"'{raw_configuration.strip()}', which is not in "
                "the platform catalogue; it was dropped and the "
                "configuration was selected from the task "
                "evidence instead."
            )
    required_motions: list = []
    raw_motions = data.get("required_motions")
    if isinstance(raw_motions, (list, tuple)):
        for raw in raw_motions:
            resolved_motion = catalogue_motion(raw)
            if resolved_motion is not None:
                if resolved_motion not in required_motions:
                    required_motions.append(resolved_motion)
            elif isinstance(raw, str) and raw.strip():
                warnings.append(
                    f"The design named required motion "
                    f"'{raw.strip()}', which is not in the "
                    "platform catalogue; it was dropped."
                )
    return (
        effector,
        source,
        modules,
        dimensions,
        script_steps,
        parameters if isinstance(parameters, dict) else {},
        {
            "configuration": configuration,
            "required_motions": required_motions,
        },
    )


# ----------------------------------------------------------------- title


#: Verbs whose gerund doubles the final consonant
#: ("cut" -> "cutting", "stop" -> "stopping").
_DOUBLING_VERBS = frozenset(
    {
        "cut", "stop", "run", "rub", "tap", "rip", "pin",
        "stir", "spin", "drop", "trim", "wrap", "clip",
    }
)


#: Verbs that may open an action title: the transcript
#: action verbs plus the robot vocabulary. A title is only
#: ever built from a real verb -- "I" gerunds to "Iing" and
#: "the" to "thing", so a first word outside this set means
#: no usable action wording and no title is derived from it.
_TITLE_VERBS = _TRANSCRIPT_ACTION_VERBS | _VOCABULARY


def _gerund(verb: str) -> str:
    """The -ing form of a verb, for an action title."""
    verb = verb.lower()
    if not verb.isalpha():
        return ""
    if verb.endswith("ie"):
        return verb[:-2] + "ying"
    if verb.endswith("e") and verb != "be":
        return verb[:-1] + "ing"
    if verb in _DOUBLING_VERBS:
        return verb + verb[-1] + "ing"
    return verb + "ing"


#: Words that end the object in an action title: the verb's
#: object is what follows the verb up to a preposition or a
#: clause boundary, at most three words.
_TITLE_STOP_WORDS = frozenset(
    {
        "on", "in", "into", "from", "with", "using", "by",
        "to", "at", "over", "under", "after", "before", "and",
        "then", "until", "while", "when", "as", "of", "for",
    }
)


def _action_title(text: str) -> str:
    """An action title (verb + object) from procedure wording
    -- "Pound the yam into pieces" -> "Pounding yam" -- or ""
    when the wording names no usable action. The first word
    must be a real verb (see :data:`_TITLE_VERBS`): "I have
    ..." and "The angle ..." name no action, so they yield
    no title instead of gibberish ("Iing have", "Thing angle
    you can"). An object of pronouns only ("Doing this") is
    likewise no usable action wording. A title is never
    assembled from apparatus or material names."""
    cleaned = re.sub(
        r"^\s*(step\s*)?\d{1,2}[.)]\s*", "", _clean(text, 200)
    )
    words = cleaned.rstrip(".").split()
    if len(words) < 2:
        return ""
    verb = words[0].strip(".,:;").lower()
    if verb in _TITLE_VERBS:
        gerund = _gerund(verb)
    elif verb.endswith("ing") and _is_action_verb(verb):
        # Already a gerund of a known verb ("Melting butter"):
        # use it as-is instead of gerunding it again.
        gerund = verb
    else:
        return ""
    if not gerund:
        return ""
    obj: list = []
    for word in words[1:]:
        lowered = word.strip(".,:;").lower()
        if not lowered:
            continue
        if lowered in _TITLE_STOP_WORDS:
            break
        if lowered in ("the", "a", "an"):
            continue
        if lowered in _TITLE_PRONOUN_OBJECTS:
            continue
        obj.append(word.strip(".,:;"))
        if len(obj) >= 3:
            break
    if not obj:
        return ""
    title = f"{gerund.capitalize()} {' '.join(obj)}"
    return title


def _derive_title(data: dict, apparatus: list, sequence: str,
                  steps: Optional[list] = None) -> tuple:
    """(title, title_source). An explicit title -- the
    analysis's own title, or the video's task name -- is used
    as stated; otherwise the title is derived from the ACTION
    (verb + object, e.g. "Pounding yam", "Focusing a
    microscope"), never by joining apparatus or material
    names: two different practicals that happen to share
    apparatus must never share a title. When there is no
    real title and no usable action wording, the title is
    the plain "Untitled task from video — teacher to
    confirm", never a title built from gibberish fragments
    or from the first sentence's words. Either way the title
    is marked generated -- it never claims a known
    practical's name was verified."""
    explicit = _clean(
        data.get("practical_title") or data.get("title")
        or data.get("task_name") or data.get("video_title") or "",
        160,
    )
    if explicit and _norm_key(explicit) not in (
        "practical", "unknown", "unknown practical", "video",
        "demonstration", "experiment",
    ):
        if explicit.lower().startswith("generated"):
            return explicit, "explicit_from_video_analysis"
        return (
            f"Generated practical: {explicit}",
            "explicit_from_video_analysis",
        )

    for text in [
        (steps[0].get("title") or steps[0].get("narration", ""))
        if steps else "",
        (steps[0].get("narration", "") if steps else ""),
    ]:
        action = _action_title(text)
        if action:
            return (
                f"Generated practical: {action} (from video)",
                "derived_from_action_in_video",
            )
    sentences = _split_sequence(sequence)
    if sentences:
        action = _action_title(sentences[0])
        if action:
            return (
                f"Generated practical: {action} (from video)",
                "derived_from_sequence_wording",
            )
    # No real title and no usable action wording anywhere:
    # never emit a title built from gibberish fragments or
    # from the first sentence's words. A plain untitled
    # title, labelled for the teacher to confirm.
    return (
        "Untitled task from video — teacher to confirm",
        "untitled_from_video",
    )


#: Schematic scene-prop sizes (mm) by apparatus class. These
#: are LAYOUT placeholders, not measured geometry: a metre rule
#: is drawn long and thin because that is what a rule looks like
#: on a bench, not because its length was measured -- every prop
#: carries "schematic": True saying so. A rule or a wire is long
#: and thin; a burette or a spring is tall and thin; a flask or
#: beaker is a squat vessel.
_SCHEMATIC_SIZE_RULES: tuple[tuple[tuple[str, ...], list], ...] = (
    (("rule", "ruler"), [300, 30, 20]),
    (("wire", "thread", "string", "cable"), [240, 20, 20]),
    (("burette", "pipette"), [40, 40, 300]),
    (("retort stand",), [140, 120, 320]),
    (("spring",), [40, 40, 140]),
    (("flask", "beaker", "test tube", "cell", "funnel"), [120, 120, 160]),
    (("stopwatch", "stop clock", "clock"), [60, 60, 25]),
    (("balance", "scale"), [160, 140, 80]),
)


def _schematic_size_mm(name: str) -> list:
    """The schematic size for one apparatus name, by class --
    long and thin for rules and wires, tall and thin for
    burettes, squat for vessels, the neutral box otherwise."""
    lowered = str(name).lower()
    for words, size in _SCHEMATIC_SIZE_RULES:
        if any(word in lowered for word in words):
            return list(size)
    return [120, 80, 60]


#: Words in a readability reason that say the "reading" came
#: from a diagram, a slide, or a worked example on screen --
#: not from a measurement of a real practical. (The derived
#: names live with :func:`_derived_reading_kind`, above
#: :func:`_observation`.)
_DIAGRAM_WORDS = (
    "illustration",
    "diagram",
    "slide",
    "worked example",
    "worked-example",
    "screenshot",
)

#: Phrases that say the readings THEMSELVES came from a
#: diagram / slide / worked example -- the source of the
#: numbers, not a diagram merely visible in the video. A
#: reason like "circuit diagram and instruction overlay
#: partly legible" mentions a diagram but describes a real
#: meter reading, so it must NOT flag the reading: only
#: evidence that the numbers are drawn, not measured, flags.
_DIAGRAM_SOURCE_PATTERNS = (
    "slide",
    "slides only",
    "worked example",
    "worked-example",
    "screenshot",
    "illustration",
    "from a diagram",
    "from the diagram",
    "diagram only",
    "diagrams only",
    "diagram shows",
    "shown in a diagram",
    "values from a diagram",
)


def _readability_reasons(data: dict) -> list:
    """The raw readability reasons the analysis carries, as
    strings -- refusal reasons plus the readability block's own
    reasons and label, whatever shape they arrived in."""
    reasons = list(_string_list(data.get("refusal_reasons")))
    readability = data.get("readability")
    if isinstance(readability, str):
        if readability.strip():
            reasons.append(readability)
    elif isinstance(readability, dict):
        reasons.extend(_string_list(readability.get("reasons")))
        for field_name in ("label", "status", "detail", "note"):
            value = readability.get(field_name)
            if isinstance(value, str) and value.strip():
                reasons.append(value)
    return reasons


def _flag_recovered_readings(recovered: list, data: dict, warnings: list) -> dict:
    """Flag recovered readings that are not measurements, in
    place (each flagged reading gains ``kind`` and ``note``),
    and return the ``reading_flags`` summary for the metadata.

    - When the readability evidence says the NUMBERS came
      from a diagram, a slide, or a worked example (slides
      only, a worked example, values from a diagram), EVERY
      reading is flagged ``diagram_illustration``: the numbers
      come from something drawn on screen, not from a
      measurement of the practical. A diagram merely visible
      in the video ("circuit diagram ... partly legible")
      does NOT flag a real meter reading.
    - When a reading's name is a derived result (refractive
      index, focal length, ...) or a worked result (an
      efficiency, a mean), it is flagged with its kind
      (``seen_conclusion`` / ``derived/worked-result``): a
      result stated or computed in the video, not a
      measurement taken in it.
    - A count (organisms per quadrat, a tally) is a
      legitimate unitless reading: it gains a count note and
      is listed under ``count_readings``, labelled as a
      count -- never flagged as a missing physical unit and
      never dropped as a bare display number. A mean count
      is a derived result (flagged above), shown only as
      derived.
    - A reading recovered without a unit gains a note and is
      listed: a unit must never slip through silently.
    - A bare unitless display number naming no quantity
      ("sewing machine display left value 1") is not a
      reading at all: :func:`_observation` already dropped
      it from the table and the recovered readings, so it is
      recorded here (from the values the analysis carried)
      as dropped, with a warning -- never presented as a
      reading. A named quantity with a stated value but a
      missing unit is NOT dropped: it stays, flagged
      unitless above.
    Nothing is dropped silently -- a dropped reading is
    named in the flags and warned about; a flagged reading
    is still a recovered reading, labelled for what it is."""
    reasons_text = " ".join(_readability_reasons(data)).lower()
    diagram = any(
        phrase in reasons_text
        for phrase in _DIAGRAM_SOURCE_PATTERNS
    )
    seen_conclusions: list = []
    derived_results: list = []
    unitless: list = []
    counts: list = []
    for reading in recovered:
        if not isinstance(reading, dict):
            continue
        name = str(reading.get("name") or "")
        if diagram:
            reading["kind"] = (
                "diagram_illustration — not a measurement"
            )
            reading["note"] = (
                "This value comes from a diagram, slide or "
                "worked example shown in the video, not from a "
                "measurement of the practical — a teacher "
                "confirms it before use."
            )
        else:
            kind = _derived_reading_kind(name, data)
            if kind is not None:
                reading["kind"] = kind
                if kind.startswith("seen_conclusion"):
                    reading["note"] = (
                        f"This value is a result stated in the video "
                        f"('{name}'), not a measurement taken in it — "
                        "a teacher confirms it before use."
                    )
                    seen_conclusions.append(name)
                else:
                    reading["note"] = (
                        f"This value is a result computed from the "
                        f"readings ('{name}'), not a measurement "
                        "taken in it — a teacher confirms it "
                        "before use."
                    )
                    derived_results.append(name)
        if _is_count_reading(reading):
            # A count is labelled as a count, with its source
            # span when one was recovered: a legitimate
            # unitless reading, not a missing unit. The unit
            # shown is the count label itself.
            counts.append(name)
            if not str(reading.get("unit") or "").strip():
                reading["unit"] = "count"
            note = (
                "Count recovered from the video — labelled as "
                "a count (counts have no physical unit); a "
                "teacher confirms it against the video."
            )
            span = str(reading.get("span") or "").strip()
            if span:
                note += f" Source: “{span}”."
            if reading.get("note"):
                reading["note"] = reading["note"] + " " + note
            else:
                reading["note"] = note
        elif not str(reading.get("unit") or "").strip():
            unitless.append(name)
            note = (
                "No unit was recovered for this reading — a "
                "teacher must confirm its unit before use."
            )
            if reading.get("note"):
                reading["note"] = reading["note"] + " " + note
            else:
                reading["note"] = note
    if diagram:
        warnings.append(
            "The readings come from a diagram, slide or worked "
            "example shown in the video, not from measurements "
            "of the practical — a teacher must confirm every "
            "value before use."
        )
    if seen_conclusions:
        warnings.append(
            "Reading(s) "
            + ", ".join(seen_conclusions)
            + " are result(s) stated in the video, not "
            "measurements taken in it — a teacher must confirm "
            "them before use."
        )
    if derived_results:
        warnings.append(
            "Reading(s) "
            + ", ".join(derived_results)
            + " are derived/worked result(s) computed from the "
            "readings, not measurements — a teacher must "
            "confirm them before use."
        )
    if counts:
        warnings.append(
            "Count reading(s) "
            + ", ".join(counts)
            + " were recovered from the video and are labelled "
            "as counts — a teacher must confirm them against "
            "the video."
        )
    if unitless:
        warnings.append(
            "Reading(s) "
            + ", ".join(unitless)
            + " were recovered without a unit — a teacher must "
            "confirm the unit before use."
        )
    dropped_bare = [
        name
        for name, _value, unit in _carried_numeric_readings(data)
        if not str(unit or "").strip()
        and not _reading_names_a_quantity(name)
    ]
    if dropped_bare:
        warnings.append(
            "Reading(s) "
            + ", ".join(dropped_bare)
            + " are bare unitless display numbers naming no "
            "quantity, so they were dropped, not presented as "
            "readings — a teacher must confirm any real reading "
            "from the video."
        )
    return {
        "diagram_illustration": bool(diagram),
        "seen_conclusions": seen_conclusions,
        "derived_results": derived_results,
        "unitless_readings": unitless,
        "count_readings": counts,
        "dropped_bare_display_readings": dropped_bare,
    }


# ------------------------------------------------- cause-effect / alignment


def _attach_cause_effect(
    steps: list, recovered: list, transcript_effects=()
) -> list:
    """Attach the cause -> effect pair to every generated step,
    in the steps' own order. The pair is derived from the step
    wording plus the recovered readings (see
    :func:`mimforge.identification.cause_effect_for_step`); a
    step with no observable change in the evidence carries an
    absent effect, never an invented one.

    Precedence, highest first:

    1. a REVIEW-corrected effect (``corrected_effect`` set by
       the correction loop, only for a validated change whose
       reason cites specific frame or transcript evidence and
       which is listed in the review's ``changes`` -- shown
       to the teacher -- and only on a generated practical,
       which is labelled for teacher confirmation before it
       is used). A validated corrected video_effect outranks
       everything, including a wording-stated clause: that is
       the s12 flame-order reversal and the s27 garbled
       effect -- the wording states the wrong outcome, and
       the correction is the fix. If any of those conditions
       fails the flag is never set, the stated outcome
       stands, and the correction is dropped with an honest
       record by the validator. Nothing below ever
       overwrites a corrected effect.
    2. a stated outcome the step itself carries (its
       expected observation, or a change clause its wording
       states) -- never overwritten.
    3. a cause -> effect the NARRATION states ("when you
       release the bob, it swings"), step-matched with its
       verbatim span as evidence (see
       :func:`mimforge.identification.transcript_effect_for_step`):
       recovered, because the video states it in words. It
       outranks the frame-only video effect and the generic
       inference -- a stated outcome is stronger evidence
       than either -- and each stated pair attaches to at
       most one step.
    4. the video analysis's own visible effect
       (``video_effect``) -- recovered, evidence "video
       analysis".
    5. the wording/reading/inference pair from
       ``cause_effect_for_step`` (a recovered reading link,
       a teacher-confirm inference, or absent).
    """
    entries = [
        entry
        for entry in (transcript_effects or ())
        if isinstance(entry, dict)
    ]
    # First pass: each step's own pair and precedence flags.
    prepared: list = []
    for step in steps:
        pair = cause_effect_for_step(step, tuple(recovered))
        evidence = str(pair.get("evidence") or "")
        prepared.append({
            "step": step,
            "pair": pair,
            "video_effect": str(
                step.get("video_effect") or ""
            ).strip(),
            "stated": evidence.startswith(
                "template expected observation"
            ) or evidence.startswith("wording states"),
            "corrected": bool(step.get("corrected_effect")),
        })
    # Transcript assignment is global: every eligible step's
    # best stated pair is scored, and pairs are assigned to
    # their best step first -- a statement about cooling
    # belongs to the cooling step even when an earlier
    # pouring step also mentions the mould. Each stated pair
    # attaches to at most one step.
    candidates: list = []
    for index, item in enumerate(prepared):
        if item["corrected"] or item["stated"] or not entries:
            continue
        match = transcript_effect_match(
            item["step"], tuple(entries)
        )
        if match is not None:
            pair, score, span = match
            candidates.append((score, index, span, pair))
    candidates.sort(key=lambda c: (c[0], -c[1]), reverse=True)
    assigned: dict = {}
    used_spans: set = set()
    for score, index, span, pair in candidates:
        if index in assigned or span in used_spans:
            continue
        assigned[index] = pair
        used_spans.add(span)
    for index, item in enumerate(prepared):
        step = item["step"]
        pair = item["pair"]
        video_effect = item["video_effect"]
        if item["corrected"] and video_effect:
            pair = {
                "cause": pair.get("cause", ""),
                "effect": video_effect,
                "source": "recovered",
                "evidence": "video analysis",
            }
        elif item["stated"]:
            pass
        elif index in assigned:
            transcript_pair = assigned[index]
            if not transcript_pair.get("cause"):
                transcript_pair["cause"] = pair.get("cause", "")
            pair = transcript_pair
        elif video_effect:
            pair = {
                "cause": pair.get("cause", ""),
                "effect": video_effect,
                "source": "recovered",
                "evidence": "video analysis",
            }
        step["cause_effect"] = pair
    return steps


def _source_procedure_items(
    data: dict, procedure_source: str, sequence: str, transcript: str
) -> list:
    """The procedure items the generated steps were built from,
    as short texts, in order: explicit procedure-step titles,
    sequence sentences, transcript sentences, or timed-action
    labels -- whichever source the builder actually used."""
    if procedure_source == "explicit_procedure_steps":
        raw = data.get("procedure_steps")
        if not isinstance(raw, (list, tuple)) or not raw:
            raw = data.get("steps")
        items: list = []
        if isinstance(raw, (list, tuple)):
            for item in raw:
                if isinstance(item, str):
                    text = _clean(item, 120)
                else:
                    entry = _entry_dict(item)
                    text = _clean(
                        (entry or {}).get("title") or ""
                        , 120,
                    ) or _clean(
                        (entry or {}).get("narration") or "", 120
                    )
                if text:
                    items.append(text)
        return items
    if procedure_source == "sequence_wording":
        return _split_sequence(sequence)
    if procedure_source == "transcript":
        return _split_sequence(transcript)
    if procedure_source == "timed_actions":
        return [
            action["label"]
            for action in _normalise_actions(data)
        ]
    return []


def _carried_numeric_readings(data: dict) -> list:
    """Every numeric value the analysis carried, as
    (name, value, unit) markers: explicit readings, quantities
    with values, and measured quantities with values. A
    carried value that the builder did not recover is an
    alignment miss, listed, never hidden."""
    carried: list = []
    seen: set = set()

    def add(name, value, unit):
        name = _clean(name, 120)
        if not name or not _is_number(value):
            return
        tokens, _symbolic = _canonical_quantity(name)
        marker = (tokens, float(value), _norm_unit(unit))
        if marker not in seen:
            seen.add(marker)
            carried.append(
                (_norm_key(name), float(value), _clean(unit, 40))
            )

    raw = data.get("readings")
    if isinstance(raw, dict):
        for name, value in raw.items():
            if isinstance(value, (list, tuple)):
                for item in value:
                    add(name, item, "")
            else:
                add(name, value, "")
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            if not isinstance(item, dict):
                continue
            name = (
                item.get("name") or item.get("quantity")
                or item.get("label") or ""
            )
            if "value" in item:
                add(name, item.get("value"), item.get("unit", ""))
            else:
                for key, value in item.items():
                    if _norm_key(str(key)) in (
                        "trial", "row", "index", "set", "unit",
                        "units", "notes", "source",
                    ):
                        continue
                    add(str(key), value, "")
    quantities = data.get("quantities")
    if isinstance(quantities, dict):
        for name, spec in quantities.items():
            if isinstance(spec, dict):
                add(name, spec.get("value"), spec.get("unit", ""))
            else:
                add(name, spec, "")
    measured = data.get("measured_quantities")
    if isinstance(measured, dict):
        for name, spec in measured.items():
            if isinstance(spec, dict):
                add(name, spec.get("value"), spec.get("unit", ""))
            else:
                add(name, spec, "")
    elif isinstance(measured, (list, tuple)):
        for item in measured:
            if isinstance(item, dict):
                add(
                    item.get("name") or item.get("label") or "",
                    item.get("value"),
                    item.get("unit", ""),
                )
    return carried


def _alignment_record(
    data: dict,
    procedure_source: str,
    steps: list,
    apparatus: list,
    recovered: list,
    sequence: str,
    transcript: str,
    materials: list = (),
) -> dict:
    """The alignment of the built practical against the video
    evidence it was built from, as fractions of what was
    recovered -- never a bare "100%".

    - ``sequence_match``: procedure items the steps trace to
      (one step per item, by construction) over the items the
      source carried; items beyond the steps are listed.
    - ``apparatus_match``: analysis apparatus + materials
      names present in the built apparatus and materials
      lists over the names the analysis carried; dropped
      names are listed. A material the build placed in the
      materials list is carried, not unmatched -- counting
      only the apparatus list reported every correctly
      placed material as dropped (gate 5f.7).
    - ``measured_behaviour_match``: numeric values the
      analysis carried that survive in the recovered readings
      over the values carried; missing values are listed.
      When the analysis carried no numeric values at all the
      match is "no measured behaviour was recovered", not a
      percentage.

    The overall line states the three fractions and how many
    items are teacher-confirm; a practical that aligns on all
    recovered evidence says so as "n of n", never as 100%.
    """
    source_items = _source_procedure_items(
        data, procedure_source, sequence, transcript
    )
    matched_sequence = min(len(steps), len(source_items))
    sequence_match = {
        "matched": matched_sequence,
        "of": len(source_items),
        "coverage": f"{matched_sequence}/{len(source_items)}",
        "unmatched": source_items[len(steps):],
    }

    source_names: list = []
    for field_name in ("apparatus", "materials"):
        raw = data.get(field_name)
        if not isinstance(raw, (list, tuple)):
            continue
        for item in raw:
            entry = _entry_dict(item)
            if entry is None:
                continue
            name = _clean(entry.get("name"), 120)
            if not name or _norm_key(name) in _GENERIC_NAMES:
                continue
            if _norm_key(name) not in {
                _norm_key(n) for n in source_names
            }:
                source_names.append(name)
    template_names = {_norm_key(a["name"]) for a in apparatus} | {
        _norm_key(m["name"]) for m in materials
    }
    matched_apparatus = [
        name for name in source_names
        if _norm_key(name) in template_names
    ]
    apparatus_match = {
        "matched": len(matched_apparatus),
        "of": len(source_names),
        "coverage": f"{len(matched_apparatus)}/{len(source_names)}",
        "unmatched": [
            name for name in source_names
            if _norm_key(name) not in template_names
        ],
    }

    carried = _carried_numeric_readings(data)
    recovered_markers = {
        (
            _canonical_quantity(str(r.get("name") or ""))[0],
            float(r["value"]),
            _norm_unit(str(r.get("unit") or "")),
        )
        for r in recovered
        if isinstance(r, dict) and _is_number(r.get("value"))
    }
    missed = [
        c for c in carried
        if (
            _canonical_quantity(c[0])[0],
            float(c[1]),
            _norm_unit(c[2]),
        )
        not in recovered_markers
    ]
    if carried:
        behaviour_match = {
            "matched": len(carried) - len(missed),
            "of": len(carried),
            "coverage": f"{len(carried) - len(missed)}/{len(carried)}",
            "unmatched": [
                f"{name} = {value:g}"
                + (f" {unit}" if unit else "")
                for name, value, unit in missed
            ],
        }
    else:
        behaviour_match = {
            "matched": 0,
            "of": 0,
            "coverage": "0/0",
            "unmatched": [],
            "note": (
                "No measured behaviour was recovered from the "
                "video — teacher to confirm."
            ),
        }

    total = (
        sequence_match["of"] + apparatus_match["of"]
        + behaviour_match["of"]
    )
    matched_total = (
        sequence_match["matched"] + apparatus_match["matched"]
        + behaviour_match["matched"]
    )
    overall = (
        "ALIGNED ON RECOVERED EVIDENCE: "
        f"{matched_total} of {total} recovered items carried "
        "into the practical "
        f"(sequence {sequence_match['coverage']}, apparatus "
        f"{apparatus_match['coverage']}, measured behaviour "
        f"{behaviour_match['coverage']})"
    )
    if total == 0:
        overall = (
            "NO RECOVERED EVIDENCE TO ALIGN AGAINST — the "
            "practical was built from the procedure wording "
            "alone; a teacher confirms everything."
        )
    return {
        "sequence_match": sequence_match,
        "apparatus_match": apparatus_match,
        "measured_behaviour_match": behaviour_match,
        "overall": overall,
    }


# ------------------------------------------------------- local fit proposals
#
# When the review station is unavailable or returns no fits,
# the builder generates fit proposals locally for the gaps
# the evidence actually has -- a missing effect, a hazard
# with a referent in the task, a dropped spoken reading, a
# speed-limit impossibility, a signalled-but-missing test --
# so every gapped video offers its teacher something to
# approve or decline instead of a bare gap. Local fits are
# proposals like any other: they pass through the same
# validation guards, stay pending until the teacher
# approves, and enter the practical only labelled fitted.
# A gap with no plausible guarded fit gets none: the gap
# stays in the cannot-identify list, named.

#: Local effect-fit rules: (trigger words, referent words,
#: blocked words, effect template). The referent must be
#: named in the step's wording or apparatus refs; a blocked
#: word vetoes the rule (a solid poured never gains a
#: liquid-level effect). ``{ref}`` is the matched referent.
_LOCAL_EFFECT_RULES: tuple = (
    (
        ("stir", "mix", "whisk", "blend", "shake", "swirl"),
        ("mixture", "solution", "batter", "dough", "liquid",
         "ingredients", "contents"),
        (),
        "The {ref} becomes evenly mixed",
    ),
    (
        ("heat", "warm", "melt", "boil"),
        ("wax", "butter", "chocolate", "ice", "cheese",
         "oil", "water", "mixture", "liquid"),
        (),
        "The {ref} changes state as it warms",
    ),
    (
        ("cool", "chill", "refrigerate", "freeze", "set"),
        ("wax", "jelly", "mixture", "liquid", "chocolate",
         "dough", "solution"),
        (),
        "The {ref} sets as it cools",
    ),
    (
        ("pour", "add", "fill", "decant"),
        ("water", "oil", "liquid", "solution", "milk",
         "juice", "acid", "tea", "melted"),
        ("sand", "powder", "flour", "soil", "clay",
         "granules", "pellets", "sugar", "salt", "rice"),
        "The liquid level rises in the receiving vessel",
    ),
    (
        ("release", "let go", "drop"),
        ("bob", "pendulum"),
        (),
        "The {ref} swings freely after release",
    ),
    (
        ("release", "let go", "drop"),
        ("ball", "mass", "block", "weight"),
        (),
        "The {ref} moves freely after release",
    ),
    (
        ("throw", "launch", "shoot", "kick", "hit", "strike"),
        ("ball", "projectile", "stone", "disc"),
        (),
        "The {ref} travels through the air",
    ),
    (
        ("connect", "switch on", "close", "complete"),
        ("circuit", "battery", "cell", "wire", "meter",
         "ammeter", "voltmeter", "bulb", "lamp"),
        (),
        "Current flows and the circuit responds",
    ),
    (
        ("hang", "attach", "add", "load", "place"),
        ("spring", "elastic", "rubber band"),
        (),
        "The {ref} extends under the load",
    ),
    (
        ("weigh", "place", "put"),
        ("balance", "scale", "scales"),
        (),
        "The {ref} shows the weight",
    ),
    (
        ("focus", "adjust", "look"),
        ("microscope", "lens", "telescope"),
        (),
        "A sharp image forms",
    ),
    (
        ("knead", "roll", "shape", "mould", "mold", "press"),
        ("dough", "clay", "plasticine", "mixture"),
        (),
        "The {ref} changes shape under the hands",
    ),
    (
        ("cut", "slice", "chop", "trim"),
        ("dough", "clay", "paper", "card", "fabric", "wood",
         "vegetable", "fruit", "yam", "block"),
        (),
        "The {ref} is separated into pieces",
    ),
    (
        ("stretch", "pull"),
        ("elastic", "spring", "rubber band", "muscle",
         "body"),
        (),
        "The {ref} extends under the pull",
    ),
)

#: Local hazard-fit rules: (referent words, hazard). A
#: hazard is suggested only when the task's own apparatus,
#: materials, steps or narration name its referent -- the
#: same plausibility guard the fit validator applies.
_LOCAL_HAZARD_RULES: tuple = (
    (
        ("burner", "bunsen", "flame", "candle", "gas hob",
         "lighter", "match"),
        "open flame — burns",
    ),
    (
        ("knife", "blade", "scissors", "scalpel", "saw"),
        "sharp blade — cuts",
    ),
    (
        ("boil", "steam", "kettle", "hot oil", "hot wax",
         "oven", "saucepan", "frying pan"),
        "hot liquid or surface — scalds and burns",
    ),
    (
        ("chemical", "acid", "alkali", "reagent", "dye",
         "bleach"),
        "chemicals — skin and eye irritation",
    ),
    (
        ("mains", "plug", "live wire", "electric heater"),
        "mains electricity — shock risk",
    ),
    (
        ("drill", "power tool"),
        "power drill — rotating bit injury",
    ),
    (
        ("car jack", "jack up", "jacked up"),
        "vehicle on a jack — falling risk",
    ),
    (
        ("lithium", "li-ion"),
        "lithium-ion battery — fire risk if damaged",
    ),
    (
        ("glass", "beaker", "flask", "test tube", "burette"),
        "glassware — breakage cuts",
    ),
)


def _word_in_text(word: str, haystack: str) -> bool:
    """Whole-word match, plural-tolerant, and compound-
    tolerant at a word's end ("ball" matches "basketball",
    the referent the step actually names)."""
    return re.search(
        rf"(?:\b|(?<=[a-z])){re.escape(word)}s?\b", haystack
    ) is not None


def _local_effect_fit(step: dict) -> Optional[dict]:
    """A guarded local effect fit for a step whose effect
    could not be identified, or None. The effect is a
    standard consequence of the step's action on a referent
    the step itself names; blocked words veto (a solid
    poured gains no liquid-level effect). Offered as a fit
    -- permission-gated, labelled fitted -- never as a
    recovered effect."""
    text = " ".join(
        str(step.get(field) or "")
        for field in ("title", "narration", "detail", "description")
    )
    refs = step.get("apparatus_refs") or step.get("apparatus") or ()
    if isinstance(refs, str):
        refs = (refs,)
    haystack = f" {text.lower()} {' '.join(str(r) for r in refs).lower()} "
    for triggers, referents, blocked, template in _LOCAL_EFFECT_RULES:
        if not any(_word_in_text(t, haystack) for t in triggers):
            continue
        if any(_word_in_text(b, haystack) for b in blocked):
            continue
        referent = next(
            (r for r in referents if _word_in_text(r, haystack)),
            None,
        )
        if referent is None:
            continue
        effect = template.format(ref=referent)
        title = str(step.get("title") or "")
        return {
            "id": f"fit-local-effect-{_slug(title)}",
            "kind": "effect",
            "target": f"effect for step {step.get('order')} ({title})",
            "item": {
                "effect": effect,
                "step_index": int(step.get("order") or 1) - 1,
                "step_title": title,
            },
            "rationale": (
                "No observable change was recovered for this "
                "step. This is the standard consequence of "
                f"the step's action on the {referent} it "
                "names, offered as a fitted suggestion for "
                "the teacher to approve or decline -- it was "
                "not recovered from the video."
            ),
            "confidence": 0.4,
        }
    return None


def _local_hazard_fits(task_text: str) -> list:
    """Hazard fits for hazards whose referent the task
    names but which no evidence recorded. At most three,
    in rule order."""
    haystack = f" {str(task_text or '').lower()} "
    fits: list = []
    for referents, hazard in _LOCAL_HAZARD_RULES:
        referent = next(
            (r for r in referents if _word_in_text(r, haystack)),
            None,
        )
        if referent is None:
            continue
        fits.append({
            "id": f"fit-local-hazard-{_slug(hazard)}",
            "kind": "hazard",
            "target": f"hazard: {hazard}",
            "item": {"hazard": hazard},
            "rationale": (
                f"The task names {referent}, but no hazard "
                "was recovered from the video. Suggested as "
                "a fitted hazard for the teacher to approve "
                "or decline -- not recovered from the video."
            ),
            "confidence": 0.5,
        })
        if len(fits) >= 3:
            break
    return fits


def _local_reading_fits(
    data: dict, recovered: list, transcript: str
) -> list:
    """Reading fits for analysis-carried readings the
    builder dropped whose value the narration states: the
    spoken sentence is the fit's basis (its span), and the
    value enters only as a teacher-approved fitted reading
    -- the narration states the number, but the builder
    could not recover it as a structured reading, so it is
    offered, never silently kept or silently lost."""
    if not transcript:
        return []
    carried = _carried_numeric_readings(data)
    if not carried:
        return []
    recovered_markers = {
        (
            _canonical_quantity(str(r.get("name") or ""))[0],
            float(r["value"]),
            _norm_unit(str(r.get("unit") or "")),
        )
        for r in recovered
        if isinstance(r, dict) and _is_number(r.get("value"))
    }
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+", " ".join(transcript.split()))
        if s.strip()
    ]
    fits: list = []
    for name, value, unit in carried:
        marker = (
            _canonical_quantity(name)[0],
            float(value),
            _norm_unit(unit),
        )
        if marker in recovered_markers:
            continue
        span = ""
        for sentence in sentences:
            if any(
                abs(stated - float(value)) <= 1e-9
                for stated in _stated_numbers(sentence)
            ):
                span = sentence
                break
        if not span:
            continue
        clean_unit = _clean(unit, 40)
        if not clean_unit and not _name_has_count_context(name):
            continue
        fits.append({
            "id": f"fit-local-reading-{_slug(name)}",
            "kind": "reading",
            "target": name,
            "item": {
                "label": name,
                "value": float(value),
                "unit": clean_unit or "count",
            },
            "rationale": (
                "The analysis carried this value and the "
                f"narration states it (\"{span}\"), but it "
                "could not be recovered as a structured "
                "reading. Offered as a fitted reading for "
                "the teacher to approve against the video "
                "-- not a measurement."
            ),
            "confidence": 0.5,
        })
        if len(fits) >= 4:
            break
    return fits


def _local_test_fits(completeness: dict) -> list:
    """Test fits for tests the evidence signals but neither
    the steps nor the evidence itself account for."""
    fits: list = []
    for label in (completeness or {}).get("missing") or []:
        label_text = _clean(label, 120)
        if not label_text:
            continue
        fits.append({
            "id": f"fit-local-test-{_slug(label_text)}",
            "kind": "test",
            "target": label_text,
            "item": {
                "title": label_text.capitalize(),
                "detail": (
                    f"Carry out the {label_text} the "
                    "narration signals. Teacher to confirm "
                    "the procedure and the expected outcome "
                    "against the video."
                ),
                "action": "read",
                "effect": "",
            },
            "rationale": (
                "The evidence signals this test but its "
                "procedure and outcome were not recovered. "
                "Offered as a fitted test for the teacher "
                "to approve and complete -- not recovered "
                "from the video."
            ),
            "confidence": 0.4,
        })
        if len(fits) >= 4:
            break
    return fits


def _demonstration_mode_fit(design_record: dict) -> Optional[dict]:
    """The fitted demonstration-mode fit for a projectile
    task the 250 mm/s platform speed limit makes impossible
    at true speed: a step fit offering the scaled, enclosed
    demonstration. The limit is never raised; the
    demonstration enters only with teacher approval,
    labelled fitted."""
    if "launch_projectile" not in (
        design_record.get("required_motions") or []
    ):
        return None
    return {
        "id": "fit-local-demonstration-mode",
        "kind": "step",
        "target": "demonstration mode for the projectile launch",
        "item": {
            "title": "Demonstration mode — scaled launch",
            "detail": (
                "Launch the projectile inside the enclosure "
                "at or below the 250 mm/s platform speed "
                "limit to show the trajectory shape at "
                "reduced, scaled speed. The speed limit "
                "prevents true-speed execution and is not "
                "raised."
            ),
            "action": "release",
            "effect": (
                "The projectile follows a reduced-speed "
                "trajectory inside the enclosure"
            ),
        },
        "rationale": (
            "The platform speed limit is 250 mm/s, so the "
            "launch cannot be reproduced at true speed. "
            "This fitted demonstration mode shows the "
            "trajectory shape at scaled speed, for the "
            "teacher to approve or decline -- it is not "
            "true-speed execution and was not recovered "
            "from the video."
        ),
        "confidence": 0.6,
    }


def _fit_signature(fit: dict) -> tuple:
    """A dedupe signature for a raw fit proposal: its kind
    plus the item it would fit, so a local fit never
    duplicates a fit the review already offered (approved,
    pending or declined -- a declined gap stays declined)."""
    item = fit.get("item") if isinstance(fit.get("item"), dict) else {}
    kind = _norm_key(str(fit.get("kind") or ""))
    if kind == "effect":
        detail = _norm_key(
            str(item.get("step_title") or fit.get("target") or "")
        )
    elif kind == "hazard":
        detail = _norm_key(str(item.get("hazard") or ""))
    elif kind == "reading":
        detail = _norm_key(
            str(item.get("label") or item.get("name") or "")
        )
    elif kind in ("step", "test"):
        detail = _norm_key(
            str(item.get("title") or fit.get("target") or "")
        )
    else:
        detail = _norm_key(str(item.get("name") or ""))
    return (kind, detail)


def _local_fit_proposals(
    *,
    steps: list,
    recovered: list,
    recovered_hazards: list,
    data: dict,
    transcript: str,
    task_text: str,
    design_record: dict,
    completeness: dict,
    incoming_fits,
) -> list:
    """Locally generated fit proposals for the gaps this
    build actually has, deduped against the fits already
    offered. Generated whether or not the review answered:
    a review that offered a fit for a gap wins that gap,
    and the local generator fills only the gaps left."""
    incoming_signatures = {
        _fit_signature(fit)
        for fit in (incoming_fits or ())
        if isinstance(fit, dict)
    }
    incoming_targets = {
        _norm_key(str(fit.get("target") or ""))
        for fit in (incoming_fits or ())
        if isinstance(fit, dict)
    }
    local: list = []

    def offer(fit) -> None:
        if not isinstance(fit, dict):
            return
        if _fit_signature(fit) in incoming_signatures:
            return
        if _norm_key(str(fit.get("target") or "")) in incoming_targets:
            return
        if any(
            _fit_signature(existing) == _fit_signature(fit)
            for existing in local
        ):
            return
        local.append(fit)

    for step in steps:
        pair = step.get("cause_effect") or {}
        if pair.get("source") == "absent" and not step.get("fitted"):
            offer(_local_effect_fit(step))
    if not recovered_hazards:
        for fit in _local_hazard_fits(task_text):
            offer(fit)
    for fit in _local_reading_fits(data, recovered, transcript):
        offer(fit)
    for fit in _local_test_fits(completeness):
        offer(fit)
    offer(_demonstration_mode_fit(design_record))
    return local


# ------------------------------------------------------------------ build


def _outcome_reading_text(reading: dict) -> str:
    """One recovered reading as plain text for the outcome
    spec: "name = value unit", or "name = lo–hi unit" for a
    range reading (a transcript range has no single value)."""
    name = str(reading.get("name") or "")
    value = reading.get("value")
    if _is_number(value):
        shown = f"{float(value):g}"
    else:
        range_values = reading.get("range")
        if (
            isinstance(range_values, (list, tuple))
            and len(range_values) == 2
            and _is_number(range_values[0])
            and _is_number(range_values[1])
        ):
            shown = (
                f"{float(range_values[0]):g}–"
                f"{float(range_values[1]):g}"
            )
        else:
            shown = ""
    text = f"{name} = {shown}" if shown else name
    unit = str(reading.get("unit") or "")
    if unit:
        text += f" {unit}"
    return text


def _refusal_result(
    reasons,
    *,
    data=None,
    transcript_text: str = "",
    source_name: str = "",
    confidence=None,
    warnings=(),
    answer_context=None,
) -> GeneratedPracticalResult:
    """A builder refusal as a structured cannot-identify
    ANSWER: the specific missing items (frames unreadable,
    no steps recovered, transcript degenerate, stations
    exhausted) ride on the result, so no exit path returns a
    bare failure with no answer."""
    from .video_answer import identified_summary, specific_missing

    data = data if isinstance(data, dict) else {}
    context = answer_context if isinstance(answer_context, dict) else {}
    readability = data.get("readability")
    readability_reasons = []
    if isinstance(readability, dict):
        readability_reasons = _string_list(readability.get("reasons"))
    worker_status = str(
        context.get("worker_status") or data.get("status") or ""
    )
    if (
        isinstance(readability, dict)
        and readability.get("readable") is False
        and not worker_status
    ):
        worker_status = "unreadable"
    cannot = specific_missing(
        worker_status=worker_status,
        attempts=int(context.get("attempts") or 0)
        if _is_number(context.get("attempts"))
        else 0,
        transcript_text=transcript_text or "",
        analysis=data,
        builder_reasons=tuple(reasons),
        readability_reasons=readability_reasons,
        stations_exhausted=tuple(context.get("stations_exhausted") or ()),
    )
    return GeneratedPracticalResult(
        status="refused",
        reasons=tuple(reasons),
        warnings=tuple(warnings),
        source_name=source_name,
        confidence=confidence or {},
        cannot_identify=tuple(cannot),
        identified=identified_summary(data, transcript_text or ""),
    )


def build_generated_practical(
    analysis: Any,
    *,
    transcript_text: str = "",
    design: Any = None,
    source_name: str = "",
    withheld_library_keys: Any = (),
    period_s: Any = None,
    motion: Any = None,
    correction: Any = None,
    fit_proposals: Any = (),
    approved_fit_ids: Any = (),
    answer_context: Any = None,
) -> GeneratedPracticalResult:
    """Build template data for an unknown practical from its video
    analysis, or refuse plainly.

    ``analysis`` is a ``VideoAnalysis``, its dict, or a richer
    forward-compatible dict/object (see the module docstring).
    ``design`` is a ``PlatformDesign``, its dict, or None.
    ``transcript_text`` is used as a procedure fallback when
    the analysis carries no steps, sequence, or actions, and
    as the local recovery source for readings and hazards the
    video states in plain words: they are recovered
    deterministically by
    :mod:`mimforge.transcript_recovery` (every item carrying
    its source span) and merged with any recovered items the
    analysis already carries -- a station that refused
    unitless counts therefore cannot lose the counts the
    narration states. Nothing is invented: a bare number
    with no unit and no counted noun recovers nothing.
    ``withheld_library_keys`` records library keys deliberately
    withheld from matching (so this practical was treated as
    unknown); they are carried in the metadata and the generated id
    is guaranteed distinct from them.
    ``period_s`` is a period genuinely recovered from the video's
    tracked motion (a number, or a ``{"mean_period_s": ...}``
    record): it is carried as a labelled teacher-confirm reading
    (source ``tracked_motion``), never as a worked result -- the
    verification outcome stays "NOT VERIFIED — TEACHER TO
    CONFIRM". ``motion`` is the import's motion signature
    ("periodic" / "static" / "none") when one was measured; it is
    recorded in the metadata as context, never as a measurement.
    ``correction`` is the review pass's record (a dict in the
    shape :func:`mimforge.muse_correction.correction_alignment_entry`
    returns, or a correction result's ``to_dict`` shape): how many
    of the review's corrections were applied and how many were
    dropped as unsupported. It is merged into the alignment
    record as its honest "N of M" line -- the wording never
    names the model or the service -- and changes nothing else
    about the build.

    The result's ``template_data`` (on ``"ok"``) passes
    ``templates.template_from_data`` and carries a
    ``generated_practical`` metadata block stating what was and was
    not recovered.
    """
    source = _clean(source_name, 200)
    withheld = [
        _clean(key, 120)
        for key in (withheld_library_keys or ())
        if _clean(key, 120)
    ]
    data = _as_dict(analysis, _ANALYSIS_FIELDS)

    if not data:
        return _refusal_result(
            (
                "No video analysis was supplied, so we cannot tell "
                "what practical this video shows. Nothing has been "
                "built from it.",
            ),
            data={},
            transcript_text=transcript_text or "",
            source_name=source,
            answer_context=answer_context,
        )

    confidence = _normalise_confidence(data.get("confidence"))
    refusal_reasons = _refusal_evidence(data)
    if refusal_reasons:
        return _refusal_result(
            tuple(refusal_reasons),
            data=data,
            transcript_text=transcript_text or "",
            source_name=source,
            confidence=confidence,
            answer_context=answer_context,
        )

    warnings: list = []
    apparatus, materials = _normalise_apparatus(data, warnings)
    actions = _normalise_actions(data)
    sequence = _clean(data.get("sequence") or "", 4000)
    transcript = _clean(transcript_text or "", 8000)

    # Local transcript recovery, merged into the analysis:
    # readings and hazards the narration states in plain
    # words (a quadrat count, a stated temperature) are
    # recovered here with their source spans, whether or not
    # the caller attached them -- the video path hands this
    # builder the station's analysis, which may carry no
    # readings at all (the station refused unitless counts),
    # and the numbers the video itself stated must not be
    # lost for that. Items the analysis already carries are
    # kept once; the recovery invents nothing.
    # Cause -> effect pairs the narration states in plain
    # words ("when you release the bob, it swings"): recovered
    # deterministically with their verbatim spans and merged
    # into the steps' cause-effect pairs later -- a stated
    # outcome is recovered evidence, never ignored because a
    # frame-only effect exists, and never overwriting a
    # review-corrected effect.
    transcript_effects: list = []
    if transcript:
        from .transcript_recovery import (
            recover_transcript_cause_effects,
            recover_transcript_values,
        )

        transcript_effects = recover_transcript_cause_effects(
            transcript
        )
        recovered_local = recover_transcript_values(transcript)
        existing_readings = [
            dict(item)
            for item in (data.get("recovered_readings") or [])
            if isinstance(item, dict)
        ]

        def _recovered_marker(item: dict) -> tuple:
            range_values = item.get("range")
            return (
                str(item.get("kind") or ""),
                _norm_key(
                    str(item.get("label") or item.get("name") or "")
                ),
                item.get("value"),
                _norm_unit(item.get("unit")),
                tuple(range_values)
                if isinstance(range_values, (list, tuple))
                else None,
            )

        seen_markers = {
            _recovered_marker(item) for item in existing_readings
        }
        for item in recovered_local["readings"]:
            if _recovered_marker(item) not in seen_markers:
                existing_readings.append(dict(item))
        if existing_readings:
            data["recovered_readings"] = existing_readings
        existing_hazards = [
            dict(item)
            for item in (data.get("recovered_hazards") or [])
            if isinstance(item, dict)
        ]
        seen_hazards = {
            _norm_key(str(item.get("hazard") or ""))
            for item in existing_hazards
        }
        for item in recovered_local["hazards"]:
            if _norm_key(str(item.get("hazard") or "")) not in seen_hazards:
                existing_hazards.append(dict(item))
        if existing_hazards:
            data["recovered_hazards"] = existing_hazards

    # Hazards the analysis carries with evidence (the
    # Worker's visible hazards, or the transcript recovery's
    # named hazards): they replace the "not established"
    # wording everywhere it would otherwise appear.
    recovered_hazards = _recovered_hazards(data)

    # Procedure: explicit steps first, then the sequence wording,
    # then timed actions, then the transcript as a last resort.
    # A source that yields fewer than two steps is too thin to be
    # the procedure when a richer source exists. Steps stay in
    # the analysis's own order -- never re-sorted by the builder.
    presentation_notes: list = []
    steps = _explicit_steps(data, apparatus, warnings, presentation_notes)
    procedure_source = "explicit_procedure_steps" if steps else ""
    if len(steps) < 2:
        sentences = _split_sequence(sequence)
        if len(sentences) >= 2:
            steps = _sequence_steps(
                sentences, apparatus, actions,
                presentation_notes, warnings,
            )
            procedure_source = "sequence_wording"
    if len(steps) < 2 and len(actions) >= 2:
        steps = _action_steps(actions, apparatus)
        procedure_source = "timed_actions"
    transcript_unusable = False
    if len(steps) < 2 and transcript:
        degenerate, degenerate_reason = _transcript_is_degenerate(
            transcript
        )
        if degenerate:
            # A degenerate transcript (music-only ellipses, a
            # looped Whisper fragment, ...) can never become a
            # procedure: refuse honestly instead of shipping
            # nonsense steps built from it.
            transcript_unusable = True
            warnings.append(
                "The video transcript carries no usable procedure "
                f"wording ({degenerate_reason}), so no steps were "
                "built from it."
            )
        else:
            sentences = _split_sequence(transcript)
            action_led = [
                sentence for sentence in sentences
                if _sentence_is_action_led(sentence)
            ]
            dropped_narration = len(sentences) - len(action_led)
            if dropped_narration:
                warnings.append(
                    f"{dropped_narration} transcript sentence(s) "
                    "carried no procedure action (intro narration) "
                    "and were not built into steps."
                )
            if len(action_led) >= 2:
                steps = _sequence_steps(
                    action_led, apparatus, actions,
                    presentation_notes, warnings,
                )
                procedure_source = "transcript"
            else:
                transcript_unusable = True
    if steps and steps[0]["safety_notes"] == []:
        if recovered_hazards:
            steps[0]["safety_notes"] = [
                "Hazards recovered from the video analysis: "
                + "; ".join(
                    h["hazard"] for h in recovered_hazards
                )
                + ". Teacher to confirm them before use."
            ]
        else:
            steps[0]["safety_notes"] = [
                "Teacher to confirm the hazards of this practical "
                "before use — hazards were not established from the "
                "video."
            ]

    # The apparatus gate is gone: a readable, complete analysis
    # is never refused for having no named apparatus -- hand-only
    # crafts (basket weaving, embroidery) can never name any.
    # The procedure gate stays: fewer than two steps is too
    # thin a procedure to build from, whatever the apparatus.
    # When the steps are complete but no apparatus was named,
    # the apparatus is the tools the steps themselves name, or
    # an explicit hands entry, labelled unconfirmed.
    if len(steps) < 2:
        if transcript_unusable:
            return _refusal_result(
                (
                    "Not enough usable transcript/steps to build "
                    "from: the video's transcript carries no usable "
                    "procedure wording, so no practical was built "
                    "from it.",
                ),
                data=data,
                transcript_text=transcript,
                source_name=source,
                confidence=confidence,
                warnings=tuple(warnings),
                answer_context=answer_context,
            )
        return _refusal_result(
            (
                "Too little of the procedure could be seen in this "
                "video to build a practical from it.",
            ),
            data=data,
            transcript_text=transcript,
            source_name=source,
            confidence=confidence,
            warnings=tuple(warnings),
            answer_context=answer_context,
        )
    if not apparatus:
        tools = _tools_named_in_steps(steps)
        for tool in tools:
            apparatus.append({
                "name": tool,
                "quantity": 1,
                "specification": (
                    "Named in the procedure wording — teacher to "
                    "confirm."
                ),
                "consumable": False,
            })
        if not tools:
            apparatus.append({
                "name": "hands / hand tools — teacher to confirm",
                "quantity": 1,
                "specification": (
                    "No apparatus was named in the video analysis; "
                    "this practical is done by hand — teacher to "
                    "confirm."
                ),
                "consumable": False,
            })
        warnings.append(
            "No apparatus was named in the video analysis, so "
            "the practical was built with the tools/hands the "
            "procedure names — teacher to confirm."
        )

    reported = [v for v in confidence.values() if v > 0]
    if reported and max(reported) < _LOW_CONFIDENCE_WARNING:
        warnings.append(
            "The video analysis confidence is low; a teacher must "
            "confirm the apparatus and steps against the video."
        )

    title, title_source = _derive_title(data, apparatus, sequence, steps)
    subject = _clean(data.get("subject") or "", 80)
    subject_source = (
        "explicit_from_video_analysis" if subject else "not_recovered"
    )
    if not subject:
        subject = "Teacher to confirm"

    (
        end_effector,
        end_effector_source,
        modules,
        dimensions,
        script_steps,
        design_parameters,
        design_configuration_inputs,
    ) = _normalise_design(design, warnings)
    design_supplied = design is not None and _as_dict(
        design, _DESIGN_FIELDS
    ) is not None

    # The task-shaped design configuration: the catalogue
    # configuration for THIS task (a projectile task gets
    # the enclosure, overhead work the overhead frame, floor
    # work the floor station or mobile base -- never a bench
    # gantry forced onto a task it cannot reach), the
    # motions the task requires with whether the
    # configuration supports each, the physical limitations
    # (the 250 mm/s speed limit where it prevents true-speed
    # execution), and the fitted alternatives offered for
    # teacher approval. A design-station configuration is
    # used only when it is in the catalogue and supports the
    # task at least as well as the deterministic selection.
    task_text = " ".join(
        part
        for part in (
            title,
            subject,
            sequence,
            transcript,
            " ".join(
                f"{step.get('title') or ''} "
                f"{step.get('narration') or ''}"
                for step in steps
            ),
            " ".join(a["name"] for a in apparatus),
            " ".join(m["name"] for m in materials),
        )
        if part
    )
    design_record = design_configuration_record(
        task_text,
        design_configuration=design_configuration_inputs.get(
            "configuration"
        ),
        design_required_motions=design_configuration_inputs.get(
            "required_motions"
        ),
    )

    spec, recovered, columns, row_source = _observation(data)
    variation_axes = _variation_axes(
        data, {"parameters": design_parameters} if design_supplied else None
    )

    # The recovered period, when one was genuinely recovered from
    # the video's tracked motion: a labelled teacher-confirm
    # reading (source "tracked_motion"), never a worked result.
    # The period is a reading the video supplied, so it joins
    # the recovered readings and the outcome; it is never a
    # table row (no readings table was recovered for it) and
    # never a derived constant.
    period_value: Optional[float] = None
    if isinstance(period_s, dict):
        candidate = period_s.get("mean_period_s")
        if _is_number(candidate):
            period_value = float(candidate)
    elif _is_number(period_s):
        period_value = float(period_s)
    if period_value is not None and period_value > 0:
        if not any(
            _norm_key(str(r.get("name") or "")) == "period of oscillation"
            for r in recovered
            if isinstance(r, dict)
        ):
            recovered.append({
                "name": "period of oscillation",
                "value": period_value,
                "unit": "s",
                "source": "tracked_motion",
                "kind": "tracked_motion — teacher to confirm",
                "note": (
                    "Tracked from the video motion — a teacher "
                    "confirms it; it is a reading, not a worked "
                    "result."
                ),
            })
    motion_label = _clean(motion, 40) if motion is not None else ""
    if motion_label not in ("periodic", "static", "none", ""):
        motion_label = ""

    # Readings that are not measurements are flagged, never
    # silently carried as plain readings (see
    # _flag_recovered_readings): diagram/illustration values,
    # results stated in the video, and readings with no unit.
    reading_flags = _flag_recovered_readings(recovered, data, warnings)
    if reading_flags["diagram_illustration"]:
        spec["precision_notes"] += (
            " The readings come from a diagram, slide or worked "
            "example shown in the video, not from measurements of "
            "the practical."
        )
    if reading_flags["seen_conclusions"]:
        spec["precision_notes"] += (
            " "
            + ", ".join(reading_flags["seen_conclusions"])
            + " is a result stated in the video, not a measurement "
            "taken in it."
        )
    if reading_flags.get("count_readings"):
        spec["precision_notes"] += (
            " "
            + ", ".join(reading_flags["count_readings"])
            + " are counts recovered from the video, labelled "
            "as counts (counts have no physical unit); a "
            "teacher confirms them against the video."
        )
    if reading_flags["unitless_readings"]:
        spec["precision_notes"] += (
            " "
            + ", ".join(reading_flags["unitless_readings"])
            + " was recovered without a unit; a teacher must "
            "confirm the unit before use."
        )
    if reading_flags["dropped_bare_display_readings"]:
        spec["precision_notes"] += (
            " "
            + ", ".join(
                reading_flags["dropped_bare_display_readings"]
            )
            + " were dropped: bare unitless display numbers "
            "naming no quantity, not presented as readings."
        )

    # Suggested fits and the distinct-tests completeness check
    # (Prince, 2026-12-12: what cannot be identified is fitted
    # only with the teacher's permission, and no signalled
    # test is ever silently missing). Fits are validated
    # against the draft with the same guards as corrections;
    # only teacher-approved fits are applied, each labelled
    # fitted -- never recovered. Completeness then counts the
    # tests the evidence signals against the tests the steps
    # (recovered plus approved fitted) account for, recovering
    # a dropped test from the evidence when the evidence
    # states it.
    from .video_answer import completeness_check, validate_fit_proposals

    correction_dict = correction if isinstance(correction, dict) else {}
    dropped_changes = correction_dict.get("dropped_changes")
    if not isinstance(dropped_changes, list):
        dropped_changes = (
            correction_dict.get("dropped")
            if isinstance(correction_dict.get("dropped"), list)
            else []
        )

    # Local fit proposals for the gaps this build actually
    # has, generated whether or not the review answered (a
    # review fit for a gap wins that gap; the local
    # generator fills only the gaps left): a preliminary
    # cause-effect attach finds the steps with no recovered
    # effect, and a preliminary completeness pass finds the
    # signalled tests nothing accounts for. The final
    # attach and completeness pass below recompute both
    # after approved fits are applied.
    steps = _attach_cause_effect(
        steps, recovered, transcript_effects
    )
    preliminary_completeness = completeness_check(
        steps=steps,
        transcript_text=transcript,
        sequence=sequence,
        corrected_blueprint=correction_dict.get("corrected_blueprint"),
        dropped_changes=dropped_changes,
        apparatus_names=[a["name"] for a in apparatus],
    )
    local_fits = _local_fit_proposals(
        steps=steps,
        recovered=recovered,
        recovered_hazards=recovered_hazards,
        data=data,
        transcript=transcript,
        task_text=task_text,
        design_record=design_record,
        completeness=preliminary_completeness,
        incoming_fits=fit_proposals,
    )
    raw_fits = [
        fit for fit in (fit_proposals or ()) if isinstance(fit, dict)
    ] + local_fits

    validated_fits, dropped_fits = validate_fit_proposals(
        raw_fits, draft=data
    )
    if dropped_fits:
        warnings.append(
            f"{len(dropped_fits)} suggested fit(s) were dropped "
            "as unsupported and were not offered: "
            + "; ".join(
                f"{entry['detail'] or entry['kind']} "
                f"({entry['reason']})"
                for entry in dropped_fits
            )
        )
    approved_ids = {
        str(fit_id) for fit_id in (approved_fit_ids or ())
    }
    input_status = {}
    for raw_fit in raw_fits:
        if isinstance(raw_fit, dict) and raw_fit.get("id"):
            input_status[str(raw_fit["id"])] = str(
                raw_fit.get("status") or ""
            ).lower()
    for fit in validated_fits:
        if fit["id"] in approved_ids or input_status.get(fit["id"]) == "approved":
            fit["status"] = "approved"
        elif input_status.get(fit["id"]) == "declined":
            fit["status"] = "declined"
        else:
            fit["status"] = "pending"
    fitted_items: list = []
    fitted_readings: list = []
    fitted_hazards: list = []
    effect_fits: list = []
    fitted_apparatus_names: set = set()
    fitted_material_names: set = set()
    for fit in validated_fits:
        if fit["status"] != "approved":
            continue
        item = fit["item"]
        fitted_items.append(dict(fit))
        if fit["kind"] == "apparatus":
            apparatus.append({
                "name": item["name"],
                "quantity": item.get("quantity") or 1,
                "specification": (
                    "FITTED — TEACHER APPROVED — not recovered "
                    "from the video. Suggested fit rationale: "
                    f"{fit['rationale']}"
                ),
                "consumable": False,
                "fitted": True,
            })
            fitted_apparatus_names.add(_norm_key(item["name"]))
        elif fit["kind"] == "material":
            materials.append({
                "name": item["name"],
                "notes": (
                    "FITTED — TEACHER APPROVED — not recovered "
                    "from the video. Suggested fit rationale: "
                    f"{fit['rationale']}"
                ),
            })
            fitted_material_names.add(_norm_key(item["name"]))
        elif fit["kind"] == "reading":
            fitted_readings.append({
                "name": item["label"],
                "value": item["value"],
                "unit": item["unit"],
                "source": "fitted — teacher approved",
                "kind": "fitted — not a measurement",
                "note": (
                    "Fitted value approved by the teacher; it "
                    "was not recovered from the video and is "
                    "not a measurement. Suggested fit "
                    f"rationale: {fit['rationale']}"
                ),
            })
        elif fit["kind"] == "hazard":
            fitted_hazards.append({
                "hazard": item["hazard"],
                "evidence": "fitted — teacher approved",
                "source": "fitted",
            })
        elif fit["kind"] == "effect":
            effect_fits.append(fit)
        elif fit["kind"] in ("step", "test"):
            fitted_step = _make_step(
                len(steps) + 1,
                item["title"],
                item["detail"],
                _valid_primitives(item.get("action"))
                or _primitives_for_text(
                    f"{item['title']} {item['detail']}"
                ),
                _refs_mentioned(
                    f"{item['title']} {item['detail']}", apparatus
                ),
                expected=(
                    "FITTED — TEACHER APPROVED: "
                    f"{item['effect']} (not recovered from the video)"
                    if item.get("effect")
                    else (
                        "FITTED — TEACHER APPROVED step; teacher "
                        "to confirm what should be observed."
                    )
                ),
            )
            fitted_step["fitted"] = True
            fitted_step["fitted_fit_id"] = fit["id"]
            fitted_step["fitted_effect"] = item.get("effect") or ""
            steps.append(fitted_step)
    if fitted_readings:
        spec["fitted_readings"] = fitted_readings
        spec["precision_notes"] += (
            " Fitted readings approved by the teacher are "
            "listed separately as fitted values; they were "
            "not recovered from the video and are not "
            "measurements."
        )

    completeness = completeness_check(
        steps=steps,
        transcript_text=transcript,
        sequence=sequence,
        corrected_blueprint=correction_dict.get("corrected_blueprint"),
        dropped_changes=dropped_changes,
        apparatus_names=[a["name"] for a in apparatus],
    )
    for recovered_step in completeness["recovered_steps"]:
        new_step = _make_step(
            len(steps) + 1,
            recovered_step["title"],
            recovered_step["detail"],
            _valid_primitives(recovered_step.get("action"))
            or _primitives_for_text(
                f"{recovered_step['title']} {recovered_step['detail']}"
            ),
            _refs_mentioned(
                f"{recovered_step['title']} {recovered_step['detail']}",
                apparatus,
            ),
            video_effect=recovered_step.get("effect") or "",
        )
        new_step["recovered_from_completeness"] = True
        new_step["evidence_span"] = recovered_step.get("evidence_span") or ""
        steps.append(new_step)
        warnings.append(
            "A test the evidence signals was missing from the "
            "analysis steps and was recovered from the "
            f"evidence: {recovered_step['title']} "
            f"(evidence: {recovered_step.get('evidence_span') or ''})"
        )

    # Every step carries its cause -> effect pair, in the
    # steps' own order (the video's sequence): the cause is
    # the step's own action wording, the effect is the visible
    # change the evidence states (wording, narration, video
    # analysis, or a recovered reading), a teacher-confirm
    # inference, or absent -- never invented.
    steps = _attach_cause_effect(
        steps, recovered, transcript_effects
    )
    # Approved fitted effects and fitted steps: their effects
    # are fitted, never recovered, whatever the wording states.
    for step in steps:
        if step.get("fitted"):
            pair = dict(step.get("cause_effect") or {})
            fitted_effect = str(step.get("fitted_effect") or "").strip()
            if fitted_effect:
                pair = {
                    "cause": pair.get("cause", ""),
                    "effect": fitted_effect,
                    "source": "fitted",
                    "evidence": "fitted — teacher approved",
                }
            elif pair.get("source") == "recovered":
                pair["source"] = "fitted"
                pair["evidence"] = "fitted — teacher approved"
            step["cause_effect"] = pair
    for fit in effect_fits:
        item = fit["item"]
        target_step = None
        step_title = _norm_key(item.get("step_title") or "")
        if step_title:
            for step in steps:
                if _norm_key(step.get("title")) == step_title:
                    target_step = step
                    break
        if target_step is None and _is_number(item.get("step_index")):
            index = int(item["step_index"])
            if 0 <= index < len(steps):
                target_step = steps[index]
        if target_step is None:
            warnings.append(
                "An approved fitted effect could not be placed "
                f"on a step and was not applied: {fit['target']}"
            )
            continue
        pair = dict(target_step.get("cause_effect") or {})
        target_step["cause_effect"] = {
            "cause": pair.get("cause", ""),
            "effect": item["effect"],
            "source": "fitted",
            "evidence": "fitted — teacher approved",
        }
        target_step["expected_observation"] = (
            "FITTED — TEACHER APPROVED: "
            f"{item['effect']} (not recovered from the video)"
        )
        target_step["fitted_effect"] = item["effect"]
    cause_effects = [dict(s["cause_effect"]) for s in steps]
    ce_coverage = cause_effect_summary(cause_effects)
    alignment = _alignment_record(
        data, procedure_source, steps, apparatus, recovered,
        sequence, transcript, materials,
    )
    if isinstance(correction, dict) and correction.get("overall"):
        # The review pass's honest "N of M" line, merged into
        # the alignment record -- applied and dropped counts,
        # never a bare percentage, never naming the model.
        alignment = dict(alignment)
        alignment["correction"] = {
            key: correction[key]
            for key in ("applied", "dropped", "of", "overall")
            if key in correction
        }
        alignment["overall"] = (
            alignment["overall"] + " " + str(correction["overall"])
        )

    # Deterministic generated id: slug of the title plus a short
    # hash of the evidence, so two different videos never share an
    # id and the same video always rebuilds the same one.
    evidence = json.dumps(
        {
            "title": title,
            "apparatus": [a["name"] for a in apparatus],
            "steps": [s["narration"] for s in steps],
            "source_name": source,
        },
        sort_keys=True,
    )
    digest = hashlib.sha256(evidence.encode("utf-8")).hexdigest()[:8]
    slug = _slug(title)
    for redundant in ("generated-practical-", "generated-"):
        if slug.startswith(redundant):
            slug = slug[len(redundant):] or "practical"
            break
    practical_id = f"{GENERATED_PREFIX}{slug}-{digest}"
    if practical_id in withheld:
        practical_id = f"{practical_id}-video"

    # Generic schematic scene props: one box per apparatus item
    # on the bench, in a grid, sized by apparatus class (a rule
    # long and thin, a burette tall and thin). Layout
    # placeholders only -- no measured geometry, no colour claim,
    # no library parts. The grid pitch fits the longest
    # schematic prop (a 300 mm rule) so neighbours do not overlap.
    scene_props = []
    for index, entry in enumerate(apparatus[:_MAX_SCENE_PROPS]):
        column = index % 4
        row = index // 4
        scene_props.append({
            "name": entry["name"],
            "shape": "box",
            "size_mm": _schematic_size_mm(entry["name"]),
            "colour": "#8a929a",
            "at": "bench",
            "offset_mm": [
                (column - 1.5) * 320,
                (row - 1) * 200,
                30,
            ],
            "schematic": True,
        })

    effector_note = {
        "design": (
            f"End effector '{end_effector}' comes from the supplied "
            "platform design."
        ),
        "platform_default_not_recovered": (
            f"End effector '{end_effector}' is the platform "
            "default; no end effector was recovered from the video "
            "and a teacher must confirm it suits this practical."
        ),
        "invalid_design_effector_dropped_platform_default": (
            f"End effector '{end_effector}' is the platform "
            "default; the design's named effector was not in the "
            "platform catalogue and was dropped."
        ),
    }[end_effector_source]

    configuration_name = design_record["configuration_name"]
    machine_hint = {
        "platform_id": _PLATFORM_ID,
        "description": (
            f"{configuration_name} configuration for a "
            "generated practical built from this video. "
            f"{design_record['configuration_description']} "
            "It works through the generated steps; a teacher "
            "must confirm reach, grip, and safety for this "
            "apparatus before the machine runs. "
            f"{effector_note}"
        ),
        "design_configuration": design_record["configuration"],
        "design_configuration_name": configuration_name,
        "design_selection_source": design_record["selection_source"],
        "required_motions": list(design_record["required_motions"]),
        "capability_manifest": [
            dict(entry)
            for entry in design_record["capability_manifest"]
        ],
        "physical_limitations": list(
            design_record["physical_limitations"]
        ),
        "fitted_alternatives": list(
            design_record["fitted_alternatives"]
        ),
        "end_effector": end_effector,
        "end_effector_source": end_effector_source,
        "control_panel": [
            "run step",
            "next step",
            "readings table",
            "teacher confirm",
            "stop",
        ],
        "bom_tiers": [
            {
                "tier": "prototype",
                "description": (
                    f"Plywood/MDF {configuration_name.lower()} "
                    "frame carrying the listed apparatus, "
                    "phone/webcam overhead, Arduino-class "
                    "controller or direct PC control. "
                    "Apparatus as listed; teacher to confirm."
                ),
            },
            {
                "tier": "professional",
                "description": (
                    "2020/2040 aluminium extrusion "
                    f"{configuration_name.lower()} with "
                    "motorised carriage carrying the listed "
                    "apparatus, overhead camera, dedicated "
                    "microcontroller, enclosed E-stop panel. "
                    "Apparatus as listed; teacher to confirm."
                ),
            },
            {
                "tier": "industrial",
                "description": (
                    f"Anodised extrusion {configuration_name.lower()} "
                    "with encoded carriage, redundant position "
                    "sensing, safety relay for the monitored "
                    "stop, calibration certificate workflow "
                    "in-app. Apparatus as listed; teacher to "
                    "confirm."
                ),
            },
        ],
    }
    if design_supplied:
        machine_hint["modules"] = modules
        if dimensions:
            machine_hint["dimensions_mm"] = dimensions
        if script_steps:
            machine_hint["script_steps"] = script_steps

    if recovered_hazards:
        hazards_precaution = (
            "Hazards recovered from the video analysis: "
            + "; ".join(h["hazard"] for h in recovered_hazards)
            + ". A teacher must review the hazards of the actual "
            "apparatus and materials before any run; do not run "
            "the machine until that review is done."
        )
    else:
        hazards_precaution = (
            "Hazards were not established from the video. A "
            "teacher must review the hazards of the actual "
            "apparatus and materials before any run; do not run "
            "the machine until that review is done."
        )
    precautions = [
        "A teacher must confirm the apparatus, materials, "
        "quantities, and steps against the video before this "
        "generated practical is used; it was built from the video "
        "analysis, not from a verified method.",
        hazards_precaution,
        "Readings that were not seen or heard in the video have "
        "not been filled in. A teacher supplies and confirms any "
        "missing readings; unseen values must not be treated as "
        "results.",
        "Check the machine's reach, grip, and end effector "
        "against the actual apparatus, and test the stop control, "
        "before running the generated steps.",
    ]

    discrepancy_checks = [
        {
            "id": "generated-apparatus-unconfirmed",
            "detects": (
                "Apparatus on the bench does not match the "
                "generated apparatus list"
            ),
            "diagnosis": (
                "This practical was generated from a video "
                "analysis. Confirm every apparatus item and "
                "quantity against the video and the bench, and "
                "correct the list before trusting any reading."
            ),
        },
        {
            "id": "generated-readings-unconfirmed",
            "detects": (
                "A reading disagrees with the recovered readings, "
                "or a recovered reading cannot be reproduced"
            ),
            "diagnosis": (
                "Only readings actually seen or heard in the "
                "video were recovered, and none has been verified. "
                "Repeat the measurement and have a teacher confirm "
                "the value before using it as a worked example."
            ),
        },
        {
            "id": "generated-step-not-observed",
            "detects": (
                "A generated step does not match what the video "
                "shows, or its expected observation does not occur"
            ),
            "diagnosis": (
                "The steps were built from the video analysis "
                "wording. Re-watch that part of the video, correct "
                "the step, and have a teacher confirm the method "
                "before running the machine through it."
            ),
        },
    ]

    # Which standard gaps genuinely apply to THIS video's
    # evidence. A worked result and a tolerance band are
    # gaps only when the video recovered readings a result
    # could be worked from (or stated a formula/result);
    # tracking is a gap only when the video's motion is
    # tracked or its steps move apparatus under observation;
    # a syllabus reference is a gap only when the evidence
    # ties the task to a syllabus or exam. Template filler
    # that this video's evidence does not call for is not
    # listed -- the cannot-identify list names this task's
    # actual gaps.
    unconfirmed_formula = _string_list(
        data.get("derived_quantities") or data.get("formula")
    )
    worked_result_applicable = bool(
        recovered
        or unconfirmed_formula
        or spec.get("derived_quantities")
        or reading_flags.get("seen_conclusions")
        or reading_flags.get("derived_results")
    )
    tolerance_applicable = bool(recovered)
    tracking_applicable = bool(
        motion_label
        or (period_value is not None and period_value > 0)
        or any(
            str(primitive.get("type") or "")
            not in ("", "hold", "read")
            for step in steps
            for primitive in (step.get("motion_primitives") or [])
            if isinstance(primitive, dict)
        )
    )
    syllabus_applicable = bool(
        re.search(
            r"\b(syllabus|curriculum|exam\s+board|gcse|"
            r"a[\s\-]?level|waec|neco|jamb|exam\s+paper)\b",
            task_text.lower(),
        )
    )

    not_recovered: list = []
    if worked_result_applicable:
        not_recovered.append(
            "worked result / derived constant — not recovered; no "
            "formula has been verified for this generated practical"
        )
    if tolerance_applicable:
        not_recovered.append(
            "expected value and tolerance band — not recovered"
        )
    if tracking_applicable:
        not_recovered.append(
            "tracking colour and expected area — not recovered and "
            "not invented; set tracking up from the actual footage"
        )
    if not recovered_hazards:
        not_recovered.append(
            "hazards — not established from the video; "
            "teacher review required"
        )
    if syllabus_applicable:
        not_recovered.append("syllabus reference — not recovered")
    if subject_source == "not_recovered":
        not_recovered.append("subject — not recovered")
    if not columns:
        not_recovered.append(
            "measured quantities — none recovered from the video"
        )
    elif not spec["rows"]:
        not_recovered.append(
            "readings — no readings were recovered from the video"
        )
    if reading_flags["dropped_bare_display_readings"]:
        not_recovered.append(
            "readings "
            + ", ".join(
                reading_flags["dropped_bare_display_readings"]
            )
            + " — dropped: bare unitless display numbers naming "
            "no quantity, not recovered as readings"
        )
    if end_effector_source != "design":
        not_recovered.append(
            "end effector — not recovered; platform default used"
        )
    if ce_coverage["absent"]:
        not_recovered.append(
            f"cause-effect for {ce_coverage['absent']} step(s) — "
            "no observable change was recovered from the video "
            "for those steps; teacher to confirm"
        )
    if transcript and not recovered:
        not_recovered.append(
            "readings from the transcript — no structured readings "
            "were recovered from it by this builder; a teacher "
            "must confirm any readings heard in the video"
        )
    if unconfirmed_formula:
        not_recovered.append(
            "derived formula — mentioned in the analysis but not "
            "verified, so it is not wired into the practical"
        )

    # The cannot-identify half of the answer: every item the
    # evidence could not identify, named individually in the
    # plain "not identified — teacher to confirm" form. This
    # list is rendered in every generated blueprint beside
    # what WAS identified and fitted, including degraded
    # answers built after a station was exhausted.
    cannot_identify: list = []

    def _cannot(item: str, detail: str = "") -> None:
        entry = f"{item} — not identified — teacher to confirm"
        if detail:
            entry += f" ({detail})"
        if entry not in cannot_identify:
            cannot_identify.append(entry)

    # Task-specific gaps only (see the applicability record
    # above): the standard items appear when this video's
    # evidence genuinely calls for them, never as template
    # filler.
    if worked_result_applicable:
        _cannot(
            "worked result / derived constant",
            "no formula has been verified for this generated practical",
        )
    if tolerance_applicable:
        _cannot("expected value and tolerance band")
    if tracking_applicable:
        _cannot(
            "tracking colour and expected area",
            "set tracking up from the actual footage",
        )
    if syllabus_applicable:
        _cannot("syllabus reference")
    if subject_source == "not_recovered":
        _cannot("subject")
    # Apparatus the analysis named that the build could not
    # carry, named one by one.
    for unmatched_name in (
        alignment.get("apparatus_match") or {}
    ).get("unmatched") or []:
        _cannot(
            f"apparatus {unmatched_name}",
            "named in the video analysis but not carried "
            "into this practical",
        )
    # Readings the analysis carried whose values the build
    # could not recover, named with their values.
    for unmatched_reading in (
        alignment.get("measured_behaviour_match") or {}
    ).get("unmatched") or []:
        _cannot(
            f"reading {unmatched_reading}",
            "carried by the video analysis but not "
            "recovered as a reading",
        )
    # Design limitations: required motions the chosen
    # configuration cannot perform, and true-speed
    # execution where the 250 mm/s platform speed limit
    # prevents it.
    for entry in design_record["capability_manifest"]:
        if not entry.get("supported"):
            _cannot(
                f"machine motion: {entry.get('label')}",
                f"the {configuration_name} does not support "
                "this motion the task requires; a fitted "
                "alternative is offered for teacher approval",
            )
    if "launch_projectile" in design_record["required_motions"]:
        _cannot(
            "true-speed execution of the projectile launch",
            "the 250 mm/s platform speed limit prevents "
            "it; a fitted demonstration mode at scaled "
            "speed is offered for teacher approval",
        )
    if not columns:
        _cannot(
            "measured quantities",
            "none recovered from the video",
        )
    elif not spec["rows"] and not fitted_readings:
        _cannot("readings", "no readings were recovered from the video")
    elif not spec["rows"] and fitted_readings:
        _cannot(
            "readings",
            "no readings were recovered from the video; "
            "fitted readings are teacher-approved suggestions, "
            "not measurements",
        )
    for dropped_name in reading_flags["dropped_bare_display_readings"]:
        _cannot(
            f"reading {dropped_name}",
            "bare unitless display number naming no quantity",
        )
    for unitless_name in reading_flags.get("unitless_readings") or []:
        _cannot(f"unit for reading {unitless_name}")
    if any(
        "No apparatus was named" in warning for warning in warnings
    ):
        _cannot(
            "apparatus",
            "no apparatus was named in the video analysis; "
            "the practical is built with the tools/hands the "
            "procedure names",
        )
    if not recovered_hazards and not fitted_hazards:
        _cannot(
            "hazards",
            "no hazards were established from the video",
        )
    # Per-step absent effects, named step by step. A step an
    # unapproved effect fit targets is named by its fit item
    # below instead of twice.
    fit_effect_targets: set = set()
    for fit in validated_fits:
        if fit["kind"] == "effect" and fit["status"] != "approved":
            item = fit["item"]
            if _is_number(item.get("step_index")):
                fit_effect_targets.add(int(item["step_index"]))
            if item.get("step_title"):
                fit_effect_targets.add(_norm_key(item["step_title"]))
    for step in steps:
        pair = step.get("cause_effect") or {}
        if pair.get("source") != "absent":
            continue
        if (step["order"] - 1) in fit_effect_targets or (
            _norm_key(step.get("title")) in fit_effect_targets
        ):
            continue
        _cannot(
            f"effect for step {step['order']} ({step['title']})",
            "no observable change was recovered from the video "
            "for this step",
        )
    for missing_label in completeness["missing"]:
        _cannot(
            missing_label,
            "the evidence signals this test but its procedure "
            "and outcome were not recovered",
        )
    if end_effector_source != "design":
        _cannot(
            "end effector",
            "platform default used, not recovered from the video",
        )
    if unconfirmed_formula:
        _cannot(
            "derived formula",
            "mentioned in the analysis but not verified",
        )
    # Stations exhausted on the way to this answer are named:
    # a degraded answer states which step did not answer.
    answer_ctx = answer_context if isinstance(answer_context, dict) else {}
    if answer_ctx.get("worker_status") == "unreadable":
        frame_reasons = [
            _clean(reason, 300)
            for reason in answer_ctx.get("readability_reasons") or ()
            if _clean(reason, 300)
        ]
        _cannot(
            "video frames",
            "the frames could not be read clearly enough to "
            "identify apparatus, readings or effects from the "
            "pictures"
            + (
                " (" + "; ".join(frame_reasons) + ")"
                if frame_reasons
                else ""
            )
            + "; this answer is built from the recovered "
            "narration evidence only",
        )
    for station in answer_ctx.get("stations_exhausted") or ():
        if isinstance(station, dict):
            station_name = _clean(station.get("station"), 40) or "online analysis"
            station_attempts = station.get("attempts")
            station_detail = _clean(station.get("detail"), 300)
            _cannot(
                station_name,
                f"the {station_name} step did not answer after "
                f"{station_attempts if _is_number(station_attempts) else 'its'} "
                "attempts; this answer is built from the "
                "recovered evidence"
                + (f" ({station_detail})" if station_detail else ""),
            )
        elif station:
            _cannot(
                str(station),
                "this step did not answer; this answer is "
                "built from the recovered evidence",
            )
    # Unapproved fits: the gap stays not identified, with the
    # suggested fit named as awaiting (or declined) approval.
    recovered_completeness_text = " ".join(
        f"{step.get('title') or ''} {step.get('evidence_span') or ''}"
        for step in steps
        if step.get("recovered_from_completeness")
    ).lower()
    for fit in validated_fits:
        if fit["status"] == "approved":
            continue
        if fit["kind"] in ("step", "test") and recovered_completeness_text:
            fit_item = fit.get("item") or {}
            fit_text = " ".join(
                str(part or "")
                for part in (
                    fit["target"],
                    fit_item.get("title"),
                    fit_item.get("detail"),
                    fit_item.get("effect"),
                )
            ).lower()
            target_families = [
                family
                for family in ("red", "yellow", "green", "blue", "purple", "pink")
                if family in fit_text
            ]
            if any(
                family in recovered_completeness_text
                for family in target_families
            ):
                continue
        if fit["status"] == "declined":
            _cannot(
                fit["target"],
                "suggested fit declined by the teacher; "
                f"suggested: {fit['display']}",
            )
        else:
            _cannot(
                fit["target"],
                "a suggested fit awaits teacher approval; "
                f"suggested: {fit['display']}",
            )

    # What WAS identified, for the answer's identified half.
    # Fitted items are never listed here.
    identified = {
        "apparatus": [
            a["name"] for a in apparatus if not a.get("fitted")
        ],
        "materials": [
            m["name"]
            for m in materials
            if _norm_key(m.get("name")) not in fitted_material_names
        ],
        "steps": [
            step["title"] for step in steps if not step.get("fitted")
        ],
        "readings": [
            f"{r.get('name')} = {_reading_display_value(r)}"
            + (f" {r.get('unit')}" if r.get("unit") else "")
            for r in recovered
            if isinstance(r, dict)
        ],
        "effects": [
            f"{step['title']}: {(step.get('cause_effect') or {}).get('effect')}"
            for step in steps
            if (step.get("cause_effect") or {}).get("source") == "recovered"
            and (step.get("cause_effect") or {}).get("effect")
        ],
        "hazards": [h["hazard"] for h in recovered_hazards],
    }
    fit_counts = {
        "recovered": (
            len(identified["apparatus"])
            + len(identified["steps"])
            + len(identified["readings"])
            + len(identified["effects"])
            + len(identified["hazards"])
        ),
        "fitted_approved": len(fitted_items),
        "not_identified": len(cannot_identify),
    }
    alignment = dict(alignment)
    alignment["fit_counts"] = fit_counts
    alignment["overall"] = (
        str(alignment.get("overall") or "")
        + f" Recovered {fit_counts['recovered']} item(s), "
        f"fitted (teacher approved) {fit_counts['fitted_approved']}, "
        f"not identified {fit_counts['not_identified']}."
    ).strip()

    provenance = normalise_provenance(
        _clean(data.get("provenance") or "", 120) or PROVENANCE
    )

    # The explicit verification outcome for a generated practical:
    # teacher-confirm, never a PASS. A generated practical has no
    # worked result to pass against -- no worked result was
    # recovered from the video and none is claimed -- so the
    # outcome states that plainly, in the metadata and in the
    # result, for whatever renders it downstream.
    verification_outcome = {
        "status": "teacher_confirm",
        "outcome": "NOT VERIFIED — TEACHER TO CONFIRM",
        "detail": (
            "This practical was generated from a video; no worked "
            "result was recovered from the video and none is "
            "claimed here, so there is no PASS to state. A teacher "
            "confirms the apparatus, the steps and any readings "
            "against the video first; only then can a result be "
            "worked and verified."
        ),
    }

    # Technique the analysis supplied at the top level (not
    # attached to one step): carried on the first step's notes
    # and in the metadata, verbatim -- never invented.
    top_level_technique = _technique_notes_for_entry(data)
    if top_level_technique and steps:
        existing = steps[0].setdefault("notes", [])
        for note in top_level_technique:
            if note not in existing:
                existing.append(note)
    all_technique_notes: list = []
    for step in steps:
        for note in step.get("notes", []):
            if note not in all_technique_notes:
                all_technique_notes.append(note)

    metadata = {
        "built_from_video": True,
        "label": GENERATED_LABEL,
        "source_name": source,
        "provenance": provenance,
        "confidence": confidence,
        "title_source": title_source,
        "subject_source": subject_source,
        "procedure_source": procedure_source,
        "materials": materials,
        "recovered_readings": recovered,
        "readings_row_source": row_source,
        "reading_flags": reading_flags,
        "cause_effect": {
            "coverage": ce_coverage,
            "per_step": cause_effects,
        },
        "alignment": alignment,
        "not_recovered": not_recovered,
        "cannot_identify": cannot_identify,
        "identified": identified,
        "fit_proposals": validated_fits,
        "fitted_items": fitted_items,
        "fitted_readings": fitted_readings,
        "dropped_fits": dropped_fits,
        "completeness": completeness,
        "fit_counts": fit_counts,
        "variation_axes": variation_axes,
        "design_configuration": design_record["configuration"],
        "design_configuration_name": configuration_name,
        "design_selection_source": design_record["selection_source"],
        "required_motions": list(design_record["required_motions"]),
        "capability_manifest": [
            dict(entry)
            for entry in design_record["capability_manifest"]
        ],
        "physical_limitations": list(
            design_record["physical_limitations"]
        ),
        "fitted_alternatives": list(
            design_record["fitted_alternatives"]
        ),
        "speed_cap_mm_s": design_record["speed_cap_mm_s"],
        "end_effector": end_effector,
        "end_effector_source": end_effector_source,
        "scene_props_are_schematic": True,
        "tracking_note": (
            "Tracking colour and expected area were not recovered "
            "from the video analysis and have not been invented."
        ),
        "verification_mode": "teacher_confirm",
        "verification_outcome": verification_outcome,
        "worked_result_status": (
            "absent — no derived constant is stated until a "
            "teacher confirms the readings and the method"
        ),
        "withheld_library_keys": withheld,
        "warnings": list(warnings),
    }
    if presentation_notes:
        metadata["presentation_notes"] = list(presentation_notes)
    if all_technique_notes:
        metadata["technique_notes"] = list(all_technique_notes)
    if recovered_hazards:
        metadata["recovered_hazards"] = [
            dict(h) for h in recovered_hazards
        ]
    if period_value is not None and period_value > 0:
        metadata["period_s"] = period_value
        metadata["period_source"] = "tracked_motion"
    if motion_label:
        metadata["motion"] = motion_label
    if design_supplied:
        metadata["modules"] = modules
        if dimensions:
            metadata["dimensions_mm"] = dimensions
        if script_steps:
            metadata["script_steps"] = script_steps
    if unconfirmed_formula:
        metadata["unconfirmed_formula"] = unconfirmed_formula
    if isinstance(data.get("graph_spec"), dict) and data["graph_spec"]:
        metadata["unconfirmed_graph_spec"] = data["graph_spec"]

    if recovered:
        outcome_spec = (
            "Teacher-confirm outcome for a generated practical "
            "built from this video. Recovered readings: "
            + "; ".join(
                _outcome_reading_text(r)
                + (
                    " (derived/worked result, not a measurement)"
                    if str(r.get("kind") or "").startswith(
                        ("seen_conclusion", "derived")
                    )
                    else ""
                )
                for r in recovered[:8]
            )
            + ". No derived result is stated until a teacher "
            "confirms the readings and the method."
        )
    else:
        outcome_spec = (
            "Teacher-confirm outcome for a generated practical "
            "built from this video. No readings were recovered "
            "from the video, so no result is stated; a teacher "
            "supplies and confirms the readings and the method."
        )
    if period_value is not None and period_value > 0:
        outcome_spec += (
            f" The period of oscillation ({period_value:g} s) was "
            "tracked from the video motion and is a teacher-"
            "confirm reading, not a worked result."
        )
    elif motion_label == "periodic":
        outcome_spec += (
            " The tracked motion was periodic, but no period was "
            "recovered from it."
        )
    if fitted_readings:
        outcome_spec += (
            " Fitted readings approved by the teacher (not "
            "recovered from the video, not measurements): "
            + "; ".join(
                f"{r['name']} = {r['value']:g} {r['unit']}"
                for r in fitted_readings[:8]
            )
            + "."
        )
    outcome_spec += (
        " Verification: NOT VERIFIED — TEACHER TO CONFIRM."
    )

    if recovered_hazards or fitted_hazards:
        hazard_list = [h["hazard"] for h in recovered_hazards] + [
            f"FITTED — TEACHER APPROVED: {h['hazard']} "
            "(not recovered from the video)"
            for h in fitted_hazards
        ]
        hazard_notes = (
            "Hazards without a fitted label were recovered "
            "from the video analysis, with their evidence in "
            "the recovered hazards of the metadata. Fitted "
            "hazards are teacher-approved suggestions, not "
            "recovered from the video. A teacher must still "
            "assess the actual apparatus and materials before "
            "any run."
        )
        if fitted_hazards:
            metadata["fitted_hazards"] = [
                dict(h) for h in fitted_hazards
            ]
    else:
        hazard_list = [
            "Hazards not established from the video "
            "analysis — teacher review required before use"
        ]
        hazard_notes = (
            "This practical was generated from a video "
            "analysis. No practical-specific hazard is "
            "claimed, because none was evidenced; a "
            "teacher must assess the actual apparatus and "
            "materials before any run."
        )

    template_data = {
        "template_id": practical_id,
        "platform_id": _PLATFORM_ID,
        "practical": {
            "id": practical_id,
            "title": title,
            "subject": subject,
            "syllabus_refs": [
                "Generated from video — no syllabus reference "
                "recovered; teacher to confirm."
            ],
            "apparatus": apparatus,
            # The consumables the practical works on, as
            # first-class template data beside the apparatus:
            # carried only in the metadata, they never reached
            # the blueprint's materials section, so a review
            # correction adding a material changed data the
            # export does not render (gate 5f.6). The metadata
            # copy stays for the record.
            "materials": materials,
            "hazard_profile": {
                "severity": "unknown — teacher to review",
                "hazards": hazard_list,
                "notes": hazard_notes,
            },
            "outcome_spec": outcome_spec,
        },
        "steps": steps,
        "precautions": precautions,
        "observation_spec": spec,
        "scene_props": scene_props,
        "machine_design_hint": machine_hint,
        "discrepancy_checks": discrepancy_checks,
        # Empty on purpose: no tracking colour or area is invented
        # for a generated practical (see the metadata note).
        "tracking": {},
        "generated_practical": metadata,
    }

    return GeneratedPracticalResult(
        status="ok",
        template_data=template_data,
        warnings=tuple(warnings),
        provenance=provenance,
        source_name=source,
        title=title,
        practical_id=practical_id,
        end_effector=end_effector,
        end_effector_source=end_effector_source,
        confidence=confidence,
        recovered_readings=tuple(dict(r) for r in recovered),
        not_recovered=tuple(not_recovered),
        variation_axes=tuple(dict(a) for a in variation_axes),
        verification_outcome=dict(verification_outcome),
        cause_effect=tuple(dict(c) for c in cause_effects),
        alignment_record=dict(alignment),
        cannot_identify=tuple(cannot_identify),
        identified=copy.deepcopy(identified),
        fit_proposals=tuple(dict(f) for f in validated_fits),
        fitted_items=tuple(dict(f) for f in fitted_items),
        completeness=copy.deepcopy(completeness),
        design_configuration=design_record["configuration"],
        capability_manifest=tuple(
            dict(entry)
            for entry in design_record["capability_manifest"]
        ),
        physical_limitations=tuple(
            design_record["physical_limitations"]
        ),
        fitted_alternatives=tuple(
            design_record["fitted_alternatives"]
        ),
    )
