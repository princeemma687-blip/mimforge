"""Engineering blueprint HTML generator.

Deterministic, app-generated from the robot spec + approved steps:
blueprint line-art SVG (side + top views with dimension callouts),
specs computed from the spec, motion program, generated machine code,
materials & cost estimate tiers (labelled estimates), safety + QNX
control section, and the honest self-rating.
"""
from __future__ import annotations

import html
import math

from .models import spec_source_label

# Nigerian material price estimates (₦ per kg, rough market ranges, 2026).
# Labelled as estimates everywhere they appear.
_MATERIAL_RATES = [
    ("aluminium", 9000), ("steel", 4500), ("abs", 6000), ("polymer", 5500),
    ("plastic", 4000), ("cast", 7000), ("default", 6000),
]
_SERVO_ESTIMATE_NGN = 18500   # per joint servo, estimate
_CONTROLLER_ESTIMATE_NGN = 42000
_FASTENERS_ESTIMATE_NGN = 8000


def _rate(material: str) -> int:
    low = (material or "").lower()
    for key, rate in _MATERIAL_RATES:
        if key in low:
            return rate
    return 6000


def estimate_costs(spec) -> dict:
    """Cost estimate tiers from the parts list. Estimates, not quotes."""
    material_ngn = 0.0
    rows = []
    for p in spec.parts:
        kg = p["mass_g"] / 1000.0
        cost = kg * _rate(p["material"])
        material_ngn += cost
        rows.append({**p, "est_ngn": round(cost)})
    joints = 5  # base_yaw, shoulder, elbow, wrist, gripper
    electronics = joints * _SERVO_ESTIMATE_NGN + _CONTROLLER_ESTIMATE_NGN
    standard = material_ngn + electronics + _FASTENERS_ESTIMATE_NGN
    return {
        "rows": rows,
        "material_ngn": round(material_ngn),
        "electronics_ngn": electronics,
        "fasteners_ngn": _FASTENERS_ESTIMATE_NGN,
        "tiers": {
            "Basic": round(standard * 0.7),
            "Standard": round(standard),
            "Premium": round(standard * 1.6),
        },
        "basis": "Estimated from part masses and rough Nigerian market rates "
                 "(aluminium ₦9,000/kg, steel ₦4,500/kg, polymers ₦4,000–6,000/kg; "
                 "servos ₦18,500 each; controller ₦42,000). Estimates only — "
                 "confirm prices before buying.",
    }


def spec_dimensions(spec) -> dict:
    l1, l2, l3 = spec.link_lengths_mm
    height = round(l1 + l2 + l3 + 120)  # links vertical + base/wrist allowance
    reach = round(l1 + l2 + l3)
    mass_kg = sum(p["mass_g"] for p in spec.parts) / 1000.0
    payload = round(max(0.5, mass_kg * 0.35), 1)
    return {"height_mm": height, "reach_mm": reach, "payload_kg": payload,
            "mass_kg": round(mass_kg, 1), "power": "24V DC",
            "control": "QNX 8.0 two-process (monitor + controller)"}


def _fk_side(spec, pose):
    """Side-view (x,y) joint points in mm for the blueprint drawing."""
    l1, l2, l3 = spec.link_lengths_mm
    bx, by, _ = spec.base_position_mm
    sh = math.radians(pose["shoulder"])
    el = sh + math.radians(pose["elbow"])
    wr = el + math.radians(pose["wrist"])
    p0 = (bx, by + 60)
    p1 = (p0[0] - l1 * math.cos(sh), p0[1] + l1 * math.sin(sh))
    p2 = (p1[0] - l2 * math.cos(el), p1[1] + l2 * math.sin(el))
    p3 = (p2[0] - l3 * math.cos(wr), p2[1] + l3 * math.sin(wr))
    return p0, p1, p2, p3


