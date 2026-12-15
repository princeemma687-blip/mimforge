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
    ("kick", ("kick", "juggle", "juggling", "pass", "shoot", "dribble",
              "keep up", "keep-up", "header", "volley")),
    # earthwork: digging/shaping soil with a hand tool (hoe, shovel).
    # Without this group a "Work mud with hoe" step fell through to
    # the pick/hold branch via keyframe-note wording ("reach bank")
    # and the sim showed the robot "Holding the flow" (unseen-proof
    # gap, 2026-12-15).
    ("dig", ("dig", "digging", "hoe", "hoeing", "shovel", "spade", "rake",
             "scrape", "scraping", "trench", "furrow", "channel", "soil",
             "mud", "earth", "mould", "mold", "shape", "shaping")),
    # press/flatten work on a surface (dough, flatbread) and cooking
    # on a hot surface: without these the obbattu unseen proof
    # showed a hovering gripper and a cold griddle (2026-12-15).
    ("press", ("press", "pressing", "flatten", "roll out", "knead",
               "pat down", "rolling pin")),
    ("cook", ("cook", "cooking", "fry", "frying", "grill", "bake",
              "baking", "roast", "toast", "flip", "griddle")),
]

_SOIL_HINTS = ("bank", "channel", "soil", "mud", "ground", "earth",
               "dirt", "furrow", "bed", "floor", "yard")
_WATER_HINTS = ("flow", "water", "stream", "channel", "irrigat")
_TOOL_HINTS = ("hoe", "shovel", "spade", "rake", "fork", "trowel",
               "broom", "brush", "hammer", "knife", "saw", "axe",
               "machete", "cutlass", "sickle", "pickaxe", "watering")

_WET_KINDS = ("sink", "tap", "sponge", "bottle")
_WET_WORDS = ("water", "soap", "rinse", "wet", "dish", "suds", "foam", "detergent")
_GROUND_HINTS = ("ground", "floor", "dirt", "yard", "surface", "compound")


def human_name(name: str) -> str:
    """Scene-object identifier -> readable caption text ('dirt_ground'
    becomes 'dirt ground'). Raw identifiers never reach the user."""
    return " ".join(str(name).replace("_", " ").replace("-", " ").split())


def _tool_label(name: str) -> str:
    """Caption label for a hand tool: station fixture suffixes
    ('hoe_stand', 'sponge_holder') name the fixture, not the tool
    in the gripper — captions say 'the hoe', not 'the hoe stand'."""
    label = str(name)
    for suffix in ("_stand", "_holder", "_rack", "_rest"):
        if label.lower().endswith(suffix):
            label = label[: -len(suffix)]
            break
    return human_name(label)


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


def _soil_for(spec):
    """The earthwork surface a digging step acts on (channel bank,
    soil bed, mud). Station designs name it bank/channel/soil and
    kind it tray/ground/generic — never a vessel."""
    for o in spec.objects:
        if o["kind"] in ("ground", "floor"):
            return o
    for o in spec.objects:
        if any(h in o["name"].lower() for h in _SOIL_HINTS) \
                and o["kind"] not in ("tap", "sink", "bottle", "sponge"):
            return o
    return None


_EARTHWORK_HINTS = ("bank", "channel", "soil", "mud", "furrow", "flow",
                    "stream", "earth", "dirt", "ground")


def _is_soil_or_water(o) -> bool:
    """Earthwork surfaces (channel bank, soil, the water flow) are
    worked in place, never items the gripper picks up and holds.
    Deliberately narrower than "mentions water": a water bowl or
    watering can stays a normal holdable item."""
    if o is None:
        return False
    if o["kind"] in ("ground", "floor", "sink", "tap"):
        return True
    name = o["name"].lower()
    return any(h in name for h in _EARTHWORK_HINTS)


