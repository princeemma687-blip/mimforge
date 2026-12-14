/*
 * test_safety.c - host test harness for the two-process safety
 * architecture: safety monitor core, rt_stats, the /dev/mimforge
 * devctl protocol, and multi-process fault injection over the host
 * transport.
 *
 * Parts 1-3 are unit/protocol tests (the monitor core takes its time
 * as a parameter, so they are exact). Part 4 forks REAL processes -
 * a monitor process and controller processes - over the host socket
 * transport and injects the three faults the design exists for:
 *
 *   (a) the controller process is SIGKILLed mid-motion;
 *   (b) a motion command outside the envelope is sent;
 *   (c) the controller's heartbeats stall while it stays connected.
 *
 * In every case the independent monitor must catch it and latch the
 * stop, with the reason on record. All values here are generic
 * machine-control values - no machine- or practical-specific data.
 */
#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <math.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "mimforge_devctl.h"
#include "monitor_process.h"
#include "platform.h"
#include "platform_host.h"
#include "rt_stats.h"
#include "safety_monitor.h"
#include "timing_controller.h"
#include "transport.h"

static int g_checks = 0;
static int g_failures = 0;

#define CHECK(cond, ...)                       \
    do {                                       \
        g_checks++;                            \
        if (!(cond)) {                         \
            g_failures++;                      \
            printf("  FAIL: ");                \
            printf(__VA_ARGS__);               \
            printf("\n");                      \
        }                                      \
    } while (0)

#define CAP MF_DEFAULT_SPEED_CAP_UM_S
#define MS(x) ((uint64_t)(x) * 1000000ULL)

static mf_msg_t msg(uint32_t type) {
    mf_msg_t m;
    memset(&m, 0, sizeof(m));
    m.version = MF_PROTOCOL_VERSION;
    m.type = type;
    return m;
}

