"""Tracker identity (Stage D): coverage without identity.

Stage D proved every tracker can report high coverage while
following the wrong thing: colour 99.3% / 92.9%, SAM click 100%,
performer 14.0% -- none of them the object asked for. These
tests use the Stage D evidence files as regression fixtures
(they live outside the repo, next to the Stage D report, so
every fixture test skips cleanly when they are not on the
machine): the recorded tracks must now FAIL identity, while a
clean synthetic oscillation PASSES it.

The live colour re-run at the end re-runs the app's own colour
tracker on the Stage D clip with the exact prompts Stage D used
and requires the same verdicts -- the engine, not just the
recorded numbers, must now refuse the false locks.
"""

import json
from pathlib import Path

import numpy as np
import pytest

from mimforge.perception import (
    ColourPrompt,
    TrackResult,
    _periodic_record_check,
    assess_performer_identity,
    assess_track_identity,
    detect_picture_band,
    track_object,
)

STAGE_D = (
    Path.home()
    / "workspace"
    / "goals"
    / "hackathon-and-competition-planning"
    / "hidden_files"
    / "stage-d"
)
CLIP = Path.home() / "workspace" / "mimforge-assets" / (
    "fb_eze_pendulum_bench_trim.mp4"
)

# The picture band Stage D measured by frame inspection
# (rows 388-843 of the 1280-tall frame).
BAND = (388, 843)


def _sine_track(
    period: float = 1.9,
    duration: float = 20.0,
    fps: float = 30.0,
    cx0: float = 360.0,
    amp: float = 150.0,
    cy: float = 500.0,
    area: float = 770.0,
) -> TrackResult:
    """A clean oscillation about the middle of the working area,
    with a stable mask area -- the shape a real demonstration
    track has."""
    t = np.linspace(0, duration, int(duration * fps) + 1)
    xs = cx0 + amp * np.sin(2 * np.pi * t / period)
    ys = np.full_like(t, cy)
    return TrackResult(
        times=t,
        xs=xs,
        ys=ys,
        fps=fps,
        frames_total=len(t),
        frames_tracked=len(t),
        width_px=720,
        height_px=1280,
        areas_px=np.full_like(t, area, dtype=float),
    )


def _filmed(values: np.ndarray, seed: int = 7) -> np.ndarray:
    """A filmed object's centroid jitters between frames: add
    deterministic sub-pixel noise so a synthetic still track
    behaves like footage, not a static graphic. The footage
    identity check fails bit-identical positions (a slides-only
    video's diagram element), so a synthetic track that is meant
    to stand for a filmed load must jitter like one -- an exactly
    constant track is a diagram, not a load."""
    rng = np.random.default_rng(seed)
    return values + rng.uniform(-0.5, 0.5, values.shape)


# ------------------------------------------------------------ unit checks


def test_clean_oscillation_passes_identity():
    track = _sine_track()
    result = assess_track_identity(
        track, expected_area_px=770.0, picture_band=BAND
    )
    assert result.passed, result.reason
    assert all(c.passed for c in result.checks.values())
    assert result.checks["motion"].detail.startswith("steady period")
    # A filmed object jitters: the footage check passes too.
    assert result.checks["footage"].passed


def test_slides_like_track_fails_footage_check():
    """Sweep fix 4: a slides-only video defeats every other
    check -- the tracker follows a diagram element that never
    moves, the frozen-run check does not judge stillness for a
    static-fit practical, and the spread check PASSES a still
    diagram (it stays in one place, exactly as a held load
    should). The tell is in the positions themselves: a filmed
    object jitters between frames, while a static graphic is
    bit-identical. An exactly constant track -- 100% of
    consecutive positions identical, longest run 601 frames --
    fails identity on the footage check alone, with the size
    and spread checks still passing."""
    t = np.linspace(0, 20, 601)
    track = TrackResult(
        times=t, xs=np.full_like(t, 360.0), ys=np.full_like(t, 500.0),
        fps=30.0, frames_total=len(t), frames_tracked=len(t),
        width_px=720, height_px=1280,
        areas_px=np.full_like(t, 770.0),
    )
    result = assess_track_identity(
        track, expected_area_px=770.0, expected_motion=None,
        picture_band=BAND,
    )
    assert not result.passed
    assert not result.checks["footage"].passed
    assert "static graphic" in result.checks["footage"].detail
    assert result.checks["size"].passed
    assert result.checks["spread"].passed


