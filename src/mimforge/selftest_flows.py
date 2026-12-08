"""Gate v2 real-flow probes (Stage 0, 2026-11-26).

The original frozen self-test proved the bundle could *import*
everything and *construct* the window. Run #7 still shipped two
dead features, because importing is not using: the video import
needed ffprobe (borrowed from the dev machine's PATH) and the
account surface needed a config file that only existed in the dev
tree. These probes close that gap: they run the app's REAL flows
-- probe a video, extract its audio, track an object, segment a
frame, load the speech model, read the account config -- using
ONLY resources resolved through the Resource Layer, with the OS
PATH scrubbed while they run, so nothing the host machine lends
the app can mask a missing bundle resource.

The sample clip is a generated self-test asset (a bright disc
swinging on a dark field, with a tone track). It proves the tools
work; it is never shown to users as proof of anything.

Each probe returns ``(name, ok, detail)``; the frozen self-test
fails (exit 1) when any probe fails. In a source checkout the
probes run only on request (``--self-test=flows``) and need the
packaging fetch step to have produced ``bundled/`` first.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# The colour prompt matching the generated sample clip's disc
# (pure red in BGR, drawn by setup/fetch_bundled_assets.py).
_SAMPLE_PROMPT = {
    "name": "self-test disc",
    "bgr_low": (0, 0, 200),
    "bgr_high": (80, 80, 255),
    "min_pixels": 20,
}


def _scrubbed_path() -> str:
    """A PATH with nothing on it that could lend the app a tool:
    empty on POSIX; on Windows only the system directory (the OS
    itself needs it to load DLLs -- it contains no ffmpeg)."""
    if os.name == "nt":
        return os.environ.get("SystemRoot", r"C:\Windows") + r"\System32"
    return ""


def run_flow_probes(require_bundled: bool = True) -> list[tuple[str, bool, str]]:
    """Run every probe; never raises. ``require_bundled`` (the
    frozen gate) additionally asserts each resource's source is
    the bundle itself, not a per-user or dev-override copy."""
    from . import resources

    results: list[tuple[str, bool, str]] = []

    def record(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))

    saved_path = os.environ.get("PATH", "")
    os.environ["PATH"] = _scrubbed_path()
    try:
        _run(results, resources, require_bundled)
    finally:
        os.environ["PATH"] = saved_path
    return results


def _check_source(
    results, name: str, path, require_bundled: bool
) -> bool:
    """Record the resolution probe for one resource."""
    if path is None:
        results.append((name, False, "resource did not resolve"))
        return False
    report = None
    from . import resources

    for entry in resources.describe_resolution().values():
        if entry["path"] == str(path):
            report = entry["source"]
            break
    if require_bundled and report != "bundled":
        results.append(
            (name, False, f"resolved from {report or 'unknown'}, not bundled")
        )
        return False
    results.append((name, True, f"{report}: {path}"))
    return True


def _occlusion_probe(clip, tmp: str, info) -> tuple[bool, str]:
    """The improved tracker's Gate v2 proof: paint over the sample
    clip's disc for ~0.5 s mid-clip (at its own tracked positions,
    so the occlusion is exact), re-track the painted copy, and
    require the loss to come back BRIDGED -- points present, marked
    bridged, and named in the coverage report. A tracker that drops
    the span silently, or invents it as measured, fails this probe.
    """
    import cv2

    from .perception import (
        ColourPrompt,
        coverage_report,
        iter_frames,
        track_object,
    )

    prompt = ColourPrompt(**_SAMPLE_PROMPT)
    base = track_object(clip, prompt, stride=1)
    if base.frames_tracked < 0.9 * base.frames_total:
        return (
            False,
            f"base track too weak ({base.frames_tracked}/{base.frames_total})",
        )
    centres = {
        int(round(t * base.fps)): (x, y)
        for t, x, y in zip(base.times, base.xs, base.ys)
    }
    total = base.frames_total
    lo, hi = int(0.40 * total), int(0.55 * total)
    out = Path(tmp) / "occluded.mp4"
    writer = cv2.VideoWriter(
        str(out),
        cv2.VideoWriter_fourcc(*"mp4v"),
        base.fps,
        (info.width, info.height),
    )
    if not writer.isOpened():
        return False, "could not write the occluded variant"
    for index, _t, frame in iter_frames(clip, stride=1):
        if lo <= index <= hi and index in centres:
            cx, cy = centres[index]
            cv2.circle(frame, (int(cx), int(cy)), 34, (24, 20, 16), -1)
        writer.write(frame)
    writer.release()
    track = track_object(out, prompt, stride=1)
    report = coverage_report(track)
    points = {
        int(round(t * track.fps)): bool(b)
        for t, b in zip(track.times, track.bridged)
    }
    mid = (lo + hi) // 2
    bridged_span = any(
        s["kind"] == "bridged" and s["start_frame"] <= mid <= s["end_frame"]
        for s in report["spans"]
    )
    ok = (
        bridged_span
        and points.get(mid) is True
        and report["frames_bridged"] > 0
        and track.coverage >= 0.95
    )
    return ok, (
        f"occluded frames {lo}-{hi}: coverage {track.coverage:.2f}, "
        f"bridged {report['frames_bridged']} frames, "
        f"mid-occlusion point marked bridged: {points.get(mid)}"
    )


def _run(results, resources, require_bundled: bool) -> None:
    # -- resolution: every registered resource, bundled-sourced.
    ffprobe = resources.ffprobe_path()
    ffmpeg = resources.ffmpeg_path()
    if not _check_source(results, "resolve ffprobe", ffprobe, require_bundled):
        return
    if not _check_source(results, "resolve ffmpeg", ffmpeg, require_bundled):
        return
    sam_dir = resources.sam_weights_dir()
    if not _check_source(results, "resolve SAM weights", sam_dir, require_bundled):
        return
    whisper_dir = resources.whisper_model_dir("base")
    if not _check_source(
        results, "resolve Whisper model", whisper_dir, require_bundled
    ):
        return
    config_path = resources.firebase_config_path()
    if not _check_source(
        results, "resolve Firebase config", config_path, require_bundled
    ):
        return
    clip = resources.sample_clip_path()
    if not _check_source(results, "resolve sample clip", clip, require_bundled):
        return

    # -- probe the sample clip with the bundled ffprobe.
    from .perception import ColourPrompt, probe_video, track_object

    try:
        info = probe_video(clip)
        ok = info.width > 0 and info.height > 0 and info.duration_s > 0
        results.append(
            (
                "probe sample clip",
                ok,
                f"{info.width}x{info.height} {info.duration_s:.1f}s "
                f"audio={info.has_audio}",
            )
        )
        if not info.has_audio:
            results.append(("probe sample clip", False, "clip has no audio"))
            return
    except Exception as exc:  # noqa: BLE001 - probe reports, never raises
        results.append(("probe sample clip", False, f"{type(exc).__name__}: {exc}"))
        return

    with tempfile.TemporaryDirectory(prefix="mimforge-flows-") as tmp:
        # -- extract its audio with the bundled ffmpeg.
        from .narration import extract_audio

        wav = Path(tmp) / "sample.wav"
        try:
            extract_audio(clip, wav)
            ok = wav.is_file() and wav.stat().st_size > 0
            results.append(("extract audio", ok, f"{wav.stat().st_size} bytes"))
            if not ok:
                return
        except Exception as exc:  # noqa: BLE001
            results.append(("extract audio", False, f"{type(exc).__name__}: {exc}"))
            return

        # -- colour-track a few frames of the swinging disc.
        try:
            track = track_object(clip, ColourPrompt(**_SAMPLE_PROMPT), stride=5)
            # Motion is part of the claim (retroactive audit,
            # 2026-11-27): the clip that once passed this gate was
            # STATIC -- the old tracker sat on the unmoving disc and
            # reported full coverage. The gate itself now asserts
            # the tracked object TRAVELS (the real disc crosses
            # 160 px of the 320 px-wide frame; the floor is a
            # quarter of that), so no future tracker change can
            # re-admit a static lock silently.
            travel_x = (
                float(max(track.xs) - min(track.xs)) if len(track.xs) else 0.0
            )
            ok = (
                track.frames_tracked > 0
                and track.coverage > 0.5
                and travel_x >= 40.0
            )
            results.append(
                (
                    "colour-track sample frames",
                    ok,
                    f"tracked {track.frames_tracked}/{track.frames_total} "
                    f"examined frames; travel {travel_x:.0f}px",
                )
            )
            if not ok:
                return
        except Exception as exc:  # noqa: BLE001
            results.append(
                ("colour-track sample frames", False, f"{type(exc).__name__}: {exc}")
            )
            return

        # -- colour-track through an artificial occlusion: the
        #    improved tracker must bridge it and SAY so.
        try:
            ok, detail = _occlusion_probe(clip, tmp, info)
            results.append(("colour-track occlusion bridge", ok, detail))
            if not ok:
                return
        except Exception as exc:  # noqa: BLE001
            results.append(
                ("colour-track occlusion bridge", False, f"{type(exc).__name__}: {exc}")
            )
            return

        # -- load the bundled Whisper model and run it on the tone
        #    (a tone carries no speech: success = it runs clean).
        try:
            from faster_whisper import WhisperModel

            model = WhisperModel(
                str(whisper_dir), device="cpu", compute_type="int8"
            )
            segments, _info = model.transcribe(str(wav), beam_size=1)
            list(segments)  # generation is lazy; force the run
            del model
            results.append(("load Whisper model + transcribe tone", True, "ran"))
        except Exception as exc:  # noqa: BLE001
            results.append(
                (
                    "load Whisper model + transcribe tone",
                    False,
                    f"{type(exc).__name__}: {exc}",
                )
            )
            return

    # -- segment one frame with the bundled SAM weights.
    try:
        from .perception import iter_frames
        from .sam_tracker import SamSegmenter, weights_present

        if not weights_present(sam_dir):
            results.append(("segment frame with SAM", False, "weights fail hash check"))
            return
        frame = None
        for _index, _t, first in iter_frames(clip, stride=1):
            frame = first
            break
        if frame is None:
            results.append(("segment frame with SAM", False, "no frame read"))
            return
        segmenter = SamSegmenter(folder=sam_dir)
        height, width = frame.shape[:2]
        mask = segmenter.segment(frame, (width // 2, height // 2))
        ok = mask is not None and bool(mask.any())
        results.append(("segment frame with SAM", ok, "mask returned" if ok else "empty mask"))
        if not ok:
            return
    except Exception as exc:  # noqa: BLE001
        results.append(("segment frame with SAM", False, f"{type(exc).__name__}: {exc}"))
        return

    # -- the bundled Firebase config parses and is usable.
    try:
        from .firebase_sync import load_firebase_config

        config = load_firebase_config()
        ok = config is not None and config.usable
        results.append(
            (
                "load Firebase config",
                ok,
                "usable config loaded" if ok else "no usable config",
            )
        )
    except Exception as exc:  # noqa: BLE001
        results.append(("load Firebase config", False, f"{type(exc).__name__}: {exc}"))

    _probe_machine_view(results)
    _probe_robot_teacher(results)
    _probe_narration(results)
    _probe_assembly(results)
    _probe_library(results)
    _probe_episodes(results)
    _probe_photo_import(results)
    _probe_assisted_analysis(results)
    _probe_fallback_visuals(results)
    _probe_dual_track_record(results)
    _probe_worker_config(results)


def _probe_narration(results) -> None:
    """Stage 2 Gate v2 probe: talking lessons, exercised in this
    scrubbed environment. The BUNDLED Piper voice + lexicon must
    resolve through the Resource Layer and synthesize one step of
    neutral text into non-silent audio, and the attach flow must
    stamp the step with the plain-words AI voice label. Kokoro is
    probed too when bundled: it must also produce non-silent
    audio. A lesson with no working voice would still play
    silently -- but then this probe fails, because the shipped
    build promises a voice."""
    try:
        from . import resources, speech
        from .playback import LessonPackage, LessonStep

        _check_source(
            results,
            "resolve Piper voice",
            resources.piper_voice_dir(),
            require_bundled=True,
        )
        engine = speech.piper_engine()
        if engine is None:
            results.append(
                ("narration synthesis", False, "Piper voice did not resolve")
            )
            return
        text = "The machine is ready. Watch the moving part, then read the scale."
        wav, duration = engine.synthesize(text)
        rms = speech.wav_rms(wav)
        ok = duration > 0.8 and rms > 0.005
        results.append(
            (
                "narration synthesis",
                ok,
                f"piper {engine.voice}: {duration:.1f}s audio, rms {rms:.3f}",
            )
        )
        if not ok:
            return
        import tempfile
        from pathlib import Path

        lesson = LessonPackage(
            title="Probe",
            subject="Probe",
            template_id="probe",
            steps=[LessonStep(order=1, title="Probe step", narration=text)],
        )
        with tempfile.TemporaryDirectory() as tmp:
            report = speech.attach_narration(
                lesson, engine=engine, cache_dir=Path(tmp)
            )
        step = lesson.steps[0]
        labelled = (
            report.ai_steps == 1
            and step.audio is not None
            and step.audio.label == speech.AI_VOICE_LABEL
            and step.audio.source == "ai"
        )
        results.append(
            (
                "narration label",
                labelled,
                f"attach report ai_steps={report.ai_steps}; "
                f"label={step.audio.label if step.audio else None!r}",
            )
        )
        kokoro = speech.KokoroEngine()
        if kokoro.available():
            kwav, kduration = kokoro.synthesize(text)
            krms = speech.wav_rms(kwav)
            results.append(
                (
                    "narration kokoro",
                    kduration > 0.8 and krms > 0.005,
                    f"kokoro-82m: {kduration:.1f}s audio, rms {krms:.3f}",
                )
            )
    except Exception as exc:  # noqa: BLE001
        results.append(
            ("narration synthesis", False, f"{type(exc).__name__}: {exc}")
        )


def _probe_machine_view(results) -> None:
    """Stage 1 Gate v2 probe: the living machine, exercised in
    this scrubbed environment. When a GL renderer is available,
    the three views must render living, differing frames inside
    the frame-time budget. When it is not, the probe passes on
    the fallback path instead -- the canvas performance view must
    construct and draw -- because the fallback is a designed
    behaviour, while a crash or a blank panel is not."""
    try:
        from . import visuals
        from .design import GantryParameters

        params = GantryParameters()
        timeline = visuals.MachineTimeline.rest(params)
        state = timeline.state_at(0.0)
        if visuals.renderer_available():
            renderer = visuals.MachineRenderer(params, width=320, height=240)
            frames = {
                view: renderer.render(state, view)
                for view in ("front", "side", "top")
            }
            alive = all(visuals.frame_is_alive(f) for f in frames.values())
            differ = not (
                (frames["front"] == frames["side"]).all()
                or (frames["front"] == frames["top"]).all()
            )
            median_ms = renderer.measure_median_frame_ms(state, frames=15)
            renderer.close()
            ok = alive and differ and median_ms < 100.0
            results.append(
                (
                    "machine view render",
                    ok,
                    f"median {median_ms:.1f} ms/frame at 320x240; "
                    f"views alive={alive} differ={differ}",
                )
            )
        else:
            results.append(
                (
                    "machine view render",
                    True,
                    "renderer unavailable here -- fallback path probed below",
                )
            )
        # The fallback path must exist and draw, in both worlds.
        from PySide6.QtWidgets import QApplication

        if QApplication.instance() is not None:
            from .ui.machine_view import MachineViewWidget

            widget = MachineViewWidget(force_fallback=True)
            widget.set_timeline(timeline, "PROBE")
            widget.render_frame_now()
            ok = widget.using_fallback and widget.pages.currentIndex() == 1
            widget.set_view("internals")
            ok = ok and widget.pages.currentIndex() == 2
            results.append(
                (
                    "machine view fallback",
                    ok,
                    "canvas performance + internals pages draw offscreen",
                )
            )
            widget.close()
    except Exception as exc:  # noqa: BLE001
        results.append(
            ("machine view render", False, f"{type(exc).__name__}: {exc}")
        )


def _robot_frame_delta(with_robot, without_robot) -> tuple[int, float]:
    """How much of a frame the robot accounts for: the count of
    differing pixels between the same scene rendered with and
    without it, and the mean x of the difference as a fraction of
    the frame width (the robot stands on the right in front
    view). Zero when the robot is not really in the picture --
    the negative control this probe is built on."""
    import numpy as np

    diff = np.any(with_robot != without_robot, axis=2)
    count = int(diff.sum())
    if count == 0:
        return 0, 0.0
    columns = np.nonzero(diff.any(axis=0))[0]
    return count, float(columns.mean()) / with_robot.shape[1]


def _robot_render_check(make_renderer) -> tuple[bool, str]:
    """A/B proof that the robot teacher renders: the same states
    rendered with and without it must differ materially in all
    three views, the difference must sit on the robot's side in
    front view, and a holding pose must picture differently from
    a pointing pose. ``make_renderer(show_robot)`` builds the
    renderer under test -- a factory that ignores the flag (the
    robot secretly absent, or secretly unhidable) fails here,
    which is the probe's negative control."""
    from . import visuals
    from .design import GantryParameters

    params = GantryParameters()
    timeline = visuals.MachineTimeline.rest(params)
    state = timeline.state_at(0.0)
    hold = timeline.robot_state_at(0.0)
    layout = visuals.robot_layout(params)
    point = visuals.solve_robot_pose(
        layout,
        (state.carriage_x_m, 0.0, state.pivot_z_m - state.length_m),
        0.2,
        "point",
    )
    shown = make_renderer(True)
    hidden = make_renderer(False)
    try:
        details = []
        ok = hold.action == "hold" and hold.grip_open == 0.0
        for view in ("front", "side", "top"):
            with_r = shown.render(state, view, hold)
            without_r = hidden.render(state, view, hold)
            count, centroid = _robot_frame_delta(with_r, without_r)
            view_ok = count > 200
            if view == "front":
                view_ok = view_ok and centroid > 0.5
            ok = ok and view_ok
            details.append(f"{view} Δ{count}px@{centroid:.2f}")
        pose_a = shown.render(state, "front", hold)
        pose_b = shown.render(state, "front", point)
        pose_delta, _c = _robot_frame_delta(pose_a, pose_b)
        ok = ok and pose_delta > 50
        details.append(f"hold-vs-point Δ{pose_delta}px")
        return ok, "; ".join(details)
    finally:
        shown.close()
        hidden.close()


