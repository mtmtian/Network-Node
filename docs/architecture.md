# Architecture

The repository keeps protocol behaviour and client routing rules in one shared core while isolating provider-specific lifecycle operations and credentials behind adapters and profiles.

## Entry points

- `deploy-vps.sh` configures an existing CStoneCloud/generic Debian/Ubuntu VPS and requires an explicit profile. It hands control to `core/deploy.sh`.
- `node.py` handles local status, validation, rendering and drift checks without connecting to a server.
- `aggregate.py` renders several profiles into shared client files; `subscription.py` publishes the Mihomo output through the private Worker.

## Provider seam

`providers/vps.sh` is the only adapter. `core/deploy.sh` calls it through this shell interface:

- `provider_init`: parse provider-specific arguments.
- `provider_preflight`: validate local tools and authentication.
- `provider_readiness` (optional): validate remote OS, architecture, privilege and systemd, and stop on known retired-service markers, without changing the target.
- `provider_configure`: create or load provider configuration.
- `provider_provision`: obtain and secure a reachable host.
- `provider_install`: copy and execute the shared server installer.
- `provider_print_summary`: print provider-specific handoff details.

The shared pipeline owns key generation, server-environment construction, Reality public-key recovery, and Stash/Mihomo configuration generation.

## Data flow

```text
entry point -> local settings check
            -> provider preflight/readiness/config
            -> shared secrets
            -> provider host setup -> shared server install
            -> shared client config generation
```

Settings for removed features (`CDN_ENABLE`, `CDN_ONLY`, `WARP_ENABLE`, `GCP_ACCOUNT`) fail the local check before any remote write. See [Check retired services before deploying](vps-migration.md#check-retired-services-before-deploying).

Provider state is isolated below `profiles/`:

```text
profiles/
├── cstone/                    # current active VPS profile
│   ├── deploy.conf
│   ├── .secrets.env
│   └── ssh/id_rsa.pem
└── cstone-next/               # replacement/new VPS, independent credentials
    ├── deploy.conf
    ├── .secrets.env
    └── ssh/                    # optional local-only key storage

clash-configs/
├── stash/{cstone,cstone-next}.yaml
└── mihomo/{cstone,cstone-next}.yaml
```

The entire `profiles/` tree is gitignored. This keeps host state and credentials separate while every profile uses the same protocol installer and routing-rule template.

Each profile owns its state and optional host credentials. Generated client YAML is centralized in `clash-configs/` and an exact ownership manifest prevents overlapping prefixes from deleting another profile's files. Unknown legacy files and manually edited stale files are retained. The VPS entry point rejects missing or unsafe profile names to prevent accidental cross-profile writes.

The client pipeline is `settings.py` (literal configuration and validation) → `gen-clash.py` (nodes for one shared identity) → `client.yaml.tmpl` and `client_policy.py` (shared rules, explicit Stash/Mihomo fields, strict/daily routing) → `client_output.py` (locked output ownership and atomic file replacement). Daily routing is the default: known AI dependencies take priority, ordinary domestic traffic goes direct, and domestic DNS follows the domestic group. Strict mode is opt-in and has two groups and two remote rule sets, routing all public application traffic through the shared Xray IPv4 exit.
