"""Deeper checker steps (transcript, import) + Claude-as-fallback
for visuals only.

All transports are fakes speaking the Worker's wire shape -- no
live call is ever made. The rules under test are the binding
ones: the new advisory steps behave exactly like the existing
five; the fallback engages only after a genuine local render
failure with the endpoint configured, online, and under the cap;
every fallback visual is labelled; and the fallback API cannot
carry a non-visual payload at all.
"""

from __future__ import annotations

import base64
import io
import json
import urllib.error

import pytest

from mimforge.checker import (
    CHECK_STEPS,
    STEP_LABELS,
    TRANSCRIPT_EXCERPT_CHARS_PER_STEP,
    WORKER_USER_AGENT,
    CheckerClient,
    CheckerService,
    build_import_summary,
    build_transcript_summary,
)
from mimforge.fallback_visuals import (
    DEFAULT_FALLBACK_TIMEOUT_S,
    FALLBACK_LABEL,
    FallbackVisual,
    FallbackVisualClient,
    FallbackVisualService,
    LocalRenderFailure,
    VisualBrief,
    fallback_may_engage,
)


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def _opener_returning(payload, calls: list):
    def opener(request, timeout=None):
        calls.append((request.full_url, timeout))
        return _Response(json.dumps(payload).encode("utf-8"))

    return opener


def _dead_opener(request, timeout=None):
    raise urllib.error.URLError("offline")


def _brief() -> VisualBrief:
    return VisualBrief(
        kind="machine",
        view_name="front",
        scene_description="Gantry machine, front view, at rest.",
        dimensions={"span_m": 1.2, "height_m": 0.8},
        parts=("gantry", "carriage", "pendulum arm"),
    )


def _failure() -> LocalRenderFailure:
    return LocalRenderFailure(
        renderer="MachineRenderer", reason="GL context failed",
        view_name="front",
    )


def _services(tmp_path, payload, cap=50, calls=None):
    """A CheckerService + FallbackVisualService over fake transports."""
    calls = calls if calls is not None else []
    checker_client = CheckerClient(
        "https://worker.example",
        opener=_opener_returning({"verdict": "agree"}, []),
    )
    service = CheckerService(
        tmp_path / "checker-state.json", client=checker_client,
        daily_cap=cap,
    )
    fb_client = FallbackVisualClient(
        "https://worker.example", opener=_opener_returning(payload, calls)
    )
    return service, FallbackVisualService(service, client=fb_client), calls


_SVG = {"format": "svg", "content": "<svg xmlns='x'><rect/></svg>"}


# ------------------------------------------------------------ transcript step

class _Seg:
    def __init__(self, text, end_s=0.0):
        self.text = text
        self.end_s = end_s
        self.start_s = 0.0


class _Transcript:
    engine = "faster-whisper"
    segments = [
        _Seg("We measure the pendulum period carefully today", 2.0),
        _Seg("The period depends on the length of the string", 4.5),
    ]

    @property
    def duration_s(self):
        return 4.5


def test_transcript_summary_is_structured_and_bounded():
    long_narration = "word " * 200  # 1000 chars
    steps = [
        {"title": "Set up", "narration": long_narration},
        {"title": "Measure", "narration": "Time ten swings."},
    ]
    summary = build_transcript_summary(steps, _Transcript())
    assert summary["step_count"] == 2
    first = summary["steps"][0]
    assert first["title"] == "Set up"
    assert first["narration_chars"] == len(long_narration)
    # The excerpt is bounded, exactly as documented.
    assert len(first["narration_excerpt"]) == TRANSCRIPT_EXCERPT_CHARS_PER_STEP
    t = summary["transcript"]
    assert t["engine"] == "faster-whisper"
    assert t["segments"] == 2
    assert t["duration_s"] == 4.5
    assert "pendulum" in t["keywords"]
    assert "period" in t["keywords"]
    # The full transcript never travels: only excerpts + keywords.
    assert "transcript" not in json.dumps(summary["steps"])


