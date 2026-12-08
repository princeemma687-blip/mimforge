"""Click-prompted segmentation tracking (plan Phase 2, hard cases).

The colour tracker (``perception.track_object``) finds an object by
its colour band. Some real footage defeats that completely: an
object whose colour matches the background behind it is invisible
to any colour band, however carefully tuned. This module is the
second tracker for exactly those cases. The teacher clicks the
object once, on the first frame; SAM 2.1 (Meta's Segment Anything
Model 2.1, hiera-tiny) segments it, and the mask is followed from
frame to frame, each new frame prompted with points sampled
inside the previous frame's mask. The output is the same
``TrackResult`` the colour tracker returns, so everything
downstream -- periodic analysis, the demonstration record,
verification -- is unchanged.

Runtime, honestly stated:

- Inference is ONNX Runtime on the CPU (no torch): an image
  encoder run once per examined frame plus a small prompt/mask
  decoder per prompt. The ONNX export used is the ``cstr``
  conversion of Meta's checkpoint -- a format conversion only, no
  weights retrained -- redistributed under the same Apache-2.0
  licence as the original model (see docs/SBOM.md).
- The two model files (~130 MB together) are NOT bundled with the
  app. They download once, on first use, into the app's data
  folder, are verified against the publisher's SHA-256 hashes,
  and work offline from then on. A file that fails verification
  is deleted and reported in plain words, never used.
- This is the image model applied per examined frame with prompt
  chaining, not SAM 2's video-memory predictor; on slow hardware
  the frame stride is what keeps a long clip practical. Since
  Stage D (2026-12-07) SAM runs only on KEYFRAMES (every 10th
  examined frame by default) and the mask is carried between
  keyframes by optical flow: the per-frame loop cost 39.3 minutes
  for one 70 s clip at stride 5 (~5-10 s/frame), the keyframed
  loop 8.3 minutes on the same clip (measured -- see the project
  progress log). A run that would still pass a 20-minute
  ceiling refuses honestly instead of hanging the import.
- Measured limit (2026-11-26, proving clip in the test suite):
  the model returns a mask in every examined frame of footage
  the colour tracker cannot run on at all, but the chained
  prompt does not hold a small object that hangs from a long
  thin structure for a whole clip -- it migrates onto the
  structure. Treat this tracker's output as a found-object
  track, not a measurement, until a stronger propagation
  (the video-memory predictor) replaces the chaining.
"""

from __future__ import annotations

import hashlib
import os
import time
import urllib.request
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .perception import (
    EngineUnavailable,
    PerformerTrack,
    TrackResult,
    assemble_performer_track,
    iter_frames,
    probe_video,
)

__all__ = [
    "PERFORMER_PROBE_POINTS",
    "SamError",
    "SamSegmenter",
    "ensure_weights",
    "mask_geometry",
    "person_score",
    "track_performer",
    "track_with_click",
    "weights_dir",
    "weights_present",
]

MODEL_FOLDER = "sam2.1-hiera-tiny"

# The publisher's file table (cstr/sam2.1-hiera-tiny-ONNX on
# Hugging Face, Apache-2.0): name -> (download URL, size, SHA-256).
# A downloaded file is trusted only when both checks pass.
_WEIGHT_FILES = {
    "encoder.onnx": (
        "https://huggingface.co/cstr/sam2.1-hiera-tiny-ONNX"
        "/resolve/main/encoder.onnx",
        109_473_919,
        "4fda6e68561e27808cedffa8689749a622bba5f11ba66f4ca4e3a8a9f6360db5",
    ),
    "decoder.onnx": (
        "https://huggingface.co/cstr/sam2.1-hiera-tiny-ONNX"
        "/resolve/main/decoder.onnx",
        20_655_795,
        "0ae944e08e55814c19afa4d143ef07b1a3dbad2decd77c15ec3ab220b9f57247",
    ),
}

_TOTAL_WEIGHT_BYTES = sum(spec[1] for spec in _WEIGHT_FILES.values())

# SAM 2's image normalisation (the export's documented contract).
_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
_INPUT_SIZE = 1024

ProgressFn = Callable[[float, str], None]


class SamError(Exception):
    """A click-tracker failure, in plain words safe to show."""


# ------------------------------------------------------------- weights


def weights_dir(base: str | Path | None = None) -> Path:
    """Where the model files live. Resolution goes through the
    Resource Layer (Stage 0): ``MIMFORGE_SAM_DIR`` when set, an
    explicit ``base`` next, then the BUNDLED copy inside the app,
    then the per-user ``Mimforge`` folder (where the first-run /
    repair download writes)."""
    override = os.environ.get("MIMFORGE_SAM_DIR")
    if override:
        return Path(override)
    if base is not None:
        return Path(base) / "models" / MODEL_FOLDER
    from . import resources

    resolved = resources.sam_weights_dir()
    if resolved is not None:
        return resolved
    return resources.sam_weights_repair_dir()


