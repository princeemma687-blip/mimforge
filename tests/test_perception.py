"""Phase 2.1: ingest + generic object tracking.

Test T2.1 runs on the synthetic reference clip (the experiment's
rendered video): the tracked object must be present in >= 98% of
frames and the period recovered from the track must match the clip's
known period. Periodic analysis is also checked on a synthetic sine
track with a known period.
"""

from pathlib import Path

import numpy as np
import pytest

from mimforge.perception import (
    ColourPrompt,
    IngestError,
    TrackResult,
    analyse_periodic,
    period_from_crossings,
    probe_video,
    track_object,
    upward_crossing_times,
)

VIDEOS = (
    Path(__file__).resolve().parents[1]
    / "experiments"
    / "pendulum_proof"
    / "output"
    / "videos"
)

# The reference clip's object is strongly red; the prompt is supplied as
# data, exactly as a template/teacher would supply it.
RED_PROMPT = ColourPrompt(
    name="red-object", bgr_low=(0, 0, 150), bgr_high=(110, 110, 255)
)


def test_probe_reads_reference_clip():
    info = probe_video(VIDEOS / "demo_L090cm.mp4")
    assert info.duration_s == pytest.approx(21.87, abs=0.1)
    assert info.frame_count == 656
    assert info.fps == pytest.approx(30.0)
    assert info.width > 0 and info.height > 0
    assert info.has_audio is False


def test_probe_missing_file_raises_cleanly():
    with pytest.raises(IngestError):
        probe_video(VIDEOS / "no-such-clip.mp4")


def test_track_object_coverage_and_period():
    """T2.1: track present in >= 98% of frames; period recovered."""
    track = track_object(VIDEOS / "demo_L090cm.mp4", RED_PROMPT)
    assert track.coverage >= 0.98, f"coverage {track.coverage:.3f} < 0.98"
    assert track.gaps == []
    analysis = analyse_periodic(track, axis="x")
    # Clip was rendered with L = 0.90 m; small-angle period ~1.90 s.
    assert analysis.mean_period_s == pytest.approx(1.90, abs=0.05)
    assert analysis.n_crossings >= 10
    # The two half-run estimates agree (stable tracking, no drift).
    assert abs(
        analysis.period_first_half_s - analysis.period_second_half_s
    ) < 0.05


def test_track_object_all_five_lengths():
    """Same tracker, same prompt, five clips: period shortens with length."""
    periods = []
    for length in ("090", "080", "070", "060", "050"):
        track = track_object(VIDEOS / f"demo_L{length}cm.mp4", RED_PROMPT)
        assert track.coverage >= 0.98
        periods.append(analyse_periodic(track, axis="x").mean_period_s)
    assert periods == sorted(periods, reverse=True)
    assert periods[0] == pytest.approx(1.90, abs=0.05)
    assert periods[-1] == pytest.approx(1.42, abs=0.05)


def test_periodic_analysis_on_synthetic_sine():
    t = np.linspace(0, 20, 2001)
    y = np.sin(2 * np.pi * t / 2.5)  # known period 2.5 s
    crossings = upward_crossing_times(t, y)
    period, _ = period_from_crossings(crossings)
    assert period == pytest.approx(2.5, abs=0.01)


def test_periodic_analysis_rejects_flat_track():
    t = np.linspace(0, 10, 101)
    y = np.zeros_like(t)
    with pytest.raises(ValueError):
        period_from_crossings(upward_crossing_times(t, y))


def _square_wave_track(n_upward: int) -> TrackResult:
    """A track whose x values step between -1 and +1, crossing
    its equilibrium (0) upward exactly ``n_upward`` times: each
    [-1, -1, +1, +1] block contributes one upward crossing, 4 s
    after the previous one."""
    block = np.array([-1.0, -1.0, 1.0, 1.0])
    values = np.concatenate([block] * n_upward)
    times = np.arange(values.size, dtype=float)
    return TrackResult(
        times=times, xs=values, ys=np.zeros_like(values),
        fps=1.0, frames_total=values.size, frames_tracked=values.size,
    )


def test_periodic_analysis_refuses_two_crossings():
    """Stage D: the grey colour track's x axis reported a 28.903 s
    'period' from 2 crossings -- a single interval presented as a
    period, with both half-run estimates the same number. Two
    crossings refuse, so the import records no period at all
    instead of carrying a junk period forward as if measured."""
    with pytest.raises(ValueError):
        analyse_periodic(_square_wave_track(2), axis="x")


def test_periodic_analysis_accepts_three_crossings():
    """Three crossings (two intervals) still yield a period: the
    guard refuses only the case that cannot establish one."""
    analysis = analyse_periodic(_square_wave_track(3), axis="x")
    assert analysis.mean_period_s == pytest.approx(4.0)
    assert analysis.n_crossings == 3


def test_halves_agreement_tolerance():
    """The 25% halves rule, on the Stage D numbers and the
    boundary: the red track's halves (2.06 vs 3.98 s, 63%
    apart) and the grey track's (18.08 vs 2.78 s, 147% apart)
    both refuse; halves 22% apart agree; identical halves
    agree with zero difference."""
    from mimforge.perception import halves_agreement

    agrees, rel = halves_agreement(2.06, 3.98)
    assert not agrees
    assert rel == pytest.approx(0.63, abs=0.02)
    agrees, rel = halves_agreement(18.08, 2.78)
    assert not agrees
    assert rel == pytest.approx(1.47, abs=0.02)
    agrees, rel = halves_agreement(2.0, 2.5)
    assert agrees
    assert rel == pytest.approx(0.22, abs=0.02)
    agrees, rel = halves_agreement(2.5, 2.5)
    assert agrees
    assert rel == 0.0