def _tool_object_for(spec, text=""):
    """Hand-tool station object (hoe, shovel, rake...), preferring
    one named in the step text."""
    low = (text or "").lower()
    named = None
    any_tool = None
    for o in spec.objects:
        name = o["name"].lower()
        if any(h in name for h in _TOOL_HINTS) and not _is_soil_or_water(o):
            if any_tool is None:
                any_tool = o
            if name in low:
                named = o
    return named or any_tool


def _water_evidence(spec, text="") -> bool:
    low = (text or "").lower()
    if any(h in low for h in ("irrigat", "water", "channel", "flow")):
        return True
    return any(any(h in o["name"].lower() for h in _WATER_HINTS)
               for o in spec.objects)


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


_FIXED_HINTS = ("griddle", "stove", "oven", "slab", "cooker", "sink", "tap")


def _is_fixed_apparatus(obj) -> bool:
    """Station fixtures that are never carried: a 'Set down the
    flat griddle' step must not show the robot carrying the
    griddle (obbattu unseen proof, 2026-12-15)."""
    if obj is None:
        return False
    if obj["kind"] in ("sink", "tap"):
        return True
    return any(h in obj["name"].lower() for h in _FIXED_HINTS)


def _target_for(spec, motion, verbs):
    """Primary object the step acts on (the worked item, not the tool)."""
    text = (motion.step_title + " " + motion.cause_effect).lower()
    work_kinds = ("bowl", "plate_stack", "cup", "pot", "tray")
    grasp_title = motion.step_title.lower().startswith(
        ("grasp", "pick", "grab", "hold", "take", "lift"))
    if "dig" in verbs and not grasp_title:
        soil = _soil_for(spec)
        if soil is not None:
            return soil
    if "press" in verbs and not grasp_title:
        for o in spec.objects:
            if any(h in o["name"].lower() for h in
                   ("dough", "press", "slab", "board", "flatbread")) \
                    and o["kind"] not in ("tap", "sink", "bottle", "sponge"):
                return o
    if "cook" in verbs and not grasp_title:
        for o in spec.objects:
            if any(h in o["name"].lower() for h in
                   ("griddle", "pan", "stove", "oven", "tawa", "skillet")) \
                    or o["kind"] in ("pot",):
                return o
    if "pick" in verbs and not ({"scrub", "rinse", "place", "pour", "soap"} & verbs):
        # A grasp step acts on the named tool/item ("Grasp the hoe"),
        # never on a soil/water surface that merely appears in the
        # effect wording ("...over muddy bank").
        tool = _tool_object_for(spec, text)
        if tool is not None:
            return tool
        for o in spec.objects:
            if o["name"].lower() in text and not _is_soil_or_water(o) \
                    and o["kind"] not in ("tap", "sink", "sponge", "bottle"):
                return o
    if "soap" in verbs and not ({"scrub", "rinse"} & verbs):
        return _obj_by_kind(spec, ("sponge", "bottle"))
    if "scrub" in verbs or "rinse" in verbs or "place" in verbs or "pick" in verbs:
        for o in spec.objects:
            if o["kind"] in work_kinds and not _is_soil_or_water(o) \
                    and (o["name"].lower() in text or o["kind"] in text
                         or ("plate" in text and o["kind"] == "plate_stack")):
                return o
        for o in spec.objects:
            if o["kind"] in work_kinds and not _is_soil_or_water(o):
                return o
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
               "scrubbing": False, "dusting": False, "digging": False,
               "contact": "",
               "heldTool": "", "heldItem": "", "steam": False,
               "baseOffset": [0.0, 0.0, 0.0], "mobileBase": bool(patch_offsets(spec)[-1])}
    offsets = patch_offsets(spec)
    patch_index = 0
    held_tool = None   # hand tool grasped in an earlier step, still in hand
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
        # earthwork is title-gated like sweeping: "Grasp the hoe" is
        # not digging, "Work mud with hoe" is.
        dig_primary = any(w in title_text for w in (
            "dig", "hoe", "mud", "soil", "channel", "shape", "shaping",
            "scrape", "shovel", "rake", "trench", "furrow", "bank",
            "earth", "clear", "plant", "mould", "mold", "level",
            "pack")) \
            and not title_text.startswith(("grasp", "pick", "grab", "hold")) \
            and not move_primary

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

        # --- dig: hand tool works soil/channel; soil shifts, the
        # bank takes shape, irrigation water runs along the channel.
        # The tool grasped earlier stays in the gripper (see the
        # held-tool handling below) — never "holding" the soil.
        if dig_primary:
            soil = _soil_for(spec) or (target if target and _is_soil_or_water(target) else None)
            tool_obj = held_tool or _tool_object_for(
                spec, motion.step_title + " " + motion.cause_effect)
            water = _water_evidence(spec, motion.step_title + " " + motion.cause_effect)
            if soil:
                s = st(soil)
                s["debris"] = max(s["debris"], p)          # soil moved aside
                s["dust"] = min(s["dust"], 1.0 - 0.5 * p)  # loose surface worked
                s["clean"] = max(s["clean"], 0.6 * p)      # channel cleared
                if water:
                    s["wet"] = True
                    s["liquid"] = max(s["liquid"], 0.5 * p)
                if in_contact:
                    effects["digging"] = True
                    effects["dusting"] = True   # soil puffs at the tool
                    tool_name = _tool_label(tool_obj["name"]) if tool_obj else "tool"
                    soil_name = human_name(soil["name"])
                    shaping = any(w in title_text for w in
                                  ("shape", "shaping", "mould", "mold", "level", "press"))
                    effects["contact"] = f"{tool_name} in {soil_name}"
                    if shaping:
                        caption = (f"Shaping the {soil_name} — bank pressed into form"
                                   + (", water directed along the channel" if water else ""))
                    else:
                        caption = (f"Digging the {soil_name} with the {tool_name} — "
                                   "soil shifting, channel clearing"
                                   + (" as water flows through" if water else ""))
                    if water:
                        effects["waterOn"] = True

        # --- press/flatten: repeated presses spread the worked
        # item on its surface (dough sheet forming). Title-gated
        # like digging: "Grasp dough for pressing" is a grasp.
        press_primary = any(w in title_text for w in (
            "press", "flatten", "roll out", "knead", "pat down")) \
            and not title_text.startswith(("grasp", "pick", "grab", "hold")) \
            and not move_primary and not dig_primary
        if press_primary and target:
            s = st(target)
            s["clean"] = max(s["clean"], 0.2 + 0.8 * p)
            if current and in_contact:
                effects["contact"] = f"pressing {human_name(target['name'])}"
                item = "dough" if "dough" in (motion.step_title + motion.cause_effect).lower() \
                    else human_name(target["name"])
                caption = f"Pressing the {item} flat — sheet spreading under the press"

        # --- cook: hot-surface work steams and browns
        if "cook" in verbs and target and not dig_primary:
            s = st(target)
            s["clean"] = max(s["clean"], 0.3 + 0.7 * p)
            if current:
                effects["steam"] = True
                if in_contact:
                    effects["contact"] = f"on the {human_name(target['name'])} (hot)"
                    caption = (f"Cooking on the {human_name(target['name'])} — "
                               "steam rising as the bread browns")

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

        # --- place: item moves to destination and stays. Not a
        # place when target IS the destination ("Place and pack
        # mud" on the mud bank is packing, handled by the dig
        # block) — that produced "Placing the mud bank in the
        # mud bank".
        if "place" in verbs and target and dest and target is not dest \
                and not dig_primary and not _is_fixed_apparatus(target) \
                and "rinse" not in verbs:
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

        # --- kick/juggle/pass: the ball itself moves — hops in place
        # while juggled, arcs through the air when passed or shot.
        # Without this the ball sat static and occluded (football
        # proof, 2026-12-14).
        if "kick" in verbs:
            ball = None
            for o in spec.objects:
                if o["kind"] == "ball" or "ball" in o["name"].lower():
                    ball = o
                    break
            if ball:
                s = st(ball)
                start = list(ball["position_mm"])
                text_low = (motion.step_title + " " + motion.cause_effect).lower()
                juggling = any(w in text_low for w in
                               ("juggle", "juggling", "keep up", "keep-up"))
                # destination: farthest other station object (a cone /
                # teammate marker), else the mirrored side of the bench
                dest_pos = [-start[0], start[1], start[2]]
                best_d = -1.0
                for o in spec.objects:
                    if o is ball or o["kind"] in ("tray", "ground", "floor"):
                        continue
                    d = sum((o["position_mm"][j] - start[j]) ** 2 for j in range(3))
                    if d > best_d:
                        best_d = d
                        dest_pos = [o["position_mm"][0], start[1], o["position_mm"][2]]
                if juggling:
                    if current:
                        # two parabolic hops across the contact window
                        f = max(0.0, min(1.0, (lt - CONTACT_START) /
                                         (CONTACT_END - CONTACT_START)))
                        hop_phase = (f * 2.0) % 1.0
                        hop = 110.0 * 4.0 * hop_phase * (1.0 - hop_phase)
                        s["pos"] = [start[0], start[1] + hop, start[2]]
                        if in_contact:
                            effects["contact"] = f"paddle tapping {human_name(ball['name'])}"
                            caption = (f"Juggling the {human_name(ball['name'])} — "
                                       "taps keep it airborne")
                    else:
                        s["pos"] = start
                else:
                    if current:
                        f = _smooth((lt - CONTACT_START) /
                                    (CONTACT_END - CONTACT_START))
                        arc = 130.0 * 4.0 * f * (1.0 - f)
                        pos = _lerp(start, dest_pos, f)
                        s["pos"] = [pos[0], pos[1] + arc, pos[2]]
                        if in_contact:
                            effects["contact"] = f"kicking {human_name(ball['name'])}"
                            caption = (f"Kicking the {human_name(ball['name'])} across — "
                                       "ball travelling through the air")
                    else:
                        s["pos"] = dest_pos

        # --- pick: item attaches to the gripper (never overrides a
        # sweep/scrub/dig contact caption: "Grasp broom and sweep"
        # is a sweeping step, not a holding step). Grasping a hand
        # tool (hoe, shovel...) puts the TOOL in hand: it stays
        # held through later work steps instead of the sim claiming
        # the robot holds the soil or the water.
        if "pick" in verbs and target and not sweep_primary and not move_primary \
                and not dig_primary and not _is_fixed_apparatus(target) \
                and not ({"scrub", "rinse", "place", "pour", "soap"} & verbs):
            s = st(target)
            is_tool = any(h in target["name"].lower() for h in _TOOL_HINTS) \
                and not _is_soil_or_water(target)
            if is_tool and (not current or (pose["gripper"] > 0.4 and lt >= 0.25)):
                held_tool = target
            if current and pose["gripper"] > 0.4 and lt >= 0.25:
                s["held"] = True
                s["pos"] = [eff_pos[j] + axis[j] * 80 for j in range(3)]
                if is_tool:
                    s["visible"] = False   # the gripper's tool model shows it
                    effects["heldTool"] = target["name"]
                    if in_contact:
                        effects["contact"] = f"gripper grasping {human_name(target['name'])}"
                        caption = f"Grasping the {_tool_label(target['name'])} — tool in hand"
                else:
                    effects["heldItem"] = target["name"]
                    if in_contact:
                        effects["contact"] = f"gripper holding {human_name(target['name'])}"
                        caption = f"Holding the {human_name(target['name'])}"

        # --- held hand tool persists across work steps until placed
        if held_tool is not None:
            motion_text = (motion.step_title + " " + motion.cause_effect).lower()
            if "place" in verbs and held_tool["name"].lower() in motion_text:
                if not current or lt > CONTACT_END:
                    held_tool = None
            if held_tool is not None:
                ts = st(held_tool)
                ts["held"] = True
                ts["visible"] = False
                if current and pose["gripper"] > 0.4:
                    ts["pos"] = [eff_pos[j] + axis[j] * 80 for j in range(3)]
                    effects["heldTool"] = held_tool["name"]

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
