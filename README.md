# Mimforge

**Mimforge Studio designs the machine; QNX runs it.**

**Teachers demonstrate. Students watch once — then the apparatus is packed away.
Mimforge turns one demonstration into a machine that can teach it again, safely.**

The control system Mimforge generates for a machine is a **full QNX
control system**: a machine-controller process and an **independent
safety-monitor process** talking over **native QNX message passing**,
with a **`/dev/mimforge` resource manager**, SCHED_FIFO scheduling
(monitor 60, heartbeat 51, control 50), and a latching safety
protocol — all under `qnx/`, host-verified by **220 checks, 0
failures** (93 timing + 127 safety, including fault injection
between two real processes). Status, stated plainly:
**host-verified; the QNX target files are written against the QNX
8.0 API but have not been compiled with qcc and have not been
executed on QNX or under QEMU — the on-target QEMU evidence step is
pending the QNX SDP 8.0 session** (see `qnx/README.md`).

Mimforge is a Windows-first, offline-first desktop application that creates
**teaching machines** from videos of teachers demonstrating practicals and
skills. It is built education-first (Nigerian schools, WAEC practicals), on a
**practical-agnostic engine**: any practical enters the system as data (a
`PracticalTemplate` + a recorded demonstration), never as special-case code.

## The pipeline

1. **Demonstration** — a teacher records (or imports) a video of a practical,
   with narration. The original is kept untouched and hashed.
2. **Extraction** — the engine tracks the task object the template
   names by colour through the video, measures periodic motion when
   the track supports it, and transcribes the narration locally.
   (Hand/body pose tracking is not in this build — the scope freeze
   keeps perception to the colour-prompt object track.)
3. **Structuring** — the demonstration is drafted into a teachable sequence of
   steps (title, narration, expected observation, learner check, safety
   notes). **The teacher edits and approves every step — nothing
   auto-publishes.**
4. **Design** — steps are matched to generic motion primitives; the
   machine is designed from the parameterised bench-gantry platform
   (the one platform in the V1 scope freeze) fitted to the school's
   bench and budget tier, with parametric CAD generated locally.
5. **Code + control panels** — a step-sequenced controller and a control panel
   are generated from templates. Generated code can only call the safety
   kernel's primitive API — it can never command motors directly or exceed
   the kernel's speed/force caps.
6. **Materials** — a bill of materials in three tiers (Prototype /
   Professional / Industrial) from a local, editable parts database. Tier
   changes materials, accuracy and durability — never the pedagogy.
7. **Simulation** — the machine is simulated (MuJoCo) from the same
   parameters as the CAD, before anything is allowed to move in the real
   world.
8. **Verification** — a discrepancy engine compares the simulation against
   the teacher's demonstration and against the practical's outcome
   specification (readings table, derived quantities, tolerance bands),
   flags discrepancies with concrete adjustments, and loops a bounded number
   of times before teacher review.
9. **Safety gate (blocking)** — every design carries a generated,
   teacher-signed risk assessment; the app's one end export — a
   single self-contained HTML blueprint document — stays blocked until
   that signature exists.

## First demonstration

The first worked example is the **WAEC Physics simple pendulum practical**
(determination of g) — chosen because it is the lowest-hazard WAEC practical
with an exactly simulable outcome. It is **demo #1 only**: it lives entirely
in template data under `src/mimforge/templates/`, and the core schema
contains only generic entities (`Practical`, `Demonstration`, `Step`,
`MotionPrimitive`, `ObservationSpec`, `MachineDesign`, `VerificationRun`,
`SafetyCase`). See `docs/SCOPE_FREEZE.md` for the scope freeze and the
anti-pendulum checklist that enforces this separation, and the test suite,
which scans the core for demo-specific terms and fails the build if any are
found.

## The library, and any other video

The known practicals are **seven**: five bundled templates
(pendulum, Hooke's law, moments, density and upthrust, and
refraction through a glass block) plus titration and
electrolysis as project data — each with its own apparatus in
the 3D scene, demo, inspector, variations, panel, wiring and
priced BOM (density ₦259,500 / ₦424,000 / ₦772,500 and optics
₦220,100 / ₦384,600 / ₦733,100 across the three tiers, no
spool drum on either bench). Identification scores a video
against the registered templates and only *proposes* a match
at high confidence; it never applies one itself.

