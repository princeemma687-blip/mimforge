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

    plat_log("safety_monitor: running (cap %d um/s)", (int)cap_um_s);
    while (!g_want_stop) {
        mf_msg_t msg;
        tp_sender_t sender = -1;
        tp_event_t ev = tp_server_recv(srv, &msg, &sender, 20);
        switch (ev) {
            case TP_EVENT_MESSAGE: {
                if (msg.type == MF_MSG_HELLO) controller_sender = sender;
                mf_reply_t reply;
                sm_handle(&sm, &msg, &reply, now_fn());
                if (msg.type != MF_MSG_HEARTBEAT)
                    (void)tp_server_reply(srv, sender, &reply);
                break;
            }
            case TP_EVENT_CLIENT_LOST:
                if (sender == controller_sender) {
                    sm_on_client_lost(&sm);
                    controller_sender = -1;
                }
                break;
            case TP_EVENT_TIMEOUT:
                sm_check_heartbeat(&sm, now_fn());
                if (plat_estop_requested())
                    sm_latch_stop(&sm, MF_STOP_HARDWARE);
                break;
            case TP_EVENT_CLIENT_JOINED:
            default:
                break;
        }
    }

    plat_log("safety_monitor: stopped by signal (state %s)",
             mf_mon_state_name(sm.state));
    tp_server_destroy(srv);
    return 0;
}
