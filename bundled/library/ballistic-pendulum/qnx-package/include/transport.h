/*
 * transport.h - the controller <-> safety-monitor transport.
 *
 * One API, two implementations, selected at link time exactly like
 * the platform abstraction layer:
 *
 *   host build  -> src/transport_host.c
 *                  Two REAL processes talking over Unix-domain
 *                  sockets, so the protocol, heartbeat supervision
 *                  and stop authority are genuinely exercised by the
 *                  host tests (including killing the controller
 *                  process mid-motion).
 *   QNX 8.0     -> src/transport_qnx.c
 *                  Native QNX message passing: the monitor attaches
 *                  a name, the controller opens it; requests are
 *                  MsgSend / MsgReceive / MsgReply and heartbeats
 *                  are true QNX pulses (MsgSendPulse).
 *
 * Protocol rules the implementations share:
 *   - Every message except HEARTBEAT is answered with exactly one
 *     mf_reply_t. HEARTBEAT never carries a reply: the sender must
 *     use tp_client_pulse() and the receiver must not call
 *     tp_server_reply() for it.
 *   - The server serves several concurrent clients (the controller
 *     plus operator clients issuing QUERY_STATE / RESET / ESTOP).
 *     Each received message and each disconnect names its sender
 *     slot, so the monitor process can tell its registered
 *     controller apart from operators.
 */
#ifndef MIMFORGE_TRANSPORT_H
#define MIMFORGE_TRANSPORT_H

#include "safety_protocol.h"

typedef struct tp_server tp_server_t;
typedef struct tp_client tp_client_t;

/* Identifies one connected client of a server (>= 0). */
typedef int tp_sender_t;

typedef enum {
    TP_EVENT_MESSAGE = 0, /* a message arrived; msg + sender filled  */
    TP_EVENT_TIMEOUT,     /* nothing within the timeout; run checks  */
    TP_EVENT_CLIENT_JOINED, /* a new client connected; sender filled */
    TP_EVENT_CLIENT_LOST    /* a client disconnected; sender filled  */
} tp_event_t;

/* Create a server bound to `name` (a short transport-local name,
 * e.g. "mimforge_monitor"). NULL on failure. */
tp_server_t *tp_server_create(const char *name);
void tp_server_destroy(tp_server_t *srv);

/* Wait up to timeout_ms for the next event. On TP_EVENT_MESSAGE,
 * *msg holds the message and *sender its client. Replies are sent
 * with tp_server_reply() to the same sender. */
tp_event_t tp_server_recv(tp_server_t *srv, mf_msg_t *msg,
                          tp_sender_t *sender, int timeout_ms);

/* Reply to the client whose message was just received. Returns 0 on
 * success. Must not be called for HEARTBEAT messages. */
int tp_server_reply(tp_server_t *srv, tp_sender_t sender,
                    const mf_reply_t *reply);

/* Connect to a server by name, retrying briefly while it starts.
 * NULL on failure. */
tp_client_t *tp_client_connect(const char *name);
void tp_client_close(tp_client_t *cli);

/* Send a message and wait for its reply. 0 on success, -1 on a
 * transport error (e.g. the server died). */
int tp_client_send(tp_client_t *cli, const mf_msg_t *msg,
                   mf_reply_t *reply);

/* Send a fire-and-forget message (HEARTBEAT). 0 on success. */
int tp_client_pulse(tp_client_t *cli, const mf_msg_t *msg);

#endif /* MIMFORGE_TRANSPORT_H */
