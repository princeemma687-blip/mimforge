"""Blueprint-wave UI: the Deliver panel's ONLY end export is the
blueprint document, and the final touches are an optional polish
pass through our cloud AI service -- reviewed section by section
(words and figures) and exported only on the teacher's approval.

Driven the way a teacher drives it: real button clicks and real
host methods on the real window, offscreen, with stubs only at
the documented seams (the save dialog, the stations service, the
review dialog's exec).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="PySide6 not installed")

from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QDialog,
    QFileDialog,
)

from mimforge.ui.deliver import PolishReviewDialog  # noqa: E402
from mimforge.ui.main_window import MainWindow  # noqa: E402

try:  # The real result type, when the stations module carries it.
    from mimforge.muse_stations import PolishResult
except ImportError:  # pragma: no cover - stand-in with the same shape
    class PolishResult:  # type: ignore[no-redef]
        """Stand-in with the PolishResult attributes the UI uses."""

        def __init__(self, status, sections=None, dropped=None):
            self.status = status
            self.sections = sections or {}
            self.dropped = dropped or {}

        def plain(self) -> str:
            if self.status == "ok":
                return "FINAL TOUCHES — POLISHED TEXT READY"
            if self.status == "not_set_up":
                return (
                    "FINAL TOUCHES — NOT SET UP — THE SERVICE "
                    "SERVICE IS NOT CONNECTED IN THIS COPY"
                )
            return "FINAL TOUCHES — THE SERVICE DID NOT ANSWER"

        def to_dict(self) -> dict:
            return {"status": self.status, "sections": self.sections}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _window(tmp_path) -> MainWindow:
    return MainWindow(projects_dir=tmp_path / "projects")


def _create_via_clicks(window: MainWindow, title="Final Touches Lesson"):
    panel = window.projects_panel
    panel.template_combo.setCurrentIndex(
        panel.template_combo.findData("pendulum")
    )
    panel.title_edit.setText(title)
    panel.create_button.click()
    assert window.current_project is not None
    return window.current_project


def _sign(window: MainWindow) -> None:
    panel = window.deliver_panel
    panel.teacher_edit.setText("A Teacher")
    panel.sign_button.click()
    assert "SIGNED BY A Teacher" in panel.signoff_label.text()


def _save_dialog(monkeypatch, target) -> list:
    calls = []

    def fake(*a, **k):
        calls.append(a)
        return (str(target), "") if target else ("", "")

    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(fake))
    return calls


class _StubStations:
    """The stations-service seam: returns a prepared result and
    records the sections it was handed."""

    configured = True

    def __init__(self, result):
        self.result = result
        self.sections_seen = None

    def polish_document(self, sections):
        self.sections_seen = sections
        if callable(self.result):
            return self.result(sections)
        return self.result


def _polished_ok(sections):
    """An ok result that changes one section's words AND adds a
    figure, so the change summary must flag the figure."""
    assert sections, "the blueprint offered no polishable sections"
    first = sections[0]
    polished = {
        first["id"]: first["text"] + " Polishedmarkerword over 9999 mm."
    }
    return PolishResult(status="ok", sections=polished)


# ------------------------------------------------------------- (a) surface


def test_deliver_panel_exposes_only_the_blueprint_export(app, tmp_path):
    window = _window(tmp_path)
    panel = window.deliver_panel
    assert panel.blueprint_button.isEnabled()
    assert panel.touches_button.isEnabled()
    assert "EXPORT BLUEPRINT DOCUMENT (HTML)" in panel.blueprint_button.text()
    assert not hasattr(panel, "export_button")
    assert not hasattr(panel, "production_button")


# ------------------------------------------------------- (b) binding copy


def test_final_touches_copy_is_neutral(app, tmp_path):
    """The final-touches button is neutral: the step is an explicit
    tap with teacher review, so the button says what it does
    (polish) without naming the service, the model, or the cloud
    -- the invisibility rule for workflow UI. Making the step
    automatic instead would send prose without a tap, so the
    button stays, with a neutral label."""
    window = _window(tmp_path)
    panel = window.deliver_panel
    assert panel.touches_button.text() == "✦  POLISH THIS BLUEPRINT"
    assert "cloud ai service" not in panel.touches_button.text().lower()
    assert "OPTIONAL" in panel.touches_caption.text()
    assert (
        "THE LOCAL BLUEPRINT IS COMPLETE WITHOUT THE FINAL TOUCHES"
        in panel.touches_caption.text()
    )
    assert "ONE FILE" in panel.blueprint_caption.text()
    # The binding copy rule: the forbidden wording appears in none
    # of this feature's button or caption strings, in the widgets
    # or in the deliver module's source for them.
    for text in (
        panel.blueprint_button.text(),
        panel.blueprint_caption.text(),
        panel.touches_button.text(),
        panel.touches_caption.text(),
    ):
        assert "Muse" not in text
        assert "cloud" not in text.lower()
        assert not re.search(r"\bai\b", text, re.IGNORECASE)
    source = Path(
        __file__
    ).resolve().parents[1].joinpath(
        "src", "mimforge", "ui", "deliver.py"
    ).read_text(encoding="utf-8")
    feature_strings = re.findall(
        r'"([^"\n]*(?:BLUEPRINT DOCUMENT|POLISH THIS BLUEPRINT|ONE FILE|'
        r'LOCAL BLUEPRINT IS COMPLETE)[^"\n]*)"',
        source,
    )
    assert feature_strings, "the feature's copy strings were not found"
    for text in feature_strings:
        assert "Muse" not in text
        assert "cloud" not in text.lower()


# ------------------------------------------------- (c) the blueprint gate


def test_export_blueprint_unsigned_refuses_and_writes_nothing(
    app, tmp_path
):
    window = _window(tmp_path)
    _create_via_clicks(window)
    target = tmp_path / "blueprint.html"
    assert window.export_blueprint(path=target) is None
    assert not target.exists()
    assert "EXPORT REFUSED" in window.deliver_panel.status_label.text()
    assert "SIGN" in window.deliver_panel.status_label.text()


def test_export_blueprint_signed_writes_the_document(app, tmp_path):
    window = _window(tmp_path)
    _create_via_clicks(window)
    _sign(window)
    target = tmp_path / "blueprint.html"
    out = window.export_blueprint(path=target)
    assert out is not None and target.is_file()
    text = target.read_text(encoding="utf-8")
    assert "blueprint-3d" in text
    assert "BLUEPRINT SAVED" in window.deliver_panel.status_label.text()


# ------------------------------------------------------ (d) final touches


def test_final_touches_approved_exports_the_polished_blueprint(
    app, tmp_path, monkeypatch
):
    window = _window(tmp_path)
    _create_via_clicks(window)
    _sign(window)
    stub = _StubStations(_polished_ok)
    window.stations_service = stub
    target = tmp_path / "polished.html"
    _save_dialog(monkeypatch, target)
    monkeypatch.setattr(
        PolishReviewDialog,
        "exec",
        lambda self: QDialog.DialogCode.Accepted,
    )
    out = window.final_touches()
    assert stub.sections_seen, "the service never received the sections"
    assert out is not None and target.is_file()
    text = target.read_text(encoding="utf-8")
    assert "Polishedmarkerword" in text
    assert "9999" in text
    assert "BLUEPRINT SAVED" in window.deliver_panel.status_label.text()


def test_final_touches_disapproved_exports_nothing(
    app, tmp_path, monkeypatch
):
    window = _window(tmp_path)
    _create_via_clicks(window)
    _sign(window)
    stub = _StubStations(_polished_ok)
    window.stations_service = stub
    target = tmp_path / "polished.html"
    _save_dialog(monkeypatch, target)
    monkeypatch.setattr(
        PolishReviewDialog,
        "exec",
        lambda self: QDialog.DialogCode.Rejected,
    )
    assert window.final_touches() is None
    assert not target.exists()
    assert (
        "FINAL TOUCHES DISAPPROVED"
        in window.deliver_panel.status_label.text()
    )


def test_final_touches_not_set_up_shows_plain_status_and_no_dialog(
    app, tmp_path, monkeypatch
):
    window = _window(tmp_path)
    _create_via_clicks(window)
    _sign(window)
    result = PolishResult(status="not_set_up")
    window.stations_service = _StubStations(result)
    target = tmp_path / "polished.html"
    _save_dialog(monkeypatch, target)
    dialog_calls = []
    monkeypatch.setattr(
        PolishReviewDialog,
        "exec",
        lambda self: dialog_calls.append(self)
        or QDialog.DialogCode.Accepted,
    )
    assert window.final_touches() is None
    assert dialog_calls == [], "a review dialog opened for a failed polish"
    assert not target.exists()
    assert result.plain() in window.deliver_panel.status_label.text()


# ------------------------------------------------- the review dialog itself


def test_polish_review_dialog_states_words_and_figures(app):
    summary = [
        {
            "id": "spec:description",
            "title": "Specification — what the machine does",
            "figures_before": [],
            "figures_after": [],
            "figures_changed": False,
        },
        {
            "id": "build:step:1",
            "title": "Build step 1 — Base frame",
            "figures_before": ["100 mm"],
            "figures_after": ["120 mm"],
            "figures_changed": True,
        },
    ]
    dialog = PolishReviewDialog(summary)
    text = dialog.review_view.toPlainText()
    assert "Specification — what the machine does" in text
    assert "WORDS ONLY — NO FIGURES CHANGED" in text
    assert "FIGURES CHANGED:" in text
    assert "  BEFORE: 100 mm" in text
    assert "  AFTER: 120 mm" in text
    dialog.approve_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted

    dialog2 = PolishReviewDialog(summary)
    dialog2.disapprove_button.click()
    assert dialog2.result() == QDialog.DialogCode.Rejected

    empty = PolishReviewDialog([])
    assert (
        "NO TEXT CHANGED — THE POLISHED VERSION MATCHES YOUR "
        "LOCAL DOCUMENT" in empty.review_view.toPlainText()
    )
