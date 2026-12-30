# Provider Onboarding

Use one profile per server. A profile name is a local namespace for the server's address, generated credentials, client YAML, and optional SSH key; it is not a provider account password.

## Existing Debian/Ubuntu VPS

1. Install Debian 12/13 64-bit or Ubuntu 24.04 LTS.
2. Prefer binding a saved public key in the provider panel, then verify root key login from a new terminal. If that fails, use the provider's root password interactively with `--install-key`. Keep the private key on the local machine only.
3. Run the generic VPS entry point with an explicit, unique profile name. For a CStoneCloud replacement that should inherit the current profile's non-secret settings:

```bash
./deploy-vps.sh --profile cstone-next --host <VPS_PUBLIC_IP> \
  --ssh-key "$HOME/.ssh/cstone_ed25519" \
  --copy-config-from cstonecloud-cuii-a
```

Add `--install-key` only if the provider did not install the public key. Use a different profile for every server, for example `cstonecloud-cuii-a`, `cstone-next`, or `new-york-01`. Do not run `./deploy-vps.sh` without a profile. Copying a profile resets `CLIENT_FILE_PREFIX` and drops connection settings and retired `CDN_*`, `WARP_*`, and `GCP_*` options. If the source profile still enables a retired CDN or WARP switch, set it to `false` there first; the copy is rejected otherwise.

If a local TUN/VPN intercepts SSH traffic, pass the physical interface explicitly, for example `--ssh-interface en0`. This applies `BindInterface` to both SSH and SCP without changing the server or disabling the local proxy.

Connection options are saved automatically in `profiles/<profile>/connection.conf`. Later runs only need `./deploy-vps.sh --profile <profile>`; explicit CLI options take precedence. Credentials remain in `.secrets.env` and need not be memorized. `python3 node.py status --profile <profile>` shows their location without showing their values.

The first run creates `profiles/<profile>/deploy.conf` and `.secrets.env`, secures the host, creates the `mt` sudo user, installs the shared protocols, and writes:

```text
clash-configs/stash/<profile>.yaml
clash-configs/mihomo/<profile>.yaml
```

After the first successful run, root login is disabled and `mt` is the maintenance user:

```bash
ssh -i "$HOME/.ssh/cstone_ed25519" mt@<VPS_PUBLIC_IP>
```

Before redeploying a server that ever used CDN Tunnel, WARP, or the managed GCP path, follow [Check retired services before deploying](vps-migration.md#check-retired-services-before-deploying).

## Adding another provider lifecycle

Use `deploy-vps.sh` when the provider already exposes a reachable Debian/Ubuntu host. Add a new adapter under `providers/` only when the provider needs different lifecycle, authentication, or firewall operations. Keep shared protocol installation, secrets, routing, and client generation in `core/`.

## Profile isolation checklist

- Choose a new profile name before touching a new host.
- Keep `deploy.conf`, `.secrets.env`, and `ssh/` inside that profile only.
- Keep generated YAML in `clash-configs/`; never stage `profiles/`, SSH keys, or client YAML.
- Regenerate one profile's clients with:

```bash
python3 node.py render --profile <profile>
```

This renders both Stash and Mihomo; add `--client stash` or `--client mihomo` to update only one. Daily split routing is the default (`AI_STRICT_MODE=false`, `PRIVACY_MODE=false`): ordinary domestic traffic goes direct and known AI dependencies take priority on the AI route. Strict routing of all public traffic, including domestic sites, requires explicitly setting `AI_STRICT_MODE=true`. Removing a device and deploying automatically rotates the profile's shared AnyTLS password; remaining devices must import fresh YAML. Rendering alone does not revoke server credentials.

- Before pushing, verify:

```bash
git ls-files profiles
```

The command must print nothing.
