"""Local transcript recovery: readings and hazards stated in
plain words (2026-12-11 sweep fix, patterns 5+7).

The 100-video sweep found readings almost never recovered (0 in
40 videos across batches 02/03/06/07) and hazards "not
established" despite knives, hot oil, mains, a legible Li-ion
warning, boiling water and drills -- even though the transcripts
and on-screen text state the numbers and the hazards plainly
(s21 165/180/160 degF; s23 100 degC + a three-minute brew; s72
45 deg / 2.5 m / 1 m / 3.5 m; s76 a six-inch depth).

This module is LOCAL and DETERMINISTIC: it scans transcript
text (and any on-screen-text / narration strings the analysis
already carries) for plain stated numbers with units and for
visible hazard keywords. It NEVER invents: every extracted item
carries its source span -- the matched text, verbatim -- and a
``source`` naming which text it came from. A bare number with
no unit and no counted noun (a machine display showing
``1 / 2.5 / 0``) is NOT a reading and is never extracted.

Readings extracted:

- temperatures (degC / degF, including word numbers: "a hundred
  degree Celsius" is 100 degC),
- times (s / min / h, including ranges such as "5-6 s" and word
  numbers such as "three minutes"),
- angles (deg, including "forty-five degrees"),
- counts, but ONLY a number next to a counted noun ("6 daisies",
  "seven daisies") or a count label ("population 6") -- a bare
  count with no noun is not a reading. A count is a legitimate
  unitless reading: it is labelled with the unit ``"count"``
  and its counted noun, never refused for having no physical
  unit. A count the narration calls a mean / average is
  labelled a mean count and marked derived -- a worked result,
  never a plain reading,
- lengths (m / cm / mm / inch, including "six inches" and
  "6-inch"), masses (g / kg), volumes (cup / ml / L),
  forces / voltages / currents (N / V / A) and magnifications
  (``10X``, ``10->40X``),
- ranges preserved as ranges (``10->40X``, ``0.5-2.5 N``,
  ``50-200 g``) and number lists sharing one unit
  (``165/180/160 degF``) expanded to one reading per number.

Speeds / dial settings are extracted ONLY when an explicit
scale is stated ("speed 1->10"); a lone dial number is not.

Hazards are a keyword map from visible / stated hazards
(sharp knife or blade, hot oil, boiling water or steam, mains
electricity, Li-ion battery fire warning, power drill,
chemicals, dye, car on a jack, hot wax, hot coals, gas burner,
electric shock). Each hazard carries the matched span as
evidence. When a match exists the hazard is listed -- never
"not established".

Nothing here is a measurement: a recovered reading is a number
the video STATED, attributed to its span, for the teacher to
confirm against the video. It never becomes a measured row on
its own.
"""

from __future__ import annotations

import re

__all__ = [
    "HAZARD_KEYWORDS",
    "recover_from_text",
    "recover_transcript_values",
]

#: Sources a recovered item may claim. ``"transcript"`` is the
#: narration transcript; anything else is the label the caller
#: gave the extra text (e.g. ``"on-screen text"``).
TRANSCRIPT_SOURCE = "transcript"

# ------------------------------------------------------------- word numbers

#: Word numbers the extractor understands ("a hundred degree
#: Celsius", "three minutes", "seven daisies"). Only exact
#: stated numbers -- "a couple" and "about a minute" are vague
#: and are deliberately NOT numbers here.
_WORD_NUMBERS: dict[str, float] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
}

_WORD_NUMBER_ALTERNATION = (
    r"(?:a\s+hundred|one\s+hundred|hundred|one|two|three|four|"
    r"five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
    r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
)


def _word_number(text: str) -> float | None:
    """The value of a word number ("three" -> 3, "a hundred" ->
    100), or None."""
    cleaned = " ".join(text.lower().split())
    if cleaned in ("a hundred", "one hundred", "hundred"):
        return 100.0
    return _WORD_NUMBERS.get(cleaned)


# ------------------------------------------------------------- units

