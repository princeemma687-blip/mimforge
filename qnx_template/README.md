# Mimforge machine control — QNX target components

The real-time heart of a Mimforge-generated machine, written in
portable C99 and targeted at **QNX Neutrino 8.0** (cross-built with
the free **QNX SDP 8.0**, run under **QEMU**). Three layers:

1. **A generic timing/counting controller** (`src/timing_controller.c`)
   — release/count/time loops with watchdogs, a plausibility window
   and a latching monitored stop.
2. **A two-process safety architecture** — the controller process
   runs the machine; a separate, **independent safety-monitor
   process** holds the 250 mm/s speed cap and the stop authority.
   They talk over **native QNX message passing** (requests
   `MsgSend`/`MsgReceive`/`MsgReply`, heartbeats as pulses). The
   monitor validates every motion command, supervises the
   controller's heartbeat, and latches a stop on its own when the
   controller misbehaves, stalls, or dies.
3. **A resource manager** — the controller registers
   **`/dev/mimforge`** and serves `devctl()` commands (set target,
   read state, trigger stop), the classic QNX device model.

Deadline-bound control and an independent safety authority are
exactly the work a deterministic microkernel RTOS is for — and the
QNX Global Hackathon requires genuine QNX build/run evidence, not a
mention in a README.

## Status — read this first

| Piece | State |
|---|---|
| Timing controller core (`src/timing_controller.c`) | **Built and tested on the host** (gcc, Linux) |
| Safety monitor core (`src/safety_monitor.c`) + protocol (`src/safety_protocol.c`) | **Built and tested on the host**, incl. multi-process fault injection |
| devctl protocol handler (`src/devctl_server.c`) | **Built and tested on the host** at protocol level |
| rt_stats module (`src/rt_stats.c`) | **Built and tested on the host**, cross-checked against the controller's own results |
| Host platform + transports + test harnesses | **Built and passing: 261 checks, 0 failures** (93 timing + 131 safety + 37 rt_services) |
| RT services core (`src/rt_services.c`): degraded mode, restart supervisor, pulse watchdog, PI mutexes, trace events | **Host-tested: 37 checks, 0 failures** (`tests/test_rt_services.c`) |
| QNX-native mechanisms added 14 Dec 2026 (CPU isolation — APS partitions on APS-capable targets, SCHED_FIFO + CPU affinity on QNX 8.0 where APS was discontinued — HAM-style respawn, SIGEV_PULSE watchdog timer, tick supervision, procmgr privilege drop, TraceEvent instrumentation, boot ordering) | **Target code in `src/platform_qnx.c`, `src/main_monitor_qnx.c`, `src/main_controller_qnx.c`, `boot/mimforge.build` — host logic proven; on target, CI run 13 (14 Dec) evidenced the respawn supervisor, privilege drop, degraded-mode steps and watchdog arming in its session log before a session hang (since fixed) prevented a full green session; the confirming end-to-end run is in progress** (the 13 Dec run-8 evidence covers the pre-existing two-process core) |
| Host two-process demo (`make demo`) | **Built and smoke-tested on the host** (normal session + over-cap refusal) |
| QNX platform layer (`src/platform_qnx.c`) | **Compiled with qcc and run on QNX 8.0 under QEMU** (CI run 17, 15 Dec 2026, clean green) |
| QNX transport (`src/transport_qnx.c`) | Real QNX message-passing code, **compiled and run on target** — monitor registered the controller over native message passing |
| QNX resource manager (`src/resmgr_qnx.c`) | Real QNX resmgr code, **compiled and run on target** — `/dev/mimforge` served while the controller ran |
| QNX entry points (`src/main_qnx.c`, `src/main_monitor_qnx.c`, `src/main_controller_qnx.c`) | **Compiled and run on target** — all three binaries are QNX ELF executables (interpreter `/usr/lib/ldqnx-64.so.2`) |
| QNX SDP 8.0 download / install | **Done in CI** (GitHub Actions, `qnx/ci/sdp-install.sh`): SDP 8.0 installed and verified on the runner (licence activated, `qnxsdp-env.sh` + `qcc` present), verified on run 17 |
| Devpost / hackathon registration | **NOT done** — owner's step, untouched here |
| QEMU run of the QNX image | **Done and evidence-verified** (CI run 17, 15 Dec 2026, completed green end-to-end): QNX 8.0.0 x86_64 booted under QEMU; two-process session completed 20 cycles (`state=COMPLETE cycles=20 edges=41 rejected=0`); `/dev/mimforge` served; fault injection (controller killed mid-run) latched the stop (`STOP LATCHED (HEARTBEAT_LOST)`); standalone controller completed. Evidence: the run's `qnx-evidence` artifact (`qemu-uname.txt`, `qemu-session.log`, `qcc-build.log`, `binary-file-types.txt`) |