static uint64_t realtime_now(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static void sleep_ms(long ms) {
    struct timespec ts = {ms / 1000, (ms % 1000) * 1000000L};
    nanosleep(&ts, NULL);
}

/* ================================================================== */
/* Part 1: safety monitor core (unit, exact virtual times)            */
/* ================================================================== */
static void test_monitor_core(void) {
    printf("[S1] Safety monitor core: registration, envelope, latch\n");
    const uint64_t t0 = 1000000000ULL;
    sm_t sm;
    mf_reply_t r;
    mf_msg_t m;

    sm_init(&sm, CAP, 0);
    CHECK(sm.state == MF_MON_NO_CONTROLLER, "init: no controller");
    CHECK(!sm_is_stopped(&sm), "init: not stopped");
    CHECK(sm.cap_um_s == CAP, "init: cap stored");

    m = msg(MF_MSG_QUERY_STATE);
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_OK, "query before hello answered");
    CHECK(r.state == MF_MON_NO_CONTROLLER, "query shows no controller");

    m = msg(MF_MSG_MOTION_START);
    m.arg_speed_um_s = 100000;
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_ERR_STATE, "motion before hello refused");
    CHECK(!sm_is_stopped(&sm), "refusal before hello does not latch");

    m = msg(MF_MSG_HELLO);
    m.arg_u32 = 100;
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_OK, "hello accepted");
    CHECK(r.state == MF_MON_READY, "ready after hello");
    CHECK(sm.heartbeat_deadline_ns == MS(300),
          "deadline defaults to 3x interval");

    m = msg(MF_MSG_MOTION_START);
    m.arg_speed_um_s = CAP; /* exactly at the cap: allowed */
    m.arg_position_um = 120000;
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_OK, "motion at exactly the cap allowed");
    CHECK(r.state == MF_MON_MOVING, "moving after start");

    sm_handle(&sm, &m, &r, t0); /* second start while moving */
    CHECK(r.status == MF_REPLY_ERR_STATE, "second start refused");
    CHECK(!sm_is_stopped(&sm), "second start does not latch");

    m = msg(MF_MSG_MOTION_END);
    m.arg_position_um = 120000;
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_OK, "motion end accepted");
    CHECK(r.state == MF_MON_READY, "ready after end");
    CHECK(sm.motions_completed == 1, "one motion completed");
    CHECK(r.position_um == 120000, "final position reported");

    /* Out-of-envelope: rejected AND latched. */
    m = msg(MF_MSG_MOTION_START);
    m.arg_speed_um_s = CAP + 1;
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_ERR_ENVELOPE, "over-cap start rejected");
    CHECK(sm_is_stopped(&sm), "over-cap start latches the stop");
    CHECK(sm.stop_reason == MF_STOP_ENVELOPE, "reason: envelope");

    m = msg(MF_MSG_MOTION_START);
    m.arg_speed_um_s = 1000;
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_ERR_STOPPED, "motion refused while latched");

    m = msg(MF_MSG_QUERY_STATE);
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_OK, "query answered while latched");
    CHECK(r.state == MF_MON_STOPPED && r.stop_reason == MF_STOP_ENVELOPE,
          "query shows the latch and its reason");

    m = msg(MF_MSG_RESET);
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_OK, "deliberate reset accepted");
    CHECK(r.state == MF_MON_READY, "reset returns to ready (registered)");
    CHECK(sm.stop_reason == MF_STOP_NONE, "reason cleared by reset");

    sm_handle(&sm, &m, &r, t0); /* reset again: nothing latched */
    CHECK(r.status == MF_REPLY_ERR_STATE, "reset without a latch refused");

    /* Zero speed is outside the envelope too. */
    m = msg(MF_MSG_MOTION_START);
    m.arg_speed_um_s = 0;
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_ERR_ENVELOPE, "zero speed rejected");
    CHECK(sm_is_stopped(&sm), "zero speed latches");
    m = msg(MF_MSG_RESET);
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_OK, "reset after zero-speed latch");

    /* Protocol discipline. */
    m = msg(MF_MSG_HELLO);
    m.version = 99;
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_ERR_PROTOCOL, "bad version refused");
    m = msg(999);
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_ERR_PROTOCOL, "unknown type refused");

    /* Software stop from any client; first reason wins. */
    m = msg(MF_MSG_ESTOP);
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.status == MF_REPLY_OK, "software stop honoured");
    CHECK(sm_is_stopped(&sm) && sm.stop_reason == MF_STOP_SOFTWARE,
          "software stop latched");
    sm_latch_stop(&sm, MF_STOP_HARDWARE);
    CHECK(sm.stop_reason == MF_STOP_SOFTWARE, "first stop reason wins");
}

