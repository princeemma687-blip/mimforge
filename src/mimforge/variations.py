"""The blueprint's variations section (gap 5): what changes
when the practical's conditions change, with the expected
results COMPUTED from the template's own worked values.

Nothing here is measured, and nothing comes from the
network: every number is computed deterministically from
the template's worked run -- the same arithmetic the
inspector in :mod:`mimforge.blueprint3d` runs live
(:func:`mimforge.blueprint3d.inspector_compute`), called
here for each control combination, so the section and the
inspector can never disagree. The section says so plainly
in the document: these are computed expectations from the
template's worked values, for the teacher to check a real
run against -- not results of runs that happened.

Each builder returns ``{"key", "title", "intro",
"columns", "rows", "notes"}``: ``columns`` are the table
headers, ``rows`` are lists of already-formatted strings
(the numbers formatted the way a reader writes them), and
``notes`` are the plain-words caveats (a range cut, a
reading too small to trust). The row that IS the
template's worked run is marked ``"worked": True`` so the
document can say so. None when the template is not one of
the seven known practicals, or the generated practical's
own stated axes / machine-only plan -- an unknown
non-generated template gets no variations, never guessed
ones, and a generated practical's variations never state a
practical result that was not recovered.
"""

from __future__ import annotations

import math
import re

from .blueprint3d import (
    inspector_compute,
    practical_key_for_template,
)

__all__ = ["build_variations", "payload_for_template"]

_G = 9.81

#: The Hooke working limit, in mm -- the same 300 mm the
#: inspector cuts the load range at (see blueprint3d).
_HOOKE_LIMIT_MM = 300.0


def _declared_carrier_mass_kg(template_data: dict) -> float | None:
    """A carrier/payload mass the template itself declares,
    in kg, or None when it declares none. Explicit fields on
    the template, its machine hint or its generated metadata
    win; then an apparatus item that names itself a carrier
    and states its mass. Nothing is inferred from apparatus
    that merely exists -- an unstated mass stays unstated."""
    blocks = [
        template_data,
        template_data.get("machine_design_hint"),
        template_data.get("generated_practical"),
    ]
    for block in blocks:
        if not isinstance(block, dict):
            continue
        for name in (
            "payload_kg", "carrier_mass_kg", "carried_mass_kg",
            "payload_mass_kg",
        ):
            value = block.get(name)
            if isinstance(value, (int, float)) and value > 0:
                return float(value)
        for name in (
            "payload_g", "carrier_mass_g", "carried_mass_g",
            "payload_mass_g",
        ):
            value = block.get(name)
            if isinstance(value, (int, float)) and value > 0:
                return float(value) / 1000.0
    apparatus = (
        (template_data.get("practical", {}) or {}).get("apparatus")
        or []
    )
    for item in apparatus:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).lower()
        if "carrier" not in name and "payload" not in name:
            continue
        text = str(item.get("specification", "") or "")
        match = re.search(r"([\d.]+)\s*kg\b", text)
        if match:
            return float(match.group(1))
        match = re.search(r"([\d.]+)\s*g\b", text)
        if match:
            return float(match.group(1)) / 1000.0
    return None


def _row_mass_kg(template_data: dict, rows: list) -> float:
    """The heaviest mass the observation rows themselves
    state, in kg: a mass column in kg or g, or a weight
    column in N. 0 when the rows state no mass."""
    spec = template_data.get("observation_spec") or {}
    columns = [
        c for c in (spec.get("columns") or []) if isinstance(c, dict)
    ]
    masses = []
    for column in columns:
        key = column.get("key")
        label = str(column.get("label", key or "")).lower()
        unit = str(column.get("unit", "") or "").lower()
        if not key:
            continue
        factor = None
        if "mass" in label and unit == "kg":
            factor = 1.0
        elif "mass" in label and unit == "g":
            factor = 0.001
        elif "weight" in label and unit == "n":
            factor = 1.0 / _G
        if factor is None:
            continue
        for row in rows:
            if isinstance(row, dict) and isinstance(
                row.get(key), (int, float)
            ):
                masses.append(float(row[key]) * factor)
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key, value in row.items():
            if not isinstance(value, (int, float)):
                continue
            lowered = str(key).lower()
            if lowered.endswith("mass_kg"):
                masses.append(float(value))
            elif lowered.endswith("mass_g"):
                masses.append(float(value) / 1000.0)
            elif lowered.endswith("weight_air_n"):
                masses.append(float(value) / _G)
    return max(masses) if masses else 0.0


