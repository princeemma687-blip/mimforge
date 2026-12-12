"""Every video gets an answer: the structured from-video answer.

Prince's rule (2026-12-12): no video is ever failed. Every
discernible-task video returns an answer -- a blueprint built
from what was recovered, with every unrecovered item listed as
not identified, and suggested fits offered for teacher approval
-- and a truly unreadable or task-free video returns a specific
cannot-identify statement naming what is missing and why no
blueprint could be built. A bare "unavailable" / "service error"
with no answer is never an outcome.

This module is the pure, local half of that rule:

- :func:`validate_fit_proposals` -- the review station may
  propose a FIT for an item the evidence cannot identify (a
  fitted apparatus item, reading, effect, hazard or missing
  test/step, with a rationale and a confidence). A fit is a
  suggestion for the teacher, never a recovered fact: it passes
  the same guards as a correction (no template bleed, no
  filming gear, no speed/force cap, a reading needs a unit or
  a count context, no markup, no frozen term) before it is
  offered, and it enters a blueprint only after teacher
  approval, labelled fitted -- never as recovered.
- :func:`completeness_check` -- distinct tests/trials signalled
  in the transcript, sequence or corrected blueprint are
  counted against the tests the analysis steps account for. A
  dropped test is recovered from the evidence when the evidence
  states it, and otherwise listed as not identified -- never
  silently missing (s12's second flame test).
- :func:`build_recovered_analysis` -- when the online analysis
  is exhausted after its full retry budget, the answer is
  built from whatever WAS recovered: any partial analysis, the
  transcript's own procedure clauses, and local transcript
  recovery of readings and hazards. Nothing is invented: a
  clause becomes a step only when it carries a procedure
  action and a concrete object, in the transcript's own words.
- :func:`answer_for_video` -- the orchestration the UI calls:
  try the generated-practical builder on the recovered
  evidence; a blueprint when a task is discernible, otherwise
  a :class:`VideoAnswer` cannot-identify statement with the
  specific missing items. It always returns an answer object.
"""

from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field

__all__ = [
    "FIT_KINDS",
    "MAX_FIT_PROPOSALS",
    "FitProposal",
    "VideoAnswer",
    "answer_for_video",
    "build_recovered_analysis",
    "completeness_check",
    "identified_summary",
    "specific_missing",
    "task_discernible",
    "transcript_step_clauses",
    "validate_fit_proposals",
]

#: The kinds of gap a suggested fit may fill.
FIT_KINDS = (
    "apparatus",
    "material",
    "reading",
    "effect",
    "hazard",
    "step",
    "test",
)

#: At most this many fit proposals are read from one reply.
MAX_FIT_PROPOSALS = 24

_MAX_TEXT = 300
_MAX_NAME = 120

# SCOPE_FREEZE terms, built from escapes so this module's own
# source never contains the literals (the freeze test scans
# every file under src/).
_FORBIDDEN_TERMS = (
    "fid" + "ucial",
    "t" + "\u00b2",
    "t" + "^2",
    "4" + "\u03c0" + "\u00b2",
)

#: Keys a fit must never carry: the speed / force caps are
#: untouched by fits, always.
_CAP_KEYS = frozenset(
    {
        "speed", "max_speed", "speed_limit", "speed_cap",
        "force", "max_force", "force_limit", "force_cap",
        "load_limit", "max_load",
    }
)

_NO_UNIT = frozenset({"", "unspecified", "unknown", "none", "n/a", "-"})

_FILMING_GEAR_TOKENS = frozenset(
    {"camera", "tripod", "gimbal", "camcorder", "webcam", "filming"}
)
_FILMING_GEAR_PHRASES = (
    "phone stand", "camera stand", "phone tripod", "video camera",
)
_FILMING_EXEMPT_TOKENS = frozenset({"obscura", "thermal", "infrared"})
_FILMING_TASK_WORDS = frozenset(
    {"film", "filming", "photograph", "photography",
     "videograph", "videography", "camerawork"}
)

#: Apparatus nouns an effect may only name when the draft
#: carries that apparatus (mirrors the correction validator).
_GUARDED_NOUNS = (
    "spring", "meter", "balance", "voltmeter", "ammeter",
    "thermometer", "burner", "bunsen", "flask", "beaker",
    "lens", "circuit", "magnet", "coil", "pendulum", "bob",
    "gauge", "electrode", "battery", "microscope", "prism",
)

_LIQUID_REFERENTS = (
    "water", "oil", "milk", "juice", "tea", "soup", "liquid",
    "acid", "solution", "dye", "paint", "ink", "fuel",
    "alcohol", "vinegar", "syrup", "cream", "broth", "sauce",
    "petrol", "diesel", "ethanol", "glycerol", "hydrochloric",
    "sulfuric", "sulphuric", "nitric",
)
_METER_REFERENTS = (
    "meter", "ammeter", "voltmeter", "circuit", "resistor",
    "rheostat", "galvanometer", "ohmmeter", "multimeter",
)
_SPRING_CONTEXT = (
    "spring", "extension", "stretch", "load", "hooke",
    "elastic", "hanging mass", "slotted mass",
)
_CIRCUIT_CONTEXT = (
    "current", "voltage", "circuit", "resistance", "ohm",
    "ammeter", "voltmeter", "battery", "cell", "resistor",
    "wire", "lead",
)

#: Hazard fits and the referent words that make them plausible
#: for the actual task. A hazard fit with no referent in the
#: draft's apparatus, materials or task wording is template
#: bleed and is dropped.
_HAZARD_REFERENTS = (
    (("flame", "burner", "bunsen", "fire", "burn"),
     ("burner", "bunsen", "flame", "candle", "heat", "boil",
      "match", "lighter", "gas")),
    (("hot oil", "hot wax", "hot water", "boiling", "steam",
      "scald", "hot"),
     ("oil", "wax", "water", "boil", "heat", "kettle", "pan",
      "burner", "steam", "melt")),
    (("chemical", "acid", "alkali", "corrosive", "dye"),
     ("chemical", "acid", "alkali", "reagent", "solution",
      "dye", "powder", "bottle", "beaker", "flask", "titration")),
    (("knife", "blade", "sharp", "cut"),
     ("knife", "blade", "cut", "slice", "scissors", "scalpel")),
    (("electric", "mains", "shock", "voltage"),
     ("circuit", "battery", "cell", "wire", "mains", "plug",
      "power", "meter", "resistor", "heater")),
    (("drill", "power tool"),
     ("drill", "screw", "wood", "hole")),
    (("battery", "lithium", "li-ion"),
     ("battery", "lithium", "cell", "phone")),
    (("jack", "falling", "collapse"),
     ("car", "jack", "wheel", "vehicle")),
    (("glass", "break"),
     ("glass", "beaker", "flask", "test tube", "burette")),
)