def test_size_mismatch_fails_identity():
    """Stage D's SAM frame-0 mask was 17,775 px -- about 25x the
    ~770 px load it was clicked on. A followed thing that size
    is not the load, however steadily it moves."""
    track = _sine_track(area=17775.0)
    result = assess_track_identity(
        track, expected_area_px=770.0, picture_band=BAND
    )
    assert not result.passed
    assert not result.checks["size"].passed
    assert "17775" in result.checks["size"].detail
    assert "23.1x" in result.checks["size"].detail


def test_bottom_strip_fails_identity():
    """A track that lives at the bottom edge of the picture is
    following the bench, not the apparatus -- however steady its
    motion looks. (Stage D: red median y 797, grey median y 832,
    both on the bench front edge.)"""
    track = _sine_track(cy=820.0)
    result = assess_track_identity(track, picture_band=BAND)
    assert not result.passed
    assert not result.checks["spatial"].passed
    assert "bench edge" in result.checks["spatial"].detail


def test_frozen_track_fails_identity():
    """One object followed through the clip never sits within
    2 px of one spot for 10 s. A chained prompt latched onto a
    static bench object does exactly that."""
    t = np.linspace(0, 20, 601)
    xs = 360 + 150 * np.sin(2 * np.pi * t / 1.9)
    ys = np.full_like(t, 500.0)
    # Freeze the middle 10 s: the object stops dead mid-track.
    frozen = (t >= 5.0) & (t < 15.0)
    xs = np.where(frozen, xs[np.searchsorted(t, 5.0)], xs)
    ys = np.where(frozen, 500.0, ys)
    track = TrackResult(
        times=t, xs=xs, ys=ys, fps=30.0,
        frames_total=len(t), frames_tracked=len(t),
        width_px=720, height_px=1280,
    )
    result = assess_track_identity(track, picture_band=BAND)
    assert not result.passed
    assert not result.checks["temporal"].passed
    assert "frozen for 10.0 s" in result.checks["temporal"].detail


def test_teleport_fails_identity():
    """A single 150 px jump onto different clutter, in a track
    that otherwise moves ~10 px between frames, is a re-lock --
    not the object moving."""
    track = _sine_track()
    xs = track.xs.copy()
    xs[300:] += 150.0  # one level shift mid-track
    jumped = TrackResult(
        times=track.times, xs=xs, ys=track.ys, fps=track.fps,
        frames_total=track.frames_total,
        frames_tracked=track.frames_tracked,
        width_px=720, height_px=1280,
    )
    result = assess_track_identity(jumped, picture_band=BAND)
    assert not result.passed
    assert not result.checks["temporal"].passed
    assert "jumps" in result.checks["temporal"].detail


def test_area_variance_fails_identity():
    """A "thing" whose mask area alternates between 100 and
    3000 px is fragmenting clutter, not one object followed
    through the clip -- even though its centroid oscillates
    steadily."""
    track = _sine_track()
    areas = np.where(
        np.arange(track.times.size) % 2 == 0, 100.0, 3000.0
    )
    varying = TrackResult(
        times=track.times, xs=track.xs, ys=track.ys, fps=track.fps,
        frames_total=track.frames_total,
        frames_tracked=track.frames_tracked,
        width_px=720, height_px=1280, areas_px=areas,
    )
    result = assess_track_identity(varying, picture_band=BAND)
    assert not result.passed
    assert not result.checks["temporal"].passed
    assert "changing size" in result.checks["temporal"].detail


def test_empty_track_fails_identity():
    track = TrackResult(
        times=np.empty(0), xs=np.empty(0), ys=np.empty(0),
        fps=30.0, frames_total=420, frames_tracked=0,
        width_px=720, height_px=1280,
    )
    result = assess_track_identity(track, picture_band=BAND)
    assert not result.passed
    assert "nothing was measured" in result.reason