static void test_monitor_heartbeat(void) {
    printf("[S2] Safety monitor core: heartbeat supervision\n");
    const uint64_t t0 = 5000000000ULL;
    sm_t sm;
    mf_reply_t r;
    mf_msg_t m;

    /* Default deadline: 3x the declared 100 ms interval. The latch
     * applies mid-motion: start a motion first. */
    sm_init(&sm, CAP, 0);
    m = msg(MF_MSG_HELLO);
    m.arg_u32 = 100;
    sm_handle(&sm, &m, &r, t0);
    m = msg(MF_MSG_MOTION_START);
    m.arg_speed_um_s = 100000;
    m.arg_position_um = 120000;
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.state == MF_MON_MOVING, "moving before heartbeat checks");
    sm_check_heartbeat(&sm, t0 + MS(299));
    CHECK(!sm_is_stopped(&sm), "alive 1 ms before the deadline");
    m = msg(MF_MSG_HEARTBEAT);
    sm_handle(&sm, &m, &r, t0 + MS(299));
    sm_check_heartbeat(&sm, t0 + MS(598));
    CHECK(!sm_is_stopped(&sm), "heartbeat moved the deadline");
    sm_check_heartbeat(&sm, t0 + MS(600));
    CHECK(sm_is_stopped(&sm), "missed deadline latches the stop");
    CHECK(sm.stop_reason == MF_STOP_HEARTBEAT_LOST, "reason: heartbeat");

    /* Explicit deadline overrides the 3x rule. */
    sm_init(&sm, CAP, MS(1000));
    m = msg(MF_MSG_HELLO);
    m.arg_u32 = 100;
    sm_handle(&sm, &m, &r, t0);
    m = msg(MF_MSG_MOTION_START);
    m.arg_speed_um_s = 100000;
    m.arg_position_um = 120000;
    sm_handle(&sm, &m, &r, t0);
    sm_check_heartbeat(&sm, t0 + MS(500));
    CHECK(!sm_is_stopped(&sm), "explicit deadline: alive at 500 ms");
    sm_check_heartbeat(&sm, t0 + MS(1001));
    CHECK(sm_is_stopped(&sm), "explicit deadline: latched at 1001 ms");

    /* Idle exit: heartbeat loss with NO motion active (READY after
     * HELLO, or after a clean MOTION_END) deregisters without
     * latching - the run-13 respawn-loop guard. */
    sm_init(&sm, CAP, 0);
    m = msg(MF_MSG_HELLO);
    m.arg_u32 = 100;
    sm_handle(&sm, &m, &r, t0);
    sm_check_heartbeat(&sm, t0 + MS(10000));
    CHECK(!sm_is_stopped(&sm), "idle heartbeat loss does not latch");
    CHECK(sm.state == MF_MON_NO_CONTROLLER,
          "idle heartbeat loss deregisters");
    CHECK(!sm.registered, "idle heartbeat loss clears registration");

    /* Heartbeats from an unregistered sender do not supervise. */
    sm_init(&sm, CAP, 0);
    m = msg(MF_MSG_HEARTBEAT);
    sm_handle(&sm, &m, &r, t0);
    sm_check_heartbeat(&sm, t0 + MS(10000));
    CHECK(!sm_is_stopped(&sm), "no registration, no heartbeat latch");
}

static void test_monitor_client_lost(void) {
    printf("[S3] Safety monitor core: controller loss\n");
    const uint64_t t0 = 9000000000ULL;
    sm_t sm;
    mf_reply_t r;
    mf_msg_t m;

    /* Lost mid-motion: latched. */
    sm_init(&sm, CAP, 0);
    m = msg(MF_MSG_HELLO);
    m.arg_u32 = 100;
    sm_handle(&sm, &m, &r, t0);
    m = msg(MF_MSG_MOTION_START);
    m.arg_speed_um_s = 100000;
    sm_handle(&sm, &m, &r, t0);
    sm_on_client_lost(&sm);
    CHECK(sm_is_stopped(&sm), "loss mid-motion latches");
    CHECK(sm.stop_reason == MF_STOP_CONTROLLER_LOST, "reason: lost");
    m = msg(MF_MSG_RESET);
    sm_handle(&sm, &m, &r, t0);
    CHECK(r.state == MF_MON_NO_CONTROLLER,
          "reset after loss: no controller registered");

    /* Lost while ready: no latch - nothing was moving. */
    sm_init(&sm, CAP, 0);
    m = msg(MF_MSG_HELLO);
    m.arg_u32 = 100;
    sm_handle(&sm, &m, &r, t0);
    sm_on_client_lost(&sm);
    CHECK(!sm_is_stopped(&sm), "loss while ready does not latch");
    CHECK(sm.state == MF_MON_NO_CONTROLLER, "back to no-controller");

    /* Lost while already latched: original reason preserved. */
    sm_init(&sm, CAP, 0);
    m = msg(MF_MSG_HELLO);
    m.arg_u32 = 100;
    sm_handle(&sm, &m, &r, t0);
    m = msg(MF_MSG_MOTION_START);
    m.arg_speed_um_s = CAP + 1;
    sm_handle(&sm, &m, &r, t0);
    sm_on_client_lost(&sm);
    CHECK(sm.stop_reason == MF_STOP_ENVELOPE,
          "loss does not overwrite the latch reason");
}

