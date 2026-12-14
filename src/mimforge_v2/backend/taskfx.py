"""Visible task-performance state for the 3D simulation.

Prince's core criterion: the robot must simulate DOING the action, not
just exist near props. This module derives, for any simulation time,
the state of every task object (position, foam, cleanliness, wetness,
liquid level, held-by-gripper) and the active effects (water running,
soap dispensing, scrub contact, pouring stream) from the robot spec's
own motions — the same keyframes the QNX motion table carries.

The state is computed identically for the live 3D view, the blueprint
action render, and the software fallback renderer, so what the user
watches is what the blueprint shows.
"""
from __future__ import annotations

import math

# verb groups -> effect kinds. NOTE: "brush" is a SWEEP verb, not a
# scrub verb — a dry brush must never produce foam/suds (random-proof
# gap, 2026-12-14). Wet effects require wet evidence (see _is_wet).
_VERBS = [
    ("soap", ("soap", "dispense", "apply soap", "detergent")),
    ("sweep", ("sweep", "sweeping", "broom", "brush", "dust", "debris")),
    ("scrub", ("scrub", "wash", "wipe", "rub", "clean")),
    ("rinse", ("rinse", "wet", "under tap", "under the tap", "running tap")),
    ("pour", ("pour", "fill", "decant")),
    ("place", ("place", "rack", "put", "set down", "stack", "dry")),
    ("move", ("move to", "translate", "advance", "reposition", "next patch", "walk")),
    ("pick", ("pick", "grasp", "lift", "take", "grab", "reach", "hold")),
    ("stir", ("stir", "mix", "whisk")),
    ("cut", ("cut", "slice", "chop")),
]

_WET_KINDS = ("sink", "tap", "sponge", "bottle")
_WET_WORDS = ("water", "soap", "rinse", "wet", "dish", "suds", "foam", "detergent")
_GROUND_HINTS = ("ground", "floor", "dirt", "yard", "surface", "compound")


def human_name(name: str) -> str:
    """Scene-object identifier -> readable caption text ('dirt_ground'
    becomes 'dirt ground'). Raw identifiers never reach the user."""
    return " ".join(str(name).replace("_", " ").replace("-", " ").split())


def _is_wet(spec, text: str) -> bool:
    """Wet-task evidence: wet station objects or wet wording. Dry
    tasks (sweeping, dusting) must not inherit suds/foam effects."""
    if any(o["kind"] in _WET_KINDS for o in spec.objects):
        return True
    low = text.lower()
    return any(w in low for w in _WET_WORDS)


def _ground_for(spec):
    for o in spec.objects:
        if o["kind"] in ("ground", "floor") or any(h in o["name"].lower() for h in _GROUND_HINTS):
            return o
    return None


def patch_offsets(spec):
    """Mobile-base patch offsets (mm, x-axis) from the spec's mobile
    base; [0] for fixed-base robots."""
    mb = getattr(spec, "mobile_base", None) or {}
    if not mb:
        return [0.0]
    travel = float(mb.get("travel_mm") or 260)
    patches = max(2, min(4, int(mb.get("patches") or 3)))
    return [i * travel for i in range(patches)]

CONTACT_START = 0.28   # local step fraction where contact begins
CONTACT_END = 0.85     # local step fraction where contact ends


def _verbs_for(text: str) -> set:
    import re
    low = text.lower()
    out = set()
    for kind, words in _VERBS:
        if any(re.search(r"\b" + re.escape(w), low) for w in words):
            out.add(kind)
    if "soap" in out:
        out.discard("pour")   # dispensing soap is not pouring a drink
    if "scrub" in out:
        out.discard("stir")   # scrubbing dominates any stirring wording
    return out


def _obj_by_kind(spec, kinds):
    for kind in kinds:
        for o in spec.objects:
            if o["kind"] == kind:
                return o
    return None


def _target_for(spec, motion, verbs):
    """Primary object the step acts on (the worked item, not the tool)."""
    text = (motion.step_title + " " + motion.cause_effect).lower()
    work_kinds = ("bowl", "plate_stack", "cup", "pot", "tray")
    if "soap" in verbs and not ({"scrub", "rinse"} & verbs):
        return _obj_by_kind(spec, ("sponge", "bottle"))
    if "scrub" in verbs or "rinse" in verbs or "place" in verbs or "pick" in verbs:
        for o in spec.objects:
            if o["kind"] in work_kinds and (o["name"].lower() in text or o["kind"] in text
                                            or ("plate" in text and o["kind"] == "plate_stack")):
                return o
        item = _obj_by_kind(spec, work_kinds)
        if item:
            return item
    if "soap" in verbs:
        return _obj_by_kind(spec, ("sponge", "bottle"))
    if "pour" in verbs:
        for o in spec.objects:
            if o["kind"] in work_kinds and o["name"].lower() in text:
                return o
        return _obj_by_kind(spec, ("cup", "pot", "bowl"))
    for o in spec.objects:
        if o["name"].lower() in text and o["kind"] not in ("tap", "sink", "sponge", "bottle"):
            return o
    return spec.objects[0] if spec.objects else None