def _varying_period_track() -> TrackResult:
    """A track whose upward crossings sit at 2.0, 20.08, 38.16,
    40.94 and 43.72 s: intervals 18.08, 18.08, 2.78, 2.78 --
    the grey Stage D track's shape (first half 18.08 s, second
    half 2.78 s). Built as brief +1 blips on a -1 baseline so
    each blip's leading edge is one upward crossing."""
    times = np.arange(0.0, 45.0, 0.05)
    values = np.full_like(times, -1.0)
    for c in (2.0, 20.08, 38.16, 40.94, 43.72):
        values[(times >= c) & (times < c + 0.15)] = 1.0
    return TrackResult(
        times=times, xs=values, ys=np.zeros_like(values),
        fps=20.0, frames_total=values.size, frames_tracked=values.size,
    )


def test_periodic_analysis_refuses_disagreeing_halves():
    """Stage D open case: 10.43 s from 7 crossings, halves 18.08
    vs 2.78 s. The halves disagree far beyond the 25% tolerance,
    so the analysis refuses instead of carrying the mean forward
    as if it were a period -- drift, not oscillation."""
    with pytest.raises(ValueError) as caught:
        analyse_periodic(_varying_period_track(), axis="x")
    # The first half measures 18.10 s, not 18.08 s: the crossing
    # is interpolated between samples, so it lands a fraction of
    # a sample past each blip's leading edge. The refusal, and
    # the 147% disagreement, are what the test pins.
    assert "18.10" in str(caught.value)
    assert "2.78" in str(caught.value)


def test_periodic_analysis_accepts_agreeing_halves():
    """The same construction with steady intervals yields the
    period: the halves rule refuses drift, not real periods."""
    times = np.arange(0.0, 25.0, 0.05)
    values = np.full_like(times, -1.0)
    for c in (2.0, 6.5, 11.0, 15.5, 20.0):
        values[(times >= c) & (times < c + 0.15)] = 1.0
    track = TrackResult(
        times=times, xs=values, ys=np.zeros_like(values),
        fps=20.0, frames_total=values.size, frames_tracked=values.size,
    )
    analysis = analyse_periodic(track, axis="x")
    assert analysis.mean_period_s == pytest.approx(4.5)
    assert analysis.n_crossings == 5


# ------------------------------------------- full spec audit (2026-11-26)


def test_split_period_estimates_rejects_no_intervals():
    """No intervals must raise, not return NaN 'estimates'."""
    import numpy as np
    import pytest

    from mimforge.perception import split_period_estimates

    with pytest.raises(ValueError):
        split_period_estimates(np.array([]))


# ------------------------------------------------- frame motion signature


def _write_video(path, frames, fps=30.0):
    """Write ``frames`` (BGR uint8 arrays) to ``path`` as mp4."""
    import cv2

    height, width = frames[0].shape[:2]
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height)
    )
    for frame in frames:
        writer.write(frame)
    writer.release()


def test_frame_signature_static_video_is_static(tmp_path):
    """Identical frames: the difference series is flat, so the
    signature is "static" -- never a period, never "none"."""
    import numpy as np

    from mimforge.perception import frame_motion_signature

    frame = np.full((90, 160, 3), 128, dtype=np.uint8)
    path = tmp_path / "static.mp4"
    _write_video(path, [frame] * 60)
    signature = frame_motion_signature(path)
    assert signature["motion"] == "static"
    assert signature["samples"] >= 9


def test_frame_signature_periodic_video_is_periodic(tmp_path):
    """A dot swinging sinusoidally (true period 2.0 s): the
    difference series repeats, so the signature is "periodic".
    The reported peak lag is the DIFFERENCE period (half the
    true period) and is never presented as a measurement -- the
    signature carries only the label."""
    import numpy as np

    from mimforge.perception import frame_motion_signature

    frames = []
    for i in range(180):  # 6 s at 30 fps
        frame = np.zeros((90, 160, 3), dtype=np.uint8)
        x = int(80 + 50 * np.sin(2 * np.pi * i / 60.0))
        frame[40:50, x - 5 : x + 5] = 255
        frames.append(frame)
    path = tmp_path / "periodic.mp4"
    _write_video(path, frames)
    signature = frame_motion_signature(path)
    assert signature["motion"] == "periodic"
    assert signature["peak"] is not None
    assert signature["peak"] >= 0.65
    assert signature["repeat"] is not None
    assert signature["repeat"] >= 0.30


def test_frame_signature_proof_pendulum_is_periodic():
    """The proof pendulum clip (true period 1.90 s) reads
    periodic from frame differences alone -- no tracker, no
    SAM, no colour prompt needed for the third signal."""
    from mimforge.perception import frame_motion_signature

    signature = frame_motion_signature(VIDEOS / "demo_L090cm.mp4")
    assert signature["motion"] == "periodic"
    assert signature["peak"] == pytest.approx(0.845, abs=0.05)
    assert signature["peak_lag_s"] == pytest.approx(1.0, abs=0.15)


def test_frame_signature_missing_file_is_none():
    """An unreadable video is "none", never an exception."""
    from mimforge.perception import frame_motion_signature

    signature = frame_motion_signature(VIDEOS / "no-such-clip.mp4")
    assert signature["motion"] == "none"
    assert signature["samples"] == 0