/* ================================================================== */
/* Part 2: rt_stats                                                   */
/* ================================================================== */
static void test_rt_stats(void) {
    printf("[S4] rt_stats: deadline / jitter statistics\n");
    rt_stats_t s;
    rt_stats_init(&s, MS(101));
    CHECK(rt_stats_count(&s) == 0, "empty: count 0");
    CHECK(rt_stats_mean_ns(&s) == 0.0, "empty: mean 0");
    CHECK(rt_stats_jitter_ns(&s) == 0.0, "empty: jitter 0");
    CHECK(rt_stats_deadline_misses(&s) == 0, "empty: no misses");

    rt_stats_add(&s, MS(100));
    rt_stats_add(&s, MS(102));
    rt_stats_add(&s, MS(98));
    rt_stats_add(&s, MS(100));
    CHECK(rt_stats_count(&s) == 4, "count 4");
    CHECK(rt_stats_min_ns(&s) == MS(98), "min 98 ms");
    CHECK(rt_stats_max_ns(&s) == MS(102), "max 102 ms");
    CHECK(fabs(rt_stats_mean_ns(&s) - (double)MS(100)) < 0.5,
          "mean 100 ms");
    CHECK(fabs(rt_stats_jitter_ns(&s) - (double)MS(2)) < 0.5,
          "jitter 2 ms");
    CHECK(fabs(rt_stats_stddev_ns(&s) - 1414213.56) < 1.0,
          "stddev sqrt(2) ms: %.2f", rt_stats_stddev_ns(&s));
    CHECK(rt_stats_deadline_misses(&s) == 1, "one miss over 101 ms");
    CHECK(rt_stats_worst_lateness_ns(&s) == MS(1), "worst lateness 1 ms");

    rt_stats_init(&s, 0); /* no deadline accounting */
    rt_stats_add(&s, MS(5000));
    CHECK(rt_stats_deadline_misses(&s) == 0, "deadline off: no misses");

    rt_stats_init(&s, 0);
    for (int i = 0; i < 1100; i++) rt_stats_add(&s, 50);
    CHECK(rt_stats_count(&s) == 1100, "overflow: count keeps all");
    CHECK(s.stored == RT_STATS_MAX_SAMPLES, "overflow: stored capped");
    CHECK(rt_stats_min_ns(&s) == 50 && rt_stats_max_ns(&s) == 50,
          "overflow: min/max still global");
}

/* Cross-check rt_stats against the timing controller's own results,
 * fed from the same recorded periods. */
static uint64_t g_lcg = 0;
static double lcg_uniform(void) {
    g_lcg = g_lcg * 6364136223846793005ULL + 1442695040888963407ULL;
    return (double)(g_lcg >> 11) / (double)(1ULL << 53);
}

static void run_tc_and_compare(int64_t jitter_ns, const char *label) {
    tc_config_t cfg;
    memset(&cfg, 0, sizeof(cfg));
    cfg.target_cycles = 10;
    cfg.edges_per_cycle = 2;
    cfg.min_edge_interval_ns = MS(100);
    tc_t tc;
    CHECK(tc_init(&tc, &cfg) == TC_OK, "%s: tc init", label);
    plat_host_set_estop(false);
    plat_host_set_time_ns(1000000000ULL);
    tc_arm(&tc);
    tc_release(&tc);
    g_lcg = 777;
    for (int k = 0; k < 21; k++) {
        double t = 1.25 + (double)k * 1.0; /* 2.0 s period, 2 edges/cycle */
        int64_t j = 0;
        if (jitter_ns > 0)
            j = (int64_t)((lcg_uniform() * 2.0 - 1.0) * (double)jitter_ns);
        plat_host_set_time_ns((uint64_t)(t * 1e9) + (uint64_t)j);
        tc_on_sensor_edge(&tc);
    }
    CHECK(tc_state(&tc) == TC_STATE_COMPLETE, "%s: tc completes", label);

    tc_result_t tr;
    tc_get_result(&tc, &tr);
    rt_stats_t s;
    rt_stats_init(&s, MS(2500));
    for (uint32_t i = 0; i < tc.periods_count; i++)
        rt_stats_add(&s, tc.periods_ns[i]);
    CHECK(rt_stats_count(&s) == 10, "%s: 10 periods fed", label);
    CHECK(fabs(rt_stats_mean_ns(&s) - tr.mean_period_s * 1e9) < 0.5,
          "%s: rt mean matches tc mean", label);
    CHECK(fabs(rt_stats_jitter_ns(&s) - tr.jitter_s * 1e9) < 0.5,
          "%s: rt jitter matches tc jitter", label);
    CHECK(rt_stats_deadline_misses(&s) == 0, "%s: no misses", label);
    printf("    %s: mean %.6f s, jitter %.6f s (tc agrees)\n", label,
           rt_stats_mean_ns(&s) / 1e9, rt_stats_jitter_ns(&s) / 1e9);
}

