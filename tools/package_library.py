"""Assemble bundled/library/ from genuine app proof runs.

Each practical is copied from a proof-run folder produced by the app
itself through its real stations (tools/proof_run.py): project.json,
the app-generated blueprint.html, the app-generated QNX package, the
app-saved video thumbnails, and PROVENANCE.json. Nothing here is
hand-written robot data; this script only repackages app output
(strips the blueprint HTML duplicated inside project.json, drops
compiled host-check binaries from the QNX package, and records the
source video name — absolute build-machine paths are patched at seed
time by backend/library.py).

Usage: package_library.py <slug>=<proof-run-dir> [...] [--version N]
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mimforge_v2.backend.models import Project  # noqa: E402

LIB = ROOT / "bundled" / "library"
DEFAULT_STORE = Path.home() / ".local" / "share" / "mimforge-v2" / "projects"
SKIP_QNX = {"host_robot_task_check"}  # compiled host binary, not source


def harvest_frames(run: Path, project_id: str, dest: Path) -> int:
    for cand in (run / "store-frames", DEFAULT_STORE / project_id):
        frames = sorted(cand.glob("frame_*.jpg")) if cand.is_dir() else []
        if frames:
            for f in frames:
                shutil.copy2(f, dest / f.name)
            return len(frames)
    return 0


def package(slug: str, run: Path) -> dict:
    prov = json.loads((run / "PROVENANCE.json").read_text(encoding="utf-8"))
    project = Project.from_json((run / "project.json").read_text(encoding="utf-8"))
    assert project.robot and project.robot.motions, f"{slug}: no robot/motions"
    bp_src = run / "exports" / "blueprint.html"
    assert bp_src.is_file() and bp_src.stat().st_size > 5000, f"{slug}: blueprint missing/small"
    pkg_src = run / "exports" / "qnx-package"
    assert (pkg_src / "ROBOT_SPEC.md").is_file(), f"{slug}: qnx package missing"

    dest = LIB / slug
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)

    data = json.loads((run / "project.json").read_text(encoding="utf-8"))
    data["blueprint_html"] = ""  # blueprint.html beside it is the artifact
    exports = dict(data.get("exports") or {})
    exports["source_video"] = Path(prov["video"]).name
    exports["source_run"] = run.name
    data["exports"] = exports
    (dest / "project.json").write_text(json.dumps(data, indent=1), encoding="utf-8")

    shutil.copy2(bp_src, dest / "blueprint.html")
    shutil.copy2(run / "PROVENANCE.json", dest / "PROVENANCE.json")
    shutil.copytree(pkg_src, dest / "qnx-package",
                    ignore=lambda _d, names: [n for n in names if n in SKIP_QNX])
    n_frames = harvest_frames(run, project.id, dest)
    size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file())
    print(f"{slug}: run={run.name} task={project.task_name!r} robot={project.robot.name} "
          f"rating={project.rating} motions={len(project.robot.motions)} "
          f"frames={n_frames} bytes={size}")
    return {
        "slug": slug, "title": project.title, "task": project.task_name,
        "robot": project.robot.name, "rating": project.rating,
        "source_run": run.name, "source_video": Path(prov["video"]).name,
        "run_id": prov.get("run_id"), "bytes": size,
    }


def main():
    version = 1
    pairs = []
    for arg in sys.argv[1:]:
        if arg.startswith("--version="):
            version = int(arg.split("=")[1])
        else:
            slug, run = arg.split("=", 1)
            pairs.append((slug, Path(run)))
    LIB.mkdir(parents=True, exist_ok=True)
    entries = [package(slug, run) for slug, run in pairs]
    manifest = {"version": version, "practicals": entries}
    (LIB / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    total = sum(e["bytes"] for e in entries)
    print(f"manifest v{version}: {len(entries)} practicals, {total} bytes total")


if __name__ == "__main__":
    main()
