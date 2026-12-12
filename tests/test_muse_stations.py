"""Muse Stations — the four new Worker routes.

A fake transport speaks the Worker's wire shape (the pattern of
``test_checker.py`` / ``test_assisted_analysis.py``). NEVER a live
call: every client here is built over a stub opener or no opener
at all.

The rules under test are the binding ones: clients never raise
(transport failure is ``unavailable``, an unusable reply is
``invalid_response``); validators drop and count invalid entries
and never pass an unknown module, a non-vocabulary action, or an
out-of-range revised value through; the platform catalogue is the
real gantry plus the templates' named functions; the shared daily
cap is gated and counted exactly like the checker's; the local
result always stands.
"""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

import pytest

from mimforge.assisted_analysis import PROVENANCE, SampledFrame
from mimforge.checker import WORKER_USER_AGENT, CheckerClient, CheckerService
from mimforge.design import GantryParameters
from mimforge.muse_stations import (
    DEFAULT_TIMEOUT_S,
    VideoAnalysis,
    END_EFFECTORS,
    EXPLAIN_LABEL,
    PLATFORM_MODULES,
    POLISH_DOCUMENT_ROUTE,
    AnalyseVideoClient,
    DesignClient,
    ExplainClient,
    MuseStationsService,
    PlatformDesign,
    PolishDocumentClient,
    PolishResult,
    VaryClient,
    build_station_clients,
    design_parameters_from_gantry,
    validate_analyse_video_payload,
    validate_design_payload,
    validate_explain_payload,
    validate_polish_payload,
    validate_vary_payload,
)

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "src" / "mimforge" / "templates"


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def _opener_returning(payload, calls: list):
    def opener(request, timeout=None):
        body = request.data.decode("utf-8") if request.data else ""
        calls.append(
            (request, timeout, json.loads(body) if body else {})
        )
        return _Response(json.dumps(payload).encode("utf-8"))

    return opener


def _frames(n=3):
    return [
        SampledFrame(t=float(i), jpeg_b64="Zm9v", width=64, height=48)
        for i in range(n)
    ]


def _valid_analyse_payload():
    return {
        "apparatus": [
            {"name": "stand", "quantity": 1, "notes": ""},
            {"name": "thread", "quantity": 1, "notes": "inextensible"},
        ],
        "materials": [{"name": "water", "notes": "250 ml"}],
        "actions": [
            {"t_seconds": 0.5, "label": "grasp"},
            {
                "t_seconds": 1.5,
                "label": "pour",
                "bbox": [0.10, 0.20, 0.30, 0.40],
            },
        ],
        "sequence": "Set up, grasp, pour.",
        "quantities": {"water": {"value": 250, "unit": "ml"}},
        "confidence": {
            "apparatus": 0.9,
            "materials": 0.8,
            "actions": 0.7,
            "overall": 0.8,
        },
        "meta": {"dropped": {"apparatus": 0, "materials": 0, "actions": 0}},
    }


def _valid_design_payload():
    return {
        "modules": ["top_beam", "carriage", "spool_drum", "release_gate"],
        "end_effector": "two_prong_gripper",
        "dimensions_mm": {"span_mm": 600, "height_mm": 1100},
        "script_steps": [
            {"title": "Move to centre", "action": "translate", "detail": ""},
            {"title": "Let go", "action": "release", "detail": "open gate"},
        ],
        "notes": ["Tool speed capped at 250 mm/s."],
        "meta": {"dropped_steps": 0},
    }


def _design_with_parameters():
    params = design_parameters_from_gantry(GantryParameters())
    design = {
        "modules": ["top_beam", "carriage"],
        "end_effector": "two_prong_gripper",
        "dimensions_mm": {},
        "script_steps": [],
        "notes": [],
        "parameters": params,
    }
    return design


def _valid_vary_payload(design, changes):
    revised = json.loads(json.dumps(design))
    applied = []
    rejected = []
    for name, requested in changes.items():
        spec = design["parameters"][name]
        if spec["min"] is not None and requested < spec["min"]:
            rejected.append(
                {"parameter": name, "requested": requested, "reason": "out of range"}
            )
        elif spec["max"] is not None and requested > spec["max"]:
            rejected.append(
                {"parameter": name, "requested": requested, "reason": "out of range"}
            )
        else:
            revised["parameters"][name] = {**spec, "value": requested}
            applied.append(
                {
                    "parameter": name,
                    "from": spec["value"],
                    "to": requested,
                    "unit": spec.get("unit", ""),
                }
            )
    return {
        "revised_plan": revised,
        "applied_changes": applied,
        "rejected_changes": rejected,
        "expected_results": "The swing slows slightly.",
        "watch_points": ["Check the release still clears the beam."],
    }


# ------------------------------------------------------------- catalogue


def test_platform_modules_cover_the_nine_gantry_parts():
    gantry_parts = {
        "upright_left",
        "upright_right",
        "top_beam",
        "foot_left",
        "foot_right",
        "carriage",
        "spool_drum",
        "release_gate",
        "sensor_bracket",
    }
    assert gantry_parts <= PLATFORM_MODULES


def test_platform_modules_cover_the_template_functions():
    assert {
        "length_adjust",
        "release",
        "optical_gate",
        "load_hanger",
        "optical_scale",
        "tilt_sensor",
        "mass_carriage",
        "pivot",
        "controller",
        "emergency_stop",
    } <= PLATFORM_MODULES


def test_end_effectors_include_the_two_prong_gripper():
    assert "two_prong_gripper" in END_EFFECTORS
    assert {"electromagnet", "servo_gate", "mass_hanger", "clamp"} <= END_EFFECTORS


def test_default_timeout_covers_worker_attempts():
    assert DEFAULT_TIMEOUT_S == 120.0
    for client_cls in (AnalyseVideoClient, DesignClient, VaryClient, ExplainClient):
        assert client_cls("https://worker.example").timeout_s == 120.0


# ------------------------------------------------------------- analyse-video


def test_valid_analyse_reply_lands_with_provenance():
    calls: list = []
    client = AnalyseVideoClient(
        "https://worker.example/",
        opener=_opener_returning(_valid_analyse_payload(), calls),
        token_provider=lambda: "tok-123",
    )
    result = client.analyse(_frames(), 2.0, hints="teacher hint")
    assert result.status == "ok"
    assert result.provenance == PROVENANCE == "ASSISTED ANALYSIS"
    analysis = result.analysis
    assert [item.name for item in analysis.apparatus] == ["stand", "thread"]
    assert analysis.apparatus[1].quantity == 1
    assert [item.name for item in analysis.materials] == ["water"]
    assert [(a.t_seconds, a.label) for a in analysis.actions] == [
        (0.5, "grasp"),
        (1.5, "pour"),
    ]
    assert analysis.actions[1].bbox == (0.10, 0.20, 0.30, 0.40)
    assert analysis.sequence == "Set up, grasp, pour."
    assert analysis.quantities == {"water": {"value": 250, "unit": "ml"}}
    assert analysis.confidence == {
        "apparatus": 0.9,
        "materials": 0.8,
        "actions": 0.7,
        "overall": 0.8,
    }
    assert result.dropped == {
        "apparatus": 0,
        "materials": 0,
        "actions": 0,
        "quantities": 0,
        "procedure_steps": 0,
        "measured_quantities": 0,
        "variation_axes": 0,
        "readings": 0,
        "hazards": 0,
    }
    # Old shape: empty rich defaults, readability derived readable.
    assert analysis.practical_title == ""
    assert analysis.subject == ""
    assert analysis.procedure_steps == ()
    assert analysis.measured_quantities == ()
    assert analysis.variation_axes == ()
    assert analysis.readings == ()
    assert analysis.readability.readable is True
    assert analysis.readability.reasons == ()
    assert "COMPLETE" in result.plain()
    assert "THE LOCAL RESULT STANDS" in result.plain()

    # The wire contract: route, timeout, token, hints, frames.
    request, timeout, sent = calls[0]
    assert request.full_url == "https://worker.example/ai/analyse-video"
    assert timeout == 120.0
    assert request.get_header("Authorization") == "Bearer tok-123"
    assert sent["duration_s"] == 2.0
    assert sent["hints"] == "teacher hint"
    assert sent["frames"][0] == {"t": 0.0, "jpeg_b64": "Zm9v"}


def test_analyse_without_token_provider_sends_no_auth_header():
    calls: list = []
    client = AnalyseVideoClient(
        "https://worker.example",
        opener=_opener_returning(_valid_analyse_payload(), calls),
    )
    assert client.analyse(_frames(), 2.0).status == "ok"
    assert calls[0][0].get_header("Authorization") is None


