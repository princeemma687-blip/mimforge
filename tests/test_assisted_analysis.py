"""Claude-assisted video analysis — stub-endpoint contract tests.

A fake transport speaks the Worker's wire shape (the pattern of
``test_checker.py``). NEVER a live call: every client here is
built over a stub opener or no opener at all.

The rules under test are the binding ones: sending happens only
through ``request_assisted_analysis`` (the future button's entry
point); an unconfigured endpoint sends nothing; the strict schema
drops and counts invalid entries while valid siblings land;
assisted points carry the claude-assisted provenance; the offer
predicate fires only when local perception honestly fell short;
and measured vs assisted figures are never blended.
"""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from mimforge.assisted_analysis import (
    ACTION_VOCABULARY,
    COVERAGE_HONESTY_THRESHOLD,
    DEFAULT_ASSISTED_TIMEOUT_S,
    PROVENANCE,
    AssistedClient,
    AssistedService,
    SampledFrame,
    combined_coverage_report,
    request_assisted_analysis,
    should_offer_assisted_analysis,
    validate_assisted_payload,
)
from mimforge.checker import WORKER_USER_AGENT


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def _opener_returning(payload, calls: list):
    def opener(request, timeout=None):
        body = request.data.decode("utf-8") if request.data else ""
        calls.append((request.full_url, timeout, json.loads(body) if body else {}))
        return _Response(json.dumps(payload).encode("utf-8"))

    return opener


def _frames(n=3):
    return [
        SampledFrame(t=float(i), jpeg_b64="Zm9v", width=64, height=48)
        for i in range(n)
    ]


def _valid_payload():
    return {
        "duration_s": 2.0,
        "entries": [
            {
                "t": 0.0,
                "performer": {"bbox": [0.10, 0.20, 0.30, 0.50], "facing": 1},
                "action_object": {"bbox": [0.40, 0.50, 0.10, 0.10]},
                "action": "grasp",
            },
            {
                "t": 1.0,
                "performer": {"bbox": [0.20, 0.20, 0.30, 0.50], "facing": 0},
                "action_object": {"bbox": [0.45, 0.50, 0.10, 0.10]},
                "action": "translate",
            },
            {
                "t": 2.0,
                "performer": None,
                "action_object": None,
                "action": None,
            },
        ],
    }


# (a) schema-valid canned response -> assisted points with provenance


def test_valid_response_lands_as_assisted_points_with_provenance():
    calls: list = []
    client = AssistedClient(
        "https://worker.example/",
        opener=_opener_returning(_valid_payload(), calls),
    )
    result = request_assisted_analysis(
        sampled_frames=_frames(),
        duration_s=2.0,
        fps=10.0,
        client=client,
    )
    assert result.status == "ok"
    assert result.valid_count == 3
    assert result.dropped_count == 0
    assert result.provenance == PROVENANCE == "CLAUDE-ASSISTED ANALYSIS"

    # The wire contract: route, timeout, vocabulary, base64 frames.
    url, timeout, sent = calls[0]
    assert url == "https://worker.example/assisted-analysis"
    assert timeout == 120.0  # the assisted timeout: Worker 45s x2 + margin
    assert sent["vocabulary"] == list(ACTION_VOCABULARY)
    assert sent["frames"][0]["jpeg_b64"] == "Zm9v"
    assert sent["frames"][0]["t"] == 0.0

    performer = result.performer_track
    assert performer["source"] == "claude-assisted"
    assert performer["provenance"] == "CLAUDE-ASSISTED ANALYSIS"
    assert performer["fps"] == 10.0
    first = performer["frames"][0]
    assert first == {
        "i": 0,
        "t": 0.0,
        "present": True,
        "cx": 0.25,
        "cy": 0.45,
        "w": 0.3,
        "h": 0.5,
        "facing": 1,
    }
    # The not-visible sampled moment is accounted, not dropped.
    assert performer["frames"][2]["present"] is False
    assert performer["coverage"] == pytest.approx(2 / 3)
    assert [s["status"] for s in performer["spans"]] == ["tracked", "failed"]

    action = result.action_track
    assert action["source"] == "claude-assisted"
    assert action["provenance"] == "CLAUDE-ASSISTED ANALYSIS"
    assert action["times_s"] == [0.0, 1.0]
    assert [p["action"] for p in action["points"]] == ["grasp", "translate"]
    # Primitive -> robot action mapping comes from visuals.
    assert action["points"][0]["robot_action"] == "hold"
    assert action["points"][1]["robot_action"] == "adjust"
    assert action["coverage"] == pytest.approx(2 / 3)


