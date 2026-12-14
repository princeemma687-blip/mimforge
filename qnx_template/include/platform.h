/*
 * platform.h - Mimforge timing controller: platform abstraction layer (PAL).
 *
 * The timing controller core (timing_controller.c) contains NO platform
 * calls other than the five functions declared here. Retargeting the
 * controller from the host build to QNX SDP 8.0 (or to a microcontroller
 * board) is a platform-file swap:
 *
 *   host build   -> src/platform_host.c   (virtual clock, simulated I/O)
 *   QNX 8.0      -> src/platform_qnx.c    (ClockCycles(), board I/O)
 *
 * Nothing in this header is specific to any one practical or machine:
 * the controller is a generic cycle-timing / counting engine.
 */
#ifndef MIMFORGE_PLATFORM_H
#define MIMFORGE_PLATFORM_H

#include <stdbool.h>
#include <stdint.h>

/* Monotonic clock in nanoseconds. Must never run backwards and must not
 * be affected by wall-clock adjustments. On QNX this is derived from
 * ClockCycles(); on the host it is a controllable virtual clock. */
uint64_t plat_now_ns(void);

/* Release / trigger actuator output. on=true energises the release
 * mechanism; on=false returns it to its safe (de-energised) state.
 * The controller drives this off on completion, fault and stop. */
void plat_release_set(bool on);

/* Last state commanded through plat_release_set(). Lets tests and
 * monitoring confirm the output really was driven safe. */
bool plat_release_get(void);

/* Hardware stop request (e.g. a physical latching stop button wired to
 * an input). Polled by the controller; a true reading latches the
 * monitored-stop state. The controller also exposes tc_estop() for
 * software-initiated stops through the same path. */
bool plat_estop_requested(void);

/* Diagnostic logging sink. printf-style. On the host this writes to
 * stdout; on target it writes to the console / system logger. */
void plat_log(const char *fmt, ...);

/* ---- real-time services (rt_services.h) platform hooks ------------- */

/* Emit one instrumentation event. Host: counted (tests assert via
 * mf_trace_count). QNX target: TraceEvent() into the kernel
 * tracelogger as a user string event. */
void plat_trace_event(uint32_t event_id, uint32_t arg);

/* CPU-isolation setup for the safety monitor (target). On
 * APS-capable targets: create the "mimforge_safety" partition (20%
 * budget, 5 ms critical) and "mimforge_control" (30%), join the
 * safety partition, remember the control id for
 * plat_spawn_controller(). QNX 8.0 discontinued APS, so there the
 * monitor pins itself to CPU 0 (SCHED_FIFO critical) and the
 * controller pins away from CPU 0. Returns 0 on success. Host
 * stub: records the request and returns 0. */
int plat_aps_setup_safety(void);

/* CPU-isolation join for the controller (target): on APS targets
 * join the partition named by MF_APS_PARTITION_ID when set (set by
 * the monitor's spawn and by the boot buildfile); on QNX 8.0 pin
 * away from the monitor's CPU. Returns 0 on success. */
int plat_aps_join_control(void);

/* Spawn the machine controller (self-healing respawn). Target:
 * spawn() of the controller binary with MF_APS_PARTITION_ID in its
 * environment. Host stub: records the spawn (tests assert counts). */
int plat_spawn_controller(void);
uint32_t plat_spawn_count(void);

/* Supervise the system tick against the control period. QNX 8.0
 * configures the tick at boot (ClockPeriod is get-only), so the
 * target queries and logs the real tick; 7.x sets it. Host stub:
 * records the request. Returns 0 on success. */
int plat_set_tick_ns(uint64_t tick_ns);

/* Drop process abilities the controller no longer needs after setup
 * (target: procmgr_ability deny+lock SPAWN / IO / MEM_PHYS /
 * PRIORITY). The monitor never calls this: it keeps the
 * abilities its supervision and respawn duties require. */
int plat_drop_privileges(void);

/* Supervision tick hook, called once per monitor loop iteration.
 * Target: maintains a timer_create() SIGEV_PULSE watchdog timer and
 * returns the number of timer pulses drained since the last call
 * (each pulse is a supervision trigger). Host: returns 0 (the loop
 * cadence itself is the trigger). */
uint32_t plat_supervision_tick(void);

#endif /* MIMFORGE_PLATFORM_H */
