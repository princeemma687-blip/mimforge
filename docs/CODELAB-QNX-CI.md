# Codelab: Build and Boot QNX 8.0 in GitHub Actions CI

**Goal:** cross-compile a QNX 8.0 application with the real `qcc`
compiler and run it on QNX 8.0 under QEMU — entirely inside a GitHub
Actions runner, with downloadable evidence at the end. No local SDP
install, no board, no 7 GB download on your own connection.

This is the exact route Mimforge uses (`.github/workflows/qnx-evidence.yml`
plus the scripts in `qnx/ci/` of the exported package). It produced a
clean-green evidence run on 13 Dec 2026: SDP 8.0 installed and verified
in 3m36s, three QNX ELF binaries built with `qcc`, QNX 8.0.0 booted
under QEMU, and a two-process safety session completed with fault
injection.

## What you need

- A GitHub repository (public or private).
- A free myQNX account and a QNX SDP 8.0 non-commercial licence key
  (from the QNX License Manager).
- A QNX application with a `Makefile.qnx` (or any build that calls
  `qcc -Vgcc_ntox86_64`).

## Step 1 — Add the secrets

In your repo: **Settings → Secrets and variables → Actions → New
repository secret**. Add three secrets:

| Secret | Value |
|---|---|
| `QNX_USER` | your myQNX account email |
| `QNX_PASSWORD` | your myQNX password |
| `QNX_LICENSE_KEY` | your SDP 8.0 licence key |

Secrets never appear in logs if you pass them through `env:` (GitHub
masks them). Never hardcode them in YAML.

## Step 2 — Install the SDP on the runner

The SDP is distributed through QNX Software Center (QSC). The
headless install sequence our script (`ci/sdp-install.sh`) performs:

1. Download the QSC installer (`qnx-setup`) and install QSC itself.
2. Log in with the QSC command-line tool using `QNX_USER` /
   `QNX_PASSWORD`.
3. Add and activate the licence key (`-addLicenseKey` performs both
   the add and the activation; verify the licence gate by checking
   the key pattern is present in the licence file).
4. Mirror the SDP 8.0 packages (this is the slow step — the QNX
   servers occasionally time out, so the script retries with
   backoff: up to 8 attempts, delay growing by 120 s, capped at
   1200 s).
5. Install the QEMU target packages.
6. **Hard-verify** the result: `qnxsdp-env.sh` exists and `qcc -V`
   lists `gcc_ntox86_64`. Fail the job here if not — every later
   step depends on it.

Key lesson: do the licence gate *before* the long mirror step. A
licence failure discovered after 20 minutes of mirroring wastes the
whole run.

## Step 3 — Cross-build with qcc

```yaml
- name: Cross-build with qcc
  run: |
    source "$HOME/qnx800/qnxsdp-env.sh"
    qcc -V | tee evidence/qcc-version.txt
    make -f Makefile.qnx 2>&1 | tee evidence/qcc-build.log
    file mimforge_*_qnx | tee evidence/binary-file-types.txt
```

`file` should report QNX ELF executables (interpreter
`/usr/lib/ldqnx-64.so.2`). Save the build log and file types as
evidence — they are your proof the binaries are real QNX builds.

## Step 4 — Build the QEMU image

`mkqnximage` builds a bootable QNX image with SSH access:

```bash
mkqnximage --ssh-ident="$HOME/.ssh/id_ed25519.pub" --ip=dhcp --build \
  --type=qemu --hostname=qnx8 --data-size=1000 --sys-size=1000
```

One gotcha we hit: stock QNX 8.0 images can fail to start `sshd`
because the OpenSSH session helpers are not where `sshd` looks
(`/usr/libexec`). Two IFS symlinks in a `mkqnximage` snippet fix it:

```
[type=link] /usr/libexec/sshd-session=/system/__BIN_PATH__/sshd-session
[type=link] /usr/libexec/sshd-auth=/system/__BIN_PATH__/sshd-auth
```

## Step 5 — Boot, transfer, run

Our `ci/qemu-boot.sh` does this defensively (each step has a timeout
and a log, because a hung boot otherwise burns the whole job):

1. Start the image, discover the guest IP (matched-privilege
   `getip` loop — QEMU user networking needs the right privilege
   level to see the lease).
2. Probe SSH until the guest answers with a marker command.
3. Transfer the binaries (`scp`, with an `ssh-cat` fallback) and
   verify byte sizes on the guest.
4. Run the session on the guest: start the safety monitor first,
   then the controller; capture `uname`, the session log, and the
   fault-injection result.
5. Sanity-check the session log for the expected markers
   (registration, completion, latched stop) before declaring
   success — a green job with a dead session is worse than a red
   one, because it lies.

Redirect QEMU's own output to a log file rather than piping it
through `tee`: a pipe held open by the QEMU process can hang the
step long after the session finished (we lost a run to exactly
this).

## Step 6 — Upload the evidence

```yaml
- name: Upload QNX evidence
  if: always()
  uses: actions/upload-artifact@v4
  with:
    name: qnx-evidence
    path: evidence/
```

`if: always()` matters: failed runs produce the most useful logs.

## What "good" looks like

Our verified run produced: `QNX qnx8 8.0.0 x86pc x86_64` from
`uname`; a two-process session completing 20 cycles
(`state=COMPLETE cycles=20 edges=41 rejected=0`); `/dev/mimforge`
served while the controller ran; killing the controller mid-motion
latched the stop (`STOP LATCHED (HEARTBEAT_LOST)`).

Timing honesty: under QEMU software emulation the guest clock ran
~2× slow (measured mean period 4.004 s against a 2.0 s target,
jitter 0.000011 s; the 2 ms control loop recorded deadline misses
with worst lateness 0.655 ms). Report emulation numbers as
emulation numbers — functional safety behaviour held exactly as
designed, and that is the claim the evidence supports.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Licence gate fails | Key not activated | Use `-addLicenseKey` (add + activate), then re-check |
| Mirror step times out | QNX server flakiness | Retry with growing backoff (cap total wait) |
| `sshd` never starts | OpenSSH helpers misplaced | Add the `/usr/libexec` IFS symlinks (Step 4) |
| Boot step hangs after session ends | QEMU holding a `tee` pipe | Redirect QEMU output to a file |
| Guest IP never found | Privilege mismatch on lease lookup | Run `getip` at the same privilege as the QEMU process |

## Files in this repo

- `.github/workflows/qnx-evidence.yml` — the workflow.
- `exports/qnx-package/ci/sdp-install.sh` — SDP install with licence
  gate and mirror backoff.
- `exports/qnx-package/ci/qemu-boot.sh` — boot, transfer, session,
  sanity checks.
- `exports/qnx-package/Makefile.qnx` — the `qcc` build.