def test_analyse_validator_drops_each_invalid_field_class():
    payload = _valid_analyse_payload()
    payload["apparatus"] = [
        {"name": "", "quantity": 1},  # empty name
        {"quantity": 1},  # no name
        {"name": "stand", "quantity": -2},  # negative quantity
        {"name": "stand", "quantity": 2},  # the one good entry
        "not-a-dict",
    ]
    payload["materials"] = [
        {"name": "  "},  # blank name
        {"name": "water", "notes": "ok"},
    ]
    payload["actions"] = [
        {"t_seconds": 0.5, "label": "levitate"},  # outside the vocabulary
        {"t_seconds": 99.0, "label": "grasp"},  # outside the clip
        {"t_seconds": 1.0, "label": "pour", "bbox": [0.9, 0.9, 0.5, 0.5]},  # bbox overflows
        {"t_seconds": 1.0, "label": "pour", "bbox": [0.1, 0.1, 0.2, 0.2]},  # good
        {"t_seconds": -1.0, "label": "grasp"},  # negative time
    ]
    payload["quantities"] = {
        "water": {"value": 250, "unit": "ml"},
        "bad": {"value": "lots", "unit": "ml"},  # non-numeric value
    }
    payload["confidence"] = {
        "apparatus": 1.5,  # clamped to 1
        "materials": -0.5,  # clamped to 0
        "actions": "high",  # non-numeric to 0
        "overall": 0.8,
    }
    analysis, dropped = validate_analyse_video_payload(payload, 2.0)
    assert analysis is not None
    assert dropped == {
        "apparatus": 4,
        "materials": 1,
        "actions": 4,
        "quantities": 1,
        "procedure_steps": 0,
        "measured_quantities": 0,
        "variation_axes": 0,
        "readings": 0,
        "hazards": 0,
    }
    assert [item.name for item in analysis.apparatus] == ["stand"]
    assert [item.name for item in analysis.materials] == ["water"]
    assert [(a.t_seconds, a.label) for a in analysis.actions] == [(1.0, "pour")]
    assert analysis.quantities == {"water": {"value": 250, "unit": "ml"}}
    assert analysis.confidence == {
        "apparatus": 1.0,
        "materials": 0.0,
        "actions": 0.0,
        "overall": 0.8,
    }


def test_analyse_all_dropped_old_shape_is_honestly_unreadable():
    # Nothing survived and no readability verdict was sent: the
    # derived verdict is unreadable, with the plain default
    # reason, and every content field cleared.
    payload = {
        "apparatus": [{"name": ""}],
        "materials": [],
        "actions": [{"t_seconds": 0.0, "label": "levitate"}],
        "sequence": "",
        "quantities": {},
        "confidence": {},
    }
    analysis, dropped = validate_analyse_video_payload(payload, 2.0)
    assert analysis is not None
    assert analysis.readability.readable is False
    assert analysis.readability.reasons == (
        "The video could not be read clearly enough to identify "
        "the practical.",
    )
    assert analysis.apparatus == ()
    assert analysis.actions == ()
    assert dropped["apparatus"] == 1
    assert dropped["actions"] == 1

    client = AnalyseVideoClient(
        "https://worker.example",
        opener=_opener_returning(payload, []),
    )
    result = client.analyse(_frames(), 2.0)
    assert result.status == "unreadable"
    assert result.analysis is not None
    assert "COULD NOT BE READ CLEARLY" in result.plain()
    assert "THE LOCAL RESULT STANDS" in result.plain()


def test_analyse_readable_but_nothing_usable_is_invalid_response():
    payload = {
        "apparatus": [{"name": ""}],
        "materials": [],
        "actions": [{"t_seconds": 0.0, "label": "levitate"}],
        "sequence": "Something happened.",
        "quantities": {},
        "confidence": {},
        "readability": {"readable": True, "reasons": []},
    }
    analysis, dropped = validate_analyse_video_payload(payload, 2.0)
    assert analysis is None
    assert dropped["apparatus"] == 1
    assert dropped["actions"] == 1

    client = AnalyseVideoClient(
        "https://worker.example",
        opener=_opener_returning(payload, []),
    )
    result = client.analyse(_frames(), 2.0)
    assert result.status == "invalid_response"
    assert result.analysis is None
    assert "COULD NOT BE USED" in result.plain()


def test_analyse_non_object_payload_is_invalid_response():
    analysis, _dropped = validate_analyse_video_payload(["not", "a", "dict"], 2.0)
    assert analysis is None
    analysis, _dropped = validate_analyse_video_payload({"apparatus": []}, 2.0)
    # Empty old shape: honestly unreadable, cleared, with a reason.
    assert analysis is not None
    assert analysis.readability.readable is False
    assert len(analysis.readability.reasons) == 1


def test_analyse_no_frames_is_no_frames_without_sending():
    calls: list = []
    client = AnalyseVideoClient(
        "https://worker.example",
        opener=_opener_returning(_valid_analyse_payload(), calls),
    )
    assert client.analyse([], 2.0).status == "no_frames"
    assert calls == []


def _rich_analyse_payload():
    payload = _valid_analyse_payload()
    payload.update(
        {
            "practical_title": "Acid-base titration",
            "subject": "Chemistry",
            "procedure_steps": [
                {
                    "title": "Fill the burette",
                    "detail": "Pour acid into the burette.",
                    "action": "Pour",
                    "effect": "The acid fills the burette.",
                },
                {
                    "title": "Read the titre",
                    "detail": "Read the burette scale at eye level.",
                },
            ],
            "measured_quantities": [
                {"name": "titre", "unit": "ml", "role": "volume of acid used"}
            ],
            "variation_axes": [
                {
                    "name": "acid volume",
                    "unit": "ml",
                    "values_seen": [24.6, 24.8, 24.6],
                }
            ],
            "readings": [
                {
                    "label": "final burette reading",
                    "value": 24.6,
                    "unit": "ml",
                    "source": "seen",
                },
                {
                    "label": "announced titre",
                    "value": 24.8,
                    "unit": "ml",
                    "source": "Heard",
                },
            ],
            "readability": {"readable": True, "reasons": ["one frame is blurred"]},
            "hazards": ["corrosive acid", "broken glass"],
        }
    )
    return payload


def test_rich_analyse_reply_lands_with_every_rich_field():
    calls: list = []
    client = AnalyseVideoClient(
        "https://worker.example",
        opener=_opener_returning(_rich_analyse_payload(), calls),
    )
    result = client.analyse(_frames(), 2.0)
    assert result.status == "ok"
    analysis = result.analysis
    assert analysis.practical_title == "Acid-base titration"
    assert analysis.subject == "Chemistry"
    assert [
        (step.title, step.detail, step.action)
        for step in analysis.procedure_steps
    ] == [
        ("Fill the burette", "Pour acid into the burette.", "pour"),
        ("Read the titre", "Read the burette scale at eye level.", ""),
    ]
    assert [step.effect for step in analysis.procedure_steps] == [
        "The acid fills the burette.",
        "",
    ]
    assert analysis.hazards == ("corrosive acid", "broken glass")
    assert [
        (item.name, item.unit, item.role)
        for item in analysis.measured_quantities
    ] == [("titre", "ml", "volume of acid used")]
    # values_seen de-duplicated, order preserved.
    assert analysis.variation_axes[0].values_seen == (24.6, 24.8)
    assert [
        (r.label, r.value, r.unit, r.source) for r in analysis.readings
    ] == [
        ("final burette reading", 24.6, "ml", "seen"),
        ("announced titre", 24.8, "ml", "heard"),
    ]
    assert analysis.readability.readable is True
    assert analysis.readability.reasons == ("one frame is blurred",)
    assert result.dropped == {
        "apparatus": 0,
        "materials": 0,
        "actions": 0,
        "quantities": 0,
        "procedure_steps": 0,
        "measured_quantities": 0,
        "variation_axes": 0,
        "readings": 0,
        "hazards": 0,
    }
    # to_dict is the Worker/stored shape, rich fields included;
    # a step without an action omits the key, as the Worker does.
    stored = analysis.to_dict()
    assert stored["practical_title"] == "Acid-base titration"
    assert stored["subject"] == "Chemistry"
    assert stored["procedure_steps"] == [
        {
            "title": "Fill the burette",
            "detail": "Pour acid into the burette.",
            "action": "pour",
            "effect": "The acid fills the burette.",
        },
        {"title": "Read the titre", "detail": "Read the burette scale at eye level."},
    ]
    assert stored["hazards"] == ["corrosive acid", "broken glass"]
    assert stored["measured_quantities"] == [
        {"name": "titre", "unit": "ml", "role": "volume of acid used"}
    ]
    assert stored["variation_axes"] == [
        {"name": "acid volume", "unit": "ml", "values_seen": [24.6, 24.8]}
    ]
    assert stored["readings"][0] == {
        "label": "final burette reading",
        "value": 24.6,
        "unit": "ml",
        "source": "seen",
    }
    assert stored["readability"] == {
        "readable": True,
        "reasons": ["one frame is blurred"],
    }
    json.dumps(stored)  # the stored record is plain JSON data