def _tool_for(spec, verbs):
    if "soap" in verbs or "scrub" in verbs:
        return _obj_by_kind(spec, ("sponge", "bottle"))
    return None


def _dest_for(spec, verbs):
    if "place" in verbs or "rinse" in verbs:
        return _obj_by_kind(spec, ("rack", "tray"))
    return None


def _spout_point(spec):
    tap = _obj_by_kind(spec, ("tap",))
    if tap:
        return [tap["position_mm"][0], tap["position_mm"][1] + tap["size_mm"][1] - 30,
                tap["position_mm"][2] + 160]
    sink = _obj_by_kind(spec, ("sink",))
    if sink:
        return [sink["position_mm"][0], sink["position_mm"][1] + sink["size_mm"][1] + 120,
                sink["position_mm"][2]]
    return None


def _lerp(a, b, f):
    return [a[i] + (b[i] - a[i]) * f for i in range(3)]


def _smooth(f):
    f = max(0.0, min(1.0, f))
    return f * f * (3 - 2 * f)


def _tool_axis(pose):
    yaw = math.radians(pose["base_yaw"])
    a3 = math.radians(pose["shoulder"] + pose["elbow"] + pose["wrist"])
    return [-math.cos(yaw) * math.cos(a3), math.sin(a3), math.sin(yaw) * math.cos(a3)]


