/*
 * main_monitor_qnx.c - on-target entry point for the independent
 * safety-monitor process (QNX 8.0 build).
 *
 * !!! NOT COMPILED OR RUN YET !!! (No QNX SDP on the dev machine;
 * see platform_qnx.c.) Guarded by __QNXNTO__.
 *
 * The monitor is a separate process from the controller - the
 * microkernel architecture is the point: the safety authority does
 * not share an address space, a scheduler queue slot, or a fate with
 * the thing it supervises. It runs at SCHED_FIFO priority 60,
 * strictly above the controller's control thread (50), so its
 * supervision can preempt the controller at any moment.
 *
 * All logic lives in the shared monitor loop (monitor_process.c) and
 * core (safety_monitor.c), host-proven by the safety test suite;
 * this file only sets the scheduling policy and starts the loop
 * with the target transport (transport_qnx.c) and the PAL clock.
 *
 * Usage on target:  mimforge_safety_monitor_qnx [cap_um_s]
 */
#ifdef __QNXNTO__

#include <sched.h>
#include <stdlib.h>

#include "monitor_process.h"
#include "platform.h"
#include "safety_protocol.h"

int main(int argc, char **argv) {
    int32_t cap = (argc > 1) ? (int32_t)atol(argv[1])
                             : MF_DEFAULT_SPEED_CAP_UM_S;

    /* Safety authority preempts everything it supervises. */
    struct sched_param sp;
    sp.sched_priority = 60;
    if (sched_setscheduler(0, SCHED_FIFO, &sp) != 0) {
        plat_log("safety_monitor: WARNING - could not set SCHED_FIFO "
                 "priority 60; continuing at inherited priority");
    }

    /* CPU budget: safety 20% (APS partition on QNX 7.1 and earlier;
     * SCHED_SPORADIC budget on QNX 8.0, which removed APS) so
     * supervision survives a saturated controller; the controller
     * runs with its own 30% budget. The monitor stays privileged:
     * it needs spawn for self-healing respawn. */
    if (plat_aps_setup_safety() != 0) {
        plat_log("safety_monitor: WARNING - CPU budget setup failed; "
                 "continuing without budget guarantees");
    }

    return monitor_process_run("mimforge_monitor", plat_now_ns, cap);
}

#endif /* __QNXNTO__ */