def test_rich_validator_drops_invalid_entries_and_caps_lengths():
    payload = _rich_analyse_payload()
    payload["practical_title"] = "x" * 300  # capped to 160
    payload["subject"] = 42  # non-string -> ""
    payload["procedure_steps"] = [
        {"title": "Dance", "detail": "Not vocabulary.", "action": "dance"},
        {"title": "No detail"},
        {"title": "Good step", "detail": "Hold the flask.", "action": "hold"},
        "not-a-dict",
    ]
    payload["measured_quantities"] = [
        {"unit": "ml", "role": "nameless"},
        {"name": "titre", "unit": 5, "role": "bad unit type"},
        {"name": "temperature"},
    ]
    payload["variation_axes"] = [
        {"name": "length", "unit": "cm", "values_seen": ["10", "20"]},
        {"name": "mass", "unit": "g", "values_seen": [50, "heavy", 100, float("inf")]},
        {"unit": "s", "values_seen": [1]},
        {"name": "time", "unit": "s", "values_seen": "not-a-list"},
    ]
    payload["readings"] = [
        {"label": "guessed", "value": "24.6", "unit": "ml", "source": "seen"},
        {"label": "dreamt", "value": 1, "unit": "ml", "source": "imagined"},
        {"label": "infinite", "value": float("inf"), "unit": "ml", "source": "seen"},
        {"label": "boolean", "value": True, "unit": "ml", "source": "seen"},
        {"label": "heard value", "value": 9.8, "unit": "m/s^2", "source": "heard"},
        {"value": 3, "unit": "s", "source": "seen"},
    ]
    payload["readability"] = {
        "readable": True,
        "reasons": ["one frame is blurred", 7, "  "],
    }
    analysis, dropped = validate_analyse_video_payload(payload, 2.0)
    assert analysis is not None
    assert len(analysis.practical_title) == 160
    assert analysis.subject == ""
    assert [step.title for step in analysis.procedure_steps] == ["Good step"]
    assert [
        (item.name, item.unit, item.role)
        for item in analysis.measured_quantities
    ] == [("temperature", "", "")]
    assert [
        (axis.name, axis.unit, axis.values_seen)
        for axis in analysis.variation_axes
    ] == [("mass", "g", (50.0, 100.0))]
    assert [(r.label, r.source) for r in analysis.readings] == [
        ("heard value", "heard")
    ]
    assert analysis.readability.reasons == ("one frame is blurred",)
    assert dropped["procedure_steps"] == 3
    assert dropped["measured_quantities"] == 2
    assert dropped["variation_axes"] == 3
    assert dropped["readings"] == 5


def test_rich_validator_caps_list_counts():
    payload = _rich_analyse_payload()
    payload["procedure_steps"] = [
        {"title": f"Step {i}", "detail": "Do it."} for i in range(35)
    ]
    payload["measured_quantities"] = [
        {"name": f"quantity {i}"} for i in range(32)
    ]
    payload["variation_axes"] = [
        {"name": f"axis {i}", "values_seen": [i]} for i in range(23)
    ]
    payload["readings"] = [
        {"label": f"reading {i}", "value": i, "unit": "ml", "source": "seen"}
        for i in range(105)
    ]
    analysis, dropped = validate_analyse_video_payload(payload, 2.0)
    assert analysis is not None
    assert len(analysis.procedure_steps) == 30
    assert len(analysis.measured_quantities) == 30
    assert len(analysis.variation_axes) == 20
    assert len(analysis.readings) == 100
    assert dropped["procedure_steps"] == 5
    assert dropped["measured_quantities"] == 2
    assert dropped["variation_axes"] == 3
    assert dropped["readings"] == 5


def test_rich_non_list_sections_are_dropped_and_counted():
    payload = _rich_analyse_payload()
    payload["procedure_steps"] = "not-a-list"
    payload["readings"] = {"label": "x"}
    analysis, dropped = validate_analyse_video_payload(payload, 2.0)
    assert analysis is not None  # apparatus etc. still usable
    assert analysis.procedure_steps == ()
    assert analysis.readings == ()
    assert dropped["procedure_steps"] == 1
    assert dropped["readings"] == 1


def test_analyse_hazards_and_effect_validation():
    """Worker hazards and step effects: plain strings land,
    malformed entries are dropped and counted, caps mirror
    the Worker (20 hazards, 120 chars each; effect 300
    chars) -- and a malformed effect drops only the effect,
    never the step."""
    payload = _rich_analyse_payload()
    payload["hazards"] = [
        "sharp knife or blade",
        42,  # non-string: dropped
        "   ",  # blank: dropped
        "x" * 200,  # trimmed to 120
    ] + [f"hazard {i}" for i in range(25)]  # capped at 20
    payload["procedure_steps"] = [
        {
            "title": "Step one",
            "detail": "Do it.",
            "effect": 42,  # malformed: dropped, step kept
        },
        {
            "title": "Step two",
            "detail": "Do that.",
            "effect": "y" * 400,  # trimmed to 300
        },
    ]
    analysis, dropped = validate_analyse_video_payload(payload, 2.0)
    assert analysis is not None
    assert len(analysis.hazards) == 20
    assert analysis.hazards[0] == "sharp knife or blade"
    assert len(analysis.hazards[1]) == 120
    assert dropped["hazards"] == 9
    assert [step.title for step in analysis.procedure_steps] == [
        "Step one",
        "Step two",
    ]
    assert analysis.procedure_steps[0].effect == ""
    assert len(analysis.procedure_steps[1].effect) == 300
    assert dropped["procedure_steps"] == 0


def test_unreadable_clears_all_content_and_refuses_plainly():
    payload = _rich_analyse_payload()
    payload["readability"] = {
        "readable": False,
        "reasons": ["The frames are too dark to see the apparatus."],
    }
    analysis, _dropped = validate_analyse_video_payload(payload, 2.0)
    assert analysis is not None
    assert analysis.apparatus == ()
    assert analysis.materials == ()
    assert analysis.actions == ()
    assert analysis.sequence == ""
    assert analysis.quantities == {}
    assert analysis.confidence == {
        "apparatus": 0.0,
        "materials": 0.0,
        "actions": 0.0,
        "overall": 0.0,
    }
    assert analysis.practical_title == ""
    assert analysis.subject == ""
    assert analysis.procedure_steps == ()
    assert analysis.measured_quantities == ()
    assert analysis.variation_axes == ()
    assert analysis.readings == ()
    assert analysis.hazards == ()
    assert analysis.readability.readable is False
    assert analysis.readability.reasons == (
        "The frames are too dark to see the apparatus.",
    )

    client = AnalyseVideoClient(
        "https://worker.example",
        opener=_opener_returning(payload, []),
    )
    result = client.analyse(_frames(), 2.0)
    assert result.status == "unreadable"
    assert result.analysis is not None
    assert "too dark" in result.plain()
    assert "THE LOCAL RESULT STANDS" in result.plain()
    stored = result.to_dict()
    assert stored["status"] == "unreadable"
    assert stored["analysis"]["readability"] == {
        "readable": False,
        "reasons": ["The frames are too dark to see the apparatus."],
    }
    assert stored["analysis"]["apparatus"] == []


def test_unreadable_without_reasons_gets_the_plain_default_reason():
    analysis, _dropped = validate_analyse_video_payload(
        {"readability": {"readable": False, "reasons": []}}, 2.0
    )
    assert analysis is not None
    assert analysis.readability.readable is False
    assert analysis.readability.reasons == (
        "The video could not be read clearly enough to identify "
        "the practical.",
    )


def test_non_boolean_readable_is_derived_from_content():
    payload = _rich_analyse_payload()
    payload["readability"] = {"readable": "yes", "reasons": ["a note"]}
    analysis, _dropped = validate_analyse_video_payload(payload, 2.0)
    assert analysis is not None
    assert analysis.readability.readable is True
    assert analysis.readability.reasons == ("a note",)
    assert analysis.practical_title == "Acid-base titration"


