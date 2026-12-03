/*
 * main_safety_monitor.c - host program: the independent safety
 * monitor as a standalone process (two-process safety demo, host
 * build). The QNX counterpart is src/main_monitor_qnx.c.
 *
 *   mimforge_monitor_host [transport-name] [cap_um_s]
 *
 * Runs until SIGTERM / SIGINT. Pairs with mimforge_controller_host.
 */
#include <stdlib.h>

#include "monitor_process.h"
#include "platform.h"
#include "safety_protocol.h"

int main(int argc, char **argv) {
    const char *name = (argc > 1) ? argv[1] : "mimforge_monitor";
    int32_t cap = (argc > 2) ? (int32_t)atol(argv[2])
                             : MF_DEFAULT_SPEED_CAP_UM_S;
    return monitor_process_run(name, plat_now_ns, cap);
}
