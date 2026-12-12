"""Workstream I: the generated package, dossier and docs present
the FULL QNX control system -- two processes, the safety protocol,
/dev/mimforge, the priority table and the fault-injection evidence
-- truthfully: host-verified, on-target pending the SDP session,
with no claim anywhere that a QNX/QEMU run has happened.

The protocol test parses the qnx/ headers themselves and compares,
so a drift between the generated mirror and the reference
implementation fails here instead of drifting silently.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from mimforge import delivery, dossier, risk
from mimforge.codegen import (
    QNX_PROTOCOL_MESSAGES,
    generate_qnx_control_package,
    qnx_safety_parameters,
)
from mimforge.design import GantryParameters
from mimforge.models import SafetyLimits
from mimforge.templates import load_template_data

ROOT = Path(__file__).resolve().parents[1]
QNX = ROOT / "qnx"

TEMPLATE = load_template_data("pendulum")
PARAMS = GantryParameters()


def _package_files():
    assessment = delivery.build_assessment(TEMPLATE)
    bundle = delivery.generate_checked_code(TEMPLATE, PARAMS)
    return delivery.package_files(
        project_id="p1",
        project_title="Demo",
        template_name="pendulum",
        template_data=TEMPLATE,
        draft=None,
        lesson=None,
        assessment=assessment,
        params=PARAMS,
        code=bundle,
    )


def _parse_header_defines(path: Path, prefix: str) -> dict[str, int]:
    """Numeric enum/#define values from a qnx/ header, by name."""
    text = path.read_text(encoding="utf-8")
    found: dict[str, int] = {}
    for name, value in re.findall(
        r"\b(" + prefix + r"[A-Z0-9_]+)\s*=\s*(\d+)", text
    ):
        found[name] = int(value)
    for name, value in re.findall(
        r"#define\s+(" + prefix + r"[A-Z0-9_]+)\s+(\d+)", text
    ):
        found[name] = int(value)
    return found


# ------------------------------------------------------------ package


def test_package_contains_the_full_qnx_control_system():
    files = _package_files()
    for name in (
        "qnx/README_QNX.md",
        "qnx/controller_config.json",
        "qnx/safety_monitor_config.json",
        "qnx/safety_protocol.json",
        "qnx/safety_protocol.md",
        "qnx/priorities.json",
        "qnx/reference_manifest.json",
        "qnx/BUILD_RUN_QNX.md",
    ):
        assert name in files, name
    # The reference implementation ships verbatim from qnx/.
    for rel in (
        "include/safety_protocol.h",
        "include/safety_monitor.h",
        "include/mimforge_devctl.h",
        "src/main_monitor_qnx.c",
        "src/main_controller_qnx.c",
        "Makefile.qnx",
    ):
        key = f"qnx/reference/{rel}"
        assert key in files, key
        assert files[key] == (QNX / rel).read_bytes()
    monitor = json.loads(files["qnx/safety_monitor_config.json"])
    assert "independent safety monitor" in monitor["process"]
    controller = json.loads(files["qnx/controller_config.json"])
    assert controller["device_path"] == "/dev/mimforge"
    build = files["qnx/BUILD_RUN_QNX.md"].decode("utf-8")
    assert "make -f Makefile.qnx" in build
    assert "mimforge_safety_monitor_qnx" in build
    assert "mimforge_machine_controller_qnx 2.0" in build
    assert "gcc_ntox86_64" in build


def test_monitor_config_tracks_the_design_safety_parameters():
    base = generate_qnx_control_package(TEMPLATE, {})
    monitor = json.loads(base["qnx/safety_monitor_config.json"])
    assert monitor["speed_cap_mm_s"] == 250.0
    assert monitor["speed_cap_um_s"] == 250000
    assert monitor["heartbeat_interval_ms"] == 100
    assert monitor["heartbeat_deadline_ms"] == 300

    changed = generate_qnx_control_package(
        TEMPLATE,
        {},
        limits=SafetyLimits(max_tool_speed_mm_s=180.0),
        heartbeat_interval_ms=50,
    )
    monitor = json.loads(changed["qnx/safety_monitor_config.json"])
    assert monitor["speed_cap_mm_s"] == 180.0
    assert monitor["speed_cap_um_s"] == 180000
    assert monitor["heartbeat_interval_ms"] == 50
    assert monitor["heartbeat_deadline_ms"] == 150
    controller = json.loads(changed["qnx/controller_config.json"])
    assert controller["speed_cap_um_s"] == 180000
    assert controller["heartbeat_interval_ms"] == 50
    # The parameter helper itself is the single source.
    assert qnx_safety_parameters(
        {"max_tool_speed_mm_s": 120.0, "heartbeat_interval_ms": 25}
    ) == {
        "speed_cap_mm_s": 120.0,
        "speed_cap_um_s": 120000,
        "heartbeat_interval_ms": 25,
        "heartbeat_deadline_ms": 75,
        "heartbeat_deadline_rule": (
            "3x the heartbeat interval declared in HELLO"
        ),
    }


