"""Deliver panel: risk sign-off, checked code, blueprint export
and the optional final touches.

This is the surface for the delivery path: the risk assessment a
named teacher must sign before anything is exported, the
controller code that is handed over only when its safety check
passes, and the blueprint document -- the one end export, a single
self-contained HTML file that carries everything for the project.
An optional final-touches pass can send the blueprint's prose to
our cloud AI service for polishing; the teacher reviews exactly
what changed (words and figures) and approves or disapproves
before anything is written, and the local blueprint is complete
without it. The panel holds no engine logic -- every action
delegates to the host window, which owns the project, the gate
and the dialogs.
"""

from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..codegen import qnx_summary_lines
from .icons import make_icon
from .main_window import ACCENT, MUTED, TEXT, mono_font, prose_font

#: The QNX section's text: the two-process architecture, the
#: /dev/mimforge resource manager, the SCHED_FIFO priority table,
#: the host-verified fault-injection results, and the plain
#: host-verified / pending-SDP labels -- all from codegen's single
#: summary, so the panel cannot drift from the package or dossier.
QNX_SUMMARY = "\n".join(qnx_summary_lines())


def _plate(text: str) -> QLabel:
    label = QLabel(f"■ {text}")
    label.setFont(mono_font(12, bold=True))
    label.setStyleSheet(f"color: {TEXT};")
    return label


def _caption(text: str) -> QLabel:
    label = QLabel(text)
    label.setFont(mono_font(9, bold=True))
    label.setStyleSheet(f"color: {MUTED};")
    return label


def _status(text: str) -> QLabel:
    label = QLabel(text)
    label.setFont(mono_font(10, bold=True))
    label.setStyleSheet(f"color: {ACCENT};")
    label.setWordWrap(True)
    return label


