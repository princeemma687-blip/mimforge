/*
 * main_controller_qnx.c - on-target entry point for the two-process
 * machine controller (QNX 8.0 build).
 *
 * !!! NOT COMPILED OR RUN YET !!! (No QNX SDP on the dev machine;
 * see platform_qnx.c.) Written against the documented QNX 8.0 /
 * POSIX API; guarded by __QNXNTO__.
 *
 * This is the controller half of the two-process design (the
 * standalone single-process demo remains main_qnx.c):
 *
 *   - It registers with the independent safety monitor over native
 *     message passing (transport_qnx.c) and may only move with the
 *     monitor's permission: MOTION_START before the run, heartbeat
 *     pulses during it, MOTION_END after it. If any monitor reply
 *     reports a latched stop, the controller stops its own machine
 *     immediately (tc_estop) - the monitor's word is final.
 *   - A heartbeat thread (SCHED_FIFO 51) pulses the monitor every
 *     100 ms; the control thread (SCHED_FIFO 50) owns the timing
 *     controller exactly as in main_qnx.c, and additionally feeds
 *     every loop iteration period into the shared rt_stats module -
 *     the deadline/jitter evidence printed at the end of the run.
 *   - A resource-manager thread serves /dev/mimforge (resmgr_qnx.c)
 *     so operators can set targets, read state and trigger a stop
 *     with devctl(). A devctl stop request stops the local machine
 *     AND notifies the monitor (MF_MSG_ESTOP), so both halves of the
 *     system latch together.
 *   - The simulated gate input is the QEMU stand-in from main_qnx.c
 *     (test T5.2); on real hardware it is the board input.
 *
 * Usage on target:  mimforge_machine_controller_qnx <period_seconds>
 *                   [speed_um_s]
 * Start mimforge_safety_monitor_qnx first.
 */
#ifdef __QNXNTO__

#include <pthread.h>
#include <sched.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "mimforge_devctl.h"
#include "platform.h"
#include "resmgr.h"
#include "rt_services.h"
#include "rt_stats.h"
#include "safety_protocol.h"
#include "timing_controller.h"
#include "transport.h"

#define HEARTBEAT_INTERVAL_MS 100u
#define LOOP_PERIOD_NS 1000000ULL    /* 1 ms control cadence */
#define LOOP_DEADLINE_NS 2000000ULL  /* stats deadline: 2 ms  */

static tc_t g_tc;
static tp_client_t *g_mon = NULL;
static mf_devctl_ctx_t g_devctl;
static volatile int g_gate_level = 0;
static volatile bool g_monitor_stopped = false;
static double g_sim_half_period_s = 1.0; /* half the simulated gate period (2 s default) */
static uint32_t g_seq = 0;

static mf_msg_t make_msg(uint32_t type) {
    mf_msg_t m;
    memset(&m, 0, sizeof(m));
    m.version = MF_PROTOCOL_VERSION;
    m.type = type;
    m.seq = g_seq++;
    return m;
}

static void note_reply(const mf_reply_t *r) {
    if (r->state == MF_MON_STOPPED) g_monitor_stopped = true;
}

/* --- resource manager thread -------------------------------------- */
static void *resmgr_thread(void *unused) {
    (void)unused;
    (void)mf_resmgr_run(&g_devctl);
    return NULL;
}

/* --- heartbeat thread ---------------------------------------------- */
static void *heartbeat_thread(void *unused) {
    (void)unused;
    const struct timespec step = {0, HEARTBEAT_INTERVAL_MS * 1000000L};
    while (tc_state(&g_tc) != TC_STATE_COMPLETE &&
           tc_state(&g_tc) != TC_STATE_FAULT &&
           tc_state(&g_tc) != TC_STATE_ESTOP) {
        mf_msg_t hb = make_msg(MF_MSG_HEARTBEAT);
        (void)tp_client_pulse(g_mon, &hb);
        nanosleep(&step, NULL);
    }
    return NULL;
}