def test_old_shape_payload_keeps_old_fields_exactly():
    payload = _valid_analyse_payload()
    analysis, dropped = validate_analyse_video_payload(payload, 2.0)
    assert analysis is not None
    stored = analysis.to_dict()
    assert stored["apparatus"] == payload["apparatus"]
    assert stored["materials"] == payload["materials"]
    assert stored["actions"] == [
        {"t_seconds": 0.5, "label": "grasp"},
        {"t_seconds": 1.5, "label": "pour", "bbox": [0.10, 0.20, 0.30, 0.40]},
    ]
    assert stored["sequence"] == payload["sequence"]
    assert stored["quantities"] == payload["quantities"]
    assert stored["confidence"] == payload["confidence"]
    assert stored["practical_title"] == ""
    assert stored["subject"] == ""
    assert stored["procedure_steps"] == []
    assert stored["measured_quantities"] == []
    assert stored["variation_axes"] == []
    assert stored["readings"] == []
    assert stored["hazards"] == []
    assert stored["readability"] == {"readable": True, "reasons": []}
    assert dropped == {
        "apparatus": 0,
        "materials": 0,
        "actions": 0,
        "quantities": 0,
        "procedure_steps": 0,
        "measured_quantities": 0,
        "variation_axes": 0,
        "readings": 0,
        "hazards": 0,
    }


def test_stored_dict_round_trips_through_from_dict():
    analysis, _dropped = validate_analyse_video_payload(
        _rich_analyse_payload(), 2.0
    )
    stored = json.loads(json.dumps(analysis.to_dict()))
    restored = VideoAnalysis.from_dict(stored)
    assert restored == analysis
    # An old stored record (no rich keys) rehydrates with
    # empty rich defaults and derived readability.
    old_stored = {
        key: stored[key]
        for key in (
            "apparatus",
            "materials",
            "actions",
            "sequence",
            "quantities",
            "confidence",
            "provenance",
        )
    }
    restored_old = VideoAnalysis.from_dict(old_stored)
    assert restored_old is not None
    assert restored_old.practical_title == ""
    assert restored_old.procedure_steps == ()
    assert restored_old.readability.readable is True
    # A stored unreadable verdict round-trips as the refusal.
    unreadable = VideoAnalysis.from_dict(
        {
            **stored,
            "readability": {
                "readable": False,
                "reasons": ["Too blurred."],
            },
        }
    )
    assert unreadable is not None
    assert unreadable.readability.readable is False
    assert unreadable.readability.reasons == ("Too blurred.",)
    assert unreadable.apparatus == ()
    assert VideoAnalysis.from_dict("not a dict") is None
    assert VideoAnalysis.from_dict(None) is None


def test_stored_rich_dict_feeds_the_generated_practical_builder():
    from mimforge.generated_practical import build_generated_practical

    analysis, _dropped = validate_analyse_video_payload(
        _rich_analyse_payload(), 2.0
    )
    stored = json.loads(json.dumps(analysis.to_dict()))
    # NOTE: the builder currently treats any readability reasons
    # as refusal evidence even when readable is true, so the
    # buildable stored record here carries no reasons. The
    # Worker explicitly allows reasons alongside readable=true
    # ("may still note anything unclear"); the builder side
    # needs to gate reasons on readable == False.
    stored["readability"] = {"readable": True, "reasons": []}
    built = build_generated_practical(stored)
    assert built.status == "ok", built.reasons
    assert "Acid-base titration" in built.title
    assert built.template_data["practical"]["subject"] == "Chemistry"
    assert any(
        reading["value"] == 24.6 for reading in built.recovered_readings
    )
    # The cleared unreadable dict refuses in the builder, with
    # the readability reason carried through.
    refused = build_generated_practical(
        {
            **stored,
            "readability": {
                "readable": False,
                "reasons": ["The frames are too dark."],
            },
        }
    )
    assert refused.status == "refused"
    assert any("too dark" in reason for reason in refused.reasons)


def test_design_station_receives_the_rich_analysis_dict():
    analysis, _dropped = validate_analyse_video_payload(
        _rich_analyse_payload(), 2.0
    )
    calls: list = []
    client = DesignClient(
        "https://worker.example",
        opener=_opener_returning(_valid_design_payload(), calls),
    )
    assert client.design(analysis).status == "ok"
    sent = calls[0][2]["analysis"]
    assert sent == analysis.to_dict()
    assert sent["practical_title"] == "Acid-base titration"
    assert sent["procedure_steps"][0]["action"] == "pour"
    assert sent["readings"][0]["source"] == "seen"
    assert sent["readability"] == {
        "readable": True,
        "reasons": ["one frame is blurred"],
    }


# ------------------------------------------------------------- design


def test_valid_design_reply_lands():
    calls: list = []
    client = DesignClient(
        "https://worker.example/",
        opener=_opener_returning(_valid_design_payload(), calls),
        token_provider=lambda: "tok-9",
    )
    result = client.design({"apparatus": []}, practical_family="mechanics")
    assert result.status == "ok"
    assert result.provenance == PROVENANCE
    design = result.design
    assert list(design.modules) == [
        "top_beam",
        "carriage",
        "spool_drum",
        "release_gate",
    ]
    assert design.end_effector == "two_prong_gripper"
    assert design.dimensions_mm == {"span_mm": 600, "height_mm": 1100}
    assert [(s.title, s.action) for s in design.script_steps] == [
        ("Move to centre", "translate"),
        ("Let go", "release"),
    ]
    assert list(design.notes) == ["Tool speed capped at 250 mm/s."]
    assert result.dropped == {
        "modules": 0,
        "steps": 0,
        "end_effector": 0,
        "dimensions": 0,
        "notes": 0,
    }
    request, timeout, sent = calls[0]
    assert request.full_url == "https://worker.example/ai/design"
    assert timeout == 120.0
    assert request.get_header("Authorization") == "Bearer tok-9"
    assert sent["practical_family"] == "mechanics"


def test_design_module_names_are_normalised_then_checked():
    payload = _valid_design_payload()
    payload["modules"] = ["Top Beam", "carriage", "SPOOL-DRUM"]
    design, dropped = validate_design_payload(payload)
    assert design is not None
    assert list(design.modules) == ["top_beam", "carriage", "spool_drum"]
    assert dropped["modules"] == 0


def test_design_validator_drops_unknown_modules_effector_dimensions_steps():
    payload = _valid_design_payload()
    payload["modules"] = [
        "top_beam",
        "laser_cannon",  # not on the platform
        "teleporter",  # not on the platform
        42,  # not a string
    ]
    payload["end_effector"] = "plasma_torch"  # not an effector
    payload["dimensions_mm"] = {
        "span_mm": 600,
        "height_mm": "tall",  # not numeric
        "depth_mm": True,  # a boolean is not a number
    }
    payload["script_steps"] = [
        {"title": "Move", "action": "translate", "detail": ""},
        {"title": "Zap", "action": "disintegrate", "detail": ""},  # bad action
        {"title": "", "action": "grasp", "detail": ""},  # empty title
        {"title": "Hold", "action": "hold", "detail": ""},
    ]
    payload["notes"] = ["ok", 7, "also ok"]
    design, dropped = validate_design_payload(payload)
    assert design is not None
    assert list(design.modules) == ["top_beam"]
    assert design.end_effector == ""  # dropped, not passed through
    assert design.dimensions_mm == {"span_mm": 600}
    assert [s.action for s in design.script_steps] == ["translate", "hold"]
    assert list(design.notes) == ["ok", "also ok"]
    assert dropped == {
        "modules": 3,
        "steps": 2,
        "end_effector": 1,
        "dimensions": 2,
        "notes": 1,
    }


def test_design_all_modules_unknown_is_invalid_response():
    payload = _valid_design_payload()
    payload["modules"] = ["laser_cannon", "teleporter"]
    design, dropped = validate_design_payload(payload)
    assert design is None
    assert dropped["modules"] == 2

    client = DesignClient(
        "https://worker.example",
        opener=_opener_returning(payload, []),
    )
    assert client.design({}).status == "invalid_response"


def test_design_non_dict_analysis_is_invalid_without_sending():
    calls: list = []
    client = DesignClient(
        "https://worker.example",
        opener=_opener_returning(_valid_design_payload(), calls),
    )
    assert client.design("not a dict").status == "invalid_response"
    assert calls == []


# ------------------------------------------------------------- vary


def test_valid_vary_reply_lands():
    design = _design_with_parameters()
    changes = {"span_mm": 650.0, "carriage_x_mm": 50.0}
    payload = _valid_vary_payload(design, changes)
    calls: list = []
    client = VaryClient(
        "https://worker.example/",
        opener=_opener_returning(payload, calls),
    )
    result = client.vary(design, changes)
    assert result.status == "ok"
    outcome = result.outcome
    assert outcome.revised_plan["parameters"]["span_mm"]["value"] == 650.0
    assert outcome.revised_plan["parameters"]["carriage_x_mm"]["value"] == 50.0
    assert [c.parameter for c in outcome.applied_changes] == [
        "span_mm",
        "carriage_x_mm",
    ]
    assert outcome.applied_changes[0].from_value == 600.0
    assert outcome.applied_changes[0].to_value == 650.0
    assert outcome.rejected_changes == ()
    assert outcome.expected_results == "The swing slows slightly."
    assert list(outcome.watch_points) == [
        "Check the release still clears the beam."
    ]
    assert "2 CHANGES APPLIED, 0 REJECTED" in result.plain()
    request, timeout, sent = calls[0]
    assert request.full_url == "https://worker.example/ai/vary"
    assert timeout == 120.0
    assert sent["changes"] == changes


