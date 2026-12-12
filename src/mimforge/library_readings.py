"""Video readings carried into a library practical.

When a video is identified at HIGH confidence as a library
practical, the library template supplies the method -- but
the video's own readings are the readings of record for
that video. Substituting the template must never replace
them with the template's worked-example values, and the
template's values must never be presented as recovered
from, or verified by, the video: a template worked result
is template arithmetic over assumed values.

This module is the carry-over: it collects the readings the
video analysis actually recovered (the station's readings,
quantities with values, and the local transcript recovery
with its source spans), applies the same honesty rules as
the generated path (a bare unitless display number naming
no quantity is not a reading; a genuine count is labelled
as a count; a mean is derived, never plain), and attaches
them to a copy of the library template data as
``video_readings`` -- rendered by the blueprint as the
readings of record, beside the template's worked example
labelled as assumed template values.

Nothing is invented: a reading appears only when the
analysis or the transcript actually carries it, with its
label, value, unit and source (and its transcript span
when it came from the narration).
"""

from __future__ import annotations

import copy
import math
import re
from typing import Any, Optional

from .generated_practical import (
    _derived_reading_kind,
    _is_bare_display_reading,
    _is_count_reading,
    _name_has_count_context,
    _same_quantity,
)
from .transcript_recovery import recover_transcript_values

__all__ = [
    "TEMPLATE_VALUES_LABEL",
    "VIDEO_READINGS_LABEL",
    "apply_video_readings",
    "video_readings_from_analysis",
]

#: Heading for the carried readings: they are what the video
#: itself showed or stated.
VIDEO_READINGS_LABEL = "READINGS RECOVERED FROM THIS VIDEO"

#: The label every template worked-example value carries
#: once a video identification applied the template: assumed
#: template values, not recovered from the video, and the
#: template's worked result is not video verification.
TEMPLATE_VALUES_LABEL = (
    "template worked example — assumed values, not recovered "
    "from this video; the template's worked result is "
    "template arithmetic, not video verification"
)


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _clean(value: Any, max_chars: int = 200) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:max_chars].strip()


def _norm_key(name: str) -> str:
    return " ".join(str(name).strip().lower().split())


def _entry(
    label: str,
    value: float,
    unit: str,
    source: str,
    span: str = "",
    kind: str = "",
) -> Optional[dict]:
    label = _clean(label, 120)
    if not label or not _is_number(value):
        return None
    unit = _clean(unit, 40)
    entry = {
        "name": label,
        "label": label,
        "value": float(value),
        "unit": unit,
        "source": _clean(source, 40) or "video analysis",
    }
    if span:
        entry["span"] = _clean(span, 200)
    if kind:
        entry["kind"] = _clean(kind, 80)
    if not entry["unit"] and _is_count_reading(entry):
        # A count that arrived without a unit label is
        # labelled as a count, never refused or left blank.
        entry["unit"] = "count"
    if _is_bare_display_reading(entry):
        # A bare unitless display number naming no quantity
        # is not a reading of record either.
        return None
    return entry


