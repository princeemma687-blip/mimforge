/*
 * resmgr.h - entry point of the QNX resource manager for
 * /dev/mimforge (implementation: src/resmgr_qnx.c, target-only).
 */
#ifndef MIMFORGE_RESMGR_H
#define MIMFORGE_RESMGR_H

#include "mimforge_devctl.h"

/* Run the /dev/mimforge resource manager dispatch loop. Blocks;
 * the owning process starts it on its own thread. Returns non-zero
 * if the manager could not be attached. Implemented only in the QNX
 * build (resmgr_qnx.c); there is no host implementation because the
 * host tests exercise the protocol handler core directly. */
int mf_resmgr_run(mf_devctl_ctx_t *ctx);

#endif /* MIMFORGE_RESMGR_H */