def test_import_summary_from_coverage_report():
    report = {
        "frames_examined": 100,
        "frames_measured": 80,
        "frames_bridged": 15,
        "measured_pct": 0.8,
        "with_bridged_pct": 0.95,
        "spans": [
            {"kind": "measured", "reason": ""},
            {"kind": "bridged", "reason": "brief loss"},
            {"kind": "failed", "reason": "object left the frame"},
            {"kind": "failed", "reason": "object left the frame"},
        ],
        "summary": "The object was followed directly in 80% of the recording.",
    }
    summary = build_import_summary(report, tracker="colour")
    assert summary["tracker"] == "colour"
    assert summary["measured_fraction"] == 0.8
    assert summary["coverage_with_bridged"] == 0.95
    assert summary["frames_measured"] == 80
    assert summary["span_counts"] == {"measured": 1, "bridged": 1, "failed": 2}
    # Distinct reasons only, bounded list.
    assert summary["span_reasons"] == [
        "brief loss", "object left the frame",
    ]


@pytest.mark.parametrize("step", ["transcript", "import"])
def test_new_steps_behave_like_existing_steps(tmp_path, step):
    assert step in CHECK_STEPS and step in STEP_LABELS
    summary = (
        build_transcript_summary(
            [{"title": "Set up", "narration": "Begin."}], _Transcript()
        )
        if step == "transcript"
        else build_import_summary({"measured_pct": 1.0, "spans": []})
    )

    calls: list = []
    client = CheckerClient(
        "https://worker.example",
        opener=_opener_returning({"verdict": "agree"}, calls),
    )
    service = CheckerService(tmp_path / "s.json", client=client)
    verdict = service.check(step, summary)
    assert verdict.verdict == "agree"
    assert STEP_LABELS[step] in verdict.plain()
    assert calls[0][0] == "https://worker.example/check"
    assert service.calls_today == 1

    flag_client = CheckerClient(
        "https://worker.example",
        opener=_opener_returning(
            {"verdict": "flag", "concerns": ["Narration skips step 2."]}, []
        ),
    )
    flag_service = CheckerService(tmp_path / "s2.json", client=flag_client)
    verdict = flag_service.check(step, summary)
    assert verdict.verdict == "flag"
    assert "FLAGGED" in verdict.plain()
    assert verdict.concerns == ["Narration skips step 2."]

    bare = CheckerService(tmp_path / "s3.json", client=None)
    verdict = bare.check(step, summary)
    assert verdict.verdict == "not_set_up"
    assert "NOT SET UP" in verdict.plain()


# ------------------------------------------------------------ fallback: gates

def test_fallback_unconfigured_is_not_set_up_and_not_engaged(tmp_path):
    bare = CheckerService(tmp_path / "state.json", client=None)
    fb = FallbackVisualService(bare)
    assert not fallback_may_engage(_failure(), bare)
    outcome = fb.request(_failure(), _brief())
    assert outcome.status == "not_set_up"
    assert outcome.visual is None
    assert "NOT SET UP" in outcome.plain()


def test_fallback_needs_a_genuine_local_failure_first(tmp_path):
    service, fb, calls = _services(tmp_path, _SVG)
    # No failure token at all: the app has not failed locally.
    outcome = fb.request(None, _brief())
    assert outcome.status == "not_engaged"
    # An empty reason is not a failure token.
    outcome = fb.request(LocalRenderFailure("r", "  "), _brief())
    assert outcome.status == "not_engaged"
    # A plain string is not a failure token either.
    outcome = fb.request("it broke", _brief())
    assert outcome.status == "not_engaged"
    assert calls == []  # nothing was ever sent
    assert service.calls_today == 0


def test_fallback_offline_is_unavailable_and_local_fallback_stands(tmp_path):
    checker_client = CheckerClient(
        "https://worker.example", opener=_dead_opener
    )
    service = CheckerService(tmp_path / "state.json", client=checker_client)
    fb = FallbackVisualService(
        service,
        client=FallbackVisualClient(
            "https://worker.example", opener=_dead_opener
        ),
    )
    outcome = fb.request(_failure(), _brief())
    assert outcome.status == "unavailable"
    assert outcome.visual is None
    assert "NOT AVAILABLE" in outcome.plain()
    assert service.calls_today == 0  # a failed attempt burns no cap


def test_fallback_toggle_off(tmp_path):
    service, fb, calls = _services(tmp_path, _SVG)
    service.set_enabled(False)
    outcome = fb.request(_failure(), _brief())
    assert outcome.status == "off"
    assert calls == []


