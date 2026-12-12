"""Workspace panels for the shell: Projects, Design, Simulate.

These panels are the click-path Prince found missing in the first
install test: create a project from a bundled template, open an
existing one, see the machine design and its bill of materials, and
run the verification. The panels hold no engine logic -- every
action delegates to the host window (``MainWindow``), which owns the
project store, the current template and the pipeline. Widgets are
named so tests can drive the real click-path offscreen.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .drawings import PanelLayoutView, WiringView
from .icons import make_icon
from .main_window import (
    ACCENT,
    FROM_VIDEO_PICKER_LABEL,
    FROM_VIDEO_TEMPLATE_NAME,
    MUTED,
    PANEL_BG,
    PANEL_BORDER,
    TEXT,
    mono_font,
)
from .motion import motion_enabled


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


def _project_row_text(summary) -> str:
    """One saved-project row: title, folder id, creation date and
    the demonstration marker -- so two copies of the same title
    are told apart, and the copy carrying the teacher's recording
    is visible without opening either. Dates render in the
    machine's local time; a project with no readable date says so
    rather than showing a blank."""
    if summary.created_at is not None:
        created = summary.created_at.astimezone().strftime("%d %b %Y %H:%M")
    else:
        created = "DATE UNKNOWN"
    if summary.has_demonstration:
        episodes = summary.episode_count
        demo = (
            "DEMONSTRATION: YES — "
            f"{episodes} EPISODE{'S' if episodes != 1 else ''}"
        )
    else:
        demo = "DEMONSTRATION: NONE"
    return (
        f"{summary.title}   ·   {summary.project_id}   ·   "
        f"CREATED {created}   ·   {demo}"
    )


class ProjectsPanel(QWidget):
    """Project store front-end: registry-driven creation, open,
    copy and delete."""

    def __init__(self, host, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.host = host
        layout = QVBoxLayout(self)
        layout.addWidget(_plate("PROJECTS"))

        # First-run guide (Stage 5, plan 10.2 as amended): the
        # guided empty state for a launch with no project open. It
        # shows the whole loop in plain words and starts cleanly
        # from any library template -- no practical is named, none
        # is favoured, and no example project is pre-loaded. The
        # host hides it the moment a project opens.
        self.first_run_guide = QWidget()
        guide_layout = QVBoxLayout(self.first_run_guide)
        guide_layout.setContentsMargins(0, 0, 0, 0)
        guide_layout.addWidget(_caption("FIRST RUN — HOW MIMFORGE WORKS"))
        self.first_run_guide_text = QLabel(
            "1  START — Create a project from a video of ANY "
            "practical, or pick one from the library.\n"
            "2  DEMONSTRATE — Add the project video; the app "
            "identifies the practical, or builds one from the "
            "video for the teacher to confirm.\n"
            "3  DESIGN + BUILD — The app designs the machine for "
            "it, lists the materials, and couples it together "
            "step by step with you.\n"
            "4  TEACH — Play the lesson back and check the "
            "learner's readings against the machine."
        )
        self.first_run_guide_text.setFont(mono_font(10))
        self.first_run_guide_text.setStyleSheet(f"color: {TEXT};")
        self.first_run_guide_text.setWordWrap(True)
        guide_layout.addWidget(self.first_run_guide_text)
        self.start_button = QPushButton("START — CHOOSE HOW TO BEGIN  →")
        self.start_button.setFont(mono_font(10, bold=True))
        self.start_button.clicked.connect(self._on_start_from_library)
        guide_layout.addWidget(self.start_button)
        layout.addWidget(self.first_run_guide)

        layout.addWidget(
            _caption(
                "NEW PROJECT — FROM VIDEO (ANY PRACTICAL) OR "
                "THE PRACTICAL LIBRARY"
            )
        )
        self.template_combo = QComboBox()
        self.template_combo.setFont(mono_font(10))
        self.template_combo.currentIndexChanged.connect(
            self._on_template_changed
        )
        layout.addWidget(self.template_combo)
        self.title_edit = QLineEdit()
        self.title_edit.setFont(mono_font(10))
        self.title_edit.setPlaceholderText("Project title")
        layout.addWidget(self.title_edit)
        self.create_button = QPushButton("＋  CREATE PROJECT")
        self.create_button.setObjectName("primary")
        self.create_button.setFont(mono_font(10, bold=True))
        self.create_button.clicked.connect(self._on_create)
        layout.addWidget(self.create_button)

        layout.addWidget(_caption("SAVED PROJECTS"))
        self.project_list = QListWidget()
        self.project_list.setFont(mono_font(10))
        self.project_list.itemDoubleClicked.connect(
            lambda _item: self._on_open()
        )
        layout.addWidget(self.project_list, stretch=1)
        # Open / copy / delete sit in one row under the saved
        # list: copy duplicates a project for another class,
        # delete removes it for good. Both follow the row the
        # teacher picked, exactly like open, and refuse in plain
        # words on the status line when there is nothing to do.
        project_row = QHBoxLayout()
        self.open_button = QPushButton("OPEN PROJECT")
        self.open_button.setFont(mono_font(10, bold=True))
        self.open_button.clicked.connect(self._on_open)
        project_row.addWidget(self.open_button)
        self.copy_button = QPushButton("COPY PROJECT")
        self.copy_button.setFont(mono_font(10, bold=True))
        self.copy_button.clicked.connect(self._on_copy)
        project_row.addWidget(self.copy_button)
        self.delete_button = QPushButton("DELETE PROJECT")
        self.delete_button.setFont(mono_font(10, bold=True))
        self.delete_button.clicked.connect(self._on_delete)
        project_row.addWidget(self.delete_button)
        layout.addLayout(project_row)

        # Demonstration set (Stage 5, plan 10.1): the project's
        # numbered episodes, one row each, with the quality flags
        # the import measured and the teacher's verdict. The host
        # owns the data; this panel only shows it and reports
        # which episode the teacher picked.
        layout.addWidget(_caption("DEMONSTRATION SET — EPISODES IN THIS PROJECT"))
        self.episode_list = QListWidget()
        self.episode_list.setFont(mono_font(10))
        self.episode_list.itemSelectionChanged.connect(
            self._on_episode_selected
        )
        layout.addWidget(self.episode_list, stretch=1)
        self.episode_numbers: list[int] = []
        episode_row = QHBoxLayout()
        self.approve_button = QPushButton("✓  MARK APPROVED")
        self.approve_button.setFont(mono_font(10, bold=True))
        self.approve_button.clicked.connect(
            lambda: self.host.set_episode_verdict(
                self.selected_episode_number(), "approved"
            )
        )
        episode_row.addWidget(self.approve_button)
        self.needs_work_button = QPushButton("✎  MARK NEEDS WORK")
        self.needs_work_button.setFont(mono_font(10, bold=True))
        self.needs_work_button.clicked.connect(
            lambda: self.host.set_episode_verdict(
                self.selected_episode_number(), "needs-work"
            )
        )
        episode_row.addWidget(self.needs_work_button)
        layout.addLayout(episode_row)
        self._on_episode_selected()

        self.status_label = _status("STATUS: NO PROJECT OPEN")
        layout.addWidget(self.status_label)

        layout.addWidget(_caption("METADATA SYNC — OPTIONAL, OFF BY DEFAULT"))
        self.sync_button = QPushButton("SYNC: OFF")
        self.sync_button.setFont(mono_font(10, bold=True))
        self.sync_button.clicked.connect(lambda: self.host.toggle_sync())
        layout.addWidget(self.sync_button)
        self.sync_status_label = _status("SYNC: OFF")
        layout.addWidget(self.sync_status_label)

        layout.addWidget(
            _caption("ACCOUNT — ONLY FOR LIVE SYNC; THE APP WORKS SIGNED OUT")
        )
        self.email_edit = QLineEdit()
        self.email_edit.setFont(mono_font(10))
        self.email_edit.setPlaceholderText("Email address")
        layout.addWidget(self.email_edit)
        self.password_edit = QLineEdit()
        self.password_edit.setFont(mono_font(10))
        self.password_edit.setPlaceholderText("Password")
        self.password_edit.setEchoMode(QLineEdit.Password)
        layout.addWidget(self.password_edit)
        auth_row = QHBoxLayout()
        self.sign_in_button = QPushButton("SIGN IN")
        self.sign_in_button.setFont(mono_font(10, bold=True))
        self.sign_in_button.clicked.connect(
            lambda: self.host.auth_sign_in(
                self.email_edit.text(), self.password_edit.text()
            )
        )
        auth_row.addWidget(self.sign_in_button)
        self.create_account_button = QPushButton("CREATE ACCOUNT")
        self.create_account_button.setFont(mono_font(10, bold=True))
        self.create_account_button.clicked.connect(
            lambda: self.host.auth_create_account(
                self.email_edit.text(), self.password_edit.text()
            )
        )
        auth_row.addWidget(self.create_account_button)
        self.sign_out_button = QPushButton("SIGN OUT")
        self.sign_out_button.setFont(mono_font(10, bold=True))
        self.sign_out_button.clicked.connect(
            lambda: self.host.auth_sign_out()
        )
        auth_row.addWidget(self.sign_out_button)
        layout.addLayout(auth_row)
        self.auth_status_label = _status("ACCOUNT: NOT SIGNED IN")
        layout.addWidget(self.auth_status_label)
        self.refresh()

    # ------------------------------------------------------------ refresh

    def refresh(self) -> None:
        self.refresh_templates()
        self.refresh_projects()

    def refresh_templates(self) -> None:
        current = self.template_combo.currentData()
        self.template_combo.blockSignals(True)
        self.template_combo.clear()
        # The choices are a set of equals: the picker opens on a
        # neutral prompt, never on one practical -- or on the
        # from-video route -- pre-selected as the app's face
        # (Prince's no-single-practical-preview rule). A project
        # is created only from an explicit choice: from a video
        # of any practical (online analysis), or from a library
        # practical.
        self.template_combo.addItem("— CHOOSE A PRACTICAL —", None)
        self.template_combo.addItem(
            FROM_VIDEO_PICKER_LABEL, FROM_VIDEO_TEMPLATE_NAME
        )
        for entry in self.host.available_templates():
            label = entry["title"]
            if entry["subject"]:
                label += f"  —  {entry['subject']}"
            self.template_combo.addItem(label, entry["name"])
        self.template_combo.blockSignals(False)
        index = (
            self.template_combo.findData(current)
            if current is not None
            else 0
        )
        self.template_combo.setCurrentIndex(max(index, 0))
        self._on_template_changed()

    def refresh_projects(self) -> None:
        self.project_list.clear()
        for summary in self.host.saved_projects():
            self.project_list.addItem(_project_row_text(summary))

    def show_current(self, title: str) -> None:
        self.status_label.setText(f"STATUS: CURRENT PROJECT — {title}")

    def show_first_run_guide(self, show: bool) -> None:
        """The guided empty state: visible only while no project
        is open (first run, or a later launch before any project
        is picked)."""
        self.first_run_guide.setVisible(show)

    def _on_start_from_library(self) -> None:
        """Start cleanly: put the cursor on the picker and say so
        -- no practical and no route is chosen by the app, the
        teacher picks one."""
        self.template_combo.setFocus()
        self.status_label.setText(
            "STATUS: CHOOSE A PRACTICAL — FROM VIDEO (ANY "
            "PRACTICAL, ONLINE ANALYSIS) OR FROM THE LIBRARY — "
            "THEN CREATE THE PROJECT"
        )

    def show_episodes(self, rows: list[tuple[int, str]]) -> None:
        """Replace the demonstration-set list. ``rows`` is
        ``(episode number, one-line summary)`` in number order; a
        number of 0 marks a plain-words problem row (a set that
        could not be read), which carries no verdict buttons."""
        self.episode_list.clear()
        self.episode_numbers = []
        for number, line in rows:
            self.episode_list.addItem(line)
            self.episode_numbers.append(number)
        self._on_episode_selected()

    def selected_episode_number(self) -> int | None:
        """The episode number the teacher picked, or None when the
        selection is empty or a problem row."""
        current = self.episode_list.currentRow()
        if current < 0 or current >= len(self.episode_numbers):
            return None
        number = self.episode_numbers[current]
        return number if number > 0 else None

    def _on_episode_selected(self) -> None:
        """Verdict buttons work only on a real episode row."""
        enabled = self.selected_episode_number() is not None
        self.approve_button.setEnabled(enabled)
        self.needs_work_button.setEnabled(enabled)

    def show_sync(self, on: bool, text: str) -> None:
        self.sync_button.setText("SYNC: ON" if on else "SYNC: OFF")
        self.sync_status_label.setText(text)

    def show_auth_status(self, text: str) -> None:
        self.auth_status_label.setText(text)

    # -------------------------------------------------------------- slots

    def _on_template_changed(self) -> None:
        name = self.template_combo.currentData()
        if name is None or name == FROM_VIDEO_TEMPLATE_NAME:
            # The neutral prompt, or the from-video route: no
            # practical is known yet, so no practical's title
            # fills the title box either -- the teacher names
            # the project.
            self.title_edit.setText("")
            self.title_edit.setPlaceholderText(
                "Project title"
                if name is None
                else "Project title — the practical comes from "
                "the video you add next"
            )
            return
        self.title_edit.setPlaceholderText("Project title")
        for entry in self.host.available_templates():
            if entry["name"] == name:
                self.title_edit.setText(entry["title"])
                return

    def _on_create(self) -> None:
        name = self.template_combo.currentData()
        if name is None:
            self.status_label.setText(
                "STATUS: CHOOSE A PRACTICAL FIRST — FROM VIDEO "
                "(ANY PRACTICAL) OR FROM THE LIBRARY"
            )
            return
        title = self.title_edit.text().strip()
        if not title:
            self.status_label.setText("STATUS: GIVE THE PROJECT A TITLE")
            return
        self.host.create_project(name, title)

    def _selected_project_id(self) -> str | None:
        """The id of the saved project the teacher picked, or None
        when no row is picked -- open, copy and delete all follow
        the same picked row."""
        row = self.project_list.currentRow()
        saved = self.host.saved_projects()
        if row < 0 or row >= len(saved):
            return None
        return saved[row].project_id

    def _on_open(self) -> None:
        project_id = self._selected_project_id()
        if project_id is None:
            self.status_label.setText("STATUS: CHOOSE A SAVED PROJECT")
            return
        self.host.open_project(project_id)

    def _on_copy(self) -> None:
        """Duplicate the picked project under ``<id>-copy``
        (``-copy-2``, ``-copy-3`` ... while that id is taken):
        same title and content, fresh identity. The new copy is
        picked in the list when it lands; a broken seal or any
        other failure is a plain refusal on the status line,
        never a crash."""
        from ..projects import ProjectError, copy_project

        project_id = self._selected_project_id()
        if project_id is None:
            self.status_label.setText("STATUS: CHOOSE A SAVED PROJECT")
            return
        new_id = f"{project_id}-copy"
        n = 2
        while (self.host.projects_dir / new_id).exists():
            new_id = f"{project_id}-copy-{n}"
            n += 1
        try:
            copied = copy_project(
                self.host.projects_dir, project_id, new_id
            )
        except (ProjectError, OSError):
            self.status_label.setText(
                "STATUS: THAT PROJECT COULD NOT BE COPIED"
            )
            return
        self.refresh_projects()
        for row, summary in enumerate(self.host.saved_projects()):
            if summary.project_id == new_id:
                self.project_list.setCurrentRow(row)
                break
        self.status_label.setText(
            f"STATUS: COPIED — {copied.title} AS {new_id}"
        )

    def _on_delete(self) -> None:
        """Delete the picked project, folder and all: it leaves
        the saved list and no file behind. The project currently
        open is refused -- open another project first, then
        delete it -- so the shell never points at a folder that
        is gone. Any other failure is a plain refusal on the
        status line, never a crash."""
        from ..projects import ProjectError, delete_project

        project_id = self._selected_project_id()
        if project_id is None:
            self.status_label.setText("STATUS: CHOOSE A SAVED PROJECT")
            return
        current = getattr(self.host, "current_project", None)
        if current is not None and current.project_id == project_id:
            self.status_label.setText(
                "STATUS: THAT PROJECT IS OPEN — OPEN ANOTHER "
                "PROJECT FIRST, THEN DELETE IT"
            )
            return
        saved = self.host.saved_projects()
        title = next(
            (s.title for s in saved if s.project_id == project_id),
            project_id,
        )
        try:
            delete_project(self.host.projects_dir, project_id)
        except (ProjectError, OSError):
            self.status_label.setText(
                "STATUS: THAT PROJECT COULD NOT BE DELETED"
            )
            return
        self.refresh_projects()
        self.status_label.setText(f"STATUS: PROJECT DELETED — {title}")


#: How far the drawn mass swings to each side, in degrees. Large
#: enough to read instantly as a swinging mass, small enough to stay a
#: teaching-machine diagram (the practical itself uses ~10°).
SWING_MAX_ANGLE_DEG = 20.0

#: The phase the elevation rests at when motion is reduced: the
#: mass sits visibly DISPLACED (sin(2*pi*0.125) ~= 0.71 of the swing)
#: so even the still image reads as a swinging mass, never as a mass
#: hanging at rest on a vertical line.
SWING_REST_PHASE = 0.125


def swing_mass_position(
    pivot_x: float,
    pivot_y: float,
    length_px: float,
    phase: float,
    max_angle_deg: float = SWING_MAX_ANGLE_DEG,
) -> tuple[float, float]:
    """The mass's centre for one swing phase in [0, 1).

    The angle follows ``max * sin(2*pi*phase)`` -- a true swinging-mass
    profile: fastest through the centre, easing to a stop at each
    extreme. The mass stays exactly ``length_px`` from the pivot
    for every phase (it swings on its arc; it never slides along
    the line -- walk finding #1)."""
    angle = math.radians(max_angle_deg) * math.sin(phase * 2 * math.pi)
    return (
        pivot_x + length_px * math.sin(angle),
        pivot_y + length_px * math.cos(angle),
    )


def swing_arc_points(
    pivot_x: float,
    pivot_y: float,
    length_px: float,
    max_angle_deg: float = SWING_MAX_ANGLE_DEG,
    steps: int = 24,
) -> list[tuple[float, float]]:
    """Points along the mass's swing arc, extreme to extreme."""
    amax = math.radians(max_angle_deg)
    points = []
    for i in range(steps + 1):
        angle = -amax + (2 * amax) * i / steps
        points.append(
            (
                pivot_x + length_px * math.sin(angle),
                pivot_y + length_px * math.cos(angle),
            )
        )
    return points


class GantryElevationView(QWidget):
    """The machine drawn as an elevation from its parameters:
    uprights, top beam, carriage, and the suspended mass drawn
    DISPLACED on its swing arc (faint arc, rest position marked),
    with the glowing mass travelling the arc on a true swinging-mass
    profile. Vector lines only, drawn fresh from the parameters
    on every paint."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(190)
        self._params = None
        self._phase = SWING_REST_PHASE
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._advance)

    def set_params(self, params) -> None:
        self._params = params
        self.update()

    @property
    def params(self):
        return self._params

    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().showEvent(event)
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self._timer.stop()
        super().hideEvent(event)

    def _advance(self) -> None:
        if not motion_enabled():
            return
        self._phase = (self._phase + 0.01) % 1.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().window().color())
        params = self._params
        if params is None:
            painter.setPen(QColor(MUTED))
            painter.setFont(mono_font(10))
            painter.drawText(self.rect(), Qt.AlignCenter, "NO DESIGN YET")
            return
        span = float(params.span_mm)
        height = float(params.height_mm)
        margin_l, margin_r, margin_t, margin_b = 34, 52, 16, 30
        avail_w = max(self.width() - margin_l - margin_r, 10)
        avail_h = max(self.height() - margin_t - margin_b, 10)
        # The drawn world is wider than the machine: the robot
        # teacher stands at its station to the right, drawn to
        # the same scale, with its own height dimension.
        from ..visuals import robot_layout, robot_state_default

        robot = robot_layout(params)
        world_w = span + (robot.station_x_m * 1000.0 - span / 2) + 190.0
        scale = min(avail_w / world_w, avail_h / height)
        x0, y_base = margin_l, margin_t + height * scale
        x1 = x0 + span * scale
        y_top = margin_t

        def pen(color: str, width: int = 2, style=Qt.SolidLine) -> QPen:
            p = QPen(QColor(color))
            p.setWidth(width)
            p.setStyle(style)
            return p

        # Ground line + uprights + top beam.
        painter.setPen(pen(PANEL_BORDER, 2))
        painter.drawLine(6, int(y_base) + 8, self.width() - 6, int(y_base) + 8)
        painter.setPen(pen(TEXT, 3))
        painter.drawLine(int(x0), int(y_base), int(x0), int(y_top))
        painter.drawLine(int(x1), int(y_base), int(x1), int(y_top))
        painter.drawLine(int(x0), int(y_top), int(x1), int(y_top))
        # Carriage block riding the beam.
        car_w = max(14, int(float(params.carriage_width_mm) * scale))
        car_h = max(8, int(float(params.carriage_height_mm) * scale))
        cx = (x0 + x1) / 2
        painter.fillRect(
            int(cx - car_w / 2), int(y_top - car_h / 2),
            car_w, car_h, QColor(ACCENT),
        )
        # The suspension: pivot under the carriage, the line drawn
        # at the mass's CURRENT displaced angle, the swing arc
        # faint behind it, the rest position ticked at the arc's
        # bottom, and the glowing mass riding the arc (finding #1:
        # a suspended mass swings -- it never slides up and down
        # the line).
        pivot_x, pivot_y = cx, y_top + car_h / 2
        low_mm, high_mm = params.suspension_range_mm
        length_px = (low_mm + high_mm) / 2 * scale
        length_px = min(length_px, max(y_base - pivot_y - 12, 10))
        arc = swing_arc_points(pivot_x, pivot_y, length_px)
        arc_path = QPainterPath()
        arc_path.moveTo(QPointF(*arc[0]))
        for point in arc[1:]:
            arc_path.lineTo(QPointF(*point))
        arc_pen = QPen(QColor(ACCENT))
        arc_pen.setWidth(1)
        arc_pen.setStyle(Qt.DashLine)
        arc_color = QColor(ACCENT)
        arc_color.setAlpha(90)
        arc_pen.setColor(arc_color)
        painter.setPen(arc_pen)
        painter.drawPath(arc_path)
        # Rest position: a small tick at the bottom of the arc.
        rest_x, rest_y = pivot_x, pivot_y + length_px
        painter.setPen(pen(MUTED, 1))
        painter.drawLine(
            int(rest_x) - 5, int(rest_y), int(rest_x) + 5, int(rest_y)
        )
        mass_x, mass_y = swing_mass_position(
            pivot_x, pivot_y, length_px, self._phase
        )
        painter.setPen(pen(ACCENT, 2, Qt.DotLine))
        painter.drawLine(int(pivot_x), int(pivot_y), int(mass_x), int(mass_y))
        glow = QColor(ACCENT)
        glow.setAlpha(70)
        painter.setBrush(glow)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(int(mass_x) - 10, int(mass_y) - 10, 20, 20)
        painter.setBrush(QColor(ACCENT))
        painter.drawEllipse(int(mass_x) - 5, int(mass_y) - 5, 10, 10)
        # The robot teacher at its station, to the same scale --
        # the design drawing shows the whole teaching machine:
        # the apparatus and the robot that operates it.
        from .machine_view import draw_robot_figure

        centre_x = (x0 + x1) / 2

        def robot_px(v_m: float) -> float:
            return centre_x + v_m * 1000.0 * scale

        def robot_py(v_m: float) -> float:
            return y_base - v_m * 1000.0 * scale

        draw_robot_figure(
            painter, robot, robot_state_default(params),
            "front", robot_px, robot_py,
        )
        # Dimension lines: span along the bottom, height at the right.
        painter.setPen(pen(MUTED, 1))
        dim_y = int(y_base) + 22
        painter.drawLine(int(x0), dim_y, int(x1), dim_y)
        painter.drawLine(int(x0), dim_y - 4, int(x0), dim_y + 4)
        painter.drawLine(int(x1), dim_y - 4, int(x1), dim_y + 4)
        dim_x = int(x1) + 26
        painter.drawLine(dim_x, int(y_top), dim_x, int(y_base))
        painter.drawLine(dim_x - 4, int(y_top), dim_x + 4, int(y_top))
        painter.drawLine(dim_x - 4, int(y_base), dim_x + 4, int(y_base))
        painter.setFont(mono_font(8))
        painter.setPen(QColor(MUTED))
        painter.drawText(
            int(x0), dim_y + 14, int(span * scale), 12,
            Qt.AlignCenter, f"{span:.0f}",
        )
        painter.save()
        painter.translate(dim_x + 12, int((y_top + y_base) / 2))
        painter.rotate(-90)
        painter.drawText(-30, 0, 60, 12, Qt.AlignCenter, f"{height:.0f}")
        painter.restore()
        # The robot's own height dimension, at its station.
        robot_top_y = robot_py(robot.height_m)
        robot_dim_x = int(robot_px(robot.station_x_m + 0.10))
        painter.setPen(pen(MUTED, 1))
        painter.drawLine(robot_dim_x, int(robot_top_y), robot_dim_x, int(y_base))
        painter.drawLine(robot_dim_x - 4, int(robot_top_y),
                         robot_dim_x + 4, int(robot_top_y))
        painter.drawLine(robot_dim_x - 4, int(y_base),
                         robot_dim_x + 4, int(y_base))
        painter.save()
        painter.translate(robot_dim_x + 12, int((robot_top_y + y_base) / 2))
        painter.rotate(-90)
        painter.drawText(
            -40, 0, 80, 12, Qt.AlignCenter,
            f"ROBOT {robot.height_m * 1000.0:.0f}",
        )
        painter.restore()


def _money(value: float) -> str:
    return f"₦{value:,.0f}"


class DesignPanel(QWidget):
    """The current machine design + bill of materials, with the
    CAD files (STEP / STL) exportable for manufacture. The
    materials table lists every line of the selected tier's BOM --
    the platform spec's "tell the user the necessary materials",
    in full, not just the tier totals."""

    def __init__(self, host=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.host = host
        self._tier_boms: dict = {}
        layout = QVBoxLayout(self)
        layout.addWidget(_plate("DESIGN — MACHINE + BOM"))
        self.project_label = _status("PROJECT: —")
        layout.addWidget(self.project_label)
        # Stage 3: the design shown three ways -- the elevation,
        # the wiring schematic and the control-panel face, all
        # generated from the same design data.
        view_row = QHBoxLayout()
        self.view_buttons: dict[str, QPushButton] = {}
        for key, text in (
            ("elevation", "ELEVATION"),
            ("wiring", "WIRING"),
            ("panel", "PANEL"),
        ):
            button = QPushButton(text)
            button.setFont(mono_font(10, bold=True))
            button.setCheckable(True)
            button.clicked.connect(
                lambda _=False, k=key: self._set_view(k)
            )
            self.view_buttons[key] = button
            view_row.addWidget(button)
        view_row.addStretch(1)
        layout.addLayout(view_row)
        # A QStackedWidget (a real widget) — NOT a QStackedLayout:
        # the bare stacked layout reported a (0, 0) size hint inside
        # this vbox, was allocated no height, and the widgets below
        # painted over the views (caught by the 2026-12-03 pre-ship
        # screenshot audit; regression-tested in test_upgrade_ui).
        self.views = QStackedWidget()
        self.elevation = GantryElevationView()
        self.wiring_view = WiringView()
        self.panel_view = PanelLayoutView()
        self.views.addWidget(self.elevation)
        self.views.addWidget(self.wiring_view)
        self.views.addWidget(self.panel_view)
        layout.addWidget(self.views, stretch=1)
        self.view_buttons["elevation"].setChecked(True)
        self.build_it_button = QPushButton(
            "▶  BUILD IT — STEP-BY-STEP COUPLING"
        )
        self.build_it_button.setObjectName("primary")
        self.build_it_button.setFont(mono_font(11, bold=True))
        self.build_it_button.setIcon(make_icon("build", 20))
        self.build_it_button.setIconSize(QSize(20, 20))
        self.build_it_button.clicked.connect(
            lambda: self.host.show_assembly()
            if self.host is not None
            else None
        )
        layout.addWidget(self.build_it_button)
        # Muse design: configure the standard platform from the
        # stored video analysis. The result is an offered
        # alternative to the local template design, never a
        # replacement the teacher did not ask for.
        self.muse_design_button = QPushButton("✦  GENERATE DESIGN")
        self.muse_design_button.setFont(mono_font(11, bold=True))
        self.muse_design_button.clicked.connect(
            lambda: self.host.generate_design_with_muse()
            if self.host is not None
            else None
        )
        layout.addWidget(self.muse_design_button)
        self.readout = QPlainTextEdit()
        self.readout.setFont(mono_font(10))
        self.readout.setReadOnly(True)
        layout.addWidget(self.readout, stretch=1)
        layout.addWidget(
            _caption("MATERIALS — EVERYTHING THE MACHINE IS BUILT FROM")
        )
        self.tier_combo = QComboBox()
        self.tier_combo.setFont(mono_font(10))
        self.tier_combo.currentIndexChanged.connect(
            lambda _index: self._render_materials()
        )
        layout.addWidget(self.tier_combo)
        self.materials_table = QTableWidget(0, 4)
        self.materials_table.setHorizontalHeaderLabels(
            ["MATERIAL", "QTY", "UNIT PRICE", "LINE TOTAL"]
        )
        self.materials_table.setFont(mono_font(10))
        self.materials_table.horizontalHeader().setFont(
            mono_font(9, bold=True)
        )
        self.materials_table.verticalHeader().setVisible(False)
        self.materials_table.setEditTriggers(
            QAbstractItemView.NoEditTriggers
        )
        self.materials_table.setSelectionMode(
            QAbstractItemView.NoSelection
        )
        self.materials_table.setFocusPolicy(Qt.NoFocus)
        header = self.materials_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column in (1, 2, 3):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeToContents
            )
        self.materials_table.setStyleSheet(
            f"QTableWidget {{ background: {PANEL_BG}; color: {TEXT}; "
            f"gridline-color: {PANEL_BORDER}; "
            f"border: 1px solid {PANEL_BORDER}; }}"
            f"QHeaderView::section {{ background: {PANEL_BG}; "
            f"color: {MUTED}; border: none; "
            f"border-bottom: 1px solid {PANEL_BORDER}; padding: 4px; }}"
        )
        layout.addWidget(self.materials_table, stretch=1)
        # The provisional-total note: a generated practical's
        # unpriced apparatus is excluded from the total, and the
        # exclusion is stated beside the table -- never silently
        # free, never an invented price.
        self.bom_note_label = _status("")
        layout.addWidget(self.bom_note_label)
        export_row = QHBoxLayout()
        self.export_step_button = QPushButton("⬆  EXPORT STEP")
        self.export_step_button.setFont(mono_font(10, bold=True))
        self.export_step_button.setIcon(make_icon("export", 18))
        self.export_step_button.setIconSize(QSize(18, 18))
        self.export_step_button.clicked.connect(
            lambda: self.host.export_cad("step")
            if self.host is not None
            else None
        )
        export_row.addWidget(self.export_step_button)
        self.export_stl_button = QPushButton("⬆  EXPORT STL")
        self.export_stl_button.setFont(mono_font(10, bold=True))
        self.export_stl_button.setIcon(make_icon("export", 18))
        self.export_stl_button.setIconSize(QSize(18, 18))
        self.export_stl_button.clicked.connect(
            lambda: self.host.export_cad("stl")
            if self.host is not None
            else None
        )
        export_row.addWidget(self.export_stl_button)
        layout.addLayout(export_row)
        self.status_label = _status("STATUS: READY")
        layout.addWidget(self.status_label)

    def set_status(self, text: str) -> None:
        self.status_label.setText(f"STATUS: {text}")

    # ---------------------------------------------------- design views

    @property
    def current_view(self) -> str:
        return ("elevation", "wiring", "panel")[self.views.currentIndex()]

    def _set_view(self, key: str) -> None:
        index = {"elevation": 0, "wiring": 1, "panel": 2}[key]
        self.views.setCurrentIndex(index)
        for name, button in self.view_buttons.items():
            button.setChecked(name == key)
        if key in ("wiring", "panel"):
            self._refresh_drawings()

    def _refresh_drawings(self) -> None:
        """Feed the wiring + panel views from the host's generated
        drawings for the selected tier (a stub host in a test may
        not offer them -- the views then keep their placeholder)."""
        host = self.host
        if host is None:
            return
        tier = self.tier_combo.currentData() or "prototype"
        getter = getattr(host, "current_wiring_diagram", None)
        if callable(getter):
            try:
                self.wiring_view.set_diagram(getter(tier))
            except Exception:
                pass
        getter = getattr(host, "current_panel_layout", None)
        if callable(getter):
            try:
                self.panel_view.set_layout(getter())
            except Exception:
                pass

    def show_design(self, project_title: str | None, params, tier_boms) -> None:
        """Show one machine: its parameters, the tier totals, and
        the full itemised materials of the selected tier.
        ``tier_boms`` is a list of (tier, Bom) pairs in tier
        order, exactly as the host's BOM tables provide them."""
        self.project_label.setText(
            f"PROJECT: {project_title or '—'}"
        )
        self.elevation.set_params(params)
        lines = [
            "PLATFORM — PARAMETERISED BENCH FRAME",
            "",
            f"SPAN .............. {params.span_mm:.0f} mm",
            f"HEIGHT ............ {params.height_mm:.0f} mm",
            f"SECTION ........... {params.section_mm:.0f} mm",
            f"BASE DEPTH ........ {params.base_depth_mm:.0f} mm",
            f"FOOT HEIGHT ....... {params.foot_height_mm:.0f} mm",
            f"CARRIAGE .......... {params.carriage_width_mm:.0f} x "
            f"{params.carriage_height_mm:.0f} mm",
            f"SPOOL ............. r {params.spool_radius_mm:.0f} x "
            f"{params.spool_length_mm:.0f} mm",
            "SUSPENSION RANGE .. "
            f"{params.suspension_range_mm[0]:.0f} – "
            f"{params.suspension_range_mm[1]:.0f} mm",
            "",
            "BILL OF MATERIALS — ESTIMATED TOTALS",
        ]
        for tier, bom in tier_boms:
            lines.append(f"{tier.upper():<18} {_money(bom.total_ngn)}")
            if getattr(bom, "is_provisional", False):
                lines.append(
                    f"{'':<18} PROVISIONAL TOTAL — "
                    f"{bom.total_note.upper()}"
                )
        lines += [
            "",
            "Every material is itemised in the table below; "
            "prices are estimates.",
        ]
        self.readout.setPlainText("\n".join(lines))
        self._tier_boms = dict(tier_boms)
        current = self.tier_combo.currentData()
        self.tier_combo.blockSignals(True)
        self.tier_combo.clear()
        for tier, _bom in tier_boms:
            self.tier_combo.addItem(tier.upper(), tier)
        self.tier_combo.blockSignals(False)
        if current is not None:
            index = self.tier_combo.findData(current)
            if index >= 0:
                self.tier_combo.setCurrentIndex(index)
        self._render_materials()
        self._refresh_drawings()

    def _render_materials(self) -> None:
        """Fill the materials table with the selected tier's BOM
        lines, footed by that tier's total."""
        tier = self.tier_combo.currentData()
        bom = self._tier_boms.get(tier) if tier else None
        table = self.materials_table
        table.setRowCount(0)
        if bom is None:
            self.bom_note_label.setText("")
            return
        right = Qt.AlignRight | Qt.AlignVCenter
        for line in bom.lines:
            row = table.rowCount()
            table.insertRow(row)
            table.setItem(row, 0, QTableWidgetItem(line.name))
            qty = QTableWidgetItem(str(line.quantity))
            qty.setTextAlignment(right)
            table.setItem(row, 1, qty)
            if getattr(line, "is_unpriced", False):
                unit = QTableWidgetItem("PRICE TO CONFIRM")
                total = QTableWidgetItem("EXCLUDED")
            else:
                unit = QTableWidgetItem(_money(line.unit_price_ngn))
                total = QTableWidgetItem(_money(line.line_total_ngn))
            unit.setTextAlignment(right)
            table.setItem(row, 2, unit)
            total.setTextAlignment(right)
            table.setItem(row, 3, total)
        foot = table.rowCount()
        table.insertRow(foot)
        provisional = getattr(bom, "is_provisional", False)
        label = QTableWidgetItem(
            f"TIER TOTAL — {bom.tier.upper()}"
            + (" — PROVISIONAL" if provisional else "")
        )
        label.setFont(mono_font(10, bold=True))
        table.setItem(foot, 0, label)
        table.setSpan(foot, 0, 1, 3)
        total = QTableWidgetItem(_money(bom.total_ngn))
        total.setFont(mono_font(10, bold=True))
        total.setTextAlignment(right)
        table.setItem(foot, 3, total)
        self.bom_note_label.setText(
            f"PROVISIONAL TOTAL — {bom.total_note.upper()}"
            if provisional
            else ""
        )
        # The wiring schematic names the tier's own parts, so a
        # tier switch re-draws it too.
        self._refresh_drawings()


#: Graph line colours: the measured data in the app accent, the
#: fitted line in a clearly different bright amber, on both graphs.
DATA_COLOR = "#00E5FF"
FIT_COLOR = "#FFC857"


class FitGraphView(QWidget):
    """The fitted graph: the readings as points, the line of best
    fit drawing itself in from the left when a run completes."""

    data_color = DATA_COLOR
    fit_color = FIT_COLOR

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(170)
        self._points: list[tuple[float, float]] = []
        self._slope = 0.0
        self._intercept = 0.0
        self._progress = 1.0

    def set_data(self, points, slope: float, intercept: float) -> None:
        self._points = list(points)
        self._slope = float(slope)
        self._intercept = float(intercept)
        self._progress = 1.0
        self.update()

    def clear(self) -> None:
        self._points = []
        self._progress = 1.0
        self.update()

    def set_progress(self, progress: float) -> None:
        self._progress = max(0.0, min(1.0, progress))
        self.update()

    @property
    def progress(self) -> float:
        return self._progress

    @property
    def point_count(self) -> int:
        return len(self._points)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), self.palette().window().color())
        if len(self._points) < 2:
            painter.setPen(QColor(MUTED))
            painter.setFont(mono_font(10))
            painter.drawText(
                self.rect(), Qt.AlignCenter, "NO RUN YET — NO GRAPH"
            )
            return
        xs = [p[0] for p in self._points]
        ys = [p[1] for p in self._points]
        fit_ys = [self._slope * x + self._intercept for x in xs]
        all_y = ys + fit_ys
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(all_y), max(all_y)
        span_x = max(max_x - min_x, 1e-9)
        span_y = max(max_y - min_y, 1e-9)
        pad = 16
        w = max(self.width() - 2 * pad, 1)
        h = max(self.height() - 2 * pad, 1)

        def px(x: float) -> float:
            return pad + (x - min_x) / span_x * w

        def py(y: float) -> float:
            return self.height() - pad - (y - min_y) / span_y * h

        # Faint gridlines.
        grid = QPen(QColor("#262B31"))
        grid.setWidth(1)
        painter.setPen(grid)
        for i in range(1, 4):
            gx = pad + w * i / 4
            painter.drawLine(int(gx), pad, int(gx), pad + h)
            gy = pad + h * i / 4
            painter.drawLine(pad, int(gy), pad + w, int(gy))
        # Fit line as a smooth curve evaluated at pixel resolution,
        # swept in by the progress fraction.
        x_end = min_x + span_x * self._progress
        line = QPen(QColor(self.fit_color))
        line.setWidth(2)
        painter.setPen(line)
        steps = max(2, int(w))
        prev = None
        for i in range(steps + 1):
            x = min_x + (x_end - min_x) * i / steps
            point = (px(x), py(self._slope * x + self._intercept))
            if prev is not None:
                painter.drawLine(
                    int(prev[0]), int(prev[1]), int(point[0]), int(point[1])
                )
            prev = point
        # Measured data: a bright line through the readings, in the
        # accent colour, with the readings themselves as points.
        ordered = sorted(self._points)
        data_pen = QPen(QColor(self.data_color))
        data_pen.setWidth(2)
        painter.setPen(data_pen)
        for a, b in zip(ordered, ordered[1:]):
            painter.drawLine(int(px(a[0])), int(py(a[1])),
                             int(px(b[0])), int(py(b[1])))
        painter.setBrush(QColor(self.data_color))
        painter.setPen(Qt.NoPen)
        for x, y in self._points:
            painter.drawEllipse(int(px(x)) - 3, int(py(y)) - 3, 6, 6)
        # Plain legend: which line is which.
        painter.setFont(mono_font(8, bold=True))
        painter.setPen(QColor(self.data_color))
        painter.drawText(pad, 12, "— MEASURED")
        painter.setPen(QColor(self.fit_color))
        painter.drawText(pad + 92, 12, "— FIT")
        # Muted readout of the fitted line, in plain figures.
        painter.setPen(QColor(MUTED))
        painter.setFont(mono_font(8))
        painter.drawText(
            pad, self.height() - 4,
            f"FIT: y = {self._slope:.3g} x + {self._intercept:.3g}",
        )