#: Canonical unit -> (unit shown, kind). Matched unit text is
#: looked up here after lower-casing and whitespace collapsing.
#: A bare degree sign with no C/F is an ANGLE, not a
#: temperature: "45 deg" is a clinometer angle, "45 degC" is a
#: temperature.
_UNIT_TABLE: dict[str, tuple[str, str]] = {
    "°c": ("°C", "temperature"),
    "celsius": ("°C", "temperature"),
    "degrees celsius": ("°C", "temperature"),
    "degree celsius": ("°C", "temperature"),
    "°f": ("°F", "temperature"),
    "fahrenheit": ("°F", "temperature"),
    "degrees fahrenheit": ("°F", "temperature"),
    "degree fahrenheit": ("°F", "temperature"),
    "°": ("°", "angle"),
    "degrees": ("°", "angle"),
    "degree": ("°", "angle"),
    "s": ("s", "time"),
    "sec": ("s", "time"),
    "secs": ("s", "time"),
    "second": ("s", "time"),
    "seconds": ("s", "time"),
    "min": ("min", "time"),
    "mins": ("min", "time"),
    "minute": ("min", "time"),
    "minutes": ("min", "time"),
    "h": ("h", "time"),
    "hr": ("h", "time"),
    "hrs": ("h", "time"),
    "hour": ("h", "time"),
    "hours": ("h", "time"),
    "m": ("m", "length"),
    "meter": ("m", "length"),
    "meters": ("m", "length"),
    "metre": ("m", "length"),
    "metres": ("m", "length"),
    "cm": ("cm", "length"),
    "centimeter": ("cm", "length"),
    "centimeters": ("cm", "length"),
    "centimetre": ("cm", "length"),
    "centimetres": ("cm", "length"),
    "mm": ("mm", "length"),
    "millimeter": ("mm", "length"),
    "millimeters": ("mm", "length"),
    "millimetre": ("mm", "length"),
    "millimetres": ("mm", "length"),
    "inch": ("inch", "length"),
    "inches": ("inch", "length"),
    "g": ("g", "mass"),
    "gram": ("g", "mass"),
    "grams": ("g", "mass"),
    "kg": ("kg", "mass"),
    "kilogram": ("kg", "mass"),
    "kilograms": ("kg", "mass"),
    "ml": ("ml", "volume"),
    "milliliter": ("ml", "volume"),
    "milliliters": ("ml", "volume"),
    "millilitre": ("ml", "volume"),
    "millilitres": ("ml", "volume"),
    "l": ("L", "volume"),
    "liter": ("L", "volume"),
    "liters": ("L", "volume"),
    "litre": ("L", "volume"),
    "litres": ("L", "volume"),
    "cup": ("cup", "volume"),
    "cups": ("cup", "volume"),
    "n": ("N", "force"),
    "newton": ("N", "force"),
    "newtons": ("N", "force"),
    "v": ("V", "voltage"),
    "volt": ("V", "voltage"),
    "volts": ("V", "voltage"),
    "a": ("A", "current"),
    "amp": ("A", "current"),
    "amps": ("A", "current"),
    "x": ("X", "magnification"),
}

#: The unit alternation for the number patterns, longest first
#: so "min" wins over "m" and "degrees Celsius" wins over
#: "degrees". Single-letter units are case-sensitive in the
#: pattern (``5 A`` is a current, ``5 a`` is not a unit); word
#: units match case-insensitively.
_UNIT_ALTERNATION = (
    r"(?:°C|°F|°|(?i:degrees\s+celsius|degree\s+celsius|"
    r"degrees\s+fahrenheit|degree\s+fahrenheit|celsius|"
    r"fahrenheit|degrees?|seconds?|minutes?|hours?|meters?|"
    r"metres?|centimeters?|centimetres?|millimeters?|"
    r"millimetres?|inches?|grams?|kilograms?|milliliters?|"
    r"millilitres?|liters?|litres?|cups?|secs?|mins?|hrs?|"
    r"newtons?|volts?|amps?|cm|mm|ml|kg|min)|[AVNXL]|[mshg])"
)

_NUMBER = r"\d+(?:\.\d+)?"
_RANGE_SEP = r"(?:\u2013|\u2014|-|\u2192|->|\s+to\s+)"
_LIST_SEP = r"(?:\s*[/,]\s*)"

#: Nouns a bare number may count ("6 daisies"). A number with
#: no unit and none of these nouns is NOT a reading -- that is
#: what keeps a machine display ("1 / 2.5 / 0") out.
_COUNT_NOUNS = (
    r"daisies|daisy|flowers?|organisms?|individuals?|plants?|"
    r"seeds?|quadrats?|items?|pieces?|chicks?|eggs?|cells?|"
    r"colonies|colony|snails?|worms?|insects?|trees?|"
    r"seedlings?|sprouts?|leaves|leaf"
)

