"""Mimforge v2 proof run: drives the APP's own backend through the real
Muse stations. Every artifact here is app-produced.

Usage: proof_run.py <video> <project-title> <proof-out-dir>
Creates a throwaway Firebase user, runs analyse -> approve -> build ->
export, writes provenance, deletes the throwaway user.
"""
import json
import os
import secrets
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mimforge_v2.backend.auth import FirebaseAuth
from mimforge_v2.backend.builder import Builder
from mimforge_v2.backend.models import Project
from mimforge_v2.backend.runlog import RunLog
from mimforge_v2.backend.stations import Stations
from mimforge_v2.backend.store import Store


def main():
    video, title, out_dir = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    out_dir.mkdir(parents=True, exist_ok=True)
    runlog = RunLog(str(out_dir / "app-run.log"))
    auth = FirebaseAuth()
    email = f"mimforge-proof-{secrets.token_hex(4)}@example.com"
    password = secrets.token_urlsafe(18)
    timings = {}
    t0 = time.time()
    auth.sign_up(email, password)
    runlog.log("throwaway_user_created", email=email)
    print(f"[proof] throwaway user {email}")
    deleted = False
    try:
        store = Store()
        stations = Stations(auth, runlog=runlog)
        status, _ = stations.health()
        print(f"[proof] worker health {status}")
        builder = Builder(stations, store, runlog=runlog,
                          progress=lambda s, d: print(f"[proof] stage {s}: {d}"))
        project = Project(title=title, video_path=video)
        store.save(project)
        t = time.time()
        builder.analyse(project)
        timings["analyse_s"] = round(time.time() - t, 1)
        print(f"[proof] task={project.task_name!r} steps={len(project.steps)} cannot={project.cannot_identify!r}")
        for s in project.steps:
            print(f"  step: {s.title} | effect: {s.cause_effect}")
            s.status = "approved"
        store.save(project)
        t = time.time()
        fitted = builder.build(project)
        timings["build_s"] = round(time.time() - t, 1)
        print(f"[proof] robot={project.robot.name if project.robot else None} source={project.robot.source if project.robot else '-'} rating={project.rating}")
        print(f"[proof] fitted candidates: {[f.title for f in fitted]}")
        t = time.time()
        exports = builder.export(project, out_dir / "exports")
        timings["export_s"] = round(time.time() - t, 1)
        print(f"[proof] exports: {exports}")
        # copy app artifacts into proof dir with provenance
        (out_dir / "blueprint.html").write_text(project.blueprint_html, encoding="utf-8")
        (out_dir / "project.json").write_text(project.to_json(), encoding="utf-8")
        prov = {
            "run_id": runlog.run_id,
            "video": video,
            "video_sha256": project.video_sha256,
            "project_id": project.id,
            "project_title": title,
            "task_name": project.task_name,
            "steps": [{"title": s.title, "effect": s.cause_effect, "label": s.label} for s in project.steps],
            "robot_name": project.robot.name if project.robot else None,
            "robot_source": project.robot.source if project.robot else None,
            "rating": project.rating,
            "rating_notes": project.rating_notes,
            "fitted_candidates": [f.title for f in fitted],
            "qnx_host_check": exports.get("qnx_host_check"),
            "timings_s": timings,
            "total_s": round(time.time() - t0, 1),
            "station_calls": [e for e in runlog.entries if e["event"] == "station_call"],
        }
        (out_dir / "PROVENANCE.json").write_text(json.dumps(prov, indent=1), encoding="utf-8")
        print(f"[proof] PROVENANCE written; project_id={project.id}")
        return project.id
    finally:
        try:
            auth.delete_account()
            deleted = True
            runlog.log("throwaway_user_deleted", email=email)
            print("[proof] throwaway user deleted")
        except Exception as exc:
            print(f"[proof] WARNING: throwaway user delete failed: {exc}")
        runlog.close()


if __name__ == "__main__":
    main()
