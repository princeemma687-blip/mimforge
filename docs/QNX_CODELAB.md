# QNX codelab — from the host-verified control system to the QEMU run

**Status: codelab, not a run report.** Steps 1–3 need nothing but
this repository. Steps 4–6 are the QNX SDP 8.0 session: they are
instructions to follow, with the checkpoint to look for at each
step. Nothing in this codelab claims a QNX cross-build or a QEMU
run has already happened — the on-target evidence step is
PENDING the SDP session, and every number the submission quotes
from target is TBD until that session measures it. The full
reference is `qnx/README.md`; this codelab is the short path
through it.

**You need:** this repository, a host that can run `make test`
in `qnx/` (gcc, no SDP needed) for steps 1–3, and for steps 4–6
a myQNX account, the QNX SDP 8.0 download, and QEMU on the host.

## Step 1 — Read the architecture (30 minutes, no tools)

Read `qnx/README.md` from the top through "The QNX cross-build",
then the "For judges" section of `docs/SUBMISSION.md`. The system
is two processes over native QNX message passing: a machine
controller that runs the machine, and an independent
safety-monitor process that never moves anything, holds the speed
cap and the stop authority, and latches a stop on its own. The
controller also registers the resource manager `/dev/mimforge`
(devctl: SET_TARGET, GET_STATE, TRIGGER_STOP). Scheduling is
SCHED_FIFO, and the heartbeat is a pulse with a deadline of 3x
the declared interval.

**Checkpoint — say these without looking:**

- The five SCHED_FIFO priorities: monitor 60, heartbeat thread
  51, control thread 50, simulated-gate thread 45,
  resource-manager thread 40.
- The three fault-injection scenarios and their latched reasons:
  controller killed mid-motion → `CONTROLLER_LOST`;
  out-of-envelope command → `ENVELOPE`; heartbeat stall →
  `HEARTBEAT_LOST`.
- The latch rule: first stop reason wins; only a deliberate
  RESET clears a latched stop; a stop never auto-resumes.

## Step 2 — Run the host verification (5 minutes, no SDP)

```bash
cd qnx && make test
```

This builds the host transport (two real processes over
Unix-domain sockets), the timing controller and the safety
monitor, and runs the C test suites. No SDP, no QEMU, no
cross-compiler is involved — the host proves the counting,
the state machines, the envelope, the heartbeat and the stop
behaviour, and that two real processes behave as designed when
one of them is killed. It does not prove real-world timing
accuracy: real jitter numbers come from the QEMU target run
(step 5).

**Checkpoint — the last lines read:**

```text
Total: 220 checks, 0 failures (93 timing + 127 safety)
```

## Step 3 — Read a per-machine package (10 minutes, no SDP)

Export any practical's signed package from the app (Deliver),
and open its `qnx/` folder — or generate one in Python with
`mimforge.codegen.generate_qnx_control_package`. Read
`qnx/controller_config.json`, `qnx/safety_monitor_config.json`
and `qnx/BUILD_RUN_QNX.md`, then compare two practicals:

- **Pendulum:** `timing_controller` counts cycles —
  `target_cycles` 20, `edges_per_cycle` 2 — and step 4 of
  `BUILD_RUN_QNX.md` runs the machine as
  `./mimforge_machine_controller_qnx 2.0` (the period in seconds
  for the simulated-gate timing test).
- **Titration (or density, or optics):** `timing_controller`
  carries no `target_cycles` and no `edges_per_cycle` — it says
  so in a note — and step 4 runs the machine with no period
  argument, because there is no simulated-gate timing test to
  run. The pendulum's 20-cycle values belong to the pendulum
  alone and are not copied onto any other practical.

**Checkpoint — in the titration package:**

- `controller_config.json` has no `target_cycles` key.
- `BUILD_RUN_QNX.md` step 4 says "no cycle counting".
- The speed cap in `safety_monitor_config.json` is the design's
  own cap — the same number the blueprint's specification
  LIMITS table prints.

## Step 4 — Install the SDP, minimal set (the session's first hour)

The project owner creates a myQNX account and installs **QNX
SDP 8.0** via QNX Everywhere (free for non-commercial use), then
sources `qnxsdp-env.sh`. Install the smallest set that still
does the Phase 5 job — the full baseline does not fit a ~2 GB
download comfort line, so confirm the package IDs and sizes
live in the Software Center during the session:

| Need | Where it comes from |
|---|---|
| `qcc` cross-compiler (Linux host, x86_64) | SDP host toolchain package |
| x86_64 target headers + libs (`QNX_TARGET`) | SDP x86_64 target package |
| `mkqnximage` (builds the QEMU image locally) | SDP host-common tools |
| QEMU itself (`qemu-system-x86`) | host OS package manager (`apt`), **not** QNX |

