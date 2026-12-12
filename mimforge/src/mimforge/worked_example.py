"""The worked example for the blueprint's verification section.

The verification section used to report fitted values and a PASS
verdict only -- a reader could not check the arithmetic. This
module renders the template's own readings table and the working
that follows from it, step by step, so the document teaches the
practical instead of asking for trust.

Everything specific comes from template DATA -- the
``observation_spec`` rows and columns, the ``derived_quantities``
formula chain, the ``worked_result`` slope points and the
``tolerance`` band -- evaluated through :mod:`mimforge.outcome`
(the same fit the verification pipeline runs). This module knows
the *shapes* of observation specs, never any one practical's
values:

- a graph practical (``graph_spec`` names an x and a y quantity):
  the readings table, the least-squares slope, the large-triangle
  check from the template's marked slope points, and the
  recovered constant from the template's own derived formula;
- a concordant-titre practical (a column names a titre): the
  titre table, the rough titre left out of the mean with its
  reason, the mean of the concordant titres, and the mole
  calculation from the apparatus' own concentrations and volumes;
- a charge-and-mass practical (quantity/value rows): the charge
  from current and time, the predicted mass from the constants
  the derived-quantities strings state, and the measured gain;
- a generated practical (built from a video, teacher-confirm):
  only the columns and rows actually recovered, with a plain
  statement that no worked result was recovered -- never a
  fitted constant, a formula, or a PASS;
- a library practical applied to a video (the template data
  carries ``video_readings``): the readings recovered from
  the video itself, rendered first as the readings of
  record, beside the template's worked example labelled as
  assumed template values -- the template's worked result
  is template arithmetic, never video verification.

A step whose data is missing or does not parse is left out,
never invented: the table still renders, and the export never
fails because a working could not be computed.
"""

from __future__ import annotations

import re
from typing import Any

from .outcome import evaluate_derived

__all__ = ["build_worked_example"]


def _sig(value: float, digits: int = 4) -> str:
    """``value`` to ``digits`` significant figures."""
    return f"{float(value):.{digits}g}"


def _show(value: float, precision: int | None = None) -> str:
    """``value`` as a reader would write it: whole numbers
    without decimals, otherwise the column's precision, else
    four significant figures."""
    number = float(value)
    if number == int(number):
        return f"{number:.0f}"
    if precision is not None:
        return f"{number:.{precision}f}"
    return _sig(number, 4)


def _cell(value: Any, precision: int | None) -> str:
    """One table cell: numbers at the column's precision, text
    as written, a missing value as a dash (a sparse recovered
    row states what it has and no more)."""
    if value is None:
        return "—"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    if precision is None:
        return _sig(float(value), 4)
    return f"{float(value):.{precision}f}"


def _table(spec: dict) -> dict | None:
    """The readings table, as headers + formatted rows, or None
    when the spec carries no table to render."""
    columns = spec.get("columns") or []
    rows = spec.get("rows") or []
    if not columns or not rows:
        return None
    normalised = [
        column if isinstance(column, dict)
        else {"key": str(column), "label": str(column)}
        for column in columns
    ]
    headers = []
    for column in normalised:
        label = str(column.get("label", column.get("key", "")))
        unit = str(column.get("unit", "") or "")
        headers.append(f"{label} ({unit})" if unit else label)
    formatted = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        formatted.append(
            [
                _cell(row.get(column.get("key")), column.get("precision"))
                for column in normalised
            ]
        )
    return {"headers": headers, "rows": formatted}


def _split_formula(formula: str) -> tuple[str, str]:
    """``name = expression`` into (name, expression)."""
    name, _, expression = str(formula).partition("=")
    return name.strip(), expression.strip()


_RESULT_LABELS = {
    "k": "Spring constant k",
    "unknown_mass_g": "Unknown mass",
    "g": "Acceleration due to gravity g",
    "relative_density_liquid": "Relative density of liquid L",
    "n": "Refractive index n",
}


