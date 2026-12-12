"""Template code generation (plan Phase 4.1).

Two artefacts are generated from a PracticalTemplate + a machine
design, both as source text:

1. **Controller** -- a step-sequenced module that runs the approved
   steps in order. It may ONLY call the safety kernel's primitive API
   (``SafetyKernel.execute`` with ``MotionCommand``); it never
   addresses hardware, imports anything else, or invents a motion the
   template did not ask for. Tool steps the template cannot express
   as a kernel primitive (cutting, heating) are emitted as comments
   that require a teacher-approved binding -- never as guessed code.
2. **Control panel** -- a PySide6 operator panel built from the
   template's ``control_panel`` list, styled to the project's
   architectural/techy/premium rule (dark charcoal, one electric
   accent, mono type). Its Release and Stop buttons talk to the same
   safety kernel the controller uses.

Both artefacts are checked with ``mimforge.allowlist`` before they
are written anywhere; generation never executes the code it emits.
"""

from __future__ import annotations

from .models import MotionPrimitiveType, SafetyLimits

__all__ = [
    "QNX_FAULT_SCENARIOS",
    "QNX_PRIORITY_TABLE",
    "QNX_PROTOCOL_MESSAGES",
    "QNX_REFERENCE_FILES",
    "generate_control_panel",
    "generate_controller",
    "generate_qnx_control_package",
    "qnx_safety_parameters",
    "qnx_summary_lines",
]

# Speeds (mm/s) the generator assigns per primitive. All sit far
# below the kernel's 250 mm/s cap; observation steps do not move.
_PRIMITIVE_SPEEDS: dict[MotionPrimitiveType, float] = {
    MotionPrimitiveType.REACH: 60.0,
    MotionPrimitiveType.GRASP: 20.0,
    MotionPrimitiveType.RELEASE: 0.0,
    MotionPrimitiveType.POUR: 30.0,
    MotionPrimitiveType.ROTATE: 30.0,
    MotionPrimitiveType.TRANSLATE: 60.0,
    MotionPrimitiveType.HOLD: 0.0,
    MotionPrimitiveType.OSCILLATE: 40.0,
    MotionPrimitiveType.READ: 0.0,
    MotionPrimitiveType.CUT: 0.0,
    MotionPrimitiveType.HEAT: 0.0,
    MotionPrimitiveType.MIX: 30.0,
}

# Primitives the generator turns into kernel motion commands.
_MOTION_PRIMITIVES = {
    MotionPrimitiveType.REACH,
    MotionPrimitiveType.GRASP,
    MotionPrimitiveType.RELEASE,
    MotionPrimitiveType.POUR,
    MotionPrimitiveType.ROTATE,
    MotionPrimitiveType.TRANSLATE,
    MotionPrimitiveType.HOLD,
    MotionPrimitiveType.OSCILLATE,
    MotionPrimitiveType.MIX,
}

# Primitives that are observations, not motions.
_OBSERVATION_PRIMITIVES = {MotionPrimitiveType.READ}

# Primitives that need a teacher-approved tool binding first.
_TOOL_PRIMITIVES = {MotionPrimitiveType.CUT, MotionPrimitiveType.HEAT}

# --------------------------------------------------------------- QNX package
#
# The full QNX control system for a designed machine, as data the
# signed package and the dossier carry. Every value below mirrors
# the reference implementation under ``qnx/`` (read-only here):
# protocol names/codes from ``qnx/include/safety_protocol.h`` and
# ``qnx/include/mimforge_devctl.h``, scheduling from
# ``qnx/src/main_monitor_qnx.c`` / ``qnx/src/main_controller_qnx.c``,
# controller configuration from ``qnx/src/main_controller_qnx.c``.
# The package test parses those headers and fails if this mirror
# drifts from them.
#
# Verification status, stated plainly everywhere these files travel:
# the two-process system is host-verified (220 host checks, 0
# failures: 93 timing + 127 safety, including fault injection
# between two real host processes). The QNX platform, transport and
# resource-manager files are written against the QNX 8.0 API but
# have NOT been compiled with qcc and have NOT been executed on
# QNX or under QEMU. The on-target QEMU evidence step is pending
# the QNX SDP 8.0 session.