def payload_for_template(template_data: dict) -> float:
    """The heaviest mass the practical's worked data has the
    robot's arm carry, in kg -- the stability budget's worst
    case. Hooke: the top slotted load. Moments: the heaviest
    mass the arm slides (the known mass). Electrolysis: the
    cathode the arm lifts out (its final weighed mass).
    Density: the heaviest solid, from its weight in air.
    Pendulum, titration and optics give the arm no stated
    load to carry, so 0: the budget is then the arm alone,
    and no optics mass is invented for a glass block whose
    mass the template does not state. A generated practical
    carries its declared carrier mass when one is stated,
    else the heaviest mass its recovered rows state, else
    0. A template whose rows do not parse gives 0 rather
    than a guessed load."""
    template_data = template_data or {}
    key = practical_key_for_template(template_data)
    rows = ((template_data.get("observation_spec") or {}).get(
        "rows"
    ) or [])
    try:
        declared = _declared_carrier_mass_kg(template_data)
        if declared is not None:
            return declared
        if key == "hooke":
            masses = [
                float(r["mass_g"])
                for r in rows
                if isinstance(r, dict)
                and isinstance(r.get("mass_g"), (int, float))
            ]
            return max(masses) / 1000.0 if masses else 0.0
        if key == "moments":
            masses = [
                float(r["known_mass_g"])
                for r in rows
                if isinstance(r, dict)
                and isinstance(r.get("known_mass_g"), (int, float))
            ]
            return max(masses) / 1000.0 if masses else 0.0
        if key == "electrolysis":
            masses = [
                float(r["value"])
                for r in rows
                if isinstance(r, dict)
                and "mass" in str(r.get("quantity", "")).lower()
                and isinstance(r.get("value"), (int, float))
            ]
            return max(masses) / 1000.0 if masses else 0.0
        if key == "density":
            weights = [
                float(r["weight_air_N"])
                for r in rows
                if isinstance(r, dict)
                and isinstance(r.get("weight_air_N"), (int, float))
            ]
            return max(weights) / _G if weights else 0.0
        if key == "generated":
            return _row_mass_kg(template_data, rows)
    except (TypeError, ValueError):
        return 0.0
    return 0.0


def _fmt(value: float, digits: int = 1, strip: bool = False) -> str:
    number = float(value)
    if number == int(number):
        return f"{number:.0f}"
    text = f"{number:.{digits}f}"
    if strip:
        text = text.rstrip("0").rstrip(".")
    return text


def _hooke(template_data: dict) -> dict:
    worked_k = 25.0
    try:
        worked = (
            (template_data.get("observation_spec") or {}).get(
                "worked_result"
            )
            or {}
        )
        expected = ((template_data.get("observation_spec") or {}).get(
            "tolerance"
        ) or {}).get("expected_value")
        if expected:
            worked_k = float(expected)
    except (TypeError, ValueError):
        pass
    columns = [
        "Spring k (N/m)",
        "Arrangement",
        "Effective k (N/m)",
        "Extension at 500 g (mm)",
        "Within the 300 mm working limit?",
    ]
    rows = []
    for k in (15, 25, 40):
        for arrangement in ("single", "series", "parallel"):
            result = inspector_compute(
                "hooke", {"sel-k": k, "sel-arr": arrangement}
            )
            if result is None:
                continue
            keff = result["keff"]
            extension = (0.500 * _G) / keff * 1000.0
            within = extension <= _HOOKE_LIMIT_MM
            rows.append(
                {
                    "cells": [
                        _fmt(k, 0),
                        arrangement,
                        _fmt(keff, 1),
                        _fmt(extension, 1),
                        "yes" if within else "no — range cut",
                    ],
                    "worked": (
                        k == worked_k and arrangement == "single"
                    ),
                }
            )
    notes = [
        "Extensions are computed as e = F / k with F = 0.500 kg × "
        "9.81 m/s² = 4.905 N at the 500 g top load; series halves "
        "the effective spring constant, parallel doubles it.",
        "A variation whose 500 g extension passes the 300 mm "
        "working limit is not run to 500 g: the inspector cuts "
        "the load range (k = 15 N/m single stops at 400 g, "
        "k = 25 N/m in series at 300 g).",
        "The worked run is the k = 25 N/m single spring: "
        "500 g gives 196.2 mm computed, against the worked "
        "table's 195 mm -- the 1.2 mm gap is the table's "
        "rounding to 0.1 cm, not a different spring.",
    ]
    return {
        "key": "hooke",
        "title": "VARIATIONS — HOOKE'S LAW",
        "intro": (
            "The same spring, stiffer or softer, alone or joined: "
            "each expected extension below is computed from the "
            "template's worked values (k = 25 N/m, 500 g top "
            "load), not measured and not fetched from anywhere. "
            "Change the spring or the arrangement in the "
            "inspector in section 01 and the same numbers come "
            "back live."
        ),
        "columns": columns,
        "rows": rows,
        "notes": notes,
    }


