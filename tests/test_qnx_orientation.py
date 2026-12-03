"""Workstream I — QNX orientation of the app <-> QNX integration.

The generated control package, the Deliver panel's QNX summary and
the production dossier must present the FULL two-process QNX
control system (machine controller + independent safety monitor),
with the speed cap and heartbeat taken from the design's own
safety parameters (``SafetyLimits.max_tool_speed_mm_s`` in
``mimforge.models``; heartbeat default from the qnx/ protocol
header), the safety-protocol definitions mirrored from the qnx/
headers, and the Makefile.qnx / QEMU build/run route.

Honesty guard: every surface is labelled host-verified, with the
on-target QEMU evidence step PENDING the QNX SDP session. No
surface may claim a completed on-target run — the guard below is
phrased so the honest negated wording ("have not been executed on
QNX or under QEMU") passes while affirmative claims fail.
"""

from __future__ import annotations

import json
import re

from mimforge import delivery, dossier, risk
from mimforge.bom import TIERS, PartsDB, generate_bom
from mimforge.codegen import (
    generate_qnx_control_package,
    qnx_summary_lines,
)
from mimforge.design import GantryParameters, build_gantry
from mimforge.models import SafetyLimits
from mimforge.templates import load_template_data

TEMPLATE = load_template_data("pendulum")  # a template design, as data
PARAMS = GantryParameters()


def _package(limits=None, heartbeat_interval_ms=None):
    return generate_qnx_control_package(
        TEMPLATE,
        delivery.design_parameters(PARAMS),
        limits=limits,
        heartbeat_interval_ms=heartbeat_interval_ms,
    )


# ------------------------------------------------------------- package


def test_package_contains_both_controller_and_monitor_configurations():
    files = _package()
    assert "qnx/controller_config.json" in files
    assert "qnx/safety_monitor_config.json" in files
    controller = json.loads(files["qnx/controller_config.json"])
    monitor = json.loads(files["qnx/safety_monitor_config.json"])
    # Two distinct processes, not the old single-controller framing.
    assert "machine controller" in controller["process"]
    assert "independent safety monitor" in monitor["process"]
    assert "never moves anything" in monitor["process"]
    assert controller["device_path"] == "/dev/mimforge"


def test_package_cap_and_heartbeat_match_the_design_safety_parameters():
    design_limits = SafetyLimits()
    files = _package(limits=design_limits)
    controller = json.loads(files["qnx/controller_config.json"])
    monitor = json.loads(files["qnx/safety_monitor_config.json"])
    cap_um_s = int(round(design_limits.max_tool_speed_mm_s * 1000))
    assert monitor["speed_cap_mm_s"] == design_limits.max_tool_speed_mm_s
    assert monitor["speed_cap_um_s"] == cap_um_s == 250000
    assert controller["speed_cap_um_s"] == cap_um_s
    # Heartbeat: the protocol header's default interval, deadline 3x.
    assert monitor["heartbeat_interval_ms"] == 100
    assert monitor["heartbeat_deadline_ms"] == 300
    assert controller["heartbeat_interval_ms"] == 100

    # Not hard-coded copies: changing the design's safety
    # parameters changes both generated configurations.
    changed = _package(
        limits=SafetyLimits(max_tool_speed_mm_s=160.0),
        heartbeat_interval_ms=40,
    )
    monitor = json.loads(changed["qnx/safety_monitor_config.json"])
    controller = json.loads(changed["qnx/controller_config.json"])
    assert monitor["speed_cap_mm_s"] == 160.0
    assert monitor["speed_cap_um_s"] == 160000
    assert monitor["heartbeat_interval_ms"] == 40
    assert monitor["heartbeat_deadline_ms"] == 120
    assert controller["speed_cap_um_s"] == 160000
    assert controller["heartbeat_interval_ms"] == 40


def test_package_carries_the_safety_protocol_definitions():
    files = _package()
    protocol = json.loads(files["qnx/safety_protocol.json"])
    flat: dict[str, int] = {}
    for section in protocol["definitions"].values():
        flat.update(section)
    for name in (
        "MF_MSG_HELLO",
        "MF_MSG_HEARTBEAT",
        "MF_MSG_MOTION_START",
        "MF_MSG_MOTION_END",
        "MF_MSG_QUERY_STATE",
        "MF_MSG_RESET",
        "MF_MSG_ESTOP",
        "MF_REPLY_ERR_ENVELOPE",
        "MF_MON_STOPPED",
        "MF_STOP_HEARTBEAT_LOST",
        "MF_STOP_ENVELOPE",
        "MF_STOP_CONTROLLER_LOST",
        "MF_DCMD_SET_TARGET",
        "MF_DCMD_GET_STATE",
        "MF_DCMD_TRIGGER_STOP",
    ):
        assert name in flat, name
    assert flat["MF_MSG_MOTION_START"] == 3
    assert flat["MF_STOP_CONTROLLER_LOST"] == 4
    assert protocol["protocol_version"] == 1
    md = files["qnx/safety_protocol.md"]
    assert "MF_MSG_MOTION_START = 3" in md
    assert "MF_DCMD_TRIGGER_STOP = 3" in md


