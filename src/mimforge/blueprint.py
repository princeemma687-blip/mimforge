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
from .blueprint3d import scene_spec_from_params, three_js_assets
from .bom import TIERS, PartsDB
from .delivery import (
    CodeBundle,
    assert_specification_ready,
    design_parameters,
)
from .design import PLATFORM_ID, GantryParameters
from .manifest import CapabilityManifest, manifest_digest
from .risk import RiskAssessment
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
            plan = build_assembly_plan(params, "prototype", db=PartsDB())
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
        machine.add(new THREE.Line(geo, new THREE.LineBasicMaterial({
          color: new THREE.Color(part.colour) })));
        return;
      }
      var mesh = new THREE.Mesh(
        new THREE.BoxGeometry(size[0], size[1], size[2]),
        new THREE.MeshStandardMaterial({
          color: new THREE.Color(part.colour),
          metalness: 0.25, roughness: 0.6 }));
      mesh.position.set(pos[0], pos[1], pos[2]);
      machine.add(mesh);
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
        mesh = new THREE.Mesh(
          new THREE.CylinderGeometry(size[0] / 2, size[0] / 2, len, 16),
          material);
        mesh.position.copy(from.clone().add(to).multiplyScalar(0.5));
        mesh.quaternion.setFromUnitVectors(up, dir.normalize());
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
    }
    (spec.robot_parts || []).forEach(renderShapedPart);
    (spec.apparatus_parts || []).forEach(renderShapedPart);
    var overall = spec.overall_mm;
    var span = Math.max(overall[0], overall[1]);
    var grid = new THREE.GridHelper(span * 1.6, 16, 0x00e5ff, 0x343a42);
    scene.add(grid);
    centre = new THREE.Vector3(0, overall[2] / 2, 0);
    home = new THREE.Vector3(
      overall[0] * 0.95, overall[2] * 1.05, overall[1] * 2.4 + overall[0] * 0.55);
    camera.position.copy(home);
    controls = new THREE.OrbitControls(camera, renderer.domElement);
    controls.target.copy(centre);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.autoRotateSpeed = 1.2;
    controls.update();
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
  (function animate() {
    requestAnimationFrame(animate);
    controls.update();
    renderer.render(scene, camera);
  })();
})();
"""


def _scene_section_html(
    params: GantryParameters,
    front_uri: str | None = None,
    scene_props=None,
) -> str:
    spec = scene_spec_from_params(params, scene_props=scene_props)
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
        front_uri = dossier.machine_image_data_uris(params).get("front", "")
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
    return f"""
<section class="frame">
<h2><span class="secno">01</span>INTERACTIVE 3D — THE MACHINE FROM ITS REAL DIMENSIONS</h2>
<p>Drag to orbit, scroll to zoom. Every box below is drawn at the
design's own dimensions — span {spec['overall_mm'][0]:.0f} mm,
depth {spec['overall_mm'][1]:.0f} mm, overall height
{spec['overall_mm'][2]:.0f} mm — with the suspended load at the
mid suspension length ({spec['suspension_length_mm']:.0f} mm of
the {spec['suspension_range_mm'][0]:.0f}–{spec['suspension_range_mm'][1]:.0f} mm range).{apparatus_sentence}</p>
<div class="stage"><div id="blueprint-3d">{fallback_html}</div></div>
<div class="stage-tools">
<button id="btn-rotate" type="button">AUTO-ROTATE</button>
<button id="btn-reset" type="button">RESET VIEW</button>
</div>
<script type="application/json" id="scene-spec">{spec_json}</script>
<script>{three_js.decode('utf-8')}</script>
<script>{orbit_js.decode('utf-8')}</script>
<script>{_SCENE_SCRIPT}</script>
</section>"""


# -------------------------------------------------- manifest / plans


def _manifest_data(manifest: Any, params, template_data: dict):
    """The manifest as a plain dict: the supplied one when given,
    else derived from the design the way the dossier derives it."""
    data = dossier._manifest_dict(manifest)
    if data is not None:
        return data
    return dossier._derive_manifest(params, template_data)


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


def _verification_html(verification) -> str:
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
    elsewhere are never touched by it."""
    db = db if db is not None else PartsDB()
    template_data = template_data if isinstance(template_data, dict) else {}
    tier_boms = tier_boms if isinstance(tier_boms, dict) else {}
    practical = template_data.get("practical", {}) or {}
    title = str(practical.get("title", "Untitled practical"))
    subject = str(practical.get("subject", ""))
    platform = str(template_data.get("platform_id") or PLATFORM_ID)
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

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
        )
    }
    if polished_prose:
        for section_id, text in polished_prose.items():
            if section_id in prose:
                prose[section_id] = _cap_prose(text)

    # -- the mandatory specification: built here when the caller
    #    did not supply one, stated plainly when it cannot be.
    if specification is None:
        try:
            specification = dossier.build_specification(
                project_title=project_title,
                template_data=template_data,
                params=params,
                tier_boms=tier_boms,
                assessment=assessment,
                code=code,
                manifest=manifest,
                lesson=lesson,
            )
        except Exception:
            specification = None
    spec_html = dossier.specification_section_html(
        _apply_spec_prose(specification, prose)
    )

    # -- drawing sheet: the machine from every side + the robot.
    images = dossier.machine_image_data_uris(params)
    views_html = "".join(
        f'<figure><img src="{images[key]}" alt="{key} view">'
        f"<figcaption>{key.upper()} VIEW</figcaption></figure>"
        for key in ("front", "side", "top", "internals")
        if key in images
    )
    robot_svg = dossier.robot_outline_svg(params)

    # -- panels, wiring, materials, build steps.
    panel = build_panel_layout(template_data)
    wiring = build_wiring_diagram(params, tier_boms[assembly_tier], db=db)
    plan = build_assembly_plan(params, assembly_tier, db=db)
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
    manifest_html = _manifest_section_html(
        _manifest_data(manifest, params, template_data)
    )
    plans_html = _task_plans_html(task_plans)

    # -- controller code: summary + the checked source itself.
    params_data = design_parameters(params)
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
<div class="dim">{_esc(title)} · {_esc(subject)} · PLATFORM {_esc(platform)} · GENERATED {_esc(generated_at)}</div>
<div class="dim">{_esc(dims)}</div>
<div class="dim">SIGN-OFF: {_esc(signoff)}</div>
</header>
<main>
{_scene_section_html(params, images.get("front"), template_data.get("scene_props"))}
<section class="frame">
<h2><span class="secno">02</span>DRAWING SHEET — ELEVATIONS AND INTERNALS</h2>
<div class="views">{views_html}</div>
<p class="meta">{_esc(dims)}</p>
<p>The machine complete: outside from the front, the side and above, and
taken apart inside — every part the materials list names, drawn from the
same design the app builds.</p>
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
at this tier: {_money(plan.total_ngn)}.</p>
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
{_verification_html(verification)}
</section>
<section class="frame">
{dossier.qnx_section_html()}
</section>
<section class="frame">
<h2><span class="secno">11</span>CONTROLLER CODE</h2>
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