Any other practical video takes the **generated** path: a
practical built from the video analysis, labelled
**BUILT FROM THIS VIDEO — GENERATED PRACTICAL, TEACHER TO
CONFIRM** in every blueprint section, the panel, the task plan
and the signed package. Unseen readings are never fabricated,
verification is teacher-confirm (never PASS), and apparatus
with no price in the parts database is listed
price-to-confirm with a provisional BOM total. See
`docs/PRACTICALS_LIBRARY.md`.

## Design constraints

- **$0 services.** Every dependency is open source or genuinely free
  (see `docs/SBOM.md`). Muse Spark, when online, is reached only through
  the owner's Cloudflare Worker proxy (the API key is a Worker secret and
  never ships in the app) and is used for *advisory drafting only* — step
  text, explanations, draft code for review. The app calls it only when
  the Worker address is configured (`MIMFORGE_WORKER_URL`); unconfigured
  — the default — drafting is fully offline. Every Muse-assisted feature
  has a local offline fallback; safety limits, interlocks, signing and risk
  assessment are deterministic local code, never an LLM.
- **Firebase = Auth + Firestore metadata only** (free Spark plan). Firebase
  Storage is **not** used — it requires the paid Blaze plan. All video,
  CAD files stay local; the one artefact that leaves the machine is
  the exported blueprint document.
- **Low-spec first ("lean mode").** Target machines are Core i3/i5 Windows
  10 PCs with 4 GB RAM. The engine therefore uses small models, loads and
  unloads models sequentially, samples keyframes instead of processing
  every frame, and runs CPU-first with the GPU strictly optional. Lesson
  *playback* is lighter still: precomputed simulation replay on any school
  PC, no engine required.
- **Safety is layered and none of it is an LLM**: inherently low-energy
  bench platforms, controller-enforced speed/force caps, a physical
  E-stop and monitored stop, per-practical interlocks (heat, electricity,
  chemicals, sharps), simulation-first execution, hash-sealed project
  files, and
  a filming protocol (`docs/FILMING_PROTOCOL.md`) that records the
  teacher, not the students, with consent settled before filming
  under Nigeria Data Protection Act guidance.

## Status

**Phase 0 — foundation package (done).** Scope freeze, software bill of
materials, teacher-validation and filming protocols, the generic core
schema as typed Python data models, the first template (as data), and a
Windows toolchain setup script.

**Phase 1 — skeleton (done).** Project storage (SQLite + content-hash
manifest), Ed25519-signed `.tmachine` packages, safety kernel (speed /
force caps, monitored stop, E-stop), Firebase metadata sync behind a
feature flag (offline-first), and the PySide6 mission-control shell.

**Phase 2 — perception & structuring (done).** Video ingest (ffprobe) +
colour-prompt object tracking with coverage reporting, periodic-motion
analysis, local faster-whisper narration (with an SRT transcript-file
fallback surfaced in the Author panel; typed manual lines exist in the
engine), transcript-to-template step segmentation with an offline
drafting fallback (Muse Spark advisor optional, never required), and
the teacher authoring editor (approve / reject / edit each draft step).