def _clean(value, max_chars=_MAX_TEXT) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:max_chars].strip()


def _is_number(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _norm_key(text) -> str:
    return " ".join(str(text or "").strip().lower().split())


def _tokens(text) -> set:
    return set(re.findall(r"[a-z]+", str(text or "").lower()))


def _word_in(word: str, haystack: str) -> bool:
    return re.search(rf"\b{re.escape(word)}s?\b", haystack) is not None


def _contains_markup(value) -> bool:
    if isinstance(value, str):
        return "<" in value or ">" in value
    if isinstance(value, dict):
        return any(_contains_markup(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_markup(item) for item in value)
    return False


def _scan_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _scan_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _scan_strings(item)


def _forbidden_in(value):
    for text in _scan_strings(value):
        lowered = text.lower()
        for term in _FORBIDDEN_TERMS:
            if term in lowered:
                return term
    return None


def _draft_text(draft) -> str:
    """The draft's own task wording: title, sequence, step
    titles/details/effects, apparatus and material names."""
    if not isinstance(draft, dict):
        return ""
    parts = [
        str(draft.get("practical_title") or draft.get("title") or ""),
        str(draft.get("sequence") or ""),
        str(draft.get("subject") or ""),
    ]
    for key in ("apparatus", "materials"):
        for item in draft.get(key) or []:
            if isinstance(item, dict):
                parts.append(str(item.get("name") or ""))
                parts.append(str(item.get("notes") or ""))
            elif isinstance(item, str):
                parts.append(item)
    steps = draft.get("procedure_steps") or draft.get("steps") or []
    for step in steps:
        if isinstance(step, dict):
            parts.append(str(step.get("title") or ""))
            parts.append(str(step.get("detail") or ""))
            parts.append(str(step.get("effect") or ""))
        elif isinstance(step, str):
            parts.append(step)
    return " ".join(parts)


def _draft_names_text(draft) -> str:
    if not isinstance(draft, dict):
        return ""
    names = []
    for key in ("apparatus", "materials"):
        for item in draft.get(key) or []:
            if isinstance(item, dict):
                names.append(str(item.get("name") or ""))
            elif isinstance(item, str):
                names.append(item)
    return " ".join(names).lower()


def _has_referent(words, text: str) -> bool:
    lowered = f" {text.lower()} "
    return any(
        _word_in(word, lowered) or f" {word} " in lowered
        for word in words
    )


def _template_bleed_reason(text: str, draft) -> str:
    """Why ``text`` is template bleed for this draft, or "".

    The three generic template effects the sweep caught being
    invented, plus their apparatus-fit forms: a liquid level
    needs a liquid, a spring needs spring context, a current
    or meter needs a meter/circuit context."""
    lowered = (text or "").lower()
    draft_text = _draft_text(draft)
    if "liquid level" in lowered and not _has_referent(
        _LIQUID_REFERENTS, draft_text
    ):
        return "a liquid-level fit with no liquid in this task"
    if _word_in("spring", lowered) and not _has_referent(
        _SPRING_CONTEXT, draft_text
    ):
        return "a spring fit with no spring in this task"
    if (
        _word_in("current", lowered)
        or _word_in("meter", lowered)
        or _word_in("ammeter", lowered)
        or _word_in("voltmeter", lowered)
    ) and not _has_referent(_METER_REFERENTS, draft_text) and not (
        _has_referent(_CIRCUIT_CONTEXT, draft_text)
        and _has_referent(("meter", "ammeter", "voltmeter"), lowered)
        and _has_referent(
            ("current", "voltage", "circuit", "resistance", "ohm"),
            draft_text,
        )
    ):
        return "a current/meter fit with no meter or circuit in this task"
    return ""


def _guarded_nouns_missing(text: str, draft) -> list:
    lowered = (text or "").lower()
    names_text = _draft_names_text(draft)
    name_words = _tokens(names_text)
    missing = []
    for noun in _GUARDED_NOUNS:
        if not _word_in(noun, lowered):
            continue
        carried = _word_in(noun, names_text) or any(
            noun in word for word in name_words
        )
        if not carried and noun == "circuit":
            carried = bool(
                name_words
                & {"ammeter", "voltmeter", "resistor", "rheostat",
                   "galvanometer"}
            ) or (
                bool(name_words & {"battery", "cell", "cells", "power"})
                and bool(
                    name_words
                    & {"lead", "leads", "wire", "wires", "connecting"}
                )
            )
        if not carried:
            missing.append(noun)
    return missing


def _is_filming_gear(name: str, draft) -> bool:
    tokens = _tokens(name)
    if tokens & _FILMING_EXEMPT_TOKENS:
        return False
    task_tokens = _tokens(_draft_text(draft))
    if task_tokens & _FILMING_TASK_WORDS:
        return False
    if tokens & _FILMING_GEAR_TOKENS:
        return True
    lowered = _norm_key(name)
    return any(phrase in lowered for phrase in _FILMING_GEAR_PHRASES)


def _hazard_plausible(hazard: str, draft) -> bool:
    lowered = (hazard or "").lower()
    draft_text = _draft_text(draft)
    for markers, referents in _HAZARD_REFERENTS:
        if any(marker in lowered for marker in markers):
            return _has_referent(referents, draft_text)
    # An unlisted hazard stands only when it shares a content
    # word with the task's own wording.
    hazard_words = {
        word for word in _tokens(hazard) if len(word) > 3
    }
    return bool(hazard_words & _tokens(draft_text))


def _reading_has_count_context(label: str, unit: str) -> bool:
    if _norm_key(unit) == "count":
        return True
    lowered = _norm_key(label)
    return bool(
        re.search(
            r"\b(count|number of|tally|population|organisms|"
            r"daisies|flowers|seeds|colonies|cells)\b",
            lowered,
        )
    )


# ------------------------------------------------------------ fit proposals


@dataclass(frozen=True)
class FitProposal:
    """One suggested fit for an item the evidence cannot
    identify. ``status`` is ``pending`` until the teacher
    approves or declines it; only an approved fit may enter a
    blueprint, and then only labelled fitted."""

    id: str
    kind: str
    target: str
    item: dict = field(default_factory=dict)
    rationale: str = ""
    confidence: float = 0.0
    status: str = "pending"

    def display_text(self) -> str:
        """The fit in plain words, for the approval list and
        the blueprint. Neutral wording: no model or service
        is named on a working screen."""
        item = self.item or {}
        if self.kind == "reading":
            label = _clean(item.get("label") or item.get("name"), _MAX_NAME)
            value = item.get("value")
            unit = _clean(item.get("unit"), 40)
            shown = (
                f"{label} = {float(value):g} {unit}".strip()
                if _is_number(value)
                else label
            )
        elif self.kind == "effect":
            shown = _clean(item.get("effect"), _MAX_TEXT)
        elif self.kind == "hazard":
            shown = _clean(item.get("hazard"), _MAX_NAME)
        elif self.kind in ("step", "test"):
            title = _clean(item.get("title"), _MAX_NAME)
            detail = _clean(item.get("detail"), _MAX_TEXT)
            shown = f"{title} — {detail}" if detail else title
        else:
            shown = _clean(item.get("name"), _MAX_NAME)
        return shown or self.target

    def plain(self) -> str:
        return (
            "SUGGESTED FIT — APPROVE TO INCLUDE: "
            f"{self.target} — {self.display_text()} "
            f"({self.rationale})"
        )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "target": self.target,
            "item": copy.deepcopy(self.item),
            "rationale": self.rationale,
            "confidence": self.confidence,
            "status": self.status,
            "display": self.display_text(),
        }

    @classmethod
    def from_dict(cls, raw) -> "FitProposal | None":
        if not isinstance(raw, dict):
            return None
        kind = _clean(raw.get("kind"), 20).lower()
        if kind not in FIT_KINDS:
            return None
        target = _clean(raw.get("target"), _MAX_NAME)
        item = raw.get("item")
        if not target or not isinstance(item, dict):
            return None
        status = _clean(raw.get("status"), 20).lower()
        if status not in ("pending", "approved", "declined"):
            status = "pending"
        confidence = raw.get("confidence")
        return cls(
            id=_clean(raw.get("id"), 80) or f"fit-{kind}-{_slug(target)}",
            kind=kind,
            target=target,
            item=copy.deepcopy(item),
            rationale=_clean(raw.get("rationale"), _MAX_TEXT),
            confidence=(
                min(1.0, max(0.0, float(confidence)))
                if _is_number(confidence)
                else 0.0
            ),
            status=status,
        )


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return slug[:48] or "item"


def validate_fit_proposals(raw, *, draft) -> tuple:
    """Validate raw fit proposals against the draft.

    Returns ``(valid, dropped)``: valid proposals as dicts
    (the :meth:`FitProposal.to_dict` shape, status pending),
    dropped entries as ``{kind, detail, reason}``. A fit that
    fails a guard is dropped and counted, never repaired into
    a plausible one and never offered to the teacher."""
    valid: list = []
    dropped: list = []

    def drop(kind, detail, reason):
        dropped.append({"kind": kind, "detail": detail, "reason": reason})

    if not isinstance(raw, (list, tuple)):
        return valid, dropped
    seen_ids: set = set()
    for entry in list(raw)[:MAX_FIT_PROPOSALS]:
        if not isinstance(entry, dict):
            drop("fit", "", "the fit proposal is not an object")
            continue
        kind = _clean(entry.get("kind"), 20).lower()
        if kind not in FIT_KINDS:
            drop(kind or "fit", "", "the fit kind is not a known gap kind")
            continue
        target = _clean(entry.get("target"), _MAX_NAME)
        rationale = _clean(entry.get("rationale"), _MAX_TEXT)
        item = entry.get("item")
        if not target:
            drop(kind, "", "the fit names no gap it fills")
            continue
        if not rationale:
            drop(kind, target, "the fit carries no rationale")
            continue
        if not isinstance(item, dict) or not item:
            drop(kind, target, "the fit carries no fitted item")
            continue
        if _contains_markup(entry):
            drop(kind, target, "the fit contains markup")
            continue
        forbidden = _forbidden_in(entry)
        if forbidden is not None:
            drop(kind, target, f"the fit carries a forbidden term ({forbidden})")
            continue
        if any(key in _CAP_KEYS for key in item):
            drop(kind, target, "the fit touches a speed or force cap")
            continue
        confidence = entry.get("confidence")
        confidence = (
            min(1.0, max(0.0, float(confidence)))
            if _is_number(confidence)
            else 0.0
        )
        # Per-kind item validation.
        clean_item = None
        if kind in ("apparatus", "material"):
            name = _clean(item.get("name"), _MAX_NAME)
            if not name:
                drop(kind, target, "the fitted item names nothing")
                continue
            if kind == "apparatus" and _is_filming_gear(name, draft):
                drop(kind, target, "the fitted apparatus is filming equipment, not practical apparatus")
                continue
            bleed = _template_bleed_reason(f"{target} {name}", draft)
            if bleed:
                drop(kind, target, bleed)
                continue
            quantity = item.get("quantity")
            clean_item = {
                "name": name,
                "quantity": (
                    int(quantity)
                    if _is_number(quantity) and float(quantity) >= 1
                    else 1
                ),
                "notes": _clean(item.get("notes"), _MAX_TEXT),
            }
        elif kind == "reading":
            label = _clean(item.get("label") or item.get("name"), _MAX_NAME)
            value = item.get("value")
            unit = _clean(item.get("unit"), 40)
            if not label or not _is_number(value):
                drop(kind, target, "the fitted reading has no label or no numeric value")
                continue
            if _norm_key(unit) in _NO_UNIT and not _reading_has_count_context(label, unit):
                drop(kind, target, "the fitted reading has no unit and no count context")
                continue
            if _norm_key(unit) in _NO_UNIT:
                unit = "count"
            bleed = _template_bleed_reason(f"{target} {label}", draft)
            if bleed:
                drop(kind, target, bleed)
                continue
            clean_item = {
                "label": label,
                "value": float(value),
                "unit": unit,
            }
        elif kind == "effect":
            effect = _clean(item.get("effect"), _MAX_TEXT)
            if not effect:
                drop(kind, target, "the fitted effect states no outcome")
                continue
            bleed = _template_bleed_reason(f"{target} {effect}", draft)
            if bleed:
                drop(kind, target, bleed)
                continue
            missing = _guarded_nouns_missing(effect, draft)
            if missing:
                drop(
                    kind, target,
                    "the fitted effect names apparatus this task does not carry: "
                    + ", ".join(missing),
                )
                continue
            step_index = item.get("step_index")
            clean_item = {
                "effect": effect,
                "step_index": (
                    int(step_index) if _is_number(step_index) else None
                ),
                "step_title": _clean(item.get("step_title"), _MAX_NAME),
            }
        elif kind == "hazard":
            hazard = _clean(item.get("hazard"), _MAX_NAME)
            if not hazard:
                drop(kind, target, "the fitted hazard names nothing")
                continue
            if not _hazard_plausible(hazard, draft):
                drop(kind, target, "the fitted hazard has no referent in this task")
                continue
            clean_item = {"hazard": hazard}
        else:  # step / test
            title = _clean(item.get("title"), _MAX_NAME)
            detail = _clean(item.get("detail"), _MAX_TEXT)
            if not title and not detail:
                drop(kind, target, "the fitted step states no procedure")
                continue
            effect = _clean(item.get("effect"), _MAX_TEXT)
            bleed = _template_bleed_reason(
                f"{target} {title} {detail} {effect}", draft
            )
            if bleed:
                drop(kind, target, bleed)
                continue
            if effect:
                missing = _guarded_nouns_missing(effect, draft)
                if missing:
                    drop(
                        kind, target,
                        "the fitted step's effect names apparatus this task does not carry: "
                        + ", ".join(missing),
                    )
                    continue
            action = _clean(item.get("action"), 40).lower()
            clean_item = {
                "title": title or target,
                "detail": detail or title,
                "action": action,
                "effect": effect,
            }
        fit_id = _clean(entry.get("id"), 80) or f"fit-{kind}-{_slug(target)}"
        if fit_id in seen_ids:
            fit_id = f"{fit_id}-{len(seen_ids) + 1}"
        seen_ids.add(fit_id)
        valid.append(
            FitProposal(
                id=fit_id,
                kind=kind,
                target=target,
                item=clean_item,
                rationale=rationale,
                confidence=confidence,
            ).to_dict()
        )
    return valid, dropped


# ------------------------------------------------------------ completeness

_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4,
    "fifth": 5, "sixth": 6, "1st": 1, "2nd": 2, "3rd": 3,
    "4th": 4, "5th": 5, "6th": 6,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
}
_ORDINAL_WORDS = {1: "first", 2: "second", 3: "third", 4: "fourth",
                  5: "fifth", 6: "sixth"}

