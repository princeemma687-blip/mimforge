"""3D action renders for the blueprint.

Renders the project's robot performing the task, from the same motion
path the in-app 3D view plays (RobotSpec.pose_at). Preferred path: the
app's real QtQuick3D scene (RobotScene.qml) driven in a subprocess.
Fallback: a deterministic software renderer using the same forward
kinematics and camera — used when Qt/GL is unavailable (e.g. unit
tests). The method used is recorded and stated in the blueprint.
"""
from __future__ import annotations

import base64
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

GIF_FRAMES = 30
GIF_WIDTH = 720
STILL_WIDTH = 800
GIF_MAX_BYTES = 1_900_000


# ---------------------------------------------------------------- schedule
def build_schedule(spec):
    """Frame schedule: GIF frames across the task + three mid-action
    contact stills per step, each carrying the task-effect state."""
    from .taskfx import state_at
    total = spec.total_duration_s or 1.0
    frames = []
    for i in range(GIF_FRAMES):
        t = total * i / (GIF_FRAMES - 1)
        pose, mi, _ = spec.pose_at(t)
        title = spec.motions[mi].step_title if 0 <= mi < len(spec.motions) else ""
        st = state_at(spec, t)
        frames.append({"name": f"gif-{i:02d}", "kind": "gif", "t": round(t, 3),
                       "pose": pose, "step_title": title, "state": st,
                       "step_label": (f"Step {mi + 1} — {title}" if title else spec.name)})
    stills = []
    acc = 0.0
    for i, m in enumerate(spec.motions):
        for k, f in enumerate((0.38, 0.58, 0.76)):
            t = acc + m.duration_s * f
            pose, _, _ = spec.pose_at(t)
            st = state_at(spec, t)
            stills.append({"name": f"still-{i:02d}-{k}", "kind": "still", "t": round(t, 3),
                           "pose": pose, "step_title": m.step_title, "state": st,
                           "step_label": f"Step {i + 1} — {m.step_title}",
                           "moment": k + 1,
                           "caption": st["caption"],
                           "cause_effect": m.cause_effect, "step_index": i})
        acc += m.duration_s
    return frames, stills


def _robot_dict(spec):
    return {"name": spec.name, "effectorType": spec.effector_type,
            "bench": spec.bench_mm, "objects": spec.objects,
            "base": spec.base_position_mm, "links": spec.link_lengths_mm}


# ---------------------------------------------------------------- Qt path
def _render_qt(spec, frames, stills, workdir: Path):
    job = {"robot": _robot_dict(spec), "frames": frames + stills}
    job_path = workdir / "job.json"
    job_path.write_text(json.dumps(job), encoding="utf-8")
    out = workdir / "qt-frames"
    out.mkdir(exist_ok=True)
    if getattr(sys, "frozen", False):
        cmd = [sys.executable]
        env = {**os.environ, "MIMFORGE_RENDER_JOB": str(job_path),
               "MIMFORGE_RENDER_OUT": str(out)}
    else:
        cmd = [sys.executable, "-m", "mimforge_v2.backend.render_worker",
               str(job_path), str(out)]
        env = dict(os.environ)
        # the render worker runs as a fresh interpreter: make the
        # package importable even when the parent only adjusted
        # sys.path in-process (proof runs, dev invocations)
        pkg_parent = str(Path(__file__).resolve().parents[2])
        env["PYTHONPATH"] = pkg_parent + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    if sys.platform.startswith("linux") and not env.get("DISPLAY") and shutil.which("xvfb-run"):
        cmd = ["xvfb-run", "-a"] + cmd
        # Quick3D geometry renders blank under the offscreen platform;
        # under xvfb the worker must use xcb (football proof renders
        # came out empty when offscreen leaked in from the parent env)
        env["QT_QPA_PLATFORM"] = "xcb"
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300)
    manifest = out / "manifest.json"
    qml_errors = [ln for ln in (proc.stderr or "").splitlines()
                  if "ReferenceError" in ln or "failed to load" in ln or "Cannot assign" in ln]
    if qml_errors:
        raise RuntimeError(f"Qt render QML errors: {qml_errors[0][:200]}")
    if proc.returncode != 0 or not manifest.exists():
        raise RuntimeError(f"Qt render failed rc={proc.returncode}: "
                           f"{(proc.stderr or proc.stdout)[-500:]}")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if not all(f["ok"] for f in data["frames"]):
        raise RuntimeError("Qt render produced null frames")
    from PIL import Image
    images = {}
    for fr in frames + stills:
        images[fr["name"]] = Image.open(out / f"{fr['name']}.png").convert("RGB")
    return images