def test_vocabulary_is_the_app_primitive_set():
    from mimforge.models import MotionPrimitiveType
    from mimforge.visuals import robot_action_for_primitive

    assert list(ACTION_VOCABULARY) == [p.value for p in MotionPrimitiveType]
    for name in ACTION_VOCABULARY:
        entries, dropped, _ = validate_assisted_payload(
            {
                "entries": [
                    {
                        "t": 0.0,
                        "performer": None,
                        "action_object": {"bbox": [0.1, 0.1, 0.2, 0.2]},
                        "action": name,
                    }
                ]
            },
            duration_s=5.0,
        )
        assert dropped == 0 and entries[0].action == name
        assert entries[0] is not None
    # robot_action_for_primitive is the mapping source.
    assert robot_action_for_primitive("grasp") == "hold"


# (b) schema-invalid entries -> dropped + counted, valid siblings land


def test_invalid_entries_are_dropped_and_counted():
    payload = {
        "entries": [
            {  # valid
                "t": 0.0,
                "performer": {"bbox": [0.1, 0.1, 0.2, 0.4]},
                "action_object": None,
                "action": None,
            },
            {  # out-of-range bbox (x + w > 1)
                "t": 0.5,
                "performer": {"bbox": [0.9, 0.1, 0.5, 0.4]},
                "action_object": None,
                "action": None,
            },
            {  # unknown action label (free-form is never accepted)
                "t": 1.0,
                "performer": None,
                "action_object": {"bbox": [0.1, 0.1, 0.2, 0.2]},
                "action": "juggle",
            },
            {  # bad types (bbox component is a string)
                "t": 1.5,
                "performer": {"bbox": [0.1, "wide", 0.2, 0.2]},
                "action_object": None,
                "action": None,
            },
            {  # valid, later than the last ACCEPTED entry
                "t": 2.0,
                "performer": {"bbox": [0.2, 0.1, 0.2, 0.4], "facing": -1},
                "action_object": {"bbox": [0.3, 0.3, 0.1, 0.1]},
                "action": "release",
            },
            {  # non-monotonic t (goes backwards from 2.0)
                "t": 1.2,
                "performer": {"bbox": [0.2, 0.1, 0.2, 0.4]},
                "action_object": None,
                "action": None,
            },
            {  # t beyond the duration
                "t": 99.0,
                "performer": None,
                "action_object": None,
                "action": None,
            },
            {  # zero-width bbox
                "t": 2.5,
                "performer": {"bbox": [0.2, 0.1, 0.0, 0.4]},
                "action_object": None,
                "action": None,
            },
        ]
    }
    valid, dropped, total = validate_assisted_payload(payload, duration_s=3.0)
    assert total == 8
    assert dropped == 6
    assert [entry.t for entry in valid] == [0.0, 2.0]
    assert valid[1].action == "release"
    assert valid[1].facing == -1

    # Through the client: valid siblings still land as a track.
    calls: list = []
    client = AssistedClient(
        "https://worker.example",
        opener=_opener_returning(payload, calls),
    )
    result = client.analyse(_frames(), duration_s=3.0, fps=10.0)
    assert result.status == "ok"
    assert result.valid_count == 2
    assert result.dropped_count == 6
    assert len(result.performer_track["frames"]) == 2


def test_all_invalid_reply_is_invalid_response_not_an_empty_track():
    client = AssistedClient(
        "https://worker.example",
        opener=_opener_returning({"entries": [{"t": "soon"}]}, []),
    )
    result = client.analyse(_frames(), duration_s=3.0, fps=10.0)
    assert result.status == "invalid_response"
    assert result.performer_track is None
    assert result.dropped_count == 1


