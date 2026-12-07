# Blueprint build record — direct builds folded into the app

This file is the build record for the four direct TR-1T-standard blueprints (Hooke, Moments, Titration, Electrolysis v2), written while they were built directly with Muse in chat (2026-12-05 – 2026-12-07) and folded into the Mimforge app repo on 2026-12-07 as part of Stage B, Prince's order to build the direct blueprints' accuracy into the app itself. The live record is kept at `goals/hackathon-and-competition-planning/hidden_files/direct-build/BUILD_RECORD.md`; this copy is the repo's snapshot of it. The app's own blueprint exporter (src/mimforge/blueprint.py, blueprint3d.py) now implements the same standard: worked example, practical-aware export, apparatus + robot BOM, live demo + inspector, variations, computed stability, apparatus on the drawing sheet.


Complete enough that someone else could rebuild the same four documents
from scratch. The v1 record lives in `PROCESS.md` steps 1–9; this record
covers the v2 rebuild (steps 10–16) and re-states the v1 facts it depends
on. No app original was modified; nothing was pushed to GitHub; Prince
was not messaged during this work.

## 1. Deliverables (the four documents)

All in `~/workspace/goals/hackathon-and-competition-planning/hidden_files/`:

| File | Size | Verifier | node --check |
|---|---|---|---|
| `mimforge-blueprint-hooke-direct-v2.html` | 739,829 B | 45/45 | clean |
| `mimforge-blueprint-moments-direct-v2.html` | 745,388 B | 47/47 | clean |
| `mimforge-blueprint-titration-direct-v2.html` | 744,213 B | 47/47 | clean |
| `mimforge-blueprint-electrolysis-direct-v2.html` | 743,912 B | 48/48 | clean |

Each is a single self-contained HTML file (zero external references):
TR-1T CSS + stage/inspector shell, the 3D scene (Three.js inlined), the
A-101 drawing sheet (inline SVG), 14 sections, and a rasterised PNG
fallback of the front view in the stage. The inspector works from the
DOM alone, so the plan and tables are live even if WebGL cannot start;
the 3D stage hides its fallback image after the first real frame.

## 2. Code — every file, role, size

Workdir: `~/workspace/goals/hackathon-and-competition-planning/hidden_files/direct-build/`

### Generators

