/*
 * platform_qnx.c - QNX Neutrino 8.0 implementation of the platform
 * abstraction layer.
 *
 * Compiled and run in CI with QNX SDP 8.0 (qcc gcc_ntox86_64) and
 * QEMU; see the qnx-evidence workflow artifacts for the run evidence.
 * QNX 8.0 removed the Adaptive Partitioning Scheduler
 * (<sys/sched_aps.h> / SchedCtl SCHED_APS_*), so CPU budgeting uses
 * APS where the header exists (QNX 7.1 and earlier) and POSIX
 * SCHED_SPORADIC budgets on QNX 8.0 - see plat_aps_setup_safety().
 * The whole file is guarded by __QNXNTO__ so host builds ignore it.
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
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <sys/procmgr.h>
#include <sys/syspage.h>
#include <sys/trace.h>
#include <time.h>
#include <unistd.h>

/* QNX 8.0 removed APS: <sys/sched_aps.h> is absent from SDP 8.0.
 * Use APS only where the header exists; QNX 8.0 takes the
 * SCHED_SPORADIC budget path below. */
#if defined(__has_include)
#  if __has_include(<sys/sched_aps.h>)
#    include <sys/sched_aps.h>
#    define MF_HAVE_APS 1
#  endif
#endif
#ifndef MF_HAVE_APS
#  define MF_HAVE_APS 0
#endif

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

#else /* !MF_HAVE_APS - QNX 8.0: APS removed, SCHED_SPORADIC budgets */

/* POSIX sporadic-server budget for the calling thread: budget_percent
 * of every 100 ms replenishment period at high_prio, dropping to
 * low_prio once the budget is exhausted until replenishment. This is
 * the QNX 8.0 replacement for the APS partition budgets (safety 20%,
 * control 30%). Returns 0 when applied, -1 when the platform refused
 * (the caller continues on SCHED_FIFO priority separation, which the
 * monitor/controller mains set before calling here). */
static int apply_sporadic_budget(const char *label, int budget_percent,
                                 int high_prio, int low_prio) {
#ifdef SCHED_SPORADIC
    struct sched_param sp;
    memset(&sp, 0, sizeof(sp));
    sp.sched_priority = high_prio;
    sp.sched_ss_low_priority = low_prio;
    sp.sched_ss_repl_period.tv_sec = 0;
    sp.sched_ss_repl_period.tv_nsec = 100000000L; /* 100 ms */
    sp.sched_ss_init_budget.tv_sec = 0;
    sp.sched_ss_init_budget.tv_nsec = (long)budget_percent * 1000000L;
    sp.sched_ss_max_repl = 4;
    int rc = pthread_setschedparam(pthread_self(), SCHED_SPORADIC, &sp);
    if (rc != 0) {
        plat_log("budget: SCHED_SPORADIC %s budget %d%% not applied (rc %d); "
                 "continuing with SCHED_FIFO priority separation",
                 label, budget_percent, rc);
        return -1;
    }
    plat_log("budget: %s SCHED_SPORADIC budget=%d%% (init %d ms / repl 100 ms, "
             "prio %d->%d) applied to calling thread",
             label, budget_percent, budget_percent, high_prio, low_prio);
    mf_trace(MF_TRACE_BUDGET_APPLIED, (uint32_t)budget_percent);
    return 0;
#else
    (void)label; (void)budget_percent; (void)high_prio; (void)low_prio;
    plat_log("budget: SCHED_SPORADIC unavailable; continuing with "
             "SCHED_FIFO priority separation");
    return -1;
#endif
}

int plat_aps_setup_safety(void) {
    plat_log("budget: APS (sys/sched_aps.h) absent in QNX 8.0 SDP "
             "(APS removed in QNX 8.0); using POSIX SCHED_SPORADIC budgets");
    (void)apply_sporadic_budget("safety", 20, 60, 10);
    return 0; /* non-fatal: monitor already runs SCHED_FIFO 60 */
}

int plat_aps_join_control(void) {
    (void)apply_sporadic_budget("control", 30, 50, 10);
    return 0;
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
        pid = spawn(paths[i], NULL, NULL, NULL, argv, envp);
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
    struct _clockperiod period;
    period.nsec = (uint32_t)tick_ns;
    period.fract = 0;
    if (ClockPeriod(CLOCK_REALTIME, &period, NULL, 0) != 0) {
        plat_log("ClockPeriod(%llu ns) failed (errno %d)",
                 (unsigned long long)tick_ns, errno);
        return -1;
    }
    plat_log("ClockPeriod: system tick set to %llu ns",
             (unsigned long long)tick_ns);
    return 0;
}

int plat_drop_privileges(void) {
    /* After setup the controller needs none of these abilities.
     * Denying them bounds what a faulty/compromised controller can
     * do; the monitor keeps its abilities for supervision/respawn. */
    int rc = procmgr_ability(0,
        PROCMGR_ADN_ROOT | PROCMGR_AOP_DENY | PROCMGR_AID_SPAWN,
        PROCMGR_ADN_ROOT | PROCMGR_AOP_DENY | PROCMGR_AID_IO,
        PROCMGR_ADN_ROOT | PROCMGR_AOP_DENY | PROCMGR_AID_MEM_PHYS,
        PROCMGR_ADN_ROOT | PROCMGR_AOP_DENY | PROCMGR_AID_SCHEDULE,
        PROCMGR_AID_EOL);
    if (rc != 0) {
        plat_log("procmgr_ability: privilege drop failed (errno %d)", errno);
        return -1;
    }
    mf_trace(MF_TRACE_PRIVILEGE_DROPPED, 0);
    plat_log("privileges: controller abilities SPAWN/IO/MEM_PHYS/SCHEDULE denied");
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
        g_wd_chid = ChannelCreate(0);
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
    const struct timespec zero = {0, 0};
    for (;;) {
        /* non-blocking pulse drain via a zero receive timeout */
        (void)TimerTimeout(CLOCK_REALTIME, _NTO_TIMEOUT_RECEIVE, NULL, &zero, NULL);
        if (MsgReceivePulse(g_wd_chid, &pulse, sizeof(pulse), NULL) != 0) break;
        if (pulse.code == MF_WATCHDOG_PULSE_CODE) drained++;
    }
    return drained;
}

#endif /* __QNXNTO__ */