#: Default heartbeat interval (ms): MF_DEFAULT_HEARTBEAT_MS in
#: safety_protocol.h, also HEARTBEAT_INTERVAL_MS in the target
#: controller entry point.
QNX_DEFAULT_HEARTBEAT_MS = 100

#: Scheduling table (SCHED_FIFO), from the QNX entry points:
#: monitor process 60 (main_monitor_qnx.c), heartbeat thread 51,
#: control thread 50, simulated-gate thread 45 and resource-manager
#: thread 40 (main_controller_qnx.c, in start_thread call order
#: resmgr 40, gate 45, heartbeat 51, control 50).
QNX_PRIORITY_TABLE: tuple[tuple[str, int], ...] = (
    ("Safety-monitor process (SCHED_FIFO)", 60),
    ("Controller heartbeat thread (SCHED_FIFO)", 51),
    ("Controller control thread (SCHED_FIFO)", 50),
    ("Controller simulated-gate thread (SCHED_FIFO)", 45),
    ("Controller resource-manager thread (SCHED_FIFO)", 40),
)

#: Wire protocol mirror: (section, name, code). Sections follow the
#: enums in safety_protocol.h and mimforge_devctl.h.
QNX_PROTOCOL_MESSAGES: tuple[tuple[str, str, int], ...] = (
    ("define", "MF_PROTOCOL_VERSION", 1),
    ("define", "MF_DEFAULT_SPEED_CAP_UM_S", 250000),
    ("define", "MF_DEFAULT_HEARTBEAT_MS", 100),
    ("message", "MF_MSG_HELLO", 1),
    ("message", "MF_MSG_HEARTBEAT", 2),
    ("message", "MF_MSG_MOTION_START", 3),
    ("message", "MF_MSG_MOTION_END", 4),
    ("message", "MF_MSG_QUERY_STATE", 5),
    ("message", "MF_MSG_RESET", 6),
    ("message", "MF_MSG_ESTOP", 7),
    ("reply", "MF_REPLY_OK", 0),
    ("reply", "MF_REPLY_ERR_STATE", 1),
    ("reply", "MF_REPLY_ERR_ENVELOPE", 2),
    ("reply", "MF_REPLY_ERR_STOPPED", 3),
    ("reply", "MF_REPLY_ERR_PROTOCOL", 4),
    ("monitor_state", "MF_MON_NO_CONTROLLER", 0),
    ("monitor_state", "MF_MON_READY", 1),
    ("monitor_state", "MF_MON_MOVING", 2),
    ("monitor_state", "MF_MON_STOPPED", 3),
    ("stop_reason", "MF_STOP_NONE", 0),
    ("stop_reason", "MF_STOP_HEARTBEAT_LOST", 1),
    ("stop_reason", "MF_STOP_ENVELOPE", 2),
    ("stop_reason", "MF_STOP_HARDWARE", 3),
    ("stop_reason", "MF_STOP_CONTROLLER_LOST", 4),
    ("stop_reason", "MF_STOP_SOFTWARE", 5),
    ("devctl", "MF_DCMD_SET_TARGET", 1),
    ("devctl", "MF_DCMD_GET_STATE", 2),
    ("devctl", "MF_DCMD_TRIGGER_STOP", 3),
)

#: The three fault-injection scenarios, host-verified between two
#: real host processes (qnx/README.md, safety harness): scenario,
#: latched stop reason.
QNX_FAULT_SCENARIOS: tuple[tuple[str, str], ...] = (
    ("Controller SIGKILLed mid-motion", "CONTROLLER_LOST"),
    ("Out-of-envelope command", "ENVELOPE"),
    ("Heartbeat stall (controller connected but silent)", "HEARTBEAT_LOST"),
)

#: Reference-implementation files under ``qnx/`` that the package
#: manifest names (and that delivery includes verbatim when the
#: repository tree is present beside the app source).
QNX_REFERENCE_FILES: tuple[str, ...] = (
    "Makefile",
    "Makefile.qnx",
    "README.md",
    "include/platform.h",
    "include/platform_host.h",
    "include/timing_controller.h",
    "include/safety_protocol.h",
    "include/safety_monitor.h",
    "include/transport.h",
    "include/monitor_process.h",
    "include/rt_stats.h",
    "include/mimforge_devctl.h",
    "include/resmgr.h",
    "src/timing_controller.c",
    "src/safety_protocol.c",
    "src/safety_monitor.c",
    "src/rt_stats.c",
    "src/devctl_server.c",
    "src/monitor_process.c",
    "src/transport_host.c",
    "src/transport_qnx.c",
    "src/resmgr_qnx.c",
    "src/platform_host.c",
    "src/platform_host_realtime.c",
    "src/platform_qnx.c",
    "src/main_qnx.c",
    "src/main_monitor_qnx.c",
    "src/main_controller_qnx.c",
    "src/main_safety_monitor.c",
    "src/main_controller_host.c",
    "tests/test_timing_controller.c",
    "tests/test_safety.c",
)