/* --- simulated gate (QEMU test T5.2; board input on hardware) ------ */
static void *gate_sim_thread(void *unused) {
    (void)unused;
    struct timespec ts;
    ts.tv_sec = (time_t)g_sim_half_period_s;
    ts.tv_nsec = (long)((g_sim_half_period_s - (double)ts.tv_sec) * 1e9);
    for (;;) {
        nanosleep(&ts, NULL);
        g_gate_level = !g_gate_level;
    }
    return NULL;
}

/* --- control thread -------------------------------------------------- */
static rt_stats_t g_loop_stats;

static dm_t g_degraded;
static volatile int32_t g_effective_cap_um_s = MF_DEFAULT_SPEED_CAP_UM_S;

static void *control_thread(void *unused) {
    (void)unused;
    int last_level = g_gate_level;
    const struct timespec step = {0, (long)LOOP_PERIOD_NS};
    uint64_t last_iter_ns = plat_now_ns();

    while (tc_state(&g_tc) != TC_STATE_COMPLETE &&
           tc_state(&g_tc) != TC_STATE_FAULT &&
           tc_state(&g_tc) != TC_STATE_ESTOP) {
        uint64_t now = plat_now_ns();
        uint64_t period_ns = now - last_iter_ns;
        rt_stats_add(&g_loop_stats, period_ns);
        last_iter_ns = now;
        /* Degraded mode: sustained deadline misses step the
         * commanded speed cap down (safety-visible in the log and
         * trace); recovery steps it back up. The monitor envelope
         * applies on top of this cap. */
        g_effective_cap_um_s =
            dm_on_iteration(&g_degraded, period_ns > LOOP_DEADLINE_NS);

        tc_kick(&g_tc);
        tc_poll(&g_tc);

        /* Publish state for /dev/mimforge readers. */
        mf_devctl_ctx_set_owner_state(&g_devctl, (uint32_t)tc_state(&g_tc),
                                      g_monitor_stopped, 0);

        /* Operator stop via devctl: stop locally AND latch the
         * monitor, so the whole system stops together. */
        if (mf_devctl_ctx_take_stop_request(&g_devctl)) {
            mf_msg_t stop = make_msg(MF_MSG_ESTOP);
            mf_reply_t r;
            if (tp_client_send(g_mon, &stop, &r) == 0) note_reply(&r);
            tc_estop(&g_tc);
        }

        /* The monitor's latch is final: if it stopped, we stop. */
        if (g_monitor_stopped) tc_estop(&g_tc);

        int level = g_gate_level;
        if (level != last_level) {
            if (level == 1) tc_on_sensor_edge(&g_tc);
            last_level = level;
        }
        nanosleep(&step, NULL);
    }
    return NULL;
}

static pthread_t start_thread(void *(*fn)(void *), int priority) {
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setschedpolicy(&attr, SCHED_FIFO);
    struct sched_param sp;
    sp.sched_priority = priority;
    pthread_attr_setschedparam(&attr, &sp);
    pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
    pthread_t thr;
    pthread_create(&thr, &attr, fn, NULL);
    pthread_attr_destroy(&attr);
    return thr;
}