def _graph_steps(spec: dict, rows: list[dict]) -> list[str]:
    """The working for a graph practical: fit, large triangle,
    worked slope, recovered constant, comparison with expected."""
    graph = spec.get("graph_spec") or {}
    x_key = graph.get("x_quantity")
    y_key = graph.get("y_quantity")
    derived = list(spec.get("derived_quantities") or [])
    worked = spec.get("worked_result") or {}
    if not x_key or not y_key or not derived:
        return []
    steps: list[str] = []
    slope_unit = str(worked.get("slope_unit", "") or "")
    try:
        fit = evaluate_derived(
            rows, x_key=x_key, y_key=y_key, formula=derived[-1]
        )
    except Exception:
        return []
    slope = float(fit["slope"])
    recovered = float(fit["recovered_value"])
    steps.append(
        "Line of best fit through the plotted points: slope = "
        f"{_sig(slope, 6)}"
        + (f" {slope_unit}." if slope_unit else ".")
    )
    points = worked.get("slope_points") or []
    if (
        isinstance(points, list)
        and len(points) == 2
        and all(
            isinstance(p, (list, tuple)) and len(p) == 2 for p in points
        )
    ):
        (x1, y1), (x2, y2) = (
            (float(p[0]), float(p[1])) for p in points
        )
        if x2 != x1:
            triangle = (y2 - y1) / (x2 - x1)
            steps.append(
                "Large-triangle check from the marked slope points "
                f"({_show(x1)}, {_show(y1)}) and ({_show(x2)}, "
                f"{_show(y2)}): slope = ({_show(y2)} − {_show(y1)}) / "
                f"({_show(x2)} − {_show(x1)}) = {_sig(triangle, 6)}"
                + (f" {slope_unit}." if slope_unit else ".")
            )
    if worked.get("slope") is not None:
        steps.append(
            "Worked slope stated in the template: "
            f"{_sig(float(worked['slope']), 6)}"
            + (f" {slope_unit}." if slope_unit else ".")
        )
    name, expression = _split_formula(derived[-1])
    label = _RESULT_LABELS.get(name, name or "Recovered value")
    if expression.strip().lower().startswith("slope"):
        # "n = slope of sin i against sin r": the slope IS
        # the recovered value, stated as the number.
        shown = _sig(slope, 6)
    else:
        shown = expression.replace("slope", _sig(slope, 6))
    unit = str(worked.get("derived_constant_unit", "") or "")
    steps.append(
        f"{label}: {name} = {shown} = {_sig(recovered, 4)}"
        + (f" {unit}." if unit else ".")
    )
    tolerance = spec.get("tolerance") or {}
    expected = tolerance.get("expected_value")
    if expected:
        gap = 100.0 * (recovered - float(expected)) / float(expected)
        direction = "above" if gap >= 0 else "below"
        steps.append(
            f"That is {abs(gap):.1f}% {direction} the expected "
            f"{_show(float(expected))}"
            + (f" {unit}." if unit else ".")
        )
    return steps


def _concordance_window(spec: dict, template_data: dict) -> float:
    """The window two titres must agree within, parsed from the
    template's outcome spec ("within +/-0.10 cm3") -- 0.10 cm3
    when the template does not state one, the standard
    concordance window for a school titration."""
    outcome = str(
        ((template_data.get("practical", {}) or {}).get("outcome_spec", ""))
        or ""
    )
    match = re.search(r"\+/-\s*([\d.]+)\s*cm3", outcome)
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            pass
    return 0.10


def _titre_steps(
    spec: dict, rows: list[dict], template_data: dict
) -> list[str]:
    """The working for a concordant-titre practical."""
    columns = spec.get("columns") or []
    titre_key = next(
        (
            c["key"]
            for c in columns
            if isinstance(c.get("key"), str) and "titre" in c["key"]
        ),
        None,
    )
    if titre_key is None:
        return []
    titre_precision = next(
        (
            c.get("precision")
            for c in columns
            if c.get("key") == titre_key
        ),
        None,
    )
    titres = [
        float(row[titre_key])
        for row in rows
        if isinstance(row.get(titre_key), (int, float))
    ]
    if len(titres) < 2:
        return []
    window = _concordance_window(spec, template_data)
    best: list[float] = []
    for value in titres:
        cluster = [t for t in titres if abs(t - value) <= window]
        if len(cluster) > len(best):
            best = cluster
    concordant = sorted(best)
    excluded = sorted(t for t in titres if t not in concordant)
    steps: list[str] = []
    if excluded:
        rough = any(
            "rough" in str(s.get("id", "")).lower()
            or "rough" in str(s.get("title", "")).lower()
            for s in (template_data.get("steps") or [])
            if isinstance(s, dict)
        )
        reason = (
            "it is the rough titre, and it does not agree with the "
            "concordant titres"
            if rough
            else "it does not agree with the concordant titres"
        )
        steps.append(
            "The titre "
            + ", ".join(
                f"{_show(t, titre_precision)} cm3" for t in excluded
            )
            + " is left out of the mean: "
            + reason
            + f" within ±{_show(window, 2)} cm3."
        )
    if not concordant:
        return steps
    mean = sum(concordant) / len(concordant)
    steps.append(
        "Mean titre = ("
        + " + ".join(_show(t, titre_precision) for t in concordant)
        + f") / {len(concordant)} = {_show(mean, 2)} cm3."
    )
    apparatus = (
        (template_data.get("practical", {}) or {}).get("apparatus", [])
        or []
    )

    def _spec_number(want: str, pattern: str) -> float | None:
        for item in apparatus:
            if not isinstance(item, dict):
                continue
            if want not in str(item.get("name", "")).lower():
                continue
            match = re.search(
                pattern, str(item.get("specification", "") or "")
            )
            if match:
                try:
                    return float(match.group(1))
                except ValueError:
                    return None
        return None

    acid_conc = _spec_number("hydrochloric", r"([\d.]+)\s*mol/dm3")
    pipette_cm3 = _spec_number("pipette", r"([\d.]+)\s*cm3")
    if acid_conc is None or pipette_cm3 is None:
        return steps
    moles = acid_conc * mean / 1000.0
    alkali_dm3 = pipette_cm3 / 1000.0
    conc = moles / alkali_dm3
    steps.append(
        f"n(HCl) = {_show(acid_conc, 3)} × {_show(mean, 2)} / 1000 "
        f"= {_sig(moles, 5)} mol."
    )
    steps.append(
        f"n(NaOH) = n(HCl) = {_sig(moles, 5)} mol (1:1 equation)."
    )
    steps.append(
        f"c(NaOH) = {_sig(moles, 5)} / {_show(alkali_dm3, 4)} "
        f"= {_sig(conc, 4)} mol/dm3."
    )
    tolerance = spec.get("tolerance") or {}
    expected = tolerance.get("expected_value")
    if expected:
        gap = 100.0 * (conc - float(expected)) / float(expected)
        direction = "above" if gap >= 0 else "below"
        steps.append(
            f"That is {abs(gap):.1f}% {direction} the expected "
            f"{_show(float(expected), 3)} mol/dm3."
        )
    return steps