class PolishReviewDialog(QDialog):
    """The final-touches review: exactly what the polish changed,
    section by section, before the teacher decides.

    ``summary_entries`` is the change summary for the polished
    prose (one entry per changed section, each carrying its
    ``title`` and the figure tokens ``figures_before`` /
    ``figures_after`` with a ``figures_changed`` flag). A section
    whose figures are untouched is stated as words-only; a section
    whose figures moved lists the differing tokens before/after,
    so nothing numeric can slip through unreviewed. Approving
    exports the polished blueprint; disapproving keeps the local
    document exactly as it was.
    """

    def __init__(self, summary_entries: list[dict], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Final touches — review the changes")
        layout = QVBoxLayout(self)
        layout.addWidget(_plate("FINAL TOUCHES — REVIEW THE CHANGES"))
        self.review_view = QPlainTextEdit()
        self.review_view.setFont(prose_font(10))
        self.review_view.setReadOnly(True)
        self.review_view.setPlainText(self._summary_text(summary_entries))
        layout.addWidget(self.review_view, stretch=1)
        row = QHBoxLayout()
        self.approve_button = QPushButton(
            "APPROVE — EXPORT THE POLISHED BLUEPRINT"
        )
        self.approve_button.setFont(mono_font(10, bold=True))
        self.approve_button.clicked.connect(self.accept)
        row.addWidget(self.approve_button)
        self.disapprove_button = QPushButton(
            "DISAPPROVE — KEEP MY LOCAL DOCUMENT"
        )
        self.disapprove_button.setFont(mono_font(10, bold=True))
        self.disapprove_button.clicked.connect(self.reject)
        row.addWidget(self.disapprove_button)
        layout.addLayout(row)

    @staticmethod
    def _summary_text(summary_entries: list[dict]) -> str:
        entries = summary_entries or []
        if not entries:
            return (
                "NO TEXT CHANGED — THE POLISHED VERSION MATCHES "
                "YOUR LOCAL DOCUMENT"
            )
        lines: list[str] = []
        for entry in entries:
            if lines:
                lines.append("")
            lines.append(str(entry.get("title", "") or "Section"))
            before = [str(tok) for tok in entry.get("figures_before") or []]
            after = [str(tok) for tok in entry.get("figures_after") or []]
            if not entry.get("figures_changed"):
                lines.append("WORDS ONLY — NO FIGURES CHANGED")
                continue
            lines.append("FIGURES CHANGED:")
            for tok in before:
                lines.append(f"  BEFORE: {tok}")
            for tok in after:
                lines.append(f"  AFTER: {tok}")
        return "\n".join(lines)


class DeliverPanel(QWidget):
    """Sign-off + code generation + blueprint export for one project."""

    def __init__(self, host, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.host = host
        layout = QVBoxLayout(self)
        layout.addWidget(_plate("DELIVER — SIGN-OFF + EXPORT"))
        self.project_label = _status("PROJECT: —")
        layout.addWidget(self.project_label)

        layout.addWidget(
            _caption(
                "RISK ASSESSMENT — A TEACHER SIGNS BEFORE ANY EXPORT"
            )
        )
        self.assessment_view = QPlainTextEdit()
        # The assessment is prose a teacher reads and signs --
        # the grotesque, per the type audit. The code view and
        # every readout on this panel stay mono.
        self.assessment_view.setFont(prose_font(10))
        self.assessment_view.setReadOnly(True)
        self.assessment_view.setPlainText("No project open.")
        layout.addWidget(self.assessment_view, stretch=1)
        self.signoff_label = _status("SIGN-OFF: NOT SIGNED")
        layout.addWidget(self.signoff_label)
        sign_row = QHBoxLayout()
        self.teacher_edit = QLineEdit()
        self.teacher_edit.setFont(mono_font(10))
        self.teacher_edit.setPlaceholderText("Teacher's full name")
        sign_row.addWidget(self.teacher_edit, stretch=1)
        self.sign_button = QPushButton("✎  SIGN THE ASSESSMENT")
        self.sign_button.setFont(mono_font(10, bold=True))
        self.sign_button.setIcon(make_icon("sign", 18))
        self.sign_button.setIconSize(QSize(18, 18))
        self.sign_button.clicked.connect(self._on_sign)
        sign_row.addWidget(self.sign_button)
        layout.addLayout(sign_row)
        self.blueprint_button = QPushButton(
            "⬆  EXPORT BLUEPRINT DOCUMENT (HTML)"
        )
        self.blueprint_button.setFont(mono_font(11, bold=True))
        self.blueprint_button.setIcon(make_icon("export", 20))
        self.blueprint_button.setIconSize(QSize(20, 20))
        self.blueprint_button.clicked.connect(
            lambda: self.host.export_blueprint()
        )
        layout.addWidget(self.blueprint_button)
        self.blueprint_caption = _caption(
            "ONE FILE — EVERYTHING FOR THIS PROJECT IS INSIDE IT"
        )
        layout.addWidget(self.blueprint_caption)
        # The final-touches button is neutral on purpose: the
        # step sends the blueprint's prose for polishing and the
        # teacher reviews every change before anything is
        # applied. Naming the service on the button would break
        # the invisibility rule (no model / service / cloud
        # wording in workflow UI), and making the step automatic
        # would send prose without a tap -- so the button stays
        # an explicit tap, with a neutral label.
        self.touches_button = QPushButton(
            "✦  POLISH THIS BLUEPRINT"
        )
        self.touches_button.setFont(mono_font(11, bold=True))
        self.touches_button.setIcon(make_icon("check", 20))
        self.touches_button.setIconSize(QSize(20, 20))
        self.touches_button.clicked.connect(
            lambda: self.host.final_touches()
        )
        layout.addWidget(self.touches_button)
        self.touches_caption = _caption(
            "OPTIONAL — THE LOCAL BLUEPRINT IS COMPLETE WITHOUT "
            "THE FINAL TOUCHES"
        )
        layout.addWidget(self.touches_caption)

        layout.addWidget(
            _caption("CONTROLLER CODE — CHECKED BEFORE IT IS SAVED")
        )
        self.generate_button = QPushButton("⚙  GENERATE CONTROLLER CODE")
        self.generate_button.setFont(mono_font(10, bold=True))
        self.generate_button.setIcon(make_icon("gear", 18))
        self.generate_button.setIconSize(QSize(18, 18))
        self.generate_button.clicked.connect(
            lambda: self.host.generate_code()
        )
        layout.addWidget(self.generate_button)
        self.code_view = QPlainTextEdit()
        self.code_view.setFont(mono_font(9))
        self.code_view.setReadOnly(True)
        self.code_view.setPlainText("No code generated yet.")
        layout.addWidget(self.code_view, stretch=1)

        layout.addWidget(
            _caption(
                "QNX CONTROL SYSTEM — TWO PROCESSES, HOST-VERIFIED"
            )
        )
        self.qnx_view = QPlainTextEdit()
        self.qnx_view.setFont(mono_font(9))
        self.qnx_view.setReadOnly(True)
        self.qnx_view.setPlainText(QNX_SUMMARY)
        layout.addWidget(self.qnx_view, stretch=1)

        self.status_label = _status("STATUS: READY")
        layout.addWidget(self.status_label)

    # ------------------------------------------------------------- display

    def show_project(self, title: str | None, assessment) -> None:
        self.project_label.setText(f"PROJECT: {title or '—'}")
        self.show_assessment(assessment)

    def show_assessment(self, assessment) -> None:
        if assessment is None:
            self.assessment_view.setPlainText("No project open.")
            self.signoff_label.setText("SIGN-OFF: NOT SIGNED")
            return
        lines = [
            f"HAZARDS — {len(assessment.hazards)} RECORDED",
            "",
        ]
        for hazard in assessment.hazards:
            lines.append(
                f"• [{hazard.severity} / {hazard.likelihood}] "
                f"{hazard.description}"
            )
            lines.append(f"  Control: {hazard.mitigation}")
        self.assessment_view.setPlainText("\n".join(lines))
        if assessment.signed:
            self.signoff_label.setText(
                f"SIGN-OFF: SIGNED BY {assessment.signed_by} — EXPORT OPEN"
            )
        else:
            self.signoff_label.setText(
                "SIGN-OFF: NOT SIGNED — EXPORT STAYS CLOSED"
            )

    def show_code(self, bundle) -> None:
        lines = [
            "SAFETY CHECK — CONTROLLER: PASSED",
            "SAFETY CHECK — CONTROL PANEL: PASSED",
            "",
            bundle.controller,
        ]
        self.code_view.setPlainText("\n".join(lines))

    def show_code_failure(self, message: str) -> None:
        self.code_view.setPlainText(
            "SAFETY CHECK — FAILED\n\n" + message
        )

    def set_status(self, text: str) -> None:
        self.status_label.setText(f"STATUS: {text}")

    # --------------------------------------------------------------- slots

    def _on_sign(self) -> None:
        self.host.sign_assessment(self.teacher_edit.text())