# ------------------------------------------------------------ fallback: success

def test_fallback_stub_visual_is_labelled(tmp_path):
    service, fb, calls = _services(tmp_path, _SVG)
    assert fallback_may_engage(_failure(), service)
    outcome = fb.request(_failure(), _brief())
    assert outcome.status == "ok"
    visual = outcome.visual
    assert isinstance(visual, FallbackVisual)
    assert visual.is_fallback is True
    assert visual.label == FALLBACK_LABEL
    assert visual.format == "svg"
    assert visual.payload_bytes().startswith(b"<svg")
    assert outcome.plain() == FALLBACK_LABEL
    assert calls[0][0] == "https://worker.example/fallback-visual"
    assert service.calls_today == 1  # shared cap accounting


def test_fallback_default_timeout_covers_the_worker_budget():
    assert DEFAULT_FALLBACK_TIMEOUT_S == 120.0
    client = FallbackVisualClient("https://worker.example")
    assert client.timeout_s == 120.0


def test_fallback_sends_bearer_token_from_provider(tmp_path):
    seen: list = []

    def opener(request, timeout=None):
        seen.append(
            (request.get_header("Authorization"), timeout)
        )
        return _Response(json.dumps(_SVG).encode("utf-8"))

    service, fb, _ = _services(tmp_path, _SVG)
    fb.client = FallbackVisualClient(
        "https://worker.example",
        opener=opener,
        token_provider=lambda: "fake-token",
    )
    outcome = fb.request(_failure(), _brief())
    assert outcome.status == "ok"
    assert seen == [("Bearer fake-token", 120.0)]


def test_fallback_sends_no_auth_header_without_a_token(tmp_path):
    seen: list = []

    def opener(request, timeout=None):
        seen.append(request.get_header("Authorization"))
        return _Response(json.dumps(_SVG).encode("utf-8"))

    service, fb, _ = _services(tmp_path, _SVG)
    fb.client = FallbackVisualClient("https://worker.example", opener=opener)
    assert fb.request(_failure(), _brief()).status == "ok"
    fb.client = FallbackVisualClient(
        "https://worker.example",
        opener=opener,
        token_provider=lambda: None,
    )
    assert fb.request(_failure(), _brief()).status == "ok"
    assert seen == [None, None]


def test_fallback_token_provider_is_called_fresh_per_request(tmp_path):
    calls = {"n": 0}
    tokens = iter(["fake-token-1", "fake-token-2"])

    def provider():
        calls["n"] += 1
        return next(tokens)

    seen: list = []

    def opener(request, timeout=None):
        seen.append(request.get_header("Authorization"))
        return _Response(json.dumps(_SVG).encode("utf-8"))

    service, fb, _ = _services(tmp_path, _SVG)
    fb.client = FallbackVisualClient(
        "https://worker.example", opener=opener, token_provider=provider
    )
    assert fb.request(_failure(), _brief()).status == "ok"
    assert fb.request(_failure(), _brief()).status == "ok"
    assert calls["n"] == 2  # once per request, never cached at build
    assert seen == ["Bearer fake-token-1", "Bearer fake-token-2"]


def test_fallback_401_is_unavailable_never_raised(tmp_path):
    def denied_opener(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}")
        )

    service, fb, _ = _services(tmp_path, _SVG)
    fb.client = FallbackVisualClient(
        "https://worker.example",
        opener=denied_opener,
        token_provider=lambda: "fake-token",
    )
    outcome = fb.request(_failure(), _brief())
    assert outcome.status == "unavailable"
    assert outcome.visual is None
    assert "NOT AVAILABLE" in outcome.plain()


def test_fallback_service_threads_provider_into_built_client(tmp_path):
    """The service builds its own client over the checker URL:
    the token provider must reach that built client, so a real
    fallback fetch carries the Bearer header too."""
    seen: list = []

    def opener(request, timeout=None):
        seen.append(request.get_header("Authorization"))
        return _Response(json.dumps(_SVG).encode("utf-8"))

    checker_client = CheckerClient(
        "https://worker.example",
        opener=_opener_returning({"verdict": "agree"}, []),
    )
    # The built client uses the default opener; swap it for the
    # capturing one after construction to observe the header.
    service = CheckerService(
        tmp_path / "checker-state.json", client=checker_client
    )
    fb = FallbackVisualService(
        service, token_provider=lambda: "fake-token"
    )
    fb.client._opener = opener
    assert fb.request(_failure(), _brief()).status == "ok"
    assert seen == ["Bearer fake-token"]


