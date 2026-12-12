"""Production-document export (Prince's virtual production spec,
2026-11-26 18:14): the whole virtual production as one
self-contained HTML document that shows the production itself.

The dossier is the paper twin of the app: the machine from every
side (rendered views + the taken-apart internals), what it does,
how it is coupled together step by step, its wiring and its
control panel, the full materials at every tier's prices, the
signed risk assessment, the checked controller code -- and, first
among the written sections, the mandatory specification: what the
machine is, what it does, its panel, wiring, materials and limits,
built from the same local data, with anything unknown stated as
missing rather than guessed. It sits
beside the signed ``.tmachine`` package in Deliver, and it is
gated exactly like it: :func:`export_production_document` runs
the sign-off gate FIRST, before a single image is rendered or a
byte is written -- a production document is how someone would
build the machine, so it does not leave without a teacher's
signature -- and the specification gate right after it.

Everything in it is generated from the same data the app runs
on (design parameters, the parts database, the assembly table,
the wiring/panel generators, the checked code bundle), so the
document cannot drift from the app it was exported from. No
external references: images are data URIs, drawings are inline
SVG, and the file works offline in any browser.
"""

from __future__ import annotations

import base64
import html
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from . import risk
from .assembly import AssemblyPlan, build_assembly_plan
from .bom import TIERS, Bom, BomLine, PartsDB
from .codegen import (
    QNX_FAULT_SCENARIOS,
    QNX_PRIORITY_TABLE,
    qnx_safety_parameters,
)
from .delivery import (
    CodeBundle,
    assert_specification_ready,
    design_parameters,
)
from .design import GantryParameters, PLATFORM_ID
from .manifest import manifest_from_design
from .models import SafetyLimits
from .risk import RiskAssessment
from .visuals import part_layout
from .wiring import (
    build_panel_layout,
    build_wiring_diagram,
    panel_svg,
    wiring_svg,
)

__all__ = [
    "build_dossier_html",
    "build_specification",
    "export_production_document",
    "machine_image_data_uris",
    "qnx_section_html",
    "specification_section_html",
]


def _qnx_limits_from_specification(specification) -> SafetyLimits | None:
    """The design's own speed cap, read from the specification's
    limits section -- the same value the spec table prints, so
    the QNX section and the spec table can never disagree about
    the cap. None when the specification carries no cap: the
    QNX section then falls back to the SafetyLimits default,
    exactly as the spec table does."""
    if not isinstance(specification, dict):
        return None
    limits = specification.get("limits")
    if not isinstance(limits, dict):
        return None
    cap = limits.get("max_tool_speed_mm_s")
    if cap is None:
        return None
    try:
        return SafetyLimits(max_tool_speed_mm_s=float(cap))
    except (TypeError, ValueError):
        return None


def qnx_section_html(
    params=None, limits=None, template_data=None
) -> str:
    """The QNX control-system section of the production document,
    for this machine and this practical.

    Truthful framing only, grounded in the qnx/ tree: two
    processes over native QNX message passing, the /dev/mimforge
    resource manager, the SCHED_FIFO priority table from the QNX
    entry points, and the three host-verified fault-injection
    scenarios with their latched stop reasons. The section is
    labelled host-verified, with the on-target QEMU evidence step
    pending the QNX SDP session; it claims no compile with qcc and
    no execution on QNX or under QEMU.

    ``params`` is the design the section is written for (kept so
    the section is built from the same design as the rest of the
    document); ``limits`` is the design's own safety limits -- the same
    cap the specification's LIMITS table prints, so the two
    never disagree (the builders read it from the specification
    they already built). ``template_data`` makes the timing
    paragraph per-practical: only the pendulum counts cycles
    (20 cycles, 2 optical-gate edges per cycle); every other
    practical says so explicitly, so no pendulum timing value
    ever appears on a titration, density or optics machine.
    """
    from .blueprint3d import practical_key_for_template

    key = None
    if isinstance(template_data, dict):
        key = practical_key_for_template(template_data)
    practical = (
        (template_data or {}).get("practical", {}) or {}
    )
    title = str(
        practical.get("title", "")
        or (template_data or {}).get("title", "")
        or "this machine"
    )
    safety = qnx_safety_parameters(limits)
    priority_rows = "".join(
        f"<tr><td>{_esc(name)}</td>"
        f'<td class="num">{prio}</td></tr>'
        for name, prio in QNX_PRIORITY_TABLE
    )
    fault_rows = "".join(
        f"<tr><td>{_esc(scenario)}</td><td>{_esc(reason)}</td></tr>"
        for scenario, reason in QNX_FAULT_SCENARIOS
    )
    if key == "pendulum":
        timing_paragraph = (
            f"<p><b>For this practical — {_esc(title)}.</b> The "
            "controller configuration counts cycles: 20 cycles, "
            "2 optical-gate edges per cycle, a minimum edge "
            "interval of 100 ms and a 5 s watchdog. This is the "
            "only practical that counts cycles; the timing values "
            "belong to the pendulum's optical-gate timing, not to "
            "the machine in general.</p>"
        )
    elif key is not None:
        timing_paragraph = (
            f"<p><b>For this practical — {_esc(title)}.</b> The "
            "controller configuration carries no cycle counting: "
            "this practical has no repeated-cycle measurement, so "
            "there are no target_cycles or edges_per_cycle values "
            "in its configuration. The controller runs the motion "
            "and the monitor watches the envelope and the "
            "heartbeat. (The pendulum's 20-cycle / 2-edge values "
            "belong to the pendulum alone and are not copied "
            "here.)</p>"
        )
    else:
        timing_paragraph = (
            "<p><b>For this machine.</b> The controller "
            "configuration carries no cycle counting: no "
            "practical-specific timing is claimed for a machine "
            "whose practical is not one of the known seven.</p>"
        )
    return f"""
<h2>QNX CONTROL SYSTEM — HOST-VERIFIED, ON-TARGET PENDING</h2>
<p><b>Status: host-verified.</b> The on-target QEMU evidence step
is <b>PENDING the QNX SDP 8.0 session</b>. The QNX target files are
written against the QNX 8.0 API; they have not been compiled with
qcc and have not been executed on QNX or under QEMU.</p>
<p>Mimforge Studio designs the machine; QNX runs it. The control
system for this machine is two processes over native QNX message
passing (MsgSend / MsgReceive / MsgReply, heartbeats as pulses):
a machine controller process that runs the machine, and an
independent safety-monitor process that never moves anything. The
monitor holds the speed cap ({safety['speed_cap_mm_s']:.0f} mm/s)
and the stop authority: it validates every motion command
(MOTION_START before motion, heartbeat pulses during it,
MOTION_END after it), supervises the controller heartbeat
(interval {safety['heartbeat_interval_ms']} ms, deadline
{safety['heartbeat_deadline_ms']} ms — 3x the declared interval),
and latches a stop on its own. The first stop reason wins; only a
deliberate RESET clears the latch. That cap is the design's own
safety limit — the same value the specification's LIMITS table
prints, one source of truth, not two numbers.</p>
{timing_paragraph}
<p>Two brains, one cap. The Python safety kernel and the QNX
monitor enforce the same speed cap, but they differ in what
happens after: the Python kernel clamps an over-cap speed to
the cap, runs the motion at the cap, and logs the clamp; the
QNX monitor rejects the command outright and latches ENVELOPE,
stopping the machine until a deliberate RESET. (A force over
its cap is refused and latched by the Python kernel too.)
Neither brain can move the machine past the cap; the QNX one
treats an over-cap command as a fault, not a rounding error.</p>
<p>The controller also registers the resource manager
<b>/dev/mimforge</b>: operators set a target, read the state
snapshot, or trigger a stop with devctl() commands (SET_TARGET,
GET_STATE, TRIGGER_STOP). A devctl stop stops the local machine
and notifies the monitor, so both halves latch together. Target
setting validates against the same cap — defence in depth.</p>
<h3>SCHEDULING — SCHED_FIFO PRIORITIES</h3>
<table><thead><tr><th>ROLE</th><th class="num">PRIORITY</th></tr></thead>
<tbody>{priority_rows}</tbody></table>
<p class="meta">The safety authority (60) runs strictly above the
heartbeat thread (51) and the control thread (50), so it can
preempt the thing it supervises at any moment.</p>
<h3>FAULT INJECTION — HOST-VERIFIED RESULTS</h3>
<p>Host verification: 220 checks, 0 failures (93 timing + 127
safety), including fault injection between two real host
processes over the host transport:</p>
<table><thead><tr><th>SCENARIO</th><th>LATCHED STOP REASON</th></tr></thead>
<tbody>{fault_rows}</tbody></table>
<p class="meta">The signed package carries this machine's full
QNX control system: controller configuration, independent
safety-monitor configuration, the safety-protocol definitions,
and the QEMU build/run instructions that follow the Makefile.qnx
route (QNX SDP 8.0, x86_64 QEMU target).</p>
"""


def _esc(text) -> str:
    return html.escape(str(text), quote=True)


def _money(value: float) -> str:
    return f"₦{value:,.0f}"


#: The exact label every generated (built-from-video) practical
#: carries, in every section that describes it. The same words
#: :data:`mimforge.generated_practical.GENERATED_LABEL` stamps on
#: the template data; stated here so the document builders do not
#: import the station clients to render a heading.
GENERATED_LABEL = (
    "BUILT FROM THIS VIDEO — GENERATED PRACTICAL, TEACHER TO CONFIRM"
)


def is_generated_template(template_data: Any) -> bool:
    """Whether this template data is a generated practical: the
    generated metadata / ``generated-*`` id
    (:func:`mimforge.design.is_generated_template`), or a
    teacher-confirm verification mode -- the same marks the
    worked-example builder reads, so a generated practical can
    never render as a verified library one because one mark was
    lost in transit."""
    if not isinstance(template_data, dict):
        return False
    from .design import is_generated_template as _is_generated

    if _is_generated(template_data):
        return True
    spec = template_data.get("observation_spec") or {}
    return (
        isinstance(spec, dict)
        and spec.get("verification_mode") == "teacher_confirm"
    )


