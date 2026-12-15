"""App-derived robot spec fallback.

Used only when the design station returns no usable robot spec. Builds a
task-shaped spec from the approved steps + apparatus so the flow never
shows a stock machine. Always labelled source="app-derived" in the UI
and blueprint; the Muse spec replaces it whenever the station provides
one.
"""
from __future__ import annotations

import math
import re

_KIND_HINTS = [
    ("sink", "sink"), ("tap", "tap"), ("faucet", "tap"), ("sponge", "sponge"),
    ("plate", "plate_stack"), ("bowl", "bowl"), ("pot", "pot"), ("kettle", "pot"),
    ("cup", "cup"), ("mug", "cup"), ("glass", "cup"), ("bottle", "bottle"),
    ("tray", "tray"), ("rack", "rack"),
]
_KIND_SIZE = {
    "sink": [420, 160, 320], "tap": [40, 220, 40], "sponge": [90, 30, 60],
    "plate_stack": [180, 60, 180], "bowl": [160, 70, 160], "pot": [200, 160, 200],
    "cup": [80, 90, 80], "bottle": [70, 200, 70], "tray": [260, 30, 180],
    "rack": [300, 120, 200], "generic": [120, 80, 120],
}
_KIND_COLOR = {
    "sink": "#3d454f", "tap": "#9fb3c0", "sponge": "#e8c832", "plate_stack": "#e8eef2",
    "bowl": "#d7dde3", "pot": "#6b7680", "cup": "#cfe3ea", "bottle": "#7fb069",
    "tray": "#5a646e", "rack": "#4a545e", "generic": "#8a929a",
}
_EFFECTOR_HINTS = [
    ("sponge", "sponge_gripper"), ("scrub", "sponge_gripper"), ("wash", "sponge_gripper"),
    ("pour", "pour_spout"), ("plate", "plate_gripper"), ("scoop", "scoop"),
    ("brush", "brush"), ("cup", "two_finger"),
]


def _kind_for(name):
    low = name.lower()
    for hint, kind in _KIND_HINTS:
        if hint in low:
            return kind
    return "generic"


def _effector_for(text):
    low = text.lower()
    for hint, eff in _EFFECTOR_HINTS:
        if hint in low:
            return eff
    return "generic_gripper"


