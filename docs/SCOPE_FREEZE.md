# Scope Freeze — Phase 0 (Hackathon Build)

**Status: FROZEN for the QNX Global Hackathon build.** Changes to this
scope require an explicit owner decision recorded in this file. The freeze
implements Phase 0, step 0.1 of the project plan: freeze the demonstration
slice + the generic architecture.

## What the hackathon build INCLUDES

- **One worked demonstration**: the WAEC Physics simple pendulum practical
  (determination of g), end to end — ingest → extraction → structuring →
  machine design → code/panel generation → tiered BOM → MuJoCo simulation →
  discrepancy verification — present **only as template data** (see the
  anti-pendulum checklist below).
- **The generic engine**: the core schema (`Practical`, `Demonstration`,
  `Step`, `MotionPrimitive`, `ObservationSpec`, `MachineDesign`,
  `VerificationRun`, `SafetyCase`) and a pipeline designed for *any*
  practical, with the pendulum as its first instance.
- **One platform**: the parameterised bench gantry (the pendulum machine is
  a configuration of it, not a bespoke design).
- **Demonstration ↔ simulation comparison**: the recorded demonstration
  track is compared against the simulated machine track by the
  discrepancy engine. **Deterministic trajectory retargeting is IN
  V1** (amended back 2026-11-26, on the owner's order, reversing
  the same-day audit deferral): `retarget.py` maps the recorded
  path into the gantry's coordinate frame (vertical-anchored
  similarity transform), clamps and counts points outside the
  reach envelope (refusing in plain words when more than a
  quarter of the path is out of reach), and time-warps the
  trajectory to the safety kernel's speed cap with the path
  untouched -- the result records "path exact; timing adjusted"
  versus "path and timing exact" honestly. Simulate shows the
  machine following the human's path with the fidelity report;
  lessons built from a project with a demonstration replay the
  retargeted trajectory. (Primitive sequencing of the trajectory
  into controller commands remains post-V1.)