def generated_label(template_data: Any) -> str:
    """The exact generated-practical label for this template, or
    "" for a library practical."""
    return GENERATED_LABEL if is_generated_template(template_data) else ""


# ------------------------------------------------------------ machine views

_PART_COLOURS = [
    "#6b7580", "#7d8791", "#0094a8", "#8a929a", "#8a929a",
    "#00b3c8", "#bf993f", "#d94d33", "#9aa3ab",
]


def robot_outline_svg(params: GantryParameters) -> str:
    """The robot teacher as a dimensioned front drawing, from the
    shared outline geometry (``visuals.robot_outline``) -- the
    same figure the app draws, in the document's own medium."""
    from .visuals import robot_layout, robot_outline, robot_state_default

    layout = robot_layout(params)
    outline = robot_outline(layout, robot_state_default(params))
    width, height = 300.0, 400.0
    xs = [r[0] - r[2] / 2 for r in outline["rects"]]
    xs += [r[0] + r[2] / 2 for r in outline["rects"]]
    xs += [outline["station_x_m"] - 0.10, outline["station_x_m"] + 0.16]
    # The part labels sit beside their parts, so the viewBox
    # widens to hold them instead of clipping them: a "start"
    # label extends right of its anchor, an "end" label left.
    for _text, text_x, _z, anchor in outline["labels"]:
        span = 0.02 * len(_text) + 0.02
        xs.append(text_x + span if anchor == "start" else text_x - span)
    min_x, max_x = min(xs) - 0.03, max(xs) + 0.03
    min_y, max_y = -0.03, layout.height_m + 0.03
    scale = min(width / (max_x - min_x), height / (max_y - min_y))

    def px(v: float) -> float:
        return (v - min_x) * scale

    def py(v: float) -> float:
        return height - (v - min_y) * scale

    out = [
        f'<svg width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="0 0 {width:.0f} {height:.0f}">',
        f'<rect x="0" y="0" width="{width:.0f}" height="{height:.0f}" fill="#101216"/>',
    ]
    for cx, cz, w, h, _kind in outline["rects"]:
        out.append(
            f'<rect x="{px(cx - w / 2):.1f}" y="{py(cz + h / 2):.1f}" '
            f'width="{max(w * scale, 2):.1f}" height="{max(h * scale, 2):.1f}" '
            f'fill="none" stroke="#8a929a" stroke-width="1.6"/>'
        )
    # The battery and the stabiliser pads, in their own
    # colours: the battery green, the pads dark -- the figure
    # shows the machine's power and its working support, not
    # just its silhouette.
    bx, bz, bw, bh = outline["battery"]
    out.append(
        f'<rect x="{px(bx - bw / 2):.1f}" y="{py(bz + bh / 2):.1f}" '
        f'width="{max(bw * scale, 2):.1f}" height="{max(bh * scale, 2):.1f}" '
        f'fill="#2e7d32" stroke="#2e7d32" stroke-width="1"/>'
    )
    for pcx, pcz, pw, ph in outline["pads"]:
        out.append(
            f'<rect x="{px(pcx - pw / 2):.1f}" y="{py(pcz + ph / 2):.1f}" '
            f'width="{max(pw * scale, 2):.1f}" height="{max(ph * scale, 2):.1f}" '
            f'fill="none" stroke="#8a929a" stroke-width="1.6"/>'
        )
    vx, vz, vw, vh = outline["visor"]
    out.append(
        f'<rect x="{px(vx - vw / 2):.1f}" y="{py(vz + vh / 2):.1f}" '
        f'width="{max(vw * scale, 2):.1f}" height="{max(vh * scale, 2):.1f}" '
        f'fill="#00E5FF"/>'
    )
    for cx, cz, r, kind in outline["circles"]:
        if kind in ("eye", "chest_light"):
            out.append(
                f'<circle cx="{px(cx):.1f}" cy="{py(cz):.1f}" '
                f'r="{max(r * scale, 1.5):.1f}" fill="#00E5FF"/>'
            )
        else:
            out.append(
                f'<circle cx="{px(cx):.1f}" cy="{py(cz):.1f}" '
                f'r="{max(r * scale, 1.5):.1f}" fill="none" '
                f'stroke="#00E5FF" stroke-width="1.6"/>'
            )
    arm = outline["arm"]
    # The arm as thick segments at its own radii, not a 2 px
    # line: the upper arm and forearm drawn as wide as the
    # machine's own arm is, with the joint line still visible
    # through them.
    for x1, z1, x2, z2, radius in outline["arm_segments"]:
        out.append(
            f'<line x1="{px(x1):.1f}" y1="{py(z1):.1f}" '
            f'x2="{px(x2):.1f}" y2="{py(z2):.1f}" stroke="#8a929a" '
            f'stroke-width="{max(2 * radius * scale, 2):.1f}" '
            f'stroke-linecap="round"/>'
        )
    points = " ".join(f"{px(x):.1f},{py(z):.1f}" for x, z in arm)
    out.append(
        f'<polyline points="{points}" fill="none" stroke="#00E5FF" '
        f'stroke-width="2"/>'
    )
    # The rest arm, parked at the torso's side, and the servo
    # housings on their joints.
    rest_points = " ".join(
        f"{px(x):.1f},{py(z):.1f}" for x, z in outline["rest_arm"]
    )
    out.append(
        f'<polyline points="{rest_points}" fill="none" stroke="#4a5158" '
        f'stroke-width="2"/>'
    )
    for scx, scz, size, _kind in outline["servo_rects"]:
        out.append(
            f'<rect x="{px(scx - size / 2):.1f}" y="{py(scz + size / 2):.1f}" '
            f'width="{max(size * scale, 2):.1f}" '
            f'height="{max(size * scale, 2):.1f}" fill="#4a5158" '
            f'stroke="#4a5158" stroke-width="1"/>'
        )
    # The servo leads: the run from the controller to the
    # shoulder and the run clipped alongside the arm.
    for run in outline["cable"]:
        cable_points = " ".join(
            f"{px(x):.1f},{py(z):.1f}" for x, z in run
        )
        out.append(
            f'<polyline points="{cable_points}" fill="none" stroke="#6b7580" '
            f'stroke-width="1.5"/>'
        )
    for (x1, z1), (x2, z2) in outline["gripper"]:
        out.append(
            f'<line x1="{px(x1):.1f}" y1="{py(z1):.1f}" x2="{px(x2):.1f}" '
            f'y2="{py(z2):.1f}" stroke="#d94d33" stroke-width="2"/>'
        )
    for text, tx, tz, anchor in outline["labels"]:
        out.append(
            f'<text x="{px(tx):.1f}" y="{py(tz):.1f}" '
            f'fill="#7A838D" font-size="9" text-anchor="{anchor}">'
            f'{_esc(text)}</text>'
        )
    dim_x = px(outline["station_x_m"] + 0.13)
    out.append(
        f'<line x1="{dim_x:.1f}" y1="{py(0):.1f}" x2="{dim_x:.1f}" '
        f'y2="{py(layout.height_m):.1f}" stroke="#7A838D" stroke-width="1"/>'
    )
    out.append(
        f'<text x="{dim_x + 6:.1f}" y="{py(layout.height_m / 2):.1f}" '
        f'fill="#7A838D" font-size="11">'
        f'ROBOT {layout.height_m * 1000.0:.0f} mm</text>'
    )
    out.append(
        '<text x="8" y="16" fill="#7A838D" font-size="11">'
        "ROBOT TEACHER — FRONT, AS DESIGNED</text>"
    )
    out.append("</svg>")
    return "\n".join(out)