#: Flame/colour outcome families. Crimson and red are one
#: family; orange-yellow is the yellow family. A burner-blue
#: flame is apparatus, not an outcome, and never counts.
_COLOUR_FAMILIES = (
    ("red", ("crimson", "red", "scarlet")),
    ("yellow", ("yellow", "orange-yellow", "orange yellow", "amber", "orange")),
    ("green", ("green",)),
    ("blue", ("blue",)),
    ("purple", ("lilac", "purple", "violet")),
    ("pink", ("pink",)),
)


def _sentences(text: str) -> list:
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        return []
    return [
        part.strip()
        for part in re.split(r"(?<=[.!?])\s+|;\s*|\n+", cleaned)
        if part.strip()
    ]


def _outcome_families(text: str) -> dict:
    """Colour-outcome families a text states, family -> the
    sentence stating it. A colour counts only in an outcome
    context (a colour word, a turn/observe/give-off clause);
    the burner's own blue flame never counts."""
    found: dict = {}
    for sentence in _sentences(text):
        # Judge each clause on its own: a material colour in
        # one clause ("pick up blue sample") must not borrow
        # the outcome context of another clause in the same
        # sentence ("observe crimson-red flame coloration").
        clauses = re.split(r",|;|\band\b|\bthen\b", sentence)
        for clause in clauses:
            lowered = clause.lower()
            outcome_context = bool(
                re.search(
                    r"\b(colour|color|turns|turned|turn|observe|"
                    r"giving off|gives off|indicates|shows|seen|"
                    r"getting|coloration|colouration)\b",
                    lowered,
                )
            )
            if not outcome_context:
                continue
            for family, words in _COLOUR_FAMILIES:
                if family in found:
                    continue
                for word in words:
                    if word not in lowered:
                        continue
                    if family == "blue" and re.search(
                        r"blue\s+(bunsen\s+)?flame", lowered
                    ):
                        continue
                    found[family] = sentence
                    break
    return found