def qnx_safety_parameters(
    limits=None, heartbeat_interval_ms: int | None = None
) -> dict:
    """The safety parameters the QNX configurations are built from.

    The speed cap comes from the design's own safety limits
    (``SafetyLimits.max_tool_speed_mm_s`` -- the same cap the
    Python safety kernel enforces, and the value
    ``MF_DEFAULT_SPEED_CAP_UM_S`` encodes in wire units). ``limits``
    may be a ``SafetyLimits``, a mapping with
    ``max_tool_speed_mm_s`` / ``heartbeat_interval_ms`` keys, or
    ``None`` for the project defaults. The heartbeat interval
    defaults to ``QNX_DEFAULT_HEARTBEAT_MS``; the monitor's
    deadline is 3x the declared interval (the rule in
    safety_monitor.h). Changing either parameter changes the
    generated configurations.
    """
    cap_mm_s = float(SafetyLimits().max_tool_speed_mm_s)
    interval = QNX_DEFAULT_HEARTBEAT_MS
    if isinstance(limits, dict):
        if limits.get("max_tool_speed_mm_s") is not None:
            cap_mm_s = float(limits["max_tool_speed_mm_s"])
        if limits.get("speed_cap_mm_s") is not None:
            cap_mm_s = float(limits["speed_cap_mm_s"])
        if limits.get("heartbeat_interval_ms") is not None:
            interval = int(limits["heartbeat_interval_ms"])
    elif limits is not None:
        value = getattr(limits, "max_tool_speed_mm_s", None)
        if value is not None:
            cap_mm_s = float(value)
        value = getattr(limits, "heartbeat_interval_ms", None)
        if value is not None:
            interval = int(value)
    if heartbeat_interval_ms is not None:
        interval = int(heartbeat_interval_ms)
    if cap_mm_s <= 0 or interval <= 0:
        raise ValueError("QNX cap and heartbeat interval must be positive")
    return {
        "speed_cap_mm_s": cap_mm_s,
        "speed_cap_um_s": int(round(cap_mm_s * 1000)),
        "heartbeat_interval_ms": interval,
        "heartbeat_deadline_ms": 3 * interval,
        "heartbeat_deadline_rule": (
            "3x the heartbeat interval declared in HELLO"
        ),
    }


def qnx_summary_lines() -> list[str]:
    """Plain-language architecture lines shared by the Deliver
    panel, the dossier and the package readme. Host-verified /
    pending-SDP labels are part of the text, not an afterthought."""
    lines = [
        "Two processes over native QNX message passing: a machine "
        "controller process and an independent safety-monitor process.",
        "The monitor holds the speed cap and the stop authority; it "
        "validates every motion command, supervises the controller "
        "heartbeat, and latches a stop on its own.",
        "Device path: /dev/mimforge (resource manager in the "
        "controller process; devctl commands SET_TARGET, GET_STATE, "
        "TRIGGER_STOP).",
        "Scheduling (SCHED_FIFO): "
        + ", ".join(
            f"{name.split(' (')[0]} {prio}"
            for name, prio in QNX_PRIORITY_TABLE
        )
        + ".",
        "Fault injection (host-verified, two real host processes): "
        + "; ".join(
            f"{scenario} -> latched stop, reason {reason}"
            for scenario, reason in QNX_FAULT_SCENARIOS
        )
        + ".",
        "Host verification: 220 checks, 0 failures "
        "(93 timing + 127 safety).",
        "Status: host-verified. The QNX files are written against "
        "the QNX 8.0 API but have not been compiled with qcc and "
        "have not been executed on QNX or under QEMU; the "
        "on-target QEMU evidence step is PENDING the QNX SDP 8.0 "
        "session.",
    ]
    return lines


