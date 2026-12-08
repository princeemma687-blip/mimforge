"""Narration transcription (plan Phase 2.2).

The teacher's spoken narration is transcribed locally with
faster-whisper (Whisper ``base`` in lean mode, ``small`` in full mode --
see ``config.py``). Nothing leaves the machine: no cloud speech API is
used anywhere. When the engine or its model is unavailable, the failure
is explicit (``TranscriptionError`` / ``EngineUnavailable``) and the
caller falls back to a teacher-supplied transcript -- an SRT file or
manually entered timed lines -- so structuring (Phase 2.3) never blocks
on transcription.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import resources
from .perception import EngineUnavailable


class TranscriptionError(Exception):
    """Transcription could not run or produced no usable output."""


#: Pinned faster-whisper decoding settings for
#: :meth:`WhisperTranscriber.transcribe` (Stage D, 2026-12-07).
#:
#: WHY: the old call passed only ``beam_size=5`` and left everything
#: else at faster-whisper 1.2.1 defaults. The default ``temperature``
#: is the LIST ``[0.0, 0.2, 0.4, 0.6, 0.8, 1.0]``: any 30 s window
#: whose temperature-0 decode has gzip compression ratio > 2.4 or
#: average logprob < -1.0 is re-decoded at higher temperatures, and
#: for temperature > 0 faster-whisper samples (``beam_size=1``,
#: ``num_hypotheses=best_of``) with NO seed -- so the same audio
#: decodes differently run to run. On the Stage D audio (Yoruba
#: speech the model renders as fragments, i.e. exactly the
#: low-logprob / repetitive output that trips the fallback) two
#: identical calls gave 18 segments in 519 s, then 10 in 218 s,
#: and ``condition_on_previous_text`` carried each sampled window's
#: differing text into the next window's prompt, so the split
#: cascaded. Pinning ``temperature`` to the single float ``0.0``
#: removes the fallback list entirely: every window is one greedy
#: beam-search decode, no sampling anywhere. The fallback thresholds
#: are still pinned (they are inert with a single temperature, but a
#: future change must not silently reintroduce drift), as is every
#: other option that affects segmentation. ``vad_filter`` stays
#: ``False`` -- the app has never used Silero VAD, segmentation is
#: Whisper's own timestamps, and that is pinned rather than left to
#: a default. Language is NOT in this dict: it is detected once
#: (see :meth:`WhisperTranscriber._detect_language`) or supplied by
#: the caller, and passed explicitly.
DETERMINISTIC_TRANSCRIBE_OPTIONS: dict = {
    "beam_size": 5,
    "best_of": 5,  # inert at temperature 0 (only used when sampling)
    "patience": 1.0,
    "length_penalty": 1.0,
    # 1.1, not the library default 1.0: greedy (temperature-0)
    # decoding loops on repetitive speech -- counting "1, 2, 3..."
    # is repetitive by nature -- and the old fallback's sampling
    # was the escape hatch that broke those loops. With sampling
    # gone, the deterministic replacement is a fixed penalty on
    # already-generated tokens. Verified on the Stage D audio: with
    # 1.0 the 0-60 s windows loop ("A 100" x52, compression ratio
    # 14.85); with 1.1 the loops break, the counting is recovered
    # ("1, 2, 3 ... 20", "16.2", second count to 13), and every
    # segment's compression ratio is 0.91-1.31 (healthy, under the
    # 2.4 threshold). A hard no_repeat_ngram_size block was tried
    # and also works, but the soft penalty disturbs legitimate
    # repeats less ("We take the second one. We take the second
    # one." survives intact).
    "repetition_penalty": 1.1,
    "no_repeat_ngram_size": 0,
    # THE determinism pin: a single float, never a list. A list
    # means "retry at higher temperatures", and any temperature
    # above 0 means unseeded sampling.
    "temperature": 0.0,
    "compression_ratio_threshold": 2.4,
    "log_prob_threshold": -1.0,
    "no_speech_threshold": 0.6,
    "condition_on_previous_text": True,
    "prompt_reset_on_temperature": 0.5,  # inert at temperature 0
    "initial_prompt": None,
    "prefix": None,
    "suppress_blank": True,
    "suppress_tokens": [-1],
    "without_timestamps": False,
    "max_initial_timestamp": 1.0,
    "word_timestamps": False,
    "prepend_punctuations": "\"'“¿([{",
    "append_punctuations": "\"'.。,，!！?？:：”)]}、",
    "multilingual": False,
    "vad_filter": False,
    "vad_parameters": None,
    "max_new_tokens": None,
    "chunk_length": None,
    "clip_timestamps": "0",
    "hallucination_silence_threshold": None,
    "hotwords": None,
    "task": "transcribe",
    "log_progress": False,
    # Used by _detect_language, not by the decode call itself.
    "language_detection_threshold": 0.5,
    "language_detection_segments": 1,
}


@dataclass
class TranscriptSegment:
    start_s: float
    end_s: float
    text: str


@dataclass
class Transcript:
    segments: list[TranscriptSegment] = field(default_factory=list)
    language: str = ""
    engine: str = "none"  # "faster-whisper" | "srt" | "manual"
    model: str = ""

    @property
    def full_text(self) -> str:
        return " ".join(s.text.strip() for s in self.segments if s.text.strip())

    @property
    def duration_s(self) -> float:
        if not self.segments:
            return 0.0
        return max(s.end_s for s in self.segments)


def extract_audio(
    video_path: str | Path, out_path: str | Path, sample_rate: int = 16000
) -> Path:
    """Extract a video's audio track to mono WAV with ffmpeg.

    Raises TranscriptionError if the file has no audio track (a silent
    demonstration is valid -- the caller then uses a manual transcript).
    """
    video_path, out_path = Path(video_path), Path(out_path)
    if not video_path.is_file():
        raise TranscriptionError(f"video file not found: {video_path}")
    resolved = resources.ffmpeg_path()
    if resolved is None:
        raise EngineUnavailable("ffmpeg not available (no bundled copy found)")
    ffmpeg = str(resolved)
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-y",
                "-i",
                str(video_path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(sample_rate),
                str(out_path),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        raise TranscriptionError(
            f"extracting audio from {video_path} timed out"
        ) from None
    if proc.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
        raise TranscriptionError(
            f"no usable audio in {video_path} "
            f"(ffmpeg: {proc.stderr.strip() or 'empty output'})"
        )
    return out_path


class WhisperTranscriber:
    """Local transcription via faster-whisper. The model is loaded
    lazily, used once, and released -- lean mode loads one model at a
    time (see config.py: sequential_model_loading)."""

    def __init__(
        self,
        model: str = "base",
        device: str = "cpu",
        compute_type: str = "int8",
    ) -> None:
        self.model = model
        self.device = device
        self.compute_type = compute_type

    @staticmethod
    def available() -> bool:
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            return False
        return True

    def _detect_language(self, model, audio_path: Path) -> str:
        """Detect the audio's language ONCE, deterministically, and
        return it for reuse by the decode call below.

        faster-whisper's language detection is a deterministic argmax
        over the language-token probabilities of the first 30 s, but
        leaving ``language=None`` lets the decode call re-run it
        inside ``transcribe()`` with whatever defaults that version
        ships. Detecting here, with the thresholds pinned, makes the
        language an explicit, logged input to the decode instead of
        a hidden step inside it.
        """
        from faster_whisper.audio import decode_audio

        audio = decode_audio(str(audio_path), sampling_rate=16000)
        language, probability, _all_probs = model.detect_language(
            audio=audio,
            language_detection_segments=DETERMINISTIC_TRANSCRIBE_OPTIONS[
                "language_detection_segments"
            ],
            language_detection_threshold=DETERMINISTIC_TRANSCRIBE_OPTIONS[
                "language_detection_threshold"
            ],
        )
        return language

    def transcribe(
        self, audio_path: str | Path, language: str | None = None
    ) -> Transcript:
        """Transcribe ``audio_path`` with fully pinned decoding.

        ``language`` pins the decode language when the caller knows
        it; otherwise the language is detected once (see
        :meth:`_detect_language`) and reused. Either way the decode
        never re-detects and never samples.
        """
        if not self.available():
            raise EngineUnavailable(
                "faster-whisper is not installed; "
                "use a manual/SRT transcript instead"
            )
        from faster_whisper import WhisperModel

        audio_path = Path(audio_path)
        if not audio_path.is_file():
            raise TranscriptionError(f"audio file not found: {audio_path}")
        # Prefer a local model folder resolved through the
        # Resource Layer (bundled in a shipped build) over the
        # bare model name, which faster-whisper would download.
        model_ref = self.model
        if not Path(self.model).is_dir():
            local = resources.whisper_model_dir(self.model)
            if local is not None:
                model_ref = str(local)
        try:
            model = WhisperModel(
                model_ref,
                device=self.device,
                compute_type=self.compute_type,
            )
        except Exception as exc:
            # First run downloads the model; no network, a blocked
            # download or a runtime failure must surface as the
            # documented "engine unavailable", never as a raw crash.
            raise EngineUnavailable(
                f"the speech model {self.model!r} could not be loaded "
                f"({exc}); use a manual/SRT transcript instead"
            ) from None
        try:
            if language is None:
                language = self._detect_language(model, audio_path)
            segments, info = model.transcribe(
                str(audio_path),
                language=language,
                **DETERMINISTIC_TRANSCRIBE_OPTIONS,
            )
            transcript = Transcript(
                segments=[
                    TranscriptSegment(
                        start_s=float(s.start),
                        end_s=float(s.end),
                        text=s.text.strip(),
                    )
                    for s in segments
                ],
                language=info.language or "",
                engine="faster-whisper",
                model=self.model,
            )
        except Exception as exc:
            raise TranscriptionError(
                f"transcription failed ({exc})"
            ) from None
        finally:
            del model  # release the model immediately (lean mode)
        if not transcript.segments or not transcript.full_text:
            # The documented contract: no usable output is an error,
            # so callers fall back instead of drafting from nothing.
            raise TranscriptionError(
                "transcription produced no usable speech"
            )
        return transcript


# ------------------------------------------------- teacher-supplied input


_SRT_BLOCK = re.compile(
    r"(\d+)\s*\n"
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*"
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*\n"
    r"(.*?)(?=\n\s*\n|\Z)",
    re.DOTALL,
)


def _srt_time(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def parse_srt(text: str) -> Transcript:
    """Parse an SRT subtitle file into a Transcript."""
    segments = []
    for match in _SRT_BLOCK.finditer(text.strip()):
        start = _srt_time(*match.groups()[1:5])
        end = _srt_time(*match.groups()[5:9])
        body = " ".join(
            line.strip() for line in match.group(10).strip().splitlines()
        )
        if body:
            segments.append(
                TranscriptSegment(start_s=start, end_s=end, text=body)
            )
    if not segments:
        raise TranscriptionError("no subtitle blocks found in SRT input")
    return Transcript(segments=segments, engine="srt")


def manual_transcript(
    entries: list[tuple[float, float, str]],
) -> Transcript:
    """Build a Transcript from teacher-typed (start, end, text) lines."""
    segments = [
        TranscriptSegment(start_s=s, end_s=e, text=t.strip())
        for s, e, t in entries
        if t.strip() and e > s
    ]
    if not segments:
        raise TranscriptionError("manual transcript has no usable lines")
    return Transcript(segments=segments, engine="manual")
