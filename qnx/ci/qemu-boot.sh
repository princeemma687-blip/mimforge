#!/bin/bash
# Mimforge QNX CI: boot QNX under QEMU and run the Mimforge
# session (called by the qnx-evidence workflow). Lives in the
# repo so CI fixes push directly (13 Dec 2026).
#
# Hardened 13 Dec 2026 (pre-run-6 boot audit; run 4 died at the
# --getip grep in 2 s and no run has reached a real boot yet):
# - start mode (sudo vs user) is tracked and --getip tries the
#   matching privilege first, then the other (a sudo-started
#   guest can be invisible to a user --getip and vice versa)
# - the prestart/stop dance is gone: it could leave a QEMU
#   running and collide with the real start. A start only
#   counts when a qemu-system process actually exists.
# - libvirt network state is verified and printed; the QEMU
#   bridge-helper ACL is opened for virbr0/br0 and the helper
#   made setuid, because runimage needs bridge networking
#   before QEMU will launch at all
# - --getip waits up to 5 minutes (software-emulated boots are
#   slow) and tails the qnximage logs while waiting
# - SSH is probed with an echo marker, not `true` (a guest
#   without a true binary would look like SSH never came up),
#   with an explicit identity file and BatchMode
# - binary transfer falls back from scp to ssh-cat (works with
#   only a guest shell) and byte counts are verified
# - the guest session waits for the safety monitor to exit
#   before starting the fault-injection monitor (name-attach
#   collision), polls for /dev/mimforge, and its sanity check
#   requires the real completion markers (state=COMPLETE,
#   cycles=20, controller registered, STOP LATCHED), not just
#   non-empty logs
set -eo pipefail
source "$HOME/qnx800/qnxsdp-env.sh"
cd qnximage
SSH_OPTS=(-i "$HOME/.ssh/id_ed25519" -o StrictHostKeyChecking=no
  -o UserKnownHostsFile=/dev/null -o BatchMode=yes -o ConnectTimeout=5)
{
echo "=== Host diagnostics ==="
ls -l /dev/kvm 2>/dev/null || echo "no /dev/kvm (QEMU will use software emulation)"
if [ -e /dev/kvm ]; then sudo chmod 666 /dev/kvm 2>/dev/null || true; fi
qemu-system-x86_64 --version 2>/dev/null | head -1 || echo "qemu-system-x86_64 not found"
echo "--- bridge helper ---"
for h in /usr/lib/qemu/qemu-bridge-helper /usr/libexec/qemu-bridge-helper; do
  if [ -e "$h" ]; then ls -l "$h"; sudo chmod u+s "$h" 2>/dev/null || true; fi
done
if [ -f /etc/qemu/bridge.conf ]; then
  echo "--- /etc/qemu/bridge.conf (before) ---"; cat /etc/qemu/bridge.conf
  grep -q "allow virbr0" /etc/qemu/bridge.conf || echo "allow virbr0" | sudo tee -a /etc/qemu/bridge.conf >/dev/null
  grep -q "allow br0" /etc/qemu/bridge.conf || echo "allow br0" | sudo tee -a /etc/qemu/bridge.conf >/dev/null
  echo "--- /etc/qemu/bridge.conf (after) ---"; cat /etc/qemu/bridge.conf
fi
echo "=== qnximage contents ==="
ls -lh
echo "--- qemu_options ---"
cat output/build/qemu_options 2>/dev/null || echo "(no qemu_options file)"
for f in runimage.sh runimage output/runimage.sh; do
  if [ -f "$f" ]; then echo "--- $f (first 80 lines) ---"; head -n 80 "$f"; fi
done
echo "Starting libvirt (mkqnximage QEMU targets use bridge networking) ..."
sudo systemctl start libvirtd 2>/dev/null || true
sudo systemctl start virtqemud 2>/dev/null || true
sudo systemctl start virtnetworkd 2>/dev/null || true
sudo virsh net-start default 2>/dev/null || true
echo "--- libvirt networks ---"
sudo virsh net-list --all 2>/dev/null || virsh net-list --all 2>/dev/null || echo "(virsh net-list failed)"
echo "--- host interfaces ---"
ip -brief addr 2>/dev/null || ip addr 2>/dev/null || ifconfig 2>/dev/null || true

qemu_running() { pgrep -f "qemu-system" >/dev/null 2>&1; }

# Run 12 (14 Dec 2026) died here: the libvirt "default" network
# showed active but virbr0 itself was DOWN on that runner, so the
# guest's DHCP could never complete and no IP ever appeared
# (run 11's runner had virbr0 up and the guest got an address).
# A network being "active" in libvirt does not guarantee the
# bridge interface is administratively up, so bring it up
# explicitly and prove it in the log before starting QEMU.
ensure_bridge_up() {
  sudo ip link set virbr0 up 2>/dev/null || true
  if command -v virsh >/dev/null 2>&1; then
    if ! sudo virsh net-list 2>/dev/null | grep -q "default.*active"; then
      sudo virsh net-start default 2>/dev/null || true
    fi
  fi
  # net-start can recreate the bridge; make sure it is up again.
  sudo ip link set virbr0 up 2>/dev/null || true
  echo "--- virbr0 after ensure_bridge_up ---"
  ip -br addr show virbr0 2>/dev/null || ip addr show virbr0 2>/dev/null || echo "(virbr0 not found)"
}

start_qemu() {
  START_MODE=""
  # Redirect the QEMU start away from the step's stdout: QEMU
  # inherits the tee pipe otherwise and holds it open after the
  # session ends, hanging the step (run 7: SESSION OK at ~13:37Z,
  # step still open at cancel 14:13Z).
  if sudo -E env PATH="$PATH" mkqnximage --run=-h > ../evidence/qemu-start.log 2>&1 < /dev/null; then
    sleep 5
    if qemu_running; then START_MODE="sudo"; else echo "sudo start returned 0 but no qemu process; trying user start ..."; fi
  fi
  if [ -z "$START_MODE" ]; then
    if mkqnximage --run=-h >> ../evidence/qemu-start.log 2>&1 < /dev/null; then
      sleep 5
      if qemu_running; then START_MODE="user"; fi
    fi
  fi
  if [ -z "$START_MODE" ]; then
    echo "QEMU START FAILED (no qemu-system process after both start modes); qnximage logs follow"
    ls -lh
    cat *.log 2>/dev/null || echo "(no qnximage logs)"
    return 1
  fi
  echo "QNX image started (mode: $START_MODE)"
  pgrep -af "qemu-system" || true
  return 0
}

stop_qemu() {
  if [ -f output/qemu.pid ]; then
    kill "$(cat output/qemu.pid)" 2>/dev/null || true
  fi
  pkill -f "qemu-system" 2>/dev/null || true
  for _ in $(seq 1 10); do
    qemu_running || break
    sleep 1
  done
  pkill -9 -f "qemu-system" 2>/dev/null || true
}

# Guest MAC: read it from the running QEMU command line; fall
# back to the MAC mkqnximage uses in the run logs.
guest_mac() {
  local mac
  mac=$(pgrep -af "qemu-system" 2>/dev/null | grep -oiE 'mac=[0-9a-f:]{17}' | head -1 | cut -d= -f2 || true)
  if [ -z "$mac" ]; then mac="52:54:00:6d:e5:0e"; fi
  printf '%s' "$mac"
}

getip_mkqnximage() {
  # timeout-bounded: an unbounded --getip can block far past the
  # sleep budget (run 12's step ran 55m against a 5m design).
  local ip=""
  if [ "$START_MODE" = "sudo" ]; then
    ip=$(timeout 15 sudo -E env PATH="$PATH" mkqnximage --getip 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)
    if [ -z "$ip" ]; then ip=$(timeout 15 mkqnximage --getip 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true); fi
  else
    ip=$(timeout 15 mkqnximage --getip 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)
    if [ -z "$ip" ]; then ip=$(timeout 15 sudo -E env PATH="$PATH" mkqnximage --getip 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true); fi
  fi
  printf '%s' "$ip"
}

getip_leases() {
  # Lease-based detection: libvirt's dnsmasq lease table is the
  # ground truth for DHCP on virbr0 and does not depend on
  # mkqnximage's own bookkeeping.
  local mac="$1" ip=""
  if command -v virsh >/dev/null 2>&1; then
    ip=$(sudo virsh net-dhcp-leases default 2>/dev/null | grep -i "$mac" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)
  fi
  if [ -z "$ip" ]; then
    ip=$(sudo cat /var/lib/libvirt/dnsmasq/*.leases 2>/dev/null | grep -i "$mac" | awk '{print $3}' | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)
  fi
  printf '%s' "$ip"
}

getip_arp() {
  local mac="$1" ip=""
  ip=$(ip neigh show dev virbr0 2>/dev/null | grep -i "$mac" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)
  if [ -z "$ip" ]; then
    ip=$(arp -n 2>/dev/null | grep -i "$mac" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)
  fi
  printf '%s' "$ip"
}

getip_once() {
  local mac ip=""
  mac=$(guest_mac)
  ip=$(getip_leases "$mac")
  if [ -z "$ip" ]; then ip=$(getip_arp "$mac"); fi
  if [ -z "$ip" ]; then ip=$(getip_mkqnximage); fi
  printf '%s' "$ip"
}

dump_boot_diagnostics() {
  echo "=== Boot diagnostics (IP detection failed) ==="
  echo "--- virbr0 link state ---"
  ip -br addr show virbr0 2>/dev/null || true
  ip link show virbr0 2>/dev/null || true
  bridge link 2>/dev/null || true
  echo "--- libvirt DHCP leases ---"
  sudo virsh net-dhcp-leases default 2>/dev/null || echo "(virsh net-dhcp-leases failed)"
  for lf in /var/lib/libvirt/dnsmasq/*.leases; do
    [ -f "$lf" ] && { echo "--- $lf ---"; sudo cat "$lf" 2>/dev/null || true; }
  done
  echo "--- neighbour table (virbr0) ---"
  ip neigh show dev virbr0 2>/dev/null || true
  echo "--- guest serial log tail (output/qemu.out) ---"
  if [ -f output/qemu.out ]; then
    tail -n 100 output/qemu.out
    cp output/qemu.out ../evidence/qemu-serial.log 2>/dev/null || true
    echo "(full serial log copied to evidence/qemu-serial.log)"
  else
    echo "(no output/qemu.out)"
  fi
  echo "--- qemu process ---"
  pgrep -af "qemu-system" || echo "(no qemu-system process!)"
  ls -lh
  for lf in *.log; do [ -f "$lf" ] && { echo "--- $lf (tail) ---"; tail -n 20 "$lf"; }; done
}

detect_ip() {
  # 5-minute budget per attempt (60 x 5s); every probe inside is
  # timeout-bounded so the budget is real.
  echo "Waiting for the QNX image IP (guest boot takes a while) ..."
  QNX_IP=""
  for i in $(seq 1 60); do
    QNX_IP=$(getip_once)
    if [ -n "$QNX_IP" ]; then
      echo "IP after $i tries: $QNX_IP"
      return 0
    fi
    if [ $((i % 6)) -eq 0 ]; then
      echo "still no IP after $i tries; re-ensuring bridge and checking state:"
      sudo ip link set virbr0 up 2>/dev/null || true
      ip -br addr show virbr0 2>/dev/null || true
      pgrep -af "qemu-system" || echo "(no qemu-system process!)"
      if [ -f output/qemu.out ]; then echo "--- serial tail ---"; tail -n 10 output/qemu.out; fi
    fi
    sleep 5
  done
  return 1
}

echo "Starting QNX image (attempt 1) ..."
ensure_bridge_up
if ! start_qemu; then
  exit 1
fi
if ! detect_ip; then
  echo "IP detection failed on attempt 1; diagnostics, then one boot retry ..."
  dump_boot_diagnostics
  stop_qemu
  echo "Starting QNX image (attempt 2, after bridge re-ensure) ..."
  ensure_bridge_up
  if ! start_qemu; then
    exit 1
  fi
  if ! detect_ip; then
    echo "Could not determine the QNX image IP address after 5 minutes (attempt 2)"
    dump_boot_diagnostics
    exit 1
  fi
fi
echo "QNX_IP=$QNX_IP" | tee ../evidence/qemu-ip.txt

ssh_ok() { ssh "${SSH_OPTS[@]}" "root@$QNX_IP" 'echo SSH_OK' 2>/dev/null | grep -q SSH_OK; }

echo "Waiting for SSH ..."
SSH_UP=0
for i in $(seq 1 60); do
  if ssh_ok; then echo "SSH up after $i tries"; SSH_UP=1; break; fi
  sleep 5
done
if [ "$SSH_UP" -ne 1 ]; then
  echo "SSH never came up on the QNX image - see qnximage logs in the evidence artifacts"
  ls -lh
  cat *.log 2>/dev/null || echo "(no qnximage logs)"
  exit 1
fi
timeout 60 ssh "${SSH_OPTS[@]}" "root@$QNX_IP" 'uname -a; echo ---; pidin info' \
  | tee ../evidence/qemu-uname.txt

echo "Transferring Mimforge QNX binaries ..."
BINARIES="mimforge_controller_qnx mimforge_safety_monitor_qnx mimforge_machine_controller_qnx"
# The qcc step builds in qnx/ (cd qnx && make -f Makefile.qnx), so
# from qnximage/ the binaries are at ../qnx/, not ../ (run 11 died
# here: scp and the ssh-cat fallback both looked at ../). Resolve
# the directory instead of assuming it, and fail loudly with a
# listing if the binaries are nowhere expected.
BIN_DIR=""
for d in ../qnx .. .; do
  if [ -f "$d/mimforge_controller_qnx" ] && [ -f "$d/mimforge_safety_monitor_qnx" ] && [ -f "$d/mimforge_machine_controller_qnx" ]; then
    BIN_DIR="$d"
    break
  fi
done
if [ -z "$BIN_DIR" ]; then
  echo "ERROR: Mimforge QNX binaries not found in ../qnx, .. or . (cwd: $(pwd))"
  ls -l .. ../qnx 2>/dev/null || true
  exit 1
fi
echo "Using Mimforge QNX binaries from $BIN_DIR"
ls -l "$BIN_DIR/mimforge_controller_qnx" "$BIN_DIR/mimforge_safety_monitor_qnx" "$BIN_DIR/mimforge_machine_controller_qnx"
if ! timeout 300 scp -O "${SSH_OPTS[@]}" \
  "$BIN_DIR/mimforge_controller_qnx" \
  "$BIN_DIR/mimforge_safety_monitor_qnx" \
  "$BIN_DIR/mimforge_machine_controller_qnx" \
  "root@$QNX_IP:/tmp/"; then
  echo "scp failed; falling back to ssh-cat transfer ..."
  for b in $BINARIES; do
    timeout 120 ssh "${SSH_OPTS[@]}" "root@$QNX_IP" "cat > /tmp/$b" < "$BIN_DIR/$b"
  done
fi
echo "Verifying transferred sizes ..."
for b in $BINARIES; do
  host_size=$(stat -c%s "$BIN_DIR/$b")
  guest_size=$(timeout 60 ssh "${SSH_OPTS[@]}" "root@$QNX_IP" "wc -c < /tmp/$b" | tr -d ' \r')
  echo "$b host=$host_size guest=$guest_size"
  if [ "$host_size" != "$guest_size" ]; then
    echo "TRANSFER SIZE MISMATCH for $b"
    exit 1
  fi
done

# Bounded session: run 13 hung inside the guest session after the
# fault-injection stop latched (monitor2.log ends at "watchdog pulse
# expiry #1", no SESSION OK) and the unbounded ssh burned the whole
# 120-minute job budget before GitHub cancelled step 10. The session
# normally takes ~4 minutes (guest clock ~2x slow); 900 s is a
# generous bound. On timeout, dump guest process state + logs so the
# hang is diagnosable from the artifact, then fail fast.
SESSION_RC=0
timeout 900 ssh "${SSH_OPTS[@]}" "root@$QNX_IP" 'sh -s' > ../evidence/qemu-session.log 2>&1 <<'EOS' || SESSION_RC=$?
cd /tmp
DEV="${MIMFORGE_DEV:-/dev/mimforge}"
chmod +x mimforge_controller_qnx mimforge_safety_monitor_qnx mimforge_machine_controller_qnx
# Bounded process stop (run 13: an unbounded kill/wait on the
# fault-injection monitor never returned; run 15: the monitor was
# REPLY-blocked inside spawn with a loading child SEND-blocked to
# it, and wait never returned even after SIGKILL grace, burning
# the 900 s session timeout). TERM first, SIGKILL after a 10 s
# grace, then poll for exit for at most 30 s; if the process
# still has not exited, log it and proceed — teardown of one
# process must never burn the whole session. Polling uses
# kill -0 plus a pidin zombie/dead check (a zombie still answers
# kill -0, but wait on a zombie returns instantly, so the final
# wait is only taken once the process is zombie or gone).
stop_bounded() {
  _pid="$1"
  _name="$2"
  kill "$_pid" 2>/dev/null
  ( sleep 10; kill -9 "$_pid" 2>/dev/null ) &
  _wpid=$!
  _exited=0
  _i=0
  while [ $_i -lt 30 ]; do
    if ! kill -0 "$_pid" 2>/dev/null; then _exited=1; break; fi
    if pidin -p "$_pid" 2>/dev/null | grep -qiE "zombie|dead"; then _exited=1; break; fi
    sleep 1
    _i=$((_i + 1))
  done
  kill "$_wpid" 2>/dev/null
  if [ "$_exited" -eq 1 ]; then
    wait "$_pid" 2>/dev/null
    echo "$_name stopped (wait rc $?)"
  else
    echo "WARNING: $_name (pid $_pid) did not exit within 30 s of TERM/SIGKILL; proceeding without wait (run-15 teardown bound)"
    pidin -p "$_pid" 2>/dev/null || pidin 2>/dev/null | grep -E " $_pid |mimforge|Loading" || true
  fi
}
echo "=== Normal two-process session ==="
./mimforge_safety_monitor_qnx > monitor.log 2>&1 &
MONPID=$!
sleep 3
./mimforge_machine_controller_qnx 2.0 > controller.log 2>&1 &
CONPID=$!
( sleep 180; kill $CONPID 2>/dev/null ) &
WATCHDOG=$!
DEV_SEEN=0
i=0
while [ $i -lt 15 ]; do
  if [ -e "$DEV" ]; then DEV_SEEN=1; break; fi
  sleep 1
  i=$((i + 1))
done
echo "--- $DEV (while controller is running) ---"
ls -l "$DEV" || echo "$DEV not present while controller running"
wait $CONPID
echo "controller exit: $?"
kill $WATCHDOG 2>/dev/null
echo "--- controller.log ---"
cat controller.log
echo "--- monitor.log ---"
cat monitor.log
stop_bounded $MONPID "monitor"
echo "monitor stopped (name freed for fault-injection monitor)"
echo "=== Fault injection: kill controller mid-run ==="
./mimforge_safety_monitor_qnx > monitor2.log 2>&1 &
MONPID=$!
sleep 3
./mimforge_machine_controller_qnx 2.0 > controller2.log 2>&1 &
CONPID=$!
sleep 9
kill -9 $CONPID
echo "controller killed (pid $CONPID)"
sleep 6
echo "--- controller2.log ---"
cat controller2.log
echo "--- monitor2.log (expect latched stop after heartbeat loss) ---"
cat monitor2.log
# Give the bounded respawn supervisor a bounded window to act and
# prove it in the log (run 13's log stopped before any respawn
# line). Poll for the respawn evidence, then dump the final log.
echo "--- waiting (bounded, 20 s) for respawn evidence ---"
i=0
while [ $i -lt 20 ]; do
  if grep -q "controller respawned" monitor2.log 2>/dev/null; then break; fi
  if grep -q "stop latch cleared for respawned controller" monitor2.log 2>/dev/null; then break; fi
  sleep 1
  i=$((i + 1))
done
echo "respawn wait finished after $i s"
echo "--- monitor2.log (final) ---"
cat monitor2.log
# Stop any respawned controller first (it is the monitor's child,
# not this shell's job, and must not outlive the session or hold
# the ssh channel open), then stop the monitor bounded.
slay -9 mimforge_machine_controller_qnx 2>/dev/null
sleep 1
stop_bounded $MONPID "fault-injection monitor"
# The monitor may have spawned restart #2 between the slay above
# and its own exit; clear any late respawn so no stray controller
# outlives the session.
slay -9 mimforge_machine_controller_qnx 2>/dev/null
sleep 1
echo "=== Standalone controller demo ==="
./mimforge_controller_qnx 2.0 > standalone.log 2>&1 &
CPID=$!
( sleep 180; kill $CPID 2>/dev/null ) &
WATCHDOG=$!
wait $CPID
echo "standalone exit: $?"
kill $WATCHDOG 2>/dev/null
echo "--- standalone.log ---"
cat standalone.log
echo "=== Session sanity check ==="
FAIL=0
if ! grep -q "state=COMPLETE" controller.log; then echo "ERROR: controller.log lacks state=COMPLETE"; FAIL=1; fi
if ! grep -q "cycles=20" controller.log; then echo "ERROR: controller.log lacks cycles=20"; FAIL=1; fi
if ! grep -q "controller registered" monitor.log; then echo "ERROR: monitor.log lacks controller registration"; FAIL=1; fi
if [ "$DEV_SEEN" -ne 1 ]; then echo "ERROR: $DEV never appeared while controller ran"; FAIL=1; fi
if ! grep -q "STOP LATCHED" monitor2.log; then echo "ERROR: monitor2.log lacks STOP LATCHED after controller kill"; FAIL=1; fi
if ! grep -q "state=COMPLETE" standalone.log; then echo "ERROR: standalone.log lacks state=COMPLETE"; FAIL=1; fi
if [ "$FAIL" -ne 0 ]; then
  echo "SESSION FAILED sanity check (logs above are the evidence)"
  exit 1
fi
echo "SESSION OK: normal session completed 20 cycles, /dev/mimforge served, fault stop latched, standalone completed"
EOS
cat ../evidence/qemu-session.log
if [ "$SESSION_RC" -eq 124 ]; then
  echo "SESSION TIMEOUT: guest session exceeded 900 s (run-13 hang class); dumping guest state ..."
  timeout 30 ssh "${SSH_OPTS[@]}" "root@$QNX_IP" \
    'echo "=== pidin ==="; pidin; echo "=== monitor2.log ==="; cat /tmp/monitor2.log 2>/dev/null; echo "=== controller2.log ==="; cat /tmp/controller2.log 2>/dev/null; echo "=== standalone.log ==="; cat /tmp/standalone.log 2>/dev/null' \
    > ../evidence/qemu-timeout-diagnostics.log 2>&1 || true
  cat ../evidence/qemu-timeout-diagnostics.log
  echo "SESSION FAILED: timeout (see evidence/qemu-timeout-diagnostics.log)"
  exit 1
fi
if [ "$SESSION_RC" -ne 0 ]; then
  echo "SESSION FAILED: guest session exit code $SESSION_RC (see evidence/qemu-session.log)"
  exit 1
fi
echo "Guest session completed with exit code 0"
} 2>&1 | tee ../evidence/qemu-boot.log
