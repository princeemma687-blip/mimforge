"""Wave 3 performance fixes -- correctness proofs.

Each fix in this wave is a pure optimisation: the examined
frames, masks, phonemes and audio must be IDENTICAL to the
pre-fix behaviour. These tests pin that equivalence against
reference implementations written the old (slow) way, on real
footage and the real bundled voice.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mimforge import perception, resources, speech  # noqa: E402
from mimforge.perception import iter_frames  # noqa: E402

ASSETS = Path.home() / "workspace" / "mimforge-assets"
CLIP = ASSETS / "commons_blocked_pendulum_slowmo.mp4"

needs_clip = pytest.mark.skipif(
    not CLIP.is_file(), reason="standard clip not on this machine"
)

VOICE_DIR = resources.piper_voice_dir()
needs_voice = pytest.mark.skipif(
    VOICE_DIR is None, reason="bundled Piper voice not staged here"
)


def _checksum(frame: np.ndarray) -> str:
    return hashlib.sha256(frame.tobytes()).hexdigest()


def _reference_frames_read_only(path, stride):
    """The pre-fix iter_frames: read() (full decode) EVERY frame,
    yield every stride-th one."""
    import cv2

    cap = cv2.VideoCapture(str(path))
    assert cap.isOpened()
    fps = float(cap.get(cv2.CAP_PROP_FPS)) or 30.0
    out = []
    index = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if index % stride == 0:
                out.append((index, index / fps, _checksum(frame)))
            index += 1
    finally:
        cap.release()
    return out


# ------------------------------------------------------------ (a) grab-skip


@needs_clip
def test_iter_frames_grab_matches_read_only_reference():
    stride = 5
    expected = _reference_frames_read_only(CLIP, stride)
    got = [
        (index, t, _checksum(frame))
        for index, t, frame in iter_frames(CLIP, stride=stride)
    ]
    assert len(expected) > 100  # the standard clip, stride 5
    assert [g[0] for g in got] == [e[0] for e in expected]
    assert [g[1] for g in got] == pytest.approx([e[1] for e in expected])
    assert [g[2] for g in got] == [e[2] for e in expected]


# ------------------------------------------------------------ (b) band mask


def _reference_band_mask(frame, low, high):
    """The pre-fix implementation: per-channel float copies."""
    mask = np.ones(frame.shape[:2], dtype=bool)
    for c in range(3):
        channel = frame[:, :, c].astype(np.float32)
        mask &= (channel >= low[c]) & (channel <= high[c])
    return mask.astype(np.uint8)


@needs_clip
def test_band_mask_inrange_matches_reference_on_real_frames():
    bands = [
        # integer prompt-style band
        (np.array([0.0, 0.0, 150.0]), np.array([90.0, 90.0, 255.0])),
        # fractional bounds (the tracker's gain-scaled band is float)
        (np.array([10.5, 0.25, 200.2]), np.array([80.9, 60.5, 254.7])),
        # out-of-range bounds clamp like the float comparisons
        (np.array([-5.0, 20.0, 0.0]), np.array([300.0, 90.0, 128.0])),
        # an empty interval admits nothing, in both implementations
        (np.array([100.0, 0.0, 0.0]), np.array([50.0, 255.0, 255.0])),
    ]
    frames = []
    for index, _t, frame in iter_frames(CLIP, stride=100):
        frames.append(frame)
        if len(frames) >= 4:
            break
    assert frames, "no frames sampled from the standard clip"
    for frame in frames:
        for low, high in bands:
            got = perception._band_mask(frame, low, high)
            expected = _reference_band_mask(frame, low, high)
            assert got.dtype == np.uint8
            assert set(np.unique(got)) <= {0, 1}
            assert np.array_equal(got, expected)


# ------------------------------------------------------- (c) phonemizer cache


@needs_voice
def test_phonemizer_cache_identity_and_output():
    first = speech._phonemizer_for_voice_dir(VOICE_DIR)
    second = speech._phonemizer_for_voice_dir(VOICE_DIR)
    assert first is second  # the same object: no rebuild per call
    fresh = speech.LexiconPhonemizer.from_voice_dir(VOICE_DIR)
    assert first is not fresh
    text = "Measure the length carefully. Time twenty oscillations."
    # The cached phonemizer's output is the fresh one's output.
    assert first.sentences(text) == fresh.sentences(text)


@needs_voice
def test_piper_synthesize_audio_is_deterministic_across_engines():
    """Two Piper engines share the cached phonemizer; the audio
    for a fixed text must be byte-identical between them (and so
    identical to the uncached path, whose phonemes are proven
    equal above)."""
    text = "The machine is ready."
    engine_a = speech.PiperEngine(VOICE_DIR)
    engine_b = speech.PiperEngine(VOICE_DIR)
    wav_a, dur_a = engine_a.synthesize(text)
    wav_b, dur_b = engine_b.synthesize(text)
    assert wav_a == wav_b
    assert dur_a == dur_b


# ------------------------------------------------- (d) SAM session sharing


def test_shared_segmenter_is_reused_per_folder(tmp_path):
    from mimforge import sam_tracker

    one = sam_tracker._shared_segmenter(tmp_path)
    two = sam_tracker._shared_segmenter(tmp_path)
    assert one is two  # one session bind per folder per process
    other = sam_tracker._shared_segmenter(tmp_path / "elsewhere")
    assert other is not one


# ------------------------------------------------- (e) machine view scale


def test_machine_view_starts_at_half_scale_and_steps_up(app=None):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from mimforge.ui.machine_view import MachineViewWidget

    QApplication.instance() or QApplication([])
    widget = MachineViewWidget(force_fallback=True)
    try:
        # Starts at 0.5, not full scale (the slow first frames).
        assert widget.render_scale == 0.5
        # Sustained comfortably-fast frames (EMA < 8 ms) step the
        # scale back UP one step after the good-tick run.
        for _ in range(60):
            widget._adapt_scale(1.0)
        assert widget.render_scale == pytest.approx(0.66)
        # Slow frames step back DOWN again (existing behaviour).
        for _ in range(10):
            widget._adapt_scale(200.0)
            if widget.render_scale == 0.5:
                break
        assert widget.render_scale == 0.5
        # The fallback path is untouched by the scale change.
        assert widget.using_fallback
        widget.render_frame_now()
        assert widget.pages.currentIndex() == 1
    finally:
        widget.close()