def _projection_svg(
    params: GantryParameters,
    projection: str,
    apparatus=None,
    *,
    include_suspended_load: bool = True,
) -> str:
    """One orthographic drawing of the assembled machine from
    the design's own part placements -- the fallback when no GL
    renderer exists, and honest drafting either way.

    ``apparatus`` is the practical's own apparatus (the
    resolved list from :mod:`mimforge.blueprint3d`): in the
    front elevation it is drawn in place, labelled by name,
    so the drawing shows the spring, the rule, the burette
    and the cell -- not just the gantry. Other elevations
    draw the machine alone.

    ``include_suspended_load`` is False for a machine whose
    practical hangs no suspended load: the spool drum and
    release gate leave the drawing with the CAD parts. True
    (the default) keeps the pendulum drawing exactly as
    before."""
    parts = part_layout(params, include_suspended_load=include_suspended_load)
    axis = {"front": (0, 2), "side": (1, 2), "top": (0, 1)}[projection]
    width, height = 560.0, 400.0
    xs, ys = [], []
    for pl in parts:
        c, s = pl.center_mm, pl.size_mm
        xs += [c[axis[0]] - s[axis[0]] / 2, c[axis[0]] + s[axis[0]] / 2]
        ys += [c[axis[1]] - s[axis[1]] / 2, c[axis[1]] + s[axis[1]] / 2]
    front_apparatus = []
    if projection == "front" and isinstance(apparatus, (list, tuple)):
        for part in apparatus:
            if not isinstance(part, dict):
                continue
            size = part.get("size_mm")
            position = part.get("position_mm")
            name = part.get("name")
            if (
                not isinstance(name, str) or not name.strip()
                or not isinstance(size, (list, tuple)) or len(size) != 3
                or not isinstance(position, (list, tuple))
                or len(position) != 3
                or not all(
                    isinstance(v, (int, float)) for v in list(size) + list(position)
                )
                # A diagonal derived segment (the optics ray
                # lines) cannot be drawn as an axis-aligned rect.
                or (part.get("from_mm") is not None
                    and part.get("to_mm") is not None)
            ):
                continue
            front_apparatus.append((str(name), tuple(position), tuple(size)))
            xs += [
                position[axis[0]] - size[axis[0]] / 2,
                position[axis[0]] + size[axis[0]] / 2,
            ]
            ys += [
                position[axis[1]] - size[axis[1]] / 2,
                position[axis[1]] + size[axis[1]] / 2,
            ]
    if projection in ("front", "side"):
        # The robot teacher stands in the front and side
        # drawings too, at its station beside the bench -- the
        # front plane from the shared outline, the side from
        # its profile, so the rest arm and the pads show where
        # they actually are. Its extents join the scale
        # computation, or the pads would be drawn past the
        # sheet's edge.
        from .visuals import (
            robot_layout,
            robot_outline,
            robot_state_default,
        )

        robot_outline_ = robot_outline(
            robot_layout(params), robot_state_default(params),
            plane=projection,
        )
        for cx, cz, w, h, _kind in robot_outline_["rects"]:
            xs += [(cx - w / 2) * 1000.0, (cx + w / 2) * 1000.0]
            ys += [(cz - h / 2) * 1000.0, (cz + h / 2) * 1000.0]
        for pcx, pcz, pw, ph in robot_outline_["pads"]:
            xs += [(pcx - pw / 2) * 1000.0, (pcx + pw / 2) * 1000.0]
            ys += [(pcz - ph / 2) * 1000.0, (pcz + ph / 2) * 1000.0]
        bx, bz, bw, bh = robot_outline_["battery"]
        xs += [(bx - bw / 2) * 1000.0, (bx + bw / 2) * 1000.0]
        ys += [(bz - bh / 2) * 1000.0, (bz + bh / 2) * 1000.0]
        for hx_, hz_ in (
            list(robot_outline_["arm"]) + list(robot_outline_["rest_arm"])
        ):
            xs.append(hx_ * 1000.0)
            ys.append(hz_ * 1000.0)
        for (x1, z1), (x2, z2) in robot_outline_["gripper"]:
            xs += [x1 * 1000.0, x2 * 1000.0]
            ys += [z1 * 1000.0, z2 * 1000.0]
    min_x, max_x = min(xs) - 30, max(xs) + 30
    min_y, max_y = min(ys) - 30, max(ys) + 30
    scale = min(width / (max_x - min_x), height / (max_y - min_y))

    def px(v: float) -> float:
        return (v - min_x) * scale

    def py(v: float) -> float:
        return height - (v - min_y) * scale

    out = [
        f'<svg width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="0 0 {width:.0f} {height:.0f}">',
        f'<rect x="0" y="0" width="{width:.0f}" height="{height:.0f}" fill="#101216"/>',
    ]
    for i, pl in enumerate(parts):
        c, s = pl.center_mm, pl.size_mm
        x0, y0 = px(c[axis[0]] - s[axis[0]] / 2), py(c[axis[1]] + s[axis[1]] / 2)
        out.append(
            f'<rect x="{x0:.1f}" y="{y0:.1f}" '
            f'width="{max(s[axis[0]] * scale, 2):.1f}" '
            f'height="{max(s[axis[1]] * scale, 2):.1f}" fill="none" '
            f'stroke="{_PART_COLOURS[i % len(_PART_COLOURS)]}" stroke-width="1.6"/>'
        )
    # The practical's own apparatus, drawn in place in the
    # front elevation and labelled by name -- the spring, the
    # rule, the burette, the cell -- so the drawing shows the
    # machine doing its practical, not the bare gantry.
    for name, position, size in front_apparatus:
        x0 = px(position[axis[0]] - size[axis[0]] / 2)
        y0 = py(position[axis[1]] + size[axis[1]] / 2)
        out.append(
            f'<rect x="{x0:.1f}" y="{y0:.1f}" '
            f'width="{max(size[axis[0]] * scale, 2):.1f}" '
            f'height="{max(size[axis[1]] * scale, 2):.1f}" fill="none" '
            'stroke="#00E5FF" stroke-width="1.6"/>'
        )
        out.append(
            f'<text x="{x0 + 4:.1f}" y="{y0 + 12:.1f}" '
            'fill="#00E5FF" font-size="10">'
            f'{_esc(name.upper())}</text>'
        )
    if projection in ("front", "side"):
        # The robot teacher, from the shared outline in this
        # plane: body rectangles, battery and pads, the arm as
        # thick segments with its joint line, the rest arm, the
        # servo housings and the gripper -- the same figure the
        # dossier's robot drawing shows, at the sheet's scale.
        outline = robot_outline_
        for cx, cz, w, h, _kind in outline["rects"]:
            out.append(
                f'<rect x="{px(cx * 1000.0 - w * 500.0):.1f}" '
                f'y="{py(cz * 1000.0 + h * 500.0):.1f}" '
                f'width="{max(w * 1000.0 * scale, 2):.1f}" '
                f'height="{max(h * 1000.0 * scale, 2):.1f}" fill="none" '
                f'stroke="#8a929a" stroke-width="1.6"/>'
            )
        bx, bz, bw, bh = outline["battery"]
        out.append(
            f'<rect x="{px(bx * 1000.0 - bw * 500.0):.1f}" '
            f'y="{py(bz * 1000.0 + bh * 500.0):.1f}" '
            f'width="{max(bw * 1000.0 * scale, 2):.1f}" '
            f'height="{max(bh * 1000.0 * scale, 2):.1f}" fill="#2e7d32" '
            f'stroke="#2e7d32" stroke-width="1"/>'
        )
        for pcx, pcz, pw, ph in outline["pads"]:
            out.append(
                f'<rect x="{px(pcx * 1000.0 - pw * 500.0):.1f}" '
                f'y="{py(pcz * 1000.0 + ph * 500.0):.1f}" '
                f'width="{max(pw * 1000.0 * scale, 2):.1f}" '
                f'height="{max(ph * 1000.0 * scale, 2):.1f}" fill="none" '
                f'stroke="#8a929a" stroke-width="1.6"/>'
            )
        for x1, z1, x2, z2, radius in outline["arm_segments"]:
            out.append(
                f'<line x1="{px(x1 * 1000.0):.1f}" y1="{py(z1 * 1000.0):.1f}" '
                f'x2="{px(x2 * 1000.0):.1f}" y2="{py(z2 * 1000.0):.1f}" '
                f'stroke="#8a929a" '
                f'stroke-width="{max(2 * radius * 1000.0 * scale, 2):.1f}" '
                f'stroke-linecap="round"/>'
            )
        points = " ".join(
            f"{px(x * 1000.0):.1f},{py(z * 1000.0):.1f}"
            for x, z in outline["arm"]
        )
        out.append(
            f'<polyline points="{points}" fill="none" stroke="#00E5FF" '
            f'stroke-width="2"/>'
        )
        rest_points = " ".join(
            f"{px(x * 1000.0):.1f},{py(z * 1000.0):.1f}"
            for x, z in outline["rest_arm"]
        )
        out.append(
            f'<polyline points="{rest_points}" fill="none" stroke="#4a5158" '
            f'stroke-width="2"/>'
        )
        for scx, scz, size, _kind in outline["servo_rects"]:
            out.append(
                f'<rect x="{px(scx * 1000.0 - size * 500.0):.1f}" '
                f'y="{py(scz * 1000.0 + size * 500.0):.1f}" '
                f'width="{max(size * 1000.0 * scale, 2):.1f}" '
                f'height="{max(size * 1000.0 * scale, 2):.1f}" '
                f'fill="#4a5158" stroke="#4a5158" stroke-width="1"/>'
            )
        for run in outline["cable"]:
            cable_points = " ".join(
                f"{px(x * 1000.0):.1f},{py(z * 1000.0):.1f}"
                for x, z in run
            )
            out.append(
                f'<polyline points="{cable_points}" fill="none" '
                f'stroke="#6b7580" stroke-width="1.5"/>'
            )
        for (x1, z1), (x2, z2) in outline["gripper"]:
            out.append(
                f'<line x1="{px(x1 * 1000.0):.1f}" y1="{py(z1 * 1000.0):.1f}" '
                f'x2="{px(x2 * 1000.0):.1f}" y2="{py(z2 * 1000.0):.1f}" '
                f'stroke="#d94d33" stroke-width="2"/>'
            )
    out.append(
        f'<text x="8" y="16" fill="#7A838D" font-size="11">'
        f'{_esc(projection.upper())} VIEW — AS DESIGNED</text>'
    )
    out.append("</svg>")
    return "\n".join(out)