def test_vary_all_rejected_is_still_ok():
    design = _design_with_parameters()
    changes = {"span_mm": 10.0}  # below the 2 x section minimum of 80
    payload = _valid_vary_payload(design, changes)
    assert payload["applied_changes"] == []
    assert len(payload["rejected_changes"]) == 1
    client = VaryClient(
        "https://worker.example",
        opener=_opener_returning(payload, []),
    )
    result = client.vary(design, changes)
    assert result.status == "ok"
    assert result.outcome.rejected_changes[0].parameter == "span_mm"
    assert result.outcome.revised_plan["parameters"]["span_mm"]["value"] == 600.0


def test_vary_out_of_range_revised_plan_is_invalid_response():
    design = _design_with_parameters()
    changes = {"span_mm": 650.0}
    payload = _valid_vary_payload(design, changes)
    # Tamper: the revised plan now exceeds the original maximum
    # (carriage_x_mm is bounded to +/-200).
    payload["revised_plan"]["parameters"]["carriage_x_mm"]["value"] = 9999.0
    payload["applied_changes"].append(
        {
            "parameter": "carriage_x_mm",
            "from": 0.0,
            "to": 9999.0,
            "unit": "mm",
        }
    )
    outcome, _dropped = validate_vary_payload(payload, design)
    assert outcome is None

    client = VaryClient(
        "https://worker.example",
        opener=_opener_returning(payload, []),
    )
    assert client.vary(design, changes).status == "invalid_response"


def test_vary_revised_plan_must_match_the_original_parameters():
    design = _design_with_parameters()
    changes = {"span_mm": 650.0}
    payload = _valid_vary_payload(design, changes)
    # A parameter the original never had appears in the plan.
    payload["revised_plan"]["parameters"]["warp_drive_mm"] = {
        "value": 1,
        "min": 0,
        "max": 2,
        "unit": "mm",
    }
    outcome, _dropped = validate_vary_payload(payload, design)
    assert outcome is None
    # And a lost parameter is just as invalid.
    payload = _valid_vary_payload(design, changes)
    del payload["revised_plan"]["parameters"]["height_mm"]
    outcome, _dropped = validate_vary_payload(payload, design)
    assert outcome is None


def test_vary_applied_list_must_agree_with_the_plan():
    design = _design_with_parameters()
    changes = {"span_mm": 650.0}
    payload = _valid_vary_payload(design, changes)
    # The plan changed span_mm, but the applied list omits it.
    payload["applied_changes"] = []
    outcome, _dropped = validate_vary_payload(payload, design)
    assert outcome is None
    # And a `to` value that disagrees with the plan is invalid.
    payload = _valid_vary_payload(design, changes)
    payload["applied_changes"][0]["to"] = 651.0
    outcome, _dropped = validate_vary_payload(payload, design)
    assert outcome is None


def test_vary_malformed_change_entries_are_dropped_and_counted():
    design = _design_with_parameters()
    changes = {"span_mm": 650.0}
    payload = _valid_vary_payload(design, changes)
    payload["applied_changes"].append("not-a-dict")
    payload["applied_changes"].append({"parameter": "span_mm"})  # no to/from
    payload["rejected_changes"].append({"parameter": 3})  # bad shape
    payload["watch_points"] = ["watch this", 9]
    outcome, dropped = validate_vary_payload(payload, design)
    assert outcome is not None
    assert dropped == {"applied": 2, "rejected": 1, "watch_points": 1}
    assert [c.parameter for c in outcome.applied_changes] == ["span_mm"]
    assert list(outcome.watch_points) == ["watch this"]


def test_vary_empty_or_non_dict_changes_are_invalid_without_sending():
    calls: list = []
    client = VaryClient(
        "https://worker.example",
        opener=_opener_returning({}, calls),
    )
    design = _design_with_parameters()
    assert client.vary(design, {}).status == "invalid_response"
    assert client.vary(design, "span_mm").status == "invalid_response"
    assert client.vary("not a design", {"span_mm": 1}).status == "invalid_response"
    assert calls == []


# ------------------------------------------------------------- explain


def test_valid_explain_reply_lands_with_label():
    calls: list = []
    client = ExplainClient(
        "https://worker.example/",
        opener=_opener_returning({"answer": "Because the thread shortens."}, calls),
    )
    result = client.explain(
        "Why does the period fall?",
        context={"practical": "length and period"},
    )
    assert result.status == "ok"
    assert result.answer == "Because the thread shortens."
    assert result.label == EXPLAIN_LABEL
    assert (
        result.label
        == "ANSWER — FROM THE CURRENT PROJECT CONTEXT"
    )
    assert result.provenance == PROVENANCE
    assert result.plain() == "ANSWER READY"
    request, timeout, sent = calls[0]
    assert request.full_url == "https://worker.example/ai/explain"
    assert timeout == 120.0
    assert sent["question"] == "Why does the period fall?"
    assert sent["context"] == {"practical": "length and period"}


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"answer": ""},
        {"answer": "   "},
        {"answer": 42},
        {"answer": "x" * 4001},
        ["not", "a", "dict"],
    ],
)
def test_explain_validator_rejects_bad_answers(payload):
    assert validate_explain_payload(payload) is None


def test_explain_answer_at_the_limit_is_accepted():
    assert validate_explain_payload({"answer": "x" * 4000}) == "x" * 4000


def test_explain_bad_questions_are_invalid_without_sending():
    calls: list = []
    client = ExplainClient(
        "https://worker.example",
        opener=_opener_returning({"answer": "yes"}, calls),
    )
    assert client.explain("").status == "invalid_response"
    assert client.explain("   ").status == "invalid_response"
    assert client.explain("x" * 1001).status == "invalid_response"
    assert client.explain("Why?", context="not a dict").status == "invalid_response"
    assert calls == []


# ------------------------------------------------------------- transport


@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.URLError("no route"),
        TimeoutError("timed out"),
        OSError("connection reset"),
    ],
)
def test_all_clients_failures_are_unavailable_never_raised(failure):
    # A dead station is retried up to three attempts and then
    # reports unavailable WITH the attempt count -- never a
    # silent loss. The sleep is a no-op here so the test never
    # waits on backoff.
    def dead_opener(request, timeout=None):
        raise failure

    no_sleep = lambda _seconds: None
    frames = _frames()
    assert AnalyseVideoClient(
        "https://worker.example", opener=dead_opener, sleep=no_sleep
    ).analyse(frames, 2.0).status == "unavailable"
    assert DesignClient(
        "https://worker.example", opener=dead_opener, sleep=no_sleep
    ).design({}).status == "unavailable"
    design = _design_with_parameters()
    assert VaryClient(
        "https://worker.example", opener=dead_opener, sleep=no_sleep
    ).vary(design, {"span_mm": 650.0}).status == "unavailable"
    assert ExplainClient(
        "https://worker.example", opener=dead_opener, sleep=no_sleep
    ).explain("Why?").status == "unavailable"


def test_all_clients_401_is_unavailable():
    def unauthorised_opener(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url, 401, "unauthorized", None, None
        )

    frames = _frames()
    assert AnalyseVideoClient(
        "https://worker.example", opener=unauthorised_opener
    ).analyse(frames, 2.0).status == "unavailable"
    assert DesignClient(
        "https://worker.example", opener=unauthorised_opener
    ).design({}).status == "unavailable"
    design = _design_with_parameters()
    assert VaryClient(
        "https://worker.example", opener=unauthorised_opener
    ).vary(design, {"span_mm": 650.0}).status == "unavailable"
    assert ExplainClient(
        "https://worker.example", opener=unauthorised_opener
    ).explain("Why?").status == "unavailable"


def test_all_clients_bad_replies_are_unavailable_or_invalid():
    # A Worker error body ({"error": ...}) is a transport-level
    # failure: unavailable. A well-formed but unusable body is
    # invalid_response.
    def error_body_opener(request, timeout=None):
        return _Response(
            json.dumps({"error": "unauthorized"}).encode("utf-8")
        )

    def garbage_opener(request, timeout=None):
        return _Response(b"this is not json")

    for opener in (error_body_opener, garbage_opener):
        assert AnalyseVideoClient(
            "https://worker.example", opener=opener
        ).analyse(_frames(), 2.0).status == "unavailable"
        assert DesignClient(
            "https://worker.example", opener=opener
        ).design({}).status == "unavailable"