def test_transport_failures_are_unavailable_never_raised():
    def dead_opener(request, timeout=None):
        raise urllib.error.URLError("offline")

    client = AssistedClient("https://worker.example", opener=dead_opener)
    result = client.analyse(_frames(), duration_s=3.0, fps=10.0)
    assert result.status == "unavailable"
    assert "NOT AVAILABLE" in result.plain()
    assert result.performer_track is None


# (b2) auth: the Firebase ID token travels as a Bearer header,
# fetched fresh per request; a 401 is the honest unavailable
# status, never an exception.


def test_assisted_default_timeout_covers_the_worker_budget():
    assert DEFAULT_ASSISTED_TIMEOUT_S == 120.0
    client = AssistedClient("https://worker.example")
    assert client.timeout_s == 120.0


def test_assisted_sends_bearer_token_from_provider():
    seen: list = []

    def opener(request, timeout=None):
        seen.append(request.get_header("Authorization"))
        return _Response(json.dumps(_valid_payload()).encode("utf-8"))

    client = AssistedClient(
        "https://worker.example",
        opener=opener,
        token_provider=lambda: "fake-token",
    )
    result = client.analyse(_frames(), duration_s=2.0, fps=10.0)
    assert result.status == "ok"
    assert seen == ["Bearer fake-token"]


def test_assisted_sends_no_auth_header_without_a_token():
    seen: list = []

    def opener(request, timeout=None):
        seen.append(request.get_header("Authorization"))
        return _Response(json.dumps(_valid_payload()).encode("utf-8"))

    # No provider at all.
    client = AssistedClient("https://worker.example", opener=opener)
    assert client.analyse(_frames(), duration_s=2.0, fps=10.0).status == "ok"
    # A provider that returns None / empty.
    for empty in (None, "", "   "):
        client = AssistedClient(
            "https://worker.example",
            opener=opener,
            token_provider=lambda empty=empty: empty,
        )
        assert (
            client.analyse(_frames(), duration_s=2.0, fps=10.0).status
            == "ok"
        )
    assert seen == [None, None, None, None]


def test_assisted_token_provider_is_called_fresh_per_request():
    calls = {"n": 0}
    tokens = iter(["fake-token-1", "fake-token-2"])

    def provider():
        calls["n"] += 1
        return next(tokens)

    seen: list = []

    def opener(request, timeout=None):
        seen.append(request.get_header("Authorization"))
        return _Response(json.dumps(_valid_payload()).encode("utf-8"))

    client = AssistedClient(
        "https://worker.example", opener=opener, token_provider=provider
    )
    client.analyse(_frames(), duration_s=2.0, fps=10.0)
    client.analyse(_frames(), duration_s=2.0, fps=10.0)
    assert calls["n"] == 2  # once per request, never cached at build
    assert seen == ["Bearer fake-token-1", "Bearer fake-token-2"]


def test_assisted_401_is_unavailable_never_raised():
    def denied_opener(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}")
        )

    client = AssistedClient(
        "https://worker.example",
        opener=denied_opener,
        token_provider=lambda: "fake-token",
    )
    result = client.analyse(_frames(), duration_s=2.0, fps=10.0)
    assert result.status == "unavailable"
    assert "NOT AVAILABLE" in result.plain()
    assert result.performer_track is None


# (c) unconfigured -> NOT SET UP and nothing sent


def test_unconfigured_endpoint_is_not_set_up_and_sends_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("MIMFORGE_WORKER_URL", "")  # explicit disable
    result = request_assisted_analysis(
        sampled_frames=_frames(), duration_s=2.0, fps=10.0
    )
    assert result.status == "not_set_up"
    assert "NOT SET UP" in result.plain()
    assert result.performer_track is None

    calls: list = []
    client = AssistedClient(
        "https://worker.example",
        opener=_opener_returning(_valid_payload(), calls),
    )
    service = AssistedService(tmp_path / "state.json", client=None)
    result = request_assisted_analysis(
        sampled_frames=_frames(), duration_s=2.0, fps=10.0, service=service
    )
    assert result.status == "not_set_up"
    assert calls == []  # nothing was sent
    assert client is not None  # (the stub client was never used)


