"""Ingest + generic object tracking (plan Phase 2.1).

Everything here is practical-agnostic: a video is probed with ffprobe,
frames are read, and a caller-supplied colour prompt tracks one object
through the clip. The result is a timed 2-D track plus a coverage report
-- the product never assumes what the tracked object is, what it is
made of, or what the motion means. Meaning is attached later, by the
template that owns the practical.

The tracker (improved 2026-11-26, Prince's order) follows the object
by CONTINUITY, not by whole-frame colour mass: candidate blobs are
scored against a constant-velocity prediction, the colour window is
sampled from a patch on the object itself and adapts as the light
shifts, and a brief loss is BRIDGED by interpolation -- with every
bridged point marked as bridged in the data, never presented as
measured. A loss too long to bridge is a FAILED span in the coverage
report, with a plain reason. No part of a demonstration is ever
silently dropped: every examined frame is accounted for as tracked,
bridged, or failed.

Periodic-motion analysis (equilibrium crossings -> mean period) is also
generic: it works on any roughly sinusoidal 1-D track. The experiment
proof under ``experiments/`` reuses these exact functions.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

import numpy as np

from . import resources


class IngestError(Exception):
    """The video file could not be read or probed."""


class EngineUnavailable(Exception):
    """A required external tool (ffprobe / OpenCV) is missing."""


# ---------------------------------------------------------------- probe


@dataclass
class VideoInfo:
    path: str
    duration_s: float
    fps: float
    width: int
    height: int
    codec: str
    has_audio: bool
    frame_count: int


def probe_video(path: str | Path) -> VideoInfo:
    """Read container metadata with ffprobe (no decode)."""
    path = Path(path)
    if not path.is_file():
        raise IngestError(f"video file not found: {path}")
    resolved = resources.ffprobe_path()
    if resolved is None:
        raise EngineUnavailable("ffprobe not available (no bundled copy found)")
    ffprobe = str(resolved)
    try:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name,width,height,r_frame_rate,nb_frames",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        raise IngestError(f"ffprobe timed out on {path}") from None
    if proc.returncode != 0:
        raise IngestError(f"ffprobe failed on {path}: {proc.stderr.strip()}")
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        raise IngestError(
            f"ffprobe returned unreadable output for {path}"
        ) from None
    streams = data.get("streams", [])
    if not streams:
        raise IngestError(f"no video stream in {path}")
    stream = streams[0]
    try:
        num, den = str(stream.get("r_frame_rate", "30/1")).split("/")
        fps = float(num) / float(den) if float(den) else 30.0
    except (ValueError, ZeroDivisionError):
        fps = 30.0  # an odd rate string must not kill the ingest
    # Audio presence: a second probe is cheap and keeps the first call simple.
    try:
        audio = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a", "-show_entries",
             "stream=index", "-of", "csv=p=0", str(path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        has_audio = bool(audio.stdout.strip())
    except subprocess.TimeoutExpired:
        has_audio = False
    try:
        duration_s = float(data.get("format", {}).get("duration", 0.0))
    except (TypeError, ValueError):
        duration_s = 0.0
    try:
        frame_count = int(stream.get("nb_frames") or 0)
    except (TypeError, ValueError):
        frame_count = 0  # ffprobe reports "N/A" for some containers
    return VideoInfo(
        path=str(path),
        duration_s=duration_s,
        fps=fps,
        width=int(stream.get("width", 0)),
        height=int(stream.get("height", 0)),
        codec=str(stream.get("codec_name", "")),
        has_audio=has_audio,
        frame_count=frame_count,
    )


# ------------------------------------------------------------ frame read


def iter_frames(
    path: str | Path, stride: int = 1
) -> Iterator[tuple[int, float, np.ndarray]]:
    """Yield (frame_index, time_s, BGR frame) every ``stride`` frames."""
    try:
        import cv2
    except ImportError as exc:  # pragma: no cover - environment guard
        raise EngineUnavailable(
            "OpenCV (opencv-python-headless) is required for frame ingest"
        ) from exc
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise IngestError(f"could not open video {path}")
    fps = float(cap.get(cv2.CAP_PROP_FPS)) or 30.0
    stride = max(1, int(stride))
    index = 0
    try:
        while True:
            if index % stride == 0:
                # Examined frame: fully decode it.
                ok, frame = cap.read()
                if not ok:
                    break
                yield index, index / fps, frame
            else:
                # Skipped frame: grab() advances the capture
                # WITHOUT retrieving/decoding the pixels (the
                # baseline profile showed read() decoding every
                # frame was 35-39% of colour-track time, for
                # frames the tracker never looks at). Frame
                # indices and timestamps of the examined frames
                # are exactly those of the read()-only version.
                if not cap.grab():
                    break
            index += 1
    finally:
        cap.release()


# ------------------------------------------------------------ tracking


@dataclass(frozen=True)
class ColourPrompt:
    """A caller-supplied colour definition for one tracked object.

    BGR channel ranges, inclusive. The prompt is *data supplied by the
    teacher/template* -- the tracker itself knows nothing about what the
    colour belongs to.
    """

    name: str
    bgr_low: tuple[int, int, int]
    bgr_high: tuple[int, int, int]
    min_pixels: int = 20


def mask_for_prompt(frame: np.ndarray, prompt: ColourPrompt) -> np.ndarray:
    """Binary mask (uint8 0/1) of pixels inside the prompt's BGR ranges."""
    channels = [frame[:, :, c].astype(np.int16) for c in range(3)]
    mask = np.ones(frame.shape[:2], dtype=bool)
    for c in range(3):
        mask &= (channels[c] >= prompt.bgr_low[c]) & (
            channels[c] <= prompt.bgr_high[c]
        )
    return mask.astype(np.uint8)


@dataclass(frozen=True)
class TrackSpan:
    """One run of examined frames with a single tracking outcome.

    ``kind`` is ``"tracked"`` (the object was measured in these
    frames), ``"bridged"`` (positions were interpolated across a
    brief loss and are marked as such in the track), or ``"failed"``
    (the object could not be followed here; ``reason`` says why, in
    plain words). Spans partition the examined frames: every frame
    the tracker looked at belongs to exactly one span.
    """

    kind: str
    start_frame: int
    end_frame: int  # inclusive
    start_s: float
    end_s: float
    reason: str = ""


@dataclass
class TrackResult:
    """A timed 2-D track plus how completely it was observed."""

    times: np.ndarray  # seconds, one entry per returned point
    xs: np.ndarray  # centroid x in pixels
    ys: np.ndarray  # centroid y in pixels
    fps: float
    frames_total: int
    frames_tracked: int  # returned points (measured + bridged)
    gaps: list[tuple[int, int]] = field(default_factory=list)
    # Per-point flag parallel to times/xs/ys: True where the point was
    # interpolated across a brief loss instead of measured. None means
    # the producing tracker does not bridge (all points measured).
    bridged: np.ndarray | None = None
    spans: list[TrackSpan] = field(default_factory=list)
    # Frame size in pixels (0 = unknown -- tracks built by hand or
    # by older code). The identity assessment needs it for the
    # spatial check, so the producing trackers fill it in.
    width_px: int = 0
    height_px: int = 0
    # Mask/blob area in pixels, one entry per returned point,
    # parallel to times/xs/ys; None when the producing tracker
    # does not measure area. Bridged points carry the interpolated
    # area between the measurements either side. The identity
    # assessment uses the MEASURED areas (size plausibility and
    # area variance), never the bridged ones.
    areas_px: np.ndarray | None = None

    @property
    def coverage(self) -> float:
        """Fraction of the frames EXAMINED for which the track has a
        position (measured or bridged). With a stride above 1 the
        tracker examines every stride-th frame, so this is a sampled
        coverage -- brief losses between examined frames are not
        visible to it."""
        if self.frames_total == 0:
            return 0.0
        return self.frames_tracked / self.frames_total

    @property
    def frames_measured(self) -> int:
        """Points that were actually observed (not interpolated)."""
        if self.bridged is None:
            return self.frames_tracked
        return self.frames_tracked - int(np.count_nonzero(self.bridged))

    @property
    def measured_coverage(self) -> float:
        """Fraction of examined frames in which the object was truly
        measured -- the honest headline number (bridged frames do not
        count toward it)."""
        if self.frames_total == 0:
            return 0.0
        return self.frames_measured / self.frames_total


# ------------------------------------------- colour tracker (improved)
#
# Failure modes closed here (Prince, 2026-11-26): a hand crossing the
# object, a lighting shift mid-recording, fast motion with blur, and a
# same-colour distractor elsewhere in frame. The engine: connected
# components propose candidate blobs; a constant-velocity prediction
# chooses among them by continuity; the HSV colour window is seeded
# from the caller's prompt band, then sampled from a PATCH on the
# accepted object each frame and adapted gradually (with clamped
# drift, so it can follow the light but never wander onto another
# object); a component covering most of the frame is background, not
# an object -- a prompt that matches the wall must report "not
# found", never track the wall's centroid and call it success.

_BG_AREA_FRACTION = 0.40  # a blob bigger than this is the background
_BRIDGE_SECONDS = 1.5  # longest loss interpolated across, in seconds
_LOCK_SCORE = 3000.0  # chain score that locks acquisition immediately
_PATIENT_BUFFER = 120  # examined frames after which weaker evidence locks
_BAND_EMA = 0.12  # colour-offset learning rate per accepted frame
# Max per-channel learned offset from the (gain-scaled) seed band:
# the scene-gain scaling does the heavy lifting for lighting shifts,
# so the learned part only ever needs to correct a little -- and a
# tight clamp means it can never wander onto another object.
_BAND_DRIFT = 40.0

_MISS_TEXT = {
    "not_visible": (
        "the object could not be seen — it may have been hidden, "
        "out of frame, or too dark"
    ),
    "background": "only the background matched the object's colour here",
    "out_of_reach": "the object moved too far between frames to follow safely",
}