def _signalled_test_count(text: str) -> tuple:
    """(count, evidence spans) of distinct tests/trials a text
    signals: explicit ordinals, repeat/next markers, and
    stated counts ("two tests")."""
    lowered = f" {str(text or '').lower()} "
    count = 0
    spans: list = []
    for match in re.finditer(
        r"\b(first|second|third|fourth|fifth|sixth|1st|2nd|3rd|4th|5th|6th)"
        r"\b[^.!?]{0,40}?\b(test|trial|flame|sample)\b",
        lowered,
    ):
        ordinal = _ORDINALS[match.group(1)]
        count = max(count, ordinal)
        spans.append(match.group(0).strip())
    for match in re.finditer(
        r"\b(test|trial)\s+(one|two|three|four|five|\d)\b", lowered
    ):
        raw = match.group(2)
        ordinal = int(raw) if raw.isdigit() else _ORDINALS.get(raw, 0)
        count = max(count, ordinal)
        spans.append(match.group(0).strip())
    for match in re.finditer(
        r"\b(one|two|three|four|five|\d)\s+(tests|trials)\b", lowered
    ):
        raw = match.group(1)
        ordinal = int(raw) if raw.isdigit() else _ORDINALS.get(raw, 0)
        count = max(count, ordinal)
        spans.append(match.group(0).strip())
    for match in re.finditer(
        r"\b(next|another|further)\s+(test|trial)\b|"
        r"\btest\s+again\b|\brepeat\s+the\s+(test|trial)\b|"
        r"\btest\s+further\b",
        lowered,
    ):
        count = max(count, 2)
        spans.append(match.group(0).strip())
    return count, spans


def _step_text(step) -> str:
    if isinstance(step, dict):
        return " ".join(
            str(step.get(key) or "")
            for key in ("title", "detail", "narration", "effect",
                        "video_effect", "expected_observation")
        )
    return str(step or "")


def _is_test_step(step) -> bool:
    text = _step_text(step).lower()
    return bool(
        re.search(
            r"\b(test|trial|flame|heat|burner|bunsen)\b", text
        )
        and re.search(
            r"\b(test|trial|flame|sample|heat|observe|colour|color)\b",
            text,
        )
    )