def _moments(template_data: dict) -> dict:
    columns = [
        "Known mass M (g)",
        "Unknown mass X (g)",
        "Slope M / X",
        "Balance distance b at a = 20 cm (cm)",
    ]
    rows = []
    for known in (100, 200):
        for unknown in (80, 160):
            result = inspector_compute(
                "moments",
                {
                    "sel-known": known,
                    "sel-unknown": unknown,
                    "sel-a": 20,
                },
            )
            if result is None:
                continue
            rows.append(
                {
                    "cells": [
                        _fmt(known, 0),
                        _fmt(unknown, 0),
                        _fmt(result["slope"], 4, strip=True),
                        _fmt(result["b_cm"], 1),
                    ],
                    "worked": known == 100 and unknown == 80,
                }
            )
    notes = [
        "At balance M × a = X × b, so the graph of b against a "
        "has slope M / X and the balance distance at a = 20 cm "
        "is b = M × 20 / X.",
        "The worked run is M = 100 g, X = 80 g: slope 1.25, "
        "computed b = 25.0 cm at a = 20 cm, against the "
        "worked table's measured 25.2 cm.",
    ]
    return {
        "key": "moments",
        "title": "VARIATIONS — MOMENTS",
        "intro": (
            "A heavier known mass, a heavier unknown mass: each "
            "expected slope and balance distance below is "
            "computed from the template's worked values (M = "
            "100 g, X = 80 g), not measured and not fetched "
            "from anywhere. The inspector in section 01 "
            "recomputes the same numbers live."
        ),
        "columns": columns,
        "rows": rows,
        "notes": notes,
    }


def _titration(template_data: dict) -> dict:
    columns = [
        "Acid concentration (mol/dm3)",
        "Indicator",
        "Expected titre (cm3)",
        "Moles of acid (mol)",
    ]
    rows = []
    for acid in (0.05, 0.10, 0.20, 0.50, 1.00, 2.00):
        result = inspector_compute(
            "titration",
            {
                "sel-acid": acid,
                "sel-alkali": 0.0984,
                "sel-alkali-vol": 25,
                "sel-indicator": "phenolphthalein",
            },
        )
        if result is None:
            continue
        rows.append(
            {
                "cells": [
                    f"{acid:.2f}",
                    "phenolphthalein",
                    _fmt(result["titre_cm3"], 2),
                    f"{result['moles_mol']:.5f}",
                ],
                "worked": acid == 0.10,
            }
        )
    for indicator in ("methyl orange",):
        result = inspector_compute(
            "titration",
            {
                "sel-acid": 0.10,
                "sel-alkali": 0.0984,
                "sel-alkali-vol": 25,
                "sel-indicator": indicator,
            },
        )
        if result is None:
            continue
        rows.append(
            {
                "cells": [
                    "0.10",
                    f"{indicator} ({result['endpoint']})",
                    _fmt(result["titre_cm3"], 2),
                    f"{result['moles_mol']:.5f}",
                ],
                "worked": False,
            }
        )
    notes = [
        "Expected titre = c(alkali) × 25.0 / c(acid) with the "
        "worked alkali (0.0984 mol/dm3, 25.0 cm3 pipetted); "
        "the indicator changes only the endpoint colour, "
        "never the titre.",
        "A titre under about 10 cm3 carries a large percentage "
        "error from a single drop, so the strong-acid rows "
        "are expectations to check, not good practice: a "
        "dilute acid is the honest choice for a 25.0 cm3 "
        "pipette.",
        "The worked run is 0.100 mol/dm3 acid with "
        "phenolphthalein: titre 24.60 cm3, the mean of the "
        "concordant titres.",
    ]
    return {
        "key": "titration",
        "title": "VARIATIONS — TITRATION",
        "intro": (
            "A stronger or weaker acid, a different indicator: "
            "each expected titre below is computed from the "
            "template's worked values (25.0 cm3 of 0.0984 "
            "mol/dm3 alkali), not measured and not fetched "
            "from anywhere. The inspector in section 01 "
            "recomputes the same numbers live."
        ),
        "columns": columns,
        "rows": rows,
        "notes": notes,
    }