class SimulatePanel(QWidget):
    """Verification front-end: one run button, the fitted graph,
    and one mono readout. On a shown window with motion on, the
    graph sweeps in and the headline numbers count up; everywhere
    else the final values appear at once -- the end state is the
    same."""

    def __init__(self, host, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.host = host
        # The panel's content is taller than a short window, and
        # the vary group tipped it over: at 1280x900 the machine
        # view -- the primary visual -- was squeezed to 177 px
        # against a 324 px hint, its pages clipping below their
        # own minimum (caught by the Stage 2 screenshot audit).
        # Like Playback, the content lives in a scroll area, so
        # nothing is ever cut off: the machine keeps its full
        # height and the readout scrolls. Every widget below is
        # built into the inner body exactly as before.
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.addWidget(_plate("SIMULATE — VERIFICATION"))
        self.project_label = _status("PROJECT: —")
        layout.addWidget(self.project_label)
        self.run_button = QPushButton("▶  RUN VERIFICATION")
        self.run_button.setObjectName("primary")
        self.run_button.setFont(mono_font(11, bold=True))
        self.run_button.setIcon(make_icon("play", 20))
        self.run_button.setIconSize(QSize(20, 20))
        self.run_button.clicked.connect(lambda: self.host.run_verification())
        layout.addWidget(self.run_button)
        self.adjust_button = QPushButton("⚙  AUTO-ADJUST")
        self.adjust_button.setFont(mono_font(10, bold=True))
        self.adjust_button.setIcon(make_icon("gear", 18))
        self.adjust_button.setIconSize(QSize(18, 18))
        self.adjust_button.clicked.connect(
            lambda: self.host.run_auto_adjust()
        )
        layout.addWidget(self.adjust_button)
        self.replay_button = QPushButton("▶  RUN TRAJECTORY REPLAY")
        self.replay_button.setFont(mono_font(10, bold=True))
        self.replay_button.setIcon(make_icon("play", 18))
        self.replay_button.setIconSize(QSize(18, 18))
        self.replay_button.clicked.connect(
            lambda: self.host.run_trajectory_replay()
        )
        self.replay_button.setEnabled(False)
        layout.addWidget(self.replay_button)
        # Vary the conditions: ask Muse to revise the design around
        # one parameter. The dropdown lists the design's own
        # varyable parameters with their honest ranges; the value
        # entry is bounded by the chosen parameter's range. The
        # host owns the call and the re-verification.
        layout.addWidget(
            _caption("VARY THE CONDITIONS — REVISE THE DESIGN")
        )
        vary_row = QHBoxLayout()
        self.vary_combo = QComboBox()
        self.vary_combo.setFont(mono_font(10))
        self.vary_combo.currentIndexChanged.connect(
            self._on_vary_parameter_changed
        )
        vary_row.addWidget(self.vary_combo, stretch=1)
        self.vary_spin = QDoubleSpinBox()
        self.vary_spin.setFont(mono_font(10))
        self.vary_spin.setDecimals(1)
        self.vary_spin.setSingleStep(10.0)
        self.vary_spin.setRange(-1e9, 1e9)
        vary_row.addWidget(self.vary_spin)
        self.vary_button = QPushButton("APPLY VARIATION")
        self.vary_button.setFont(mono_font(10, bold=True))
        self.vary_button.clicked.connect(self._on_apply_variation)
        vary_row.addWidget(self.vary_button)
        layout.addLayout(vary_row)
        self.vary_note_label = QLabel("")
        self.vary_note_label.setFont(mono_font(9))
        self.vary_note_label.setStyleSheet(f"color: {MUTED};")
        self.vary_note_label.setWordWrap(True)
        layout.addWidget(self.vary_note_label)
        self._vary_parameters: dict = {}
        self.refresh_vary_parameters()
        # Stage 1: the machine performing is the primary visual;
        # the graph (the marking) and the flat track stay as
        # readouts beneath it.
        from .machine_view import MachineViewWidget

        self.machine_view = MachineViewWidget()
        # The rendered frame fills the view, as Playback's does:
        # without this the half-scale render sits as a small stamp
        # in a large black frame (caught by the Stage 2
        # screenshot audit). The render is produced at the
        # label's own aspect ratio, so the stretch does not
        # distort it.
        self.machine_view.image_label.setScaledContents(True)
        layout.addWidget(self.machine_view, stretch=1)
        self.graph = FitGraphView()
        layout.addWidget(self.graph)
        from .playback import ReplayView

        self.trajectory_view = ReplayView()
        self.trajectory_view.setMinimumHeight(100)
        layout.addWidget(self.trajectory_view)
        self._traj_timer = QTimer(self)
        self._traj_timer.setInterval(40)
        self._traj_timer.timeout.connect(self._traj_tick)
        self._traj_progress = 0.0
        self.results = QPlainTextEdit()
        self.results.setFont(mono_font(10))
        self.results.setReadOnly(True)
        self.results.setPlainText("No run yet.")
        layout.addWidget(self.results, stretch=1)
        self.status_label = _status("STATUS: READY")
        layout.addWidget(self.status_label)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setWidget(body)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._scroll)
        self._anim_outcome = None
        self._anim_step = 0
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(40)
        self._anim_timer.timeout.connect(self._anim_tick)

    def _host_params(self):
        """The current design's parameters, when the host can
        say (a stub host in a test may not) -- the machine view
        falls back to the platform defaults."""
        getter = getattr(self.host, "current_params", None)
        if callable(getter):
            try:
                return getter()
            except Exception:
                pass
        from ..design import GantryParameters

        return GantryParameters()

    def show_project(self, title: str | None) -> None:
        self.project_label.setText(f"PROJECT: {title or '—'}")
        self.graph.clear()
        self.trajectory_view.set_replay([], "")
        from ..visuals import MachineTimeline

        params = self._host_params()
        self.machine_view.set_params(params)
        self.machine_view.set_timeline(MachineTimeline.rest(params))
        self.results.setPlainText("No run yet.")
        self.status_label.setText("STATUS: READY")
        self.refresh_vary_parameters()

    def refresh_vary_parameters(self) -> None:
        """Fill the vary dropdown from the current design's
        varyable parameters: name, value, min/max and unit, all
        derived from the design itself -- never invented. A
        parameter with no honest bound on a side leaves that side
        open in the entry box; the Worker and the app-side
        validator still enforce the real range."""
        from ..muse_stations import design_parameters_from_gantry

        try:
            template_data = getattr(
                self.host, "current_template_data", None
            )
            parameters = design_parameters_from_gantry(
                self._host_params(), template_data
            )
        except Exception:
            parameters = {}
        self._vary_parameters = dict(parameters)
        current = self.vary_combo.currentData()
        self.vary_combo.blockSignals(True)
        self.vary_combo.clear()
        for name, spec in parameters.items():
            unit = spec.get("unit") or ""
            label = f"{name} — {float(spec['value']):g} {unit}".rstrip()
            self.vary_combo.addItem(label, name)
        self.vary_combo.blockSignals(False)
        if current is not None:
            index = self.vary_combo.findData(current)
            if index >= 0:
                self.vary_combo.setCurrentIndex(index)
        self._on_vary_parameter_changed()

    def _on_vary_parameter_changed(self) -> None:
        """Bound the value entry by the chosen parameter's range
        and show the range in plain words."""
        name = self.vary_combo.currentData()
        spec = self._vary_parameters.get(name) if name else None
        if not isinstance(spec, dict):
            self.vary_spin.setRange(-1e9, 1e9)
            self.vary_spin.setValue(0.0)
            self.vary_note_label.setText("")
            # No parameter to vary: the button stays off rather
            # than offering a click that can only report that.
            self.vary_button.setEnabled(False)
            return
        minimum = spec.get("min")
        maximum = spec.get("max")
        self.vary_spin.setMinimum(
            float(minimum)
            if isinstance(minimum, (int, float))
            else -1e9
        )
        self.vary_spin.setMaximum(
            float(maximum)
            if isinstance(maximum, (int, float))
            else 1e9
        )
        self.vary_spin.setValue(float(spec["value"]))
        unit = spec.get("unit") or ""
        low = f"{minimum:g}" if isinstance(minimum, (int, float)) else "—"
        high = (
            f"{maximum:g}" if isinstance(maximum, (int, float)) else "—"
        )
        self.vary_note_label.setText(
            f"RANGE {low} – {high} {unit} — CURRENT "
            f"{float(spec['value']):g} {unit}".rstrip()
        )
        self.vary_button.setEnabled(True)

    def _on_apply_variation(self) -> None:
        if self.host is None:
            return
        runner = getattr(self.host, "run_vary", None)
        if callable(runner):
            runner()

    def selected_variation(self) -> tuple[str | None, float | None]:
        """The (parameter, value) the teacher chose, or
        (None, None) when no parameter is available."""
        name = self.vary_combo.currentData()
        if not name:
            return None, None
        return str(name), float(self.vary_spin.value())

    def show_message(self, text: str) -> None:
        self.graph.clear()
        self.results.setPlainText(text)
        self.status_label.setText(f"STATUS: {text}")

    def set_replay_available(self, available: bool) -> None:
        """The trajectory replay needs a recorded demonstration in
        the project; the host says when one exists."""
        self.replay_button.setEnabled(bool(available))

    def show_trajectory(self, result, replay) -> None:
        """The retargeted trajectory: the machine performing it in
        the machine view, the animation in the replay view (the
        same rendering Playback uses) and the fidelity report in
        the readout -- the numbers, not adjectives."""
        self.trajectory_view.set_replay(replay.points, replay.label)
        from ..visuals import MachineTimeline

        try:
            params = self._host_params()
            timeline = MachineTimeline.from_retarget_points(
                result.points, params
            )
            timeline.label = replay.label
            self.machine_view.set_params(params)
            self.machine_view.set_timeline(timeline)
            if motion_enabled() and self.isVisible():
                self.machine_view.play()
            else:
                self.machine_view.seek_fraction(0.3)
        except Exception:
            pass  # the readout below still carries the result
        lines = [
            "TRAJECTORY REPLAY — THE MACHINE FOLLOWS YOUR "
            "RECORDED DEMONSTRATION",
            result.timing_note,
            f"OF THE RECORDED PATH: {result.feasible_percent:.0f}% "
            "INSIDE THE MACHINE'S REACH "
            f"({result.clamped_points} OF {result.total_points} "
            "POINTS CLAMPED TO THE EDGE)",
            "PATH DEVIATION FROM CLAMPING: MEAN "
            f"{result.deviation_mean_mm:.1f} MM — MAX "
            f"{result.deviation_max_mm:.1f} MM",
            f"FASTEST MACHINE SPEED: {result.peak_speed_mm_s:.0f} "
            f"MM/S (SAFETY CAP {result.cap_mm_s:.0f} MM/S)",
        ]
        self.results.setPlainText("\n".join(lines))
        self.status_label.setText(
            "STATUS: TRAJECTORY REPLAY READY — "
            + result.timing_note
        )
        if motion_enabled() and self.isVisible():
            self._traj_progress = 0.0
            self.trajectory_view.set_progress(0.0)
            self._traj_timer.start()
        else:
            self.trajectory_view.set_progress(1.0)

    def _traj_tick(self) -> None:
        self._traj_progress += 0.025
        if self._traj_progress >= 1.0:
            self._traj_progress = 1.0
            self._traj_timer.stop()
        self.trajectory_view.set_progress(self._traj_progress)

    def show_outcome(self, outcome) -> None:
        # The machine performs the run's simulation track while
        # the graph below does the marking.
        replay = getattr(outcome, "replay", None)
        if replay is not None and len(getattr(replay, "points", [])) >= 2:
            from ..visuals import MachineTimeline

            try:
                params = self._host_params()
                timeline = MachineTimeline.from_sim_track(
                    replay.points, params
                )
                timeline.label = replay.label
                self.machine_view.set_params(params)
                self.machine_view.set_timeline(timeline)
                self.machine_view.seek_fraction(0.3)
            except Exception:
                pass
        points = [
            (float(r[outcome.x_key]), float(r[outcome.y_key]))
            for r in outcome.teacher_rows
        ]
        self.graph.set_data(
            points,
            float(outcome.teacher_fit["slope"]),
            float(outcome.teacher_fit["intercept"]),
        )
        if motion_enabled() and self.isVisible():
            self._anim_outcome = outcome
            self._anim_step = 0
            # set_data() leaves the graph at full progress: the
            # sweep must start from zero, or the fit line flashes
            # fully drawn and then jumps back to the left.
            self.graph.set_progress(0.0)
            self._anim_timer.start()
            self._render_outcome(outcome, 0.0)
        else:
            self._render_outcome(outcome, 1.0)

    def _anim_tick(self) -> None:
        if not motion_enabled():
            # Motion reduced mid-sweep: draw the final state at
            # once -- motion is consulted on every tick, as the
            # Playback sample's sweeps do.
            self._anim_timer.stop()
            self.graph.set_progress(1.0)
            self._render_outcome(self._anim_outcome, 1.0)
            return
        self._anim_step += 1
        fraction = min(1.0, self._anim_step / 22)  # ~0.9 s sweep
        eased = 1.0 - (1.0 - fraction) ** 3
        self.graph.set_progress(eased)
        self._render_outcome(self._anim_outcome, eased)
        if fraction >= 1.0:
            self._anim_timer.stop()
            self._render_outcome(self._anim_outcome, 1.0)

    def _render_outcome(self, outcome, fraction: float) -> None:
        sim = outcome.sim_fit
        teacher = outcome.teacher_fit
        lines = [
            f"GRAPH ........ {outcome.y_key} against {outcome.x_key}"
            " — line of best fit",
            f"SLOPE ........ {sim['slope'] * fraction:.3f}",
            "",
            f"RECOVERED CONSTANT ... {sim['recovered_value'] * fraction:.3f}",
            f"FROM THE READINGS .... {teacher['recovered_value']:.3f}",
            f"EXPECTED ............. {outcome.expected_value:.3f}",
            f"DIFFERENCE ........... {outcome.offset_percent:+.2f}%"
            f"   (allowed ±{outcome.band_percent:.1f}%)",
            "",
            "VERDICT ...... "
            + ("WITHIN TOLERANCE" if outcome.passed else "OUTSIDE TOLERANCE"),
            "",
            "SHAPE CHECKS . "
            + (
                "AGAINST YOUR RECORDED DEMONSTRATION"
                if getattr(outcome, "track_basis", "simulation")
                == "demonstration"
                else "SIMULATION ONLY — IMPORT A DEMONSTRATION TO "
                "CHECK AGAINST YOUR RECORDING"
            ),
            "CHECKS",
        ]
        if getattr(outcome, "engine", "") == "rk4-ode-fallback":
            lines.append("ENGINE ....... RK4 FALLBACK (MUJOCO UNAVAILABLE)")
        findings = outcome.report.findings if outcome.report else []
        if not findings:
            lines.append("  none — all clear")
        for finding in findings:
            lines.append(f"  • {finding.check_id}: {finding.detail}")
            if finding.diagnosis:
                lines.append(f"    → {finding.diagnosis}")
        self.results.setPlainText("\n".join(lines))
        self.status_label.setText(
            "STATUS: RUN COMPLETE — "
            + ("WITHIN TOLERANCE" if outcome.passed else "OUTSIDE TOLERANCE")
        )

    def show_adjust(self, result, scale: float) -> None:
        """Append the auto-adjust outcome under the run results."""
        lines = [
            "",
            "AUTO-ADJUST",
            f"  {result.message}",
            f"  LENGTH SCALE NOW ... {scale:.4f}",
        ]
        self.results.setPlainText(
            self.results.toPlainText() + "\n" + "\n".join(lines)
        )
        self.status_label.setText(
            "STATUS: ADJUSTED — WITHIN TOLERANCE"
            if result.fixed
            else "STATUS: NOT ADJUSTED — TEACHER REVIEW NEEDED"
        )