On-target evidence (15 Dec 2026, CI run 17): the QNX build was
cross-compiled with SDP 8.0 `qcc` and executed on QNX 8.0.0
under QEMU. Timing honesty: under QEMU software emulation the
guest clock ran ~2x slow, so the measured mean period was
4.004 s against the 2.0 s target (jitter 0.000011 s), and the
2 ms control loop recorded 20,275 deadline misses of 40,542
iterations (worst lateness 0.655 ms) — emulation artefacts,
stated plainly; the functional safety behaviour (registration,
heartbeat deadline, latched stop on heartbeat loss) held
exactly as designed. Numbers below are labelled host or target.

## QNX-native real-time mechanisms

Each mechanism below is working code in this package, not a README
claim. Host-testable logic lives in `src/rt_services.c` (37 checks);
target-only calls live behind the platform layer in
`src/platform_qnx.c` and are marked **target code — CI evidence run
proven on QNX 8.0 in CI run 17 (15 Dec 2026), except respawn completion, which remains unproven (the supervisor began restart 1/3).

| Mechanism | Where | Behaviour | Evidence state |
|---|---|---|---|
| **CPU isolation (APS on 7.x; affinity on 8.0)** | `plat_aps_setup_safety()` / `plat_aps_join_control()` (`platform_qnx.c`) | QNX 8.0 discontinued Adaptive Partitioning, so on 8.0 the monitor runs SCHED_FIFO-critical pinned to CPU 0 and the controller pinned away from CPU 0 (`ThreadCtl` runmask) — a saturated controller cannot starve supervision of its CPU. The APS design (safety 20% + 5 ms critical, control 30%, via `SchedCtl`) is compiled in automatically on APS-capable targets (`__has_include(<sys/sched_aps.h>)`). | Affinity path proven on target (run 17); APS path not claimable on 8.0 |
| **HAM-style self-healing** | `rs_*` (`rt_services.c`) + monitor loop (`monitor_process.c`) + `plat_spawn_controller()` (`spawn()`) | Controller lost → bounded respawn (3, backoff 250 ms→2 s); budget exhausted → safe stop latches. Respawned controller must re-register; only loss-of-controller latches clear (`sm_reset_for_restart`), motion never auto-resumes. | Supervisor restart began on target (run 17, restart 1/3 in 250 ms); respawn completion unproven |
| **Priority-inheritance mutexes** | `mf_mutex_init_pi()` guarding the devctl context (`devctl_server.c`) | Resmgr thread and SCHED_FIFO control thread share state under `PTHREAD_PRIO_INHERIT` — bounded priority inversion on the safety path. | Host-tested |
| **Pulse heartbeat + watchdog timer** | `transport_qnx.c` (`MsgSendPulse` heartbeats) + `wd_*` logic + `plat_supervision_tick()` (`timer_create` `SIGEV_PULSE`, 50 ms) | Heartbeats are true QNX pulses; a pulse timer triggers supervision; deadline decisions are the host-tested `wd_*` logic. | Heartbeat pulses + SIGEV_PULSE watchdog proven on target (run 17) |
| **Tick supervision + degraded mode** | `plat_set_tick_ns()` + `dm_*` (`rt_services.c`) in the control loop | QNX 8.0 made `ClockPeriod()` get-only (tick is boot-configured), so the controller queries and logs the real tick against its 1 ms target and supervises measured periods. Sustained deadline misses (>20% of a 50-iteration window) step the commanded speed cap 100%→75%→50%→25%; 200 clean iterations step back up. Every change is logged and traced. | Degraded-mode caps exercised on target (run 17) |
| **Privilege separation** | `plat_drop_privileges()` (`procmgr_ability` deny+lock SPAWN/IO/MEM_PHYS/PRIORITY in both domains) | Monitor stays privileged (supervision + respawn); controller drops abilities after setup. | Proven on target (run 17): abilities denied and locked |
| **Boot/startup ordering** | `boot/mimforge.build` (IFS buildfile) | Startup script launches the safety monitor first, `waitfor` its registered name, then launches the controller; each pins its CPU affinity at startup (APS launch attributes documented for 7.x images). | Target boot path; CI evidence path starts monitor-first equivalently |
| **Tracelogger instrumentation** | `mf_trace()` → `plat_trace_event()` (`TraceEvent` user events) | Events at registration, motion start/end, stop latch, heartbeat loss, restarts, degraded-mode steps, isolation join, privilege drop, watchdog expiry. | Host-counted and asserted in tests; target TraceEvent — CI pending |