# ---------------------------------------------------------------- PIL fallback
def _project(p, cam):
    yaw, pitch, dist, target = cam
    # camera basis matching RobotScene.qml (yaw 34, pitch -20)
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cam_pos = (target[0] + dist * sy * cp, target[1] - dist * sp, target[2] + dist * cy * cp)
    fwd = tuple(target[i] - cam_pos[i] for i in range(3))
    fl = math.sqrt(sum(v * v for v in fwd)); fwd = tuple(v / fl for v in fwd)
    right = (fwd[2], 0.0, -fwd[0])
    rl = math.hypot(right[0], right[2]) or 1.0
    right = (right[0] / rl, 0.0, right[2] / rl)
    up = (right[1] * fwd[2] - right[2] * fwd[1],
          right[2] * fwd[0] - right[0] * fwd[2],
          right[0] * fwd[1] - right[1] * fwd[0])
    d = tuple(p[i] - cam_pos[i] for i in range(3))
    z = sum(d[i] * fwd[i] for i in range(3))
    x = sum(d[i] * right[i] for i in range(3))
    y = sum(d[i] * up[i] for i in range(3))
    return x, y, z


def _fk_points(spec, pose):
    l1, l2, l3 = spec.link_lengths_mm
    bx, by, bz = spec.base_position_mm
    yaw = math.radians(pose["base_yaw"])
    a1 = math.radians(pose["shoulder"]); a2 = a1 + math.radians(pose["elbow"])
    a3 = a2 + math.radians(pose["wrist"])
    def pt(r, y):
        return (bx - math.cos(yaw) * r, y, bz + math.sin(yaw) * r)
    p0 = (bx, by + 60, bz)
    p1 = pt(l1 * math.cos(a1), by + 60 + l1 * math.sin(a1))
    p2 = pt(l1 * math.cos(a1) + l2 * math.cos(a2), by + 60 + l1 * math.sin(a1) + l2 * math.sin(a2))
    p3 = pt(l1 * math.cos(a1) + l2 * math.cos(a2) + l3 * math.cos(a3),
            by + 60 + l1 * math.sin(a1) + l2 * math.sin(a2) + l3 * math.sin(a3))
    return p0, p1, p2, p3


def _hex(rgb):
    rgb = rgb.lstrip("#")
    return tuple(int(rgb[i:i + 2], 16) for i in (0, 2, 4))


def _shade(c, f):
    return tuple(max(0, min(255, int(v * f))) for v in c)