def generate_qnx_control_package(
    template: dict | None = None,
    design_parameters: dict | None = None,
    limits=None,
    heartbeat_interval_ms: int | None = None,
) -> dict[str, str]:
    """The QNX control-system files for one designed machine, as
    ``name -> text`` (the delivery layer encodes them into the
    signed package, following its existing name -> bytes rule).

    Contains: the controller configuration, the independent
    safety-monitor configuration, the safety-protocol definitions
    mirrored from the qnx/ headers, the priority table, the
    reference-implementation manifest, and the QEMU build/run
    instructions that follow the ``Makefile.qnx`` route in
    ``qnx/README.md``.
    """
    import json as _json

    params = qnx_safety_parameters(limits, heartbeat_interval_ms)
    practical = (template or {}).get("practical", {}) or {}
    title = str(practical.get("title", "Untitled practical"))
    # The timing controller is per-practical: only the
    # pendulum counts cycles (20 cycles, 2 optical-gate edges
    # per cycle, the simulated-gate timing test). Every other
    # practical omits cycle counting entirely and says so in
    # the configuration -- a titration, density or optics
    # package must never carry the pendulum's 20-cycle values.
    from .blueprint3d import practical_key_for_template

    practical_key = practical_key_for_template(template)
    if practical_key == "pendulum":
        timing_controller = {
            "target_cycles": 20,
            "edges_per_cycle": 2,
            "min_edge_interval_ns": 100000000,
            "watchdog_timeout_ns": 5000000000,
            "kick_deadline_ns": 500000000,
            "control_loop_period_ns": 1000000,
            "control_loop_deadline_ns": 2000000,
        }
    else:
        timing_controller = {
            "note": (
                "No cycle counting for this practical: it has "
                "no repeated-cycle measurement. target_cycles "
                "and edges_per_cycle are omitted deliberately -- "
                "the pendulum's 20 cycles / 2 edges per cycle "
                "belong to the pendulum's optical-gate timing "
                "alone and are not copied here."
            ),
            "control_loop_period_ns": 1000000,
            "control_loop_deadline_ns": 2000000,
        }

    def dump(payload) -> str:
        return _json.dumps(payload, indent=2, sort_keys=True) + "\n"

    priorities = [
        {"role": name, "sched_fifo_priority": prio}
        for name, prio in QNX_PRIORITY_TABLE
    ]
    controller_config = {
        "artefact": "mimforge_machine_controller_qnx configuration",
        "machine": title,
        "design_parameters": design_parameters or {},
        "process": "machine controller (separate process from the "
        "safety monitor)",
        "monitor_channel_name": "mimforge_monitor",
        "device_path": "/dev/mimforge",
        "heartbeat_interval_ms": params["heartbeat_interval_ms"],
        "speed_cap_um_s": params["speed_cap_um_s"],
        "timing_controller": timing_controller,
        "priorities_sched_fifo": priorities,
        "verification_status": "host-verified; on-target QEMU "
        "evidence pending the QNX SDP 8.0 session",
    }
    monitor_config = {
        "artefact": "mimforge_safety_monitor_qnx configuration",
        "machine": title,
        "process": "independent safety monitor (separate process; "
        "never moves anything; holds the cap and the stop authority)",
        "channel_name": "mimforge_monitor",
        "speed_cap_mm_s": params["speed_cap_mm_s"],
        "speed_cap_um_s": params["speed_cap_um_s"],
        "heartbeat_interval_ms": params["heartbeat_interval_ms"],
        "heartbeat_deadline_ms": params["heartbeat_deadline_ms"],
        "heartbeat_deadline_rule": params["heartbeat_deadline_rule"],
        "priorities_sched_fifo": priorities[:1],
        "latching": "first stop reason wins; only a deliberate "
        "RESET clears a latched stop; a stop never auto-resumes",
        "verification_status": "host-verified; on-target QEMU "
        "evidence pending the QNX SDP 8.0 session",
    }
    protocol: dict[str, dict[str, int]] = {}
    for section, name, code in QNX_PROTOCOL_MESSAGES:
        protocol.setdefault(section, {})[name] = code
    protocol_doc = {
        "artefact": "controller <-> safety-monitor wire protocol "
        "(mirror of qnx/include/safety_protocol.h and "
        "qnx/include/mimforge_devctl.h)",
        "protocol_version": 1,
        "units": "positions in micrometres (int64), speeds in "
        "micrometres per second (int32)",
        "default_speed_cap_um_s": params["speed_cap_um_s"],
        "default_heartbeat_ms": params["heartbeat_interval_ms"],
        "transport_on_target": "native QNX message passing: "
        "name_attach / MsgSend / MsgReceive / MsgReply; heartbeats "
        "as pulses (MsgSendPulse)",
        "transport_on_host": "Unix-domain sockets between two real "
        "processes (the host-verified route)",
        "definitions": protocol,
    }
    protocol_md = ["# Safety protocol definitions (mirror of the qnx/ headers)", ""]
    for section, name, code in QNX_PROTOCOL_MESSAGES:
        protocol_md.append(f"- [{section}] {name} = {code}")
    protocol_md += [
        "",
        "Protocol version: 1 (MF_PROTOCOL_VERSION). Positions in "
        "micrometres, speeds in micrometres per second. Heartbeats "
        "are fire-and-forget and never carry a reply.",
    ]
    manifest = {
        "artefact": "QNX reference implementation manifest",
        "source_tree": "qnx/ in the Mimforge repository",
        "files": list(QNX_REFERENCE_FILES),
        "note": "The delivery package includes these files "
        "verbatim under qnx/reference/ when the repository tree is "
        "present; this manifest names them either way.",
        "verification_status": "host build and tests host-verified "
        "(220 checks, 0 failures); QNX target files written, not "
        "compiled with qcc, not executed on QNX or under QEMU",
    }
    build_run = "\n".join(
        [
            "# QNX build and run — Makefile.qnx route",
            "",
            "Target: QNX Neutrino 8.0, x86_64 QEMU target. "
            "Toolchain: QNX SDP 8.0 / qcc (free non-commercial "
            "licence). These instructions follow qnx/Makefile.qnx "
            "and qnx/README.md.",
            "",
            "1. Install QNX SDP 8.0 via QNX Everywhere and source "
            "its environment: `source <sdp>/qnxsdp-env.sh`.",
            "2. Confirm the compiler target exists: `qcc -V` "
            "(expect gcc_ntox86_64 among the targets).",
            "3. Build from the qnx/ directory: `make -f Makefile.qnx` "
            "— this produces mimforge_controller_qnx (standalone "
            "first-phase demo), mimforge_safety_monitor_qnx and "
            "mimforge_machine_controller_qnx.",
            (
                "4. Boot the QNX 8.0 x86_64 image under QEMU, transfer "
                "the binaries, start the safety authority first, then "
                "the machine: `./mimforge_safety_monitor_qnx` and "
                "`./mimforge_machine_controller_qnx 2.0` (the argument "
                "is the period in seconds for the simulated-gate "
                "timing test; the run times 20 cycles under the "
                "monitor's supervision and prints the timing log plus "
                "control-loop deadline/jitter evidence)."
                if practical_key == "pendulum"
                else "4. Boot the QNX 8.0 x86_64 image under QEMU, "
                "transfer the binaries, start the safety authority "
                "first, then the machine: "
                "`./mimforge_safety_monitor_qnx` and "
                "`./mimforge_machine_controller_qnx` (no period "
                "argument: this practical has no cycle counting, so "
                "there is no simulated-gate timing test to run -- the "
                "20-cycle / 2.0 s invocation belongs to the pendulum "
                "alone. The controller runs this practical's motion "
                "under the monitor's supervision and prints the "
                "control-loop deadline/jitter evidence)."
            ),
            "5. Host build and tests (no SDP needed): `make test` "
            "in qnx/ — 220 checks, 0 failures (93 timing + 127 "
            "safety), host-verified.",
            "",
            "Status: host-verified. No step above has been carried "
            "out on QNX yet from this package: the QNX target files "
            "have not been compiled with qcc and have not been "
            "executed on QNX or under QEMU. The on-target QEMU "
            "evidence step is PENDING the QNX SDP 8.0 session; "
            "minor API or header fixes on first qcc contact are "
            "expected and are part of that session's task.",
            "",
        ]
    )
    readme = "\n".join(
        ["# QNX control system for this machine", ""]
        + [f"- {line}" for line in qnx_summary_lines()]
        + [
            "",
            "Files in this folder: controller_config.json, "
            "safety_monitor_config.json, safety_protocol.json, "
            "safety_protocol.md, priorities.json, "
            "reference_manifest.json, BUILD_RUN_QNX.md, and (when "
            "the repository tree is present) reference/ with the "
            "qnx/ sources verbatim.",
            "",
        ]
    )
    return {
        "qnx/README_QNX.md": readme,
        "qnx/controller_config.json": dump(controller_config),
        "qnx/safety_monitor_config.json": dump(monitor_config),
        "qnx/safety_protocol.json": dump(protocol_doc),
        "qnx/safety_protocol.md": "\n".join(protocol_md) + "\n",
        "qnx/priorities.json": dump(
            {"scheduling_policy": "SCHED_FIFO",
             "priorities": priorities}
        ),
        "qnx/reference_manifest.json": dump(manifest),
        "qnx/BUILD_RUN_QNX.md": build_run,
    }