def _electrolysis(template_data: dict) -> dict:
    columns = [
        "Current (A)",
        "Time (s)",
        "Charge passed (C)",
        "Expected copper mass (g)",
    ]
    rows = []
    for current in (0.25, 0.50, 1.00):
        for time_s in (900, 1800):
            result = inspector_compute(
                "electrolysis",
                {"sel-current": current, "sel-time": time_s},
            )
            if result is None:
                continue
            rows.append(
                {
                    "cells": [
                        f"{current:.2f}",
                        _fmt(time_s, 0),
                        _fmt(result["charge_c"], 0),
                        _fmt(result["mass_g"], 3),
                    ],
                    "worked": current == 0.50 and time_s == 1800,
                }
            )
    notes = [
        "Charge Q = I × t; expected mass = 63.5 × Q / "
        "(2 × 96485) g, the template's own derived "
        "quantities (M = 63.5, n = 2, F = 96485 C/mol).",
        "Doubling the current doubles the deposit; halving "
        "the time halves it -- Faraday's first law, checked "
        "row by row.",
        "The worked run is 0.50 A for 1800 s: 900 C, 0.296 g "
        "of copper expected, against 0.29 g measured.",
    ]
    return {
        "key": "electrolysis",
        "title": "VARIATIONS — ELECTROLYSIS",
        "intro": (
            "More current, less time: each expected charge and "
            "copper mass below is computed from the template's "
            "worked values (0.50 A, 1800 s), not measured and "
            "not fetched from anywhere. The inspector in "
            "section 01 recomputes the same numbers live."
        ),
        "columns": columns,
        "rows": rows,
        "notes": notes,
    }


def _pendulum(template_data: dict) -> dict:
    columns = [
        "Length L (cm)",
        "Expected period T (s)",
        "Period squared (s²)",
    ]
    rows = []
    for length_cm in (50, 60, 70, 80, 90, 100, 110):
        result = inspector_compute(
            "pendulum", {"sel-length": length_cm / 100.0}
        )
        if result is None:
            continue
        rows.append(
            {
                "cells": [
                    _fmt(length_cm, 0),
                    _fmt(result["period_s"], 2),
                    _fmt(result["period2_s2"], 2),
                ],
                "worked": length_cm == 90,
            }
        )
    notes = [
        "Period T = 2π√(L / g) with g = 9.81 m/s²; the square "
        "of the period grows in proportion to L, which is "
        "what the period-squared-against-L graph checks.",
        "The worked run is L = 90 cm: computed T = 1.90 s, "
        "period squared 3.62 s², against the worked table's "
        "timed 1.91 s / 3.63 s² -- the gap is the timed runs' "
        "rounding, not a different formula.",
    ]
    return {
        "key": "pendulum",
        "title": "VARIATIONS — SIMPLE PENDULUM",
        "intro": (
            "A longer or shorter string: each expected period "
            "below is computed from the template's worked "
            "values (g = 9.81 m/s²), not measured and not "
            "fetched from anywhere. The inspector in section "
            "01 recomputes the same numbers live."
        ),
        "columns": columns,
        "rows": rows,
        "notes": notes,
    }