def _render_pil_frame(spec, pose, step_label, size=(960, 600), state=None):
    from PIL import Image, ImageDraw
    W, H = size
    img = Image.new("RGB", size, (5, 11, 26))
    dr = ImageDraw.Draw(img, "RGBA")
    s = 0.32
    cam = (math.radians(34), math.radians(-20), 295 / s * 1.0, (0, 38 / s, 0))
    # work in mm; camera dist scaled to mm space
    cam = (math.radians(34), math.radians(-20), 920.0, (0.0, 120.0, 0.0))
    focal = 780.0
    def pr(p):
        x, y, z = _project(p, cam)
        z = max(z, 60.0)
        return (W / 2 + x * focal / z, H * 0.52 - y * focal / z, z)
    faces = []  # (depth, polygon, color)
    def box(cx, cy, cz, w, h, d, color):
        xs = [cx - w / 2, cx + w / 2]; ys = [cy, cy + h]; zs = [cz - d / 2, cz + d / 2]
        corners = {(i, j, k): pr((xs[i], ys[j], zs[k])) for i in (0, 1) for j in (0, 1) for k in (0, 1)}
        quads = [((0, 1, 0), (1, 1, 0), (1, 1, 1), (0, 1, 1), 1.0),
                 ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1), 0.75),
                 ((1, 0, 0), (1, 0, 1), (1, 1, 1), (1, 1, 0), 0.55),
                 ((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0), 0.65),
                 ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), 0.45)]
        for a, b, c, dd, f in quads:
            pts = [corners[a], corners[b], corners[c], corners[dd]]
            depth = sum(p[2] for p in pts) / 4
            faces.append((depth, [(p[0], p[1]) for p in pts], _shade(color, f)))
    bw, bd = spec.bench_mm["w"], spec.bench_mm["d"]
    box(0, -16, 0, bw, 16, bd, (28, 39, 53))
    sobjs = (state or {}).get("objects", {})
    for o in spec.objects:
        st = sobjs.get(o["name"], {})
        if st.get("visible") is False:
            continue
        x, y, z = st.get("pos", o["position_mm"]); w, h, d = o["size_mm"]
        base_col = _hex(o["color"])
        if o["kind"] not in ("sink", "tap", "rack", "sponge", "bottle"):
            f = st.get("clean", 0.0)
            base_col = tuple(int((122, 106, 85)[i] + (base_col[i] - (122, 106, 85)[i]) * f) for i in range(3))
        if o["kind"] == "plate_stack":
            hx, hy, hz = o["position_mm"]
            box(hx, hy, hz, w, h, d, base_col)
            displaced = abs(x - hx) + abs(y - hy) + abs(z - hz) > 6
            for i in range(2 if displaced else 3):
                box(hx, hy + 6 + i * 14, hz, w, 8, d, (238, 244, 248))
            if displaced:
                box(x, y, z, w * 0.92, 10, d * 0.92, base_col)
        else:
            box(x, y, z, w, h, d, base_col)
        if o["kind"] == "sink":
            box(x, y + h - 6, z, w * 0.8, 6, d * 0.75, (16, 22, 29))
        if st.get("foam", 0) > 0.04:
            box(x, y + h, z, w * 0.7, 10 + 14 * st["foam"], d * 0.7, (244, 251, 255))
        # dry ground: dust layer thins as swept, debris gathers at edge
        if o["kind"] in ("ground", "floor") or any(hh in o["name"].lower() for hh in ("ground", "floor", "dirt", "yard")):
            if st.get("dust", 0) > 0.05:
                box(x, y + h, z, w * 0.92, 3 + 8 * st["dust"], d * 0.92, (181, 154, 106))
            if st.get("debris", 0) > 0.05:
                box(x + w * 0.38, y + h, z, 30 + 60 * st["debris"], 10 + 16 * st["debris"], 40, (138, 115, 80))
        if st.get("liquid", 0) > 0.03 and o["kind"] in ("cup", "pot", "bowl"):
            box(x, y + h * 0.1, z, w * 0.8, h * 0.8 * st["liquid"], d * 0.8, (181, 118, 42))
    for depth, poly, col in sorted(faces, key=lambda f: -f[0]):
        dr.polygon(poly, fill=col, outline=(10, 20, 36))
    # task effects: water stream, soap/pour droplets, contact ring
    eff = (state or {}).get("effects", {})
    tgt_name = (state or {}).get("targetName", "")
    tgt = next((o for o in spec.objects if o["name"] == tgt_name), None)
    if tgt:
        tst = sobjs.get(tgt["name"], {})
        tx, ty, tz = tst.get("pos", tgt["position_mm"])
        top = pr((tx, ty + tgt["size_mm"][1], tz))
        if eff.get("contact"):
            dr.ellipse([top[0] - 34, top[1] - 7, top[0] + 34, top[1] + 7], outline=(0, 229, 255), width=3)
        if eff.get("waterOn"):
            tap = next((o for o in spec.objects if o["kind"] == "tap"), None)
            if tap:
                sp = pr((tap["position_mm"][0], tap["position_mm"][1] + tap["size_mm"][1] - 20,
                         tap["position_mm"][2] + 160))
                dr.line([sp[0], sp[1], top[0], top[1]], fill=(87, 200, 255), width=6)
                for i in range(5):
                    sx = top[0] + (i * 17) % 31 - 15
                    dr.ellipse([sx - 3, top[1] - 8 - (i * 5) % 9, sx + 3, top[1] - 2 - (i * 5) % 9],
                               fill=(155, 233, 255))
        if eff.get("soapStream") or eff.get("pourStream"):
            ep = (state or {}).get("effectorPos")
            if ep:
                src = pr(tuple(ep))
                col = (191, 233, 255) if eff.get("soapStream") else (217, 154, 61)
                for i in range(7):
                    f = i / 6
                    dx = src[0] + (top[0] - src[0]) * f
                    dy = src[1] + (top[1] - src[1]) * f
                    dr.ellipse([dx - 3, dy - 4, dx + 3, dy + 4], fill=col)
    # dust puffs while dry sweeping
    if eff.get("dusting") and tgt:
        for i in range(8):
            dx = top[0] + (i * 23) % 61 - 30
            dy = top[1] - 4 - (i * 7) % 12
            r = 4 + (i % 3) * 2
            dr.ellipse([dx - r, dy - r, dx + r, dy + r], fill=(201, 177, 131))
    pts = _fk_points(spec, pose)
    bx, by, bz = spec.base_position_mm
    boff = eff.get("baseOffset") or [0, 0, 0]
    if boff[0] or boff[2]:
        # shift the drawn arm/base to the repositioned patch
        pts = tuple((p[0] + boff[0], p[1], p[2] + boff[2]) for p in pts)
        bx, bz = bx + boff[0], bz + boff[2]
    base = pr((bx, by + 20, bz))
    dr.ellipse([base[0] - 26, base[1] - 8, base[0] + 26, base[1] + 8], fill=(69, 79, 89))
    scr = [pr(p) for p in pts]
    for a, b in zip(scr, scr[1:]):
        dr.line([a[0], a[1], b[0], b[1]], fill=(238, 244, 248), width=13)
        dr.line([a[0], a[1], b[0], b[1]], fill=(0, 184, 204), width=5)
    for p in scr:
        dr.ellipse([p[0] - 9, p[1] - 9, p[0] + 9, p[1] + 9], fill=(47, 155, 255), outline=(215, 221, 227))
    tip = scr[-1]
    gap = 4 + (1 - pose["gripper"]) * 7
    for sgn in (-1, 1):
        dr.line([tip[0] + sgn * gap, tip[1], tip[0] + sgn * gap, tip[1] + 22], fill=(217, 77, 51), width=4)
    if pose["gripper"] > 0.4:
        if spec.effector_type == "sponge_gripper":
            dr.rectangle([tip[0] - 14, tip[1] + 14, tip[0] + 14, tip[1] + 26], fill=(232, 200, 50))
        elif spec.effector_type == "plate_gripper":
            dr.ellipse([tip[0] - 26, tip[1] + 16, tip[0] + 26, tip[1] + 26], fill=(238, 244, 248))
        else:
            dr.rectangle([tip[0] - 10, tip[1] + 12, tip[0] + 10, tip[1] + 30], fill=(207, 227, 234))
    # caption bar
    dr.rectangle([0, H - 60, W, H], fill=(7, 18, 40))
    try:
        from PIL import ImageFont
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 20)
        small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 13)
    except Exception:
        font = small = None
    dr.text((64, H - 48), step_label, fill=(232, 244, 255), font=font)
    dr.text((64, H - 22), "Mimforge 3D simulation — robot performing the task", fill=(143, 180, 216), font=small)
    return img


