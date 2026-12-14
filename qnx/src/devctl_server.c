/*
 * devctl_server.c - platform-independent handler core for the
 * /dev/mimforge devctl protocol. See mimforge_devctl.h. Pure logic
 * (no platform calls), so the host suite tests the exact code the
 * QNX resource manager dispatches to.
 *
 * All shared state is guarded by the context's PTHREAD_PRIO_INHERIT
 * mutex: the resmgr thread and the SCHED_FIFO control thread share
 * this context, and priority inheritance bounds the inversion.
 */
#include "mimforge_devctl.h"

#include <errno.h>
#include <string.h>

#include "rt_services.h"

void mf_devctl_ctx_init(mf_devctl_ctx_t *ctx, int32_t cap_um_s) {
    memset(ctx, 0, sizeof(*ctx));
    ctx->cap_um_s = cap_um_s;
    (void)mf_mutex_init_pi(&ctx->lock);
}

void mf_devctl_ctx_set_owner_state(mf_devctl_ctx_t *ctx,
                                   uint32_t owner_state, bool stopped,
                                   uint32_t stop_reason) {
    pthread_mutex_lock(&ctx->lock);
    ctx->owner_state = owner_state;
    ctx->owner_stopped = stopped;
    ctx->owner_stop_reason = stop_reason;
    pthread_mutex_unlock(&ctx->lock);
}

bool mf_devctl_ctx_take_stop_request(mf_devctl_ctx_t *ctx) {
    pthread_mutex_lock(&ctx->lock);
    bool requested = ctx->stop_requested;
    ctx->stop_requested = false;
    pthread_mutex_unlock(&ctx->lock);
    return requested;
}

int mf_devctl_handle(mf_devctl_ctx_t *ctx, uint32_t cmd, const void *in,
                     size_t in_len, void *out, size_t out_len) {
    pthread_mutex_lock(&ctx->lock);
    int rc;
    switch (cmd) {
        case MF_DCMD_SET_TARGET: {
            if (in == NULL || in_len != sizeof(mf_devctl_target_t)) {
                rc = EINVAL;
                break;
            }
            const mf_devctl_target_t *t = (const mf_devctl_target_t *)in;
            if (t->reserved != 0) { rc = EINVAL; break; }
            if (t->speed_um_s <= 0 || t->speed_um_s > ctx->cap_um_s) {
                rc = EINVAL; /* outside the envelope: refused here,
                                and the target is left unchanged */
                break;
            }
            ctx->target = *t;
            ctx->target_valid = true;
            rc = 0;
            break;
        }

        case MF_DCMD_GET_STATE: {
            if (out == NULL || out_len < sizeof(mf_devctl_state_t)) {
                rc = EINVAL;
                break;
            }
            mf_devctl_state_t *s = (mf_devctl_state_t *)out;
            memset(s, 0, sizeof(*s));
            s->owner_state = ctx->owner_state;
            s->stop_latched = ctx->owner_stopped ? 1u : 0u;
            s->stop_reason = ctx->owner_stop_reason;
            s->cap_um_s = ctx->cap_um_s;
            if (ctx->target_valid) {
                s->target_speed_um_s = ctx->target.speed_um_s;
                s->target_position_um = ctx->target.position_um;
            }
            rc = 0;
            break;
        }

        case MF_DCMD_TRIGGER_STOP: {
            /* Latching the actual stop is the owner's deliberate
             * action; this command records the request for the
             * owner to pick up on its next poll. */
            ctx->stop_requested = true;
            rc = 0;
            break;
        }

        default:
            rc = ENOTTY;
            break;
    }
    pthread_mutex_unlock(&ctx->lock);
    return rc;
}