def _band_mask(
    frame: np.ndarray, low: np.ndarray, high: np.ndarray
) -> np.ndarray:
    """Binary mask (uint8 0/1) of pixels inside a BGR band.

    Implemented with ``cv2.inRange`` (the baseline profile showed
    the previous per-channel float copies cost ~15% of tracker
    time plus ~11-15% in ``astype``). Equivalence: frame channels
    are uint8 integers, so ``low[c] <= v <= high[c]`` for integer
    ``v`` is exactly ``ceil(low[c]) <= v <= floor(high[c])`` --
    the integer bounds inRange is fed here. Bounds outside
    0..255 clamp the same way the float comparisons do (a low
    below 0 admits 0; a high above 255 admits 255; an empty
    interval admits nothing).
    """
    import cv2

    low_f = np.asarray(low, dtype=np.float64).reshape(-1)[:3]
    high_f = np.asarray(high, dtype=np.float64).reshape(-1)[:3]
    low_i = np.ceil(low_f)
    high_i = np.floor(high_f)
    if np.any(low_i > high_i) or np.any(high_i < 0) or np.any(low_i > 255):
        return np.zeros(frame.shape[:2], dtype=np.uint8)
    lower = np.clip(low_i, 0, 255).astype(np.uint8)
    upper = np.clip(high_i, 0, 255).astype(np.uint8)
    return (cv2.inRange(frame, lower, upper) // 255).astype(np.uint8)


def _blob_candidates(
    cv2, mask: np.ndarray, min_pixels: int, frame_area: int
) -> tuple[list[tuple[float, float, float]], bool]:
    """Connected components of the mask as (cx, cy, area) candidates.

    Components smaller than ``min_pixels`` are noise; a component
    covering more than ``_BG_AREA_FRACTION`` of the frame is the
    background (returned separately as a flag so the caller can say
    so), never an object candidate.
    """
    _n, _labels, stats, centroids = cv2.connectedComponentsWithStats(
        mask, connectivity=8
    )
    out: list[tuple[float, float, float]] = []
    background_only = False
    for i in range(1, stats.shape[0]):
        area = float(stats[i, cv2.CC_STAT_AREA])
        if area < min_pixels:
            continue
        if frame_area and area > _BG_AREA_FRACTION * frame_area:
            background_only = True
            continue
        out.append(
            (float(centroids[i][0]), float(centroids[i][1]), area)
        )
    return out, background_only


def _scene_gain(frame: np.ndarray, ref_median: np.ndarray) -> np.ndarray:
    """Per-channel gain of this frame's scene relative to the
    reference frame (median colour of a subsample -- the scene is
    mostly background in a demonstration, so the median tracks the
    illumination, not the object). A lighting shift scales every
    colour in the scene by roughly this gain; a stable scene gives
    ~1.0 whatever the object does."""
    sample = frame[::8, ::8].reshape(-1, 3).astype(np.float64)
    cur = np.median(sample, axis=0)
    gain = cur / np.maximum(ref_median, 1.0)
    return np.clip(gain, 0.4, 2.5)


def _update_band_offset(
    frame: np.ndarray,
    cx: float,
    cy: float,
    area: float,
    low: np.ndarray,
    high: np.ndarray,
    seed_centre: np.ndarray,
    gain: np.ndarray,
    offset: np.ndarray,
) -> None:
    """Learn a small correction to the gain-scaled seed band from
    the object's own colours, sampled from a patch on its CORE
    around the accepted centroid (never a single pixel; edge pixels
    are anti-aliased mixtures that would drag the band). The offset
    is clamped tight -- the gain scaling handles lighting, so this
    only corrects the difference between the prompt's nominal colour
    and this object's actual colour, and it cannot wander onto a
    different object."""
    radius = int(min(48, max(3, round(0.35 * np.sqrt(area / np.pi)))))
    y0, y1 = max(0, int(cy) - radius), min(frame.shape[0], int(cy) + radius + 1)
    x0, x1 = max(0, int(cx) - radius), min(frame.shape[1], int(cx) + radius + 1)
    patch = frame[y0:y1, x0:x1].reshape(-1, 3).astype(np.float64)
    if patch.shape[0] == 0:
        return
    in_band = np.ones(patch.shape[0], dtype=bool)
    for c in range(3):
        in_band &= (patch[:, c] >= low[c]) & (patch[:, c] <= high[c])
    inliers = patch[in_band]
    if inliers.shape[0] < 8:
        return
    target_offset = np.median(inliers, axis=0) - seed_centre * gain
    offset[:] = offset + _BAND_EMA * (target_offset - offset)
    offset[:] = np.clip(offset, -_BAND_DRIFT, _BAND_DRIFT)


def _best_moving_chain(
    cands_seq: list[list[tuple[float, float, float]]],
    min_pixels: int,
) -> tuple[dict[int, tuple[float, float, float]], float] | None:
    """Chain candidate blobs across the buffered opening frames and
    return the chain that behaves like a demonstrated object: present
    in most frames and actually MOVING. Static scenery of the right
    colour (a banner, a board) chains perfectly but never moves, so
    it can never win -- acquisition by motion, not by size.

    Returns ({buffer position: candidate}, score) or None.

    The evidence bar is deliberately strict, because three impostors
    are common in real footage: a huge scenery blob whose centroid
    jitters as the blob fragments and merges (tens of pixels of fake
    "motion" on a blob hundreds of pixels wide); a tiny fragment of
    the real object (a fingertip, a highlight) whose travel measured
    in its own radii looks enormous; and the object itself held
    still in a hand at the start. So a chain must have at least 8
    points, a median area at least 6x the prompt's noise floor (the
    demonstrated object is a substantial thing, not a speck), and
    travel at least ~1.2 of its own radii; it is scored by
    persistence x travel x root-area, which a real object wins by
    orders of magnitude. A held object simply locks a little later,
    once it moves."""
    all_chains: list[list[tuple[int, tuple[float, float, float]]]] = []
    active: list[tuple[list, tuple[float, float], int]] = []
    for fi, cands in enumerate(cands_seq):
        used: set[int] = set()
        still_active = []
        for chain, last, missed in active:
            best_i, best_d = None, float("inf")
            for ci, c in enumerate(cands):
                if ci in used:
                    continue
                d = float(np.hypot(c[0] - last[0], c[1] - last[1]))
                if d < best_d:
                    best_d, best_i = d, ci
            if best_i is not None and best_d <= 60.0:
                used.add(best_i)
                chain.append((fi, cands[best_i]))
                still_active.append(
                    (chain, (cands[best_i][0], cands[best_i][1]), 0)
                )
            elif missed < 2:
                still_active.append((chain, last, missed + 1))
        for ci, c in enumerate(cands):
            if ci not in used:
                chain = [(fi, c)]
                all_chains.append(chain)
                still_active.append((chain, (c[0], c[1]), 0))
        active = still_active
    best: list | None = None
    best_score = -1.0
    for chain in all_chains:
        if len(chain) < 8:
            continue
        xs = [c[0] for _fi, c in chain]
        ys = [c[1] for _fi, c in chain]
        areas = [c[2] for _fi, c in chain]
        median_area = float(np.median(areas))
        if median_area < 6.0 * min_pixels:
            continue  # a speck or a fragment, not the demonstrated object
        extent = max(max(xs) - min(xs), max(ys) - min(ys))
        radius = float(np.sqrt(median_area / np.pi))
        if extent < max(12.0, 1.2 * radius):
            continue  # scenery or a held object: not yet a demonstration
        score = len(chain) * extent * float(np.sqrt(median_area))
        if score > best_score:
            best, best_score = chain, score
    if best is None:
        return None
    return {fi: c for fi, c in best}, best_score


def _extend_chain_backward(
    cands_seq: list[list[tuple[float, float, float]]],
    chain: dict[int, tuple[float, float, float]],
    max_gap: int,
) -> dict[int, tuple[float, float, float]]:
    """Extend a winning chain BACKWARD through the buffered
    candidates. The object was usually already moving before its
    chain scored high enough to lock -- it was just fragmented or
    merged with a hand -- so walking back from the chain's first
    point, always taking the candidate nearest the backward
    prediction, recovers those frames as the measurements they are
    instead of writing them off as a failed span. The walk stops
    after ``max_gap`` consecutive frames with no plausible candidate
    (the replay bridges shorter gaps between recovered points)."""
    if not chain:
        return chain
    extended = dict(chain)
    start = min(chain)
    pos = np.array(chain[start][:2], dtype=np.float64)
    following = [p for p in sorted(chain) if p > start]
    if following:
        nxt = following[0]
        velocity = (
            np.array(chain[nxt][:2], dtype=np.float64) - pos
        ) / (nxt - start)
    else:
        velocity = np.zeros(2)
    gap = 0
    for bp in range(start - 1, -1, -1):
        if gap > max_gap:
            break
        predicted = pos - velocity * (gap + 1)
        cands = cands_seq[bp]
        if not cands:
            gap += 1
            continue
        best = min(
            cands,
            key=lambda c: float(
                np.hypot(c[0] - predicted[0], c[1] - predicted[1])
            ),
        )
        dist = float(np.hypot(best[0] - predicted[0], best[1] - predicted[1]))
        gate = min(
            max(48.0, 3.0 * float(np.hypot(*velocity))) * (1.0 + 0.4 * gap),
            160.0,
        )
        if dist > gate:
            gap += 1
            continue
        implied = (pos - np.array(best[:2], dtype=np.float64)) / (gap + 1)
        velocity = 0.5 * velocity + 0.5 * implied
        pos = np.array(best[:2], dtype=np.float64)
        extended[bp] = best
        gap = 0
    return extended


def _cluster_around(
    candidates: list[tuple[float, float, float]],
    core: tuple[float, float, float],
    radius: float,
) -> tuple[float, float, float]:
    """Merge the fragments of one object: candidates whose centroids
    lie within ``radius`` of the core candidate are really one object
    split by shadow or shading, so their area-weighted centroid and
    summed area describe the object better than any single fragment.
    Candidates farther away (a hand, a distractor) stay out."""
    cx, cy, area = core
    total = area
    sx, sy = cx * area, cy * area
    for ox, oy, oa in candidates:
        if (ox, oy, oa) == core:
            continue
        if float(np.hypot(ox - cx, oy - cy)) <= radius:
            sx += ox * oa
            sy += oy * oa
            total += oa
    return sx / total, sy / total, total


def track_object(
    path: str | Path, prompt: ColourPrompt, stride: int = 1
) -> TrackResult:
    """Track one colour-prompted object through a video.

    Acquisition is by MOTION: the opening frames are buffered and
    the tracker locks onto the colour candidate that actually moves
    (a demonstration is of a moving object; the biggest blob of the
    right colour is usually scenery). From there the object is
    followed by continuity: a constant-velocity prediction picks the
    plausible blob among the candidates, the colour window adapts to
    the light, brief losses (up to ~1.5 s) are bridged by
    interpolation and the bridged points are MARKED, and longer
    losses become failed spans in the coverage report. Nothing is
    dropped silently -- see :func:`coverage_report`.
    """
    try:
        import cv2
    except ImportError as exc:  # pragma: no cover - environment guard
        raise EngineUnavailable(
            "OpenCV (opencv-python-headless) is required for tracking"
        ) from exc
    info = probe_video(path)
    fps = info.fps or 30.0
    max_bridge = max(2, int(round(_BRIDGE_SECONDS * fps / max(1, stride))))

    # The colour band starts as the caller's prompt band. Each frame
    # it is re-derived: scaled by the scene's gain (lighting shifts
    # move every colour in the scene together) plus a small learned
    # offset from patches on the accepted object.
    seed_low = np.array(prompt.bgr_low, dtype=np.float64)
    seed_high = np.array(prompt.bgr_high, dtype=np.float64)
    seed_centre = 0.5 * (seed_low + seed_high)
    seed_half = 0.5 * (seed_high - seed_low)
    band_low = seed_low.copy()
    band_high = seed_high.copy()
    band_offset = np.zeros(3)
    gain_cell = np.ones(3)
    ref_median: np.ndarray | None = None

    frame_area = info.width * info.height
    state: dict = {
        "last_pos": None,
        "velocity": np.zeros(2),
        "speed_ref": 0.0,  # decaying max of recent step speeds (gate scale)
        "have_velocity": False,
        "last_area": 0.0,
        "misses": 0,
        "pending": [],  # (frame index, time) since the last accept
        "miss_reasons": [],
        "measured": {},
        "bridged": {},
        "measured_areas": {},  # frame index -> blob area in pixels
        "bridged_areas": {},  # frame index -> interpolated area
        "last_accepted_area": 0.0,
        "failed": [],  # (start index, end index, reason code)
    }
    examined: list[int] = []

    def _miss(index: int, t: float, code: str) -> None:
        state["misses"] += 1
        state["pending"].append((index, t))
        state["miss_reasons"].append(code)

    def _accept(index: int, t: float, chosen, update_model=None) -> None:
        cx, cy, area = chosen
        pending = state["pending"]
        last_pos = state["last_pos"]
        last_area = state["last_accepted_area"]
        if pending:
            if last_pos is not None and len(pending) <= max_bridge:
                steps = len(pending) + 1
                for k, (pi, pt) in enumerate(pending, start=1):
                    frac = k / steps
                    state["bridged"][pi] = (
                        pt,
                        float(last_pos[0] + (cx - last_pos[0]) * frac),
                        float(last_pos[1] + (cy - last_pos[1]) * frac),
                    )
                    # The bridged area is interpolated the same way
                    # as the bridged position -- and, like the
                    # position, it is marked bridged in the track,
                    # never presented as measured.
                    state["bridged_areas"][pi] = float(
                        last_area + (area - last_area) * frac
                    )
            else:
                code = (
                    "start"
                    if last_pos is None
                    else (
                        state["miss_reasons"][-1]
                        if state["miss_reasons"]
                        else "not_visible"
                    )
                )
                state["failed"].append((pending[0][0], pending[-1][0], code))
        if last_pos is not None and len(pending) <= max_bridge:
            steps = len(pending) + 1
            inst = np.array(
                [(cx - last_pos[0]) / steps, (cy - last_pos[1]) / steps]
            )
            state["velocity"] = (
                inst
                if not state["have_velocity"]
                else 0.5 * state["velocity"] + 0.5 * inst
            )
            state["have_velocity"] = True
            # The gate is scaled by how fast the object has recently
            # been seen to move (decaying slowly), not by the current
            # velocity vector alone: at a swing's turning point the
            # vector reverses and shrinks, but the object is about to
            # come back at full speed -- a gate keyed to the vector
            # loses it there, exactly where real footage needs it.
            inst_speed = float(np.hypot(inst[0], inst[1]))
            state["speed_ref"] = max(
                inst_speed, state["speed_ref"] * 0.95
            )
        else:
            state["velocity"] = np.zeros(2)
            state["have_velocity"] = False
            state["speed_ref"] = 0.0
        state["measured"][index] = (t, cx, cy)
        state["measured_areas"][index] = float(area)
        state["last_accepted_area"] = float(area)
        state["last_pos"] = np.array([cx, cy])
        state["last_area"] = (
            area
            if not state["last_area"]
            else 0.7 * state["last_area"] + 0.3 * area
        )
        if update_model is not None:
            _update_band_offset(
                update_model,
                cx,
                cy,
                area,
                band_low,
                band_high,
                seed_centre,
                gain_cell,
                band_offset,
            )
        state["misses"] = 0
        state["pending"] = []
        state["miss_reasons"] = []

    # ---- phase A: buffer the opening, lock onto what moves.
    buffer: list[tuple[int, float, list, bool]] = []
    reacq: list[tuple[int, float, list, bool]] = []
    locked = False
    frames_iter = iter_frames(path, stride=stride)
    for index, t, frame in frames_iter:
        examined.append(index)
        if not frame_area:
            frame_area = frame.shape[0] * frame.shape[1]
        # This frame's effective colour band: the seed band scaled
        # by the scene gain, plus the learned offset.
        if ref_median is None:
            ref_median = np.median(
                frame[::8, ::8].reshape(-1, 3).astype(np.float64), axis=0
            )
            gain_cell[:] = 1.0
        else:
            gain_cell[:] = _scene_gain(frame, ref_median)
        centre_now = seed_centre * gain_cell + band_offset
        half_now = np.maximum(seed_half * gain_cell, 6.0)
        band_low[:] = np.clip(centre_now - half_now, 0.0, 255.0)
        band_high[:] = np.clip(centre_now + half_now, 0.0, 255.0)
        if not locked:
            mask = _band_mask(frame, band_low, band_high)
            candidates, background_only = _blob_candidates(
                cv2, mask, prompt.min_pixels, frame_area
            )
            buffer.append((index, t, candidates, background_only))
            chain = None
            if len(buffer) >= 8 and (
                len(buffer) <= 120 or len(buffer) % 15 == 0
            ):
                found = _best_moving_chain(
                    [b[2] for b in buffer], prompt.min_pixels
                )
                if found is not None:
                    mapping, score = found
                    # Overwhelming evidence locks at once; weaker
                    # evidence must first survive a patient buffer,
                    # so an early impostor chain cannot win a race
                    # against the real object appearing later.
                    if score >= _LOCK_SCORE or len(buffer) >= _PATIENT_BUFFER:
                        chain = mapping
            if chain is None and len(buffer) > 900:
                # Bound the buffer: the oldest frames age out as
                # misses (they become a failed span at the start).
                for bi, bt, bc, bbg in buffer[:300]:
                    _miss(bi, bt, "background" if (bbg and not bc) else "not_visible")
                buffer = buffer[300:]
                continue
            if chain is None:
                continue
            chain = _extend_chain_backward(
                [b[2] for b in buffer], chain, max_bridge
            )
            # Replay the buffer through the accept/miss bookkeeping:
            # chain frames are measurements, the rest are misses.
            for pos, (bi, bt, bc, bbg) in enumerate(buffer):
                if pos in chain:
                    _accept(bi, bt, chain[pos])
                else:
                    _miss(
                        bi,
                        bt,
                        "background" if (bbg and not bc) else "not_visible",
                    )
            buffer = []
            locked = True
            continue

        # ---- phase B: follow by continuity. Candidate blobs come
        # from the (adapting) colour band; the constant-velocity
        # prediction picks the plausible one and its nearby fragments
        # are clustered back into the whole object.
        mask = _band_mask(frame, band_low, band_high)
        candidates, background_only = _blob_candidates(
            cv2, mask, prompt.min_pixels, frame_area
        )
        last_pos = state["last_pos"]
        misses = state["misses"]
        radius = (
            np.sqrt(state["last_area"] / np.pi) if state["last_area"] else 12.0
        )
        if misses > max_bridge:
            # Re-acquisition after a failed span is by MOTION, like
            # the initial acquisition: buffer the candidates and
            # lock onto a chain that moves. A static colour-matched
            # fragment (a rail, a mark on the board) can never
            # re-acquire the track -- only the object can.
            reacq.append((index, t, candidates, background_only))
            found = None
            if len(reacq) >= 8:
                found = _best_moving_chain(
                    [r[2] for r in reacq], prompt.min_pixels
                )
            if found is not None:
                mapping, _score = found
                mapping = _extend_chain_backward(
                    [r[2] for r in reacq], mapping, max_bridge
                )
                for pos, (ri, rt, rc, rbg) in enumerate(reacq):
                    if pos in mapping:
                        _accept(ri, rt, mapping[pos])
                    else:
                        _miss(
                            ri,
                            rt,
                            "background"
                            if (rbg and not rc)
                            else "not_visible",
                        )
                reacq = []
            elif len(reacq) > 45:
                ri, rt, rc, rbg = reacq.pop(0)
                _miss(
                    ri, rt, "background" if (rbg and not rc) else "not_visible"
                )
            continue
        if not candidates:
            _miss(
                index,
                t,
                "background" if background_only else "not_visible",
            )
            continue
        speed = max(
            float(np.hypot(*state["velocity"])), state["speed_ref"]
        )
        gate = max(28.0, 2.4 * speed + 0.6 * radius) * (1.0 + 0.6 * misses)
        gate = min(
            gate, 0.30 * float(np.hypot(frame.shape[1], frame.shape[0]))
        )
        predicted = last_pos + state["velocity"] * (misses + 1)
        core = min(
            candidates,
            key=lambda c: float(
                np.hypot(c[0] - predicted[0], c[1] - predicted[1])
            ),
        )
        clustered = _cluster_around(
            candidates, core, max(2.2 * radius, 30.0)
        )
        dist = float(
            np.hypot(clustered[0] - predicted[0], clustered[1] - predicted[1])
        )
        if dist <= gate:
            chosen = clustered
        elif float(
            np.hypot(core[0] - predicted[0], core[1] - predicted[1])
        ) <= gate:
            chosen = core
        else:
            _miss(index, t, "out_of_reach")
            continue
        _accept(index, t, chosen, update_model=frame)

    if not locked:
        # Nothing in the whole recording moved like an object of
        # this colour: every buffered frame is a miss, and the
        # coverage report says so plainly.
        for bi, bt, bc, bbg in buffer:
            _miss(bi, bt, "background" if (bbg and not bc) else "not_visible")
    # Frames still held in the re-acquisition buffer when the
    # recording ends are misses too -- nothing is left unaccounted.
    for ri, rt, rc, rbg in reacq:
        _miss(ri, rt, "background" if (rbg and not rc) else "not_visible")
    if state["pending"]:
        code = (
            "start"
            if state["last_pos"] is None
            else (
                state["miss_reasons"][-1]
                if state["miss_reasons"]
                else "not_visible"
            )
        )
        state["failed"].append(
            (state["pending"][0][0], state["pending"][-1][0], code)
        )

    measured = state["measured"]
    bridged_pts = state["bridged"]

    # ---- assemble the point series (measured + bridged, in order).
    order = sorted(set(measured) | set(bridged_pts))
    if order:
        times = np.array([measured.get(i, bridged_pts.get(i))[0] for i in order])
        xs = np.array([measured.get(i, bridged_pts.get(i))[1] for i in order])
        ys = np.array([measured.get(i, bridged_pts.get(i))[2] for i in order])
        areas = np.array(
            [
                state["measured_areas"].get(
                    i, state["bridged_areas"].get(i, 0.0)
                )
                for i in order
            ],
            dtype=float,
        )
    else:
        times = xs = ys = np.empty(0)
        areas = np.empty(0)
    bridged_flags = np.array([i in bridged_pts for i in order], dtype=bool)

    # ---- classify every examined frame and merge runs into spans.
    failed_map = {}
    for start, end, code in state["failed"]:
        for i in examined:
            if start <= i <= end:
                failed_map[i] = code
    spans: list[TrackSpan] = []
    gaps: list[tuple[int, int]] = []
    run: dict = {"kind": None, "start": 0, "code": ""}

    def _close_run(end_index: int) -> None:
        if run["kind"] is None:
            return
        reason = ""
        if run["kind"] == "failed":
            if not measured or run["start"] < min(measured):
                reason = (
                    "the object could not be picked out at the start "
                    "of the recording"
                )
            elif run["start"] > max(measured):
                reason = (
                    "the recording ends before the object is seen again — "
                    + _MISS_TEXT.get(run["code"], _MISS_TEXT["not_visible"])
                )
            else:
                reason = _MISS_TEXT.get(run["code"], _MISS_TEXT["not_visible"])
        spans.append(
            TrackSpan(
                kind=run["kind"],
                start_frame=run["start"],
                end_frame=end_index,
                start_s=run["start"] / fps,
                end_s=end_index / fps,
                reason=reason,
            )
        )
        if run["kind"] in ("bridged", "failed"):
            gaps.append((run["start"], end_index))

    prev_index = examined[-1] if examined else 0
    for i in examined:
        if i in measured:
            kind, code = "tracked", ""
        elif i in bridged_pts:
            kind, code = "bridged", ""
        else:
            kind, code = "failed", failed_map.get(i, "not_visible")
        if kind != run["kind"] or (kind == "failed" and code != run["code"]):
            _close_run(prev_index)
            run["kind"], run["start"], run["code"] = kind, i, code
        prev_index = i
    _close_run(prev_index)

    return TrackResult(
        times=times,
        xs=xs,
        ys=ys,
        fps=fps,
        frames_total=len(examined),
        frames_tracked=len(order),
        gaps=gaps,
        bridged=bridged_flags,
        spans=spans,
        width_px=int(info.width),
        height_px=int(info.height),
        areas_px=areas if order else None,
    )

def _mmss(seconds: float) -> str:
    total = int(round(seconds))
    return f"{total // 60}:{total % 60:02d}"


def coverage_report(track: TrackResult) -> dict:
    """The honesty layer as data: how much of the recording was truly
    measured, how much was bridged, and which spans failed and why.
    JSON-safe; stored with every saved track."""
    measured = track.frames_measured
    bridged_n = track.frames_tracked - measured
    return {
        "frames_examined": int(track.frames_total),
        "frames_measured": int(measured),
        "frames_bridged": int(bridged_n),
        "measured_pct": float(track.measured_coverage),
        "with_bridged_pct": float(track.coverage),
        "spans": [
            {
                "kind": s.kind,
                "start_frame": int(s.start_frame),
                "end_frame": int(s.end_frame),
                "start_s": round(float(s.start_s), 3),
                "end_s": round(float(s.end_s), 3),
                "reason": s.reason,
            }
            for s in track.spans
        ],
        "summary": coverage_summary(track),
    }


def coverage_summary(track: TrackResult) -> str:
    """The coverage report in plain words, for status lines and
    records. Bridged and failed parts are always named -- a part of
    the demonstration is never silently missing."""
    if track.frames_total == 0:
        return "No frames could be examined in this recording."
    pct = track.measured_coverage
    bridged_spans = [s for s in track.spans if s.kind == "bridged"]
    failed_spans = [s for s in track.spans if s.kind == "failed"]
    if pct >= 1.0 and not bridged_spans and not failed_spans:
        return "The object was followed directly for the whole recording."
    parts = [f"The object was followed directly in {pct:.0%} of the recording."]
    if bridged_spans:
        ranges = ", ".join(
            f"{_mmss(s.start_s)}–{_mmss(s.end_s)}" for s in bridged_spans[:3]
        )
        extra = (
            f" and {len(bridged_spans) - 3} more"
            if len(bridged_spans) > 3
            else ""
        )
        parts.append(
            f"{len(bridged_spans)} short part{'s' if len(bridged_spans) > 1 else ''} "
            f"({ranges}{extra}) lost the object briefly and "
            f"{'were' if len(bridged_spans) > 1 else 'was'} bridged from the "
            "motion either side — those points are marked as bridged, "
            "not measured."
        )
    if failed_spans:
        ranges = ", ".join(
            f"{_mmss(s.start_s)}–{_mmss(s.end_s)}" for s in failed_spans[:3]
        )
        extra = (
            f" and {len(failed_spans) - 3} more"
            if len(failed_spans) > 3
            else ""
        )
        parts.append(
            f"{len(failed_spans)} part{'s' if len(failed_spans) > 1 else ''} "
            f"({ranges}{extra}) could not be followed — those moments "
            "are missing from the motion record."
        )
    return " ".join(parts)


def serialise_track(
    track: TrackResult, max_points: int = 600, identity: dict | None = None
) -> dict:
    """JSON-safe form of a track for a project's Demonstration
    record: the coverage report plus the timed points, evenly
    downsampled to at most ``max_points`` so a long recording stays
    a small record. The full-resolution track is a working value;
    the record keeps enough to re-plot and re-analyse the motion.

    ``identity`` is a precomputed identity assessment
    (:func:`assess_track_identity` ``.to_dict()``), carried under
    the ``"identity"`` key when supplied -- the verdict travels
    with the coverage figure it qualifies, so a later reader sees
    both, never the coverage alone."""
    n = int(track.times.size)
    if n > max_points:
        keep = np.linspace(0, n - 1, max_points).astype(int)
    else:
        keep = np.arange(n)
    if track.bridged is not None:
        bridged_flags = [bool(track.bridged[i]) for i in keep]
    else:
        bridged_flags = [False] * len(keep)
    record = {
        "fps": float(track.fps),
        "frames_examined": int(track.frames_total),
        "frames_tracked": int(track.frames_tracked),
        "coverage": float(track.coverage),
        "coverage_measured": float(track.measured_coverage),
        "gaps": [[int(a), int(b)] for a, b in track.gaps],
        "times_s": [round(float(track.times[i]), 3) for i in keep],
        "xs_px": [round(float(track.xs[i]), 1) for i in keep],
        "ys_px": [round(float(track.ys[i]), 1) for i in keep],
        # Bridged points stay marked in the record, and the full
        # coverage report (spans + plain-words summary) travels with
        # the track so no part of the demonstration is silently lost.
        "bridged": bridged_flags,
        "coverage_report": coverage_report(track),
    }
    if identity is not None:
        record["identity"] = dict(identity)
    return record


# ------------------------------------------------- periodic-motion analysis


def upward_crossing_times(t: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Times at which y crosses zero going upward, linearly interpolated
    between samples so the estimate is not quantised to the sample grid."""
    idx = np.where((y[:-1] < 0.0) & (y[1:] >= 0.0))[0]
    if idx.size == 0:
        return np.empty(0)
    frac = -y[idx] / (y[idx + 1] - y[idx])
    return t[idx] + frac * (t[idx + 1] - t[idx])


def period_from_crossings(crossings: np.ndarray) -> tuple[float, np.ndarray]:
    """Mean period and the individual intervals between upward crossings."""
    intervals = np.diff(crossings)
    if intervals.size == 0:
        raise ValueError("fewer than two upward crossings: no period")
    return float(intervals.mean()), intervals


def split_period_estimates(intervals: np.ndarray) -> tuple[float, float]:
    """Two period estimates from the first and second halves of the
    crossing intervals -- the analogue of timing the same run twice."""
    if intervals.size == 0:
        raise ValueError("no crossing intervals: no period estimates")
    if intervals.size < 2:
        only = float(intervals.mean())
        return only, only
    half = intervals.size // 2
    return float(intervals[:half].mean()), float(intervals[half:].mean())


# Halves agreement (Stage D, 2026-12-07): the two half-run period
# estimates are the same run timed twice, so they must agree. The
# tolerance is a RELATIVE difference between the halves, |h1 - h2| /
# mean(h1, h2): 0.25 (25%). Why 25%: timing the same run twice with a
# stopwatch over many oscillations agrees to a few percent for a real
# periodic motion, and the tracker adds centroid noise on top -- so
# 25% is deliberately generous to real data. It still rejects the
# Stage D failures by a wide margin (the red track's halves differed
# by 63%, the grey track's by 147%), and it refuses the case where
# the "period" is really drift. A tighter band would false-refuse
# noisy real footage; a looser one would let drift through as a
# measurement.
HALVES_TOLERANCE = 0.25


def halves_agreement(
    first_half_s: float, second_half_s: float
) -> tuple[bool, float]:
    """Whether two half-run period estimates agree, and by how much.

    Returns ``(agrees, relative_difference)`` where the relative
    difference is ``|first - second| / mean(first, second)`` -- 0
    for identical halves, growing past 1 for wildly different
    ones. Agrees when the relative difference is within
    :data:`HALVES_TOLERANCE`."""
    mean = 0.5 * (float(first_half_s) + float(second_half_s))
    if mean <= 0:
        return False, float("inf")
    rel = abs(float(first_half_s) - float(second_half_s)) / mean
    return rel <= HALVES_TOLERANCE, float(rel)


# ------------------------------------------- performer (dual) tracking
#
# Dual tracking (Prince's order, 2026-12-03): a demonstration holds
# TWO distinct tracks. The ACTION track is the object track above,
# stored under the record's existing "track" key, unchanged. The
# PERFORMER track follows the human demonstrator -- a separate
# series with its own coverage and its own spans, computed
# SEPARATELY and never blended with the action track's figures.
# If the performer cannot be separated, or leaves the frame, the
# performer spans say so plainly, exactly like the action track's
# failed spans.
#
# A performer frame carries the mask's centroid and extent,
# normalised to 0..1 of the frame size, plus a COARSE facing value:
# facing is derived from the smoothed horizontal centroid motion
# (+1 moving right, -1 moving left, 0 still or unknown). It is a
# motion direction, NOT a head-pose or gaze estimate, and must
# never be presented as one.


@dataclass(frozen=True)
class PerformerFrame:
    """One examined frame of the performer track."""

    i: int
    t: float
    present: bool
    cx: float  # centroid, 0..1 of frame width
    cy: float
    w: float  # extent, 0..1 of frame width
    h: float
    facing: int = 0  # -1 / 0 / +1, coarse motion direction (see above)
    bridged: bool = False


@dataclass(frozen=True)
class PerformerSpan:
    """One run of examined frames with a single performer outcome.

    ``status`` is ``"tracked"``, ``"bridged"`` or ``"failed"`` --
    the same three outcomes as the action track's spans. Spans
    partition the examined frames of THIS track: every frame the
    performer tracker looked at belongs to exactly one span."""

    start_i: int
    end_i: int  # inclusive
    status: str
    reason: str = ""


@dataclass
class PerformerTrack:
    """The demonstrator's track: per-frame presence, centroid and
    extent, plus this track's own coverage and spans."""

    source: str  # "sam" | "colour"
    fps: float
    frames: list[PerformerFrame] = field(default_factory=list)
    spans: list[PerformerSpan] = field(default_factory=list)

    @property
    def frames_total(self) -> int:
        return len(self.frames)

    @property
    def frames_present(self) -> int:
        """Frames with a position (measured or bridged)."""
        return sum(1 for f in self.frames if f.present)

    @property
    def frames_measured(self) -> int:
        return sum(1 for f in self.frames if f.present and not f.bridged)

    @property
    def coverage(self) -> float:
        """Fraction of examined frames with a position (measured or
        bridged) -- this track's own number, never blended with the
        action track's."""
        if not self.frames:
            return 0.0
        return self.frames_present / len(self.frames)

    @property
    def measured_coverage(self) -> float:
        if not self.frames:
            return 0.0
        return self.frames_measured / len(self.frames)


def _performer_failed_reason(
    start_i: int, measured: dict, examined: list[int]
) -> str:
    if not measured or start_i < min(measured):
        return (
            "the performer could not be picked out at the start "
            "of the recording"
        )
    if start_i > max(measured):
        return (
            "the performer could not be seen again before the "
            "recording ended — they may have left the frame"
        )
    return (
        "the performer could not be separated from the scene here — "
        "they may have been hidden or have left the frame"
    )


def assemble_performer_track(
    measured: dict[int, tuple[float, float, float, float, float]],
    examined: list[int],
    fps: float,
    source: str,
    max_bridge_frames: int,
) -> PerformerTrack:
    """Build a :class:`PerformerTrack` from raw per-frame mask
    measurements, applying the same honesty rules as the action
    track: a brief loss (up to ``max_bridge_frames`` examined
    frames) is bridged by interpolation and its span is marked
    ``"bridged"``; a longer loss is a ``"failed"`` span with a
    plain reason and NO invented positions (``present`` is False
    and the position fields are 0.0). Every examined frame appears
    exactly once in ``frames`` and in exactly one span.

    ``measured`` maps frame index -> (t, cx, cy, w, h) with the
    position/extent already normalised to 0..1.
    """
    frames: list[PerformerFrame] = []
    spans: list[PerformerSpan] = []
    if not examined:
        return PerformerTrack(source=source, fps=float(fps))

    # Decide each examined frame's outcome, in order.
    outcomes: dict[int, tuple[str, tuple | None]] = {}
    measured_idx = sorted(measured)
    for pos, index in enumerate(examined):
        if index in measured:
            outcomes[index] = ("tracked", measured[index])
            continue
        prev_m = max((m for m in measured_idx if m < index), default=None)
        next_m = min((m for m in measured_idx if m > index), default=None)
        if prev_m is None or next_m is None:
            outcomes[index] = ("failed", None)
            continue
        # Gap length in EXAMINED frames between the measurements.
        gap = sum(1 for e in examined if prev_m < e < next_m)
        if gap <= max_bridge_frames:
            frac = (index - prev_m) / (next_m - prev_m)
            a, b = measured[prev_m], measured[next_m]
            interp = tuple(
                float(a[k] + (b[k] - a[k]) * frac) for k in range(5)
            )
            outcomes[index] = ("bridged", interp)
        else:
            outcomes[index] = ("failed", None)

    # Coarse facing from smoothed horizontal centroid motion: the
    # mean step over the neighbouring present frames. A step above
    # ~0.4% of the frame width per examined frame counts as moving.
    present_series = [
        (idx, outcomes[idx][1][1]) for idx in examined if outcomes[idx][1]
    ]
    facing_by_index: dict[int, int] = {}
    for k, (idx, cx) in enumerate(present_series):
        lo = present_series[max(0, k - 2)][1]
        hi = present_series[min(len(present_series) - 1, k + 2)][1]
        span_steps = min(len(present_series) - 1, k + 2) - max(0, k - 2)
        step = (hi - lo) / span_steps if span_steps else 0.0
        facing_by_index[idx] = 1 if step > 0.002 else (-1 if step < -0.002 else 0)

    run_status: str | None = None
    run_start = examined[0]
    prev_index = examined[0]

    def _close(end_index: int) -> None:
        if run_status is None:
            return
        reason = ""
        if run_status == "bridged":
            reason = (
                "the performer was lost briefly and the position was "
                "bridged from the motion either side — those frames "
                "are marked as bridged, not measured"
            )
        elif run_status == "failed":
            reason = _performer_failed_reason(run_start, measured, examined)
        spans.append(
            PerformerSpan(
                start_i=int(run_start),
                end_i=int(end_index),
                status=run_status,
                reason=reason,
            )
        )

    for index in examined:
        status, values = outcomes[index]
        if values is None:
            frames.append(
                PerformerFrame(
                    i=int(index),
                    t=float(index / fps) if fps else 0.0,
                    present=False,
                    cx=0.0, cy=0.0, w=0.0, h=0.0,
                    facing=0,
                )
            )
        else:
            t, cx, cy, w, h = values
            frames.append(
                PerformerFrame(
                    i=int(index),
                    t=float(t),
                    present=True,
                    cx=float(cx), cy=float(cy),
                    w=float(w), h=float(h),
                    facing=int(facing_by_index.get(index, 0)),
                    bridged=(status == "bridged"),
                )
            )
        if status != run_status:
            _close(prev_index)
            run_status, run_start = status, index
        prev_index = index
    _close(prev_index)
    return PerformerTrack(
        source=source, fps=float(fps), frames=frames, spans=spans
    )


def serialise_performer_track(track: PerformerTrack) -> dict:
    """JSON-safe form of a performer track for a demonstration
    record, stored under the record's ``"performer_track"`` key --
    distinct from the action track's ``"track"`` key. The shape is
    fixed (another workstream consumes it exactly):

    ``{"source", "fps", "frames": [{"i", "t", "present", "cx",
    "cy", "w", "h", "facing"}], "coverage", "spans": [{"start_i",
    "end_i", "status", "reason"}]}``
    """
    return {
        "source": str(track.source),
        "fps": float(track.fps),
        "frames": [
            {
                "i": int(f.i),
                "t": round(float(f.t), 3),
                "present": bool(f.present),
                "cx": round(float(f.cx), 4),
                "cy": round(float(f.cy), 4),
                "w": round(float(f.w), 4),
                "h": round(float(f.h), 4),
                "facing": int(f.facing),
            }
            for f in track.frames
        ],
        "coverage": float(track.coverage),
        "spans": [
            {
                "start_i": int(s.start_i),
                "end_i": int(s.end_i),
                "status": str(s.status),
                "reason": str(s.reason),
            }
            for s in track.spans
        ],
    }


def track_performer_colour(
    path: str | Path, prompt: ColourPrompt, stride: int = 1
) -> PerformerTrack:
    """Track the performer by a caller-supplied colour band.

    The performer is a tall figure: among the band's blobs the
    tracker follows the tall, substantial one by continuity (a
    constant-velocity prediction, like the action tracker), so a
    same-colour object elsewhere in frame does not steal the
    track. Used where a colour band separates the demonstrator,
    and by the synthetic dual-track tests; the SAM route
    (``sam_tracker.track_performer``) is the one for footage where
    no colour band separates the person.
    """
    try:
        import cv2
    except ImportError as exc:  # pragma: no cover - environment guard
        raise EngineUnavailable(
            "OpenCV (opencv-python-headless) is required for tracking"
        ) from exc
    info = probe_video(path)
    fps = info.fps or 30.0
    width, height = info.width, info.height
    frame_area = width * height
    max_bridge = max(2, int(round(_BRIDGE_SECONDS * fps / max(1, stride))))
    low = np.array(prompt.bgr_low, dtype=np.float64)
    high = np.array(prompt.bgr_high, dtype=np.float64)
    measured: dict[int, tuple[float, float, float, float, float]] = {}
    examined: list[int] = []
    last_pos: np.ndarray | None = None
    velocity = np.zeros(2)
    misses = 0
    for index, t, frame in iter_frames(path, stride=stride):
        examined.append(index)
        if not width:
            height, width = frame.shape[:2]
            frame_area = width * height
        mask = _band_mask(frame, low, high)
        _n, _labels, stats, centroids = cv2.connectedComponentsWithStats(
            mask, connectivity=8
        )
        candidates = []  # (cx, cy, w, h, area) in pixels
        for i in range(1, stats.shape[0]):
            area = float(stats[i, cv2.CC_STAT_AREA])
            if area < prompt.min_pixels:
                continue
            if frame_area and area > 0.65 * frame_area:
                continue  # the background, not a person
            bw = float(stats[i, cv2.CC_STAT_WIDTH])
            bh = float(stats[i, cv2.CC_STAT_HEIGHT])
            candidates.append(
                (float(centroids[i][0]), float(centroids[i][1]), bw, bh, area)
            )
        chosen = None
        if candidates:
            if last_pos is None:
                # Acquisition: the tall, substantial figure wins --
                # a person is taller than wide; score rewards height
                # and area so a wide low object cannot win.
                def _acq_score(c):
                    tall = 1.0 if c[3] >= c[2] else 0.25
                    return c[4] * tall * (c[3] / max(c[2], 1.0))

                chosen = max(candidates, key=_acq_score)
            else:
                predicted = last_pos + velocity * (misses + 1)
                gate = max(60.0, 0.35 * float(np.hypot(width, height)))
                near = [
                    c for c in candidates
                    if float(np.hypot(c[0] - predicted[0], c[1] - predicted[1])) <= gate
                ]
                if near:
                    chosen = min(
                        near,
                        key=lambda c: float(
                            np.hypot(c[0] - predicted[0], c[1] - predicted[1])
                        ),
                    )
        if chosen is None:
            misses += 1
            continue
        cx, cy, bw, bh, _area = chosen
        if last_pos is not None and misses == 0:
            inst = np.array([cx - last_pos[0], cy - last_pos[1]])
            velocity = 0.5 * velocity + 0.5 * inst
        else:
            velocity = np.zeros(2)
        last_pos = np.array([cx, cy])
        misses = 0
        measured[index] = (
            float(t),
            float(cx / width), float(cy / height),
            float(bw / width), float(bh / height),
        )
    return assemble_performer_track(
        measured, examined, fps, source="colour",
        max_bridge_frames=max_bridge,
    )


@dataclass
class DualTrackResult:
    """Both tracks from one video: the ACTION track (the existing
    object track, unchanged) and the PERFORMER track, each with
    its own coverage. ``to_record()`` gives the demonstration
    record fragment: the action track under ``"track"`` (the
    existing key) and the performer under ``"performer_track"``."""

    action: TrackResult
    performer: PerformerTrack

    def to_record(self) -> dict:
        return {
            "track": serialise_track(self.action),
            "performer_track": serialise_performer_track(self.performer),
        }


def track_dual(
    path: str | Path,
    action_prompt: ColourPrompt | None = None,
    *,
    action_track: TrackResult | None = None,
    performer_colour_prompt: ColourPrompt | None = None,
    performer_segmenter=None,
    stride: int = 1,
) -> DualTrackResult:
    """Track BOTH the action and the performer in one video.

    The action track is :func:`track_object` with ``action_prompt``
    (or a precomputed ``action_track``), behaviour unchanged. The
    performer track uses ``performer_colour_prompt`` when one is
    supplied, otherwise the SAM route in
    ``sam_tracker.track_performer`` (imported lazily -- that module
    builds on this one). The two coverages are computed separately
    and never blended.
    """
    if action_track is None:
        if action_prompt is None:
            raise ValueError(
                "track_dual needs an action colour prompt or a "
                "precomputed action track"
            )
        action_track = track_object(path, action_prompt, stride=stride)
    if performer_colour_prompt is not None:
        performer = track_performer_colour(
            path, performer_colour_prompt, stride=stride
        )
    else:
        from .sam_tracker import track_performer

        performer = track_performer(
            path, stride=stride, segmenter=performer_segmenter
        )
    return DualTrackResult(action=action_track, performer=performer)


@dataclass
class PeriodicAnalysis:
    mean_period_s: float
    period_first_half_s: float
    period_second_half_s: float
    n_crossings: int
    extent_px: float
    equilibrium_px: float


def analyse_periodic(track: TrackResult, axis: str = "x") -> PeriodicAnalysis:
    """Period of a roughly periodic 1-D track about its equilibrium
    (midpoint of the track's extremes).

    A single interval cannot establish a period: with two upward
    crossings there is only one interval, and the two half-run
    estimates would both be that same interval -- a fake
    agreement, not a measurement. At least three crossings (two
    intervals) are required; fewer raise ValueError, and the
    import path records no period at all rather than carrying a
    junk period forward as if measured.

    The halves must also AGREE (Stage D): a track whose first half
    says 18.08 s and whose second half says 2.78 s is drifting,
    not oscillating, however many crossings it has. Halves that
    disagree beyond :data:`HALVES_TOLERANCE` (25% relative
    difference) raise ValueError naming both halves, and the
    import records no period."""
    values = track.xs if axis == "x" else track.ys
    if values.size < 4:
        raise ValueError("track too short for periodic analysis")
    equilibrium = 0.5 * (float(values.max()) + float(values.min()))
    crossings = upward_crossing_times(track.times, values - equilibrium)
    if crossings.size < 3:
        raise ValueError(
            "fewer than three upward crossings: one interval cannot "
            "establish a period"
        )
    period, intervals = period_from_crossings(crossings)
    first_half, second_half = split_period_estimates(intervals)
    agrees, rel_diff = halves_agreement(first_half, second_half)
    if not agrees:
        raise ValueError(
            "the two halves of the run disagree: first half "
            f"{first_half:.2f} s, second half {second_half:.2f} s "
            f"({rel_diff:.0%} apart) -- drift, not a steady period"
        )
    return PeriodicAnalysis(
        mean_period_s=period,
        period_first_half_s=first_half,
        period_second_half_s=second_half,
        n_crossings=int(crossings.size),
        extent_px=float(values.max() - values.min()),
        equilibrium_px=equilibrium,
    )


# ------------------------------------------- frame motion signature
#
# The cheap motion signature for EVERY video (Wave 2 sweep,
# failure mode 1): without it a video with no usable track
# scored motion "none" (0.0) and the third signal was zeroed
# for every template, however strong the apparatus and
# transcript. The signature samples the video at 5 fps,
# 160x90 grayscale, and takes the mean absolute frame
# difference series: a repeating motion makes that series
# repeat, and normalised autocorrelation finds the repeat
# WITHOUT tracking any object (no SAM, no colour prompt).
# Calibrated on the recorded videos (2026-12-11): the proof
# pendulum (L=90 cm, true T 1.90 s) peaks 0.845 at lag 1.0 s
# -- T/2, as expected for difference energy, which rises twice
# per swing -- with a repeat of 0.576 near lag 2.0 s (= T);
# every non-periodic control peaks at 0.564 or below (optics
# 0.564, Stage D 0.428, density 0.406, slides 0.091, a still
# pendulum frame 0.008). The bar is therefore a peak of 0.65
# or more AND a repeat near twice the peak lag of 0.30 or more.
# The lag is a LABEL ONLY: the difference series peaks at T/2,
# so it is never reported as a measured period -- a period is
# only ever measured from a track (analyse_periodic). A
# readable video that does not repeat is "static": the scene
# was measured and it does not move repetitively. Only an
# unreadable video (or one too short to judge) is "none".
# Never raises: any failure returns motion "none" with the
# reason in plain words.

_FRAME_SIGNATURE_FPS = 5.0
_FRAME_SIGNATURE_WIDTH = 160
_FRAME_SIGNATURE_HEIGHT = 90
_FRAME_SIGNATURE_MAX_SAMPLES = 600
_FRAME_SIGNATURE_MIN_SAMPLES = 8
_FRAME_SIGNATURE_PEAK_MIN = 0.65
_FRAME_SIGNATURE_REPEAT_MIN = 0.30
_FRAME_SIGNATURE_MAX_LAG_S = 3.0


def _normalised_autocorrelation(
    series: np.ndarray, max_lag: int
) -> np.ndarray:
    """Normalised autocorrelation r(k) for lags 0..max_lag: the
    correlation of the series with itself shifted by k, divided
    by its own variance, so r(0) is 1 and a perfectly repeating
    series returns near 1 at its period."""
    centred = series - float(series.mean())
    denom = float(np.dot(centred, centred))
    if denom <= 0:
        return np.zeros(max_lag + 1)
    out = np.zeros(max_lag + 1)
    for lag in range(max_lag + 1):
        if lag == 0:
            out[lag] = 1.0
        else:
            out[lag] = float(
                np.dot(centred[:-lag], centred[lag:]) / denom
            )
    return out


def frame_motion_signature(path: str | Path) -> dict:
    """The motion signature of one video from frame differences
    alone: {"motion": "periodic" | "static" | "none",
    "reason": plain words, "peak": float | None,
    "peak_lag_s": float | None, "repeat": float | None,
    "samples": int}. "periodic" means the difference series
    repeats (peak >= 0.65 with a repeat near twice the lag >=
    0.30); "static" means the video was read and does not
    repeat; "none" means it could not be read or was too short
    to judge. Never raises."""
    try:
        info = probe_video(path)
    except Exception as exc:
        return {
            "motion": "none",
            "reason": f"the video could not be read: {exc}",
            "peak": None,
            "peak_lag_s": None,
            "repeat": None,
            "samples": 0,
        }
    try:
        import cv2
    except ImportError as exc:  # pragma: no cover - environment guard
        return {
            "motion": "none",
            "reason": (
                "OpenCV (opencv-python-headless) is required for "
                f"frame ingest: {exc}"
            ),
            "peak": None,
            "peak_lag_s": None,
            "repeat": None,
            "samples": 0,
        }
    try:
        fps = float(info.fps) if info.fps else 30.0
    except Exception:
        fps = 30.0
    stride = max(1, int(round(fps / _FRAME_SIGNATURE_FPS)))
    interval_s = stride / fps if fps > 0 else 0.2
    try:
        frames: list[np.ndarray] = []
        for _index, _t, frame in iter_frames(path, stride=stride):
            grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(
                grey,
                (_FRAME_SIGNATURE_WIDTH, _FRAME_SIGNATURE_HEIGHT),
                interpolation=cv2.INTER_AREA,
            )
            frames.append(small.astype(np.float64))
            if len(frames) >= _FRAME_SIGNATURE_MAX_SAMPLES:
                break
    except Exception as exc:
        return {
            "motion": "none",
            "reason": f"the video could not be read: {exc}",
            "peak": None,
            "peak_lag_s": None,
            "repeat": None,
            "samples": 0,
        }
    if len(frames) < _FRAME_SIGNATURE_MIN_SAMPLES + 1:
        return {
            "motion": "none",
            "reason": (
                f"only {len(frames)} frames could be sampled -- "
                "too few to judge whether the motion repeats"
            ),
            "peak": None,
            "peak_lag_s": None,
            "repeat": None,
            "samples": len(frames),
        }
    diffs = np.array(
        [
            float(np.mean(np.abs(frames[i + 1] - frames[i])))
            for i in range(len(frames) - 1)
        ]
    )
    if float(diffs.std()) <= 0:
        return {
            "motion": "static",
            "reason": (
                "no frame-to-frame change was measured -- the "
                "scene does not move"
            ),
            "peak": None,
            "peak_lag_s": None,
            "repeat": None,
            "samples": len(frames),
        }
    max_lag = min(
        int(_FRAME_SIGNATURE_MAX_LAG_S / interval_s),
        diffs.size // 2,
    )
    if max_lag < 2:
        return {
            "motion": "none",
            "reason": (
                "too few difference samples to test for repetition"
            ),
            "peak": None,
            "peak_lag_s": None,
            "repeat": None,
            "samples": len(frames),
        }
    # The peak is a LOCAL maximum of the autocorrelation, not
    # its raw maximum: a smoothly varying scene (a demonstrator
    # moving steadily about the bench) has its highest
    # autocorrelation at the shortest lag and decays from there
    # -- that is drift, not repetition, and the raw maximum
    # (0.85 at lag 1 for the density control) would wrongly
    # call it periodic. A repeating motion makes the
    # autocorrelation rise again at its half-period and again
    # near the full period, so the peak is the largest local
    # maximum in the 0.4-3.0 s lag range, and the repeat is the
    # autocorrelation near twice that lag. The autocorrelation
    # is computed out to twice the search range so the repeat
    # is measured, not assumed.
    repeat_lag_max = min(2 * max_lag, diffs.size // 2)
    autocorr = _normalised_autocorrelation(diffs, repeat_lag_max)
    lag_min = max(2, int(np.ceil(0.4 / interval_s)))
    lag_max = max_lag
    local_maxima = [
        lag
        for lag in range(lag_min, lag_max + 1)
        if autocorr[lag] > autocorr[lag - 1]
        and autocorr[lag] >= autocorr[lag + 1]
    ]
    if not local_maxima:
        highest = float(np.max(autocorr[lag_min : lag_max + 1]))
        highest_lag = lag_min + int(
            np.argmax(autocorr[lag_min : lag_max + 1])
        )
        return {
            "motion": "static",
            "reason": (
                "the frame differences do not repeat (no "
                "repeating peak: the highest autocorrelation "
                f"is {highest:.2f} at lag "
                f"{highest_lag * interval_s:.1f} s and it falls "
                "away from there) -- the scene was measured "
                "and its motion does not repeat"
            ),
            "peak": highest,
            "peak_lag_s": highest_lag * interval_s,
            "repeat": None,
            "samples": len(frames),
        }
    peak_lag = max(local_maxima, key=lambda lag: autocorr[lag])
    peak = float(autocorr[peak_lag])
    repeat_lag = 2 * peak_lag
    repeat = (
        float(autocorr[repeat_lag])
        if repeat_lag <= repeat_lag_max
        else 0.0
    )
    peak_lag_s = peak_lag * interval_s
    if peak >= _FRAME_SIGNATURE_PEAK_MIN and repeat >= (
        _FRAME_SIGNATURE_REPEAT_MIN
    ):
        return {
            "motion": "periodic",
            "reason": (
                "the frame differences repeat (autocorrelation "
                f"peak {peak:.2f} at lag {peak_lag_s:.1f} s, "
                f"repeat {repeat:.2f} near twice that lag) -- "
                "the motion repeats, but no period is measured "
                "from this: the difference series repeats at "
                "half the swing period"
            ),
            "peak": peak,
            "peak_lag_s": peak_lag_s,
            "repeat": repeat,
            "samples": len(frames),
        }
    return {
        "motion": "static",
        "reason": (
            "the frame differences do not repeat "
            f"(autocorrelation peak {peak:.2f} at lag "
            f"{peak_lag_s:.1f} s, repeat {repeat:.2f}) -- the "
            "scene was measured and its motion does not repeat"
        ),
        "peak": peak,
        "peak_lag_s": peak_lag_s,
        "repeat": repeat,
        "samples": len(frames),
    }


# ------------------------------------------------- tracker identity
#
# Stage D (2026-12-07): on one random video every tracker reported
# success -- colour 99.3% / 92.9%, SAM click 100%, performer 14.0%
# -- while none of them followed the thing asked for. Coverage
# answers "how much of the recording has a position"; it cannot
# answer "is the position the object?". The identity assessment
# answers the second question, SEPARATELY from coverage, and a
# track that fails it is reported FAILED with a plain reason, never
# as a high-coverage success. A track carries BOTH numbers, and the
# import record, the status line and the demonstration record show
# both.


def detect_picture_band(
    path: str | Path, samples: int = 5
) -> tuple[int, int] | None:
    """The rows of the frame that actually hold the picture, as
    ``(y0, y1)`` (y1 exclusive), or None when the picture fills
    the frame.

    Demonstration footage is often a letterboxed horizontal band
    inside a portrait frame (Stage D: rows 388-843 of 1280). The
    black bars carry no picture, so a row counts as a bar row only
    when it is dark AND flat in EVERY sampled frame -- one dark
    frame cannot shrink the band, and a dark board row (textured,
    so not flat) is not mistaken for a bar. When the detected band
    would be thinner than a tenth of the frame the detection is
    not trusted and None is returned (full frame)."""
    try:
        import cv2
    except ImportError as exc:  # pragma: no cover - environment guard
        raise EngineUnavailable(
            "OpenCV (opencv-python-headless) is required for frame ingest"
        ) from exc
    info = probe_video(path)
    total = info.frame_count or 0
    stride = max(1, total // max(1, samples)) if total else 1
    height = info.height
    bar = np.ones(height, dtype=bool)
    seen = 0
    for _index, _t, frame in iter_frames(path, stride=stride):
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        row_mean = grey.mean(axis=1)
        row_std = grey.std(axis=1)
        bar &= (row_mean < 12.0) & (row_std < 6.0)
        seen += 1
        if seen >= samples:
            break
    if seen == 0:
        return None
    content = np.where(~bar)[0]
    if content.size == 0:
        return None
    y0, y1 = int(content[0]), int(content[-1]) + 1
    # A band thinner than a tenth of the frame is not a usable
    # picture -- the detection has mistaken a mostly-dark scene
    # for bars, and the full frame is the safer answer. (A real
    # letterbox band can be a small fraction of the frame: Stage
    # D's is 455 of 1280 rows, 36% -- so the floor is low.)
    if y1 - y0 < 0.10 * height:
        return None
    if y0 == 0 and y1 >= height:
        return None
    return (y0, y1)


@dataclass(frozen=True)
class IdentityCheck:
    """One identity signal: ``passed`` when the track looks like
    the expected object on this signal, ``checked`` False when
    there was not enough information to judge (that is NOT a
    pass -- it is recorded as "not checked"), and ``detail`` in
    plain words either way."""

    name: str
    passed: bool
    checked: bool
    detail: str


@dataclass
class IdentityAssessment:
    """Whether a track is the thing it was asked to follow, as a
    verdict SEPARATE from coverage. ``passed`` is True only when
    every check that could run passed; ``reason`` names the
    evidence in plain words -- the failed checks when it failed,
    the checks that passed when it passed. It is never empty: a
    pass with no reason says nothing, and an empty reason once
    let a wandering track through as "confirmed" (density,
    Wave 2)."""

    passed: bool
    reason: str
    checks: dict[str, IdentityCheck] = field(default_factory=dict)

    def to_dict(self) -> dict:
        """JSON-safe form, stored with the track in the
        demonstration record so the verdict travels with the
        coverage figure it qualifies."""
        return {
            "passed": bool(self.passed),
            "reason": str(self.reason),
            "checks": {
                name: {
                    "passed": bool(check.passed),
                    "checked": bool(check.checked),
                    "detail": str(check.detail),
                }
                for name, check in self.checks.items()
            },
        }


# The working area is the picture band minus its bottom strip: in
# bench demonstrations the bottom strip of the picture is the bench
# front edge, not where the apparatus works. A track that LIVES
# there (median position) is following the bench, not the object.
_BOTTOM_STRIP_FRACTION = 0.15
# A followed object may measure up to 4x smaller or larger than the
# template's expected size (perspective, framing, a mask that takes
# in a little of what the object hangs from) -- beyond that it is a
# different thing: Stage D's hand-assembly mask was ~25x the load.
_SIZE_BAND = 4.0
# A real object never sits within 2 px of one spot for 3 s while it
# is supposed to be demonstrating; a chained prompt latched onto a
# static bench object does exactly that (Stage D: 25 s frozen).
_FROZEN_PX = 2.0
_FROZEN_SECONDS = 3.0
# A teleport: one step over 20 px that is also over 8x the track's
# own median step. The absolute floor keeps ordinary fast motion (a
# bob at full speed covers tens of pixels between examined frames)
# from tripping the check; the ratio is what catches a prompt
# re-locking onto different clutter mid-track.
_TELEPORT_PX = 20.0
_TELEPORT_RATIO = 8.0
# Mask-area variation: a coefficient of variation past 0.75 means
# the "object" keeps changing size -- fragmenting clutter, not one
# thing followed through the clip.
_AREA_CV_LIMIT = 0.75
# Spread: a held-still object stays in one place. Its centroid
# must sit within half its own linear size of the track's robust
# centre (the median position) on at least 80% of measured
# frames, and it must never relocate by a full object diameter
# in one step and stay there. Half its own size is the bound
# because a rigid still object's centroid does not move at all
# -- mask noise moves it a few pixels; a centroid that wanders
# further than half its own width from where it usually sits is
# the tracker re-locking onto different things between shot
# cuts, not one object held still (density, Wave 2: only 43% of
# frames within 55 px of the median centre, 5-s bin medians
# swinging x 65-250, y 176-305). A load change steps the pointer
# by less than the object's own size, so it stays inside the
# radius; a shot cut teleports it across the frame. The radius
# falls back to 5% of the smaller frame dimension when the
# tracker recorded no areas -- a still object still has no
# business wandering further than that from one place.
_SPREAD_RADIUS_FRACTION = 0.5
_SPREAD_MIN_FRACTION = 0.80
_SPREAD_NO_AREA_FRACTION = 0.05
# A relocation: one adjacent-frame step over twice the spread
# radius (a full object diameter in one examined step -- no held
# load does that), after which the centroid does not come back
# within the radius of where it was for over a second.
_RELOCATION_JUMP = 2.0
_RELOCATION_RETURN_S = 1.0
# Footage: a filmed object jitters -- sensor and mask noise
# move its centroid between frames -- while a static graphic
# is bit-identical from frame to frame. Measured on the
# recorded tracks (2026-12-11): a slides-only video has 85%
# of consecutive measured positions exactly identical
# (longest identical run 50 sampled positions); the worst
# real bench track has 34% (run 21). At 70% or more identical,
# with at least 20 measured frames, the followed thing is a
# static graphic, not a filmed object.
_FOOTAGE_EXACT_FRACTION = 0.70
_FOOTAGE_MIN_FRAMES = 20


def _periodic_record_check(name: str, record: dict | None) -> IdentityCheck:
    """The motion signal for one axis, from a recorded periodic
    summary -- the shape the import stores (``mean_period_s``,
    ``first_half_s`` / ``period_first_half_s``,
    ``second_half_s`` / ``period_second_half_s``, ``crossings`` /
    ``n_crossings``) or ``{"refused": reason}`` when the analysis
    refused. Both key spellings are accepted so the same check
    runs on a live analysis and on a stored record."""
    if record is None:
        return IdentityCheck(
            name, False, False, "no periodic analysis was recorded"
        )
    refused = record.get("refused")
    if refused is not None:
        return IdentityCheck(
            name, False, True, f"no steady period: {refused}"
        )
    crossings = record.get(
        "n_crossings", record.get("crossings", 0)
    )
    try:
        crossings = int(crossings)
    except (TypeError, ValueError):
        crossings = 0
    if crossings < 3:
        return IdentityCheck(
            name,
            False,
            True,
            f"only {crossings} upward crossings -- one interval "
            "cannot establish a period",
        )
    first = record.get("period_first_half_s", record.get("first_half_s"))
    second = record.get(
        "period_second_half_s", record.get("second_half_s")
    )
    if first is None or second is None:
        return IdentityCheck(
            name, False, False, "half-run estimates were not recorded"
        )
    agrees, rel_diff = halves_agreement(float(first), float(second))
    period = record.get("mean_period_s")
    if not agrees:
        return IdentityCheck(
            name,
            False,
            True,
            f"the two halves of the run disagree: first half "
            f"{float(first):.2f} s, second half "
            f"{float(second):.2f} s ({rel_diff:.0%} apart) -- "
            "drift, not a steady period",
        )
    return IdentityCheck(
        name,
        True,
        True,
        f"steady period {float(period):.2f} s from {crossings} "
        "crossings, halves agree",
    )


def assess_track_identity(
    track: TrackResult,
    *,
    frame_width: int = 0,
    frame_height: int = 0,
    expected_area_px: float | None = None,
    expected_motion: str | None = "oscillation",
    picture_band: tuple[float, float] | None = None,
) -> IdentityAssessment:
    """Is this track the object it was asked to follow?

    Four signals, each reported separately from coverage:

    - ``motion`` -- the object must actually move in the expected
      pattern. For the default ``expected_motion="oscillation"``
      that means at least one axis yields a steady period (three
      or more crossings, halves agreeing within
      :data:`HALVES_TOLERANCE`). A static bench edge or
      fragmenting clutter fails. Pass ``expected_motion=None``
      for a practical whose object is held still for readings
      (a static-fit template): the check is then not run, and
      says so, rather than failing honest still footage.
    - ``size`` -- the median measured mask/blob area must sit
      within :data:`_SIZE_BAND` (4x) of ``expected_area_px``,
      when the template states one and the tracker recorded
      areas. Otherwise not checked.
    - ``spatial`` -- the median measured position must sit in the
      apparatus working area: the picture band (``picture_band``
      when given, else the whole frame) minus its bottom strip.
    - ``spread`` -- when no motion pattern is expected (a
      static-fit practical), the followed thing must stay in one
      place: at least :data:`_SPREAD_MIN_FRACTION` (80%) of
      measured frames within :data:`_SPREAD_RADIUS_FRACTION`
      (half) of the object's own linear size of the track's
      robust centre, and no relocation -- one step of a full
      object diameter that does not come back within
      :data:`_RELOCATION_RETURN_S` (1 s). A held load sits still;
      a centroid that wanders across the frame is the tracker
      re-locking onto different things between shot cuts. An
      oscillating object is expected to cross the frame, so this
      check does not run for it: the motion signal is its
      identity evidence, and the temporal teleport check is its
      jump guard.
    - ``temporal`` -- the track must be one thing followed
      through the clip: no frozen run (within 2 px for over 3 s),
      no teleport onto different clutter, and no wild mask-area
      variation. When no motion pattern is expected (a static-fit
      practical) the frozen/teleport signals are not judged here
      -- a held load legitimately sits still -- but the area
      variation still is, and the spread check judges the
      stillness instead. The verdict also needs POSITIVE
      evidence: it fails when neither the motion nor the size
      check could run, because "it sits in the right part of the
      frame" alone never confirms the object.
    - ``footage`` -- the followed thing must be a filmed object,
      not a static graphic: at least 70% of consecutive
      measured positions exactly identical (with 20 or more
      measured frames) means a diagram element, not a filmed
      object -- a filmed object jitters between frames. This
      runs whatever motion was expected, because a slides-only
      video must never pass identity on a diagram.

    The verdict is FAILED when any check that could run failed,
    or when nothing was measured at all. Frame size defaults to
    the track's own recorded size when the arguments are 0."""
    checks: dict[str, IdentityCheck] = {}
    width = int(frame_width) or int(track.width_px)
    height = int(frame_height) or int(track.height_px)
    measured_mask = (
        np.ones(track.times.size, dtype=bool)
        if track.bridged is None
        else ~np.asarray(track.bridged, dtype=bool)
    )
    n_measured = int(np.count_nonzero(measured_mask)) if track.times.size else 0
    if n_measured == 0:
        return IdentityAssessment(
            passed=False,
            reason=(
                "nothing was measured -- the track has no identity "
                "to check"
            ),
            checks={},
        )

    # ---- motion: a steady period on either axis.
    if expected_motion is None:
        checks["motion"] = IdentityCheck(
            "motion",
            True,
            False,
            "no motion pattern was expected for this practical, "
            "so none was checked",
        )
    else:
        per_axis: dict[str, dict | None] = {}
        for axis in ("x", "y"):
            try:
                found = analyse_periodic(track, axis=axis)
                per_axis[axis] = {
                    "mean_period_s": found.mean_period_s,
                    "period_first_half_s": found.period_first_half_s,
                    "period_second_half_s": found.period_second_half_s,
                    "n_crossings": found.n_crossings,
                }
            except ValueError as exc:
                per_axis[axis] = {"refused": str(exc)}
        axis_checks = {
            axis: _periodic_record_check(axis, record)
            for axis, record in per_axis.items()
        }
        passed_axis = next(
            (c for c in axis_checks.values() if c.passed), None
        )
        if passed_axis is not None:
            checks["motion"] = passed_axis
        else:
            detail = "; ".join(
                f"{axis}: {c.detail}"
                for axis, c in axis_checks.items()
            )
            checks["motion"] = IdentityCheck(
                "motion", False, True,
                "the motion does not repeat steadily -- " + detail,
            )

    # ---- size: median measured area vs the expected object size.
    if expected_area_px is None:
        checks["size"] = IdentityCheck(
            "size",
            True,
            False,
            "no expected object size was stated, so size was "
            "not checked",
        )
    elif track.areas_px is None:
        checks["size"] = IdentityCheck(
            "size",
            True,
            False,
            "the tracker recorded no areas, so size was not checked",
        )
    else:
        areas = np.asarray(track.areas_px, dtype=float)[measured_mask]
        areas = areas[np.isfinite(areas) & (areas > 0)]
        if areas.size == 0:
            checks["size"] = IdentityCheck(
                "size",
                True,
                False,
                "no usable areas were recorded, so size was not checked",
            )
        else:
            median_area = float(np.median(areas))
            expected = float(expected_area_px)
            if expected / _SIZE_BAND <= median_area <= expected * _SIZE_BAND:
                checks["size"] = IdentityCheck(
                    "size",
                    True,
                    True,
                    f"followed area ~{median_area:.0f} px, expected "
                    f"~{expected:.0f} px",
                )
            else:
                checks["size"] = IdentityCheck(
                    "size",
                    False,
                    True,
                    f"the followed thing measures ~{median_area:.0f} px "
                    f"but the expected object is ~{expected:.0f} px "
                    f"({median_area / expected:.1f}x) -- it is not the "
                    "object asked for",
                )

    # ---- spatial: median position inside the working area.
    if not width or not height:
        checks["spatial"] = IdentityCheck(
            "spatial",
            True,
            False,
            "the frame size is unknown, so the working area was "
            "not checked",
        )
    else:
        if picture_band is not None:
            band_y0, band_y1 = float(picture_band[0]), float(picture_band[1])
        else:
            band_y0, band_y1 = 0.0, float(height)
        strip_top = band_y0 + (1.0 - _BOTTOM_STRIP_FRACTION) * (
            band_y1 - band_y0
        )
        median_y = float(np.median(np.asarray(track.ys)[measured_mask]))
        if median_y < strip_top:
            checks["spatial"] = IdentityCheck(
                "spatial",
                True,
                True,
                f"median position y={median_y:.0f} px sits in the "
                "working area",
            )
        else:
            checks["spatial"] = IdentityCheck(
                "spatial",
                False,
                True,
                f"the track lives at the bottom edge of the picture "
                f"(median y={median_y:.0f} px, working area ends at "
                f"y={strip_top:.0f} px) -- that is the bench edge, "
                "not the working area",
            )

    # ---- spread: one still object stays in one place.
    #
    # This is the check the density video (Wave 2) proved was
    # missing: median size + median position + area variation
    # pass a track that wanders off the apparatus between shot
    # cuts, because the mask stays large and its median lands
    # inside the working area. A held load sits still, so its
    # centroid must stay near one place -- the fraction of
    # measured frames within half the object's own linear size
    # of the robust centre, plus a relocation guard (one step
    # of a full object diameter that does not come back). For
    # an oscillating object this does not run at all: crossing
    # the frame is what it does, and the temporal teleport
    # check is its jump guard.
    if expected_motion is not None:
        checks["spread"] = IdentityCheck(
            "spread",
            True,
            False,
            "the object is expected to move across the frame, "
            "so staying in one place was not checked",
        )
    else:
        spread_problems: list[str] = []
        xs_all = np.asarray(track.xs, dtype=float)
        ys_all = np.asarray(track.ys, dtype=float)
        times_all = np.asarray(track.times, dtype=float)
        measured_xs = xs_all[measured_mask]
        measured_ys = ys_all[measured_mask]
        centre_x = float(np.median(measured_xs))
        centre_y = float(np.median(measured_ys))
        radius: float | None = None
        if track.areas_px is not None:
            med_areas = np.asarray(track.areas_px, dtype=float)[
                measured_mask
            ]
            med_areas = med_areas[np.isfinite(med_areas) & (med_areas > 0)]
            if med_areas.size:
                radius = _SPREAD_RADIUS_FRACTION * float(
                    np.sqrt(np.median(med_areas))
                )
        if radius is None and width and height:
            radius = _SPREAD_NO_AREA_FRACTION * float(min(width, height))
        if radius is None or radius <= 0:
            checks["spread"] = IdentityCheck(
                "spread",
                True,
                False,
                "no object size and no frame size were recorded, "
                "so the staying-in-one-place radius could not "
                "be set",
            )
        else:
            dists = np.hypot(
                measured_xs - centre_x, measured_ys - centre_y
            )
            on_fraction = float(np.mean(dists <= radius))
            if on_fraction < _SPREAD_MIN_FRACTION:
                spread_problems.append(
                    "the followed thing does not stay in one place: "
                    f"only {on_fraction:.0%} of frames sit within "
                    f"{radius:.0f} px of its usual position "
                    f"(median {centre_x:.0f}, {centre_y:.0f}) -- it "
                    "wanders across the frame instead of sitting "
                    "where the object is"
                )
            # Relocations: one adjacent step over twice the
            # radius that does not come back within the radius
            # of where it was for over a second.
            if times_all.size >= 2:
                steps = np.hypot(np.diff(xs_all), np.diff(ys_all))
                dts = np.diff(times_all)
                nominal_dt = (
                    float(np.median(dts[dts > 0]))
                    if np.any(dts > 0)
                    else 0.0
                )
                adjacent = (
                    dts <= 1.5 * nominal_dt
                    if nominal_dt > 0
                    else np.ones_like(dts, dtype=bool)
                )
                measured_pair = measured_mask[:-1] & measured_mask[1:]
                for i in range(steps.size):
                    if not adjacent[i] or not measured_pair[i]:
                        continue
                    if steps[i] <= _RELOCATION_JUMP * radius:
                        continue
                    window = (
                        (times_all > times_all[i + 1])
                        & (
                            times_all
                            <= times_all[i + 1] + _RELOCATION_RETURN_S
                        )
                        & measured_mask
                    )
                    if not np.any(window):
                        continue
                    back = np.hypot(
                        xs_all[window] - xs_all[i],
                        ys_all[window] - ys_all[i],
                    )
                    if np.any(back <= radius):
                        continue
                    spread_problems.append(
                        f"the track jumps {steps[i]:.0f} px at "
                        f"{times_all[i]:.1f} s and does not come back "
                        f"within {radius:.0f} px of where it was for "
                        f"over {_RELOCATION_RETURN_S:.0f} s -- it "
                        "re-locked onto something else"
                    )
                    break
            if spread_problems:
                checks["spread"] = IdentityCheck(
                    "spread", False, True, "; ".join(spread_problems)
                )
            else:
                checks["spread"] = IdentityCheck(
                    "spread",
                    True,
                    True,
                    f"the followed thing stays in one place: "
                    f"{on_fraction:.0%} of frames within "
                    f"{radius:.0f} px of its usual position "
                    f"(median {centre_x:.0f}, {centre_y:.0f})",
                )

    # ---- temporal: one thing, followed continuously.
    #
    # When no motion pattern is expected (a static-fit practical:
    # the object is held still for readings and steps between
    # them), stillness and jumps say nothing about identity HERE
    # -- a held load sits still, and a load change steps the
    # pointer -- but the spread check above judges the stillness
    # instead. Only the area variation is still judged in this
    # section then: a fragmenting blob is never one object,
    # however still it sits.
    temporal_problems: list[str] = []
    times = np.asarray(track.times, dtype=float)
    xs = np.asarray(track.xs, dtype=float)
    ys = np.asarray(track.ys, dtype=float)
    if times.size >= 2 and expected_motion is not None:
        steps = np.hypot(np.diff(xs), np.diff(ys))
        dts = np.diff(times)
        nominal_dt = float(np.median(dts[dts > 0])) if np.any(dts > 0) else 0.0
        # Only steps between neighbouring examined frames count:
        # a step across a failed span is a loss, not a teleport.
        adjacent = (
            dts <= 1.5 * nominal_dt if nominal_dt > 0 else np.ones_like(dts, dtype=bool)
        )
        # Frozen run: consecutive adjacent steps under _FROZEN_PX
        # spanning more than _FROZEN_SECONDS of track time.
        frozen_start: int | None = None
        frozen_reported = False
        for i in range(steps.size):
            if adjacent[i] and steps[i] < _FROZEN_PX:
                if frozen_start is None:
                    frozen_start = i
            elif frozen_start is not None:
                span = float(times[i] - times[frozen_start])
                if span > _FROZEN_SECONDS:
                    temporal_problems.append(
                        "the track sits frozen for "
                        f"{span:.1f} s (from {times[frozen_start]:.1f} s)"
                    )
                    frozen_reported = True
                    break
                frozen_start = None
        if frozen_start is not None and not frozen_reported:
            span = float(times[-1] - times[frozen_start])
            if span > _FROZEN_SECONDS:
                temporal_problems.append(
                    "the track sits frozen for "
                    f"{span:.1f} s (from {times[frozen_start]:.1f} s)"
                )
        # Teleport: one step far larger than the track's own usual
        # step. A real oscillation's steps vary smoothly (largest
        # ~1.5x the median); a prompt re-locking onto different
        # clutter teleports tens of times further than the track
        # usually moves (Stage D: 178 px against a 1.76 px median).
        adjacent_steps = steps[adjacent]
        if adjacent_steps.size:
            median_step = float(np.median(adjacent_steps))
            for i in range(steps.size):
                if not adjacent[i] or steps[i] <= _TELEPORT_PX:
                    continue
                if steps[i] > _TELEPORT_RATIO * max(median_step, 1.0):
                    temporal_problems.append(
                        f"the track jumps {steps[i]:.0f} px at "
                        f"{times[i]:.1f} s onto different clutter "
                        f"(it usually moves ~{median_step:.0f} px "
                        "between frames)"
                    )
                    break
    if track.areas_px is not None and n_measured >= 4:
        areas = np.asarray(track.areas_px, dtype=float)[measured_mask]
        areas = areas[np.isfinite(areas) & (areas > 0)]
        if areas.size >= 4:
            mean_area = float(areas.mean())
            cv = float(areas.std() / mean_area) if mean_area > 0 else 0.0
            if cv > _AREA_CV_LIMIT:
                temporal_problems.append(
                    "the followed area keeps changing size "
                    f"(variation {cv:.2f}) -- fragmenting clutter, "
                    "not one object"
                )
    if temporal_problems:
        checks["temporal"] = IdentityCheck(
            "temporal", False, True, "; ".join(temporal_problems)
        )
    elif expected_motion is None and track.areas_px is None:
        checks["temporal"] = IdentityCheck(
            "temporal",
            True,
            False,
            "stillness and jumps are judged by the spread check, "
            "not here -- and no areas were recorded, so area "
            "variation was not checked either",
        )
    elif expected_motion is None:
        checks["temporal"] = IdentityCheck(
            "temporal",
            True,
            True,
            "area variation checked (stillness and jumps are "
            "judged by the spread check, not here)",
        )
    else:
        checks["temporal"] = IdentityCheck(
            "temporal",
            True,
            True,
            "one continuous track: no frozen stretch, no jump "
            "onto different clutter",
        )

    # ---- footage: the followed thing must be a filmed object.
    #
    # A slides-only video defeats every other check: the tracker
    # follows a diagram element that never moves, the frozen-run
    # check above does not judge stillness for a static-fit
    # practical, and the spread check PASSES a still diagram
    # (it stays in one place, exactly as a held load should).
    # The tell is in the positions themselves: a filmed object
    # jitters between frames, while a static graphic is
    # bit-identical. This check runs whatever motion was
    # expected, because a graphic is not an object even when
    # the practical is static -- and a slides video must never
    # pass identity on a diagram.
    measured_xs = np.asarray(track.xs, dtype=float)[measured_mask]
    measured_ys = np.asarray(track.ys, dtype=float)[measured_mask]
    if measured_xs.size >= _FOOTAGE_MIN_FRAMES:
        same = (np.diff(measured_xs) == 0) & (
            np.diff(measured_ys) == 0
        )
        exact_fraction = float(np.mean(same)) if same.size else 0.0
        longest = 1
        run = 1
        for is_same in same:
            run = run + 1 if is_same else 1
            longest = max(longest, run)
        if exact_fraction >= _FOOTAGE_EXACT_FRACTION:
            checks["footage"] = IdentityCheck(
                "footage",
                False,
                True,
                "the followed thing is a static graphic, not a "
                f"filmed object: {exact_fraction:.0%} of "
                "consecutive measured positions are exactly "
                f"identical (longest identical run {longest} "
                "frames) -- a filmed object jitters between "
                "frames, a diagram does not",
            )
        else:
            checks["footage"] = IdentityCheck(
                "footage",
                True,
                True,
                "the followed thing moves like a filmed object: "
                f"only {exact_fraction:.0%} of consecutive "
                "measured positions are exactly identical",
            )
    else:
        checks["footage"] = IdentityCheck(
            "footage",
            True,
            False,
            "too few measured frames to judge whether the "
            "followed thing is a filmed object",
        )

    failed = [c for c in checks.values() if c.checked and not c.passed]
    if failed:
        reason = "; ".join(
            f"{c.name}: {c.detail}" for c in failed
        )
        return IdentityAssessment(passed=False, reason=reason, checks=checks)
    # Positive evidence: identity cannot pass on the absence of
    # refutation alone. At least one of the motion or size checks
    # must actually have run -- a track whose only evidence is
    # "it sits in the right part of the frame" has not been
    # confirmed as the object, and saying so plainly is what keeps
    # a static-fit import with no stated object size from
    # passing on position alone.
    positive = any(
        checks[name].checked for name in ("motion", "size")
        if name in checks
    )
    if not positive:
        return IdentityAssessment(
            passed=False,
            reason=(
                "the track's identity could not be confirmed: "
                "no motion pattern was expected for this "
                "practical and no expected object size was "
                "stated, so only its position was checked"
            ),
            checks=checks,
        )
    # A pass states its evidence, in the same plain words as a
    # failure: which checks ran and what they found, and which
    # did not run. An empty reason on a pass is itself a defect
    # -- it once let a wandering track through as "confirmed"
    # with nothing to show for it (density, Wave 2).
    reason = "; ".join(
        f"{name}: {check.detail}"
        if check.checked
        else f"{name}: not checked -- {check.detail}"
        for name, check in checks.items()
    )
    return IdentityAssessment(passed=True, reason=reason, checks=checks)


# ------------------------------------------- performer identity
#
# The same discipline, applied to the performer track from its
# recorded frames (the serialised shape -- another workstream
# consumes it exactly, so the assessment reads that shape rather
# than inventing a new one). Stage D's 59 "present" frames were
# all false accepts: 5 whole-frame masks (scenery, not a person)
# and 54 frames of one frozen vertical strip (the metre rule held
# for 8.8 s). A real demonstrator never is the whole frame, and
# never holds pixel-identical geometry for seconds.

_WHOLE_FRAME_W = 0.95
_WHOLE_FRAME_H = 0.90
_FROZEN_GEOMETRY_EPS = 0.002  # centroid drift, fraction of frame
_FROZEN_EXTENT_EPS = 0.005  # extent drift, fraction of frame
_PERFORMER_IDENTITY_BAR = 0.80  # fraction of present frames that
# must look like a person for the track to carry the performer's
# identity at all.


def assess_performer_identity(record: dict) -> IdentityAssessment:
    """Is the performer track the demonstrator?

    ``record`` is the serialised performer track (``frames`` with
    ``present`` / ``cx`` / ``cy`` / ``w`` / ``h`` / ``t``). Each
    present frame is judged: a frame covering the whole frame is
    scenery, and frames in a run whose geometry does not move for
    over 3 s are one frozen object, not a person. The track passes
    when at least :data:`_PERFORMER_IDENTITY_BAR` (80%) of its
    present frames look like a person. With no present frames the
    verdict is FAILED -- there is nothing to check, and the 0%
    coverage already says the performer was never separated."""
    frames = [
        f for f in (record or {}).get("frames", []) if f.get("present")
    ]
    checks: dict[str, IdentityCheck] = {}
    if not frames:
        return IdentityAssessment(
            passed=False,
            reason=(
                "the performer was never separated from the scene, "
                "so there is nothing to check"
            ),
            checks={},
        )
    whole = [
        f for f in frames
        if float(f.get("w", 0.0)) >= _WHOLE_FRAME_W
        and float(f.get("h", 0.0)) >= _WHOLE_FRAME_H
    ]
    if whole:
        checks["whole_frame"] = IdentityCheck(
            "whole_frame",
            False,
            True,
            f"{len(whole)} frame{'s' if len(whole) != 1 else ''} "
            "cover the whole frame -- scenery, not a person",
        )
    else:
        checks["whole_frame"] = IdentityCheck(
            "whole_frame",
            True,
            True,
            "no present frame covers the whole frame",
        )
    # Frozen runs: consecutive present frames whose geometry stays
    # within eps of the run's first frame for over 3 s.
    frozen_frames: set[int] = set()
    frozen_spans: list[str] = []
    run: list[dict] = []

    def _close_run() -> None:
        if len(run) < 2:
            return
        span_s = float(run[-1].get("t", 0.0)) - float(run[0].get("t", 0.0))
        if span_s > _FROZEN_SECONDS:
            for f in run:
                frozen_frames.add(int(f.get("i", -1)))
            frozen_spans.append(
                f"{len(run)} frames frozen for {span_s:.1f} s "
                f"(from {float(run[0].get('t', 0.0)):.1f} s)"
            )

    for frame in frames:
        if not run:
            run = [frame]
            continue
        anchor = run[0]
        if (
            abs(float(frame.get("cx", 0.0)) - float(anchor.get("cx", 0.0)))
            <= _FROZEN_GEOMETRY_EPS
            and abs(float(frame.get("cy", 0.0)) - float(anchor.get("cy", 0.0)))
            <= _FROZEN_GEOMETRY_EPS
            and abs(float(frame.get("w", 0.0)) - float(anchor.get("w", 0.0)))
            <= _FROZEN_EXTENT_EPS
            and abs(float(frame.get("h", 0.0)) - float(anchor.get("h", 0.0)))
            <= _FROZEN_EXTENT_EPS
        ):
            run.append(frame)
        else:
            _close_run()
            run = [frame]
    _close_run()
    if frozen_frames:
        checks["frozen"] = IdentityCheck(
            "frozen",
            False,
            True,
            "; ".join(frozen_spans)
            + " -- one unmoving shape, not a person",
        )
    else:
        checks["frozen"] = IdentityCheck(
            "frozen",
            True,
            True,
            "no present frame sits frozen for over 3 s",
        )
    bad = {int(f.get("i", -1)) for f in whole} | frozen_frames
    n_pass = len(frames) - len(bad)
    fraction = n_pass / len(frames)
    if fraction >= _PERFORMER_IDENTITY_BAR:
        # A pass states its evidence, like every other identity
        # verdict: an empty reason on a pass is itself a defect.
        reason = (
            f"{n_pass} of {len(frames)} frames the tracker called "
            "the performer look like a person: "
            + "; ".join(
                f"{name}: {check.detail}"
                if check.checked
                else f"{name}: not checked -- {check.detail}"
                for name, check in checks.items()
            )
        )
        return IdentityAssessment(passed=True, reason=reason, checks=checks)
    failed_bits = [
        c.detail for c in checks.values() if c.checked and not c.passed
    ]
    reason = (
        f"only {n_pass} of {len(frames)} frames the tracker called "
        "the performer look like a person"
    )
    if failed_bits:
        reason += ": " + "; ".join(failed_bits)
    return IdentityAssessment(passed=False, reason=reason, checks=checks)
