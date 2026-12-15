/*
 * mimforge_devctl.h - the /dev/mimforge device control protocol.
 *
 * The controller process registers itself as the QNX resource
 * manager /dev/mimforge (src/resmgr_qnx.c); operators and the host
 * application talk to it with devctl() commands. This header is the
 * shared protocol definition - command ids and payload structs - and
 * the platform-independent command handler core (src/devctl_server.c)
 * that the QNX resource manager dispatches to.
 *
 * Keeping the protocol and its handler outside the QNX-only file is
 * what makes it host-testable at protocol level: the host suite calls
 * mf_devctl_handle() directly and checks validation, state reporting
 * and the stop path, while the on-target resmgr adds only the QNX
 * plumbing (resmgr_attach, iofunc devctl callback) around it.
 *
 * Defence in depth: SET_TARGET validates the requested speed against
 * the same envelope cap the safety monitor enforces. A bad target is
 * refused here, and even a target that passed here cannot move the
 * machine unless the independent monitor validates the motion.
 */
#ifndef MIMFORGE_DEVCTL_H
#define MIMFORGE_DEVCTL_H

#include <pthread.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define MIMFORGE_DEVICE_PATH "/dev/mimforge"

/* Command ids. The QNX resource manager maps each id to a devctl
 * command code with __DIOT(_DCMD_MISC, id, payload-type). */
typedef enum {
    MF_DCMD_SET_TARGET = 1,   /* in:  mf_devctl_target_t              */
    MF_DCMD_GET_STATE = 2,    /* out: mf_devctl_state_t               */
    MF_DCMD_TRIGGER_STOP = 3  /* no payload; latches the owner's stop */
} mf_dcmd_t;

typedef struct {
    int64_t position_um;   /* target position                        */
    int32_t speed_um_s;    /* commanded speed for the move; must be
                              within (0, cap] - validated            */
    int32_t reserved;      /* must be 0                              */
} mf_devctl_target_t;

typedef struct {
    uint32_t owner_state;     /* owning controller's state (tc_state_t) */
    uint32_t stop_latched;    /* 1 when the safety monitor has latched  */
    uint32_t stop_reason;     /* mf_stop_reason_t                       */
    int32_t cap_um_s;         /* envelope cap in force                  */
    int32_t target_speed_um_s; /* current target (0 when none set)      */
    int64_t target_position_um;
} mf_devctl_state_t;

/* Handler context, owned by the controller process. The resource
 * manager thread calls mf_devctl_handle(); the control loop polls
 * the stop request and publishes its state snapshot. */
typedef struct {
    int32_t cap_um_s;
    mf_devctl_target_t target;
    bool target_valid;
    bool stop_requested; /* set by TRIGGER_STOP until the owner takes it */

    /* Snapshot published by the owner for GET_STATE. */
    uint32_t owner_state;
    bool owner_stopped;
    uint32_t owner_stop_reason;

    /* Guards every field above: the resource-manager thread and the
     * SCHED_FIFO control thread share this context. A
     * PTHREAD_PRIO_INHERIT mutex bounds priority inversion so the
     * control thread can never be blocked indefinitely by a
     * lower-priority devctl caller. */
    pthread_mutex_t lock;
} mf_devctl_ctx_t;

void mf_devctl_ctx_init(mf_devctl_ctx_t *ctx, int32_t cap_um_s);

/* The owner publishes its state for GET_STATE readers. */
void mf_devctl_ctx_set_owner_state(mf_devctl_ctx_t *ctx,
                                   uint32_t owner_state, bool stopped,
                                   uint32_t stop_reason);

/* Returns true exactly once per TRIGGER_STOP: the owner polls this
 * and performs its deliberate stop path. */
bool mf_devctl_ctx_take_stop_request(mf_devctl_ctx_t *ctx);

/* Execute one command. Returns 0 on success or a positive errno-style
 * code (EINVAL for bad payload/size/values, ENOTTY for an unknown
 * command) - the same convention the QNX iofunc devctl callback
 * expects. */
int mf_devctl_handle(mf_devctl_ctx_t *ctx, uint32_t cmd, const void *in,
                     size_t in_len, void *out, size_t out_len);

#endif /* MIMFORGE_DEVCTL_H */