def test_protocol_definitions_match_the_qnx_headers():
    header_values: dict[str, int] = {}
    header_values.update(
        _parse_header_defines(QNX / "include" / "safety_protocol.h", "MF_")
    )
    header_values.update(
        _parse_header_defines(QNX / "include" / "mimforge_devctl.h", "MF_")
    )
    # Sanity: the parse actually found the protocol (not an empty
    # comparison that would pass vacuously).
    assert header_values["MF_MSG_MOTION_START"] == 3
    assert header_values["MF_STOP_CONTROLLER_LOST"] == 4
    assert header_values["MF_DCMD_TRIGGER_STOP"] == 3

    mirror = {name: code for _s, name, code in QNX_PROTOCOL_MESSAGES}
    assert mirror == header_values

    files = generate_qnx_control_package(TEMPLATE, {})
    protocol = json.loads(files["qnx/safety_protocol.json"])
    flat = {}
    for section in protocol["definitions"].values():
        flat.update(section)
    assert flat == header_values
    assert protocol["protocol_version"] == 1
    md = files["qnx/safety_protocol.md"]
    for name, code in header_values.items():
        assert f"{name} = {code}" in md


def test_priority_table_matches_the_qnx_mains():
    monitor_src = (QNX / "src" / "main_monitor_qnx.c").read_text()
    assert "sched_priority = 60" in monitor_src
    controller_src = (QNX / "src" / "main_controller_qnx.c").read_text()
    for call, prio in (
        ("resmgr_thread, 40", 40),
        ("gate_sim_thread, 45", 45),
        ("heartbeat_thread, 51", 51),
        ("control_thread, 50", 50),
    ):
        assert call in controller_src
    files = generate_qnx_control_package(TEMPLATE, {})
    priorities = json.loads(files["qnx/priorities.json"])["priorities"]
    values = {p["sched_fifo_priority"] for p in priorities}
    assert values == {60, 51, 50, 45, 40}


# ------------------------------------------------------------ dossier/panel


def _dossier_doc():
    from mimforge.bom import TIERS, PartsDB, generate_bom
    from mimforge.design import build_gantry

    db = PartsDB()
    part_ids = build_gantry(PARAMS).part_ids
    tier_boms = {
        tier: generate_bom(db, tier, part_ids) for tier in TIERS
    }
    assessment = delivery.build_assessment(TEMPLATE)
    assessment.design_fingerprint = delivery.fingerprint_design(PARAMS)
    risk.sign(assessment, "Ada Teacher")
    return dossier.build_dossier_html(
        project_title="Demo Bench",
        template_data=TEMPLATE,
        params=PARAMS,
        tier_boms=tier_boms,
        assessment=assessment,
        code=delivery.generate_checked_code(TEMPLATE, PARAMS),
        images={},
    )


def test_dossier_qnx_section_is_complete_and_labelled():
    doc = re.sub(r"\s+", " ", _dossier_doc())
    assert "QNX CONTROL SYSTEM" in doc
    assert "two processes over native QNX message passing" in doc
    assert "independent safety-monitor process" in doc
    assert "/dev/mimforge" in doc
    for prio in ("60", "51", "50", "45", "40"):
        assert prio in doc
    for scenario, reason in (
        ("Controller SIGKILLed mid-motion", "CONTROLLER_LOST"),
        ("Out-of-envelope command", "ENVELOPE"),
        ("Heartbeat stall", "HEARTBEAT_LOST"),
    ):
        assert scenario in doc and reason in doc
    assert "220 checks, 0 failures (93 timing + 127 safety)" in doc
    assert "host-verified" in doc.lower()
    assert "PENDING the QNX SDP 8.0 session" in doc


def test_deliver_panel_has_a_qnx_section():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from mimforge.ui.deliver import QNX_SUMMARY, DeliverPanel

    _app = QApplication.instance() or QApplication([])

    class _Host:
        pass

    panel = DeliverPanel(_Host())
    text = panel.qnx_view.toPlainText()
    assert text == QNX_SUMMARY
    assert "Two processes" in text
    assert "/dev/mimforge" in text
    assert "CONTROLLER_LOST" in text
    assert "host-verified" in text.lower()
    assert "PENDING the QNX SDP 8.0 session" in text
    panel.close()


# ------------------------------------------------------------ honesty scan