Skip the big items: the Quick Start QEMU image package
(20.0 GB installed — build the image locally with
`mkqnximage`, ~170 MB, instead), the Momentics IDE, any other
target architecture, and docs/examples if the installer lets
them be deselected. (Full table and sizes in `qnx/README.md`,
"Minimal SDP package set".)

**Checkpoint:**

```bash
source <sdp>/qnxsdp-env.sh
qcc -V   # expect gcc_ntox86_64 among the targets
```

## Step 5 — Cross-build and run under QEMU (the on-target evidence step)

This is the step the submission is waiting for. Follow
`qnx/BUILD_RUN_QNX.md` (the per-machine copy in the signed
package) and `qnx/README.md` "The QNX cross-build":

1. `make -f Makefile.qnx` from the `qnx/` directory — this
   builds three binaries with `qcc -Vgcc_ntox86_64` for the
   x86_64 QEMU target: `mimforge_controller_qnx` (the
   standalone first-phase demo — unmonitored, a demo only, not
   the safety architecture), `mimforge_safety_monitor_qnx` and
   `mimforge_machine_controller_qnx` (the two-process system).
2. Build the QNX 8.0 x86_64 image locally with `mkqnximage`
   and boot it under QEMU. The exact image-build invocation is
   confirmed live in the session against the SDP 8.0 tools and
   the community tutorial cited in `qnx/README.md` — it is not
   written down here from memory.
3. Transfer the binaries, start the safety authority first,
   then the machine:
   `./mimforge_safety_monitor_qnx` and
   `./mimforge_machine_controller_qnx 2.0` (pendulum: the
   argument is the period in seconds for the simulated-gate
   timing test; the run times 20 cycles under the monitor's
   supervision). For any other practical, run the machine with
   no period argument (see step 3).
4. Capture the run's console output as the target timing log.

**What to expect on first contact:** the QNX platform /
transport / resmgr / entry-point files have never been
compiled — minor API or header fixes on first `qcc` contact
are likely and are part of this step's task, not a surprise.
Fix them, rebuild, and re-run; record each fix in the session
notes.

**Two decisions that belong to this session, not to this
codelab:**

- `_NTO_CHF_DISCONNECT`: whether the monitor also treats a
  channel-disconnect pulse as a controller loss is explicitly
  UNDECIDED. The safety property (a dead controller always
  ends in a latched stop) holds either way — the heartbeat
  deadline catches it — but the pulse is a refinement to
  decide here, with the decision recorded in `qnx/README.md`
  when it is made. Do not decide it in advance.
- The standalone `mimforge_controller_qnx` stays a first-phase
  demo only: it runs without a monitor, so it is never the
  submitted safety story. The two-process run is the evidence.

**Checkpoint — the timing log (T5.2, the simulated-gate run)
prints:**

- cycles, elapsed time, mean period and jitter (from
  `src/rt_stats.c`: count, mean, min, max, jitter as max
  deviation from the mean, standard deviation, deadline
  misses, worst lateness) — the numbers the submission
  reports;
- the control-loop deadline/jitter evidence, worst case first.

## Step 6 — Capture the evidence and finish the submission (T5.1)

T5.1 is the on-target test plan: the two-process run above,
plus the three fault injections **on target** — kill the
controller mid-motion and confirm the monitor latches
`CONTROLLER_LOST`; send an out-of-envelope command and confirm
`ENVELOPE`; stall the heartbeat and confirm `HEARTBEAT_LOST`
after the 3x deadline. Each latch is checked the same way as
on the host: the first reason wins, and only a deliberate RESET
clears it.

The remaining evidence step is a kernel trace of the two
processes being scheduled, taken in this session with the QNX
System Analysis Toolkit (`tracelog` to capture, the trace
tools to read it): the trace must show the safety monitor
running at SCHED_FIFO 60 above the controller's threads
(51 / 50 / 45 / 40). Confirm the exact capture invocation
against the SDP 8.0 System Analysis Toolkit documentation in
the session — the tools, not the flags, are what this codelab
commits to.

**Checkpoint — before the submission is updated:**

- [ ] The target timing log file exists, with the T5.2 numbers.
- [ ] All three on-target fault injections latched their
      reasons.
- [ ] The kernel trace shows the monitor at 60 above the
      controller threads.
- [ ] `docs/SUBMISSION.md` "Measured numbers" table: the "QNX
      timing jitter (on target)" row carries the measured
      numbers (it reads TBD until this step), and the
      "1,200-test suite" claim carries the fresh suite count
      and date.
- [ ] The demo video's QNX shot (1:50–2:30 in
      `docs/DEMO_VIDEO_SCRIPT.md`) uses this real QEMU run —
      or the honest host fallback, verbatim, never a staged
      QEMU boot.

**What this codelab does not do:** it does not claim HAM,
secpol or slog2 (none are used), it does not claim a medical
certification or clinical use, and it does not publish
anything — the blueprint URL in the demo end card stays a
placeholder until the hosting choice is made.
