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
the five known practicals -- an unknown template gets no
variations, never guessed ones.
"""

from __future__ import annotations

import math

from .blueprint3d import inspector_compute, practical_key_for_template

__all__ = ["build_variations", "payload_for_template"]

_G = 9.81

#: The Hooke working limit, in mm -- the same 300 mm the
#: inspector cuts the load range at (see blueprint3d).
_HOOKE_LIMIT_MM = 300.0


def payload_for_template(template_data: dict) -> float:
    """The heaviest mass the practical's worked data has the
    robot's arm carry, in kg -- the stability budget's worst
    case. Hooke: the top slotted load. Moments: the heaviest
    mass the arm slides (the known mass). Electrolysis: the
    cathode the arm lifts out (its final weighed mass).
    Pendulum and titration give the arm no load to carry, so
    0: the budget is then the arm alone. A template whose
    rows do not parse gives 0 rather than a guessed load."""
    key = practical_key_for_template(template_data)
    rows = ((template_data or {}).get("observation_spec") or {}).get(
        "rows"
    ) or []
    try:
        if key == "hooke":
            masses = [
                float(r["mass_g"])
                for r in rows
                if isinstance(r.get("mass_g"), (int, float))
            ]
            return max(masses) / 1000.0 if masses else 0.0
        if key == "moments":
            masses = [
                float(r["known_mass_g"])
                for r in rows
                if isinstance(r.get("known_mass_g"), (int, float))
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


_BUILDERS = {
    "hooke": _hooke,
    "moments": _moments,
    "titration": _titration,
    "electrolysis": _electrolysis,
    "pendulum": _pendulum,
}


def build_variations(template_data: dict) -> dict | None:
    """The variations for one template, as data for the
    blueprint's variations section. None for an unknown
    template."""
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