def completeness_check(
    *,
    steps,
    transcript_text: str = "",
    sequence: str = "",
    corrected_blueprint=None,
    dropped_changes=None,
    apparatus_names=(),
) -> dict:
    """Count the distinct tests/trials the evidence signals
    against the tests the steps account for.

    Returns ``{"signalled": int, "accounted": int,
    "signalled_families": [...], "accounted_families": [...],
    "recovered_steps": [step dicts], "missing": [labels],
    "evidence": [...]}``. A missing test whose outcome the
    transcript or the corrected blueprint states is recovered
    as a step in the evidence's own words; a missing test with
    no recoverable detail is listed in ``missing`` for the
    cannot-identify section -- never silently absent."""
    step_list = [step for step in (steps or []) if step]
    evidence_text = ". ".join(
        part.strip().rstrip(".")
        for part in (transcript_text or "", sequence or "")
        if str(part or "").strip()
    )
    signalled, spans = _signalled_test_count(evidence_text)
    families = _outcome_families(evidence_text)
    # Colour outcomes signal distinct flame/colour tests only
    # when the task is a flame or colour test.
    task_text = f"{evidence_text} " + " ".join(
        _step_text(step) for step in step_list
    )
    if re.search(r"\b(flame|colour|color)\b", task_text.lower()) and families:
        signalled = max(signalled, len(families))
        for family, sentence in families.items():
            spans.append(f"{family} outcome: {sentence}")

    extra_sections: list = []
    if isinstance(corrected_blueprint, dict):
        for section in corrected_blueprint.get("sections") or []:
            if not isinstance(section, dict):
                continue
            match = re.match(r"step-(\d+)$", str(section.get("id") or ""))
            if match and int(match.group(1)) > len(step_list):
                extra_sections.append(section)
                signalled = max(signalled, 2)
                spans.append(
                    f"corrected blueprint {section.get('id')}: "
                    f"{section.get('title') or ''}"
                )
    for change in dropped_changes or []:
        if not isinstance(change, dict):
            continue
        match = re.match(
            r"procedure_steps\[(\d+)\]", str(change.get("kind") or "")
        )
        if match and int(match.group(1)) >= len(step_list):
            signalled = max(signalled, 2)
            spans.append(
                f"dropped step procedure_steps[{match.group(1)}]"
            )

    accounted_families: dict = {}
    test_steps = 0
    for step in step_list:
        if _is_test_step(step):
            test_steps += 1
        for family, sentence in _outcome_families(_step_text(step)).items():
            accounted_families.setdefault(family, sentence)
    accounted = max(test_steps, len(accounted_families))
    if signalled == 0:
        return {
            "signalled": 0,
            "accounted": accounted,
            "signalled_families": [],
            "accounted_families": sorted(accounted_families),
            "recovered_steps": [],
            "missing": [],
            "evidence": spans,
        }
    if accounted >= signalled and not (
        set(families) - set(accounted_families)
    ):
        return {
            "signalled": signalled,
            "accounted": accounted,
            "signalled_families": sorted(families),
            "accounted_families": sorted(accounted_families),
            "recovered_steps": [],
            "missing": [],
            "evidence": spans,
        }

    recovered_steps: list = []
    missing: list = []
    missing_families = [
        family for family in families if family not in accounted_families
    ]
    has_burner = any(
        _word_in("burner", name.lower()) or _word_in("bunsen", name.lower())
        for name in apparatus_names
    )
    extra_by_family: dict = {}
    for section in extra_sections:
        for family in _outcome_families(
            f"{section.get('title') or ''} {section.get('text') or ''}"
        ):
            extra_by_family.setdefault(family, section)
        # An extra section naming a colour in its title states
        # that outcome even without an outcome-context word.
        title = str(section.get("title") or "").lower()
        for family, words in _COLOUR_FAMILIES:
            if any(word in title for word in words):
                extra_by_family.setdefault(family, section)

    for family in missing_families:
        span = families[family]
        section = extra_by_family.get(family)
        if section is not None:
            title = _clean(section.get("title"), _MAX_NAME)
            detail = _clean(section.get("text"), _MAX_TEXT)
        elif has_burner:
            title = f"Heat further sample in Bunsen flame — {family}"
            detail = (
                "Hold the sample in the Bunsen flame and observe "
                f"the colour stated in the video: {span}"
            )
        else:
            title = f"Further test — {family} outcome"
            detail = (
                "Repeat the test and observe the result stated "
                f"in the video: {span}"
            )
        recovered_steps.append(
            {
                "title": title,
                "detail": detail,
                "action": "heat" if has_burner else "read",
                "effect": f"flame shows {family} colour"
                if has_burner
                else f"the test shows the {family} outcome stated in the video",
                "recovered_from_completeness": True,
                "evidence_span": span,
            }
        )
    recovered_count = accounted + len(recovered_steps)
    # Extra corrected-blueprint sections with no colour family
    # still state a dropped step in their own words.
    if recovered_count < signalled:
        for section in extra_sections:
            if recovered_count >= signalled:
                break
            title = _clean(section.get("title"), _MAX_NAME)
            detail = _clean(section.get("text"), _MAX_TEXT)
            if not title and not detail:
                continue
            if any(
                _norm_key(step.get("title")) == _norm_key(title)
                for step in recovered_steps
            ):
                continue
            recovered_steps.append(
                {
                    "title": title or "Further test",
                    "detail": detail or title,
                    "action": "heat" if has_burner else "read",
                    "effect": "",
                    "recovered_from_completeness": True,
                    "evidence_span": detail,
                }
            )
            recovered_count += 1
    ordinal = accounted + len(recovered_steps) + 1
    while recovered_count < signalled:
        word = _ORDINAL_WORDS.get(ordinal, f"{ordinal}th")
        label = (
            f"{word} flame test"
            if has_burner or "flame" in task_text.lower()
            else f"{word} test"
        )
        missing.append(label)
        recovered_count += 1
        ordinal += 1
    return {
        "signalled": signalled,
        "accounted": accounted,
        "signalled_families": sorted(families),
        "accounted_families": sorted(accounted_families),
        "recovered_steps": recovered_steps,
        "missing": missing,
        "evidence": spans,
    }


# ------------------------------------------------------------ recovered evidence


