# Makefile - host build for the Mimforge QNX target components.
#
# Builds the generic controller core + host platform layer + test
# harnesses with the system gcc and runs them. This is the HOST build
# only: it proves the component logic on Linux - the timing
# controller with a virtual clock, and the two-process safety
# architecture (monitor + controller as real processes over a socket
# transport). The QNX SDP 8.0 target build lives in Makefile.qnx and
# has NOT been run (no SDP installed; see README.md).
#
#   make        build the test harnesses
#   make test   build and run them
#   make demo   build the two-process host demo programs
#   make clean

CC      ?= gcc
CFLAGS  ?= -std=c99 -Wall -Wextra -Werror -O2 -Iinclude
BUILD   := build
BIN     := $(BUILD)/test_timing_controller
BIN2    := $(BUILD)/test_safety
SRC     := src/timing_controller.c src/platform_host.c
SRC2    := src/timing_controller.c src/platform_host.c \
           src/safety_protocol.c src/safety_monitor.c src/rt_stats.c \
           src/rt_services.c \
           src/devctl_server.c src/transport_host.c src/monitor_process.c
HDRS    := include/timing_controller.h include/platform.h \
           include/platform_host.h include/safety_protocol.h \
           include/safety_monitor.h include/rt_stats.h \
           include/rt_services.h \
           include/mimforge_devctl.h include/transport.h \
           include/monitor_process.h

BIN3    := $(BUILD)/test_rt_services
SRC3    := src/rt_services.c src/safety_monitor.c src/safety_protocol.c \
           src/platform_host.c

all: $(BIN) $(BIN2) $(BIN3)

$(BIN): $(SRC) tests/test_timing_controller.c $(HDRS) | $(BUILD)
	$(CC) $(CFLAGS) -o $@ $(SRC) tests/test_timing_controller.c -lm

$(BIN2): $(SRC2) tests/test_safety.c $(HDRS) | $(BUILD)
	$(CC) $(CFLAGS) -o $@ $(SRC2) tests/test_safety.c -lm -pthread

$(BUILD):
	mkdir -p $(BUILD)

$(BIN3): $(SRC3) tests/test_rt_services.c $(HDRS) | $(BUILD)
	$(CC) $(CFLAGS) -o $@ $(SRC3) tests/test_rt_services.c -lm -pthread

test: $(BIN) $(BIN2) $(BIN3)
	./$(BIN)
	./$(BIN2)
	./$(BIN3)

# Two-process host demo: run the monitor in one terminal, the
# controller in another.
#   build/mimforge_monitor_host
#   build/mimforge_controller_host mimforge_monitor 150000 2
demo: $(BUILD)/mimforge_monitor_host $(BUILD)/mimforge_controller_host

$(BUILD)/mimforge_monitor_host: src/main_safety_monitor.c \
        src/monitor_process.c src/safety_monitor.c src/safety_protocol.c \
        src/rt_services.c \
        src/transport_host.c src/platform_host_realtime.c $(HDRS) | $(BUILD)
	$(CC) $(CFLAGS) -o $@ src/main_safety_monitor.c src/monitor_process.c \
	    src/safety_monitor.c src/safety_protocol.c src/rt_services.c \
	    src/transport_host.c \
	    src/platform_host_realtime.c -pthread

$(BUILD)/mimforge_controller_host: src/main_controller_host.c \
        src/transport_host.c src/safety_protocol.c $(HDRS) | $(BUILD)
	$(CC) $(CFLAGS) -o $@ src/main_controller_host.c src/transport_host.c \
	    src/safety_protocol.c

clean:
	rm -rf $(BUILD)

.PHONY: all test demo clean
