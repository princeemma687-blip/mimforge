/*
 * transport_host.c - host implementation of the controller <->
 * safety-monitor transport (see transport.h).
 *
 * Two real processes talk over a Unix-domain stream socket in the
 * Linux abstract namespace (the name is prefixed "mf-"; abstract
 * addresses need no filesystem cleanup). The server keeps up to
 * TP_MAX_CLIENTS concurrent connections - the controller plus
 * operator clients - and reports joins, messages, timeouts and
 * disconnects as transport events, mirroring what the QNX
 * implementation surfaces from MsgReceive / pulses.
 *
 * Messages are the fixed-size protocol structs; framing on the
 * stream is read-exact / write-exact of one struct per message.
 */
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE

#include "transport.h"

#include <errno.h>
#include <poll.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#define TP_MAX_CLIENTS 4

struct tp_server {
    int listen_fd;
    int client_fd[TP_MAX_CLIENTS];
};

struct tp_client {
    int fd;
};

static int make_address(const char *name, struct sockaddr_un *addr,
                        socklen_t *len) {
    memset(addr, 0, sizeof(*addr));
    addr->sun_family = AF_UNIX;
    /* Abstract namespace: first byte NUL, then "mf-" + name. */
    size_t nlen = strlen(name);
    if (nlen + 4 > sizeof(addr->sun_path)) return -1;
    addr->sun_path[0] = '\0';
    memcpy(addr->sun_path + 1, "mf-", 3);
    memcpy(addr->sun_path + 4, name, nlen);
    *len = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 4 + nlen);
    return 0;
}

static int read_exact(int fd, void *buf, size_t len) {
    char *p = (char *)buf;
    size_t got = 0;
    while (got < len) {
        ssize_t n = recv(fd, p + got, len - got, 0);
        if (n == 0) return -1; /* peer closed */
        if (n < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        got += (size_t)n;
    }
    return 0;
}

static int write_exact(int fd, const void *buf, size_t len) {
    const char *p = (const char *)buf;
    size_t sent = 0;
    while (sent < len) {
        ssize_t n = send(fd, p + sent, len - sent, MSG_NOSIGNAL);
        if (n < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        sent += (size_t)n;
    }
    return 0;
}

tp_server_t *tp_server_create(const char *name) {
    tp_server_t *srv = (tp_server_t *)calloc(1, sizeof(*srv));
    if (srv == NULL) return NULL;
    for (int i = 0; i < TP_MAX_CLIENTS; i++) srv->client_fd[i] = -1;

    srv->listen_fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (srv->listen_fd < 0) {
        free(srv);
        return NULL;
    }
    struct sockaddr_un addr;
    socklen_t len;
    if (make_address(name, &addr, &len) != 0 ||
        bind(srv->listen_fd, (struct sockaddr *)&addr, len) != 0 ||
        listen(srv->listen_fd, TP_MAX_CLIENTS) != 0) {
        close(srv->listen_fd);
        free(srv);
        return NULL;
    }
    return srv;
}

void tp_server_destroy(tp_server_t *srv) {
    if (srv == NULL) return;
    for (int i = 0; i < TP_MAX_CLIENTS; i++)
        if (srv->client_fd[i] >= 0) close(srv->client_fd[i]);
    if (srv->listen_fd >= 0) close(srv->listen_fd);
    free(srv);
}

tp_event_t tp_server_recv(tp_server_t *srv, mf_msg_t *msg,
                          tp_sender_t *sender, int timeout_ms) {
    struct pollfd fds[1 + TP_MAX_CLIENTS];
    int slot_of_fd[1 + TP_MAX_CLIENTS];

    fds[0].fd = srv->listen_fd;
    fds[0].events = POLLIN;
    fds[0].revents = 0;
    slot_of_fd[0] = -1;
    int nfds = 1;
    for (int i = 0; i < TP_MAX_CLIENTS; i++) {
        if (srv->client_fd[i] >= 0) {
            fds[nfds].fd = srv->client_fd[i];
            fds[nfds].events = POLLIN;
            fds[nfds].revents = 0;
            slot_of_fd[nfds] = i;
            nfds++;
        }
    }

    int ready;
    do {
        ready = poll(fds, (nfds_t)nfds, timeout_ms);
    } while (ready < 0 && errno == EINTR);
    if (ready <= 0) return TP_EVENT_TIMEOUT;

    /* A pending connection is reported before queued messages so the
     * owner learns about every client. */
    if (fds[0].revents & POLLIN) {
        int fd = accept(srv->listen_fd, NULL, NULL);
        if (fd >= 0) {
            for (int i = 0; i < TP_MAX_CLIENTS; i++) {
                if (srv->client_fd[i] < 0) {
                    srv->client_fd[i] = fd;
                    *sender = i;
                    return TP_EVENT_CLIENT_JOINED;
                }
            }
            close(fd); /* full: refuse the connection */
        }
    }

    for (int k = 1; k < nfds; k++) {
        if (fds[k].revents & (POLLIN | POLLHUP | POLLERR)) {
            int slot = slot_of_fd[k];
            if (read_exact(srv->client_fd[slot], msg, sizeof(*msg)) != 0) {
                close(srv->client_fd[slot]);
                srv->client_fd[slot] = -1;
                *sender = slot;
                return TP_EVENT_CLIENT_LOST;
            }
            *sender = slot;
            return TP_EVENT_MESSAGE;
        }
    }
    return TP_EVENT_TIMEOUT;
}

int tp_server_reply(tp_server_t *srv, tp_sender_t sender,
                    const mf_reply_t *reply) {
    if (sender < 0 || sender >= TP_MAX_CLIENTS) return -1;
    int fd = srv->client_fd[sender];
    if (fd < 0) return -1;
    return write_exact(fd, reply, sizeof(*reply));
}

tp_client_t *tp_client_connect(const char *name) {
    struct sockaddr_un addr;
    socklen_t len;
    if (make_address(name, &addr, &len) != 0) return NULL;

    /* Retry briefly: the server process may still be starting. */
    for (int attempt = 0; attempt < 80; attempt++) {
        int fd = socket(AF_UNIX, SOCK_STREAM, 0);
        if (fd < 0) return NULL;
        if (connect(fd, (struct sockaddr *)&addr, len) == 0) {
            tp_client_t *cli = (tp_client_t *)calloc(1, sizeof(*cli));
            if (cli == NULL) {
                close(fd);
                return NULL;
            }
            cli->fd = fd;
            return cli;
        }
        close(fd);
        {
            struct timespec ts = {0, 25000000L}; /* 25 ms */
            nanosleep(&ts, NULL);
        }
    }
    return NULL;
}

void tp_client_close(tp_client_t *cli) {
    if (cli == NULL) return;
    if (cli->fd >= 0) close(cli->fd);
    free(cli);
}

int tp_client_send(tp_client_t *cli, const mf_msg_t *msg,
                   mf_reply_t *reply) {
    if (write_exact(cli->fd, msg, sizeof(*msg)) != 0) return -1;
    if (read_exact(cli->fd, reply, sizeof(*reply)) != 0) return -1;
    return 0;
}

int tp_client_pulse(tp_client_t *cli, const mf_msg_t *msg) {
    return write_exact(cli->fd, msg, sizeof(*msg));
}