**Phase 5 (QNX) — full control system (host-verified).** The
two-process QNX control system in C under `qnx/`: timing controller
+ independent safety monitor over native message passing, the
`/dev/mimforge` resource manager, SCHED_FIFO priorities, and the
220-check host suite (93 timing + 127 safety, fault injection
included). The blueprint document the app exports now carries the
full system for the designed machine — controller configuration,
independent safety-monitor configuration (speed cap and heartbeat
derived from the design's own safety parameters), the
safety-protocol definitions, and the Makefile.qnx build/run route.
The SDP cross-build + QEMU evidence step is still pending Prince's
myQNX sign-in session.

**Phase 3 — gantry CAD + BOM (done).** Parametric bench gantry via
build123d (STEP re-import verified), three-tier bill of materials
(Prototype / Professional / Industrial, NGN estimates from an
editable parts DB), and the teacher-signed risk-assessment gate that
blocks export until signed.

**Phase 4 — codegen, simulation & discrepancy (done).** Template
codegen: a step-sequenced controller that only calls the safety
kernel's primitive API, plus a generated PySide6 control panel from
the template's control list — both checked by a static AST
allow-list checker that fails seeded malicious samples (network,
direct motor command, OS command, dynamic execution). MuJoCo
simulation of the gantry + suspended load built from the same
parameters as the CAD, recovering the constant within ±3% through the
identical table → graph → slope pipeline. Discrepancy engine
(trajectory shape + outcome comparison, diagnoses from template
data) and a bounded auto-adjust loop (max 3 iterations, reports
unfixable instead of silently passing).

**Phase 6 — playback, packaging, submission (done).** Lesson
playback: engine-free `LessonPackage` (steps, readings table,
fitted graph, precomputed replay track) with a self-contained HTML
export that plays offline in any browser (no external references,
hostile-text safe) and an in-app step-by-step player wired into
the Playback panel. Packaging: PyInstaller onedir spec
(`mimforge.spec`, LGPL libraries shipped as separate files),
Windows build script + Inno Setup installer script
(`setup/build-windows.ps1`, `setup/mimforge.iss`), packaging doc
with honest verification status. Submission: Devpost draft +
checklist (`docs/SUBMISSION.md`) and the demo-video script
(`docs/DEMO_VIDEO_SCRIPT.md`). **Phase 5 (QNX) evidence stays
pending:** the SDP 8.0 install + first `qcc` cross-build + QEMU
run need Prince's one-time myQNX sign-in; the full two-process
C control system, its host build and its 220-check suite are
done and in the repo.

**Full spec audit (2026-11-26, done).** Every panel wired to its
engine and click-tested; the seven engine-only features surfaced
(Deliver section); the Design panel shows the full itemised
materials list per tier and the exported blueprint carries it; a
line-by-line audit of the whole source tree against the platform
spec, the plan and the scope freeze — safety-kernel hardening
(non-finite commands and unconfigured force now fail closed),
package/project integrity hardened (media re-hashed on open,
single-read verified load), verification shape checks run against
the recorded demonstration when one exists, and the docs (this
file, `docs/SBOM.md`, `docs/SCOPE_FREEZE.md`, `docs/PACKAGING.md`)
corrected wherever they claimed more than the code does —
including three scope-freeze amendments: trajectory retargeting
deferred post-V1, Firebase Auth not integrated, SAM 2.1 not
integrated. The audit trail is in the project's progress log.
All three amendments were then resolved the same day
(2026-11-26, on the owner's order): Firebase Auth is integrated
(email/password sign-in in the shell; live per-user sync under
`users/{uid}/sync/...`, proven by a live account round-trip in
the test suite); SAM 2.1 is integrated as the click tracker
(the teacher clicks the object; the ONNX model follows it —
weights download once, ~130 MB); and trajectory retargeting is
built (`retarget.py`): the recorded demonstration's path is
mapped onto the machine, reach-clamped with every clamp counted,
and time-warped to the safety cap with the path untouched —
Simulate replays the machine following the human, and lessons
use the retargeted track. A Muse Spark double-checker (advisory
second opinion at five build steps; the local result is always
the official one) is wired against the owner's Worker seam and
awaits his endpoint.

**Stage 2 — Muse integration (2026-12-04, done).** The app's
Muse Spark integration is built and tested: four stations
(Author video analysis, Design generation, Simulate
vary-the-conditions, Playback robot Q&A) over a
catalogue-enforced design (`muse_stations.py`, 19 modules / 5
end effectors); a mandatory 7-section specification document
gated at the export (and shipped inside the exported
blueprint document); a capability manifest
with validated, digest-bound task plans. Every Worker call
carries the signed-in user's Firebase ID token. The
dedicated `mimforge-ai` Cloudflare Worker is **deployed and
live** (health 200; Prince set its secret himself on
2026-12-05, and the stations have been exercised live).
Signed out or offline, every Muse feature honestly reports
its state and every step works fully offline; the local
result is always the official one.

**Blueprint export wave (2026-12-04, done).** The Deliver flow
now ends in exactly one export: **Export blueprint document
(HTML)** — a single self-contained HTML file in the architect's
style of the owner's TR-1 reference documents, generated from
the project's real data: an interactive 3D machine built from
the design's actual dimensions (Three.js r128 + OrbitControls
inlined verbatim; zero external references; fully offline),
the drawing sheet, control panels, wiring, materials at every
tier, build steps, the full specification, the QNX
control-system section, the capability manifest, the validated
task plans and the verification results. The sign-off gate and
the specification gate run before a byte is written. The
signed-package and production-document export buttons were
removed by the owner's decision — the blueprint is the only
end export (the engines remain as library code). An optional
final-touches step can send the document's prose to the cloud
AI service for polishing; the app shows a changes summary with
every changed figure flagged, and the teacher approves or
disapproves — nothing is applied without that approval, and
the local document is always complete without it.

**Wave 5 — density, optics and generated practicals
(2026-12-08).** Density and optics joined the bundled library
(static-fit verification, clamp / two-prong gripper, no spool),
and the any-video generated path above was integrated through
blueprint, dossier, delivery package, specification, manifest
and task plans, with the proof generator extended to nine
blueprints (seven known + generated density and optics with
the library templates withheld). The scope-freeze amendment
for this wave is recorded in `docs/SCOPE_FREEZE.md` with
Prince's confirmation still pending. QNX is unchanged:
host-verified, on-target pending.

**Every video gets an answer (2026-12-12, done).** A
correction loop checks the app's draft against the video
evidence before building — corrections must cite evidence
the app can re-check, and unsupported ones are dropped and
named. Every from-video path returns a structured answer: a
blueprint when a task is discernible, otherwise a specific
cannot-identify statement naming what is missing — never a
bare error. What the evidence cannot identify may be
proposed as a fit; a fit enters the design only with the
teacher's approval first, is labelled "FITTED — TEACHER
APPROVED" everywhere it appears, and is never presented as
recovered; every generated blueprint lists what was
recovered, what was fitted with approval, and what could
not be identified. Final live verification: 12/12 videos
answered, 0 fails, 0 bare errors, and a blind random-20
check the same evening answered 20/20 (19 blueprints + 1
cannot-identify; mean build time 124.6 s); full suite
1,615 passed, 0 failed; Worker suite 99/99; QNX host
suite 220/220. The
`mimforge-ai` Worker build carrying the correction loop and
fit proposals is deployed and live.

**Self-rating verify loop (2026-12-12, done).** Before a
from-video blueprint renders, a rating station scores the
draft 0–10 on a fixed rubric (step fidelity, cause-effect
coverage, readings, apparatus, hazards, design fit,
completeness) under deterministic evidence ceilings; below
6.5/10 the weakest dimensions are corrected and re-rated
(up to three rounds, best draft kept), and a draft that
never reaches the threshold still renders with its honest
final rating and gaps recorded. Transcript-stated causes
and effects now merge as recovered evidence, spoken
readings (e.g. "two pounds" of wax) are recovered with
source spans, designs are task-shaped (bench gantry,
mobile base, overhead frame, floor station, projectile
enclosure) with capability manifests and plainly stated
physical limitations plus fitted alternatives, and the
pipeline shows staged progress ("Mimforge is creating
robotics", "Mimforge is analyzing prices of materials",
"Mimforge is checking the blueprint (round N of 3)", …).
Live proof on six random-20 videos: ratings 4.6–5.57/10,
all rendered below threshold with named gaps, 0 fails.

Next: Phase 5 unblocks on Prince's sign-in (SDP install → `qcc`
compile → QEMU run → timing log), then a fresh Windows
installer build of the final code, the installer test +
demo-video recording on his laptop, then submission
(Prince registers from 10 Dec; internal submit-by 14 Dec).
The test suite is the acceptance gate for every phase: `pytest`.

