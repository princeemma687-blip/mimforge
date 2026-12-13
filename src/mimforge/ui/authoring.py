"""Authoring editor panel (plan Phase 2.4).

The teacher reviews the auto-drafted steps one by one: reads the draft
wording, edits it in place, checks the apparatus and safety notes, and
approves or rejects each step. Nothing is final until approved -- every
auto-generated artefact stays visibly a *draft* until the teacher
approves it. The panel works on an in-memory ``AuthoringDraft``; the
caller persists it (e.g. as a project record) via ``current_draft()``.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..structuring import AuthoringDraft
from .icons import make_icon
from .main_window import (
    ACCENT,
    MONO_FAMILY,
    MUTED,
    PANEL_BG,
    TEXT,
    mono_font,
    prose_font,
)


class AuthoringPanel(QWidget):
    """Step-by-step authoring editor following the design rule: dark
    charcoal, one electric accent, mono type, mission-control plates."""

    #: Emitted when the teacher asks to build the lesson package
    #: from the approved draft. The shell owns the assembly.
    build_lesson_requested = Signal()

    #: Emitted when the teacher asks to import a demonstration
    #: recording. The shell owns the file dialog and the pipeline.
    import_requested = Signal()

    #: Emitted when the teacher asks to import one still photo.
    photo_requested = Signal()

    #: Emitted when the teacher asks for the assisted analysis of
    #: the current video. Nothing is sent before this signal.
    assisted_requested = Signal()

    #: Emitted when the teacher asks to build from the
    #: imported video: the sampled frames go to the online
    #: stations, a known practical is applied at HIGH confidence
    #: or a generated practical is built for teacher
    #: confirmation. Nothing is sent before this signal. (In a
    #: from-video project, adding the video itself is that
    #: consent, labelled on the import button.)
    muse_analysis_requested = Signal()

    #: Emitted when the teacher asks to draft from a transcript
    #: file instead (the fallback when a recording's speech cannot
    #: be read on this computer). The shell owns the pipeline.
    transcript_requested = Signal()

    #: Emitted whenever the teacher changes the draft (approve,
    #: reject, edit) so the shell can persist it immediately --
    #: approvals must survive the window being closed at any
    #: moment, not only the next project switch.
    draft_changed = Signal()

    #: Teacher voice (Stage 2): the shell owns the file dialog,
    #: the microphone recorder and the audio conversion; the panel
    #: only asks. The recording replaces the app's synthetic voice
    #: for the selected step and is labelled as the teacher's.
    voice_attach_requested = Signal()
    voice_record_requested = Signal()
    voice_remove_requested = Signal()

    #: Suggested fits for items the video evidence could not
    #: identify. A fit enters the practical only after the
    #: teacher approves it here -- per item, or all at once.
    #: Declined fits stay listed as not identified.
    fit_approve_requested = Signal(str)
    fit_decline_requested = Signal(str)
    fits_approve_all_requested = Signal()
    fits_decline_all_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._draft: AuthoringDraft | None = None
        self._current: int | None = None
        self._from_video_mode = False

        layout = QVBoxLayout(self)
        title = QLabel("■ AUTHOR — DEMONSTRATION STEPS")
        title.setFont(mono_font(12, bold=True))
        layout.addWidget(title)

        self.hint = QLabel(
            "DRAFT — every step needs teacher approval before it is used."
        )
        self.hint.setFont(mono_font(10, bold=True))
        self.hint.setStyleSheet(f"color: {ACCENT};")
        layout.addWidget(self.hint)

        import_row = QHBoxLayout()
        self.tracker_combo = QComboBox()
        self.tracker_combo.setFont(mono_font(10))
        self.tracker_combo.addItem("TRACKER: COLOUR", "colour")
        self.tracker_combo.addItem("TRACKER: CLICK (SAM 2.1)", "sam")
        import_row.addWidget(self.tracker_combo)
        self.import_button = QPushButton("⇓  IMPORT DEMONSTRATION VIDEO")
        self.import_button.setObjectName("primary")
        self.import_button.setFont(mono_font(10, bold=True))
        self.import_button.setIcon(make_icon("import", 18))
        self.import_button.setIconSize(QSize(18, 18))
        self.import_button.clicked.connect(self.import_requested.emit)
        import_row.addWidget(self.import_button)
        self.photo_button = QPushButton("⇓  IMPORT PHOTO")
        self.photo_button.setObjectName("primary")
        self.photo_button.setFont(mono_font(10, bold=True))
        self.photo_button.setIcon(make_icon("import", 18))
        self.photo_button.setIconSize(QSize(18, 18))
        self.photo_button.clicked.connect(self.photo_requested.emit)
        import_row.addWidget(self.photo_button)
        self.transcript_button = QPushButton("⇓  USE A TRANSCRIPT FILE")
        self.transcript_button.setFont(mono_font(10, bold=True))
        self.transcript_button.setIcon(make_icon("file", 18))
        self.transcript_button.setIconSize(QSize(18, 18))
        self.transcript_button.clicked.connect(
            self.transcript_requested.emit
        )
        import_row.addWidget(self.transcript_button)
        self.import_status_label = QLabel("")
        self.import_status_label.setFont(mono_font(9, bold=True))
        self.import_status_label.setStyleSheet(f"color: {ACCENT};")
        self.import_status_label.setWordWrap(True)
        import_row.addWidget(self.import_status_label, stretch=1)
        layout.addLayout(import_row)

        assisted_row = QHBoxLayout()
        self.assisted_button = QPushButton("ANALYSE THIS VIDEO")
        self.assisted_button.setFont(mono_font(10, bold=True))
        self.assisted_button.clicked.connect(self.assisted_requested.emit)
        assisted_row.addWidget(self.assisted_button)
        self.assisted_note_label = QLabel(
            "FRAMES FROM THIS VIDEO WILL BE SENT FOR ANALYSIS "
            "IF YOU ASK."
        )
        self.assisted_note_label.setFont(mono_font(9))
        self.assisted_note_label.setStyleSheet(f"color: {MUTED};")
        self.assisted_note_label.setWordWrap(True)
        assisted_row.addWidget(self.assisted_note_label, stretch=1)
        layout.addLayout(assisted_row)
        self.assisted_button.setVisible(False)
        self.assisted_note_label.setVisible(False)

        muse_row = QHBoxLayout()
        self.muse_analysis_button = QPushButton(
            "BUILD FROM THIS VIDEO"
        )
        self.muse_analysis_button.setFont(mono_font(10, bold=True))
        self.muse_analysis_button.clicked.connect(
            self.muse_analysis_requested.emit
        )
        muse_row.addWidget(self.muse_analysis_button)
        self.muse_analysis_note_label = QLabel(
            "FRAMES FROM THIS VIDEO WILL BE SENT FOR ONLINE "
            "ANALYSIS IF YOU ASK. THE VIDEO ANALYSIS IDENTIFIES "
            "A KNOWN PRACTICAL, OR BUILDS A GENERATED ONE FOR "
            "THE TEACHER TO CONFIRM."
        )
        self.muse_analysis_note_label.setFont(mono_font(9))
        self.muse_analysis_note_label.setStyleSheet(f"color: {MUTED};")
        self.muse_analysis_note_label.setWordWrap(True)
        muse_row.addWidget(self.muse_analysis_note_label, stretch=1)
        layout.addLayout(muse_row)

        # Staged build progress: the bar fills from completed
        # stages only (analysing, robotics, material prices,
        # blueprint checking rounds, rendering) -- never from
        # a timer. Charcoal plate, one electric accent, mono
        # label, per the design rule.
        self.progress_label = QLabel("")
        self.progress_label.setFont(mono_font(9, bold=True))
        self.progress_label.setStyleSheet(f"color: {ACCENT};")
        self.progress_label.setWordWrap(True)
        layout.addWidget(self.progress_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFont(mono_font(9, bold=True))
        self.progress_bar.setStyleSheet(
            f"QProgressBar {{ background: #17191D; "
            f"border: 1px solid #343A42; color: {ACCENT}; "
            f"text-align: center; min-height: 16px; }}"
            f"QProgressBar::chunk {{ background: {ACCENT}; }}"
        )
        layout.addWidget(self.progress_bar)
        self.progress_label.setVisible(False)
        self.progress_bar.setVisible(False)

        # Suggested fits: items the video evidence could not
        # identify, offered for teacher approval. Nothing here
        # is included until the teacher approves it.
        self.fit_label = QLabel(
            "SUGGESTED FITS — APPROVE TO INCLUDE. NOTHING IS "
            "INCLUDED UNTIL YOU APPROVE IT."
        )
        self.fit_label.setFont(mono_font(9, bold=True))
        self.fit_label.setStyleSheet(f"color: {ACCENT};")
        self.fit_label.setWordWrap(True)
        layout.addWidget(self.fit_label)
        self.fit_list = QListWidget()
        self.fit_list.setFont(mono_font(9))
        self.fit_list.setMaximumHeight(120)
        layout.addWidget(self.fit_list)
        fit_row = QHBoxLayout()
        self.fit_approve_button = QPushButton(
            "APPROVE SELECTED FIT"
        )
        self.fit_approve_button.setFont(mono_font(9, bold=True))
        self.fit_approve_button.clicked.connect(
            self._approve_selected_fit
        )
        fit_row.addWidget(self.fit_approve_button)
        self.fit_decline_button = QPushButton(
            "DECLINE SELECTED FIT"
        )
        self.fit_decline_button.setFont(mono_font(9, bold=True))
        self.fit_decline_button.clicked.connect(
            self._decline_selected_fit
        )
        fit_row.addWidget(self.fit_decline_button)
        self.fit_approve_all_button = QPushButton(
            "APPROVE ALL SUGGESTED FITS"
        )
        self.fit_approve_all_button.setFont(mono_font(9, bold=True))
        self.fit_approve_all_button.clicked.connect(
            self.fits_approve_all_requested.emit
        )
        fit_row.addWidget(self.fit_approve_all_button)
        self.fit_decline_all_button = QPushButton(
            "DECLINE ALL SUGGESTED FITS"
        )
        self.fit_decline_all_button.setFont(mono_font(9, bold=True))
        self.fit_decline_all_button.clicked.connect(
            self.fits_decline_all_requested.emit
        )
        fit_row.addWidget(self.fit_decline_all_button)
        layout.addLayout(fit_row)
        self._fit_ids: list = []
        self.set_fit_proposals_visible(False)

        body = QHBoxLayout()
        self.step_list = QListWidget()
        self.step_list.setFont(mono_font(10))
        self.step_list.setFixedWidth(340)
        self.step_list.currentRowChanged.connect(self._on_select)
        body.addWidget(self.step_list)

        right = QVBoxLayout()
        self.step_title = QLabel("No step selected.")
        self.step_title.setFont(prose_font(11, bold=True))
        right.addWidget(self.step_title)

        self.meta_label = QLabel("")
        self.meta_label.setFont(mono_font(9))
        self.meta_label.setStyleSheet(f"color: {MUTED};")
        right.addWidget(self.meta_label)

        self.editor = QPlainTextEdit()
        # The draft wording is prose -- the words the lesson will
        # speak -- so it reads in the grotesque, per the type
        # audit; the readouts around it stay mono.
        self.editor.setFont(prose_font(10))
        self.editor.setPlaceholderText("Draft wording — edit freely.")
        self.editor.textChanged.connect(self._on_text_changed)
        right.addWidget(self.editor, stretch=1)

        self.check_label = QLabel("")
        self.check_label.setFont(prose_font(9))
        self.check_label.setStyleSheet(f"color: {MUTED};")
        self.check_label.setWordWrap(True)
        right.addWidget(self.check_label)

        self.voice_label = QLabel("VOICE: —")
        self.voice_label.setFont(mono_font(9, bold=True))
        self.voice_label.setStyleSheet(f"color: {ACCENT};")
        self.voice_label.setWordWrap(True)
        right.addWidget(self.voice_label)

        voice_row = QHBoxLayout()
        self.voice_attach_button = QPushButton("⇓  ATTACH MY VOICE FILE")
        self.voice_attach_button.setFont(mono_font(10, bold=True))
        self.voice_attach_button.setIcon(make_icon("attach", 18))
        self.voice_attach_button.setIconSize(QSize(18, 18))
        self.voice_attach_button.clicked.connect(
            self.voice_attach_requested.emit
        )
        self.voice_record_button = QPushButton("●  RECORD MY VOICE")
        self.voice_record_button.setFont(mono_font(10, bold=True))
        self.voice_record_button.setIcon(make_icon("record", 18))
        self.voice_record_button.setIconSize(QSize(18, 18))
        self.voice_record_button.clicked.connect(
            self.voice_record_requested.emit
        )
        self.voice_remove_button = QPushButton("✕  REMOVE MY VOICE")
        self.voice_remove_button.setFont(mono_font(10, bold=True))
        self.voice_remove_button.setIcon(make_icon("cross", 18))
        self.voice_remove_button.setIconSize(QSize(18, 18))
        self.voice_remove_button.clicked.connect(
            self.voice_remove_requested.emit
        )
        voice_row.addWidget(self.voice_attach_button)
        voice_row.addWidget(self.voice_record_button)
        voice_row.addWidget(self.voice_remove_button)
        right.addLayout(voice_row)

        buttons = QHBoxLayout()
        self.approve_button = QPushButton("✓  APPROVE STEP")
        self.approve_button.setFont(mono_font(10, bold=True))
        self.approve_button.setIcon(make_icon("check", 18))
        self.approve_button.setIconSize(QSize(18, 18))
        self.approve_button.clicked.connect(self._approve)
        self.reject_button = QPushButton("✕  REJECT STEP")
        self.reject_button.setFont(mono_font(10, bold=True))
        self.reject_button.setIcon(make_icon("cross", 18))
        self.reject_button.setIconSize(QSize(18, 18))
        self.reject_button.clicked.connect(self._reject)
        self.build_lesson_button = QPushButton("▣  BUILD LESSON")
        self.build_lesson_button.setFont(mono_font(10, bold=True))
        self.build_lesson_button.setIcon(make_icon("build", 18))
        self.build_lesson_button.setIconSize(QSize(18, 18))
        self.build_lesson_button.clicked.connect(
            self.build_lesson_requested.emit
        )
        buttons.addWidget(self.approve_button)
        buttons.addWidget(self.reject_button)
        buttons.addWidget(self.build_lesson_button)
        right.addLayout(buttons)
        body.addLayout(right, stretch=1)
        layout.addLayout(body, stretch=1)

        self.status_label = QLabel("STATUS: NO DRAFT LOADED")
        self.status_label.setFont(mono_font(10, bold=True))
        self.status_label.setStyleSheet(f"color: {ACCENT};")
        layout.addWidget(self.status_label)

    # ---------------------------------------------------------------- API

    def load_draft(self, draft: AuthoringDraft) -> None:
        self._draft = draft
        self._current = None
        self.step_list.clear()
        for step in draft.steps:
            item = QListWidgetItem(
                f"{step.order:02d}  [{step.status.upper():^8}]  {step.title}"
            )
            self.step_list.addItem(item)
        self._refresh_status()
        if draft.steps:
            self.step_list.setCurrentRow(0)

    def current_draft(self) -> AuthoringDraft | None:
        return self._draft

    def current_step_index(self) -> int | None:
        return self._current

    def refresh_voice_label(self) -> None:
        """Show the selected step's voice state in plain words."""
        draft = self._draft
        if draft is None or self._current is None:
            self.voice_label.setText("VOICE: —")
            return
        step = draft.steps[self._current]
        if step.voice_audio:
            duration = float(step.voice_audio.get("duration_s", 0.0))
            self.voice_label.setText(
                "VOICE: TEACHER VOICE — RECORDED BY THE TEACHER "
                f"({duration:.1f} s) — PLAYS INSTEAD OF THE APP VOICE"
            )
        else:
            self.voice_label.setText(
                "VOICE: NONE — THE APP VOICE WILL READ THIS STEP "
                "WHEN THE LESSON IS BUILT"
            )

    def set_recording(self, active: bool) -> None:
        self.voice_record_button.setText(
            "■  STOP RECORDING" if active else "●  RECORD MY VOICE"
        )
        self.voice_record_button.setIcon(
            make_icon("stop" if active else "record", 18)
        )

    def show_import_status(self, text: str) -> None:
        self.import_status_label.setText(text)

    def show_progress(self, percent: int, text: str) -> None:
        """Show one staged-progress update: the percentage of
        completed stages and the plain stage label."""
        self.progress_bar.setValue(max(0, min(100, int(percent))))
        self.progress_label.setText(text)
        self.progress_label.setVisible(True)
        self.progress_bar.setVisible(True)

    def finish_progress(self) -> None:
        """The build finished: the bar stands complete, then
        hides so the import status carries the result."""
        self.progress_bar.setValue(100)
        self.progress_label.setVisible(False)
        self.progress_bar.setVisible(False)

    def progress_state(self) -> tuple:
        """(percent, label, visible) -- the progress readout
        as shown, for tests and the shell. Visibility is the
        widget's own hidden flag, so a headless panel that was
        never shown still reports its progress state."""
        return (
            self.progress_bar.value(),
            self.progress_label.text(),
            not self.progress_bar.isHidden(),
        )

    def set_fit_proposals_visible(self, visible: bool) -> None:
        for widget in (
            self.fit_label,
            self.fit_list,
            self.fit_approve_button,
            self.fit_decline_button,
            self.fit_approve_all_button,
            self.fit_decline_all_button,
        ):
            widget.setVisible(bool(visible))

    def show_fit_proposals(self, proposals) -> None:
        """List the suggested fits awaiting a teacher decision,
        in plain neutral words. Approved fits show as fitted;
        declined fits stay listed as not identified."""
        self.fit_list.clear()
        self._fit_ids = []
        pending = 0
        for proposal in proposals or ():
            if not isinstance(proposal, dict):
                continue
            fit_id = str(proposal.get("id") or "")
            status = str(proposal.get("status") or "pending")
            display = str(
                proposal.get("display")
                or proposal.get("target")
                or ""
            )
            target = str(proposal.get("target") or "")
            rationale = str(proposal.get("rationale") or "")
            if status == "approved":
                text = (
                    f"FITTED — TEACHER APPROVED: {target} — "
                    f"{display}"
                )
            elif status == "declined":
                text = (
                    f"SUGGESTED FIT DECLINED: {target} — "
                    f"{display} — stays not identified"
                )
            else:
                pending += 1
                text = (
                    "SUGGESTED FIT — APPROVE TO INCLUDE: "
                    f"{target} — {display} ({rationale})"
                )
            self.fit_list.addItem(QListWidgetItem(text))
            self._fit_ids.append(fit_id)
        self.set_fit_proposals_visible(bool(self._fit_ids))
        if self._fit_ids:
            self.fit_list.setCurrentRow(0)
        if pending:
            self.fit_label.setText(
                "SUGGESTED FITS — APPROVE TO INCLUDE. "
                f"{pending} AWAIT YOUR DECISION; NOTHING IS "
                "INCLUDED UNTIL YOU APPROVE IT."
            )
        elif self._fit_ids:
            self.fit_label.setText(
                "SUGGESTED FITS — EVERY SUGGESTED FIT HAS "
                "BEEN DECIDED."
            )

    def _selected_fit_id(self) -> str:
        row = self.fit_list.currentRow()
        if 0 <= row < len(self._fit_ids):
            return self._fit_ids[row]
        return ""

    def _approve_selected_fit(self) -> None:
        fit_id = self._selected_fit_id()
        if fit_id:
            self.fit_approve_requested.emit(fit_id)

    def _decline_selected_fit(self) -> None:
        fit_id = self._selected_fit_id()
        if fit_id:
            self.fit_decline_requested.emit(fit_id)

    def set_from_video_mode(self, from_video: bool) -> None:
        """Label the import button for the project's route. In a
        from-video project, adding the video is the teacher's
        explicit consent to online analysis if the app cannot
        tell the practical on this computer -- the button says
        so before the file is chosen. In a library project the
        import stays local and nothing is sent on import."""
        self._from_video_mode = bool(from_video)
        if from_video:
            self.import_button.setText(
                "⇓  ADD PROJECT VIDEO — ONLINE ANALYSIS"
            )
            self.hint.setText(
                "FROM VIDEO — ANY PRACTICAL. ADDING THE VIDEO "
                "IS YOUR CONSENT TO SEND SAMPLED FRAMES FOR "
                "ONLINE ANALYSIS IF THE APP CANNOT TELL THE "
                "PRACTICAL ON THIS COMPUTER."
            )
        else:
            self.import_button.setText(
                "⇓  IMPORT DEMONSTRATION VIDEO"
            )
            self.hint.setText(
                "DRAFT — every step needs teacher approval "
                "before it is used."
            )

    def set_assisted_offer(self, visible: bool) -> None:
        """Show or hide the assisted-analysis offer. The host
        re-derives this from the current project's own record on
        every project switch, exactly like the import status."""
        self.assisted_button.setVisible(bool(visible))
        self.assisted_note_label.setVisible(bool(visible))

    def tracker_choice(self) -> str:
        """Which tracker the import should use: ``colour`` (the
        template's colour band) or ``sam`` (the teacher clicks the
        object and the segmentation model follows it)."""
        return str(self.tracker_combo.currentData() or "colour")

    # ------------------------------------------------------------ internals

    def _refresh_status(self) -> None:
        draft = self._draft
        if draft is None:
            self.status_label.setText("STATUS: NO DRAFT LOADED")
            return
        self.status_label.setText(
            f"STATUS: {draft.approved_count}/{len(draft.steps)} APPROVED  ·  "
            f"MEAN CONFIDENCE {draft.mean_confidence:.2f}  ·  "
            f"{len(draft.warnings)} WARNING(S)"
        )

    def _refresh_row(self, index: int) -> None:
        draft = self._draft
        if draft is None:
            return
        step = draft.steps[index]
        self.step_list.item(index).setText(
            f"{step.order:02d}  [{step.status.upper():^8}]  {step.title}"
        )

    def _on_select(self, row: int) -> None:
        draft = self._draft
        if draft is None or row < 0 or row >= len(draft.steps):
            return
        self._current = row
        step = draft.steps[row]
        self.step_title.setText(f"{step.order:02d} — {step.title}")
        spans = ", ".join(
            f"{s:.1f}–{e:.1f}s" for s, e in step.source_spans
        ) or "no narration matched"
        self.meta_label.setText(
            f"CONFIDENCE {step.confidence:.2f}  ·  ADVISOR {step.advisor_used}  ·  "
            f"SOURCE {spans}"
        )
        apparatus = ", ".join(step.apparatus_refs) or "—"
        safety = "; ".join(step.safety_notes) or "—"
        self.check_label.setText(
            f"APPARATUS: {apparatus}\n"
            f"SAFETY: {safety}\n"
            f"CHECK: {step.check_question or '—'}"
        )
        self.editor.blockSignals(True)
        self.editor.setPlainText(step.draft_text)
        self.editor.blockSignals(False)
        self.refresh_voice_label()

    def _on_text_changed(self) -> None:
        draft = self._draft
        if draft is None or self._current is None:
            return
        step = draft.steps[self._current]
        step.draft_text = self.editor.toPlainText()
        if step.status == "approved":
            step.status = "edited"  # approval no longer covers new wording
            self._refresh_row(self._current)
            self._refresh_status()
        self.draft_changed.emit()

    def _approve(self) -> None:
        draft = self._draft
        if draft is None or self._current is None:
            return
        draft.steps[self._current].status = "approved"
        self._refresh_row(self._current)
        self._refresh_status()
        self.draft_changed.emit()

    def _reject(self) -> None:
        draft = self._draft
        if draft is None or self._current is None:
            return
        draft.steps[self._current].status = "rejected"
        self._refresh_row(self._current)
        self._refresh_status()
        self.draft_changed.emit()