def test_static_practical_with_stated_size_passes():
    """A static-fit practical's object legitimately sits still:
    with the motion check not expected and the size stated, the
    verdict rests on size + position, and a still load in the
    working area passes."""
    t = np.linspace(0, 20, 601)
    track = TrackResult(
        times=t, xs=_filmed(np.full_like(t, 360.0)),
        ys=_filmed(np.full_like(t, 500.0), seed=8),
        fps=30.0, frames_total=len(t), frames_tracked=len(t),
        width_px=720, height_px=1280,
        areas_px=np.full_like(t, 770.0),
    )
    result = assess_track_identity(
        track, expected_area_px=770.0, expected_motion=None,
        picture_band=BAND,
    )
    assert result.passed, result.reason
    assert not result.checks["motion"].checked
    assert result.checks["size"].passed


def test_static_practical_without_size_cannot_confirm():
    """Identity needs positive evidence: a static-fit track with
    no expected size stated has only its position to vouch for
    it, and that never confirms the object -- the verdict is
    FAILED with the reason, not a quiet pass."""
    t = np.linspace(0, 20, 601)
    track = TrackResult(
        times=t, xs=_filmed(np.full_like(t, 360.0)),
        ys=_filmed(np.full_like(t, 500.0), seed=8),
        fps=30.0, frames_total=len(t), frames_tracked=len(t),
        width_px=720, height_px=1280,
    )
    result = assess_track_identity(
        track, expected_motion=None, picture_band=BAND
    )
    assert not result.passed
    assert "could not be confirmed" in result.reason


def test_static_load_step_still_passes_spread():
    """No over-tightening: a held load that steps a little when
    the teacher changes the load is still one object in one
    place. A 10 px step is inside the spread radius (half the
    load's own linear size, ~14 px either side of the median),
    and below the relocation jump -- the track passes. A step
    past half the object's own size is NOT a small load change
    any more, and the spread check is right to fail it."""
    t = np.linspace(0, 20, 601)
    ys = np.where(t < 10.0, 500.0, 510.0)
    track = TrackResult(
        times=t, xs=_filmed(np.full_like(t, 360.0)),
        ys=_filmed(ys, seed=8),
        fps=30.0, frames_total=len(t), frames_tracked=len(t),
        width_px=720, height_px=1280,
        areas_px=np.full_like(t, 770.0),
    )
    result = assess_track_identity(
        track, expected_area_px=770.0, expected_motion=None,
        picture_band=BAND,
    )
    assert result.passed, result.reason
    assert result.checks["spread"].passed
    assert result.reason


def test_static_wandering_track_fails_spread():
    """A static assessment of a track that lives in two places:
    the first half at (360, 500), the second at (200, 650).
    Median size and median position both look fine, and the area
    never varies -- but the centroid never stays in one place,
    and the single 212 px step between the halves is a
    relocation that never comes back. The spread check fails
    it on both counts."""
    t = np.linspace(0, 20, 601)
    xs = np.where(t < 10.0, 360.0, 200.0)
    ys = np.where(t < 10.0, 500.0, 650.0)
    track = TrackResult(
        times=t, xs=xs, ys=ys,
        fps=30.0, frames_total=len(t), frames_tracked=len(t),
        width_px=720, height_px=1280,
        areas_px=np.full_like(t, 770.0),
    )
    result = assess_track_identity(
        track, expected_area_px=770.0, expected_motion=None,
        picture_band=BAND,
    )
    assert not result.passed
    assert not result.checks["spread"].passed
    assert "does not stay in one place" in result.checks["spread"].detail
    assert "does not come back" in result.checks["spread"].detail