- **Template-based codegen** over the safety-kernel primitive API, plus a
  generated control panel. Muse Spark (via the owner's Cloudflare Worker)
  may *draft* text/code for review; offline fallbacks exist for every
  Muse-assisted feature. The same Worker seam carries the **Muse
  double-checker** (added 2026-11-26): an advisory second opinion at
  five build steps (draft, verification, code, lesson, risk) that can
  agree or flag concerns for the teacher -- never change, block, or
  override the local result, and never touch the safety kernel. The
  `mimforge-ai` Worker endpoint is deployed and live (secret set by
  the owner 2026-12-05); signed out or offline, checks report their
  state honestly and every step proceeds locally.
- **Safety kernel**: controller-enforced speed/force caps, monitored stop,
  generated risk assessment with a blocking teacher sign-off gate,
  Ed25519-signed `.tmachine` packages with hash verification.
- **Firestore metadata sync** (free Spark plan), behind a
  feature flag, with a hard offline gate: every core workflow must work
  with the network off and Firebase disabled. **Firebase Auth IS
  integrated** (amended 2026-11-26, resolving the earlier
  not-integrated amendment): an email/password sign-in surface in
  the shell (stdlib Identity Toolkit REST), and sync reads/writes
  the signed-in user's own subtree `users/{uid}/sync/...` under
  per-user Firestore rules. Signed out, sync reports NOT SIGNED IN
  in plain words and every other workflow is unaffected.
- **QNX target**: the timing-critical controller loop exists as C in
  this package (`qnx/`, host build + test suite green); the SDP 8.0
  cross-build and QEMU run are the pending step (they need the
  owner's signed-in myQNX session). The Windows app as host tool.
  Category: **Robotics & Medical**.
- **Lean mode from day one** (target hardware: Core i3/i5, 4 GB RAM,
  Windows 10): small models only (Whisper *base*, downloaded on first
  use; SAM 2.1 **is integrated** as the click tracker (amended
  2026-11-26, resolving the earlier not-integrated amendment):
  the teacher clicks the object on the first frame and the
  segmentation model follows it, alongside the colour-prompt
  track; its weights download once on first use),
  sequential model load/unload, keyframe sampling, CPU-first inference,
  precomputed simulation replay for lesson playback on school PCs.
- **Lesson playback** on low-end school PCs (no engine, no models, no
  network).

## What the hackathon build EXCLUDES

- **Learned robot policies** (LeRobot / SmolVLA or any VLA model) — they
  require robot episode datasets and GPU training; named post-V1 research
  track only.
- **Every other practical** beyond the pendulum demo (Hooke's law is the
  first post-hackathon addition; Chemistry titration is a stretch goal
  beyond school-ready V1, never a V1 promise).
- **Any physical machine build** — the hackathon entry is software +
  simulation + the QNX/QEMU target. Physical tiers are Phase 7.
- **Firebase Storage** — requires the paid Blaze plan. All files are
  local; sharing is by signed package files.
- **Llama Guard** — not bundled. It is a content classifier for AI text,
  not machine safety; V1 uses deterministic lists + a teacher moderation
  queue for shared text. (Optional, post-V1, for screening shared skill
  descriptions only.)
- **A whole-app QNX port** — only the controller timing loop is ported.
- **Student accounts** — teachers hold accounts; learners use playback
  without sign-in. No student video by design.
- **Free-form machine invention** — designs come from the parameterised
  platform library, not arbitrary generated morphology.
- **NECO marketing claims** — NECO template references are added only
  after validation against the NECO syllabus.
- **ISO certification/compliance claims** — the safety design *aligns to*
  ISO 10218 / ISO/TS 15066 principles from public summaries; the standards
  are paid texts and were not read. Nothing may claim certification.
- **Paid anything** — no paid API, subscription, cloud tier, licence or
  certificate is used anywhere in the build (see `docs/SBOM.md`).

## ANTI-PENDULUM CHECKLIST (acceptance rule)

The pendulum is **one instance of a generic `PracticalTemplate`** — exactly
as a titration or a food test will be later. Pendulum specifics live
**only** in template data under `src/mimforge/templates/`.

A design review — and the automated test suite — **FAILS** if any of the
following appear in core (non-template) code, schema, or UI strings:

- [ ] The words `pendulum` or `bob` (in any casing, including inside
      longer identifiers or comments).
- [ ] The symbols `T²` / `T^2` used as a core field, variable or label.
- [ ] The constant of the demo: `9.81`, `9.8` as an expected value, the
      word `gravity`, or the slope formula `4π²/s` in core logic.
- [ ] Demo apparatus names (`retort`, `fiducial`) in core code or schema.
- [ ] Any core field, enum value, or function whose meaning only makes
      sense for the demo practical.
- [ ] Graph-form assumptions (a specific plotted relationship) anywhere
      outside a template's `ObservationSpec` / `graph_spec` data.

Enforcement: `tests/test_anti_pendulum.py` scans every core module under
`src/mimforge/` (excluding `src/mimforge/templates/`) for the forbidden
terms and fails the suite if any are found. The pendulum template itself
is loaded by the tests as **data** and checked against the worked example
— proving the separation rather than asserting it.

## AMENDMENT — FIVE PRACTICALS (2026-12-07, Stage B2b)

The single-demonstration scope above is superseded by the owner's
later orders: the app now ships five practicals — pendulum, Hooke's
law, moments, titration and electrolysis — as template data (the two
chemistry practicals as project data in the proof generator), with
template-driven core features the owner ordered in Stages B1/B2a/B2b
(per-practical demo animations and inspector, variations with computed
expected results, apparatus pricing and drawing, the stability
budget). The freeze's mechanism is followed here: this change is
recorded in this file, made under the coordinator's Stage B2b brief,
and stands for the owner's confirmation at review.

What REMAINS frozen — the invariant the test still enforces:

- No practical's worked values (readings, results, apparatus lists)
  are hardcoded in core: they live only in template data under
  `src/mimforge/templates/` (or the proof generator's project data).
  Core routes by practical key and computes from template data using
  universal physics.
- The terms that stay forbidden in core are the ones still specific
  to the pendulum demo: the timing mark `fiducial`, and the
  pendulum's graph symbols `T²` / `T^2` / `4π²` as a core field,
  variable or label.

What is NO LONGER forbidden, and why:

- `pendulum` and `bob`: routing keys and parts-database apparatus
  names for the five practicals (the demo, inspector, variations
  and apparatus pricing route on them). The pendulum's worked
  values are still data-only; only the key is code.
- `retort`: a generic laboratory apparatus, priced in the parts
  database as a part like any other ("retort stand with clamp").
- `gravity` and `9.81`: universal physics, not demo-specific —
  shared by Hooke's law, the pendulum and the robot stability
  budget alike. The constant is used identically by the inspector
  (Python and JavaScript), the variations and the stability budget,
  and the tests check they agree.

The same reasoning retired the library test's word-leak scan for
`hooke` / `spring` on the same day (Stage B2b): the owner-ordered
per-practical features route on practical keys by design, so the
scan that forbade the keys themselves could not stand. It was
replaced by a test pinning the rule that survives -- core routes
on exactly the five known practicals, no sixth practical's
specifics hardcoded -- and the picker-neutrality test remains
the guard that no practical is pre-selected.

## AMENDMENT NOTE — SEVEN KNOWN PRACTICALS + GENERATED (2026-12-08, Wave 5)

**Status: built under the coordinator's Wave 5 brief; Prince's
confirmation is still pending.** This note records the change
honestly -- it is NOT presented as settled or owner-confirmed
until Prince confirms it at review, and the reviewer sign-off
below remains unsigned.

What changed since the five-practicals amendment above:

- Density and optics joined the bundled library as template
  data (`density.json`, `optics.json`, static-fit like Hooke
  and moments), so the known practicals the core routes on are
  seven: pendulum, Hooke, moments, titration, electrolysis,
  density, optics. Density fits a clamp, optics a two-prong
  gripper; neither carries a spool drum or release gate.
- Any other practical video takes the generated path: a
  practical built from the video analysis, labelled
  "BUILT FROM THIS VIDEO — GENERATED PRACTICAL, TEACHER TO
  CONFIRM" in every section, verification teacher-confirm
  (never PASS), unseen values never fabricated, unpriced
  apparatus price-to-confirm with a provisional BOM total.
  This widens the freeze's "free-form machine invention"
  exclusion only as far as the parameterised bench-gantry
  platform and its catalogue end effectors: no arbitrary
  morphology is generated, and a teacher confirms before use.

What remains frozen is unchanged: worked values live only in
template/project data, the sign-off and specification gates
are untouched, and QNX remains central and honestly labelled
host-verified, on-target pending -- no QNX code changed for
this amendment.

Reviewer sign-off for this freeze: ____________________  Date: __________