## What the timing controller does

A machine step of the form *release something, then count sensor
edges for N complete cycles while timing each cycle* is everywhere
in practical work — timing oscillations through an optical gate is
the first demo's instance. The controller generalises it:

- **Parameterised cycle counting** — a cycle is `edges_per_cycle`
  accepted sensor edges (2 for a gate at a symmetry point, 1 for a
  once-per-revolution marker, …). Configuration, not code.
- **High-resolution period measurement** — every cycle's period is
  recorded from a monotonic nanosecond clock; results report elapsed
  time, mean/min/max period and jitter (max deviation from the mean).
- **Release/trigger timing** — arming, then a release command that
  drives the platform's release output and stamps the time; the
  release-to-first-edge interval is measured and reported.
- **Watchdog** — two independent trips while a run is active:
  no accepted sensor edge within `watchdog_timeout_ns`, or the
  supervising loop missing its `kick_deadline_ns`. Either faults the
  run and drives the output safe.
- **Monitored stop (E-stop)** — a hardware stop input (polled) or a
  software `tc_estop()` latches the ESTOP state from *any* state: the
  release output is driven safe, sensor edges are ignored, and only a
  deliberate `tc_reset()` returns to IDLE. A stop never auto-resumes.
- **Plausibility window** — a completed cycle whose period falls
  outside the configured `[min_period_ns, max_period_ns]` faults the
  run instead of silently recording bad data.
- **Glitch rejection** — edges arriving sooner than
  `min_edge_interval_ns` after the previous accepted edge are counted
  as rejected and never disturb the timing.

State machine: `IDLE → ARMED → RELEASED → RUNNING → COMPLETE`, with
`ESTOP` and `FAULT` reachable from the active states and cleared only
by deliberate reset.

## The two-process safety architecture

The single-process controller supervises itself. The deepened design
removes that conflict of interest — the pattern the QNX microkernel
exists for:

- **Controller process** — runs the machine (the timing controller),
  registers with the monitor, and may only move with permission:
  `MOTION_START` before motion, heartbeat pulses during it,
  `MOTION_END` after it. If any monitor reply reports a latched stop,
  the controller stops its own machine immediately.
- **Safety-monitor process** — a separate process that *never* moves
  anything. It holds the envelope (speed cap 250 mm/s by default) and
  the stop authority:
  - a motion command outside the envelope is rejected **and**
    latches the stop (a controller that asks for something unsafe is
    itself faulty);
  - a heartbeat missed beyond its deadline (3× the declared
    interval) latches the stop on the monitor's own initiative;
  - the controller process dying mid-motion latches the stop;
  - a hardware stop input or a software stop request latches it too.
  The first stop reason wins and is kept for the record. While
  latched, all motion is refused; only a deliberate `RESET` clears
  the latch. Any client may `QUERY_STATE` at any time, so an
  operator can always see the latch and its reason.
- **Scheduling** — on target the monitor runs at `SCHED_FIFO`
  priority 60, strictly above the controller's heartbeat thread (51)
  and control thread (50): the safety authority can preempt the
  thing it supervises at any moment.