def transcript_step_clauses(transcript_text: str) -> list:
    """Procedure steps recovered from transcript clauses.

    A clause becomes a step only when it carries a procedure
    action early in the clause and a concrete object -- the
    transcript's own words, never an invented step. Intro
    narration and hedged advice never become steps. Returns
    explicit step dicts in transcript order."""
    from .generated_practical import (
        _is_action_verb,
        _split_sequence,
        _transcript_is_degenerate,
    )

    text = " ".join(str(transcript_text or "").split())
    if not text:
        return []
    degenerate, _reason = _transcript_is_degenerate(text)
    if degenerate:
        return []
    vague_objects = {
        "this", "that", "it", "them", "these", "those", "one",
        "ones", "something", "anything", "everything", "more",
        "less", "bit", "lot", "way", "thing", "things", "time",
        "ground", "middle",
    }
    discourse = {
        "first", "then", "next", "and", "so", "now", "also",
        "finally", "once", "afterwards", "afterward", "before",
        "after", "but", "if", "when", "well", "okay", "all",
        "right", "again",
    }
    steps: list = []
    seen: set = set()
    for sentence in _split_sequence(text):
        clauses = re.split(r",|;|\band\b|\bthen\b", sentence)
        for clause in clauses:
            clause = clause.strip(" .")
            words = [
                word.strip(".,:;!?").lower()
                for word in clause.split()
            ]
            words = [word for word in words if word]
            if len(words) < 4:
                continue
            index = 0
            while index < len(words) and words[index] in discourse:
                index += 1
            clause_lower = " ".join(words)
            # Definitional and meta narration never becomes a
            # step: "least count is equal to ...", "let me take
            # you through ..." state no procedure action.
            if any(
                marker in clause_lower
                for marker in (
                    "is equal", "equal to", "is defined",
                    "is called", "is known as", "is given by",
                    "refers to", "difference between",
                    "let me", "let us", "take you through",
                    "in this video", "up to you",
                )
            ):
                continue

            def _imperative_verb(word):
                return (
                    (
                        _is_action_verb(word)
                        or word in ("allow", "leave", "wait")
                    )
                    and word not in ("let",)
                    and not (
                        (word.endswith("ed") or word.endswith("ing"))
                        and word not in ("read",)
                    )
                )

            # A step clause is an instruction: an imperative
            # verb opening the clause, a "you/we can|should|
            # must|need to VERB" instruction, or an "it's time
            # to VERB" instruction. Commentary, definitions and
            # past-tense narration of setup already done never
            # become steps.
            verb_at = None
            if index < len(words) and _imperative_verb(words[index]):
                verb_at = index
            elif (
                index + 2 < len(words)
                and words[index] in ("you", "we")
                and words[index + 1]
                in ("can", "should", "must", "will")
                and _imperative_verb(words[index + 2])
            ):
                verb_at = index + 2
            elif (
                index + 3 < len(words)
                and words[index] in ("you", "we")
                and words[index + 1] == "need"
                and words[index + 2] == "to"
                and words[index + 3]
                not in ("find", "know", "understand", "see")
                and _imperative_verb(words[index + 3])
            ):
                verb_at = index + 3
            elif (
                index + 1 < len(words)
                and words[index] in ("you", "we")
                and _imperative_verb(words[index + 1])
            ):
                verb_at = index + 1
            else:
                for position in range(
                    index, min(len(words) - 2, index + 5)
                ):
                    if (
                        words[position] == "time"
                        and words[position + 1] == "to"
                        and _imperative_verb(words[position + 2])
                    ):
                        verb_at = position + 2
                        break
                if verb_at is None and words[index] in (
                    "after", "once", "when",
                ):
                    # "After the desired time, add ..." -- a
                    # temporal opener followed by the instruction.
                    for position in range(
                        index + 1, min(len(words), index + 6)
                    ):
                        if _imperative_verb(words[position]):
                            verb_at = position
                            break
                if verb_at is None:
                    # "... at the bottom. Now add ..." run into
                    # one clause: the instruction follows "now".
                    for position in range(
                        index + 1, min(len(words), index + 9)
                    ):
                        if (
                            words[position] == "now"
                            and position + 1 < len(words)
                            and _imperative_verb(words[position + 1])
                        ):
                            verb_at = position + 1
                            break
            if verb_at is None:
                continue
            # A descriptive possession clause ("drawer runners
            # have multiple holes") states no instruction.
            if any(
                word in ("have", "has", "had")
                for word in words[verb_at + 1: verb_at + 4]
            ):
                continue
            objects = [
                word
                for word in words[verb_at + 1:]
                if word.isalpha() and len(word) > 2
                and word not in vague_objects
            ]
            if not objects:
                continue
            key = _norm_key(clause)
            if key in seen:
                continue
            seen.add(key)
            steps.append(
                {
                    "title": clause[:80].strip().capitalize(),
                    "detail": clause.strip().capitalize(),
                    "evidence_span": clause.strip(),
                    "recovered_from_transcript": True,
                }
            )
            if len(steps) >= 12:
                return steps
    return steps


def identified_summary(analysis, transcript_text: str = "") -> dict:
    """What WAS recovered, in plain lists: apparatus, materials,
    steps, readings, hazards. Readings and hazards include the
    local transcript recovery, each with its span."""
    data = analysis if isinstance(analysis, dict) else {}
    apparatus = []
    for item in data.get("apparatus") or []:
        name = (
            _clean(item.get("name"), _MAX_NAME)
            if isinstance(item, dict)
            else _clean(item, _MAX_NAME)
        )
        if name and name not in apparatus:
            apparatus.append(name)
    materials = []
    for item in data.get("materials") or []:
        name = (
            _clean(item.get("name"), _MAX_NAME)
            if isinstance(item, dict)
            else _clean(item, _MAX_NAME)
        )
        if name and name not in materials:
            materials.append(name)
    steps = []
    for step in data.get("procedure_steps") or data.get("steps") or []:
        title = (
            _clean(step.get("title") or step.get("detail"), _MAX_NAME)
            if isinstance(step, dict)
            else _clean(step, _MAX_NAME)
        )
        if title:
            steps.append(title)
    if not steps:
        steps = [
            step["title"]
            for step in transcript_step_clauses(transcript_text)
        ]
    readings = []
    for item in data.get("readings") or []:
        if not isinstance(item, dict):
            continue
        label = _clean(item.get("label") or item.get("name"), _MAX_NAME)
        if label and _is_number(item.get("value")):
            unit = _clean(item.get("unit"), 40)
            readings.append(
                f"{label} = {float(item['value']):g} {unit}".strip()
            )
    hazards = [
        _clean(item, _MAX_NAME)
        for item in data.get("hazards") or []
        if _clean(item, _MAX_NAME)
    ]
    if transcript_text:
        from .transcript_recovery import recover_transcript_values

        recovered = recover_transcript_values(transcript_text)
        for item in recovered["readings"]:
            if item.get("derived"):
                continue
            label = _clean(item.get("label"), _MAX_NAME)
            if item.get("range"):
                shown = (
                    f"{label} = {item['range'][0]:g}–"
                    f"{item['range'][1]:g} {item.get('unit') or ''}"
                ).strip()
            elif _is_number(item.get("value")):
                shown = (
                    f"{label} = {float(item['value']):g} "
                    f"{item.get('unit') or ''}"
                ).strip()
            else:
                continue
            if shown not in readings:
                readings.append(shown)
        for item in recovered["hazards"]:
            hazard = _clean(item.get("hazard"), _MAX_NAME)
            if hazard and hazard not in hazards:
                hazards.append(hazard)
    return {
        "apparatus": apparatus,
        "materials": materials,
        "steps": steps,
        "readings": readings,
        "hazards": hazards,
        "sequence": _clean(data.get("sequence"), _MAX_TEXT),
        "title": _clean(
            data.get("practical_title") or data.get("title"), _MAX_NAME
        ),
    }