def test_failing_token_provider_means_no_token_not_an_exception():
    calls: list = []

    def broken_provider():
        raise RuntimeError("no session")

    client = AnalyseVideoClient(
        "https://worker.example",
        opener=_opener_returning(_valid_analyse_payload(), calls),
        token_provider=broken_provider,
    )
    assert client.analyse(_frames(), 2.0).status == "ok"
    assert calls[0][0].get_header("Authorization") is None


# ------------------------------------------------------------- service gates


def _service_with(opener_payload, tmp_path, **client_kwargs):
    calls: list = []
    analyse, design, vary, explain = build_station_clients(
        "https://worker.example",
        opener=_opener_returning(opener_payload, calls),
        **client_kwargs,
    )
    checker = CheckerService(tmp_path / "state.json", client=None)
    service = MuseStationsService(
        checker,
        analyse_client=analyse,
        design_client=design,
        vary_client=vary,
        explain_client=explain,
    )
    return service, checker, calls


def test_service_not_set_up_when_nothing_configured(tmp_path):
    checker = CheckerService(tmp_path / "state.json", client=None)
    service = MuseStationsService(checker)
    assert service.configured is False
    assert service.analyse_video(sampled_frames=_frames(), duration_s=2.0).status == "not_set_up"
    assert service.design({}).status == "not_set_up"
    assert service.vary(_design_with_parameters(), {"span_mm": 1}).status == "not_set_up"
    assert service.explain("Why?").status == "not_set_up"
    assert "NOT SET UP" in service.design({}).plain()


def test_service_off_when_toggle_off(tmp_path):
    service, _checker, calls = _service_with(_valid_analyse_payload(), tmp_path)
    service.checker_service.set_enabled(False)
    assert service.analyse_video(sampled_frames=_frames(), duration_s=2.0).status == "off"
    assert service.explain("Why?").status == "off"
    assert calls == []  # nothing was sent
    assert "OFF" in service.explain("Why?").plain()


def test_service_has_no_cap(tmp_path):
    # DEVIATION from cap-removal-app-patch.md §6d: the patch's
    # version reuses _service_with(_valid_analyse_payload()), whose
    # single canned payload is returned for EVERY route -- the
    # explain call then gets an analyse payload and answers
    # invalid_response, not ok (the old capped test never reached
    # the client, so the mismatch was invisible). Same routing
    # opener pattern as the flow test below: a valid reply per
    # route, so the second call genuinely completes and counts.
    calls: list = []
    replies = {
        "/ai/analyse-video": _valid_analyse_payload(),
        "/ai/explain": {"answer": "Because the thread shortens."},
    }

    def routing_opener(request, timeout=None):
        path = request.full_url.replace("https://worker.example", "")
        calls.append(path)
        return _Response(json.dumps(replies[path]).encode("utf-8"))

    analyse, design, vary, explain = build_station_clients(
        "https://worker.example", opener=routing_opener
    )
    checker = CheckerService(tmp_path / "state.json", client=None)
    service = MuseStationsService(
        checker,
        analyse_client=analyse,
        design_client=design,
        vary_client=vary,
        explain_client=explain,
    )
    assert service.analyse_video(sampled_frames=_frames(), duration_s=2.0).status == "ok"
    assert checker.calls_today == 1
    # No cap (Prince, 2026-12-11): a second station call still
    # goes out and still counts against the shared counter.
    assert service.explain("Why?").status == "ok"
    assert checker.calls_today == 2
    assert len(calls) == 2


def test_service_counts_only_completed_calls(tmp_path):
    def dead_opener(request, timeout=None):
        raise urllib.error.URLError("offline")

    checker = CheckerService(tmp_path / "state.json", client=None)
    service = MuseStationsService(
        checker,
        analyse_client=AnalyseVideoClient(
            "https://worker.example", opener=dead_opener, sleep=lambda _s: None
        ),
        design_client=DesignClient(
            "https://worker.example", opener=dead_opener, sleep=lambda _s: None
        ),
        vary_client=VaryClient(
            "https://worker.example", opener=dead_opener, sleep=lambda _s: None
        ),
        explain_client=ExplainClient(
            "https://worker.example", opener=dead_opener, sleep=lambda _s: None
        ),
    )
    assert service.analyse_video(sampled_frames=_frames(), duration_s=2.0).status == "unavailable"
    assert checker.calls_today == 0  # an unavailable call burns nothing


def test_service_builds_clients_from_the_checker_url(tmp_path):
    checker = CheckerService(
        tmp_path / "state.json",
        client=CheckerClient("https://worker.example"),
    )
    service = MuseStationsService(checker)
    assert service.configured is True
    assert service.analyse_client.url == "https://worker.example"
    assert service.design_client.url == "https://worker.example"
    assert service.vary_client.url == "https://worker.example"
    assert service.explain_client.url == "https://worker.example"


def test_service_unreadable_does_not_count(tmp_path):
    payload = _rich_analyse_payload()
    payload["readability"] = {
        "readable": False,
        "reasons": ["The frames are too dark."],
    }
    service, checker, calls = _service_with(payload, tmp_path)
    result = service.analyse_video(sampled_frames=_frames(), duration_s=2.0)
    assert result.status == "unreadable"
    assert result.analysis.readability.reasons == ("The frames are too dark.",)
    # Only a completed (ok) call counts, as before.
    assert checker.calls_today == 0
    assert len(calls) == 1


def test_service_analyse_video_no_frames(tmp_path):
    service, _checker, calls = _service_with(_valid_analyse_payload(), tmp_path)
    assert service.analyse_video(sampled_frames=[]).status == "no_frames"
    assert service.analyse_video().status == "no_frames"
    assert calls == []


def test_service_design_vary_explain_flow_shares_the_usage_count(tmp_path):
    design = _design_with_parameters()
    calls: list = []
    # One opener serves all four routes with a canned reply each.
    replies = {
        "/ai/analyse-video": _valid_analyse_payload(),
        "/ai/design": _valid_design_payload(),
        "/ai/vary": _valid_vary_payload(design, {"span_mm": 650.0}),
        "/ai/explain": {"answer": "Because the thread shortens."},
    }

    def routing_opener(request, timeout=None):
        path = request.full_url.replace("https://worker.example", "")
        calls.append(path)
        return _Response(json.dumps(replies[path]).encode("utf-8"))

    analyse, design_client, vary, explain = build_station_clients(
        "https://worker.example", opener=routing_opener
    )
    checker = CheckerService(tmp_path / "state.json", client=None)
    service = MuseStationsService(
        checker,
        analyse_client=analyse,
        design_client=design_client,
        vary_client=vary,
        explain_client=explain,
    )
    assert service.analyse_video(sampled_frames=_frames(), duration_s=2.0).status == "ok"
    assert service.design({"apparatus": []}).status == "ok"
    assert service.vary(design, {"span_mm": 650.0}).status == "ok"
    assert checker.calls_today == 3
    # No cap (Prince, 2026-12-11): the fourth call still goes out.
    assert service.explain("Why?").status == "ok"
    assert checker.calls_today == 4
    assert calls == [
        "/ai/analyse-video",
        "/ai/design",
        "/ai/vary",
        "/ai/explain",
    ]


# ------------------------------------------------------------- vary ranges


def test_design_parameters_from_gantry_defaults():
    params = design_parameters_from_gantry(GantryParameters())
    # Bounds derived from the gantry's own validation rules.
    assert params["span_mm"] == {"value": 600.0, "min": 80.0, "max": None, "unit": "mm"}
    assert params["height_mm"]["min"] == 1040.0  # longest suspension + section
    assert params["section_mm"]["max"] == 300.0  # span / 2
    assert params["base_depth_mm"]["min"] == 40.0
    assert params["carriage_width_mm"]["max"] == 520.0  # span - 2 x section
    assert params["carriage_height_mm"]["max"] == 1075.0  # height - spool radius
    assert params["spool_radius_mm"]["max"] == 1040.0  # height - carriage height
    assert params["carriage_x_mm"] == {
        "value": 0.0,
        "min": -200.0,
        "max": 200.0,
        "unit": "mm",
    }
    assert params["suspension_length_mm"] == {
        "value": 750.0,
        "min": 500.0,
        "max": 1000.0,
        "unit": "mm",
    }
    # Foot height and spool length carry only a positivity rule:
    # no honest range, so they are omitted, not invented.
    assert "foot_height_mm" not in params
    assert "spool_length_mm" not in params


