"""Anti-pendulum rule (docs/SCOPE_FREEZE.md, as amended 2026-12-07):
a practical's WORKED VALUES are template DATA only. What the scan
still forbids in core is what is still specific to the pendulum
demo: its timing mark (``fiducial``) and its graph symbols (``T²`` /
``T^2`` / ``4π²``). The 2026-12-07 amendment records why the
original wider list no longer applies: ``pendulum`` / ``bob`` are
routing keys and parts-database apparatus names for the five
practicals, ``retort`` is generic lab apparatus priced as a part,
and ``gravity`` / ``9.81`` are universal physics shared by Hooke,
the pendulum and the stability budget alike. The worked values
themselves -- readings, results, apparatus lists -- are still
data-only, and other tests prove it.

Alphabetic terms are matched as whole words: a naive substring scan
false-positives on ordinary identifiers, so word boundaries are
required. Symbolic terms (``t^2``) are matched as substrings --
they cannot hide inside an innocent identifier.
"""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "mimforge"

# Alphabetic terms: whole-word match only. Only the pendulum's
# timing mark remains here: the practical keys, apparatus names
# and universal physics the original list also forbade are the
# amended scope (see the module docstring), not leaks.
WORD_TERMS = [
    "fiducial",
]

# Symbolic terms: substring match. The pendulum's graph symbols
# stay forbidden as core fields, variables or labels.
SUBSTRING_TERMS = [
    "t\u00b2",  # T²
    "t^2",
    "4\u03c0\u00b2",  # 4π² (the demo's slope formula)
]


def scan_text(text: str) -> list[str]:
    """Return the forbidden terms found in ``text`` (lower-cased)."""
    lowered = text.lower()
    found = []
    for term in WORD_TERMS:
        # Bounded by anything that is not a letter: a snake_case
        # identifier (``load_bob_position``) is a leak, while the
        # letters inside a longer word (``QComboBox``) are not.
        if re.search(r"(?<![a-z])" + re.escape(term) + r"(?![a-z])", lowered):
            found.append(term)
    for term in SUBSTRING_TERMS:
        if term.lower() in lowered:
            found.append(term)
    return found


def core_files() -> list[Path]:
    files = []
    for path in SRC.rglob("*.py"):
        if "templates" in path.parts:
            continue  # template data + its loader are allowed specifics
        files.append(path)
    return files


def test_core_contains_no_demo_specific_terms():
    failures = []
    for path in core_files():
        for term in scan_text(path.read_text(encoding="utf-8")):
            failures.append(f"{path.name}: forbidden term {term!r}")
    assert not failures, (
        "Demo-specific terms leaked into core code:\n" + "\n".join(failures)
    )


def test_scan_actually_covers_core_modules():
    names = {p.name for p in core_files()}
    assert {"__init__.py", "models.py", "config.py"} <= names


def test_scan_catches_real_leaks_but_not_ordinary_identifiers():
    # A real leak, written as a word, is caught ...
    assert "fiducial" in scan_text("cross the fiducial mark")
    assert "t^2" in scan_text("y = t^2")
    assert "t\u00b2" in scan_text("plot T\u00b2 against L")
    # ... while an ordinary identifier that merely contains the
    # letters is not a leak ...
    assert scan_text("from PySide6.QtWidgets import QComboBox") == []
    assert scan_text("self.length_selector = QComboBox()") == []
    # ... and the amended scope is not a leak: practical keys,
    # apparatus names and universal physics are core's own
    # business now (docs/SCOPE_FREEZE.md amendment 2026-12-07).
    assert scan_text("# the pendulum swings here") == []
    assert scan_text("x = load_bob_position()") == []
    assert scan_text("g = 9.81") == []
    assert scan_text("centre of gravity") == []