def state_at(spec, t: float) -> dict:
    """Scene state at simulation time t (seconds)."""
    if spec is None:
        return {"objects": {}, "effects": {}, "caption": "", "stepIndex": -1}
    pose, step_index, local = spec.pose_at(t)
    eff_pos = spec.effector_position(pose)
    axis = _tool_axis(pose)

    # persistent per-object state, advanced step by step
    objs = {}
    for o in spec.objects:
        objs[o["name"]] = {
            "pos": list(o["position_mm"]), "foam": 0.0, "clean": 0.0,
            "wet": False, "liquid": 0.0, "held": False, "visible": True,
            "kind": o["kind"], "dust": 1.0, "debris": 0.0,
        }
    effects = {"waterOn": False, "soapStream": False, "pourStream": False,
               "scrubbing": False, "dusting": False, "contact": "",
               "heldTool": "", "heldItem": "", "steam": False,
               "baseOffset": [0.0, 0.0, 0.0], "mobileBase": bool(patch_offsets(spec)[-1])}
    offsets = patch_offsets(spec)
    patch_index = 0
    caption = ""
    phase = "idle"
    current_target = ""

    # step start times
    starts = []
    acc = 0.0
    for m in spec.motions:
        starts.append(acc)
        acc += max(m.duration_s, 0.1)

    for i, motion in enumerate(spec.motions):
        if i > step_index:
            break
        verbs = _verbs_for(motion.step_title + " " + motion.cause_effect + " " +
                           " ".join(k.note for k in motion.keyframes))
        target = _target_for(spec, motion, verbs)
        tool = _tool_for(spec, verbs)
        dest = _dest_for(spec, verbs)
        current = (i == step_index)
        if current and target:
            current_target = target["name"]
        lt = local if current else 1.0
        p = _smooth((lt - CONTACT_START) / (CONTACT_END - CONTACT_START)) if current else 1.0
        in_contact = current and CONTACT_START <= lt <= CONTACT_END
        if current:
            phase = "approach" if lt < CONTACT_START else ("contact" if lt <= CONTACT_END else "withdraw")

        def st(o):
            return objs[o["name"]] if o else None

        # --- soap: sponge gains foam, stream while dispensing
        if "soap" in verbs:
            sponge = _obj_by_kind(spec, ("sponge",))
            if sponge:
                s = st(sponge)
                s["foam"] = max(s["foam"], p)
                s["wet"] = True
                if current and pose["gripper"] > 0.4 and lt >= 0.2:
                    s["held"] = True
                    s["visible"] = False   # the gripper's sponge model shows it
                    s["pos"] = _lerp(s["pos"], [eff_pos[j] + axis[j] * 55 for j in range(3)], 0.85)
                    effects["heldTool"] = sponge["name"]
                if in_contact:
                    effects["soapStream"] = True
                    effects["contact"] = f"soap → {human_name(sponge['name'])}"
            if current and in_contact:
                caption = "Dispensing soap onto the sponge — foam building"

        wet = _is_wet(spec, motion.step_title + " " + motion.cause_effect)
        # sweep/move gating uses the step title only (a grasp step's
        # effect may say "ready to sweep" — that is not sweeping)
        title_text = motion.step_title.lower()
        # "Grasp the straw broom" contains "broom" but is not a
        # sweeping step: require the sweep verb, or brush+dust wording
        sweep_primary = ("sweep" in title_text or "dust" in title_text) \
            and not title_text.startswith(("grasp", "pick", "grab", "hold"))
        move_primary = title_text.startswith("move") or any(
            w in title_text for w in ("translate", "reposition", "next patch"))

        # --- sweep (dry): brush strokes move dust/debris; NO foam/suds
        if sweep_primary:
            ground = _ground_for(spec) or target
            if ground:
                s = st(ground)
                s["dust"] = min(s["dust"], 1.0 - 0.85 * p)
                s["debris"] = max(s["debris"], p)
                s["clean"] = max(s["clean"], 0.8 * p)
                broom = None
                for o in spec.objects:
                    if any(h in o["name"].lower() for h in ("broom", "brush")):
                        broom = o
                        break
                if broom and current and pose["gripper"] > 0.4:
                    bs = st(broom)
                    bs["held"] = True
                    bs["pos"] = [eff_pos[j] + axis[j] * 55 for j in range(3)]
                    effects["heldTool"] = broom["name"]
                if in_contact:
                    effects["dusting"] = True
                    effects["contact"] = f"brush on {human_name(ground['name'])}"
                    caption = (f"Sweeping the {human_name(ground['name'])} — "
                               "dust and debris moving across the surface")

        # --- move: mobile base repositions to the next work patch
        if move_primary:
            nxt = min(patch_index + 1, len(offsets) - 1)
            if current:
                f = _smooth((lt - 0.15) / 0.7)
                effects["baseOffset"] = [offsets[patch_index] + (offsets[nxt] - offsets[patch_index]) * f, 0.0, 0.0]
                if lt >= CONTACT_START:
                    caption = "Moving to the next patch — base repositioning"
                    effects["contact"] = "base repositioning"
            else:
                effects["baseOffset"] = [offsets[nxt], 0.0, 0.0]
            patch_index = nxt
        elif offsets[patch_index]:
            effects["baseOffset"] = [offsets[patch_index], 0.0, 0.0]

        # --- scrub: wet tasks foam; dry wipes clear without suds
        if "scrub" in verbs and not sweep_primary and target:
            s = st(target)
            s["clean"] = max(s["clean"], 0.15 + 0.55 * p)
            if wet:
                s["foam"] = max(s["foam"], 0.25 + 0.75 * p)
                s["wet"] = True
            else:
                s["dust"] = min(s["dust"], 1.0 - 0.7 * p)
            sponge = _obj_by_kind(spec, ("sponge",))
            if sponge:
                ss = st(sponge)
                if wet:
                    ss["foam"] = max(ss["foam"], 0.6)
                if current and pose["gripper"] > 0.4:
                    ss["held"] = True
                    ss["visible"] = False
                    ss["pos"] = [eff_pos[j] + axis[j] * 55 for j in range(3)]
                    effects["heldTool"] = sponge["name"]
            if in_contact:
                effects["scrubbing"] = True
                effects["contact"] = f"sponge on {human_name(target['name'])}"
                caption = (f"Scrubbing the {human_name(target['name'])} — suds forming on the surface"
                           if wet else
                           f"Wiping the {human_name(target['name'])} — surface clearing")
            # items being scrubbed sit in the sink, worked on at its centre
            sink = _obj_by_kind(spec, ("sink",))
            if sink and target["kind"] in ("bowl", "plate_stack", "cup", "pot"):
                work = [sink["position_mm"][0] - 30, sink["position_mm"][1] + 25,
                        sink["position_mm"][2] + 5]
                if current:
                    s["pos"] = _lerp(s["pos"], work, _smooth((lt - 0.08) / 0.25))
                else:
                    s["pos"] = work

        # --- rinse: item under the tap, water on, foam washes away
        # (in a combined scrub+rinse step the rinse phase runs second)
        if "rinse" in verbs and target:
            s = st(target)
            spout = _spout_point(spec)
            sink = _obj_by_kind(spec, ("sink",))
            combined = "scrub" in verbs
            rp = _smooth((lt - 0.55) / 0.32) if (current and combined) else p
            if spout:
                under_y = (sink["position_mm"][1] + 15) if sink else spout[1] - 190
                # items rest at distinct spots under/near the spout so a
                # rinsed bowl and a rinsing plate never occupy one point
                x_off = -75 if target["kind"] == "bowl" else (35 if target["kind"] == "plate_stack" else 0)
                under = [spout[0] + x_off, under_y, spout[2]]
                if current:
                    move = _smooth(((lt - 0.5) / 0.3) if combined else ((lt - 0.15) / 0.45))
                    s["pos"] = _lerp(s["pos"], under, move)
                    s["held"] = pose["gripper"] > 0.4 and lt < CONTACT_END and move > 0.5
                    if s["held"]:
                        effects["heldItem"] = target["name"]
                else:
                    s["pos"] = under
            s["foam"] = max(0.0, s["foam"] * (1 - rp))
            s["clean"] = max(s["clean"], 0.7 + 0.3 * rp)
            s["wet"] = True
            rinsing_now = in_contact and (not combined or lt >= 0.55)
            if rinsing_now:
                effects["waterOn"] = True
                effects["scrubbing"] = False
                effects["contact"] = f"water on {human_name(target['name'])}"
                caption = f"Rinsing the {human_name(target['name'])} under the tap — suds washing away"
            # final rinse of an item ends in the rack when a rack exists
            if dest and (i == len(spec.motions) - 1 or "place" in verbs):
                rack_top = [dest["position_mm"][0], dest["position_mm"][1] + dest["size_mm"][1],
                            dest["position_mm"][2]]
                if current:
                    place_p = _smooth((lt - 0.8) / 0.2)
                    if place_p > 0:
                        s["pos"] = _lerp(s["pos"], rack_top, place_p)
                        s["held"] = place_p < 1.0
                        caption = f"Placing the clean {human_name(target['name'])} in the rack"
                else:
                    s["pos"] = rack_top
                    s["held"] = False

        # --- pour: stream from held vessel, target fills
        if "pour" in verbs and target:
            s = st(target)
            s["liquid"] = max(s["liquid"], p)
            if in_contact:
                effects["pourStream"] = True
                effects["contact"] = f"pouring into {human_name(target['name'])}"
                caption = f"Pouring into the {human_name(target['name'])} — level rising"
                if any(w in (motion.step_title + motion.cause_effect).lower()
                       for w in ("tea", "hot", "chai", "coffee", "boil")):
                    effects["steam"] = True

        # --- place: item moves to destination and stays
        if "place" in verbs and target and dest and "rinse" not in verbs:
            s = st(target)
            rack_top = [dest["position_mm"][0], dest["position_mm"][1] + dest["size_mm"][1],
                        dest["position_mm"][2]]
            if current:
                s["pos"] = _lerp(s["pos"], rack_top, _smooth((lt - 0.2) / 0.6))
                s["held"] = pose["gripper"] > 0.4 and lt < 0.85
                if s["held"]:
                    effects["heldItem"] = target["name"]
                if in_contact:
                    caption = f"Placing the {human_name(target['name'])} in the {human_name(dest['name'])}"
            else:
                s["pos"] = rack_top
                s["held"] = False

        # --- pick: item attaches to the gripper (never overrides a
        # sweep/scrub contact caption: "Grasp broom and sweep" is a
        # sweeping step, not a holding step)
        if "pick" in verbs and target and not sweep_primary and not move_primary \
                and not ({"scrub", "rinse", "place", "pour", "soap"} & verbs):
            s = st(target)
            if current and pose["gripper"] > 0.4 and lt >= 0.25:
                s["held"] = True
                s["pos"] = [eff_pos[j] + axis[j] * 80 for j in range(3)]
                effects["heldItem"] = target["name"]
                if in_contact:
                    effects["contact"] = f"gripper holding {human_name(target['name'])}"
                    caption = f"Holding the {human_name(target['name'])}"

        # --- stir: tool circles inside target, liquid swirls (steam if hot)
        if "stir" in verbs and target:
            s = st(target)
            s["liquid"] = max(s["liquid"], 0.6)
            if in_contact:
                effects["contact"] = f"stirring {human_name(target['name'])}"
                caption = f"Stirring the {human_name(target['name'])}"

        if current and not caption:
            caption = motion.step_title

    # water also runs during wet steps without an explicit rinse verb
    if step_index >= 0:
        m = spec.motions[step_index]
        if "wet" in (m.step_title + m.cause_effect).lower() and phase == "contact":
            effects["waterOn"] = True

    off = effects["baseOffset"]
    eff_pos = [eff_pos[0] + off[0], eff_pos[1] + off[1], eff_pos[2] + off[2]]
    return {
        "objects": objs, "effects": effects, "caption": caption,
        "stepIndex": step_index, "localT": local, "phase": phase,
        "effectorPos": eff_pos, "pose": pose, "targetName": current_target,
    }


def contact_frames(spec, per_step=3):
    """Times of mid-action contact moments: 2-3 per step for stills."""
    out = []
    acc = 0.0
    for m in spec.motions:
        d = max(m.duration_s, 0.1)
        for f in (0.38, 0.58, 0.76)[:per_step]:
            out.append(acc + f * d)
        acc += d
    return out
