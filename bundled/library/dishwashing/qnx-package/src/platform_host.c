/*
 * platform_host.c - host implementation of the platform abstraction
 * layer, used by the host build and its test harness.
 *
 * The clock is VIRTUAL: it only moves when the harness sets or advances
 * it (plat_host_set_time_ns / plat_host_advance_ns). That makes every
 * timing test fully deterministic - measured values can be compared
 * against expected values to nanosecond precision, with no dependence
 * on how fast the host machine happens to schedule the test process.
 *
 * The release output and the stop input are simulated in memory so
 * tests can observe and drive them.
 */
#include <stdarg.h>
#include <stdio.h>

#include "platform.h"
#include "platform_host.h"

static uint64_t g_now_ns = 0;
static bool g_release_on = false;
static bool g_estop = false;

uint64_t plat_now_ns(void) { return g_now_ns; }

void plat_release_set(bool on) { g_release_on = on; }

bool plat_release_get(void) { return g_release_on; }

bool plat_estop_requested(void) { return g_estop; }

void plat_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    printf("    [plat] ");
    vprintf(fmt, ap);
    printf("\n");
    va_end(ap);
}

/* --- host-only test hooks (platform_host.h) --- */

void plat_host_set_time_ns(uint64_t t_ns) { g_now_ns = t_ns; }

void plat_host_advance_ns(uint64_t delta_ns) { g_now_ns += delta_ns; }

void plat_host_set_estop(bool requested) { g_estop = requested; }

/* --- real-time services hooks (host stubs: record, never pretend) --- */
static uint32_t g_spawn_count = 0;
static uint64_t g_tick_ns = 0;

void plat_trace_event(uint32_t event_id, uint32_t arg) {
    (void)event_id; (void)arg; /* counted in rt_services ring buffer */
}

int plat_aps_setup_safety(void) {
    plat_log("APS (host stub): safety partition 20%%/5ms + control 30%% requested");
    return 0;
}

int plat_aps_join_control(void) {
    plat_log("APS (host stub): controller would join its partition");
    return 0;
}

int plat_spawn_controller(void) {
    g_spawn_count++;
    plat_log("spawn (host stub): controller respawn #%u", g_spawn_count);
    return 0;
}

uint32_t plat_spawn_count(void) { return g_spawn_count; }

int plat_set_tick_ns(uint64_t tick_ns) {
    g_tick_ns = tick_ns;
    plat_log("tick (host stub): ClockPeriod %llu ns requested",
             (unsigned long long)tick_ns);
    return 0;
}

int plat_drop_privileges(void) {
    plat_log("privileges (host stub): controller ability drop requested");
    return 0;
}

uint32_t plat_supervision_tick(void) { return 0; }
