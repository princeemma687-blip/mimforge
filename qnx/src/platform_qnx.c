/*
 * platform_qnx.c - QNX Neutrino 8.0 implementation of the platform
 * abstraction layer.
 *
 * Evidence state: the pre-existing core of this file (clock, release
 * output, estop, logging) was compiled with qcc and run on QNX 8.0
 * under QEMU in CI runs 7-8 (13 Dec 2026). The real-time services
 * added 14 Dec 2026 (CPU isolation, tick supervision, privilege
 * drop, pulse watchdog, TraceEvent) are target code awaiting their
 * first qcc/QEMU evidence run; the host-testable logic they drive
 * lives in rt_services.c and is covered by the host suite. The
 * whole file is guarded by __QNXNTO__ so host builds ignore it.
 *
 * Target wiring notes (x86_64 under QEMU first, real board later):
 *   - Clock: ClockCycles() scaled by the syspage cycles-per-second.
 *   - Release output: on the QEMU target there is no physical actuator;
 *     the output state is kept in memory and logged, which is enough to
 *     exercise the full controller. On real hardware, plat_release_set()
 *     is where the board's GPIO / driver write goes (marked TODO).
 *   - Stop input: a high-priority thread or interrupt handler sets
 *     g_estop_requested via plat_qnx_raise_estop(); the controller's
 *     poll path latches it. On real hardware this is fed by the
 *     physical latching stop button input (marked TODO).
 */
#ifdef __QNXNTO__

#include <errno.h>
#include <inttypes.h>
#include <signal.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <sys/procmgr.h>
/* Adaptive Partitioning (APS) was discontinued in QNX 8.0: SDP 8.0
 * ships no <sys/sched_aps.h> and procnto has no APS module. The APS
 * partition code below is therefore compiled only when the target
 * SDP provides the header (QNX 7.x with the APS module); on QNX 8.0
 * the same budget-isolation intent is implemented with the
 * mechanisms QNX recommends instead: SCHED_FIFO priorities plus CPU
 * affinity (runmask), with the safety monitor pinned away from the
 * controller's CPUs. The build must never break on APS absence. */
#if defined(__has_include)
#  if __has_include(<sys/sched_aps.h>)
#    include <sys/sched_aps.h>
#    define MF_HAVE_APS 1
#  elif __has_include(<sys/aps_sched.h>)
#    include <sys/aps_sched.h>
#    define MF_HAVE_APS 1
#  endif
#endif
#ifndef MF_HAVE_APS
#  define MF_HAVE_APS 0
#endif
#include <sys/syspage.h>
#include <sys/trace.h>
#include <time.h>
#include <unistd.h>

#include "platform.h"
#include "rt_services.h"

static bool g_release_on = false;
static volatile bool g_estop_requested = false;

uint64_t plat_now_ns(void) {
    uint64_t cycles = ClockCycles();
    uint64_t cps = SYSPAGE_ENTRY(qtime)->cycles_per_sec;
    if (cps == 0) return 0;
    /* Split the multiply to stay overflow-safe for long uptimes. */
    return (cycles / cps) * 1000000000ULL +
           (cycles % cps) * 1000000000ULL / cps;
}

void plat_release_set(bool on) {
    g_release_on = on;
    /* TODO(board): write the release actuator GPIO / device here.
     * Under QEMU this is intentionally state-only + logged. */
    plat_log("release output -> %s", on ? "ON" : "OFF (safe)");
}

bool plat_release_get(void) { return g_release_on; }

bool plat_estop_requested(void) { return g_estop_requested; }

/* Called by the stop-input interrupt handler / monitor thread. */
void plat_qnx_raise_estop(void) { g_estop_requested = true; }
void plat_qnx_clear_estop(void) { g_estop_requested = false; }

void plat_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    fputc('\n', stderr);
    va_end(ap);
}

/* ---- real-time services (target implementations) -------------------- */

void plat_trace_event(uint32_t event_id, uint32_t arg) {
    /* Kernel tracelogger: user string event, visible in tracelog
     * captures alongside scheduling/IPC events. */
    char buf[48];
    (void)snprintf(buf, sizeof(buf), "mimforge ev=%u arg=%u", event_id, arg);
    (void)TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT, 0, buf);
}

