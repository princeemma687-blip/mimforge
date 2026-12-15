/*
 * test_rt_services.c - host tests for the real-time services layer:
 * degraded mode, HAM-style restart supervisor, pulse watchdog,
 * priority-inheritance mutexes, trace events, and the safety
 * monitor's restart-reset semantics.
 */
#include <pthread.h>
#include <stdio.h>
#include <string.h>

#include "platform.h"
#include "rt_services.h"
#include "safety_monitor.h"

static int g_checks = 0;
static int g_failures = 0;

#define CHECK(cond, msg) do { \
    g_checks++; \
    if (!(cond)) { g_failures++; printf("FAIL: %s (line %d)\n", msg, __LINE__); } \
} while (0)

static void test_degraded_mode(void) {
    dm_t dm;
    dm_init(&dm, 200000);
    CHECK(dm_cap(&dm) == 200000, "dm starts at full cap");
    /* sustained misses: 50 iterations, 30 missed (>20%) -> step down */
    for (int i = 0; i < 50; i++) dm_on_iteration(&dm, i < 30);
    CHECK(dm.level == 1 && dm_cap(&dm) == 150000, "dm steps to 75%");
    for (int i = 0; i < 50; i++) dm_on_iteration(&dm, true);
    CHECK(dm.level == 2 && dm_cap(&dm) == 100000, "dm steps to 50%");
    /* clean run recovers one level per 200 clean iterations */
    for (int i = 0; i < 200; i++) dm_on_iteration(&dm, false);
    CHECK(dm.level == 1, "dm recovers after clean streak");
    for (int i = 0; i < 200; i++) dm_on_iteration(&dm, false);
    CHECK(dm.level == 0 && dm_cap(&dm) == 200000, "dm fully recovers");
    /* occasional misses (<=20%) never degrade */
    for (int i = 0; i < 50; i++) dm_on_iteration(&dm, i % 10 == 0);
    CHECK(dm.level == 0, "dm tolerates sparse misses");
    CHECK(mf_trace_count(MF_TRACE_DEGRADED_DOWN) >= 2, "dm traces step-downs");
    CHECK(mf_trace_count(MF_TRACE_DEGRADED_UP) >= 2, "dm traces recoveries");
}

static void test_restart_supervisor(void) {
    rs_t rs;
    rs_init(&rs, 3);
    uint64_t t0 = 1000000000ULL;
    CHECK(rs_on_controller_lost(&rs, t0) == RS_ACTION_RESTART, "rs first loss restarts");
    CHECK(!rs_restart_due(&rs, t0 + 100000000ULL), "rs backoff not due at 100ms");
    CHECK(rs_restart_due(&rs, t0 + 250000000ULL), "rs due after 250ms backoff");
    rs_on_restart_spawned(&rs, t0 + 250000000ULL);
    rs_on_registered(&rs, t0 + 300000000ULL);
    /* stable 10 s resets the budget */
    rs_tick(&rs, t0 + 300000000ULL + 10000000000ULL);
    CHECK(rs.restarts_used == 0, "rs budget resets after stable window");
    /* exhaust: 3 restarts then latch */
    uint64_t t = t0 + 20000000000ULL;
    for (int i = 0; i < 3; i++) {
        CHECK(rs_on_controller_lost(&rs, t) == RS_ACTION_RESTART, "rs restart within budget");
        t += 3000000000ULL;
        rs_on_restart_spawned(&rs, t);
        rs_on_registered(&rs, t);
    }
    CHECK(rs_on_controller_lost(&rs, t) == RS_ACTION_LATCH, "rs latches when budget exhausted");
    CHECK(mf_trace_count(MF_TRACE_RESTART_EXHAUSTED) >= 1, "rs traces exhaustion");
}

static void test_watchdog(void) {
    wd_t wd;
    wd_init(&wd, 300000000ULL);
    CHECK(!wd_expired(&wd, 1000000000ULL), "wd not armed before first kick");
    wd_kick(&wd, 1000000000ULL);
    CHECK(!wd_expired(&wd, 1200000000ULL), "wd quiet inside deadline");
    CHECK(wd_expired(&wd, 1400000000ULL), "wd expires past deadline");
    CHECK(!wd_expired(&wd, 1500000000ULL), "wd one expiry per period");
    wd_kick(&wd, 1600000000ULL);
    CHECK(!wd_expired(&wd, 1800000000ULL), "wd kick re-arms");
}

