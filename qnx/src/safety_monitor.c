/*
 * safety_monitor.c - safety monitor core. See safety_monitor.h for
 * the rules enforced here. The only platform call is plat_log(); all
 * times are supplied by the caller.
 */
#include "safety_monitor.h"

#include <string.h>

#include "platform.h"

static void fill_snapshot(const sm_t *sm, mf_reply_t *reply,
                          uint32_t status) {
    memset(reply, 0, sizeof(*reply));
    reply->status = status;
    reply->state = sm->state;
    reply->stop_reason = sm->stop_reason;
    reply->cap_um_s = sm->cap_um_s;
    reply->speed_um_s = sm->current_speed_um_s;
    reply->position_um = sm->position_um;
}

void sm_init(sm_t *sm, int32_t cap_um_s, uint64_t heartbeat_deadline_ns) {
    memset(sm, 0, sizeof(*sm));
    sm->state = MF_MON_NO_CONTROLLER;
    sm->stop_reason = MF_STOP_NONE;
    sm->cap_um_s = cap_um_s;
    /* Non-zero: a fixed deadline chosen at init. Zero: the 3x rule is
     * applied when the controller declares its interval in HELLO. */
    sm->heartbeat_deadline_ns = heartbeat_deadline_ns;
}

void sm_latch_stop(sm_t *sm, mf_stop_reason_t reason) {
    if (sm->state == MF_MON_STOPPED) return; /* first reason wins */
    sm->state = MF_MON_STOPPED;
    sm->stop_reason = (uint32_t)reason;
    sm->current_speed_um_s = 0;
    plat_log("safety_monitor: STOP LATCHED (%s)",
             mf_stop_reason_name((uint32_t)reason));
}

bool sm_is_stopped(const sm_t *sm) {
    return sm->state == MF_MON_STOPPED;
}

void sm_check_heartbeat(sm_t *sm, uint64_t now_ns) {
    if (!sm->registered || sm_is_stopped(sm)) return;
    if (sm->heartbeat_deadline_ns == 0) return;
    if (now_ns - sm->last_heartbeat_ns > sm->heartbeat_deadline_ns) {
        plat_log("safety_monitor: heartbeat deadline missed "
                 "(last %llu ns ago, deadline %llu ns)",
                 (unsigned long long)(now_ns - sm->last_heartbeat_ns),
                 (unsigned long long)sm->heartbeat_deadline_ns);
        sm_latch_stop(sm, MF_STOP_HEARTBEAT_LOST);
    }
}

void sm_on_client_lost(sm_t *sm) {
    bool was_moving = (sm->state == MF_MON_MOVING);
    sm->registered = false;
    if (was_moving) {
        sm_latch_stop(sm, MF_STOP_CONTROLLER_LOST);
    } else if (!sm_is_stopped(sm)) {
        sm->state = MF_MON_NO_CONTROLLER;
        sm->current_speed_um_s = 0;
    }
    plat_log("safety_monitor: controller connection lost");
}

void sm_handle(sm_t *sm, const mf_msg_t *msg, mf_reply_t *reply,
               uint64_t now_ns) {
    if (msg->version != MF_PROTOCOL_VERSION) {
        sm->commands_rejected++;
        fill_snapshot(sm, reply, MF_REPLY_ERR_PROTOCOL);
        return;
    }

    switch (msg->type) {
        case MF_MSG_HELLO: {
            if (sm_is_stopped(sm)) {
                sm->commands_rejected++;
                fill_snapshot(sm, reply, MF_REPLY_ERR_STOPPED);
                return;
            }
            uint32_t interval = msg->arg_u32;
            if (interval == 0) interval = MF_DEFAULT_HEARTBEAT_MS;
            sm->registered = true;
            sm->heartbeat_interval_ms = interval;
            if (sm->heartbeat_deadline_ns == 0)
                sm->heartbeat_deadline_ns =
                    (uint64_t)interval * 1000000ULL * 3ULL;
            sm->last_heartbeat_ns = now_ns;
            if (sm->state == MF_MON_NO_CONTROLLER)
                sm->state = MF_MON_READY;
            plat_log("safety_monitor: controller registered "
                     "(heartbeat %u ms, deadline %llu ns)",
                     (unsigned)interval,
                     (unsigned long long)sm->heartbeat_deadline_ns);
            fill_snapshot(sm, reply, MF_REPLY_OK);
            return;
        }

        case MF_MSG_HEARTBEAT: {
            if (sm->registered) sm->last_heartbeat_ns = now_ns;
            fill_snapshot(sm, reply, MF_REPLY_OK);
            return;
        }

        case MF_MSG_MOTION_START: {
            if (sm_is_stopped(sm)) {
                sm->commands_rejected++;
                fill_snapshot(sm, reply, MF_REPLY_ERR_STOPPED);
                return;
            }
            if (!sm->registered || sm->state != MF_MON_READY) {
                sm->commands_rejected++;
                fill_snapshot(sm, reply, MF_REPLY_ERR_STATE);
                return;
            }
            if (msg->arg_speed_um_s <= 0 ||
                msg->arg_speed_um_s > sm->cap_um_s) {
                plat_log("safety_monitor: motion command outside "
                         "envelope (speed %d, cap %d)",
                         (int)msg->arg_speed_um_s, (int)sm->cap_um_s);
                sm_latch_stop(sm, MF_STOP_ENVELOPE);
                sm->commands_rejected++;
                fill_snapshot(sm, reply, MF_REPLY_ERR_ENVELOPE);
                return;
            }
            sm->state = MF_MON_MOVING;
            sm->current_speed_um_s = msg->arg_speed_um_s;
            sm->position_um = msg->arg_position_um;
            fill_snapshot(sm, reply, MF_REPLY_OK);
            return;
        }

        case MF_MSG_MOTION_END: {
            if (sm_is_stopped(sm)) {
                sm->commands_rejected++;
                fill_snapshot(sm, reply, MF_REPLY_ERR_STOPPED);
                return;
            }
            if (sm->state != MF_MON_MOVING) {
                sm->commands_rejected++;
                fill_snapshot(sm, reply, MF_REPLY_ERR_STATE);
                return;
            }
            sm->state = MF_MON_READY;
            sm->current_speed_um_s = 0;
            sm->position_um = msg->arg_position_um;
            sm->motions_completed++;
            fill_snapshot(sm, reply, MF_REPLY_OK);
            return;
        }

        case MF_MSG_QUERY_STATE: {
            /* Always answered, for any client, in any state: an
             * operator must be able to see a latched stop and its
             * reason. */
            fill_snapshot(sm, reply, MF_REPLY_OK);
            return;
        }

        case MF_MSG_RESET: {
            if (!sm_is_stopped(sm)) {
                sm->commands_rejected++;
                fill_snapshot(sm, reply, MF_REPLY_ERR_STATE);
                return;
            }
            sm->stop_reason = MF_STOP_NONE;
            sm->state = sm->registered ? MF_MON_READY
                                       : MF_MON_NO_CONTROLLER;
            plat_log("safety_monitor: stop reset by deliberate action; "
                     "state %s", mf_mon_state_name(sm->state));
            fill_snapshot(sm, reply, MF_REPLY_OK);
            return;
        }

        case MF_MSG_ESTOP: {
            /* A stop request is honoured from any client in any
             * state - stopping must never require registration. */
            sm_latch_stop(sm, MF_STOP_SOFTWARE);
            fill_snapshot(sm, reply, MF_REPLY_OK);
            return;
        }

        default: {
            sm->commands_rejected++;
            fill_snapshot(sm, reply, MF_REPLY_ERR_PROTOCOL);
            return;
        }
    }
}
