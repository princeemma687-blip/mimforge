/*
 * safety_protocol.h - wire protocol between the Mimforge machine
 * controller process and the independent safety-monitor process.
 *
 * Two-process safety architecture (QNX deepening phase):
 *
 *   - The CONTROLLER process runs the machine: it owns the timing
 *     controller and asks the monitor for permission to move.
 *   - The SAFETY MONITOR process is a separate, independent process.
 *     It - never the controller - holds the speed cap and the stop
 *     authority. It validates every motion command against the
 *     envelope and can latch a stop entirely on its own.
 *
 * On QNX the two processes talk over native message passing
 * (MsgSend / MsgReceive / MsgReply, heartbeats as pulses - see
 * src/transport_qnx.c). On the host the same protocol runs over a
 * socket transport between two real processes (src/transport_host.c),
 * so the protocol semantics - envelope validation, heartbeat
 * supervision, stop latching - are genuinely exercised by the host
 * test suite before any target run.
 *
 * Units on the wire: positions in micrometres (int64), speeds in
 * micrometres per second (int32). The default cap below is the
 * project safety design's 250 mm/s machine speed limit.
 *
 * Nothing in this header is specific to any one machine or practical:
 * it describes generic supervised motion.
 */
#ifndef MIMFORGE_SAFETY_PROTOCOL_H
#define MIMFORGE_SAFETY_PROTOCOL_H

#include <stdint.h>

#define MF_PROTOCOL_VERSION 1u

/* The safety design's machine speed cap: 250 mm/s in wire units. */
#define MF_DEFAULT_SPEED_CAP_UM_S 250000

/* Heartbeat interval used when a controller declares 0 in HELLO. */
#define MF_DEFAULT_HEARTBEAT_MS 100u

typedef enum {
    MF_MSG_HELLO = 1,        /* controller registers; arg_u32 = heartbeat interval (ms) */
    MF_MSG_HEARTBEAT = 2,    /* liveness pulse-class message; NEVER carries a reply     */
    MF_MSG_MOTION_START = 3, /* request motion: arg_position_um = target,
                                arg_speed_um_s = commanded speed                        */
    MF_MSG_MOTION_END = 4,   /* motion finished; arg_position_um = final position      */
    MF_MSG_QUERY_STATE = 5,  /* snapshot request; answered for ANY client              */
    MF_MSG_RESET = 6,        /* deliberate reset of a latched stop                     */
    MF_MSG_ESTOP = 7         /* software stop request; monitor latches the stop        */
} mf_msg_type_t;

typedef enum {
    MF_REPLY_OK = 0,
    MF_REPLY_ERR_STATE = 1,    /* not valid in the monitor's current state   */
    MF_REPLY_ERR_ENVELOPE = 2, /* command outside the envelope; stop latched */
    MF_REPLY_ERR_STOPPED = 3,  /* refused: a stop is latched                 */
    MF_REPLY_ERR_PROTOCOL = 4  /* bad version or unknown message type        */
} mf_reply_status_t;

typedef enum {
    MF_MON_NO_CONTROLLER = 0, /* no controller registered                  */
    MF_MON_READY = 1,         /* controller registered, no motion active   */
    MF_MON_MOVING = 2,        /* a validated motion command is executing   */
    MF_MON_STOPPED = 3        /* stop latched; deliberate reset required   */
} mf_mon_state_t;

typedef enum {
    MF_STOP_NONE = 0,
    MF_STOP_HEARTBEAT_LOST = 1,    /* controller missed its heartbeat deadline */
    MF_STOP_ENVELOPE = 2,          /* controller commanded outside the envelope */
    MF_STOP_HARDWARE = 3,          /* hardware stop input                     */
    MF_STOP_CONTROLLER_LOST = 4,   /* controller process died / disconnected  */
    MF_STOP_SOFTWARE = 5           /* stop requested by a client (MF_MSG_ESTOP) */
} mf_stop_reason_t;

/* Fixed-size request. All fields are always present; unused argument
 * fields are zero. HEARTBEAT messages are fire-and-forget: the sender
 * must not wait for, and the receiver must not send, a reply. */
typedef struct {
    uint32_t version;         /* MF_PROTOCOL_VERSION                    */
    uint32_t type;            /* mf_msg_type_t                          */
    uint32_t seq;             /* sender sequence number (diagnostics)   */
    uint32_t arg_u32;         /* HELLO: heartbeat interval in ms        */
    int32_t arg_speed_um_s;   /* MOTION_START: commanded speed          */
    int64_t arg_position_um; /* MOTION_START target / MOTION_END final */
} mf_msg_t;

/* Fixed-size reply + state snapshot. Every non-heartbeat message is
 * answered with one of these, including refusals, so a client always
 * learns the monitor's state and, when stopped, the reason. */
typedef struct {
    uint32_t status;          /* mf_reply_status_t        */
    uint32_t state;           /* mf_mon_state_t           */
    uint32_t stop_reason;     /* mf_stop_reason_t         */
    int32_t cap_um_s;         /* the envelope's speed cap */
    int32_t speed_um_s;       /* currently accepted commanded speed (0 = none) */
    int64_t position_um;      /* last target / reached position */
} mf_reply_t;

const char *mf_msg_type_name(uint32_t type);
const char *mf_reply_status_name(uint32_t status);
const char *mf_mon_state_name(uint32_t state);
const char *mf_stop_reason_name(uint32_t reason);

#endif /* MIMFORGE_SAFETY_PROTOCOL_H */
