"""Main window: mission-control shell for the Mimforge desktop app.

Layout: a left navigation rail (section plates), a central drafting
canvas with a blueprint grid and dimension-line header, and a bottom
status strip with mono readouts. Panels are swapped per section; the
lesson player is the Phase 6 playback engine and the safety panel
hosts the monitored-stop control.

Runs headless under ``QT_QPA_PLATFORM=offscreen`` for tests.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from PySide6.QtCore import QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from ..resources import load_worker_url
from ..safety import SafetyKernel
from ..sync import MetadataSync
from .motion import motion_enabled, set_motion_enabled

# -- design tokens (single electric accent on dark charcoal) -------------
ACCENT = "#00E5FF"  # electric cyan -- the one accent
BG = "#17191D"  # dark charcoal
PANEL_BG = "#20242A"
PANEL_BORDER = "#343A42"
TEXT = "#D7DDE3"
MUTED = "#7A838D"
GRID_LINE = "#262B31"
STOP_RED = "#E5484D"  # safety-signal exception: the E-stop only
MONO_FAMILY = "Consolas, 'JetBrains Mono', 'DejaVu Sans Mono', monospace"
# Stage 4.2 type audit: a proper grotesque for prose. Mono stays the
# face for every measurement, readout and code surface; prose (step
# narration, observations, check questions) reads in this face.
PROSE_FAMILY = "Segoe UI, Inter, 'DejaVu Sans', Arial, sans-serif"

SECTIONS = [
    "Projects",
    "Author",
    "Design",
    "Simulate",
    "Safety",
    "Deliver",
    "Playback",
]

#: The Projects picker's from-video choice, beside the library
#: practicals as an equal: a project for ANY practical, whose
#: practical is identified or built from the project video the
#: teacher adds in Author. It is not a library template name and
#: no practical is claimed for it until the video is read.
FROM_VIDEO_TEMPLATE_NAME = "from-video"
FROM_VIDEO_PICKER_LABEL = "FROM VIDEO — ANY PRACTICAL (ONLINE ANALYSIS)"
AWAITING_VIDEO_LABEL = (
    "AWAITING PROJECT VIDEO — NO PRACTICAL IDENTIFIED YET"
)
FROM_VIDEO_CONSENT_NOTE = (
    "ADDING THE PROJECT VIDEO IS YOUR CONSENT TO SEND SAMPLED "
    "FRAMES FOR ONLINE ANALYSIS IF THE APP CANNOT TELL THE "
    "PRACTICAL ON THIS COMPUTER"
)


def _is_awaiting_video_data(data) -> bool:
    """Whether template data is the from-video placeholder: a
    project exists, but no practical has been identified or built
    for it yet -- nothing about a practical may be claimed."""
    return isinstance(data, dict) and isinstance(
        data.get("awaiting_video"), dict
    )


def _awaiting_video_template_data(title: str, project_id: str) -> dict:
    """The placeholder template record for a from-video project.

    It carries just enough shape for every panel and the draft to
    open without crashing, and says plainly at every point that
    no practical, apparatus, hazards or readings are known yet.
    Adding the project video in Author replaces it: a known
    practical identified at HIGH confidence, or a generated
    practical built from the video for the teacher to confirm."""
    practical_id = f"awaiting-video-{project_id}"
    return {
        "template_id": practical_id,
        "platform_id": "bench_gantry",
        "awaiting_video": {
            "status": "awaiting_video",
            "label": AWAITING_VIDEO_LABEL,
            "project_title": title,
            "online_analysis_consent": FROM_VIDEO_CONSENT_NOTE,
            "next_step": (
                "Add the project video in Author; the app then "
                "identifies a known practical or builds a "
                "generated one from the video."
            ),
        },
        "practical": {
            "id": practical_id,
            "title": AWAITING_VIDEO_LABEL,
            "subject": "Not identified yet",
            "syllabus_refs": [],
            "apparatus": [],
            "hazard_profile": {
                "severity": "low",
                "hazards": [
                    "Hazards are not known until the project "
                    "video is read — teacher to confirm before "
                    "any use."
                ],
                "notes": (
                    "No practical has been identified yet, so no "
                    "hazard assessment is claimed for one."
                ),
            },
            "outcome_spec": (
                "No outcome is claimed yet: the practical is "
                "identified or built from the project video."
            ),
        },
        "steps": [
            {
                "id": "add-project-video",
                "order": 1,
                "title": "Add the project video",
                "narration": (
                    "Add the project video in Author. The app "
                    "reads it on this computer first; if it "
                    "cannot tell the practical, sampled frames "
                    "are sent for online analysis — adding the "
                    "video is your consent to that — and the app "
                    "identifies a known practical or builds a "
                    "generated one for the teacher to confirm."
                ),
                "motion_primitives": [{"type": "hold"}],
                "apparatus_refs": [],
                "expected_observation": (
                    "No practical identified yet — nothing is "
                    "claimed before the video is read."
                ),
                "check_question": "",
                "safety_notes": [
                    "Teacher to confirm the hazards once the "
                    "practical is known, before any use."
                ],
            }
        ],
        "precautions": [
            "No practical is identified yet — do not build or "
            "teach from this placeholder."
        ],
        "machine_design_hint": {
            "platform_id": "bench_gantry",
            "description": (
                "No machine design yet: the design follows the "
                "practical identified or built from the project "
                "video."
            ),
            "control_panel": ["stop"],
        },
    }


def _icon_png_path() -> Path:
    """Locate the bundled app icon (logo C, "Machine Frame").

    Frozen (PyInstaller): mimforge.spec ships
    ``assets/branding/icon_256.png`` under the bundle root
    (``sys._MEIPASS``). Dev: the same path relative to the repository
    root -- this file lives at ``src/mimforge/ui/main_window.py``.
    """
    rel = Path("assets") / "branding" / "icon_256.png"
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root is not None:
        return Path(bundle_root) / rel
    return Path(__file__).resolve().parents[3] / rel


def app_icon() -> QIcon:
    """The application icon; an empty icon if the file is missing."""
    path = _icon_png_path()
    return QIcon(str(path)) if path.is_file() else QIcon()


def mono_font(point_size: int = 10, bold: bool = False) -> QFont:
    font = QFont()
    font.setFamilies([f.strip().strip("'") for f in MONO_FAMILY.split(",")])
    font.setPointSize(point_size)
    font.setBold(bold)
    return font


def prose_font(point_size: int = 10, bold: bool = False) -> QFont:
    """The grotesque face for prose surfaces (Stage 4.2 type audit).

    Measurements, readouts and code stay mono; narration, expected
    observations and check questions read in this face."""
    font = QFont()
    font.setFamilies([f.strip().strip("'") for f in PROSE_FAMILY.split(",")])
    font.setPointSize(point_size)
    font.setBold(bold)
    return font


class DraftingCanvas(QWidget):
    """Central canvas: drafting grid + dimension-line header strip.

    The grid is drawn, not a background image, so it scales with the
    window and stays crisp at any size.
    """

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._title = title
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QLabel(f"  ┌─ {title} ────────────────────────────  SCALE 1:1  ─┐")
        header.setFont(mono_font(10, bold=True))
        header.setStyleSheet(f"color: {ACCENT}; padding: 6px 0;")
        layout.addWidget(header)
        self.body = QVBoxLayout()
        layout.addLayout(self.body, stretch=1)
        # Living workspace: a soft scan line travels the drafting
        # grid while the window is shown and motion is on.
        self._scan_phase = 0.0
        self._scan_timer = QTimer(self)
        self._scan_timer.setInterval(50)
        self._scan_timer.timeout.connect(self._advance_scan)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().showEvent(event)
        self._scan_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self._scan_timer.stop()
        super().hideEvent(event)

    def _advance_scan(self) -> None:
        if not motion_enabled():
            return
        self._scan_phase = (self._scan_phase + 0.004) % 1.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().window().color())
        pen = QPen()
        pen.setColor(GRID_LINE)
        painter.setPen(pen)
        step = 24
        for x in range(0, self.width(), step):
            painter.drawLine(x, 0, x, self.height())
        for y in range(0, self.height(), step):
            painter.drawLine(0, y, self.width(), y)
        if motion_enabled() and self.width() > 0:
            scan_x = int(self._scan_phase * self.width())
            scan_color = QColor(ACCENT)
            scan_color.setAlpha(46)
            pen.setColor(scan_color)
            pen.setWidth(9)
            painter.setPen(pen)
            painter.drawLine(scan_x, 0, scan_x, self.height())
            scan_color.setAlpha(120)
            pen.setColor(scan_color)
            pen.setWidth(2)
            painter.setPen(pen)
            painter.drawLine(scan_x, 0, scan_x, self.height())


class BootIntro(QWidget):
    """Launch overlay: the Machine Frame mark fades in while a
    dimension line sweeps beneath it, then the overlay lifts.
    Brief (about 1.5 s), decorative only, and dismissed at once by
    any click or keypress -- it never blocks the shell."""

    DURATION_MS = 1500

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._step)
        icon_path = _icon_png_path()
        self._pixmap = (
            QPixmap(str(icon_path)) if icon_path.is_file() else QPixmap()
        )
        self.setFocusPolicy(Qt.StrongFocus)

    def start(self) -> None:
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.setFocus()
        self._timer.start()

    def finish(self) -> None:
        self._timer.stop()
        self.hide()
        self.deleteLater()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self.finish()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self.finish()

    def _step(self) -> None:
        self._phase += self._timer.interval() / self.DURATION_MS
        if self._phase >= 1.0:
            self.finish()
            return
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(BG))
        # Fade in fast, hold, fade out at the end.
        if self._phase < 0.25:
            opacity = self._phase / 0.25
        elif self._phase > 0.8:
            opacity = max(0.0, (1.0 - self._phase) / 0.2)
        else:
            opacity = 1.0
        painter.setOpacity(opacity)
        cx, cy = self.width() // 2, self.height() // 2
        if not self._pixmap.isNull():
            size = 132
            painter.drawPixmap(
                cx - size // 2, cy - size - 8, size, size, self._pixmap
            )
        painter.setFont(mono_font(18, bold=True))
        painter.setPen(QColor(ACCENT))
        painter.drawText(
            cx - 200, cy + 24, 400, 30, Qt.AlignCenter, "MIMFORGE"
        )
        # Dimension line sweeping out from the centre.
        half = int(190 * min(1.0, self._phase / 0.6))
        y = cy + 62
        pen = QPen(QColor(ACCENT))
        pen.setWidth(2)
        painter.setPen(pen)
        painter.drawLine(cx - half, y, cx + half, y)
        painter.drawLine(cx - half, y - 6, cx - half, y + 6)
        painter.drawLine(cx + half, y - 6, cx + half, y + 6)


def _default_projects_dir() -> Path:
    """Where the app keeps its projects: ``MIMFORGE_PROJECTS_DIR``
    when set, else a ``Mimforge/projects`` folder in the user's
    home directory."""
    override = os.environ.get("MIMFORGE_PROJECTS_DIR")
    if override:
        return Path(override)
    return Path.home() / "Mimforge" / "projects"


def _slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug or "project"


def _documents_dir() -> Path:
    """The user's Documents folder -- where save dialogs open
    (Stage 0, finding #3: they used to open in the app's install
    folder, because a bare filename defaults to the process
    working directory). Falls back to the home folder."""
    from PySide6.QtCore import QStandardPaths

    location = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.DocumentsLocation
    )
    return Path(location) if location else Path.home()


class SafetyPanel(QWidget):
    """Safety panel: monitored-stop control + audit readout.

    Wired to the real safety kernel: the on-screen EMERGENCY STOP
    latches the kernel's monitored stop, and RESET re-arms only
    through the kernel's deliberate operator reset. The state plate
    always shows the kernel's actual state, never a fixed string.
    """

    def __init__(
        self,
        kernel: SafetyKernel | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.kernel = kernel or SafetyKernel()
        layout = QVBoxLayout(self)
        title = QLabel("■ SAFETY KERNEL — MONITORED STOP")
        title.setFont(mono_font(12, bold=True))
        layout.addWidget(title)
        self.estop_button = QPushButton("⬤  EMERGENCY STOP")
        self.estop_button.setFont(mono_font(12, bold=True))
        self.estop_button.clicked.connect(self._on_estop)
        layout.addWidget(self.estop_button)
        # While armed the stop carries a slow red pulse; once
        # latched it goes solid and stays that way until reset.
        self._pulse_on = False
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(650)
        self._pulse_timer.timeout.connect(self._pulse_tick)
        self.reset_button = QPushButton("RESET — DELIBERATE TEACHER ACTION")
        self.reset_button.setFont(mono_font(10, bold=True))
        self.reset_button.clicked.connect(self._on_reset)
        layout.addWidget(self.reset_button)
        self.state_label = QLabel("")
        self.state_label.setFont(mono_font(10, bold=True))
        layout.addWidget(self.state_label)
        self.audit_label = QLabel("LOG: —")
        self.audit_label.setFont(mono_font(9))
        self.audit_label.setStyleSheet(f"color: {MUTED};")
        self.audit_label.setWordWrap(True)
        layout.addWidget(self.audit_label)
        layout.addStretch(1)
        self._refresh()

    # -------------------------------------------------------------- slots

    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().showEvent(event)
        self._pulse_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self._pulse_timer.stop()
        super().hideEvent(event)

    def _pulse_tick(self) -> None:
        if self.kernel.stopped or not motion_enabled():
            return
        self._pulse_on = not self._pulse_on
        self._style_estop()

    def _style_estop(self) -> None:
        if self.kernel.stopped:
            # Latched: solid red, no pulse, until a deliberate reset.
            self.estop_button.setStyleSheet(
                f"background: {STOP_RED}; color: #FFFFFF; "
                f"border: 2px solid {STOP_RED}; padding: 12px;"
            )
        elif self._pulse_on:
            self.estop_button.setStyleSheet(
                f"color: {STOP_RED}; border: 2px solid {STOP_RED}; "
                f"background: rgba(229, 72, 77, 0.18); padding: 12px;"
            )
        else:
            self.estop_button.setStyleSheet(
                f"color: {STOP_RED}; border: 2px solid {STOP_RED}; "
                f"padding: 12px;"
            )

    def _on_estop(self) -> None:
        self.kernel.trigger_stop("on-screen emergency stop")
        self._refresh()

    def _on_reset(self) -> None:
        self.kernel.reset(operator="teacher")
        self._refresh()

    def _refresh(self) -> None:
        cap = self.kernel.limits.max_tool_speed_mm_s
        if self.kernel.stopped:
            self.state_label.setText(
                f"STATE: STOPPED — LATCHED — CAP {cap:g} mm/s"
            )
            self.state_label.setStyleSheet(f"color: {STOP_RED};")
            self.reset_button.setEnabled(True)
        else:
            self.state_label.setText(
                f"STATE: ARMED — CAP {cap:g} mm/s — NO FAULTS"
            )
            self.state_label.setStyleSheet(f"color: {ACCENT};")
            self.reset_button.setEnabled(False)
        self._style_estop()
        entries = self.kernel.audit_log()
        if entries:
            self.audit_label.setText(f"LOG: {entries[-1].detail}")


class _AnalyseVideoRecorder:
    """A stations-service delegate that remembers the
    analyse-video result it returns. ``refine_with_worker``
    keeps only ``result.analysis`` and drops
    ``result.dropped``, so the caller needs the result itself
    to carry the dropped count into the stored analysis and
    the import line. Everything else delegates to the wrapped
    service unchanged; a retry inside the refinement keeps the
    LAST result, which is the one that decided the outcome."""

    def __init__(self, service):
        self._service = service
        self.last_analyse_result = None

    def analyse_video(self, *args, **kwargs):
        result = self._service.analyse_video(*args, **kwargs)
        self.last_analyse_result = result
        return result

    def __getattr__(self, name):
        return getattr(self.__dict__["_service"], name)


class MainWindow(QMainWindow):
    """The Mimforge shell: nav rail + drafting canvas + status strip.

    The window is also the shell's controller: it owns the project
    store location, the current project / template / draft, and the
    last verification outcome, and the workspace panels delegate
    every action here.
    """

    def __init__(
        self,
        projects_dir: str | Path | None = None,
        parent: QWidget | None = None,
        sync_backend_factory=None,
        auth_client_factory=None,
    ) -> None:
        super().__init__(parent)
        self.projects_dir = (
            Path(projects_dir)
            if projects_dir is not None
            else _default_projects_dir()
        )
        self.current_project = None
        self.current_template = None
        self.current_template_data: dict | None = None
        self.current_template_name = ""
        self.last_verification = None
        # Optional seams: a transcription engine for demonstration
        # imports (the local speech model by default) and a factory
        # that builds the sync backend from the loaded settings
        # (the Firestore REST backend by default; tests substitute
        # the in-memory backend at exactly this seam).
        self.transcriber = None
        self.sync_backend_factory = sync_backend_factory
        self._metadata_sync = MetadataSync()
        self._sync_on = False
        # Sign-in state: the auth client is built lazily from the
        # same local settings as sync, and its saved session is
        # restored when the window opens. Sign-in gates nothing but
        # live sync; every other part of the app ignores it.
        self.auth_client_factory = auth_client_factory
        self._firebase_config = None
        self._firebase_config_loaded = False
        self._auth_client = None
        self.last_import_report: dict | None = None
        self.last_trajectory = None
        # The Muse double-checker (advisory second opinion): built
        # from the same Worker address as the drafting advisor.
        # Tests substitute a service over a fake client at this
        # attribute; the checker never gates anything.
        self.checker_service = self._init_checker()
        # The assisted-analysis service (sampled-frame second look):
        # built like the checker, from the same Worker address.
        # Tests substitute a service over no client at this seam.
        self.assisted_service = self._init_assisted()
        # The Muse stations (video analysis, design, vary, explain):
        # built like the checker, from the same Worker address.
        # Tests substitute a fake service at this attribute; the
        # stations never gate anything and the local result stands.
        self.stations_service = self._init_stations()
        # The fallback-visuals service (Wave 1-A finding: it was
        # never constructed in the shell): built the same way, from
        # the same Worker address, so the fallback path has a
        # service to call.
        self.fallback_service = self._init_fallback()
        # The blueprint self-check (rating) service: built
        # lazily over the same Worker address on first use.
        # Tests substitute a fake at this attribute; when it
        # stays None the real service is built on demand, and
        # an unconfigured shell simply records the blueprint
        # as not rated -- the blueprint still renders.
        self.rating_service = None
        # Staged progress of the running from-video build
        # (completed-stage arithmetic, never a timer), and
        # its event history for the record.
        self._video_progress = None
        self._progress_events: list = []
        self._last_import_path: Path | None = None
        self.setWindowTitle("MIMFORGE — TEACHING MACHINE STUDIO  ·  v0.0.1")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(1100, 700)
        self.setStyleSheet(
            f"QMainWindow {{ background: {BG}; color: {TEXT}; }}"
            f"QWidget {{ background: {BG}; color: {TEXT}; }}"
            # Buttons are real filled surfaces, not outlines: a
            # raised panel fill lighter than the background, a
            # solid border, and clear hover / pressed / disabled
            # states.
            f"QPushButton {{ background: #2A2F36; color: {TEXT}; "
            f"border: 1px solid {PANEL_BORDER}; border-radius: 3px; "
            f"padding: 8px 14px; }}"
            f"QPushButton:hover {{ border-color: {ACCENT}; "
            f"background: #343B44; color: {TEXT}; }}"
            f"QPushButton:pressed {{ background: #1A1D21; "
            f"color: {ACCENT}; border-color: {ACCENT}; }}"
            f"QPushButton:disabled {{ background: {PANEL_BG}; "
            f"color: {MUTED}; border-color: {PANEL_BORDER}; }}"
            # The one main action per panel: accent fill, dark text.
            f"QPushButton#primary {{ background: {ACCENT}; "
            f"color: {BG}; border: 1px solid {ACCENT}; "
            f"border-radius: 3px; padding: 8px 14px; }}"
            f"QPushButton#primary:hover {{ background: #4DEEFF; "
            f"color: {BG}; border-color: #4DEEFF; }}"
            f"QPushButton#primary:pressed {{ background: #00B8CC; "
            f"color: {BG}; }}"
            f"QPushButton#primary:disabled {{ background: {PANEL_BG}; "
            f"color: {MUTED}; border-color: {PANEL_BORDER}; }}"
            f"QListWidget {{ background: {PANEL_BG}; border: 1px solid {PANEL_BORDER}; }}"
            f"QListWidget::item:hover {{ color: {ACCENT}; }}"
            f"QListWidget::item:selected {{ background: #2A2F36; color: {ACCENT}; }}"
            f"QFrame {{ border: 1px solid {PANEL_BORDER}; }}"
        )

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Left navigation rail.
        rail = QFrame()
        rail.setFixedWidth(180)
        rail_layout = QVBoxLayout(rail)
        brand = QLabel("MIMFORGE")
        brand.setFont(mono_font(16, bold=True))
        brand.setStyleSheet(f"color: {ACCENT}; padding: 12px 8px 2px;")
        rail_layout.addWidget(brand)
        sub = QLabel("TEACHING MACHINE\nSTUDIO")
        sub.setFont(mono_font(9))
        sub.setStyleSheet(f"color: {MUTED}; padding: 0 8px 12px;")
        rail_layout.addWidget(sub)
        self.nav = QListWidget()
        self.nav.addItems([f"▸ {section.upper()}" for section in SECTIONS])
        self.nav.setFont(mono_font(11, bold=True))
        self.nav.setCurrentRow(0)
        rail_layout.addWidget(self.nav, stretch=1)
        self.motion_button = QPushButton()
        self.motion_button.setFont(mono_font(9, bold=True))
        self.motion_button.clicked.connect(self._toggle_motion)
        rail_layout.addWidget(self.motion_button)
        self._refresh_motion_button()
        self.checker_button = QPushButton()
        self.checker_button.setFont(mono_font(9, bold=True))
        self.checker_button.clicked.connect(self._toggle_checker)
        rail_layout.addWidget(self.checker_button)
        self.checker_status_label = QLabel()
        self.checker_status_label.setFont(mono_font(8))
        self.checker_status_label.setStyleSheet(f"color: {MUTED};")
        self.checker_status_label.setWordWrap(True)
        rail_layout.addWidget(self.checker_status_label)
        self._refresh_checker_ui()
        root.addWidget(rail)

        # Central drafting canvas with stacked section panels.
        self.canvas = DraftingCanvas("ELEVATION — WORKSPACE")
        self.stack = QStackedWidget()
        # Local imports: ui panels import the design tokens from here.
        from .deliver import DeliverPanel
        from .panels import DesignPanel, ProjectsPanel, SimulatePanel
        from .playback import LessonPlayer

        self.playback_panel = LessonPlayer()
        self.playback_panel.export_requested.connect(
            lambda: self.export_lesson_html()
        )
        self.playback_panel.ask_requested.connect(self.ask_robot)
        self.safety_panel = SafetyPanel()
        from .authoring import AuthoringPanel

        self.author_panel = AuthoringPanel()
        self.author_panel.build_lesson_requested.connect(
            self.build_current_lesson
        )
        self.author_panel.import_requested.connect(
            lambda: self.import_demonstration()
        )
        self.author_panel.photo_requested.connect(
            lambda: self.import_photo()
        )
        self.author_panel.assisted_requested.connect(
            lambda: self.run_assisted_analysis()
        )
        self.author_panel.muse_analysis_requested.connect(
            lambda: self.run_muse_video_analysis()
        )
        self.author_panel.transcript_requested.connect(
            lambda: self.import_transcript_file()
        )
        self.author_panel.draft_changed.connect(
            self._persist_current_draft
        )
        self.author_panel.voice_attach_requested.connect(
            self.attach_teacher_voice
        )
        self.author_panel.voice_record_requested.connect(
            self.toggle_teacher_recording
        )
        self.author_panel.voice_remove_requested.connect(
            self.remove_teacher_voice
        )
        self.author_panel.fit_approve_requested.connect(
            self.approve_fit
        )
        self.author_panel.fit_decline_requested.connect(
            self.decline_fit
        )
        self.author_panel.fits_approve_all_requested.connect(
            self.approve_all_fits
        )
        self.author_panel.fits_decline_all_requested.connect(
            self.decline_all_fits
        )
        # The from-video build context kept for fit approvals:
        # approving a fit rebuilds the generated practical
        # locally from the same recovered evidence -- no new
        # online call is made for a teacher decision.
        self._fit_context: dict | None = None
        self._recorder = None
        self._capture_session = None
        self._record_path: Path | None = None
        self.projects_panel = ProjectsPanel(self)
        self.design_panel = DesignPanel(self)
        self.simulate_panel = SimulatePanel(self)
        self.deliver_panel = DeliverPanel(self)
        self.deliver_panel.blueprint_button.setObjectName("primary")
        panels: dict[str, QWidget] = {
            "Projects": self.projects_panel,
            "Author": self.author_panel,
            "Design": self.design_panel,
            "Simulate": self.simulate_panel,
            "Safety": self.safety_panel,
            "Deliver": self.deliver_panel,
            "Playback": self.playback_panel,
        }
        for section in SECTIONS:
            self.stack.addWidget(panels[section])
        # Stage 3: the BUILD IT assembly player is a guest page of
        # the Design section (reached from Design's BUILD IT
        # button, left by its BACK button), not a nav section of
        # its own.
        from .assembly import AssemblyPlayer

        self.assembly_panel = AssemblyPlayer(self)
        self.stack.addWidget(self.assembly_panel)
        self.canvas.body.addWidget(self.stack)
        root.addWidget(self.canvas, stretch=1)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.currentRowChanged.connect(self._fade_stack)
        self._fade_effect = QGraphicsOpacityEffect(self.stack)
        self._fade_anim = QPropertyAnimation(
            self._fade_effect, b"opacity", self
        )
        self._fade_anim.setDuration(220)

        self.setCentralWidget(central)

        status = QStatusBar()
        status.setFont(mono_font(9))
        status.showMessage("READY  ·  OFFLINE-FIRST  ·  LEAN PROFILE  ·  CAP 250 mm/s")
        status.setStyleSheet(f"color: {MUTED}; background: {PANEL_BG};")
        self.setStatusBar(status)

        # The Design panel shows the default machine until a project
        # is opened; the Projects panel lists the store as found.
        self.design_panel.show_design(
            None, self.current_params(), self.bom_tables()
        )
        # Stage 5 first run: no project is open yet, so the guided
        # empty state shows and the demonstration set is empty.
        self.projects_panel.show_first_run_guide(True)
        self.projects_panel.show_episodes([])
        # Restore any saved sign-in so the account plate is honest
        # from the first frame. Never raises: no settings simply
        # means NOT SIGNED IN.
        self._init_auth()

    # -------------------------------------------------------------- motion

    def _refresh_motion_button(self) -> None:
        self.motion_button.setText(
            "MOTION: FULL" if motion_enabled() else "MOTION: REDUCED"
        )

    def _toggle_motion(self) -> None:
        set_motion_enabled(not motion_enabled())
        self._refresh_motion_button()

    # ------------------------------------------------------------- checker

    def _worker_token(self) -> str | None:
        """The current Firebase ID token for Worker calls, or None
        when signed out, when there is no auth client, or when the
        refresh fails. Never raises: a missing token only means
        the Worker answers 401 and the caller reports its honest
        unavailable status. The token is fetched fresh on every
        call -- ID tokens expire, so no caller may cache it."""
        try:
            client = self._get_auth_client()
            if client is None:
                return None
            session = client.active_session()
            return session.id_token if session is not None else None
        except Exception:
            return None

    def _init_checker(self):
        """The Muse double-checker service: a client over the
        owner's Worker address (the same MIMFORGE_WORKER_URL the
        drafting advisor uses) when one is configured, otherwise
        no client -- checks then report NOT SET UP and cost
        nothing. The daily counter lives beside the projects.
        The client carries the Firebase ID token (fetched fresh
        per request) so the Worker's Bearer check passes."""
        from ..checker import CheckerClient, CheckerService

        url = load_worker_url()
        client = (
            CheckerClient(url, token_provider=self._worker_token)
            if url
            else None
        )
        return CheckerService(
            self.projects_dir.parent / "checker-state.json",
            client=client,
        )

    def _init_assisted(self):
        """The assisted-analysis service: a client over the owner's
        Worker address when one is configured, otherwise no client
        -- requests then report NOT SET UP and send nothing. The
        client carries the Firebase ID token (fetched fresh per
        request) so the Worker's Bearer check passes."""
        from ..assisted_analysis import AssistedService, build_assisted_client

        return AssistedService(
            self.projects_dir.parent / "assisted-state.json",
            client=build_assisted_client(
                token_provider=self._worker_token
            ),
        )

    def _init_stations(self):
        """The Muse stations service (video analysis, design, vary,
        explain): four clients over the owner's Worker address
        when one is configured, otherwise no clients -- requests
        then report NOT SET UP and send nothing. The clients carry
        the Firebase ID token (fetched fresh per request) so the
        Worker's Bearer check passes. Never raises: a failure to
        build degrades to the unconfigured service."""
        from ..muse_stations import (
            MuseStationsService,
            build_station_clients,
        )

        try:
            url = load_worker_url()
            if url:
                analyse, design, vary, explain = build_station_clients(
                    url, token_provider=self._worker_token
                )
            else:
                analyse = design = vary = explain = None
            return MuseStationsService(
                checker_service=self.checker_service,
                analyse_client=analyse,
                design_client=design,
                vary_client=vary,
                explain_client=explain,
                token_provider=self._worker_token,
            )
        except Exception:
            try:
                return MuseStationsService(
                    checker_service=self.checker_service
                )
            except Exception:
                return None

    def _init_fallback(self):
        """The fallback-visuals service: built like the checker,
        from the same Worker address -- a client over it when one
        is configured, otherwise no client, and requests then
        report NOT SET UP. Never raises: a failure to build leaves
        no service rather than breaking the shell."""
        from ..fallback_visuals import FallbackVisualService

        try:
            return FallbackVisualService(
                self.checker_service, token_provider=self._worker_token
            )
        except Exception:
            return None

    def _refresh_checker_ui(self) -> None:
        service = self.checker_service
        if not service.configured:
            self.checker_button.setText("CHECK: NOT SET UP")
            self.checker_status_label.setText(
                "NO ENDPOINT CONFIGURED — LOCAL RESULTS STAND"
            )
            return
        self.checker_button.setText(
            "CHECK: ON" if service.enabled else "CHECK: OFF"
        )
        self.checker_status_label.setText(
            f"CHECKS TODAY: {service.calls_today}"
        )

    def _toggle_checker(self) -> None:
        service = self.checker_service
        if not service.configured:
            self.statusBar().showMessage(
                "CHECK IS NOT SET UP — NO ENDPOINT IS "
                "CONFIGURED; LOCAL RESULTS STAND"
            )
            return
        service.set_enabled(not service.enabled)
        self._refresh_checker_ui()

    def _run_checker(self, step: str, summary: dict):
        """Ask the double-checker for a second opinion on a step
        that just completed locally. The local result is already
        final when this runs: an AGREE is noted, a FLAG is shown
        to the teacher and stored with the project, and every
        other outcome simply leaves the step as it was. Never
        raises."""
        try:
            verdict = self.checker_service.check(step, summary)
        except Exception:  # the checker must never break a step
            return None
        self._refresh_checker_ui()
        if verdict.verdict in ("agree", "flag"):
            if self.current_project is not None:
                record = self.current_project.get_record(
                    "checks", "current"
                ) or {}
                entries = list(record.get("entries", []))
                entries.append(verdict.to_dict())
                self.current_project.put_record(
                    "checks", "current", {"entries": entries[-100:]}
                )
                self.current_project.save()
            if verdict.verdict == "flag":
                self.statusBar().showMessage(verdict.plain())
        return verdict

    # ---------------------------------------------------------- trajectory

    def _refresh_replay_button(self) -> None:
        """The trajectory replay is available exactly when the
        current project holds a demonstration with a track. A
        photo record has no motion, so it never enables replay."""
        available = False
        if self.current_project is not None:
            demo = self.current_project.get_record(
                "demonstration", "current"
            )
            available = bool(
                demo and demo.get("track") and demo.get("kind") != "photo"
            )
        self.simulate_panel.set_replay_available(available)

    # ------------------------------------------------- dual / assisted

    @staticmethod
    def _performer_line(demo) -> str:
        """The performer track's own line, in plain words, from
        its own measured coverage -- never blended with the
        action track's figure."""
        if not demo:
            return ""
        performer = demo.get("performer_track")
        if not performer:
            if demo.get("kind") == "photo":
                return ""
            if demo.get("performer_attempted"):
                # The person tracker actually ran on this recording
                # and could not separate the performer -- only then
                # may the line say so.
                return "PERFORMER: COULD NOT BE SEPARATED FROM THE SCENE"
            # The person tracker never ran for this import (the
            # colour action tracker was used, so the segmentation
            # model was not run -- see _try_performer_track). Say
            # exactly that; claiming a failed separation would
            # overclaim an attempt that never happened.
            return (
                "PERFORMER: NOT TRACKED — THE PERSON TRACKER "
                "DID NOT RUN FOR THIS IMPORT"
            )
        coverage = performer.get("coverage")
        identity = demo.get("performer_identity")
        if isinstance(identity, dict) and not identity.get("passed", True):
            # Stage D: coverage without identity -- the track was
            # "followed" in 14% of the recording and none of it
            # was the performer. The coverage figure stays (it is
            # honest as data), but the line must not present it
            # as a success.
            reason = identity.get("reason", "")
            if isinstance(coverage, (int, float)) and not isinstance(
                coverage, bool
            ):
                line = (
                    f"PERFORMER: FOLLOWED IN {float(coverage):.0%} "
                    "OF THE RECORDING BUT FAILED ITS IDENTITY "
                    "CHECK"
                )
            else:
                line = (
                    "PERFORMER: FOLLOWED BUT FAILED ITS IDENTITY CHECK"
                )
            if reason:
                line += f" — {str(reason).upper()}"
            return line
        if isinstance(coverage, (int, float)) and not isinstance(
            coverage, bool
        ):
            return (
                f"PERFORMER: FOLLOWED IN {float(coverage):.0%} "
                "OF THE RECORDING"
            )
        return "PERFORMER: FOLLOWED — COVERAGE NOT MEASURED"

    @staticmethod
    def _assisted_segment(demo) -> str:
        """The assisted figures for a record, reported separately
        from every measured figure, or "" when there are none."""
        if not demo:
            return ""
        assisted = demo.get("assisted") or {}
        performer = demo.get("assisted_performer_track") or assisted.get(
            "performer_track"
        )
        action = demo.get("assisted_action_track") or assisted.get(
            "action_track"
        )
        if not performer and not action:
            return ""
        def _pct(track) -> str:
            value = (track or {}).get("coverage")
            return f"{float(value):.0%}" if isinstance(value, (int, float)) else "—"

        segment = (
            f"ASSISTED ANALYSIS: PERFORMER {_pct(performer)}, "
            f"ACTION {_pct(action)} (FROM SAMPLED FRAMES)"
        )
        dropped = assisted.get("dropped_count", 0)
        if isinstance(dropped, int) and dropped > 0:
            segment += f" · {dropped} ENTRIES COULD NOT BE USED"
        return segment

    def _refresh_assisted_offer(self) -> None:
        """Show the assisted-analysis offer exactly when the offer
        rule fires for the CURRENT project's record. Re-derived
        on every project switch, like the import status."""
        panel = self.author_panel
        demo = None
        if self.current_project is not None:
            demo = self.current_project.get_record(
                "demonstration", "current"
            )
        if not demo or demo.get("kind") == "photo" or not demo.get("track"):
            panel.set_assisted_offer(False)
            return
        from ..assisted_analysis import should_offer_assisted_analysis

        performer = demo.get("performer_track")
        track = demo.get("track") or {}
        performer_cov = (
            performer.get("coverage") if isinstance(performer, dict) else None
        )
        action_cov = track.get("coverage_measured", track.get("coverage"))
        decision = should_offer_assisted_analysis(
            performer_track=performer,
            action_track=track,
            performer_coverage=(
                float(performer_cov)
                if isinstance(performer_cov, (int, float))
                else None
            ),
            action_coverage=(
                float(action_cov)
                if isinstance(action_cov, (int, float))
                else None
            ),
            separation_failed=not performer,
        )
        panel.set_assisted_offer(bool(decision.offered))

    def run_assisted_analysis(self):
        """The one place the assisted-analysis button leads: the
        service is called through its sole sending entry point,
        and the outcome is shown in plain words. The local,
        measured result stands in every case."""
        from ..assisted_analysis import AssistedResult, request_assisted_analysis

        panel = self.author_panel
        if self.current_project is None:
            panel.show_import_status(
                "OPEN A PROJECT BEFORE ASKING FOR ASSISTED ANALYSIS"
            )
            return None
        demo = self.current_project.get_record("demonstration", "current")
        if not demo:
            panel.show_import_status(
                "NO DEMONSTRATION IMPORTED FOR THIS PROJECT YET"
            )
            return None
        service = getattr(self, "assisted_service", None)
        try:
            if service is not None and not service.configured:
                # Nothing can be sent without an endpoint: the
                # service itself reports that, honestly.
                result = service.analyse([], 0.0, 30.0)
            elif self._stored_demonstration_media_path(demo) is not None:
                result = request_assisted_analysis(
                    self._stored_demonstration_media_path(demo),
                    service=service,
                )
            elif service is not None:
                result = service.analyse([], 0.0, 30.0)
            else:
                result = request_assisted_analysis(None)
        except Exception:
            result = AssistedResult(status="unavailable")
        if result.status == "ok":
            record = dict(demo)
            record["assisted"] = result.to_dict()
            record["assisted_performer_track"] = result.performer_track
            record["assisted_action_track"] = result.action_track
            self.current_project.put_record(
                "demonstration", "current", record
            )
            self.current_project.save()
            segment = self._assisted_segment(record)
            panel.show_import_status(
                " · ".join(
                    part
                    for part in (
                        self._base_import_status(record),
                        segment,
                    )
                    if part
                )
            )
        elif result.status == "not_set_up":
            panel.show_import_status(
                "ASSISTED ANALYSIS: NOT SET UP — THE LOCAL RESULT STANDS"
            )
        else:
            panel.show_import_status(result.plain())
        self._refresh_assisted_offer()
        return result

    # --------------------------------------------------- muse stations
    #
    # The video-first flow (Prince's binding): create a project
    # from a video of ANY practical, add the video, and the app
    # does the needful. Local identification first -- a known
    # practical at HIGH confidence is applied as identified, and
    # nothing is sent. Cannot tell locally: adding the video in a
    # from-video project is the teacher's explicit consent to
    # online analysis (labelled on the button and in the status),
    # so the Muse analyse station reads sampled frames, the
    # result is scored against the library again, a HIGH known
    # practical is applied, and anything else is built as a
    # generated practical -- labelled, teacher to confirm, no
    # unseen value fabricated. Offline / unconfigured /
    # unavailable / unreadable / refused is a plain cannot-tell:
    # the project, its video and its current template stand, and
    # nothing is built. In a library project the import stays
    # local; the same needful flow runs only on the explicit
    # BUILD FROM THIS VIDEO tap.

    def _is_from_video_project(self) -> bool:
        """Whether the open project was created from video, so
        adding its video carries the labelled online-analysis
        consent. The origin survives the placeholder being
        replaced by an identified or generated practical."""
        if self.current_project is None:
            return _is_awaiting_video_data(self.current_template_data)
        record = (
            self.current_project.get_record("template", "current")
            or {}
        )
        return (
            record.get("origin") == "from_video"
            or record.get("name") == FROM_VIDEO_TEMPLATE_NAME
            or _is_awaiting_video_data(record.get("data"))
            or _is_awaiting_video_data(self.current_template_data)
        )

    def _stored_demonstration_media_path(self, demo=None):
        """The demonstration video's file for analysis: the copy
        sealed in the project store first (so a reopened project
        analyses its own saved video, not a path from an earlier
        session), then this session's last import path."""
        if demo is None and self.current_project is not None:
            demo = self.current_project.get_record(
                "demonstration", "current"
            )
        stored = (demo or {}).get("stored_media")
        if stored and self.current_project is not None:
            root = self.current_project.root
            candidate = root / str(stored)
            try:
                inside = candidate.resolve().is_relative_to(
                    root.resolve()
                )
            except (OSError, ValueError):
                inside = False
            if inside and candidate.is_file():
                return candidate
        return self._last_import_path

    @staticmethod
    def _demo_transcript_text(demo) -> str:
        transcript = (demo or {}).get("transcript") or {}
        segments = transcript.get("segments") or []
        return " ".join(
            str(segment.get("text", "")).strip()
            for segment in segments
            if isinstance(segment, dict)
            and str(segment.get("text", "")).strip()
        )

    def _transcript_from_demo(self, demo):
        from ..narration import Transcript, TranscriptSegment

        transcript = (demo or {}).get("transcript") or {}
        segments = []
        for segment in transcript.get("segments") or []:
            if not isinstance(segment, dict):
                continue
            try:
                segments.append(
                    TranscriptSegment(
                        float(segment.get("start_s", 0.0)),
                        float(segment.get("end_s", 0.0)),
                        str(segment.get("text", "")),
                    )
                )
            except (TypeError, ValueError):
                continue
        return Transcript(
            segments=segments,
            language=str(transcript.get("language", "")),
            engine=str(transcript.get("engine", "none")),
            model=str(transcript.get("model", "")),
        )

    @staticmethod
    def _identification_evidence(
        demo, transcript_text, worker_apparatus=(), worker_sequence=""
    ):
        """The identification evidence for a stored demonstration
        record: the narration, the Worker's apparatus and
        procedure summary, and the motion the import composed.
        The motion is the track's own first: a recovered period
        is "periodic"; a track that passed identity with no
        period is "static" (positive static evidence -- the
        thing followed is the expected object, holding still);
        a track with no period and no such evidence is no
        evidence either way, so the frame-difference signature
        the import stored decides instead ("periodic" when the
        frame differences repeat, "static" for a readable
        non-repeating scene, "none" when nothing was measured).
        """
        from ..identification import (
            IdentificationEvidence,
            motion_from_track,
        )

        periodic = (demo or {}).get("periodic") or None
        identity = (demo or {}).get("track_identity") or {}
        motion = motion_from_track(
            (demo or {}).get("track"),
            periodic,
            static_evidence=bool(
                (demo or {}).get("track") is not None
                and isinstance(identity, dict)
                and identity.get("passed")
            ),
        )
        if motion == "none":
            signature = (demo or {}).get("frame_motion_signature")
            if (
                isinstance(signature, dict)
                and signature.get("motion") in ("periodic", "static")
            ):
                motion = signature["motion"]
        return IdentificationEvidence(
            transcript_text=transcript_text or "",
            worker_apparatus=tuple(worker_apparatus),
            worker_sequence=worker_sequence or "",
            motion=motion,
            period_s=(
                periodic.get("mean_period_s")
                if isinstance(periodic, dict)
                else None
            ),
        )

    @staticmethod
    def _stations_client_available(service, client_attr: str) -> bool:
        """Whether one station can be asked. The real service
        carries one client per station (a missing design client
        must not block analysis, and vice versa); a test fake
        carries only ``configured``."""
        if service is None:
            return False
        if hasattr(service, client_attr):
            return getattr(service, client_attr) is not None
        return bool(getattr(service, "configured", False))

    def _store_demo_record(self, record: dict) -> None:
        """Store the demonstration record as current, and carry
        the same analysis / identification / provenance fields
        into the episode copy of the same recording, so the
        episode record never tells an older story."""
        if self.current_project is None:
            return
        self.current_project.put_record(
            "demonstration", "current", record
        )
        for record_id, other in self.current_project.list_records(
            "demonstration"
        ).items():
            if record_id == "current" or not isinstance(other, dict):
                continue
            if (
                other.get("stored_media")
                and other.get("stored_media")
                == record.get("stored_media")
                and other.get("source_name")
                == record.get("source_name")
            ):
                merged = dict(other)
                for key in (
                    "identification",
                    "muse_analysis",
                    "muse_analysis_status",
                    "muse_design",
                    "generated_practical",
                    "generated_refusal",
                    "video_answer",
                    "correction",
                    "template_applied",
                ):
                    if key in record:
                        merged[key] = record[key]
                self.current_project.put_record(
                    "demonstration", record_id, merged
                )

    def _replace_template_record(self, name, data, extra=None):
        """Replace the project's template record, preserving the
        from-video origin so a later video import in this
        project still carries its labelled consent."""
        previous = (
            self.current_project.get_record("template", "current")
            or {}
        )
        record = {
            "name": name,
            "template_id": data.get("template_id", ""),
            "data": data,
        }
        if (
            previous.get("origin") == "from_video"
            or previous.get("name") == FROM_VIDEO_TEMPLATE_NAME
            or _is_awaiting_video_data(previous.get("data"))
        ):
            record["origin"] = "from_video"
        if extra:
            record.update(extra)
        self.current_project.put_record("template", "current", record)
        return record

    def _rebuild_draft_and_show(self, template, data, name, transcript):
        """Rebuild the Author draft from the (new) template and
        the video's transcript, persist it, and refresh every
        panel from the new template. The drafting advisor is not
        used here: no further sending beyond the stations the
        teacher consented to."""
        from ..structuring import build_draft

        draft = build_draft(template, transcript)
        self.current_project.put_record(
            "draft", "current", draft.to_dict()
        )
        self.current_project.save()
        self._set_current(self.current_project, template, data, name)
        self.author_panel.load_draft(draft)
        return draft

    @staticmethod
    def _cannot_tell_status(reason: str) -> str:
        return (
            f"CANNOT TELL WHICH PRACTICAL THIS IS — {reason} — "
            "NOTHING WAS BUILT OR CHANGED; THE PROJECT AND ITS "
            "VIDEO ARE SAVED"
        )

    def _apply_known_template(self, proposal, demo, transcript, segment=""):
        """Apply a HIGH-confidence library identification: the
        library template replaces the placeholder (or the
        library choice the teacher asked Muse to build from),
        the draft is rebuilt, and the video's own readings are
        carried into the applied template as the readings of
        record -- the template's worked-example values stay
        labelled as assumed template values, never presented
        as recovered from or verified by the video. When the
        video recovered no readings, the status says plainly
        that no measurement was taken from the video."""
        from ..library_readings import apply_video_readings
        from ..templates import load_template_data, template_from_data

        analysis = getattr(proposal, "worker_analysis", None)
        transcript_text = (
            getattr(transcript, "full_text", "") or ""
        )
        data = apply_video_readings(
            load_template_data(proposal.template_key),
            analysis,
            transcript_text,
        )
        video_block = data.get("video_readings") or {}
        carried = list(video_block.get("readings") or []) + list(
            video_block.get("derived_readings") or []
        )
        proposal.video_contributed_measurement = bool(carried)
        template = template_from_data(data)
        record = dict(demo or {})
        record["identification"] = proposal.to_dict()
        record["template_applied"] = {
            "kind": "library",
            "name": proposal.template_key,
            "title": proposal.title,
            "band": proposal.band,
            "confidence": round(float(proposal.confidence), 3),
            "video_contributed_measurement": bool(carried),
            "video_readings": carried,
        }
        self._store_demo_record(record)
        self._replace_template_record(
            proposal.template_key,
            data,
            {
                "identified_from_video": True,
                "identification": proposal.to_dict(),
            },
        )
        draft = self._rebuild_draft_and_show(
            template, data, proposal.template_key, transcript
        )
        if carried:
            draft.warnings.append(
                "IDENTIFICATION: identified from this video at "
                f"HIGH confidence ({proposal.confidence:.2f}) "
                "and the library practical applied; the "
                "readings recovered from this video are "
                "carried as the readings of record and the "
                "template's worked-example values are assumed "
                "template values, not video-verified -- "
                "teacher to confirm before use"
            )
        else:
            draft.warnings.append(
                "IDENTIFICATION: identified from this video at HIGH "
                f"confidence ({proposal.confidence:.2f}) and the "
                "library practical applied; no measurement was taken "
                "from the video -- teacher to confirm before use"
            )
        self.current_project.put_record(
            "draft", "current", draft.to_dict()
        )
        self.current_project.save()
        if carried:
            status = (
                "IDENTIFIED FROM THIS VIDEO — "
                f"{proposal.title.upper()} (HIGH CONFIDENCE "
                f"{proposal.confidence:.2f}) — LIBRARY PRACTICAL "
                "APPLIED; READINGS RECOVERED FROM THIS VIDEO "
                "ARE CARRIED AS THE READINGS OF RECORD AND "
                "TEMPLATE VALUES ARE ASSUMED, NOT "
                "VIDEO-VERIFIED — TEACHER TO CONFIRM"
            )
        else:
            status = (
                "IDENTIFIED FROM THIS VIDEO — "
                f"{proposal.title.upper()} (HIGH CONFIDENCE "
                f"{proposal.confidence:.2f}) — LIBRARY PRACTICAL "
                "APPLIED; NO MEASUREMENT WAS TAKEN FROM THE VIDEO — "
                "TEACHER TO CONFIRM"
            )
        return draft, " · ".join(p for p in (segment, status) if p)

    # ------------------------------------------ staged progress

    def _video_progress_start(self):
        """Begin the staged progress of one from-video build:
        the bar fills from completed stages only."""
        from ..self_rating import StageProgress

        self._video_progress = StageProgress()
        self._progress_events = []
        self._video_progress_begin("analysing")

    def _video_progress_show(self):
        progress = getattr(self, "_video_progress", None)
        if progress is None:
            return
        percent = progress.percent()
        label = progress.label()
        self._progress_events.append(
            (progress.current_stage, label, percent)
        )
        panel = getattr(self, "author_panel", None)
        if panel is not None and hasattr(panel, "show_progress"):
            try:
                panel.show_progress(percent, label)
            except Exception:
                pass
        try:
            QApplication.processEvents()
        except Exception:
            pass

    def _video_progress_begin(self, stage, round_no=None):
        progress = getattr(self, "_video_progress", None)
        if progress is None:
            return
        progress.begin(stage, round_no=round_no)
        self._video_progress_show()

    def _video_progress_complete(self, stage):
        progress = getattr(self, "_video_progress", None)
        if progress is None:
            return
        progress.complete(stage)
        self._video_progress_show()

    def _video_progress_round_done(self, round_no):
        progress = getattr(self, "_video_progress", None)
        if progress is None:
            return
        progress.checking_round_done(round_no)
        self._video_progress_show()

    def _video_progress_finish(self):
        progress = getattr(self, "_video_progress", None)
        if progress is None:
            return
        progress.finish()
        self._progress_events.append(
            ("rendering", progress.label(), progress.percent())
        )
        panel = getattr(self, "author_panel", None)
        if panel is not None and hasattr(panel, "finish_progress"):
            try:
                panel.finish_progress()
            except Exception:
                pass
        self._video_progress = None

    # ------------------------------------------ blueprint check

    def _rating_service(self):
        """The blueprint-check service: the injected seam when
        tests set one, else built over the checker service's
        Worker address with the shared token provider."""
        service = getattr(self, "rating_service", None)
        if service is not None:
            return service
        from ..self_rating import RatingService

        try:
            service = RatingService(
                getattr(self, "checker_service", None),
                token_provider=self._worker_token,
            )
        except Exception:
            service = RatingService(None)
        self.rating_service = service
        return service

    def _price_draft_materials(self, template_data) -> dict:
        """Analyse the draft's material prices: the bill of
        materials priced exactly as the blueprint prices it,
        over the draft's own template data. Unpriced apparatus
        is named price-to-confirm, never priced by invention.
        A pricing failure still completes the stage honestly:
        every apparatus item is price-to-confirm."""
        apparatus_names = []
        practical = (template_data or {}).get("practical") or {}
        for item in practical.get("apparatus") or []:
            if isinstance(item, dict) and item.get("name"):
                apparatus_names.append(str(item["name"]))
        try:
            from ..bom import TIERS, generate_bom_for_template
            from ..design import (
                build_gantry,
                template_has_no_suspended_load,
            )

            hint = (template_data or {}).get("machine_design_hint") or {}
            end_effector = (
                hint.get("end_effector")
                if isinstance(hint, dict)
                else None
            )
            no_spool = template_has_no_suspended_load(
                template_data
            ) or _is_awaiting_video_data(template_data)
            part_ids = build_gantry(
                self.current_params(),
                end_effector=end_effector,
                include_suspended_load=not no_spool,
            ).part_ids
            db = self.parts_db()
            tiers = {}
            unpriced: list = []
            for tier in TIERS:
                bom = generate_bom_for_template(
                    db, tier, part_ids, template_data
                )
                tiers[tier] = {
                    "total_ngn": bom.total_ngn,
                    "priced_total_ngn": bom.priced_total_ngn,
                    "provisional": bool(bom.provisional),
                }
                for name in bom.unpriced_apparatus:
                    if name not in unpriced:
                        unpriced.append(name)
            return {
                "status": "priced",
                "tiers": tiers,
                "unpriced_apparatus": unpriced,
                "price_to_confirm": unpriced,
            }
        except Exception:
            return {
                "status": "price_to_confirm",
                "tiers": {},
                "unpriced_apparatus": apparatus_names,
                "price_to_confirm": apparatus_names,
            }

    def _run_blueprint_check(
        self, rating_context, *, analysis_dict, design_dict,
        record, transcript, period_s, motion, correction,
        fit_proposals, answer_context, initial_result,
    ):
        """The blueprint check over one built draft: material
        prices are analysed, then the rating loop rates the
        draft, corrects it with the rating's feedback below
        the bar (asking the design station again when the
        design fit is weakest), and keeps the best-scoring
        draft. Returns ``(bundle, self_rating)`` -- the best
        bundle to render and the check record. The check
        never blocks the answer: a rating that cannot be
        reached renders the best available draft, recorded
        not rated with its gaps listed."""
        from ..self_rating import (
            build_blueprint_draft_summary,
            run_rating_loop,
        )

        path = (rating_context or {}).get("path")
        transcript_text = ""
        if transcript is not None:
            full_text = getattr(transcript, "full_text", "")
            transcript_text = (
                full_text() if callable(full_text) else str(full_text or "")
            )
        service = self._rating_service()
        # Frames are sampled once and reused every round.
        frames = None
        duration_s = None
        if getattr(service, "configured", False):
            try:
                from ..assisted_analysis import (
                    MAX_SAMPLED_FRAMES,
                    sample_frames,
                )
                from ..perception import probe_video

                duration_s = probe_video(path).duration_s
                frames = sample_frames(
                    path, max_frames=MAX_SAMPLED_FRAMES
                )
            except Exception:
                frames = None
                duration_s = None
        self._video_progress_begin("prices")
        bundle = {
            "analysis": analysis_dict,
            "design": design_dict,
            "correction": correction,
            "fit_proposals": [dict(f) for f in fit_proposals],
            "result": initial_result,
            "pricing": self._price_draft_materials(
                initial_result.template_data
            ),
        }
        self._video_progress_complete("prices")

        def rebuild(analysis, design, corr, fits):
            result, _record = self._build_generated_draft(
                analysis, design, record, transcript,
                period_s=period_s, motion=motion, correction=corr,
                fit_proposals=fits, approved_fit_ids=(),
                answer_context=answer_context,
            )
            if not result.ok:
                return None
            return {
                "analysis": analysis,
                "design": design,
                "correction": corr,
                "fit_proposals": [dict(f) for f in fits],
                "result": result,
                "pricing": self._price_draft_materials(
                    result.template_data
                ),
            }

        def rate_fn(current, round_no, previous):
            self._video_progress_begin("checking", round_no=round_no)
            summary = build_blueprint_draft_summary(
                current["result"],
                analysis=current["analysis"],
                design=current["design"],
            )
            return service.rate(
                path,
                sampled_frames=frames,
                duration_s=duration_s,
                transcript_text=transcript_text,
                analysis=current["analysis"],
                blueprint_draft=summary,
                design=summary.get("design"),
                rating_round=round_no,
                previous_rating=previous,
                metrics=summary.get("metrics"),
            )

        def redesign_fn(current, feedback):
            stations = getattr(self, "stations_service", None)
            if not self._stations_client_available(
                stations, "design_client"
            ):
                return None
            design_result, _attempts = self._design_with_retry(
                stations, current["analysis"]
            )
            if (
                design_result is None
                or design_result.status != "ok"
                or design_result.design is None
            ):
                return None
            new_design = design_result.design.to_dict()
            record["muse_design"] = new_design
            self._store_demo_record(record)
            design_record = dict(new_design)
            design_record["source"] = "generated_practical"
            design_record["applied_dimensions"] = []
            design_record["ignored_dimensions"] = []
            self.current_project.put_record(
                "muse_design", "current", design_record
            )
            self.current_project.save()
            return rebuild(
                current["analysis"], new_design,
                current["correction"], current["fit_proposals"],
            )

        def correct_fn(current, feedback):
            try:
                result = service.correct_with_feedback(
                    path,
                    sampled_frames=frames,
                    duration_s=duration_s,
                    transcript_text=transcript_text,
                    draft=current["analysis"],
                    rating_feedback=feedback,
                )
            except Exception:
                return None
            if (
                result is None
                or result.status != "ok"
                or not isinstance(result.corrected_analysis, dict)
            ):
                return None
            fits = [dict(f) for f in current["fit_proposals"]]
            seen = {fit.get("id") for fit in fits}
            for fit in result.fit_proposals or []:
                if isinstance(fit, dict) and fit.get("id") not in seen:
                    fits.append(dict(fit))
                    seen.add(fit.get("id"))
            return rebuild(
                result.corrected_analysis, current["design"],
                result.to_dict(), fits,
            )

        def on_round(round_no, rating):
            if rating is not None:
                self._video_progress_round_done(round_no)

        outcome = run_rating_loop(
            bundle,
            rate_fn=rate_fn,
            correct_fn=correct_fn,
            redesign_fn=redesign_fn,
            on_round=on_round,
        )
        self._video_progress_complete("checking")
        best = outcome.draft
        gaps = list(best["result"].cannot_identify)
        self_rating = outcome.record(gaps=gaps)
        return best, self_rating

    def _build_generated_draft(
        self, analysis_dict, design_dict, demo, transcript,
        period_s=None, motion=None, correction=None,
        fit_proposals=(), approved_fit_ids=(), answer_context=None,
    ):
        """Build the generated practical draft WITHOUT applying
        or showing it: the builder runs over the analysis (and
        the catalogue design, when the design station
        answered) and the result stands as a draft the
        blueprint check can rate before anything is rendered.
        Returns ``(result, record)`` -- the build result and
        the demonstration record copy the apply step stores.
        ``period_s`` is a period genuinely recovered from the
        video's tracked motion and ``motion`` the import's
        motion signature: the builder carries the period as a
        labelled teacher-confirm reading (never a worked
        result) and records the explicit NOT VERIFIED
        verification outcome. Suggested fits are offered for
        teacher approval; only approved fits are applied,
        labelled fitted."""
        from ..generated_practical import build_generated_practical
        from ..muse_correction import correction_alignment_entry

        record = dict(demo or {})
        correction_payload = None
        if isinstance(correction, dict):
            correction_payload = dict(
                correction_alignment_entry(correction)
            )
            correction_payload["dropped_changes"] = list(
                correction.get("dropped") or []
            )
            correction_payload["corrected_blueprint"] = (
                correction.get("corrected_blueprint")
            )
        result = build_generated_practical(
            analysis_dict,
            transcript_text=transcript.full_text,
            design=design_dict,
            source_name=str(record.get("source_name", "")),
            period_s=period_s,
            motion=motion,
            correction=correction_payload,
            fit_proposals=fit_proposals,
            approved_fit_ids=approved_fit_ids,
            answer_context=answer_context,
        )
        return result, record

    def _apply_generated_result(
        self, result, analysis_dict, design_dict, record,
        transcript, segment="", period_s=None, motion=None,
        correction=None, answer_context=None, self_rating=None,
        pricing=None,
    ):
        """Apply one built generated draft, labelled, for
        teacher confirmation. A refusal is a cannot-identify
        ANSWER naming what is missing, and builds nothing.
        ``self_rating`` is the blueprint-check record (rounds,
        final overall, below-bar flag) stored with the answer
        and appended to the alignment record's overall line;
        ``pricing`` is the material-pricing summary recorded
        with the answer."""
        from ..generated_practical import GENERATED_LABEL
        from ..templates import template_from_data

        if self_rating is None:
            # A teacher fit rebuild carries the standing
            # blueprint check forward: deciding a fit is a
            # local rebuild, never a new rating.
            self_rating = record.get("self_rating")
        if not result.ok or result.template_data is None:
            record["generated_refusal"] = {
                "status": result.status,
                "reasons": list(result.reasons),
                "label": result.label,
                "provenance": result.provenance,
                "cannot_identify": list(result.cannot_identify),
                "identified": dict(result.identified),
            }
            record["video_answer"] = {
                "status": "cannot_identify",
                "answered": True,
                "cannot_identify": list(result.cannot_identify),
                "identified": dict(result.identified),
                "reasons": list(result.reasons),
            }
            self._store_demo_record(record)
            self.current_project.save()
            self._fit_context = None
            reasons = "; ".join(result.reasons) or (
                "the video could not be read clearly enough"
            )
            missing = "; ".join(result.cannot_identify)
            recovered_bits = []
            for key in ("apparatus", "steps", "readings", "hazards"):
                values = result.identified.get(key) or []
                if values:
                    recovered_bits.append(
                        f"{key}: {', '.join(str(v) for v in values[:4])}"
                    )
            status = self._cannot_tell_status(
                "ANSWERED — CANNOT IDENTIFY FROM THIS VIDEO: "
                f"NO BLUEPRINT COULD BE BUILT — {reasons}. "
                f"WHAT COULD NOT BE IDENTIFIED: {missing}"
                + (
                    ". WHAT WAS RECOVERED: "
                    + "; ".join(recovered_bits)
                    if recovered_bits
                    else ""
                )
            )
            return None, " · ".join(
                p for p in (segment, status) if p
            )
        data = result.template_data
        if self_rating is not None:
            # The blueprint check joins the alignment record:
            # the record itself, and one plain sentence on the
            # overall line the blueprint renders.
            from ..self_rating import rating_alignment_line

            metadata = data.get("generated_practical")
            if isinstance(metadata, dict):
                alignment = metadata.get("alignment")
                if isinstance(alignment, dict):
                    alignment["self_rating"] = self_rating
                    overall = str(alignment.get("overall") or "")
                    line = rating_alignment_line(self_rating)
                    if line not in overall:
                        alignment["overall"] = (
                            f"{overall} {line}".strip()
                        )
            if isinstance(result.alignment_record, dict):
                result.alignment_record["self_rating"] = self_rating
        name = f"generated:{self.current_project.project_id}"
        provenance = {
            "kind": "generated",
            "name": name,
            "label": result.label,
            "provenance": result.provenance,
            "title": result.title,
            "practical_id": result.practical_id,
            "source_name": result.source_name,
            "warnings": list(result.warnings),
            "not_recovered": list(result.not_recovered),
            "cannot_identify": list(result.cannot_identify),
            "fit_proposals": [dict(f) for f in result.fit_proposals],
            "fitted_items": [dict(f) for f in result.fitted_items],
            "video_contributed_measurement": bool(
                result.recovered_readings
            ),
        }
        record["generated_practical"] = provenance
        record["template_applied"] = provenance
        record["video_answer"] = {
            "status": "blueprint",
            "answered": True,
            "cannot_identify": list(result.cannot_identify),
            "identified": dict(result.identified),
            "fit_proposals": [dict(f) for f in result.fit_proposals],
            "fitted_items": [dict(f) for f in result.fitted_items],
            "completeness": dict(result.completeness),
        }
        if self_rating is not None:
            record["video_answer"]["self_rating"] = self_rating
            record["self_rating"] = self_rating
        if pricing is not None:
            record["material_pricing"] = pricing
        record.pop("generated_refusal", None)
        self._store_demo_record(record)
        self._replace_template_record(
            name,
            data,
            {
                "generated": True,
                "generated_practical": (
                    data.get("generated_practical") or {}
                ),
                "provenance": provenance,
            },
        )
        template = template_from_data(data)
        draft = self._rebuild_draft_and_show(
            template, data, name, transcript
        )
        draft.warnings.append(
            f"{GENERATED_LABEL}: every step, apparatus item and "
            "reading must be confirmed by the teacher before use"
        )
        self.current_project.put_record(
            "draft", "current", draft.to_dict()
        )
        self.current_project.save()
        # Keep the build context for teacher fit decisions:
        # approving or declining a suggested fit rebuilds
        # locally from this same recovered evidence.
        self._fit_context = {
            "analysis_dict": analysis_dict,
            "design_dict": design_dict,
            "demo": record,
            "transcript": transcript,
            "segment": segment,
            "period_s": period_s,
            "motion": motion,
            "correction": correction,
            "fit_proposals": [dict(f) for f in result.fit_proposals],
            "answer_context": answer_context,
        }
        panel = getattr(self, "author_panel", None)
        if panel is not None and hasattr(panel, "show_fit_proposals"):
            panel.show_fit_proposals(result.fit_proposals)
        pending_fits = [
            fit for fit in result.fit_proposals
            if fit.get("status") == "pending"
        ]
        status = (
            f"{GENERATED_LABEL} — {result.title.upper()} — "
            "TEACHER TO CONFIRM EVERY STEP BEFORE USE"
            f" — {len(result.cannot_identify)} ITEM(S) NOT "
            "IDENTIFIED, LISTED IN THE BLUEPRINT"
        )
        if pending_fits:
            status += (
                f"; {len(pending_fits)} SUGGESTED FIT(S) — "
                "APPROVE TO INCLUDE IN AUTHOR"
            )
        if result.fitted_items:
            status += (
                f"; {len(result.fitted_items)} FITTED ITEM(S) "
                "INCLUDED AS FITTED — TEACHER APPROVED"
            )
        if self_rating is not None:
            status += " — " + self._self_rating_status(self_rating)
        return draft, " · ".join(p for p in (segment, status) if p)

    @staticmethod
    def _self_rating_status(self_rating) -> str:
        """The blueprint-check clause of the import status, in
        plain neutral words: the score when rated, the honest
        not-rated statement (never a score) when not."""
        record = self_rating if isinstance(self_rating, dict) else {}
        overall = record.get("final_overall")
        if record.get("status") == "rated" and isinstance(
            overall, (int, float)
        ):
            line = f"BLUEPRINT CHECK {float(overall):.1f}/10"
            if record.get("rendered_below_threshold"):
                line += (
                    " — BELOW THE 6.5 CHECK BAR; GAPS LISTED "
                    "IN THE BLUEPRINT"
                )
            return line
        reason = str(record.get("not_rated_reason") or "")
        if "connection" in reason:
            return (
                "BLUEPRINT CHECK — NOT RATED (CONNECTION) — "
                "GAPS LISTED IN THE BLUEPRINT"
            )
        return (
            "BLUEPRINT CHECK — NOT RATED — GAPS LISTED IN "
            "THE BLUEPRINT"
        )

    def _apply_generated_template(
        self, analysis_dict, design_dict, demo, transcript, segment="",
        period_s=None, motion=None, correction=None,
        fit_proposals=(), approved_fit_ids=(), answer_context=None,
        rating_context=None,
    ):
        """Build the generated practical and apply it, labelled,
        for teacher confirmation. With a ``rating_context``
        (the from-video build paths), the draft is built
        first, material prices are analysed, the blueprint
        check rates it (correcting and re-rating below the
        bar), and only then is the best draft applied and
        rendered. Without one -- a teacher fit rebuild -- the
        draft is built and applied directly, with no online
        call: a teacher decision never triggers a rating."""
        result, record = self._build_generated_draft(
            analysis_dict, design_dict, demo, transcript,
            period_s=period_s, motion=motion, correction=correction,
            fit_proposals=fit_proposals,
            approved_fit_ids=approved_fit_ids,
            answer_context=answer_context,
        )
        self_rating = None
        pricing = None
        if result.ok and rating_context is not None:
            bundle, self_rating = self._run_blueprint_check(
                rating_context,
                analysis_dict=analysis_dict,
                design_dict=design_dict,
                record=record,
                transcript=transcript,
                period_s=period_s,
                motion=motion,
                correction=correction,
                fit_proposals=fit_proposals,
                answer_context=answer_context,
                initial_result=result,
            )
            result = bundle["result"]
            analysis_dict = bundle["analysis"]
            design_dict = bundle["design"]
            correction = bundle["correction"]
            pricing = bundle["pricing"]
        self._video_progress_begin("rendering")
        draft, status = self._apply_generated_result(
            result, analysis_dict, design_dict, record, transcript,
            segment=segment, period_s=period_s, motion=motion,
            correction=correction, answer_context=answer_context,
            self_rating=self_rating, pricing=pricing,
        )
        self._video_progress_complete("rendering")
        return draft, status

    # ---------------------------------------------------- fit approvals

    def _rebuild_with_fit_decisions(self):
        """Rebuild the generated practical after a teacher fit
        decision, locally from the kept build context. No
        online call is made for a teacher decision."""
        context = getattr(self, "_fit_context", None)
        if not context:
            return None
        proposals = [dict(f) for f in context["fit_proposals"]]
        approved = [
            fit["id"] for fit in proposals
            if fit.get("status") == "approved"
        ]
        try:
            draft, status = self._apply_generated_template(
                context["analysis_dict"],
                context["design_dict"],
                context["demo"],
                context["transcript"],
                segment=context["segment"],
                period_s=context["period_s"],
                motion=context["motion"],
                correction=context["correction"],
                fit_proposals=proposals,
                approved_fit_ids=approved,
                answer_context=context["answer_context"],
            )
        except Exception:
            # Never an error surface: the standing blueprint
            # remains the answer, and the fit decision that
            # could not be applied is named specifically.
            status = self._cannot_tell_status(
                "ANSWERED — THE BLUEPRINT FROM THIS VIDEO "
                "STANDS AS BUILT: THE FIT DECISION COULD NOT "
                "BE APPLIED ON THIS COMPUTER. WHAT COULD NOT "
                "BE IDENTIFIED: the fitted items — not "
                "identified — teacher to confirm (the fit "
                "decision could not be applied; the standing "
                "blueprint lists every gap)"
            )
            panel = getattr(self, "author_panel", None)
            if panel is not None:
                panel.show_import_status(status)
            self.statusBar().showMessage(status)
            return None
        panel = getattr(self, "author_panel", None)
        if panel is not None:
            panel.show_import_status(status)
        self.statusBar().showMessage(status)
        return draft

    def _decide_fit(self, fit_id: str, decision: str):
        context = getattr(self, "_fit_context", None)
        if not context or not fit_id:
            return None
        for fit in context["fit_proposals"]:
            if fit.get("id") == fit_id:
                fit["status"] = decision
        return self._rebuild_with_fit_decisions()

    def approve_fit(self, fit_id: str):
        """Teacher approval for one suggested fit: it enters
        the blueprint labelled fitted — teacher approved."""
        return self._decide_fit(fit_id, "approved")

    def decline_fit(self, fit_id: str):
        """Teacher declines one suggested fit: the item stays
        listed as not identified."""
        return self._decide_fit(fit_id, "declined")

    def approve_all_fits(self):
        context = getattr(self, "_fit_context", None)
        if not context:
            return None
        for fit in context["fit_proposals"]:
            if fit.get("status") == "pending":
                fit["status"] = "approved"
        return self._rebuild_with_fit_decisions()

    def decline_all_fits(self):
        context = getattr(self, "_fit_context", None)
        if not context:
            return None
        for fit in context["fit_proposals"]:
            if fit.get("status") == "pending":
                fit["status"] = "declined"
        return self._rebuild_with_fit_decisions()

    def _run_video_needful(self, path, demo, transcript, local_proposal=None):
        """Do the needful for one added video. Every video gets
        an answer (Prince, 2026-12-12): a HIGH library
        identification, a generated blueprint built from what
        was recovered (with suggested fits offered for teacher
        approval), or a specific cannot-identify statement
        naming what is missing. No exit path returns a bare
        failure: an internal failure is caught here and still
        answered with the specific cannot-identify statement
        built from the recovered evidence."""
        self._video_progress_start()
        try:
            return self._run_video_needful_inner(
                path, demo, transcript,
                local_proposal=local_proposal,
            )
        except Exception:
            return self._answer_after_internal_failure(
                demo, transcript
            )
        finally:
            self._video_progress_finish()

    def _answer_after_internal_failure(self, demo, transcript):
        """The structured answer when the from-video flow hit
        an internal failure: what was recovered is named, what
        could not be identified is named, and the project and
        its video stand saved. Never an error surface."""
        from ..video_answer import specific_missing

        record = dict(demo or {})
        transcript_text = ""
        if transcript is not None:
            full_text = getattr(transcript, "full_text", "")
            transcript_text = (
                full_text() if callable(full_text) else str(full_text or "")
            )
        missing = specific_missing(
            transcript_text=transcript_text,
            analysis=record.get("muse_analysis") or {},
            builder_reasons=(
                "the practical could not be assembled from the "
                "recovered evidence on this computer",
            ),
        )
        record["video_answer"] = {
            "status": "cannot_identify",
            "answered": True,
            "cannot_identify": missing,
            "reasons": [
                "the practical could not be assembled from the "
                "recovered evidence on this computer"
            ],
        }
        try:
            self._store_demo_record(record)
            self.current_project.save()
        except Exception:
            pass
        status = self._cannot_tell_status(
            "ANSWERED — CANNOT IDENTIFY FROM THIS VIDEO: "
            "NO BLUEPRINT COULD BE BUILT — THE PRACTICAL "
            "COULD NOT BE ASSEMBLED FROM THE RECOVERED "
            "EVIDENCE ON THIS COMPUTER. WHAT COULD NOT BE "
            "IDENTIFIED: " + "; ".join(missing)
        )
        return None, status, None

    def _design_with_retry(self, service, analysis_dict):
        """The design station with its full retry budget: a
        retryable status is retried up to MAX_WORKER_ATTEMPTS
        logical attempts before the design is given up on (the
        generated practical is still built, with its platform
        default labelled and the design named not identified).
        Returns ``(result_or_None, attempts)``."""
        from ..assisted_analysis import MAX_WORKER_ATTEMPTS

        result = None
        attempts = 0
        while attempts < MAX_WORKER_ATTEMPTS:
            attempts += 1
            try:
                result = service.design(analysis_dict, None)
            except Exception:
                result = None
            status = getattr(result, "status", "unavailable")
            if (
                status in ("unavailable", "invalid_response")
                and attempts < MAX_WORKER_ATTEMPTS
            ):
                continue
            break
        return result, attempts

    def _degraded_video_answer(
        self, path, record, transcript, evidence, *,
        worker_status, attempts=0, segment="",
        readability_reasons=(), partial_analysis=None,
    ):
        """The answer when the online analysis did not answer:
        built from whatever WAS recovered (any partial
        analysis, the transcript's own procedure clauses, local
        transcript recovery). A discernible task still gets
        the review and design stations at their full retry
        budget, then a blueprint with its gaps listed; an
        indiscernible one gets the specific cannot-identify
        statement. The offline needs-connection refusal stands
        when no blueprint can be built -- with the specific
        missing items named."""
        from ..assisted_analysis import attach_transcript_recovery
        from ..video_answer import build_recovered_analysis

        stations_exhausted = []
        if worker_status in (
            "unavailable", "invalid_response", "no_frames",
            "not_set_up", "off",
        ):
            stations_exhausted.append({
                "station": "online analysis",
                "attempts": attempts,
                "detail": worker_status,
            })
        recovered_analysis, discernible, _reasons = (
            build_recovered_analysis(
                partial_analysis,
                transcript.full_text,
                readability_reasons=readability_reasons,
            )
        )
        recovered_analysis = attach_transcript_recovery(
            recovered_analysis, transcript.full_text
        )
        answer_context = {
            "worker_status": worker_status,
            "attempts": attempts,
            "stations_exhausted": stations_exhausted,
            "readability_reasons": list(readability_reasons),
        }
        self._video_progress_complete("analysing")
        if not discernible:
            draft, status = self._apply_generated_template(
                recovered_analysis, None, record, transcript,
                segment=segment,
                period_s=evidence.period_s if evidence else None,
                motion=evidence.motion if evidence else None,
                answer_context=answer_context,
            )
            return draft, status, None
        # A task is discernible from the recovered evidence:
        # the review and design stations still get their full
        # budget over the recovered draft.
        self._video_progress_begin("robotics")
        service = getattr(self, "stations_service", None)
        analysis_dict, correction_result = self._review_correct_draft(
            path, transcript, recovered_analysis, record
        )
        answer_segment = (
            "ONLINE ANALYSIS DID NOT ANSWER"
            + (
                f" AFTER {attempts} ATTEMPTS"
                if attempts
                else ""
            )
            + " — ANSWER BUILT FROM RECOVERED EVIDENCE"
        )
        if correction_result is not None:
            answer_segment = " · ".join(
                part
                for part in (answer_segment, correction_result.plain())
                if part
            )
            if correction_result.status != "ok":
                stations_exhausted.append({
                    "station": "review",
                    "attempts": getattr(correction_result, "attempts", 0),
                    "detail": (
                        getattr(correction_result, "detail", "")
                        or correction_result.status
                    ),
                })
        else:
            stations_exhausted.append({
                "station": "review",
                "attempts": 0,
                "detail": "not set up",
            })
        design_dict = None
        if self._stations_client_available(service, "design_client"):
            design_result, design_attempts = self._design_with_retry(
                service, analysis_dict
            )
            if (
                design_result is not None
                and design_result.status == "ok"
                and design_result.design is not None
            ):
                design_dict = design_result.design.to_dict()
                record["muse_design"] = design_dict
                self._store_demo_record(record)
                design_record = dict(design_dict)
                design_record["source"] = "generated_practical"
                design_record["applied_dimensions"] = []
                design_record["ignored_dimensions"] = []
                self.current_project.put_record(
                    "muse_design", "current", design_record
                )
                self.current_project.save()
            else:
                stations_exhausted.append({
                    "station": "design",
                    "attempts": design_attempts,
                    "detail": (
                        getattr(design_result, "status", "unavailable")
                    ),
                })
                if design_result is not None:
                    record["muse_design_status"] = design_result.status
                    self._store_demo_record(record)
                    self.current_project.save()
        answer_context["stations_exhausted"] = stations_exhausted
        self._video_progress_complete("robotics")
        draft, status = self._apply_generated_template(
            analysis_dict, design_dict, record, transcript,
            segment=answer_segment,
            period_s=evidence.period_s if evidence else None,
            motion=evidence.motion if evidence else None,
            correction=(
                correction_result.to_dict()
                if correction_result is not None
                else None
            ),
            fit_proposals=(
                list(correction_result.fit_proposals)
                if correction_result is not None
                and correction_result.status == "ok"
                else ()
            ),
            answer_context=answer_context,
            rating_context={"path": path},
        )
        return draft, status, None

    def _run_video_needful_inner(
        self, path, demo, transcript, local_proposal=None
    ):
        from ..identification import refine_with_worker
        from ..muse_correction import offline_refusal_status

        if (
            local_proposal is not None
            and local_proposal.status == "proposed"
            and local_proposal.band == "HIGH"
            and local_proposal.template_key
        ):
            self._video_progress_complete("analysing")
            self._video_progress_begin("rendering")
            draft, status = self._apply_known_template(
                local_proposal,
                demo,
                transcript,
                segment=(
                    "IDENTIFIED ON THIS COMPUTER — "
                    "NOTHING WAS SENT"
                ),
            )
            self._video_progress_complete("rendering")
            return draft, status, None
        record = dict(demo or {})
        evidence = self._identification_evidence(
            record, transcript.full_text
        )
        service = getattr(self, "stations_service", None)
        if not self._stations_client_available(
            service, "analyse_client"
        ):
            record["muse_analysis_status"] = "not_set_up"
            self._store_demo_record(record)
            self.current_project.save()
            return self._degraded_video_answer(
                path, record, transcript, evidence,
                worker_status="not_set_up",
                attempts=0,
                readability_reasons=(
                    "ONLINE ANALYSIS IS NOT SET UP ON THIS "
                    "COMPUTER, SO THE VIDEO CANNOT BE READ "
                    "ONLINE — CONNECT IT AND TAP 'BUILD FROM "
                    "THIS VIDEO'",
                ),
            )
        if path is None:
            record["muse_analysis_status"] = "no_frames"
            self._store_demo_record(record)
            self.current_project.save()
            return self._degraded_video_answer(
                path, record, transcript, evidence,
                worker_status="no_frames",
                attempts=0,
                segment=(
                    "THE VIDEO FILE IS NOT AVAILABLE TO READ — "
                    "ADD THE VIDEO AGAIN IN AUTHOR"
                ),
                readability_reasons=(
                    "the video file is not available to read",
                ),
            )
        if evidence.motion == "none":
            # No motion evidence was stored at import: measure
            # the frame-difference signature now, so the third
            # signal is not zeroed for want of a track.
            try:
                from ..perception import frame_motion_signature

                signature = frame_motion_signature(path)
            except Exception:
                signature = None
            if (
                isinstance(signature, dict)
                and signature.get("motion") in ("periodic", "static")
            ):
                record["frame_motion_signature"] = signature
                evidence = self._identification_evidence(
                    record, transcript.full_text
                )
        recorder = _AnalyseVideoRecorder(service)
        proposal = refine_with_worker(
            evidence,
            video_path=path,
            stations_service=recorder,
        )
        # ``refine_with_worker`` keeps only ``result.analysis``:
        # carry the dropped count the station reported into the
        # stored analysis, so the import line can say how much
        # of the reply was unusable. The recorder holds the
        # result the refinement actually answered with.
        dropped = getattr(
            recorder.last_analyse_result, "dropped", None
        )
        if (
            isinstance(proposal.worker_analysis, dict)
            and isinstance(dropped, dict)
            and dropped
        ):
            proposal.worker_analysis = {
                **proposal.worker_analysis,
                "dropped": dict(dropped),
            }
        record["identification"] = proposal.to_dict()
        if proposal.worker_status != "ok":
            record["muse_analysis_status"] = proposal.worker_status
            if proposal.worker_analysis is not None:
                record["muse_analysis"] = proposal.worker_analysis
            self._store_demo_record(record)
            self.current_project.save()
            attempts = int(getattr(proposal, "worker_attempts", 0) or 0)
            readability_reasons = []
            readability = (proposal.worker_analysis or {}).get(
                "readability"
            )
            if isinstance(readability, dict):
                readability_reasons = [
                    str(reason)
                    for reason in readability.get("reasons") or []
                ]
            reasons = {
                "not_set_up": (
                    "ONLINE ANALYSIS IS NOT SET UP ON THIS "
                    "COMPUTER"
                ),
                "off": "ONLINE ANALYSIS IS SWITCHED OFF",
                # Offline: the upload path refuses honestly with
                # a plain "needs a connection" status when no
                # blueprint can be built from recovered evidence.
                "unavailable": offline_refusal_status(),
                "invalid_response": (
                    "THE ONLINE ANALYSIS REPLY COULD NOT BE USED"
                ),
                "no_frames": (
                    "NO FRAMES COULD BE SAMPLED FROM THE VIDEO"
                ),
            }
            if proposal.worker_status == "unreadable":
                detail = " ".join(readability_reasons).strip()
                segment = (
                    "THE VIDEO COULD NOT BE READ CLEARLY ENOUGH "
                    "TO IDENTIFY THE PRACTICAL"
                    + (f" — {detail}" if detail else "")
                )
            else:
                segment = reasons.get(
                    proposal.worker_status,
                    "ONLINE ANALYSIS COULD NOT READ THE VIDEO",
                )
            return self._degraded_video_answer(
                path, record, transcript, evidence,
                worker_status=proposal.worker_status,
                attempts=attempts,
                segment=segment,
                readability_reasons=readability_reasons,
                partial_analysis=proposal.worker_analysis,
            )
        analysis_dict = proposal.worker_analysis or {}
        # Local transcript recovery rides on the analysis
        # from here on: readings and hazards the narration
        # states in plain words (a quadrat count the station
        # refused as unitless) are recovered on this computer
        # with their source spans, so the correction review,
        # the library carry-over and the generated builder
        # all see the numbers the video itself stated.
        # Nothing in the transcript is sent anywhere new:
        # the review already carries the transcript.
        from ..assisted_analysis import attach_transcript_recovery

        analysis_dict = attach_transcript_recovery(
            analysis_dict, transcript.full_text
        )
        proposal.worker_analysis = analysis_dict
        record["muse_analysis"] = analysis_dict
        record["muse_analysis_status"] = "ok"
        segment = self._muse_analysis_segment(analysis_dict)
        self._store_demo_record(record)
        self.current_project.save()
        if (
            proposal.status == "proposed"
            and proposal.band == "HIGH"
            and proposal.template_key
        ):
            self._video_progress_complete("analysing")
            self._video_progress_begin("rendering")
            draft, status = self._apply_known_template(
                proposal, record, transcript, segment=segment
            )
            self._video_progress_complete("rendering")
            return draft, status, None
        # The correction loop (generated path only -- the library
        # path above is untouched): frames + transcript + the
        # local draft go to the review route, and only the
        # corrections that pass local validation reach the draft
        # before design / blueprint. The review gets its full
        # retry budget; an unavailable review leaves the local
        # draft standing, recorded honestly in the blueprint's
        # not-identified list -- never a pretend-corrected
        # draft and never a silent loss.
        stations_exhausted = []
        correction_result = None
        analysis_dict, correction_result = self._review_correct_draft(
            path, transcript, analysis_dict, record
        )
        if correction_result is not None:
            segment = " · ".join(
                part
                for part in (segment, correction_result.plain())
                if part
            )
            if correction_result.status != "ok":
                stations_exhausted.append({
                    "station": "review",
                    "attempts": getattr(correction_result, "attempts", 0),
                    "detail": (
                        getattr(correction_result, "detail", "")
                        or correction_result.status
                    ),
                })
        else:
            stations_exhausted.append({
                "station": "review",
                "attempts": 0,
                "detail": "not set up",
            })
        # The analysis (with its review) is complete; the
        # robotics stage designs the machine for the practical.
        self._video_progress_complete("analysing")
        self._video_progress_begin("robotics")
        # Unknown practical: the design station configures the
        # standard platform from the analysis (catalogue modules
        # and end effector only -- the builder validates it),
        # at its full retry budget; when it is unavailable the
        # generated practical is still built, with its platform
        # default labelled and the design named not identified.
        design_dict = None
        if self._stations_client_available(service, "design_client"):
            design_result, design_attempts = self._design_with_retry(
                service, analysis_dict
            )
            if (
                design_result is not None
                and design_result.status == "ok"
                and design_result.design is not None
            ):
                design_dict = design_result.design.to_dict()
                record["muse_design"] = design_dict
                self._store_demo_record(record)
                design_record = dict(design_dict)
                design_record["source"] = "generated_practical"
                design_record["applied_dimensions"] = []
                design_record["ignored_dimensions"] = []
                self.current_project.put_record(
                    "muse_design", "current", design_record
                )
                self.current_project.save()
            else:
                stations_exhausted.append({
                    "station": "design",
                    "attempts": design_attempts,
                    "detail": (
                        getattr(design_result, "status", "unavailable")
                    ),
                })
                if design_result is not None:
                    record["muse_design_status"] = design_result.status
                    self._store_demo_record(record)
                    self.current_project.save()
        self._video_progress_complete("robotics")
        draft, status = self._apply_generated_template(
            analysis_dict, design_dict, record, transcript,
            segment=segment,
            period_s=evidence.period_s,
            motion=evidence.motion,
            correction=(
                correction_result.to_dict()
                if correction_result is not None
                else None
            ),
            fit_proposals=(
                list(correction_result.fit_proposals)
                if correction_result is not None
                and correction_result.status == "ok"
                else ()
            ),
            answer_context={
                "worker_status": "ok",
                "attempts": int(
                    getattr(proposal, "worker_attempts", 0) or 0
                ),
                "stations_exhausted": stations_exhausted,
            },
            rating_context={"path": path},
        )
        return draft, status, None

    def _review_correct_draft(self, path, transcript, analysis_dict, record):
        """The correction loop over the local draft: frames +
        transcript + draft go to the review route, and only the
        corrections that pass local validation reach the draft.
        Returns ``(draft, result)``: the corrected draft (or the
        local draft unchanged when the review did not answer)
        and the review result, recorded in the demonstration
        record. Never raises: any failure returns the local
        draft unchanged with the result recorded."""
        from ..muse_correction import (
            MuseCorrectionService,
            build_draft_blueprint,
        )

        service = getattr(self, "correction_service", None)
        if service is None:
            try:
                service = MuseCorrectionService(
                    getattr(self, "checker_service", None),
                    token_provider=self._worker_token,
                )
            except Exception:
                return analysis_dict, None
        transcript_text = ""
        if transcript is not None:
            full_text = getattr(transcript, "full_text", "")
            transcript_text = (
                full_text() if callable(full_text) else full_text
            )
        # No blueprint draft exists at the review point (design
        # / blueprint run after the review): the blueprint sent
        # is derived from the draft itself -- its title, its
        # sequence, one section per procedure step -- real draft
        # text, nothing invented, no empty fake sections.
        draft_blueprint = build_draft_blueprint(analysis_dict)
        # The review station gets its full retry budget: a
        # retryable answer is retried up to MAX_WORKER_ATTEMPTS
        # logical attempts before the review is given up on.
        # Decided answers (route not deployed, not authorised,
        # rejected) are not retried -- they will not change.
        from ..assisted_analysis import MAX_WORKER_ATTEMPTS

        decided_details = {
            "route_not_deployed",
            "not_authorised",
            "rejected",
            "no_frames",
        }
        result = None
        total_attempts = 0
        logical_attempts = 0
        while logical_attempts < MAX_WORKER_ATTEMPTS:
            logical_attempts += 1
            try:
                result = service.review(
                    video_path=path,
                    transcript_text=(
                        str(transcript_text or "")
                    ),
                    draft=analysis_dict,
                    draft_blueprint=draft_blueprint,
                )
            except Exception:
                return analysis_dict, None
            total_attempts += max(
                1, int(getattr(result, "attempts", 0) or 0)
            )
            if (
                result.status in ("unavailable", "invalid_response")
                and str(getattr(result, "detail", "") or "")
                not in decided_details
                and logical_attempts < MAX_WORKER_ATTEMPTS
            ):
                continue
            break
        if result is not None and logical_attempts > 1:
            try:
                result.attempts = total_attempts
            except Exception:
                pass
        record["correction"] = result.to_dict()
        self._store_demo_record(record)
        self.current_project.save()
        if (
            result.status == "ok"
            and isinstance(result.corrected_analysis, dict)
        ):
            return result.corrected_analysis, result
        return analysis_dict, result

    def run_muse_video_analysis(self):
        """The one place the BUILD FROM THIS VIDEO
        button leads: explicit tap only in a library project
        (nothing auto-sends on import there). The needful flow
        applies a HIGH known practical or builds a generated
        one, labelled for teacher confirmation; every failure is
        a plain cannot-tell and the current template stands."""
        from ..identification import IdentificationProposal

        panel = self.author_panel
        if self.current_project is None:
            panel.show_import_status(
                "OPEN A PROJECT BEFORE BUILDING FROM A VIDEO"
            )
            return None
        demo = self.current_project.get_record("demonstration", "current")
        if not demo:
            panel.show_import_status(
                "NO DEMONSTRATION IMPORTED FOR THIS PROJECT YET"
            )
            return None
        local_proposal = None
        stored = demo.get("identification")
        if isinstance(stored, dict):
            candidate = IdentificationProposal.from_dict(stored)
            if (
                candidate.status == "proposed"
                and candidate.band == "HIGH"
                and candidate.template_key
                and candidate.template_key
                != self.current_template_name
            ):
                local_proposal = candidate
        transcript = self._transcript_from_demo(demo)
        path = self._stored_demonstration_media_path(demo)
        draft, status, result = self._run_video_needful(
            path, demo, transcript, local_proposal=local_proposal
        )
        panel.show_import_status(status)
        self.statusBar().showMessage(status)
        return result if result is not None else draft

    @staticmethod
    def _muse_analysis_segment(analysis_dict) -> str:
        """The Muse analysis figures for the import line:
        apparatus / materials / actions counted, the overall
        confidence, and how many entries the station dropped
        as unusable. Takes the analysis dict (the shape the
        refinement path keeps), not the station result."""
        analysis = analysis_dict or {}
        segment = (
            "VIDEO ANALYSIS: COMPLETE — "
            f"{len(analysis.get('apparatus') or [])} APPARATUS, "
            f"{len(analysis.get('materials') or [])} MATERIALS, "
            f"{len(analysis.get('actions') or [])} ACTIONS IDENTIFIED"
        )
        overall = (analysis.get("confidence") or {}).get("overall")
        if isinstance(overall, (int, float)) and not isinstance(
            overall, bool
        ):
            segment += f" — OVERALL CONFIDENCE {float(overall):.0%}"
        dropped = analysis.get("dropped") or {}
        if isinstance(dropped, dict):
            dropped_total = sum(
                int(value)
                for value in dropped.values()
                if isinstance(value, (int, float))
                and not isinstance(value, bool)
            )
            if dropped_total:
                segment += (
                    f" — {dropped_total} DROPPED AS UNUSABLE"
                )
        return segment

    def _base_import_status(self, demo) -> str:
        """The measured import summary for one demonstration
        record: action figure and performer figure, distinct."""
        parts = ["DEMONSTRATION IMPORTED"]
        track = (demo or {}).get("track") or {}
        coverage = track.get("coverage_measured", track.get("coverage"))
        if isinstance(coverage, (int, float)):
            parts.append(
                f"TRACKED {float(coverage):.0%} OF THE FRAMES CHECKED"
            )
        performer_line = self._performer_line(demo)
        if performer_line:
            parts.append(performer_line)
        return " · ".join(parts)

    def _trajectory_replay(self, result):
        """The retargeted trajectory as a lesson replay (the same
        track type Playback animates), labelled with its honest
        timing note."""
        from ..playback import LessonReplay

        label = (
            "MACHINE FOLLOWING YOUR RECORDED DEMONSTRATION — "
            + result.timing_note
        )
        if result.clamped_points:
            label += (
                f" — {result.clamped_points} POINTS CLAMPED TO "
                "THE REACH ENVELOPE"
            )
        times = [p[0] for p in result.points]
        deltas = [
            b - a for a, b in zip(times, times[1:]) if b > a
        ]
        sample_hz = 1.0 / (sum(deltas) / len(deltas)) if deltas else 10.0
        return LessonReplay.from_points(
            result.points,
            label=label,
            sample_hz=sample_hz,
            x_label="carriage (mm)",
            y_label="drop (mm)",
        )

    def _retarget_current_demonstration(self):
        """Retarget the current project's recorded demonstration
        onto the current design. Returns (result, None) or
        (None, plain_reason)."""
        from ..retarget import RetargetError, retarget_track

        if self.current_project is None:
            return None, "NO PROJECT OPEN — CREATE OR OPEN A PROJECT FIRST"
        demo = self.current_project.get_record("demonstration", "current")
        if demo and demo.get("kind") == "photo":
            return None, (
                "THIS IS A PHOTO — POSITION ONLY, NO MOVEMENT TO REPLAY"
            )
        track = (demo or {}).get("track")
        if not track:
            return None, (
                "NO RECORDED DEMONSTRATION — IMPORT ONE IN AUTHOR "
                "FIRST"
            )
        try:
            result = retarget_track(
                track,
                float(demo.get("width") or 0),
                float(demo.get("height") or 0),
                self.current_params(),
                self.safety_panel.kernel.limits,
            )
        except RetargetError as exc:
            return None, str(exc)
        return result, None

    def run_trajectory_replay(self):
        """Retarget the recorded demonstration onto the machine
        and show the machine following the human's actual path in
        Simulate, with the fidelity report. The result is stored
        on the project and reused by lesson building."""
        panel = self.simulate_panel
        result, reason = self._retarget_current_demonstration()
        if result is None:
            panel.show_message(f"TRAJECTORY REPLAY — {reason}")
            return None
        self.last_trajectory = result
        if self.current_project is not None:
            self.current_project.put_record(
                "trajectory", "current", result.to_dict()
            )
            self.current_project.save()
        panel.show_trajectory(result, self._trajectory_replay(result))
        return result

    def _fade_stack(self, _index: int) -> None:
        """Section changes fade in instead of swapping instantly.
        Skipped entirely when the window is not shown (tests) or
        motion is reduced -- the end state is identical either way."""
        if not self.isVisible() or not motion_enabled():
            return
        self.stack.setGraphicsEffect(self._fade_effect)
        self._fade_anim.stop()
        self._fade_anim.setStartValue(0.25)
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.start()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().showEvent(event)
        if getattr(self, "_intro_shown", False):
            return
        self._intro_shown = True
        if motion_enabled():
            BootIntro(self.centralWidget()).start()

    def current_section(self) -> str:
        return SECTIONS[self.stack.currentIndex()]

    def load_lesson(self, lesson) -> None:
        """Load a lesson package into the Playback panel and show it."""
        self.playback_panel.load_lesson(lesson, self.current_params())
        self.nav.setCurrentRow(SECTIONS.index("Playback"))

    def ask_robot(self, question: str):
        """The one place the robot Q&A button leads: the question
        goes to the stations service with the current project as
        context -- the practical, the lesson's step titles, and
        the last verification summary when one exists. Explicit
        tap only; an empty question sends nothing. The answer is
        shown with its AI-answer label; the local result stands
        in every case."""
        from ..muse_stations import EXPLAIN_LABEL, ExplainResult

        panel = self.playback_panel
        if not isinstance(question, str) or not question.strip():
            return None
        if self.current_project is None or panel.lesson is None:
            panel.show_robot_answer(
                "ASK THE ROBOT: OPEN A PROJECT AND BUILD A LESSON FIRST"
            )
            return None
        service = getattr(self, "stations_service", None)
        if service is None or not getattr(service, "configured", False):
            panel.show_robot_answer(
                "ROBOT ANSWERS: NOT SET UP — ASK YOUR TEACHER INSTEAD"
            )
            return None
        lesson = panel.lesson
        context: dict = {
            "practical": self.current_template_name,
            "steps": [step.title for step in lesson.steps],
        }
        outcome = self.last_verification
        if outcome is not None:
            verification: dict = {
                "passed": bool(outcome.passed),
                "track_basis": getattr(
                    outcome, "track_basis", "simulation"
                ),
            }
            sim_fit = getattr(outcome, "sim_fit", None)
            if isinstance(sim_fit, dict) and "recovered_value" in sim_fit:
                verification["simulated_value"] = sim_fit[
                    "recovered_value"
                ]
            teacher_fit = getattr(outcome, "teacher_fit", None)
            if isinstance(teacher_fit, dict) and (
                "recovered_value" in teacher_fit
            ):
                verification["teacher_value"] = teacher_fit[
                    "recovered_value"
                ]
            context["verification"] = verification
        try:
            result = service.explain(question.strip(), context)
        except Exception:
            result = ExplainResult(status="unavailable")
        if result.status == "ok":
            panel.show_robot_answer(f"{EXPLAIN_LABEL}\n{result.answer}")
        else:
            panel.show_robot_answer(result.plain())
        return result

    # ---------------------------------------------------- project store

    def _draft_advisor(self):
        """The drafting advisor for new drafts: the owner's
        drafting Worker when its address is configured in the
        environment (MIMFORGE_WORKER_URL), otherwise None --
        structuring then uses its always-available offline
        advisor, exactly as designed. The address is configuration
        only; no key ever lives in the app."""
        url = load_worker_url()
        if not url:
            return None
        from ..structuring import WorkerAdvisor

        return WorkerAdvisor(url)

    def parts_db(self):
        """The parts database the BOM is priced from: the editable
        ``parts.json`` beside the projects, when one is present and
        readable, otherwise the built-in estimates. Loaded once per
        window; a broken file falls back to the defaults rather
        than breaking the Design panel."""
        if getattr(self, "_parts_db", None) is None:
            from ..bom import PartsDB

            db = PartsDB()
            candidate = self.projects_dir / "parts.json"
            if candidate.is_file():
                try:
                    db = PartsDB.load(candidate)
                except (OSError, ValueError, KeyError, TypeError):
                    db = PartsDB()
            self._parts_db = db
        return self._parts_db

    def available_templates(self) -> list[dict]:
        from ..templates import list_templates

        return list_templates()

    def saved_projects(self) -> list["ProjectSummary"]:
        """One summary per project in the store, in id order: title,
        created / last-saved dates, and whether it holds a
        demonstration with how many episodes -- so two copies of
        the same title can be told apart in the list, and the copy
        carrying the teacher's recording is visible at a glance."""
        from ..projects import ProjectSummary, list_projects, project_summary

        return [
            project_summary(self.projects_dir, project_id)
            for project_id in list_projects(self.projects_dir)
        ]

    def create_project_from_video(self, title: str):
        """Create a from-video project for ANY practical: the
        placeholder claims no practical, and adding the project
        video in Author is the next step (and the labelled
        online-analysis consent)."""
        return self.create_project(FROM_VIDEO_TEMPLATE_NAME, title)

    def create_project(self, template_name: str, title: str):
        """Create a project from a bundled template -- or, for
        the from-video choice, with the awaiting-video
        placeholder that claims no practical yet -- build its
        draft, make it current and show it in Author."""
        from ..narration import Transcript
        from ..projects import create_project as _create
        from ..structuring import build_draft
        from ..templates import load_template_data, template_from_data

        self._persist_current_draft()
        from_video = template_name == FROM_VIDEO_TEMPLATE_NAME
        base = _slugify(title)
        project_id, n = base, 2
        while (self.projects_dir / project_id).exists():
            project_id = f"{base}-{n}"
            n += 1
        if from_video:
            data = _awaiting_video_template_data(title, project_id)
            try:
                template = template_from_data(data)
            except (ValueError, KeyError, TypeError):
                self.projects_panel.status_label.setText(
                    "STATUS: THE FROM-VIDEO PROJECT COULD NOT BE "
                    "CREATED"
                )
                return None
        else:
            try:
                data = load_template_data(template_name)
                template = template_from_data(data)
            except (OSError, ValueError, KeyError, TypeError):
                self.projects_panel.status_label.setText(
                    "STATUS: THAT TEMPLATE COULD NOT BE READ — "
                    "THE PROJECT WAS NOT CREATED"
                )
                return None
        project = _create(self.projects_dir, project_id, title)
        record = {
            "name": template_name,
            "template_id": template.id,
            "data": data,
        }
        if from_video:
            record["origin"] = "from_video"
            record["awaiting_video"] = True
        project.put_record("template", "current", record)
        draft = build_draft(
            template,
            Transcript(),
            advisor=None if from_video else self._draft_advisor(),
        )
        project.put_record("draft", "current", draft.to_dict())
        project.save()
        self._set_current(project, template, data, template_name)
        self.author_panel.load_draft(draft)
        self.projects_panel.refresh_projects()
        self.projects_panel.show_current(title)
        self.nav.setCurrentRow(SECTIONS.index("Author"))
        if from_video:
            status = (
                f"{AWAITING_VIDEO_LABEL} — ADD THE PROJECT VIDEO "
                "IN AUTHOR NEXT. " + FROM_VIDEO_CONSENT_NOTE
            )
            self.author_panel.show_import_status(status)
            self.statusBar().showMessage(status)
        else:
            self.statusBar().showMessage(f"PROJECT CREATED — {title}")
        self._run_checker(
            "draft",
            {
                "steps": len(draft.steps),
                "source": "from_video" if from_video else "template",
                "transcript_engine": getattr(
                    draft, "transcript_engine", "offline"
                ),
            },
        )
        return project

    def open_project(self, project_id: str):
        """Open a saved project and load its draft into Author. A
        project whose saved contents no longer match its seal is
        refused in plain words -- never opened, never a crash."""
        from ..projects import IntegrityError, ProjectError
        from ..projects import open_project as _open
        from ..structuring import AuthoringDraft, build_draft
        from ..narration import Transcript
        from ..templates import template_from_data

        self._persist_current_draft()
        try:
            project = _open(self.projects_dir, project_id)
        except IntegrityError:
            self.projects_panel.status_label.setText(
                "STATUS: THAT PROJECT COULD NOT BE OPENED — ITS SAVED "
                "CONTENTS DO NOT MATCH ITS SEAL"
            )
            return None
        except (ProjectError, OSError, ValueError):
            self.projects_panel.status_label.setText(
                "STATUS: THAT PROJECT COULD NOT BE OPENED"
            )
            return None
        record = project.get_record("template", "current")
        if record is None:
            self.projects_panel.status_label.setText(
                "STATUS: THAT PROJECT CARRIES NO TEMPLATE"
            )
            return None
        data = record["data"]
        template = template_from_data(data)
        draft_record = project.get_record("draft", "current")
        if draft_record is not None:
            draft = AuthoringDraft.from_dict(draft_record)
        else:
            draft = build_draft(
            template, Transcript(), advisor=self._draft_advisor()
        )
        self._set_current(project, template, data, record.get("name", ""))
        self.author_panel.load_draft(draft)
        self.projects_panel.show_current(project.title)
        self.nav.setCurrentRow(SECTIONS.index("Author"))
        self.statusBar().showMessage(f"PROJECT OPEN — {project.title}")
        return project

    def _set_current(self, project, template, data, template_name: str) -> None:
        self.current_project = project
        self.current_template = template
        self.current_template_data = data
        self.current_template_name = template_name
        self.last_verification = None
        self.design_panel.show_design(
            project.title, self.current_params(), self.bom_tables()
        )
        self.simulate_panel.show_project(project.title)
        self.deliver_panel.show_project(
            project.title, self.current_assessment()
        )
        self.last_trajectory = None
        # The Playback lesson belongs to the project it was built
        # from: unload it on every project switch so Playback (and
        # the HTML / package exports, which read the loaded
        # lesson) can never present or export the previous
        # project's lesson under this project's name.
        self.playback_panel.clear_lesson()
        self._refresh_replay_button()
        self.author_panel.set_from_video_mode(
            self._is_from_video_project()
        )
        self.projects_panel.show_first_run_guide(False)
        self.refresh_demonstration_set()
        self._refresh_import_status()
        if self._sync_on:
            self.push_sync_metadata()

    def _refresh_import_status(self) -> None:
        """Show the Author import line for the CURRENT project only.

        The line used to keep the last import's text when the user
        opened another project, so it read as evidence about a
        project it had nothing to do with (walk finding,
        2026-11-29). It is now re-derived from the open project's
        own stored episode set on every project switch: the latest
        episode's own import summary, or a plain "none yet" line
        when the project holds no demonstration. A set record that
        cannot be read leaves the line blank -- the Projects panel
        already shows that problem row, and a failed import leaves
        no episode behind, so its failure text never survives a
        switch either."""
        from ..episodes import EpisodeError, demonstration_set

        panel = self.author_panel
        if self.current_project is None:
            panel.show_import_status("")
            self._refresh_assisted_offer()
            return
        demo = self.current_project.get_record("demonstration", "current")
        if demo and demo.get("kind") == "photo":
            regions = demo.get("regions") or []
            panel.show_import_status(
                f"PHOTO IMPORTED — {len(regions)} REGIONS FOUND · "
                "FROM ONE PHOTO — POSITION ONLY, NO MOVEMENT."
            )
            self._refresh_assisted_offer()
            return
        try:
            episode_set = demonstration_set(self.current_project)
        except EpisodeError:
            panel.show_import_status("")
            self._refresh_assisted_offer()
            return
        if not episode_set.episodes:
            if _is_awaiting_video_data(self.current_template_data):
                panel.show_import_status(
                    f"{AWAITING_VIDEO_LABEL} — ADD THE PROJECT "
                    "VIDEO IN AUTHOR NEXT. "
                    + FROM_VIDEO_CONSENT_NOTE
                )
            else:
                panel.show_import_status(
                    "NO DEMONSTRATION IMPORTED FOR THIS PROJECT YET"
                )
            self._refresh_assisted_offer()
            return
        latest = max(episode_set.episodes, key=lambda e: e.number)
        summary = f"DEMONSTRATION IMPORTED — EPISODE {latest.number}"
        if latest.source_name:
            summary += f" · {latest.source_name}"
        if latest.coverage is not None:
            summary += (
                f" · TRACKED {latest.coverage:.0%} "
                "OF THE FRAMES CHECKED"
            )
        # The performer figure is this record's own, reported
        # distinctly -- never blended into the action figure.
        latest_demo = self.current_project.get_record(
            "demonstration", latest.demonstration_id
        ) or demo
        performer_line = self._performer_line(latest_demo)
        if performer_line:
            summary += f" · {performer_line}"
        assisted_segment = self._assisted_segment(latest_demo)
        if assisted_segment:
            summary += f" · {assisted_segment}"
        if _is_awaiting_video_data(self.current_template_data):
            summary += (
                f" · {AWAITING_VIDEO_LABEL} — CANNOT TELL WHICH "
                "PRACTICAL THIS IS YET; TAP 'BUILD FROM THIS VIDEO' "
                "TO TRY ONLINE ANALYSIS"
            )
        else:
            generated = (
                (self.current_template_data or {}).get(
                    "generated_practical"
                )
                or {}
            )
            if generated.get("label"):
                summary += f" · {generated['label']}"
        panel.show_import_status(summary)
        self._refresh_assisted_offer()

    def refresh_demonstration_set(self) -> None:
        """Rebuild the Projects panel's demonstration-set view from
        the current project's episode set. A set record that cannot
        be read is shown as one plain-words problem row -- the
        project still opens and nothing else is affected."""
        from ..episodes import EpisodeError, demonstration_set

        panel = self.projects_panel
        if self.current_project is None:
            panel.show_episodes([])
            return
        try:
            episode_set = demonstration_set(self.current_project)
        except EpisodeError:
            panel.show_episodes(
                [
                    (
                        0,
                        "THE EPISODE LIST COULD NOT BE READ — "
                        "THE PROJECT STILL OPENS",
                    )
                ]
            )
            return
        records = self.current_project.list_records("demonstration")
        missing = set(episode_set.missing_demonstrations(records))
        rows = []
        for episode in episode_set.episodes:
            parts = [f"EPISODE {episode.number}"]
            if episode.source_name:
                parts.append(episode.source_name)
            if episode.coverage is not None:
                parts.append(
                    "TRACKED "
                    f"{episode.coverage:.0%} OF THE FRAMES CHECKED"
                )
            else:
                parts.append("TRACKING NOT MEASURED")
            if episode.period_s is not None:
                parts.append(f"PERIOD {episode.period_s:.3f} S")
            else:
                parts.append("PERIOD NOT MEASURED")
            parts.append(
                "VERDICT: "
                + episode.verdict.upper().replace("-", " ")
            )
            if episode.number in missing:
                parts.append("DEMONSTRATION RECORD MISSING")
            rows.append((episode.number, " · ".join(parts)))
            # The performer track gets its own line, with its own
            # figure -- the two coverages are never blended.
            episode_demo = self.current_project.get_record(
                "demonstration", episode.demonstration_id
            )
            performer_line = self._performer_line(episode_demo)
            if performer_line:
                rows.append((episode.number, performer_line))
        panel.show_episodes(rows)

    def set_episode_verdict(self, number, verdict: str) -> None:
        """Record the teacher's verdict on one episode and save it.
        A missing selection or an unknown verdict is a plain status,
        never a crash; a set record that cannot be read is reported
        the same way and the verdict is not recorded."""
        from ..episodes import (
            EpisodeError,
            demonstration_set,
            save_demonstration_set,
        )
        from ..projects import ProjectError

        panel = self.projects_panel
        if self.current_project is None or number is None:
            return
        try:
            episode_set = demonstration_set(self.current_project)
            episode_set.set_verdict(number, verdict)
        except EpisodeError as exc:
            panel.status_label.setText(f"STATUS: {str(exc).upper()}")
            return
        save_demonstration_set(self.current_project, episode_set)
        try:
            self.current_project.save()
        except ProjectError:
            panel.status_label.setText(
                "STATUS: THE VERDICT COULD NOT BE SAVED — "
                "THE PROJECT STORE REPORTED A PROBLEM"
            )
            return
        self.refresh_demonstration_set()
        panel.status_label.setText(
            "STATUS: EPISODE "
            f"{number} MARKED {verdict.upper().replace('-', ' ')}"
        )

    def _episodes_payload(self) -> dict | None:
        """The current project's episode set as stored data, for the
        signed package -- None when the project holds no episodes
        or the set cannot be read (the export then carries no
        episodes file and is otherwise unchanged)."""
        from ..episodes import EpisodeError, demonstration_set

        if self.current_project is None:
            return None
        try:
            episode_set = demonstration_set(self.current_project)
        except EpisodeError:
            return None
        if not episode_set.episodes:
            return None
        return episode_set.to_dict()

    def _persist_current_draft(self) -> None:
        from ..projects import ProjectError

        if self.current_project is None:
            return
        draft = self.author_panel.current_draft()
        if draft is not None:
            self.current_project.put_record(
                "draft", "current", draft.to_dict()
            )
            try:
                self.current_project.save()
            except ProjectError:
                # Persisting the outgoing draft is best-effort: a
                # damaged store must not crash this call -- the
                # open/create that follows reports the damage in
                # plain words on its own path.
                pass

    # ------------------------------------------------------------ design

    def current_params(self):
        """The current project's machine parameters (defaults until
        a project stores its own design record)."""
        from ..design import GantryParameters

        if self.current_project is not None:
            record = self.current_project.get_record("design", "current")
            if record:
                try:
                    return GantryParameters(**record)
                except (TypeError, ValueError):
                    pass
        return GantryParameters()

    def bom_tables(self):
        """Every tier's full itemised BOM for the current machine:
        (tier, Bom) pairs in tier order. Template-aware, exactly
        as the blueprint prices it: density, optics, generated
        and awaiting-video machines carry no spool drum / release
        gate, the template's apparatus is priced at its stated
        quantities, and a generated practical's unpriced
        apparatus becomes price-to-confirm lines with a
        provisional total. The Design panel renders the lines;
        the totals are each Bom's own total."""
        from ..bom import TIERS, generate_bom_for_template
        from ..design import build_gantry, template_has_no_suspended_load

        data = self.current_template_data
        hint = (data or {}).get("machine_design_hint") or {}
        end_effector = (
            hint.get("end_effector")
            if isinstance(hint, dict)
            else None
        )
        no_spool = template_has_no_suspended_load(
            data
        ) or _is_awaiting_video_data(data)
        part_ids = build_gantry(
            self.current_params(),
            end_effector=end_effector,
            include_suspended_load=not no_spool,
        ).part_ids
        db = self.parts_db()
        return [
            (
                tier,
                generate_bom_for_template(db, tier, part_ids, data),
            )
            for tier in TIERS
        ]

    def bom_totals(self) -> list[tuple[str, float]]:
        return [
            (tier, bom.total_ngn) for tier, bom in self.bom_tables()
        ]

    # The dimensions a Muse design may set: the nine scalar
    # dimensions of GantryParameters. Anything else Muse names is
    # ignored and named in the status, never applied blindly.
    _MUSE_DIMENSION_FIELDS = (
        "span_mm",
        "height_mm",
        "section_mm",
        "base_depth_mm",
        "carriage_width_mm",
        "carriage_height_mm",
        "spool_radius_mm",
        "spool_length_mm",
        "foot_height_mm",
    )

    def generate_design_with_muse(self):
        """The one place the Muse design button leads: the stored
        video analysis configures the standard platform, and the
        configuration is offered as an alternative to the local
        template design -- the teacher keeps it by tapping, and
        ignores it by not tapping. Explicit tap only. Only
        dimensions that name a real gantry field are applied, and
        the resulting machine must still validate: on a validation
        failure the old design stands and the status says so."""
        import dataclasses

        from ..muse_stations import DesignResult

        panel = self.design_panel
        if self.current_project is None:
            panel.set_status("OPEN A PROJECT FIRST")
            return None
        demo = self.current_project.get_record("demonstration", "current")
        analysis = (demo or {}).get("muse_analysis")
        if not analysis:
            panel.set_status(
                "READ THE VIDEO FIRST — NO VIDEO ANALYSIS "
                "FOR THIS PROJECT YET"
            )
            return None
        service = getattr(self, "stations_service", None)
        if service is None or not getattr(service, "configured", False):
            panel.set_status(DesignResult(status="not_set_up").plain())
            return None
        try:
            result = service.design(
                analysis, self.current_template_name or None
            )
        except Exception:
            result = DesignResult(status="unavailable")
        if result.status != "ok" or result.design is None:
            panel.set_status(result.plain())
            return result
        design = result.design
        current = self.current_params()
        applied: dict[str, float] = {}
        ignored: list[str] = []
        for name, value in (design.dimensions_mm or {}).items():
            if name in self._MUSE_DIMENSION_FIELDS and isinstance(
                value, (int, float)
            ) and not isinstance(value, bool):
                applied[name] = float(value)
            else:
                ignored.append(str(name))
        new_params = (
            dataclasses.replace(current, **applied)
            if applied
            else current
        )
        try:
            new_params.validate()
        except ValueError:
            panel.set_status(
                "DESIGN: THE NEW DIMENSIONS DO NOT FIT TOGETHER — "
                "THE CURRENT DESIGN STANDS"
            )
            return result
        record = design.to_dict()
        record["applied_dimensions"] = sorted(applied)
        record["ignored_dimensions"] = sorted(ignored)
        self.current_project.put_record("muse_design", "current", record)
        self.current_project.put_record(
            "design", "current", dataclasses.asdict(new_params)
        )
        self.current_project.save()
        self.design_panel.show_design(
            self.current_project.title,
            self.current_params(),
            self.bom_tables(),
        )
        parts = [
            "DESIGN APPLIED — SHOWING NEW DESIGN — "
            f"{len(design.modules)} MODULES"
        ]
        if design.end_effector:
            parts.append(
                f"END EFFECTOR {design.end_effector.upper()}"
            )
        dropped_total = sum(
            int(value) for value in result.dropped.values()
        )
        if dropped_total:
            parts.append(f"{dropped_total} DROPPED AS UNUSABLE")
        if ignored:
            parts.append(
                "IGNORED UNKNOWN DIMENSIONS: "
                + ", ".join(sorted(ignored))
            )
        panel.set_status(" — ".join(parts))
        return result

    # ------------------------------------------------------- stage 3 views

    def current_wiring_diagram(self, tier: str | None = None):
        """The generated wiring schematic for the current design
        at one tier (the tier's own part names on the nodes).
        Template-aware like the BOM: a density, optics,
        generated or awaiting-video machine wires no spool set,
        and its own practical nodes come from its template."""
        from ..wiring import build_wiring_diagram

        tables = dict(self.bom_tables())
        bom = tables.get(tier or "prototype") or tables["prototype"]
        hint = (self.current_template_data or {}).get(
            "machine_design_hint"
        ) or {}
        return build_wiring_diagram(
            self.current_params(),
            bom,
            db=self.parts_db(),
            template_data=self.current_template_data,
            end_effector=(
                "none_fitted"
                if _is_awaiting_video_data(
                    self.current_template_data
                )
                else hint.get("end_effector")
                if isinstance(hint, dict)
                else None
            ),
        )

    def current_panel_layout(self):
        """The generated control-panel face for the current
        template (its own control list, the stop guaranteed)."""
        from ..wiring import build_panel_layout

        return build_panel_layout(self.current_template_data or {})

    def _design_tier(self) -> str:
        """The tier the Design panel is currently showing --
        assembly cards and the dossier price against it."""
        combo = getattr(self.design_panel, "tier_combo", None)
        if combo is not None and combo.currentData():
            return str(combo.currentData())
        return "prototype"

    def show_design_section(self):
        """Back from the BUILD IT player to the Design section.

        The stack must be set explicitly, not only via the nav:
        BUILD IT is launched FROM Design, so the nav row is usually
        already on Design and setCurrentRow then fires no change --
        the stack would stay on the assembly page and BACK would
        look dead (retroactive audit finding, 2026-11-27)."""
        self.nav.setCurrentRow(SECTIONS.index("Design"))
        self.stack.setCurrentWidget(self.design_panel)

    def show_assembly(self, narrate: bool = True):
        """BUILD IT: generate the coupling sequence for the
        current design at the Design panel's tier, narrate it
        through the Stage 2 speech layer, and open the assembly
        player. Narration is an enhancement: if no voice can
        render, the player still opens, silent, with its text."""
        from ..assembly import build_assembly_plan, narrate_assembly_steps

        plan = build_assembly_plan(
            self.current_params(), self._design_tier(), db=self.parts_db()
        )
        if narrate:
            try:
                narrate_assembly_steps(plan)
            except Exception:
                pass  # silent-safe: the steps keep their text
        self.assembly_panel.set_plan(plan)
        self.stack.setCurrentWidget(self.assembly_panel)
        return plan

    # -------------------------------------------------------- verification

    def run_verification(self):
        """Run the Phase 4 pipeline for the current project and show
        the outcome in the Simulate panel."""
        from ..verification import run_verification as _run

        if self.current_template is None:
            self.simulate_panel.show_message(
                "NO PROJECT OPEN — CREATE OR OPEN A PROJECT FIRST"
            )
            return None
        # When the project holds a recorded demonstration, the
        # shape checks run against it (machine versus human);
        # otherwise verification says plainly that it checked the
        # simulation against itself.
        teacher_track = None
        if self.current_project is not None:
            demo = self.current_project.get_record(
                "demonstration", "current"
            )
            if demo:
                teacher_track = demo.get("track")
        try:
            outcome = _run(
                self.current_template,
                self.current_template_data,
                params=self.current_params(),
                length_scale=self.current_length_scale(),
                teacher_track=teacher_track,
            )
        except Exception as exc:  # plain-words failure, never a crash
            self.simulate_panel.show_message(
                f"VERIFICATION COULD NOT RUN — {exc}"
            )
            return None
        self.last_verification = outcome
        self.simulate_panel.show_outcome(outcome)
        self._run_checker(
            "verification",
            {
                "teacher_value": outcome.teacher_fit.get("recovered_value"),
                "simulated_value": outcome.sim_fit.get("recovered_value"),
                "within_tolerance": outcome.passed,
                "band_percent": outcome.band_percent,
                "track_basis": outcome.track_basis,
            },
        )
        return outcome

    # ------------------------------------------------------- calibration

    def current_length_scale(self) -> float:
        """The current project's stored length calibration (1.0
        until an auto-adjust run corrects it)."""
        if self.current_project is not None:
            record = self.current_project.get_record("calibration", "current")
            if record:
                try:
                    scale = float(record.get("length_scale", 1.0))
                except (TypeError, ValueError):
                    return 1.0
                if scale > 0:
                    return scale
        return 1.0

    def run_auto_adjust(self):
        """Bounded auto-adjust: correct the machine's length scale
        until the simulated outcome lands on the demonstrated one
        inside the template's tolerance band. The corrected scale
        is stored on the project and the verification re-runs so
        the panel shows the corrected outcome. Unfixable cases are
        reported for teacher review, never silently passed."""
        from ..adjust import auto_adjust
        from ..verification import simulated_recovered

        if self.current_template is None:
            self.simulate_panel.show_message(
                "NO PROJECT OPEN — CREATE OR OPEN A PROJECT FIRST"
            )
            return None
        outcome = self.last_verification or self.run_verification()
        if outcome is None:
            return None
        target = float(outcome.teacher_fit["recovered_value"])
        params = self.current_params()
        template = self.current_template
        data = self.current_template_data

        def evaluate(parameters):
            return simulated_recovered(
                template,
                data,
                params=params,
                length_scale=parameters["length_scale"],
            )

        def rule(parameters, value, goal):
            # The recovered value scales inversely with the set
            # lengths, so the scale moves by value/goal.
            return {"length_scale": parameters["length_scale"] * value / goal}

        result = auto_adjust(
            {"length_scale": self.current_length_scale()},
            evaluate=evaluate,
            adjust=rule,
            target=target,
            band_percent=float(outcome.band_percent),
        )
        if result.fixed:
            scale = float(result.final_parameters["length_scale"])
            if self.current_project is not None:
                self.current_project.put_record(
                    "calibration", "current", {"length_scale": scale}
                )
                self.current_project.save()
            self.last_verification = None
            self.run_verification()
            self.simulate_panel.show_adjust(result, scale)
            return result
        self.simulate_panel.show_adjust(
            result, self.current_length_scale()
        )
        return result

    def run_vary(self):
        """The one place the APPLY VARIATION button leads: the
        chosen parameter and value go to the stations service,
        which revises the design. Explicit tap only. The revised
        values are applied to the current design (only parameters
        that name a machine dimension -- the served suspension
        length is a range the machine serves, not a dimension, so
        it is reported and left alone), the machine must still
        validate, and verification and the trajectory replay
        re-run on the revised machine. Rejected changes are shown
        in the readout, never silently dropped."""
        import dataclasses

        from ..design import GantryParameters
        from ..muse_stations import VaryResult, design_parameters_from_gantry

        panel = self.simulate_panel
        if self.current_project is None:
            panel.show_message(
                "NO PROJECT OPEN — CREATE OR OPEN A PROJECT FIRST"
            )
            return None
        name, value = panel.selected_variation()
        if name is None:
            panel.show_message(
                "NO PARAMETER TO VARY — THE DESIGN HAS NO VARYABLE "
                "PARAMETERS"
            )
            return None
        service = getattr(self, "stations_service", None)
        if service is None or not getattr(service, "configured", False):
            result = VaryResult(status="not_set_up")
            panel.show_message(result.plain())
            return result
        params = self.current_params()
        design_dict = {
            "parameters": design_parameters_from_gantry(
                params, self.current_template_data
            )
        }
        try:
            result = service.vary(design_dict, {name: value})
        except Exception:
            result = VaryResult(status="unavailable")
        if result.status != "ok" or result.outcome is None:
            panel.show_message(result.plain())
            return result
        outcome = result.outcome
        revised = (outcome.revised_plan or {}).get("parameters") or {}
        field_names = {
            field.name for field in dataclasses.fields(GantryParameters)
        }
        new_values: dict[str, float] = {}
        skipped: list[str] = []
        for param_name, spec in revised.items():
            if (
                param_name in field_names
                and isinstance(spec, dict)
                and isinstance(spec.get("value"), (int, float))
                and not isinstance(spec.get("value"), bool)
            ):
                new_values[param_name] = float(spec["value"])
            else:
                skipped.append(str(param_name))
        new_params = (
            dataclasses.replace(params, **new_values)
            if new_values
            else params
        )
        try:
            new_params.validate()
        except ValueError:
            panel.show_message(
                "VARY: THE REVISED DIMENSIONS DO NOT FIT TOGETHER — "
                "THE CURRENT DESIGN STANDS"
            )
            return result
        if self.current_project is not None:
            self.current_project.put_record(
                "design", "current", dataclasses.asdict(new_params)
            )
            self.current_project.save()
        self.design_panel.show_design(
            self.current_project.title,
            self.current_params(),
            self.bom_tables(),
        )
        panel.refresh_vary_parameters()
        self.run_verification()
        verification_text = panel.results.toPlainText()
        if panel.replay_button.isEnabled():
            self.run_trajectory_replay()
            panel.results.setPlainText(
                verification_text
                + "\n"
                + panel.results.toPlainText()
            )
        lines = self._vary_report_lines(outcome, skipped)
        panel.results.setPlainText(
            panel.results.toPlainText() + "\n" + "\n".join(lines)
        )
        panel.status_label.setText(f"STATUS: {result.plain()}")
        return result

    @staticmethod
    def _vary_report_lines(outcome, skipped: list[str]) -> list[str]:
        """The vary report for the results readout: what was
        applied, what the revised machine is expected to do, what
        to watch, and -- in full -- what was rejected and why."""
        lines = ["", "VARY — THE DESIGN WAS REVISED"]
        for change in outcome.applied_changes:
            lines.append(
                f"  APPLIED: {change.parameter} "
                f"{change.from_value:g} → {change.to_value:g} "
                f"{change.unit}".rstrip()
            )
        for name in skipped:
            lines.append(
                f"  NOT A MACHINE DIMENSION — LEFT AS THE SERVED RANGE: "
                f"{name}"
            )
        if outcome.expected_results:
            lines.append(f"  EXPECTED: {outcome.expected_results}")
        for point in outcome.watch_points:
            lines.append(f"  WATCH: {point}")
        for rejected in outcome.rejected_changes:
            bounds = ""
            if (
                rejected.minimum is not None
                or rejected.maximum is not None
            ):
                low = (
                    f"{rejected.minimum:g}"
                    if rejected.minimum is not None
                    else "—"
                )
                high = (
                    f"{rejected.maximum:g}"
                    if rejected.maximum is not None
                    else "—"
                )
                bounds = (
                    f" (RANGE {low}–{high} {rejected.unit})".rstrip()
                )
            lines.append(
                f"  REJECTED: {rejected.parameter} — ASKED "
                f"{rejected.requested}{bounds} — {rejected.reason}"
            )
        return lines

    # ------------------------------------------------------------ export

    def export_lesson_html(self, path=None):
        """Write the loaded lesson as one self-contained HTML file
        (the Phase 6 export). With no path, a save dialog asks;
        cancelling is a plain status, never a dead end."""
        from ..playback import export_html_lesson

        lesson = self.playback_panel.lesson
        if lesson is None:
            self.playback_panel.status.setText(
                "STATUS: NO LESSON LOADED — NOTHING TO EXPORT"
            )
            return None
        if path is None:
            chosen, _selected = QFileDialog.getSaveFileName(
                self,
                "Export lesson",
                str(_documents_dir() / f"{lesson.title}.html"),
                "HTML files (*.html)",
            )
            if not chosen:
                self.playback_panel.status.setText(
                    "STATUS: EXPORT CANCELLED"
                )
                return None
            path = chosen
        target = export_html_lesson(lesson, path)
        self.playback_panel.status.setText(
            f"STATUS: LESSON SAVED — {Path(target).name}"
        )
        return target

    def export_cad(self, kind: str, path=None):
        """Write the current design as a CAD file (STEP or STL) for
        manufacture. With no path, a save dialog asks; cancelling is
        a plain status, never a dead end.

        The risk gate covers design exports too (risk.py: "a design
        may not be exported until a teacher has signed"): without a
        valid sign-off for this design, nothing is written."""
        from ..design import build_gantry
        from ..design import export_cad as _export_cad

        assessment = self.current_assessment()
        if assessment is None or not assessment.signed:
            self.design_panel.set_status(
                "EXPORT BLOCKED — SIGN THE RISK ASSESSMENT IN "
                "DELIVER FIRST"
            )
            return None
        suffix = ".step" if kind == "step" else ".stl"
        if path is None:
            chosen, _selected = QFileDialog.getSaveFileName(
                self,
                f"Export {kind.upper()}",
                str(_documents_dir() / f"machine{suffix}"),
                f"CAD files (*{suffix})",
            )
            if not chosen:
                self.design_panel.set_status("EXPORT CANCELLED")
                return None
            path = chosen
        target = Path(path)
        if target.suffix.lower() not in (".step", ".stp", ".stl"):
            target = target.with_suffix(suffix)
        try:
            out = _export_cad(build_gantry(self.current_params()), target)
        except Exception:  # plain-words failure, never a crash
            self.design_panel.set_status(
                "EXPORT FAILED — THE FILE COULD NOT BE WRITTEN"
            )
            return None
        self.design_panel.set_status(f"SAVED — {Path(out).name}")
        return out

    # ------------------------------------------------------------- lesson

    # ------------------------------------------------------- teacher voice

    def _author_step(self):
        """The draft step currently selected in the Author panel."""
        draft = self.author_panel.current_draft()
        index = self.author_panel.current_step_index()
        if draft is None or index is None or not 0 <= index < len(draft.steps):
            return None
        return draft.steps[index]

    def attach_teacher_voice(self):
        """Attach the teacher's own recorded audio file to the
        selected step (Stage 2). The recording replaces the app's
        synthetic voice for that step at lesson build time and is
        labelled as the teacher's voice everywhere."""
        from .. import speech as speech_module

        step = self._author_step()
        if step is None:
            self.author_panel.status_label.setText(
                "STATUS: SELECT A STEP FIRST"
            )
            return
        chosen, _selected = QFileDialog.getOpenFileName(
            self,
            "Attach your voice recording for this step",
            str(_documents_dir()),
            "Audio files (*.wav *.mp3 *.m4a *.ogg *.flac);;All files (*)",
        )
        if not chosen:
            return
        try:
            wav = speech_module.convert_to_wav(
                Path(chosen).read_bytes(), Path(chosen).suffix
            )
            audio = speech_module.StepAudio.teacher(wav)
        except speech_module.SpeechUnavailable as exc:
            self.author_panel.status_label.setText(f"STATUS: {exc}")
            return
        except OSError:
            self.author_panel.status_label.setText(
                "STATUS: THAT FILE COULD NOT BE READ"
            )
            return
        step.voice_audio = audio.to_dict()
        self.author_panel.refresh_voice_label()
        self._persist_current_draft()
        self.author_panel.status_label.setText(
            f"STATUS: TEACHER VOICE ATTACHED — STEP {step.order} "
            f"— {audio.duration_s:.1f} s"
        )

    def remove_teacher_voice(self):
        step = self._author_step()
        if step is None:
            self.author_panel.status_label.setText(
                "STATUS: SELECT A STEP FIRST"
            )
            return
        step.voice_audio = None
        self.author_panel.refresh_voice_label()
        self._persist_current_draft()
        self.author_panel.status_label.setText(
            f"STATUS: TEACHER VOICE REMOVED — STEP {step.order} "
            "— THE APP VOICE WILL READ IT"
        )

    def toggle_teacher_recording(self):
        """Record the teacher's voice for the selected step with
        the computer's microphone (Qt Multimedia -- already a
        declared dependency). Falls back to plain guidance when no
        microphone exists; attaching a file always works."""
        if self._recorder is not None:
            self._recorder.stop()
            return
        step = self._author_step()
        if step is None:
            self.author_panel.status_label.setText(
                "STATUS: SELECT A STEP FIRST"
            )
            return
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtMultimedia import (
                QAudioInput,
                QMediaCaptureSession,
                QMediaDevices,
                QMediaRecorder,
            )
        except Exception:
            self.author_panel.status_label.setText(
                "STATUS: RECORDING IS NOT AVAILABLE ON THIS COMPUTER "
                "— ATTACH A VOICE FILE INSTEAD"
            )
            return
        audio_input_device = QMediaDevices.defaultAudioInput()
        if audio_input_device.isNull():
            self.author_panel.status_label.setText(
                "STATUS: NO MICROPHONE FOUND ON THIS COMPUTER "
                "— ATTACH A VOICE FILE INSTEAD"
            )
            return
        import tempfile

        handle = tempfile.NamedTemporaryFile(
            prefix="mimforge-voice-", suffix=".wav", delete=False
        )
        handle.close()
        self._record_path = Path(handle.name)
        self._capture_session = QMediaCaptureSession(self)
        self._capture_session.setAudioInput(QAudioInput(audio_input_device))
        self._recorder = QMediaRecorder(self)
        self._capture_session.setRecorder(self._recorder)
        self._recorder.recorderStateChanged.connect(
            self._on_recorder_state_changed
        )
        self._recorder.setOutputLocation(
            QUrl.fromLocalFile(str(self._record_path))
        )
        self._recorder.record()
        self.author_panel.set_recording(True)
        self.author_panel.status_label.setText(
            f"STATUS: RECORDING STEP {step.order} — SPEAK NOW, "
            "THEN PRESS STOP RECORDING"
        )

    def _on_recorder_state_changed(self, state) -> None:
        from PySide6.QtMultimedia import QMediaRecorder

        if state != QMediaRecorder.StoppedState or self._recorder is None:
            return
        recorder, self._recorder = self._recorder, None
        self._capture_session = None
        self.author_panel.set_recording(False)
        path, self._record_path = self._record_path, None
        step = self._author_step()
        if path is None or step is None:
            return
        from .. import speech as speech_module

        try:
            wav = speech_module.convert_to_wav(path.read_bytes(), ".wav")
            audio = speech_module.StepAudio.teacher(wav)
        except Exception:
            self.author_panel.status_label.setText(
                "STATUS: THE RECORDING COULD NOT BE SAVED "
                "— TRY ATTACHING A VOICE FILE"
            )
            return
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        if audio.duration_s < 0.3:
            self.author_panel.status_label.setText(
                "STATUS: THAT RECORDING WAS TOO SHORT TO USE "
                "— NOTHING WAS ATTACHED"
            )
            return
        step.voice_audio = audio.to_dict()
        self.author_panel.refresh_voice_label()
        self._persist_current_draft()
        self.author_panel.status_label.setText(
            f"STATUS: TEACHER VOICE RECORDED — STEP {step.order} "
            f"— {audio.duration_s:.1f} s"
        )

    def build_current_lesson(self):
        """Assemble the lesson package from the approved draft plus
        the verification outputs, exactly as the Phase 6 code does,
        and load it into Playback. Nothing is built until every
        draft step carries the teacher's approval."""
        from ..playback import build_lesson

        draft = self.author_panel.current_draft()
        if self.current_template is None or draft is None:
            self.author_panel.status_label.setText(
                "STATUS: NO DRAFT — OPEN A PROJECT FIRST"
            )
            return None
        if draft.approved_count < len(draft.steps):
            self.author_panel.status_label.setText(
                f"STATUS: APPROVE EVERY STEP BEFORE BUILDING THE LESSON"
                f" — {draft.approved_count}/{len(draft.steps)} APPROVED"
            )
            return None
        outcome = self.last_verification or self.run_verification()
        if outcome is None:
            self.author_panel.status_label.setText(
                "STATUS: LESSON NOT BUILT — VERIFICATION NEEDED"
            )
            return None
        replay = outcome.replay
        trajectory, _reason = self._retarget_current_demonstration()
        if trajectory is not None:
            # A recorded demonstration exists: the lesson replays
            # the machine following the human's actual path. The
            # track's own label says so, with its timing note; the
            # simulation track remains the fallback and is never
            # presented as the demonstration.
            replay = self._trajectory_replay(trajectory)
            self.last_trajectory = trajectory
        lesson = build_lesson(
            self.current_template,
            table=outcome.table,
            graph=outcome.graph,
            replay=replay,
            verification_run=outcome.run,
        )
        # The teacher's approved wording is the lesson's wording.
        by_order = {step.order: step for step in draft.steps}
        for step in lesson.steps:
            approved = by_order.get(step.order)
            if approved is None:
                continue
            step.title = approved.title or step.title
            step.narration = approved.draft_text
            step.check_question = approved.check_question or step.check_question
            if approved.safety_notes:
                step.safety_notes = list(approved.safety_notes)
        # Stage 2: render the talking voice now, at build time --
        # teacher recordings replace the app's AI voice per step,
        # and every synthetic step is labelled as AI voice. The
        # progress callback keeps the window alive while a long
        # lesson renders.
        from .. import speech as speech_module

        teacher_audio = {
            step.order: step.voice_audio
            for step in draft.steps
            if step.voice_audio
        }

        def _voice_progress(done: int, total: int) -> None:
            self.author_panel.status_label.setText(
                f"STATUS: BUILDING LESSON — RENDERING VOICE {done}/{total}"
            )
            QApplication.processEvents()

        narration_report = speech_module.attach_narration(
            lesson,
            teacher_audio=teacher_audio,
            progress=_voice_progress,
        )
        lesson.validate()
        self._persist_current_draft()
        self.load_lesson(lesson)
        # The build is done: the Author panel must say so, not
        # keep the last in-progress voice-rendering line (caught
        # by the Stage 2 screenshot audit -- the status bar said
        # LESSON BUILT while Author still said RENDERING 9/9).
        self.author_panel.status_label.setText(
            f"STATUS: LESSON BUILT — {lesson.step_count} STEPS — "
            "PLAYBACK READY"
        )
        self.statusBar().showMessage(
            f"LESSON BUILT — {lesson.step_count} STEPS — PLAYBACK READY"
            f" — {narration_report.summary()}"
        )
        self._run_checker(
            "lesson",
            {
                "steps": lesson.step_count,
                "seconds": round(lesson.total_seconds, 1),
                "replay": (
                    "demonstration" if trajectory is not None
                    else "simulation"
                ),
            },
        )
        return lesson

    # ------------------------------------------------------------ delivery

    def current_assessment(self):
        """The current project's risk assessment: the stored one
        when its hazards still match the template's AND it was made
        for this design (a sign-off only ever covers the hazards
        and the design it was given), otherwise a fresh, unsigned
        assessment built from the template data."""
        from ..delivery import (
            assessment_from_dict,
            build_assessment,
            fingerprint_design,
        )

        if self.current_project is None or self.current_template_data is None:
            return None
        fresh = build_assessment(self.current_template_data)
        fresh.design_fingerprint = fingerprint_design(
            self.current_params()
        )
        record = self.current_project.get_record("risk", "current")
        if record is not None:
            try:
                stored = assessment_from_dict(record)
            except (KeyError, TypeError, ValueError):
                return fresh
            fresh_hazards = {
                (h.id, h.description, h.severity, h.likelihood, h.mitigation)
                for h in fresh.hazards
            }
            stored_hazards = {
                (h.id, h.description, h.severity, h.likelihood, h.mitigation)
                for h in stored.hazards
            }
            if (
                stored_hazards == fresh_hazards
                and stored.design_fingerprint
                == fresh.design_fingerprint
            ):
                return stored
        return fresh

    def sign_assessment(self, teacher_name: str):
        """Teacher sign-off on the risk assessment, through the
        gate's own signing path. The sign-off is stored on the
        project, so it survives closing and reopening."""
        from .. import risk
        from ..delivery import assessment_to_dict

        panel = self.deliver_panel
        if self.current_project is None:
            panel.set_status("OPEN A PROJECT FIRST")
            return None
        name = (teacher_name or "").strip()
        if not name:
            panel.set_status("TYPE THE TEACHER'S NAME TO SIGN")
            return None
        assessment = self.current_assessment()
        risk.sign(assessment, name)
        self.current_project.put_record(
            "risk", "current", assessment_to_dict(assessment)
        )
        # The core-schema SafetyCase view of the signed assessment
        # is stored alongside it, as the schema intends.
        case = risk.to_safety_case(assessment)
        self.current_project.put_record(
            "safety_case",
            "current",
            {
                "practical_id": assessment.practical_id,
                "platform_id": assessment.platform_id,
                "summary": case.risk_assessment,
                "interlocks": list(case.interlocks),
                "signed_by_teacher": case.signed_by_teacher,
            },
        )
        self.current_project.save()
        panel.show_assessment(assessment)
        panel.set_status(f"SIGNED BY {name} — EXPORT IS OPEN")
        self._run_checker(
            "risk",
            {
                "hazards": len(assessment.hazards),
                "signed": True,
                "design_bound": bool(assessment.design_fingerprint),
            },
        )
        return assessment

    def generate_code(self, save_dir=None):
        """Generate the controller + control panel code, run the
        safety check, show the verdict, and save both files. Code
        that fails the check is blocked and never saved."""
        from .. import delivery

        panel = self.deliver_panel
        if self.current_project is None or self.current_template_data is None:
            panel.set_status("OPEN A PROJECT FIRST")
            return None
        try:
            from ..blueprint3d import includes_suspended_load

            bundle = delivery.generate_checked_code(
                self.current_template_data, self.current_params(),
                include_suspended_load=includes_suspended_load(
                    self.current_template_data
                ),
            )
        except delivery.DeliveryError as exc:
            panel.show_code_failure(str(exc))
            panel.set_status("CODE BLOCKED — IT FAILED THE SAFETY CHECK")
            return None
        panel.show_code(bundle)
        self._run_checker(
            "code",
            {
                "local_allowlist": "pass",
                "files": 2,
                "controller_chars": len(bundle.controller),
                "panel_chars": len(bundle.control_panel),
            },
        )
        if save_dir is None:
            chosen = QFileDialog.getExistingDirectory(
                self, "Save the generated code", str(_documents_dir())
            )
            if not chosen:
                panel.set_status(
                    "CODE PASSED THE SAFETY CHECK — SAVE CANCELLED"
                )
                return bundle
            save_dir = chosen
        folder = Path(save_dir)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "controller.py").write_text(
            bundle.controller, encoding="utf-8"
        )
        (folder / "control_panel.py").write_text(
            bundle.control_panel, encoding="utf-8"
        )
        panel.set_status(
            f"CODE SAVED — CONTROLLER + CONTROL PANEL IN {folder.name}"
        )
        return bundle

    def _blueprint_kwargs(self, bundle, polished_prose=None) -> dict:
        """The build arguments for the blueprint document: the
        current project's title, template, design, materials at
        every tier and checked code, plus the lesson, the parts
        database, the design tier, the capability manifest derived
        from the current design, and the last verification run's
        outcome when one exists. The current demonstration record
        rides along too, so the document renders the imported
        video's tracks with BOTH their coverage and their identity
        verdicts -- a failed-identity track is named as a failure
        in the document, never left to read as a success -- and
        the identification proposal the import recorded.
        ``polished_prose`` (the final touches' approved
        replacement texts) rides along only when a polish pass
        supplied it."""
        manifest = None
        try:
            from ..blueprint3d import includes_suspended_load
            from ..manifest import manifest_from_design
            from ..models import SafetyLimits

            manifest = manifest_from_design(
                self.current_params(),
                SafetyLimits(),
                self.current_template_data,
                include_suspended_load=includes_suspended_load(
                    self.current_template_data
                ),
            )
        except Exception:
            # The blueprint derives the manifest itself when the
            # host cannot -- never guess one here.
            manifest = None
        verification = None
        outcome = self.last_verification
        if outcome is not None:
            verification: dict = {
                "passed": bool(outcome.passed),
                "track_basis": getattr(
                    outcome, "track_basis", "simulation"
                ),
            }
            sim_fit = getattr(outcome, "sim_fit", None)
            if isinstance(sim_fit, dict) and "recovered_value" in sim_fit:
                verification["simulated_value"] = sim_fit[
                    "recovered_value"
                ]
            teacher_fit = getattr(outcome, "teacher_fit", None)
            if isinstance(teacher_fit, dict) and (
                "recovered_value" in teacher_fit
            ):
                verification["teacher_value"] = teacher_fit[
                    "recovered_value"
                ]
            fitted = []
            if "simulated_value" in verification:
                fitted.append(
                    {
                        "name": "Simulated value",
                        "value": verification["simulated_value"],
                        "unit": "",
                    }
                )
            if "teacher_value" in verification:
                fitted.append(
                    {
                        "name": "Teacher value",
                        "value": verification["teacher_value"],
                        "unit": "",
                    }
                )
            for fit, label in (
                (teacher_fit, "Teacher slope"),
                (sim_fit, "Simulated slope"),
            ):
                if isinstance(fit, dict) and "slope" in fit:
                    fitted.append(
                        {"name": label, "value": fit["slope"], "unit": ""}
                    )
            verification["fitted"] = fitted
            verification["summary"] = [
                "Verification basis: "
                + str(verification["track_basis"])
            ]
            verification["verdict"] = (
                "PASS" if verification["passed"] else "FAIL"
            )
        # The demonstration record the import stored: the export
        # renders its tracks with coverage AND identity, and the
        # identification proposal it recorded. A missing or
        # unreadable record leaves the document exactly as before
        # -- the export never invents a demonstration.
        demonstration = None
        identification = None
        if self.current_project is not None:
            try:
                demo = self.current_project.get_record(
                    "demonstration", "current"
                )
            except Exception:
                demo = None
            if isinstance(demo, dict):
                demonstration = demo
                identification = demo.get("identification")
        return {
            "project_title": self.current_project.title,
            "template_data": self.current_template_data,
            "params": self.current_params(),
            "tier_boms": dict(self.bom_tables()),
            "code": bundle,
            "lesson": self.playback_panel.lesson,
            "db": self.parts_db(),
            "assembly_tier": self._design_tier(),
            "manifest": manifest,
            "task_plans": None,
            "verification": verification,
            "polished_prose": polished_prose,
            "demonstration": demonstration,
            "identification": identification,
        }

    def export_blueprint(self, path=None, polished_prose=None):
        """Export the blueprint document: the app's ONLY end
        export -- one self-contained HTML file carrying everything
        for this project. It is an export, so the sign-off gate is
        consulted FIRST, before codegen, rendering and any dialog,
        exactly as the signed package and the production document
        gated theirs (finding #2's order); the write path in
        ``blueprint`` re-checks it."""
        from .. import blueprint, delivery, risk

        panel = self.deliver_panel
        if self.current_project is None or self.current_template_data is None:
            panel.set_status("OPEN A PROJECT FIRST")
            return None
        assessment = self.current_assessment()
        try:
            risk.assert_export_ready(assessment)
        except risk.ExportBlocked:
            panel.set_status(
                "EXPORT REFUSED — A TEACHER MUST SIGN THE RISK "
                "ASSESSMENT FIRST"
            )
            return None
        try:
            from ..blueprint3d import includes_suspended_load

            bundle = delivery.generate_checked_code(
                self.current_template_data, self.current_params(),
                include_suspended_load=includes_suspended_load(
                    self.current_template_data
                ),
            )
        except delivery.DeliveryError:
            panel.set_status(
                "EXPORT BLOCKED — THE GENERATED CODE FAILED ITS "
                "SAFETY CHECK"
            )
            return None
        if path is None:
            chosen, _selected = QFileDialog.getSaveFileName(
                self,
                "Export blueprint document",
                str(
                    _documents_dir()
                    / f"{_slugify(self.current_project.title)}-blueprint.html"
                ),
                "HTML files (*.html)",
            )
            if not chosen:
                panel.set_status("EXPORT CANCELLED")
                return None
            path = chosen
        out = blueprint.export_blueprint_document(
            out_path=path,
            assessment=assessment,
            **self._blueprint_kwargs(bundle, polished_prose=polished_prose),
        )
        panel.set_status(
            f"BLUEPRINT SAVED — {Path(out).name} — ONE FILE, "
            "EVERYTHING INSIDE"
        )
        return out

    def final_touches(self):
        """The optional final touches: send the blueprint's prose
        to our cloud AI service for polishing, show the teacher
        exactly what changed (words and figures, section by
        section), and export the polished blueprint only on an
        explicit approval. Any refusal, failure or disapproval
        leaves the local document standing, unchanged."""
        from .. import blueprint, delivery

        panel = self.deliver_panel
        if self.current_project is None or self.current_template_data is None:
            panel.set_status("OPEN A PROJECT FIRST")
            return None
        try:
            from ..blueprint3d import includes_suspended_load

            bundle = delivery.generate_checked_code(
                self.current_template_data, self.current_params(),
                include_suspended_load=includes_suspended_load(
                    self.current_template_data
                ),
            )
        except delivery.DeliveryError:
            panel.set_status(
                "FINAL TOUCHES BLOCKED — THE GENERATED CODE FAILED "
                "ITS SAFETY CHECK"
            )
            return None
        sections = blueprint.blueprint_prose_sections(
            template_data=self.current_template_data,
            params=self.current_params(),
            tier_boms=dict(self.bom_tables()),
            assessment=self.current_assessment(),
            code=bundle,
            lesson=self.playback_panel.lesson,
        )
        service = getattr(self, "stations_service", None)
        if service is None:
            panel.set_status(
                "FINAL TOUCHES: NOT SET UP — YOUR LOCAL DOCUMENT "
                "STANDS, NOTHING WAS CHANGED"
            )
            return None
        try:
            result = service.polish_document(sections)
        except Exception:
            result = None
            try:
                from ..muse_stations import PolishResult

                result = PolishResult(status="unavailable")
            except Exception:
                pass
            if result is None:
                panel.set_status(
                    "FINAL TOUCHES: UNAVAILABLE — YOUR LOCAL "
                    "DOCUMENT STANDS, NOTHING WAS CHANGED"
                )
                return None
        if result.status != "ok":
            panel.set_status(result.plain())
            return None
        summary = blueprint.prose_changes_summary(
            sections, result.sections
        )
        from .deliver import PolishReviewDialog

        dialog = PolishReviewDialog(summary, self)
        if dialog.exec() == QDialog.Accepted:
            return self.export_blueprint(polished_prose=result.sections)
        panel.set_status(
            "FINAL TOUCHES DISAPPROVED — YOUR LOCAL DOCUMENT "
            "STANDS, NOTHING WAS CHANGED"
        )
        return None

    # ------------------------------------------------------ demonstration

    def _sam_model_dir(self) -> Path:
        """Where the click tracker's model files live for this
        installation: the copy bundled inside the app when one is
        present (Resource Layer), else a ``models`` folder beside
        the projects (the repair-download location)."""
        from .. import resources

        resolved = resources.sam_weights_dir()
        if resolved is not None:
            return resolved
        from ..sam_tracker import weights_dir

        return weights_dir(self.projects_dir.parent)

    def _import_progress(self, panel, message: str) -> None:
        """Long-running import work reports through the panel's
        status line; the event loop gets a turn so the words are
        actually painted while the work continues."""
        panel.show_import_status(message)
        QApplication.processEvents()

    def _track_with_click_tracker(self, path, sam_point, sam_tracker_fn, panel):
        """Run the segmentation tracker for an import.

        Returns ``(track, coverage, note)`` -- with a None track
        when the model ran but could not follow the object (the
        import then continues, exactly as a failed colour track
        does) -- or plain None when the import must stop before it
        starts: the model could not be fetched, or no object was
        clicked. The plain status is already showing in both of
        those cases."""
        from ..sam_tracker import (
            SamError,
            ensure_weights,
            track_with_click,
            weights_present,
        )

        folder = self._sam_model_dir()
        progress = lambda frac, msg: self._import_progress(panel, msg)  # noqa: E731
        if sam_tracker_fn is None and not weights_present(folder):
            panel.show_import_status(
                "THE CLICK TRACKER NEEDS ITS MODEL — DOWNLOADING "
                "IT ONCE (ABOUT 130 MB)"
            )
            QApplication.processEvents()
            try:
                ensure_weights(folder, progress=progress)
            except SamError as exc:
                panel.show_import_status(
                    f"{str(exc).upper()} — NOTHING WAS IMPORTED"
                )
                return None
        point = sam_point
        if point is None:
            from ..perception import iter_frames

            frame = None
            for _index, _t, first in iter_frames(path, stride=1):
                frame = first
                break
            if frame is None:
                panel.show_import_status(
                    "THAT FILE IS NOT A READABLE VIDEO — "
                    "NOTHING WAS IMPORTED"
                )
                return None
            from .sam_picker import SamPointDialog

            dialog = SamPointDialog(frame, self)
            if dialog.exec() != QDialog.Accepted or dialog.point is None:
                panel.show_import_status(
                    "NO OBJECT WAS CLICKED — NOTHING WAS IMPORTED"
                )
                return None
            point = dialog.point
        try:
            if sam_tracker_fn is not None:
                track = sam_tracker_fn(path, point, progress)
            else:
                from ..config import LEAN_PROFILE

                track = track_with_click(
                    path,
                    point,
                    stride=max(1, LEAN_PROFILE.keyframe_stride),
                    folder=folder,
                    progress=progress,
                )
        except SamError as exc:
            # A plain refusal (no weights, or the run would pass
            # its time budget) carries its own reason -- it is
            # the status, not a generic failure. The import still
            # continues without a track, exactly as a failed
            # colour track does.
            return None, None, f"TRACKING: {str(exc).upper()}"
        except Exception:  # the model reports, it never blocks
            return None, None, "TRACKING: THE CLICK MODEL COULD NOT RUN ON THIS VIDEO"
        coverage = track.coverage
        if coverage > 0:
            note = (
                "TRACKING (CLICK MODEL): THE OBJECT WAS FOUND IN "
                f"{coverage:.0%} OF THE FRAMES CHECKED"
            )
        else:
            note = (
                "TRACKING (CLICK MODEL): THE OBJECT WAS NOT FOUND "
                "IN THE VIDEO"
            )
        return track, coverage, note

    def _try_performer_track(self, path, performer_tracker_fn=None,
                             sam_in_use: bool = False):
        """Follow the performer with the segmentation tracker, as
        a second, distinct track. Returns the serialised performer
        track, or None when the model is not available for this
        import or could not separate the performer -- the record
        then simply has no performer track and the status says so.

        The segmentation model is only run when it is already in
        use for this import (the teacher chose the click tracker,
        so the model is loaded and its cost already accepted) or
        an explicit performer seam was supplied: measured on this
        machine, a full segmentation pass over one short clip does
        not finish within several minutes on CPU, so running it
        silently behind every colour import would hang the import
        the teacher actually asked for. (Verify-and-complete
        re-check, 2026-12-03: ungating this was tried and reverted
        -- the bundled weights ARE present here, and the prescribed
        UI subset went from ~21 s/file to a 900 s timeout.)"""
        from ..config import LEAN_PROFILE

        stride = max(1, LEAN_PROFILE.keyframe_stride)
        # Whether the person tracker was actually run for this
        # import -- the status line's wording depends on it (an
        # attempted-and-failed separation may say so; an import
        # where the tracker never ran must not claim it did).
        self._performer_attempted = False
        try:
            if performer_tracker_fn is not None:
                self._performer_attempted = True
                result = performer_tracker_fn(path, stride=stride)
            elif sam_in_use:
                from ..sam_tracker import track_performer, weights_present

                folder = self._sam_model_dir()
                if not weights_present(folder):
                    return None
                self._performer_attempted = True
                result = track_performer(path, stride=stride, folder=folder)
            else:
                return None
        except Exception:  # performer tracking reports, it never blocks
            return None
        if result is None:
            return None
        if isinstance(result, dict):
            return result
        from ..perception import serialise_performer_track

        try:
            return serialise_performer_track(result)
        except Exception:
            return None

    def _present_imported_machine(self, track):
        """Upload-to-robot: after a video import with an action
        track, present the created machine first -- Simulate, with
        the trajectory replay loaded. When the replay refuses, the
        teacher stays on Author and the plain reason is shown
        there (the Simulate status alone would be invisible while
        Author is on screen); nothing is faked."""
        if track is None:
            return None
        result = self.run_trajectory_replay()
        if result is None:
            reason = self.simulate_panel.status_label.text()
            for prefix in ("STATUS: ", "TRAJECTORY REPLAY — "):
                if reason.startswith(prefix):
                    reason = reason[len(prefix):]
            if reason:
                current = self.author_panel.import_status_label.text()
                self.author_panel.show_import_status(
                    f"{current} · {reason}" if current else reason
                )
                self.statusBar().showMessage(reason)
            return None
        message = (
            "YOUR MACHINE FROM THIS VIDEO — "
            "WATCH IT PERFORM IN SIMULATE"
        )
        self.simulate_panel.status_label.setText(f"STATUS: {message}")
        self.statusBar().showMessage(message)
        self.nav.setCurrentRow(SECTIONS.index("Simulate"))
        return result

    def import_photo(self, path=None, segmenter=None):
        """Import one still photo: locate what is in it, build the
        draft from the photo scaffold, and save a photo record.
        A photo has no movement, so no replay is offered."""
        from ..photo_analysis import PhotoError, analyse_photo
        from ..structuring import AuthoringDraft

        panel = self.author_panel
        if self.current_template is None:
            panel.show_import_status(
                "OPEN A PROJECT BEFORE IMPORTING A PHOTO"
            )
            return None
        if path is None:
            chosen, _selected = QFileDialog.getOpenFileName(
                self,
                "Import photo",
                "",
                "Images (*.png *.jpg *.jpeg *.bmp *.webp);;All files (*)",
            )
            if not chosen:
                panel.show_import_status("IMPORT CANCELLED")
                return None
            path = chosen
        path = Path(path)
        try:
            analysis = analyse_photo(
                path, segmenter=segmenter, template=self.current_template
            )
        except PhotoError as exc:
            panel.show_import_status(
                f"{str(exc).upper()} — NOTHING WAS IMPORTED"
            )
            return None
        except Exception:
            panel.show_import_status(
                "THAT PHOTO COULD NOT BE READ — NOTHING WAS IMPORTED"
            )
            return None
        data = analysis.to_dict(template=self.current_template)
        scaffold = data.get("scaffold") or {}
        try:
            draft = AuthoringDraft.from_dict(scaffold)
        except Exception:
            panel.show_import_status(
                "THAT PHOTO COULD NOT BE USED — NOTHING WAS IMPORTED"
            )
            return None
        self.author_panel.load_draft(draft)
        if self.current_project is not None:
            record = dict(data)
            record["source_name"] = path.name
            record["tracker"] = "photo"
            self.current_project.put_record(
                "demonstration", "current", record
            )
            self.current_project.put_record(
                "draft", "current", draft.to_dict()
            )
            self.current_project.save()
            self.refresh_demonstration_set()
        self._refresh_replay_button()
        self._refresh_assisted_offer()
        panel.show_import_status(
            f"PHOTO IMPORTED — {len(data.get('regions') or [])} "
            "REGIONS FOUND · FROM ONE PHOTO — POSITION ONLY, "
            "NO MOVEMENT."
        )
        return draft

    def import_demonstration(
        self, path=None, transcriber=None, tracker=None, sam_point=None,
        sam_tracker_fn=None, performer_tracker_fn=None,
    ):
        """Import a demonstration recording for the current project:
        read the video, track the object (the template's colour
        band, or the object the teacher clicks when the click
        tracker is chosen), read the spoken narration, and draft
        the steps from what was actually said. Every failure is a
        plain status and leaves the current draft untouched --
        never a crash, never a silent empty draft.

        In a from-video project, adding the video is the
        teacher's explicit consent to online analysis if the app
        cannot tell the practical on this computer (labelled on
        the button and in the status): empty or unreadable
        speech does not abort the flow -- the transcript is
        evidence only -- and after the video is saved the
        needful flow identifies a known practical at HIGH
        confidence or builds a generated one. In a library
        project the import stays local and sends nothing; a
        cannot-tell identification offers the explicit BUILD FROM
        THIS VIDEO tap instead."""
        import tempfile

        from ..config import LEAN_PROFILE
        from ..narration import (
            TranscriptionError,
            WhisperTranscriber,
            extract_audio,
        )
        from ..perception import (
            ColourPrompt,
            EngineUnavailable,
            IngestError,
            probe_video,
            track_object,
        )
        from ..structuring import build_draft

        panel = self.author_panel
        if self.current_template is None:
            panel.show_import_status(
                "OPEN A PROJECT BEFORE IMPORTING A DEMONSTRATION"
            )
            return None
        from_video = self._is_from_video_project()
        if path is None:
            chosen, _selected = QFileDialog.getOpenFileName(
                self,
                "Add project video — online analysis"
                if from_video
                else "Import demonstration video",
                "",
                "Videos (*.mp4 *.mov *.mkv *.webm *.avi);;All files (*)",
            )
            if not chosen:
                panel.show_import_status("IMPORT CANCELLED")
                return None
            path = chosen
        path = Path(path)
        try:
            info = probe_video(path)
        except EngineUnavailable:
            panel.show_import_status(
                "THE VIDEO TOOLS ARE NOT AVAILABLE ON THIS COMPUTER"
            )
            return None
        except IngestError as exc:
            if "not found" in str(exc):
                panel.show_import_status(
                    "THAT FILE WAS NOT FOUND — NOTHING WAS IMPORTED"
                )
            else:
                panel.show_import_status(
                    "THAT FILE IS NOT A READABLE VIDEO — "
                    "NOTHING WAS IMPORTED"
                )
            return None
        self._last_import_path = path

        # Tracking: the teacher's chosen tracker. The click tracker
        # segments the object the teacher clicks; the colour
        # tracker follows the template's colour band (data) -- a
        # template without one is read and transcribed only.
        coverage = None
        track = None
        tracker_kind = tracker or panel.tracker_choice()
        if tracker_kind == "sam":
            outcome = self._track_with_click_tracker(
                path, sam_point, sam_tracker_fn, panel
            )
            if outcome is None:
                return None  # a plain status already explains why
            track, coverage, tracking_note = outcome
            prompt_data = None
        else:
            tracking_note = "TRACKING: NO COLOUR IS SET FOR THIS PRACTICAL"
            prompt_data = (self.current_template_data or {}).get("tracking")
        if prompt_data:
            try:
                prompt = ColourPrompt(
                    name=str(prompt_data.get("name", "object")),
                    bgr_low=tuple(prompt_data["bgr_low"]),
                    bgr_high=tuple(prompt_data["bgr_high"]),
                    min_pixels=int(prompt_data.get("min_pixels", 20)),
                )
                track = track_object(
                    path,
                    prompt,
                    stride=max(1, LEAN_PROFILE.keyframe_stride),
                )
                # The headline number is the MEASURED coverage --
                # bridged frames are reported as bridged in the
                # note, never folded silently into "found".
                coverage = track.measured_coverage
                from ..perception import coverage_summary

                tracking_note = "TRACKING: " + coverage_summary(track).upper()
            except Exception:  # tracking reports, it never blocks
                track = None
                tracking_note = "TRACKING: COULD NOT RUN ON THIS VIDEO"

        # Dual tracking: the performer is followed as a SECOND
        # track, with its own coverage, whenever the segmentation
        # model is available. Its figure is reported distinctly,
        # never blended into the action track's figure.
        performer_track = self._try_performer_track(
            path,
            performer_tracker_fn,
            sam_in_use=(
                tracker_kind == "sam" and sam_tracker_fn is None
            ),
        )
        # Identity (Stage D): coverage says how much of the
        # recording has a position; identity says whether the
        # position is the object. Both assessments are computed
        # here, while the tracks are in hand, so the status lines
        # below and the demonstration record later all show BOTH
        # numbers. A track that fails identity carries no period
        # at all -- a period from a false track is junk, however
        # steady it looks. The expectation follows the template:
        # a static-fit practical holds its object still for
        # readings, so no motion pattern is expected there; every
        # other template expects the demonstrated oscillation.
        # The expected object size comes from the template's
        # tracking data when it states one -- the three library
        # templates now do (pendulum ~600 px, Hooke ~750 px,
        # moments ~530 px, each measured from its proof footage).
        # It is read from the template, not from the colour
        # prompt, so the SAM path checks size too: a clicked
        # mask that takes in the hand assembly is caught the same
        # way a colour blob is. Without a stated size the check
        # is recorded as not checked, never as a pass.
        track_identity = None
        performer_identity = None
        if track is not None:
            try:
                from ..perception import (
                    assess_track_identity,
                    detect_picture_band,
                )

                try:
                    band = detect_picture_band(path)
                except Exception:
                    band = None
                template_data = self.current_template_data or {}
                observation = template_data.get("observation_spec") or {}
                expected_motion = (
                    None
                    if observation.get("verification_mode") == "static_fit"
                    else "oscillation"
                )
                expected_area = None
                template_tracking = template_data.get("tracking") or {}
                if isinstance(template_tracking, dict):
                    expected_area = template_tracking.get(
                        "expected_area_px"
                    )
                track_identity = assess_track_identity(
                    track,
                    frame_width=info.width,
                    frame_height=info.height,
                    expected_area_px=expected_area,
                    expected_motion=expected_motion,
                    picture_band=band,
                ).to_dict()
            except Exception:
                track_identity = None
            if track_identity is not None and not track_identity["passed"]:
                tracking_note += (
                    " — THE TRACK FAILED ITS IDENTITY CHECK: "
                    + track_identity["reason"].upper()
                )
        if performer_track is not None:
            try:
                from ..perception import assess_performer_identity

                performer_identity = assess_performer_identity(
                    performer_track
                ).to_dict()
            except Exception:
                performer_identity = None
        performer_note = ""
        if track is not None:
            performer_note = " · " + self._performer_line(
                {
                    "performer_track": performer_track,
                    "performer_identity": performer_identity,
                    "kind": "video",
                    "performer_attempted": bool(
                        getattr(self, "_performer_attempted", False)
                    ),
                }
            )

        engine = transcriber or self.transcriber or WhisperTranscriber(
            model=LEAN_PROFILE.speech_model
        )
        transcript_note = ""
        try:
            with tempfile.TemporaryDirectory() as tmp:
                audio_path = extract_audio(path, Path(tmp) / "audio.wav")
                transcript = engine.transcribe(audio_path)
        except (TranscriptionError, EngineUnavailable):
            if not from_video:
                panel.show_import_status(
                    "NO SPEECH COULD BE READ FROM THIS VIDEO — "
                    f"THE DRAFT WAS NOT CHANGED · {tracking_note}"
                )
                return None
            # From-video: no readable speech must not abort the
            # flow -- the transcript is evidence only, and the
            # video itself is what gets identified or built from.
            from ..narration import Transcript

            transcript = Transcript(engine="none")
            transcript_note = (
                " · NO SPEECH COULD BE READ FROM THIS VIDEO — "
                "THE TRANSCRIPT IS EVIDENCE ONLY; CONTINUING "
                "WITH THE VIDEO ITSELF"
            )
        if not transcript.segments or not transcript.full_text.strip():
            if not from_video:
                panel.show_import_status(
                    "THE VIDEO'S SPEECH CAME OUT EMPTY — "
                    f"THE DRAFT WAS NOT CHANGED · {tracking_note}"
                )
                return None
            if not transcript_note:
                transcript_note = (
                    " · THE VIDEO'S SPEECH CAME OUT EMPTY — "
                    "THE TRANSCRIPT IS EVIDENCE ONLY; CONTINUING "
                    "WITH THE VIDEO ITSELF"
                )
        from ..perception import coverage_report

        draft = build_draft(
            self.current_template,
            transcript,
            advisor=None if from_video else self._draft_advisor(),
            track_coverage=coverage,
            track_report=(
                coverage_report(track) if track is not None else None
            ),
        )
        self.author_panel.load_draft(draft)
        # The demonstration itself is SAVED with the project (the
        # platform spec's first item): the recording is copied into
        # the project's sealed media store and a Demonstration
        # record keeps the probe facts, the tracked motion, any
        # periodic measurement the track supports, and the words.
        # The period is gated on the identity verdict computed
        # above: a track that failed identity carries no period.
        periodic = None
        if (
            track is not None
            and (track_identity is None or track_identity["passed"])
        ):
            try:
                from ..perception import analyse_periodic

                found = analyse_periodic(track)
                periodic = {
                    "mean_period_s": round(found.mean_period_s, 3),
                    "period_first_half_s": round(
                        found.period_first_half_s, 3
                    ),
                    "period_second_half_s": round(
                        found.period_second_half_s, 3
                    ),
                    "crossings": found.n_crossings,
                }
            except ValueError:
                periodic = None
        # Practical identification (local only -- this sends
        # nothing): the video's own words and motion propose a
        # template, or say plainly they cannot tell. The proposal
        # is recorded in the draft's warnings and in the
        # demonstration record; the template the draft was built
        # from is unchanged by it -- the teacher still confirms.
        # The motion is the track's own first: a recovered
        # period is "periodic"; a track that passed identity
        # with no period is "static" (positive static evidence);
        # a track with no period and no such evidence is no
        # evidence either way, so the frame-difference signature
        # is measured instead -- it is stored with the record,
        # so the needful path reuses it rather than measuring
        # twice.
        from ..identification import (
            identification_warnings,
            motion_from_track,
            propose_template,
        )

        identification_motion = motion_from_track(
            track,
            periodic,
            static_evidence=bool(
                track is not None
                and isinstance(track_identity, dict)
                and track_identity.get("passed")
            ),
        )
        frame_signature = None
        if identification_motion == "none":
            try:
                from ..perception import frame_motion_signature

                frame_signature = frame_motion_signature(path)
                if frame_signature.get("motion") in (
                    "periodic",
                    "static",
                ):
                    identification_motion = frame_signature["motion"]
            except Exception:
                frame_signature = None

        identification = propose_template(
            transcript=transcript,
            motion=identification_motion,
            period_s=(
                periodic["mean_period_s"] if periodic is not None else None
            ),
        )
        draft.warnings.extend(identification_warnings(identification))
        saved_note = ""
        episode_number = None
        demo_record = None
        if self.current_project is not None:
            self.current_project.put_record(
                "draft", "current", draft.to_dict()
            )
            # Episode discipline (Stage 5): this import is the
            # project's next numbered episode, carrying the quality
            # flags the import already measured. A set record that
            # cannot be read does not block the import, but the
            # recording is then saved without an episode number
            # and the status says so.
            from ..episodes import (
                EpisodeError,
                demonstration_set,
                new_episode,
                save_demonstration_set,
            )

            episode_set = None
            episode = None
            safe_coverage = coverage
            if not isinstance(safe_coverage, (int, float)) or isinstance(
                safe_coverage, bool
            ):
                safe_coverage = None
            elif (
                safe_coverage != safe_coverage  # NaN
                or safe_coverage in (float("inf"), float("-inf"))
                or not 0.0 <= safe_coverage <= 1.0
            ):
                safe_coverage = None
            try:
                episode_set = demonstration_set(self.current_project)
                episode = new_episode(
                    episode_set,
                    source_name=path.name,
                    tracker=tracker_kind,
                    coverage=safe_coverage,
                    period_s=(
                        periodic["mean_period_s"]
                        if periodic is not None
                        else None
                    ),
                )
                episode_number = episode.number
            except EpisodeError:
                episode_set = None
                episode = None
            stored_media = None
            digest = None
            try:
                if episode is not None:
                    # Each episode's recording is its own sealed
                    # media file: a later import never overwrites
                    # an earlier episode's video.
                    rel = (
                        f"demonstration-episode-{episode.number}"
                        f"{path.suffix.lower()}"
                    )
                else:
                    rel = f"demonstration{path.suffix.lower()}"
                digest = self.current_project.add_media_file(rel, path)
                stored_media = f"media/{rel}"
            except OSError:
                saved_note = (
                    " · THE RECORDING COULD NOT BE SAVED INTO "
                    "THE PROJECT"
                )
            if stored_media is not None:
                saved_note = " · THE RECORDING IS SAVED IN THE PROJECT"
            if episode is not None:
                episode.video_sha256 = digest or ""
            from ..perception import serialise_track

            demo_record = {
                "kind": "video",
                "source_name": path.name,
                "tracker": tracker_kind,
                "stored_media": stored_media,
                "sha256": digest,
                "duration_s": info.duration_s,
                "width": info.width,
                "height": info.height,
                "fps": info.fps,
                "has_audio": info.has_audio,
                "track": (
                    serialise_track(track, identity=track_identity)
                    if track is not None
                    else None
                ),
                "track_identity": track_identity,
                "performer_track": performer_track,
                "performer_identity": performer_identity,
                "performer_attempted": bool(
                    getattr(self, "_performer_attempted", False)
                ),
                "periodic": periodic,
                "frame_motion_signature": frame_signature,
                "identification": identification.to_dict(),
                "transcript": {
                    "engine": transcript.engine,
                    "model": transcript.model,
                    "language": transcript.language,
                    "segments": [
                        {
                            "start_s": s.start_s,
                            "end_s": s.end_s,
                            "text": s.text,
                        }
                        for s in transcript.segments
                    ],
                },
            }
            self.current_project.put_record(
                "demonstration", "current", demo_record
            )
            if episode is not None:
                self.current_project.put_record(
                    "demonstration", episode.demonstration_id, demo_record
                )
                episode_set.add(episode)
                save_demonstration_set(
                    self.current_project, episode_set
                )
            else:
                saved_note += (
                    " · THE EPISODE LIST COULD NOT BE READ, SO "
                    "THIS RECORDING HAS NO EPISODE NUMBER"
                )
            self.current_project.save()
            self.refresh_demonstration_set()
        self.last_import_report = {
            "path": str(path),
            "tracker": tracker_kind,
            "duration_s": info.duration_s,
            "has_audio": info.has_audio,
            "coverage": coverage,
            "episode": episode_number,
            "track_spans": (
                [
                    {
                        "kind": s.kind,
                        "start_s": round(float(s.start_s), 3),
                        "end_s": round(float(s.end_s), 3),
                        "reason": s.reason,
                    }
                    for s in track.spans
                ]
                if track is not None
                else []
            ),
            "transcript_engine": transcript.engine,
            "steps": len(draft.steps),
            "periodic": periodic,
            "identification": identification.to_dict(),
            "performer_coverage": (
                performer_track.get("coverage")
                if isinstance(performer_track, dict)
                else None
            ),
        }
        identification_note = (
            "LOCAL IDENTIFICATION: "
            + (
                f"{identification.title.upper()} AT HIGH "
                "CONFIDENCE"
                if identification.status == "proposed"
                else "CANNOT TELL ON THIS COMPUTER"
            )
            if from_video
            else identification.plain()
        )
        import_status = (
            f"DEMONSTRATION IMPORTED — {len(draft.steps)} STEPS "
            f"DRAFTED FROM THE RECORDING · {tracking_note}"
            f"{performer_note}{transcript_note} · "
            f"{identification_note}{saved_note}"
            + (
                f" · EPISODE {episode_number}"
                if episode_number is not None
                else ""
            )
        )
        if from_video and demo_record is not None:
            # The needful flow: local HIGH identification is
            # applied with nothing sent; cannot-tell goes to the
            # online analysis the teacher consented to by adding
            # the video, and the outcome -- identified, generated
            # (labelled), or a plain cannot-tell with the
            # placeholder and video preserved -- is the status.
            needful_draft, needful_status, _result = (
                self._run_video_needful(
                    self._stored_demonstration_media_path(demo_record)
                    or path,
                    self.current_project.get_record(
                        "demonstration", "current"
                    )
                    or demo_record,
                    transcript,
                    local_proposal=identification,
                )
            )
            if needful_draft is not None:
                draft = needful_draft
                self.last_import_report["steps"] = len(draft.steps)
                self.last_import_report["template_name"] = (
                    self.current_template_name
                )
            panel.show_import_status(
                f"{import_status} · {needful_status}"
            )
            self.statusBar().showMessage(needful_status)
        elif identification.status != "proposed":
            # Library project: the import sent nothing. Offer the
            # explicit tap that does.
            panel.show_import_status(
                f"{import_status} · NOTHING WAS SENT — TAP "
                "'BUILD FROM THIS VIDEO' TO SEND "
                "SAMPLED FRAMES FOR ONLINE ANALYSIS AND BUILD "
                "THE PRACTICAL"
            )
        else:
            panel.show_import_status(import_status)
        self._refresh_replay_button()
        self._refresh_assisted_offer()
        self._run_checker(
            "draft",
            {
                "steps": len(draft.steps),
                "source": "demonstration",
                "tracker": tracker_kind,
                "coverage": coverage,
                "transcript_engine": transcript.engine,
            },
        )
        # Upload-to-robot: the created machine comes first. A
        # from-video import with no track stays on Author, where
        # the identified / generated / cannot-tell status is.
        self._present_imported_machine(track)
        return draft

    def import_transcript_file(self, path=None):
        """Draft the steps from a teacher-supplied transcript file
        (SRT) instead of a recording -- the fallback narration.py
        promises for when a video's speech cannot be read on this
        computer. Same draft path as a video import; no tracking
        (there is no video), and an unreadable file changes
        nothing."""
        from ..narration import TranscriptionError, parse_srt
        from ..structuring import build_draft

        panel = self.author_panel
        if self.current_template is None:
            panel.show_import_status(
                "OPEN A PROJECT FIRST, THEN USE A TRANSCRIPT FILE"
            )
            return None
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Choose the transcript file",
                "",
                "SubRip subtitles (*.srt);;All files (*)",
            )
            if not path:
                return None
        path = Path(path)
        try:
            transcript = parse_srt(
                path.read_text(encoding="utf-8", errors="replace")
            )
        except (OSError, TranscriptionError):
            panel.show_import_status(
                "THAT FILE IS NOT A READABLE TRANSCRIPT — "
                "THE DRAFT WAS NOT CHANGED"
            )
            return None
        draft = build_draft(
            self.current_template,
            transcript,
            advisor=self._draft_advisor(),
        )
        self.author_panel.load_draft(draft)
        if self.current_project is not None:
            self.current_project.put_record(
                "draft", "current", draft.to_dict()
            )
            self.current_project.save()
        panel.show_import_status(
            f"TRANSCRIPT IMPORTED — {len(draft.steps)} STEPS "
            "DRAFTED FROM THE FILE"
        )
        return draft

    # ---------------------------------------------------------------- auth

    def _auth_session_path(self) -> Path:
        """Where the saved sign-in lives: beside the projects
        folder, inside the app's own data folder."""
        return self.projects_dir.parent / "auth-session.json"

    def _get_firebase_config(self):
        """The local Firebase settings, loaded once per window
        (None when this computer has none)."""
        if not self._firebase_config_loaded:
            from ..firebase_sync import load_firebase_config

            self._firebase_config = load_firebase_config()
            self._firebase_config_loaded = True
        return self._firebase_config

    def _get_auth_client(self):
        """The auth client for this window, built lazily from the
        local settings and restored from the saved session. None
        when there are no settings to sign in against."""
        if self._auth_client is not None:
            return self._auth_client
        config = self._get_firebase_config()
        if config is None:
            return None
        factory = self.auth_client_factory
        try:
            if factory is not None:
                client = factory(config, self._auth_session_path())
            else:
                from ..firebase_auth import FirebaseAuthClient

                client = FirebaseAuthClient(
                    config, session_path=self._auth_session_path()
                )
        except Exception:  # unusable settings -- plain words upstream
            return None
        try:
            client.restore()
        except Exception:  # a broken saved session means signed out
            pass
        self._auth_client = client
        return client

    def _init_auth(self) -> None:
        """Show the account plate as it truly is at startup."""
        try:
            client = self._get_auth_client()
        except Exception:
            client = None
        self._show_auth_status(client)

    def _show_auth_status(self, client=None) -> None:
        client = client if client is not None else self._auth_client
        session = client.session if client is not None else None
        if session is None:
            self.projects_panel.show_auth_status("ACCOUNT: NOT SIGNED IN")
        else:
            self.projects_panel.show_auth_status(
                f"ACCOUNT: SIGNED IN AS {session.email}"
            )

    @property
    def signed_in_email(self) -> str | None:
        client = self._get_auth_client()
        session = client.session if client is not None else None
        return session.email if session is not None else None

    def _auth_call(self, action: str, email: str, password: str):
        """Shared body of sign-in and account creation: plain
        statuses only, and the password box is cleared as soon as
        the attempt is made."""
        from ..firebase_auth import AuthError

        panel = self.projects_panel
        panel.password_edit.clear()
        client = self._get_auth_client()
        if client is None:
            panel.show_auth_status(
                "ACCOUNT: NOT SET UP — NO SYNC SETTINGS FOUND ON "
                "THIS COMPUTER"
            )
            return None
        try:
            if action == "create":
                session = client.sign_up(email, password)
            else:
                session = client.sign_in(email, password)
        except AuthError as exc:
            panel.show_auth_status(f"ACCOUNT: {str(exc).upper()}")
            return None
        self._show_auth_status(client)
        return session

    def auth_sign_in(self, email: str, password: str):
        """Sign in with an existing account (Projects panel)."""
        return self._auth_call("sign_in", email, password)

    def auth_create_account(self, email: str, password: str):
        """Create the account and sign in with it (Projects panel)."""
        return self._auth_call("create", email, password)

    def auth_sign_out(self):
        """Sign out on this computer. Live sync cannot outlive the
        sign-in it rides on, so it turns off with it."""
        panel = self.projects_panel
        client = self._get_auth_client()
        if client is not None:
            client.sign_out()
        if self._sync_on:
            self._sync_on = False
            self._metadata_sync = MetadataSync()
            panel.show_sync(False, "SYNC: OFF — SIGNED OUT")
        panel.password_edit.clear()
        self._show_auth_status(client)
        return None

    # ---------------------------------------------------------------- sync

    @property
    def sync_on(self) -> bool:
        return self._sync_on

    def toggle_sync(self):
        """Turn metadata sync on or off. Turning it on loads the
        local sync settings; with none present the answer is a
        plain NOT SET UP and sync stays off. The real backend also
        needs a signed-in account (the synced documents live in
        that account's own space); signed out, the answer is a
        plain NOT SIGNED IN and sync stays off. Turning it on
        receives, then sends, the current project's details
        (metadata only -- plus a generated practical's definition,
        which has no library home; never files or video)."""
        from ..firebase_sync import FirestoreRestBackend
        from ..sync import SyncConfig

        panel = self.projects_panel
        if self._sync_on:
            self._sync_on = False
            self._metadata_sync = MetadataSync()
            panel.show_sync(False, "SYNC: OFF")
            return False
        config = self._get_firebase_config()
        if config is None:
            panel.show_sync(
                False,
                "SYNC: NOT SET UP — NO SYNC SETTINGS FOUND ON "
                "THIS COMPUTER",
            )
            return False
        if self.sync_backend_factory is not None:
            # The documented test seam: a backend was supplied, so
            # it decides access; the sign-in requirement belongs to
            # the real backend path below.
            factory = self.sync_backend_factory
        else:
            client = self._get_auth_client()
            if client is None or client.session is None:
                panel.show_sync(
                    False,
                    "SYNC: NOT SIGNED IN — SIGN IN WITH YOUR "
                    "ACCOUNT BELOW FIRST",
                )
                return False
            factory = lambda cfg: FirestoreRestBackend(  # noqa: E731
                cfg, auth_provider=client.active_session
            )
        try:
            backend = factory(config)
        except Exception:  # settings unusable -- plain words, no crash
            panel.show_sync(
                False, "SYNC: COULD NOT START — THE SETTINGS COULD NOT BE USED"
            )
            return False
        self._metadata_sync = MetadataSync(
            SyncConfig(
                enabled=True,
                project_id=config.project_id,
                backend=backend,
            )
        )
        self._sync_on = True
        panel.show_sync(True, "SYNC: ON")
        # Receive before sending: a generated practical received
        # into an awaiting-video project must not be overwritten
        # by pushing the placeholder over it.
        received = (
            self.pull_sync_metadata()
            if self.current_project is not None
            else None
        )
        pushed = self.push_sync_metadata()
        if (
            pushed is not None
            and pushed.status == "synced"
            and self.current_project is not None
        ):
            if received is not None and received.status == "synced":
                import time as _time

                note = getattr(self, "_last_sync_pull_note", "")
                panel.show_sync(
                    True,
                    "SYNC: ON — PROJECT DETAILS SENT — SYNCED "
                    + _time.strftime("%H:%M")
                    + (f" — {note}" if note else ""),
                )
            elif received is not None and received.status == "failed":
                panel.show_sync(
                    True,
                    "SYNC: ON — PROJECT DETAILS SENT — "
                    "LAST RECEIVE FAILED",
                )
        return True

    def _project_sync_payload(self) -> dict:
        """The synced project details. Library and awaiting-video
        projects sync metadata only -- the library template is
        named, never copied, and no file travels. A generated
        practical has no library home, so its full definition,
        provenance and payload version travel with the metadata:
        sync must never silently lose the practical the video
        built. The video itself still never travels."""
        data = self.current_template_data or {}
        generated = data.get("generated_practical")
        if isinstance(generated, dict):
            return {
                "title": self.current_project.title,
                "template_id": data.get("template_id", ""),
                "template_name": self.current_template_name,
                "template_kind": "generated",
                "generated_definition_version": 1,
                "generated_provenance": generated,
                "template_data": data,
                "sync_note": (
                    "GENERATED PRACTICAL DEFINITION INCLUDED — "
                    "THE VIDEO AND FILES STAY ON THIS COMPUTER"
                ),
            }
        return {
            "title": self.current_project.title,
            "template_id": data.get("template_id", ""),
            "template_name": self.current_template_name,
            "template_kind": (
                "awaiting_video"
                if _is_awaiting_video_data(data)
                else "library"
            ),
            "sync_note": (
                "METADATA ONLY — NO PRACTICAL DEFINITION, VIDEO "
                "OR FILE IS SENT"
            ),
        }

    def push_sync_metadata(self):
        """Send the current project's details through the sync
        layer and show the outcome in plain words."""
        panel = self.projects_panel
        if not self._sync_on:
            return None
        if self.current_project is None:
            panel.show_sync(
                True, "SYNC: ON — OPEN A PROJECT TO SEND ITS DETAILS"
            )
            return None
        result = self._metadata_sync.push_metadata(
            "projects",
            self.current_project.project_id,
            self._project_sync_payload(),
        )
        if result.status == "synced":
            generated = isinstance(
                (self.current_template_data or {}).get(
                    "generated_practical"
                ),
                dict,
            )
            panel.show_sync(
                True,
                "SYNC: ON — PROJECT DETAILS SENT"
                + (
                    " WITH THE GENERATED PRACTICAL DEFINITION"
                    if generated
                    else " (METADATA ONLY)"
                ),
            )
        elif result.status == "failed":
            detail = result.detail.removeprefix("backend error: ")
            panel.show_sync(
                True, f"SYNC: ON — LAST SEND FAILED — {detail.upper()}"
            )
        elif result.status == "skipped":
            panel.show_sync(
                True, "SYNC: ON — NOTHING SENT (SYNC IS OFF IN THE ENGINE)"
            )
        return result

    def pull_sync_metadata(self):
        """Receive the current project's synced details. Local
        records stay authoritative, with one honest exception: a
        received generated-practical definition is applied when
        this project is still awaiting its video (or already
        carries that same generated practical), so the practical
        built from a video is never silently lost between
        computers. A received definition never overwrites a
        different local practical."""
        self._last_sync_pull_note = ""
        if not self._sync_on or self.current_project is None:
            return None
        result, payload = self._metadata_sync.pull_metadata(
            "projects", self.current_project.project_id
        )
        if result.status != "synced" or not isinstance(payload, dict):
            return result
        data = payload.get("template_data")
        generated = (
            data.get("generated_practical")
            if isinstance(data, dict)
            else None
        )
        if payload.get("template_kind") != "generated" or not isinstance(
            generated, dict
        ):
            return result
        local_data = self.current_template_data or {}
        same_generated = (
            local_data.get("template_id")
            == data.get("template_id")
            and isinstance(
                local_data.get("generated_practical"), dict
            )
        )
        if not (
            _is_awaiting_video_data(local_data) or same_generated
        ):
            self._last_sync_pull_note = (
                "A GENERATED PRACTICAL WAS RECEIVED BUT NOT "
                "APPLIED — THIS PROJECT ALREADY HAS A DIFFERENT "
                "PRACTICAL"
            )
            return result
        from ..narration import Transcript
        from ..templates import template_from_data

        try:
            template = template_from_data(data)
        except (ValueError, KeyError, TypeError):
            self._last_sync_pull_note = (
                "THE RECEIVED GENERATED PRACTICAL COULD NOT BE "
                "READ — NOTHING WAS CHANGED"
            )
            return result
        name = str(
            payload.get("template_name")
            or f"generated:{self.current_project.project_id}"
        )
        self._replace_template_record(
            name,
            data,
            {
                "generated": True,
                "generated_practical": generated,
                "received_via_sync": True,
                "generated_definition_version": payload.get(
                    "generated_definition_version", 1
                ),
            },
        )
        demo = self.current_project.get_record(
            "demonstration", "current"
        )
        transcript = self._transcript_from_demo(demo)
        existing_draft = self.current_project.get_record(
            "draft", "current"
        )
        if same_generated and existing_draft is not None:
            # Same generated practical re-received: keep the
            # teacher's draft and approvals exactly as they are.
            from ..structuring import AuthoringDraft

            draft = AuthoringDraft.from_dict(existing_draft)
            self.current_project.save()
            self._set_current(
                self.current_project, template, data, name
            )
            self.author_panel.load_draft(draft)
        else:
            draft = self._rebuild_draft_and_show(
                template, data, name, transcript
            )
        label = str(generated.get("label", "")).strip()
        self._last_sync_pull_note = (
            "GENERATED PRACTICAL RECEIVED AND APPLIED"
            + (f" — {label}" if label else "")
        )
        self.author_panel.show_import_status(
            self._last_sync_pull_note
            + f" — {len(draft.steps)} STEPS DRAFTED"
        )
        return result


def run() -> int:
    """Launch the desktop shell (entry point for the packaged app)."""
    app = QApplication([])
    app.setWindowIcon(app_icon())
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(run())