def _density(template_data: dict) -> dict:
    rows_data = [
        r for r in (
            (template_data.get("observation_spec") or {}).get("rows")
            or []
        )
        if isinstance(r, dict)
        and isinstance(r.get("relative_density_solid"), (int, float))
    ]
    solid_rds = []
    for row in rows_data:
        rd = float(row["relative_density_solid"])
        if rd not in solid_rds:
            solid_rds.append(rd)
    if not solid_rds:
        solid_rds = [7.8]
    columns = [
        "Solid relative density",
        "Liquid L relative density",
        "Wa (N)",
        "U_w (N)",
        "Ww (N)",
        "U_L (N)",
        "WL (N)",
    ]
    rows = []
    for solid_rd in solid_rds:
        for liquid_rd in (0.6, 0.8, 1.0, 1.2):
            result = inspector_compute(
                "density",
                {
                    "sel-solid-rd": solid_rd,
                    "sel-liquid-rd": liquid_rd,
                },
            )
            if result is None:
                continue
            rows.append({
                "cells": [
                    _fmt(solid_rd, 2),
                    _fmt(liquid_rd, 2),
                    _fmt(result["weight_air_n"], 2),
                    _fmt(result["upthrust_water_n"], 2),
                    _fmt(result["weight_water_n"], 2),
                    _fmt(result["upthrust_liquid_n"], 2),
                    _fmt(result["weight_liquid_n"], 2),
                ],
                "worked": solid_rd == 7.8 and liquid_rd == 0.8,
            })
    notes = [
        "Wa is held at the worked S3 (slotted mass) row, "
        "3.90 N. Upthrust in water U_w = Wa / (solid relative "
        "density); upthrust in liquid L U_L = (liquid relative "
        "density) × U_w for the same immersed volume; "
        "Ww = Wa − U_w and WL = Wa − U_L.",
        "The solid relative densities are the template's own "
        "five worked solids; the liquid relative densities "
        "bracket the worked liquid L (0.80). A liquid denser "
        "than water (relative density above 1) gives a larger "
        "upthrust in liquid L than in water, so WL falls "
        "below Ww.",
        "The worked run is solid relative density 7.80 in "
        "liquid L of relative density 0.80: Wa 3.90 N, "
        "Ww 3.40 N, WL 3.50 N, exactly the worked S3 row.",
    ]
    return {
        "key": "density",
        "title": "VARIATIONS — DENSITY AND UPTHRUST",
        "intro": (
            "A different solid, a different liquid: each "
            "expected weighing below is computed from the "
            "template's worked values (Wa held at the worked "
            "S3 row, 3.90 N), not measured and not fetched "
            "from anywhere. The inspector in section 01 "
            "recomputes the same numbers live."
        ),
        "columns": columns,
        "rows": rows,
        "notes": notes,
    }


