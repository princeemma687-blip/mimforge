/*
 * rt_services.c - see rt_services.h. Pure logic + POSIX mutex setup;
 * the only platform call is plat_trace_event() (host ring buffer /
 * QNX TraceEvent).
 */
#include "rt_services.h"

#include <string.h>

#include "platform.h"

/* ---- trace --------------------------------------------------------- */
#define MF_TRACE_SLOTS 32
static uint32_t g_trace_counts[MF_TRACE_SLOTS];
static uint32_t g_trace_last[MF_TRACE_SLOTS];

void mf_trace(uint32_t event_id, uint32_t arg) {
    if (event_id < MF_TRACE_SLOTS) {
        g_trace_counts[event_id]++;
        g_trace_last[event_id] = arg;
    }
    plat_trace_event(event_id, arg);
}

uint32_t mf_trace_count(uint32_t event_id) {
    return event_id < MF_TRACE_SLOTS ? g_trace_counts[event_id] : 0;
}

uint32_t mf_trace_last_arg(uint32_t event_id) {
    return event_id < MF_TRACE_SLOTS ? g_trace_last[event_id] : 0;
}

void mf_trace_reset(void) {
    memset(g_trace_counts, 0, sizeof(g_trace_counts));
    memset(g_trace_last, 0, sizeof(g_trace_last));
}

/* ---- degraded mode ------------------------------------------------- */
static const int kCapPercent[4] = {100, 75, 50, 25};

void dm_init(dm_t *dm, int32_t base_cap_um_s) {
    memset(dm, 0, sizeof(*dm));
    dm->base_cap_um_s = base_cap_um_s;
    dm->level = 0;
}

int32_t dm_cap(const dm_t *dm) {
    return (int32_t)((int64_t)dm->base_cap_um_s * kCapPercent[dm->level] / 100);
}

int32_t dm_on_iteration(dm_t *dm, bool deadline_missed) {
    dm->total_iters++;
    if (deadline_missed) {
        dm->total_misses++;
        dm->clean_streak = 0;
    } else {
        dm->clean_streak++;
    }
    dm->window_total++;
    if (deadline_missed) dm->window_misses++;

    bool sustained = false;
    if (dm->window_total >= 50) {
        sustained = dm->window_misses * 5 > dm->window_total; /* >20% */
        dm->window_total = 0;
        dm->window_misses = 0;
    }
    if (sustained && dm->level < 3) {
        dm->level++;
        mf_trace(MF_TRACE_DEGRADED_DOWN, (uint32_t)dm->level);
        plat_log("degraded mode: deadline misses sustained, speed cap -> %d um/s (level %d)",
                 (int)dm_cap(dm), dm->level);
    } else if (!deadline_missed && dm->clean_streak >= 200 && dm->level > 0) {
        dm->level--;
        dm->clean_streak = 0;
        mf_trace(MF_TRACE_DEGRADED_UP, (uint32_t)dm->level);
        plat_log("degraded mode: clean run sustained, speed cap -> %d um/s (level %d)",
                 (int)dm_cap(dm), dm->level);
    }
    return dm_cap(dm);
}

/* ---- restart supervisor -------------------------------------------- */
void rs_init(rs_t *rs, uint32_t max_restarts) {
    memset(rs, 0, sizeof(*rs));
    rs->max_restarts = max_restarts ? max_restarts : 3;
    rs->stable_window_ns = 10000000000ULL; /* 10 s */
}

rs_action_t rs_on_controller_lost(rs_t *rs, uint64_t now_ns) {
    rs->stable_since_ns = 0;
    if (rs->restarts_used >= rs->max_restarts) {
        mf_trace(MF_TRACE_RESTART_EXHAUSTED, rs->restarts_used);
        plat_log("restart supervisor: budget exhausted (%u restarts), latching safe stop",
                 rs->restarts_used);
        return RS_ACTION_LATCH;
    }
    uint64_t backoff_ms = 250ULL << rs->restarts_used; /* 250, 500, 1000, ... */
    if (backoff_ms > 2000) backoff_ms = 2000;
    rs->next_restart_ns = now_ns + backoff_ms * 1000000ULL;
    rs->awaiting_reregister = true;
    mf_trace(MF_TRACE_RESTART_SCHEDULED, (uint32_t)backoff_ms);
    plat_log("restart supervisor: controller lost, restart %u/%u in %llu ms",
             rs->restarts_used + 1, rs->max_restarts,
             (unsigned long long)backoff_ms);
    return RS_ACTION_RESTART;
}

bool rs_restart_due(const rs_t *rs, uint64_t now_ns) {
    return rs->awaiting_reregister && rs->next_restart_ns != 0 &&
           now_ns >= rs->next_restart_ns;
}

void rs_on_restart_spawned(rs_t *rs, uint64_t now_ns) {
    (void)now_ns;
    rs->restarts_used++;
    rs->next_restart_ns = 0;
    mf_trace(MF_TRACE_RESTART_SPAWNED, rs->restarts_used);
}

void rs_on_registered(rs_t *rs, uint64_t now_ns) {
    rs->awaiting_reregister = false;
    rs->stable_since_ns = now_ns;
}

void rs_tick(rs_t *rs, uint64_t now_ns) {
    if (rs->stable_since_ns != 0 && rs->restarts_used > 0 &&
        now_ns - rs->stable_since_ns >= rs->stable_window_ns) {
        rs->restarts_used = 0;
        rs->stable_since_ns = now_ns;
        plat_log("restart supervisor: controller stable, restart budget reset");
    }
}

/* ---- pulse watchdog -------------------------------------------------- */
void wd_init(wd_t *wd, uint64_t deadline_ns) {
    memset(wd, 0, sizeof(*wd));
    wd->deadline_ns = deadline_ns;
}

void wd_kick(wd_t *wd, uint64_t now_ns) {
    wd->last_kick_ns = now_ns;
    wd->armed = true;
}

bool wd_expired(wd_t *wd, uint64_t now_ns) {
    if (!wd->armed || wd->deadline_ns == 0) return false;
    if (now_ns - wd->last_kick_ns <= wd->deadline_ns) return false;
    wd->expiries++;
    wd->last_kick_ns = now_ns; /* one expiry per period, not a flood */
    mf_trace(MF_TRACE_WATCHDOG_EXPIRED, wd->expiries);
    return true;
}

/* ---- priority-inheritance mutexes ------------------------------------ */
int mf_mutex_init_pi(pthread_mutex_t *m) {
    pthread_mutexattr_t attr;
    int rc = pthread_mutexattr_init(&attr);
    if (rc != 0) return rc;
    rc = pthread_mutexattr_setprotocol(&attr, PTHREAD_PRIO_INHERIT);
    if (rc == 0) rc = pthread_mutex_init(m, &attr);
    pthread_mutexattr_destroy(&attr);
    return rc;
}