def test_service_cap_and_toggle_gate_sending(tmp_path):
    calls: list = []
    client = AssistedClient(
        "https://worker.example",
        opener=_opener_returning(_valid_payload(), calls),
    )
    service = AssistedService(
        tmp_path / "state.json", client=client, daily_cap=1
    )
    first = service.analyse(_frames(), duration_s=2.0, fps=10.0)
    assert first.status == "ok"
    assert service.calls_today == 1
    capped = service.analyse(_frames(), duration_s=2.0, fps=10.0)
    assert capped.status == "capped"
    assert len(calls) == 1  # the capped call was never attempted

    service.set_enabled(False)
    off = service.analyse(_frames(), duration_s=2.0, fps=10.0)
    assert off.status == "off"
    assert len(calls) == 1


# (d) the offer predicate


def _healthy_track(coverage=1.0):
    return {
        "coverage_measured": coverage,
        "coverage_report": {"measured_pct": coverage, "spans": []},
        "spans": [{"kind": "tracked", "reason": ""}],
    }


def test_offer_fires_only_below_threshold_or_on_separation_failure():
    healthy = should_offer_assisted_analysis(
        performer_track=_healthy_track(),
        action_track=_healthy_track(),
    )
    assert healthy.offered is False
    assert healthy.reasons == []

    assert COVERAGE_HONESTY_THRESHOLD == 0.98  # structuring's 98% target
    at_threshold = should_offer_assisted_analysis(
        performer_coverage=0.98, action_coverage=0.99
    )
    assert at_threshold.offered is False

    below = should_offer_assisted_analysis(
        performer_track=_healthy_track(),
        action_track=_healthy_track(0.5),
    )
    assert below.offered is True
    assert any("action" in reason for reason in below.reasons)

    separated = should_offer_assisted_analysis(
        performer_track=_healthy_track(),
        action_track=_healthy_track(),
        separation_failed=True,
    )
    assert separated.offered is True
    assert any("separated" in reason for reason in separated.reasons)

    failed_span_track = _healthy_track()
    failed_span_track["spans"] = [{"kind": "failed", "reason": "lost"}]
    failed = should_offer_assisted_analysis(
        performer_track=failed_span_track, action_track=_healthy_track()
    )
    assert failed.offered is True


# (e) measured vs assisted figures stay distinct


def test_measured_and_assisted_figures_stay_distinct():
    calls: list = []
    client = AssistedClient(
        "https://worker.example",
        opener=_opener_returning(_valid_payload(), calls),
    )
    assisted = request_assisted_analysis(
        sampled_frames=_frames(), duration_s=2.0, fps=10.0, client=client
    )
    report = combined_coverage_report(
        local_performer=_healthy_track(0.40),
        local_action=_healthy_track(0.55),
        assisted=assisted,
    )
    # Local measured figures are untouched by the assisted result.
    assert report["measured"]["performer_coverage"] == 0.40
    assert report["measured"]["action_coverage"] == 0.55
    assert report["measured"]["source"] == "local"
    # Assisted figures live in their own section, provenance-marked.
    assert report["assisted"]["performer_coverage"] == pytest.approx(2 / 3)
    assert report["assisted"]["action_coverage"] == pytest.approx(2 / 3)
    assert report["assisted"]["source"] == "claude-assisted"
    assert report["assisted"]["provenance"] == "CLAUDE-ASSISTED ANALYSIS"
    # No blended figure exists anywhere in the report.
    assert "coverage" not in report
    assert "combined_coverage" not in report
    assert "never blended" in report["note"]
    assert "never blended" in report["summary"]


def test_client_sends_the_worker_user_agent():
    """The assisted-analysis request must carry the shared
    Mimforge User-Agent: Cloudflare's edge rejects the urllib
    default agent (error 1010) before the Worker ever sees it."""
    seen: list = []

    def opener(request, timeout=None):
        seen.append(request.get_header("User-agent"))
        return _Response(json.dumps(_valid_payload()).encode("utf-8"))

    client = AssistedClient("https://worker.example", opener=opener)
    result = client.analyse(_frames(), duration_s=2.0, fps=10.0)
    assert result.status == "ok"
    assert seen == [WORKER_USER_AGENT] == ["Mimforge/1.0 (desktop)"]
