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
  but a missing unit stays, flagged unitless.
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
- The machine is the standard ``bench_gantry`` platform. The end
  effector is the design's own only when it is in the catalogue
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

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from .assisted_analysis import ACTION_VOCABULARY, PROVENANCE, normalise_provenance
from .identification import cause_effect_for_step, cause_effect_summary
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

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def labels(self) -> tuple:
        """Every label the artefact carries, generated label first."""
        return (self.label, self.provenance)

    def plain(self) -> str:
        """The one-line status, in the stations' plain style."""
        if self.ok:
            return (
                "GENERATED PRACTICAL: BUILT FROM THIS VIDEO — "
                "TEACHER TO CONFIRM"
            )
        detail = "; ".join(self.reasons) or "the video could not be read"
        return f"GENERATED PRACTICAL: NOT BUILT — {detail}"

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


def _reading_names_a_quantity(name: str) -> bool:
    """True when a reading name carries quantity meaning: a
    quantity word (or its plural) among its canonical tokens,
    a symbol / instrument name that expands to a quantity
    ("i" -> angle of incidence, "voltmeter" -> voltage), or
    a single-letter symbol ("V"). Anything else -- "sewing
    machine display left value", "display", a bare number --
    names no quantity."""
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
    flagged unitless -- only bare display numbers are dropped."""
    if not isinstance(entry, dict):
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

    def add(name, unit, precision, value):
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
            values.append({
                "name": name,
                "value": value,
                "unit": _clean(unit, 40),
                "source": "measured_quantities",
            })

    raw = data.get("measured_quantities")
    if isinstance(raw, dict):
        for name, spec in raw.items():
            if isinstance(spec, dict):
                add(name, spec.get("unit", ""), spec.get("precision"),
                    spec.get("value"))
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
            values.append({
                "name": clean_name,
                "value": value,
                "unit": unit,
                "source": "quantities",
            })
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
                values.append({
                    "name": name, "value": value, "unit": unit,
                    "source": "readings",
                })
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
    transcript_defs = [
        {
            "name": entry["name"],
            "unit": entry["unit"],
            "precision": None,
        }
        for entry in transcript_values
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
                key = key_by_name.get(_norm_key(entry["name"]))
                if key is None:
                    tokens, _sym = _canonical_quantity(entry["name"])
                    key = key_by_canonical.get(tokens) if tokens else None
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
            key = key_by_name.get(_norm_key(entry["name"]))
            if key is None:
                tokens, _sym = _canonical_quantity(entry["name"])
                key = key_by_canonical.get(tokens) if tokens else None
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
        precision_notes += (
            " Readings recovered from "
            + (", ".join(sources) if sources else "the transcript")
            + " are included with their source spans in the "
            "recovered readings; a teacher confirms them "
            "against the video."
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
    """(end_effector, source, modules, dimensions, script_steps).

    The effector is the design's only when it is in the platform
    catalogue; anything else is dropped with a warning and the
    platform default is used, labelled as a default. Modules are
    likewise catalogue-only."""
    data = _as_dict(design, _DESIGN_FIELDS)
    if not data:
        return (
            PLATFORM_DEFAULT_END_EFFECTOR,
            "platform_default_not_recovered",
            [],
            {},
            [],
            {},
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
    return (
        effector,
        source,
        modules,
        dimensions,
        script_steps,
        parameters if isinstance(parameters, dict) else {},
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
        if not str(reading.get("unit") or "").strip():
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
        "dropped_bare_display_readings": dropped_bare,
    }


# ------------------------------------------------- cause-effect / alignment


def _attach_cause_effect(steps: list, recovered: list) -> list:
    """Attach the cause -> effect pair to every generated step,
    in the steps' own order. The pair is derived from the step
    wording plus the recovered readings (see
    :func:`mimforge.identification.cause_effect_for_step`); a
    step with no observable change in the evidence carries an
    absent effect, never an invented one.

    A step carrying the video analysis's own visible effect
    (``video_effect``, the Worker's step effect) uses it as
    the recovered effect -- evidence "video analysis" -- with
    one exception: a stated outcome the step itself carries
    (its expected observation, or a change clause its wording
    states) is never overwritten. A generic inferred effect
    never wins over the Worker-supplied one: the inference
    only fires when the step states no outcome of its own,
    and the video's own seen result outranks it.

    The exception to the exception: a step the REVIEW
    corrected (``corrected_effect`` set by the correction
    loop, only for a validated change whose reason cites
    specific frame or transcript evidence and which is listed
    in the review's ``changes`` -- shown to the teacher --
    and only on a generated practical, which is labelled for
    teacher confirmation before it is used). A validated
    corrected video_effect outranks a wording-stated clause:
    that is the s12 flame-order reversal and the s27 garbled
    effect -- the wording states the wrong outcome, and the
    correction is the fix. If any of those conditions fails
    the flag is never set, the stated outcome stands, and the
    correction is dropped with an honest record by the
    validator. An uncorrected effect never outranks a stated
    outcome: the rule for non-corrected effects is unchanged.
    """
    for step in steps:
        pair = cause_effect_for_step(step, tuple(recovered))
        video_effect = str(step.get("video_effect") or "").strip()
        if video_effect:
            evidence = str(pair.get("evidence") or "")
            stated = evidence.startswith(
                "template expected observation"
            ) or evidence.startswith("wording states")
            corrected = bool(step.get("corrected_effect"))
            if corrected or not stated:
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
) -> GeneratedPracticalResult:
    """Build template data for an unknown practical from its video
    analysis, or refuse plainly.

    ``analysis`` is a ``VideoAnalysis``, its dict, or a richer
    forward-compatible dict/object (see the module docstring).
    ``design`` is a ``PlatformDesign``, its dict, or None.
    ``transcript_text`` is used only as a procedure fallback when
    the analysis carries no steps, sequence, or actions; readings
    are never parsed out of free transcript text by this builder.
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
        return GeneratedPracticalResult(
            status="refused",
            reasons=(
                "No video analysis was supplied, so we cannot tell "
                "what practical this video shows. Nothing has been "
                "built from it.",
            ),
            source_name=source,
        )

    confidence = _normalise_confidence(data.get("confidence"))
    refusal_reasons = _refusal_evidence(data)
    if refusal_reasons:
        return GeneratedPracticalResult(
            status="refused",
            reasons=tuple(refusal_reasons),
            source_name=source,
            confidence=confidence,
        )

    warnings: list = []
    apparatus, materials = _normalise_apparatus(data, warnings)
    actions = _normalise_actions(data)
    sequence = _clean(data.get("sequence") or "", 4000)
    transcript = _clean(transcript_text or "", 8000)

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
            return GeneratedPracticalResult(
                status="refused",
                reasons=(
                    "Not enough usable transcript/steps to build "
                    "from: the video's transcript carries no usable "
                    "procedure wording, so no practical was built "
                    "from it.",
                ),
                warnings=tuple(warnings),
                source_name=source,
                confidence=confidence,
            )
        return GeneratedPracticalResult(
            status="refused",
            reasons=(
                "Too little of the procedure could be seen in this "
                "video to build a practical from it.",
            ),
            warnings=tuple(warnings),
            source_name=source,
            confidence=confidence,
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
    ) = _normalise_design(design, warnings)
    design_supplied = design is not None and _as_dict(
        design, _DESIGN_FIELDS
    ) is not None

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

    # Every step carries its cause -> effect pair, in the
    # steps' own order (the video's sequence): the cause is
    # the step's own action wording, the effect is the visible
    # change the evidence states, a teacher-confirm inference,
    # or absent -- never invented.
    steps = _attach_cause_effect(steps, recovered)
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

    machine_hint = {
        "platform_id": _PLATFORM_ID,
        "description": (
            "Standard bench gantry configured for a generated "
            "practical built from this video. The carriage moves "
            "over the bench apparatus and works through the "
            "generated steps; a teacher must confirm reach, grip, "
            "and safety for this apparatus before the machine "
            f"runs. {effector_note}"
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
                    "Plywood/MDF bench frame and gantry carrying "
                    "the listed apparatus, phone/webcam overhead, "
                    "Arduino-class controller or direct PC control. "
                    "Apparatus as listed; teacher to confirm."
                ),
            },
            {
                "tier": "professional",
                "description": (
                    "2020/2040 aluminium extrusion bench gantry "
                    "with motorised carriage carrying the listed "
                    "apparatus, overhead camera, dedicated "
                    "microcontroller, enclosed E-stop panel. "
                    "Apparatus as listed; teacher to confirm."
                ),
            },
            {
                "tier": "industrial",
                "description": (
                    "Anodised extrusion gantry with encoded "
                    "carriage, redundant position sensing, safety "
                    "relay for the monitored stop, calibration "
                    "certificate workflow in-app. Apparatus as "
                    "listed; teacher to confirm."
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

    not_recovered: list = [
        "worked result / derived constant — not recovered; no "
        "formula has been verified for this generated practical",
        "expected value and tolerance band — not recovered",
        "tracking colour and expected area — not recovered and "
        "not invented; set tracking up from the actual footage",
        *(
            []
            if recovered_hazards
            else [
                "hazards — not established from the video; "
                "teacher review required",
            ]
        ),
        "syllabus reference — not recovered",
    ]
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
    if not design_supplied:
        not_recovered.append(
            "platform modules and dimensions — no design was supplied"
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
    unconfirmed_formula = _string_list(
        data.get("derived_quantities") or data.get("formula")
    )
    if unconfirmed_formula:
        not_recovered.append(
            "derived formula — mentioned in the analysis but not "
            "verified, so it is not wired into the practical"
        )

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
        "variation_axes": variation_axes,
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
    outcome_spec += (
        " Verification: NOT VERIFIED — TEACHER TO CONFIRM."
    )

    if recovered_hazards:
        hazard_list = [h["hazard"] for h in recovered_hazards]
        hazard_notes = (
            "These hazards were recovered from the video "
            "analysis, with their evidence in the recovered "
            "hazards of the metadata; a teacher must still "
            "assess the actual apparatus and materials before "
            "any run."
        )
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
    )
