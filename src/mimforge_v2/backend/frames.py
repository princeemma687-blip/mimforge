"""Video frame sampling for the analysis station (opencv, bounded)."""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path

import cv2


def video_sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def video_info(path) -> dict:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"cannot open video: {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    count = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    info = {
        "duration_s": round(count / fps, 2) if fps else 0.0,
        "fps": round(fps, 2),
        "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
        "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
        "frame_count": int(count),
    }
    cap.release()
    return info


def sample_frames(path, max_frames=12, max_width=640):
    """Evenly spaced JPEG frames as (timestamp_s, base64) pairs."""
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"cannot open video: {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if count <= 0:
        cap.release()
        raise ValueError("video has no frames")
    targets = [int(count * (i + 0.5) / max_frames) for i in range(max_frames)]
    frames = []
    for idx in targets:
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        h, w = frame.shape[:2]
        if w > max_width:
            frame = cv2.resize(frame, (max_width, int(h * max_width / w)))
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 78])
        if not ok:
            continue
        frames.append((round(idx / fps, 2), base64.b64encode(buf.tobytes()).decode()))
    cap.release()
    if not frames:
        raise ValueError("no frames could be sampled")
    return frames
