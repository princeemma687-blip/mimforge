"""Blueprint export (Prince's rule, 2026-12-04): the app's ONLY
end export is one fully self-sufficient HTML document -- the
blueprint. From this single file the reader gets everything:
the interactive 3D machine built from the design's real
dimensions, the drawing sheet (elevations and internals), the
control panels, the wiring, the materials at every tier, the
build steps, the full specification, the QNX control-system
section, the capability manifest, the validated task plans and
the verification results. One file, zero external references,
works fully offline: the Three.js and OrbitControls builds are
inlined verbatim, images are data URIs, drawings are inline SVG.

The builder reuses the production document's plumbing
(:mod:`mimforge.dossier`) -- its specification builder and
section, its QNX section, its BOM tables, its machine drawings
and its manifest helpers -- so the blueprint cannot drift from
the dossier's data. The gated export,
:func:`export_blueprint_document`, mirrors
:func:`mimforge.dossier.export_production_document` exactly in
gate order: the sign-off gate first, before any rendering or
writing, then the specification gate, then build and write.

Polishable prose: :func:`blueprint_prose_sections` returns the
document's narrative texts (the specification's narrative and
the build steps' "what it does" texts) as stable-id sections a
polish pass may rewrite. At most 24 sections are returned, each
text at most 8000 characters; a longer text is truncated at
7900 characters plus an ellipsis so the cap always holds.
Figures, tables and every other number in the document are
never part of that mechanism -- only the listed prose changes.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import dossier, risk
from .assembly import build_assembly_plan
from .blueprint3d import (
    INSPECTOR_SCRIPT,
    _apparatus_parts,
    bench_footprint_mm,
    includes_suspended_load,
    inspector_spec_for_template,
    robot_base_footprint_mm,
    scene_spec_from_params,
    three_js_assets,
)
from .bom import TIERS, PartsDB
from .delivery import (
    CodeBundle,
    assert_specification_ready,
    design_parameters,
)
from .design import PLATFORM_ID, GantryParameters
from .manifest import CapabilityManifest, manifest_digest
from .risk import RiskAssessment
from .robot_model import robot_stability_budget
from .variations import build_variations, payload_for_template
from .visuals import robot_layout
from .worked_example import build_worked_example
from .wiring import (
    build_panel_layout,
    build_wiring_diagram,
    panel_svg,
    wiring_svg,
)

__all__ = [
    "blueprint_prose_sections",
    "build_blueprint_html",
    "export_blueprint_document",
    "prose_changes_summary",
]

_esc = dossier._esc
_money = dossier._money

#: The polish contract (see the module docstring): at most this
#: many prose sections, each at most this many characters.
_MAX_PROSE_SECTIONS = 24
_MAX_PROSE_CHARS = 8000
_TRUNCATE_AT = 7900

_NO_TASK_PLANS_LINE = (
    "NO TASK PLANS SAVED FOR THIS PROJECT YET — TASK PLANS ARE "
    "VALIDATED AGAINST THE CAPABILITY MANIFEST BEFORE USE"
)
_NO_VERIFICATION_LINE = "NO VERIFICATION RUN RECORDED FOR THIS PROJECT YET"

# The dossier's stylesheet, extended with the blueprint's own
# frames: numbered section heads in the reference document's
# manner, the 3D stage and its tool buttons.
_CSS = dossier._CSS + """
.secno { display:inline-block; background:#00E5FF; color:#062A33;
  font-size:11px; padding:2px 7px; margin-right:9px; letter-spacing:1px; }
section.frame { border:1px solid #343A42; background:#1B1E24;
  padding:4px 16px 14px; margin:22px 0; }
.stage { position:relative; background:#101216; border:1px solid #343A42; }
#blueprint-3d { width:100%; height:520px; position:relative; }
#blueprint-3d canvas { display:block; }
#blueprint-3d .fallback-view { width:100%; height:100%;
  object-fit:contain; display:block; }
#blueprint-3d .fallback-caption { position:absolute; left:0; right:0;
  bottom:0; background:rgba(16,18,22,.88); color:#D7DDE3;
  font-size:12px; letter-spacing:1px; padding:7px 10px; }
.stage-tools { display:flex; gap:8px; margin:10px 0 0; }
.stage-tools button { font-family:inherit; font-size:12px; letter-spacing:1px;
  background:#101216; color:#D7DDE3; border:1px solid #343A42;
  padding:7px 12px; cursor:pointer; }
