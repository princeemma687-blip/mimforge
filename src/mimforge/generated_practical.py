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
  absent -- never filled with plausible numbers.
- No derived formula, graph, expected value, or tolerance is
  invented. Verification is ``teacher_confirm``: a teacher confirms
  the apparatus, the steps, and any readings before the practical is
  trusted. A formula the analysis happened to mention is recorded in
  the metadata as unconfirmed, not wired into the machinery.
- Hazards are not guessed. The hazard profile says plainly that
  hazards were not established from the video and a teacher must
  review them; no practical-specific hazard is claimed without
  evidence in the analysis.
- Tracking colour and expected area are not invented: the tracking
  block is empty and the metadata says why.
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

from .assisted_analysis import ACTION_VOCABULARY, PROVENANCE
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
# among the platform's own primitives.
_PRIMITIVE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("pour", ("pour", "decant", "add drop", "drip")),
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
                   "slide", "position", "put", "set ", "bring",
                   "return", "replace", "trace", "draw")),
    ("reach", ("reach",)),
)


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
    each labelled with its source.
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
    "confidence", "provenance", "practical_title", "title", "subject",
    "procedure_steps", "steps", "measured_quantities",
    "variation_axes", "readings", "readability", "readable",
    "refusal_reasons", "derived_quantities", "formula", "graph_spec",
    "status",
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
    Materials join the apparatus list as consumables, because the
    template schema has one apparatus list, and are ALSO recorded
    separately in the generated metadata so the distinction the
    analysis made is never lost."""
    apparatus: list = []
    by_key: dict = {}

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
            specification = _clean(
                entry.get("specification")
                or entry.get("spec")
                or entry.get("notes")
                or ""
            )
            add(name, quantity, specification,
                bool(entry.get("consumable")))

    materials: list = []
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
            if _norm_key(name) not in {_norm_key(m["name"]) for m in materials}:
                materials.append({"name": name, "notes": notes})
            add(name, 1, notes, True)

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
    both). ``hold`` when the wording names no action."""
    lowered = f" {text.lower()} "
    found: list = []
    for primitive, keywords in _PRIMITIVE_KEYWORDS:
        positions = [
            lowered.find(keyword)
            for keyword in keywords
            if keyword in lowered
        ]
        if positions:
            found.append((min(positions), primitive))
    if not found:
        return ["hold"]
    found.sort()
    return [primitive for _, primitive in found[:3]]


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


def _make_step(order, title, narration, primitives, refs,
               expected="", check="", safety=None) -> dict:
    return {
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


def _explicit_steps(data: dict, apparatus: list, warnings: list) -> list:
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
        ))
        if len(steps) >= _MAX_STEPS:
            break
    return steps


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