def _charge_steps(spec: dict, rows: list[dict]) -> list[str]:
    """The working for a charge-and-mass practical (quantity /
    value rows): charge, predicted mass, measured gain."""
    values: dict[str, float] = {}
    for row in rows:
        label = str(row.get("quantity", "") or "").lower()
        value = row.get("value")
        if not isinstance(value, (int, float)):
            continue
        if "current" in label:
            values["current"] = float(value)
        elif "time" in label:
            values["time"] = float(value)
        elif "initial" in label and "mass" in label:
            values["initial_mass"] = float(value)
        elif "final" in label and "mass" in label:
            values["final_mass"] = float(value)
    if not {"current", "time", "initial_mass", "final_mass"} <= set(values):
        return []
    constants = " ; ".join(str(f) for f in spec.get("derived_quantities") or [])
    parsed: dict[str, float] = {}
    for key, pattern in (
        ("molar_mass", r"M\s*=\s*([\d.]+)"),
        ("electrons", r"\bn\s*=\s*(\d+)"),
        ("faraday", r"F\s*=\s*([\d.]+)"),
    ):
        match = re.search(pattern, constants)
        if not match:
            return []
        parsed[key] = float(match.group(1))
    current = values["current"]
    time_s = values["time"]
    charge = current * time_s
    predicted = (
        parsed["molar_mass"] * charge
        / (parsed["electrons"] * parsed["faraday"])
    )
    gain = values["final_mass"] - values["initial_mass"]
    steps = [
        f"Charge passed: Q = I × t = {_show(current, 2)} × "
        f"{_show(time_s)} = {_show(charge)} C.",
        "Predicted copper mass = M × Q / (n × F) = "
        f"{_show(parsed['molar_mass'], 1)} × {_show(charge)} / "
        f"({_show(parsed['electrons'])} × {_show(parsed['faraday'])}) "
        f"= {_show(predicted, 3)} g.",
        f"Measured gain = {_show(values['final_mass'], 2)} − "
        f"{_show(values['initial_mass'], 2)} = {_show(gain, 2)} g.",
    ]
    if predicted:
        gap = 100.0 * (predicted - gain) / predicted
        direction = "below" if gap >= 0 else "above"
        steps.append(
            f"Measured gain is {abs(gap):.1f}% {direction} the "
            "predicted mass."
        )
    return steps


def _is_generated(template_data: dict) -> bool:
    """A generated (built-from-video, teacher-confirm)
    template, by any of its marks: the generated metadata,
    a ``generated-*`` id, or a teacher-confirm verification
    mode. Mirrors blueprint3d.is_generated_template without
    importing the scene machinery into this module."""
    if not isinstance(template_data, dict):
        return False
    metadata = template_data.get("generated_practical")
    if isinstance(metadata, dict) and metadata.get("built_from_video"):
        return True
    if str(template_data.get("template_id", "") or "").startswith(
        "generated-"
    ):
        return True
    practical = template_data.get("practical")
    if isinstance(practical, dict) and str(
        practical.get("id", "") or ""
    ).startswith("generated-"):
        return True
    spec = template_data.get("observation_spec") or {}
    return spec.get("verification_mode") == "teacher_confirm"


