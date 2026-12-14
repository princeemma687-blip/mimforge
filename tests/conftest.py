"""Mimforge v2 test configuration: make the src-layout package
importable without an install step."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