int main(int argc, char **argv) {
    int32_t speed_um_s = 150000;
    if (argc > 1) g_sim_half_period_s = atof(argv[1]) / 2.0;
    if (argc > 2) speed_um_s = (int32_t)atol(argv[2]);

    /* 0. Real-time setup: join the control APS partition and set
     * the system tick to the 1 ms control period (ClockPeriod), so
     * the control cadence is tick-aligned rather than approximated. */
    (void)plat_aps_join_control();
    (void)plat_set_tick_ns(LOOP_PERIOD_NS);
    dm_init(&g_degraded, MF_DEFAULT_SPEED_CAP_UM_S);
    g_effective_cap_um_s = dm_cap(&g_degraded);

    /* 1. Register with the independent safety monitor. */
    g_mon = tp_client_connect("mimforge_monitor");
    if (g_mon == NULL) {
        fprintf(stderr, "controller: safety monitor not reachable - "
                        "refusing to run unsupervised\n");
        return 1;
    }
    mf_reply_t reply;
    mf_msg_t hello = make_msg(MF_MSG_HELLO);
    hello.arg_u32 = HEARTBEAT_INTERVAL_MS;
    if (tp_client_send(g_mon, &hello, &reply) != 0 ||
        reply.status != MF_REPLY_OK) {
        fprintf(stderr, "controller: monitor refused registration\n");
        return 1;
    }
    note_reply(&reply);

    /* 2. Controller + /dev/mimforge. */
    tc_config_t cfg;
    memset(&cfg, 0, sizeof(cfg));
    cfg.target_cycles = 20;
    cfg.edges_per_cycle = 2;
    cfg.min_edge_interval_ns = 100000000ULL;
    cfg.watchdog_timeout_ns = 5000000000ULL;
    cfg.kick_deadline_ns = 500000000ULL;
    if (tc_init(&g_tc, &cfg) != TC_OK) {
        fprintf(stderr, "controller init failed\n");
        return 1;
    }
    mf_devctl_ctx_init(&g_devctl, MF_DEFAULT_SPEED_CAP_UM_S);
    rt_stats_init(&g_loop_stats, LOOP_DEADLINE_NS);

    pthread_t rm_thr = start_thread(resmgr_thread, 40);
    (void)rm_thr; /* serves until the process exits */
    pthread_t gate_thr = start_thread(gate_sim_thread, 45);
    (void)gate_thr;

    tc_arm(&g_tc);

    /* 3. Ask the monitor's permission to move, at or below the
     * degraded-mode cap. */
    if (speed_um_s > g_effective_cap_um_s) speed_um_s = g_effective_cap_um_s;
    mf_msg_t start = make_msg(MF_MSG_MOTION_START);
    start.arg_speed_um_s = speed_um_s;
    start.arg_position_um = 120000;
    if (tp_client_send(g_mon, &start, &reply) != 0 ||
        reply.status != MF_REPLY_OK) {
        fprintf(stderr, "controller: monitor refused motion (%s)\n",
                mf_reply_status_name(reply.status));
        return 2;
    }
    note_reply(&reply);

    pthread_t hb_thr = start_thread(heartbeat_thread, 51);
    pthread_t ctl_thr = start_thread(control_thread, 50);

    /* All privileged setup is done (threads created at FIFO
     * priorities, resmgr attached, monitor registered): drop the
     * abilities the running controller no longer needs. */
    (void)plat_drop_privileges();

    tc_release(&g_tc);
    pthread_join(ctl_thr, NULL);
    pthread_join(hb_thr, NULL);

    /* 4. Report the end of the motion to the monitor. */
    mf_msg_t end = make_msg(MF_MSG_MOTION_END);
    end.arg_position_um = 120000;
    if (tp_client_send(g_mon, &end, &reply) == 0) note_reply(&reply);

    /* 5. Results + real-time evidence. */
    tc_result_t r;
    tc_get_result(&g_tc, &r);
    printf("state=%s fault=%s cycles=%u edges=%u rejected=%u\n",
           tc_state_name(tc_state(&g_tc)), tc_fault_name(tc_fault(&g_tc)),
           (unsigned)r.cycles_completed, (unsigned)r.edges_accepted,
           (unsigned)r.edges_rejected);
    printf("elapsed=%.4f s  mean period=%.6f s  jitter=%.6f s\n",
           (double)r.elapsed_ns / 1e9, r.mean_period_s, r.jitter_s);
    printf("control loop: %u iterations, period mean %.3f ms, "
           "worst %.3f ms, jitter %.3f ms, deadline (2 ms) misses %u, "
           "worst lateness %.3f ms\n",
           (unsigned)rt_stats_count(&g_loop_stats),
           rt_stats_mean_ns(&g_loop_stats) / 1e6,
           (double)rt_stats_max_ns(&g_loop_stats) / 1e6,
           rt_stats_jitter_ns(&g_loop_stats) / 1e6,
           (unsigned)rt_stats_deadline_misses(&g_loop_stats),
           (double)rt_stats_worst_lateness_ns(&g_loop_stats) / 1e6);

    tp_client_close(g_mon);
    return (tc_state(&g_tc) == TC_STATE_COMPLETE) ? 0 : 2;
}

#endif /* __QNXNTO__ */