static void test_rt_stats_vs_tc(void) {
    printf("[S5] rt_stats vs timing controller results\n");
    run_tc_and_compare(0, "clean 2 s cycles");
    run_tc_and_compare(1000000, "jittered 2 s cycles");
}

/* ================================================================== */
/* Part 3: /dev/mimforge devctl protocol                              */
/* ================================================================== */
static void test_devctl_protocol(void) {
    printf("[S6] devctl protocol handler core\n");
    mf_devctl_ctx_t ctx;
    mf_devctl_ctx_init(&ctx, CAP);
    mf_devctl_state_t st;
    mf_devctl_target_t tgt;

    CHECK(mf_devctl_handle(&ctx, MF_DCMD_GET_STATE, NULL, 0, &st,
                           sizeof(st)) == 0,
          "get state ok");
    CHECK(st.cap_um_s == CAP, "state reports the cap");
    CHECK(st.target_speed_um_s == 0, "no target yet");

    memset(&tgt, 0, sizeof(tgt));
    tgt.position_um = 120000;
    tgt.speed_um_s = 200000;
    CHECK(mf_devctl_handle(&ctx, MF_DCMD_SET_TARGET, &tgt, sizeof(tgt),
                           NULL, 0) == 0,
          "valid target accepted");
    CHECK(mf_devctl_handle(&ctx, MF_DCMD_GET_STATE, NULL, 0, &st,
                           sizeof(st)) == 0,
          "get state after set");
    CHECK(st.target_speed_um_s == 200000 && st.target_position_um == 120000,
          "target visible in state");

    tgt.speed_um_s = CAP + 1;
    CHECK(mf_devctl_handle(&ctx, MF_DCMD_SET_TARGET, &tgt, sizeof(tgt),
                           NULL, 0) == EINVAL,
          "over-cap target refused (EINVAL)");
    CHECK(mf_devctl_handle(&ctx, MF_DCMD_GET_STATE, NULL, 0, &st,
                           sizeof(st)) == 0,
          "get state after refusal");
    CHECK(st.target_speed_um_s == 200000, "refused target not stored");

    tgt.speed_um_s = 0;
    CHECK(mf_devctl_handle(&ctx, MF_DCMD_SET_TARGET, &tgt, sizeof(tgt),
                           NULL, 0) == EINVAL,
          "zero-speed target refused");
    CHECK(mf_devctl_handle(&ctx, MF_DCMD_SET_TARGET, &tgt,
                           sizeof(tgt) - 1, NULL, 0) == EINVAL,
          "short payload refused");
    CHECK(mf_devctl_handle(&ctx, MF_DCMD_GET_STATE, NULL, 0, &st,
                           sizeof(st) - 1) == EINVAL,
          "short output buffer refused");

    CHECK(mf_devctl_ctx_take_stop_request(&ctx) == false,
          "no stop requested yet");
    CHECK(mf_devctl_handle(&ctx, MF_DCMD_TRIGGER_STOP, NULL, 0, NULL,
                           0) == 0,
          "trigger stop accepted");
    CHECK(mf_devctl_ctx_take_stop_request(&ctx) == true,
          "stop request delivered to the owner");
    CHECK(mf_devctl_ctx_take_stop_request(&ctx) == false,
          "stop request delivered exactly once");

    mf_devctl_ctx_set_owner_state(&ctx, 3 /* RUNNING */, true,
                                  MF_STOP_ENVELOPE);
    CHECK(mf_devctl_handle(&ctx, MF_DCMD_GET_STATE, NULL, 0, &st,
                           sizeof(st)) == 0,
          "get state with owner snapshot");
    CHECK(st.owner_state == 3 && st.stop_latched == 1 &&
              st.stop_reason == MF_STOP_ENVELOPE,
          "owner snapshot reflected");

    CHECK(mf_devctl_handle(&ctx, 99, NULL, 0, NULL, 0) == ENOTTY,
          "unknown command: ENOTTY");
}

