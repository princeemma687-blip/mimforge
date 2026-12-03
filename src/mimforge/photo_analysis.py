"""Photo import analysis (Prince's order, 2026-12-03).

Until now only video import existed. A teacher may also have ONE
still photograph of a demonstration -- the apparatus set up, the
performer in place. This module analyses that one image with the
same bundled SAM 2.1 weights the click tracker uses (the session
machinery is :class:`mimforge.sam_tracker.SamSegmenter`, reused --
no ONNX plumbing is duplicated here).

Honesty contract, stated in the data and in every user-facing
string this module produces: a photo gives ONE FRAME. The result
says where things ARE in that frame -- it says nothing about
movement, order, or timing. ``kind`` is ``"photo"`` and
``motion`` is None, and the plain-words summary is "from one
photo — position only, no movement".

What one call returns (see :class:`PhotoAnalysis`):

- ``regions``: the located regions -- each with a bounding box
  (pixels and normalised), a mask area fraction, a centroid, and
  a confidence. Confidence here is a SOLIDITY estimate (how
  completely the mask fills its own bounding box, 0..1): the
  segmenter does not expose a calibrated probability, so none is
  invented.
- ``track``: a one-frame "track-like" record in the performer
  track's shape (one frame, present, centroid/extent) for the
  primary region, so later import code can treat a photo's
  subject the way it treats one frame of a video track -- with
  ``fps`` 0.0 and a single frame making the stillness explicit.
- ``scaffold``: a draft scaffold in the exact shape
  ``structuring.build_draft`` produces (an AuthoringDraft dict),
  degraded honestly to one frame: with a template, its steps are
  present but carry no source spans and zero confidence, and the
  warnings say the draft rests on the photo alone.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import numpy as np

from .perception import EngineUnavailable
from .sam_tracker import SamSegmenter, mask_geometry

__all__ = [
    "PHOTO_SUMMARY",
    "PhotoAnalysis",
    "PhotoError",
    "PhotoRegion",
    "analyse_photo",
    "photo_scaffold",
]

#: The one honest sentence about what a photo can say. Used in the
#: result's summary and in the scaffold's warnings.
PHOTO_SUMMARY = "From one photo — position only, no movement."

#: Probe prompts, normalised (x, y): the centre first (the subject
#: of a demonstration photo is usually near the middle), then a
#: 3x3 grid so an off-centre subject or apparatus is still found.
PROBE_POINTS: tuple[tuple[float, float], ...] = (
    (0.5, 0.5),
    (0.25, 0.25),
    (0.5, 0.25),
    (0.75, 0.25),
    (0.25, 0.5),
    (0.75, 0.5),
    (0.25, 0.75),
    (0.5, 0.75),
    (0.75, 0.75),
)

_MIN_REGION_AREA = 0.002  # fraction of the frame: below is a speck
_MAX_REGION_AREA = 0.92  # above is the whole scene, not a region
_DEDUP_IOU = 0.85  # masks overlapping more than this are one region


class PhotoError(Exception):
    """A photo could not be read or analysed, in plain words."""


@dataclass
class PhotoRegion:
    """One located region in the photo."""

    bbox_px: tuple[int, int, int, int]  # x0, y0, x1, y1 (exclusive)
    bbox: tuple[float, float, float, float]  # normalised 0..1
    centroid: tuple[float, float]  # normalised (cx, cy)
    extent: tuple[float, float]  # normalised (w, h)
    area_fraction: float
    confidence: float  # solidity estimate, NOT a model probability
    prompt: tuple[float, float]  # the normalised probe that found it

    def to_dict(self) -> dict[str, Any]:
        return {
            "bbox_px": [int(v) for v in self.bbox_px],
            "bbox": [round(float(v), 4) for v in self.bbox],
            "centroid": [round(float(v), 4) for v in self.centroid],
            "extent": [round(float(v), 4) for v in self.extent],
            "area_fraction": round(float(self.area_fraction), 4),
            "confidence": round(float(self.confidence), 3),
            "prompt": [float(self.prompt[0]), float(self.prompt[1])],
        }


@dataclass
class PhotoAnalysis:
    """The structured result of analysing one still image."""

    width: int
    height: int
    regions: list[PhotoRegion] = field(default_factory=list)
    primary: Optional[PhotoRegion] = None
    kind: str = "photo"
    motion: None = None  # a photo has no motion -- always None
    summary: str = PHOTO_SUMMARY
    source: str = "sam"

    # ------------------------------------------------------------ records

    def track_record(self) -> dict:
        """The one-frame track-like record for the primary region,
        in the performer track's serialised shape: a single frame
        (index 0, t 0.0), present when a region was located, with
        its centroid and extent. ``fps`` is 0.0 -- there is no
        frame rate in a still. With no region, the single frame is
        a failed span with a plain reason."""
        if self.primary is None:
            frame = {
                "i": 0, "t": 0.0, "present": False,
                "cx": 0.0, "cy": 0.0, "w": 0.0, "h": 0.0, "facing": 0,
            }
            spans = [{
                "start_i": 0, "end_i": 0, "status": "failed",
                "reason": (
                    "no subject or apparatus could be picked out "
                    "in this photo"
                ),
            }]
            coverage = 0.0
        else:
            cx, cy = self.primary.centroid
            w, h = self.primary.extent
            frame = {
                "i": 0, "t": 0.0, "present": True,
                "cx": round(float(cx), 4), "cy": round(float(cy), 4),
                "w": round(float(w), 4), "h": round(float(h), 4),
                "facing": 0,
            }
            spans = [{
                "start_i": 0, "end_i": 0, "status": "tracked",
                "reason": "",
            }]
            coverage = 1.0
        return {
            "source": self.source,
            "fps": 0.0,
            "frames": [frame],
            "coverage": coverage,
            "spans": spans,
        }

    def to_dict(self, template=None) -> dict[str, Any]:
        """JSON-safe record: the photo facts, the located regions,
        the one-frame track record, and the draft scaffold."""
        return {
            "kind": self.kind,
            "motion": self.motion,
            "summary": self.summary,
            "source": self.source,
            "width": int(self.width),
            "height": int(self.height),
            "regions": [r.to_dict() for r in self.regions],
            "primary_region": (
                self.primary.to_dict() if self.primary is not None else None
            ),
            "track": self.track_record(),
            "scaffold": photo_scaffold(self, template=template),
        }


def photo_scaffold(
    analysis: "PhotoAnalysis", template=None
) -> dict[str, Any]:
    """A draft scaffold in the shape ``structuring.build_draft``
    produces (an AuthoringDraft dict), degraded honestly to one
    frame. With a template, the steps come from ``build_draft``
    itself run on an empty transcript -- so the shape is identical
    by construction -- and the photo warning is added: no step can
    be timed, ordered, or evidenced by a still image. Without a
    template, the scaffold is the same shape with no steps."""
    warning = (
        "This draft was built from one photo — position only, no "
        "movement: no step can be timed or ordered from a still "
        "image, so every step rests on the teacher's own words."
    )
    if template is not None:
        from .narration import Transcript
        from .structuring import build_draft

        draft = build_draft(template, Transcript(engine="photo"))
        data = draft.to_dict()
        data["warnings"] = list(data.get("warnings", [])) + [warning]
        data["source_kind"] = "photo"
        data["motion"] = None
        return data
    return {
        "template_id": "",
        "practical_title": "",
        "steps": [],
        "transcript_engine": "photo",
        "unassigned_segments": [],
        "warnings": [warning],
        "source_kind": "photo",
        "motion": None,
    }


def _mask_iou(a: np.ndarray, b: np.ndarray) -> float:
    union = int(np.count_nonzero(a | b))
    if union == 0:
        return 0.0
    return int(np.count_nonzero(a & b)) / union


def _load_image(source) -> np.ndarray:
    try:
        import cv2
    except ImportError as exc:  # pragma: no cover - environment guard
        raise EngineUnavailable(
            "OpenCV (opencv-python-headless) is required for photo import"
        ) from exc
    if isinstance(source, np.ndarray):
        if source.ndim != 3 or source.shape[2] != 3:
            raise PhotoError("That image could not be read as a photo.")
        return source
    path = Path(source)
    if not path.is_file():
        raise PhotoError(f"photo file not found: {path}")
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise PhotoError("That file is not a readable photo.")
    return image


def analyse_photo(
    source,
    segmenter: SamSegmenter | None = None,
    template=None,
) -> PhotoAnalysis:
    """Analyse ONE still image: locate the subject / apparatus.

    ``source`` is an image path or a BGR array. The image is
    encoded once and probed at the centre plus a 3x3 grid
    (:data:`PROBE_POINTS`); duplicate masks (IoU above 0.85) are
    merged. The PRIMARY region is the centre probe's region when
    it found one -- the subject of a demonstration photo is
    usually near the middle -- otherwise the largest region.

    The result is honest about what a photo is: ``kind="photo"``,
    ``motion=None`` -- position only, no movement.
    """
    image = _load_image(source)
    height, width = image.shape[:2]
    worker = segmenter or SamSegmenter()
    probes = [
        [(fx * width, fy * height)] for fx, fy in PROBE_POINTS
    ]
    segment_probes = getattr(worker, "segment_probes", None)
    try:
        if segment_probes is not None:
            masks = list(segment_probes(image, probes))
        else:
            masks = [worker.segment(image, pts[0]) for pts in probes]
    except Exception as exc:
        from .sam_tracker import SamError

        if isinstance(exc, SamError):
            raise
        raise PhotoError(
            "The photo could not be analysed on this computer."
        ) from exc

    regions: list[PhotoRegion] = []
    kept_masks: list[np.ndarray] = []
    centre_region: PhotoRegion | None = None
    for probe_xy, mask in zip(PROBE_POINTS, masks):
        if mask is None:
            continue
        geometry = mask_geometry(mask)
        if geometry is None:
            continue
        area = geometry["area_fraction"]
        if not (_MIN_REGION_AREA <= area <= _MAX_REGION_AREA):
            continue
        if any(_mask_iou(mask, kept) > _DEDUP_IOU for kept in kept_masks):
            continue
        bbox_area = geometry["w"] * geometry["h"]
        fill = area / bbox_area if bbox_area > 0 else 0.0
        region = PhotoRegion(
            bbox_px=(
                int(round(geometry["x0"] * width)),
                int(round(geometry["y0"] * height)),
                int(round(geometry["x1"] * width)),
                int(round(geometry["y1"] * height)),
            ),
            bbox=(
                geometry["x0"], geometry["y0"],
                geometry["x1"], geometry["y1"],
            ),
            centroid=(geometry["cx"], geometry["cy"]),
            extent=(geometry["w"], geometry["h"]),
            area_fraction=area,
            confidence=float(min(1.0, max(0.0, fill))),
            prompt=(float(probe_xy[0]), float(probe_xy[1])),
        )
        regions.append(region)
        kept_masks.append(mask)
        if probe_xy == PROBE_POINTS[0]:
            centre_region = region
    # Largest first in the record; the primary is the centre
    # region when there is one, else the largest.
    regions.sort(key=lambda r: r.area_fraction, reverse=True)
    primary = centre_region or (regions[0] if regions else None)
    return PhotoAnalysis(
        width=int(width),
        height=int(height),
        regions=regions,
        primary=primary,
    )