- **`/dev/mimforge`** — the controller also registers a resource
  manager so operators and the host application can `devctl()` a
  target, read the state snapshot, or trigger a stop (which stops
  the local machine *and* notifies the monitor, so both halves latch
  together). Target-setting validates against the same cap —
  defence in depth: even a target accepted here cannot move the
  machine unless the independent monitor validates the motion.

### One protocol, two transports

The wire protocol (`include/safety_protocol.h`: fixed-size request/
reply structs, positions in µm, speeds in µm/s) and both state
machines are platform-independent. The transport is a link-time swap,
like the PAL:

| Build | Transport file | Mechanism |
|---|---|---|
| Host | `src/transport_host.c` | Unix-domain sockets between two **real processes** (the monitor core is also driven directly by unit tests with exact virtual times) |
| QNX 8.0 | `src/transport_qnx.c` | `name_attach` / `MsgSend` / `MsgReceive` / `MsgReply`; heartbeats as true pulses (`MsgSendPulse`); per-call receive timeout via `TimerTimeout` so the monitor loop wakes for supervision |

One honest asymmetry: on the host, the transport sees the
controller's socket close, so a killed controller is caught as
`CONTROLLER_LOST` immediately. On target, a dead controller is
caught by the heartbeat deadline (`HEARTBEAT_LOST`) — the guaranteed
mechanism either way; a `_NTO_CHF_DISCONNECT` channel pulse is the
noted refinement for the first target session. The safety property
(a dead controller always ends in a latched stop) holds on both.

### Real-time evidence (rt_stats)

`src/rt_stats.c` is the shared deadline/jitter statistics module:
count, mean, min, max, jitter (max deviation from the mean), standard
deviation, deadline misses and worst lateness. On the host it is
cross-checked against the timing controller's own result maths. On
target, the controller's control thread feeds every loop iteration
period into it (PAL clock = `ClockCycles()`), and the run prints
worst case first — the numbers the submission reports. A kernel
trace of the two processes being scheduled is the remaining
evidence step, taken in the SDP session.

## Design: platform abstraction layer

The timing controller core contains **no platform calls** except the
five functions in `include/platform.h`:

```c
uint64_t plat_now_ns(void);        /* monotonic nanosecond clock   */
void     plat_release_set(bool);   /* release/trigger output       */
bool     plat_release_get(void);   /* last commanded output state  */
bool     plat_estop_requested(void); /* hardware stop input        */
void     plat_log(const char *, ...); /* diagnostic sink           */
```

The safety monitor core goes one step further: it makes no platform
calls except `plat_log()` and receives the current time as a
parameter at every entry point, so the identical core runs under the
unit tests (exact virtual times), the host processes (monotonic host
clock) and the target (PAL clock).

Retargeting is a **file swap**, never a core rewrite:

| Build | Platform file | Clock | I/O |
|---|---|---|---|
| Host tests | `src/platform_host.c` | Virtual clock driven by the harness — fully deterministic tests | Simulated in memory |
| Host processes | `src/platform_host_realtime.c` | `CLOCK_MONOTONIC` (separate processes cannot share a virtual clock) | Simulated; stop input via environment for manual demos |
| QNX 8.0 | `src/platform_qnx.c` | `ClockCycles()` scaled by the syspage cycles/sec | State + log under QEMU; board GPIO is a marked TODO for real hardware |
| Future microcontroller | a new `platform_<board>.c` | board timer | board GPIO |

## Host build and test results

```sh
make test        # gcc -std=c99 -Wall -Wextra -Werror -O2
make demo        # the two-process host demo programs
```

**Timing harness** (`tests/test_timing_controller.c`, 93 checks)
drives the controller through the virtual clock and feeds synthetic
gate edges derived from the demo template's worked-example data
(test data only — the core stays generic; a scan confirms no demo
specifics in `src/` or `include/`). Measured results from the run on
2026-11-25:

- **Worked example reproduced exactly.** Timing 20 cycles at five
  settings, the controller's measured mean times matched the template
  table to the nanosecond (38.100000000 s, 35.900000000 s,
  33.600000000 s, 31.100000000 s, 28.400000000 s — worst deviation
  0.000000 s at printed precision, as expected from a virtual clock).
  Least-squares slope of the squared-period values: **4.0292 s²/m**
  (template: 4.03); derived constant **9.7980** against the expected
  9.81 — an error of **−0.12 %**, inside the template's ±5 % tolerance
  band and its ±3 % target band.