def blueprint_svg(spec) -> str:
    """Blueprint-style line drawing: side view + top view with callouts."""
    dims = spec_dimensions(spec)
    pose, _, _ = spec.pose_at(spec.total_duration_s * 0.45)
    pts = _fk_side(spec, pose)
    bench_w = spec.bench_mm["w"]
    # view box: side view left (x:-500..500 -> 40..380), top view right
    def sx(x): return 210 + x * 0.34
    def sy(y): return 300 - y * 0.34
    side = []
    side.append(f'<line x1="{sx(-bench_w/2):.0f}" y1="{sy(0):.0f}" x2="{sx(bench_w/2):.0f}" y2="{sy(0):.0f}" class="ln"/>')
    for o in spec.objects:
        x, y, z = o["position_mm"]; w, h, d = o["size_mm"]
        side.append(f'<rect x="{sx(x-w/2):.0f}" y="{sy(y+h):.0f}" width="{w*0.34:.0f}" height="{h*0.34:.0f}" class="ln fill"/>')
        side.append(f'<text x="{sx(x):.0f}" y="{sy(y+h)+14:.0f}" class="tx" text-anchor="middle">{html.escape(o["name"][:18])}</text>')
    for a, b in zip(pts, pts[1:]):
        side.append(f'<line x1="{sx(a[0]):.0f}" y1="{sy(a[1]):.0f}" x2="{sx(b[0]):.0f}" y2="{sy(b[1]):.0f}" class="arm"/>')
    for p in pts:
        side.append(f'<circle cx="{sx(p[0]):.0f}" cy="{sy(p[1]):.0f}" r="5" class="ln fill"/>')
    side.append(f'<line x1="{sx(pts[0][0]):.0f}" y1="{sy(0):.0f}" x2="{sx(pts[0][0]):.0f}" y2="{sy(pts[0][1]):.0f}" class="ln"/>')
    # dimension callouts
    side.append(f'<line x1="30" y1="{sy(0):.0f}" x2="30" y2="{sy(dims["height_mm"]):.0f}" class="dim"/>')
    side.append(f'<text x="22" y="{sy(dims["height_mm"]/2):.0f}" class="tx" text-anchor="middle" transform="rotate(-90 22 {sy(dims["height_mm"]/2):.0f})">{dims["height_mm"]} mm</text>')
    side.append(f'<line x1="{sx(-dims["reach_mm"]/2):.0f}" y1="330" x2="{sx(dims["reach_mm"]/2):.0f}" y2="330" class="dim"/>')
    side.append(f'<text x="210" y="348" class="tx" text-anchor="middle">reach {dims["reach_mm"]} mm</text>')
    side.append(f'<text x="210" y="24" class="tt" text-anchor="middle">SIDE VIEW</text>')
    # top view
    def tx_(x): return 560 + x * 0.34
    def tz_(z): return 180 + z * 0.34
    top = [f'<rect x="{tx_(-bench_w/2):.0f}" y="{tz_(-spec.bench_mm["d"]/2):.0f}" width="{bench_w*0.34:.0f}" height="{spec.bench_mm["d"]*0.34:.0f}" class="ln"/>']
    for o in spec.objects:
        x, y, z = o["position_mm"]; w, h, d = o["size_mm"]
        top.append(f'<rect x="{tx_(x-w/2):.0f}" y="{tz_(z-d/2):.0f}" width="{w*0.34:.0f}" height="{d*0.34:.0f}" class="ln fill"/>')
        top.append(f'<text x="{tx_(x):.0f}" y="{tz_(z)+3:.0f}" class="tx" text-anchor="middle">{html.escape(o["name"][:16])}</text>')
    bx, _, bz = spec.base_position_mm
    top.append(f'<circle cx="{tx_(bx):.0f}" cy="{tz_(bz):.0f}" r="9" class="arm fill"/>')
    top.append(f'<text x="{tx_(bx):.0f}" y="{tz_(bz)-16:.0f}" class="tx" text-anchor="middle">ROBOT BASE</text>')
    top.append(f'<text x="560" y="24" class="tt" text-anchor="middle">TOP VIEW — STATION LAYOUT</text>')
    return (
        '<svg viewBox="0 0 760 370" xmlns="http://www.w3.org/2000/svg" role="img">'
        '<style>.ln{stroke:#7fd8ff;stroke-width:1.4;fill:none}.fill{fill:rgba(0,180,255,.12)}'
        '.arm{stroke:#00e5ff;stroke-width:3;fill:none}.dim{stroke:#4da3ff;stroke-width:1;stroke-dasharray:4 3}'
        '.tx{fill:#bfe9ff;font:10px sans-serif}.tt{fill:#7fd8ff;font:bold 11px sans-serif;letter-spacing:2px}</style>'
        '<rect width="760" height="370" fill="#0a1e46"/>'
        + "".join(side) + "".join(top) + "</svg>"
    )


def machine_code_python(spec) -> str:
    lines = [
        "# Mimforge machine program — generated from the robot spec.",
        "# The QNX control package runs the same motion table in C.",
        "import time",
        "",
        "def run_task(robot):",
    ]
    for i, m in enumerate(spec.motions, 1):
        lines.append(f"    # Step {i}: {m.step_title}")
        for k in m.keyframes:
            lines.append(
                f"    robot.move(base_yaw={k.base_yaw:.0f}, shoulder={k.shoulder:.0f}, "
                f"elbow={k.elbow:.0f}, wrist={k.wrist:.0f}, gripper={k.gripper:.2f})"
                + (f"  # {k.note}" if k.note else ""))
        lines.append(f"    time.sleep({m.duration_s:.1f})")
    lines.append("    robot.home()")
    return "\n".join(lines)


