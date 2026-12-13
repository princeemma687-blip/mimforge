#!/bin/bash
# Mimforge QNX CI: download + install QNX SDP 8.0 (called by the
# qnx-evidence workflow). Lives in the repo so CI fixes push
# directly - no workflow-file swap needed (13 Dec 2026).
set -eo pipefail
{
if [ -z "$QNX_USER" ] || [ -z "$QNX_PASSWORD" ]; then
  echo "QNX_USER and QNX_PASSWORD secrets must be set"
  exit 1
fi
mkdir -p "$HOME/.qnx"
echo "Logging in to myQNX ..."
curl -fsS --retry 3 --retry-delay 5 --retry-all-errors --cookie-jar "$HOME/.qnx/myqnxcookies.auth" \
  --form "userlogin=$QNX_USER" --form "password=$QNX_PASSWORD" \
  -X POST https://www.qnx.com/account/login.html > login_response.html
echo "Downloading QNX Software Center ..."
curl -fSL --retry 5 --retry-delay 5 --retry-all-errors --cookie "$HOME/.qnx/myqnxcookies.auth" \
  https://www.qnx.com/download/download/77351/qnx-setup-2.0.3-202408131717-linux.run \
  -o qnx-setup-lin.run
size=$(stat -c%s qnx-setup-lin.run)
echo "Installer size: $size bytes"
if [ "$size" -lt 50000000 ]; then
  echo "Installer download looks wrong (login may have failed)"
  head -c 500 qnx-setup-lin.run
  exit 1
fi
chmod a+x qnx-setup-lin.run
./qnx-setup-lin.run force-override disable-auto-start agree-to-license-terms "$HOME/qnxinstall"
CLT="$HOME/qnxinstall/qnxsoftwarecenter/qnxsoftwarecenter_clt"
# Licence activation (runs 1+3, 13 Dec, proved each part):
# -syncLicenseKeys alone registers NOTHING locally for this
# account ("No registered license keys" from -listLicenseKeys),
# so the key must be added explicitly. -addLicenseKey adds AND
# activates. The proven qnx-ports pattern combines sync + add
# in ONE CLT invocation, with the key supplied as the
# QNX_LICENSE_KEY secret (GitHub masks it in logs).
if [ -z "$QNX_LICENSE_KEY" ]; then
  echo "QNX_LICENSE_KEY secret must be set (myQNX License Manager key)"
  exit 1
fi
echo "Syncing and activating licence key ..."
"$CLT" -syncLicenseKeys -myqnx.user="$QNX_USER" -myqnx.password="$QNX_PASSWORD" -addLicenseKey "$QNX_LICENSE_KEY"
"$CLT" -activateAll -myqnx.user="$QNX_USER" -myqnx.password="$QNX_PASSWORD" || true
# Also activate any other synced keys the account holds.
"$CLT" -listLicenseKeys -myqnx.user="$QNX_USER" -myqnx.password="$QNX_PASSWORD" > /tmp/qnx-license-keys.txt || true
grep -oE '[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}' /tmp/qnx-license-keys.txt | sort -u > /tmp/qnx-license-key-list.txt || true
while read -r key; do
  [ -n "$key" ] || continue
  echo "::add-mask::$key"
  echo "Activating a synced licence key ..."
  "$CLT" -addLicenseKey "$key" -myqnx.user="$QNX_USER" -myqnx.password="$QNX_PASSWORD" || true
done < /tmp/qnx-license-key-list.txt
# Hard gate: at least one key must now be registered locally,
# or the baseline install will refuse exactly as in runs 1+3.
# Gate on the key-pattern count, not the warning text: local
# CLT 2.0.4 prints no warning for an empty licence store
# (verified 13 Dec), while runner CLT 2.0.3 printed one.
"$CLT" -listLicenseKeys -myqnx.user="$QNX_USER" -myqnx.password="$QNX_PASSWORD" > /tmp/qnx-license-keys-after.txt || true
key_count=$(grep -coE '[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}' /tmp/qnx-license-keys-after.txt || true)
if [ "${key_count:-0}" -lt 1 ]; then
  echo "LICENCE GATE FAILED: no licence key registered after activation"
  exit 1
fi
echo "Licence gate passed: $key_count registered key line(s) after activation"
echo "Installing SDP 8.0 baseline (this downloads several GB) ..."
# Run 5 (13 Dec) died here on a QNX-side connect timeout
# (support7.qnx.com:443) across both attempts; run 4 passed
# the same step, so this is transient server weather, not
# licence or account state. Eight attempts with growing backoff
# (120s steps capped at 1200s, Prince 13 Dec; run 6 exhausted
# 5 attempts over 29 minutes of sustained timeouts) ride out a
# longer outage. Worst case step 6 ~98 min, inside the 120-min
# job timeout with ~15 min left for the remaining steps.
# Wait for QNX's package server before mirroring (run 6, 13 Dec:
# all 5 attempts timed out on support7.qnx.com while the final
# connection test passed - the server was reachable but stalling).
# Poll the connection test for up to ~10 minutes first.
echo "Waiting for QNX package server (connection test) ..."
conn_ok=0
for poll in 1 2 3 4 5 6 7 8 9 10 11; do
  if "$CLT" -testConnections -myqnx.user="$QNX_USER" -myqnx.password="$QNX_PASSWORD" 2>&1 | tee -a evidence/sdp-conn-test.log | grep -q "Connection Test: Pass"; then
    conn_ok=1
    echo "QNX package server reachable (poll $poll)."
    break
  fi
  echo "Connection test poll $poll not passing yet; waiting 60s ..."
  sleep 60
done
if [ "$conn_ok" -ne 1 ]; then
  echo "Connection test never passed; attempting mirror anyway."
fi
mirror_ok=0
for attempt in 1 2 3 4 5 6 7 8; do
  if "$CLT" -mirror -cleanInstall -destination "$HOME/qnx800" \
    -installBaseline com.qnx.qnx800 \
    -myqnx.user="$QNX_USER" -myqnx.password="$QNX_PASSWORD"; then
    mirror_ok=1
    break
  fi
  if [ "$attempt" -lt 8 ]; then
    backoff=$((attempt * 120))
    if [ "$backoff" -gt 1200 ]; then backoff=1200; fi
    echo "Baseline mirror attempt $attempt failed; retrying in ${backoff}s ..."
    sleep "$backoff"
  fi
done
if [ "$mirror_ok" -ne 1 ]; then
  echo "Baseline mirror failed after 8 attempts; connection test follows"
  "$CLT" -testConnections -myqnx.user="$QNX_USER" -myqnx.password="$QNX_PASSWORD" || true
  exit 1
fi
echo "Installing QEMU support packages ..."
"$CLT" -installPackage com.qnx.qnx800.target.qemuvirt,com.qnx.qnx800.target.driver.virtio.devb \
  -destination "$HOME/qnx800" \
  -myqnx.user="$QNX_USER" -myqnx.password="$QNX_PASSWORD"
"$CLT" -listInstalled -destination "$HOME/qnx800" > evidence/sdp-installed-packages.txt || true
# Hard verification (run 2, 13 Dec: a masked download failure
# let this step pass with nothing installed). The SDP is only
# "installed" when its env script and qcc actually exist.
echo "Verifying SDP installation ..."
ls -la "$HOME/qnx800" || true
du -sh "$HOME/qnx800" || true
if [ ! -f "$HOME/qnx800/qnxsdp-env.sh" ]; then
  echo "SDP VERIFICATION FAILED: $HOME/qnx800/qnxsdp-env.sh missing"
  find "$HOME/qnx800" -maxdepth 3 -name 'qnxsdp-env.sh' 2>/dev/null || true
  exit 1
fi
if [ ! -x "$HOME/qnx800/host/linux/x86_64/usr/bin/qcc" ]; then
  echo "SDP VERIFICATION FAILED: qcc missing under $HOME/qnx800/host/linux/x86_64/usr/bin"
  find "$HOME/qnx800/host" -maxdepth 5 -name 'qcc' 2>/dev/null || true
  exit 1
fi
echo "SDP install finished and verified (qnxsdp-env.sh + qcc present)"
} 2>&1 | tee evidence/sdp-install.log