def build_spec_from_steps(task_name, steps, apparatus):
    """steps: approved Step objects; apparatus: list of names."""
    objects = []
    seen = set()
    names = [str(a) for a in (apparatus or [])]
    for s in steps:
        for word in re.findall(r"[A-Za-z]+", s.title + " " + s.detail):
            if _kind_for(word) != "generic" and word.lower() not in seen:
                names.append(word)
    for name in names:
        kind = _kind_for(name)
        key = (kind, name.lower())
        if key in seen or len(objects) >= 8:
            continue
        seen.add(key)
        i = len(objects)
        x = -240 + (i % 4) * 140
        z = -90 + (i // 4) * 180
        objects.append({"name": name[:60], "kind": kind,
                        "position_mm": [x, 0, z], "size_mm": _KIND_SIZE[kind],
                        "color": _KIND_COLOR[kind]})
    if not objects:
        objects.append({"name": "work surface tray", "kind": "tray",
                        "position_mm": [0, 0, 0], "size_mm": _KIND_SIZE["tray"],
                        "color": _KIND_COLOR["tray"]})
    base = [320, 0, 40]
    l1, l2, l3 = 260, 240, 130

    def aim(obj, hover_mm=70):
        """2-link IK: effector hovers hover_mm above the object top."""
        dx = obj["position_mm"][0] - base[0]
        dz = obj["position_mm"][2] - base[2]
        yaw = math.degrees(math.atan2(dz, -dx)) if (dx or dz) else 0
        r = math.hypot(dx, dz)
        y_t = obj["position_mm"][1] + obj["size_mm"][1] + hover_mm - 60  # rel. shoulder pivot
        a3 = math.radians(-75)  # tool pitched down toward the object
        r2 = r - l3 * math.cos(a3)
        y2 = y_t - l3 * math.sin(a3)
        d = min(math.hypot(r2, y2), l1 + l2 - 15)
        scale = d / max(math.hypot(r2, y2), 1e-6)
        r2, y2 = r2 * scale, y2 * scale
        cos_a = max(-1.0, min(1.0, (l1 * l1 + d * d - l2 * l2) / (2 * l1 * d)))
        a1 = math.atan2(y2, r2) + math.acos(cos_a)
        a2 = math.atan2(y2 - l1 * math.sin(a1), r2 - l1 * math.cos(a1))
        shoulder = max(-10.0, min(120.0, math.degrees(a1)))
        elbow = max(-140.0, min(140.0, math.degrees(a2 - a1)))
        wrist = max(-120.0, min(120.0, math.degrees(a3) - math.degrees(a2)))
        return yaw, shoulder, elbow, wrist

    motions = []
    for i, s in enumerate(steps):
        stext = (s.title + " " + s.detail).lower()
        obj = None
        for o in objects:  # worked item named in the step wins over cycling
            if o["kind"] in ("bowl", "plate_stack", "cup", "pot", "tray") and (
                    o["name"].lower() in stext or o["kind"] in stext
                    or ("plate" in stext and o["kind"] == "plate_stack")):
                obj = o
                break
        if obj is None:
            for o in objects:
                if o["name"].lower() in stext and o["kind"] not in ("tap", "sink"):
                    obj = o
                    break
        if obj is None:
            obj = objects[i % len(objects)]
        yaw, sh, el, wr = aim(obj)
        text = (s.title + " " + s.detail).lower()
        scrubbing = any(w in text for w in ("scrub", "wash", "wipe", "rub"))
        pouring = "pour" in text
        kfs = [
            {"t": 0.0, "base_yaw": yaw, "shoulder": sh + 18, "elbow": el + 25,
             "wrist": 10, "gripper": 0.0, "note": f"approach {obj['name']}"},
            {"t": 0.3, "base_yaw": yaw, "shoulder": sh, "elbow": el,
             "wrist": wr - 35 if pouring else wr, "gripper": 1.0,
             "note": s.title[:80]},
        ]
        if scrubbing:
            kfs.append({"t": 0.55, "base_yaw": yaw - 9, "shoulder": sh + 4, "elbow": el - 6,
                        "wrist": wr, "gripper": 1.0, "note": "scrub stroke"})
            kfs.append({"t": 0.8, "base_yaw": yaw + 9, "shoulder": sh + 4, "elbow": el - 6,
                        "wrist": wr, "gripper": 1.0, "note": "scrub stroke"})
        kfs.append({"t": 1.0, "base_yaw": yaw, "shoulder": sh + 20, "elbow": el + 30,
                    "wrist": 10, "gripper": 0.0, "note": "withdraw"})
        motions.append({"step_title": s.title, "duration_s": 6,
                        "cause_effect": s.cause_effect, "keyframes": kfs})
    eff = _effector_for(task_name + " " + " ".join(s.title for s in steps))
    parts = [
        {"name": "base pedestal", "primitive": "cylinder", "size_mm": [150, 60, 150], "attach": "base", "color": "#454f59", "material": "cast aluminium", "mass_g": 900},
        {"name": "yaw turntable", "primitive": "cylinder", "size_mm": [110, 40, 110], "attach": "base", "color": "#5a646e", "material": "aluminium", "mass_g": 350},
        {"name": "shoulder housing", "primitive": "box", "size_mm": [90, 110, 90], "attach": "link1", "color": "#00b8cc", "material": "ABS shell", "mass_g": 220},
        {"name": "upper arm", "primitive": "box", "size_mm": [55, l1, 55], "attach": "link1", "color": "#8a929a", "material": "aluminium extrusion", "mass_g": 480},
        {"name": "elbow joint", "primitive": "sphere", "size_mm": [70, 70, 70], "attach": "link2", "color": "#d7dde3", "material": "steel", "mass_g": 180},
        {"name": "forearm", "primitive": "box", "size_mm": [45, l2, 45], "attach": "link2", "color": "#00e5ff", "material": "aluminium extrusion", "mass_g": 390},
        {"name": "wrist joint", "primitive": "sphere", "size_mm": [55, 55, 55], "attach": "link3", "color": "#d7dde3", "material": "steel", "mass_g": 120},
        {"name": "tool mount", "primitive": "box", "size_mm": [40, l3, 40], "attach": "link3", "color": "#454f59", "material": "aluminium", "mass_g": 150},
        {"name": "end effector", "primitive": "box", "size_mm": [70, 60, 30], "attach": "effector", "color": "#d94d33", "material": "food-safe polymer", "mass_g": 90},
    ]
    return {
        "name": f"{task_name or 'Task'} robot (app-derived)",
        "summary": "App-derived specification built from the approved steps because the design station returned no robot spec.",
        "station": {"bench_mm": {"w": 900, "d": 520, "h": 40}, "objects": objects},
        "arm": {"base_position_mm": base, "link_lengths_mm": [l1, l2, l3],
                "joint_limits_deg": {"base_yaw": [-170, 170], "shoulder": [-10, 120],
                                     "elbow": [-140, 140], "wrist": [-120, 120]}},
        "end_effector_spec": {"type": eff, "description": f"{eff.replace('_', ' ')} selected from the task actions"},
        "parts": parts, "motions": motions,
        "safety": {"max_tool_speed_mm_s": 150, "workspace_mm": [900, 600, 520],
                   "estop": "Category-0 stop on heartbeat loss (QNX safety monitor)",
                   "limits": ["tool speed <= 150 mm/s", "joint soft limits enforced by controller",
                              "two-process heartbeat supervision"]},
    }


def ik_pose(base, links, target_xyz, wrist_pitch_deg=-75.0, limits=None):
    """Joint angles (yaw, shoulder, elbow, wrist) placing the effector at target."""
    l1, l2, l3 = links
    dx = target_xyz[0] - base[0]
    dz = target_xyz[2] - base[2]
    yaw = math.degrees(math.atan2(dz, -dx)) if (dx or dz) else 0.0
    r = math.hypot(dx, dz)
    y_t = target_xyz[1] - 60  # relative to shoulder pivot (base y + 60)
    a3 = math.radians(wrist_pitch_deg)
    r2 = r - l3 * math.cos(a3)
    y2 = y_t - l3 * math.sin(a3)
    d = min(math.hypot(r2, y2), l1 + l2 - 15)
    scale = d / max(math.hypot(r2, y2), 1e-6)
    r2, y2 = r2 * scale, y2 * scale
    cos_a = max(-1.0, min(1.0, (l1 * l1 + d * d - l2 * l2) / (2 * l1 * d))) if d > 0 else 1.0
    lim = limits or {"base_yaw": (-180, 180), "shoulder": (-10, 120), "elbow": (-140, 140), "wrist": (-120, 120)}

    def candidate(sign):
        a1 = math.atan2(y2, r2) + sign * math.acos(cos_a)
        a2 = math.atan2(y2 - l1 * math.sin(a1), r2 - l1 * math.cos(a1))
        sh, el, wr = math.degrees(a1), math.degrees(a2 - a1), wrist_pitch_deg - math.degrees(a2)
        viol = 0.0
        for v, key in ((sh, "shoulder"), (el, "elbow"), (wr, "wrist")):
            lo, hi = lim[key]
            viol += max(0.0, lo - v) + max(0.0, v - hi)
        return viol, sh, el, wr

    # elbow-up and elbow-down: take whichever respects the joint limits
    _, shoulder, elbow, wrist = min((candidate(1), candidate(-1)), key=lambda c: c[0])
    yaw = max(lim["base_yaw"][0], min(lim["base_yaw"][1], yaw))
    shoulder = max(lim["shoulder"][0], min(lim["shoulder"][1], shoulder))
    elbow = max(lim["elbow"][0], min(lim["elbow"][1], elbow))
    wrist = max(lim["wrist"][0], min(lim["wrist"][1], wrist))
    return yaw, shoulder, elbow, wrist


_VERB_TARGETS = [
    ("rinse", ("tap", "sink")), ("wet", ("tap", "sink")), ("under tap", ("tap",)),
    ("scrub", ("bowl", "plate_stack", "sink")), ("wash", ("sink", "bowl")),
    ("soap", ("bottle", "sponge")), ("sponge", ("sponge",)),
    ("rack", ("rack", "tray")), ("place", ("rack", "tray")),
    ("pour", ("cup", "pot", "bowl")), ("plate", ("plate_stack",)),
    ("bowl", ("bowl",)), ("cup", ("cup",)), ("pot", ("pot",)),
]


_WORK_KINDS = ("bowl", "plate_stack", "cup", "pot", "tray")


def _work_item_in(spec, text):
    for o in spec.objects:
        if o["kind"] in _WORK_KINDS and (o["name"].lower() in text or o["kind"] in text
                                         or ("plate" in text and o["kind"] == "plate_stack")):
            return o
    return None


def _target_object(spec, motion, keyframe):
    note = keyframe.note.lower()
    title = motion.step_title.lower()
    text = title + " " + motion.cause_effect.lower()
    if any(w in (text + note) for w in ("sweep", "broom", "brush", "grasp")):
        ground = _ground_object(spec)
        if ground:
            return ground
    scrub_like = any(w in (text + note) for w in ("scrub", "wash", "wipe", "rub", "rinse"))
    if scrub_like:
        item = _work_item_in(spec, text) or _work_item_in(spec, note)
        if item:
            return item
    for o in spec.objects:
        if o["name"].lower() in note and o["kind"] not in ("tap", "sink"):
            return o
    for verb, kinds in _VERB_TARGETS:
        if verb in note:
            for kind in kinds:
                for o in spec.objects:
                    if o["kind"] == kind:
                        return o
    item = _work_item_in(spec, text)
    if item:
        return item
    for o in spec.objects:
        if o["name"].lower() in title and o["kind"] not in ("tap", "sink"):
            return o
    for verb, kinds in _VERB_TARGETS:
        if verb in title:
            for kind in kinds:
                for o in spec.objects:
                    if o["kind"] == kind:
                        return o
    return None


def _obj_kind(spec, kinds):
    for kind in kinds:
        for o in spec.objects:
            if o["kind"] == kind:
                return o
    return None


def _contact_target(spec, motion, kf, obj):
    """World point the tool origin should reach so the held tool/item
    visibly contacts the task object (sponge bottom ~60 mm past the
    tool origin along the tool axis)."""
    text = (kf.note + " " + motion.step_title).lower()
    top = obj["position_mm"][1] + obj["size_mm"][1]
    cx, cz = obj["position_mm"][0], obj["position_mm"][2]
    if kf.t < 0.28:
        return [cx, top + 115, cz], -75.0          # approach hover
    if kf.t >= 0.9:
        return [cx, top + 95, cz], -75.0           # withdraw
    # contact phase
    if any(w in text for w in ("rinse", "wet", "under tap", "running tap")):
        tap = _obj_kind(spec, ("tap",))
        if tap:
            return [tap["position_mm"][0], tap["position_mm"][1] + 130,
                    tap["position_mm"][2] + 160], -80.0   # item held under spout
    if "soap" in text and "sponge" in text or "pour soap" in text or "dispense" in text:
        bottle = _obj_kind(spec, ("bottle",))
        if bottle:
            return [bottle["position_mm"][0],
                    bottle["position_mm"][1] + bottle["size_mm"][1] + 45,
                    bottle["position_mm"][2]], -75.0        # sponge under nozzle
    if any(w in text for w in ("rack", "place")):
        rack = _obj_kind(spec, ("rack", "tray"))
        if rack:
            return [rack["position_mm"][0],
                    rack["position_mm"][1] + rack["size_mm"][1] + 75,
                    rack["position_mm"][2]], -75.0
    if "pour" in text:
        return [cx, top + 150, cz], -110.0
    if any(w in text for w in ("scrub", "wash", "wipe", "rub")):
        sink = _obj_kind(spec, ("sink",))
        if sink and obj["kind"] in ("bowl", "plate_stack", "cup", "pot"):
            # the item is worked on in the sink (matches taskfx state)
            work_y = sink["position_mm"][1] + 25
            item_top = work_y + (16 if obj["kind"] == "plate_stack" else obj["size_mm"][1])
            return [sink["position_mm"][0] - 30, item_top + 58,
                    sink["position_mm"][2] + 5], -75.0
    return [cx, top + 58, cz], -75.0               # tool contact


def _solve(spec, target, pitch, base=None):
    return ik_pose(base or spec.base_position_mm, spec.link_lengths_mm, target, pitch,
                   limits={k: tuple(v) for k, v in spec.joint_limits_deg.items()})


def _ground_object(spec):
    for o in spec.objects:
        if o["kind"] in ("ground", "floor") or any(
                h in o["name"].lower() for h in ("ground", "floor", "dirt", "yard", "surface")):
            return o
    return None


def _soil_object(spec):
    """Earthwork surface for digging strokes (channel bank, soil
    bed, mud): ground/floor kinds first, then soil-named objects."""
    ground = _ground_object(spec)
    if ground:
        return ground
    for o in spec.objects:
        if any(h in o["name"].lower() for h in
               ("bank", "channel", "soil", "mud", "furrow", "earth", "bed")) \
                and o["kind"] not in ("tap", "sink", "bottle", "sponge"):
            return o
    return None


def _press_object(spec):
    """Work surface for press/flatten strokes (dough slab, board):
    press/dough-named objects, never fixtures like taps or sinks."""
    for o in spec.objects:
        if any(h in o["name"].lower() for h in
               ("dough", "press", "slab", "board", "flatbread", "roti", "chapati")) \
                and o["kind"] not in ("tap", "sink", "bottle", "sponge"):
            return o
    return None


# gripper -> blade centre of the rendered hand tool (RobotScene tool
# model: blade at 27 scene units, 0.32 u/mm). A short-handled tool:
# station arms' joint limits cannot place a long tool's blade on a
# close-in work surface, a trowel-length tool they can.
_TOOL_BLADE_MM = 85.0


def _blade_point(spec, base, yaw, sh, el, wr):
    """World blade-centre point for a pose (patch offset applied)."""
    pose = {"base_yaw": yaw, "shoulder": sh, "elbow": el,
            "wrist": wr, "gripper": 1.0}
    eff = spec.effector_position(pose)
    a3 = math.radians(sh + el + wr)
    yr = math.radians(yaw)
    ax = [-math.cos(yr) * math.cos(a3), math.sin(a3),
          math.sin(yr) * math.cos(a3)]
    blade = [eff[j] + ax[j] * _TOOL_BLADE_MM for j in range(3)]
    blade[0] += base[0] - spec.base_position_mm[0]
    return blade


def _dig_stroke_pose(spec, base, tip):
    """Joint pose whose held-tool blade lands closest to `tip`.

    Tries tool pitches the arm's joint limits can actually hold,
    back-solves the gripper point from the blade point, refines it
    against the solved pose's real tool axis, and scores each
    candidate by forward kinematics (IK clamping included). Blade
    depth error counts double: a buried or hovering blade reads as
    not digging."""
    best = None
    for pitch in (-55.0, -50.0, -45.0, -40.0, -35.0, -30.0):
        yaw0, _, _, _ = _solve(spec, tip, pitch, base=base)
        for scale in (0.7, 0.85, 1.0, 1.15, 1.3):
            for dyaw in (-20.0, -10.0, 0.0, 10.0, 20.0):
                a3 = math.radians(pitch)
                yr = math.radians(yaw0 + dyaw)
                axis = [-math.cos(yr) * math.cos(a3), math.sin(a3),
                        math.sin(yr) * math.cos(a3)]
                grip = [tip[j] - axis[j] * _TOOL_BLADE_MM * scale for j in range(3)]
                yaw, sh, el, wr = _solve(spec, grip, pitch, base=base)
                blade = _blade_point(spec, base, yaw, sh, el, wr)
                err = ((blade[0] - tip[0]) ** 2 + 2.0 * (blade[1] - tip[1]) ** 2
                       + (blade[2] - tip[2]) ** 2)
                if best is None or err < best[0]:
                    best = (err, yaw, sh, el, wr)
    _, yaw, sh, el, wr = best
    return yaw, sh, el, wr


def _patch_base(spec, patch_index):
    from .taskfx import patch_offsets
    offs = patch_offsets(spec)
    off = offs[min(patch_index, len(offs) - 1)]
    return [spec.base_position_mm[0] + off, spec.base_position_mm[1], spec.base_position_mm[2]]


def retarget_motions(spec):
    """Recompute keyframe joint angles with IK so the effector actually
    reaches — and visibly contacts — the objects Muse placed. Contact
    keyframes place the tool on the task surface; scrub motions gain
    real stroke keyframes; rinse motions gain an under-tap keyframe.
    Muse's layout, semantics and timing are kept. Returns the count
    of retargeted/inserted keyframes."""
    from .models import Keyframe
    count = 0
    patch_index = 0
    for motion in spec.motions:
        text_all = (motion.step_title + " " + motion.cause_effect + " " +
                    " ".join(k.note for k in motion.keyframes)).lower()
        scrubbing = any(w in text_all for w in ("scrub", "wash", "wipe", "rub"))
        # sweep/move detection is title-based: a grasp step whose
        # effect says "ready to sweep" must not gain sweep strokes
        title_low = motion.step_title.lower()
        sweeping = ("sweep" in title_low or "dust" in title_low) \
            and not title_low.startswith(("grasp", "pick", "grab", "hold"))
        moving = title_low.startswith("move") or any(
            w in title_low for w in ("translate", "reposition", "next patch"))
        # earthwork strokes are title-gated like sweeping ("Grasp
        # the hoe" must not gain digging strokes)
        digging = any(w in title_low for w in (
            "dig", "hoe", "mud", "soil", "channel", "shape", "shaping",
            "scrape", "shovel", "rake", "trench", "furrow", "bank",
            "earth", "clear", "plant", "mould", "mold", "level")) \
            and not title_low.startswith(("grasp", "pick", "grab", "hold")) \
            and not moving
        rinsing = any(w in text_all for w in ("rinse", "wet"))
        base = _patch_base(spec, patch_index)
        if moving:
            # lift clear, then the base carries the arm to the next patch
            patch_index += 1
            base = _patch_base(spec, patch_index)
            ground = _ground_object(spec)
            gx = (ground["position_mm"][0] if ground else 0) + (base[0] - spec.base_position_mm[0])
            gz = ground["position_mm"][2] if ground else 0
            top = (ground["position_mm"][1] + ground["size_mm"][1] + 150) if ground else 200
            yaw, sh, el, wr = _solve(spec, [gx, top, gz], -60.0, base=base)
            lim = spec.joint_limits_deg
            def _cl(v, key):
                lo, hi = lim.get(key, (-180.0, 180.0))
                return max(lo, min(hi, v))
            motion.keyframes = [
                Keyframe(t=0.0, base_yaw=yaw, shoulder=_cl(sh + 15, "shoulder"),
                         elbow=_cl(el + 20, "elbow"), wrist=wr,
                         gripper=1.0, note="lift tool clear of the surface"),
                Keyframe(t=0.5, base_yaw=yaw, shoulder=sh, elbow=el, wrist=wr,
                         gripper=1.0, note="base repositioning to the next patch"),
                Keyframe(t=1.0, base_yaw=yaw, shoulder=_cl(sh + 10, "shoulder"),
                         elbow=_cl(el + 15, "elbow"), wrist=wr,
                         gripper=1.0, note="arrived at fresh patch"),
            ]
            count += 3
            continue
        if sweeping and not any("sweep stroke" in k.note for k in motion.keyframes):
            ground = _ground_object(spec)
            if ground:
                off = base[0] - spec.base_position_mm[0]
                top = ground["position_mm"][1] + ground["size_mm"][1] + 58
                cx, cz = ground["position_mm"][0] + off, ground["position_mm"][2]
                strokes = []
                for t, (ox, oz) in ((0.35, (-70, 12)), (0.55, (70, -12)), (0.75, (-30, 30))):
                    yaw, sh, el, wr = _solve(spec, [cx + ox, top, cz + oz], -75.0, base=base)
                    strokes.append(Keyframe(t=t, base_yaw=yaw, shoulder=sh, elbow=el,
                                            wrist=wr, gripper=1.0,
                                            note=f"sweep stroke — brush contacts {ground['name']}"))
                motion.keyframes = sorted(motion.keyframes + strokes, key=lambda k: k.t)
                count += len(strokes)
        # insert digging strokes: push-pull keyframes that put the
        # tool into the soil surface, so the motion program itself
        # performs the earthwork (unseen-proof gap, 2026-12-15: the
        # station's push/pull keyframes read as near-static holds
        # because nothing put the tool visibly into the bank).
        if digging and not any("dig stroke" in k.note for k in motion.keyframes):
            soil = _soil_object(spec)
            if soil:
                off = base[0] - spec.base_position_mm[0]
                soil_top = soil["position_mm"][1] + soil["size_mm"][1]
                cx, cz = soil["position_mm"][0] + off, soil["position_mm"][2]
                strokes = []
                # Aim the tool BLADE into the soil: the rendered
                # tool extends ~85 mm past the gripper.
                # Station joint limits often clamp a nominal pitch,
                # so search pitch candidates and keep the pose whose
                # forward-kinematics blade point lands closest to
                # the desired soil point. Push-pull offsets = strokes.
                for t, (ox, oz) in ((0.38, (-35, 5)), (0.58, (35, -5)), (0.76, (-10, 18))):
                    tip = [cx + ox, soil_top - 8, cz + oz]
                    yaw, sh, el, wr = _dig_stroke_pose(spec, base, tip)
                    strokes.append(Keyframe(t=t, base_yaw=yaw, shoulder=sh, elbow=el,
                                            wrist=wr, gripper=1.0,
                                            note=f"dig stroke — tool works {soil['name']}"))
                motion.keyframes = sorted(motion.keyframes + strokes, key=lambda k: k.t)
                count += len(strokes)
        # insert scrub strokes so the motion program itself performs them
        if scrubbing and not any("scrub stroke" in k.note for k in motion.keyframes):
            obj = None
            for kf in motion.keyframes:
                obj = _target_object(spec, motion, kf)
                if obj:
                    break
            if obj:
                sink = _obj_kind(spec, ("sink",))
                if sink and obj["kind"] in ("bowl", "plate_stack", "cup", "pot"):
                    work_y = sink["position_mm"][1] + 25
                    top = work_y + (16 if obj["kind"] == "plate_stack" else obj["size_mm"][1]) + 58
                    cx, cz = sink["position_mm"][0] - 30, sink["position_mm"][2] + 5
                else:
                    top = obj["position_mm"][1] + obj["size_mm"][1] + 58
                    cx, cz = obj["position_mm"][0], obj["position_mm"][2]
                strokes = []
                for t, (ox, oz) in ((0.40, (-38, 10)), (0.58, (38, -14)), (0.74, (0, 26))):
                    yaw, sh, el, wr = _solve(spec, [cx + ox, top, cz + oz], -75.0)
                    strokes.append(Keyframe(t=t, base_yaw=yaw, shoulder=sh, elbow=el,
                                            wrist=wr, gripper=1.0,
                                            note=f"scrub stroke — sponge contacts {obj['name']}"))
                motion.keyframes = sorted(motion.keyframes + strokes, key=lambda k: k.t)
                count += len(strokes)
        # insert press strokes: repeated press-down keyframes on the
        # work surface so flattening/rolling reads as work, not a
        # hover (obbattu unseen proof, 2026-12-15: station press
        # keyframes left the gripper floating above the slab).
        pressing = any(w in title_low for w in (
            "press", "flatten", "roll out", "knead", "pat down")) \
            and not title_low.startswith(("grasp", "pick", "grab", "hold")) \
            and not moving
        if pressing and not any("press stroke" in k.note for k in motion.keyframes):
            surf = _press_object(spec)
            if surf is None:
                for kf in motion.keyframes:
                    surf = _target_object(spec, motion, kf)
                    if surf:
                        break
            if surf:
                off = base[0] - spec.base_position_mm[0]
                top = surf["position_mm"][1] + surf["size_mm"][1]
                cx, cz = surf["position_mm"][0] + off, surf["position_mm"][2]
                strokes = []
                for t, (ox, oz, dy) in ((0.38, (-24, 4, 6)), (0.58, (24, -4, 6)),
                                        (0.76, (0, 10, 4))):
                    yaw, sh, el, wr = _solve(spec, [cx + ox, top + dy, cz + oz],
                                             -80.0, base=base)
                    strokes.append(Keyframe(t=t, base_yaw=yaw, shoulder=sh, elbow=el,
                                            wrist=wr, gripper=0.15,
                                            note=f"press stroke — press {surf['name']}"))
                motion.keyframes = sorted(motion.keyframes + strokes, key=lambda k: k.t)
                count += len(strokes)
        if rinsing and not any("under tap" in k.note.lower() or "rinse" in k.note.lower()
                               for k in motion.keyframes):
            tap = _obj_kind(spec, ("tap",))
            if tap:
                yaw, sh, el, wr = _solve(
                    spec, [tap["position_mm"][0], tap["position_mm"][1] + 130,
                           tap["position_mm"][2] + 160], -80.0)
                motion.keyframes.append(Keyframe(
                    t=0.55, base_yaw=yaw, shoulder=sh, elbow=el, wrist=wr, gripper=1.0,
                    note="rinse under tap — water on"))
                motion.keyframes.sort(key=lambda k: k.t)
                count += 1
        for kf in motion.keyframes:
            if kf.note.startswith(("scrub stroke —", "sweep stroke —", "dig stroke —",
                                   "press stroke —")):
                continue  # inserted strokes are already IK-solved
            obj = _target_object(spec, motion, kf)
            if obj is None:
                continue
            target, pitch = _contact_target(spec, motion, kf, obj)
            if (sweeping and obj is _ground_object(spec)) or \
                    (digging and obj is _soil_object(spec)) or \
                    (pressing and obj is _press_object(spec)):
                # work happens at the current base patch, not patch 0
                off = base[0] - spec.base_position_mm[0]
                target = [target[0] + off, target[1], target[2]]
            yaw, sh, el, wr = _solve(spec, target, pitch, base=base)
            kf.base_yaw, kf.shoulder, kf.elbow, kf.wrist = yaw, sh, el, wr
            count += 1
    return count