def _render_pil(spec, frames, stills):
    return {fr["name"]: _render_pil_frame(spec, fr["pose"], fr["step_label"],
                                          state=fr.get("state"))
            for fr in frames + stills}


# ---------------------------------------------------------------- assembly
def _gif_bytes(images, width=GIF_WIDTH):
    from PIL import Image
    frames = []
    for im in images:
        w, h = im.size
        frames.append(im.resize((width, round(h * width / w)), Image.LANCZOS))
    for colors, dur in ((128, 200), (96, 200), (64, 180)):
        buf = io.BytesIO()
        q = [f.quantize(colors=colors, method=Image.MEDIANCUT) for f in frames]
        q[0].save(buf, format="GIF", save_all=True, append_images=q[1:],
                  duration=dur, loop=0, optimize=True)
        if buf.tell() <= GIF_MAX_BYTES or colors == 64:
            return buf.getvalue()
    return buf.getvalue()


def _still_bytes(img, width=STILL_WIDTH):
    from PIL import Image
    w, h = img.size
    im = img.resize((width, round(h * width / w)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=82)
    return buf.getvalue()


def render_action(spec, runlog=None, prefer_qt=True):
    """Render the task animation + step stills for this spec.

    Returns dict: method, gif_bytes, stills[{title, cause_effect, t,
    jpeg_bytes}], frames, note. Raises only if both paths fail.
    """
    frames, stills = build_schedule(spec)
    method, images, note = None, None, ""
    if prefer_qt:
        try:
            with tempfile.TemporaryDirectory(prefix="mimforge-render-") as td:
                images = _render_qt(spec, frames, stills, Path(td))
            method = "qtquick3d"
            note = ("Rendered by Mimforge's QtQuick3D simulation (the same scene "
                    "and motion path as the in-app 3D view) from this project's robot spec.")
        except Exception as exc:
            # clean user-facing note; the raw error stays in the run log
            note = ("The high-detail 3D renderer was unavailable in this run, so "
                    "Mimforge's software renderer produced this render from the "
                    "same motion program. The in-app 3D View shows the full scene.")
            if runlog:
                runlog.log("render_qt_failed", error=str(exc)[:300])
    if images is None:
        images = _render_pil(spec, frames, stills)
        method = "software"
        note = ("Rendered by Mimforge's software renderer from the same forward "
                "kinematics and motion path as the in-app 3D view. " + note).strip()
    gif = _gif_bytes([images[f["name"]] for f in frames])
    still_out = []
    for st in stills:
        still_out.append({"title": st["step_title"], "cause_effect": st["cause_effect"],
                          "t": st["t"], "step_index": st["step_index"],
                          "moment": st.get("moment", 1), "caption": st.get("caption", ""),
                          "jpeg_bytes": _still_bytes(images[st["name"]])})
    result = {"method": method, "gif_bytes": gif, "stills": still_out,
              "frames": len(frames), "note": note,
              "gif_size": len(gif), "total_duration_s": round(spec.total_duration_s, 1)}
    if runlog:
        runlog.log("action_render", method=method, gif_frames=len(frames),
                   gif_bytes=len(gif), stills=len(still_out),
                   still_bytes=sum(len(s["jpeg_bytes"]) for s in still_out))
    return result


def save_render(render_dir, render):
    d = Path(render_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / "action.gif").write_bytes(render["gif_bytes"])
    still_meta = []
    for n, s in enumerate(render["stills"]):
        name = f"still-{n:02d}.jpg"
        (d / name).write_bytes(s["jpeg_bytes"])
        still_meta.append({"title": s["title"], "cause_effect": s["cause_effect"],
                           "t": s["t"], "step_index": s["step_index"],
                           "moment": s.get("moment", 1), "caption": s.get("caption", ""),
                           "file": name, "bytes": len(s["jpeg_bytes"])})
    meta = {"method": render["method"], "gif": "action.gif", "gif_bytes": render["gif_size"],
            "frames": render["frames"], "note": render["note"],
            "total_duration_s": render["total_duration_s"], "stills": still_meta}
    (d / "render.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return meta


def load_render(render_dir):
    d = Path(render_dir)
    meta_file = d / "render.json"
    if not meta_file.exists():
        return None
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    stills = []
    for s in meta["stills"]:
        f = d / s["file"]
        if f.exists():
            stills.append({**s, "jpeg_bytes": f.read_bytes()})
    gif = (d / meta["gif"]).read_bytes() if (d / meta["gif"]).exists() else b""
    return {"method": meta["method"], "gif_bytes": gif, "stills": stills,
            "frames": meta["frames"], "note": meta["note"],
            "gif_size": len(gif), "total_duration_s": meta.get("total_duration_s", 0)}


def render_html_section(render, e) -> str:
    """Blueprint HTML for the 3D action render (embedded, self-contained)."""
    if not render or not render.get("gif_bytes"):
        return ("<h2>3D Action Render</h2><div class='card'><p class='note'>"
                "The 3D action render could not be produced in this run; use the "
                "in-app 3D View to watch the robot perform the task.</p></div>")
    gif_b64 = base64.b64encode(render["gif_bytes"]).decode()
    stills_html = ""
    for s in render["stills"]:
        b64 = base64.b64encode(s["jpeg_bytes"]).decode()
        stills_html += (
            f"<figure class='still'><img src='data:image/jpeg;base64,{b64}' "
            f"alt='3D render — step {s['step_index'] + 1}: {e(s['title'])}'>"
            f"<figcaption><b>Step {s['step_index'] + 1} — {e(s['title'])}</b> "
            f"<span class='note'>contact moment {s.get('moment', 1)}/3 · t={s['t']:.1f} s</span><br>"
            f"<span class='note'>{e(s.get('caption', '')) or e(s['cause_effect']) or '—'}</span></figcaption></figure>")
    return f"""
<h2 id="action-render">3D Action Render — Robot Performing the Task</h2>
<div class="card">
<img class="render-gif" src="data:image/gif;base64,{gif_b64}" alt="Animated 3D render of the robot performing the task">
<p class="note">{e(render['note'])} Animation: {render['frames']} frames over the
{render['total_duration_s']:.0f} s motion program ({render['gif_size'] / 1024:.0f} KB embedded GIF).
The robot, station objects and motions come from this project's station-designed spec —
the same simulation the app plays in its 3D View.</p>
<div class="stills">{stills_html}</div>
</div>"""