def _probe_robot_teacher(results) -> None:
    """Stage 4 full-pass Gate v2 probe: the robot teacher is in
    the picture -- rendered in all three views when a GL backend
    exists (A/B against a robot-less render of the same scene),
    and drawn by the canvas fallback when it does not. A build
    whose robot silently vanished fails this probe."""
    try:
        from . import visuals
        from .design import GantryParameters

        params = GantryParameters()
        if visuals.renderer_available():
            def make(show_robot: bool):
                return visuals.MachineRenderer(
                    params, width=320, height=240, show_robot=show_robot
                )

            ok, detail = _robot_render_check(make)
            results.append(("robot teacher render", ok, detail))
        else:
            results.append(
                (
                    "robot teacher render",
                    True,
                    "renderer unavailable here -- fallback path probed below",
                )
            )
        # The fallback must carry the robot too: pose computed,
        # canvas scene holding it.
        from PySide6.QtWidgets import QApplication

        if QApplication.instance() is not None:
            from .ui.machine_view import MachineViewWidget

            widget = MachineViewWidget(force_fallback=True)
            timeline = visuals.MachineTimeline.rest(params)
            widget.set_timeline(timeline, "PROBE")
            widget.render_frame_now()
            pose = widget.current_robot_state
            ok = (
                pose is not None
                and pose.action == "hold"
                and widget.canvas.robot is pose
            )
            results.append(
                (
                    "robot teacher fallback",
                    ok,
                    "canvas scene carries the holding robot"
                    if ok
                    else f"canvas robot state: {pose!r}",
                )
            )
            widget.close()
    except Exception as exc:  # noqa: BLE001
        results.append(
            ("robot teacher render", False, f"{type(exc).__name__}: {exc}")
        )


