# QNX Global Hackathon — submission package (draft, Phase 6.3)

**Mimforge Studio designs the machine; QNX runs it.**

**Status: DRAFT — do not submit yet.** The app build and the full
QNX control system are complete and host-verified (220 host
checks, 0 failures; 1,103-test suite passing, 2026-12-08).
The `mimforge-ai` Worker is deployed and live (health check
200; secret set by Prince himself, 2026-12-05), and the Muse
stations have been exercised live against it. Two items remain
before submission: (1) the QNX SDP 8.0 install + first `qcc`
cross-build + QEMU run (needs Prince's one-time myQNX
sign-in — the on-target evidence step, pending), and (2) the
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
> monitor holding the 250 mm/s speed cap and the stop authority,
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
> HTML file — carries the full system for the designed machine
> (controller + monitor configurations
> derived from the design's own safety parameters, the
> safety-protocol definitions, the Makefile.qnx build/run
> route). **Stated plainly: host-verified only. The QNX target
> files are written against the QNX 8.0 API but have not been
> compiled with qcc and have not been executed on QNX or under
> QEMU; the on-target QEMU evidence step is pending the SDP
> install session — see below.**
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
> **Honest identification, tested on videos it was not built
> around:** given a real classroom demonstration the app
> identifies the practical from the apparatus, motion and
> narration — and refuses honestly when it cannot. In a
> pre-registered two-video test (first two alphabetically from
> a recorded pool of 15 public WAEC practical videos of
> practicals outside its library — density and optics), it
> returned "cannot tell" for both rather than forcing a
> template, stored no measurement from tracks that failed
> identity checks, and still identified its own Hooke's-law
> classroom clip correctly at high confidence. A track that
> wanders off the apparatus fails identity and yields no
> period; nothing is presented as a measurement that was not
> measured.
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
| Test suite | 1,103 tests passing (2026-12-08, clean state) | `pytest` |
| Muse-integration stations | 4 (Author video analysis, Design generation, Simulate vary-the-conditions, Playback robot Q&A) | `src/mimforge/muse_stations.py`, Stage 2 |
| Specification document | mandatory 7-section document, gated at the blueprint export, shipped inside the blueprint document | `src/mimforge/` spec-document tests, Stage 2 |
| Blueprint document | the app's only end export: one self-contained HTML file — interactive 3D from the design's real dimensions, drawing sheet, panels, wiring, BOM tiers, build steps, specification, QNX system, manifest + task plans, verification results; optional cloud final touches with a figure-flagging changes summary and teacher approve/disapprove | `src/mimforge/blueprint.py`, `blueprint3d.py`, blueprint wave |
| QNX C control-system checks (host) | 220 checks passing, 0 failures (93 timing + 127 safety) | `qnx/tests/`, `make test` |
| QNX fault injection (host, two real processes) | 3 latched scenarios: CONTROLLER_LOST / ENVELOPE / HEARTBEAT_LOST | `qnx/tests/test_safety.c`, `qnx/README.md` |
| Allow-list checker | fails 12 seeded malicious samples | `tests/test_allowlist.py` |
| Two-video honest-refusal test | density + optics (out-of-library) both "cannot tell", no values stored; Hooke classroom clip identified HIGH (0.76) | pre-registered selection, 2026-12-07/08 |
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
