"""Bundled Library practicals: ready-made, app-produced projects that
work fully offline (robot simulation + blueprint + QNX package).

The practical data ships inside the app bundle at ``bundled/library/``
(see tools/package_library.py, which assembles it from genuine proof
runs through the app's own stations). On first run — or whenever the
bundled manifest version changes — the practicals are seeded into the
user data dir at ``<data_dir>/library/<slug>/``, deliberately OUTSIDE
the user-projects store so account gating on project listing can never
hide them and they are never counted as user drafts.

Every practical folder holds:
  project.json   full Project model (robot spec + motions; the
                 blueprint HTML itself lives in blueprint.html, not
                 duplicated inside the JSON)
  blueprint.html app-generated engineering blueprint (self-contained,
                 embeds the 3D action render)
  qnx-package/   app-generated QNX control package
  frames.json    video thumbnails (base64) for step cards; frame_*.jpg materialized at seed time
  PROVENANCE.json station-run provenance of the app run that produced it
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from .models import Project
from .resources import resource_path

MANIFEST_NAME = "manifest.json"
VERSION_FILE = ".seeded-version"


def bundled_library_dir() -> Path:
    """Where the shipped practical data lives (source tree or frozen)."""
    return resource_path("bundled", "library")


def load_manifest(bundled=None) -> dict:
    bundled = Path(bundled) if bundled else bundled_library_dir()
    f = bundled / MANIFEST_NAME
    if not f.is_file():
        return {"version": 0, "practicals": []}
    return json.loads(f.read_text(encoding="utf-8"))


def _patch_project_json(src: Path, dest_dir: Path) -> None:
    """Copy project.json into dest_dir, pointing its export paths at the
    seeded copies and clearing the build-machine video path (the source
    video is named in PROVENANCE.json / exports['source_video'])."""
    data = json.loads(src.read_text(encoding="utf-8"))
    exports = dict(data.get("exports") or {})
    exports["blueprint"] = str(dest_dir / "blueprint.html")
    exports["qnx_package"] = str(dest_dir / "qnx-package")
    data["exports"] = exports
    data["video_path"] = ""
    # blueprint_html is intentionally not duplicated in the bundled JSON;
    # blueprint.html beside it is the app-generated artifact.
    data["blueprint_html"] = ""
    (dest_dir / "project.json").write_text(json.dumps(data, indent=1), encoding="utf-8")


def seed_library(library_root, bundled=None) -> list:
    """Seed bundled practicals into library_root. Idempotent: a slug
    whose seeded version matches the manifest is left untouched.
    Returns the slugs (re)seeded by this call."""
    library_root = Path(library_root)
    bundled = Path(bundled) if bundled else bundled_library_dir()
    manifest = load_manifest(bundled)
    version = str(manifest.get("version", 0))
    seeded = []
    library_root.mkdir(parents=True, exist_ok=True)
    for entry in manifest.get("practicals", []):
        slug = entry["slug"]
        src = bundled / slug
        if not (src / "project.json").is_file():
            continue
        dest = library_root / slug
        stamp = dest / VERSION_FILE
        if stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == version \
                and (dest / "project.json").is_file() and (dest / "blueprint.html").is_file():
            continue
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        _patch_project_json(src / "project.json", dest)
        for name in ("blueprint.html", "PROVENANCE.json"):
            if (src / name).is_file():
                shutil.copy2(src / name, dest / name)
        # Thumbnails ship as base64 in frames.json (the repo push path is
        # UTF-8 only); materialize frame_*.jpg files for the UI at seed time.
        frames_file = src / "frames.json"
        if frames_file.is_file():
            shutil.copy2(frames_file, dest / "frames.json")
            try:
                import base64 as _b64
                for i, fr in enumerate(json.loads(
                        frames_file.read_text(encoding="utf-8"))):
                    (dest / f"frame_{i:02d}.jpg").write_bytes(
                        _b64.b64decode(fr["jpeg_b64"]))
            except Exception:
                pass
        for frame in sorted(src.glob("frame_*.jpg")):
            shutil.copy2(frame, dest / frame.name)
        pkg = src / "qnx-package"
        if pkg.is_dir():
            shutil.copytree(pkg, dest / "qnx-package")
        stamp.write_text(version, encoding="utf-8")
        seeded.append(slug)
    # keep a copy of the manifest beside the seeded practicals so
    # listing order/metadata survives without the bundle
    if manifest.get("practicals"):
        (library_root / MANIFEST_NAME).write_text(
            json.dumps(manifest, indent=1), encoding="utf-8")
    return seeded


def list_library(library_root) -> list:
    """[(slug, Project)] for seeded practicals, in manifest order."""
    library_root = Path(library_root)
    manifest_file = library_root / MANIFEST_NAME
    order = []
    if manifest_file.is_file():
        try:
            order = [e["slug"] for e in json.loads(
                manifest_file.read_text(encoding="utf-8")).get("practicals", [])]
        except Exception:
            order = []
    found = {}
    if library_root.is_dir():
        for d in sorted(library_root.iterdir()):
            f = d / "project.json"
            if d.is_dir() and f.is_file():
                try:
                    found[d.name] = Project.from_json(f.read_text(encoding="utf-8"))
                except Exception:
                    continue
    out = [(s, found[s]) for s in order if s in found]
    out += [(s, p) for s, p in sorted(found.items()) if s not in order]
    return out


def load_library_project(library_root, slug) -> Project:
    f = Path(library_root) / slug / "project.json"
    return Project.from_json(f.read_text(encoding="utf-8"))