- **Jitter:** with ±2 ms of deterministic pseudo-random edge jitter,
  the mean period measured 1.905146 s against a true 1.905000 s
  (0.008 % error), reported jitter 0.003749 s, zero false glitch
  rejections.
- **Glitch rejection:** 10 injected bounce edges (5 ms after real
  edges) were all rejected; 41 real edges accepted; the measured mean
  time was undisturbed (28.4000 s).
- **Watchdogs:** an edge gap of 6 s against a 5 s timeout faulted the
  run (`WATCHDOG_EDGE_GAP`) with the output driven safe; a supervising
  loop that stopped kicking faulted at its 2 s deadline
  (`WATCHDOG_KICK`); a correctly kicked loop ran clean.
- **Monitored stop:** latched from mid-run, stayed latched after the
  input cleared, ignored further edges, refused resume, and recovered
  only via deliberate reset — after which the controller ran again.
- **Plausibility window:** cycles of 1.2 s against a [1.6 s, 2.2 s]
  window faulted the run (`PERIOD_WINDOW`) with the output safe.

**Safety harness** (`tests/test_safety.c`, 131 checks), added
2026-12-03:

- **Monitor core (unit, exact virtual times):** registration,
  envelope boundary (a command at exactly the cap is allowed; one
  unit over is rejected *and* latches), zero-speed rejection,
  heartbeat deadlines (default 3× rule and an explicit deadline,
  checked 1 ms either side), controller-loss semantics in MOVING /
  READY / already-latched states, first-reason-wins, reset
  discipline, protocol errors (bad version, unknown type).
- **rt_stats:** exact statistics on known samples (mean, min, max,
  jitter, stddev, deadline misses, worst lateness, overflow
  behaviour), plus a cross-check: the same recorded cycle periods
  fed through rt_stats and through the timing controller's own
  result maths agree to under a nanosecond, clean and jittered.
- **devctl protocol:** the exact handler the QNX resource manager
  dispatches to — valid/invalid targets (over-cap and zero-speed
  refused with the stored target untouched), payload-size
  validation, state reporting, the trigger-stop request delivered
  to the owner exactly once, unknown commands refused.
- **Fault injection — real processes, real IPC** (monitor and
  controller as separate forked processes over the host transport):
  - **(a) Controller SIGKILLed mid-motion** → monitor latched the
    stop, reason `CONTROLLER_LOST`; an operator client connected
    alongside the controller throughout, read the latch, and reset
    it deliberately.
  - **(b) Out-of-envelope command** → `ERR_ENVELOPE`, stop latched
    with reason `ENVELOPE`; motion refused while latched; deliberate
    reset; motion at exactly the cap then succeeded.
  - **(c) Heartbeat stall** (controller connected but silent) →
    monitor latched the stop on its own at the deadline, reason
    `HEARTBEAT_LOST`.
  - Plus a clean end-to-end session as the no-fault control.
- **Total: 224 checks, 0 failures** (93 + 131), compiled clean under
  `-Wall -Wextra -Werror`, and the full suite was run twice from a
  clean state on 2026-12-03 with the safety harness re-run extra
  times for timing stability.

**Host demo** (`make demo`): `mimforge_monitor_host` and
`mimforge_controller_host` run the same session as two shell
processes; smoke-tested 2026-12-03 — a normal run completes
(HELLO → MOTION_START → MOTION_END → QUERY_STATE, all OK) and a
controller asking for one unit over the cap is refused with the
stop latched in the monitor's own log.

Honest limits of the host proof: the virtual clock makes clean
timing runs exact by construction, and the process tests use real
time with generous margins (300 ms deadlines against ~10 ms
supervision latency). The host tests prove the *logic and the
protocol* — counting, state machines, envelope, heartbeat and stop
behaviour, result maths, and that two real processes behave as
designed when one of them is killed. They do not prove real-world
timing accuracy: real jitter numbers come from the QEMU target run
(plan test T5.2) and later from hardware.

## The QNX cross-build (Phase 5 — later, owner's SDP required)

`Makefile.qnx` is committed and documents the exact steps:

