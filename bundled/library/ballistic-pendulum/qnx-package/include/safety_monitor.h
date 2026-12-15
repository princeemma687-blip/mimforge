/*
 * safety_monitor.h - the independent safety monitor's core logic.
 *
 * The monitor is the safety authority of the two-process design (see
 * safety_protocol.h). This core is a pure state machine: it contains
 * no platform calls except plat_log(), and the current time is passed
 * in by the caller at every entry point. That is deliberate - the
 * same core is then driven:
 *
 *   - by the host test harness, with exact virtual times;
 *   - by the host monitor process, with a monotonic host clock;
 *   - on QNX, by the monitor process, with the PAL clock
 *     (ClockCycles() on target).
 *
 * Safety rules enforced here (and nowhere else - the controller
 * cannot override any of them):
 *
 *   - ENVELOPE: a MOTION_START whose commanded speed is not within
 *     (0, cap] is rejected AND latches the stop (reason ENVELOPE).
 *     A controller that asks for something unsafe is itself faulty,
 *     so the machine halts until a human resets it.
 *   - HEARTBEAT: once a controller has registered, if no heartbeat
 *     arrives within the deadline (3x the declared interval, or an
 *     explicitly configured deadline), the stop latches on its own
 *     (reason HEARTBEAT_LOST) - in READY and MOVING alike.
 *   - CONTROLLER LOSS: if the controller process dies while a motion
 *     is active, the stop latches (reason CONTROLLER_LOST).
 *   - LATCHING: the first stop reason wins and is kept for the
 *     record. While latched, every motion command is refused. Only a
 *     deliberate MF_MSG_RESET clears the latch - a stop never
 *     auto-resumes.
 */
#ifndef MIMFORGE_SAFETY_MONITOR_H
#define MIMFORGE_SAFETY_MONITOR_H

#include <stdbool.h>
#include <stdint.h>

#include "safety_protocol.h"

typedef struct {
    uint32_t state;          /* mf_mon_state_t   */
    uint32_t stop_reason;    /* mf_stop_reason_t */
    int32_t cap_um_s;        /* speed envelope cap */

    bool registered;               /* a controller has said HELLO */
    uint32_t heartbeat_interval_ms; /* as declared in HELLO       */
    uint64_t heartbeat_deadline_ns; /* effective deadline         */
    uint64_t last_heartbeat_ns;     /* last HELLO / HEARTBEAT time */

    int32_t current_speed_um_s; /* accepted commanded speed (MOVING) */
    int64_t position_um;        /* last target / reached position    */

    uint32_t motions_completed;
    uint32_t commands_rejected; /* refused commands (any reason) */
} sm_t;

/* Initialise the monitor. cap_um_s is the speed envelope (use
 * MF_DEFAULT_SPEED_CAP_UM_S for the project safety design).
 * heartbeat_deadline_ns = 0 selects the default of 3x the interval a
 * controller declares in HELLO; a non-zero value fixes the deadline. */
void sm_init(sm_t *sm, int32_t cap_um_s, uint64_t heartbeat_deadline_ns);

/* Process one protocol message at time now_ns, filling the reply
 * snapshot. The caller must NOT send the reply for HEARTBEAT
 * messages (fire-and-forget by protocol design). */
void sm_handle(sm_t *sm, const mf_msg_t *msg, mf_reply_t *reply,
               uint64_t now_ns);

/* Periodic supervision: latch the stop if the heartbeat deadline has
 * passed. The owning process loop calls this regularly. */
void sm_check_heartbeat(sm_t *sm, uint64_t now_ns);

/* The registered controller's connection was lost (process died or
 * disconnected). Latches the stop if a motion was active. */
void sm_on_client_lost(sm_t *sm);

/* Latch the stop with the given reason (first reason wins). Used for
 * out-of-band stop sources such as the hardware stop input. */
void sm_latch_stop(sm_t *sm, mf_stop_reason_t reason);

bool sm_is_stopped(const sm_t *sm);

/* Self-healing reset: clear a HEARTBEAT_LOST / CONTROLLER_LOST latch
 * once a respawned controller has re-registered. Returns false for
 * every other latch (envelope/hardware/software stops need the
 * deliberate MF_MSG_RESET). Clearing never resumes motion: the new
 * controller starts from READY and must pass MOTION_START again. */
bool sm_reset_for_restart(sm_t *sm);

#endif /* MIMFORGE_SAFETY_MONITOR_H */