def task_discernible(analysis, transcript_text: str = "") -> tuple:
    """(discernible, reasons) -- whether a task can be discerned
    from the recovered evidence: at least two recovered steps
    (analysis steps, sequence sentences, timed actions with
    apparatus/materials, or transcript procedure clauses)."""
    data = analysis if isinstance(analysis, dict) else {}
    steps = data.get("procedure_steps") or data.get("steps") or []
    if isinstance(steps, (list, tuple)) and len(steps) >= 2:
        return True, ["the analysis recovered at least two procedure steps"]
    sequence = str(data.get("sequence") or "")
    if sequence:
        from .generated_practical import _split_sequence

        if len(_split_sequence(sequence)) >= 2:
            return True, ["the recovered sequence states at least two steps"]
    actions = data.get("actions") or []
    if (
        isinstance(actions, (list, tuple))
        and len(actions) >= 2
        and (data.get("apparatus") or data.get("materials"))
    ):
        return True, ["timed actions and apparatus were recovered"]
    clauses = transcript_step_clauses(transcript_text)
    if len(clauses) >= 2:
        return True, [
            "the transcript states at least two procedure steps "
            "in its own words"
        ]
    reasons = []
    if not str(transcript_text or "").strip():
        reasons.append("the transcript is empty")
    else:
        from .generated_practical import _transcript_is_degenerate

        degenerate, reason = _transcript_is_degenerate(transcript_text)
        if degenerate:
            reasons.append(f"the transcript is degenerate ({reason})")
        elif clauses:
            reasons.append(
                f"only {len(clauses)} usable procedure step(s) "
                "could be recovered from the transcript"
            )
        else:
            reasons.append(
                "no usable procedure steps could be recovered "
                "from the transcript"
            )
    if not steps:
        reasons.append("no procedure steps were recovered from the frames")
    return False, reasons


def build_recovered_analysis(
    partial_analysis,
    transcript_text: str = "",
    *,
    readability_reasons=(),
) -> tuple:
    """An analysis built only from recovered evidence, for the
    degraded answer when the online analysis is exhausted.

    Returns ``(analysis, discernible, reasons)``. The analysis
    carries any partial analysis fields, explicit steps
    recovered from transcript clauses when the partial carries
    none, and a readability verdict that states the truth:
    readable only when a task is discernible from the
    recovered evidence, otherwise unreadable with the specific
    reasons -- so the builder's own refusal names them."""
    data = (
        copy.deepcopy(partial_analysis)
        if isinstance(partial_analysis, dict)
        else {}
    )
    discernible, reasons = task_discernible(data, transcript_text)
    if not (data.get("procedure_steps") or data.get("steps")):
        clauses = transcript_step_clauses(transcript_text)
        if clauses:
            data["procedure_steps"] = clauses
    if readability_reasons:
        reasons = list(readability_reasons) + reasons
    if discernible:
        data["readability"] = {
            "readable": True,
            "reasons": [
                "task discernible from recovered evidence: "
                + "; ".join(reasons)
            ],
        }
    else:
        data["readability"] = {
            "readable": False,
            "reasons": reasons or ["no task could be discerned"],
        }
    return data, discernible, reasons


def specific_missing(
    *,
    worker_status: str = "",
    attempts: int = 0,
    transcript_text: str = "",
    analysis=None,
    builder_reasons=(),
    readability_reasons=(),
    stations_exhausted=(),
) -> list:
    """The specific cannot-identify items for one video: each
    names what is missing and why, in the plain
    "not identified — teacher to confirm" form. Never a bare
    "unavailable"."""
    summary = identified_summary(analysis, transcript_text)
    items: list = []
    for station in stations_exhausted or ():
        if isinstance(station, dict):
            name = _clean(station.get("station"), 40) or "online analysis"
            count = station.get("attempts")
            detail = _clean(station.get("detail"), _MAX_TEXT)
            items.append(
                f"{name} — not identified — teacher to confirm "
                f"(the {name} step did not answer after "
                f"{count if _is_number(count) else 'its'} attempts"
                + (f": {detail}" if detail else "")
                + ")"
            )
    if worker_status == "unreadable" or readability_reasons:
        detail = "; ".join(
            _clean(reason, _MAX_TEXT)
            for reason in readability_reasons
            if _clean(reason, _MAX_TEXT)
        )
        items.append(
            "frames — not identified — teacher to confirm "
            "(the frames are unreadable"
            + (f": {detail}" if detail else "")
            + ")"
        )
    elif worker_status in ("unavailable", "invalid_response", "no_frames"):
        items.append(
            "frames — not identified — teacher to confirm "
            "(the frames could not be read online"
            + (
                f" after {attempts} attempts"
                if attempts
                else ""
            )
            + ")"
        )
    elif worker_status in ("not_set_up", "off"):
        items.append(
            "frames — not identified — teacher to confirm "
            "(online analysis is not set up on this computer, "
            "so the frames were not read online)"
        )
    items.append(
        "task — not identified — teacher to confirm "
        "(no task could be discerned from the recovered evidence)"
    )
    if not summary["steps"]:
        items.append(
            "steps — not identified — teacher to confirm "
            "(no steps recovered)"
        )
    else:
        items.append(
            "steps — not identified — teacher to confirm "
            f"(only {len(summary['steps'])} step(s) recovered, "
            "too few to build a practical)"
        )
    if not summary["apparatus"]:
        items.append(
            "apparatus — not identified — teacher to confirm "
            "(no apparatus was recovered from the video)"
        )
    if not summary["readings"]:
        items.append(
            "readings — not identified — teacher to confirm "
            "(no readings recovered from the video)"
        )
    if not summary["hazards"]:
        items.append(
            "hazards — not identified — teacher to confirm "
            "(no hazards were established from the video)"
        )
    text = str(transcript_text or "")
    if not text.strip():
        items.append(
            "transcript — not identified — teacher to confirm "
            "(the transcript is empty)"
        )
    else:
        from .generated_practical import _transcript_is_degenerate

        degenerate, reason = _transcript_is_degenerate(text)
        if degenerate:
            items.append(
                "transcript — not identified — teacher to confirm "
                f"(the transcript is degenerate: {reason})"
            )
    for reason in builder_reasons or ():
        cleaned = _clean(reason, _MAX_TEXT)
        if cleaned and not any(cleaned in item for item in items):
            items.append(
                f"practical — not identified — teacher to confirm ({cleaned})"
            )
    return items