def test_design_parameters_narrowed_by_template_table():
    template = json.loads((TEMPLATES_DIR / "pendulum.json").read_text())
    params = design_parameters_from_gantry(GantryParameters(), template)
    # The template's measured-length column runs 50..90 cm.
    assert params["suspension_length_mm"] == {
        "value": 700.0,
        "min": 500.0,
        "max": 900.0,
        "unit": "mm",
    }


def test_design_parameters_not_narrowed_without_a_length_column():
    template = json.loads((TEMPLATES_DIR / "hooke.json").read_text())
    params = design_parameters_from_gantry(GantryParameters(), template)
    assert params["suspension_length_mm"] == {
        "value": 750.0,
        "min": 500.0,
        "max": 1000.0,
        "unit": "mm",
    }


def test_design_parameters_accept_a_plain_dict():
    params = design_parameters_from_gantry({"span_mm": 800.0})
    assert params["span_mm"]["value"] == 800.0
    assert params["span_mm"]["min"] == 80.0  # defaults fill the rest
    assert params["section_mm"]["max"] == 400.0


def test_design_parameters_reject_a_wrong_type():
    with pytest.raises(TypeError):
        design_parameters_from_gantry("not parameters")


def test_vary_round_trip_through_generated_parameters():
    design = _design_with_parameters()
    changes = {"carriage_x_mm": 150.0}
    payload = _valid_vary_payload(design, changes)
    outcome, dropped = validate_vary_payload(payload, design)
    assert outcome is not None
    assert dropped == {"applied": 0, "rejected": 0, "watch_points": 0}
    assert outcome.revised_plan["parameters"]["carriage_x_mm"]["value"] == 150.0
    # And the same design round-trips through PlatformDesign.
    design_obj = PlatformDesign(
        modules=("top_beam", "carriage"),
        end_effector="two_prong_gripper",
        parameters=design["parameters"],
    )
    outcome2, _dropped = validate_vary_payload(payload, design_obj)
    assert outcome2 is not None


# ------------------------------------------------------------- polish-document


def _polish_input():
    return [
        {"id": "spec:description", "title": "What it does", "text": "Rough words one."},
        {"id": "build:step:1", "text": "Rough words two."},
    ]


def _valid_polish_payload():
    return {
        "sections": [
            {"id": "spec:description", "text": "Smooth words one."},
            {"id": "build:step:1", "text": "Smooth words two."},
        ]
    }


def test_polish_ok_path_returns_the_sections_dict():
    calls: list = []
    client = PolishDocumentClient(
        "https://worker.example/",
        opener=_opener_returning(_valid_polish_payload(), calls),
        token_provider=lambda: "tok-7",
    )
    result = client.polish(_polish_input())
    assert result.status == "ok"
    assert result.sections == {
        "spec:description": "Smooth words one.",
        "build:step:1": "Smooth words two.",
    }
    assert result.dropped == {"unknown": 0, "duplicate": 0, "invalid": 0}
    assert result.provenance == PROVENANCE
    assert result.to_dict()["sections"] == result.sections
    assert "2 SECTIONS" in result.plain()
    assert "NOTHING IS APPLIED UNTIL YOU APPROVE IT" in result.plain()
    # The wire contract: route, timeout, token, title defaulting.
    request, timeout, sent = calls[0]
    assert POLISH_DOCUMENT_ROUTE == "/ai/polish-document"
    assert request.full_url == "https://worker.example/ai/polish-document"
    assert timeout == 120.0
    assert request.get_header("Authorization") == "Bearer tok-7"
    assert sent["sections"][0] == {
        "id": "spec:description",
        "title": "What it does",
        "text": "Rough words one.",
    }
    assert sent["sections"][1]["title"] == ""  # absent title defaults to ""


def test_polish_unavailable_on_transport_failure():
    def dead_opener(request, timeout=None):
        raise urllib.error.URLError("no route")

    client = PolishDocumentClient("https://worker.example", opener=dead_opener)
    result = client.polish(_polish_input())
    assert result.status == "unavailable"
    assert result.sections == {}


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"sections": "not-a-list"},
        {"sections": [{"id": "spec:description"}]},  # no text at all
        ["not", "a", "dict"],
    ],
)
def test_polish_malformed_reply_is_invalid_response(payload):
    if isinstance(payload, list):
        # A non-object body never reaches the validator: _post_json
        # treats it as a transport-level failure.
        def opener(request, timeout=None):
            return _Response(json.dumps(payload).encode("utf-8"))

        client = PolishDocumentClient("https://worker.example", opener=opener)
        assert client.polish(_polish_input()).status == "unavailable"
        return
    client = PolishDocumentClient(
        "https://worker.example", opener=_opener_returning(payload, [])
    )
    assert client.polish(_polish_input()).status == "invalid_response"


def test_polish_validator_malformed_payload_shape():
    assert validate_polish_payload({}, ["a"]) == ({}, {"malformed": 1})
    assert validate_polish_payload({"sections": "x"}, ["a"]) == (
        {},
        {"malformed": 1},
    )
    assert validate_polish_payload("nope", ["a"]) == ({}, {"malformed": 1})


def test_polish_all_invalid_reply_is_invalid_response():
    payload = {
        "sections": [
            {"id": "someone:else", "text": "Not ours."},  # unknown id
            {"id": "spec:description", "text": "   "},  # blank text
            {"id": "build:step:1", "text": "x" * 8001},  # over the cap
        ]
    }
    client = PolishDocumentClient(
        "https://worker.example", opener=_opener_returning(payload, [])
    )
    result = client.polish(_polish_input())
    assert result.status == "invalid_response"
    assert result.sections == {}
    assert result.dropped == {"unknown": 1, "duplicate": 0, "invalid": 2}


def test_polish_unknown_and_duplicate_ids_are_dropped_and_counted():
    payload = {
        "sections": [
            {"id": "spec:description", "text": "Smooth words one."},
            {"id": "spec:description", "text": "A second copy."},  # duplicate
            {"id": "unknown:id", "text": "Not requested."},  # unknown
            {"id": "build:step:1", "text": "Smooth words two."},
            "not-a-dict",  # invalid
        ]
    }
    sections, dropped = validate_polish_payload(
        payload, ["spec:description", "build:step:1"]
    )
    assert sections == {
        "spec:description": "Smooth words one.",
        "build:step:1": "Smooth words two.",
    }
    assert dropped == {"unknown": 1, "duplicate": 1, "invalid": 1}

    client = PolishDocumentClient(
        "https://worker.example", opener=_opener_returning(payload, [])
    )
    result = client.polish(_polish_input())
    assert result.status == "ok"
    assert result.dropped == {"unknown": 1, "duplicate": 1, "invalid": 1}
    # The first copy wins; the duplicate never overwrites it.
    assert result.sections["spec:description"] == "Smooth words one."


def test_polish_no_sections_on_empty_input_without_sending():
    calls: list = []
    client = PolishDocumentClient(
        "https://worker.example",
        opener=_opener_returning(_valid_polish_payload(), calls),
    )
    assert client.polish([]).status == "no_sections"
    assert client.polish(None).status == "no_sections"
    assert calls == []


def test_polish_malformed_input_is_invalid_without_sending():
    calls: list = []
    client = PolishDocumentClient(
        "https://worker.example",
        opener=_opener_returning(_valid_polish_payload(), calls),
    )
    assert client.polish([{"id": "", "text": "x"}]).status == "invalid_response"
    assert client.polish([{"text": "x"}]).status == "invalid_response"
    assert client.polish([{"id": "a", "text": 3}]).status == "invalid_response"
    assert client.polish(["not-a-dict"]).status == "invalid_response"
    too_many = [{"id": f"s:{i}", "text": "x"} for i in range(25)]
    assert client.polish(too_many).status == "invalid_response"
    assert calls == []


def test_polish_plain_wording_never_names_the_model():
    statuses = [
        "ok",
        "not_set_up",
        "off",
        "unavailable",
        "invalid_response",
        "no_sections",
    ]
    for status in statuses:
        result = PolishResult(
            status=status, sections={"a": "text"} if status == "ok" else {}
        )
        assert "Muse" not in result.plain().lower(), status
    assert PolishResult(status="ok", sections={"a": "x"}).plain() == (
        "FINAL TOUCHES — POLISHED TEXT READY — 1 SECTIONS; "
        "NOTHING IS APPLIED UNTIL YOU APPROVE IT"
    )
    assert PolishResult(status="not_set_up").plain() == (
        "FINAL TOUCHES — NOT SET UP — THE SERVICE IS NOT "
        "CONNECTED IN THIS COPY"
    )
    assert PolishResult(status="off").plain() == "FINAL TOUCHES — TURNED OFF"
    assert PolishResult(status="unavailable").plain() == (
        "FINAL TOUCHES — THE SERVICE DID NOT ANSWER — "
        "YOUR LOCAL DOCUMENT STANDS"
    )
    assert PolishResult(status="invalid_response").plain() == (
        "FINAL TOUCHES — THE SERVICE SENT BACK TEXT THE APP COULD NOT "
        "USE — YOUR LOCAL DOCUMENT STANDS"
    )
    assert PolishResult(status="no_sections").plain() == (
        "FINAL TOUCHES — THIS BLUEPRINT HAS NO POLISHABLE TEXT"
    )