def _probe_assembly(results) -> None:
    """Stage 3 Gate v2 probes: the coupling sequence, the wiring
    and panel generators, the assembly player, and the production
    dossier -- exercised in this scrubbed environment. The plan
    must generate buildable steps priced from the parts database;
    the dossier gate must refuse an unsigned assessment before
    writing anything, and a signed export must carry every
    section. All data here is platform data (default design,
    default parts DB, an empty template) -- the probes prove the
    generators, not any one practical."""
    from .design import GantryParameters

    params = GantryParameters()
    try:
        from .assembly import build_assembly_plan

        plan = build_assembly_plan(params, "prototype")
        ids = [step.part_id for step in plan.steps]
        ok = (
            len(plan.steps) == 9
            and len(set(ids)) == 9
            and plan.total_ngn > 0
            and all(step.bom_lines for step in plan.steps)
        )
        results.append(
            (
                "assembly sequence",
                ok,
                f"{len(plan.steps)} steps, each part once, "
                f"build total NGN {plan.total_ngn:,.0f}",
            )
        )
        if not ok:
            return
    except Exception as exc:  # noqa: BLE001
        results.append(
            ("assembly sequence", False, f"{type(exc).__name__}: {exc}")
        )
        return

    try:
        from .bom import PartsDB, generate_bom
        from .design import build_gantry
        from .wiring import build_panel_layout, build_wiring_diagram

        db = PartsDB()
        bom = generate_bom(db, "prototype", build_gantry(params).part_ids)
        diagram = build_wiring_diagram(params, bom, db=db)
        roles = {node.role for node in diagram.nodes}
        runs_ok = all(
            run.from_role in roles and run.to_role in roles
            for run in diagram.runs
        )
        layout = build_panel_layout({})
        has_stop = any(c.kind == "estop" for c in layout.controls)
        ok = runs_ok and has_stop and len(diagram.nodes) >= 8
        results.append(
            (
                "wiring + panel generation",
                ok,
                f"{len(diagram.nodes)} nodes, {len(diagram.runs)} runs "
                f"(all endpoints exist: {runs_ok}); "
                f"panel controls {len(layout.controls)}, stop present: "
                f"{has_stop}",
            )
        )
        if not ok:
            return
    except Exception as exc:  # noqa: BLE001
        results.append(
            (
                "wiring + panel generation",
                False,
                f"{type(exc).__name__}: {exc}",
            )
        )
        return

    # The player must construct and advance (the frozen window
    # exists by the time the probes run in the self-test).
    try:
        from PySide6.QtWidgets import QApplication

        if QApplication.instance() is not None:
            from .ui.assembly import AssemblyPlayer

            player = AssemblyPlayer()
            player.set_plan(plan)
            player.advance()
            player.advance()
            ok = (
                player.current_index == 2
                and player.canvas.progress == 1.0
                and player.card_title.text().startswith("STEP 03/")
            )
            results.append(
                (
                    "assembly player advance",
                    ok,
                    f"index={player.current_index}, "
                    f"card={player.card_title.text()!r}",
                )
            )
            player.close()
            if not ok:
                return
    except Exception as exc:  # noqa: BLE001
        results.append(
            (
                "assembly player advance",
                False,
                f"{type(exc).__name__}: {exc}",
            )
        )
        return

    # The dossier: gate first (unsigned refuses, nothing is
    # written), then a signed export carrying every section, with
    # the machine images produced by the real image path.
    try:
        import tempfile
        from pathlib import Path

        from . import dossier, risk
        from .bom import TIERS
        from .delivery import build_assessment, generate_checked_code
        from .design import build_gantry as _build

        db = PartsDB()
        part_ids = _build(params).part_ids
        tier_boms = {
            tier: generate_bom(db, tier, part_ids) for tier in TIERS
        }
        code = generate_checked_code({}, params)
        images = dossier.machine_image_data_uris(params)
        images_ok = all(
            key in images for key in ("front", "side", "top", "internals")
        )
        assessment = build_assessment({})
        kwargs = dict(
            project_title="Probe",
            template_data={},
            params=params,
            tier_boms=tier_boms,
            code=code,
            images=images,
        )
        with tempfile.TemporaryDirectory(prefix="mimforge-dossier-") as tmp:
            target = Path(tmp) / "production.html"
            refused = False
            try:
                dossier.export_production_document(
                    out_path=target, assessment=assessment, **kwargs
                )
            except risk.ExportBlocked:
                refused = not target.exists()
            risk.sign(assessment, "Self Test")
            out = dossier.export_production_document(
                out_path=target, assessment=assessment, **kwargs
            )
            text = out.read_text(encoding="utf-8")
            markers = (
                "THE MACHINE", "WHAT IT DOES", "COUPLING", "WIRING",
                "CONTROL PANEL", "MATERIALS", "SAFETY",
                "CONTROLLER CODE",
            )
            sections = all(marker in text for marker in markers)
            ok = refused and sections and images_ok
            results.append(
                (
                    "production dossier export",
                    ok,
                    f"unsigned refused (nothing written): {refused}; "
                    f"all sections present: {sections}; "
                    f"machine images: {images_ok}; "
                    f"{out.stat().st_size} bytes",
                )
            )
    except Exception as exc:  # noqa: BLE001
        results.append(
            (
                "production dossier export",
                False,
                f"{type(exc).__name__}: {exc}",
            )
        )