## Build / run

```bash
# Develop / run from source (Python 3.11+; FFmpeg on PATH)
python -m venv .venv
.venv/Scripts/activate        # Windows;  source .venv/bin/activate on POSIX
pip install -e .
python -m mimforge            # launches the app
python -m pytest              # the full acceptance suite
```

```powershell
# Windows installer: full test gate -> PyInstaller -> Inno Setup
./setup/build-windows.ps1
# The same build runs in GitHub Actions (.github/workflows/build-windows.yml)
# and publishes the installer as the `mimforge-windows-installer` artifact.
# Windows toolchain notes: setup/windows-toolchain.ps1
# (UNTESTED on Windows — see the script header).
```

## QNX target

Mimforge Studio designs the machine; QNX runs it. The machine's
control system is portable C under `qnx/`, in three layers:

- **Timing controller** — a generic cycle-counting/timing kernel
  (watchdogs, plausibility window, latching monitored stop).
- **Two-process safety architecture** — the controller process
  runs the machine; a separate, independent safety-monitor
  process holds the 250 mm/s speed cap (the design's own safety
  limit) and the stop authority. They talk over native QNX
  message passing (requests `MsgSend`/`MsgReceive`/`MsgReply`,
  heartbeats as pulses): `MOTION_START` before motion, heartbeat
  pulses during it, `MOTION_END` after it. The monitor validates
  every motion command, supervises the heartbeat (deadline 3x the
  declared interval), and latches a stop on its own. Scheduling
  is SCHED_FIFO: monitor 60, heartbeat thread 51, control thread
  50, simulated-gate thread 45, resource-manager thread 40.
- **Resource manager** — the controller registers
  `/dev/mimforge` and serves `devctl()` commands (set target,
  read state, trigger stop).

