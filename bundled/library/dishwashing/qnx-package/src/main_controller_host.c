/*
 * main_controller_host.c - host program: a scripted controller
 * process for the two-process safety demo (host build). It plays the
 * controller's half of the safety protocol against a running
 * mimforge_monitor_host:
 *
 *   HELLO (heartbeat 100 ms) -> MOTION_START -> heartbeat pulses for
 *   the run duration -> MOTION_END -> QUERY_STATE -> disconnect.
 *
 *   mimforge_controller_host [transport-name] [speed_um_s] [seconds]
 *
 * Try speed 250001 (one unit over the default cap) to watch the
 * monitor reject the command and latch the stop on its own.
 */
#define _POSIX_C_SOURCE 200809L

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "safety_protocol.h"
#include "transport.h"

static void sleep_ms(long ms) {
    struct timespec ts = {ms / 1000, (ms % 1000) * 1000000L};
    nanosleep(&ts, NULL);
}

static mf_msg_t make_msg(uint32_t type, uint32_t seq) {
    mf_msg_t m;
    memset(&m, 0, sizeof(m));
    m.version = MF_PROTOCOL_VERSION;
    m.type = type;
    m.seq = seq;
    return m;
}

static void show(const char *what, const mf_reply_t *r) {
    printf("  %-12s -> %s (state %s, stop %s, position %lld um)\n", what,
           mf_reply_status_name(r->status), mf_mon_state_name(r->state),
           mf_stop_reason_name(r->stop_reason),
           (long long)r->position_um);
}

int main(int argc, char **argv) {
    const char *name = (argc > 1) ? argv[1] : "mimforge_monitor";
    int32_t speed = (argc > 2) ? (int32_t)atol(argv[2]) : 150000;
    long seconds = (argc > 3) ? atol(argv[3]) : 2;
    uint32_t seq = 0;

    tp_client_t *cli = tp_client_connect(name);
    if (cli == NULL) {
        fprintf(stderr, "controller: cannot connect to monitor '%s'\n",
                name);
        return 1;
    }
    printf("controller: connected to monitor '%s'\n", name);

    mf_reply_t reply;
    mf_msg_t hello = make_msg(MF_MSG_HELLO, seq++);
    hello.arg_u32 = 100; /* heartbeat every 100 ms */
    if (tp_client_send(cli, &hello, &reply) != 0) return 1;
    show("HELLO", &reply);

    mf_msg_t start = make_msg(MF_MSG_MOTION_START, seq++);
    start.arg_speed_um_s = speed;
    start.arg_position_um = 120000; /* target: 120 mm of travel */
    if (tp_client_send(cli, &start, &reply) != 0) return 1;
    show("MOTION_START", &reply);
    if (reply.status != MF_REPLY_OK) {
        tp_client_close(cli);
        return 2;
    }

    /* Heartbeat pulses while the "motion" runs. */
    long pulses = seconds * 20; /* one every 50 ms */
    for (long i = 0; i < pulses; i++) {
        mf_msg_t hb = make_msg(MF_MSG_HEARTBEAT, seq++);
        if (tp_client_pulse(cli, &hb) != 0) return 1;
        sleep_ms(50);
    }

    mf_msg_t end = make_msg(MF_MSG_MOTION_END, seq++);
    end.arg_position_um = 120000;
    if (tp_client_send(cli, &end, &reply) != 0) return 1;
    show("MOTION_END", &reply);

    mf_msg_t query = make_msg(MF_MSG_QUERY_STATE, seq++);
    if (tp_client_send(cli, &query, &reply) != 0) return 1;
    show("QUERY_STATE", &reply);

    tp_client_close(cli);
    printf("controller: done\n");
    return 0;
}
