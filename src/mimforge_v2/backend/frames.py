"""Video frame sampling for the analysis station (opencv, bounded)."""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path

import cv2

VIDEO_OPEN_MSG = ("Mimforge couldn't open that video file. Try picking it "
                  "again, or choose a different video (MP4 works best).")
VIDEO_EMPTY_MSG = ("That video file seems empty or damaged — Mimforge "
                   "couldn't read any frames from it. Try a different "
                   "video (MP4 works best).")


class VideoError(RuntimeError):
    """A video could not be read. `friendly` is shown to the user;
    `detail` (with the path) goes to the run log only."""

    def __init__(self, friendly, detail=""):
        super().__init__(friendly)
        self.friendly = friendly
        self.detail = detail


def normalize_video_path(path) -> str:
    """Turn a QML file-URL leftover into a real OS path.

    QML hands over selectedFile.toString() minus "file://", which on
    Windows yields "/C:/Users/..." (leading slash before the drive
    letter) and percent-escapes spaces. OpenCV cannot open that, and
    Path("/C:/...").as_uri() raises ValueError on Windows. Normalize
    every shape the picker, drag-drop, or an older saved project can
    carry: "file:///C:/...", "file://C:/...", "/C:/...",
    "C:/..." / "C:\\...", UNC "\\\\server\\share\\...", POSIX
    "/home/...", and percent-escaped variants of each.
    """
    from urllib.parse import unquote
    p = unquote(str(path or "")).strip().strip('"')
    if p.lower().startswith("file:"):
        p = p[len("file:"):]
        # "file:///C:/x" -> "///C:/x"; "file://server/share" is a UNC
        # path and keeps its double slash; "file:/C:/x" -> "/C:/x".
        if p.startswith("///"):
            p = p[2:]
        elif p.startswith("//"):
            rest = p[2:]
            if len(rest) >= 2 and rest[1] == ":":
                p = rest  # "file://C:/x" -> "C:/x"
            # else: UNC "//server/share" stays as-is
    if len(p) >= 3 and p[0] == "/" and p[1].isalpha() and p[2] == ":":
        p = p[1:]
    return p


def video_file_uri(path) -> str:
    """A file:// URI for a video path, safe on every platform.

    Never raises: Windows drive paths (including a stored "/C:/..."
    from an older build) become "file:///C:/...", UNC paths keep
    their host, POSIX absolutes become "file:///home/...", and a
    relative path is resolved against the working directory.
    Path(...).as_uri() is avoided for drive paths because it raises
    ValueError on Windows for "/C:/..." and for relative paths.
    """
    from urllib.parse import quote
    p = normalize_video_path(path)
    if not p:
        return ""
    if len(p) >= 2 and p[1] == ":" and p[0].isalpha():
        return "file:///" + quote(p.replace("\\", "/"), safe="/:")
    if p.startswith("\\\\") or p.startswith("//"):
        return "file:" + quote(p.replace("\\", "/"), safe="/")
    if p.startswith("/"):
        return "file://" + quote(p, safe="/")
    try:
        return Path(p).resolve().as_uri()
    except (ValueError, OSError):
        return ""

def video_sha256(path) -> str:
    path = normalize_video_path(path)
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def video_info(path) -> dict:
    path = normalize_video_path(path)
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise VideoError(VIDEO_OPEN_MSG, detail=f"cannot open video: {path}")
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
    path = normalize_video_path(path)
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise VideoError(VIDEO_OPEN_MSG, detail=f"cannot open video: {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if count <= 0:
        cap.release()
        raise VideoError(VIDEO_EMPTY_MSG, detail=f"video has no frames: {path}")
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
        raise VideoError(VIDEO_EMPTY_MSG, detail=f"no frames could be sampled: {path}")
    return frames
