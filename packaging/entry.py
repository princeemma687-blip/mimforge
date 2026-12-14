"""Frozen entry point (PyInstaller runs this as a top-level script)."""
from mimforge_v2.app import main

if __name__ == "__main__":
    raise SystemExit(main())