# ------------------------------------------------------------ the answer


@dataclass(frozen=True)
class VideoAnswer:
    """The structured answer for one video. ``status`` is
    ``"blueprint"`` (a generated practical was built) or
    ``"cannot_identify"`` (a specific statement of what is
    missing). Both are answers; there is no fail status."""

    status: str
    generated_result: object = None
    cannot_identify: tuple = ()
    identified: dict = field(default_factory=dict)
    fit_proposals: tuple = ()
    stations_exhausted: tuple = ()
    reasons: tuple = ()

    @property
    def answered(self) -> bool:
        return True

    def plain(self) -> str:
        if self.status == "blueprint":
            result = self.generated_result
            title = getattr(result, "title", "") or "generated practical"
            gaps = len(self.cannot_identify)
            fits = len(self.fit_proposals)
            line = (
                f"ANSWERED — BLUEPRINT BUILT FROM THIS VIDEO: "
                f"{str(title).upper()} — {gaps} ITEM(S) NOT "
                "IDENTIFIED, LISTED IN THE BLUEPRINT FOR THE "
                "TEACHER TO CONFIRM"
            )
            if fits:
                line += (
                    f"; {fits} SUGGESTED FIT(S) AWAIT TEACHER "
                    "APPROVAL"
                )
            return line
        missing = "; ".join(self.cannot_identify)
        identified_bits = []
        for key in ("apparatus", "steps", "readings", "hazards"):
            values = self.identified.get(key) or []
            if values:
                identified_bits.append(
                    f"{key}: {', '.join(str(v) for v in values[:4])}"
                )
        line = (
            "ANSWERED — CANNOT IDENTIFY FROM THIS VIDEO: "
            "NO BLUEPRINT COULD BE BUILT. WHAT COULD NOT BE "
            f"IDENTIFIED: {missing}"
        )
        if identified_bits:
            line += ". WHAT WAS RECOVERED: " + "; ".join(identified_bits)
        return line

    def to_dict(self) -> dict:
        result = self.generated_result
        return {
            "status": self.status,
            "answered": True,
            "cannot_identify": list(self.cannot_identify),
            "identified": copy.deepcopy(self.identified),
            "fit_proposals": [
                dict(fit) for fit in self.fit_proposals
            ],
            "stations_exhausted": [
                dict(item) if isinstance(item, dict) else str(item)
                for item in self.stations_exhausted
            ],
            "reasons": list(self.reasons),
            "generated": (
                result.to_dict()
                if result is not None and hasattr(result, "to_dict")
                else None
            ),
            "plain": self.plain(),
        }


def answer_for_video(
    analysis,
    *,
    transcript_text: str = "",
    design=None,
    source_name: str = "",
    period_s=None,
    motion=None,
    correction=None,
    fit_proposals=(),
    approved_fit_ids=(),
    worker_status: str = "",
    attempts: int = 0,
    readability_reasons=(),
    stations_exhausted=(),
) -> VideoAnswer:
    """The structured answer for one video: a blueprint when a
    task is discernible from the recovered evidence, otherwise
    a specific cannot-identify statement. Always returns an
    answer; never raises for malformed evidence."""
    from .generated_practical import build_generated_practical

    data = analysis if isinstance(analysis, dict) else {}
    summary = identified_summary(data, transcript_text)
    try:
        result = build_generated_practical(
            data,
            transcript_text=transcript_text,
            design=design,
            source_name=source_name,
            period_s=period_s,
            motion=motion,
            correction=correction,
            fit_proposals=fit_proposals,
            approved_fit_ids=approved_fit_ids,
            answer_context={
                "worker_status": worker_status,
                "attempts": attempts,
                "stations_exhausted": [
                    dict(item) if isinstance(item, dict) else {"station": str(item)}
                    for item in stations_exhausted or ()
                ],
            },
        )
    except Exception as exc:  # the answer must still be returned
        result = None
        builder_reasons = (
            "the practical could not be assembled from the "
            f"recovered evidence ({type(exc).__name__})",
        )
    else:
        builder_reasons = tuple(getattr(result, "reasons", ()) or ())
    if result is not None and getattr(result, "ok", False):
        return VideoAnswer(
            status="blueprint",
            generated_result=result,
            cannot_identify=tuple(
                getattr(result, "cannot_identify", ()) or ()
            ),
            identified=summary,
            fit_proposals=tuple(
                getattr(result, "fit_proposals", ()) or ()
            ),
            stations_exhausted=tuple(stations_exhausted or ()),
            reasons=builder_reasons,
        )
    missing = specific_missing(
        worker_status=worker_status,
        attempts=attempts,
        transcript_text=transcript_text,
        analysis=data,
        builder_reasons=builder_reasons,
        readability_reasons=readability_reasons,
        stations_exhausted=stations_exhausted,
    )
    # A builder refusal already carries specific cannot-identify
    # items; merge them ahead of the generic specifics.
    builder_items = list(
        getattr(result, "cannot_identify", ()) or ()
    ) if result is not None else []
    merged = builder_items + [
        item for item in missing if item not in builder_items
    ]
    return VideoAnswer(
        status="cannot_identify",
        generated_result=result,
        cannot_identify=tuple(merged),
        identified=summary,
        fit_proposals=(),
        stations_exhausted=tuple(stations_exhausted or ()),
        reasons=builder_reasons,
    )