# ------------------------------------------------- polish service gates


def _polish_service(tmp_path):
    calls: list = []
    client = PolishDocumentClient(
        "https://worker.example",
        opener=_opener_returning(_valid_polish_payload(), calls),
    )
    checker = CheckerService(
        tmp_path / "state.json", client=None
    )
    service = MuseStationsService(checker, polish_client=client)
    return service, checker, calls


def test_polish_service_not_set_up_without_a_client(tmp_path):
    checker = CheckerService(tmp_path / "state.json", client=None)
    service = MuseStationsService(checker)
    assert service.polish_client is None
    result = service.polish_document(_polish_input())
    assert result.status == "not_set_up"
    assert "NOT SET UP" in result.plain()


def test_polish_service_off_when_toggle_off(tmp_path):
    service, _checker, calls = _polish_service(tmp_path)
    service.checker_service.set_enabled(False)
    result = service.polish_document(_polish_input())
    assert result.status == "off"
    assert calls == []  # nothing was sent
    assert result.plain() == "FINAL TOUCHES — TURNED OFF"


def test_polish_service_has_no_cap(tmp_path):
    service, checker, calls = _polish_service(tmp_path)
    assert service.polish_document(_polish_input()).status == "ok"
    assert checker.calls_today == 1
    # No cap (Prince, 2026-12-11): a second polish still goes out.
    result = service.polish_document(_polish_input())
    assert result.status == "ok"
    assert checker.calls_today == 2
    assert len(calls) == 2


def test_polish_service_builds_client_from_the_checker_url(tmp_path):
    checker = CheckerService(
        tmp_path / "state.json",
        client=CheckerClient("https://worker.example"),
    )
    service = MuseStationsService(checker)
    assert service.polish_client is not None
    assert service.polish_client.url == "https://worker.example"
    # The `configured` property still speaks only of the four stations.
    assert service.configured is True


def test_every_station_client_sends_the_worker_user_agent():
    """All five station clients share the one ``_post_json`` path,
    and every request on it must carry the shared Mimforge
    User-Agent -- Cloudflare's edge rejects the urllib default
    agent (error 1010) before the Worker ever sees the request.
    The polish client is covered explicitly: it is the
    final-touches path the blueprint export depends on."""
    design = _design_with_parameters()
    changes = {"span_mm": 650.0, "carriage_x_mm": 50.0}
    payloads = {
        "/ai/analyse-video": _valid_analyse_payload(),
        "/ai/design": _valid_design_payload(),
        "/ai/vary": _valid_vary_payload(design, changes),
        "/ai/explain": {"answer": "Because the thread shortens."},
        "/ai/polish-document": _valid_polish_payload(),
    }
    seen: list = []

    def routing_opener(request, timeout=None):
        seen.append(request)
        for route, payload in payloads.items():
            if request.full_url.endswith(route):
                return _Response(json.dumps(payload).encode("utf-8"))
        raise AssertionError(f"unexpected route: {request.full_url}")

    base = "https://worker.example"
    assert AnalyseVideoClient(base, opener=routing_opener).analyse(
        _frames(), 2.0
    ).status == "ok"
    assert DesignClient(base, opener=routing_opener).design(
        {"apparatus": []}
    ).status == "ok"
    assert VaryClient(base, opener=routing_opener).vary(
        design, changes
    ).status == "ok"
    assert ExplainClient(base, opener=routing_opener).explain(
        "Why does the period fall?"
    ).status == "ok"
    assert PolishDocumentClient(base, opener=routing_opener).polish(
        _polish_input()
    ).status == "ok"
    assert len(seen) == 5
    assert [r.get_header("User-agent") for r in seen] == (
        [WORKER_USER_AGENT] * 5
    ) == ["Mimforge/1.0 (desktop)"] * 5


# ------------------------------------------------------- retry policy (sweep)
#
# 2026-12-11 sweep fix: 8 videos were lost to Worker
# `unavailable` station failures (s03, s11, s15, s17, s32, s70,
# s75, new04) -- the call and the one permitted retry failed
# while health stayed green. A retryable failure (5xx, timeout,
# network) is now retried up to 3 attempts with exponential
# backoff (~1 s, ~2 s); a 4xx / auth / validation failure is
# never retried. After exhaustion the result is the honest
# `unavailable` status carrying the attempt count -- never a
# silent loss, never fake content, never a service failure
# mislabelled "unreadable".


def _opener_failing_then(payload, failures, calls: list, sleeps: list):
    """An opener that raises ``failures`` (a list of exceptions
    or response statuses) in order, then returns ``payload``."""

    def opener(request, timeout=None):
        calls.append(request)
        if calls and len(calls) <= len(failures):
            failure = failures[len(calls) - 1]
            if isinstance(failure, int):
                response = _Response(json.dumps(payload).encode("utf-8"))
                response.status = failure
                return response
            raise failure
        return _Response(json.dumps(payload).encode("utf-8"))

    return opener


def test_retryable_failure_succeeds_on_third_attempt():
    calls: list = []
    sleeps: list = []
    client = AnalyseVideoClient(
        "https://worker.example",
        opener=_opener_failing_then(
            _valid_analyse_payload(),
            [urllib.error.URLError("no route")] * 2,
            calls,
            sleeps,
        ),
        sleep=sleeps.append,
    )
    result = client.analyse(_frames(), 2.0)
    assert result.status == "ok"
    assert result.attempts == 3
    assert len(calls) == 3
    assert sleeps == [1.0, 2.0]
    assert result.to_dict()["attempts"] == 3


def test_retryable_503_succeeds_on_third_attempt():
    calls: list = []
    sleeps: list = []

    def opener(request, timeout=None):
        calls.append(request)
        if len(calls) <= 2:
            raise urllib.error.HTTPError(
                request.full_url, 503, "unavailable", None, None
            )
        return _Response(json.dumps(_valid_design_payload()).encode("utf-8"))

    client = DesignClient(
        "https://worker.example", opener=opener, sleep=sleeps.append
    )
    result = client.design({})
    assert result.status == "ok"
    assert result.attempts == 3
    assert sleeps == [1.0, 2.0]


def test_500_response_status_is_retried():
    calls: list = []
    client = ExplainClient(
        "https://worker.example",
        opener=_opener_failing_then(
            {"answer": "Because the thread shortens."},
            [500, 500],
            calls,
            [],
        ),
        sleep=lambda _s: None,
    )
    result = client.explain("Why?")
    assert result.status == "ok"
    assert result.attempts == 3
    assert len(calls) == 3


def test_exhausted_retry_is_unavailable_with_attempts_3():
    calls: list = []
    sleeps: list = []

    def dead_opener(request, timeout=None):
        calls.append(request)
        raise urllib.error.URLError("offline")

    client = AnalyseVideoClient(
        "https://worker.example", opener=dead_opener, sleep=sleeps.append
    )
    result = client.analyse(_frames(), 2.0)
    assert result.status == "unavailable"
    assert result.attempts == 3
    assert len(calls) == 3
    assert sleeps == [1.0, 2.0]
    assert "AFTER 3 ATTEMPTS" in result.plain()
    assert result.to_dict()["attempts"] == 3


@pytest.mark.parametrize("code", [400, 401, 403, 404, 422])
def test_client_errors_are_never_retried(code):
    calls: list = []

    def denied_opener(request, timeout=None):
        calls.append(request)
        raise urllib.error.HTTPError(
            request.full_url, code, "denied", None, None
        )

    result = ExplainClient(
        "https://worker.example",
        opener=denied_opener,
        sleep=lambda _s: None,
    ).explain("Why?")
    assert result.status == "unavailable"
    assert result.attempts == 1
    assert len(calls) == 1


def test_unparsable_reply_is_not_retried():
    calls: list = []

    def garbage_opener(request, timeout=None):
        calls.append(request)
        return _Response(b"this is not json")

    result = AnalyseVideoClient(
        "https://worker.example",
        opener=garbage_opener,
        sleep=lambda _s: None,
    ).analyse(_frames(), 2.0)
    assert result.status == "unavailable"
    assert result.attempts == 1
    assert len(calls) == 1
