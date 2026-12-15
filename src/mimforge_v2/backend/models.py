"""Core data models for Mimforge v2: projects, steps, robot spec."""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field

JOINTS = ("base_yaw", "shoulder", "elbow", "wrist", "gripper")
HOME_POSE = {"base_yaw": 0.0, "shoulder": 45.0, "elbow": -60.0, "wrist": 15.0, "gripper": 0.0}
JOINT_RANGES = {
    "base_yaw": (-180.0, 180.0), "shoulder": (-60.0, 150.0),
    "elbow": (-160.0, 160.0), "wrist": (-160.0, 160.0), "gripper": (0.0, 1.0),
}


def _clamp(v, lo, hi, dflt):
    try:
        return min(hi, max(lo, float(v)))
    except (TypeError, ValueError):
        return dflt


def _vec3(v, lo, hi, dflt):
    if isinstance(v, (list, tuple)) and len(v) >= 3:
        return [_clamp(v[i], lo, hi, dflt[i]) for i in range(3)]
    return list(dflt)


def _color(v):
    return v if isinstance(v, str) and len(v) == 7 and v.startswith("#") else "#8a929a"


@dataclass
class Step:
    title: str
    detail: str = ""
    cause_effect: str = ""
    action: str = ""
    start_s: float = 0.0
    end_s: float = 0.0
    confidence: float = 0.0
    status: str = "pending"  # pending | approved | declined
    fitted: bool = False     # fitted-in by Muse, needs teacher approval
    fit_decision: str = ""   # "" | approved | declined (for fitted steps)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @property
    def included(self) -> bool:
        if self.fitted:
            return self.fit_decision == "approved" and self.status != "declined"
        return self.status == "approved"

    @property
    def label(self) -> str:
        if self.fitted:
            if self.fit_decision == "approved":
                return "fitted — teacher-approved"
            if self.fit_decision == "declined":
                return "fitted — declined"
            return "fitted — awaiting teacher decision"
        return "recovered from video"


@dataclass
class Keyframe:
    t: float
    base_yaw: float
    shoulder: float
    elbow: float
    wrist: float
    gripper: float
    note: str = ""

    def pose(self) -> dict:
        return {j: getattr(self, j) for j in JOINTS}


@dataclass
class Motion:
    step_title: str
    duration_s: float
    cause_effect: str
    keyframes: list  # list[Keyframe]


@dataclass
class RobotSpec:
    name: str
    summary: str
    bench_mm: dict
    objects: list          # station objects
    base_position_mm: list
    link_lengths_mm: list
    joint_limits_deg: dict
    effector_type: str
    effector_description: str
    parts: list
    motions: list          # list[Motion]
    safety: dict
    source: str = "muse"   # muse | app-derived
    mobile_base: dict = field(default_factory=dict)  # {type, travel_mm, patches} or {}

    @property
    def total_duration_s(self) -> float:
        return sum(m.duration_s for m in self.motions)

    def effector_position(self, pose):
        """End-effector position (mm) for a pose — 3D FK matching the QML scene."""
        import math
        l1, l2, l3 = self.link_lengths_mm
        bx, by, bz = self.base_position_mm
        yaw = math.radians(pose["base_yaw"])
        a1 = math.radians(pose["shoulder"])
        a2 = a1 + math.radians(pose["elbow"])
        a3 = a2 + math.radians(pose["wrist"])
        r = l1 * math.cos(a1) + l2 * math.cos(a2) + l3 * math.cos(a3)
        y = by + 60 + l1 * math.sin(a1) + l2 * math.sin(a2) + l3 * math.sin(a3)
        return (bx - math.cos(yaw) * r, y, bz + math.sin(yaw) * r)

    def motion_path(self, samples=60):
        pts = []
        total = self.total_duration_s
        for i in range(samples + 1):
            pose, _, _ = self.pose_at(total * i / samples)
            x, y, z = self.effector_position(pose)
            pts.append({"x": x, "y": y, "z": z})
        return pts

    def pose_at(self, time_s: float):
        """Interpolated pose + (motion_index, local_t) at absolute time."""
        if not self.motions:
            return dict(HOME_POSE), -1, 0.0
        t = max(0.0, min(time_s, self.total_duration_s))
        acc = 0.0
        prev_pose = dict(HOME_POSE)
        for i, m in enumerate(self.motions):
            if t <= acc + m.duration_s or i == len(self.motions) - 1:
                local = 0.0 if m.duration_s <= 0 else (t - acc) / m.duration_s
                return _interp_motion(m, local, prev_pose), i, local
            prev_pose = m.keyframes[-1].pose() if m.keyframes else prev_pose
            acc += m.duration_s
        return dict(HOME_POSE), -1, 0.0


