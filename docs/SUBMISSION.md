# QNX Global Hackathon — submission package (draft, Phase 6.3)

**Mimforge Studio designs the machine; QNX runs it.**

**Status: DRAFT — do not submit yet.** The app build and the full
QNX control system are complete and host-verified (220 host
checks, 0 failures; full app suite 1,615 passed, 0 failed,
2026-12-12, re-gated from a clean state). The `mimforge-ai`
Worker is deployed and live (health check 200; secret set by
Prince himself, 2026-12-05; correction-loop,
permission-fitted-items and self-rating builds deployed
2026-12-12), and the
Muse stations have been exercised live against it: the final
live verification answered 12/12 videos with 0 fails and 0
bare errors, a blind random-20 check the same evening
answered 20/20 (19 blueprints + 1 cannot-identify statement,
0 fails; mean build time 124.6 s per video), and the
self-rating loop's live proof on six of those videos rated
every draft honestly below the 6.5 render threshold
(4.6–5.57/10), rendering each with its gaps named rather
than inflating a score — 0 fails. The on-target QNX evidence step is complete: on 13 December
2026, CI run 7 installed QNX SDP 8.0 on the runner (licence
activated, 6m06s), cross-built all three binaries with `qcc`
(QNX ELF, interpreter `/usr/lib/ldqnx-64.so.2`), built the
QNX 8.0 QEMU image, booted QNX 8.0.0 x86_64, and ran the
two-process session on target (CI run 8 completed the full workflow green end-to-end on 13 Dec 2026 and its evidence was verified the same way): the safety monitor registered
the controller (100 ms heartbeat, 300 ms deadline), the
machine controller completed 20 timing cycles
(`state=COMPLETE cycles=20 edges=41 rejected=0`), the
`/dev/mimforge` resource manager served while the controller
ran, and killing the controller mid-motion latched the stop
(`STOP LATCHED (HEARTBEAT_LOST)`). Timing honesty: under QEMU
software emulation the guest clock ran ~2x slow (measured mean
period 4.004 s vs the 2.0 s target, jitter 0.001001 s; control
loop 19,928 deadline misses of 40,541 iterations, worst
lateness 1.072 ms) — emulation artefacts, stated plainly; the
safety behaviour held exactly as designed. Evidence: run 7's
`qnx-evidence` artifact. Two items remain before submission:
(1) Prince's laptop install test of the audited run-19
installer (786,546,771 bytes, SHA-256 verified), and (2) the
demo video recording (on Prince's Windows laptop, script in
`docs/DEMO_VIDEO_SCRIPT.md`).
Prince registers and submits himself from 10 December 2026 (age
rule: 18+ at entry). Internal submit-by date: **14 December 2026**
(deadline 15 Dec 2026, 2:00 pm ET = 20:00 WAT).

## Devpost draft

**Project name:** Mimforge

**Tagline:** Teachers demonstrate once. Mimforge turns the
demonstration into a teaching machine that can teach it again,
safely.

**Category:** Robotics & Medical

**Category fit:** Robotics & Medical because the machine is a
robot operating in a room full of learners, where timing, safety
and reliability are critical — the independent safety monitor is
the same architecture that guards infusion pumps and surgical
robots. (No medical certification or clinical use is claimed;
the machine is a teaching machine for school practicals.)

**Description (draft):**