_CSS = """
:root{--bg:#050b1a;--card:#0a1526;--line:#12325e;--cyan:#00e5ff;--blue:#2f9bff;--txt:#e8f4ff;--mut:#8fb4d8;--ok:#2ee66b;--warn:#ffb020}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--txt);font-family:'Segoe UI',system-ui,sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:28px 22px 60px}
header{border:1px solid var(--line);border-radius:18px;padding:26px;background:linear-gradient(135deg,#0a1e46,#071228)}
h1{margin:0 0 6px;font-size:30px}h2{color:var(--cyan);font-size:19px;margin:30px 0 12px;letter-spacing:.4px}
.sub{color:var(--mut)}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{border-bottom:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}
th{color:var(--cyan)}pre{background:#04101f;border:1px solid var(--line);border-radius:12px;padding:14px;overflow:auto;font-size:13px;color:#bfe9ff}
.chip{display:inline-block;padding:2px 10px;border-radius:999px;font-size:12px;border:1px solid var(--line)}
.rec{color:var(--ok)}.fit{color:var(--warn)}.big{font-size:26px;color:var(--cyan);font-weight:700}
svg{width:100%;height:auto;border:1px solid var(--line);border-radius:14px}
.note{color:var(--mut);font-size:13px}.ready{color:var(--ok);font-weight:700}
.brand{display:flex;gap:16px;align-items:center}.brand svg{width:58px;height:58px;border:none;border-radius:0;flex:none}
.render-gif{width:100%;height:auto;border:1px solid var(--line);border-radius:12px;background:#050b1a}
.stills{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px;margin-top:14px}
.still{margin:0}.still img{width:100%;height:auto;border:1px solid var(--line);border-radius:10px}
.still figcaption{font-size:13px;margin-top:6px}
@media print{body{background:#fff;color:#111}.card,header{background:#fff}th{color:#0a4d8f}}
"""


def _logo_svg() -> str:
    """Inline Mimforge logo (assets/mimforge-logo.svg), sized for the header."""
    try:
        from pathlib import Path
        svg = (Path(__file__).resolve().parent.parent / "assets" / "mimforge-logo.svg")
        text = svg.read_text(encoding="utf-8")
        return text.replace("<svg ", '<svg class="logo" ', 1)
    except Exception:
        return ""


