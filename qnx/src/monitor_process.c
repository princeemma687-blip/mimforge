/*
 * monitor_process.c - the safety-monitor process loop (shared by the
 * host and QNX monitor programs; see monitor_process.h).
 *
 * Loop shape:
 *   - wait up to 20 ms for a transport event;
 *   - MESSAGE: hand it to the monitor core; the sender that sent
 *     HELLO is remembered as the registered controller, every other
 *     sender is an operator client. Reply to everything except
 *     HEARTBEAT (fire-and-forget by protocol design);
 *   - CLIENT_LOST for the controller's slot: the core latches the
 *     stop if a motion was active;
 *   - TIMEOUT: run the periodic supervision - heartbeat deadline and
 *     the hardware stop input.
 *
 * The 20 ms cadence is two orders of magnitude below the default
 * heartbeat deadline (300 ms), so supervision latency is bounded and
 * small on both platforms.
 */
#include "monitor_process.h"

#include <signal.h>
#include <stddef.h>

#include "platform.h"
#include "rt_services.h"
#include "safety_monitor.h"
#include "transport.h"

static volatile sig_atomic_t g_want_stop = 0;

static void on_stop_signal(int sig) {
    (void)sig;
    g_want_stop = 1;
}

int monitor_process_run(const char *transport_name,
                        uint64_t (*now_fn)(void), int32_t cap_um_s) {
    signal(SIGTERM, on_stop_signal);
    signal(SIGINT, on_stop_signal);

    tp_server_t *srv = tp_server_create(transport_name);
    if (srv == NULL) {
        plat_log("safety_monitor: cannot create transport '%s'",
                 transport_name);
        return 1;
    }

    sm_t sm;
    sm_init(&sm, cap_um_s, 0 /* deadline: 3x the declared interval */);
    tp_sender_t controller_sender = -1;

    /* HAM-style self-healing: bounded respawn with backoff. The
     * watchdog deadline logic (wd_*) is kicked by heartbeats; on
     * target a SIGEV_PULSE timer additionally triggers supervision
     * via plat_supervision_tick(). */
    rs_t rs;
    rs_init(&rs, 3);
    wd_t wd;
    wd_init(&wd, 300000000ULL); /* 300 ms default; refined at HELLO */

    plat_log("safety_monitor: running (cap %d um/s)", (int)cap_um_s);
    while (!g_want_stop) {
        mf_msg_t msg;
        tp_sender_t sender = -1;
        tp_event_t ev = tp_server_recv(srv, &msg, &sender, 20);
        uint64_t now = now_fn();
        switch (ev) {
            case TP_EVENT_MESSAGE: {
                if (msg.type == MF_MSG_HELLO) {
                    controller_sender = sender;
                    rs_on_registered(&rs, now);
                }
                if (msg.type == MF_MSG_HEARTBEAT) wd_kick(&wd, now);
                mf_reply_t reply;
                sm_handle(&sm, &msg, &reply, now);
                if (msg.type == MF_MSG_HELLO && sm.heartbeat_deadline_ns != 0)
                    wd.deadline_ns = sm.heartbeat_deadline_ns;
                if (msg.type != MF_MSG_HEARTBEAT)
                    (void)tp_server_reply(srv, sender, &reply);
                break;
            }
            case TP_EVENT_CLIENT_LOST:
                if (sender == controller_sender) {
                    sm_on_client_lost(&sm);
                    controller_sender = -1;
                    /* Self-healing decision: respawn (bounded) or
                     * keep the safe stop latched. */
                    if (rs_on_controller_lost(&rs, now) == RS_ACTION_LATCH) {
                        sm_latch_stop(&sm, MF_STOP_CONTROLLER_LOST);
                    }
                }
                break;
            case TP_EVENT_TIMEOUT:
                sm_check_heartbeat(&sm, now);
                if (sm_is_stopped(&sm) &&
                    sm.stop_reason == MF_STOP_HEARTBEAT_LOST &&
                    !rs.awaiting_reregister) {
                    /* stalled (not disconnected) controller: same
                     * bounded self-healing decision */
                    (void)rs_on_controller_lost(&rs, now);
                }
                if (wd_expired(&wd, now) && sm.registered) {
                    /* pulse-watchdog expiry agrees with the core's
                     * own deadline check; the core latch (above)
                     * is the authority, this is the trigger record */
                    plat_log("safety_monitor: watchdog pulse expiry #%u", wd.expiries);
                }
                if (plat_estop_requested())
                    sm_latch_stop(&sm, MF_STOP_HARDWARE);
                break;
            case TP_EVENT_CLIENT_JOINED:
            default:
                break;
        }
        /* Supervision triggers: timer pulses on target (0 on host,
         * where the 20 ms loop cadence is the trigger). */
        if (plat_supervision_tick() > 0)
            sm_check_heartbeat(&sm, now_fn());
        rs_tick(&rs, now_fn());
        if (rs_restart_due(&rs, now_fn())) {
            if (plat_spawn_controller() == 0) {
                rs_on_restart_spawned(&rs, now_fn());
            } else {
                sm_latch_stop(&sm, MF_STOP_CONTROLLER_LOST);
            }
        }
    }

    plat_log("safety_monitor: stopped by signal (state %s)",
             mf_mon_state_name(sm.state));
    tp_server_destroy(srv);
    return 0;
}