def test_every_identity_verdict_carries_a_reason():
    """Every verdict -- pass AND fail -- carries a non-empty
    reason stating its evidence. The empty-reason pass is itself
    a defect: it once let a wandering track through as
    "confirmed" with nothing to show for it (density, Wave 2)."""
    cases = [
        ("clean oscillation passes", _sine_track(), {}),
        (
            "size mismatch fails",
            _sine_track(area=17775.0),
            {"expected_area_px": 770.0},
        ),
        (
            "bottom strip fails",
            _sine_track(cy=820.0),
            {},
        ),
        (
            "static load passes",
            TrackResult(
                times=np.linspace(0, 20, 601),
                xs=np.full(601, 360.0),
                ys=np.full(601, 500.0),
                fps=30.0, frames_total=601, frames_tracked=601,
                width_px=720, height_px=1280,
                areas_px=np.full(601, 770.0),
            ),
            {"expected_area_px": 770.0, "expected_motion": None},
        ),
        (
            "static without size cannot confirm",
            TrackResult(
                times=np.linspace(0, 20, 601),
                xs=np.full(601, 360.0),
                ys=np.full(601, 500.0),
                fps=30.0, frames_total=601, frames_tracked=601,
                width_px=720, height_px=1280,
            ),
            {"expected_motion": None},
        ),
        (
            "empty track fails",
            TrackResult(
                times=np.empty(0), xs=np.empty(0), ys=np.empty(0),
                fps=30.0, frames_total=420, frames_tracked=0,
                width_px=720, height_px=1280,
            ),
            {},
        ),
    ]
    for label, track, kwargs in cases:
        result = assess_track_identity(
            track, picture_band=BAND, **kwargs
        )
        assert result.reason, f"{label}: empty reason"
    # And the performer verdicts, pass and fail.
    passing_performer = {
        "frames": [
            {
                "i": i, "t": i * 0.4, "present": True,
                "cx": 0.30 + 0.02 * i, "cy": 0.50,
                "w": 0.30, "h": 0.40,
            }
            for i in range(10)
        ]
    }
    passed = assess_performer_identity(passing_performer)
    assert passed.passed, passed.reason
    assert passed.reason
    assert "10 of 10" in passed.reason
    failing_performer = {
        "frames": [
            {
                "i": i, "t": i * 0.4, "present": True,
                "cx": 0.50, "cy": 0.50, "w": 1.0, "h": 1.0,
            }
            for i in range(10)
        ]
    }
    failed = assess_performer_identity(failing_performer)
    assert not failed.passed
    assert failed.reason


# ------------------------------------------------- Stage E fixtures


STAGE_E = (
    Path.home()
    / "workspace"
    / "goals"
    / "hackathon-and-competition-planning"
    / "hidden_files"
    / "stage-e"
)


@pytest.mark.skipif(
    not (STAGE_E / "density" / "sam_keyframe.json").is_file(),
    reason="Stage E density evidence is not on this machine",
)
def test_density_sam_track_fails_identity_on_spread():
    """Wave 2 root cause, as a regression: the density video's
    SAM track (0.995 coverage, median area ~12,182 px vs the
    measured ~11,000 px assembly, median y=250 in the working
    area) PASSED identity with an empty reason, and a junk
    8.67 s period was stored from it. The track wanders off the
    spring balance between shot cuts -- board edge, teacher's
    shirt, board writing -- so the spread check must now fail
    it: only 43% of frames sit within 55 px (half the object's
    own linear size) of the median centre."""
    recorded = json.loads(
        (STAGE_E / "density" / "sam_keyframe.json").read_text()
    )
    track = TrackResult(
        times=np.array(recorded["times_s"]),
        xs=np.array(recorded["xs_px"]),
        ys=np.array(recorded["ys_px"]),
        fps=30.0,
        frames_total=recorded["frames_total"],
        frames_tracked=recorded["frames_tracked"],
        width_px=640,
        height_px=360,
        areas_px=np.array(recorded["areas_px"]),
    )
    result = assess_track_identity(
        track, expected_area_px=11000.0, expected_motion=None,
    )
    assert not result.passed
    assert result.reason
    assert not result.checks["spread"].passed
    assert "does not stay in one place" in result.checks["spread"].detail
    assert "43%" in result.checks["spread"].detail
    # The checks the old gate passed on still pass -- the spread
    # check is the one that catches the wander, not a blanket
    # reject.
    assert result.checks["size"].passed
    assert result.checks["spatial"].passed


