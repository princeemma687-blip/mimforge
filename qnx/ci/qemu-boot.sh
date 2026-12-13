#!/bin/bash
# Mimforge QNX CI: boot QNX under QEMU and run the Mimforge
# session (called by the qnx-evidence workflow). Lives in the
# repo so CI fixes push directly (13 Dec 2026).
set -eo pipefail
source "$HOME/qnx800/qnxsdp-env.sh"
cd qnximage
# Run 4 (13 Dec) failed this step in 2 seconds with no QEMU logs:
# the --getip grep found no IP (guest not booted yet) and, under
# pipefail + bash -e, the assignment itself killed the step before
# the empty-IP guard could run. Fixes: tee the whole step to
# evidence, print host diagnostics, guard the QEMU start with a
# fallback, and retry --getip while the guest boots.
{
echo "=== Host diagnostics ==="
ls -l /dev/kvm 2>/dev/null || echo "no /dev/kvm (QEMU will use software emulation)"
qemu-system-x86_64 --version 2>/dev/null | head -1 || echo "qemu-system-x86_64 not found"
echo "=== qnximage contents ==="
ls -lh
echo "Starting libvirt default network (mkqnximage targets may expect it) ..."
sudo systemctl start libvirtd 2>/dev/null || true
sudo virsh net-start default 2>/dev/null || true
echo "Prestart to set up networking as non-root ..."
mkqnximage --run=-h || true
mkqnximage --stop || true
echo "Starting QNX image ..."
if ! sudo -E env PATH="$PATH" mkqnximage --run=-h; then
  echo "sudo mkqnximage --run failed; trying without sudo ..."
  if ! mkqnximage --run=-h; then
    echo "QEMU START FAILED both ways; qnximage logs follow"
    ls -lh
    cat *.log 2>/dev/null || echo "(no qnximage logs)"
    exit 1
  fi
fi
echo "Waiting for the QNX image IP (guest boot takes a while) ..."
QNX_IP=""
for i in $(seq 1 24); do
  QNX_IP=$(sudo -E env PATH="$PATH" mkqnximage --getip 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)
  if [ -n "$QNX_IP" ]; then
    echo "IP after $i tries: $QNX_IP"
    break
  fi
  sleep 5
done
if [ -z "$QNX_IP" ]; then
  echo "Could not determine the QNX image IP address after 2 minutes"
  ls -lh
  cat *.log 2>/dev/null || echo "(no qnximage logs)"
  exit 1
fi
echo "QNX_IP=$QNX_IP" | tee ../evidence/qemu-ip.txt
echo "Waiting for SSH ..."
for i in $(seq 1 40); do
  if ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 "root@$QNX_IP" true 2>/dev/null; then
    echo "SSH up after $i tries"
    break
  fi
  sleep 5
done
if ! ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 "root@$QNX_IP" true 2>/dev/null; then
  echo "SSH never came up on the QNX image - see qnximage logs in the evidence artifacts"
  ls -lh
  cat *.log 2>/dev/null || echo "(no qnximage logs)"
  exit 1
fi
ssh -o StrictHostKeyChecking=no "root@$QNX_IP" 'uname -a; echo ---; pidin info' \
  | tee ../evidence/qemu-uname.txt
scp -O -o StrictHostKeyChecking=no \
  ../qnx/mimforge_controller_qnx \
  ../qnx/mimforge_safety_monitor_qnx \
  ../qnx/mimforge_machine_controller_qnx \
  "root@$QNX_IP:/tmp/"
ssh -o StrictHostKeyChecking=no "root@$QNX_IP" 'sh -s' > ../evidence/qemu-session.log 2>&1 <<'EOS'
cd /tmp
chmod +x mimforge_controller_qnx mimforge_safety_monitor_qnx mimforge_machine_controller_qnx
echo "=== Normal two-process session ==="
./mimforge_safety_monitor_qnx > monitor.log 2>&1 &
MONPID=$!
sleep 2
./mimforge_machine_controller_qnx 2.0 > controller.log 2>&1 &
CONPID=$!
( sleep 150; kill $CONPID 2>/dev/null ) &
WATCHDOG=$!
sleep 5
echo "--- /dev/mimforge (while controller is running) ---"
ls -l /dev/mimforge || echo "/dev/mimforge not present while controller running"
wait $CONPID
echo "controller exit: $?"
kill $WATCHDOG 2>/dev/null
echo "--- controller.log ---"
cat controller.log
echo "--- monitor.log ---"
cat monitor.log
kill $MONPID 2>/dev/null
sleep 1
echo "=== Fault injection: kill controller mid-run ==="
./mimforge_safety_monitor_qnx > monitor2.log 2>&1 &
MONPID=$!
sleep 2
./mimforge_machine_controller_qnx 2.0 > controller2.log 2>&1 &
CONPID=$!
sleep 9
kill -9 $CONPID
echo "controller killed (pid $CONPID)"
sleep 4
echo "--- controller2.log ---"
cat controller2.log
echo "--- monitor2.log (expect latched stop after heartbeat loss) ---"
cat monitor2.log
kill $MONPID 2>/dev/null
echo "=== Standalone controller demo ==="
./mimforge_controller_qnx 2.0 &
CPID=$!
( sleep 150; kill $CPID 2>/dev/null ) &
WATCHDOG=$!
wait $CPID
echo "standalone exit: $?"
kill $WATCHDOG 2>/dev/null
echo "=== Session sanity check ==="
if [ ! -s controller.log ]; then
  echo "ERROR: controller.log is empty - the session did not really run"
  exit 1
fi
if [ ! -s monitor.log ]; then
  echo "ERROR: monitor.log is empty - the safety monitor did not really run"
  exit 1
fi
echo "SESSION OK: controller and monitor both produced output"
EOS
cat ../evidence/qemu-session.log
} 2>&1 | tee ../evidence/qemu-boot.log