def _interp_motion(motion: Motion, local: float, start_pose: dict) -> dict:
    kfs = motion.keyframes
    if not kfs:
        return dict(start_pose)
    if local <= kfs[0].t:
        a, b, span = start_pose, kfs[0].pose(), max(kfs[0].t, 1e-6)
        f = local / span
        return {j: a[j] + (b[j] - a[j]) * f for j in JOINTS}
    for a_k, b_k in zip(kfs, kfs[1:]):
        if a_k.t <= local <= b_k.t:
            span = max(b_k.t - a_k.t, 1e-6)
            f = (local - a_k.t) / span
            f = f * f * (3 - 2 * f)  # smoothstep
            return {j: getattr(a_k, j) + (getattr(b_k, j) - getattr(a_k, j)) * f for j in JOINTS}
    return kfs[-1].pose()


def parse_robot_spec(raw, source="muse"):
    """Validate/clamp a robot spec dict (from Worker or app builder)."""
    if not isinstance(raw, dict):
        return None
    station = raw.get("station") or {}
    bench = station.get("bench_mm") or {}
    objects = []
    for o in (station.get("objects") or [])[:14]:
        if not isinstance(o, dict):
            continue
        objects.append({
            "name": str(o.get("name") or o.get("kind") or "object")[:60],
            "kind": str(o.get("kind") or "generic")[:30],
            "position_mm": _vec3(o.get("position_mm"), -2000, 2000, [0, 0, 0]),
            "size_mm": _vec3(o.get("size_mm"), 5, 2000, [100, 60, 100]),
            "color": _color(o.get("color")),
        })
    arm = raw.get("arm") or {}
    limits_raw = arm.get("joint_limits_deg") or {}
    limits = {}
    for j in ("base_yaw", "shoulder", "elbow", "wrist"):
        pair = limits_raw.get(j)
        dflt = JOINT_RANGES[j]
        if isinstance(pair, (list, tuple)) and len(pair) >= 2:
            lo, hi = _clamp(pair[0], -360, 360, dflt[0]), _clamp(pair[1], -360, 360, dflt[1])
            limits[j] = [min(lo, hi), max(lo, hi)]
        else:
            limits[j] = list(dflt)
    eff = raw.get("end_effector_spec") or {}
    parts = []
    for pt in (raw.get("parts") or [])[:30]:
        if not isinstance(pt, dict):
            continue
        parts.append({
            "name": str(pt.get("name") or "part")[:60],
            "primitive": str(pt.get("primitive") or "box").lower() if str(pt.get("primitive") or "").lower() in ("box", "cylinder", "sphere") else "box",
            "size_mm": _vec3(pt.get("size_mm"), 2, 1500, [40, 40, 40]),
            "attach": str(pt.get("attach") or "base").lower() if str(pt.get("attach") or "").lower() in ("base", "link1", "link2", "link3", "effector") else "base",
            "color": _color(pt.get("color")),
            "material": str(pt.get("material") or "")[:40],
            "mass_g": _clamp(pt.get("mass_g"), 1, 20000, 100),
        })
    motions = []
    for m in (raw.get("motions") or [])[:16]:
        if not isinstance(m, dict):
            continue
        kfs = []
        for k in (m.get("keyframes") or [])[:6]:
            if not isinstance(k, dict):
                continue
            kfs.append(Keyframe(
                t=_clamp(k.get("t"), 0, 1, 0),
                base_yaw=_clamp(k.get("base_yaw"), *JOINT_RANGES["base_yaw"], 0),
                shoulder=_clamp(k.get("shoulder"), *JOINT_RANGES["shoulder"], 30),
                elbow=_clamp(k.get("elbow"), *JOINT_RANGES["elbow"], -40),
                wrist=_clamp(k.get("wrist"), *JOINT_RANGES["wrist"], 0),
                gripper=_clamp(k.get("gripper"), 0, 1, 0),
                note=str(k.get("note") or "")[:160],
            ))
        if not kfs:
            continue
        kfs.sort(key=lambda k: k.t)
        motions.append(Motion(
            step_title=str(m.get("step_title") or "")[:160],
            duration_s=_clamp(m.get("duration_s"), 1, 30, 5),
            cause_effect=str(m.get("cause_effect") or "")[:400],
            keyframes=kfs,
        ))
    if not motions or not objects:
        return None
    for m in motions:
        for k in m.keyframes:
            k.base_yaw = _clamp(k.base_yaw, *limits["base_yaw"], k.base_yaw)
            k.shoulder = _clamp(k.shoulder, *limits["shoulder"], k.shoulder)
            k.elbow = _clamp(k.elbow, *limits["elbow"], k.elbow)
            k.wrist = _clamp(k.wrist, *limits["wrist"], k.wrist)
    safety = raw.get("safety") or {}
    mb_raw = raw.get("mobile_base") or arm.get("mobile_base") or {}
    mobile_base = {}
    if isinstance(mb_raw, dict) and mb_raw:
        mobile_base = {
            "type": str(mb_raw.get("type") or "wheeled base")[:60],
            "travel_mm": _clamp(mb_raw.get("travel_mm"), 80, 900, 260),
            "patches": int(_clamp(mb_raw.get("patches"), 2, 4, 3)),
            "source": str(mb_raw.get("source") or "design station")[:80],
        }
    return RobotSpec(
        name=str(raw.get("name") or "Task robot")[:80],
        summary=str(raw.get("summary") or "")[:600],
        bench_mm={"w": _clamp(bench.get("w"), 300, 3000, 900),
                  "d": _clamp(bench.get("d"), 200, 2000, 500),
                  "h": _clamp(bench.get("h"), 10, 400, 40)},
        objects=objects,
        base_position_mm=_vec3(arm.get("base_position_mm"), -2000, 2000, [220, 0, 0]),
        link_lengths_mm=_vec3(arm.get("link_lengths_mm"), 60, 900, [220, 200, 120]),
        joint_limits_deg=limits,
        effector_type=str(eff.get("type") or "generic_gripper")[:40],
        effector_description=str(eff.get("description") or "")[:300],
        parts=parts,
        motions=motions,
        safety={
            "max_tool_speed_mm_s": _clamp(safety.get("max_tool_speed_mm_s"), 10, 250, 150),
            "workspace_mm": _vec3(safety.get("workspace_mm"), 100, 3000, [900, 600, 500]),
            "estop": str(safety.get("estop") or "")[:200],
            "limits": [str(x)[:200] for x in (safety.get("limits") or [])[:8]],
        },
        source=source,
        mobile_base=mobile_base,
    )


