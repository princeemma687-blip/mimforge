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

echo "Starting QNX image ..."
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
  exit 1
fi
echo "QNX image started (mode: $START_MODE)"
pgrep -af "qemu-system" || true

getip_once() {
  local ip=""
  if [ "$START_MODE" = "sudo" ]; then
    ip=$(sudo -E env PATH="$PATH" mkqnximage --getip 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)
    if [ -z "$ip" ]; then ip=$(mkqnximage --getip 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true); fi
  else
    ip=$(mkqnximage --getip 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)
    if [ -z "$ip" ]; then ip=$(sudo -E env PATH="$PATH" mkqnximage --getip 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true); fi
  fi
  printf '%s' "$ip"
}

echo "Waiting for the QNX image IP (guest boot takes a while) ..."
QNX_IP=""
for i in $(seq 1 60); do
  QNX_IP=$(getip_once)
  if [ -n "$QNX_IP" ]; then
    echo "IP after $i tries: $QNX_IP"
    break
  fi
  if [ $((i % 6)) -eq 0 ]; then
    echo "still no IP after $i tries; qemu process and log tails:"
    pgrep -af "qemu-system" || echo "(no qemu-system process!)"
    for lf in *.log; do [ -f "$lf" ] && { echo "--- $lf (tail) ---"; tail -n 20 "$lf"; }; done
  fi
  sleep 5
done
if [ -z "$QNX_IP" ]; then
  echo "Could not determine the QNX image IP address after 5 minutes"
  ls -lh
  cat *.log 2>/dev/null || echo "(no qnximage logs)"
  exit 1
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
ssh "${SSH_OPTS[@]}" "root@$QNX_IP" 'uname -a; echo ---; pidin info' \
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
if ! scp -O "${SSH_OPTS[@]}" \
  "$BIN_DIR/mimforge_controller_qnx" \
  "$BIN_DIR/mimforge_safety_monitor_qnx" \
  "$BIN_DIR/mimforge_machine_controller_qnx" \
  "root@$QNX_IP:/tmp/"; then
  echo "scp failed; falling back to ssh-cat transfer ..."
  for b in $BINARIES; do
    ssh "${SSH_OPTS[@]}" "root@$QNX_IP" "cat > /tmp/$b" < "$BIN_DIR/$b"
  done
fi
echo "Verifying transferred sizes ..."
for b in $BINARIES; do
  host_size=$(stat -c%s "$BIN_DIR/$b")
  guest_size=$(ssh "${SSH_OPTS[@]}" "root@$QNX_IP" "wc -c < /tmp/$b" | tr -d ' \r')
  echo "$b host=$host_size guest=$guest_size"
  if [ "$host_size" != "$guest_size" ]; then
    echo "TRANSFER SIZE MISMATCH for $b"
    exit 1
  fi
done

ssh "${SSH_OPTS[@]}" "root@$QNX_IP" 'sh -s' > ../evidence/qemu-session.log 2>&1 <<'EOS'
cd /tmp
DEV="${MIMFORGE_DEV:-/dev/mimforge}"
chmod +x mimforge_controller_qnx mimforge_safety_monitor_qnx mimforge_machine_controller_qnx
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
kill $MONPID 2>/dev/null
wait $MONPID 2>/dev/null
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
kill $MONPID 2>/dev/null
wait $MONPID 2>/dev/null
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
} 2>&1 | tee ../evidence/qemu-boot.log
