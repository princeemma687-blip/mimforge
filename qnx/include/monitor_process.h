/*
 * monitor_process.h - the safety-monitor process loop, shared by the
 * host demo binary and the QNX monitor entry point.
 *
 * The loop is platform-independent: it talks to the world only
 * through transport.h (link-time implementation) and the PAL
 * (plat_log / plat_estop_requested). The clock is injected as a
 * function pointer so the host tests can drive the very same loop
 * with a monotonic host clock inside a forked child process, while
 * the QNX entry point passes plat_now_ns (ClockCycles() on target).
 */
#ifndef MIMFORGE_MONITOR_PROCESS_H
#define MIMFORGE_MONITOR_PROCESS_H

#include <stdint.h>

/* Run the monitor until SIGTERM / SIGINT. Returns 0 on a clean stop,
 * non-zero if the transport could not be created. */
int monitor_process_run(const char *transport_name,
                        uint64_t (*now_fn)(void), int32_t cap_um_s);

#endif /* MIMFORGE_MONITOR_PROCESS_H */