def _probe_library(results) -> None:
    """Practicals library Gate v2 probe: the bundle must carry the
    WHOLE template library as data (a bundle that silently dropped
    a template file would shrink the library on the user's machine
    and nothing else would notice). Every registered template must
    load from its bundled data; every template whose data declares
    the static verification shape must verify through it, from the
    bundled data alone. The bundled library is the five template
    files (pendulum, Hooke, moments, density, optics -- density
    and optics static-fit like Hooke and moments); the seven
    known practicals' routing (those five plus titration and
    electrolysis, whose template data is project data) and the
    generated-practical route must also be present in the
    bundle, or a frozen build would silently lose the demo,
    inspector and variations for them."""
    try:
        from .blueprint3d import (
            _PRACTICAL_KEYS,
            _TEMPLATE_KEYS,
            practical_key_for_template,
        )
        from .templates import (
            list_templates,
            load_template,
            load_template_data,
        )
        from .variations import _BUILDERS
        from .verification import run_verification

        entries = list_templates()
        names = sorted(e["name"] for e in entries)
        expected_names = {
            "pendulum", "hooke", "moments", "density", "optics",
        }
        ok = expected_names <= set(names)
        detail = f"{len(entries)} templates in bundle: {', '.join(names)}"
        if not ok:
            detail += (
                "; missing bundled templates: "
                + ", ".join(sorted(expected_names - set(names)))
            )
        known_keys = {
            "pendulum", "hooke", "moments", "titration",
            "electrolysis", "density", "optics",
        }
        routing_ok = (
            set(_PRACTICAL_KEYS.values()) == known_keys
            and set(_TEMPLATE_KEYS.values()) == known_keys
            and set(_BUILDERS) == known_keys | {"generated"}
            and practical_key_for_template(
                {"generated_practical": {"built_from_video": True}}
            )
            == "generated"
        )
        detail += (
            "; seven known practicals + generated routing: "
            + ("present" if routing_ok else "MISSING")
        )
        ok = ok and routing_ok
        static_passed = 0
        static_names: list[str] = []
        for entry in entries:
            data = load_template_data(entry["name"])
            spec = data.get("observation_spec") or {}
            if not spec.get("rows"):
                ok = False
                detail += f"; {entry['name']} carries no readings table"
                continue
            if spec.get("verification_mode") == "static_fit":
                outcome = run_verification(
                    load_template(entry["name"]), data
                )
                if outcome.passed and outcome.engine == "static-fit":
                    static_passed += 1
                    static_names.append(entry["name"])
                else:
                    ok = False
                    detail += (
                        f"; {entry['name']} static verification failed"
                    )
        detail += f"; static-shape templates verified: {static_passed}"
        # Hooke, moments, density and optics are the static
        # four; a bundle that lost density or optics (or their
        # static declaration) must fail here, not on the
        # teacher's machine.
        if not {"hooke", "moments", "density", "optics"} <= set(
            static_names
        ):
            ok = False
            detail += (
                "; static templates present: "
                + (", ".join(sorted(static_names)) or "none")
            )
        results.append(("practicals library", ok, detail))
    except Exception as exc:  # noqa: BLE001
        results.append(
            ("practicals library", False, f"{type(exc).__name__}: {exc}")
        )