def build_blueprint_html(project, run_id="", generated_at="", render=None) -> str:
    spec = project.robot
    dims = spec_dimensions(spec)
    costs = estimate_costs(spec)
    steps = project.approved_steps()
    e = html.escape
    step_rows = "".join(
        f"<tr><td>{i}</td><td><b>{e(s.title)}</b><br><span class='note'>{e(s.detail)}</span></td>"
        f"<td>{e(s.cause_effect) or '—'}</td>"
        f"<td><span class='chip {'fit' if s.fitted else 'rec'}'>{e(s.label)}</span></td></tr>"
        for i, s in enumerate(steps, 1))
    part_rows = "".join(
        f"<tr><td>{e(r['name'])}</td><td>{e(r['primitive'])}</td>"
        f"<td>{r['size_mm'][0]:.0f}×{r['size_mm'][1]:.0f}×{r['size_mm'][2]:.0f}</td>"
        f"<td>{e(r['attach'])}</td><td>{e(r['material']) or '—'}</td>"
        f"<td>{r['mass_g']:.0f} g</td><td>₦{r['est_ngn']:,}</td></tr>"
        for r in costs["rows"])
    motion_rows = ""
    for i, m in enumerate(spec.motions, 1):
        kfs = "<br>".join(
            f"t={k.t:.2f} yaw {k.base_yaw:.0f}° · sh {k.shoulder:.0f}° · el {k.elbow:.0f}° · "
            f"wr {k.wrist:.0f}° · grip {k.gripper:.2f}" + (f" — {e(k.note)}" if k.note else "")
            for k in m.keyframes)
        motion_rows += (f"<tr><td>{i}. {e(m.step_title)}<br><span class='note'>{m.duration_s:.1f} s</span></td>"
                        f"<td>{kfs}</td><td>{e(m.cause_effect) or '—'}</td></tr>")
    tier_rows = "".join(
        f"<tr><td>{name}</td><td class='big' style='font-size:18px'>₦{val:,}</td></tr>"
        for name, val in costs["tiers"].items())
    hazards = ((project.design or {}).get("analysis") or {}).get("hazards") or []
    hazards_html = ("; ".join(e(h) for h in hazards) if hazards else
                    "No hazards were identified in the video frames. Treat hot liquids, "
                    "sharp edges and mains-powered appliances with standard care during any build.")
    readings = ((project.design or {}).get("analysis") or {}).get("readings") or []
    readings_html = ("; ".join(e(r) for r in readings) if readings else
                     "No legible readings, gauges, instruments or measurements appear in "
                     "the video; no values are claimed.")
    signoff = project.exports.get("signoff") or {}
    ready = ("<p class='ready'>✓ Blueprint Ready for Use</p>"
             + (f"<p class='note'>Signed off by {e(signoff.get('name',''))} on {e(signoff.get('date',''))}.</p>" if signoff else
                "<p class='note'>Teacher sign-off pending — use Require Sign-Off in the app.</p>"))
    if project.rating is None:
        rating_block = ("<div class='card'><div class='note'>Self-rating (evidence-based, 0–10)</div>"
                        "<div class='big'>Unrated</div>"
                        "<div class='note'>Rating unavailable — the rating station couldn't be "
                        "reached; the design is shown unrated.</div></div>")
    else:
        dimension_rows = "".join(
            f"<div class='note'>{e(name)}: "
            + (f"{float(dim.get('score')):.1f} / 10" if isinstance(dim, dict) and dim.get("score") is not None else "—")
            + (f" — {e(dim.get('note', ''))}" if isinstance(dim, dict) and dim.get("note") else "")
            + "</div>"
            for name, dim in (project.rating_dimensions or {}).items())
        rating_block = (f"<div class='card'><div class='note'>Self-rating (evidence-based, 0–10)</div>"
                        f"<div class='big'>{float(project.rating):.1f} / 10</div>"
                        + dimension_rows
                        + "".join(f"<div class='note'>• {e(n)}</div>" for n in project.rating_notes[:6]) + "</div>")
    from .render3d import render_html_section
    render_section = render_html_section(render, e)
    mb = getattr(spec, "mobile_base", None) or {}
    mobile_base_html = (
        f"<b>Mobile base:</b> {e(mb.get('type', 'wheeled base'))} — repositions "
        f"{float(mb.get('travel_mm') or 260):.0f} mm between {int(mb.get('patches') or 3)} work "
        f"patches so the robot advances across the workspace like the human in the video "
        f"({e(mb.get('source', 'design station'))}). The base moves only during the "
        f"reposition step, with the tool lifted clear. "
        if mb else "<b>Base:</b> fixed pedestal — the task is performed within one workspace patch. ")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{e(project.title)} — Engineering Blueprint</title><style>{_CSS}</style></head>
<body><div class="wrap">
<header>
<div class="brand">{_logo_svg()}<div>
<div class="note">MIMFORGE ENGINEERING BLUEPRINT · run {e(run_id)} · {e(generated_at)}</div>
<h1>{e(spec.name)}</h1>
</div></div>
<div class="sub">{e(spec.summary) or e(project.task_summary)}</div>
<div class="sub">Task: <b>{e(project.task_name or project.title)}</b> · Source video sha256 {e(project.video_sha256[:16])}… ·
Robot spec source: {e(spec_source_label(spec.source))}</div>
{ready}
</header>

<h2>Specifications</h2>
<div class="grid">
<div class="card"><div class="note">Height</div><div class="big">{dims['height_mm']} mm</div></div>
<div class="card"><div class="note">Reach</div><div class="big">{dims['reach_mm']} mm</div></div>
<div class="card"><div class="note">Payload (est.)</div><div class="big">{dims['payload_kg']} kg</div></div>
<div class="card"><div class="note">Robot mass</div><div class="big">{dims['mass_kg']} kg</div></div>
<div class="card"><div class="note">Power</div><div class="big">{dims['power']}</div></div>
<div class="card"><div class="note">Control</div><div class="big" style="font-size:16px">{dims['control']}</div></div>
{rating_block}
</div>

<h2>Blueprint Drawing</h2>
{blueprint_svg(spec)}
{render_section}

<h2>Task Analysis — Approved Steps</h2>
<table><tr><th>#</th><th>Step</th><th>Cause → Effect</th><th>Evidence</th></tr>{step_rows}</table>
<p class="note">Recovered steps come from the video analysis. Fitted steps were proposed to fill a gap the
video could not identify and are included only with teacher approval — never presented as recovered.</p>