def _internals_svg(
    params: GantryParameters, apparatus=None, end_effector=None,
    *, include_suspended_load: bool = True,
) -> str:
    """The machine taken apart: exploded placements, labelled --
    the dossier form of the app's INTERNALS view.

    ``end_effector`` is the fitted hardware's own: a servo
    gate or a clamp leaves the spool drum and release gate
    out, exactly as the CAD does. ``apparatus`` is the
    practical's own apparatus (the resolved list from
    :mod:`mimforge.blueprint3d`): it is listed with the
    machine's parts -- the materials list names it, so the
    internals view draws it -- at its working place, since
    apparatus is fitted to the bench, not exploded apart.

    ``include_suspended_load`` is False for a machine whose
    practical hangs no suspended load: the spool drum and
    release gate leave the drawing with the CAD parts. True
    (the default) keeps the pendulum drawing exactly as
    before."""
    parts = part_layout(
        params, end_effector=end_effector,
        include_suspended_load=include_suspended_load,
    )
    width, height = 860.0, 520.0
    label_w = 250.0
    # (name, centre, size) for every drawn item: the exploded
    # machine parts, then the apparatus at its working place,
    # then the robot teacher's own internals -- deck, battery,
    # drive motors, pedestal, torso, controller and the joint
    # servos -- at their working places, so the internals view
    # shows the machine that moves the apparatus, not only the
    # gantry. The robot's arm segments and prongs are left
    # out: they move with the demo, and the internals view is
    # the machine at rest.
    items: list[tuple[str, tuple, tuple]] = [
        (pl.name, pl.exploded_center_mm, pl.size_mm) for pl in parts
    ]
    if isinstance(apparatus, (list, tuple)):
        for part in apparatus:
            if not isinstance(part, dict):
                continue
            size = part.get("size_mm")
            position = part.get("position_mm")
            name = part.get("name")
            if (
                not isinstance(name, str) or not name.strip()
                or not isinstance(size, (list, tuple)) or len(size) != 3
                or not isinstance(position, (list, tuple))
                or len(position) != 3
                or not all(
                    isinstance(v, (int, float))
                    for v in list(size) + list(position)
                )
                # A diagonal derived segment (the optics ray
                # lines) cannot be drawn as an axis-aligned rect:
                # it would read as a solid bar on the paper.
                # The axis-aligned derived details (tap, meniscus,
                # water surfaces, pin heads) draw normally.
                or (part.get("from_mm") is not None
                    and part.get("to_mm") is not None)
            ):
                continue
            items.append(
                (str(name), tuple(position), tuple(size))
            )
    from .robot_model import robot_parts_3d
    from .visuals import (
        robot_layout,
        robot_state_default,
    )

    _robot_internals = (
        "Base deck", "Battery",
        "Drive motor, left", "Drive motor, right",
        "Pedestal column", "Torso", "Robot controller",
        "Shoulder servo", "Elbow servo", "Wrist servo",
        "Gripper servo", "Head",
    )
    for part in robot_parts_3d(
        robot_layout(params), robot_state_default(params)
    ):
        bare = str(part.get("name", "")).removeprefix("Robot — ")
        if bare not in _robot_internals:
            continue
        size = part.get("size_mm")
        position = part.get("position_mm")
        if (
            not isinstance(size, (list, tuple)) or len(size) != 3
            or not isinstance(position, (list, tuple))
            or len(position) != 3
            or not all(
                isinstance(v, (int, float))
                for v in list(size) + list(position)
            )
        ):
            continue
        # The drawn size is the X-by-Z extent, not the raw
        # size tuple: a cylinder's size is (diameter,
        # diameter, length), and its length runs along its
        # axis -- a drive motor on the Y axis is as tall as
        # its diameter, not as short as its length.
        if part.get("shape") == "cylinder" and part.get("axis"):
            diameter, _d, length = (float(v) for v in size)
            ax, _ay, az = (float(v) for v in part["axis"])
            x_extent = (
                diameter * math.sqrt(max(0.0, 1.0 - ax * ax))
                + length * abs(ax)
            )
            z_extent = (
                diameter * math.sqrt(max(0.0, 1.0 - az * az))
                + length * abs(az)
            )
            size = (x_extent, float(size[1]), z_extent)
        # The label reads "ROBOT — <name>": the controller's
        # own name already starts with "Robot", so it keeps
        # just that instead of doubling the prefix.
        label_name = (
            bare if bare.startswith("Robot")
            else f"Robot — {bare}"
        )
        items.append(
            (label_name, tuple(position), tuple(size))
        )
    xs = [c[0] - s[0] / 2 for _n, c, s in items]
    xs += [c[0] + s[0] / 2 for _n, c, s in items]
    zs = [c[2] - s[2] / 2 for _n, c, s in items]
    zs += [c[2] + s[2] / 2 for _n, c, s in items]
    min_x, max_x = min(xs) - 40, max(xs) + 40
    min_z, max_z = min(zs) - 40, max(zs) + 40
    scale = min(
        (width - label_w) / (max_x - min_x), height / (max_z - min_z)
    )

    def px(v: float) -> float:
        return (v - min_x) * scale

    def py(v: float) -> float:
        return height - (v - min_z) * scale

    out = [
        f'<svg width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="0 0 {width:.0f} {height:.0f}">',
        f'<rect x="0" y="0" width="{width:.0f}" height="{height:.0f}" fill="#101216"/>',
        '<text x="8" y="16" fill="#7A838D" font-size="11">'
        "INTERNALS — PARTS SEPARATED, AS DESIGNED</text>",
    ]
    for i, (name, centre, size) in enumerate(items):
        cx, _cy, cz = centre
        sw, _sd, sh = size
        x0, y0 = px(cx - sw / 2), py(cz + sh / 2)
        colour = _PART_COLOURS[i % len(_PART_COLOURS)]
        out.append(
            f'<rect x="{x0:.1f}" y="{y0:.1f}" '
            f'width="{max(sw * scale, 2):.1f}" '
            f'height="{max(sh * scale, 2):.1f}" fill="none" '
            f'stroke="{colour}" stroke-width="1.6"/>'
        )
    # The labels, in a column to the right of the drawing:
    # one row each, sorted top to bottom by the part's own
    # height, staggered so no two rows share a line, clamped
    # inside the canvas -- two parts at the same height used
    # to print on top of each other ("07 UPRIGHT BRACKET"
    # over "11 SLOTTED MASSES"), and the foot's label ran off
    # the bottom. Each label carries a leader line back to
    # its part's right edge, in the part's colour.
    label_x = px(max_x) + 10
    row_gap = 13.0
    rows = sorted(
        ((py(centre[2]), i, name) for i, (name, centre, _s) in enumerate(items)),
        key=lambda row: row[0],
    )
    placed: list[float] = []
    for natural_y, _i, _name in rows:
        y = natural_y + 4.0
        if placed:
            y = max(y, placed[-1] + row_gap)
        placed.append(y)
    if placed and placed[-1] > height - 8:
        shift = placed[-1] - (height - 8)
        placed = [max(20.0, y - shift) for y in placed]
    placed_y = {
        i: y for (_natural, i, _name), y in zip(rows, placed)
    }
    for i, (name, centre, size) in enumerate(items):
        cx, _cy, cz = centre
        sw, _sd, _sh = size
        colour = _PART_COLOURS[i % len(_PART_COLOURS)]
        label_y = placed_y[i]
        out.append(
            f'<line x1="{px(cx + sw / 2):.1f}" y1="{py(cz):.1f}" '
            f'x2="{label_x - 4:.1f}" y2="{label_y - 3:.1f}" '
            f'stroke="{colour}" stroke-width="0.8"/>'
        )
        out.append(
            f'<text x="{label_x:.1f}" y="{label_y:.1f}" '
            f'fill="#D7DDE3" font-size="11">'
            f'{i + 1:02d} {_esc(name.upper())}</text>'
        )
    out.append("</svg>")
    return "\n".join(out)


