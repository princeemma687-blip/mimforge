/*
 * resmgr_qnx.c - QNX Neutrino 8.0 resource manager: /dev/mimforge.
 *
 * !!! NOT COMPILED OR RUN YET !!! (No QNX SDP on the dev machine.)
 * Written against the documented QNX 8.0 resource-manager API
 * (dispatch / resmgr_attach / iofunc) and guarded by __QNXNTO__.
 * All command semantics live in the platform-independent handler
 * core (src/devctl_server.c), which the host suite tests directly;
 * this file is only the QNX plumbing around it: attach the path,
 * translate devctl() calls, dispatch.
 *
 * The owning controller process starts mf_resmgr_run() on its own
 * thread; operators then use devctl() on /dev/mimforge to set a
 * target, read state, or trigger a stop.
 */
#ifdef __QNXNTO__

#include <devctl.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <sys/dcmd_misc.h>
#include <sys/dispatch.h>
#include <sys/iofunc.h>
#include <sys/neutrino.h>
#include <sys/resmgr.h>
#include <sys/stat.h>

#include "mimforge_devctl.h"
#include "resmgr.h"

/* devctl command codes: _DCMD_MISC class, our command ids, payload
 * sizes encoded by the __DIOT direction/size macros. */
#define DCMD_MIMFORGE_SET_TARGET \
    __DIOT(_DCMD_MISC, MF_DCMD_SET_TARGET, mf_devctl_target_t)
#define DCMD_MIMFORGE_GET_STATE \
    __DIOF(_DCMD_MISC, MF_DCMD_GET_STATE, mf_devctl_state_t)
#define DCMD_MIMFORGE_TRIGGER_STOP \
    __DIOT(_DCMD_MISC, MF_DCMD_TRIGGER_STOP, int)

static mf_devctl_ctx_t *g_ctx = NULL;

static int io_devctl(resmgr_context_t *ctp, io_devctl_t *msg,
                     RESMGR_OCB_T *ocb) {
    int status = iofunc_devctl_default(ctp, msg, ocb);
    if (status != _RESMGR_DEFAULT) return status;

    int nbytes = 0;
    union {
        mf_devctl_target_t target;
        mf_devctl_state_t state;
    } data;

    switch (msg->i.dcmd) {
        case DCMD_MIMFORGE_SET_TARGET: {
            if (resmgr_msgread(ctp, &data.target, sizeof(data.target),
                               sizeof(msg->i)) != (int)sizeof(data.target))
                return EINVAL;
            status = mf_devctl_handle(g_ctx, MF_DCMD_SET_TARGET,
                                      &data.target, sizeof(data.target),
                                      NULL, 0);
            break;
        }
        case DCMD_MIMFORGE_GET_STATE: {
            status = mf_devctl_handle(g_ctx, MF_DCMD_GET_STATE, NULL, 0,
                                      &data.state, sizeof(data.state));
            if (status == 0) nbytes = (int)sizeof(data.state);
            break;
        }
        case DCMD_MIMFORGE_TRIGGER_STOP: {
            status = mf_devctl_handle(g_ctx, MF_DCMD_TRIGGER_STOP, NULL,
                                      0, NULL, 0);
            break;
        }
        default:
            return ENOTTY;
    }

    if (status != 0) return status;
    memset(&msg->o, 0, sizeof(msg->o));
    msg->o.nbytes = nbytes;
    if (nbytes > 0) {
        /* Reply data goes in the message buffer immediately after
         * the reply header, where the client's devctl() expects it. */
        memcpy((char *)&msg->o + sizeof(msg->o), &data.state,
               (size_t)nbytes);
        return _RESMGR_PTR(ctp, &msg->o, sizeof(msg->o) + nbytes);
    }
    return _RESMGR_PTR(ctp, &msg->o, sizeof(msg->o));
}

int mf_resmgr_run(mf_devctl_ctx_t *ctx) {
    g_ctx = ctx;

    dispatch_t *dpp = dispatch_create();
    if (dpp == NULL) return -1;

    resmgr_attr_t rat;
    memset(&rat, 0, sizeof(rat));
    rat.nparts_max = 1;
    rat.msg_max_size = 2048;

    iofunc_attr_t attr;
    iofunc_attr_init(&attr, S_IFCHR | 0666, NULL, NULL);

    resmgr_connect_funcs_t connect_funcs;
    resmgr_io_funcs_t io_funcs;
    memset(&connect_funcs, 0, sizeof(connect_funcs));
    memset(&io_funcs, 0, sizeof(io_funcs));
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &connect_funcs,
                     _RESMGR_IO_NFUNCS, &io_funcs);
    io_funcs.devctl = io_devctl;

    if (resmgr_attach(dpp, &rat, MIMFORGE_DEVICE_PATH, _FTYPE_ANY, 0,
                      &connect_funcs, &io_funcs, &attr) < 0)
        return -1;

    dispatch_context_t *ctp = dispatch_context_alloc(dpp);
    if (ctp == NULL) return -1;
    for (;;) {
        if (dispatch_block(ctp) == NULL) continue;
        dispatch_handler(ctp);
    }
    return 0; /* unreachable: the dispatch loop runs forever */
}

#endif /* __QNXNTO__ */
