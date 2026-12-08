"""Phase 2.2: narration transcription.

The real-engine test transcribes a 13.7 s public speech sample with
the lean ``tiny`` model (fast; the product default is ``base``) and
checks it returns timed English segments. The fallback paths -- SRT
import and teacher-typed lines -- are tested without any model, and a
silent video is shown to fail cleanly instead of crashing.
"""

from pathlib import Path

import pytest

from mimforge.narration import (
    TranscriptionError,
    WhisperTranscriber,
    extract_audio,
    manual_transcript,
    parse_srt,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
VIDEOS = (
    Path(__file__).resolve().parents[1]
    / "experiments"
    / "pendulum_proof"
    / "output"
    / "videos"
)

SAMPLE_SRT = """1
00:00:01,000 --> 00:00:04,500
Set up the stand and clamp the thread.

2
00:00:05,000 --> 00:00:09,000
Measure the length from the pivot to the centre.
"""


def test_parse_srt():
    transcript = parse_srt(SAMPLE_SRT)
    assert transcript.engine == "srt"
    assert len(transcript.segments) == 2
    assert transcript.segments[0].start_s == pytest.approx(1.0)
    assert transcript.segments[0].end_s == pytest.approx(4.5)
    assert "stand" in transcript.segments[0].text
    assert transcript.duration_s == pytest.approx(9.0)


def test_parse_srt_rejects_garbage():
    with pytest.raises(TranscriptionError):
        parse_srt("no subtitles here at all")


def test_manual_transcript():
    transcript = manual_transcript(
        [(0.0, 3.0, "First line."), (3.0, 6.0, "Second line.")]
    )
    assert transcript.engine == "manual"
    assert len(transcript.segments) == 2
    assert transcript.full_text == "First line. Second line."


def test_manual_transcript_rejects_empty():
    with pytest.raises(TranscriptionError):
        manual_transcript([(0.0, 1.0, "   ")])


def test_extract_audio_fails_cleanly_on_silent_video(tmp_path):
    out = tmp_path / "audio.wav"
    with pytest.raises(TranscriptionError):
        extract_audio(VIDEOS / "demo_L090cm.mp4", out)


SAMPLE_URL = (
    "https://cdn-media.huggingface.co/speech_samples/sample1.flac"
)


def _speech_sample(tmp_path: Path) -> Path:
    """The checked-in fixture, or a fresh download of the same public
    sample when the fixture is absent (the repo's snapshot push cannot
    carry binary files, so a clean checkout re-fetches it)."""
    local = FIXTURES / "speech_sample.flac"
    if local.is_file():
        return local
    import urllib.request

    downloaded = tmp_path / "speech_sample.flac"
    urllib.request.urlretrieve(SAMPLE_URL, downloaded)
    return downloaded


@pytest.mark.slow
def test_whisper_transcribes_real_speech(tmp_path):
    pytest.importorskip("faster_whisper", reason="faster-whisper not installed")
    transcriber = WhisperTranscriber(model="tiny")
    transcript = transcriber.transcribe(_speech_sample(tmp_path))
    assert transcript.engine == "faster-whisper"
    assert transcript.language == "en"
    assert len(transcript.segments) >= 1
    assert len(transcript.full_text) > 20
    assert transcript.duration_s == pytest.approx(13.7, abs=1.0)
    # Segments are timed and ordered.
    starts = [s.start_s for s in transcript.segments]
    assert starts == sorted(starts)
    assert all(s.end_s > s.start_s for s in transcript.segments)


# ------------------------------------------- full spec audit (2026-11-26)

from mimforge.perception import EngineUnavailable  # noqa: E402


def test_whisper_model_load_failure_is_engine_unavailable(
    tmp_path, monkeypatch
):
    """A first-run model download failure (or any load error) must
    surface as EngineUnavailable -- the documented fallback signal
    -- never as a raw exception through the import click path."""
    import faster_whisper

    def _boom(*args, **kwargs):
        raise RuntimeError("no network for the model download")

    monkeypatch.setattr(faster_whisper, "WhisperModel", _boom)
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"RIFF")
    with pytest.raises(EngineUnavailable):
        WhisperTranscriber(model="tiny").transcribe(audio)


def test_whisper_empty_result_is_a_transcription_error(
    tmp_path, monkeypatch
):
    """No usable output is TranscriptionError by the module's own
    contract, so callers fall back instead of drafting nothing."""
    import faster_whisper

    class _Info:
        language = "en"

    class _SilentModel:
        def __init__(self, *args, **kwargs):
            pass

        def detect_language(self, *args, **kwargs):
            return "en", 0.99, []

        def transcribe(self, path, language=None, **kwargs):
            return iter([]), _Info()

    monkeypatch.setattr(faster_whisper, "WhisperModel", _SilentModel)
    import numpy as np

    monkeypatch.setattr(
        faster_whisper.audio,
        "decode_audio",
        lambda *args, **kwargs: np.zeros(16000, dtype=np.float32),
    )
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"RIFF")
    with pytest.raises(TranscriptionError):
        WhisperTranscriber(model="tiny").transcribe(audio)