> A teacher demonstrates a practical once — on an ordinary laptop,
> offline — and Mimforge turns that single demonstration into a
> teaching machine that can perform it again for every class, with
> the safety a room full of learners demands.
>
> The pipeline is practical-agnostic: ingest a demonstration
> video, extract the motion and transcribe the narration locally,
> structure it into teacher-approved steps, design the machine
> from a parameterised platform library (bench gantry first),
> generate its control code and control panel, price the build in
> three tiers, simulate the machine before anything moves, compare
> the simulation against the teacher's demonstration, and block
> export until a teacher signs the risk assessment. Lesson
> packages are signed, hash-verified, and play back on any
> low-spec school PC with no engine and no network.
>
> The first worked example is the WAEC Physics simple pendulum
> practical (determination of g). From the teacher's video the
> app recovers the readings table, draws the graph, and recovers
> g = 9.796 m/s² against the true 9.81 (−0.14%) through the
> identical table → graph → slope pipeline a candidate follows.
> A conical swing is flagged with the examiner's own diagnosis;
> a seeded length error is caught and auto-corrected.
>
> **QNX evidence:** the machine's control system is a full QNX
> control system in C in `qnx/`, in three layers: a generic
> timing controller; a **two-process safety architecture** — a
> machine-controller process and an **independent
> safety-monitor process** over **native QNX message passing**
> (MsgSend / MsgReceive / MsgReply, heartbeats as pulses), the
> monitor holding the design's own speed cap (250 mm/s by
> default) and the stop authority,
> validating every motion command and supervising the heartbeat
> (deadline 3x the declared 100 ms interval); and a **resource
> manager, `/dev/mimforge`**, serving devctl commands (set
> target, read state, trigger stop). Scheduling is SCHED_FIFO:
> monitor 60, heartbeat thread 51, control thread 50,
> simulated-gate thread 45, resource-manager thread 40. Host
> verification: **220 checks, 0 failures** (93 timing + 127
> safety), including fault injection between two real host
> processes — a controller killed mid-motion latches
> `CONTROLLER_LOST`, an out-of-envelope command latches
> `ENVELOPE`, a heartbeat stall latches `HEARTBEAT_LOST`. The
> blueprint document the app exports — one self-contained
> HTML file — carries the QNX control-system *section* for the
> designed machine (architecture, priorities, fault-injection
> results, status, and the per-practical timing: only the
> pendulum counts cycles). The full configurations live in the
> signed package under `qnx/` (controller + monitor
> configurations derived from the design's own safety
> parameters, the safety-protocol definitions, the Makefile.qnx
> build/run route), which also bundles the `qnx/` reference
> sources verbatim. **On-target evidence (13 Dec 2026, CI
> run 7): cross-built with SDP 8.0 `qcc`, booted on QNX 8.0.0
> under QEMU, 20 cycles completed, `/dev/mimforge` served,
> fault-injection stop latched — see the status note above and
> `qnx/README.md`.**
>
> **Muse integration (Stage 2, built, tested and live):** Muse Spark is integrated as four stations
> inside the app — Author video analysis (the demonstration
> video is read and its motion and narration analysed),
> Design generation, Simulate vary-the-conditions (the
> teacher changes a condition and the machine is
> re-simulated), and Playback robot Q&A — over a
> catalogue-enforced design (19 modules / 5 end effectors).
> Every machine design carries a mandatory 7-section
> specification document, gated at the blueprint export and
> shipped inside the exported blueprint document, and
> a capability manifest with validated, digest-bound task
> plans. Every Worker call carries the signed-in user's
> Firebase ID token. The integration is advisory-only: the
> local result is always the official one, and every step
> works fully offline. The dedicated `mimforge-ai` Cloudflare
> Worker is deployed and live; the app still runs fully on
> its local engine alone when offline or signed out.
>
> **Honest identification, and any video practical:** given a
> real classroom demonstration the app identifies the practical
> from the apparatus, motion and narration — and refuses
> honestly when it cannot. In a pre-registered two-video test
> (first two alphabetically from a recorded pool of 15 public
> WAEC practical videos then outside its library — density and
> optics), it first returned "cannot tell" for both rather than
> forcing a template. The library has since grown to seven
> practicals: on the same recorded evidence density now
> identifies at high confidence (0.730) and optics at 0.840,
> with the identification bars unchanged, and its Hooke's-law
> classroom clip at 0.860. For a practical outside the library,
> when the Muse analyse-video station is available the app
> builds a project-specific practical definition from the video
> itself — apparatus, procedure, quantities — labelled as built
> from that video, with unseen readings marked teacher-confirm
> and never fabricated; offline or unreadable, it still says
> "cannot tell" plainly. No measurement is stored from a track
> that fails identity checks; a track that wanders off the
> apparatus yields no period. Nothing is presented as a
> measurement that was not measured.
>
> **Every video gets an answer:** a correction loop checks
> the app's draft against the video evidence before building —
> every correction must cite evidence the app can re-check, and
> anything unsupported is dropped and named, never silently
> applied. No demonstration video is met with an error: every
> from-video path returns a structured answer — a blueprint
> when a task is discernible from recovered evidence,
> otherwise a specific cannot-identify statement naming what
> is missing. What the evidence cannot identify, the app may
> propose as a fit; a fit enters the design only with the
> teacher's approval first, is labelled "FITTED — TEACHER
> APPROVED" everywhere it appears, and is never presented as
> recovered. Every generated blueprint carries a section
> listing what was recovered, what was fitted with approval,
> and what could not be identified. Final live verification
> (2026-12-12): 12/12 videos answered, 0 fails, 0 bare
> errors; fits were offered and approved-labelled on four of
> them, and a presentation-only video correctly answered
> cannot-identify with no fits invented. A blind random-20
> check later that day (20 fresh task videos, selection
> recorded before running) answered 20/20 — 19 blueprints
> and one cannot-identify statement — with a mean build
> time of about two minutes per video.
>
> **The blueprint checks itself before it renders:** after
> correction, a rating station scores the draft 0–10 on a
> fixed rubric (step fidelity, cause-effect coverage,
> readings, apparatus, hazards, design fit, completeness),
> with deterministic evidence ceilings the score can never
> exceed — a draft cannot rate above what its recovered
> evidence supports, and teacher-approved fitted items earn
> partial credit only. Below 6.5/10 the loop corrects the
> weakest dimensions and re-rates, up to three rounds; the
> best-scoring draft is kept, and if the threshold is never
> reached the best draft still renders with its final
> rating and gaps recorded honestly. The rating was
> calibrated against the random-20 evidence (strong videos
> score high, weak ones low), and its live proof on six
> videos rated 4.6–5.57/10 — every one rendered below
> threshold with named gaps, none inflated, 0 fails. The
> from-video pipeline shows staged progress throughout
> ("Mimforge is analyzing your video", "Mimforge is
> creating robotics", "Mimforge is analyzing prices of
> materials", "Mimforge is checking the blueprint",
> "Mimforge is rendering your blueprint").
>
> **What QNX is for, honestly:** Mimforge Studio designs the
> machine; QNX runs it. The desktop app is the design studio
> and operator console; the deterministic, safety-critical
> control — the part that must not be late and must stop when
> anything misbehaves — is the QNX system above. Shipped
> machines can fall back to the Linux/Python controller (the
> QNX SDP free licence is non-commercial; that decision is the
> owner's, per `qnx/README.md`).
>
> Built for Nigerian schools first: offline-first, lean mode for
> Core i3 / 4 GB machines, $0 services throughout, Apache-2.0.

**Repo:** https://github.com/princeemma687-blip/mimforge (public,
Apache-2.0 — licence file visible at repo root)

