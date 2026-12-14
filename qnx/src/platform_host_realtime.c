/*
 * platform_host_realtime.c - host platform layer with a REAL
 * monotonic clock, for the host process programs (the two-process
 * safety demo). The test harness keeps using platform_host.c and its
 * virtual clock; this file exists because separate processes cannot
 * share a harness-driven virtual clock - each process needs the real
 * CLOCK_MONOTONIC so heartbeat deadlines mean the same thing in both.
 *
 * The release output is state-only (logged), as on the QEMU target.
 * The stop input is driven by the environment for manual demos:
 * MIMFORGE_HOST_ESTOP=1 reads as a pressed hardware stop.
 */
#define _POSIX_C_SOURCE 200809L

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "platform.h"

static bool g_release_on = false;

uint64_t plat_now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

void plat_release_set(bool on) {
    g_release_on = on;
    plat_log("release output -> %s", on ? "ON" : "OFF (safe)");
}

bool plat_release_get(void) { return g_release_on; }

bool plat_estop_requested(void) {
    const char *v = getenv("MIMFORGE_HOST_ESTOP");
    return v != NULL && strcmp(v, "1") == 0;
}

void plat_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vfprintf(stdout, fmt, ap);
    fputc('\n', stdout);
    fflush(stdout);
    va_end(ap);
}

/* --- real-time services hooks (host realtime stubs) --- */
static uint32_t g_spawn_count = 0;
void plat_trace_event(uint32_t event_id, uint32_t arg) { (void)event_id; (void)arg; }
int plat_aps_setup_safety(void) { plat_log("APS (host stub): safety partition requested"); return 0; }
int plat_aps_join_control(void) { return 0; }
int plat_spawn_controller(void) { g_spawn_count++; plat_log("spawn (host stub): controller respawn #%u", g_spawn_count); return 0; }
uint32_t plat_spawn_count(void) { return g_spawn_count; }
int plat_set_tick_ns(uint64_t tick_ns) { (void)tick_ns; return 0; }
int plat_drop_privileges(void) { return 0; }
uint32_t plat_supervision_tick(void) { return 0; }