# ----------------------- determinism (Stage D, 2026-12-07)
#
# Two identical calls on the Stage D audio gave 18 segments in
# 519 s, then 10 segments in 218 s. The cause: faster-whisper's
# default temperature is the LIST [0.0, 0.2, ..., 1.0], and any
# window that fails the temperature-0 thresholds is re-decoded at
# higher temperatures by UNSEEDED SAMPLING, with the differing text
# then conditioning every later window. The fix pins temperature
# to the single float 0.0 (greedy beam search only, no sampling)
# plus every other segmentation-affecting option, and detects the
# language once and reuses it. These tests pin that behaviour.

from mimforge.narration import DETERMINISTIC_TRANSCRIBE_OPTIONS  # noqa: E402


def test_whisper_transcribe_pins_deterministic_settings(
    tmp_path, monkeypatch
):
    """The decode call must carry the pinned settings: temperature
    is the single float 0.0 (never a fallback list -- a list means
    unseeded sampling on retry), VAD stays off, the language is the
    once-detected one, and the decoding options are explicit."""
    import faster_whisper

    captured = {}

    class _Seg:
        def __init__(self, start, end, text):
            self.start, self.end, self.text = start, end, text

    class _Info:
        language = "yo"

    class _CapturingModel:
        def __init__(self, *args, **kwargs):
            pass

        def detect_language(self, *args, **kwargs):
            captured["detect_calls"] = captured.get("detect_calls", 0) + 1
            return "yo", 0.9, []

        def transcribe(self, path, language=None, **kwargs):
            captured["language"] = language
            captured["kwargs"] = kwargs
            return iter([_Seg(0.0, 1.0, "hello")]), _Info()

    monkeypatch.setattr(faster_whisper, "WhisperModel", _CapturingModel)
    import numpy as np

    monkeypatch.setattr(
        faster_whisper.audio,
        "decode_audio",
        lambda *args, **kwargs: np.zeros(16000, dtype=np.float32),
    )
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"RIFF")
    transcript = WhisperTranscriber(model="tiny").transcribe(audio)
    assert transcript.language == "yo"
    assert captured["detect_calls"] == 1  # detected once, then reused
    assert captured["language"] == "yo"  # passed explicitly, never None
    kwargs = captured["kwargs"]
    assert kwargs["temperature"] == 0.0
    assert not isinstance(kwargs["temperature"], (list, tuple))
    assert kwargs["beam_size"] == 5
    assert kwargs["vad_filter"] is False
    assert kwargs["vad_parameters"] is None
    assert kwargs["condition_on_previous_text"] is True
    assert kwargs["word_timestamps"] is False
    assert kwargs["language_detection_threshold"] == 0.5
    assert kwargs["language_detection_segments"] == 1
    # The pinned dict is exactly what the call carries.
    for key, value in DETERMINISTIC_TRANSCRIBE_OPTIONS.items():
        assert kwargs[key] == value


def test_whisper_transcribe_uses_caller_language_without_detecting(
    tmp_path, monkeypatch
):
    """When the caller knows the language, it is pinned and no
    detection runs at all."""
    import faster_whisper

    captured = {}

    class _Seg:
        def __init__(self, start, end, text):
            self.start, self.end, self.text = start, end, text

    class _Info:
        language = "en"

    class _CapturingModel:
        def __init__(self, *args, **kwargs):
            pass

        def detect_language(self, *args, **kwargs):
            raise AssertionError("detection must not run")

        def transcribe(self, path, language=None, **kwargs):
            captured["language"] = language
            return iter([_Seg(0.0, 1.0, "hello")]), _Info()

    monkeypatch.setattr(faster_whisper, "WhisperModel", _CapturingModel)
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"RIFF")
    transcript = WhisperTranscriber(model="tiny").transcribe(
        audio, language="en"
    )
    assert transcript.language == "en"
    assert captured["language"] == "en"


@pytest.mark.slow
def test_whisper_transcription_is_deterministic(tmp_path):
    """Two transcriptions of the same fixed fixture through the
    app's own path must be IDENTICAL: same segment count, exact
    same boundaries (0.0 s tolerance -- greedy beam search with no
    sampling leaves nothing to vary) and same text."""
    pytest.importorskip("faster_whisper", reason="faster-whisper not installed")
    transcriber = WhisperTranscriber(model="tiny")
    sample = _speech_sample(tmp_path)
    first = transcriber.transcribe(sample)
    second = transcriber.transcribe(sample)
    assert first.language == second.language
    assert len(first.segments) == len(second.segments) >= 1
    for a, b in zip(first.segments, second.segments):
        assert a.start_s == b.start_s
        assert a.end_s == b.end_s
        assert a.text == b.text
    assert first.full_text == second.full_text