#: Labels that name a count outright ("population 6", "count:
#: 6", "tally 6"): the number after one of these is a count
#: reading even when no counted noun stands beside it. The
#: bare labels are "population" / "tally" only -- "count"
#: alone is usually the verb ("we count 6 daisies", already
#: covered by the counted-noun pattern), so it needs a
#: separator ("count: 6", "count is 6"). A bare number with
#: neither a counted noun nor one of these labels is still
#: not a reading.
_COUNT_LABELS_BARE = r"population|tally"
_COUNT_LABELS_SEPARATED = r"count|total\s+count|number\s+counted"


def _canonical_unit(matched: str) -> tuple[str, str] | None:
    """The (unit, kind) for matched unit text, or None."""
    key = " ".join(matched.lower().split())
    if key in _UNIT_TABLE:
        return _UNIT_TABLE[key]
    # Single-letter units matched case-sensitively: only the
    # uppercase spelling counts ("5 A", not "5 a").
    if matched in ("A", "V", "N", "X", "L"):
        return _UNIT_TABLE[matched.lower()]
    return None


def _number_value(text: str) -> float:
    return float(text)


# ------------------------------------------------------------- readings


def _reading(
    *,
    label: str,
    kind: str,
    value: float | None,
    unit: str,
    span: str,
    source: str,
    range_values: tuple[float, float] | None = None,
    derived: bool = False,
) -> dict:
    item = {
        "label": label,
        "kind": kind,
        "value": value,
        "unit": unit,
        "range": (
            [range_values[0], range_values[1]]
            if range_values is not None
            else None
        ),
        "span": span,
        "source": source,
    }
    if derived:
        # A worked result the narration itself calls a mean /
        # average: carried as derived, never as a plain reading.
        item["derived"] = True
    return item


def _sentence_before(text: str, start: int) -> str:
    """The text of the sentence containing ``start``, up to
    ``start`` -- the context a count is stated in (a mean is
    named in the same sentence: "find a mean average ...
    this is seven daisies")."""
    boundary = max(
        text.rfind(".", 0, start),
        text.rfind("!", 0, start),
        text.rfind("?", 0, start),
        text.rfind("\n", 0, start),
    )
    return text[boundary + 1:start]


def _is_mean_context(text: str, start: int) -> bool:
    """True when the sentence states a mean / average before
    the number at ``start``."""
    return bool(
        re.search(
            r"\b(mean|average)\b",
            _sentence_before(text, start),
            re.IGNORECASE,
        )
    )