def spec_source_label(source: str) -> str:
    """Display name for a robot spec's internal source value.

    The internal values ("muse" / "app-derived") stay unchanged in
    stored projects; user-facing documents map them here so working
    screens and exports never name the station provider.
    """
    return {"muse": "Mimforge design station",
            "app-derived": "app-derived (local fallback)"}.get(
                source, "Mimforge design station")


@dataclass
class Project:
    title: str
    # Account that created the project ("" = guest). Project files
    # written before ownership existed have no owner_email field and
    # load as "" (guest-owned): they stay visible signed in or out,
    # while stamped projects are visible only to their account.
    owner_email: str = ""
    video_path: str = ""
    video_sha256: str = ""
    task_name: str = ""
    task_summary: str = ""
    apparatus: list = field(default_factory=list)
    steps: list = field(default_factory=list)          # list[Step]
    cannot_identify: str = ""
    design: dict = field(default_factory=dict)          # raw design station output
    robot: object = None                                # RobotSpec | None
    # None = not rated (no rating yet, or the rating station was
    # unreachable). Never 0.0 as a stand-in for "unavailable": a
    # station outage must not masquerade as a quality score.
    rating: object = None                               # float | None
    rating_notes: list = field(default_factory=list)
    # Per-dimension rating detail from the rating station:
    # {dimension: {"score": float | None, "note": str}}.
    rating_dimensions: dict = field(default_factory=dict)
    blueprint_html: str = ""
    exports: dict = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def approved_steps(self):
        return [s for s in self.steps if s.included]

    def to_json(self) -> str:
        d = asdict(self)
        return json.dumps(d, indent=1)

    @staticmethod
    def from_json(text: str) -> "Project":
        d = json.loads(text)
        steps = [Step(**s) for s in d.pop("steps", [])]
        robot_raw = d.pop("robot", None)
        p = Project(**d)
        p.steps = steps
        p.robot = parse_robot_spec(_spec_to_raw(robot_raw), source=(robot_raw or {}).get("source", "muse")) if robot_raw else None
        return p


def _spec_to_raw(spec_dict):
    """RobotSpec asdict -> raw shape parse_robot_spec expects."""
    if not spec_dict:
        return None
    return {
        "name": spec_dict.get("name"), "summary": spec_dict.get("summary"),
        "station": {"bench_mm": spec_dict.get("bench_mm"), "objects": spec_dict.get("objects")},
        "arm": {"base_position_mm": spec_dict.get("base_position_mm"),
                "link_lengths_mm": spec_dict.get("link_lengths_mm"),
                "joint_limits_deg": spec_dict.get("joint_limits_deg")},
        "end_effector_spec": {"type": spec_dict.get("effector_type"),
                              "description": spec_dict.get("effector_description")},
        "parts": spec_dict.get("parts"),
        "motions": spec_dict.get("motions"),
        "safety": spec_dict.get("safety"),
        "mobile_base": spec_dict.get("mobile_base"),
    }