**Demo video:** under 3 minutes, public YouTube (link added after
recording — script in `docs/DEMO_VIDEO_SCRIPT.md`).

**Build / run instructions (for the judges):**

```powershell
# Windows (the supported host)
.\setup\windows-toolchain.ps1   # Python 3.11+, LGPL FFmpeg build
.\setup\build-windows.ps1       # full test suite gate, then
                                # PyInstaller app + Inno Setup installer
# or run from source:
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -e .; pytest; python -m mimforge
```

```bash
# QNX target (needs QNX SDP 8.0, free non-commercial licence)
# See qnx/README.md for the exact install + cross-build commands
# and the QEMU run. Host build + tests (no SDP needed):
cd qnx && make test
```

## For judges — where to see the QNX connection

The QNX system is not a paragraph in the description; it is a
control system in C in `qnx/`, generated per designed machine
into the signed package, and summarised per practical in the
blueprint document. File → function:

| What the judge wants to see | Where it lives |
|---|---|
| Native message passing (MsgSend / MsgReceive / MsgReply, heartbeat pulses) | `qnx/src/transport_qnx.c`, `qnx/include/transport.h` (host mirror: `qnx/src/transport_host.c`) |
| Resource manager `/dev/mimforge` + devctl (SET_TARGET, GET_STATE, TRIGGER_STOP) | `qnx/src/resmgr_qnx.c`, `qnx/include/resmgr.h`, `qnx/src/devctl_server.c`, `qnx/include/mimforge_devctl.h` |
| Independent safety-monitor process (SCHED_FIFO 60, holds the cap and the stop authority, latches) | `qnx/src/monitor_process.c`, `qnx/src/safety_monitor.c`, `qnx/src/main_monitor_qnx.c`, `qnx/src/main_safety_monitor.c` |
| Machine-controller process (control thread 50, heartbeat thread 51, simulated-gate thread 45) | `qnx/src/main_controller_qnx.c` |
| Timing controller (pendulum only: 20 cycles, 2 optical-gate edges per cycle) | `qnx/src/timing_controller.c`, `qnx/include/timing_controller.h` |
| Safety-protocol definitions (messages, replies, stop reasons) | `qnx/include/safety_protocol.h`, `qnx/src/safety_protocol.c` |
| Priorities (SCHED_FIFO 60 / 51 / 50 / 45 / 40) | `qnx/src/main_monitor_qnx.c`, `qnx/src/main_controller_qnx.c` |
| Host verification: 220 checks, 0 failures, fault injection between two real processes | `qnx/tests/test_timing_controller.c`, `qnx/tests/test_safety.c`, `qnx/Makefile` (`make test`) |
| Per-machine package: controller + monitor configs, protocol, build/run route | Signed package, `qnx/controller_config.json`, `qnx/safety_monitor_config.json`, `qnx/safety_protocol.json`, `qnx/BUILD_RUN_QNX.md` — generated by `src/mimforge/codegen.py:generate_qnx_control_package` from the design's own safety parameters |
| Blueprint QNX section (per practical: only the pendulum counts cycles) | `src/mimforge/dossier.py:qnx_section_html`, cap from the same `SafetyLimits` the specification's LIMITS table prints |
| Manifest reference (priorities, 3x deadline rule, latch semantics) | `src/mimforge/manifest.py:QNX_REF` |