def _method_lists(template_data: dict) -> dict:
    """The template's own method titles, precautions and
    discrepancy checks -- empty lists when it states none,
    never invented entries."""
    method = [
        str(s.get("title", "")).strip()
        for s in sorted(
            template_data.get("steps") or [],
            key=lambda s: s.get("order", 0)
            if isinstance(s, dict) else 0,
        )
        if isinstance(s, dict) and str(s.get("title", "")).strip()
    ]
    precautions = [
        str(p).strip()
        for p in (template_data.get("precautions") or [])
        if str(p).strip()
    ]
    discrepancy_checks = []
    for entry in template_data.get("discrepancy_checks") or []:
        if not isinstance(entry, dict):
            continue
        detects = str(entry.get("detects", "")).strip()
        diagnosis = str(entry.get("diagnosis", "")).strip()
        if detects and diagnosis:
            discrepancy_checks.append(
                {"detects": detects, "diagnosis": diagnosis}
            )
    return {
        "method": method,
        "precautions": precautions,
        "discrepancy_checks": discrepancy_checks,
    }


def _generated_worked_example(template_data: dict) -> dict:
    """The worked-example structure for a generated practical,
    in the same shape the blueprint renders for a library
    practical -- table, steps, notes, method, precautions,
    discrepancy checks -- with the honesty the generated
    path requires: the table holds only the columns and
    rows actually recovered (empty when none were), and the
    steps state plainly that no worked result was recovered.
    No constant is fitted, no formula is stated, and there
    is no PASS: a teacher confirms the readings and the
    method first."""
    spec = template_data.get("observation_spec") or {}
    columns = list(spec.get("columns") or [])
    rows = [
        dict(r) for r in (spec.get("rows") or [])
        if isinstance(r, dict)
    ]
    if not columns and rows:
        # Recovered rows without stated columns: the columns
        # are the rows' own keys, in first-seen order.
        keys: list[str] = []
        for row in rows:
            for key in row:
                if key not in keys:
                    keys.append(key)
        columns = [{"key": key, "label": key} for key in keys]
    table = _table({**spec, "columns": columns, "rows": rows})
    if table is None:
        # Columns recovered but no rows (or neither): keep
        # the recovered headers, with honestly empty rows.
        headers = []
        for column in columns:
            if isinstance(column, dict):
                label = str(
                    column.get("label", column.get("key", ""))
                )
                unit = str(column.get("unit", "") or "")
            else:
                label, unit = str(column), ""
            headers.append(f"{label} ({unit})" if unit else label)
        table = {"headers": headers, "rows": []}
    steps = [
        "This practical was generated from a video and is "
        "teacher-confirm: the apparatus, steps and any "
        "readings below were recovered from the video "
        "analysis, not taken from a verified method.",
    ]
    if table["rows"]:
        steps.append(
            "The table above holds only the readings actually "
            "recovered from the video. No reading has been "
            "invented, averaged or completed, and a teacher "
            "must confirm every value before it is used."
        )
    elif table["headers"]:
        steps.append(
            "The quantities above were named in the video "
            "analysis, but no readings were recovered from "
            "the video, so the rows are empty. A teacher "
            "supplies the readings; none have been invented."
        )
    else:
        steps.append(
            "No measured quantities or readings were recovered "
            "from the video, so there is no readings table. A "
            "teacher supplies the quantities and readings; "
            "none have been invented."
        )
    steps.append(
        "No worked result is stated: no derived constant, "
        "formula or expected value was recovered or verified "
        "for this generated practical, so none is claimed "
        "here. A teacher confirms the readings and the "
        "method, and only then is a result worked."
    )
    notes: list[str] = []
    precision_notes = spec.get("precision_notes")
    if isinstance(precision_notes, str) and precision_notes.strip():
        notes.append(precision_notes.strip())
    metadata = template_data.get("generated_practical") or {}
    if isinstance(metadata, dict):
        for item in metadata.get("not_recovered") or []:
            text = str(item).strip()
            if text:
                notes.append(f"Not recovered: {text}")
    return {
        "table": table,
        "steps": steps,
        "notes": notes,
        **_method_lists(template_data),
        "teacher_confirm": True,
        "worked_result_status": "not_recovered",
    }


