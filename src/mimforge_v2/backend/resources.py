"""Resource lookup that works from source and from the frozen bundle."""
from __future__ import annotations

import sys
from pathlib import Path


def resource_path(*parts) -> Path:
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass).joinpath(*parts))
    here = Path(__file__).resolve()
    candidates.append(here.parents[3].joinpath(*parts))       # repo root (dev)
    candidates.append(here.parents[2].joinpath(*parts))       # package parent
    candidates.append(Path.cwd().joinpath(*parts))
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]