**Best-Use-of-QNX bonus mapping** — the mechanisms the bonus
rewards, and the file that implements each: native message
passing → `transport_qnx.c`; resource manager →
`resmgr_qnx.c`; SCHED_FIFO scheduling → `main_monitor_qnx.c`
/ `main_controller_qnx.c`; heartbeat pulses →
`transport_qnx.c` / `safety_monitor.c`; devctl →
`devctl_server.c`; fault-injection latching →
`safety_monitor.c` / `tests/test_safety.c`; timing control →
`timing_controller.c`. What is NOT claimed: HAM, secpol, slog2
— none of those are used, and none are named as if they were.

**Honesty label:** the "host-verified, on-target pending"
status sits in the same prominent position on every surface
that describes the QNX system — the top of the blueprint's
QNX section, the top of this submission, and the package
readme — so a judge never has to hunt for what is and is not
yet proven on target.

## Submission checklist (walked against the official rules page)

- [x] Public repo, OSI licence visible (Apache-2.0, `LICENSE`)
- [x] Build/run instructions state QNX version (8.0), QEMU target,
      toolchain (`qcc` via SDP 8.0) — in `qnx/README.md`
- [x] QNX evidence in repo: `qnx/` full C control system
      (two processes, native message passing, `/dev/mimforge`
      resource manager) + host build + 220-check test suite
      (all passing, `make test`) — host-verified, labelled as such