def _video_readings_block(template_data: dict) -> dict | None:
    """The carried video readings as renderable data, or None
    when the template was not applied to a video (no
    ``video_readings`` block). Plain readings and derived
    readings stay separate: a derived value (a mean) is
    shown only as derived."""
    block = template_data.get("video_readings")
    if not isinstance(block, dict):
        spec = template_data.get("observation_spec") or {}
        block = spec.get("video_readings") if isinstance(spec, dict) else None
    if not isinstance(block, dict):
        return None

    def rows(items) -> list[list[str]]:
        out = []
        for item in items or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("label") or item.get("name") or "").strip()
            value = item.get("value")
            if not name or not isinstance(value, (int, float)):
                continue
            unit = str(item.get("unit") or "").strip()
            source = str(item.get("source") or "").strip()
            span = str(item.get("span") or "").strip()
            shown_source = source
            if span:
                shown_source = (
                    f"{source}: “{span}”" if source else f"“{span}”"
                )
            out.append([
                name,
                f"{_show(float(value))} {unit}".strip(),
                shown_source,
            ])
        return out

    plain_rows = rows(block.get("readings"))
    derived_rows = rows(block.get("derived_readings"))
    return {
        "label": str(block.get("label") or "READINGS RECOVERED FROM THIS VIDEO"),
        "headers": ["Reading", "Value", "Source"],
        "rows": plain_rows,
        "derived_rows": derived_rows,
        "note": str(block.get("note") or "").strip(),
        "template_values_label": str(
            block.get("template_values_label") or ""
        ).strip(),
        "video_contributed_measurement": bool(
            block.get("video_contributed_measurement")
            or plain_rows or derived_rows
        ),
    }


def build_worked_example(template_data: dict) -> dict | None:
    """The worked example for one template, as data: the
    readings ``table`` (headers + formatted rows) and the
    ``steps`` of working that follow from it. None when a
    library template carries no readings table to work
    from. A generated practical always returns its
    teacher-confirm structure (see
    :func:`_generated_worked_example`), even when nothing
    was recovered, so the section states that plainly
    instead of vanishing.

    The return also carries the template's own ``method``
    (its step titles, in order), ``precautions`` and
    ``discrepancy_checks`` (each ``{"detects", "diagnosis"}``)
    -- the same standard the titration and electrolysis
    templates set, so the worked-example section of the
    blueprint shows the whole practical, not just its
    arithmetic. A template that states none of a list gives
    an empty list for it, never an invented entry."""
    template_data = template_data or {}
    if _is_generated(template_data):
        return _generated_worked_example(template_data)
    spec = template_data.get("observation_spec") or {}
    video = _video_readings_block(template_data)
    table = _table(spec)
    if table is None:
        if video is None:
            return None
        # A library template with no worked table of its own
        # still shows the video's readings of record.
        return {
            "table": {"headers": [], "rows": []},
            "steps": [],
            "notes": [video["note"]] if video["note"] else [],
            "video_readings": video,
            **_method_lists(template_data),
        }
    rows = [
        dict(r) for r in (spec.get("rows") or [])
        if isinstance(r, dict)
    ]
    graph = spec.get("graph_spec") or {}
    form = str(graph.get("form", "") or "")
    steps: list[str] = []
    try:
        if graph.get("x_quantity") and graph.get("y_quantity"):
            steps = _graph_steps(spec, rows)
        elif any(
            isinstance(c, dict)
            and isinstance(c.get("key"), str)
            and "titre" in c["key"]
            for c in (spec.get("columns") or [])
        ):
            steps = _titre_steps(spec, rows, template_data)
        elif form.startswith("none"):
            steps = _charge_steps(spec, rows)
    except Exception:
        steps = []
    if not steps:
        # The table alone is still worth showing; the working
        # could not be computed from this template's data.
        steps = [
            "The readings above are the template's worked table; "
            "the step-by-step working could not be computed from "
            "this template's data, so none is stated rather than "
            "guessed."
        ]
    notes: list[str] = []
    precision_notes = spec.get("precision_notes")
    if isinstance(precision_notes, str) and precision_notes.strip():
        notes.append(precision_notes.strip())
    result = {
        "table": table,
        "steps": steps,
        "notes": notes,
        **_method_lists(template_data),
    }
    if video is not None:
        # The template working above is template arithmetic
        # over assumed values: say so in the working itself,
        # so its result is never read as video verification.
        result["video_readings"] = video
        result["steps"] = steps + [
            "The working above is the template's own "
            "arithmetic over its assumed worked-example "
            "values. It is not verification of this video: "
            "the readings of record for this video are the "
            "readings recovered from the video, listed "
            "separately."
        ]
    return result
