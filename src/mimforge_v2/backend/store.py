"""Local project storage (JSON per project + cached frames/thumbnails)."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from .models import Project


def data_dir() -> Path:
    env = os.environ.get("MIMFORGE_V2_HOME")
    if env:
        return Path(env)
    return Path.home() / ".local" / "share" / "mimforge-v2"


class Store:
    def __init__(self, root=None, library_root=None):
        self.root = Path(root) if root else data_dir() / "projects"
        self.root.mkdir(parents=True, exist_ok=True)
        # Library practicals live beside (never inside) the user
        # projects store: <data_dir>/library/<slug>/.
        self.library_root = Path(library_root) if library_root else self.root.parent / "library"
        self.library_root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------ library
    def library_dir(self, slug) -> Path:
        d = self.library_root / slug
        d.mkdir(parents=True, exist_ok=True)
        return d

    def seed_library(self):
        from .library import seed_library
        return seed_library(self.library_root)

    def list_library(self):
        from .library import list_library
        return list_library(self.library_root)

    def load_library(self, slug) -> Project:
        from .library import load_library_project
        return load_library_project(self.library_root, slug)

    def project_dir(self, project_id) -> Path:
        d = self.root / project_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def save(self, project: Project):
        import time
        project.updated_at = time.time()
        (self.project_dir(project.id) / "project.json").write_text(project.to_json(), encoding="utf-8")

    def load(self, project_id) -> Project:
        return Project.from_json((self.root / project_id / "project.json").read_text(encoding="utf-8"))

    @staticmethod
    def visible_to(project: Project, owner_email: str) -> bool:
        """Account gating for project listings.

        A project stamped with an account is visible only to that
        account. Guest projects (owner_email == "", including legacy
        project files written before ownership existed, which load
        with the "" default) are unclaimed local drafts: visible
        signed in or out, so existing drafts never vanish. Signed
        out (owner_email == "") therefore shows guest projects only.
        """
        return not project.owner_email or project.owner_email == owner_email

    def list_projects(self, owner_email=None):
        """All projects, or only those visible to `owner_email`
        ("" = signed out). owner_email=None lists everything
        (tooling/tests); the app always passes the current account."""
        out = []
        for d in sorted(self.root.iterdir()):
            f = d / "project.json"
            if f.is_file():
                try:
                    out.append(Project.from_json(f.read_text(encoding="utf-8")))
                except Exception:
                    continue
        if owner_email is not None:
            out = [p for p in out if self.visible_to(p, owner_email)]
        out.sort(key=lambda p: p.updated_at, reverse=True)
        return out

    def save_frames(self, project_id, frames):
        d = self.project_dir(project_id)
        (d / "frames.json").write_text(json.dumps(
            [{"t": t, "jpeg_b64": b} for t, b in frames]), encoding="utf-8")
        thumbs = []
        for i, (t, b64) in enumerate(frames):
            p = d / f"frame_{i:02d}.jpg"
            p.write_bytes(base64.b64decode(b64))
            thumbs.append(str(p))
        return thumbs

    def load_frames(self, project_id):
        f = self.root / project_id / "frames.json"
        if not f.is_file():
            return []
        return [(float(x["t"]), x["jpeg_b64"]) for x in json.loads(f.read_text(encoding="utf-8"))]
