/*
 * safety_protocol.c - name helpers for the safety protocol enums.
 * Pure functions, no platform dependency.
 */
#include "safety_protocol.h"

const char *mf_msg_type_name(uint32_t type) {
    switch (type) {
        case MF_MSG_HELLO: return "HELLO";
        case MF_MSG_HEARTBEAT: return "HEARTBEAT";
        case MF_MSG_MOTION_START: return "MOTION_START";
        case MF_MSG_MOTION_END: return "MOTION_END";
        case MF_MSG_QUERY_STATE: return "QUERY_STATE";
        case MF_MSG_RESET: return "RESET";
        case MF_MSG_ESTOP: return "ESTOP";
    }
    return "?";
}

const char *mf_reply_status_name(uint32_t status) {
    switch (status) {
        case MF_REPLY_OK: return "OK";
        case MF_REPLY_ERR_STATE: return "ERR_STATE";
        case MF_REPLY_ERR_ENVELOPE: return "ERR_ENVELOPE";
        case MF_REPLY_ERR_STOPPED: return "ERR_STOPPED";
        case MF_REPLY_ERR_PROTOCOL: return "ERR_PROTOCOL";
    }
    return "?";
}

const char *mf_mon_state_name(uint32_t state) {
    switch (state) {
        case MF_MON_NO_CONTROLLER: return "NO_CONTROLLER";
        case MF_MON_READY: return "READY";
        case MF_MON_MOVING: return "MOVING";
        case MF_MON_STOPPED: return "STOPPED";
    }
    return "?";
}

const char *mf_stop_reason_name(uint32_t reason) {
    switch (reason) {
        case MF_STOP_NONE: return "NONE";
        case MF_STOP_HEARTBEAT_LOST: return "HEARTBEAT_LOST";
        case MF_STOP_ENVELOPE: return "ENVELOPE";
        case MF_STOP_HARDWARE: return "HARDWARE";
        case MF_STOP_CONTROLLER_LOST: return "CONTROLLER_LOST";
        case MF_STOP_SOFTWARE: return "SOFTWARE";
    }
    return "?";
}