def _sequence_steps(sentences: list, apparatus: list, actions: list) -> list:
    steps = []
    for index, sentence in enumerate(sentences):
        primitives = _primitives_for_text(sentence)
        # Where the wording names no action, the timed action the
        # station saw at the same point in the sequence is the
        # honest primitive; both are vocabulary-only.
        if primitives == ["hold"] and index < len(actions):
            label = actions[index].get("label")
            if label in _VOCABULARY:
                primitives = [label]
        steps.append(_make_step(
            index + 1,
            _step_title(sentence, f"Step {index + 1}"),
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


def _observation(data: dict) -> tuple:
    """(observation_spec dict, recovered readings, columns).

    Columns come from measured quantities, then quantities, then
    whatever the readings themselves name. Rows come only from
    explicit readings; when the analysis carried quantities with
    values but no readings table, those seen values form a single
    row, labelled as such in the metadata. When nothing numeric was
    recovered, rows are empty -- never fabricated."""
    measured_defs, measured_values = _quantity_definitions(data)
    quantity_defs, quantity_values = _quantities_values(data)
    reading_rows, reading_values, reading_defs = _readings(data)

    definitions: list = []
    for definition in measured_defs + quantity_defs + reading_defs:
        existing = next(
            (d for d in definitions
             if _norm_key(d["name"]) == _norm_key(definition["name"])),
            None,
        )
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
    for definition in definitions:
        key = _column_key(definition["name"])
        base = key
        suffix = 2
        while key in used_keys:
            key = f"{base}_{suffix}"
            suffix += 1
        used_keys.add(key)
        key_by_name[_norm_key(definition["name"])] = key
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
            if key is not None:
                out[key] = value
        return out

    rows = [remap(row) for row in reading_rows]
    rows = [row for row in rows if row]

    recovered = reading_values + measured_values + quantity_values
    # De-duplicate identical recovered values stated twice (the
    # same reading echoed in quantities and readings is one reading).
    seen: set = set()
    unique_recovered = []
    for entry in recovered:
        marker = (_norm_key(entry["name"]), entry["value"], entry["unit"])
        if marker not in seen:
            seen.add(marker)
            unique_recovered.append(entry)

    row_source = "readings" if rows else ""
    if not rows:
        seen_values = measured_values + quantity_values
        if seen_values:
            row = {}
            for entry in seen_values:
                key = key_by_name.get(_norm_key(entry["name"]))
                if key is not None and key not in row:
                    row[key] = entry["value"]
            if row:
                rows = [row]
                row_source = "quantities reported by the video analysis"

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

    spec = {
        "kind": "table",
        "columns": columns,
        "derived_quantities": [],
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
                axes.append(axis)
    if axes:
        return axes[:12]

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
        return axes[:12]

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


def _derive_title(data: dict, apparatus: list, sequence: str) -> tuple:
    """(title, title_source). An explicit title is used as stated;
    otherwise a cautious title is derived from the apparatus and
    sequence wording actually present. Either way the title is
    marked generated -- it never claims a known practical's name
    was verified."""
    explicit = _clean(
        data.get("practical_title") or data.get("title") or "", 160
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

    names = [a["name"] for a in apparatus[:3]]
    if names:
        joined = (
            ", ".join(names[:-1]) + f" and {names[-1]}"
            if len(names) > 1
            else names[0]
        )
        return (
            f"Generated practical using {joined} (from video)",
            "derived_from_apparatus_seen_in_video",
        )
    sentences = _split_sequence(sequence)
    if sentences:
        return (
            "Generated practical: "
            + _step_title(sentences[0], "procedure from video")
            + " (from video)",
            "derived_from_sequence_wording",
        )
    return "Generated practical (from video)", "generated_fallback"


# ------------------------------------------------------------------ build


def build_generated_practical(
    analysis: Any,
    *,
    transcript_text: str = "",
    design: Any = None,
    source_name: str = "",
    withheld_library_keys: Any = (),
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

    # Procedure: explicit steps first, then the sequence wording,
    # then timed actions, then the transcript as a last resort.
    # A source that yields fewer than two steps is too thin to be
    # the procedure when a richer source exists.
    steps = _explicit_steps(data, apparatus, warnings)
    procedure_source = "explicit_procedure_steps" if steps else ""
    if len(steps) < 2:
        sentences = _split_sequence(sequence)
        if len(sentences) >= 2:
            steps = _sequence_steps(sentences, apparatus, actions)
            procedure_source = "sequence_wording"
    if len(steps) < 2 and len(actions) >= 2:
        steps = _action_steps(actions, apparatus)
        procedure_source = "timed_actions"
    if len(steps) < 2 and transcript:
        sentences = _split_sequence(transcript)
        if len(sentences) >= 2:
            steps = _sequence_steps(sentences, apparatus, actions)
            procedure_source = "transcript"
    if steps and steps[0]["safety_notes"] == []:
        steps[0]["safety_notes"] = [
            "Teacher to confirm the hazards of this practical "
            "before use — hazards were not established from the "
            "video."
        ]

    thin_reasons: list = []
    if len(apparatus) < 2:
        thin_reasons.append(
            "Too little apparatus was identified in this video to "
            "build a practical from it."
        )
    if len(steps) < 2:
        thin_reasons.append(
            "Too little of the procedure could be seen in this "
            "video to build a practical from it."
        )
    if thin_reasons:
        return GeneratedPracticalResult(
            status="refused",
            reasons=tuple(thin_reasons),
            warnings=tuple(warnings),
            source_name=source,
            confidence=confidence,
        )

    reported = [v for v in confidence.values() if v > 0]
    if reported and max(reported) < _LOW_CONFIDENCE_WARNING:
        warnings.append(
            "The video analysis confidence is low; a teacher must "
            "confirm the apparatus and steps against the video."
        )

    title, title_source = _derive_title(data, apparatus, sequence)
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

    # Generic schematic scene props: one neutral box per apparatus
    # item on the bench, in a grid. Layout placeholders only -- no
    # measured geometry, no colour claim, no library parts.
    scene_props = []
    for index, entry in enumerate(apparatus[:_MAX_SCENE_PROPS]):
        column = index % 4
        row = index // 4
        scene_props.append({
            "name": entry["name"],
            "shape": "box",
            "size_mm": [120, 80, 60],
            "colour": "#8a929a",
            "at": "bench",
            "offset_mm": [
                (column - 1.5) * 180,
                (row - 1) * 160,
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

    precautions = [
        "A teacher must confirm the apparatus, materials, "
        "quantities, and steps against the video before this "
        "generated practical is used; it was built from the video "
        "analysis, not from a verified method.",
        "Hazards were not established from the video. A teacher "
        "must review the hazards of the actual apparatus and "
        "materials before any run; do not run the machine until "
        "that review is done.",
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
        "hazards — not established from the video; teacher review "
        "required",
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
    if end_effector_source != "design":
        not_recovered.append(
            "end effector — not recovered; platform default used"
        )
    if not design_supplied:
        not_recovered.append(
            "platform modules and dimensions — no design was supplied"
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

    provenance = _clean(data.get("provenance") or "", 120) or PROVENANCE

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
        "worked_result_status": (
            "absent — no derived constant is stated until a "
            "teacher confirms the readings and the method"
        ),
        "withheld_library_keys": withheld,
        "warnings": list(warnings),
    }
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
                f"{r['name']} = {r['value']:g}"
                + (f" {r['unit']}" if r["unit"] else "")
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
            "hazard_profile": {
                "severity": "unknown — teacher to review",
                "hazards": [
                    "Hazards not established from the video "
                    "analysis — teacher review required before use"
                ],
                "notes": (
                    "This practical was generated from a video "
                    "analysis. No practical-specific hazard is "
                    "claimed, because none was evidenced; a "
                    "teacher must assess the actual apparatus and "
                    "materials before any run."
                ),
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
    )