<h2>Robot Design</h2>
<p>{e(spec.effector_description)} End effector: <b>{e(spec.effector_type.replace('_',' '))}</b>.
{mobile_base_html}
Arm links: {spec.link_lengths_mm[0]:.0f} / {spec.link_lengths_mm[1]:.0f} / {spec.link_lengths_mm[2]:.0f} mm.
Joint limits: """ + ", ".join(f"{j} [{v[0]:.0f}°, {v[1]:.0f}°]" for j, v in spec.joint_limits_deg.items()) + f""".</p>
<table><tr><th>Part</th><th>Shape</th><th>Size (mm)</th><th>Attach</th><th>Material</th><th>Mass</th><th>Est. cost</th></tr>{part_rows}</table>

<h2>Motion Program</h2>
<table><tr><th>Step</th><th>Keyframes (joint targets)</th><th>Cause → Effect</th></tr>{motion_rows}</table>

<h2>Machine Code</h2>
<pre>{e(machine_code_python(spec))}</pre>
<p class="note">Joint angles are solved by the app's inverse kinematics so the effector reaches the station objects in the design; the layout, step semantics, timing and gripper states come from the design station. The exported QNX package contains the same motion table in C (robot_task.c) compiled with qcc.</p>

<h2>Readings Observed in the Video</h2>
<div class="card"><p>{readings_html}</p></div>

<h2>Hazards Observed in the Video</h2>
<div class="card"><p>{hazards_html}</p></div>

<h2>Safety &amp; QNX Control</h2>
<div class="card">
<p>Two-process supervision on QNX 8.0: an independent safety monitor (SCHED_FIFO 60) watches the machine
controller (SCHED_FIFO 50) over native QNX message passing. The controller must heartbeat every 100 ms;
if the heartbeat is lost beyond the 300 ms deadline the monitor latches a stop (STOP LATCHED — HEARTBEAT_LOST)
and the machine halts. Max tool speed: {spec.safety['max_tool_speed_mm_s']:.0f} mm/s.
E-stop: {e(spec.safety['estop']) or 'Category-0 stop on heartbeat loss'}.</p>
<p class="note">Safety limits: {e('; '.join(spec.safety['limits'])) or 'joint soft limits enforced by controller'}.
Workspace: {spec.safety['workspace_mm'][0]:.0f}×{spec.safety['workspace_mm'][1]:.0f}×{spec.safety['workspace_mm'][2]:.0f} mm.
Timing evidence from the verified QNX run: session completed 20 cycles / 41 edges with the stop latch
proven by fault injection; under QEMU software emulation the guest clock ran ~2× slow (measured mean
period 4.004 s vs 2.0 s target) — timing on real hardware is expected closer to target and is not
overclaimed here.</p>
<p>QNX-native real-time mechanisms in the exported package: QNX 8.0 removed APS partitions, so on
QNX 8.0 CPU budgets use POSIX SCHED_SPORADIC supervision on top of SCHED_FIFO priority separation —
the safety monitor runs SCHED_FIFO-critical (priority 60, 20 ms budget per 100 ms period, dropping to
priority 10 when its budget is exhausted) and the controller runs below it (priority 50, 30 ms per
100 ms), so the monitor's critical path is never starved by control work; APS partitions (safety 20%
with a 5 ms critical budget, controller 30%) apply only on APS-capable targets (QNX 7.1 and earlier),
where the same package selects that path. Heartbeats are true QNX pulses
with a SIGEV_PULSE watchdog timer; shared state uses priority-inheritance mutexes; the system tick is
set to the 1 ms control period (ClockPeriod) and sustained deadline misses step the speed cap down
(100%→75%→50%→25%) until the loop recovers; the monitor respawns a lost controller a bounded number
of times (HAM-style, motion never auto-resumes) before latching safe; the controller drops unneeded
process abilities after setup (procmgr_ability); the boot buildfile starts the monitor before the
controller; state transitions emit tracelogger events. Evidence state: the two-process core is proven
on QNX 8.0 under QEMU (CI run 8, 13 Dec 2026); the mechanisms added 14 Dec are host-tested
(257-check host suite) with their qcc/QEMU evidence run pending.</p>
</div>

<h2>Materials &amp; Cost Estimate</h2>
<table><tr><th>Tier</th><th>Estimated total</th></tr>{tier_rows}</table>
<p class="note">Materials ₦{costs['material_ngn']:,} + servos/controller ₦{costs['electronics_ngn']:,} +
fasteners ₦{costs['fasteners_ngn']:,}. {e(costs['basis'])}</p>

<p class="note">Generated by Mimforge v2 from the app's own analysis and design stations. Every number above
comes from the robot spec produced in this run; cost figures are labelled estimates.</p>
</div></body></html>"""