static int g_control_partition_id = -1;
static uint32_t g_spawn_count = 0;

#if MF_HAVE_APS
static int aps_create(const char *name, int budget_percent, int critical_ms) {
    sched_aps_create_parms parms;
    memset(&parms, 0, sizeof(parms));
    parms.name = (char *)name;
    parms.budget_percent = (_Uint16t)budget_percent;
    parms.critical_budget_ms = (_Int16t)critical_ms;
    if (SchedCtl(SCHED_APS_CREATE_PARTITION, &parms, sizeof(parms)) != EOK) {
        plat_log("APS: create partition '%s' failed (errno %d)", name, errno);
        return -1;
    }
    plat_log("APS: partition '%s' id=%d budget=%d%% critical=%dms",
             name, (int)parms.id, budget_percent, critical_ms);
    return (int)parms.id;
}

static int aps_join(int partition_id) {
    sched_aps_join_parms join;
    memset(&join, 0, sizeof(join));
    join.id = (_Int16t)partition_id;
    join.pid = 0; /* calling thread joins */
    join.tid = 0;
    if (SchedCtl(SCHED_APS_JOIN_PARTITION, &join, sizeof(join)) != EOK) {
        plat_log("APS: join partition %d failed (errno %d)", partition_id, errno);
        return -1;
    }
    mf_trace(MF_TRACE_APS_JOINED, (uint32_t)partition_id);
    return 0;
}

int plat_aps_setup_safety(void) {
    /* Safety partition: guaranteed 20% CPU with a 5 ms critical
     * budget, so supervision keeps running even if the controller
     * partition is saturated. Control partition: 30%. The System
     * partition keeps the remainder. APS budgets are guarantees,
     * not caps: unused budget is borrowed by others. */
    int safety_id = aps_create("mimforge_safety", 20, 5);
    g_control_partition_id = aps_create("mimforge_control", 30, 0);
    if (safety_id < 0) return -1;
    return aps_join(safety_id);
}

int plat_aps_join_control(void) {
    const char *env = getenv("MF_APS_PARTITION_ID");
    if (env != NULL && env[0] != '\0') {
        return aps_join(atoi(env));
    }
    plat_log("APS: MF_APS_PARTITION_ID not set; running in inherited partition "
             "(boot buildfile launches the controller in mimforge_control)");
    return 0;
}
#else /* !MF_HAVE_APS — QNX 8.0: APS discontinued; affinity fallback */

/* Pin the calling thread to the CPUs in runmask (QNX ThreadCtl
 * _NTO_TCTL_RUNMASK). Returns 0 on success or when affinity is not
 * meaningful (single-CPU target); scheduling priority remains the
 * primary isolation mechanism either way. */
static int set_runmask(uint32_t runmask, const char *who) {
    unsigned num_cpu = (unsigned)_syspage_ptr->num_cpu;
    if (num_cpu <= 1 || runmask == 0) {
        plat_log("affinity: %s runs unpinned (%u CPU(s) on target)",
                 who, num_cpu);
        return 0;
    }
    if (ThreadCtl(_NTO_TCTL_RUNMASK, (void *)(uintptr_t)runmask) == -1) {
        plat_log("affinity: ThreadCtl(RUNMASK) for %s failed (errno %d)",
                 who, errno);
        return -1;
    }
    plat_log("affinity: %s pinned to runmask 0x%x of %u CPUs",
             who, runmask, num_cpu);
    return 0;
}

int plat_aps_setup_safety(void) {
    /* QNX 8.0 removed APS; the partition design (safety 20%/5 ms
     * critical, control 30%) is kept in the MF_HAVE_APS branch for
     * APS-capable targets. Here the guarantee is approximated the
     * QNX-8.0 way: the safety monitor runs SCHED_FIFO at the top
     * priority (set by the monitor main) and is pinned to CPU 0,
     * while the controller is pinned away from CPU 0 when more
     * than one CPU exists — a saturated controller cannot starve
     * supervision of its CPU. */
    plat_log("APS unavailable in this SDP build (QNX 8.0 removed APS); "
             "monitor runs SCHED_FIFO critical with CPU affinity");
    g_control_partition_id = 1; /* affinity scheme active */
    mf_trace(MF_TRACE_APS_JOINED, 0);
    return set_runmask(0x1u, "safety monitor");
}

