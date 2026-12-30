# VPS migration runbook

The migration contract is intentionally conservative: build a new isolated profile, verify it, import the new client config, and keep the old server available for rollback. The deployment never deletes or disables the source VPS.

## Current CStoneCloud boundary

As checked in the authenticated panel on 2026-08-20, CStoneCloud provides:

- power on/off, reboot, hard power actions, VNC, OS reinstall and rescue mode;
- a reusable SSH-key list with an explicit bind action for the instance;
- Debian 12 x64 and Ubuntu 24.04 x64 images;
- an authentication selector and generated root password in the reinstall dialog.

The password is displayed in clear text. Do not put it in screenshots, shell arguments, repository files or chat. If it is exposed before reinstall, cancel and generate another value; if it was already applied, rotate it.

The public help center still does not expose a supported non-interactive VPS API or CLI for these operations:

- <https://www.cstonecloud.com/index.php?rp=%2Fannouncements%2F1%2FTOSandAUP.html>
- <https://www.cstonecloud.com/knowledgebase>

Therefore this repository automates from the first stable provider boundary: a Debian/Ubuntu host with a public IP and working root SSH. Power, reinstall, rescue and key binding remain explicit panel actions; the project does not scrape or browser-automate the authenticated panel.

## Panel handoff

1. Create or reuse an SSH public key in the panel. Never upload the private key.
2. Reinstall with a supported Debian/Ubuntu x64 image. If the authentication selector offers the saved SSH key, prefer it; otherwise use a newly generated root password.
3. Bind the saved key to the instance after reinstall if it is not already bound. Reinstall may replace `authorized_keys`, so do not assume an older binding survived.
4. From a new local terminal, verify key-only root login before running this project. Do not close the panel/VNC recovery path until this succeeds.
5. Use `--install-key` only when key binding did not produce a working login. Enter the root password interactively; never put it on the command line.

Do not test reinstall or key-removal behavior on the active node merely to validate this runbook. Confirm it during a replacement-node migration where rollback remains available.

## One-command host handoff

Prepare a local keypair once. Keep the private key local and ensure the matching `.pub` file exists beside it.

For a replacement server with the panel-bound key already verified, use the current `cstonecloud-cuii-a` profile's non-secret settings:

```bash
./deploy-vps.sh \
  --profile cstone-next \
  --host <NEW_PUBLIC_IP> \
  --ssh-key "$HOME/.ssh/cstone_ed25519" \
  --copy-config-from cstonecloud-cuii-a
```

This sequence:

1. Checks Debian/Ubuntu, x86_64/aarch64, root or passwordless sudo, and systemd before creating profile state.
2. Copies only the protocol preferences in `profiles/cstonecloud-cuii-a/deploy.conf`, resetting `CLIENT_FILE_PREFIX` to `cstone-next` and dropping connection settings and retired CDN/WARP/GCP options. It never copies `.secrets.env`, SSH keys, or generated client YAML.
3. Generates independent credentials under `profiles/cstone-next/`.
4. Creates and verifies the `mt` sudo user before disabling root/password SSH.
5. Installs the server stack and fails the deployment if any required systemd unit is inactive.
6. Generates `clash-configs/stash/cstone-next.yaml` and `clash-configs/mihomo/cstone-next.yaml` without changing the source profile's files.

If panel key binding is unavailable or unsuccessful, add `--install-key` to the deployment command. It uses `ssh-copy-id`; the root password is entered interactively and is never stored by this project. To validate an already keyed host without changing it:

```bash
./deploy-vps.sh --profile cstone-next --host <NEW_PUBLIC_IP> \
  --ssh-key "$HOME/.ssh/cstone_ed25519" --check-only
```

## Check retired services before deploying

The repository no longer manages GCP resources, CDN Tunnel, or WARP. It does not stop or delete what older versions created. Before redeploying an older server, a person must check the following:

1. **Clients.** Move devices off the `US-CDN` and `US-Reality-WARP` nodes. A server that used `CDN_ONLY=true` has no direct proxy ports open, so its clients need another server until the new deployment is verified. Deploying opens Reality, Hysteria2, and AnyTLS on the VPS IP.
2. **Services on the server.** Look for leftovers, including ones other applications may own:

   ```bash
   systemctl list-unit-files 'cloudflared*' 'warp-svc*' 'network-node-warp*'
   sudo ls -l /etc/cloudflared/env /etc/systemd/system/network-node-warp-healthcheck.timer
   ```

   Deployment and `--check-only` stop if either file in the second command exists. Other Tunnel or WARP installations are not detected. After confirming nothing uses a service, stop it and move its files away manually, then run `--check-only` again.
3. **Local profile.** Set `CDN_ENABLE`, `CDN_ONLY`, and `WARP_ENABLE` to `false` in `deploy.conf`. Any other value also stops rendering and aggregation. To take over a GCP VM as an ordinary VPS, clear `GCP_ACCOUNT` and confirm that its SSH access and cloud firewall work without the removed adapter.
4. **Cloud resources.** Review the old Tunnel, DNS record, and API token in Cloudflare, and the VM, reserved IP, disks, and firewall rules in Google Cloud. They can remain reachable or billable until someone removes them. Old credentials in `.secrets.env` are unused but not erased.

`python3 node.py validate --profile <profile>` checks the local settings without contacting the server.

## Cutover and rollback

1. Import the `cstone-next` YAML on one device and verify Reality plus at least one fallback.
2. Import it on the remaining devices only after that smoke test passes.
3. Keep the old cstone server and client profile until the new node has been stable for the chosen observation window.
4. Cancel or erase the old VPS only as a separate, explicit provider action. This repository deliberately has no automatic destroy path.

## Provider lifecycle automation later

A dedicated `providers/cstonecloud.sh` is justified only if the provider supplies a documented, non-interactive API/CLI for OS reinstall, SSH-key injection and instance/IP status. The current authenticated web controls are useful recovery and bootstrap tools, but their destructive actions and unstable UI contract make browser automation a poor default.