def _svg_uri(svg: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(
        svg.encode("utf-8")
    ).decode("ascii")


def _svg_png_uri(svg: str) -> str | None:
    """One SVG drawing rasterized to a PNG data URI, or None.

    Phone browsers and in-app viewers commonly refuse SVG data
    URIs in ``<img>`` tags (the picture shows as broken) while
    rendering PNG data URIs without trouble, so the drawing
    sheet's pictures are rasterized with Qt's SVG renderer --
    the same drawing, as pixels. Returns None when no Qt GUI
    application can serve this process (no running application
    and no loadable platform plugin), leaving the caller its
    SVG fallback. Never raises.
    """
    try:
        from PySide6.QtCore import QByteArray, QBuffer, QIODevice
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtSvg import QSvgRenderer
        from PySide6.QtWidgets import QApplication
    except Exception:
        return None
    try:
        app = QApplication.instance()
        if app is None:
            # Creating the application object is only attempted
            # where a platform plugin can actually load: an
            # explicit Qt platform, a display server, or a
            # native desktop platform. Anywhere else Qt would
            # abort the process instead of failing cleanly.
            if not (
                os.environ.get("QT_QPA_PLATFORM")
                or os.environ.get("DISPLAY")
                or os.environ.get("WAYLAND_DISPLAY")
                or sys.platform.startswith("win")
                or sys.platform == "darwin"
            ):
                return None
            app = QApplication([])
        renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        if not renderer.isValid():
            return None
        size = renderer.defaultSize()
        if size.isEmpty():
            return None
        image = QImage(size, QImage.Format.Format_ARGB32)
        # The drawings paint their own #101216 ground; the fill
        # only covers any edge the drawing leaves unpainted.
        image.fill(0xFF101216)
        painter = QPainter(image)
        renderer.render(painter)
        painter.end()
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            return None
        return "data:image/png;base64," + base64.b64encode(
            bytes(buffer.data())
        ).decode("ascii")
    except Exception:
        return None


def _drawing_uri(svg: str) -> str:
    """A drawing-sheet picture as an embeddable data URI: the
    drawing rasterized to PNG when Qt can serve this process,
    the SVG data URI where it cannot."""
    return _svg_png_uri(svg) or _svg_uri(svg)


def machine_image_data_uris(
    params: GantryParameters,
    *,
    use_renderer: bool = True,
    apparatus_parts=None,
    end_effector: str | None = None,
    include_suspended_load: bool = True,
) -> dict[str, str]:
    """The machine from every side, as embeddable data URIs:
    front / side / top rendered by the Stage 1 machine renderer
    when a GL backend exists, drafting projections from the
    design's placements when it does not; internals always the
    exploded drawing. The drawings reach the document as PNG
    pictures (rasterized from the same SVGs) because phone and
    in-app viewers refuse SVG data URIs in ``<img>`` tags; the
    SVG form remains only where Qt cannot rasterize in this
    process. Never raises -- a dossier without a working
    renderer still shows the whole machine.

    ``apparatus_parts`` is the practical's own apparatus (the
    resolved list from :mod:`mimforge.blueprint3d`): the
    renders and the drawings show it in place, so the drawing
    sheet carries the spring, the rule, the burette and the
    cell. ``end_effector`` is the fitted hardware's own: a
    servo gate or a clamp leaves the spool drum and release
    gate out of the internals drawing, exactly as the CAD
    does.

    ``include_suspended_load`` is False for a machine whose
    practical hangs no suspended load: the renders and the
    drawings lose the suspension line and its load and the
    spool drum and release gate that work them, so a Hooke
    front view shows the spring and the masses, not a
    pendulum bob on a string beside them. True (the default)
    keeps the pendulum pictures exactly as before."""
    images: dict[str, str] = {}
    rendered = False
    if use_renderer:
        try:
            from . import visuals

            if visuals.renderer_available():
                renderer = visuals.MachineRenderer(
                    params, width=640, height=480,
                    apparatus=apparatus_parts,
                    include_suspended_load=include_suspended_load,
                )
                try:
                    timeline = visuals.MachineTimeline.rest(params)
                    state = timeline.state_at(0.0)
                    # At rest the robot holds the load at its
                    # gate -- the dossier's pictures show the
                    # teaching machine whole: apparatus + robot.
                    robot = timeline.robot_state_at(0.0)
                    import cv2

                    for view in ("front", "side", "top"):
                        frame = renderer.render(state, view, robot)
                        ok, buf = cv2.imencode(
                            ".png",
                            cv2.cvtColor(frame, cv2.COLOR_RGB2BGR),
                        )
                        if not ok:
                            raise ValueError("PNG encode failed")
                        images[view] = (
                            "data:image/png;base64,"
                            + base64.b64encode(buf.tobytes()).decode("ascii")
                        )
                    rendered = True
                finally:
                    renderer.close()
        except Exception:
            rendered = False
            images = {}
    if not rendered:
        for view in ("front", "side", "top"):
            images[view] = _drawing_uri(
                _projection_svg(
                    params, view, apparatus=apparatus_parts,
                    include_suspended_load=include_suspended_load,
                )
            )
    images["internals"] = _drawing_uri(
        _internals_svg(
            params,
            apparatus=apparatus_parts,
            end_effector=end_effector,
            include_suspended_load=include_suspended_load,
        )
    )
    return images


# ----------------------------------------------------------------- dossier

_CSS = """
:root { color-scheme: dark; }
body { background:#17191D; color:#D7DDE3; font-family:Consolas,'DejaVu Sans Mono',monospace; margin:0; padding:0; }
body::before { content:""; position:fixed; inset:0; pointer-events:none;
  background-image:linear-gradient(#262B31 1px,transparent 1px),linear-gradient(90deg,#262B31 1px,transparent 1px);
  background-size:24px 24px; opacity:.35; }
header { border-bottom:1px solid #343A42; padding:16px 22px; position:relative; }
header h1 { color:#00E5FF; font-size:19px; margin:0 0 4px; letter-spacing:1px; }
.dim { color:#7A838D; font-size:12px; }
main { padding:6px 22px 22px; position:relative; max-width:1060px; }
h2 { color:#00E5FF; font-size:14px; letter-spacing:1px; border-bottom:1px solid #343A42;
  padding-bottom:6px; margin:26px 0 12px; }
h3 { color:#D7DDE3; font-size:13px; margin:16px 0 6px; }
p, li { font-size:13px; line-height:1.55; }
.meta { color:#7A838D; font-size:12.5px; }
.meta b { color:#D7DDE3; }
table { border-collapse:collapse; margin:10px 0 16px; font-size:12.5px; }
th, td { border:1px solid #343A42; padding:5px 9px; text-align:left; }
th { color:#00E5FF; }
td.num, th.num { text-align:right; }
.views { display:flex; flex-wrap:wrap; gap:14px; }
.views figure { margin:0; }
.views img, .views svg { border:1px solid #343A42; background:#101216; max-width:100%; }
figcaption { color:#7A838D; font-size:11.5px; margin-top:4px; letter-spacing:.5px; }
svg.wiring, svg.panel { border:1px solid #343A42; max-width:100%; }
.step { border:1px solid #343A42; background:#1B1E24; padding:10px 14px; margin:10px 0; }
.step h3 { margin:0 0 4px; color:#00E5FF; font-size:12.5px; }
pre { background:#101216; border:1px solid #343A42; padding:12px; overflow:auto;
  font-size:11.5px; line-height:1.45; }
details summary { cursor:pointer; color:#00E5FF; font-size:12.5px; margin:8px 0; }
footer { border-top:1px solid #343A42; padding:10px 22px; color:#7A838D; font-size:12px; position:relative; }
"""


def _bom_table(bom: Bom) -> str:
    """One tier's materials table. A provisional BOM (generated
    apparatus nobody has priced) says so in its heading and in
    the total's own note: the figure is the priced items only,
    the unpriced lines are named price-to-confirm in the table,
    and no ₦0 pretends an unpriced item is free."""
    def _row(line: BomLine) -> str:
        note = (
            f'<div class="meta">{_esc(line.note)}</div>'
            if line.note
            else ""
        )
        if line.is_unpriced:
            unit = "price to confirm"
            total = "excluded — price to confirm"
        else:
            unit = _money(line.unit_price_ngn)
            total = _money(line.line_total_ngn)
        return (
            "<tr>"
            f"<td>{_esc(line.name)}{note}</td>"
            f'<td class="num">{line.quantity}</td>'
            f'<td class="num">{_esc(unit)}</td>'
            f'<td class="num">{_esc(total)}</td>'
            "</tr>"
        )

    rows = "".join(_row(line) for line in bom.lines)
    heading = (
        f"<h3>TIER — {_esc(bom.tier.upper())} · "
        f"TOTAL {_money(bom.total_ngn)}"
    )
    note_html = ""
    if bom.is_provisional:
        heading += " (PROVISIONAL — PRICED ITEMS ONLY)"
        note_html = (
            f'<p class="meta"><b>Provisional total:</b> '
            f"{_esc(bom.total_note)}</p>"
        )
    heading += "</h3>"
    return (
        heading
        + note_html
        + "<table><thead><tr><th>MATERIAL</th><th class='num'>QTY</th>"
        "<th class='num'>UNIT PRICE</th><th class='num'>LINE TOTAL</th>"
        f"</tr></thead><tbody>{rows}</tbody></table>"
    )


# ------------------------------------------------------- specification
# Prince's rule (2026-12-04): no creation export leaves without
# the machine's full specification, so a builder is never "at a
# loss" about what a robot is. The specification is built from
# local data only -- the design parameters, the parts database, the
# wiring/panel generators, the capability manifest -- never
# authored by a model and never padded with an invented value: a
# section whose data does not exist is omitted and recorded in
# "missing", and the export gate in delivery refuses a
# specification that lacks what_it_is, what_it_does, materials or
# limits. The one exception is what_it_does: a template that
# states no steps still gets the section, with an empty step list
# -- the empty list is itself the honest statement (the template
# states no task), and the section says so in plain words rather
# than inventing a task.

_SPEC_SECTIONS = (
    "what_it_is",
    "what_it_does",
    "panels",
    "wiring",
    "materials",
    "limits",
    "capability_manifest",
)


def _spec_step_rows(template_data: dict, lesson) -> list[dict[str, Any]]:
    """Ordered step titles, from the lesson when one exists, else
    the template's own steps. Lesson steps arrive as objects (a
    LessonPackage) or as plain dicts (a stored lesson)."""
    steps = None
    if lesson is not None:
        steps = getattr(lesson, "steps", None)
        if steps is None and isinstance(lesson, dict):
            steps = lesson.get("steps") or []
    rows: list[dict[str, Any]] = []

    def add(order, title, narration=""):
        title = str(title or "").strip()
        if title:
            rows.append(
                {
                    "order": order,
                    "title": title,
                    "narration": str(narration or ""),
                }
            )

    if steps is not None:
        for step in steps:
            if isinstance(step, dict):
                add(
                    step.get("order", 0),
                    step.get("title", ""),
                    step.get("narration", ""),
                )
            else:
                add(
                    getattr(step, "order", 0),
                    getattr(step, "title", ""),
                    getattr(step, "narration", ""),
                )
        return rows
    raw = sorted(
        template_data.get("steps", []) or [],
        key=lambda s: s.get("order", 0),
    )
    for step in raw:
        add(
            step.get("order", 0),
            step.get("title", ""),
            step.get("narration", ""),
        )
    return rows


def _as_bom(value: Any) -> Bom | None:
    """A tier BOM as a Bom object, whether it arrived as one or as
    bom_to_dict output (the form a stored package carries). Every
    line field bom_to_dict writes is preserved -- apparatus key
    and quantity, price status and note included -- so a stored
    provisional BOM (generated apparatus, price to confirm)
    round-trips with its unpriced lines, ``is_provisional`` and
    ``total_note`` intact instead of silently becoming a fully
    priced BOM at ₦0 a line."""
    if isinstance(value, Bom):
        return value
    if isinstance(value, dict):
        try:
            return Bom(
                tier=str(value.get("tier", "")),
                lines=[
                    BomLine(
                        part_id=str(line.get("part_id", "")),
                        name=str(line.get("name", "")),
                        quantity=int(line.get("quantity", 0)),
                        unit_price_ngn=float(
                            line.get("unit_price_ngn", 0.0)
                        ),
                        line_total_ngn=float(
                            line.get("line_total_ngn", 0.0)
                        ),
                        trace=str(line.get("trace", "")),
                        apparatus_key=str(
                            line.get("apparatus_key", "") or ""
                        ),
                        apparatus_quantity=int(
                            line.get("apparatus_quantity", 0) or 0
                        ),
                        price_status=str(
                            line.get("price_status", "priced")
                            or "priced"
                        ),
                        note=str(line.get("note", "") or ""),
                    )
                    for line in value.get("lines", []) or []
                ],
            )
        except (TypeError, ValueError, AttributeError):
            return None
    return None


def _manifest_dict(manifest: Any) -> dict[str, Any] | None:
    """A capability manifest as a plain dict, whether it arrived
    as a CapabilityManifest or as its to_dict form."""
    if manifest is None:
        return None
    if isinstance(manifest, dict):
        return dict(manifest)
    to_dict = getattr(manifest, "to_dict", None)
    if callable(to_dict):
        try:
            return dict(to_dict())
        except Exception:
            return None
    return None


def _derive_manifest(
    params: GantryParameters | None,
    template_data: dict,
    end_effector: str | None = None,
    *,
    include_suspended_load: bool = True,
) -> dict[str, Any] | None:
    """The manifest for this design, derived from its own
    dimensions and the project's SafetyLimits defaults -- local
    computation, never a guess. None when the design gives
    nothing to derive from. ``end_effector`` is the fitted
    hardware's own: without it the derived manifest carries
    the gantry's spool default, even for a servo-gate or clamp
    machine. ``include_suspended_load`` is False for a machine
    whose practical hangs no suspended load: with no end
    effector declared, the derived manifest then states "none
    fitted" instead of the spool default -- the machine it
    describes carries no spool drum and release gate."""
    if params is None:
        return None
    try:
        return _manifest_dict(
            manifest_from_design(
                params, SafetyLimits(), template_data,
                end_effector=end_effector,
                include_suspended_load=include_suspended_load,
            )
        )
    except Exception:
        return None


def build_specification(
    *,
    project_title: str,
    template_data: dict,
    params: GantryParameters | None,
    tier_boms: dict,
    assessment: RiskAssessment | None,
    code: CodeBundle | None,
    manifest=None,
    lesson=None,
) -> dict[str, Any]:
    """The mandatory specification for one machine, as JSON-safe
    data, built from local data only.

    Sections (omitted only when their data genuinely does not
    exist, the omission recorded in the top-level "missing" list):
    what_it_is (title, practical/template, platform, end effector
    when known, dimensions), what_it_does (step titles plus the
    expected outcome when the template states one), panels (the
    control-panel layout and its safety elements, from wiring.py),
    wiring (the harness list, from wiring.py), materials (BOM lines
    per tier, with totals), limits (SafetyLimits caps, the reach and
    the QNX reference from the manifest), capability_manifest (the
    manifest itself, when one was supplied).

    ``assessment`` and ``code`` are accepted so the builder takes
    the same arguments as the dossier builder; the specification
    describes the machine, not its sign-off or its code, so they
    contribute no section. Nothing here raises for missing data:
    a section that cannot be formed is left out and recorded.
    """
    template_data = template_data if isinstance(template_data, dict) else {}
    tier_boms = tier_boms if isinstance(tier_boms, dict) else {}
    supplied_manifest = _manifest_dict(manifest)
    if supplied_manifest is not None:
        derived_manifest = None
    else:
        # Whether this practical hangs a suspended load: the
        # derived manifest is the same one the blueprint shows,
        # so a Hooke / moments machine states "none fitted"
        # instead of the spool default here too.
        from .blueprint3d import includes_suspended_load

        derived_manifest = _derive_manifest(
            params, template_data,
            include_suspended_load=includes_suspended_load(
                template_data
            ),
        )
    manifest_data = supplied_manifest or derived_manifest

    spec: dict[str, Any] = {}
    missing: list[str] = []

    def attempt(name: str, builder):
        try:
            value = builder()
        except Exception:
            value = None
        if value is None:
            missing.append(name)
        else:
            spec[name] = value

    def _what_it_is():
        title = str(project_title or "").strip()
        if not title:
            return None
        section: dict[str, Any] = {"project_title": title}
        practical = template_data.get("practical", {}) or {}
        if isinstance(practical, dict):
            if practical.get("title"):
                section["practical_title"] = str(practical["title"])
            if practical.get("subject"):
                section["subject"] = str(practical["subject"])
            if practical.get("outcome_spec"):
                section["outcome_spec"] = str(practical["outcome_spec"])
        if template_data.get("template_id"):
            section["template_id"] = str(template_data["template_id"])
        if is_generated_template(template_data):
            # A generated practical's specification carries its
            # label and its verification mode in the data itself,
            # so specification.json in a signed package states
            # teacher-confirm exactly as the document does.
            section["generated_label"] = GENERATED_LABEL
            section["verification_mode"] = "teacher_confirm"
            metadata = template_data.get("generated_practical")
            if isinstance(metadata, dict) and metadata.get(
                "not_recovered"
            ):
                section["not_recovered"] = [
                    str(item)
                    for item in metadata["not_recovered"]
                    if str(item).strip()
                ]
        section["platform_id"] = str(
            template_data.get("platform_id") or PLATFORM_ID
        )
        if params is not None:
            low, high = params.suspension_range_mm
            section["dimensions_mm"] = {
                "span_mm": float(params.span_mm),
                "height_mm": float(params.height_mm),
                "section_mm": float(params.section_mm),
                "base_depth_mm": float(params.base_depth_mm),
                "suspension_range_mm": [float(low), float(high)],
            }
        if manifest_data and manifest_data.get("end_effector"):
            section["end_effector"] = str(manifest_data["end_effector"])
        return section

    def _what_it_does():
        section: dict[str, Any] = {}
        hint = template_data.get("machine_design_hint", {}) or {}
        if isinstance(hint, dict) and hint.get("description"):
            section["description"] = str(hint["description"])
        practical = template_data.get("practical", {}) or {}
        if isinstance(practical, dict) and practical.get("outcome_spec"):
            section["expected_outcome"] = str(practical["outcome_spec"])
        section["steps"] = _spec_step_rows(template_data, lesson)
        return section

    def _panels():
        layout = build_panel_layout(template_data)
        safety = [
            {
                "control_id": control.control_id,
                "label": control.label,
                "kind": control.kind,
                "x_mm": float(control.x),
                "y_mm": float(control.y),
            }
            for control in layout.controls
            if control.kind == "estop"
        ]
        return {
            "title": layout.title,
            "face_mm": {
                "width_mm": float(layout.width_mm),
                "height_mm": float(layout.height_mm),
            },
            "controls": [
                {
                    "control_id": control.control_id,
                    "label": control.label,
                    "kind": control.kind,
                    "x_mm": float(control.x),
                    "y_mm": float(control.y),
                    "width_mm": float(control.w),
                    "height_mm": float(control.h),
                    "shape": control.shape,
                }
                for control in layout.controls
            ],
            "safety_elements": safety,
            "notes": list(layout.notes),
        }

    def _wiring():
        if params is None:
            return None
        bom = None
        for tier in TIERS:
            if tier in tier_boms:
                bom = _as_bom(tier_boms[tier])
                if bom is not None:
                    break
        if bom is None:
            return None
        diagram = build_wiring_diagram(params, bom, template_data=template_data)
        return {
            "tier": diagram.tier,
            "title": diagram.title,
            "nodes": [
                {
                    "role": node.role,
                    "label": node.label,
                    "detail": node.detail,
                }
                for node in diagram.nodes
            ],
            "runs": [
                {
                    "from_role": run.from_role,
                    "to_role": run.to_role,
                    "label": run.label,
                    "kind": run.kind,
                }
                for run in diagram.runs
            ],
            "notes": list(diagram.notes),
        }

    def _materials():
        from .bom import bom_to_dict

        tiers = {}
        for tier in TIERS:
            if tier not in tier_boms:
                continue
            bom = _as_bom(tier_boms[tier])
            if bom is not None and bom.lines:
                tiers[tier] = bom_to_dict(bom)
        if not tiers:
            return None
        return {"tiers": tiers}

    def _limits():
        limits = SafetyLimits()
        section: dict[str, Any] = {
            "max_tool_speed_mm_s": float(limits.max_tool_speed_mm_s),
            "max_force_n": limits.max_force_n,
            "max_payload_kg": limits.max_payload_kg,
        }
        if manifest_data is not None:
            section["max_tool_speed_mm_s"] = float(
                manifest_data["max_tool_speed_mm_s"]
            )
            section["max_payload_kg"] = manifest_data.get("max_payload_kg")
            section["reach_mm"] = manifest_data.get("reach_mm")
            section["reach_note"] = str(manifest_data.get("reach_note", ""))
            qnx_ref = manifest_data.get("qnx_ref") or {}
            if qnx_ref:
                section["qnx_ref"] = dict(qnx_ref)
        else:
            section["reach_mm"] = None
            section["reach_note"] = (
                "the reach cannot be stated: the design gives no "
                "usable dimensions"
            )
        return section

    def _capability_manifest():
        if supplied_manifest is None:
            return None
        return dict(supplied_manifest)

    attempt("what_it_is", _what_it_is)
    attempt("what_it_does", _what_it_does)
    attempt("panels", _panels)
    attempt("wiring", _wiring)
    attempt("materials", _materials)
    attempt("limits", _limits)
    attempt("capability_manifest", _capability_manifest)
    spec["missing"] = missing
    return spec


def _spec_table(rows: list[tuple[str, str]]) -> str:
    body = "".join(
        f"<tr><td>{_esc(label)}</td><td>{_esc(value)}</td></tr>"
        for label, value in rows
    )
    return f"<table><tbody>{body}</tbody></table>"


def _specification_section_html_inner(spec: dict) -> str:
    """The specification as a dossier section, headed
    "SPECIFICATION — WHAT THIS MACHINE IS". A section the
    specification does not state is said plainly -- never papered
    over, never failing the document."""
    out = [
        "<h2>SPECIFICATION — WHAT THIS MACHINE IS</h2>",
        "<p>The mandatory specification for this machine: what it "
        "is, what it does, its control panel, its wiring, its "
        "materials and its limits. Every number comes from the "
        "design, the parts database and the capability manifest. "
        "Anything not stated here is not known, not guessed.</p>",
    ]
    identity = spec.get("what_it_is")
    if isinstance(identity, dict) and identity.get("generated_label"):
        out.append(
            f"<p><b>{_esc(identity['generated_label'])}</b></p>"
            "<p>This practical was generated from a video, not "
            "taken from the verified library. Its apparatus, "
            "steps and any readings are teacher to confirm; "
            "verification is teacher-confirm and no worked "
            "result is claimed until a teacher confirms them.</p>"
        )
    if isinstance(identity, dict):
        rows = [("PROJECT", str(identity.get("project_title", "")))]
        if identity.get("generated_label"):
            rows.append(
                ("GENERATED PRACTICAL",
                 str(identity["generated_label"]))
            )
            rows.append(
                ("VERIFICATION",
                 "teacher-confirm — not verified; a teacher "
                 "confirms the apparatus, steps and readings")
            )
        if identity.get("practical_title"):
            rows.append(("PRACTICAL", str(identity["practical_title"])))
        if identity.get("subject"):
            rows.append(("SUBJECT", str(identity["subject"])))
        if identity.get("template_id"):
            rows.append(("TEMPLATE", str(identity["template_id"])))
        rows.append(("PLATFORM", str(identity.get("platform_id", ""))))
        if identity.get("end_effector"):
            rows.append(
                ("END EFFECTOR", str(identity["end_effector"]))
            )
        dims = identity.get("dimensions_mm") or {}
        if dims:
            rows.append(
                (
                    "DIMENSIONS (MM)",
                    "span {span_mm:.0f} · height {height_mm:.0f} · "
                    "section {section_mm:.0f} · base depth "
                    "{base_depth_mm:.0f} · suspension "
                    "{low:.0f}–{high:.0f}".format(
                        span_mm=dims.get("span_mm", 0.0),
                        height_mm=dims.get("height_mm", 0.0),
                        section_mm=dims.get("section_mm", 0.0),
                        base_depth_mm=dims.get("base_depth_mm", 0.0),
                        low=(dims.get("suspension_range_mm") or [0.0, 0.0])[0],
                        high=(dims.get("suspension_range_mm") or [0.0, 0.0])[1],
                    ),
                )
            )
        out.append("<h3>WHAT IT IS</h3>")
        out.append(_spec_table(rows))
        not_recovered = identity.get("not_recovered") or []
        if not_recovered:
            items = "".join(
                f"<li>{_esc(item)}</li>" for item in not_recovered
            )
            out.append(
                "<p><b>Not recovered from the video</b> — stated "
                "plainly, never filled in:</p>"
                f"<ul>{items}</ul>"
            )
    task = spec.get("what_it_does")
    if isinstance(task, dict):
        out.append("<h3>WHAT IT DOES</h3>")
        if task.get("description"):
            out.append(f"<p>{_esc(task['description'])}</p>")
        if task.get("expected_outcome"):
            out.append(
                "<p><b>Expected outcome:</b> "
                f"{_esc(task['expected_outcome'])}</p>"
            )
        steps = task.get("steps") or []
        if steps:
            items = "".join(
                f"<li><b>{_esc(step.get('title', ''))}</b>"
                + (
                    f" — {_esc(step['narration'])}"
                    if step.get("narration")
                    else ""
                )
                + "</li>"
                for step in steps
            )
            out.append(f"<ol>{items}</ol>")
        else:
            out.append(
                "<p>No steps stated — this template states no task "
                "steps for the machine to perform.</p>"
            )
    panels = spec.get("panels")
    if isinstance(panels, dict):
        face = panels.get("face_mm") or {}
        out.append("<h3>CONTROL PANEL</h3>")
        out.append(
            "<p>Panel face "
            f"{face.get('width_mm', 0.0):.0f} mm × "
            f"{face.get('height_mm', 0.0):.0f} mm.</p>"
        )
        controls = panels.get("controls") or []
        if controls:
            rows = "".join(
                "<tr>"
                f"<td>{_esc(control.get('label', ''))}</td>"
                f"<td>{_esc(control.get('kind', ''))}</td>"
                f"<td class=\"num\">{control.get('x_mm', 0.0):.0f}</td>"
                f"<td class=\"num\">{control.get('y_mm', 0.0):.0f}</td>"
                "</tr>"
                for control in controls
            )
            out.append(
                "<table><thead><tr><th>CONTROL</th><th>KIND</th>"
                "<th class='num'>X (MM)</th>"
                "<th class='num'>Y (MM)</th></tr></thead>"
                f"<tbody>{rows}</tbody></table>"
            )
        safety = panels.get("safety_elements") or []
        if safety:
            names = ", ".join(
                _esc(element.get("label", "")) for element in safety
            )
            out.append(
                f"<p><b>Safety elements:</b> {names} — the latching "
                "stop sits at the top right, reachable without "
                "looking, and latches until a teacher resets it.</p>"
            )
        for note in panels.get("notes") or []:
            out.append(f'<p class="meta">{_esc(note)}</p>')
    wiring = spec.get("wiring")
    if isinstance(wiring, dict):
        out.append("<h3>WIRING</h3>")
        out.append(
            f"<p>Wiring for the {_esc(wiring.get('tier', ''))} tier: "
            f"{len(wiring.get('nodes') or [])} nodes, "
            f"{len(wiring.get('runs') or [])} runs.</p>"
        )
        nodes = wiring.get("nodes") or []
        if nodes:
            rows = "".join(
                "<tr>"
                f"<td>{_esc(node.get('label', ''))}</td>"
                f"<td>{_esc(node.get('detail', ''))}</td>"
                "</tr>"
                for node in nodes
            )
            out.append(
                "<table><thead><tr><th>NODE</th><th>DETAIL</th></tr>"
                f"</thead><tbody>{rows}</tbody></table>"
            )
        runs = wiring.get("runs") or []
        if runs:
            rows = "".join(
                "<tr>"
                f"<td>{_esc(run.get('from_role', ''))} → "
                f"{_esc(run.get('to_role', ''))}</td>"
                f"<td>{_esc(run.get('label', ''))}</td>"
                f"<td>{_esc(run.get('kind', ''))}</td>"
                "</tr>"
                for run in runs
            )
            out.append(
                "<table><thead><tr><th>RUN</th><th>LABEL</th><th>KIND</th>"
                f"</tr></thead><tbody>{rows}</tbody></table>"
            )
        for note in wiring.get("notes") or []:
            out.append(f'<p class="meta">{_esc(note)}</p>')
    materials = spec.get("materials")
    if isinstance(materials, dict):
        out.append("<h3>MATERIALS</h3>")
        for tier in TIERS:
            tier_data = (materials.get("tiers") or {}).get(tier)
            if not tier_data:
                continue
            bom = _as_bom(tier_data)
            if bom is not None:
                out.append(_bom_table(bom))
    limits = spec.get("limits")
    if isinstance(limits, dict):
        out.append("<h3>LIMITS</h3>")
        rows = [
            (
                "MAX TOOL SPEED",
                f"{limits.get('max_tool_speed_mm_s', 0.0):.0f} mm/s",
            ),
        ]
        if limits.get("max_force_n") is not None:
            rows.append(
                ("MAX FORCE", f"{limits['max_force_n']} N")
            )
        if limits.get("max_payload_kg") is not None:
            rows.append(
                ("MAX PAYLOAD", f"{limits['max_payload_kg']} kg")
            )
        if limits.get("reach_mm") is not None:
            rows.append(
                ("REACH", f"{limits['reach_mm']:.0f} mm from the centre "
                 "of the beam")
            )
        else:
            rows.append(("REACH", "not stated"))
        if limits.get("reach_note"):
            rows.append(("REACH NOTE", str(limits["reach_note"])))
        qnx_ref = limits.get("qnx_ref") or {}
        for key in sorted(qnx_ref):
            rows.append((f"QNX {key}", str(qnx_ref[key])))
        out.append(_spec_table(rows))
    manifest_data = spec.get("capability_manifest")
    if isinstance(manifest_data, dict):
        out.append("<h3>CAPABILITY MANIFEST</h3>")
        rows = [
            ("PLATFORM", str(manifest_data.get("platform_id", ""))),
            ("END EFFECTOR", str(manifest_data.get("end_effector", ""))),
            (
                "AXES",
                ", ".join(str(a) for a in manifest_data.get("axes", [])),
            ),
            (
                "ALLOWED MOTIONS",
                ", ".join(
                    str(p)
                    for p in manifest_data.get("allowed_primitives", [])
                ),
            ),
        ]
        if manifest_data.get("reach_mm") is not None:
            rows.append(
                ("REACH", f"{manifest_data['reach_mm']:.0f} mm")
            )
        out.append(_spec_table(rows))
    missing = spec.get("missing") or [
        name for name in _SPEC_SECTIONS if name not in spec
    ]
    if missing:
        out.append("<h3>NOT STATED</h3>")
        out.append(
            "<p>The specification does not state: "
            + _esc(", ".join(missing))
            + ". These are missing, not assumed — a builder must not "
            "guess them.</p>"
        )
    return "\n".join(out)


def specification_section_html(spec: Any) -> str:
    """The specification as a dossier section. A specification
    that cannot be built, or one whose contents cannot be read as
    a specification, is stated plainly instead of failing the
    document -- the section never raises."""
    if not isinstance(spec, dict):
        return (
            "<h2>SPECIFICATION — WHAT THIS MACHINE IS</h2>"
            "<p>No specification was built for this machine, so this "
            "document does not state what the machine is, what it "
            "does, its materials or its limits. Nothing here is "
            "assumed.</p>"
        )
    try:
        return _specification_section_html_inner(spec)
    except Exception:
        return (
            "<h2>SPECIFICATION — WHAT THIS MACHINE IS</h2>"
            "<p>The specification could not be shown: its contents "
            "could not be read as a specification, so nothing is "
            "stated here rather than guessed.</p>"
        )


def build_dossier_html(
    *,
    project_title: str,
    template_data: dict,
    params: GantryParameters,
    tier_boms: dict[str, Bom],
    assessment: RiskAssessment,
    code: CodeBundle,
    lesson=None,
    db: PartsDB | None = None,
    assembly_tier: str = "prototype",
    images: Optional[dict[str, str]] = None,
    specification: dict | None = None,
    end_effector: str | None = None,
    apparatus_parts=None,
) -> str:
    """Assemble the production document. Pure builder -- the
    sign-off gate lives in :func:`export_production_document`
    (and in the shell, before any dialog), exactly as the signed
    package splits its gate the same way. The specification
    section is always included: when ``specification`` is None it
    is built here from the same arguments, and when it cannot be
    built the section states plainly what is missing instead of
    failing.

    ``end_effector`` is the fitted hardware's own: it drives
    the manifest the specification is built from, the build
    steps and the wiring alike, so a servo-gate or clamp
    machine's production dossier never shows a spool drum or
    a release gate in any of them. ``apparatus_parts`` is the
    practical's own apparatus (the resolved list from
    :mod:`mimforge.blueprint3d`): the machine pictures show
    it in place. With neither, the dossier is exactly what it
    was before."""
    db = db if db is not None else PartsDB()
    practical = template_data.get("practical", {}) or {}
    hint = template_data.get("machine_design_hint", {}) or {}
    title = str(practical.get("title", "Untitled practical"))
    subject = str(practical.get("subject", ""))
    platform = str(template_data.get("platform_id") or PLATFORM_ID)
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # Whether this practical hangs a suspended load: a
    # pendulum machine renders one; a Hooke / moments /
    # titration / electrolysis machine must not.
    from .blueprint3d import includes_suspended_load

    suspended = includes_suspended_load(template_data)

    if images is None:
        images = machine_image_data_uris(
            params,
            apparatus_parts=apparatus_parts,
            end_effector=end_effector,
            include_suspended_load=suspended,
        )
    plan: AssemblyPlan = build_assembly_plan(
        params, assembly_tier, db=db,
        template_data=template_data, end_effector=end_effector,
        include_suspended_load=suspended,
    )
    wiring = build_wiring_diagram(
        params, tier_boms[assembly_tier], db=db,
        template_data=template_data, end_effector=end_effector,
    )
    panel = build_panel_layout(template_data)

    # -- what it does: the lesson's steps when a lesson exists,
    #    else the template's own steps (same words, less polish).
    if lesson is not None:
        task_steps = [
            (step.title, step.narration) for step in lesson.steps
        ]
        voice_labels = []
        for step in lesson.steps:
            if step.audio and step.audio.label \
                    and step.audio.label not in voice_labels:
                voice_labels.append(step.audio.label)
    else:
        raw_steps = sorted(
            template_data.get("steps", []) or [],
            key=lambda s: s.get("order", 0),
        )
        task_steps = [
            (str(s.get("title", "")), str(s.get("narration", "")))
            for s in raw_steps
        ]
        voice_labels = []
    task_html = "".join(
        f"<li><b>{_esc(step_title)}</b>"
        + (f" — {_esc(step_text)}" if step_text else "")
        + "</li>"
        for step_title, step_text in task_steps
    )
    voice_note = ""
    if voice_labels:
        voice_note = (
            '<p class="meta"><b>Lesson voice:</b> '
            + _esc(" · ".join(voice_labels))
            + "</p>"
        )
    description = str(hint.get("description", "") or "")
    outcome_spec = str(practical.get("outcome_spec", "") or "")

    # -- coupling steps.
    coupling_html = ""
    for step in plan.steps:
        coupling_html += (
            '<div class="step">'
            f"<h3>STEP {step.index} OF {step.total} — "
            f"{_esc(step.part_name.upper())}</h3>"
            f"<p>{_esc(step.text)}</p>"
            f'<p class="meta">The part is {_esc(step.approach_text)}; '
            f"materials for this step: {_money(step.lines_total_ngn)} "
            f"at {_esc(plan.tier)} prices.</p>"
            "</div>"
        )

    # -- materials: every tier, itemised, with its total.
    materials_html = "".join(
        _bom_table(bom)
        for tier in TIERS
        if tier in tier_boms
        for bom in [_as_bom(tier_boms[tier])]
        if bom is not None
    )

    # -- safety: the assessment itself + its sign-off.
    hazards_html = "".join(
        "<tr>"
        f"<td>{_esc(h.description)}</td>"
        f"<td>{_esc(h.severity)} / {_esc(h.likelihood)}</td>"
        f"<td>{_esc(h.mitigation)}</td>"
        "</tr>"
        for h in assessment.hazards
    )
    if assessment.signed_by:
        signoff = (
            f"SIGNED BY {_esc(assessment.signed_by)} — "
            f"{_esc(assessment.signed_at or '')} — EXPORT OPEN"
        )
    else:
        signoff = "NOT SIGNED — EXPORT STAYS CLOSED"

    # -- controller code: summary + the checked source itself.
    #    The design-parameters table lists the fitted machine's
    #    dimensions only: a machine with no suspended load lists
    #    no spool dimensions, exactly as the blueprint's table.
    params_data = design_parameters(
        params, include_suspended_load=suspended
    )
    params_rows = "".join(
        f"<tr><td>{_esc(key)}</td><td>{_esc(value)}</td></tr>"
        for key, value in sorted(params_data.items())
    )
    motions = code.controller.count("kernel.execute")
    code_summary = (
        "<table><tbody>"
        f"<tr><td>Controller safety check</td><td>"
        f"{'PASSED' if code.controller_report.passed else 'FAILED'}</td></tr>"
        f"<tr><td>Control panel safety check</td><td>"
        f"{'PASSED' if code.panel_report.passed else 'FAILED'}</td></tr>"
        f"<tr><td>Motion commands in the sequence</td><td>{motions}</td></tr>"
        f"<tr><td>Controller source</td><td>{len(code.controller)} characters</td></tr>"
        f"<tr><td>Control panel source</td><td>{len(code.control_panel)} characters</td></tr>"
        "</tbody></table>"
    )

    # -- the mandatory specification: built here when the caller
    #    did not supply one, and stated plainly (never failing the
    #    document) when it cannot be built. The fitted end
    #    effector drives the manifest it is built from, so the
    #    specification cannot declare a spool drum for a
    #    servo-gate or clamp machine.
    if specification is None:
        try:
            manifest = None
            if end_effector is not None:
                manifest = manifest_from_design(
                    params, template_data=template_data,
                    end_effector=end_effector,
                )
            specification = build_specification(
                project_title=project_title,
                template_data=template_data,
                params=params,
                tier_boms=tier_boms,
                assessment=assessment,
                code=code,
                manifest=manifest,
                lesson=lesson,
            )
        except Exception:
            specification = None
    spec_html = specification_section_html(specification)
    label = generated_label(template_data)
    if label and label not in spec_html:
        # A caller-supplied specification built elsewhere may
        # predate the generated label; the document states it
        # regardless -- a generated practical never loses its
        # label because its specification arrived without one.
        spec_html = f"<p><b>{_esc(label)}</b></p>" + spec_html
    label_html = (
        f'<div class="dim"><b>{_esc(label)}</b></div>' if label else ""
    )

    views_html = "".join(
        f'<figure><img src="{images[key]}" alt="{key} view">'
        f"<figcaption>{key.upper()} VIEW</figcaption></figure>"
        for key in ("front", "side", "top", "internals")
        if key in images
    )
    robot_svg = robot_outline_svg(params)
    low, high = params.suspension_range_mm
    dims = (
        f"SPAN {params.span_mm:.0f} mm · HEIGHT {params.height_mm:.0f} mm · "
        f"SECTION {params.section_mm:.0f} mm · BASE DEPTH "
        f"{params.base_depth_mm:.0f} mm · SUSPENSION RANGE {low:.0f}–{high:.0f} mm"
    )

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{_esc(project_title)} — Mimforge production document</title>
<style>{_CSS}</style>
</head>
<body>
<header>
<h1>PRODUCTION DOCUMENT — {_esc(project_title)}</h1>
{label_html}
<div class="dim">{_esc(title)} · {_esc(subject)} · PLATFORM {_esc(platform)} · GENERATED {_esc(generated_at)}</div>
<div class="dim">SIGN-OFF: {_esc(signoff)}</div>
</header>
<main>
<h2>THE MACHINE — EVERY SIDE</h2>
<div class="views">{views_html}</div>
<p class="meta">{_esc(dims)}</p>
<p>The machine complete: outside from the front, the side and above, and
taken apart inside — every part the materials list names, drawn from the
same design the app builds.</p>
<h2>THE ROBOT TEACHER</h2>
<div class="views"><figure>{robot_svg}<figcaption>ROBOT — FRONT ELEVATION</figcaption></figure></div>
<p>The robot stands at the machine's right-front corner and performs
the practical with the class: it holds the load, releases it, points
to the reference position while readings are taken, and works the
carriage for each adjustment — the same figure the app shows
performing in Playback and Simulate, drawn here to scale.</p>
<h2>WHAT IT DOES</h2>
<p>{_esc(description)}</p>
<p>{_esc(outcome_spec)}</p>
{voice_note}
<ol>{task_html}</ol>
{spec_html}
<h2>HOW IT IS BUILT — STEP-BY-STEP COUPLING</h2>
<p class="meta">Assembly priced at the {_esc(plan.tier.upper())} tier;
the full materials for every tier are listed below. Total materials
at this tier: {_money(plan.total_ngn)}.</p>
{coupling_html}
<h2>WIRING — HOW IT WORKS</h2>
{wiring_svg(wiring)}
<h2>CONTROL PANEL</h2>
{panel_svg(panel)}
<h2>MATERIALS — EVERYTHING NEEDED</h2>
{materials_html}
<h2>SAFETY — RISK ASSESSMENT</h2>
<p class="meta">SIGN-OFF: {_esc(signoff)} · DESIGN FINGERPRINT {_esc((assessment.design_fingerprint or '')[:16])}</p>
<table><thead><tr><th>HAZARD</th><th>SEVERITY / LIKELIHOOD</th><th>CONTROL</th></tr></thead>
<tbody>{hazards_html}</tbody></table>
{qnx_section_html(
    params=params,
    limits=_qnx_limits_from_specification(specification),
    template_data=template_data,
)}
<h2>CONTROLLER CODE</h2>
{code_summary}
<h3>DESIGN PARAMETERS</h3>
<table><tbody>{params_rows}</tbody></table>
<details><summary>CONTROLLER SOURCE — AS GENERATED AND CHECKED</summary>
<pre>{_esc(code.controller)}</pre></details>
<details><summary>CONTROL PANEL SOURCE — AS GENERATED AND CHECKED</summary>
<pre>{_esc(code.control_panel)}</pre></details>
</main>
<footer>Generated by Mimforge — production document for {_esc(project_title)} ·
self-contained: no network, no external files. Prices are the parts
database's local-market estimates.</footer>
</body>
</html>
"""
    return doc


def export_production_document(
    *,
    out_path: str | Path,
    assessment: RiskAssessment,
    specification: dict | None = None,
    **build_kwargs,
) -> Path:
    """Write the production document. The sign-off gate runs
    FIRST -- before any rendering or writing -- exactly as the
    signed package's gate does: ``risk.ExportBlocked`` propagates
    until a named teacher's valid sign-off exists. The
    specification gate runs right after it: when ``specification``
    is None one is built from the same arguments, and a
    specification missing what_it_is, what_it_does, materials or
    limits refuses the export before a byte is written."""
    risk.assert_export_ready(assessment)
    if specification is None:
        specification = build_specification(
            project_title=str(build_kwargs.get("project_title", "")),
            template_data=build_kwargs.get("template_data") or {},
            params=build_kwargs.get("params"),
            tier_boms=build_kwargs.get("tier_boms") or {},
            assessment=assessment,
            code=build_kwargs.get("code"),
            lesson=build_kwargs.get("lesson"),
        )
    assert_specification_ready(specification)
    doc = build_dossier_html(
        assessment=assessment, specification=specification, **build_kwargs
    )
    out = Path(out_path)
    out.write_text(doc, encoding="utf-8")
    return out