@pytest.mark.skipif(
    not (STAGE_E / "optics" / "sam_keyframe.json").is_file(),
    reason="Stage E optics evidence is not on this machine",
)
def test_optics_sam_track_fails_identity_on_size():
    """The optics video's SAM track migrates off the glass block
    onto the paper: the size gate catches it (median ~11,153 px
    vs the measured ~1,650 px block, 6.8x). The spread check
    fails it too (50% within radius) -- either gate alone is
    enough, and neither may pass it."""
    recorded = json.loads(
        (STAGE_E / "optics" / "sam_keyframe.json").read_text()
    )
    track = TrackResult(
        times=np.array(recorded["times_s"]),
        xs=np.array(recorded["xs_px"]),
        ys=np.array(recorded["ys_px"]),
        fps=15.0,
        frames_total=recorded["frames_total"],
        frames_tracked=recorded["frames_tracked"],
        width_px=352,
        height_px=288,
        areas_px=np.array(recorded["areas_px"]),
    )
    result = assess_track_identity(
        track, expected_area_px=1650.0, expected_motion=None,
    )
    assert not result.passed
    assert not result.checks["size"].passed
    assert "6.8x" in result.checks["size"].detail
    assert not result.checks["spread"].passed


@pytest.mark.skipif(
    not (STAGE_D / "colour_hooke_red.json").is_file(),
    reason="Stage D evidence files are not on this machine",
)
def test_stage_d_colour_periodic_summaries_fail_motion():
    """The recorded periodic summaries, read exactly as the
    import stored them: red has no period on x and halves 2.06
    vs 3.98 s on y; grey has 2 crossings on x (one interval)
    and halves 18.08 vs 2.78 s on y. Both fail the motion
    signal on both axes."""
    for name in ("colour_hooke_red", "colour_load_grey"):
        recorded = json.loads((STAGE_D / f"{name}.json").read_text())
        for axis in ("x", "y"):
            check = _periodic_record_check(axis, recorded["periodic"][axis])
            assert not check.passed, f"{name} {axis} unexpectedly passed"
            assert check.checked
    grey = json.loads((STAGE_D / "colour_load_grey.json").read_text())
    assert "only 2 upward crossings" in _periodic_record_check(
        "x", grey["periodic"]["x"]
    ).detail


@pytest.mark.skipif(
    not (STAGE_D / "sam_click.json").is_file(),
    reason="Stage D evidence files are not on this machine",
)
def test_stage_d_sam_track_fails_identity():
    """The full-SAM click track: 420/420 frames, 100% coverage,
    median (423, 742) -- the wrong object. Identity must fail
    it on motion (no steady period on either axis) and temporal
    (a 25 s frozen stretch plus a jump onto different clutter),
    while the spatial check PASSES it: the gate is specific, not
    a blanket reject of every high-coverage track."""
    recorded = json.loads((STAGE_D / "sam_click.json").read_text())
    track = TrackResult(
        times=np.array(recorded["times_s"]),
        xs=np.array(recorded["xs_px"]),
        ys=np.array(recorded["ys_px"]),
        fps=30.0,
        frames_total=recorded["frames_total"],
        frames_tracked=recorded["frames_tracked"],
        width_px=720,
        height_px=1280,
    )
    result = assess_track_identity(track, picture_band=BAND)
    assert not result.passed
    assert not result.checks["motion"].passed
    assert not result.checks["temporal"].passed
    assert "frozen for 25.0 s" in result.checks["temporal"].detail
    assert result.checks["spatial"].passed
    assert not result.checks["size"].checked  # no areas recorded