int plat_aps_join_control(void) {
    unsigned num_cpu = (unsigned)_syspage_ptr->num_cpu;
    uint32_t mask = 0;
    for (unsigned i = 1; i < num_cpu && i < 32; i++) mask |= (1u << i);
    plat_log("APS unavailable in this SDP build (QNX 8.0 removed APS); "
             "controller runs SCHED_FIFO with CPU affinity");
    return set_runmask(mask, "controller");
}
#endif /* MF_HAVE_APS */

int plat_spawn_controller(void) {
    /* HAM-style respawn: the monitor (privileged) spawns a fresh
     * controller; it must re-register and pass the envelope before
     * any motion — spawning alone never resumes motion. */
    char idbuf[40]; /* "MF_APS_PARTITION_ID=" + int + NUL needs 32; 16 truncated the env string (run 11 qcc warning) */
    char *envp[4];
    int n = 0;
    envp[n++] = (char *)"PATH=/proc/boot:/bin:/usr/bin";
    if (g_control_partition_id >= 0) {
        (void)snprintf(idbuf, sizeof(idbuf), "MF_APS_PARTITION_ID=%d",
                       g_control_partition_id);
        envp[n++] = idbuf;
    }
    envp[n] = NULL;
    char *argv[] = {(char *)"mimforge_machine_controller_qnx", (char *)"2.0", NULL};
    /* Boot image path first, then the CI/QEMU session path. */
    const char *paths[] = {"/proc/boot/mimforge_machine_controller_qnx",
                           "/tmp/mimforge_machine_controller_qnx",
                           "./mimforge_machine_controller_qnx", NULL};
    pid_t pid = -1;
    for (int i = 0; paths[i] != NULL && pid < 0; i++)
        pid = spawn(paths[i], 0, NULL, NULL, argv, envp);
    if (pid < 0) {
        plat_log("spawn: controller respawn failed (errno %d)", errno);
        return -1;
    }
    g_spawn_count++;
    plat_log("spawn: controller respawned (pid %d, respawn #%u)",
             (int)pid, g_spawn_count);
    return 0;
}

uint32_t plat_spawn_count(void) { return g_spawn_count; }

int plat_set_tick_ns(uint64_t tick_ns) {
    /* QNX 8.0 made ClockPeriod() get-only: the tick is configured
     * at boot (procnto command line), not at runtime. Query the
     * actual period, log it against the requested control tick,
     * and continue — the control loop measures real periods via
     * ClockCycles() and the degraded-mode logic reacts to measured
     * deadline misses, so a coarser boot tick degrades speed caps,
     * never safety. On QNX 7.x the set form below still applies. */
    struct _clockperiod current;
    memset(&current, 0, sizeof(current));
    if (ClockPeriod(CLOCK_REALTIME, NULL, &current, 0) != 0) {
        plat_log("ClockPeriod query failed (errno %d)", errno);
        return -1;
    }
    plat_log("ClockPeriod: system tick is %u ns (control tick target %llu ns)",
             (unsigned)current.nsec, (unsigned long long)tick_ns);
    if ((uint64_t)current.nsec <= tick_ns) return 0;
#if defined(__QNX__) && (__QNX__ < 800)
    struct _clockperiod period;
    period.nsec = (uint32_t)tick_ns;
    period.fract = 0;
    if (ClockPeriod(CLOCK_REALTIME, &period, NULL, 0) != 0) {
        plat_log("ClockPeriod(%llu ns) set failed (errno %d)",
                 (unsigned long long)tick_ns, errno);
        return -1;
    }
    plat_log("ClockPeriod: system tick set to %llu ns",
             (unsigned long long)tick_ns);
#else
    plat_log("ClockPeriod: tick is boot-configured on QNX 8.0; "
             "continuing with measured-period supervision");
#endif
    return 0;
}