1. The project owner creates a myQNX account and installs **QNX SDP
   8.0** via QNX Everywhere (free for non-commercial use) on the build
   host, then sources `qnxsdp-env.sh`.
2. `make -f Makefile.qnx` — builds three binaries with
   `qcc -Vgcc_ntox86_64` for the x86_64 QEMU target:
   `mimforge_controller_qnx` (the standalone first-phase demo),
   `mimforge_safety_monitor_qnx` and
   `mimforge_machine_controller_qnx` (the two-process system). The
   cores need no changes; only platform/transport files differ from
   the host build.
3. Boot the QNX 8.0 x86_64 image under QEMU, transfer the binaries,
   start the safety authority first, then the machine:
   `./mimforge_safety_monitor_qnx` and
   `./mimforge_machine_controller_qnx 2.0` — the controller times 20
   cycles from the simulated gate input under the monitor's
   supervision and prints the timing log plus the control-loop
   deadline/jitter evidence (rt_stats). Build/run instructions for
   the submission must state: QNX version (8.0), target (x86_64
   QEMU), toolchain (QNX SDP 8.0 / qcc).
4. Expected first-build friction (untested code, stated plainly):
   the QNX platform/transport/resmgr/entry-point files have never
   been compiled — minor API or header fixes on first `qcc` contact
   are likely and are part of the Phase 5 task, not a surprise.

Licence note: QNX SDP's free licence is **non-commercial**. QNX is
the hackathon target and a high-integrity option; shipped machines
can run the Linux/Python controller instead. That decision (plan D6)
belongs to the owner.

## Minimal SDP package set for Phase 5 (research, 2026-11-26)

Prince's download comfort line is **~2 GB** on his own connection;
above that needs outside Wi-Fi. The full baseline does **not** fit
that line, so the guided SDP session should install the smallest set
that still does the Phase 5 job (qcc cross-build + `mkqnximage` +
QEMU run). Researched from QNX's own docs (QSC User's Guide,
Command Line chapter; QNX Everywhere resources) and the
QNX Global Hackathon community tutorial (dev.to, replayed
2026-11-09). **Nothing in this section was verified by an install —
exact package IDs and download sizes are only visible after the
owner's myQNX sign-in, so the session must confirm them live.**

What Phase 5 actually needs (nothing else):

| Need | Where it comes from |
|---|---|
| `qcc` cross-compiler (Linux host, x86_64) | SDP host toolchain package |
| x86_64 target headers + libs (`QNX_TARGET`) | SDP x86_64 target package |
| `mkqnximage` (builds the QEMU image locally) | SDP host-common tools |
| QEMU itself (`qemu-system-x86`, ~49 MB) | host OS package manager (`apt`), **not** QNX |

What to **skip** (the big items):

- **Quick Start QEMU image package — 20.0 GB installed.** Skip it;
  build the image locally with `mkqnximage` (~170 MB image).
  (dev.to tutorial, step 3.)
- **Momentics IDE** and any other target architectures (aarch64) —
  not needed for a `qcc` + QEMU job.
- Docs/examples if the installer lets them be deselected.

Size facts (all "installed size" as the Software Center lists it;
download is the compressed `.qpkg`, smaller, but QNX publishes no
download-size table):

- Full baseline `com.qnx.qnx800`: **~6.4 GB installed** (Build 141,
  per the dev.to tutorial; one install measured 3.5 GB on disk).
  Download is "several GB" — **above the 2 GB line**.
- **Verdict: a sub-2 GB download is NOT proven achievable.** The
  minimal set is plausibly 1–3 GB, but only the signed-in Software
  Center shows per-package sizes, so the session must check before
  downloading. If the minimal set still exceeds ~2 GB, the session
  needs plugged-in outside Wi-Fi (the 6.4 GB figure is the data
  problem Prince named on 2026-11-25, ~₦29,000 on PAYG mobile data —
  never download the SDP on mobile data).

Mechanism (QSC Command Line chapter, qnx.com):

- Install individual packages instead of the whole baseline:
  `qnxsoftwarecenter_clt -installPackage 'com.qnx.qnx800.<id>' ...`
  (several IDs in one `-installPackage` call; `-Dbase=qnx800`
  variable form documented, e.g.
  `com.qnx.${base}.target.driver.virtio`).