.stage-tools button:hover, .stage-tools button.on {
  border-color:#00E5FF; color:#00E5FF; }
.stage-tools button.on { background:#00E5FF; color:#062A33; }
.inspector { border:1px solid #343A42; background:#101216;
  padding:10px 12px; margin:10px 0 0; }
.inspector h3 { margin:0 0 8px; font-size:12px; letter-spacing:1px;
  color:#00E5FF; }
.inspector-controls { display:flex; flex-wrap:wrap; gap:12px;
  margin:0 0 8px; }
.inspector-controls label { font-size:12px; letter-spacing:1px;
  color:#D7DDE3; }
.inspector-controls select { font-family:inherit; font-size:12px;
  background:#1B1E24; color:#D7DDE3; border:1px solid #343A42;
  padding:4px 6px; margin-left:6px; }
.inspector dl { display:grid; grid-template-columns:auto 1fr;
  gap:2px 12px; margin:0; font-size:12px; }
.inspector dt { color:#8A929A; letter-spacing:1px; }
.inspector dd { margin:0; color:#D7DDE3; }
.inspector table { border-collapse:collapse; margin:8px 0 0;
  font-size:12px; }
.inspector th, .inspector td { border:1px solid #343A42;
  padding:3px 8px; text-align:left; }
.inspector td.num, .inspector th.num { text-align:right; }
#demo-readouts { display:flex; flex-wrap:wrap; gap:6px 18px;
  margin:10px 0 0; font-size:12px; letter-spacing:1px; color:#D7DDE3; }
#demo-readouts b { color:#8A929A; font-weight:normal; margin-right:6px; }
#demo-state { font-size:12px; letter-spacing:1px; color:#00E5FF;
  margin:6px 0 0; }
"""


def _cap_prose(text: str) -> str:
    """One prose text inside the polish contract's size cap."""
    text = str(text or "")
    if len(text) > _MAX_PROSE_CHARS:
        return text[:_TRUNCATE_AT] + "…"
    return text


# ------------------------------------------------------------ prose


def blueprint_prose_sections(
    *,
    template_data: dict,
    params: GantryParameters,
    tier_boms: dict,
    assessment: RiskAssessment | None,
    code: CodeBundle | None,
    lesson=None,
    specification: dict | None = None,
    end_effector: str | None = None,
) -> list[dict]:
    """The blueprint's polishable prose, as {"id", "title", "text"}.

    Two sources, both narrative: the specification's narrative
    (its "what it does" description, its expected outcome and
    each stated step's narration, from the built specification)
    and the build steps' texts (what each coupling step does,
    from the assembly plan at the prototype tier). Ids are
    unique and stable for the same inputs. At most 24 sections,
    each text at most 8000 characters (see the module docstring
    for the truncation rule). Nothing numeric is prose: figures
    live in the document's tables and are never returned here.
    """
    template_data = template_data if isinstance(template_data, dict) else {}
    if specification is None:
        try:
            specification = dossier.build_specification(
                project_title=str(
                    (template_data.get("practical", {}) or {}).get(
                        "title", ""
                    )
                    or "Untitled practical"
                ),
                template_data=template_data,
                params=params,
                tier_boms=tier_boms,
                assessment=assessment,
                code=code,
                lesson=lesson,
            )
        except Exception:
            specification = None
    sections: list[dict] = []

    def add(section_id: str, title: str, text: str) -> None:
        text = str(text or "").strip()
        if text:
            sections.append(
                {
                    "id": section_id,
                    "title": title,
                    "text": _cap_prose(text),
                }
            )

    if isinstance(specification, dict):
        task = specification.get("what_it_does")
        if isinstance(task, dict):
            add(
                "spec:description",
                "Specification — what the machine does",
                task.get("description", ""),
            )
            add(
                "spec:expected-outcome",
                "Specification — expected outcome",
                task.get("expected_outcome", ""),
            )
            for pos, step in enumerate(task.get("steps") or []):
                if not isinstance(step, dict):
                    continue
                add(
                    f"spec:step:{pos}",
                    "Specification step — "
                    + str(step.get("title", "") or f"step {pos + 1}"),
                    step.get("narration", ""),
                )
    if params is not None:
        try:
            plan = build_assembly_plan(
                params, "prototype", db=PartsDB(),
                template_data=template_data,
                end_effector=end_effector,
                include_suspended_load=includes_suspended_load(
                    template_data
                ),
            )
        except Exception:
            plan = None
        if plan is not None:
            for step in plan.steps:
                add(
                    f"build:step:{step.index}",
                    f"Build step {step.index} — {step.part_name}",
                    step.text,
                )
    return sections[:_MAX_PROSE_SECTIONS]


def _apply_spec_prose(spec: Any, prose: dict[str, str]) -> Any:
    """A copy of the specification with its narrative texts
    replaced from the (possibly polished) prose map. Only the
    fields :func:`blueprint_prose_sections` exposes are touched;
    every figure in the specification is carried over as-is."""
    if not isinstance(spec, dict):
        return spec
    try:
        spec = json.loads(json.dumps(spec))
    except (TypeError, ValueError):
        return spec
    task = spec.get("what_it_does")
    if isinstance(task, dict):
        if "spec:description" in prose:
            task["description"] = prose["spec:description"]
        if "spec:expected-outcome" in prose:
            task["expected_outcome"] = prose["spec:expected-outcome"]
        for pos, step in enumerate(task.get("steps") or []):
            key = f"spec:step:{pos}"
            if isinstance(step, dict) and key in prose:
                step["narration"] = prose[key]
    return spec


# A figure is a numeric token: a naira amount, a plain number
# (integers/decimals, optional thousands commas), or a number
# with a unit suffix from the fixed unit set. Alphabetic units
# must not be followed by another letter, so a word that merely
# starts with a unit letter is not a figure.
_FIGURE_RE = re.compile(
    r"₦\s*\d{1,3}(?:,\d{3})*(?:\.\d+)?"
    r"|₦\s*\d+(?:\.\d+)?"
    r"|\d{1,3}(?:,\d{3})*(?:\.\d+)?\s*(?:mm|cm³|cm|kg|m|s|g|N|%)(?![A-Za-z])"
    r"|\d+(?:\.\d+)?\s*(?:mm|cm³|cm|kg|m|s|g|N|%)(?![A-Za-z])"
    r"|\d{1,3}(?:,\d{3})*(?:\.\d+)?"
    r"|\d+(?:\.\d+)?"
)


def _figures_in(text) -> list[str]:
    """The figure tokens in ``text``, in order of appearance."""
    return _FIGURE_RE.findall(str(text or ""))


def prose_changes_summary(
    original_sections: list[dict], polished: dict[str, str]
) -> list[dict]:
    """Summarise what a polish pass changed, section by section.

    One entry per section whose polished text differs from the
    original; sections absent from ``polished`` are unchanged
    and excluded. Each entry is ``{"id", "title",
    "figures_before", "figures_after", "figures_changed"}``.
    Figures are compared as multisets (``collections.Counter``):
    when they differ, ``figures_before`` is the sorted list of
    tokens that disappeared and ``figures_after`` the sorted
    list of tokens that appeared (the multiset symmetric
    difference, split by side); when the figures are unchanged
    both lists are empty, even if the wording changed.
    """
    if not isinstance(polished, dict):
        return []
    entries: list[dict] = []
    for section in original_sections or []:
        if not isinstance(section, dict):
            continue
        section_id = section.get("id")
        if not isinstance(section_id, str) or section_id not in polished:
            continue
        new_text = polished[section_id]
        if not isinstance(new_text, str):
            continue
        old_text = section.get("text")
        old_text = old_text if isinstance(old_text, str) else ""
        if new_text == old_text:
            continue
        before = Counter(_figures_in(old_text))
        after = Counter(_figures_in(new_text))
        figures_changed = before != after
        if figures_changed:
            figures_before = sorted((before - after).elements())
            figures_after = sorted((after - before).elements())
        else:
            figures_before = []
            figures_after = []
        title = section.get("title")
        entries.append(
            {
                "id": section_id,
                "title": title if isinstance(title, str) else "",
                "figures_before": figures_before,
                "figures_after": figures_after,
                "figures_changed": figures_changed,
            }
        )
    return entries


# ------------------------------------------------------------- 3D


_SCENE_SCRIPT = """
(function () {
  var container = document.getElementById('blueprint-3d');
  var caption = document.getElementById('blueprint-3d-caption');
  // The stage NEVER sits empty: it opens on the static front
  // view, and any failure below leaves that picture in place
  // with this plain-words caption instead of a blank box.
  function showFallback() {
    if (caption) {
      caption.textContent =
        'INTERACTIVE 3D COULD NOT START ON THIS DEVICE — SHOWING THE FRONT VIEW';
    }
  }
  var renderer = null, scene = null, camera = null, controls = null;
  var centre = null, home = null;
  // ---- demo engine (gap 4): meshes by part name, the solved
  // arm's base geometry, and the demo run state. Declared
  // here so the PLAY DEMO button (wired after the try block)
  // can reach them even when the scene itself failed to start.
  var meshByName = {};
  var lineMesh = null;
  var armMeshes = {};
  var shoulderMm = null, armL1 = 0, armL2 = 0, baseHandMm = null;
  var gripOffsets = {};
  var demoBase = null, demoRun = null;
  // ---- the demo's arm solve: the same two-link solve the
  // app runs in Python (visuals.solve_robot_pose), in
  // millimetres in the design frame, starting from the solved
  // base pose. The elbow always trails behind the reach, and
  // a target beyond the arm is clamped along its own
  // direction to full reach -- the hand goes as far toward
  // the target as the arm honestly can.
  function solveArmMm(targetMm) {
    var S = shoulderMm;
    var dx = targetMm[0] - S[0], dy = targetMm[1] - S[1],
        dz = targetMm[2] - S[2];
    var rho = Math.hypot(dx, dy), dist = Math.hypot(rho, dz);
    if (dist < 1e-9) { dx = -1000; dy = 0; dz = 0; rho = 1000; dist = 1000; }
    var reach = Math.min(Math.max(dist, Math.abs(armL1 - armL2) + 0.1),
                         (armL1 + armL2) * 0.999);
    var scale = reach / dist;
    var hand = [S[0] + dx * scale, S[1] + dy * scale, S[2] + dz * scale];
    var fwd = reach * rho / dist, up = reach * dz / dist;
    var thetaT = Math.atan2(fwd, -up);
    var cosBeta = (armL1 * armL1 + reach * reach - armL2 * armL2)
      / (2 * armL1 * reach);
    var beta = Math.acos(Math.min(1, Math.max(-1, cosBeta)));
    var candA = [armL1 * Math.sin(thetaT - beta),
                 -armL1 * Math.cos(thetaT - beta)];
    var candB = [armL1 * Math.sin(thetaT + beta),
                 -armL1 * Math.cos(thetaT + beta)];
    var elbowPlane = candA[0] <= candB[0] ? candA : candB;
    var ux = rho > 1e-9 ? dx / rho : -1, uy = rho > 1e-9 ? dy / rho : 0;
    return { hand: hand,
             elbow: [S[0] + ux * elbowPlane[0],
                     S[1] + uy * elbowPlane[0],
                     S[2] + elbowPlane[1]] };
  }
  function setSegmentMm(mesh, fromMm, toMm) {
    var from = new THREE.Vector3(fromMm[0], fromMm[1], fromMm[2]);
    var to = new THREE.Vector3(toMm[0], toMm[1], toMm[2]);
    var dir = to.clone().sub(from), len = dir.length();
    mesh.position.copy(from.clone().add(to).multiplyScalar(0.5));
    mesh.quaternion.setFromUnitVectors(
      new THREE.Vector3(0, 1, 0), dir.normalize());
    mesh.scale.set(1, len, 1);
  }
  function applyArmMm(handMm) {
    if (!shoulderMm || !armMeshes['Robot — Upper arm']) { return; }
    var solved = solveArmMm(handMm);
    setSegmentMm(armMeshes['Robot — Upper arm'], shoulderMm, solved.elbow);
    setSegmentMm(armMeshes['Robot — Forearm'], solved.elbow, solved.hand);
    var wrist = meshByName['Robot — Wrist'];
    if (wrist) { wrist.position.set(solved.hand[0], solved.hand[1], solved.hand[2]); }
    ['Robot — Gripper palm', 'Robot — Gripper prong, left',
     'Robot — Gripper prong, right'].forEach(function (name) {
      var mesh = meshByName[name], off = gripOffsets[name];
      if (mesh && off) {
        mesh.position.set(solved.hand[0] + off[0], solved.hand[1] + off[1],
                          solved.hand[2] + off[2]);
      }
    });
  }
  function cloneDemoState(state) {
    var out = { parts: {}, hand: state.hand ? state.hand.slice() : null };
    Object.keys(state.parts).forEach(function (name) {
      var p = state.parts[name];
      out.parts[name] = {
        position: p.position ? p.position.slice() : null,
        scale: p.scale ? p.scale.slice() : null,
        rotation: p.rotation ? p.rotation.slice() : null,
        colour: p.colour || null,
        lineTo: p.lineTo ? p.lineTo.slice() : null,
        size: p.size ? p.size.slice() : null
      };
    });
    return out;
  }
  function snapshotDemoBase() {
    var parts = {};
    Object.keys(meshByName).forEach(function (name) {
      var mesh = meshByName[name];
      var specPart = null;
      (spec.parts || []).concat(spec.robot_parts || [],
        spec.apparatus_parts || []).forEach(function (p) {
        if (p.name === name) { specPart = p; }
      });
      parts[name] = {
        position: [mesh.position.x, mesh.position.y, mesh.position.z],
        scale: [mesh.scale.x, mesh.scale.y, mesh.scale.z],
        rotation: [mesh.rotation.x, mesh.rotation.y, mesh.rotation.z],
        colour: '#' + mesh.material.color.getHexString(),
        lineTo: null,
        size: specPart ? specPart.size_mm.slice() : null
      };
    });
    demoBase = { parts: parts, hand: baseHandMm ? baseHandMm.slice() : null };
  }
  function applyDemoState(state) {
    Object.keys(state.parts).forEach(function (name) {
      var mesh = meshByName[name], st = state.parts[name];
      if (!mesh) { return; }
      if (name === 'Suspension line' && lineMesh && spec.pivot_mm) {
        var pivot = spec.pivot_mm;
        var to = st.lineTo;
        if (!to && st.position && st.size) {
          to = [st.position[0], st.position[1],
                st.position[2] - st.size[2] / 2];
        }
        if (to) {
          lineMesh.geometry.dispose();
          lineMesh.geometry = new THREE.BufferGeometry().setFromPoints([
            new THREE.Vector3(pivot[0], pivot[1], pivot[2]),
            new THREE.Vector3(to[0], to[1], to[2])
          ]);
        }
        return;
      }
      if (st.position) { mesh.position.set(st.position[0], st.position[1], st.position[2]); }
      if (st.scale) { mesh.scale.set(st.scale[0], st.scale[1], st.scale[2]); }
      if (st.rotation) { mesh.rotation.set(st.rotation[0], st.rotation[1], st.rotation[2]); }
      if (st.colour) { mesh.material.color.set(st.colour); }
    });
    applyArmMm(state.hand || demoBase.hand);
  }
  function demoStateEl() { return document.getElementById('demo-state'); }
  function demoReadoutsEl() { return document.getElementById('demo-readouts'); }
  function showDemoReadouts(readouts) {
    var box = demoReadoutsEl();
    if (!box) { return; }
    box.innerHTML = '';
    Object.keys(readouts).forEach(function (key) {
      var span = document.createElement('span');
      var b = document.createElement('b');
      b.textContent = key;
      span.appendChild(b);
      span.appendChild(document.createTextNode(readouts[key]));
      box.appendChild(span);
    });
  }
  function startDemoStep(run, index) {
    var step = spec.demo.steps[index];
    run.index = index;
    run.tMs = 0;
    run.from = cloneDemoState(run.current);
    run.to = cloneDemoState(run.current);
    Object.keys(step.moves || {}).forEach(function (name) {
      var move = step.moves[name];
      if (!run.to.parts[name]) { run.to.parts[name] = {}; }
      if (move.position_mm) { run.to.parts[name].position = move.position_mm.slice(); }
      if (move.scale) { run.to.parts[name].scale = move.scale.slice(); }
      if (move.rotation) { run.to.parts[name].rotation = move.rotation.slice(); }
      if (move.colour) { run.to.parts[name].colour = move.colour; }
      if (move.line_to_mm) { run.to.parts[name].lineTo = move.line_to_mm.slice(); }
    });
    run.to.hand = step.hand_mm ? step.hand_mm.slice() : demoBase.hand;
    var stateEl = demoStateEl();
    if (stateEl) { stateEl.textContent = step.label; }
    showDemoReadouts(step.readouts || {});
  }
  function hexLerp(aHex, bHex, s) {
    function rgb(hex) {
      var n = parseInt(hex.slice(1), 16);
      return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
    }
    var a = rgb(aHex), b = rgb(bHex);
    var out = a.map(function (v, i) {
      return Math.round(v + (b[i] - v) * s);
    });
    return '#' + out.map(function (v) {
      return ('0' + v.toString(16)).slice(-2);
    }).join('');
  }
  function stepDemo(dtMs) {
    var run = demoRun;
    if (!run) { return; }
    if (run.holdMs > 0) {
      run.holdMs -= dtMs;
      if (run.holdMs <= 0) { stopDemo(true); }
      return;
    }
    var step = spec.demo.steps[run.index];
    run.tMs += dtMs;
    var frac = Math.min(1, run.tMs / step.duration_ms);
    var s = frac * frac * (3 - 2 * frac);
    var blended = { parts: {}, hand: null };
    Object.keys(run.from.parts).forEach(function (name) {
      var a = run.from.parts[name], b = run.to.parts[name];
      var entry = {};
      ['position', 'scale', 'rotation'].forEach(function (field) {
        if (a[field] && b[field]) {
          entry[field] = a[field].map(function (v, i) {
            return v + (b[field][i] - v) * s;
          });
        } else { entry[field] = (b[field] || a[field] || null); }
      });
      entry.colour = (a.colour && b.colour && a.colour !== b.colour)
        ? hexLerp(a.colour, b.colour, s) : (b.colour || a.colour);
      entry.size = b.size || a.size;
      if (a.lineTo && b.lineTo) {
        entry.lineTo = a.lineTo.map(function (v, i) {
          return v + (b.lineTo[i] - v) * s;
        });
      } else { entry.lineTo = b.lineTo || a.lineTo; }
      blended.parts[name] = entry;
    });
    var fromHand = run.from.hand || demoBase.hand,
        toHand = run.to.hand || demoBase.hand;
    blended.hand = fromHand.map(function (v, i) {
      return v + (toHand[i] - v) * s;
    });
    applyDemoState(blended);
    if (frac >= 1) {
      run.current = cloneDemoState(run.to);
      if (run.index + 1 < spec.demo.steps.length) {
        startDemoStep(run, run.index + 1);
      } else {
        run.holdMs = 2200;
        var stateEl = demoStateEl();
        if (stateEl) { stateEl.textContent = 'DEMO COMPLETE — BACK AT THE START'; }
      }
    }
  }
  function stopDemo(reset) {
    demoRun = null;
    var btn = document.getElementById('btn-demo');
    if (btn && spec.demo) { btn.textContent = spec.demo.title; }
    if (reset && demoBase) {
      applyDemoState(cloneDemoState(demoBase));
      var stateEl = demoStateEl();
      if (stateEl) { stateEl.textContent = ''; }
      showDemoReadouts({});
    }
  }
  try {
    var spec = JSON.parse(document.getElementById('scene-spec').textContent);
    // Feature-test a WebGL context first: on a device or
    // viewer that cannot create one, nothing else is attempted.
    var probe = document.createElement('canvas');
    var gl = probe.getContext('webgl') ||
      probe.getContext('experimental-webgl');
    if (!gl) { showFallback(); return; }
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true });
    } catch (firstError) {
      // One retry without antialiasing -- cheaper for a weak
      // GPU to start -- before the fallback is accepted.
      renderer = new THREE.WebGLRenderer({ antialias: false });
    }
    // Cap the pixel ratio at 2: full device resolution on a
    // high-density phone screen is more pixels than a weak
    // GPU can push, for no visible gain at this size.
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(container.clientWidth, container.clientHeight);
    scene = new THREE.Scene();
    scene.background = new THREE.Color(0x101216);
    camera = new THREE.PerspectiveCamera(
      45, container.clientWidth / container.clientHeight, 1, 1000000);
    scene.add(new THREE.AmbientLight(0xffffff, 0.55));
    var key = new THREE.DirectionalLight(0xffffff, 0.9);
    key.position.set(1200, 1600, 2000);
    scene.add(key);
    var fill = new THREE.DirectionalLight(0x00e5ff, 0.25);
    fill.position.set(-1500, 800, -1200);
    scene.add(fill);
    // The design frame is X span, Y depth, Z up from the bench;
    // the group rotation lays it into the renderer's Y-up world.
    var machine = new THREE.Group();
    machine.rotation.x = -Math.PI / 2;
    scene.add(machine);
    spec.parts.forEach(function (part) {
      var size = part.size_mm, pos = part.position_mm;
      if (part.name === 'Suspension line') {
        var geo = new THREE.BufferGeometry().setFromPoints([
          new THREE.Vector3(pos[0], pos[1], pos[2] + size[2] / 2),
          new THREE.Vector3(pos[0], pos[1], pos[2] - size[2] / 2)
        ]);
        lineMesh = new THREE.Line(geo, new THREE.LineBasicMaterial({
          color: new THREE.Color(part.colour) }));
        machine.add(lineMesh);
        meshByName[part.name] = lineMesh;
        return;
      }
      var mesh = new THREE.Mesh(
        new THREE.BoxGeometry(size[0], size[1], size[2]),
        new THREE.MeshStandardMaterial({
          color: new THREE.Color(part.colour),
          metalness: 0.25, roughness: 0.6 }));
      mesh.position.set(pos[0], pos[1], pos[2]);
      machine.add(mesh);
      meshByName[part.name] = mesh;
    });
    // Shaped parts -- the robot (from the ONE robot definition)
    // and the practical's own apparatus props -- are richer
    // primitives (boxes, spheres, cylinders -- some running
    // joint-to-joint) in the same design frame, so they join
    // the same rotated group as the machine and share this one
    // renderer.
    var glowWords = ['visor', 'eye', 'light', 'antenna tip'];
    function renderShapedPart(part) {
      var size = part.size_mm, pos = part.position_mm;
      var lower = part.name.toLowerCase();
      var glow = glowWords.some(function (w) { return lower.indexOf(w) >= 0; });
      var material = new THREE.MeshStandardMaterial({
        color: new THREE.Color(part.colour),
        emissive: glow ? new THREE.Color(part.colour) : new THREE.Color(0x000000),
        emissiveIntensity: glow ? 0.35 : 0,
        metalness: 0.25, roughness: 0.6 });
      var mesh = null;
      var up = new THREE.Vector3(0, 1, 0);
      if (part.shape === 'sphere') {
        mesh = new THREE.Mesh(
          new THREE.SphereGeometry(size[0] / 2, 20, 14), material);
        mesh.position.set(pos[0], pos[1], pos[2]);
      } else if (part.shape === 'cylinder' && part.from_mm && part.to_mm) {
        var from = new THREE.Vector3(
          part.from_mm[0], part.from_mm[1], part.from_mm[2]);
        var to = new THREE.Vector3(
          part.to_mm[0], part.to_mm[1], part.to_mm[2]);
        var dir = to.clone().sub(from);
        var len = dir.length();
        // Unit-height cylinder, scaled to the segment length:
        // the demo re-solves the arm, so the segment must be
        // re-shapeable without rebuilding its geometry.
        mesh = new THREE.Mesh(
          new THREE.CylinderGeometry(size[0] / 2, size[0] / 2, 1, 16),
          material);
        mesh.position.copy(from.clone().add(to).multiplyScalar(0.5));
        mesh.quaternion.setFromUnitVectors(up, dir.normalize());
        mesh.scale.set(1, len, 1);
        if (part.name === 'Robot — Upper arm' ||
            part.name === 'Robot — Forearm') {
          armMeshes[part.name] = mesh;
        }
      } else if (part.shape === 'cylinder') {
        mesh = new THREE.Mesh(
          new THREE.CylinderGeometry(size[0] / 2, size[0] / 2, size[2], 20),
          material);
        mesh.position.set(pos[0], pos[1], pos[2]);
        // A cylinder with an axis follows it; one without
        // stands upright in the design frame (its length along
        // Z) -- the natural pose for an apparatus prop.
        var axis = part.axis || [0, 0, 1];
        mesh.quaternion.setFromUnitVectors(up, new THREE.Vector3(
          axis[0], axis[1], axis[2]).normalize());
      } else {
        mesh = new THREE.Mesh(
          new THREE.BoxGeometry(size[0], size[1], size[2]), material);
        mesh.position.set(pos[0], pos[1], pos[2]);
      }
      machine.add(mesh);
      meshByName[part.name] = mesh;
    }
    (spec.robot_parts || []).forEach(renderShapedPart);
    (spec.apparatus_parts || []).forEach(renderShapedPart);
    var overall = spec.overall_mm;
    var span = Math.max(overall[0], overall[1]);
    var grid = new THREE.GridHelper(span * 1.6, 16, 0x00e5ff, 0x343a42);
    scene.add(grid);
    centre = new THREE.Vector3(0, overall[2] / 2, 0);
    // The default ISO view stands on the side the robot
    // teacher's face points: spec.camera_home_mm is computed
    // from the visor, so the face is visible in the view the
    // document opens on. The old fixed home stood on the
    // opposite side and looked at the back of the robot's
    // head, so the visor and eyes were never visible. A spec
    // without a camera home keeps the old home, so a
    // hand-made scene still frames.
    var homeMm = spec.camera_home_mm || [
      overall[0] * 0.95, overall[2] * 1.05,
      overall[1] * 2.4 + overall[0] * 0.55];
    home = new THREE.Vector3(homeMm[0], homeMm[1], homeMm[2]);
    camera.position.copy(home);
    controls = new THREE.OrbitControls(camera, renderer.domElement);
    controls.target.copy(centre);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.autoRotateSpeed = 1.2;
    controls.update();
    // ---- demo base state: the solved arm's geometry from the
    // spec's own robot parts, and a snapshot of every mesh the
    // demo may move, so the demo starts from -- and returns
    // to -- exactly the scene as built.
    (function initDemoBase() {
      function partPos(name) {
        var found = null;
        (spec.robot_parts || []).forEach(function (p) {
          if (p.name === name) { found = p.position_mm; }
        });
        return found;
      }
      var shoulder = partPos('Robot — Shoulder'),
          elbow = partPos('Robot — Elbow'),
          hand = partPos('Robot — Wrist');
      if (shoulder && elbow && hand) {
        shoulderMm = shoulder.slice();
        baseHandMm = hand.slice();
        armL1 = Math.hypot(elbow[0] - shoulder[0], elbow[1] - shoulder[1],
                           elbow[2] - shoulder[2]);
        armL2 = Math.hypot(hand[0] - elbow[0], hand[1] - elbow[1],
                           hand[2] - elbow[2]);
        ['Robot — Gripper palm', 'Robot — Gripper prong, left',
         'Robot — Gripper prong, right'].forEach(function (name) {
          var pos = partPos(name);
          if (pos) {
            gripOffsets[name] = [pos[0] - hand[0], pos[1] - hand[1],
                                 pos[2] - hand[2]];
          }
        });
      }
      snapshotDemoBase();
    })();
    // Prove a frame renders BEFORE the fallback picture is
    // touched: only a scene that has actually drawn a frame
    // replaces the front view in the stage.
    renderer.render(scene, camera);
    container.innerHTML = '';
    container.appendChild(renderer.domElement);
  } catch (error) {
    showFallback();
    return;
  }
  var rotateBtn = document.getElementById('btn-rotate');
  rotateBtn.addEventListener('click', function () {
    controls.autoRotate = !controls.autoRotate;
    rotateBtn.className = controls.autoRotate ? 'on' : '';
  });
  var demoBtn = document.getElementById('btn-demo');
  if (demoBtn) {
    if (spec && spec.demo) {
      demoBtn.style.display = '';
      demoBtn.textContent = spec.demo.title;
      demoBtn.addEventListener('click', function () {
        if (demoRun) { stopDemo(true); return; }
        demoRun = { index: 0, tMs: 0, holdMs: 0,
                    current: cloneDemoState(demoBase) };
        demoBtn.textContent = 'DEMO RUNNING — TAP TO STOP';
        startDemoStep(demoRun, 0);
      });
    } else {
      demoBtn.style.display = 'none';
    }
  }
  document.getElementById('btn-reset').addEventListener('click', function () {
    camera.position.copy(home);
    controls.target.copy(centre);
    controls.update();
  });
  window.addEventListener('resize', function () {
    camera.aspect = container.clientWidth / container.clientHeight;
    camera.updateProjectionMatrix();
    renderer.setSize(container.clientWidth, container.clientHeight);
  });
  var lastFrameMs = 0;
  (function animate(nowMs) {
    requestAnimationFrame(animate);
    var dtMs = lastFrameMs ? (nowMs - lastFrameMs) : 16;
    lastFrameMs = nowMs || 0;
    if (demoRun) { stepDemo(dtMs); }
    controls.update();
    renderer.render(scene, camera);
  })();
})();
"""


def _scene_section_html(
    params: GantryParameters,
    front_uri: str | None = None,
    scene_props=None,
    template_data: dict | None = None,
    end_effector: str | None = None,
) -> str:
    spec = scene_spec_from_params(
        params, scene_props=scene_props,
        template_data=template_data, end_effector=end_effector,
    )
    # When the practical declares apparatus props and they are
    # in the scene, the intro names them -- the names come from
    # the spec itself, so no per-practical wording lives here.
    apparatus_sentence = ""
    if spec.get("apparatus_parts"):
        names = ", ".join(
            _esc(part["name"]) for part in spec["apparatus_parts"]
        )
        apparatus_sentence = (
            " Also in the scene, from the practical's own "
            f"apparatus: {names}."
        )
    # "<" is escaped so the embedded JSON can never close the
    # script element early; the values are the spec's own.
    spec_json = json.dumps(spec).replace("<", "\\u003c")
    three_js, orbit_js = three_js_assets()
    if front_uri is None:
        # The 3D stage's fallback front view carries the same
        # apparatus the scene does, so the picture it opens on
        # is the machine doing its practical.
        front_uri = dossier.machine_image_data_uris(
            params,
            apparatus_parts=spec.get("apparatus_parts"),
            end_effector=end_effector,
            include_suspended_load=includes_suspended_load(
                template_data
            ),
        ).get("front", "")
    # The stage opens on the static front view -- the same
    # picture the drawing sheet carries -- so it is never an
    # empty box: not on a device whose WebGL cannot start, and
    # not in a viewer that runs no JavaScript at all. The scene
    # script replaces it only after its first frame has drawn.
    fallback_html = ""
    if front_uri:
        fallback_html = (
            f'<img class="fallback-view" src="{front_uri}" '
            'alt="Front view of the machine">'
            '<div class="fallback-caption" id="blueprint-3d-caption">'
            "FRONT VIEW OF THE MACHINE — THE INTERACTIVE 3D SCENE "
            "REPLACES THIS PICTURE WHEN IT CAN RUN ON THIS DEVICE"
            "</div>"
        )
    # The inspector panel for this practical, when the
    # template is one of the seven known practicals or a
    # generated practical: controls whose values the inspector
    # script recomputes live, from the worked formulas (for a
    # generated practical, machine-only settings -- no practical
    # result is stated). The panel is plain HTML, so it works
    # even on a device whose WebGL cannot start.
    inspector_html = ""
    inspector_wire = ""
    inspector = (
        inspector_spec_for_template(template_data)
        if isinstance(template_data, dict)
        else None
    )
    if inspector is not None:
        controls_html = "".join(
            "<label>"
            + _esc(str(control["label"]))
            + ' <select id="'
            + _esc(str(control["id"]))
            + '">'
            + "".join(
                '<option value="'
                + _esc(str(option["value"]))
                + '"'
                + (
                    " selected"
                    if str(option["value"]) == str(control["default"])
                    else ""
                )
                + ">"
                + _esc(str(option["label"]))
                + "</option>"
                for option in control["options"]
            )
            + "</select></label>"
            for control in inspector["controls"]
        )
        inspector_html = (
            '<div class="inspector"><h3>'
            + _esc(str(inspector["title"]))
            + "</h3>"
            '<div class="inspector-controls">'
            + controls_html
            + "</div>"
            '<dl id="plan-out"></dl><div id="plan-table"></div></div>'
        )
        inspector_wire = (
            "<script>"
            + INSPECTOR_SCRIPT
            + "\nMimforgeInspector.wire(document, "
            + json.dumps(str(inspector["key"]))
            + ");</script>"
        )
    # The load sentence follows the scene itself: a pendulum
    # machine hangs its suspended load at the mid suspension
    # length; any other practical's load at the working point
    # is its own apparatus, held there by the robot teacher,
    # and the intro must not claim a suspended load the scene
    # does not carry.
    if any(
        part.get("name") == "Suspended mass"
        for part in spec.get("parts", [])
    ):
        load_sentence = (
            "with the suspended load at the mid suspension "
            f"length ({spec['suspension_length_mm']:.0f} mm of "
            "the "
            f"{spec['suspension_range_mm'][0]:.0f}–"
            f"{spec['suspension_range_mm'][1]:.0f} mm range)"
        )
    else:
        load_sentence = (
            "with the robot teacher holding the working point "
            f"at {spec['robot_pose']['target_mm'][2]:.0f} mm "
            "above the bench (the mid point of the "
            f"{spec['suspension_range_mm'][0]:.0f}–"
            f"{spec['suspension_range_mm'][1]:.0f} mm working "
            "range)"
        )
    label = dossier.generated_label(template_data)
    label_html = (
        f"<p><b>{_esc(label)}</b></p>"
        "<p>The demo and the inspector below are for this "
        "generated practical: the demo walks the robot hand "
        "through the generated steps over the schematic "
        "apparatus, and the inspector varies machine settings "
        "only. Neither states a practical result — no worked "
        "result was recovered from the video, and a teacher "
        "confirms the apparatus, steps and readings first.</p>"
        if label
        else ""
    )
    return f"""
<section class="frame">
<h2><span class="secno">01</span>INTERACTIVE 3D — THE MACHINE FROM ITS REAL DIMENSIONS</h2>
{label_html}
<p>Drag to orbit, scroll to zoom. Every box below is drawn at the
design's own dimensions — span {spec['overall_mm'][0]:.0f} mm,
depth {spec['overall_mm'][1]:.0f} mm, overall height
{spec['overall_mm'][2]:.0f} mm — {load_sentence}.{apparatus_sentence}</p>
<div class="stage"><div id="blueprint-3d">{fallback_html}</div></div>
<div class="stage-tools">
<button id="btn-rotate" type="button">AUTO-ROTATE</button>
<button id="btn-reset" type="button">RESET VIEW</button>
<button id="btn-demo" type="button" style="display:none">PLAY DEMO</button>
</div>
<div id="demo-readouts"></div>
<div id="demo-state"></div>
{inspector_html}
<script type="application/json" id="scene-spec">{spec_json}</script>
<script>{three_js.decode('utf-8')}</script>
<script>{orbit_js.decode('utf-8')}</script>
{inspector_wire}
<script>{_SCENE_SCRIPT}</script>
</section>"""


# -------------------------------------------------- manifest / plans


def _manifest_data(
    manifest: Any, params, template_data: dict,
    *, include_suspended_load: bool = True,
):
    """The manifest as a plain dict: the supplied one when given,
    else derived from the design the way the dossier derives it.
    ``include_suspended_load`` is False for a machine whose
    practical hangs no suspended load: the derived manifest
    then states "none fitted" instead of the spool default."""
    data = dossier._manifest_dict(manifest)
    if data is not None:
        return data
    return dossier._derive_manifest(
        params, template_data,
        include_suspended_load=include_suspended_load,
    )


def _manifest_digest(data: dict) -> str:
    """The manifest's SHA-256 digest, the value task plans are
    bound to: through the manifest type when the dict round-trips
    through it, else over the dict's canonical JSON."""
    try:
        return manifest_digest(CapabilityManifest.from_dict(data))
    except Exception:
        canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _manifest_section_html(data: dict | None) -> str:
    if data is None:
        return (
            "<p>No capability manifest could be derived for this "
            "design: the design gives no usable dimensions, so "
            "nothing about the machine's capability is stated "
            "rather than guessed.</p>"
        )
    rows = [
        ("PLATFORM", str(data.get("platform_id", ""))),
        ("END EFFECTOR", str(data.get("end_effector", ""))),
    ]
    if data.get("reach_mm") is not None:
        rows.append(("REACH", f"{data['reach_mm']:.0f} mm from the "
                              "centre of the beam"))
    else:
        rows.append(("REACH", "not stated"))
    if data.get("reach_note"):
        rows.append(("REACH NOTE", str(data["reach_note"])))
    rows.append(
        ("AXES", ", ".join(str(a) for a in data.get("axes", []) or []))
    )
    rows.append(
        (
            "ALLOWED PRIMITIVES",
            ", ".join(
                str(p) for p in data.get("allowed_primitives", []) or []
            ),
        )
    )
    rows.append(
        (
            "SPEED CAP",
            f"{float(data.get('max_tool_speed_mm_s', 0.0)):.0f} mm/s",
        )
    )
    if data.get("max_payload_kg") is not None:
        rows.append(("MAX PAYLOAD", f"{data['max_payload_kg']} kg"))
    table = dossier._spec_table(rows)
    ranges = data.get("parameter_ranges") or {}
    ranges_html = ""
    if ranges:
        body = "".join(
            "<tr>"
            f"<td>{_esc(name)}</td>"
            f'<td class="num">{band.get("min", "")}</td>'
            f'<td class="num">{band.get("max", "")}</td>'
            f"<td>{_esc(band.get('unit', ''))}</td>"
            "</tr>"
            for name, band in sorted(ranges.items())
            if isinstance(band, dict)
        )
        ranges_html = (
            "<h3>PARAMETER RANGES</h3>"
            "<table><thead><tr><th>PARAMETER</th>"
            "<th class='num'>MIN</th><th class='num'>MAX</th>"
            f"<th>UNIT</th></tr></thead><tbody>{body}</tbody></table>"
        )
    digest = _manifest_digest(data)
    return (
        table
        + ranges_html
        + f'<p class="meta">MANIFEST DIGEST (SHA-256): {_esc(digest)}</p>'
    )


def _task_plans_html(task_plans) -> str:
    if not task_plans:
        return f"<p>{_NO_TASK_PLANS_LINE}</p>"
    out = []
    for entry in task_plans:
        plan = entry
        digest = ""
        if isinstance(entry, dict) and isinstance(
            entry.get("task_plan"), dict
        ):
            plan = entry["task_plan"]
            digest = str(entry.get("manifest_digest", "") or "")
        if not isinstance(plan, dict):
            continue
        title = str(plan.get("title", "") or "Untitled task plan")
        task_id = str(plan.get("task_id", "") or "")
        steps = plan.get("steps") or []
        items = []
        for step in steps:
            if not isinstance(step, dict):
                continue
            bits = [f"<b>{_esc(step.get('action', ''))}</b>"]
            if step.get("target_mm") is not None:
                bits.append(f"target {step['target_mm']} mm")
            if step.get("speed_mm_s") is not None:
                bits.append(f"at {step['speed_mm_s']} mm/s")
            changes = step.get("parameter_changes") or {}
            if isinstance(changes, dict) and changes:
                bits.append(
                    "sets "
                    + ", ".join(
                        f"{_esc(name)} = {_esc(value)}"
                        for name, value in changes.items()
                    )
                )
            items.append("<li>" + " — ".join(bits) + "</li>")
        summary = (
            f"<h3>{_esc(title)}</h3>"
            f'<p class="meta">TASK ID {_esc(task_id)} · '
            f"{len(steps)} STEP(S)"
            + (f" · VALIDATED AGAINST MANIFEST {_esc(digest[:16])}…"
               if digest else "")
            + "</p>"
        )
        listing = f"<ol>{''.join(items)}</ol>" if items else ""
        payload = json.dumps(entry, indent=2, sort_keys=True)
        out.append(
            summary
            + listing
            + "<details><summary>TASK PLAN — JSON, AS VALIDATED</summary>"
            + f"<pre>{_esc(payload)}</pre></details>"
        )
    if not out:
        return f"<p>{_NO_TASK_PLANS_LINE}</p>"
    return "\n".join(out)


# ------------------------------------------------------ verification


def _verification_html(verification, template_data=None) -> str:
    label = dossier.generated_label(template_data)
    if label:
        # Teacher-confirm verification never renders a PASS, a
        # fitted value or a tolerance band -- whatever a caller
        # supplied, a generated practical has no verified worked
        # result to pass against. The plain statement replaces
        # the verdict entirely.
        return (
            f"<p><b>{_esc(label)}</b></p>"
            "<p><b>Verification: NOT VERIFIED — TEACHER TO "
            "CONFIRM.</b> This practical was generated from a "
            "video; no worked result was recovered from the "
            "video and none is claimed here, so there is no "
            "PASS to state. A teacher confirms the apparatus, "
            "the steps and any readings against the video "
            "first; only then can a result be worked and "
            "verified.</p>"
        )
    if not isinstance(verification, dict):
        return f"<p>{_NO_VERIFICATION_LINE}</p>"
    out = []
    if verification.get("title"):
        out.append(f"<h3>{_esc(verification['title'])}</h3>")
    summary = verification.get("summary")
    if isinstance(summary, str):
        summary = [summary]
    for line in summary or []:
        out.append(f"<p>{_esc(line)}</p>")
    fitted = verification.get("fitted")
    rows = []
    if isinstance(fitted, list):
        for item in fitted:
            if isinstance(item, dict):
                rows.append(
                    (
                        str(item.get("name", "")),
                        item.get("value", ""),
                        str(item.get("unit", "")),
                    )
                )
    elif isinstance(fitted, dict):
        for name, item in fitted.items():
            if isinstance(item, dict):
                rows.append(
                    (str(name), item.get("value", ""), str(item.get("unit", "")))
                )
            else:
                rows.append((str(name), item, ""))
    if rows:
        body = "".join(
            "<tr>"
            f"<td>{_esc(name)}</td>"
            f'<td class="num">{_esc(value)}</td>'
            f"<td>{_esc(unit)}</td>"
            "</tr>"
            for name, value, unit in rows
        )
        out.append(
            "<table><thead><tr><th>FITTED VALUE</th>"
            "<th class='num'>VALUE</th><th>UNIT</th></tr></thead>"
            f"<tbody>{body}</tbody></table>"
        )
    if verification.get("verdict") is not None:
        out.append(
            f"<p><b>Verdict:</b> {_esc(verification['verdict'])}</p>"
        )
    tolerance = verification.get("tolerance")
    if tolerance is not None:
        if isinstance(tolerance, (dict, list)):
            tolerance = json.dumps(tolerance, sort_keys=True)
        out.append(f"<p><b>Tolerance:</b> {_esc(tolerance)}</p>")
    if not out:
        return f"<p>{_NO_VERIFICATION_LINE}</p>"
    return "\n".join(out)


def _identification_html(identification, template_data=None) -> str:
    """The identification block for the verification section: the
    proposed template and its confidence (low confidence labelled
    as such), the evidence, and -- unless the caller knows the
    video supplied measured rows -- the plain statement that the
    video contributed no measurement, so the worked values are
    never read as measurements from the video. Malformed input
    renders nothing: a broken identification record must never
    break the export. With no identification given, nothing is
    rendered and the document is exactly as before -- except for
    a generated practical, whose identification block always
    carries its exact label and states plainly that no library
    practical was applied to this video."""
    label = dossier.generated_label(template_data)
    lines: list[str] = []
    if identification is not None:
        try:
            from .identification import identification_lines

            lines = identification_lines(identification)
        except Exception:
            lines = []
    if not lines and not label:
        return ""
    out = ["<h3>IDENTIFICATION — WHAT THE VIDEO SHOWS</h3>"]
    if label:
        out.append(f"<p><b>{_esc(label)}</b></p>")
        out.append(
            "<p>No library practical was applied to this video: "
            "the practical in this blueprint was generated from "
            "the video itself, and a teacher confirms it "
            "against the video before it is trusted.</p>"
        )
    out.extend(f"<p>{_esc(line)}</p>" for line in lines)
    return "\n".join(out)


def _track_identity_line(label, coverage, identity, verb="TRACKED") -> str:
    """One track's plain-words line: BOTH its coverage and its
    identity verdict. A failed identity is named FAILED with the
    plain reason, never left to read as a success from the
    coverage figure alone; an unchecked identity says so, never
    passes quietly. ``coverage`` prefers the measured figure
    (``coverage_measured``) when the record carries it."""
    if isinstance(coverage, (int, float)) and not isinstance(coverage, bool):
        head = f"{label} — {verb} IN {float(coverage):.0%} OF FRAMES"
    else:
        head = f"{label} — COVERAGE NOT MEASURED"
    if isinstance(identity, dict) and "passed" in identity:
        if identity.get("passed"):
            return (
                head + " — IDENTITY CONFIRMED: THE FOLLOWED THING "
                "MATCHED THE OBJECT IT WAS ASKED FOR"
            )
        reason = str(identity.get("reason") or "").strip()
        if reason:
            return head + f" — IDENTITY FAILED: {reason}"
        return head + " — IDENTITY FAILED"
    return (
        head + " — IDENTITY WAS NOT CHECKED, SO THIS COVERAGE "
        "SAYS NOTHING ABOUT WHETHER THE RIGHT THING WAS FOLLOWED"
    )


def _coverage_of(record) -> float | None:
    """The measured coverage of a serialised track record, when
    it carries one -- the headline the import itself reports,
    never the bridged figure folded in silently."""
    if not isinstance(record, dict):
        return None
    for key in ("coverage_measured", "coverage"):
        value = record.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def tracking_identity_lines(demonstration) -> list[str]:
    """The plain-words lines for the verification section's
    tracking block: per track, BOTH the coverage and the identity
    verdict, with the plain reason when identity failed. A
    demonstration whose object track failed identity -- or that
    recorded no track at all -- also states plainly that no
    measurement from the video's tracking was used, so the fitted
    values above are never read as measurements from the video.
    A photo demonstration carries no video track and renders
    nothing; malformed input renders nothing."""
    if not isinstance(demonstration, dict):
        return []
    if demonstration.get("kind") == "photo":
        return []
    lines: list[str] = []
    track = demonstration.get("track")
    track_failed = False
    if isinstance(track, dict):
        identity = demonstration.get("track_identity")
        if not isinstance(identity, dict):
            identity = track.get("identity")
        lines.append(
            _track_identity_line(
                "OBJECT TRACK", _coverage_of(track), identity
            )
        )
        track_failed = isinstance(identity, dict) and (
            "passed" in identity and not identity.get("passed")
        )
    else:
        lines.append(
            "NO OBJECT TRACK WAS RECORDED FROM THIS VIDEO — "
            "NOTHING WAS FOLLOWED, SO THERE IS NO COVERAGE AND NO "
            "IDENTITY TO REPORT"
        )
        track_failed = True
    performer_track = demonstration.get("performer_track")
    if isinstance(performer_track, dict):
        lines.append(
            _track_identity_line(
                "PERFORMER TRACK",
                _coverage_of(performer_track),
                demonstration.get("performer_identity"),
                verb="FOLLOWED",
            )
        )
    elif demonstration.get("performer_attempted"):
        lines.append(
            "PERFORMER: THE PERSON TRACKER RAN BUT COULD NOT "
            "SEPARATE THE PERFORMER FROM THE SCENE — NO PERFORMER "
            "TRACK WAS RECORDED"
        )
    if track_failed:
        lines.append(
            "NO MEASUREMENT FROM THIS VIDEO'S TRACKING WAS USED IN "
            "THIS BLUEPRINT — THE FITTED VALUES ABOVE ARE THE "
            "TEMPLATE'S WORKED EXAMPLE, NOT MEASUREMENTS FROM THE "
            "VIDEO"
        )
    return lines


def _tracking_identity_html(demonstration, template_data=None) -> str:
    """The tracking block for the verification section: the
    demonstration record's tracks, each with its coverage AND its
    identity verdict in plain words, so a track that covered 99%
    of the frames while following the wrong thing is named as a
    failure, never left to read as a success. Malformed input
    renders nothing: a broken demonstration record must never
    break the export. With no demonstration given, nothing is
    rendered and the document is exactly as before."""
    if demonstration is None:
        return ""
    try:
        lines = tracking_identity_lines(demonstration)
    except Exception:
        return ""
    if not lines:
        return ""
    if dossier.generated_label(template_data):
        # A generated practical has no fitted values and no
        # worked example for the tracking line to point at.
        lines = [
            (
                "NO MEASUREMENT FROM THIS VIDEO'S TRACKING WAS "
                "USED IN THIS BLUEPRINT — NO WORKED RESULT WAS "
                "RECOVERED, AND A TEACHER CONFIRMS ANY READING "
                "BEFORE IT IS USED"
                if line.startswith(
                    "NO MEASUREMENT FROM THIS VIDEO'S TRACKING"
                )
                else line
            )
            for line in lines
        ]
    out = ["<h3>TRACKING — COVERAGE AND IDENTITY</h3>"]
    out.extend(f"<p>{_esc(line)}</p>" for line in lines)
    return "\n".join(out)


def _worked_example_html(template_data: dict) -> str:
    """The worked example for the verification section: the
    template's readings table and the working that follows from
    it, computed by :mod:`mimforge.worked_example` from the
    template's own data -- never hard-coded numbers. Empty when
    the template carries no readings table to work from.

    The section also carries the whole practical the way the
    titration and electrolysis templates set the standard: the
    method summary (the template's own step titles), the
    precautions, and the discrepancy checks -- so a reader can
    follow the run and knows what the machine does when the
    numbers disagree."""
    try:
        example = build_worked_example(template_data)
    except Exception:
        example = None
    if not example:
        return ""
    table = example["table"]
    head = "".join(f"<th>{_esc(cell)}</th>" for cell in table["headers"])
    body = "".join(
        "<tr>"
        + "".join(
            f'<td class="num">{_esc(cell)}</td>' for cell in row
        )
        + "</tr>"
        for row in table["rows"]
    )
    steps = "".join(
        f"<li>{_esc(step)}</li>" for step in example["steps"]
    )
    notes = "".join(
        f'<p class="meta">{_esc(note)}</p>' for note in example["notes"]
    )
    method = example.get("method") or []
    method_html = ""
    if method:
        items = "".join(
            f"<li>{_esc(title)}</li>" for title in method
        )
        method_html = (
            "<h3>METHOD — THE STEPS THE MACHINE PERFORMS</h3>"
            f"<ol>{items}</ol>"
        )
    precautions = example.get("precautions") or []
    precautions_html = ""
    if precautions:
        items = "".join(
            f"<li>{_esc(text)}</li>" for text in precautions
        )
        precautions_html = (
            "<h3>PRECAUTIONS</h3>"
            f"<ul>{items}</ul>"
        )
    checks = example.get("discrepancy_checks") or []
    checks_html = ""
    if checks:
        items = "".join(
            "<li><b>"
            + _esc(check["detects"])
            + "</b> — "
            + _esc(check["diagnosis"])
            + "</li>"
            for check in checks
        )
        checks_html = (
            "<h3>DISCREPANCY CHECKS — WHAT THE MACHINE DOES WHEN "
            "NUMBERS DISAGREE</h3>"
            f"<ul>{items}</ul>"
        )
    label = dossier.generated_label(template_data)
    teacher_confirm = bool(
        label
        or example.get("teacher_confirm")
        or example.get("worked_result_status") == "not_recovered"
    )
    if teacher_confirm:
        # A generated practical has no worked readings to head
        # the section with: the heading and intro state
        # teacher-confirm and not-recovered plainly, and an
        # empty table is not dressed up as a readings table.
        heading = (
            "<h3>WORKED EXAMPLE — TEACHER TO CONFIRM "
            "(NO WORKED RESULT RECOVERED)</h3>"
        )
        intro = (
            (f"<p><b>{_esc(label)}</b></p>" if label else "")
            + "<p>Not verified and not recovered: no worked "
            "result was recovered from the video, so none is "
            "stated here. "
            + (
                "The table holds only the readings actually "
                "recovered from the video; a teacher confirms "
                "every value before it is used.</p>"
                if table["rows"]
                else "No readings were recovered from the video, "
                "so there are no readings to tabulate; a teacher "
                "supplies them. Unseen values are never "
                "fabricated.</p>"
            )
        )
    else:
        heading = (
            "<h3>WORKED EXAMPLE — THE READINGS AND THE WORKING</h3>"
        )
        intro = (
            "<p>The template's worked readings, and the arithmetic "
            "that follows from them, so the fitted values above can "
            "be checked instead of taken on trust.</p>"
        )
    table_html = (
        "<table><thead><tr>"
        f"{head}</tr></thead><tbody>{body}</tbody></table>"
        if table["headers"]
        else ""
    )
    return (
        heading
        + intro
        + table_html
        + f"<ol>{steps}</ol>"
        f"{notes}"
        f"{method_html}"
        f"{precautions_html}"
        f"{checks_html}"
    )


def _variations_html(template_data: dict) -> str:
    """The variations section: what changes when the
    practical's conditions change, with the expected results
    computed from the template's worked values (see
    :mod:`mimforge.variations`). Empty when the template is
    not one of the seven known practicals and not generated.
    A generated practical's variations carry its exact label:
    they are settings for a teacher to confirm, never expected
    results."""
    try:
        variations = build_variations(template_data)
    except Exception:
        variations = None
    if not variations:
        return ""
    head = "".join(
        f"<th>{_esc(cell)}</th>" for cell in variations["columns"]
    )
    body = "".join(
        "<tr>"
        + "".join(
            f'<td class="num">{_esc(cell)}</td>'
            if index > 0
            else f"<td>{_esc(cell)}"
            + (
                " (WORKED RUN)"
                if row.get("worked")
                else ""
            )
            + "</td>"
            for index, cell in enumerate(row["cells"])
        )
        + "</tr>"
        for row in variations["rows"]
    )
    notes = "".join(
        f"<p>{_esc(note)}</p>" for note in variations["notes"]
    )
    label = dossier.generated_label(template_data)
    label_html = f"<p><b>{_esc(label)}</b></p>" if label else ""
    return (
        f"<h3>{_esc(variations['title'])}</h3>"
        + label_html
        + f"<p>{_esc(variations['intro'])}</p>"
        "<table><thead><tr>"
        f"{head}</tr></thead><tbody>{body}</tbody></table>"
        f"{notes}"
    )


def _architecture_html(
    params: GantryParameters,
    template_data: dict,
    manifest_data: dict | None,
) -> str:
    """The robot architecture section: the robot teacher's
    parts breakdown and its no-fall budget, computed from the
    stated mass model in :mod:`mimforge.robot_model` -- never
    an asserted safety factor. The budget's worst case is the
    arm at full reach holding the heaviest mass this
    practical's worked data has it carry (see
    :func:`mimforge.variations.payload_for_template`)."""
    try:
        layout = robot_layout(params)
        budget = robot_stability_budget(
            layout,
            payload_kg=payload_for_template(template_data),
        )
    except Exception:
        return ""
    height_mm = layout.height_m * 1000.0
    reach_mm = budget["reach_m"] * 1000.0
    speed_cap = None
    if isinstance(manifest_data, dict):
        speed_cap = manifest_data.get("max_tool_speed_mm_s")
    facts = [
        ("ROBOT HEIGHT", f"{height_mm:.0f} mm"),
        ("ARM REACH", f"{reach_mm:.0f} mm from the shoulder"),
        (
            "STATION",
            f"{layout.station_x_m * 1000.0:.0f} mm from the bench "
            "centre, at the machine's right-front corner",
        ),
        ("END EFFECTOR", "two-prong gripper"),
    ]
    if speed_cap is not None:
        facts.append(
            ("SPEED CAP", f"{float(speed_cap):.0f} mm/s at the gripper")
        )
    facts_html = "".join(
        f"<tr><td>{_esc(name)}</td><td>{_esc(value)}</td></tr>"
        for name, value in facts
    )
    mass_rows = "".join(
        "<tr>"
        f"<td>{_esc(row['group'])}</td>"
        f"<td>{len(row['parts'])}</td>"
        f'<td class="num">{row["mass_kg"]:.1f}</td>'
        f'<td class="num">{row["centre_z_m"] * 1000.0:.0f}</td>'
        f'<td class="num">{row["mh"] * 1000.0:.0f}</td>'
        "</tr>"
        for row in budget["mass_model"]
    )
    total = budget["total_mass_kg"]
    cog_mm = budget["cog_height_m"] * 1000.0
    sum_mh = budget["sum_mh"] * 1000.0
    overturning_rows = "".join(
        "<tr>"
        f"<td>{_esc(term['term'])}</td>"
        f"<td>{_esc(term['working'])}</td>"
        f'<td class="num">{term["moment_n_m"]:.2f}</td>'
        "</tr>"
        for term in budget["overturning"]
    )
    direction_rows = "".join(
        "<tr>"
        f"<td>{_esc(d['direction'])}</td>"
        f'<td class="num">{d["half_width_m"] * 1000.0:.0f}</td>'
        f'<td class="num">{d["restoring_n_m"]:.1f}</td>'
        f'<td class="num">{d["safety_factor"]:.2f}</td>'
        f'<td class="num">{d["tip_angle_deg"]:.1f}°</td>'
        "</tr>"
        for d in budget["directions"]
    )
    binding = min(
        budget["directions"], key=lambda d: d["safety_factor"]
    )
    payload = budget["payload_kg"]
    return (
        "<h3>THE ROBOT TEACHER — PARTS AND STABILITY</h3>"
        "<p>One robot teacher stands at every machine the app "
        "builds: a wheeled disc base, a pedestal column, a "
        "torso with a chest panel, a head with a visor and "
        "glowing eyes, a working arm ending in the two-prong "
        "gripper, and a rest arm parked at its side. The same "
        "figure stands in the 3D scene and on the drawing "
        "sheet, drawn from the one robot definition.</p>"
        "<table><tbody>"
        f"{facts_html}</tbody></table>"
        "<h3>MASS MODEL — STATED, SO THE ARITHMETIC CAN BE CHECKED</h3>"
        "<p>The robot has no weighed prototype: the masses "
        "below are the design's stated assumptions, grouped "
        "from the robot's 27 named parts, with each group's "
        "centre height taken from the design's own proportions. "
        "If the built robot weighs differently, this budget "
        "must be recomputed from the real masses.</p>"
        "<table><thead><tr><th>GROUP</th><th>PARTS</th>"
        "<th class='num'>MASS (kg)</th>"
        "<th class='num'>CENTRE (mm)</th>"
        "<th class='num'>m × h (kg·mm)</th>"
        "</tr></thead><tbody>"
        f"{mass_rows}"
        "<tr>"
        f"<td>TOTAL · centre of gravity = {sum_mh:.0f} / {total:.1f}</td>"
        "<td></td>"
        f'<td class="num">{total:.1f}</td>'
        f'<td class="num">{cog_mm:.0f} mm</td>'
        f'<td class="num">{sum_mh:.0f}</td>'
        "</tr></tbody></table>"
        "<h3>STABILITY — THE NO-FALL BUDGET, COMPUTED</h3>"
        "<p>Worst case, computed term by term — the working "
        "arm at full reach"
        + (
            f" holding the {payload * 1000.0:.0f} g top load "
            "this practical's worked data has it carry"
            if payload > 0
            else " carrying no load: this practical's worked "
            "data gives the arm nothing to hold, so the "
            "payload term is zero and the arm alone is the "
            "overturning load"
        )
        + ", tipping about the edge of the support polygon. "
        "Each overturning term is a mass times gravity times "
        "its horizontal offset from the base centre; each "
        "restoring moment is the whole robot's weight times "
        "the support half-width. The app's robot has no "
        "stabiliser pads: its support polygon is its wheeled "
        "base, deck edge forward and wheel line sideways, and "
        "the budget is computed on that base, not on pads it "
        "does not have.</p>"
        "<table><thead><tr><th>OVERTURNING TERM</th><th>WORKING</th>"
        "<th class='num'>MOMENT (N·m)</th>"
        "</tr></thead><tbody>"
        f"{overturning_rows}"
        "<tr>"
        "<td>Total overturning</td><td></td>"
        f"<td class='num'>{budget['overturning_total_n_m']:.1f}</td>"
        "</tr></tbody></table>"
        "<table><thead><tr><th>DIRECTION</th>"
        "<th class='num'>HALF-WIDTH (mm)</th>"
        "<th class='num'>RESTORING (N·m)</th>"
        "<th class='num'>SAFETY FACTOR</th>"
        "<th class='num'>TIP ANGLE</th>"
        "</tr></thead><tbody>"
        f"{direction_rows}</tbody></table>"
        f"<p><b>Safety factor {binding['safety_factor']:.2f} "
        f"({binding['direction']}) is the binding one</b> — the "
        "smallest of the two directions. The static tip angle "
        "is the tilt the machine must be pushed past before "
        "it can tip at all. No tilt cut is claimed here: the "
        "app's safety is the monitor's 250 mm/s speed cap, "
        "the wired E-stop chain and the heartbeat in the QNX "
        "section, not a tilt sensor the design does not "
        "state.</p>"
    )


def _time_and_space_html(params: GantryParameters, plan) -> str:
    """The time-and-space section: the bench the machine
    needs, the floor its robot parks on, the reach of its
    arm, the time to build it and the power it takes -- every
    figure from the design, or labelled an estimate with its
    basis stated. Nothing here is measured, and no figure is
    invented: where the design states no value, the section
    says so instead of claiming one."""
    try:
        bench = bench_footprint_mm(params)
        robot = robot_base_footprint_mm(params)
        layout = robot_layout(params)
    except Exception:
        return ""
    bench_w = bench["half_extents_mm"][0] * 2.0
    bench_d = bench["half_extents_mm"][1] * 2.0
    bay_w = robot["half_extents_mm"][0] * 2.0
    bay_d = robot["half_extents_mm"][1] * 2.0
    reach_mm = (
        layout.upper_arm_m + layout.forearm_m + layout.gripper_m
    ) * 1000.0
    steps = len(getattr(plan, "steps", []) or [])
    build_minutes = steps * 30
    build_hours = build_minutes / 60.0
    return (
        "<h3>TIME AND SPACE</h3>"
        "<table><tbody>"
        "<tr><td>BENCH FOOTPRINT</td>"
        f"<td>{bench_w:.0f} × {bench_d:.0f} mm — the gantry's span "
        "by its base depth, from the design's own "
        "dimensions</td></tr>"
        "<tr><td>ROBOT PARKING BAY</td>"
        f"<td>{bay_w:.0f} × {bay_d:.0f} mm — the robot's deck disc, "
        "standing clear of the bench at its station</td></tr>"
        "<tr><td>WORKING ENVELOPE</td>"
        f"<td>Arm reach {reach_mm:.0f} mm from the shoulder, over "
        "the bench to the working point; keep 1 m clear in "
        "front of the bench while the robot demonstrates — a "
        "working rule, not a measurement, so nothing stands "
        "in the arm's sweep</td></tr>"
        "<tr><td>BUILD TIME</td>"
        f"<td>About {build_hours:.1f} hours — estimate only, from "
        f"the {steps} coupling steps in section 07 at 30 "
        "minutes per step (fitting, fastening and checking "
        "each step). Not a measured time</td></tr>"
        "<tr><td>POWER</td>"
        "<td>Not stated: the design gives no supply rating. "
        "The wiring is extra-low voltage only, from a "
        "current-limited bench supply through the bench "
        "power inlet; no battery capacity or run time is "
        "claimed</td></tr>"
        "</tbody></table>"
    )


# ------------------------------------------------------------ builder


def build_blueprint_html(
    *,
    project_title: str,
    template_data: dict,
    params: GantryParameters,
    tier_boms: dict,
    assessment: RiskAssessment,
    code: CodeBundle,
    lesson=None,
    db: PartsDB | None = None,
    assembly_tier: str = "prototype",
    specification: dict | None = None,
    manifest=None,
    task_plans=None,
    verification=None,
    polished_prose: dict | None = None,
    identification=None,
    demonstration=None,
) -> str:
    """Assemble the blueprint document. Pure builder -- the
    sign-off gate lives in :func:`export_blueprint_document`,
    exactly as the production document splits its gate the same
    way. When ``specification`` is None it is built here from the
    same arguments (the manifest included), and when it cannot be
    built the specification section states plainly what is
    missing instead of failing. ``polished_prose`` maps prose
    section ids (see :func:`blueprint_prose_sections`) to
    replacement texts; only those prose texts change -- figures
    elsewhere are never touched by it. ``identification`` is a
    proposal from :mod:`mimforge.identification` (or its dict
    form): when given, section 09 names the proposed template
    and its confidence -- low confidence labelled as such -- and
    states in plain words when the video contributed no
    measurement, so the worked values are never read as
    measurements from the video. ``demonstration`` is the
    serialised demonstration record from an import (or its dict
    form): when given, section 09 also renders each track's
    coverage AND identity verdict in plain words -- a track that
    failed identity is named FAILED with its reason, never left
    to read as a success from its coverage alone -- and the
    identification is taken from the record when no explicit
    ``identification`` was passed. With neither given, section
    09 is exactly as before."""
    db = db if db is not None else PartsDB()
    template_data = template_data if isinstance(template_data, dict) else {}
    tier_boms = tier_boms if isinstance(tier_boms, dict) else {}
    # The demonstration record carries the identification when
    # the caller did not pass one explicitly -- the import stores
    # both in the same record, so the export needs only the
    # record to render both blocks.
    if identification is None and isinstance(demonstration, dict):
        identification = demonstration.get("identification")
    practical = template_data.get("practical", {}) or {}
    title = str(practical.get("title", "Untitled practical"))
    subject = str(practical.get("subject", ""))
    platform = str(template_data.get("platform_id") or PLATFORM_ID)
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # -- the manifest first: the fitted end effector drives
    #    the prose build steps, the wiring and the coupling
    #    sequence alike, so a servo-gate or clamp machine never
    #    shows a spool drum in any of them. A machine whose
    #    practical hangs no suspended load and declares no end
    #    effector states "none fitted" here, not the spool
    #    default -- the manifest must not claim hardware the
    #    machine does not carry.
    suspended = includes_suspended_load(template_data)
    manifest_data = _manifest_data(
        manifest, params, template_data,
        include_suspended_load=suspended,
    )
    manifest_effector = (
        str(manifest_data.get("end_effector", ""))
        if isinstance(manifest_data, dict)
        and manifest_data.get("end_effector")
        else None
    )

    # -- polishable prose: the document's own texts, replaced by
    #    the polished versions where a polish pass supplied them.
    prose = {
        section["id"]: section["text"]
        for section in blueprint_prose_sections(
            template_data=template_data,
            params=params,
            tier_boms=tier_boms,
            assessment=assessment,
            code=code,
            lesson=lesson,
            specification=specification,
            end_effector=manifest_effector,
        )
    }
    if polished_prose:
        for section_id, text in polished_prose.items():
            if section_id in prose:
                prose[section_id] = _cap_prose(text)

    # -- the mandatory specification: built here when the caller
    #    did not supply one, stated plainly when it cannot be.
    #    It is built from the same manifest the manifest
    #    section shows, so the specification cannot declare a
    #    spool drum for a servo-gate or clamp machine.
    if specification is None:
        try:
            specification = dossier.build_specification(
                project_title=project_title,
                template_data=template_data,
                params=params,
                tier_boms=tier_boms,
                assessment=assessment,
                code=code,
                manifest=manifest_data,
                lesson=lesson,
            )
        except Exception:
            specification = None
    spec_html = dossier.specification_section_html(
        _apply_spec_prose(specification, prose)
    )
    label = dossier.generated_label(template_data)
    if label and label not in spec_html:
        # As in the dossier: a caller-supplied specification
        # without the generated label does not strip it from
        # the document.
        spec_html = f"<p><b>{_esc(label)}</b></p>" + spec_html
    label_html = (
        f'<div class="dim"><b>{_esc(label)}</b></div>' if label else ""
    )

    # -- drawing sheet: the machine from every side + the robot,
    #    with the practical's own apparatus in place.
    _low, _high = params.suspension_range_mm
    _mid = (float(_low) + float(_high)) / 2.0
    apparatus_parts = _apparatus_parts(
        template_data.get("scene_props"),
        {
            "working_point": [
                float(params.carriage_x_mm),
                0.0,
                float(params.height_mm) - _mid,
            ],
            "bench": [float(params.carriage_x_mm), 0.0, 0.0],
        },
    )
    images = dossier.machine_image_data_uris(
        params,
        apparatus_parts=apparatus_parts or None,
        end_effector=manifest_effector,
        include_suspended_load=includes_suspended_load(template_data),
    )
    views_html = "".join(
        f'<figure><img src="{images[key]}" alt="{key} view">'
        f"<figcaption>{key.upper()} VIEW</figcaption></figure>"
        for key in ("front", "side", "top", "internals")
        if key in images
    )
    robot_svg = dossier.robot_outline_svg(params)

    # -- panels, wiring, materials, build steps.
    panel = build_panel_layout(template_data)
    wiring = build_wiring_diagram(
        params,
        tier_boms[assembly_tier],
        db=db,
        template_data=template_data,
        end_effector=manifest_effector,
    )
    plan = build_assembly_plan(
        params, assembly_tier, db=db, template_data=template_data,
        end_effector=manifest_effector,
        include_suspended_load=includes_suspended_load(template_data),
    )
    materials_html = ""
    for tier in list(TIERS) + [
        t for t in tier_boms if t not in TIERS
    ]:
        if tier not in tier_boms:
            continue
        bom = dossier._as_bom(tier_boms[tier])
        if bom is not None:
            materials_html += dossier._bom_table(bom)
    coupling_html = ""
    for step in plan.steps:
        step_text = prose.get(f"build:step:{step.index}", step.text)
        coupling_html += (
            '<div class="step">'
            f"<h3>STEP {step.index} OF {step.total} — "
            f"{_esc(step.part_name.upper())}</h3>"
            f"<p>{_esc(step_text)}</p>"
            f'<p class="meta">The part is {_esc(step.approach_text)}; '
            f"materials for this step: {_money(step.lines_total_ngn)} "
            f"at {_esc(plan.tier)} prices.</p>"
            "</div>"
        )

    # -- manifest + task plans.
    manifest_html = _manifest_section_html(manifest_data)
    plans_html = _task_plans_html(task_plans)

    # -- controller code: summary + the checked source itself.
    #    The design-parameters table lists the fitted machine's
    #    dimensions only: a machine with no suspended load lists
    #    no spool dimensions, exactly as its controller source
    #    dump lists none.
    params_data = design_parameters(
        params, include_suspended_load=suspended
    )
    params_rows = "".join(
        f"<tr><td>{_esc(key)}</td><td>{_esc(value)}</td></tr>"
        for key, value in sorted(params_data.items())
    )
    motions = code.controller.count("kernel.execute")
    code_summary = (
        "<table><tbody>"
        f"<tr><td>Controller safety check</td><td>"
        f"{'PASSED' if code.controller_report.passed else 'FAILED'}</td></tr>"
        f"<tr><td>Control panel safety check</td><td>"
        f"{'PASSED' if code.panel_report.passed else 'FAILED'}</td></tr>"
        f"<tr><td>Motion commands in the sequence</td><td>{motions}</td></tr>"
        f"<tr><td>Controller source</td><td>{len(code.controller)} characters</td></tr>"
        f"<tr><td>Control panel source</td><td>{len(code.control_panel)} characters</td></tr>"
        "</tbody></table>"
    )

    if assessment is not None and assessment.signed_by:
        signoff = (
            f"SIGNED BY {_esc(assessment.signed_by)} — "
            f"{_esc(assessment.signed_at or '')} — EXPORT OPEN"
        )
    else:
        signoff = "NOT SIGNED — EXPORT STAYS CLOSED"
    low, high = params.suspension_range_mm
    dims = (
        f"SPAN {params.span_mm:.0f} mm · HEIGHT {params.height_mm:.0f} mm · "
        f"SECTION {params.section_mm:.0f} mm · BASE DEPTH "
        f"{params.base_depth_mm:.0f} mm · SUSPENSION RANGE {low:.0f}–{high:.0f} mm"
    )
    assembly_bom = dossier._as_bom(tier_boms.get(assembly_tier))
    assembly_total_note = (
        f" Provisional total: {_esc(assembly_bom.total_note)}"
        if assembly_bom is not None and assembly_bom.is_provisional
        else ""
    )

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{_esc(project_title)} — Mimforge blueprint</title>
<style>{_CSS}</style>
</head>
<body>
<header>
<h1>BLUEPRINT — {_esc(project_title)}</h1>
{label_html}
<div class="dim">{_esc(title)} · {_esc(subject)} · PLATFORM {_esc(platform)} · GENERATED {_esc(generated_at)}</div>
<div class="dim">{_esc(dims)}</div>
<div class="dim">SIGN-OFF: {_esc(signoff)}</div>
</header>
<main>
{_scene_section_html(params, images.get("front"), template_data.get("scene_props"), template_data=template_data, end_effector=manifest_effector)}
<section class="frame">
<h2><span class="secno">02</span>DRAWING SHEET — ELEVATIONS AND INTERNALS</h2>
<div class="views">{views_html}</div>
<p class="meta">{_esc(dims)}</p>
<p>The machine complete: outside from the front, the side and above, and
taken apart inside — every part the materials list names, drawn from the
same design the app builds.{' The practical\u2019s own apparatus is drawn in place in the front elevation and listed in the internals view: ' + ', '.join(_esc(part['name']) for part in apparatus_parts) + '.' if apparatus_parts else ''}</p>
<div class="views"><figure>{robot_svg}<figcaption>ROBOT — FRONT ELEVATION</figcaption></figure></div>
<p>The robot teacher stands at the machine's right-front corner, drawn
here to scale from the same design.</p>
</section>
<section class="frame">
{spec_html}
</section>
<section class="frame">
<h2><span class="secno">04</span>CONTROL PANELS</h2>
{panel_svg(panel)}
</section>
<section class="frame">
<h2><span class="secno">05</span>WIRING</h2>
{wiring_svg(wiring)}
</section>
<section class="frame">
<h2><span class="secno">06</span>MATERIALS &amp; COST — EVERY TIER</h2>
{materials_html}
</section>
<section class="frame">
<h2><span class="secno">07</span>BUILD STEPS — STEP-BY-STEP COUPLING</h2>
<p class="meta">Assembly priced at the {_esc(plan.tier.upper())} tier;
the full materials for every tier are listed above. Total materials
at this tier: {_money(plan.total_ngn)}.{assembly_total_note}</p>
{coupling_html}
</section>
<section class="frame">
<h2><span class="secno">08</span>CAPABILITY MANIFEST &amp; TASK PLANS</h2>
{manifest_html}
<h3>TASK PLANS</h3>
{plans_html}
</section>
<section class="frame">
<h2><span class="secno">09</span>VERIFICATION RESULTS</h2>
{_verification_html(verification, template_data)}
{_identification_html(identification, template_data)}
{_tracking_identity_html(demonstration, template_data)}
{_worked_example_html(template_data)}
</section>
<section class="frame">
<h2><span class="secno">10</span>VARIATIONS — WHAT CHANGES, AND WHAT TO EXPECT</h2>
{_variations_html(template_data)}
</section>
<section class="frame">
<h2><span class="secno">11</span>ROBOT ARCHITECTURE</h2>
{_architecture_html(params, template_data, manifest_data)}
</section>
<section class="frame">
<h2><span class="secno">12</span>TIME AND SPACE</h2>
{_time_and_space_html(params, plan)}
</section>
<section class="frame">
{dossier.qnx_section_html()}
</section>
<section class="frame">
<h2><span class="secno">13</span>CONTROLLER CODE</h2>
{code_summary}
<h3>DESIGN PARAMETERS</h3>
<table><tbody>{params_rows}</tbody></table>
<details><summary>CONTROLLER SOURCE — AS GENERATED AND CHECKED</summary>
<pre>{_esc(code.controller)}</pre></details>
<details><summary>CONTROL PANEL SOURCE — AS GENERATED AND CHECKED</summary>
<pre>{_esc(code.control_panel)}</pre></details>
</section>
</main>
<footer>Generated by Mimforge — blueprint for {_esc(project_title)} ·
self-contained: no network, no external files. Prices are the parts
database's local-market estimates.</footer>
</body>
</html>
"""
    return doc


def export_blueprint_document(
    *,
    out_path: str | Path,
    assessment: RiskAssessment,
    specification: dict | None = None,
    **build_kwargs,
) -> Path:
    """Write the blueprint document. The sign-off gate runs
    FIRST -- before any rendering or writing -- exactly as the
    signed package and the production document gate theirs:
    ``risk.ExportBlocked`` propagates until a named teacher's
    valid sign-off exists. The specification gate runs right
    after it: when ``specification`` is None one is built from
    the same arguments, and a specification missing what_it_is,
    what_it_does, materials or limits refuses the export before
    a byte is written."""
    risk.assert_export_ready(assessment)
    if specification is None:
        specification = dossier.build_specification(
            project_title=str(build_kwargs.get("project_title", "")),
            template_data=build_kwargs.get("template_data") or {},
            params=build_kwargs.get("params"),
            tier_boms=build_kwargs.get("tier_boms") or {},
            assessment=assessment,
            code=build_kwargs.get("code"),
            manifest=build_kwargs.get("manifest"),
            lesson=build_kwargs.get("lesson"),
        )
    assert_specification_ready(specification)
    doc = build_blueprint_html(
        assessment=assessment, specification=specification, **build_kwargs
    )
    out = Path(out_path)
    out.write_text(doc, encoding="utf-8")
    return out