def _scan_readings(text: str, source: str) -> list[dict]:
    """All readings stated in ``text``, in text order, with
    overlaps resolved in favour of the earliest, longest
    match (a range claims its numbers before the single-number
    pattern can claim one of them)."""
    candidates: list[tuple[int, int, int, list[dict]]] = []

    def add(start: int, end: int, priority: int, item: dict) -> None:
        candidates.append((start, end, priority, [item]))

    def add_many(start: int, end: int, priority: int, items: list[dict]) -> None:
        if items:
            candidates.append((start, end, priority, items))

    # 1. Ranges with a unit: "5-6 s", "180-190 degF",
    #    "0.5-2.5 N", "50-200 g", "10->40X".
    range_pattern = re.compile(
        rf"(?P<lo>{_NUMBER})\s*{_RANGE_SEP}\s*"
        rf"(?P<hi>{_NUMBER})\s*(?P<unit>{_UNIT_ALTERNATION})"
    )
    for match in range_pattern.finditer(text):
        unit = _canonical_unit(match.group("unit"))
        if unit is None:
            continue
        shown, kind = unit
        lo = _number_value(match.group("lo"))
        hi = _number_value(match.group("hi"))
        add(
            match.start(),
            match.end(),
            1,
            _reading(
                label=f"{kind} range",
                kind=kind,
                value=None,
                unit=shown,
                span=match.group(0),
                source=source,
                range_values=(lo, hi),
            ),
        )

    # 2. Number lists sharing one unit: "165/180/160 degF" --
    #    one reading per number, each carrying the whole list
    #    as its source span.
    list_pattern = re.compile(
        rf"(?P<nums>{_NUMBER}(?:{_LIST_SEP}{_NUMBER})+)"
        rf"\s*(?P<unit>{_UNIT_ALTERNATION})"
    )
    for match in list_pattern.finditer(text):
        unit = _canonical_unit(match.group("unit"))
        if unit is None:
            continue
        shown, kind = unit
        add_many(
            match.start(),
            match.end(),
            2,
            [
                _reading(
                    label=kind,
                    kind=kind,
                    value=_number_value(number),
                    unit=shown,
                    span=match.group(0),
                    source=source,
                )
                for number in re.findall(_NUMBER, match.group("nums"))
            ],
        )

    # 3. A single number with a unit: "100 degC", "90 s",
    #    "45 deg", "6-inch", "10X", "3.5 m".
    single_pattern = re.compile(
        rf"(?P<num>{_NUMBER})\s*-?\s*(?P<unit>{_UNIT_ALTERNATION})"
        r"(?![A-Za-z])"
    )
    for match in single_pattern.finditer(text):
        if re.search(
            r"\bnearest\s*$",
            text[max(0, match.start() - 30):match.start()],
            re.IGNORECASE,
        ):
            # "to the nearest 0.1 milliliters" states a
            # precision, not a reading value.
            continue
        unit = _canonical_unit(match.group("unit"))
        if unit is None:
            continue
        shown, kind = unit
        add(
            match.start(),
            match.end(),
            3,
            _reading(
                label=kind,
                kind=kind,
                value=_number_value(match.group("num")),
                unit=shown,
                span=match.group(0),
                source=source,
            ),
        )

    # 4. A word number with a unit word: "a hundred degree
    #    Celsius", "three minutes", "six inches", "ten degrees".
    word_pattern = re.compile(
        rf"(?P<word>{_WORD_NUMBER_ALTERNATION})\s+"
        rf"(?P<unit>(?i:degrees?\s+celsius|degrees?\s+fahrenheit|"
        r"celsius|fahrenheit|degrees?|seconds?|minutes?|hours?|"
        r"meters?|metres?|centimeters?|centimetres?|"
        r"millimeters?|millimetres?|inches?|grams?|kilograms?|"
        r"milliliters?|millilitres?|liters?|litres?|cups?))",
        re.IGNORECASE,
    )
    for match in word_pattern.finditer(text):
        value = _word_number(match.group("word"))
        unit = _canonical_unit(match.group("unit"))
        if value is None or unit is None:
            continue
        shown, kind = unit
        add(
            match.start(),
            match.end(),
            4,
            _reading(
                label=kind,
                kind=kind,
                value=value,
                unit=shown,
                span=match.group(0),
                source=source,
            ),
        )

    # 4b. Areas: "one meter squared", "1 m2" spelled out as
    #     "square metres" -- an area, not a length. Claimed
    #     before the single-number length pattern can take the
    #     "meter" half of it.
    area_pattern = re.compile(
        rf"(?P<num>{_NUMBER}|{_WORD_NUMBER_ALTERNATION})\s+"
        r"(?:(?i:meters?|metres?)\s+squared|square\s+"
        r"(?i:meters?|metres?|centimeters?|centimetres?))"
        r"\b",
        re.IGNORECASE,
    )
    for match in area_pattern.finditer(text):
        raw = match.group("num")
        value = (
            _number_value(raw)
            if re.fullmatch(_NUMBER, raw)
            else _word_number(raw)
        )
        if value is None:
            continue
        add(
            match.start(),
            match.end(),
            3,
            _reading(
                label="area",
                kind="area",
                value=value,
                unit="m²",
                span=match.group(0),
                source=source,
            ),
        )

    # 5. Counts: a number next to a counted noun -- "6 daisies",
    #    "seven daisies" -- or after a count label --
    #    "population 6". A bare number with no noun and no
    #    count label is not a reading (see the module
    #    docstring). A count is labelled with the unit
    #    "count": it is a legitimate unitless reading, never
    #    refused for having no physical unit. A count the
    #    sentence calls a mean / average is labelled a mean
    #    count and marked derived.
    count_pattern = re.compile(
        rf"(?P<num>{_NUMBER}|{_WORD_NUMBER_ALTERNATION})\s+"
        rf"(?P<noun>{_COUNT_NOUNS})\b",
        re.IGNORECASE,
    )
    for match in count_pattern.finditer(text):
        raw = match.group("num")
        value = (
            _number_value(raw)
            if re.fullmatch(_NUMBER, raw)
            else _word_number(raw)
        )
        if value is None:
            continue
        noun = match.group("noun").lower()
        mean = _is_mean_context(text, match.start())
        add(
            match.start(),
            match.end(),
            5,
            _reading(
                label=(
                    f"mean count of {noun}" if mean
                    else f"count of {noun}"
                ),
                kind="count",
                value=value,
                unit="count",
                span=match.group(0),
                source=source,
                derived=mean,
            ),
        )

    count_label_pattern = re.compile(
        rf"\b(?P<label>{_COUNT_LABELS_BARE})\b\s*(?::|=|is|was|of)?\s*"
        rf"(?P<num>{_NUMBER})\b"
        rf"|\b(?P<label2>{_COUNT_LABELS_SEPARATED})\b\s*"
        rf"(?::|=|is|was|of)\s*(?P<num2>{_NUMBER})\b",
        re.IGNORECASE,
    )
    for match in count_label_pattern.finditer(text):
        label_word = " ".join(
            (match.group("label") or match.group("label2")).lower().split()
        )
        number = match.group("num") or match.group("num2")
        mean = _is_mean_context(text, match.start())
        add(
            match.start(),
            match.end(),
            5,
            _reading(
                label=(
                    f"mean {label_word}" if mean else label_word
                ),
                kind="count",
                value=_number_value(number),
                unit="count",
                span=match.group(0),
                source=source,
                derived=mean,
            ),
        )

    # 6. A speed / dial setting on an explicit scale:
    #    "speed 1->10". A lone dial number is not a reading.
    speed_pattern = re.compile(
        rf"\bspeed\s*(?P<lo>{_NUMBER})\s*{_RANGE_SEP}\s*"
        rf"(?P<hi>{_NUMBER})\b",
        re.IGNORECASE,
    )
    for match in speed_pattern.finditer(text):
        add(
            match.start(),
            match.end(),
            6,
            _reading(
                label="speed setting range",
                kind="setting",
                value=None,
                unit="",
                span=match.group(0),
                source=source,
                range_values=(
                    _number_value(match.group("lo")),
                    _number_value(match.group("hi")),
                ),
            ),
        )

    # Resolve overlaps: earliest start wins; on a tie the
    # higher-priority (lower number), then longest, match wins.
    # A candidate may carry several items (a number list sharing
    # one unit expands to one reading per number) -- they share
    # one span and are accepted together.
    candidates.sort(key=lambda item: (item[0], item[2], -(item[1] - item[0])))
    accepted: list[tuple[int, dict]] = []
    claimed: list[tuple[int, int]] = []
    for start, end, _priority, items in candidates:
        if any(start < other_end and end > other_start for other_start, other_end in claimed):
            continue
        claimed.append((start, end))
        for item in items:
            accepted.append((start, item))
    accepted.sort(key=lambda pair: pair[0])

    # De-duplicate identical readings (the same stated number
    # twice -- s23 states 100 degC twice): keep the first span.
    seen: set[tuple] = set()
    unique: list[dict] = []
    for _start, item in accepted:
        key = (
            item["kind"],
            item["label"],
            item["value"],
            item["unit"],
            tuple(item["range"]) if item["range"] is not None else None,
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


# ------------------------------------------------------------- hazards

#: (pattern, hazard label). The label is the hazard in plain
#: words; the matched span is the evidence. Order is the
#: reporting order; a hazard is listed once per text even when
#: mentioned twice.
HAZARD_KEYWORDS: tuple[tuple[str, str], ...] = (
    (r"\bsharp\s+(?:knife|blade)\b|\bknife\b|\brazor\s+blade\b",
     "sharp knife or blade"),
    (r"\bhot\s+oil\b", "hot oil"),
    (r"\bboiling\s+water\b|\bboil(?:ing|ed)?\s+(?:the\s+)?water\b|\bsteam\b",
     "boiling water or steam"),
    (r"\bmains\s+(?:electricity|power)\b|\blive\s+wires?\b|\bmains\b",
     "mains electricity"),
    (r"\blithium[\s\-]?ion\b|\bli[\s\-]?ion\b|"
     r"\bbattery\s+(?:fire|warning)\b|\bdo\s+not\s+puncture\b",
     "lithium-ion battery fire warning"),
    (r"\bpower\s+drill\b|\bdrill\b", "power drill"),
    (r"\bchemicals?\b", "chemicals"),
    (r"\bdye\b", "dye"),
    (r"\bcar\s+jack\b|\bjack(?:ed|s)?\s+up\b|\bcar\s+(?:falls?|falling)\b",
     "car on a jack — falling risk"),
    (r"\bhot\s+wax\b", "hot wax"),
    (r"\bhot\s+coals?\b", "hot coals"),
    (r"\bgas\s+burner\b|\blit\s+(?:gas\s+)?burner\b|\bnaked\s+flame\b",
     "gas burner or naked flame"),
    (r"\bhigh\s+voltage\b|\belectric\s+shock\b",
     "electric shock risk"),
)

_HAZARD_PATTERNS: tuple[tuple[re.Pattern, str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), label)
    for pattern, label in HAZARD_KEYWORDS
)


