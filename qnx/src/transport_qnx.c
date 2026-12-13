/*
 * transport_qnx.c - QNX Neutrino 8.0 implementation of the
 * controller <-> safety-monitor transport (see transport.h): native
 * QNX message passing.
 *
 * !!! NOT COMPILED OR RUN YET !!! (No QNX SDP on the dev machine;
 * see platform_qnx.c for the same standing warning.) Written against
 * the documented QNX 8.0 API; guarded by __QNXNTO__ so host builds
 * ignore it entirely. The protocol semantics are host-proven by
 * transport_host.c + the safety test suite; this file is the target
 * plumbing for the same protocol.
 *
 * Shape:
 *   - Server: name_attach() under the transport name. Requests are
 *     received with MsgReceive(); each is answered with MsgReply().
 *     A per-call receive timeout is armed with TimerTimeout()
 *     (_NTO_TIMEOUT_RECEIVE) so the monitor loop wakes periodically
 *     for its heartbeat supervision, exactly as the host loop wakes
 *     on poll() timeout.
 *   - Heartbeats are true QNX pulses: the client sends them with
 *     MsgSendPulse(); they arrive at the server with rcvid == 0 and
 *     the heartbeat pulse code, and are surfaced to the owner as
 *     HEARTBEAT messages (never replied to).
 *   - Client death: a dead controller sends no more heartbeats, so
 *     on target the monitor's heartbeat deadline is the guaranteed
 *     catch (stop latches, reason HEARTBEAT_LOST). The host
 *     transport additionally reports the disconnect itself (reason
 *     CONTROLLER_LOST). A target-side refinement - a channel
 *     created with _NTO_CHF_DISCONNECT so the kernel delivers a
 *     disconnect pulse - is noted for the first target session; the
 *     safety property does not depend on it.
 */
#ifdef __QNXNTO__

#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <sys/dispatch.h>
#include <time.h>
#include <sys/neutrino.h>
#include <unistd.h>

#include "transport.h"

/* Pulse code for controller heartbeats (within the free range
 * _PULSE_CODE_MINAVAIL.._PULSE_CODE_MAXAVAIL). */
#define MF_PULSE_HEARTBEAT (_PULSE_CODE_MINAVAIL + 3)

struct tp_server {
    name_attach_t *attach;
    int last_rcvid; /* rcvid of the message awaiting a reply */
};

struct tp_client {
    int coid;
};

/* The server serves one message at a time (the monitor loop is a
 * single receive loop, as in QNX server sample code), so a single
 * sender slot suffices: every message is replied to before the next
 * is received. */
#define TP_QNX_SENDER 0

tp_server_t *tp_server_create(const char *name) {
    tp_server_t *srv = (tp_server_t *)calloc(1, sizeof(*srv));
    if (srv == NULL) return NULL;
    srv->attach = name_attach(NULL, name, 0);
    if (srv->attach == NULL) {
        free(srv);
        return NULL;
    }
    srv->last_rcvid = -1;
    return srv;
}

void tp_server_destroy(tp_server_t *srv) {
    if (srv == NULL) return;
    if (srv->attach != NULL) name_detach(srv->attach, 0);
    free(srv);
}

tp_event_t tp_server_recv(tp_server_t *srv, mf_msg_t *msg,
                          tp_sender_t *sender, int timeout_ms) {
    union {
        mf_msg_t msg;
        struct _pulse pulse;
    } buf;

    /* Arm a one-shot timeout for this receive so the owner loop
     * wakes for supervision even when no client is talking. */
    uint64_t nsec = (uint64_t)timeout_ms * 1000000ULL;
    (void)TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, NULL,
                       &nsec, NULL);

    int rcvid = MsgReceive(srv->attach->chid, &buf, sizeof(buf), NULL);
    if (rcvid < 0) {
        if (errno == ETIMEDOUT) return TP_EVENT_TIMEOUT;
        return TP_EVENT_TIMEOUT; /* any receive error: act as a tick */
    }
    if (rcvid == 0) {
        /* A pulse. Only heartbeats are defined on this channel. */
        if (buf.pulse.code == MF_PULSE_HEARTBEAT) {
            memset(msg, 0, sizeof(*msg));
            msg->version = MF_PROTOCOL_VERSION;
            msg->type = MF_MSG_HEARTBEAT;
            msg->seq = (uint32_t)buf.pulse.value.sival_int;
            *sender = TP_QNX_SENDER;
            return TP_EVENT_MESSAGE;
        }
        return TP_EVENT_TIMEOUT; /* unknown pulse: treat as a tick */
    }

    *msg = buf.msg;
    *sender = TP_QNX_SENDER;
    srv->last_rcvid = rcvid;
    return TP_EVENT_MESSAGE;
}

int tp_server_reply(tp_server_t *srv, tp_sender_t sender,
                    const mf_reply_t *reply) {
    (void)sender; /* single pending message at a time; see above */
    if (srv->last_rcvid < 0) return -1;
    int rc = MsgReply(srv->last_rcvid, EOK, reply, sizeof(*reply));
    srv->last_rcvid = -1;
    return rc == -1 ? -1 : 0;
}

tp_client_t *tp_client_connect(const char *name) {
    /* Retry briefly: the monitor process may still be starting. */
    for (int attempt = 0; attempt < 80; attempt++) {
        int coid = name_open(name, 0);
        if (coid >= 0) {
            tp_client_t *cli = (tp_client_t *)calloc(1, sizeof(*cli));
            if (cli == NULL) {
                name_close(coid);
                return NULL;
            }
            cli->coid = coid;
            return cli;
        }
        /* 25 ms between attempts (QNX delay(), milliseconds). */
        delay(25);
    }
    return NULL;
}

void tp_client_close(tp_client_t *cli) {
    if (cli == NULL) return;
    name_close(cli->coid);
    free(cli);
}

int tp_client_send(tp_client_t *cli, const mf_msg_t *msg,
                   mf_reply_t *reply) {
    if (MsgSend(cli->coid, msg, sizeof(*msg), reply, sizeof(*reply)) < 0)
        return -1;
    return 0;
}

int tp_client_pulse(tp_client_t *cli, const mf_msg_t *msg) {
    /* Heartbeats travel as true QNX pulses: no reply, no blocking. */
    return MsgSendPulse(cli->coid, 10 /* priority */,
                        MF_PULSE_HEARTBEAT, (int)msg->seq) == -1
               ? -1
               : 0;
}

#endif /* __QNXNTO__ */