int plat_drop_privileges(void) {
    /* After setup the controller needs none of these abilities.
     * Denying them bounds what a faulty/compromised controller can
     * do; the monitor keeps its abilities for supervision/respawn. */
    /* Deny + lock in BOTH domains (root and non-root) so the drop
     * holds across any later uid change. Ability IDs verified
     * against the QNX 8.0 abilities reference: SPAWN, IO, MEM_PHYS,
     * PRIORITY (raise priority above the unprivileged cap). The
     * list terminator is PROCMGR_AID_EOL (PROCMGR_ADN_END does not
     * exist in the 8.0 header). */
    const unsigned deny_lock =
        PROCMGR_ADN_ROOT | PROCMGR_ADN_NONROOT |
        PROCMGR_AOP_DENY | PROCMGR_AOP_LOCK;
    int rc = procmgr_ability(0,
        deny_lock | PROCMGR_AID_SPAWN,
        deny_lock | PROCMGR_AID_IO,
        deny_lock | PROCMGR_AID_MEM_PHYS,
        deny_lock | PROCMGR_AID_PRIORITY,
#ifdef PROCMGR_AID_SCHEDULE
        deny_lock | PROCMGR_AID_SCHEDULE,
#endif
        PROCMGR_AID_EOL);
    if (rc != 0) {
        plat_log("procmgr_ability: privilege drop failed (errno %d)", errno);
        return -1;
    }
    mf_trace(MF_TRACE_PRIVILEGE_DROPPED, 0);
    plat_log("privileges: controller abilities SPAWN/IO/MEM_PHYS/PRIORITY denied+locked");
    return 0;
}

/* Pulse watchdog timer: a periodic timer delivering SIGEV_PULSE to
 * its own channel; the monitor loop drains pulses each iteration and
 * treats each as a supervision trigger. The deadline decision stays
 * in the pure wd_* logic (rt_services.c) driven by heartbeat kicks. */
#define MF_WATCHDOG_PULSE_CODE 7
static int g_wd_chid = -1;
static timer_t g_wd_timer;

uint32_t plat_supervision_tick(void) {
    if (g_wd_chid < 0) {
        /* NONBLOCK channel: the pulse drain below must never block.
         * Run 13's monitor stopped progressing right after its
         * first watchdog-expiry log line and never respawned or
         * answered SIGTERM; a drain that can block on a zero
         * TimerTimeout is the prime suspect. With a non-blocking
         * channel MsgReceivePulse returns ETIMEDOUT the moment the
         * queue is empty, unconditionally. */
        g_wd_chid = ChannelCreate(_NTO_CHF_NONBLOCK);
        if (g_wd_chid < 0) return 0;
        struct sigevent ev;
        SIGEV_PULSE_INIT(&ev, ConnectAttach(0, 0, g_wd_chid, 0, 0),
                         SIGEV_PULSE_PRIO_INHERIT, MF_WATCHDOG_PULSE_CODE, 0);
        if (timer_create(CLOCK_REALTIME, &ev, &g_wd_timer) != 0) {
            plat_log("watchdog timer_create failed (errno %d)", errno);
            g_wd_chid = -1;
            return 0;
        }
        struct itimerspec its;
        its.it_value.tv_sec = 0;
        its.it_value.tv_nsec = 50000000L;    /* first pulse in 50 ms */
        its.it_interval.tv_sec = 0;
        its.it_interval.tv_nsec = 50000000L; /* then every 50 ms */
        if (timer_settime(g_wd_timer, 0, &its, NULL) != 0) {
            plat_log("watchdog timer_settime failed (errno %d)", errno);
            return 0;
        }
        plat_log("watchdog: SIGEV_PULSE timer armed (50 ms supervision pulses)");
    }
    uint32_t drained = 0;
    struct _pulse pulse;
    for (;;) {
        /* Non-blocking drain: the channel is _NTO_CHF_NONBLOCK, so
         * this returns ETIMEDOUT as soon as the queue is empty and
         * can never park the monitor loop (run 13). The iteration
         * cap is belt-and-braces against a pulse flood. */
        if (MsgReceivePulse(g_wd_chid, &pulse, sizeof(pulse), NULL) != 0) break;
        if (pulse.code == MF_WATCHDOG_PULSE_CODE) drained++;
        if (drained >= 64) break;
    }
    return drained;
}

#endif /* __QNXNTO__ */