_CONTROLLER_HEADER = '''"""Generated controller -- do not edit by hand.

Runs the approved steps of one practical in order. Every motion goes
through the safety kernel (``SafetyKernel.execute``), which enforces
the speed/force caps and the monitored stop. This module never
addresses hardware directly and imports nothing beyond the kernel
and the generic models.
"""

from mimforge.models import MotionPrimitiveType
from mimforge.safety import MotionCommand

'''


def _escape(text: str) -> str:
    """Escape a template string for a double-quoted Python literal,
    including the control characters that would otherwise break
    the generated source line."""
    return (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


def generate_controller(template: dict, design_parameters: dict | None = None) -> str:
    """Generate the step-sequenced controller source for a template.

    ``template`` is a PracticalTemplate as plain data (the JSON form
    under ``mimforge.templates``); ``design_parameters`` are the
    machine design's numeric parameters, emitted as a literal dict.
    """
    practical = template.get("practical", {})
    title = practical.get("title", "Untitled practical")
    steps = sorted(template.get("steps", []), key=lambda s: s.get("order", 0))
    params = design_parameters or {}

    lines = [_CONTROLLER_HEADER]
    lines.append(f'TITLE = "{_escape(title)}"\n')
    lines.append("PARAMETERS = {")
    for key in sorted(params):
        value = params[key]
        if isinstance(value, (int, float, str, bool)) or value is None:
            lines.append(f"    {key!r}: {value!r},")
    lines.append("}\n\n")
    lines.append("def run(kernel):")
    lines.append('    """Execute the approved steps in order."""')
    if not steps:
        lines.append("    # No steps in this template: nothing to run.")
        lines.append("    return")
    for step in steps:
        step_title = step.get("title", "")
        lines.append(f"    # Step {step.get('order', '?')}: {step_title}")
        duration = step.get("duration_hint_s")
        if duration:
            try:
                duration_arg = f", duration_s={float(duration)}"
            except (TypeError, ValueError):
                raise ValueError(
                    f"step {step.get('order', '?')}: duration_hint_s "
                    f"is not a number: {duration!r}"
                ) from None
        else:
            duration_arg = ""
        emitted = False
        for prim in step.get("motion_primitives", []):
            try:
                ptype = MotionPrimitiveType(prim.get("type", ""))
            except ValueError:
                raise ValueError(
                    f"step {step.get('order', '?')}: unknown motion "
                    f"primitive type: {prim.get('type')!r}"
                ) from None
            if ptype in _MOTION_PRIMITIVES:
                speed = _PRIMITIVE_SPEEDS[ptype]
                lines.append(
                    "    kernel.execute(MotionCommand("
                    f"primitive=MotionPrimitiveType.{ptype.name}, "
                    f"speed_mm_s={speed}{duration_arg}))"
                )
                emitted = True
            elif ptype in _OBSERVATION_PRIMITIVES:
                lines.append("    # Observation step: record, do not move.")
                emitted = True
            elif ptype in _TOOL_PRIMITIVES:
                lines.append(
                    f"    # Tool step ({ptype.name.lower()}): needs a "
                    "teacher-approved tool binding before it can run."
                )
                emitted = True
        if not emitted:
            lines.append("    # No motion primitives in this step.")
    lines.append("")
    lines.append("if __name__ == \"__main__\":")
    lines.append("    from mimforge.safety import SafetyKernel")
    lines.append("    run(SafetyKernel())")
    return "\n".join(lines)


_PANEL_HEADER = '''"""Generated control panel -- do not edit by hand.

Operator surface for one practical, built from the template's
control_panel list. Release and Stop act only through the safety
kernel passed to the panel; without a kernel the buttons only update
the status line. Styled to the project design rule: dark charcoal,
one electric accent, mono type for measurements.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from mimforge.models import MotionPrimitiveType
from mimforge.safety import MotionCommand

ACCENT = "#00E5FF"
BACKGROUND = "#17191D"
SURFACE = "#22252B"
TEXT = "#E8EAED"
MUTED = "#9AA0A6"

'''


def _panel_widget_snippet(
    name: str, selector_options: list[str], columns: list[str]
) -> list[str]:
    """One control from the template's control_panel list."""
    key = name.lower()
    if "selector" in key:
        items = ", ".join(f'"{_escape(o)}"' for o in selector_options) or '"—"'
        return [
            '        self.length_selector = QComboBox()',
            f'        self.length_selector.addItems([{items}])',
            '        self.length_selector.setCurrentIndex(0)',
            '        self.layout.addWidget(QLabel("Setting:"))',
            '        self.layout.addWidget(self.length_selector)',
        ]
    if "release" in key:
        return [
            '        self.release_button = QPushButton("Release")',
            '        self.release_button.clicked.connect(self.on_release)',
            '        self.layout.addWidget(self.release_button)',
        ]
    if "stop" in key:
        return [
            '        self.stop_button = QPushButton("Stop")',
            '        self.stop_button.setStyleSheet('
            '"background-color: #5C1A1A; color: #FFFFFF;")',
            '        self.stop_button.clicked.connect(self.on_stop)',
            '        self.layout.addWidget(self.stop_button)',
        ]
    if "count" in key or "time" in key or "live" in key:
        return [
            '        self.live_label = QLabel("Count: 0   Time: 0.0 s")',
            '        self.live_label.setFont(QFont("monospace", 14))',
            '        self.layout.addWidget(self.live_label)',
        ]
    if "table" in key:
        headers = ", ".join(f'"{_escape(c)}"' for c in columns) or '"Value"'
        return [
            '        self.readings_table = QTableWidget(0, '
            f'{max(len(columns), 1)})',
            f'        self.readings_table.setHorizontalHeaderLabels([{headers}])',
            '        self.layout.addWidget(self.readings_table)',
        ]
    if "graph" in key:
        return [
            '        self.graph_label = QLabel("Graph canvas: plot appears here")',
            '        self.graph_label.setAlignment(Qt.AlignCenter)',
            '        self.layout.addWidget(self.graph_label)',
        ]
    # The density / optics / generated panel kinds, matching the
    # panel face wiring.py draws from the same control list: a
    # readout shows (balance reading, camera view), a button acts
    # (weigh, lower, place pins, run / next step, teacher
    # confirm). Drawn as plain labels they would misstate the
    # panel the blueprint shows. Buttons only update the status
    # line here -- motion still goes through the safety kernel,
    # never from a panel button straight to hardware.
    slug = "".join(
        char if char.isalnum() else "_" for char in key
    ).strip("_") or "control"
    if "reading" in key or "camera view" in key or "view" in key:
        return [
            f'        self.{slug}_readout = QLabel('
            f'"{_escape(name)}: —")',
            f'        self.{slug}_readout.setFont('
            'QFont("monospace", 14))',
            f'        self.layout.addWidget(self.{slug}_readout)',
        ]
    if any(
        word in key
        for word in (
            "weigh", "lower", "place", "run step", "next step",
            "confirm", "apply", "slide",
        )
    ):
        return [
            f'        self.{slug}_button = QPushButton('
            f'"{_escape(name)}")',
            f'        self.{slug}_button.clicked.connect('
            'lambda: self.status.setText('
            f'"{_escape(name)} — teacher confirms before the '
            'machine runs."))',
            f'        self.layout.addWidget(self.{slug}_button)',
        ]
    return [
        f'        self.layout.addWidget(QLabel("{_escape(name)}"))',
    ]


def generate_control_panel(template: dict) -> str:
    """Generate the PySide6 control-panel source for a template."""
    practical = template.get("practical", {})
    title = practical.get("title", "Untitled practical")
    controls = template.get("control_panel", []) or []
    if not controls:
        # The first template carries the panel list inside its
        # machine-design hint; either location is accepted.
        controls = template.get("machine_design_hint", {}).get("control_panel", []) or []
    obs = template.get("observation_spec", {}) or {}
    columns = [c.get("label", c.get("key", "")) for c in obs.get("columns", [])]
    # Selector options: the values of the first observation column
    # across the template's example rows (whatever that column is).
    selector_options: list[str] = []
    rows = obs.get("rows", []) or []
    col_keys = [c.get("key", "") for c in obs.get("columns", [])]
    if rows and col_keys:
        first_key = col_keys[0]
        seen: list[str] = []
        for row in rows:
            if isinstance(row, dict) and first_key in row:
                value = str(row[first_key])
                if value not in seen:
                    seen.append(value)
        selector_options = seen

    lines = [_PANEL_HEADER]
    lines.append("class ControlPanel(QMainWindow):")
    lines.append('    """Operator panel for one practical."""')
    lines.append("")
    lines.append("    def __init__(self, kernel=None):")
    lines.append("        super().__init__()")
    lines.append("        self.kernel = kernel")
    lines.append(f'        self.setWindowTitle("{_escape(title)}")')
    lines.append('        self.setStyleSheet(')
    lines.append('            "QMainWindow { background-color: " + BACKGROUND + "; } "')
    lines.append('            "QWidget { background-color: " + SURFACE + "; color: "')
    lines.append('            + TEXT + "; } "')
    lines.append('            "QPushButton { background-color: " + ACCENT + "; "')
    lines.append('            "color: #101214; padding: 8px; }"')
    lines.append("        )")
    lines.append("        central = QWidget()")
    lines.append("        self.setCentralWidget(central)")
    lines.append("        self.layout = QVBoxLayout(central)")
    lines.append('        self.status = QLabel("Ready.")')
    lines.append('        self.status.setFont(QFont("monospace", 12))')
    lines.append("        self.layout.addWidget(self.status)")
    metadata = template.get("generated_practical")
    if isinstance(metadata, dict) and metadata.get("built_from_video"):
        # A generated practical's panel carries its exact label
        # on its face, not only in the blueprint around it.
        label = (
            "BUILT FROM THIS VIDEO — GENERATED PRACTICAL, "
            "TEACHER TO CONFIRM"
        )
        lines.append(
            f'        self.generated_label = QLabel("{label}")'
        )
        lines.append(
            "        self.layout.addWidget(self.generated_label)"
        )
    for control in controls:
        lines.extend(_panel_widget_snippet(str(control), selector_options, columns))
    if not any("stop" in str(c).lower() for c in controls):
        # Every generated panel carries a Stop button, whether or
        # not the template's control list remembered to ask for
        # one: an operator surface without a stop is not finished.
        lines.extend(_panel_widget_snippet("stop", selector_options, columns))
    lines.append("")
    lines.append("    def on_release(self):")
    lines.append('        """Release through the safety kernel, if one is set."""')
    lines.append("        if self.kernel is None:")
    lines.append(
        '            self.status.setText('
        '"No safety kernel attached — nothing was released.")'
    )
    lines.append("            return")
    lines.append("        self.kernel.execute(MotionCommand(")
    lines.append("            primitive=MotionPrimitiveType.RELEASE,")
    lines.append("            speed_mm_s=0.0))")
    lines.append('        self.status.setText("Released.")')
    lines.append("")
    lines.append("    def on_stop(self):")
    lines.append('        """Latch the monitored stop through the kernel."""')
    lines.append("        if self.kernel is None:")
    lines.append(
        '            self.status.setText('
        '"No safety kernel attached — nothing was stopped.")'
    )
    lines.append("            return")
    lines.append('        self.kernel.trigger_stop("operator stop")')
    lines.append('        self.status.setText("Stopped.")')
    lines.append("")
    lines.append("")
    lines.append("def main():")
    lines.append("    app = QApplication([])")
    lines.append("    panel = ControlPanel()")
    lines.append("    panel.show()")
    lines.append("    app.exec()")
    lines.append("")
    lines.append('if __name__ == "__main__":')
    lines.append("    main()")
    return "\n".join(lines)