def _scan_hazards(text: str, source: str) -> list[dict]:
    """Hazards named in ``text``: one entry per hazard label,
    carrying the first matched span as evidence. An empty list
    means no hazard was stated -- never "not established" when
    a match exists."""
    found: list[dict] = []
    seen: set[str] = set()
    for pattern, label in _HAZARD_PATTERNS:
        match = pattern.search(text)
        if match is None or label in seen:
            continue
        seen.add(label)
        found.append(
            {
                "hazard": label,
                "evidence": match.group(0),
                "source": source,
            }
        )
    return found


# ------------------------------------------------------------- entry points


def _extra_texts(extra_texts) -> list[tuple[str, str]]:
    """Normalise ``extra_texts`` to (source, text) pairs: a
    bare string is additional text, a (source, text) pair
    keeps its label, a dict takes ``source`` / ``text``."""
    pairs: list[tuple[str, str]] = []
    for item in extra_texts or ():
        if isinstance(item, str):
            pairs.append(("additional text", item))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            pairs.append((str(item[0]), str(item[1])))
        elif isinstance(item, dict):
            pairs.append(
                (
                    str(item.get("source", "additional text")),
                    str(item.get("text", "")),
                )
            )
    return pairs


def recover_from_text(text, *, source: str = TRANSCRIPT_SOURCE) -> dict:
    """Readings and hazards stated in one text: ``{"readings":
    [...], "hazards": [...]}``. Every item carries its source
    span (``span`` for a reading, ``evidence`` for a hazard)
    and its ``source``. An empty text recovers nothing."""
    if not isinstance(text, str) or not text.strip():
        return {"readings": [], "hazards": []}
    return {
        "readings": _scan_readings(text, source),
        "hazards": _scan_hazards(text, source),
    }