def _file_ok(path: Path, size: int, sha256: str) -> bool:
    try:
        if path.stat().st_size != size:
            return False
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        return digest.hexdigest() == sha256
    except OSError:
        return False


def weights_present(folder: str | Path | None = None) -> bool:
    """True only when both model files are present AND verify."""
    folder = Path(folder) if folder is not None else weights_dir()
    return all(
        _file_ok(folder / name, size, sha256)
        for name, (_url, size, sha256) in _WEIGHT_FILES.items()
    )


def _download(url: str, dest: Path, progress: ProgressFn | None, base_done: int) -> None:
    """Stream one file to ``dest``, reporting overall progress."""
    request = urllib.request.Request(
        url, headers={"User-Agent": "mimforge-sam-tracker"}
    )
    done = base_done
    with urllib.request.urlopen(request, timeout=60) as response:
        with dest.open("wb") as out:
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(
                        min(1.0, done / _TOTAL_WEIGHT_BYTES),
                        "DOWNLOADING THE CLICK-TRACKING MODEL — "
                        f"{done / 1e6:.0f} OF {_TOTAL_WEIGHT_BYTES / 1e6:.0f} MB",
                    )


def ensure_weights(
    folder: str | Path | None = None,
    progress: ProgressFn | None = None,
    downloader: Callable[[str, Path, ProgressFn | None, int], None] | None = None,
) -> Path:
    """Make sure verified model files exist, downloading the
    missing ones once. Returns the folder. Any failure is a
    ``SamError`` in plain words; an unverified file is removed,
    never kept."""
    folder = Path(folder) if folder is not None else weights_dir()
    fetch = downloader or _download
    done = 0
    for name, (url, size, sha256) in _WEIGHT_FILES.items():
        target = folder / name
        if _file_ok(target, size, sha256):
            done += size
            continue
        try:
            folder.mkdir(parents=True, exist_ok=True)
            partial = folder / (name + ".part")
            fetch(url, partial, progress, done)
            if not _file_ok(partial, size, sha256):
                partial.unlink(missing_ok=True)
                raise SamError(
                    "The downloaded model file did not check out — "
                    "it was removed. Try the download again."
                )
            partial.replace(target)
        except SamError:
            raise
        except Exception as exc:
            raise SamError(
                "The click-tracking model could not be downloaded — "
                "check the network connection and try again."
            ) from exc
        done += size
    return folder


# ------------------------------------------------------------ segmenter


