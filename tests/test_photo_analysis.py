"""Photo import analysis (Prince's order, 2026-12-03).

Unit tests drive the analysis with a fake segmenter at the
SamSegmenter seam (a rect-mask oracle), so the probe / dedup /
record logic is proven without the 130 MB model. The proving test
at the end runs the REAL model on a REAL still from the assets
folder and is skipped unless the still and verified weights are
on this machine.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from mimforge.photo_analysis import (
    PHOTO_SUMMARY,
    PhotoError,
    analyse_photo,
    photo_scaffold,
)
from mimforge.sam_tracker import weights_present

ASSETS = Path.home() / "workspace" / "mimforge-assets"

W, H = 200, 160
# Two "things" in the fake photo: a centred apparatus rect and an
# off-centre rect at the left.
CENTRE_RECT = (80, 60, 130, 110)  # x0, y0, x1, y1 (exclusive)
LEFT_RECT = (10, 20, 60, 130)


def _rect_mask(rect):
    mask = np.zeros((H, W), dtype=np.uint8)
    x0, y0, x1, y1 = rect
    mask[y0:y1, x0:x1] = 1
    return mask


class _RectSegmenter:
    """Stands in for SAM: a probe point inside a rect segments
    that rect; a probe elsewhere segments nothing."""

    def segment_probes(self, frame, probes):
        masks = []
        for points in probes:
            px, py = points[0]
            mask = np.zeros(frame.shape[:2], dtype=np.uint8)
            for rect in (CENTRE_RECT, LEFT_RECT):
                x0, y0, x1, y1 = rect
                if x0 <= px < x1 and y0 <= py < y1:
                    mask = _rect_mask(rect)
                    break
            masks.append(mask)
        return masks

    def segment(self, frame, point_xy):
        return self.segment_probes(frame, [[point_xy]])[0]


def _photo():
    return np.full((H, W, 3), 40, dtype=np.uint8)


def test_photo_regions_primary_and_honest_record():
    analysis = analyse_photo(_photo(), segmenter=_RectSegmenter())
    record = analysis.to_dict()
    json.dumps(record)  # the whole record must be JSON-safe
    # Honesty is in the data, not just the wording.
    assert record["kind"] == "photo"
    assert record["motion"] is None
    assert record["summary"] == PHOTO_SUMMARY
    assert "position only, no movement" in record["summary"]
    # Both rects were located, duplicates from overlapping probes
    # merged: exactly two regions.
    assert len(analysis.regions) == 2
    for region in analysis.regions:
        x0, y0, x1, y1 = region.bbox_px
        assert 0 <= x0 < x1 <= W and 0 <= y0 < y1 <= H
        assert 0.0 < region.area_fraction <= 0.92
        assert 0.0 <= region.confidence <= 1.0
        cx, cy = region.centroid
        assert x0 / W <= cx <= x1 / W and y0 / H <= cy <= y1 / H
    # The primary is the CENTRE probe's region (the subject of a
    # demonstration photo is usually near the middle).
    assert analysis.primary is not None
    assert analysis.primary.bbox_px == CENTRE_RECT


def test_photo_track_record_is_one_frame():
    analysis = analyse_photo(_photo(), segmenter=_RectSegmenter())
    track = analysis.track_record()
    assert track["source"] == "sam"
    assert track["fps"] == 0.0  # a still has no frame rate
    assert track["coverage"] == 1.0
    assert len(track["frames"]) == 1
    frame = track["frames"][0]
    assert frame["i"] == 0 and frame["t"] == 0.0
    assert frame["present"] is True
    assert frame["cx"] == pytest.approx(105 / W, abs=0.01)
    assert frame["cy"] == pytest.approx(85 / H, abs=0.01)
    assert frame["w"] == pytest.approx(50 / W)
    assert frame["h"] == pytest.approx(50 / H)
    assert frame["facing"] == 0
    assert track["spans"] == [
        {"start_i": 0, "end_i": 0, "status": "tracked", "reason": ""}
    ]


def test_photo_with_nothing_found_is_a_failed_frame():
    class _Blank:
        def segment_probes(self, frame, probes):
            return [np.zeros(frame.shape[:2], dtype=np.uint8) for _ in probes]

        def segment(self, frame, point_xy):
            return np.zeros(frame.shape[:2], dtype=np.uint8)

    analysis = analyse_photo(_photo(), segmenter=_Blank())
    assert analysis.regions == []
    assert analysis.primary is None
    track = analysis.track_record()
    assert track["coverage"] == 0.0
    assert track["frames"][0]["present"] is False
    assert track["spans"][0]["status"] == "failed"
    assert track["spans"][0]["reason"]  # a plain reason, not silence


def test_photo_scaffold_matches_build_draft_shape():
    from mimforge.templates import load_template

    template = load_template("pendulum")
    analysis = analyse_photo(_photo(), segmenter=_RectSegmenter())
    scaffold = photo_scaffold(analysis, template=template)
    # Same top-level shape build_draft produces...
    for key in (
        "template_id", "practical_title", "steps",
        "transcript_engine", "unassigned_segments", "warnings",
    ):
        assert key in scaffold
    assert scaffold["steps"], "the template's steps are the scaffold"
    for step in scaffold["steps"]:
        assert step["source_spans"] == []  # a photo times nothing
        assert step["confidence"] == 0.0
    # ...degraded honestly: the photo warning is present.
    joined = " ".join(scaffold["warnings"])
    assert "one photo" in joined and "no movement" in joined
    assert scaffold["motion"] is None
    # And without a template the shape still holds, with no steps.
    bare = photo_scaffold(analysis)
    assert bare["steps"] == []
    assert "one photo" in " ".join(bare["warnings"])


def test_photo_missing_file_is_plain(tmp_path):
    with pytest.raises(PhotoError):
        analyse_photo(tmp_path / "no-such-photo.png",
                      segmenter=_RectSegmenter())


# ---------------------------------------------------------------- proof


@pytest.mark.slow
@pytest.mark.skipif(
    not (ASSETS / "crop_first.png").is_file() or not weights_present(),
    reason="the real still or the verified SAM weights are not on "
    "this machine",
)
def test_photo_analysis_on_a_real_still():
    """The real model on a real still (a crop of the proving
    clip's first frame: the swinging mass, its string, and the
    box it swings over). At least one region must be located with
    a sane box and area, and the record must stay honest: one
    frame, no motion."""
    analysis = analyse_photo(ASSETS / "crop_first.png")
    assert analysis.regions, "no region was located in the real still"
    assert analysis.primary is not None
    x0, y0, x1, y1 = analysis.primary.bbox_px
    assert 0 <= x0 < x1 <= analysis.width
    assert 0 <= y0 < y1 <= analysis.height
    assert 0.002 <= analysis.primary.area_fraction <= 0.92
    track = analysis.track_record()
    assert len(track["frames"]) == 1
    assert track["frames"][0]["present"] is True
    record = analysis.to_dict()
    assert record["kind"] == "photo" and record["motion"] is None