Host build and tests run anywhere (`make -C qnx`): **220 checks,
0 failures** (93 timing + 127 safety), including fault injection
between two real host processes — a controller killed mid-motion
latches `CONTROLLER_LOST`, an out-of-envelope command latches
`ENVELOPE`, a heartbeat stall latches `HEARTBEAT_LOST`. That is
host verification of the logic and the protocol. `Makefile.qnx`
documents the SDP 8.0 cross-build route (QNX 8.0, x86_64 QEMU
target, `qcc`). The cross-build and the QEMU run are the one step
still outstanding — pending the free QNX SDP 8.0 install in a
signed-in myQNX session (see `qnx/README.md`). The desktop app is
the design studio and operator console for this QNX system; the
machines themselves are specified to run their control on QNX,
with the Linux/Python controller as the non-QNX fallback the
licence note in `qnx/README.md` describes.

## Competitive specification — QNX Global Hackathon 2026

Drawn only from the project's competitive-landscape research
(2026-11-28). Honest hedges kept: **2,824 was the registrant
count verified live on Devpost on 28 Nov 2026 — registrants, not
submissions; the 2026 project gallery was unpublished**, so no
submission count exists. Every Mimforge claim below is true of
the shipped code, with host verification labelled as such.

| | Mimforge | wamr-qnx | QNX SensorHub | relmw-qnx | rtcollector-qnx | Sentinel for QNX |
|---|---|---|---|---|---|---|
| Shape | Design studio (Windows app) that generates a full QNX control system for a teaching machine | WebAssembly Micro Runtime ported to QNX 8.0, with a QNX-native binding library for Wasm modules | QNX-native virtual-sensor resource manager | 1 kHz zero-allocation safety shield for robot manipulation | C11 telemetry collector running on QNX (Basekick Labs, a company/team) | Python host tool auditing QNX image buildfiles/startup scripts, with auto-fix |
| Category | Robotics & Medical | Open-Source Ports / low-level grade depth | Low-level Software | Robotics & Medical | Developer Tooling | Host tool |
| QNX-native mechanisms | Two processes over native message passing (MsgSend/MsgReceive/MsgReply, heartbeat pulses); `/dev/mimforge` resource manager with devctl; SCHED_FIFO 60/51/50/45/40 — **host-verified; QNX transport/resmgr code written, not compiled** | `name_attach`, `MsgReceive`/`MsgReply`, `name_open`/`MsgSend`, pulse timers, `CLOCK_MONOTONIC`, `SCHED_FIFO` exposed to Wasm modules | `resmgr_attach`, `dispatch_create`, `iofunc_*`; `/dev/sensor0`/`/dev/sensor1`; devctl configuration; threshold pulses; POSIX timer; bootable IFS via `mkifs` | `MsgReceivePulse` loop; `/dev/relmw` resource manager; HAM self-healing of a crashed driver; `secpol` policy; `slog2` | Kernel trace via `libtracelog`/`libtraceparser` for per-thread scheduling latency; `/dev/rtcollector` resource manager | Its QNX proof is `qcc` cross-compiling a real QNX binary |
| On-target evidence (as published by each project) | **None yet — pending the SDP session.** Host: 220 checks, 0 failures, incl. two-process fault injection | QNX 8.0 x86_64 image via `mkqnximage` booted in QEMU; upstream unit tests 133/137 passing on target; ~1 ms task jitter (~26 µs median at priority 50 vs ~999 µs at priority 10) | Verified booting under QEMU aarch64 on 16 Nov 2026 (sensors simulated) | Its own "Engineering Honesty Notice" states much verification is host simulation against QNX API stubs, with live QEMU execution script-automated rather than shown as completed hardware timing | Runs on Raspberry Pi 4 and QEMU | QEMU boot described as a separate manual validation step, not part of the demo script |
| Safety story | Independent safety-monitor process holds the cap + stop authority; three latched fault scenarios host-verified (CONTROLLER_LOST / ENVELOPE / HEARTBEAT_LOST) | not published | not published | Safety shield is the product; HAM restarts a crashed driver | not published | Audits for production-unsafe settings |

Mimforge's gap is stated in its own row: the deep QNX
architecture is built and host-verified, and the on-target QEMU
evidence is the pending step — the same step Sentinel's page
concedes is separate, and that relmw-qnx's honesty notice flags
in its own verification.

## Licence

Apache-2.0 — see `LICENSE`. Dependency licences are inventoried in
`docs/SBOM.md` (note the LGPL conditions for PySide6/FFmpeg and the
per-voice licence caveat for Piper TTS).