def _probe_episodes(results) -> None:
    """Stage 5 Gate v2 probe: episode discipline, exercised as a
    frozen-bundle round trip. Two episodes are recorded against a
    throwaway project (one with a recovered period, one without),
    a verdict is set, the project is saved and reopened from disk,
    and the numbers, flags and verdict must survive exactly. A
    duplicate number and a corrupt set record must both be
    refused, and an episode whose demonstration record was
    deleted must be flagged missing -- never dropped silently.
    Generic by construction: the probe uses invented file names
    and numbers, never a practical."""
    try:
        import tempfile
        from pathlib import Path

        from .episodes import (
            DemonstrationSet,
            EpisodeError,
            demonstration_set,
            new_episode,
            save_demonstration_set,
        )
        from .projects import create_project, open_project

        with tempfile.TemporaryDirectory(prefix="mimforge-episodes-") as tmp:
            base = Path(tmp) / "projects"
            project = reopened = again = None
            try:
                project = create_project(base, "probe", "Probe")
                episode_set = DemonstrationSet()
                episode_set.add(
                    new_episode(
                        episode_set,
                        source_name="first-recording.mp4",
                        tracker="colour",
                        coverage=0.944,
                        period_s=1.902,
                    )
                )
                episode_set.add(
                    new_episode(
                        episode_set,
                        source_name="second-recording.mp4",
                        tracker="colour",
                        coverage=0.81,
                        period_s=None,
                    )
                )
                episode_set.set_verdict(1, "approved", by="Probe Teacher")
                project.put_record(
                    "demonstration", "episode-1", {"source_name": "first-recording.mp4"}
                )
                project.put_record(
                    "demonstration",
                    "episode-2",
                    {"source_name": "second-recording.mp4"},
                )
                save_demonstration_set(project, episode_set)
                project.save()
                reopened = open_project(base, "probe")
                loaded = demonstration_set(reopened)
                first = loaded.get(1)
                second = loaded.get(2)
                ok = (
                    loaded.next_number() == 3
                    and first is not None
                    and first.coverage == 0.944
                    and first.period_s == 1.902
                    and first.verdict == "approved"
                    and first.verdict_by == "Probe Teacher"
                    and second is not None
                    and second.coverage == 0.81
                    and second.period_s is None
                    and second.verdict == "not-set"
                    and loaded.missing_demonstrations(
                        reopened.list_records("demonstration")
                    )
                    == []
                )
                detail = (
                    f"episodes={len(loaded.episodes)}, "
                    f"next={loaded.next_number()}, "
                    f"episode 1 coverage={first.coverage if first else None}, "
                    f"period={first.period_s if first else None}, "
                    f"verdict={first.verdict if first else None}"
                )
                duplicate_refused = False
                try:
                    from .episodes import Episode

                    loaded.add(Episode(number=1, demonstration_id="episode-1"))
                except EpisodeError:
                    duplicate_refused = True
                corrupt_refused = False
                try:
                    DemonstrationSet.from_dict({"version": 99, "episodes": []})
                except EpisodeError:
                    corrupt_refused = True
                reopened.delete_record("demonstration", "episode-2")
                reopened.save()
                again = open_project(base, "probe")
                reloaded = demonstration_set(again)
                missing = reloaded.missing_demonstrations(
                    again.list_records("demonstration")
                )
                ok = (
                    ok
                    and duplicate_refused
                    and corrupt_refused
                    and missing == [2]
                    and reloaded.get(2) is not None
                )
                detail += (
                    f"; duplicate refused: {duplicate_refused}; "
                    f"corrupt refused: {corrupt_refused}; "
                    f"deleted demonstration flagged missing: {missing}"
                )
            finally:
                # Every store the probe opened is closed
                # BEFORE the temp tree is deleted: on Windows
                # an open project.db cannot be unlinked
                # (WinError 32 -- CI run 45991918059).
                for owned in (project, reopened, again):
                    if owned is not None:
                        owned.close()
        results.append(("episode set round trip", ok, detail))
    except Exception as exc:  # noqa: BLE001
        results.append(
            ("episode set round trip", False, f"{type(exc).__name__}: {exc}")
        )