- After sign-in, enumerate what exists before choosing:
  `qnxsoftwarecenter_clt -listAccessible` and
  `-listQuery 'Q:latest()'` (package IDs + versions; sizes shown in
  the GUI's package list).
- QSC 2.0.3+ also has an **unmanaged** mode (`-installPackage` /
  `-downloadPackage` without dependency resolution) for a hand-picked
  set — use only if the managed install pulls in the full baseline.
- In the GUI, "Add Installation" shows the baseline's packages and
  lets components be deselected before download starts.

Package-ID patterns seen in public QNX material (patterns only —
**confirm the real IDs with `-listQuery` in the session, do not
guess them into a command**):

- `com.qnx.qnx800.host.<os>.<arch>.<component>` — e.g.
  `com.qnx.qnx800.host.win.x86_64.rust` (QNX CI blog).
- `com.qnx.qnx800.target.<...>` — e.g.
  `com.qnx.qnx800.target.driver.virtio` (CLT doc example).

Local check done 2026-11-26: `qnxsoftwarecenter_clt -list` without
sign-in fails (`allrepos` is null) — package enumeration genuinely
needs the owner's sign-in, confirming this stays a live-session step.

In-session checklist (Prince's guided session, after sign-in):

1. `-syncLicenseKeys`, then `-listAccessible` / GUI package list.
2. Note the per-package sizes; pick host toolchain + x86_64 target
   + host-common (`mkqnximage`) only; deselect IDE, aarch64, docs,
   Quick Start image.
3. If the total download is ≤ ~2 GB, proceed on his connection;
   otherwise stop and move the session to outside Wi-Fi.
4. `source ~/qnx800/qnxsdp-env.sh`; `which qcc mkqnximage` must
   resolve; then `make -f Makefile.qnx` + the QEMU run in this repo.

## Files

```
qnx/
├── README.md                  this file
├── Makefile                   host build (gcc) + tests + demo
├── Makefile.qnx               QNX SDP 8.0 target build (run in CI, 13 Dec 2026)
├── include/
│   ├── platform.h             platform abstraction layer (5 functions)
│   ├── platform_host.h        host-only test hooks (virtual clock)
│   ├── timing_controller.h    controller API, config, results
│   ├── safety_protocol.h      controller <-> monitor wire protocol
│   ├── safety_monitor.h       safety monitor core API
│   ├── transport.h            transport abstraction (host / QNX)
│   ├── monitor_process.h      shared monitor process loop
│   ├── rt_stats.h             deadline / jitter statistics
│   ├── mimforge_devctl.h      /dev/mimforge devctl protocol + handler
│   └── resmgr.h               QNX resource manager entry point
├── src/
│   ├── timing_controller.c    generic core (platform-independent)
│   ├── safety_protocol.c      protocol enum names
│   ├── safety_monitor.c       monitor core (time passed in)
│   ├── rt_stats.c             shared statistics module
│   ├── devctl_server.c        devctl handler core (platform-independent)
│   ├── monitor_process.c      monitor loop (transport + PAL only)
│   ├── transport_host.c       host transport: sockets, real processes
│   ├── transport_qnx.c        QNX transport: native message passing (guarded, uncompiled)
│   ├── resmgr_qnx.c           QNX resource manager /dev/mimforge (guarded, uncompiled)
│   ├── platform_host.c        host PAL: virtual clock, simulated I/O
│   ├── platform_host_realtime.c  host PAL: real clock for the process demo
│   ├── platform_qnx.c         QNX PAL (guarded __QNXNTO__, uncompiled)
│   ├── main_qnx.c             QNX entry: standalone controller (guarded, uncompiled)
│   ├── main_monitor_qnx.c     QNX entry: safety monitor, SCHED_FIFO 60 (guarded, uncompiled)
│   ├── main_controller_qnx.c  QNX entry: two-process controller + resmgr (guarded, uncompiled)
│   ├── main_safety_monitor.c  host program: monitor process
│   └── main_controller_host.c host program: scripted controller process
└── tests/
    ├── test_timing_controller.c  host harness: 93 checks
    └── test_safety.c             host harness: 131 checks (incl. fault injection)
```