- [ ] QNX cross-build + QEMU run with measured timing log
      (Phase 5 — needs Prince's myQNX sign-in; then `qnx/` log
      file is linked here)
- [ ] Fresh Windows installer of the final code (latest CI
      artifact is 2026-12-08, before the Dec 11–12 waves;
      Actions → "Build Windows installer" → "Run workflow",
      then the clean-profile install test on Prince's laptop)
- [ ] Demo video < 3 min, public YouTube (script ready; record
      on Prince's laptop after the Windows installer test)
- [x] `mimforge-ai` Worker deployed and live (health 200;
      secret set by Prince himself 2026-12-05; Muse stations
      exercised live; the app runs fully offline without it)
- [ ] Devpost text above pasted + category Robotics & Medical
- [ ] Submitted by 14 Dec 2026 (Prince registers from 10 Dec)

## Measured numbers quoted in the submission (all verified in-repo)

| Claim | Number | Source |
|---|---|---|
| Recovered constant, video extraction | 9.796 (−0.14% vs 9.81) | `experiments/pendulum_proof/` |
| Recovered constant, MuJoCo gantry sim | 9.796 (−0.14%), slope 4.030 | Phase 4, test T4.2 |
| Real-footage tracker coverage | 100% (600/600 frames, 0 gaps) | `experiments/real_footage_track.py` |
| Test suite | 1,615 passed, 0 failed (full suite, chunked, clean state, 2026-12-12); Worker suite 99/99; frozen self-test + anti-pendulum scan green | `pytest` |
| Self-rating loop, live | 6 random-20 videos re-run live: ratings 4.6–5.57/10 after up to 3 rounds, all rendered below the 6.5 threshold with gaps named, 0 fails; calibration on saved random-20 records tracks human grading (strong 7.6–7.8, weak 4.1–4.4) | self-rating loop report, 2026-12-12 |
| Every-video answer, live | 12/12 videos answered, 0 fails, 0 bare errors (final live verification, 2026-12-12); 4 videos still exhaust the review budget on transport drops and return blueprints from recovered evidence with the exhausted station named | live run report, 2026-12-12 |
| Random-20 blind check, live | 20/20 answered (19 blueprints + 1 cannot-identify), 0 fails; build times mean 124.6 s, median 123.9 s, range 47.8–207.1 s; review station exhausted on transport drops for 12/20 (blueprints returned unreviewed, station named) | random-20 report, 2026-12-12 |
| Permission-fitted items, live | fits offered on 4 videos (s03, s32, s61, s75), approved-labelled "FITTED — TEACHER APPROVED"; a presentation-only video (s06) answered cannot-identify with no fits invented | live run report, 2026-12-12 |
| Any-video live re-run (44 videos) | 0 perfect / 39 works-with-gaps / 5 fails before the final wave; zero nonsense blueprints; all 37 blueprints then regenerated with validated catalogue designs (37/37 design ok) | live re-run report, 2026-12-12 |
| Muse-integration stations | 4 (Author video analysis, Design generation, Simulate vary-the-conditions, Playback robot Q&A) | `src/mimforge/muse_stations.py`, Stage 2 |
| Specification document | mandatory 7-section document, gated at the blueprint export, shipped inside the blueprint document | `src/mimforge/` spec-document tests, Stage 2 |
| Blueprint document | the app's only end export: one self-contained HTML file — interactive 3D from the design's real dimensions, drawing sheet, panels, wiring, BOM tiers, build steps, specification, QNX system, manifest + task plans, verification results; optional cloud final touches with a figure-flagging changes summary and teacher approve/disapprove | `src/mimforge/blueprint.py`, `blueprint3d.py`, blueprint wave |
| QNX C control-system checks (host) | 220 checks passing, 0 failures (93 timing + 127 safety) | `qnx/tests/`, `make test` |
| QNX fault injection (host, two real processes) | 3 latched scenarios: CONTROLLER_LOST / ENVELOPE / HEARTBEAT_LOST | `qnx/tests/test_safety.c`, `qnx/README.md` |
| Allow-list checker | fails 12 seeded malicious samples | `tests/test_allowlist.py` |
| Two-video test, then library growth | density + optics first "cannot tell" (out-of-library, no values stored); after growing the library to seven practicals, density HIGH 0.730, optics HIGH 0.840, Hooke classroom clip HIGH 0.860, bars unchanged | pre-registered selection + recorded re-scores, 2026-12-07/08 |
| Any-video generated path | with hand-authored density/optics templates withheld, generated teacher-confirm practicals built from the recorded apparatus/sequence; no readings, formula or PASS fabricated | Wave 5 proof, 2026-12-08 |
| Proof blueprints | 9/9 verified (seven library practicals + generated density + generated optics) | Wave 5 gate, 2026-12-08 |
| Clean-room frozen self-test | SELF-TEST OK, 32/32 FLOW probes, no network/config | PyInstaller build, 2026-12-08 |
| QNX timing jitter (on target) | **TBD — pending the QEMU evidence step in the SDP session** | Phase 5 |

No number in the submission text is invented: anything marked TBD
stays TBD until the QEMU run measures it.

## Competitive specification (research, 2026-11-28)

Source: the project's competitive-landscape research report
only. Hedges kept: **2,824 was the registrant count verified
live on Devpost on 28 Nov 2026 — registrants, not submissions;
the 2026 project gallery was unpublished**, so no submission
count exists. Mimforge claims are true of the shipped code,
host verification labelled.

| | Mimforge | wamr-qnx | QNX SensorHub | relmw-qnx | rtcollector-qnx | Sentinel for QNX |
|---|---|---|---|---|---|---|
| Shape | Design studio generating a full QNX control system for a teaching machine | Wasm runtime ported to QNX 8.0 + QNX-native Wasm binding library | QNX-native virtual-sensor resource manager | 1 kHz zero-allocation safety shield for robot manipulation | C11 on-QNX telemetry collector (Basekick Labs) | Python host tool auditing QNX image buildfiles, with auto-fix |
| Category | Robotics & Medical | Open-Source Ports / low-level grade | Low-level Software | Robotics & Medical | Developer Tooling | Host tool |
| QNX-native mechanisms | Two processes, native message passing + heartbeat pulses; `/dev/mimforge` resmgr/devctl; SCHED_FIFO 60/51/50/45/40 — host-verified; target transport/resmgr written, not compiled | `name_attach`, MsgReceive/MsgReply, `name_open`/MsgSend, pulse timers, SCHED_FIFO for Wasm modules | `resmgr_attach`/`iofunc_*`, `/dev/sensor0`/`/dev/sensor1`, devctl, threshold pulses, `mkifs` IFS | `MsgReceivePulse` loop, `/dev/relmw` resmgr, HAM, `secpol`, `slog2` | `libtracelog`/`libtraceparser` kernel trace, `/dev/rtcollector` resmgr | `qcc` cross-compilation of a real QNX binary as its QNX proof |
| On-target evidence (as published) | None yet — pending SDP session; host 220/220 incl. fault injection | QEMU x86_64 via `mkqnximage`; upstream tests 133/137 on target; ~26 µs median jitter at priority 50 | Verified booting under QEMU aarch64, 16 Nov 2026 | Own honesty notice: much verification is host simulation vs API stubs; live QEMU execution script-automated rather than shown | Raspberry Pi 4 and QEMU | QEMU boot a separate manual validation step, not part of the demo script |