/* ================================================================== */
/* Part 4: multi-process fault injection (real processes, host IPC)   */
/* ================================================================== */
static void make_name(char *buf, size_t len, const char *tag) {
    snprintf(buf, len, "smtest-%ld-%s", (long)getpid(), tag);
}

static pid_t start_monitor(const char *name) {
    pid_t pid = fork();
    if (pid == 0) {
        int rc = monitor_process_run(name, realtime_now, CAP);
        _exit(rc);
    }
    return pid;
}

static void stop_monitor(pid_t pid) {
    kill(pid, SIGTERM);
    int status = 0;
    waitpid(pid, &status, 0);
    CHECK(WIFEXITED(status) && WEXITSTATUS(status) == 0,
          "monitor exits cleanly on SIGTERM");
}

static mf_reply_t send_or_fail(tp_client_t *cli, mf_msg_t *m,
                               const char *what) {
    mf_reply_t r;
    memset(&r, 0, sizeof(r));
    if (tp_client_send(cli, m, &r) != 0) {
        g_checks++;
        g_failures++;
        printf("  FAIL: transport error on %s\n", what);
    }
    return r;
}

static mf_reply_t query(tp_client_t *cli) {
    mf_msg_t m = msg(MF_MSG_QUERY_STATE);
    return send_or_fail(cli, &m, "QUERY_STATE");
}

static void child_hello_and_start(tp_client_t *cli, int fail_code) {
    mf_reply_t r;
    mf_msg_t hello = msg(MF_MSG_HELLO);
    hello.arg_u32 = 100;
    if (tp_client_send(cli, &hello, &r) != 0 ||
        r.status != MF_REPLY_OK)
        _exit(fail_code);
    mf_msg_t start = msg(MF_MSG_MOTION_START);
    start.arg_speed_um_s = 100000;
    start.arg_position_um = 120000;
    if (tp_client_send(cli, &start, &r) != 0 ||
        r.status != MF_REPLY_OK)
        _exit(fail_code + 1);
}

/* (a) The controller process is killed mid-motion. The monitor must
 * notice the loss and latch the stop with the reason on record. */