def video_readings_from_analysis(
    analysis: Any, transcript_text: str = ""
) -> list[dict]:
    """The readings one video actually recovered, in
    first-seen order: the analysis's explicit readings, its
    quantities / measured quantities with values, any
    recovered readings it already carries, and the local
    transcript recovery over ``transcript_text`` (each with
    its source span). One value under two names is one
    reading; repeated trials of one quantity are kept. A
    derived result (a mean, a named derived quantity) is
    carried with ``derived`` set -- shown only as derived,
    never as a plain reading. Nothing is invented."""
    data = analysis if isinstance(analysis, dict) else {}
    if analysis is not None and not isinstance(analysis, dict):
        to_dict = getattr(analysis, "to_dict", None)
        if callable(to_dict):
            try:
                produced = to_dict()
            except Exception:
                produced = None
            if isinstance(produced, dict):
                data = produced

    entries: list[dict] = []

    def add(entry: Optional[dict]) -> None:
        if entry is None:
            return
        for existing in entries:
            if float(existing["value"]) != float(entry["value"]):
                continue
            if _norm_key(existing["name"]) == _norm_key(entry["name"]):
                # The same reading stated twice (a re-statement
                # is not a second trial): keep the first, and
                # let a stated unit / span fill a blank.
                if not existing["unit"] and entry["unit"]:
                    existing["unit"] = entry["unit"]
                if not existing.get("span") and entry.get("span"):
                    existing["span"] = entry["span"]
                return
            if _same_quantity(
                existing["name"], entry["name"],
                existing.get("unit"), entry.get("unit"),
            ):
                if not existing.get("span") and entry.get("span"):
                    existing["span"] = entry["span"]
                return
        entries.append(entry)

    raw_readings = data.get("readings")
    if isinstance(raw_readings, (list, tuple)):
        for item in raw_readings:
            if not isinstance(item, dict):
                continue
            add(_entry(
                item.get("label") or item.get("name")
                or item.get("quantity") or "",
                item.get("value"),
                item.get("unit", ""),
                item.get("source") or "video analysis",
                item.get("span") or "",
                item.get("kind") or "",
            ))
    elif isinstance(raw_readings, dict):
        for name, value in raw_readings.items():
            values = value if isinstance(value, (list, tuple)) else [value]
            for item in values:
                add(_entry(name, item, "", "video analysis"))

    quantities = data.get("quantities")
    if isinstance(quantities, dict):
        for name, spec in quantities.items():
            if isinstance(spec, dict):
                add(_entry(
                    name, spec.get("value"), spec.get("unit", ""),
                    "video analysis",
                ))
            elif _is_number(spec):
                add(_entry(name, spec, "", "video analysis"))

    measured = data.get("measured_quantities")
    if isinstance(measured, dict):
        for name, spec in measured.items():
            if isinstance(spec, dict):
                add(_entry(
                    name, spec.get("value"), spec.get("unit", ""),
                    "video analysis",
                ))
    elif isinstance(measured, (list, tuple)):
        for item in measured:
            if isinstance(item, dict):
                add(_entry(
                    item.get("name") or item.get("label") or "",
                    item.get("value"), item.get("unit", ""),
                    "video analysis",
                ))

    recovered = data.get("recovered_readings")
    if isinstance(recovered, (list, tuple)):
        for item in recovered:
            if not isinstance(item, dict):
                continue
            add(_entry(
                item.get("label") or item.get("name") or "",
                item.get("value"),
                item.get("unit", ""),
                item.get("source") or "transcript",
                item.get("span") or "",
                item.get("kind") or "",
            ))

    if isinstance(transcript_text, str) and transcript_text.strip():
        for item in recover_transcript_values(transcript_text)["readings"]:
            if item.get("range") is not None and not _is_number(
                item.get("value")
            ):
                continue
            entry = _entry(
                item.get("label") or "",
                item.get("value"),
                item.get("unit", ""),
                item.get("source") or "transcript",
                item.get("span") or "",
                item.get("kind") or "",
            )
            if entry is not None and item.get("derived"):
                entry["derived"] = True
            add(entry)

    for entry in entries:
        if _derived_reading_kind(entry["name"], data) is not None:
            entry["derived"] = True
        if _is_count_reading(entry):
            entry["count"] = True
    return entries


def apply_video_readings(
    template_data: dict,
    analysis: Any = None,
    transcript_text: str = "",
    readings: Optional[list] = None,
) -> dict:
    """A copy of library ``template_data`` carrying the
    video's own readings as the readings of record.

    The template's worked-example rows and worked result
    stay -- as the template's worked example, labelled
    :data:`TEMPLATE_VALUES_LABEL` in the observation spec
    and on the worked result, so template arithmetic is
    never read as video verification. The video's readings
    ride as ``video_readings`` (top level and inside the
    observation spec) for the blueprint to render first.
    With no video readings recovered, the template values
    are still labelled as template values and the block
    states plainly that no readings were recovered from
    the video. The input data is never mutated."""
    data = copy.deepcopy(template_data or {})
    carried = (
        list(readings)
        if readings is not None
        else video_readings_from_analysis(analysis, transcript_text)
    )
    plain = [dict(r) for r in carried if not r.get("derived")]
    derived = [dict(r) for r in carried if r.get("derived")]

    if carried:
        note = (
            "The readings of record for this video are the "
            "readings recovered from the video itself, listed "
            "first. The template's worked-example values that "
            "follow are assumed template values, not recovered "
            "from this video, and the template's worked result "
            "is template arithmetic over those assumed values "
            "-- not verification of this video. A teacher "
            "confirms the video readings against the video "
            "before use."
        )
    else:
        note = (
            "No readings were recovered from this video, so "
            "there are no video readings of record. The "
            "template's worked-example values are assumed "
            "template values, not recovered from this video, "
            "and the template's worked result is template "
            "arithmetic -- not verification of this video."
        )

    block = {
        "label": VIDEO_READINGS_LABEL,
        "readings": plain,
        "derived_readings": derived,
        "note": note,
        "template_values_label": TEMPLATE_VALUES_LABEL,
        "video_contributed_measurement": bool(carried),
    }
    data["video_readings"] = block

    spec = data.get("observation_spec")
    if isinstance(spec, dict):
        spec["video_readings"] = block
        spec["rows_source"] = TEMPLATE_VALUES_LABEL
        worked = spec.get("worked_result")
        if isinstance(worked, dict):
            worked["source"] = TEMPLATE_VALUES_LABEL
            worked["video_verified"] = False
        notes = str(spec.get("precision_notes") or "").strip()
        spec["precision_notes"] = (
            f"{notes} {note}".strip() if notes else note
        )
    return data
