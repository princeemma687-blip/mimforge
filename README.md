# Mimforge

**Teachers demonstrate once. Mimforge builds the machine that teaches it
again — safely.**

A teacher records a practical once, on video. Mimforge reads that video,
works out the cause and effect of each action, designs a robot that can
perform the same task, simulates it in 3D doing the work, and produces
one self-contained HTML engineering blueprint plus a QNX 8.0 control
package generated from the robot's own spec.

## Flow

1. **Projects** — create a project, import a video of a person doing a task.
2. **Video Analysis** — the analysis station identifies the task and its
   steps with cause → effect per action. The teacher approves, edits or
   declines every step. Anything the video cannot identify is only fitted
   in with the teacher's explicit approval, and stays labelled
   *fitted / teacher-approved* — never presented as recovered. Every
   video returns an answer; no demonstration is met with an error.
3. **Build** — the design station creates a task-shaped robot (station,
   arm, end effector, dimensions, motions, safety limits) and rates its
   own blueprint draft, correcting below 6.5/10 before rendering.
4. **Robot & Simulation** — real-time 3D (QtQuick3D) of the robot
   performing the task: the gripper takes the tool, contact happens,
   effects show (suds form, water runs, items move to the rack). Play,
   pause, scrub, orbit, step markers.
5. **Export** — one HTML blueprint (spec, parts with labelled cost
   estimates, dimensioned drawings, generated code, hazards, and an
   embedded 3D action render with captioned contact stills) plus the
   QNX control package.

## QNX control system

The machine's control system is QNX: an independent safety-monitor
process and a controller process over native QNX message passing
(MsgSend/MsgReceive/MsgReply with heartbeat pulses). The monitor holds
the speed cap and stop authority, validates every motion command, and
latches a stop if the controller stalls or dies. A resource manager
serves `/dev/mimforge` devctl commands. Scheduling is SCHED_FIFO with
the monitor above the controller. The motion table in each exported
package (`robot_task.c`) is generated from that robot's spec.

Verified on target (QNX 8.0.0 x86_64 under QEMU, CI run 8, 13 Dec
2026): monitor registered the controller (100 ms heartbeat, 300 ms
deadline), 20 timing cycles completed (`state=COMPLETE, edges=41,
rejected=0`), `/dev/mimforge` served while running, killing the
controller mid-motion latched a stop (`STOP LATCHED, HEARTBEAT_LOST`).
Timing honesty: under QEMU software emulation the guest clock ran ~2x
slow (measured mean period 4.004 s vs 2.0 s target, jitter 0.000011 s;
control loop 20,275 deadline misses of 40,542, worst lateness
0.655 ms) — emulation artefacts; the safety behaviour held as designed.
Host verification: 257 checks, 0 failures (93 timing + 127 safety +
37 real-time services).

QNX-native mechanisms in the package (details and evidence states in
`qnx_template/README.md`): CPU isolation keeps supervision fed: on QNX 8.0 (which discontinued
Adaptive Partitioning) the safety monitor runs SCHED_FIFO-critical
pinned to its own CPU while the controller is pinned away from it;
on APS-capable targets the same code creates APS partitions
(safety 20% + 5 ms critical, control 30%) instead; heartbeats are true QNX pulses supervised by a SIGEV_PULSE
watchdog timer; shared state uses priority-inheritance mutexes; the
system tick is queried and supervised against the 1 ms control
period (QNX 8.0 configures the tick at boot) and
sustained deadline misses step the commanded speed cap down
(100%→75%→50%→25%) until the loop recovers; the monitor respawns a
lost controller a bounded number of times with backoff (HAM-style —
motion never auto-resumes; only loss-of-controller latches clear on
re-registration); the controller drops unneeded process abilities
after setup (`procmgr_ability`); the IFS boot buildfile
(`qnx_template/boot/mimforge.build`) starts the monitor before the
controller; state transitions emit tracelogger events. The
two-process core is proven on target (run 8); the mechanisms added
14 Dec 2026 are host-tested with their qcc/QEMU evidence run pending.

## Run

Windows: download the installer from the `build-windows` workflow
artifact (`mimforge-v2-installer`), run it, sign in, import a task video.

From source (Python 3.12):

```
pip install "PySide6>=6.12,<6.13" "numpy>=1.26,<3" "opencv-python-headless>=4.9"
PYTHONPATH=src python -m mimforge_v2
```

## Tests

```
python -m pytest tests/ -q
```

38 tests, including controller-path tests (step approval, fitted-step
accept/decline, sign-off, export files, simulation state), dry-task
effect tests (sweeping produces dust, never suds), step-splitting
tests, and a 39/39 live UI control audit (`tools/ui_audit.py`).

## QNX evidence

`.github/workflows/qnx-evidence.yml` (manual dispatch) installs SDP 8.0
on a GitHub runner, cross-builds the QNX package in `qnx/` (generated
by the app from the dishwashing robot's spec) with real `qcc`, boots
QNX 8.0 in QEMU and runs the safety session, uploading the full
evidence artifact. The route is taught step by step in
[docs/CODELAB-QNX-CI.md](docs/CODELAB-QNX-CI.md).

## Offline behaviour

Verified 14 Dec 2026 with the network namespace removed
(`unshare -n`): viewing projects, 3D simulation playback of built
robots, blueprint viewing/export and QNX package export (including
its host compile check) all work with no connection. Video analysis,
robot design, blueprint rating and material pricing run through the
app's online stations and need a connection; sign-in uses Firebase
Auth. A failed station call offline surfaces as a clean
"network error" message, never a crash.

## Honest limits

3D is clean stylized real-time geometry, not photorealism. Payload and
cost figures are labelled estimates. Analysis and design run through
online stations, so building a robot needs a connection; exported
blueprints open offline anywhere.