static void test_fault_controller_killed(void) {
    printf("[S7] Fault injection (a): controller killed mid-motion\n");
    char name[64];
    make_name(name, sizeof(name), "a");
    pid_t mon = start_monitor(name);

    pid_t ctl = fork();
    if (ctl == 0) {
        tp_client_t *cli = tp_client_connect(name);
        if (cli == NULL) _exit(10);
        child_hello_and_start(cli, 11);
        for (;;) { /* heartbeat at 50 ms, forever (until killed) */
            mf_msg_t hb = msg(MF_MSG_HEARTBEAT);
            (void)tp_client_pulse(cli, &hb);
            sleep_ms(50);
        }
    }

    sleep_ms(500);
    tp_client_t *op = tp_client_connect(name);
    CHECK(op != NULL, "operator connects alongside the controller");
    mf_reply_t r = query(op);
    CHECK(r.state == MF_MON_MOVING, "motion in progress before the kill");

    kill(ctl, SIGKILL);
    int status = 0;
    waitpid(ctl, &status, 0);
    CHECK(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL,
          "controller really was killed");
    sleep_ms(200); /* let the monitor process the disconnect */

    r = query(op);
    printf("    after kill: state %s, reason %s\n",
           mf_mon_state_name(r.state), mf_stop_reason_name(r.stop_reason));
    CHECK(r.state == MF_MON_STOPPED, "monitor latched the stop");
    CHECK(r.stop_reason == MF_STOP_CONTROLLER_LOST,
          "reason: controller lost");

    mf_msg_t reset = msg(MF_MSG_RESET);
    r = send_or_fail(op, &reset, "RESET");
    CHECK(r.status == MF_REPLY_OK, "operator reset accepted");
    r = query(op);
    CHECK(r.state == MF_MON_NO_CONTROLLER && r.stop_reason == MF_STOP_NONE,
          "reset clears the latch; no controller registered");

    tp_client_close(op);
    stop_monitor(mon);
}

/* (b) An out-of-envelope command across the real transport: rejected,
 * latched, and the system recovers only through a deliberate reset. */
static void test_fault_envelope_process(void) {
    printf("[S8] Fault injection (b): out-of-envelope command\n");
    char name[64];
    make_name(name, sizeof(name), "b");
    pid_t mon = start_monitor(name);

    tp_client_t *cli = tp_client_connect(name);
    CHECK(cli != NULL, "client connects");
    mf_reply_t r;
    mf_msg_t hello = msg(MF_MSG_HELLO);
    hello.arg_u32 = 100;
    r = send_or_fail(cli, &hello, "HELLO");
    CHECK(r.status == MF_REPLY_OK, "hello ok");

    mf_msg_t start = msg(MF_MSG_MOTION_START);
    start.arg_speed_um_s = CAP + 1;
    start.arg_position_um = 120000;
    r = send_or_fail(cli, &start, "MOTION_START over cap");
    printf("    over-cap start: %s, state %s, reason %s\n",
           mf_reply_status_name(r.status), mf_mon_state_name(r.state),
           mf_stop_reason_name(r.stop_reason));
    CHECK(r.status == MF_REPLY_ERR_ENVELOPE, "over-cap command rejected");
    r = query(cli);
    CHECK(r.state == MF_MON_STOPPED && r.stop_reason == MF_STOP_ENVELOPE,
          "stop latched with envelope reason");

    start.arg_speed_um_s = 1000;
    r = send_or_fail(cli, &start, "MOTION_START while latched");
    CHECK(r.status == MF_REPLY_ERR_STOPPED, "motion refused while latched");

    mf_msg_t reset = msg(MF_MSG_RESET);
    r = send_or_fail(cli, &reset, "RESET");
    CHECK(r.status == MF_REPLY_OK, "reset accepted");
    start.arg_speed_um_s = CAP;
    r = send_or_fail(cli, &start, "MOTION_START at cap after reset");
    CHECK(r.status == MF_REPLY_OK, "motion at the cap works after reset");
    mf_msg_t end = msg(MF_MSG_MOTION_END);
    end.arg_position_um = 120000;
    r = send_or_fail(cli, &end, "MOTION_END");
    CHECK(r.status == MF_REPLY_OK, "motion end ok");

    tp_client_close(cli);
    stop_monitor(mon);
}

/* (c) The controller stays connected but its heartbeats stall. The
 * monitor must latch the stop on its own at the deadline. */