def test_package_build_run_instructions_follow_the_makefile_qnx_route():
    build = _package()["qnx/BUILD_RUN_QNX.md"]
    assert "make -f Makefile.qnx" in build
    assert "QEMU" in build
    assert "QNX SDP 8.0" in build
    assert "qcc" in build
    assert "gcc_ntox86_64" in build
    assert "qnxsdp-env.sh" in build
    assert "mimforge_safety_monitor_qnx" in build
    assert "mimforge_machine_controller_qnx" in build
    # Start order from qnx/README.md: safety authority first.
    assert build.index("mimforge_safety_monitor_qnx") < build.index(
        "./mimforge_machine_controller_qnx"
    )


def test_signed_package_includes_the_qnx_reference_sources():
    assessment = delivery.build_assessment(TEMPLATE)
    bundle = delivery.generate_checked_code(TEMPLATE, PARAMS)
    files = delivery.package_files(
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
    from pathlib import Path

    qnx_root = Path(__file__).resolve().parents[1] / "qnx"
    for rel in ("include/safety_protocol.h", "src/safety_monitor.c",
                "Makefile.qnx"):
        key = f"qnx/reference/{rel}"
        assert key in files, key
        assert files[key] == (qnx_root / rel).read_bytes()


# ------------------------------------------------------------- dossier


def _dossier_html() -> str:
    db = PartsDB()
    part_ids = build_gantry(PARAMS).part_ids
    tier_boms = {tier: generate_bom(db, tier, part_ids) for tier in TIERS}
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


def test_dossier_contains_the_qnx_section_labelled_host_verified():
    doc = re.sub(r"\s+", " ", _dossier_html())
    assert "QNX CONTROL SYSTEM" in doc
    assert "two processes over native QNX message passing" in doc
    assert "independent safety-monitor process" in doc
    assert "/dev/mimforge" in doc
    # Priority table (SCHED_FIFO, from the qnx/ mains).
    for role, prio in (
        ("Safety-monitor process", "60"),
        ("heartbeat thread", "51"),
        ("control thread", "50"),
    ):
        assert role in doc and prio in doc
    # The three latched fault-injection scenarios, with reasons.
    for scenario, reason in (
        ("Controller SIGKILLed mid-motion", "CONTROLLER_LOST"),
        ("Out-of-envelope command", "ENVELOPE"),
        ("Heartbeat stall", "HEARTBEAT_LOST"),
    ):
        assert scenario in doc and reason in doc
    # Evidence wording: host-verified, on-target step pending.
    assert "host-verified" in doc.lower()
    assert "PENDING the QNX SDP 8.0 session" in doc
    assert "have not been compiled with" in doc
    assert "have not been executed on QNX or under QEMU" in doc


# -------------------------------------------------------- honesty guard

# Affirmative on-target claims that must never appear. Phrased to
# avoid the honest negated status sentences: those say "have not
# been compiled with qcc" / "have not been executed on QNX or under
# QEMU" / "not compiled", which none of these patterns match
# (the compiled/executed patterns below additionally require the
# claim NOT be preceded by a negation within the same window).
_FORBIDDEN_PHRASES = (
    "runs on qnx",
    "running on qnx",
    "tested on qnx hardware",
    "tested on qnx",
    "qemu-verified",
    "qemu verified",
    "verified on qnx",
    "verified under qemu",
    "successfully runs",
    "runs successfully on",
)

_NEGATION_AWARE_PATTERNS = (
    r"compiled with qcc",
    r"executed on qnx",
    r"executed under qemu",
    r"run under qemu",
    r"ran on qnx",
)


def _assert_no_forbidden_claims(text: str, where: str) -> None:
    lowered = text.lower()
    for phrase in _FORBIDDEN_PHRASES:
        assert phrase not in lowered, (where, phrase)
    for pattern in _NEGATION_AWARE_PATTERNS:
        for match in re.finditer(pattern, lowered):
            window = lowered[max(0, match.start() - 60):match.start()]
            assert re.search(r"\b(not|never|n't|no)\b", window), (
                where,
                pattern,
                match.group(0),
            )


def test_no_forbidden_on_target_claims_in_package_or_dossier():
    for name, text in _package().items():
        _assert_no_forbidden_claims(text, name)
    _assert_no_forbidden_claims(_dossier_html(), "dossier")
    _assert_no_forbidden_claims(
        "\n".join(qnx_summary_lines()), "deliver panel summary"
    )
    # The honest labels the guard must let through are present.
    joined = "\n".join(_package().values()).lower()
    assert "host-verified" in joined
    assert "pending the qnx sdp 8.0 session" in joined