def recover_transcript_values(transcript="", extra_texts=None) -> dict:
    """Readings and hazards stated across the narration
    transcript plus any extra texts the analysis already
    carries (on-screen text, narration strings).

    ``transcript`` is the narration text (source
    ``"transcript"``). ``extra_texts`` is an iterable of bare
    strings (source ``"additional text"``), ``(source, text)``
    pairs, or ``{"source": ..., "text": ...}`` dicts -- pass
    on-screen text as ``("on-screen text", ...)``. Identical
    readings stated in two sources are kept once, under the
    first source that stated them; hazards are kept once per
    label. Nothing is invented: a number with no unit and no
    counted noun recovers nothing, and a text naming no hazard
    yields no hazards.
    """
    readings: list[dict] = []
    hazards: list[dict] = []
    seen_readings: set[tuple] = set()
    seen_hazards: set[str] = set()

    def merge(found: dict) -> None:
        for item in found["readings"]:
            key = (
                item["kind"],
                item["label"],
                item["value"],
                item["unit"],
                tuple(item["range"]) if item["range"] is not None else None,
            )
            if key in seen_readings:
                continue
            seen_readings.add(key)
            readings.append(item)
        for item in found["hazards"]:
            if item["hazard"] in seen_hazards:
                continue
            seen_hazards.add(item["hazard"])
            hazards.append(item)

    merge(recover_from_text(transcript, source=TRANSCRIPT_SOURCE))
    for source, text in _extra_texts(extra_texts):
        merge(recover_from_text(text, source=source))
    return {"readings": readings, "hazards": hazards}