def _optics(template_data: dict) -> dict:
    rows_data = [
        r for r in (
            (template_data.get("observation_spec") or {}).get("rows")
            or []
        )
        if isinstance(r, dict)
        and isinstance(r.get("i_deg"), (int, float))
    ]
    angles = []
    for row in rows_data:
        angle = float(row["i_deg"])
        if angle not in angles:
            angles.append(angle)
    if not angles:
        angles = [20.0, 30.0, 40.0, 50.0, 60.0]
    columns = [
        "Angle of incidence i (deg)",
        "Refractive index n",
        "sin i",
        "sin r",
        "Angle of refraction r (deg)",
    ]
    rows = []
    for angle in angles:
        for n in (1.33, 1.40, 1.50, 1.60):
            result = inspector_compute(
                "optics",
                {
                    "sel-incidence": angle,
                    "sel-refractive-index": n,
                },
            )
            if result is None:
                continue
            rows.append({
                "cells": [
                    _fmt(angle, 0),
                    _fmt(n, 2),
                    _fmt(result["sin_i"], 3),
                    _fmt(result["sin_r"], 3),
                    _fmt(result["r_deg"], 1),
                ],
                "worked": angle == 60.0 and n == 1.50,
            })
    notes = [
        "Snell's law: sin r = sin i / n, so r = arcsin(sin i "
        "/ n). The graph of sin i against sin r has slope n "
        "itself, whichever incidence angles are chosen.",
        "The incidence angles are the template's own worked "
        "angles; the refractive indices bracket the worked "
        "glass (n = 1.50). A larger n bends the ray further "
        "towards the normal, so r falls at every i.",
        "The worked run is i = 60 degrees at n = 1.50: "
        "computed r = 35.3 degrees, against the worked "
        "table's measured 35 degrees (n_row 1.51) -- the gap "
        "is the protractor's nearest degree, not a different "
        "glass.",
        "No mass for the glass block or pins is stated in "
        "the template, so no optics mass is invented for the "
        "stability budget: the payload is the arm alone "
        "unless a declared carrier mass is supplied.",
    ]
    return {
        "key": "optics",
        "title": "VARIATIONS — REFRACTION THROUGH A GLASS BLOCK",
        "intro": (
            "A steeper incidence angle, a different glass: "
            "each expected angle of refraction below is "
            "computed from Snell's law at the template's "
            "worked refractive index (n = 1.50), not measured "
            "and not fetched from anywhere. The inspector in "
            "section 01 recomputes the same numbers live."
        ),
        "columns": columns,
        "rows": rows,
        "notes": notes,
    }


def _numeric_options(axis: dict) -> list[float]:
    """The numeric settings one variation axis offers, from
    its stated values / values_seen / options or its stated
    range. Empty when the axis states no numbers -- none are
    invented. Unlike the inspector panel, there is NO cap on
    how many axes or values are shown: every recovered value
    appears (a range stepped finely is bounded at 64 settings
    so a runaway step cannot flood the section)."""
    for field in ("values", "values_seen", "options"):
        raw = axis.get(field)
        if isinstance(raw, (list, tuple)):
            values = []
            for item in raw:
                if _is_number(item) and float(item) not in values:
                    values.append(float(item))
            if values:
                return values
    low = high = step = None
    raw_range = axis.get("range")
    if isinstance(raw_range, (list, tuple)) and len(raw_range) >= 2:
        if _is_number(raw_range[0]) and _is_number(raw_range[1]):
            low, high = float(raw_range[0]), float(raw_range[1])
            if len(raw_range) >= 3 and _is_number(raw_range[2]):
                step = float(raw_range[2])
    elif isinstance(raw_range, dict):
        if _is_number(raw_range.get("min")) and _is_number(
            raw_range.get("max")
        ):
            low = float(raw_range["min"])
            high = float(raw_range["max"])
            if _is_number(raw_range.get("step")):
                step = float(raw_range.get("step"))
    if low is None and _is_number(axis.get("min")) and _is_number(
        axis.get("max")
    ):
        low, high = float(axis["min"]), float(axis["max"])
        if _is_number(axis.get("step")):
            step = float(axis["step"])
    if low is None or high is None or high < low:
        return []
    if high == low:
        return [low]
    if step and step > 0:
        values = []
        value = low
        while value <= high + 1e-9 and len(values) < 64:
            values.append(round(value, 6))
            value += step
        if values and values[-1] != high:
            values.append(high)
        return values
    return [
        round(low + (high - low) * index / 4.0, 6)
        for index in range(5)
    ]