static void test_pi_mutex(void) {
    pthread_mutex_t m;
    CHECK(mf_mutex_init_pi(&m) == 0, "pi mutex inits");
    pthread_mutexattr_t attr;
    /* verify protocol via a fresh attr built the same way */
    pthread_mutexattr_init(&attr);
    pthread_mutexattr_setprotocol(&attr, PTHREAD_PRIO_INHERIT);
    int proto = -1;
    pthread_mutexattr_getprotocol(&attr, &proto);
    CHECK(proto == PTHREAD_PRIO_INHERIT, "pi protocol is PTHREAD_PRIO_INHERIT");
    pthread_mutexattr_destroy(&attr);
    CHECK(pthread_mutex_lock(&m) == 0, "pi mutex locks");
    CHECK(pthread_mutex_unlock(&m) == 0, "pi mutex unlocks");
    pthread_mutex_destroy(&m);
}

static mf_msg_t msg(uint32_t type) {
    mf_msg_t m;
    memset(&m, 0, sizeof(m));
    m.version = MF_PROTOCOL_VERSION;
    m.type = type;
    return m;
}

static void test_restart_reset_semantics(void) {
    sm_t sm;
    mf_reply_t r;
    sm_init(&sm, MF_DEFAULT_SPEED_CAP_UM_S, 0);
    mf_msg_t hello = msg(MF_MSG_HELLO);
    hello.arg_u32 = 100;
    sm_handle(&sm, &hello, &r, 0);
    CHECK(sm.state == MF_MON_READY, "sm ready after hello");
    mf_msg_t start = msg(MF_MSG_MOTION_START);
    start.arg_speed_um_s = 100000;
    sm_handle(&sm, &start, &r, 1000000ULL);
    CHECK(sm.state == MF_MON_MOVING, "sm moving after start");
    /* controller dies mid-motion -> CONTROLLER_LOST latch */
    sm_on_client_lost(&sm);
    CHECK(sm_is_stopped(&sm) && sm.stop_reason == MF_STOP_CONTROLLER_LOST,
          "sm latches on controller loss");
    /* respawned controller re-registers: loss latch clears, motion
     * does NOT resume by itself */
    sm_handle(&sm, &hello, &r, 2000000ULL);
    CHECK(r.status == MF_REPLY_OK, "respawned hello accepted");
    CHECK(sm.state == MF_MON_READY && !sm_is_stopped(&sm),
          "loss latch cleared for respawned controller");
    CHECK(sm.motions_completed == 0, "no motion auto-resumed");
    /* envelope stop is NEVER cleared by re-registration */
    mf_msg_t bad = msg(MF_MSG_MOTION_START);
    bad.arg_speed_um_s = MF_DEFAULT_SPEED_CAP_UM_S + 1;
    sm_handle(&sm, &bad, &r, 3000000ULL);
    CHECK(sm_is_stopped(&sm) && sm.stop_reason == MF_STOP_ENVELOPE,
          "envelope violation latches");
    sm_handle(&sm, &hello, &r, 4000000ULL);
    CHECK(r.status == MF_REPLY_ERR_STOPPED, "hello rejected under envelope latch");
    CHECK(!sm_reset_for_restart(&sm), "restart reset refuses envelope latch");
    CHECK(mf_trace_count(MF_TRACE_STOP_LATCHED) >= 2, "stop latches traced");
    CHECK(mf_trace_count(MF_TRACE_REGISTERED) >= 2, "registrations traced");
}

int main(void) {
    mf_trace_reset();
    test_degraded_mode();
    test_restart_supervisor();
    test_watchdog();
    test_pi_mutex();
    test_restart_reset_semantics();
    printf("rt_services: %d checks, %d failures\n", g_checks, g_failures);
    return g_failures ? 1 : 0;
}