def _probe_photo_import(results) -> None:
    """Gate v2 probe (2026-12-03): photo import wiring. One frame
    is extracted from the bundled self-test clip with the app's
    own bundled ffmpeg, then analysed with an INJECTED STUB
    segmenter (a centre-rect oracle at the SamSegmenter seam), so
    the probe proves the photo wiring inside the frozen app
    without paying the SAM model's cost. The result must stay
    honest: kind "photo", motion None, and a ONE-frame track
    record -- a result carrying motion data, or a multi-frame
    track, fails this probe."""
    try:
        import subprocess
        import tempfile
        from pathlib import Path

        import numpy as np

        from . import resources
        from .photo_analysis import analyse_photo

        clip = resources.sample_clip_path()
        ffmpeg = resources.ffmpeg_path()
        if clip is None or ffmpeg is None:
            results.append(
                ("photo import analysis", False, "clip/ffmpeg did not resolve")
            )
            return

        class _StubSegmenter:
            """Centre-rect oracle: every probe segments the
            frame's central rectangle."""

            def segment_probes(self, frame, probes):
                height, width = frame.shape[:2]
                mask = np.zeros((height, width), dtype=np.uint8)
                mask[height // 4: 3 * height // 4,
                     width // 4: 3 * width // 4] = 1
                return [mask.copy() for _ in probes]

            def segment(self, frame, point_xy):
                return self.segment_probes(frame, [[point_xy]])[0]

        with tempfile.TemporaryDirectory(prefix="mimforge-photo-") as tmp:
            png = Path(tmp) / "frame.png"
            proc = subprocess.run(
                [str(ffmpeg), "-y", "-v", "error", "-i", str(clip),
                 "-frames:v", "1", str(png)],
                capture_output=True, timeout=60,
            )
            if proc.returncode != 0 or not png.is_file():
                results.append(
                    ("photo import analysis", False,
                     "ffmpeg could not extract a frame from the sample clip")
                )
                return
            analysis = analyse_photo(png, segmenter=_StubSegmenter())
        track = analysis.track_record()
        record = analysis.to_dict()
        ok = (
            analysis.kind == "photo"
            and analysis.motion is None
            and record["kind"] == "photo"
            and record["motion"] is None
            and analysis.primary is not None
            and len(track["frames"]) == 1
            and track["frames"][0]["present"] is True
            and track["fps"] == 0.0
        )
        results.append(
            (
                "photo import analysis",
                ok,
                f"kind={analysis.kind}, motion={analysis.motion}, "
                f"regions={len(analysis.regions)}, "
                f"track frames={len(track['frames'])}",
            )
        )
    except Exception as exc:  # noqa: BLE001
        results.append(
            ("photo import analysis", False, f"{type(exc).__name__}: {exc}")
        )


def _probe_assisted_analysis(results) -> None:
    """Gate v2 probe (2026-12-03): assisted-analysis honesty.
    With NO endpoint configured, the service must report
    not_set_up and fabricate nothing, the request entry point
    must short-circuit before any network (no client can even
    be built), and the offer predicate must offer assistance
    for a low-coverage record but not for a healthy one. A
    fabricated result while unconfigured fails this probe."""
    try:
        import os
        import tempfile
        from pathlib import Path

        from .assisted_analysis import (
            AssistedService,
            SampledFrame,
            build_assisted_client,
            request_assisted_analysis,
            should_offer_assisted_analysis,
        )

        saved = os.environ.pop("MIMFORGE_WORKER_URL", None)
        # The resolver also reads the BUNDLED worker_config.json
        # (Wave 1-C): point the bundled root + per-user home at an
        # empty temp dir so "no endpoint configured" is genuinely
        # true here even in a build that staged a Worker config.
        saved_bundled = os.environ.get("MIMFORGE_BUNDLED_DIR")
        saved_home = os.environ.get("MIMFORGE_HOME")
        import shutil

        no_bundle_dir = tempfile.mkdtemp(prefix="mimforge-assisted-nobundle-")
        os.environ["MIMFORGE_BUNDLED_DIR"] = no_bundle_dir
        os.environ["MIMFORGE_HOME"] = no_bundle_dir
        try:
            no_client = build_assisted_client() is None
            frames = [SampledFrame(t=0.0, jpeg_b64="")]
            result = request_assisted_analysis(
                sampled_frames=frames, duration_s=1.0, fps=30.0
            )
            with tempfile.TemporaryDirectory(
                prefix="mimforge-assisted-"
            ) as tmp:
                service = AssistedService(
                    Path(tmp) / "assisted-state.json", client=None
                )
                served = service.analyse(frames, 1.0, 30.0)
        finally:
            if saved is not None:
                os.environ["MIMFORGE_WORKER_URL"] = saved
            if saved_bundled is None:
                os.environ.pop("MIMFORGE_BUNDLED_DIR", None)
            else:
                os.environ["MIMFORGE_BUNDLED_DIR"] = saved_bundled
            if saved_home is None:
                os.environ.pop("MIMFORGE_HOME", None)
            else:
                os.environ["MIMFORGE_HOME"] = saved_home
            shutil.rmtree(no_bundle_dir, ignore_errors=True)
        low = should_offer_assisted_analysis(
            performer_track={"coverage_measured": 0.50, "spans": []},
            action_track={"coverage_measured": 0.50, "spans": []},
        )
        healthy = should_offer_assisted_analysis(
            performer_track={"coverage_measured": 1.0, "spans": []},
            action_track={"coverage_measured": 1.0, "spans": []},
        )
        ok = (
            no_client
            and result.status == "not_set_up"
            and result.performer_track is None
            and result.action_track is None
            and served.status == "not_set_up"
            and served.performer_track is None
            and low.offered is True
            and healthy.offered is False
        )
        results.append(
            (
                "assisted analysis honesty",
                ok,
                f"unconfigured status={result.status}/{served.status}, "
                f"no client built: {no_client}; low-coverage offered: "
                f"{low.offered}; healthy offered: {healthy.offered}",
            )
        )
    except Exception as exc:  # noqa: BLE001
        results.append(
            ("assisted analysis honesty", False, f"{type(exc).__name__}: {exc}")
        )


def _probe_fallback_visuals(results) -> None:
    """Gate v2 probe (2026-12-03): fallback visuals stay
    DISENGAGED with no endpoint configured. The engagement
    predicate must be False, the service must answer not_set_up
    with no visual, and the local fallback label constant must
    exist intact -- a fallback visual fabricated while
    unconfigured fails this probe."""
    try:
        import tempfile
        from pathlib import Path

        from . import fallback_visuals
        from .checker import CheckerService

        label_ok = (
            isinstance(fallback_visuals.FALLBACK_LABEL, str)
            and "FALLBACK" in fallback_visuals.FALLBACK_LABEL
        )
        failure = fallback_visuals.LocalRenderFailure(
            renderer="probe", reason="local render failed", view_name="front"
        )
        brief = fallback_visuals.VisualBrief(
            kind="machine",
            view_name="front",
            scene_description="the designed machine, front view",
        )
        with tempfile.TemporaryDirectory(prefix="mimforge-fallback-") as tmp:
            checker = CheckerService(
                Path(tmp) / "checker-state.json", client=None
            )
            engaged = fallback_visuals.fallback_may_engage(failure, checker)
            engaged_no_service = fallback_visuals.fallback_may_engage(
                failure, None
            )
            service = fallback_visuals.FallbackVisualService(checker)
            outcome = service.request(failure, brief)
        ok = (
            label_ok
            and engaged is False
            and engaged_no_service is False
            and outcome.status == "not_set_up"
            and outcome.visual is None
        )
        results.append(
            (
                "fallback visuals disengagement",
                ok,
                f"label present: {label_ok}; may engage: {engaged}; "
                f"unconfigured outcome: {outcome.status}, "
                f"visual: {outcome.visual}",
            )
        )
    except Exception as exc:  # noqa: BLE001
        results.append(
            (
                "fallback visuals disengagement",
                False,
                f"{type(exc).__name__}: {exc}",
            )
        )


def _probe_dual_track_record(results) -> None:
    """Gate v2 probe (2026-12-03): the dual-track record shape.
    A synthetic action track and performer track are serialised
    through the record's own functions; the record must carry
    BOTH keys (``track`` and ``performer_track``) with their own
    DISTINCT coverage values -- a record that drops one track,
    or blends the two coverages into one figure, fails."""
    try:
        import numpy as np

        from .perception import (
            TrackResult,
            assemble_performer_track,
            serialise_performer_track,
            serialise_track,
        )

        action = TrackResult(
            times=np.array([0.0, 0.1, 0.2]),
            xs=np.array([10.0, 20.0, 30.0]),
            ys=np.array([40.0, 40.0, 40.0]),
            fps=10.0,
            frames_total=4,
            frames_tracked=3,
        )
        performer = assemble_performer_track(
            {
                0: (0.0, 0.50, 0.50, 0.20, 0.60),
                10: (1.0, 0.52, 0.50, 0.20, 0.60),
            },
            examined=[0, 5, 10, 15],
            fps=10.0,
            source="colour",
            max_bridge_frames=0,
        )
        record = {
            "track": serialise_track(action),
            "performer_track": serialise_performer_track(performer),
        }
        action_cov = record["track"]["coverage"]
        performer_cov = record["performer_track"]["coverage"]
        ok = (
            set(record) == {"track", "performer_track"}
            and action_cov == 0.75
            and performer_cov == 0.5
            and action_cov != performer_cov
            and len(record["performer_track"]["frames"]) == 4
        )
        results.append(
            (
                "dual-track record shape",
                ok,
                f"keys={sorted(record)}; action coverage={action_cov}, "
                f"performer coverage={performer_cov}",
            )
        )
    except Exception as exc:  # noqa: BLE001
        results.append(
            ("dual-track record shape", False, f"{type(exc).__name__}: {exc}")
        )


def _probe_worker_config(results) -> None:
    """Gate v2 probe: the shared Worker-URL resolver. With a
    ``worker_config.json`` staged in a (temporary) bundled root,
    ``load_worker_url()`` must resolve the staged address; with
    nothing staged and the env var unset -- the clean-room
    self-test's own situation -- it must resolve to ``""`` (NOT
    SET UP), never raise, and never touch the network. The env
    var must win over the staged file. All state the probe sets
    is restored and its temp roots are removed."""
    try:
        import json
        import tempfile
        from pathlib import Path

        from .resources import load_worker_url

        keys = ("MIMFORGE_WORKER_URL", "MIMFORGE_BUNDLED_DIR", "MIMFORGE_HOME")
        saved = {key: os.environ.get(key) for key in keys}
        staged_url = "https://worker.example.invalid/"
        env_url = "https://env-worker.example.invalid/"
        try:
            with tempfile.TemporaryDirectory(
                prefix="mimforge-worker-"
            ) as tmp:
                root = Path(tmp)
                empty = root / "empty"
                empty.mkdir()
                home = root / "home"
                home.mkdir()
                os.environ.pop("MIMFORGE_WORKER_URL", None)
                os.environ["MIMFORGE_BUNDLED_DIR"] = str(empty)
                os.environ["MIMFORGE_HOME"] = str(home)
                unset_url = load_worker_url()

                bundle = root / "bundle"
                (bundle / "config").mkdir(parents=True)
                (bundle / "config" / "worker_config.json").write_text(
                    json.dumps({"worker_url": staged_url}),
                    encoding="utf-8",
                )
                os.environ["MIMFORGE_BUNDLED_DIR"] = str(bundle)
                bundled_url = load_worker_url()

                os.environ["MIMFORGE_WORKER_URL"] = env_url
                winning_url = load_worker_url()
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        ok = (
            unset_url == ""
            and bundled_url == staged_url
            and winning_url == env_url
        )
        results.append(
            (
                "worker config resolution",
                ok,
                f"unset resolves to {unset_url!r} (NOT SET UP); "
                f"bundled staged config resolved: "
                f"{bundled_url == staged_url}; env wins over "
                f"bundled: {winning_url == env_url}",
            )
        )
    except Exception as exc:  # noqa: BLE001
        results.append(
            ("worker config resolution", False, f"{type(exc).__name__}: {exc}")
        )


def flows_main(collect: list[str] | None = None) -> int:
    """Console entry for the flow probes: prints one line per
    probe and returns 0 only when every probe passed. When
    ``collect`` is a list, every printed line is also appended
    to it (the app's self-test report file is built from it);
    what is verified and what is printed do not change."""
    frozen = bool(getattr(sys, "frozen", False))
    results = run_flow_probes(require_bundled=True)
    failed = 0
    for name, ok, detail in results:
        line = f"FLOW {'OK  ' if ok else 'FAIL'} {name} -- {detail}"
        print(line, flush=True)
        if collect is not None:
            collect.append(line)
        if not ok:
            failed += 1
    if failed:
        line = f"SELF-TEST FLOWS FAILED ({failed} probe(s))"
        print(line, flush=True)
        if collect is not None:
            collect.append(line)
        return 1
    line = "SELF-TEST FLOWS OK"
    print(line, flush=True)
    if collect is not None:
        collect.append(line)
    return 0