class SamSegmenter:
    """One loaded SAM 2.1 (encoder + decoder ONNX sessions).

    Sessions are created lazily on first use and can be injected
    (``session_factory``) so tests exercise the pre/post-processing
    without the real model files.
    """

    def __init__(
        self,
        folder: str | Path | None = None,
        session_factory: Callable[[Path, Path], tuple] | None = None,
    ) -> None:
        self._folder = Path(folder) if folder is not None else weights_dir()
        self._session_factory = session_factory
        self._encoder = None
        self._decoder = None

    def _load(self) -> None:
        if self._encoder is not None:
            return
        if self._session_factory is not None:
            self._encoder, self._decoder = self._session_factory(
                self._folder / "encoder.onnx", self._folder / "decoder.onnx"
            )
            return
        if not weights_present(self._folder):
            raise SamError(
                "The click-tracking model is not on this computer yet."
            )
        try:
            import onnxruntime as ort
        except ImportError as exc:  # pragma: no cover - environment guard
            raise EngineUnavailable(
                "ONNX Runtime is required for click tracking"
            ) from exc
        options = ort.SessionOptions()
        options.log_severity_level = 3  # keep the console clean
        try:
            self._encoder = ort.InferenceSession(
                str(self._folder / "encoder.onnx"),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
            self._decoder = ort.InferenceSession(
                str(self._folder / "decoder.onnx"),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
        except Exception as exc:
            raise SamError(
                "The click-tracking model could not be loaded on "
                "this computer."
            ) from exc

    # ------------------------------------------------------------ frames

    @staticmethod
    def _prepare(frame_bgr: np.ndarray) -> np.ndarray:
        """BGR frame -> the encoder's input tensor: RGB stretched
        to 1024x1024, scaled to [0, 1], normalised as documented
        for this export."""
        import cv2

        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        resized = cv2.resize(
            rgb, (_INPUT_SIZE, _INPUT_SIZE), interpolation=cv2.INTER_LINEAR
        )
        tensor = resized.astype(np.float32) / 255.0
        tensor = (tensor - _MEAN) / _STD
        return np.ascontiguousarray(tensor.transpose(2, 0, 1)[None])

    def segment(
        self, frame_bgr: np.ndarray, point_xy: tuple[float, float]
    ) -> np.ndarray:
        """Segment the object at ``point_xy`` (frame pixels) in one
        frame. Returns a uint8 0/1 mask at the frame's own size;
        an all-zero mask when the model finds nothing there."""
        return self.segment_points(frame_bgr, [point_xy])

    def segment_points(
        self,
        frame_bgr: np.ndarray,
        points: list[tuple[float, float]],
    ) -> np.ndarray:
        """Segment the object named by one or more positive points.

        Several points sampled inside the previously found mask
        name the object far more strongly than a single point can:
        with one point the model also offers the structures the
        object hangs from, and a chained single prompt can wander
        onto them."""
        self._load()
        height, width = frame_bgr.shape[:2]
        encoded = self._encoder.run(
            None, {"image": self._prepare(frame_bgr)}
        )
        feeds = {
            "image_embed": encoded[0],
            "high_res_0": encoded[1],
            "high_res_1": encoded[2],
        }
        return self.segment_encoded(feeds, points, width, height)

    def encode_image(self, frame_bgr: np.ndarray) -> dict:
        """Run the image encoder ONCE for a frame and return the
        decoder feeds. Probing one frame at several prompt points
        (photo analysis, performer acquisition) reuses this instead
        of re-encoding per prompt -- the encoder is the expensive
        half of the model."""
        self._load()
        encoded = self._encoder.run(
            None, {"image": self._prepare(frame_bgr)}
        )
        return {
            "image_embed": encoded[0],
            "high_res_0": encoded[1],
            "high_res_1": encoded[2],
        }

    def segment_probes(
        self,
        frame_bgr: np.ndarray,
        probes: list[list[tuple[float, float]]],
    ) -> list[np.ndarray]:
        """Segment several prompt sets on ONE frame, encoding the
        image once. Each entry of ``probes`` is a point list for
        one decode (a single click, or several points naming one
        object together). Returns one mask per probe set, in
        order."""
        height, width = frame_bgr.shape[:2]
        feeds = self.encode_image(frame_bgr)
        return [
            self.segment_encoded(feeds, points, width, height)
            for points in probes
        ]

    def segment_encoded(
        self,
        feeds: dict,
        points: list[tuple[float, float]],
        width: int,
        height: int,
    ) -> np.ndarray:
        """Run the decoder for pre-computed encoder features (the
        split the tracking loop uses when it encodes once and the
        tests use to drive the decoder contract directly). The
        first point is the anchor for the mask choice below."""
        import cv2

        coords = np.array(
            [
                [
                    [
                        float(px) * _INPUT_SIZE / max(width, 1),
                        float(py) * _INPUT_SIZE / max(height, 1),
                    ]
                    for px, py in points
                ]
            ],
            dtype=np.float32,
        )
        outputs = self._decoder.run(
            None,
            {
                **feeds,
                "point_coords": coords,
                "point_labels": np.array(
                    [[1] * len(points)], dtype=np.int64
                ),
            },
        )
        logits = outputs[0][0]  # [4, 256, 256]
        scores = outputs[1][0]  # [4]
        masks = [
            (
                cv2.resize(
                    logits[channel],
                    (width, height),
                    interpolation=cv2.INTER_LINEAR,
                )
                > 0.0
            )
            for channel in range(logits.shape[0])
        ]
        # Mask choice: the model's candidates are part/whole
        # alternatives (the object alone, the object on the
        # structure it hangs from, the whole background), and its
        # predicted-quality scores do not separate them reliably
        # -- on the proving clip the score rule picks the hanging
        # assembly, whose centre sits on the structure, and the
        # track is lost. The teacher clicked ONE object, so the
        # rule here is: among the candidates that contain the
        # anchor point, take the tightest. If none contains it
        # (not expected -- the model is prompted there), fall back
        # to the best predicted quality among the alternatives.
        anchor = points[0]
        click_x = min(max(int(round(anchor[0])), 0), width - 1)
        click_y = min(max(int(round(anchor[1])), 0), height - 1)
        containing = [
            (int(mask.sum()), channel)
            for channel, mask in enumerate(masks)
            if mask.any() and mask[click_y, click_x]
        ]
        if containing:
            index = min(containing)[1]
        elif logits.shape[0] >= 4:
            index = 1 + int(np.argmax(scores[1:4]))
        else:
            index = 0
        return masks[index].astype(np.uint8)


# ------------------------------------------- shared default segmenter
#
# Creating a SamSegmenter's ONNX sessions costs ~10 s (the
# baseline profile's session-bind figure), paid on the first
# segment call of each NEW instance. The track entry points below
# used to construct a fresh segmenter per call, so every import in
# one app run paid it again. When the caller does not inject a
# segmenter, a module-level instance is therefore shared, keyed
# by the resolved weights folder: repeated tracks in one process
# reuse the already-bound sessions. Injected segmenters (tests,
# the photo path) are untouched, and an explicit instance's own
# sessions were already lazy and reused across its calls.

_SHARED_SEGMENTERS: dict[str, "SamSegmenter"] = {}


def _shared_segmenter(folder: str | Path | None = None) -> "SamSegmenter":
    key = str((Path(folder) if folder is not None else weights_dir()).resolve())
    worker = _SHARED_SEGMENTERS.get(key)
    if worker is None:
        worker = SamSegmenter(folder)
        _SHARED_SEGMENTERS[key] = worker
    return worker


# -------------------------------------------------------------- tracking


def _mask_prompt_points(mask: np.ndarray) -> list[tuple[float, float]]:
    """Sample the next prompt points from a found mask: its centre
    (the anchor) plus the inset corners of its bounding box that
    fall inside the mask. A spread of points inside the object
    names it far more strongly than the centre alone, which is
    what keeps a chained prompt from wandering onto whatever the
    object is attached to."""
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return []
    cx, cy = float(xs.mean()), float(ys.mean())
    x0, x1 = float(xs.min()), float(xs.max())
    y0, y1 = float(ys.min()), float(ys.max())
    dx, dy = (x1 - x0) * 0.25, (y1 - y0) * 0.25
    candidates = [
        (cx, cy),
        (x0 + dx, y0 + dy),
        (x1 - dx, y0 + dy),
        (x0 + dx, y1 - dy),
        (x1 - dx, y1 - dy),
    ]
    points: list[tuple[float, float]] = []
    for px, py in candidates:
        ix, iy = int(round(px)), int(round(py))
        if (
            0 <= iy < mask.shape[0]
            and 0 <= ix < mask.shape[1]
            and mask[iy, ix]
        ):
            points.append((float(px), float(py)))
    return points or [(cx, cy)]


def _propagate_mask(
    prev_mask: np.ndarray, prev_grey: np.ndarray, grey: np.ndarray
) -> np.ndarray | None:
    """Carry a mask one frame forward with optical flow.

    Farneback flow is computed on half-scale greyscale frames
    (fast, and the mask is only needed for a centroid and the
    next prompt points, not for a measurement), the previous
    mask is warped by it, and the result is thresholded back to
    a binary mask at the frame's own size. None when the flow
    cannot be computed -- the caller treats that as a gap and
    re-acquires with SAM, never as a position."""
    import cv2

    try:
        small_prev = cv2.resize(
            prev_grey, None, fx=_FLOW_SCALE, fy=_FLOW_SCALE,
            interpolation=cv2.INTER_AREA,
        )
        small_cur = cv2.resize(
            grey, None, fx=_FLOW_SCALE, fy=_FLOW_SCALE,
            interpolation=cv2.INTER_AREA,
        )
        flow = cv2.calcOpticalFlowFarneback(
            small_prev, small_cur, None, 0.5, 3, 15, 3, 5, 1.2, 0
        )
        small_mask = cv2.resize(
            prev_mask.astype(np.float32),
            (small_prev.shape[1], small_prev.shape[0]),
            interpolation=cv2.INTER_AREA,
        )
        height, width = small_mask.shape
        xs, ys = np.meshgrid(
            np.arange(width, dtype=np.float32),
            np.arange(height, dtype=np.float32),
        )
        warped = cv2.remap(
            small_mask,
            xs - flow[..., 0],
            ys - flow[..., 1],
            interpolation=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0.0,
        )
        full = cv2.resize(
            warped,
            (prev_mask.shape[1], prev_mask.shape[0]),
            interpolation=cv2.INTER_LINEAR,
        )
        return (full > 0.5).astype(np.uint8)
    except Exception:
        return None


def _mask_colour_agrees(
    prev_mask: np.ndarray,
    prev_frame: np.ndarray,
    mask: np.ndarray,
    frame: np.ndarray,
    limit: float = 60.0,
) -> bool:
    """Does the propagated mask still sit on the same thing?

    Flow alone cannot tell when the object vanishes between
    keyframes: it would warp the old mask onto an empty frame and
    accept it. So a propagated mask is accepted only when the
    mean colour inside it on this frame still agrees with the
    mean colour inside the previous mask on the previous frame
    (the mask interior is the object itself, so its colour is
    stable while the object is there, and jumps when it is not).
    A false gap here is cheap -- the next frame re-acquires with
    SAM -- while a false accept would invent a position, so the
    check is deliberately biased toward the gap."""
    prev_px = prev_frame[prev_mask.astype(bool)]
    cur_px = frame[mask.astype(bool)]
    if prev_px.size == 0 or cur_px.size == 0:
        return False
    prev_mean = prev_px.reshape(-1, 3).mean(axis=0)
    cur_mean = cur_px.reshape(-1, 3).mean(axis=0)
    return float(np.linalg.norm(prev_mean - cur_mean)) <= limit


# Keyframe SAM (Stage D, 2026-12-07): the per-frame SAM loop cost
# 39.3 minutes for one 70 s clip at stride 5 (~5-10 s/frame) --
# unusable for an import. SAM now runs only on KEYFRAMES (every
# 10th examined frame by default -- measured on the same clip:
# every 5th took 20.1 min, every 10th 8.3 min, both at 100%
# coverage with the same identity verdict, so 10 is the default);
# between keyframes the mask is carried forward by optical flow,
# and each keyframe is prompted with points from the propagated
# mask, so the chain re-anchors on the model regularly instead
# of drifting. A propagated frame whose warped mask is too small
# is a gap, and the next frame re-acquires with SAM. The identity
# gate still runs on the finished track exactly as before --
# keyframing changes the cost, never the verdict.
_KEYFRAME_EVERY = 10
_FLOW_SCALE = 0.5
# A flow step is budgeted at 0.2 s until the first real one is
# timed; the estimate is then the measured time.
_FLOW_TIME_PLANNING_S = 0.2
# One import's click tracking refuses rather than runs past this
# long: 20 minutes. SAM on this machine is slow enough that an
# unbounded run would hang the import the teacher asked for --
# refusing honestly (with the estimate) beats a silent colour
# fallback, which is never substituted.
_TIME_BUDGET_S = 1200.0


def track_with_click(
    path: str | Path,
    point_xy: tuple[float, float],
    stride: int = 1,
    folder: str | Path | None = None,
    segmenter: SamSegmenter | None = None,
    progress: ProgressFn | None = None,
    min_pixels: int = 20,
    keyframe_every: int = _KEYFRAME_EVERY,
    time_budget_s: float | None = _TIME_BUDGET_S,
) -> TrackResult:
    """Track the clicked object through a video.

    Same contract as the colour tracker: frames where the object
    is not found become gaps, not failures. The first examined
    frame is prompted with the teacher's click; later frames are
    keyframed with SAM every ``keyframe_every`` examined frames
    (10 by default -- see the keyframe note above) and carried
    between keyframes by optical flow (see
    :func:`_propagate_mask`), each keyframe prompted with points
    sampled inside the current mask.

    ``time_budget_s`` is a ceiling on the whole run: after the
    first keyframe the total is estimated from the measured
    per-keyframe time, and the run refuses with a plain
    :class:`SamError` (naming the estimate) when it would run
    past the budget -- or when the elapsed time passes it
    mid-run. Pass None to disable the ceiling. The refusal is
    honest: the import reports that click tracking could not
    run, and no colour track is silently substituted in its
    place.

    A propagated frame is accepted only when the warped mask
    still sits on the same colours as the mask it came from
    (see :func:`_mask_colour_agrees`): flow alone would carry
    the old mask across a frame where the object has vanished,
    so a disagreement is a gap and the next frame re-acquires
    with SAM.
    """
    try:
        import cv2
    except ImportError as exc:  # pragma: no cover - environment guard
        raise EngineUnavailable(
            "OpenCV (opencv-python-headless) is required for tracking"
        ) from exc
    info = probe_video(path)
    worker = segmenter or _shared_segmenter(folder)
    total_hint = info.frame_count or 0
    keyframe_every = max(1, int(keyframe_every))
    times, xs, ys, areas = [], [], [], []
    gaps: list[tuple[int, int]] = []
    gap_start: int | None = None
    frames_total = 0
    prompt_points = [(float(point_xy[0]), float(point_xy[1]))]
    segment_points = getattr(worker, "segment_points", None)
    last_index = 0
    last_mask: np.ndarray | None = None
    last_grey: np.ndarray | None = None
    last_frame: np.ndarray | None = None
    since_keyframe = keyframe_every  # the first frame is a keyframe
    sam_seconds: list[float] = []
    flow_seconds: list[float] = []
    started = time.monotonic()
    examined_estimate = (
        max(1, total_hint // max(1, stride)) if total_hint else 0
    )

    def _check_budget() -> None:
        if time_budget_s is None:
            return
        if sam_seconds:
            # Project from the steady-state per-keyframe time:
            # the first call also pays the one-off session load
            # (~10 s), which the remaining calls never pay again,
            # so it is left out of the mean once a second call
            # has been timed.
            timed = sam_seconds[1:] if len(sam_seconds) >= 2 else sam_seconds
            n_keyframes = max(
                1,
                -(-examined_estimate // keyframe_every)
                if examined_estimate
                else 1,
            )
            flow_each = (
                float(np.mean(flow_seconds))
                if flow_seconds
                else _FLOW_TIME_PLANNING_S
            )
            estimate = float(np.mean(timed)) * n_keyframes
            if examined_estimate:
                estimate += flow_each * max(
                    0, examined_estimate - n_keyframes
                )
            if estimate > time_budget_s:
                raise SamError(
                    "Click tracking would take about "
                    f"{estimate / 60:.0f} minutes on this computer "
                    f"(over the {time_budget_s / 60:.0f}-minute limit "
                    "for one import) -- the model was not run."
                )
        if time.monotonic() - started > time_budget_s:
            raise SamError(
                "Click tracking ran past its "
                f"{time_budget_s / 60:.0f}-minute limit for one "
                "import and stopped -- the model was not run to "
                "the end."
            )

    for index, t, frame in iter_frames(path, stride=stride):
        last_index = index
        frames_total += 1
        is_keyframe = since_keyframe >= keyframe_every or last_mask is None
        mask: np.ndarray | None = None
        grey: np.ndarray | None = None
        try:
            if is_keyframe:
                _check_budget()
                sam_start = time.monotonic()
                if segment_points is not None:
                    mask = segment_points(frame, prompt_points)
                else:
                    mask = worker.segment(frame, prompt_points[0])
                sam_seconds.append(time.monotonic() - sam_start)
                # The next keyframe is keyframe_every examined
                # frames on: this one counts as the first of them.
                since_keyframe = 1
                _check_budget()
            else:
                grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                flow_start = time.monotonic()
                mask = _propagate_mask(last_mask, last_grey, grey)
                flow_seconds.append(time.monotonic() - flow_start)
                since_keyframe += 1
        except SamError:
            raise
        except Exception as exc:
            raise SamError(
                "The click-tracking model stopped on this video."
            ) from exc
        moments = cv2.moments(mask) if mask is not None else {"m00": 0}
        if (
            mask is not None
            and not is_keyframe
            and last_mask is not None
            and last_frame is not None
            and moments["m00"] >= min_pixels
            and not _mask_colour_agrees(last_mask, last_frame, mask, frame)
        ):
            # The warped mask no longer sits on the object (it
            # vanished between keyframes): a gap, not a position.
            mask = None
            moments = {"m00": 0}
        if mask is None or moments["m00"] < min_pixels:
            if gap_start is None:
                gap_start = index
            # A lost frame invalidates the propagated state: the
            # next examined frame re-acquires with SAM instead of
            # warping a stale mask further from the object.
            last_mask = None
            last_grey = None
            last_frame = None
            since_keyframe = keyframe_every
        else:
            if gap_start is not None:
                gaps.append((gap_start, index - stride))
                gap_start = None
            cx = moments["m10"] / moments["m00"]
            cy = moments["m01"] / moments["m00"]
            xs.append(cx)
            ys.append(cy)
            times.append(t)
            areas.append(float(moments["m00"]))
            prompt_points = _mask_prompt_points(mask) or prompt_points
            last_mask = mask
            if grey is None:
                grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            last_grey = grey
            last_frame = frame
        if progress is not None:
            examined = index + 1
            fraction = (
                min(1.0, examined / total_hint) if total_hint else 0.0
            )
            progress(
                fraction,
                f"CLICK TRACKING — {len(times)} FRAMES FOUND SO FAR",
            )
    if gap_start is not None:
        gaps.append((gap_start, last_index))
    return TrackResult(
        times=np.array(times),
        xs=np.array(xs),
        ys=np.array(ys),
        fps=info.fps,
        frames_total=frames_total,
        frames_tracked=len(times),
        gaps=gaps,
        width_px=int(info.width),
        height_px=int(info.height),
        areas_px=np.array(areas, dtype=float) if areas else None,
    )


# ------------------------------------------------------- performer track
#
# Dual tracking (Prince's order, 2026-12-03): alongside the action
# track, follow the human demonstrator as a SECOND, distinct track.
#
# Prompt strategy (designed here, measured on the proving clip --
# see the dual-tracking tests and the coordinator's progress log):
#
# 1. ACQUISITION probes the first examined frame two ways, with the
#    image encoded once: single points on a coarse grid, and
#    three-point VERTICAL COLUMN prompts (points at 30% / 50% /
#    70% of the frame height in one column). A standing figure is a
#    vertical extent; a single point on a person tends to return a
#    part (a shirt, a cap), while a column of points names the
#    whole figure. Every returned mask is scored for person-likeness
#    by :func:`person_score`; the best mask seeds the track.
# 2. FOLLOWING chains exactly like the click tracker: each later
#    frame is prompted with points sampled inside the previous
#    accepted mask.
# 3. VALIDATION: an accepted mask must stay person-plausible (area
#    and aspect in range, centroid within a continuity gate of the
#    prediction). A mask that fails is a miss, not a measurement.
#    After a loss longer than the bridge window, acquisition runs
#    again on the current frame (the performer may have stepped
#    back into view elsewhere).
#
# The per-frame measurements feed
# ``perception.assemble_performer_track``, so bridging, failed
# spans and the span-partition invariant are the action track's
# own rules, applied to this track separately.

#: Single-point acquisition probes, normalised (x, y).
PERFORMER_PROBE_POINTS: tuple[tuple[float, float], ...] = (
    (0.5, 0.5),
    (0.5, 0.3),
    (0.5, 0.7),
    (0.3, 0.5),
    (0.7, 0.5),
    (0.3, 0.3),
    (0.7, 0.3),
    (0.3, 0.7),
    (0.7, 0.7),
)

#: Columns for the vertical three-point prompts, normalised x.
_PERFORMER_COLUMNS = (0.3, 0.5, 0.7)
_PERFORMER_COLUMN_YS = (0.3, 0.5, 0.7)

_MIN_PERSON_AREA = 0.015  # fraction of the frame
_MAX_PERSON_AREA = 0.60
_MIN_PERSON_HEIGHT = 0.25  # fraction of the frame height


def mask_geometry(mask: np.ndarray) -> dict | None:
    """Normalised geometry of one mask, or None when it is empty:
    centroid (cx, cy), extent (w, h), bounding box and area
    fraction, all 0..1 of the frame size."""
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    height, width = mask.shape[:2]
    x0, x1 = float(xs.min()), float(xs.max())
    y0, y1 = float(ys.min()), float(ys.max())
    return {
        "cx": float(xs.mean()) / width,
        "cy": float(ys.mean()) / height,
        "w": (x1 - x0 + 1.0) / width,
        "h": (y1 - y0 + 1.0) / height,
        "x0": x0 / width,
        "y0": y0 / height,
        "x1": (x1 + 1.0) / width,
        "y1": (y1 + 1.0) / height,
        "area_fraction": float(mask.sum()) / float(width * height),
    }


def person_score(geometry: dict | None) -> float:
    """How person-like a mask's geometry is, as one score (0 = not
    a separable standing figure). A person mask is TALL (height at
    least its width, and at least a quarter of the frame height),
    SUBSTANTIAL but not the scene (1.5%..60% of the frame), and
    reasonably SOLID inside its bounding box. A mask whose box
    spans the full frame height edge-to-edge is scenery (a wall
    strip, a board), never a person, however tall it is. The score
    rewards area x tallness x solidity, so among the acquisition
    probes the whole figure beats a part of it and beats the
    furniture."""
    if geometry is None:
        return 0.0
    area = geometry["area_fraction"]
    if not (_MIN_PERSON_AREA <= area <= _MAX_PERSON_AREA):
        return 0.0
    if geometry["h"] < _MIN_PERSON_HEIGHT:
        return 0.0
    if geometry["y0"] <= 0.01 and geometry["y1"] >= 0.99:
        return 0.0  # a full-height strip of scenery
    if geometry["w"] >= 0.98 and geometry["h"] >= 0.95:
        return 0.0  # the whole frame is scenery, never a separable
        # person -- Stage D: whole-frame masks (w 0.99-1.00,
        # h 0.95-0.98) were accepted as the performer because their
        # pixel area stayed under the cap while their box spanned
        # the frame. No demonstrator ever is the entire frame.
    aspect = geometry["h"] / max(geometry["w"], 1e-6)
    if aspect < 0.9:
        return 0.0  # wider than tall: furniture, not a standing figure
    bbox_area = geometry["w"] * geometry["h"]
    fill = area / bbox_area if bbox_area > 0 else 0.0
    score = float(area * min(aspect, 2.5) * (0.5 + 0.5 * fill))
    # A standing demonstrator in a demonstration shot stands on the
    # floor: their box reaches the bottom of the frame, and their
    # centroid sits in the frame's lower half. A board or panel of
    # similar size floats mid-frame with its centroid high. Both
    # factors are needed on the proving clip: the board panel
    # otherwise out-scores the teacher's body at acquisition and
    # the chained prompt then holds the panel for seconds.
    if geometry["y1"] >= 0.90:
        score *= 2.0
    if geometry["cy"] < 0.40:
        score *= 0.6
    return score


def _probe_masks(worker, frame: np.ndarray) -> list[np.ndarray]:
    """All acquisition masks for one frame: the single-point grid
    plus the vertical column prompts, encoding the image once
    when the segmenter supports it."""
    height, width = frame.shape[:2]
    probes: list[list[tuple[float, float]]] = [
        [(fx * width, fy * height)] for fx, fy in PERFORMER_PROBE_POINTS
    ]
    for fx in _PERFORMER_COLUMNS:
        probes.append(
            [(fx * width, fy * height) for fy in _PERFORMER_COLUMN_YS]
        )
    segment_probes = getattr(worker, "segment_probes", None)
    if segment_probes is not None:
        return list(segment_probes(frame, probes))
    segment_points = getattr(worker, "segment_points", None)
    masks = []
    for points in probes:
        if segment_points is not None:
            masks.append(segment_points(frame, points))
        else:
            masks.append(worker.segment(frame, points[0]))
    return masks


def _acquire_person(worker, frame: np.ndarray) -> np.ndarray | None:
    """The best person-like mask on one frame, or None."""
    best_mask, best_score = None, 0.0
    for mask in _probe_masks(worker, frame):
        score = person_score(mask_geometry(mask))
        if score > best_score:
            best_mask, best_score = mask, score
    return best_mask


def track_performer(
    path: str | Path,
    stride: int = 1,
    folder: str | Path | None = None,
    segmenter: SamSegmenter | None = None,
    progress: ProgressFn | None = None,
    min_pixels: int = 200,
) -> PerformerTrack:
    """Track the human demonstrator through a video with SAM.

    Returns a :class:`~mimforge.perception.PerformerTrack` whose
    coverage and spans are computed for THIS track alone. Frames
    where no person-like mask can be separated are misses: brief
    losses are bridged (and marked), longer ones are failed spans
    with a plain reason -- the performer is never silently dropped
    and never invented.
    """
    info = probe_video(path)
    fps = info.fps or 30.0
    worker = segmenter or _shared_segmenter(folder)
    width, height = info.width, info.height
    max_bridge = max(
        2, int(round(1.5 * fps / max(1, stride)))
    )
    measured: dict[int, tuple[float, float, float, float, float]] = {}
    examined: list[int] = []
    prompt_points: list[tuple[float, float]] | None = None
    last_centroid: tuple[float, float] | None = None
    misses = 0
    total_hint = info.frame_count or 0
    for index, t, frame in iter_frames(path, stride=stride):
        examined.append(index)
        if not width:
            height, width = frame.shape[:2]
        try:
            if prompt_points is None or misses > max_bridge:
                mask = _acquire_person(worker, frame)
            else:
                segment_points = getattr(worker, "segment_points", None)
                if segment_points is not None:
                    mask = segment_points(frame, prompt_points)
                else:
                    mask = worker.segment(frame, prompt_points[0])
        except SamError:
            raise
        except Exception as exc:
            raise SamError(
                "The click-tracking model stopped on this video."
            ) from exc
        geometry = mask_geometry(mask) if mask is not None else None
        accepted = False
        if (
            geometry is not None
            and int(mask.sum()) >= min_pixels
            and person_score(geometry) > 0.0
        ):
            if last_centroid is None:
                accepted = True
            else:
                jump = float(
                    np.hypot(
                        geometry["cx"] - last_centroid[0],
                        geometry["cy"] - last_centroid[1],
                    )
                )
                # Continuity gate: a person cannot teleport. A mask
                # that jumps most of the frame is a different thing
                # the prompt wandered onto, not the performer.
                accepted = jump <= 0.35 * (1.0 + 0.3 * misses)
        if accepted:
            measured[index] = (
                float(t),
                geometry["cx"], geometry["cy"],
                geometry["w"], geometry["h"],
            )
            last_centroid = (geometry["cx"], geometry["cy"])
            prompt_points = _mask_prompt_points(mask) or prompt_points
            misses = 0
        else:
            misses += 1
        if progress is not None:
            fraction = (
                min(1.0, (index + 1) / total_hint) if total_hint else 0.0
            )
            progress(
                fraction,
                f"PERFORMER TRACKING — {len(measured)} FRAMES FOUND SO FAR",
            )
    return assemble_performer_track(
        measured, examined, fps, source="sam",
        max_bridge_frames=max_bridge,
    )