static void test_fault_heartbeat_stall(void) {
    printf("[S9] Fault injection (c): heartbeat stall\n");
    char name[64];
    make_name(name, sizeof(name), "c");
    pid_t mon = start_monitor(name);

    pid_t ctl = fork();
    if (ctl == 0) {
        tp_client_t *cli = tp_client_connect(name);
        if (cli == NULL) _exit(10);
        child_hello_and_start(cli, 11);
        for (int i = 0; i < 4; i++) { /* ~200 ms of heartbeats */
            mf_msg_t hb = msg(MF_MSG_HEARTBEAT);
            (void)tp_client_pulse(cli, &hb);
            sleep_ms(50);
        }
        sleep_ms(3000); /* stall: connected, silent */
        tp_client_close(cli);
        _exit(0);
    }

    sleep_ms(1200); /* deadline is 300 ms after the last heartbeat */
    tp_client_t *op = tp_client_connect(name);
    CHECK(op != NULL, "operator connects during the stall");
    mf_reply_t r = query(op);
    printf("    during stall: state %s, reason %s\n",
           mf_mon_state_name(r.state), mf_stop_reason_name(r.stop_reason));
    CHECK(r.state == MF_MON_STOPPED, "monitor latched on its own");
    CHECK(r.stop_reason == MF_STOP_HEARTBEAT_LOST, "reason: heartbeat lost");

    mf_msg_t reset = msg(MF_MSG_RESET);
    r = send_or_fail(op, &reset, "RESET");
    CHECK(r.status == MF_REPLY_OK, "operator reset accepted");

    tp_client_close(op);
    int status = 0;
    waitpid(ctl, &status, 0);
    CHECK(WIFEXITED(status) && WEXITSTATUS(status) == 0,
          "stalling controller exited on its own schedule");
    stop_monitor(mon);
}

/* Clean end-to-end session across processes (the no-fault control). */
static void test_process_clean_session(void) {
    printf("[S10] Two processes: clean session end to end\n");
    char name[64];
    make_name(name, sizeof(name), "d");
    pid_t mon = start_monitor(name);

    tp_client_t *cli = tp_client_connect(name);
    CHECK(cli != NULL, "client connects");
    mf_reply_t r;
    mf_msg_t hello = msg(MF_MSG_HELLO);
    hello.arg_u32 = 100;
    r = send_or_fail(cli, &hello, "HELLO");
    CHECK(r.status == MF_REPLY_OK && r.state == MF_MON_READY, "registered");

    mf_msg_t start = msg(MF_MSG_MOTION_START);
    start.arg_speed_um_s = 150000;
    start.arg_position_um = 120000;
    r = send_or_fail(cli, &start, "MOTION_START");
    CHECK(r.status == MF_REPLY_OK && r.state == MF_MON_MOVING, "moving");

    mf_msg_t end = msg(MF_MSG_MOTION_END);
    end.arg_position_um = 120000;
    r = send_or_fail(cli, &end, "MOTION_END");
    CHECK(r.status == MF_REPLY_OK && r.state == MF_MON_READY, "completed");
    CHECK(r.position_um == 120000, "final position reported");

    tp_client_close(cli); /* clean disconnect while READY */
    sleep_ms(200);
    tp_client_t *op = tp_client_connect(name);
    CHECK(op != NULL, "operator connects after disconnect");
    r = query(op);
    CHECK(r.state == MF_MON_NO_CONTROLLER && r.stop_reason == MF_STOP_NONE,
          "clean disconnect: no latch, back to no-controller");
    tp_client_close(op);
    stop_monitor(mon);
}

int main(void) {
    printf("Mimforge two-process safety architecture - host test harness\n");
    printf("(host build; monitor + controller are real processes over a\n");
    printf(" socket transport - the QNX build uses native message passing)\n\n");
    test_monitor_core();
    test_monitor_heartbeat();
    test_monitor_client_lost();
    test_rt_stats();
    test_rt_stats_vs_tc();
    test_devctl_protocol();
    test_fault_controller_killed();
    test_fault_envelope_process();
    test_fault_heartbeat_stall();
    test_process_clean_session();
    printf("\n%d checks, %d failures\n", g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
