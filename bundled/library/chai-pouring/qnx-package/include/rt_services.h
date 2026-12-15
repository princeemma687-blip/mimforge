/*
 * rt_services.h - real-time services shared by the Mimforge safety
 * monitor and machine controller.
 *
 * Everything here is portable C99/POSIX so the logic is host-tested
 * with exact virtual times, then run unchanged on QNX 8.0:
 *
 *   - Degraded mode (dm_*): sustained control-loop deadline misses
 *     step the commanded speed cap down (100% -> 75% -> 50% -> 25%);
 *     a sustained clean run steps it back up. Safety-visible: the
 *     controller only ever commands motion at or below the degraded
 *     cap, and the monitor's envelope still applies on top.
 *   - Restart supervisor (rs_*): HAM-style self-healing policy. When
 *     the controller is lost, the monitor may respawn it a bounded
 *     number of times with exponential backoff; exhausting the budget
 *     latches the safe stop. A restart never resumes motion by
 *     itself: the new controller must re-register (HELLO) and pass
 *     the monitor's envelope again before any motion.
 *   - Pulse watchdog (wd_*): deadline bookkeeping for the heartbeat
 *     supervision timer. On target the timer is a QNX timer_create()
 *     delivering SIGEV_PULSE events (platform_qnx.c); the expiry
 *     decision itself is this pure logic.
 *   - Priority-inheritance mutexes (mf_mutex_init_pi): shared
 *     controller/monitor state is guarded by PTHREAD_PRIO_INHERIT
 *     mutexes so a low-priority holder cannot indefinitely block the
 *     safety path (bounded priority inversion).
 *   - Trace events (mf_trace): state-transition instrumentation.
 *     Host: a ring buffer the tests can assert on. QNX target:
 *     TraceEvent() into the kernel tracelogger (platform_qnx.c).
 */
#ifndef MIMFORGE_RT_SERVICES_H
#define MIMFORGE_RT_SERVICES_H

#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>

/* ---- trace events -------------------------------------------------- */
enum {
    MF_TRACE_REGISTERED = 1,
    MF_TRACE_MOTION_START = 2,
    MF_TRACE_MOTION_END = 3,
    MF_TRACE_STOP_LATCHED = 4,
    MF_TRACE_HEARTBEAT_LOST = 5,
    MF_TRACE_RESTART_SCHEDULED = 6,
    MF_TRACE_RESTART_SPAWNED = 7,
    MF_TRACE_RESTART_EXHAUSTED = 8,
    MF_TRACE_DEGRADED_DOWN = 9,
    MF_TRACE_DEGRADED_UP = 10,
    MF_TRACE_APS_JOINED = 11,
    MF_TRACE_PRIVILEGE_DROPPED = 12,
    MF_TRACE_WATCHDOG_EXPIRED = 13,
    MF_TRACE_BUDGET_APPLIED = 14
};

void mf_trace(uint32_t event_id, uint32_t arg);
/* Host/test introspection (also compiled on target; cheap). */
uint32_t mf_trace_count(uint32_t event_id);
uint32_t mf_trace_last_arg(uint32_t event_id);
void mf_trace_reset(void);

/* ---- degraded mode ------------------------------------------------- */
typedef struct {
    int32_t base_cap_um_s;
    int level;            /* 0=100% 1=75% 2=50% 3=25% */
    uint32_t window_total;
    uint32_t window_misses;
    uint32_t clean_streak;
    uint64_t total_misses;
    uint64_t total_iters;
} dm_t;

void dm_init(dm_t *dm, int32_t base_cap_um_s);
/* Feed one control-loop iteration outcome. Returns the effective cap
 * after any level change. Sustained misses (>20% of a 50-iteration
 * window, or 10 consecutive) step the cap down; 200 consecutive
 * clean iterations step it back up. */
int32_t dm_on_iteration(dm_t *dm, bool deadline_missed);
int32_t dm_cap(const dm_t *dm);

/* ---- restart supervisor (HAM-style) -------------------------------- */
typedef enum {
    RS_ACTION_NONE = 0,
    RS_ACTION_RESTART = 1,  /* respawn after delay_ms */
    RS_ACTION_LATCH = 2     /* budget exhausted: latch safe stop */
} rs_action_t;

typedef struct {
    uint32_t max_restarts;      /* default 3 */
    uint32_t restarts_used;
    uint64_t stable_since_ns;   /* when the current controller registered */
    uint64_t stable_window_ns;  /* stable this long -> budget resets */
    uint64_t next_restart_ns;   /* earliest respawn time (backoff) */
    bool awaiting_reregister;
} rs_t;

void rs_init(rs_t *rs, uint32_t max_restarts);
/* Controller lost at now_ns. Decides restart vs latch and arms the
 * backoff (250 ms doubling, capped at 2 s). */
rs_action_t rs_on_controller_lost(rs_t *rs, uint64_t now_ns);
/* True when a scheduled restart's backoff has elapsed. */
bool rs_restart_due(const rs_t *rs, uint64_t now_ns);
void rs_on_restart_spawned(rs_t *rs, uint64_t now_ns);
/* New controller registered. If it then stays registered for the
 * stable window, the restart budget resets (checked in rs_tick). */
void rs_on_registered(rs_t *rs, uint64_t now_ns);
void rs_tick(rs_t *rs, uint64_t now_ns);

/* ---- pulse watchdog deadline logic --------------------------------- */
typedef struct {
    uint64_t deadline_ns;
    uint64_t last_kick_ns;
    bool armed;
    uint32_t expiries;
} wd_t;

void wd_init(wd_t *wd, uint64_t deadline_ns);
void wd_kick(wd_t *wd, uint64_t now_ns);
/* True (once per expiry) when the deadline has passed since the last
 * kick. Re-arms from now_ns so a persistently dead peer reports one
 * expiry per deadline period, not a flood. */
bool wd_expired(wd_t *wd, uint64_t now_ns);

/* ---- priority-inheritance mutexes ---------------------------------- */
/* Initialise *m as a PTHREAD_PRIO_INHERIT mutex (bounded priority
 * inversion on shared safety state). Returns 0 on success. */
int mf_mutex_init_pi(pthread_mutex_t *m);

#endif /* MIMFORGE_RT_SERVICES_H */
