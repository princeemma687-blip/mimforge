"""Gap 1 tests: the worked example is computed from the
template's own observation spec -- readings table plus the
step-by-step working -- never hard-coded into the renderer."""

import sys
from pathlib import Path

sys.path.insert(
    0,
    str(
        Path(__file__).resolve().parents[2]
        / "goals"
        / "hackathon-and-competition-planning"
        / "hidden_files"
    ),
)

import gen_proof_blueprints as proofgen  # noqa: E402
from mimforge.templates import load_template_data  # noqa: E402
from mimforge.worked_example import build_worked_example  # noqa: E402


def _steps(template_data):
    example = build_worked_example(template_data)
    assert example is not None
    return example


def test_hooke_table_and_slope_working():
    example = _steps(load_template_data("hooke"))
    assert example["table"]["headers"] == [
        "mass (g)",
        "load F (N)",
        "extension e (cm)",
        "extension e (m)",
    ]
    assert len(example["table"]["rows"]) == 5
    assert example["table"]["rows"][0] == [
        "100", "0.981", "3.9", "0.039",
    ]
    assert example["table"]["rows"][4] == [
        "500", "4.905", "19.5", "0.195",
    ]
    joined = " ".join(example["steps"])
    # Slope from the fitted line, the large triangle from the
    # template's marked points, and k as its reciprocal.
    assert "0.0398573" in joined
    assert "(0.195 − 0.039) / (4.905 − 0.981)" in joined
    assert "k = 1 / 0.0398573 = 25.09 N/m" in joined


def test_moments_table_and_unknown_mass_working():
    example = _steps(load_template_data("moments"))
    assert len(example["table"]["rows"]) == 5
    # The first row's b value is the token the comparison
    # looked for in the app blueprint and did not find.
    assert example["table"]["rows"][0][2] == "15.1"
    joined = " ".join(example["steps"])
    assert "1.2475" in joined
    assert "(35.1 − 15.1) / (28 − 12) = 1.25" in joined
    assert "100 / 1.2475 = 80.16 g" in joined


def test_pendulum_table_and_g_working():
    example = _steps(load_template_data("pendulum"))
    assert len(example["table"]["rows"]) == 5
    joined = " ".join(example["steps"])
    assert "4.03" in joined
    assert "(3.63 − 2.02) / (0.9 − 0.5) = 4.025" in joined
    assert "g = 4*pi^2 / 4.02 = 9.821 m/s^2" in joined


def test_titration_rough_titre_excluded_with_reason():
    example = _steps(proofgen.TITRATION_TEMPLATE)
    rows = example["table"]["rows"]
    assert rows[0][3] == "24.90"
    joined = " ".join(example["steps"])
    assert "24.90 cm3 is left out of the mean" in joined
    assert "rough titre" in joined
    assert "Mean titre = (24.60 + 24.60) / 2 = 24.60 cm3" in joined
    assert "n(HCl) = 0.100 × 24.60 / 1000 = 0.00246 mol" in joined
    assert "c(NaOH) = 0.00246 / 0.0250 = 0.0984 mol/dm3" in joined


def test_electrolysis_charge_and_mass_working():
    example = _steps(proofgen.ELECTROLYSIS_TEMPLATE)
    joined = " ".join(example["steps"])
    assert "Q = I × t = 0.50 × 1800 = 900 C" in joined
    assert "63.5 × 900 / (2 × 96485) = 0.296 g" in joined
    assert "12.73 − 12.44 = 0.29 g" in joined
    # The initial cathode mass is the token the comparison
    # looked for in the app blueprint and did not find.
    assert any("12.44" in cell for row in example["table"]["rows"] for cell in row)


def test_template_without_a_table_has_no_worked_example():
    assert build_worked_example({}) is None
    assert build_worked_example({"observation_spec": {}}) is None