| File | Size | Role |
|---|---|---|
| `build_direct.py` | 22,532 B | v1 generator (document shell, styles, robot builder, drawing-sheet renderer, QtSvg rasterizer `svg_png_uri`, v1 verifier). v2 reuses its `svg_png_uri` unchanged. |
| `build_direct_v2.py` | 56,702 B | v2 generator. TR-1T CSS + stage/inspector shell; `SCENE_TEMPLATE` (the shared scene script, split by exact extraction from Hooke v2's proven 23,803-char scene script — never retyped); `bench_gantry_js()` (floor + bench + gantry from data dims); `assemble_scene_js()` (fills the `__SLOTS__`); `front_elevation_group()` + `robot_side_svg()` (drawing sheet elevations); `drawing_sheet_v2()` (Sheet A-101, plan drawn from the placement data); `fallback_svg()` + `_rasterize()` (QtSvg PNG fallback); `placement_report()` / `_support_aabb()` / `_shoulder_world()` (placement arithmetic); `framing_report()` (camera framing arithmetic); `verify_v2()` (the verifier — see §4); `build_v2()` (assembles, writes, verifies, node-checks). |

### Data files (v2 — the four documents)

| File | Size | Practical |
|---|---|---|
| `data_hooke_v2.py` | 39,269 B | Hooke's law (spring k = 15/25/40, single/series/parallel) |
| `data_moments_v2.py` | 41,067 B | Principle of moments (known 50/100/200 g, unknown 80/100/160 g) |
| `data_titration_v2.py` | 42,783 B | Acid-base titration (indicator × HCl 0.050/0.100/0.200) |
| `data_electrolysis_v2.py` | 40,153 B | Electrolysis / copper plating (I 0.25/0.50/1.00 A × t 900/1800/2700 s) |

Each data file carries the same fields: `INSPECTOR_HTML` (variation
inputs + plan + parts list), sections `S01`–`S14` + `SECTIONS` + `TOC`,
`INSPECTOR_JS` (`computePlan()` + `resetSim()` + `stepSim()` state
machine), `APPARATUS_JS` (the practical's apparatus as Three.js groups
with `registerPart` entries), `CHEST_TITLE`, `CAMS`, `TARGET`, `ROBOT`
(position/rotation/arm angles/head), `SIMPARTS`, `LABELS_JS`,
`PART_HEAD`/`PART_ARMR`/`PART_ARML`, `bench_mm`, `gantry`
(span/height/section/offset/z), `carriage` (x/w/h/rod),
`gantry_blurb`, `inspector_selectors`, `placement` (bench rect, robot
centre, support/base sizes, gantry rect, `robot_front`, working
points), `drawing_note`, `drawing_front_extra`, `required_strings`.

### Data files (v1 — sources of the verified numbers, untouched)

| File | Size |
|---|---|
| `data_hooke.py` | 16,098 B |
| `data_moments.py` | 18,089 B |
| `data_titration.py` | 22,808 B |
| `data_electrolysis.py` | 20,741 B |

### Scratch / exercise scripts (in `/tmp`, not deliverables)

| File | Role |
|---|---|
| `/tmp/extract_inspector.py` | Extracts the `computePlan` script verbatim from each built HTML into `/tmp/<name>-inspector.js` for the Node exercise. |
| `/tmp/exercise_inspectors.js` | Node driver: runs each inspector in `vm` against a DOM stub for every control combination (33 total) against hand-computed expectations, then smoke-tests `stepSim` through a full run with mocked `simParts`. Result: 43 PASS, 0 FAIL. |
| `/tmp/render_sheets.py` | Renders each A-101 sheet SVG to PNG via the QtSvg rasterizer (`/tmp/sheets/<name>-a101.png`) for eyeballing. |
| `/tmp/cdp_shot.js` | Node CDP driver: loads a blueprint in headless Chrome (SwiftShader), waits in real time, captures console errors, page state (canvas, fallback display, run state, readouts) and a clipped screenshot of the stage. |

## 3. Instruments

- **Three.js r128 + OrbitControls**, inlined from the app's own assets
  (read-only source, never modified):
  `~/workspace/mimforge/src/mimforge/assets/three.min.js` (603,445 B)
  and `orbitcontrols.min.js` (26,375 B). Same library the app bundles,
  so the comparison isolates execution, not taste.
- **QtSvg rasterizer** (`svg_png_uri` in `build_direct.py`): renders the
  A-101 SVG and the stage fallback to PNG via PySide6 `QSvgRenderer`
  with a `QGuiApplication` in place (needed for `<text>`). Run with
  `QT_QPA_PLATFORM=offscreen`.
- **Python**: `~/workspace/.tools/mimforge-cleanroom-venv-stage5/bin/python`
  (system `python3` has no PySide6) with
  `LD_LIBRARY_PATH=$HOME/workspace/.tools/qt-libs` (libEGL/libOSMesa —
  `/lib` is wiped on VM restarts).
- **node --check** (Node v24.22.1): syntax-checks the emitted scene
  script (written to `/tmp/<name>-scene.js` per build).
- **The verifier** (`verify_v2` in `build_direct_v2.py`): runs on every
  build against the BUILT html. Check groups and counts per file:
  13 base checks (single file > 500 KB; no external refs; fallback img
  in stage; fallback fail caption wired; fallback swap after first
  frame; plan output present; computePlan defined; computePlan wired
  to every control; run readouts present; drawing sheet A-101;
  drawing plan from placement; QNX honest wording; chest screen sim
  hook) + 2 inspector-selector checks + 5 placement checks (scene
  robot position / rotation / bench match the declared placement;
  robot support clear of bench; regression: old (-190,190) placement
  FAILS) + reach checks, one per working point (Hooke 2, others 3;
  cap 570 mm) + 3 sheet-layout checks (plan captions clear of plan
  rects; plan captions clear of title block; title-block project name
  fits its cell) + 5 framing checks (iso/front/side frame spans floor
  to gantry top; target centred; regression: old Hooke iso camera
  fails) + 2 carriage checks (carriage at declared x; regression:
  old offset formula misplaces Hooke) + section-text checks, one per
  `required_strings` entry (Hooke 12, moments 13, titration 13,
  electrolysis 14) + scene-script node --check. Totals: Hooke 45,
  moments 47, titration 47, electrolysis 48.
- **Headless Chromium** for real WebGL screenshots:
  `~/.cache/ms-playwright/chromium-1254/chrome-linux64/chrome`
  (Chrome for Testing 158.0.8127.18), flags `--headless=new
  --no-sandbox --disable-gpu --use-angle=swiftshader
  --enable-unsafe-swiftshader`, driven over CDP by
  `/tmp/cdp_shot.js`. SwiftShader is software GL: the sim runs
  ~10–20× slower than real time (each frame is expensive), but the
  frames are real renders — the fallback img hides only after the
  first real frame, and the run state/readouts advance. No console
  errors in any run; only SwiftShader `ReadPixels` performance
  warnings (driver notes, not errors).
- **Inspector exercise** (Node, DOM stub): see §2. The stub provides
  `document.getElementById` (elements with `value`, `innerHTML`,
  `textContent`, `addEventListener`), a `THREE.Color` stub, and a
  no-op `drawChest`. `computePlan` is driven for every control
  combination; `stepSim` is driven through a full run with mocked
  `simParts` (rotation/position/scale/visible/material mocks per
  file) until the terminal phase, asserting the final readouts.

## 4. Design data and numbers engines

### The machine (same for all four — stated mass model, section 04)

26.0 kg robot; Σmh 11,890 kg·mm; centre of gravity 457 mm.
Overturning terms (computed, not asserted): arm pair 12.95 N·m +
torso/head lean 2.08 N·m + payload term (payload kg × 9.81 × 0.570 m).
Restoring: 71.4 N·m on pads (support 720 × 560, half-width 0.280 m),
61.2 N·m on wheels (640 × 480, half-width 0.240 m). Tip angle
atan(0.280/0.457) = 31.5° on pads. Speed cap 250 mm/s, held by the
safety monitor. Arm reach 570 mm (segments 250 + 300 mm; angles by
2-link IK where stated, otherwise authored rest poses — see §6).

### Per-practical numbers (sources: v1 data files + PROCESS.md steps 6–8)

**Hooke** — gantry 700 × 1100, section 40, base depth 320, carriage
120 × 60 with drop rod. Loads 100–500 g in 100 g steps; extension
e = (m·g)/k_eff, k_eff = k (single), k/2 (series), 2k (parallel);
working limit 300 mm (engine cuts the load range). Standard run
k = 25 N/m single: e = 39.2 / 78.5 / 117.7 / 157.0 / 196.2 mm.
Payload 0.50 kg → overturning 17.8 N·m, **SF 4.0** (3.4 wheels).
Cost NGN 443,500. Placement: robot (-1150, 0, 0) rot 0; gantry
offset -250 (columns -600/+100); carriage world x -600; spring
(-600, 1460, 40); shoulder (-1010, 875, 0) → hanger 535 mm, spares
549 mm; support clearance 40 mm. Camera target (-380, 1100, 0),
iso (1320, 1700, 2250).

**Moments** — gantry 800 × 1200, section 40, base depth 340,
carriage 120 × 60, no rod. Rows (a,b) = (12.0,15.1), (16.0,19.9),
(20.0,25.2), (24.0,29.8), (28.0,35.1); least-squares slope 1.2475
(998/800), X = 100/1.2475 = **80.16 g**; slope-points check 1.25 →
80.0 g (0.2% apart). Inspector slope = M/X (ideal line); settings
a = 12–28 cm, b ≤ 45 cm. Payload 0.16 kg → overturning 15.9 N·m,
**SF 4.5** (3.8 wheels). Cost NGN 444,500. Placement: robot
(-105, 0, 650) rot 0 (front of bench, facing the class); shoulder
(35, 875, 650) → known 517 mm, unknown 518 mm, pivot 413 mm;
support clearance 20 mm. Camera target (0, 1150, 370),
iso (1750, 1800, 2850).

**Titration** — gantry 700 × 1200, section 40, base depth 400,
carriage 120 × 60, no rod. HCl 0.100 mol/dm³, pipette 25.0 cm³
NaOH; titres rough 24.90 (excluded), concordant 24.60 / 24.60,
mean 24.60 cm³; n(HCl) = 0.00246 mol; c(NaOH) = **0.0984 mol/dm³**
(1.6% below 0.100). Inspector: expected titre = 0.0984 × 25.0 / c
→ 49.20 / 24.60 / 12.30 cm³ for c = 0.050 / 0.100 / 0.200.
Payload 0.30 kg → overturning 16.7 N·m, **SF 4.3** (3.7 wheels).
Cost NGN 485,500. Placement: robot (0, 0, 730) rot π/2; shoulder
(0, 875, 590) → tap 461 mm, flask neck 422 mm, flask 391 mm;
support clearance 20 mm; station at bench front edge z = 200.
Camera target (0, 1150, 370), iso (1750, 1800, 2850).

**Electrolysis** — gantry 750 × 1200, section 40, base depth 400,
carriage 120 × 60, no rod; gantry pushed forward to z = +120.
I = 0.50 A, t = 1800 s, Q = 900 C; predicted mass
63.5 × 900 / (2 × 96485) = **0.296 g**; measured gain
12.73 − 12.44 = 0.29 g (2.03% below). Inspector: Q = I·t,
m = 63.5·Q/(2·96485); nine settings 0.074–0.888 g. Payload
0.15 kg → overturning 15.9 N·m, **SF 4.5** (3.9 wheels). Cost
NGN 479,000. Placement: robot (0, 0, 730) rot π/2; shoulder
(0, 875, 590) → cathode 413 mm, cell 404 mm, cathode after lift
445 mm; cathode at x = 0, (0, 1010, 200). Camera target
(0, 1150, 370), iso (1750, 1800, 2850).

### Camera framing (fov 42°, half-angle 21°)

A downward-looking camera has an asymmetric frame: the top ray
climbs at (21° − elevation) and the bottom ray falls at
(21° + elevation), where elevation = atan2(cam_y − target_y,
horizontal distance). The frame must span from below the floor to
50 mm above the tallest part (gantry top: Hooke 2000 mm, others
2100 mm). This is `framing_report()` in the generator; the
front/side cameras sit at D = 3300 with the target at the same
height (level views, symmetric frames).

### The A-101 sheet

980 × 668 SVG: front elevation (gantry, bench, robot elevation,
apparatus extra per practical), side view, plan drawn from the
placement data (true footprints, independent X/depth scales), plan
captions below the rects (plan depth 88 px, captions at py+100 /
py+116), title block at y = 592 (PROJECT / DWG NO: A-101 / TITLE /
SCALE / ALL DIMENSIONS IN MILLIMETRES / SHEET 1 OF 1). The
front-standing robots are drawn displaced left in the front
elevation (noted in the caption via `drawing_note`); the plan shows
true positions.

## 5. Steps in order

Steps 1–11 (v1 + Hooke v2 + comparison) are in `PROCESS.md`; the v2
work is steps 10–16:

10. Hooke v2 planned to the TR-1T standard (2026-12-05).
11. Hooke v2 built: 738,654 B, verifier 27/27, node --check clean.
12. Hooke placement fix + scaffold refactor (2026-12-07): robot out
    of the bench footprint (-1150), gantry offset -250, IK arm angles,
    placement checks + regression in the verifier, plan drawn from
    placement data.
13. Moments v2 built (2026-12-07).
14. Titration v2 built (2026-12-07).
15. Electrolysis v2 built (2026-12-07).
16. Verification round (2026-12-07): sheet-layout fix (plan captions
    + title block), camera-framing fix (asymmetric frame math, cameras
    pulled back, targets raised), carriage-offset fix (Hooke carriage
    -350 → -600), chest-staleness fixes, GANTRY label fix; final
    verifier 45/47/47/48; inspector exercise 43/43; live WebGL
    screenshots of all four stages.

## 6. How to rebuild from scratch

```bash
cd ~/workspace/goals/hackathon-and-competition-planning/hidden_files/direct-build
export LD_LIBRARY_PATH=$HOME/workspace/.tools/qt-libs
PY=~/workspace/.tools/mimforge-cleanroom-venv-stage5/bin/python
$PY build_direct_v2.py hooke_v2        # -> ../mimforge-blueprint-hooke-direct-v2.html
$PY build_direct_v2.py moments_v2
$PY build_direct_v2.py titration_v2
$PY build_direct_v2.py electrolysis_v2
# each prints its verifier checks (all must PASS) and runs node --check
# on the emitted scene script
python3 /tmp/extract_inspector.py       # re-extract inspector scripts
node /tmp/exercise_inspectors.js        # 43 checks, all must PASS
LD_LIBRARY_PATH=$HOME/workspace/.tools/qt-libs $PY /tmp/render_sheets.py
# -> /tmp/sheets/<name>-a101.png — eyeball each sheet
node /tmp/cdp_shot.js "file://$HOME/workspace/goals/hackathon-and-competition-planning/hidden_files/mimforge-blueprint-hooke-direct-v2.html" /tmp/sheets/hooke-stage.png 12000 "#stage"
# -> live WebGL screenshot of the stage (repeat per file)
```

To add a fifth practical: copy a `data_<name>_v2.py`, fill the fields
listed in §2 (sections, inspector, apparatus, placement, cameras),
add it to the build loop. The generator needs no changes unless the
new practical needs a new scene slot.

## 7. Honest limits

- **Poses are authored, not IK-solved.** Hooke's gripper was solved
  onto the pan (2-link IK, rest/full-extension angles verified
  numerically); moments/titration/electrolysis use solved rest poses
  with the same arm model. The verifier checks shoulder-to-working-
  point distance (≤ 570 mm), not gripper contact.
- **3D verified in headless Chromium on this VM** (SwiftShader), not
  on Prince's phone. On a narrow phone screen the default ISO frame
  is tighter than on desktop; the user can zoom out with the
  controls. The fallback discipline (static front view + plain
  caption, swapped in if WebGL fails) is the guarantee on the phone.
- **The chest screen shows the phase and the value as of the last
  transition**, not a continuously live number; the readout bar under
  the stage carries the live numbers.
- **The sims are time-compressed** (a real Hooke run, titration, or
  30-minute electrolysis takes far longer); each stage intro says so.
- **QNX section is host-verified, on-target pending** — the control
  system is verified on the host and in its C test suite (220/220);
  it has not yet been compiled and run on QNX itself. The documents
  say this in section 14.
- **Costs are this document's own itemised estimates** for the robot
  + bench as drawn (NGN 443,500 / 444,500 / 485,500 / 479,000); the
  Mimforge app prices the gantry machine by tiers instead.

## Addendum — step 17 (2026-12-07, coordinator review)

Prince's verdict on Hooke v2 was "It's okay but there is an error the robot is in the table". The placement fix (robot to (-1150, 0, 0), gantry offset -250 mm, carriage world x=-600, support clears the bench by 40 mm; verifier parses the built HTML and regression-tests the old (-190, 190) placement as FAIL) is steps 12–16. The coordinator's screenshot review then found the robot's head showed its blank back in the default ISO view for moments/titration/electrolysis, so the default ISO camera was moved to the face side in those three files (camera azimuth matches face azimuth within 0.1°; Hooke's camera untouched), the Hooke GANTRY label was lowered clear of the toolbar, and the electrolysis ANODE/CATHODE/CELL labels were separated. Verifier counts stayed 45/45, 47/47, 47/47, 48/48; inspector exercise 43/43. Full detail in PROCESS.md step 17.