_FORBIDDEN_RUN_CLAIMS = (
    r"has been run on qnx",
    r"was run on qnx",
    r"ran on qnx",
    r"has been executed on qnx",
    r"was executed on qnx",
    r"executed on qnx",
    r"has been run under qemu",
    r"was run under qemu",
    r"ran under qemu",
    r"qemu run (completed| succeeded| passed)",
    r"successfully compiled with qcc",
    r"compiled with qcc and",
    r"cross-built and run",
    r"cross-build succeeded",
    r"on-target (run|execution) (completed|done|passed)",
)


def _assert_no_run_claim(text: str, where: str):
    lowered = text.lower()
    # Negated status phrases ("have not been executed on QNX")
    # are the honest labels, not claims: a match counts only when
    # no negation appears in the words immediately before it
    # (sentence splitting is unreliable here -- file names and
    # version numbers contain periods).
    for pattern in _FORBIDDEN_RUN_CLAIMS:
        for match in re.finditer(pattern, lowered):
            window = lowered[max(0, match.start() - 60):match.start()]
            assert re.search(r"\b(not|never|n't)\b", window), (
                where,
                pattern,
                match.group(0),
            )


def test_no_text_claims_an_on_qnx_or_qemu_run():
    files = _package_files()
    for name, blob in files.items():
        # qnx/reference/ ships the qnx/ tree verbatim (including its
        # own negated status sentences); the scan covers the text
        # this workstream generates.
        if name.startswith("qnx/reference/"):
            continue
        if name.endswith((".json", ".md", ".py")):
            _assert_no_run_claim(blob.decode("utf-8"), name)
    _assert_no_run_claim(_dossier_doc(), "dossier")
    for doc_name in ("README.md", "docs/SUBMISSION.md"):
        _assert_no_run_claim(
            (ROOT / doc_name).read_text(encoding="utf-8"), doc_name
        )
    from mimforge.ui.deliver import QNX_SUMMARY

    _assert_no_run_claim(QNX_SUMMARY, "deliver panel")


def test_qnx_section_is_per_practical_and_shares_the_spec_cap():
    from mimforge.dossier import (
        _qnx_limits_from_specification,
        build_specification,
        qnx_section_html,
    )
    from mimforge.models import SafetyLimits
    from mimforge.templates import load_template_data

    # The pendulum counts cycles; nothing else does.
    pendulum = qnx_section_html(
        template_data=load_template_data("pendulum")
    )
    assert "20 cycles" in pendulum
    assert "2 optical-gate edges per cycle" in pendulum
    titration = qnx_section_html(
        template_data=load_template_data("titration")
    )
    assert "carries no cycle counting" in titration
    assert "target_cycles" in titration
    assert "20 cycles" not in titration
    assert "2 optical-gate edges" not in titration
    # The cap in the section is the design's own cap: a spec
    # built with a 180 mm/s limit shows 180 in both places.
    spec = build_specification(
        project_title="T",
        template_data=load_template_data("pendulum"),
        params=None,
        tier_boms={},
        assessment=None,
        code=None,
    )
    limits = _qnx_limits_from_specification(spec)
    assert limits is not None
    assert limits.max_tool_speed_mm_s == pytest.approx(
        SafetyLimits().max_tool_speed_mm_s
    )
    section = qnx_section_html(limits=limits)
    assert (
        f"{SafetyLimits().max_tool_speed_mm_s:.0f} mm/s" in section
    )
    custom = qnx_section_html(
        limits=SafetyLimits(max_tool_speed_mm_s=180.0)
    )
    assert "180 mm/s" in custom
    assert "250 mm/s" not in custom


def test_qnx_controller_config_is_per_practical():
    import json

    from mimforge.codegen import generate_qnx_control_package
    from mimforge.templates import load_template_data

    pendulum = generate_qnx_control_package(
        load_template_data("pendulum")
    )
    timing = json.loads(
        pendulum["qnx/controller_config.json"]
    )["timing_controller"]
    assert timing["target_cycles"] == 20
    assert timing["edges_per_cycle"] == 2
    assert "mimforge_machine_controller_qnx 2.0" in (
        pendulum["qnx/BUILD_RUN_QNX.md"]
    )
    # No other practical carries the pendulum's timing values.
    for key in ("titration", "density", "optics", "hooke"):
        package = generate_qnx_control_package(
            load_template_data(key)
        )
        timing = json.loads(
            package["qnx/controller_config.json"]
        )["timing_controller"]
        assert "target_cycles" not in timing, key
        assert "edges_per_cycle" not in timing, key
        assert "No cycle counting" in timing["note"], key
        assert "mimforge_machine_controller_qnx 2.0" not in (
            package["qnx/BUILD_RUN_QNX.md"]
        ), key
        assert "no cycle counting" in (
            package["qnx/BUILD_RUN_QNX.md"].lower()
        ), key