def test_fallback_label_cannot_be_constructed_away():
    visual = FallbackVisual(
        kind="robot", view_name="front", format="svg",
        content="<svg></svg>", label="rendered locally",
        is_fallback=False,
    )
    assert visual.is_fallback is True
    assert visual.label == FALLBACK_LABEL
    assert visual.to_dict()["label"] == FALLBACK_LABEL
    assert visual.to_dict()["is_fallback"] is True


def test_fallback_image_payload_and_contract_rejections(tmp_path):
    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii")
    service, fb, _ = _services(
        tmp_path,
        {"format": "image_base64", "content": png_b64,
         "media_type": "image/png"},
    )
    outcome = fb.request(_failure(), _brief())
    assert outcome.status == "ok"
    assert outcome.visual.media_type == "image/png"
    assert outcome.visual.payload_bytes().startswith(b"\x89PNG")

    # Everything outside the documented contract is unavailable,
    # never passed on.
    for bad in (
        {"format": "html", "content": "<p>x</p>"},
        {"format": "image_base64", "content": "!!!not-base64!!!",
         "media_type": "image/png"},
        {"format": "image_base64", "content": png_b64,
         "media_type": "image/gif"},
        {"format": "svg", "content": "not an svg at all"},
        {"format": "svg", "content": "<svg>" + "x" * 600_000},
        ["not", "a", "dict"],
    ):
        _, fb_bad, _ = _services(tmp_path, bad)
        outcome = fb_bad.request(_failure(), _brief())
        assert outcome.status == "unavailable", bad
        assert outcome.visual is None


def test_fallback_cap_is_the_shared_checker_cap(tmp_path):
    service, fb, calls = _services(tmp_path, _SVG, cap=1)
    assert fb.request(_failure(), _brief()).status == "ok"
    assert service.calls_today == 1
    # The shared pool is spent: the fallback is capped...
    outcome = fb.request(_failure(), _brief())
    assert outcome.status == "capped"
    assert outcome.visual is None
    assert "DAILY CAP" in outcome.plain()
    # ...and so is an ordinary check -- one pool, one counter.
    assert service.check("draft", {}).verdict == "capped"
    assert len(calls) == 1


# ------------------------------------------------------------ fallback: boundary

def test_fallback_api_rejects_non_visual_payloads(tmp_path):
    service, fb, calls = _services(tmp_path, _SVG)
    # A dict carrying code / data is not a visual brief.
    with pytest.raises(TypeError):
        fb.request(_failure(), {"code": "print('hello')"})
    with pytest.raises(TypeError):
        fb.request(_failure(), "draw the robot")
    with pytest.raises(TypeError):
        FallbackVisualClient("https://worker.example").fetch(
            {"wiring": {"a": "b"}}
        )
    # Non-visual kinds cannot even be constructed as briefs.
    for kind in ("generated_code", "risk_assessment", "bom",
                 "wiring_connectivity", "panel_safety"):
        with pytest.raises(ValueError):
            VisualBrief(
                kind=kind, view_name="x", scene_description="y"
            )
    # Non-numeric dimensions are not local machine data.
    with pytest.raises(ValueError):
        VisualBrief(
            kind="robot", view_name="front",
            scene_description="A robot.",
            dimensions={"wiring": {"pin1": "pin2"}},
        )
    assert calls == []  # nothing non-visual was ever sent
    assert service.calls_today == 0


def test_fallback_client_sends_the_worker_user_agent():
    """The fallback-visual request goes to the same Worker behind
    the same Cloudflare edge, so it must carry the same shared
    User-Agent as every other Worker client (error 1010 otherwise)."""
    seen: list = []

    def opener(request, timeout=None):
        seen.append(request.get_header("User-agent"))
        return _Response(json.dumps(_SVG).encode("utf-8"))

    client = FallbackVisualClient("https://worker.example", opener=opener)
    assert client.fetch(_brief()) is not None
    assert seen == [WORKER_USER_AGENT] == ["Mimforge/1.0 (desktop)"]
