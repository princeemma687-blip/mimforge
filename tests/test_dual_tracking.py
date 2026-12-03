"""Dual tracking (Prince's order, 2026-12-03): TWO distinct tracks
from one video -- the performer (the human demonstrator) and the
action (the manipulated object) -- stored distinctly, each with
its own coverage and its own spans partitioning its examined
frames.

The synthetic case builds a clip with two differently-moving
figures whose ground truth is known exactly: a tall "performer"
rectangle walking slowly along the bottom, and a small "object"
disc crossing the top. Both tracks must be recovered distinctly.
The SAM performer route is exercised with a fake segmenter at the
documented seam; the proving test at the end runs the REAL model
on the REAL classroom clip and is skipped unless the clip and
verified weights are on this machine.
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from mimforge.perception import (
    ColourPrompt,
    assemble_performer_track,
    serialise_performer_track,
    track_dual,
    track_performer_colour,
)
from mimforge.sam_tracker import weights_present

ASSETS = Path.home() / "workspace" / "mimforge-assets"
HARD_CLIP = ASSETS / "commons_pendelgesetz_swing_trim.mp4"

W, H, FPS = 320, 240, 10
BG = (24, 20, 16)
PERFORMER_BGR = (200, 60, 30)  # blue, in BGR
OBJECT_BGR = (60, 190, 215)  # yellow, in BGR

PERFORMER_PROMPT = ColourPrompt(
    name="performer-blue",
    bgr_low=(160, 30, 0),
    bgr_high=(255, 110, 90),
    min_pixels=200,
)
OBJECT_PROMPT = ColourPrompt(
    name="object-yellow",
    bgr_low=(30, 150, 170),
    bgr_high=(110, 230, 255),
    min_pixels=50,
)


def _performer_cx(i, n):
    """Ground truth: the performer walks slowly right, 100 -> 150 px."""
    return 100.0 + 50.0 * (i / max(1, n - 1))


def _object_pos(i, n):
    """Ground truth: the object crosses the top, fast, on a wave."""
    cx = 40.0 + 240.0 * (i / max(1, n - 1))
    cy = 55.0 + 20.0 * np.sin(2 * np.pi * i / 12.0)
    return cx, cy


def _draw_scene(frame, i, n, performer=True):
    if performer:
        cx = _performer_cx(i, n)
        cv2.rectangle(
            frame,
            (int(cx) - 18, H - 120),
            (int(cx) + 18, H),
            PERFORMER_BGR,
            -1,
        )
    cx, cy = _object_pos(i, n)
    cv2.circle(frame, (int(cx), int(cy)), 12, OBJECT_BGR, -1)


def _write_clip(path, n, draw):
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H)
    )
    assert writer.isOpened()
    for i in range(n):
        frame = np.full((H, W, 3), BG, np.uint8)
        draw(frame, i, n)
        writer.write(frame)
    writer.release()
    return path


def _assert_performer_partition(track, stride=1):
    """The performer spans partition the examined frames exactly:
    every examined frame belongs to exactly one span, spans are
    contiguous and in order (the next span starts one stride after
    the previous span's last examined frame)."""
    examined = [f.i for f in track.frames]
    for idx in examined:
        containing = [s for s in track.spans if s.start_i <= idx <= s.end_i]
        assert len(containing) == 1, (
            f"examined frame {idx} is in {len(containing)} spans"
        )
    assert track.spans[0].start_i == examined[0]
    for a, b in zip(track.spans, track.spans[1:]):
        assert b.start_i == a.end_i + stride
    assert track.spans[-1].end_i == examined[-1]
    if stride == 1:
        total = sum(s.end_i - s.start_i + 1 for s in track.spans)
        assert total == track.frames_total
    for span in track.spans:
        assert span.status in ("tracked", "bridged", "failed")
        if span.status == "failed":
            assert span.reason  # failed spans always say why


def test_dual_track_recovers_both_figures_distinctly(tmp_path):
    n = 60
    clip = _write_clip(
        tmp_path / "dual.mp4", n, lambda f, i, t: _draw_scene(f, i, t)
    )
    dual = track_dual(
        clip,
        action_prompt=OBJECT_PROMPT,
        performer_colour_prompt=PERFORMER_PROMPT,
    )
    # The ACTION track: the existing object track, unchanged.
    assert dual.action.coverage >= 0.95
    assert dual.action.measured_coverage >= 0.95
    # The PERFORMER track: its own coverage, computed separately.
    performer = dual.performer
    assert performer.source == "colour"
    assert performer.coverage >= 0.95
    _assert_performer_partition(performer)
    # Both tracks follow their OWN figure: the performer's
    # centroid walks the bottom slowly; the action track crosses
    # the top. Their mean positions are far apart -- distinct
    # tracks, not two copies of one.
    perf_frames = [f for f in performer.frames if f.present]
    assert perf_frames, "the performer was never found"
    for f in perf_frames:
        assert f.cy > 0.6  # the bottom half: the performer
        assert f.h > 0.4  # tall
        gx = _performer_cx(f.i, n) / W
        assert abs(f.cx - gx) < 0.03, (
            f"frame {f.i}: performer cx {f.cx:.3f}, truth {gx:.3f}"
        )
    action_cy = float(np.mean(dual.action.ys)) / H
    perf_cy = float(np.mean([f.cy for f in perf_frames]))
    assert abs(action_cy - perf_cy) > 0.3
    # Facing: the performer walks right, so late frames face +1.
    assert perf_frames[-1].facing == 1
    # The record fragment stores the two tracks distinctly, under
    # their own keys, with SEPARATE coverages.
    record = dual.to_record()
    json.dumps(record)
    assert set(record) == {"track", "performer_track"}
    assert record["track"]["coverage"] == pytest.approx(dual.action.coverage)
    assert record["performer_track"]["coverage"] == pytest.approx(
        performer.coverage
    )


def test_performer_serialised_shape_is_exact(tmp_path):
    """The serialised performer shape is a contract (another
    workstream consumes it): exact keys, exact span keys, facing
    in {-1, 0, +1}, normalised positions."""
    n = 30
    clip = _write_clip(
        tmp_path / "shape.mp4", n, lambda f, i, t: _draw_scene(f, i, t)
    )
    track = track_performer_colour(clip, PERFORMER_PROMPT)
    record = serialise_performer_track(track)
    json.dumps(record)
    assert set(record) == {"source", "fps", "frames", "coverage", "spans"}
    assert record["source"] == "colour"
    assert record["fps"] == pytest.approx(FPS)
    assert 0.0 <= record["coverage"] <= 1.0
    for frame in record["frames"]:
        assert set(frame) == {
            "i", "t", "present", "cx", "cy", "w", "h", "facing",
        }
        assert isinstance(frame["i"], int)
        assert isinstance(frame["present"], bool)
        assert frame["facing"] in (-1, 0, 1)
        if frame["present"]:
            assert 0.0 <= frame["cx"] <= 1.0
            assert 0.0 <= frame["cy"] <= 1.0
            assert 0.0 < frame["w"] <= 1.0
            assert 0.0 < frame["h"] <= 1.0
    for span in record["spans"]:
        assert set(span) == {"start_i", "end_i", "status", "reason"}
        assert span["status"] in ("tracked", "bridged", "failed")


def test_per_track_span_partition_invariant():
    """The assembly invariant, directly: measured + a brief loss
    (bridged) + a long loss (failed) partition every examined
    frame, per track, with no invented positions in failed spans."""
    fps = 10.0
    measured = {
        i: (i / fps, 0.30 + 0.002 * i, 0.70, 0.12, 0.50)
        for i in list(range(0, 20)) + list(range(23, 30)) + list(range(50, 60))
    }
    examined = list(range(60))
    track = assemble_performer_track(
        measured, examined, fps, source="sam", max_bridge_frames=5
    )
    _assert_performer_partition(track)
    statuses = [s.status for s in track.spans]
    assert "bridged" in statuses  # frames 20-22: a 3-frame loss
    assert "failed" in statuses  # frames 30-49: a 20-frame loss
    by_index = {f.i: f for f in track.frames}
    assert by_index[21].present and by_index[21].bridged
    assert not by_index[40].present
    assert by_index[40].cx == 0.0  # nothing invented across the loss
    # Coverage counts measured + bridged only: 37 measured +
    # 3 bridged = 40 of 60 frames.
    assert track.coverage == pytest.approx(40 / 60)
    assert track.measured_coverage == pytest.approx(37 / 60)


def test_performer_leaving_the_frame_is_a_failed_span(tmp_path):
    """The performer walks out halfway and never returns: the tail
    is a failed span with a plain reason, coverage is this track's
    own (about half), and no positions are invented."""
    n = 60

    def draw(frame, i, total):
        _draw_scene(frame, i, total, performer=(i < 25))

    clip = _write_clip(tmp_path / "leaves.mp4", n, draw)
    track = track_performer_colour(clip, PERFORMER_PROMPT)
    _assert_performer_partition(track)
    failed = [s for s in track.spans if s.status == "failed"]
    assert failed, "the performer's exit must be a failed span"
    assert failed[-1].end_i == n - 1
    assert "left the frame" in failed[-1].reason
    assert 0.3 < track.coverage < 0.6
    assert all(not f.present for f in track.frames[30:])


# --------------------------------------------------------- SAM route


class _FakePerformerSegmenter:
    """Stands in for SAM at the performer seam: the tall rectangle
    is found wherever the current frame's rectangle is. Frames are
    counted through the segment calls, in call order."""

    def __init__(self, n):
        self.n = n
        # The tracking loop makes exactly one segment call per
        # examined frame (probes while acquiring, points while
        # following), so the call count IS the frame index.
        self.frame = 0

    def _mask_for(self, index):
        mask = np.zeros((H, W), dtype=np.uint8)
        cx = _performer_cx(index, self.n)
        mask[H - 120:H, int(cx) - 18:int(cx) + 18] = 1
        return mask

    def segment_probes(self, frame, probes):
        # Acquisition: a probe inside this frame's rectangle
        # segments it; the column probes name it too when any of
        # their points lands inside.
        rect = self._mask_for(min(self.frame, self.n - 1))
        self.frame += 1
        masks = []
        for points in probes:
            hit = any(
                0 <= int(round(py)) < H and 0 <= int(round(px)) < W
                and rect[int(round(py)), int(round(px))]
                for px, py in points
            )
            masks.append(rect.copy() if hit else np.zeros_like(rect))
        return masks

    def segment_points(self, frame, points):
        mask = self._mask_for(min(self.frame, self.n - 1))
        self.frame += 1
        return mask

    def segment(self, frame, point_xy):
        return self.segment_points(frame, [point_xy])


def test_sam_performer_route_with_fake_segmenter(tmp_path):
    n = 30
    clip = _write_clip(
        tmp_path / "sam.mp4", n, lambda f, i, t: _draw_scene(f, i, t)
    )
    from mimforge.sam_tracker import track_performer

    track = track_performer(clip, segmenter=_FakePerformerSegmenter(n))
    assert track.source == "sam"
    _assert_performer_partition(track)
    assert track.coverage >= 0.9
    present = [f for f in track.frames if f.present]
    for f in present:
        gx = _performer_cx(f.i, n) / W
        assert abs(f.cx - gx) < 0.04
        assert f.h > 0.4


# ---------------------------------------------------------------- proof


@pytest.mark.slow
@pytest.mark.skipif(
    not HARD_CLIP.is_file() or not weights_present(),
    reason="the hard clip or the verified SAM weights are not on "
    "this machine",
)
def test_sam_performer_on_the_real_clip():
    """The real model on the real classroom clip: the teacher is
    the separable standing figure on the right of the frame. The
    performer track must find him in most examined frames, on the
    right side, tall -- with its own spans partitioning them."""
    from mimforge.sam_tracker import track_performer

    track = track_performer(HARD_CLIP, stride=5)
    _assert_performer_partition(track, stride=5)
    assert track.coverage >= 0.5, (
        f"performer coverage {track.coverage:.2f} on the real clip"
    )
    present = [f for f in track.frames if f.present]
    assert present
    mean_cx = float(np.mean([f.cx for f in present]))
    assert mean_cx > 0.55, f"performer mean cx {mean_cx:.2f}: not the teacher"
    assert float(np.mean([f.h for f in present])) > 0.4