@pytest.mark.skipif(
    not (STAGE_D / "performer.json").is_file(),
    reason="Stage D evidence files are not on this machine",
)
def test_stage_d_performer_fails_identity():
    """All 59 "present" performer frames fail identity: 5 are
    whole-frame masks (scenery) and 54 are one frozen strip
    (the metre rule, held 8.8 s). None of them is the tutor."""
    recorded = json.loads((STAGE_D / "performer.json").read_text())
    result = assess_performer_identity(recorded["serialised"])
    assert not result.passed
    assert "0 of 59" in result.reason
    assert "whole frame" in result.reason
    assert "frozen for 8.8 s" in result.reason
    assert not result.checks["whole_frame"].passed
    assert not result.checks["frozen"].passed


@pytest.mark.skipif(
    not (STAGE_D / "sam_keyframe10.json").is_file(),
    reason="Stage D keyframed SAM run is not on this machine",
)
def test_stage_d_keyframed_sam_track_still_fails_identity():
    """Keyframing must not launder the verdict: the keyframed
    track (default cadence, 8.3 min for the clip against the
    39.3-minute per-frame baseline) still reports 100%
    coverage -- and still FAILS identity on motion and
    temporal, exactly like the per-frame track. The speed fix
    changes the cost, never the verdict."""
    recorded = json.loads((STAGE_D / "sam_keyframe10.json").read_text())
    assert recorded["coverage"] == pytest.approx(1.0)
    # Wave 2's fresh re-run overwrote this fixture (was 8.3 min /
    # Wave 1): 420/420, 42 SAM calls, 9.1 min -- the pin follows
    # the fixture on disk, the verdict assertions below are the
    # test.
    assert recorded["timing"]["total_min"] == pytest.approx(9.1, abs=0.5)
    track = TrackResult(
        times=np.array(recorded["times_s"]),
        xs=np.array(recorded["xs_px"]),
        ys=np.array(recorded["ys_px"]),
        fps=30.0,
        frames_total=recorded["frames_total"],
        frames_tracked=recorded["frames_tracked"],
        width_px=720,
        height_px=1280,
        areas_px=np.array(recorded["areas_px"]),
    )
    result = assess_track_identity(track, picture_band=BAND)
    assert not result.passed
    assert not result.checks["motion"].passed
    assert not result.checks["temporal"].passed


@pytest.mark.skipif(
    not CLIP.is_file(),
    reason="Stage D clip is not on this machine",
)
def test_stage_d_picture_band_detected():
    """The letterboxed picture band is found from the frames
    themselves: within a few rows of the 388-843 Stage D
    measured by inspection."""
    band = detect_picture_band(CLIP)
    assert band is not None
    assert abs(band[0] - 388) <= 5
    assert abs(band[1] - 843) <= 5


# ------------------------------------------- live colour re-run


def _stage_d_prompt(name: str) -> ColourPrompt:
    recorded = json.loads((STAGE_D / f"{name}.json").read_text())
    prompt = recorded["prompt"]
    return ColourPrompt(
        name=prompt["name"],
        bgr_low=tuple(prompt["bgr_low"]),
        bgr_high=tuple(prompt["bgr_high"]),
        min_pixels=int(prompt["min_pixels"]),
    )


@pytest.mark.skipif(
    not CLIP.is_file() or not (STAGE_D / "colour_hooke_red.json").is_file(),
    reason="Stage D clip or evidence files are not on this machine",
)
@pytest.mark.parametrize(
    "name,recorded_coverage",
    [("colour_hooke_red", 0.993), ("colour_load_grey", 0.929)],
)
def test_stage_d_colour_tracks_fail_identity_live(
    name, recorded_coverage
):
    """The app's own colour tracker, re-run on the Stage D clip
    with the exact prompts Stage D used, must reproduce the
    recorded coverage -- and the resulting track must now FAIL
    identity (motion + spatial), so the import can no longer
    present it as a high-coverage success."""
    track = track_object(CLIP, _stage_d_prompt(name), stride=5)
    assert track.measured_coverage == pytest.approx(
        recorded_coverage, abs=0.01
    )
    band = detect_picture_band(CLIP)
    assert band is not None
    result = assess_track_identity(track, picture_band=band)
    assert not result.passed
    assert not result.checks["motion"].passed
    assert not result.checks["spatial"].passed