def _is_number(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _normalised_name(name: str) -> str:
    return " ".join(str(name or "").strip().lower().split())


def _generated_axis_controls(template_data: dict) -> list[dict]:
    """Every numeric variation axis the generated practical's
    own data states, as inspector-style controls -- ALL of
    them, in the template's order, with every recovered value
    as a setting. The inspector panel caps its controls (a
    machine-panel limit, out of this module's scope); this
    section is the teacher-facing record, so it does not
    inherit that cap: a dropped axis here is a variation the
    video named that the teacher never sees. Axes with
    values come first from the stated variation axes, then
    topped up from the recovered readings' columns, so a
    recovered axis that was never declared as one (a
    magnification range, a column of counts) still appears."""
    metadata = template_data.get("generated_practical") or {}
    axes = []
    for source in (
        metadata.get("variation_axes")
        if isinstance(metadata, dict) else None,
        template_data.get("variation_axes"),
    ):
        if isinstance(source, (list, tuple)) and source:
            axes = [a for a in source if isinstance(a, dict)]
            break
    controls = []
    covered = set()
    for axis in axes:
        name = str(
            axis.get("name") or axis.get("axis")
            or axis.get("parameter") or ""
        ).strip()
        values = _numeric_options(axis)
        if not name or not values:
            continue
        unit = str(axis.get("unit", "") or "").strip()
        machine_only = axis.get("source") == "machine_only"
        suffix = (
            " (machine-only)" if machine_only
            else " (teacher to confirm)"
        )
        default = axis.get("value", axis.get("default"))
        default_value = (
            float(default)
            if _is_number(default) and float(default) in values
            else values[len(values) // 2]
            if len(values) > 2 and axis.get("range") is not None
            else values[0]
        )
        controls.append({
            "id": f"sel-axis-{len(controls)}",
            "label": name + suffix,
            "options": [
                {
                    "value": str(v),
                    "label": f"{v:g} {unit}".strip(),
                }
                for v in values
            ],
            "default": str(default_value),
        })
        covered.add(_normalised_name(name))
    spec = template_data.get("observation_spec") or {}
    columns = [
        c for c in (spec.get("columns") or [])
        if isinstance(c, dict)
    ]
    rows = [
        r for r in (spec.get("rows") or [])
        if isinstance(r, dict)
    ]
    for column in columns:
        key = column.get("key")
        label = str(column.get("label", key or "")).strip()
        if not key or not label:
            continue
        if _normalised_name(label) in covered or (
            _normalised_name(key) in covered
        ):
            continue
        values = []
        for row in rows:
            if _is_number(row.get(key)) and float(
                row[key]
            ) not in values:
                values.append(float(row[key]))
        if not values:
            continue
        unit = str(column.get("unit", "") or "").strip()
        controls.append({
            "id": f"sel-axis-{len(controls)}",
            "label": (
                f"{label} (recovered values — "
                "teacher to confirm)"
            ),
            "options": [
                {
                    "value": str(v),
                    "label": f"{v:g} {unit}".strip(),
                }
                for v in values
            ],
            "default": str(values[0]),
        })
        covered.add(_normalised_name(label))
    return controls


def _generated(template_data: dict) -> dict:
    """Variations for a generated practical: the axis settings
    its own data states (one axis varied at a time from the
    inspector defaults), or -- when no numeric axis was
    recovered -- the machine-only repeat/carriage plan. Every
    row is an inspector_compute call, and no row states a
    practical result, because none was recovered. ALL
    recovered axes appear here (see
    :func:`_generated_axis_controls`): no axis and no
    recovered reading is silently truncated to a first few."""
    step_count = len([
        s for s in (template_data.get("steps") or [])
        if isinstance(s, dict)
    ]) or 1
    axis_controls = _generated_axis_controls(template_data)
    defaults = {c["id"]: c["default"] for c in axis_controls}
    defaults.setdefault("sel-repeat", "1")
    defaults.setdefault("sel-speed", "100")
    defaults.setdefault("sel-step-count", str(step_count))
    labels = {c["id"]: c["label"] for c in axis_controls}
    columns = [
        "Variation",
        "Setting",
        "Repeat count",
        "Carriage speed (mm/s)",
        "Cycle estimate, machine-only (s)",
        "Status",
    ]
    rows = []
    if axis_controls:
        for control in axis_controls:
            for option in control["options"]:
                inputs = dict(defaults)
                inputs[control["id"]] = option["value"]
                result = inspector_compute("generated", inputs)
                if result is None:
                    continue
                rows.append({
                    "cells": [
                        labels[control["id"]],
                        option["label"],
                        _fmt(result["repeat_count"], 0),
                        _fmt(result["speed_mm_s"], 0),
                        _fmt(result["cycle_estimate_s"], 1),
                        "teacher to confirm — no practical "
                        "result stated",
                    ],
                    "worked": False,
                })
        notes = [
            "The settings above are every numeric variation "
            "axis / recovered quantity value the generated "
            "practical's own data states -- all of them, not "
            "the first few -- varied one at a time from the "
            "inspector defaults. They are settings for a "
            "teacher to confirm, not results: no worked result "
            "was recovered from the video, and none is stated "
            "here.",
            "The cycle estimate is machine-only: generated "
            "steps × repeat count × a nominal 200 mm of "
            "carriage travel per step, at the stated speed "
            "(never above the 250 mm/s cap). It plans the "
            "machine; it predicts nothing about the "
            "practical.",
        ]
        intro = (
            "What the generated practical's own data says can "
            "change, and the machine plan for each setting. "
            "Nothing here is a measured or expected practical "
            "result -- a teacher confirms the axes, the "
            "readings and the method before any run."
        )
    else:
        for repeat in (1, 2, 3, 5):
            for carriage in (-200, 0, 200):
                inputs = dict(defaults)
                inputs["sel-repeat"] = str(repeat)
                inputs["sel-carriage"] = str(carriage)
                result = inspector_compute("generated", inputs)
                if result is None:
                    continue
                rows.append({
                    "cells": [
                        "Step repeat count / carriage position "
                        "(machine-only)",
                        f"{repeat}× / {carriage:+d} mm",
                        _fmt(result["repeat_count"], 0),
                        _fmt(result["speed_mm_s"], 0),
                        _fmt(result["cycle_estimate_s"], 1),
                        "machine-only — not a practical "
                        "variation",
                    ],
                    "worked": False,
                })
        notes = [
            "No numeric variation axis was recovered from "
            "the video, so no practical variation is stated. "
            "The rows above are machine-only: how often the "
            "generated steps repeat and where the carriage "
            "stands, for a teacher to set once the method is "
            "confirmed.",
            "The cycle estimate is machine-only: generated "
            "steps × repeat count × a nominal 200 mm of "
            "carriage travel per step, at the stated speed "
            "(never above the 250 mm/s cap). It plans the "
            "machine; it predicts nothing about the "
            "practical.",
        ]
        # Valueless explicit axes are named here, not silently
        # dropped: the video named these variations, but no
        # range was recovered for them, so no inspector control
        # could be built -- a teacher sets the values. (The
        # axes themselves carry the same note in the generated
        # metadata; this note is the teacher-visible copy, in
        # the section the teacher actually reads.)
        named = []
        generated = template_data.get("generated_practical") or {}
        for axis in generated.get("variation_axes") or []:
            if not isinstance(axis, dict):
                continue
            if axis.get("source") != "explicit_from_video_analysis":
                continue
            if any(
                axis.get(field_name)
                for field_name in (
                    "values", "values_seen", "options", "range"
                )
            ):
                continue
            name = str(axis.get("name") or "").strip()
            if name and name not in named:
                named.append(name)
        if named:
            notes.append(
                "The video also named these variation axes, but "
                "no range was recovered for them, so no setting "
                "is stated here — teacher to set the values: "
                + "; ".join(named)
                + "."
            )
        intro = (
            "No practical variation was recovered from the "
            "video, so this section states the machine-only "
            "plan instead -- repeat count and carriage "
            "position -- and says so plainly. A teacher "
            "confirms the method before any run."
        )
    return {
        "key": "generated",
        "title": "VARIATIONS — GENERATED PRACTICAL "
        "(TEACHER TO CONFIRM)",
        "intro": intro,
        "columns": columns,
        "rows": rows,
        "notes": notes,
    }


_BUILDERS = {
    "hooke": _hooke,
    "moments": _moments,
    "titration": _titration,
    "electrolysis": _electrolysis,
    "pendulum": _pendulum,
    "density": _density,
    "optics": _optics,
    "generated": _generated,
}


def build_variations(template_data: dict) -> dict | None:
    """The variations for one template, as data for the
    blueprint's variations section. None for an unknown
    non-generated template."""
    key = practical_key_for_template(template_data)
    if key is None:
        return None
    builder = _BUILDERS.get(key)
    if builder is None:
        return None
    try:
        return builder(template_data or {})
    except Exception:
        return None
