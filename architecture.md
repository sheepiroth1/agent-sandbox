
# Architecture Overview
Two rootless containers work together: a **sandbox container** runs the coding agent, and an **egress gateway** controls its network.
- The **egress gateway** is a router and firewall. It uses WireGuard to tell sandboxes apart. It enforces the network allowlist with a DNS filter (answers only allowed names), nftables (checks the destination address) and sing-box (checks the name in the connection). See `allowlist_rework_plan.md`.
- The **sandbox container** runs the agent. `agent_sandbox_start.py` generates WireGuard keys, mounts the project, and starts the container.
- Each sandbox reaches the gateway through its own isolated network (`sandbox-net-<id>`, where `<id>` is the sandbox id). Sandboxes cannot talk to each other, and a sandbox can reach the internet only through the gateway.
# Main Considerations
## Rootless
Both containers run rootless. Increases security as compromise of container runs as user

### Default Deny
All sandbox traffic goes through the Egress Gateway which applies network ACL based on the project that the sandbox is working on
To provide modularity and scalability, the design uses a baseline and per-project network ACL
To provide further modularity, the baseline network ACL supports ACL categories

### Traffic Identification
WireGuard identifies the sandbox container network traffic as it is a cryptographically strong authentication.
Even if a sandbox container manages to change its network configuration, it cannot spoof as another sandbox container without getting the WireGuard keys of that other sandbox container.

### Fail-Closed
The sandbox container connects to the Egress Gateway via WireGuard. 
If the Egress Gateway is down, the sandbox container loses all network connection. 
If the agent manages to modify the routing settings, the network traffic does not route as the agent cannot reach any other gateway

## Layered Image
To provide modularity, the sandbox container images are built on layers. 
An `sandbox-base` layer provides the tools that all sandbox containers require.
A harness_layer builds on the `sandbox-base` layer to install the harness
A project_layer builds on the `sandbox-base` + harness to install per-project tools and packages

## Supports Multiple Harnesses per Project
This design supports running multiple harnesses to work on the project as each sandbox has a harness-project-3-hex-character identification.

## Easy to Use
User requires minimal configuration to start using this agent-sandbox
A starter script `agent_sandbox_start.py` runs the sandbox container, sets everything properly, then shows the harness TUI just like how a user would run `claude`, `codex` on the project
User still needs to do some setup and maintenance such as
- Putting the API Key's environment variable in secrets.env
- Per-project packages to install
- Harness extensions
- Rebuilding the container image if required (the starter script will indicate and provide command)

## Minimal Disruption for Runtime Config Changes
As the user uses this agent-sandbox, some runtime config may change. For example
- Adding or removing a network ACL
- Initializing a new container which creates a new WireGuard connection
Hence, this design uses software stack that supports runtime configuration reload without requiring a restart. It also has helper scripts to cover feature gaps by compiling the changes and triggering the reload 

# Files and Folders
```
Legend
- ▣ = mounted to sandbox container
- ⇄ = mounted to egress gateway
- ro = read-only, rw = read-write
- icon on a folder = the whole folder is mounted; icon on a file = only that file is mounted

~/agent-sandbox/
├─ agent_sandbox_start.py                 # Starter script to run the agent-sandbox
├─ paths.env                              # Shared path definitions and internal constants
├─ settings.conf                          # User-tunable settings (DNS upstream, @wsl-host / @container-host overrides)
├─ architecture.md
├─ helper_scripts/
│  ├─ project_image.py                    # helper script to manage image name, tag and build
│  └─ merge_allowlist.py                  # Shared merge core (union, source-tagged originals, coverage bounds)
│                                         
├─ network_rules/                         # Source allowlists (NETWORK_RULES_DIR). Not sing-box-specific
│  ├─ global_rules/ ----------------- ⇄ro  # Baseline network ACL (all sandboxes)
│  │  ├─ allowed_domains.conf           # Network ACL domain
│  │  ├─ allowed_domains.d/             # Network ACL domain categories
│  │  │  └─ <category>.conf
│  │  ├─ allowed_ips.conf               # Network ACL IP
│  │  └─ allowed_ips.d/                 # Network ACL IP categories
│  │     └─ <category>.conf
│  └─ project_rules/ ---------------- ⇄ro  # Per-project network ACL
│     └─ <project-id>/
│        ├─ allowed_domains.conf
│        └─ allowed_ips.conf
│
├─ egress/                                # Egress gateway: runtime files and folders
│  ├─ gc_sandboxes.py                     # Manual garbage collection for stale sandboxes
│  ├─ gateway/                            # Shared by sing-box and WireGuard (GATEWAY_DIR)
│  │  ├─ start_gateway.py
│  │  ├─ stop_gateway.sh
│  │  ├─ sandboxes.json ------------  ⇄ro  # Sandbox registry (WG identity + IPs + net_name)
│  │  ├─ .sandboxes.lock                   # Serialises sandboxes.json updates
│  │  ├─ sandboxes/                        # Per-sandbox files. Removed once container exits
│  │  │  └─ <sandbox-id>/
│  │  │     ├─ sandbox.json                # Sandbox metadata (sandbox_id, project, WG address, net_name, etc.)
│  │  │     ├─ cidfile                     # Podman container ID
│  │  │     ├─ wg.key                      # Sandbox WireGuard private key
│  │  │     ├─ wg.pub                      # Sandbox WireGuard public key
│  │  │     └─ wg0.conf ------------- ▣ro  # /etc/wireguard/wg0.conf
│  │  ├─ logs/ ---------------------- ⇄rw  # Gateway only, never mounted into a sandbox (see "Network log")
│  │  │  ├─ netlog.db                      # Network log (SQLite): per-project events, kept NETLOG_RETENTION_DAYS
│  │  │  ├─ singbox.log                    # Raw: sing-box (debug); emptied once netlog has read it
│  │  │  ├─ dns-<sandbox-id>.log           # Raw: the sandbox's DNS queries (both DNS filters)
│  │  │  ├─ nft-drops.json                 # Raw: connections nftables dropped (ulogd2)
│  │  │  └─ boringtun.log, ulogd.log       # Daemon logs
│  │  └─ scripts/                          # Baked into the gateway image (flat /opt/gateway/scripts/)
│  │     ├─ entrypoint.sh                  # Gateway entrypoint (checks wg, dnsmasq, sing-box)
│  │     ├─ controller.py                  # Daemon: WireGuard, sing-box, nftables, DNS filter, ulogd2, netlog; watches allowlists → merge → apply
│  │     ├─ address_check.py               # Allowlist → per-sandbox plan → nftables sets/chains (shared by both DNS filters)
│  │     ├─ dns_filter_dnsmasq.py          # DNS filter: one dnsmasq per sandbox (DNS_FILTER=dnsmasq)
│  │     ├─ dns_filter_builtin.py          # DNS filter: built into the controller (DNS_FILTER=builtin)
│  │     └─ netlog.py                      # Network log: raw logs → netlog.db
│  │
│  ├─ sing-box/                            # sing-box only (SINGBOX_DIR) — generated outputs + loader
│  │  ├─ merged/ -------------------- ⇄rw  # Merged rules of global + per-project. Generated by singbox_loader
│  │  │  └─ <project-id>/
│  │  ├─ runtime/ ------------------- ⇄rw  # Generated at run time
│  │  │  ├─ config.json                    # sing-box config
│  │  │  ├─ rules/                         # sandbox-allow-domain.json (sing-box name check)
│  │  │  ├─ dnsmasq/                       # <sandbox-id>.conf (DNS_FILTER=dnsmasq)
│  │  │  └─ extra_hosts                    # Optional extra DNS records (network tests)
│  │  └─ scripts/
│  │     └─ singbox_loader.py              # Writes sandbox-allow-domain.json and merged/ .conf
│  │
│  └─ wireguard/                            # WireGuard only (WIREGUARD_DIR)
│     ├─ keys/ ---------------------- ⇄ro  # Gateway keypair. Generated during image build
│     │  ├─ gateway.key
│     │  └─ gateway.pub
│     └─ scripts/
│        └─ wg_keygen.sh
│
├─ pi/                                      # Pi harness runtime dir (common config only)
│  ├─ persist.conf                          # Harness-level persist list to specify files to be persisted on host
│  ├─ secrets.env.example                   # Secrets template
│  ├─ secrets.env                           # Runtime secrets via env vars (read by start script, passed as --env-file)
│  ├─ agent/                                # Global Pi config
│  │  ├─ settings.json                      # Merged with per-project's settings.json
│  │  ├─ models.json ---------------- ▣ro   # /opt/pi-agent/models.json
│  │  ├─ auth.json ------------------ ▣rw   # /opt/pi-agent/auth.json
│  │  └─ other unmentioned files ---- ▣ro   # APPEND_SYSTEM.md, web-search.json, etc. /opt/pi-agent/<name>
│
├─ project_mounts/                          # Per-project data mounted onto containers for persist on host
│  └─ <project-id>/
│     ├─ home/ ---------------------- ▣rw   # $HOME (shared across harnesses)
│     └─ pi/                                # Per-project Pi state + persist store (mounted at /harness-store)
│        ├─ persist.conf                    # Per-project persist list (optional; merged with harness-level, conflicts error)
│        ├─ sessions/ --------------- ▣rw   # /opt/pi-agent/sessions
│        ├─ trust.json -------------- ▣rw   # /opt/pi-agent/trust.json
│        ├─ .pi/ -------------------- ▣rw   # ~/<project>/.pi
│        └─ <persist entries> ------- ▣rw   # e.g. pi-web-access/ — /opt/pi-agent/<name> symlinked here via persist.conf
│
├─ image_build/                             # To build image
│  ├─ build_sandbox_image.py                # Builds the sandbox images
│  │                                          
│  ├─ packages/                             # boringtun-cli, sing-box .deb (shared build inputs)
│  ├─ boringtun_cli/
│  │  ├─ Containerfile                      # Compiles packages/boringtun-cli
│  │  └─ build.sh
│  ├─ egress/                               # Gateway image (localhost/egress-gateway)
│  │  ├─ Containerfile
│  │  └─ build.sh
│  ├─ sandbox_base/                           # For baseline packages and tools
│  │  ├─ Containerfile                       
│  │  └─ sandbox_wg_up.sh                   
│  ├─ harness_layer/                        # For harness-specific packages and extensions
│  │  └─ pi/                                
│  │     └─ Containerfile                                                      
│  └─ project_layer/                        # For per-project packages (PROJECT_LAYER_DIR)
│     ├─ Containerfile.example              
│     └─ <project-id>/                      
```

# Network Architecture
## Overview
To ensure all outbound traffic routes through the egress gateway, each sandbox is deployed on a dedicated and isolated Podman network connected exclusively to the gateway, with cross-container DNS resolution disabled via `--disable-dns`.
To provide cryptographic source identification of the sandbox for per-project network allowlist enforcement, WireGuard is used to achieve this objective
> [!NOTE]
> Technically we can use IP-MAC as the identity also. E.g., during startup, we can setup project-A-pi to use `X.Y.1.Z` and project-B-pi to use `X.Y.2.Z`. If the agent managed to modify that IP, it can't route. But IP is not meant to identify the source. Hence, WireGuard is used instead. 

Hence, there are two layers to this network setup
1. The first layer is the eth layer for connectivity
2. The second layer is the tunnel layer for identification

The diagram below illustrates the layers
```
TRANSPORT LAYER: podman networks, one per sandbox, carry only encrypted WireGuard UDP
─────────────────────────────────────────────────────────────────────────────────────
SANDBOX-A                                           EGRESS GATEWAY
eth0 10.90.2.2  ── sandbox-net-A  10.90.2.0/24 ──►  10.90.2.254:51820
                                                           │
SANDBOX-B                                                  │
eth0 10.90.3.2  ── sandbox-net-B  10.90.3.0/24 ──►  10.90.3.254:51820
                                                           │
SANDBOX-C                                                  │
eth0 10.90.4.2  ── sandbox-net-C  10.90.4.0/24 ──►  10.90.4.254:51820
                                                           │
                                                           ▼
                                                    boringtun decrypts
                                                           │
                                                           ▼
TUNNEL LAYER: WireGuard, runs inside the UDP above, all tunnels end at one address
─────────────────────────────────────────────────────────────────────────────────────
SANDBOX-A
wg0 10.100.0.2/32 ── PEER-A ──┐
                              │
SANDBOX-B                     │ 
wg0 10.100.0.3/32 ── PEER-B ──┼──> gateway wg0
                              │    10.100.0.1/24
SANDBOX-C                     │         │
wg0 10.100.0.4/32 ── PEER-C ──┘         ├─ DNS (port 53, any address) ──► DNS filter ──► sing-box DNS ──► upstream
                                        │    answers only allowed names; adds the
                                        │    answers to the sandbox's nftables sets
                                        ▼
                                   nftables forward: destination address + port
                                   must be in the sandbox's sets
                                        │
                                        ▼
                                   tun0 sing-box: name in the connection
                                   (SNI, Host) must be allowed
                                        │
                                        ▼
                                   eth0 podman default network ──► internet
```

## IP Convention
This setup uses the following IP convention
- Podman isolated network – `sandbox-net-ID` where `ID` is same as the container ID
- Isolated network IP convention – `10.90.N.0/24` where `N` is a subnet allocated to each active container. So, total supported active instances is 253
    - `10.90.N.2` – sandbox eth IP
    - `10.90.N.254` – egress gateway eth IP
    - `fd10:100::/64` – sandbox eth IPv6 if `--ipv6`
- WireGuard network IP convention – `10.100.0.N/24` where `N` is the subnet allocated to the agent-egress isolated network
    - `10.100.0.1` – egress gateway WireGuard IP
    - `10.100.0.N` – sandbox WireGuard IP where `N` is the subnet allocated to the the agent sandbox
    - `fd10:100::N` – sandbox WireGuard IP if `--ipv6`

The diagram below illustrates the zoomed-in configuration
 ```
 SANDBOX-N                                          EGRESS GATEWAY
 ┌──────────────────────┐                           ┌────────────────────────────────────────┐
 │ eth0  10.90.N.2      │── sandbox-net-<id> ───────│ ethK  10.90.N.254    (one per sandbox) │
 │                      │   10.90.N.0/24, internal  │                                        │
 │ wg0   10.100.0.N     │═══ WireGuard UDP ═════════│ wg0   10.100.0.1/24                    │
 │ default route:  wg0  │    to 10.90.N.254:51820   │ DNS filter (dnsmasq or built-in)       │
 │ DNS:   10.100.0.1    │                           │ tun0  sing-box                         │
 └──────────────────────┘                           │ eth0  podman default network ──────────┼──→ internet
                                                    └────────────────────────────────────────┘
 ```

## Other addresses
- Sing-box TUN interface – `tun0` (`172.19.0.1/30`, `fd19::1/126`)
- Upstream DNS for sing-box – `tls://1.1.1.1`. Configurable via `SINGBOX_DNS_SERVER`. 
- sing-box DNS inbound for the DNS filter – `127.0.0.1:5300` (loopback only)
- DNS filter ports on the tunnel addresses – `5300 + N` per sandbox (`DNS_FILTER=dnsmasq`), or `5299` shared (`DNS_FILTER=builtin`). nftables redirects the sandbox's port 53 there.
Network constants are in `paths.env`
- `WG_LISTEN_PORT`
- `SANDBOX_NET_PREFIX`
- `WG6_SUBNET`
- `WG6_GATEWAY_IP` 
User-tunable settings are in `settings.conf`.
- `SINGBOX_DNS_SERVER` 
- `DNS_FILTER` – `dnsmasq` (one dnsmasq per sandbox, default) or `builtin` (one filter in the controller for all sandboxes)
- `NETLOG_RETENTION_DAYS` – days of network log kept in `netlog.db` (default 3)
- `CONTAINER_HOST_IP` – IP of host that is running the container. Autodetected. If set, override autodetected value
- `WSL_HOST_IP` – IP of WSL host. Autodetected by checking kernel release for `microsoft`. If set, override autodetected value
- `WSL_HOST_NAME` – Hostname of WSL host. Autodetected by checking kernel release for `microsoft`. If set, override autodetected value

# Network Policy
`@container-host` is detected by `start_gateway.py` on any host where pasta is present (WSL or plain Linux)
`@wsl-host` is detected only under WSL by checking kernel release for `microsoft`. On plain Linux, it is skipped unless `WSL_HOST_IP` is set explicitly
The last three are detected by `start_gateway.py` when not set.

## Enforcement
The full design, the reasons for it and the verified facts are in `allowlist_rework_plan.md`. In short, three checks, all on the gateway. The sandbox only runs the WireGuard tunnel.

1. **DNS filter.** nftables redirects all DNS from a sandbox (port 53, any address, UDP and TCP) to the DNS filter. It answers only names in that sandbox's domain allowlist; other names get NXDOMAIN and are never sent upstream. It forwards allowed names to sing-box's DNS, and adds every returned address to that sandbox's nftables address set for the name's ports, before the answer reaches the client. It keys on the name asked for, so names behind a CNAME chain work. HTTPS/SVCB records are answered empty, so clients do not use ECH and send the real name in the SNI.
2. **Address check (nftables).** A new connection from the sandbox must go to an address + port in one of its sets: addresses its own DNS lookups returned for allowed names (`d_<id>_*`), or its IP allowlist (`i_<id>_*`). Everything else is dropped. A DNS-learned address stays allowed for `DNS_SET_TIMEOUT` (1 hour) after its last lookup or new connection.
3. **Name check (sing-box).** If the connection carries a name (TLS SNI, HTTP Host, QUIC SNI), it must be in the sandbox's domain allowlist on that port. A connection without a name (SSH, raw TCP) was decided by step 2.

The domain and IP allowlists are separate. A name not in the domain allowlist is denied even to an address in the IP allowlist (step 3). A connection by IP is decided by the IP allowlist. An allowed name sent to an address that the gateway's DNS never returned for it (fake SNI) is denied (step 2).

Known limits (no decryption, so certificate pinning works):
- Domain fronting: an allowed name in the SNI and another site's name in the encrypted Host header, to a CDN that serves both. Only MITM could see the Host header. Many CDNs refuse this, but not all.
- HTTP/2 connection reuse across names (mainly browsers), for the same reason.

### DNS filter variants
Two implementations, the same rules (`address_check.SandboxPlan`) and the same nftables sets. Selected with `DNS_FILTER` in `settings.conf`.

| | `dnsmasq` (default) | `builtin` |
|---|---|---|
| What runs | one dnsmasq per sandbox, port `5300 + N` | one filter inside `controller.py`, port 5299 |
| How it knows the sandbox | its own port; nftables redirects each sandbox to its port | the redirect keeps the source address |
| How addresses reach the sets | dnsmasq `--nftset` | libnftables (`python3-nftables`) |
| Memory | about 5 MB per sandbox | constant |
| Allowlist change | restarts that sandbox's dnsmasq | in-memory update |

The network policy uses two files: `allowed_domains.conf` and `allowed_ips.conf`.
- `allowed_domains.conf` applies when the agent connects to the server by domain name: the name resolves, its addresses become reachable on its ports, and the name in the connection is checked.
- `allowed_ips.conf` applies when the agent connects to the server by IP address.
- `@wsl-host` / `@container-host` entries in `allowed_ips.conf` also allow the host's names (for example `<hostname>.local`) on the same ports.
If there are entries of the same domain or network, the script performs a union. 
> [!NOTE]
> The more permissive rule will take effect as it encompasses the less permissive rule

The config files use these formats
## Allowed_domains.conf
```conf
# Exact domain:port-spec
example.com:443

# Subdomains:port-spec
# This only matches the subdomain, not example.com
*.example.com:443
```

# Allowed_ips.conf
```conf
# IPv4:port-spec
192.168.1.1:443

# IPv4 CIDR:port-spec
10.0.0.0/8:80,443

# [IPv6]:port-spec
[2001:db8::1]:443

# [IPv6 CIDR]:port-spec
[2001:db8::/32]:80-443

# WSL host:port-spec
# only used when agent-sandbox runs on WSL. Lets the sandbox container reach services on the WSL host (Windows)
# @wsl-host is dynamically translated at runtime
@wsl-host:8080

# Container host:port-spec
# the host running the container (podman host). Lets the sandbox container reach services on it
# @container-host is dynamically translated at runtime
@container-host:11434

```

## Port-Spec
- Single port – `443`
- Range ports – `80-443`
- List – `80,443`

## Placeholders
`@wsl-host` – replaced with WSL host address (Windows; WSL-only)
`@container-host` – replaced with container host address (podman host)
If an address is unknown, the line is skipped with a warning. Any other `@keyword` gives error

## Category Files `(allowed_*.d/)`
Each allowlist directory (baseline or project) can also hold `allowed_domains.d/` and `allowed_ips.d/`. 
Every `*.conf` file in them is merged together with `allowed_domains.conf` / `allowed_ips.conf`, with the same format
To add a category, create a folder in `allowed_domains.d/` and create a conf file in the folder. 
The controller watches these folders and reloads at once.
The baseline categories are the rules of the Docker sbx "balanced" preset (`sbx_policy.txt`)

## Allowlist merge
Each sandbox's effective policy is the union of the global allowlist and the per-project allowlist. The merge is union.
> [!NOTE]
> The more permissive rule will take effect as it encompasses the less permissive rule


- **`helper_scripts/merge_allowlist.py`** — sing-box-agnostic merge logic. Parsers (domain via `idna`+`validators`, IP/CIDR via stdlib `ipaddress`, port specs), source-tagged loaders, `union_port_maps`/`merge_domain_sets`/`merge_ip_port_maps`, `normalize_ip_entries` (collapse same-port-set CIDRs only — no precedence), conflict detection, `coverage_bounds` (groups overlapping rules for display), and `merge() → MergedResult` (merged maps + source-tagged original rules + bounds). The source-tagged originals + bounds are retained for accounting, since the merged maps discard source.
- **`egress/sing-box/scripts/singbox_loader.py`** — sing-box-specific formatting only: writes `runtime/rules/sandbox-allow-domain.json` (the domain rules sing-box uses for the name check) and the human-readable `merged/<project-id>/` inspection files.
- **`egress/gateway/scripts/address_check.py`** — pure: turns a sandbox's merged policy into a `SandboxPlan` (which names resolve, which port group each name's addresses go into, the IP sets) and the plan into nftables scripts.
- **`egress/gateway/scripts/dns_filter_dnsmasq.py`**, **`dns_filter_builtin.py`** — the two DNS filters (see "DNS filter variants").
- **`egress/gateway/scripts/controller.py`** — the daemon. It runs WireGuard/sing-box/nftables/the DNS filter and `watchdog`-watches the allowlist dirs; on change it calls `merge_allowlist.merge()`, then `singbox_loader` and `address_check`, and applies the result to sing-box (reloads its rule set), nftables (one transaction) and the DNS filter.
- **`helper_scripts/merge_allowlist.py`** — a thin CLI over `merge_allowlist` that writes one JSON output (merged maps + source-tagged originals + bounds). The TUI runs this as a subprocess and parses the JSON as its single source of truth.

The build (`image_build/egress/build.sh`) copies `gateway/scripts`, `sing-box/scripts`, and `wireguard/scripts` as **flat files** into `/opt/gateway/scripts/` in the image, and also copies `helper_scripts/merge_allowlist.py` in flat (it lives outside `egress/`), so `controller.py` imports `merge_allowlist`, `singbox_loader`, `address_check` and the DNS filters as flat siblings there.

## Data flow
From the source allowlists to enforcement:
```
global_rules/ + project_rules/   (source, human-authored)
        │
        ▼
    merge_allowlist.merge()                 (pure union; retains source-tagged originals + bounds)
        │
        ├──► singbox_loader                 merged/<project-id>/ (output only)
        │                                   runtime/rules/sandbox-allow-domain.json
        │                                     └─► sing-box: name check (reloads on change)
        │
        └──► address_check.build_plan()     SandboxPlan per sandbox
                 ├─► nftables               d_<id>_* / i_<id>_* sets, sb_<id> chain,
                 │                          DNS redirect (one transaction)
                 └─► DNS filter             dnsmasq config per sandbox, or the
                                            built-in filter's in-memory plans
```
`controller.py` orchestrates: watch → `merge_allowlist.merge()` → `singbox_loader` + `address_check` → apply.
`merge_allowlist.py` (the CLI) and the TUI call `merge_allowlist` directly for the merged view; neither touches the gateway's runtime files.

The `merged/` directory is output only — nothing reads from it. The sing-box main config is static. Its domain rule set (`sandbox-allow-domain.json`) holds all sandboxes' domain rules, scoped by `source_ip_cidr`; sing-box reloads it on change. nftables and the DNS filter are updated in place. No restart is needed for policy changes or new sandboxes.

Step by step:
1. `image_build/egress/build.sh`
    - Builds the gateway image and creates the gateway WireGuard keypair in `egress/wireguard/keys/gateway.key` and , `egress/wireguard/keys/gateway.pub`
2. `egress/gateway/start_gateway.py` 
    - Starts the gateway container, joining the default podman network and the existing network (`net_name`) of each sandbox in `sandboxes.json`. It creates an empty `egress/gateway/sandboxes.json` if none exists. The gateway entry point validates prerequisites and starts `controller.py`.
3. `controller.py` 
    - Starts `boringtun-cli` to create the `wg0` interface, then configures WireGuard with any registered peers. Installs the nftables table, starts sing-box and the DNS filter. If no sandboxes are registered yet, there are no peers, no address sets and no domain rules (default deny).
4. `agent_sandbox_start.py`
    - Generates a random 3-character hex sandbox ID (E.g. `a42`) and reserves it by creating `egress/gateway/sandboxes/<sandbox-id>/` (mkdir fails on a collision, so another id is tried).
    - Creates a WireGuard keypair in `egress/gateway/sandboxes/<sandbox-id>/` and registers the sandbox in `sandboxes.json` with `id` (sandbox), `project` (directory path) and `net_name`
    - Creates an isolated podman network (`sandbox-net-<sandbox-id>`) and connects the gateway container to it. The container is named `<project>-<harness>-<sandbox-id>` and starts with a WireGuard tunnel configured. A `--cidfile` inside the sandbox directory tracks the container's podman ID.
  5. `controller.py` polls `sandboxes.json` every 2 seconds and detects the new sandbox. It hot-adds the WireGuard peer.
  6. For each project with at least one sandbox, `controller.py` calls `merge_allowlist.merge(baseline, project)` — the pure union of `network_rules/global_rules/*` and `network_rules/project_rules/<project-id>/*`.
  7. `singbox_loader` writes the merged result to `merged/<project-id>/*` (inspection) and the domain rule set with `source_ip_cidr` per sandbox. `address_check` creates the sandbox's nftables sets, chain and DNS redirect, and the DNS filter starts answering for the sandbox (a new dnsmasq, or a new entry in the built-in filter).
  8. `controller.py` watches `global_rules/` and `project_rules/` for changes (inotify via watchdog). When a source file changes, it re-merges and repeats step 7.
10. When the sandbox container exits (`--rm`), `agent_sandbox_start` performs cleanup: it removes the sandbox's network, removes the sandbox from `sandboxes.json` and deletes the sandbox directory. The cidfile is also removed by podman's `--rm`. If the process is killed before cleanup runs, run `egress/gc_sandboxes.py` to remove stale sandboxes (see Sandbox lifecycle and garbage collection).
To dynamically add rules, edit the files in `project_rules/<project-id>/` on the host.

## Enforcement responsibilities
### DNS filter (dnsmasq per sandbox, or built-in)
- Receives all sandbox DNS (nftables redirect of port 53, any address, UDP and TCP).
- Answers only names in the sandbox's domain allowlist; NXDOMAIN for the rest, nothing sent upstream.
- Adds every returned address to the sandbox's nftables set for the name's ports before the answer is sent (keyed on the asked name, so CNAME chains work).
- Forwards to sing-box's DNS on `127.0.0.1:5300`.

### Sing-box (TUN mode)
- Single TUN inbound capturing all tunnel traffic (IPv4 and IPv6).
- Name check: sniffs TLS SNI, HTTP Host, QUIC SNI; a sniffed name must match the sandbox's domain rules (`sandbox-allow-domain.json`, `source_ip_cidr` per sandbox) on that port, or the connection is rejected.
- Connections without a name are routed (nftables already checked address and port).
- Runtime reload of the domain rule set; static main config.
- DNS: upstream for the DNS filter, forwarding to `SINGBOX_DNS_SERVER` (default tls://1.1.1.1). Answers HTTPS/SVCB with no records (no ECH). Answers the local host names (`host.containers.internal`, `<hostname>.local`).

### Nftables
- Gateway input filtering. A sandbox may reach only its DNS filter port on the gateway.
- Prerouting: redirects all sandbox DNS (port 53) to the DNS filter.
- Forward chain: only wg0 ↔ tun0. New connections from a sandbox jump to its `sb_<id>` chain: destination address + port must be in its DNS-learned sets (`d_<id>_*`, refreshed on use) or its IP allowlist sets (`i_<id>_*`); otherwise drop. Before the drop, a new TCP/UDP connection is logged to NFLOG group 1 (prefix `D <sandbox-id>`, rate-limited) for the network log.
- Permit established traffic and loopback.
- Output chain blocks new connections into the tunnel (`oifname "wg0" ct state new drop`). This prevents sing-box from originating connections to sandbox WireGuard IPs.

### Sandbox Isolation
Each sandbox runs on its own isolated podman network (`sandbox-net-<id>`, created with `--internal`). `--internal` means the network has no route to the outside. The egress gateway joins every sandbox network, so the sandbox can reach the internet only through it.

The nftables output rule (`oifname "wg0" ct state new drop`) provides defense in depth: even if the gateway routes a packet from one sandbox's WireGuard IP toward another, the output chain drops it.

### WireGuard
- Cryptographic sandbox identity via keypairs. Each container launch generates a fresh keypair (no key reuse between runs).
- Each sandbox has a unique tunnel IP (10.100.0.N).
- All sandbox traffic routed through the tunnel.
- No proxy env vars; transparent interception of all protocols.
- Both sandbox and gateway use `boringtun-cli` (userspace) because Rootless podman cannot use the kernel WireGuard module.

### Policy controller (`controller.py`, the daemon)
- Starts `boringtun-cli` and waits for the wg0 interface.
- Configures WireGuard peers on startup.
- Orchestrates the merge: on change, calls `merge_allowlist.merge(baseline, project)` (pure union, with conflict warnings), then `singbox_loader` (domain rule set) and `address_check` (nftables, DNS filter). Sandboxes of the same project share one compiled policy.
- `merge_allowlist` validates domains, IPs, CIDRs and ports (`idna`+`validators` for domains, stdlib `ipaddress` for IPs/CIDRs); a stdlib fallback keeps it host-runnable without the libraries.
- `singbox_loader` writes combined human-readable output to `merged/` for inspection and the domain rule set in `runtime/rules/`.
- Applies each sandbox's nftables changes in one `nft -f` transaction. Flushes a DNS-learned set only if a name that used it was removed or moved to other ports.
- Runs the DNS filter selected by `DNS_FILTER` and restarts a dnsmasq that exits.
- Writes generated files atomically (`merged/`, `config.json` and the domain rule set, via rename in the same directory; sing-box reloads the rule set after the rename).
- Watches source allowlist files for changes (inotify).
- Polls `sandboxes.json` every 2 seconds for new sandboxes.
- Hot-adds WireGuard peers and regenerates rules for new sandboxes.
- Monitors sing-box, `boringtun-cli` and the DNS filter.
- Starts `ulogd` and `netlog.py` (network log) and restarts either if it exits (at most every 10 s). Neither affects traffic.
- Logs successful and rejected policy updates.

## Network log
Records, per **project**, each connection, UDP flow and blocked DNS lookup of
its sandboxes, and whether it was allowed or blocked. The TUI's Network Log
tab and scripts read it. Design and measurements: `network_log_plan.md`.

```
gateway container
  sing-box (debug)   ─► singbox.log ─────────────┐
  dnsmasq / builtin  ─► dns-<id>.log ────────────┤
  nftables ─► NFLOG ─► ulogd2 ─► nft-drops.json ─┼─► netlog.py ─► netlog.db (SQLite WAL)
  sandboxes.json (start/stop history) ───────────┘                    │
host                                                     TUI / scripts (read-only)
```

- Per project, not per sandbox: the allowlist is per project, so all its
  sandboxes (e.g. two harnesses) share one log.
- Everything stays in `egress/gateway/logs/` (`/var/log/egress` in the
  gateway). It is never mounted into a sandbox, so an agent cannot read or
  change its own log.
- Each tool writes a small raw file through its own settings (no pipe, so
  logging never slows traffic). `netlog.py` (Python standard library) reads
  them every 0.5 s from saved positions, joins them and is the only writer of
  `netlog.db`. It rotates the raw files (sing-box: truncate; DNS logs and
  ulogd2: rename + reopen signal) and deletes events older than
  `NETLOG_RETENTION_DAYS`.

| Status | Source |
|---|---|
| `allowed` | sing-box "outbound connection" line |
| `blocked`, no port/protocol | DNS filter answered NXDOMAIN (name not allowed) |
| `blocked` | nftables drop (address or port), via ulogd2 |
| `blocked_name` (TUI: `blocked (name)`) | sing-box `=> reject` (the name in TLS/HTTP/QUIC is not allowed) |

- Project of an event: the sandbox id (DNS, nftables) or tunnel address
  (sing-box) mapped through the sandbox start/stop history at the event time,
  so reused ids and addresses are not mixed up.
- Host: the sniffed name, else the last name the project looked up that
  returned the address, else the address.
- Protocol: `tcp` or `udp`. No ICMP (sandboxes cannot send it) and no
  higher-level protocol (that would need a protocol reader).
- Table `events (ts, project, host, ip, port, proto, status, source)`; the TUI
  groups by host, port, protocol and status.

## Runtime policy updates
When an allowlist changes:
1. Controller detects the change (inotify, with 0.5s debounce).
2. Controller validates the complete policy.
3. Controller regenerates the domain rule set (`sandbox-allow-domain.json`); sing-box reloads it.
4. Controller updates nftables (sets, chains, redirects) in one transaction.
5. Controller updates the DNS filter (restarts the affected dnsmasq, or updates the built-in filter in memory).
6. Controller records the update.

Invalid policies do not replace the last valid policy.

### Adding sandboxes at runtime
The controller polls `sandboxes.json` every 2 seconds. When it detects a new sandbox, it does the following
1. Controller hot-adds the WireGuard peer (`wg set wg0 peer ...`).
2. Controller creates the project allowlist directory if it is missing. No new watch is needed: the controller watches the whole `project_rules/` directory (recursively) from the start, so a project directory that is removed and created again is still seen.
3. Controller adds the sandbox's domain rules (sing-box reloads them), creates its nftables sets, chain and DNS redirect, and starts answering its DNS.
4. When the sandbox goes away, the controller removes all of these.

No sing-box restart or gateway restart is needed.

The start script also connects the gateway container to the new sandbox's isolated network via `podman network connect`. If the gateway is not running, it joins the network on next start.

## Security boundaries
- Both sandbox and gateway containers run rootless (no sudo anywhere).
- Sandbox containers get NET_ADMIN for WireGuard interface setup.
- Gateway container gets NET_ADMIN only.
- Agent-controlled project directories cannot modify gateway policy.
- Baseline and project allowlists are mounted read-only inside the gateway.
- WireGuard keys directory is mounted read-only inside the gateway.
- Merged policies, runtime-generated files and logs are mounted separately.
- Each sandbox has a separate WireGuard keypair and tunnel address. Sandboxes of the same project share the project's allowlists.
- Sandboxes cannot reach each other (structural isolation via separate networks — see Sandbox isolation), even when they belong to the same project.
- Sandbox traffic is cryptographically identified (WireGuard keypair).

### Tunnel escape prevention
In the isolated network design, tunnel escape is structurally impossible. There is no alternative route for traffic to take.

The sandbox container's only network interface (besides loopback) is on its isolated podman network (sandbox-net-<id>). This network is created with `--internal`, which means it has no gateway to external networks. The only host reachable from the sandbox is the gateway container at `10.90.N.254`.

If `boringtun` crashes and the `wg0` TUN device disappears, the routes via `wg0` are removed. The sandbox is left with only the isolated network interface. Traffic to any destination outside `10.90.N.0/24` has no route and is dropped by the kernel.

Contrast with the pasta networking model where `boringtun` crash would expose the pasta default route to the internet. The isolated network has no such fallback route.

No iptables rules are needed in the sandbox container to prevent escape. The network topology itself prevents it.

## Networking model
Both the sandbox and gateway containers run rootless under the same user. This allows them to share podman networks.
```
Sandbox (rootless, sandbox-net-<id>) Gateway (rootless, multi-network)
boringtun-cli ─ UDP ─► 10.90.N.254:51820 ─► boringtun-cli (wg0)
                       (gateway's IP on
                        the sandbox's network)
```

Each sandbox has its own isolated network:
```
sandbox-net-a42 (10.90.2.0/24, --internal)
├── sandbox container: 10.90.2.2
└── gateway container: 10.90.2.254

sandbox-net-7f1 (10.90.3.0/24, --internal)
├── sandbox container: 10.90.3.2
└── gateway container: 10.90.3.254

(no route between sandbox-net-a42 and sandbox-net-7f1)
```

- Each sandbox network is created with `podman network create --internal`.   The `--internal` flag prevents external connectivity.
- The gateway container joins every sandbox network via  `podman network connect` (hot-add) or `--network` at start.
- The sandbox's WireGuard config uses  `Endpoint = 10.90.N.254:51820` (the gateway's IP on that sandbox's isolated network).
- The network is removed when the sandbox exits (`cleanup_sandbox`: the gateway is disconnected first, never `podman network rm -f`).
- No pasta, no `host.containers.internal`, no host port publishing.

The WireGuard UDP packets from the sandbox travel over the isolated podman network to the gateway. `boringtun-cli` on the gateway side decrypts them and hands them to the wg0 interface. sing-box's TUN captures all traffic from wg0 and enforces per-sandbox policies based on the source WireGuard IP.

This provides transparent interception of ALL protocols — HTTP, HTTPS, SSH, DNS, WebSocket, gRPC, raw TCP, UDP — without relying on proxy environment variables.

## Sandbox container WireGuard setup
The sandbox container uses `boringtun-cli` (Cloudflare's userspace WireGuard implementation) because rootless podman cannot use the kernel WireGuard module. The setup flow:

1. Agent-sandbox-start generates a random sandbox ID (3 hex chars, collision-checked), creates a fresh WireGuard keypair, and registers the sandbox in `sandboxes.json`. It creates an isolated podman network (`sandbox-net-<sandbox-id>`) and connects the gateway to it if the gateway is running.
2. Agent-sandbox-start passes `--network sandbox-net-<sandbox-id>:ip=10.90.N.2`, `--device /dev/net/tun`, `--cap-add NET_ADMIN`, `--no-hosts`, and the WireGuard config to the sandbox container. The container is named `<project>-<harness>-<sandbox-id>`.
3. The container mounts the sandbox's WireGuard config at `/etc/wireguard/wg0.conf`.
4. The entrypoint (running as root inside the user namespace) runs `sandbox_wg_up` (built into the sandbox-base image). `wg-quick up` is not used: it writes to /proc/sys, which is read-only in a rootless container. Only `wg-quick strip` is called, to parse `wg0.conf` into a `wg setconf` payload.
5. sandbox_wg_up starts `boringtun-cli`, which creates a userspace TUN
   device and establishes the WireGuard tunnel to the gateway at
   10.90.N.254:51820.
6. sandbox_wg_up sets the default route through wg0, writes the DNS
   servers from `wg0.conf` (the gateway's tunnel addresses, 10.100.0.1
   and fd10:100::1 with --ipv6) to `/etc/resolv.conf`, and writes a
   loopback-only `/etc/hosts`.
7. The entrypoint drops privileges via setpriv and runs the Pi
   agent (see Pi configuration and harness integrity). The agent cannot kill boringtun after this point (it runs
   as root inside the container and an unprivileged process cannot
   signal a root process).

No iptables rules are needed in the sandbox container. The isolated
network provides structural tunnel-escape prevention (see Security boundaries).

### Sandbox network lockdown

agent_sandbox_start creates each sandbox network with
`podman network create --internal --disable-dns`:

- `--internal`: the network has no route out. The only members are
  the sandbox (10.90.N.2), the gateway (10.90.N.254) and podman's
  bridge (10.90.N.1).
- `--disable-dns`: podman runs no DNS server (aardvark-dns) on the
  network. Without it, 10.90.N.1:53 answers container names such as
  `egress-gateway`, a second resolver next to the gateway.

`ensure_sandbox_network` reuses an existing network of the same name only
if it has both options and the expected subnet; otherwise it removes it
(if no container but the gateway uses it) and creates it again, or stops
and tells the user to remove it. A stale `sandbox-net-*`
network on the same subnet (left by a sandbox that did not clean up) is
removed the same way first, because podman refuses a subnet in use; any
other network on that subnet is an error.

Why traffic cannot avoid the tunnel (checked by
`network_rule_tests/sandbox_tunnel_bypass_test.py`):

- The default route is wg0. The only other route is the sandbox's own /24 on eth0, which leads nowhere outside the network.
- The agent process runs as the host user (setpriv) without NET_ADMIN or NET_RAW in effect. It cannot change routes, take wg0 down, or bind a socket to eth0 (SO_BINDTODEVICE).
- On eth0, the bridge refuses connections, the bridge has no DNS
  server, and the gateway does not answer on its sandbox-network
  address.
- 169.254.1.2 (pasta's WSL host address) has no route except
  through the tunnel, and sing-box drops it there (see Local host access).

By default the sandbox always starts with WireGuard configured.
If the gateway is not running, the tunnel has no peer to connect
to, so the sandbox has no internet access. When the gateway starts,
the tunnel connects via PersistentKeepalive and the sandbox gains
filtered network access.

### Bypass mode: --bypass-egress

`--bypass-egress` is an `agent_sandbox_start.py` option, not a podman option.
The egress gateway is not used at all: no sandbox network, no WireGuard tunnel,
no entry in `sandboxes.json`, no allowlist. The sandbox uses plain podman networking
(pasta) and connects directly: sandbox → pasta → WSL → Windows → internet.

The container runs with `--network pasta:--no-map-gw` and podman's
own `/etc/hosts`:

- `host.containers.internal` (and `host.docker.internal`) →
  169.254.1.2, pasta's mapped address for the container host. This is the
  way to reach services on it. They must listen on 0.0.0.0.
- `--no-map-gw`: the container's default gateway address leads to the
  network, not to the container host's services. Without it, every
  service on it would also be reachable through the gateway address.

The internet, the WSL host (Windows) and the LAN are reachable on all
ports.

Tested 2026-11-10 (`network_rule_tests/`bypass_egress_check.sh):

| From a --bypass-egress sandbox | Result |
|---|---|
| Container-host service on 0.0.0.0 via `host.containers.internal` | reachable |
| Container-host service on 127.0.0.1 via `host.containers.internal` | refused |
| Container-host services via the default gateway 172.20.192.1 | not reachable (--no-map-gw) |
| WSL host (Windows) 172.20.192.1:8080 | reachable |
| Internet (github.com:443) | reachable |

`--no-map-gw` cannot be used on the normal sandbox: a container has one
network mode, and podman refuses to combine pasta with the sandbox's
bridge network ("selected mode pasta conflicts with bridge"). The
normal sandbox does not need it: its network is --internal and pasta
is not involved.

### Sandbox `/etc/hosts` (--no-hosts)

Every sandbox container that uses the gateway runs with `--no-hosts`.
Without it, podman
writes an `/etc/hosts` with `host.containers.internal` and
`host.docker.internal` → 169.254.1.2. `/etc/hosts` is read before DNS,
and sandboxes cannot use 169.254.1.2 directly (see Local host access).

The Pi image has no `/etc/hosts` of its own, so with the gateway
sandbox_wg_up writes one with only the loopback names (`localhost`,
`ip6-localhost`) and the container's own hostname (the container id, as
`127.0.1.1`). Without the own hostname, tools that look it up (smbclient,
sudo, `hostname -f`) asked the gateway, got NXDOMAIN and showed in the
network log as a blocked name. All other names come from the gateway's DNS. With
--bypass-egress the container keeps podman's `/etc/hosts`
(`host.containers.internal`, `host.docker.internal`); `<hostname>.local`
is not provided.

## IPv6 support

By default, IPv6 is disabled inside sandbox containers via the sysctl
`net.ipv6.conf.all.disable_ipv6=1`. This prevents sandboxes from using
IPv6 to bypass the tunnel.

The `--ipv6` flag to agent_sandbox_start enables IPv6:

1. The sandbox gets an IPv6 tunnel address (fd10:100::N/128) in
   addition to its IPv4 address (10.100.0.N/32).
2. The WireGuard config sets AllowedIPs to `0.0.0.0/0, ::/0`,
   routing both IPv4 and IPv6 through the tunnel.
3. The disable_ipv6 sysctl is omitted.

When the host kernel has IPv6, the gateway enables it on wg0
(fd10:100::1/64) and on the sing-box TUN (fd19::1/126) without
needing any sandbox's `--ipv6` flag. This is harmless when no sandbox
uses IPv6. On a host without IPv6 the gateway runs IPv4 only.

Policy evaluation is the same for both protocols:

- AAAA answers of the DNS filter go into the sandbox's IPv6 sets
  (`d_<id>_<group>_6`); A answers into the IPv4 sets.
- IPv6 traffic to a domain (identified via SNI) uses the domain
  allowlist, the same as IPv4.
- IPv6 traffic to a literal IPv6 address uses the IP allowlist.
  IPv6 entries in `allowed_ips.conf` use bracket notation:
  `[2001:db8::1]:443` or `[2001:db8::/32]:80-443`.
- The domain rule set includes both the sandbox's IPv4 and IPv6
  source addresses in source_ip_cidr, and nftables dispatches both
  source addresses to the sandbox's chain, so the same rules apply
  regardless of which protocol the sandbox uses.
- The nftables rules use `inet` family (covers both IPv4 and IPv6).

## DNS resolve flow
The sandbox's `wg0.conf` contains `AllowedIPs = 0.0.0.0/0` (and `::/0` when IPv6 is enabled). 
`sandbox_wg_up` reads this setting and sets the default route to point through the WireGuard interface (`ip route replace default dev wg0`). All traffic enters the tunnel.

The only exception is the WireGuard UDP packets themselves (to the gateway endpoint at 10.90.N.254:51820). No `fwmark` rule is needed: the isolated network's more-specific route to 10.90.N.254 keeps the endpoint reachable outside the tunnel, so a plain default route via wg0 is enough.

### DNS through the DNS filter
The DNS filter (see "Enforcement") answers all sandbox DNS. It is the only source of addresses for allowed names, so its answers decide which addresses the sandbox may reach.

```
Sandbox container                  Gateway container
/etc/resolv.conf
  nameserver 10.100.0.1
       │
       │ DNS query (UDP/TCP 53, to any address)
       ▼
     wg0 (AllowedIPs = 0.0.0.0/0 routes all traffic here)
       │
       │ WireGuard UDP via isolated network → gateway
       ▼
     wg0 (gateway side)
       │
       ▼
     nftables prerouting: redirect port 53 from sandbox N to its DNS filter port
       │
       ▼
     DNS filter
       ├─ name not in sandbox N's domain allowlist → NXDOMAIN (nothing sent upstream)
       └─ allowed → sing-box DNS (127.0.0.1:5300) → SINGBOX_DNS_SERVER (default tls://1.1.1.1)
                      │ answer (may be a CNAME chain)
                      ▼
                    add every A/AAAA address to sandbox N's set for the name's ports,
                    then return the answer
       │
       │ sandbox connects to the resolved address
       ▼
     nftables forward: address + port in sandbox N's sets? no → drop
       ▼
     sing-box: sniffs the name (TLS SNI, HTTP Host, QUIC SNI)
       ├─ name allowed on this port (or no name) → direct outbound
       └─ name not allowed → reject
```

The sandbox's nameserver is the gateway's tunnel address (the `DNS` line in `wg0.conf`, written by `agent_sandbox_start.py`). Every DNS query on port 53, to that address or to any other, is redirected to the sandbox's DNS filter. The sandbox can reach no other port on the gateway.

### Can the agent bypass the DNS filter?
- Plain DNS (UDP/TCP 53) to any resolver: redirected to the DNS filter. The agent can set any nameserver in `/etc/resolv.conf`; the answer still comes from the filter.
- DoT (port 853) or DoH (port 443): the resolver must be in the allowlist, or the connection is rejected. If it is, the addresses it returns are not in the sandbox's sets (the gateway's DNS did not return them), so connections to them are dropped unless they are in the IP allowlist.
- Direct IP (no DNS): decided by the IP allowlist (`allowed_ips.conf`) only. This is by design.
- An allowed name sent in the SNI to an address that the gateway's DNS did not return for it (fake SNI): dropped by the address check.

### DNS upstream configuration
The upstream DNS server is configurable via `SINGBOX_DNS_SERVER` in `settings.conf`. The default is `tls://1.1.1.1` (Cloudflare DoT).

To use the host's DNS resolver (for example, to resolve domains exposed through a VPN), set `SINGBOX_DNS_SERVER` to the host's resolver address. The gateway reaches the host's resolver via the default podman network (the gateway joins both the default podman network and the sandbox isolated networks). For rootless podman, the host resolver is typically reachable at the podman bridge gateway IP (e.g., `udp://10.88.0.1:53`).

## Local host access (Container host and WSL host)
Sandboxes can reach services on two local hosts. Access is opt-in per port through the IP allowlist. Names come only from the gateway's DNS.

| Name in the sandbox                                | Host                         | Sandbox sees | Real address | Allowlist keyword      |
| -------------------------------------------------- | ---------------------------- | ------------ | ------------ | ---------------------- |
| `host.containers.internal`, `host.docker.internal` | Container host (podman host) | 198.18.0.2   | 169.254.1.2  | `@container-host:<port>` |
| `<hostname>.local`, e.g. `openet-pc.local`         | WSL host (Windows)           | 172.20.192.1 | 172.20.192.1 | `@wsl-host:<port>`     |
| `localhost`                                        | the sandbox itself           | 127.0.0.1    |              | (not routed)           |

The container names keep their usual meaning: `host.*.internal` is the machine that runs the containers. The WSL host (Windows) gets its own mDNS name, the one WSL itself uses for it.

### Addresses
start_gateway.py detects the platform (`is_wsl()` checks `/proc/sys/kernel/osrelease` for `microsoft`) and the addresses, and passes them to the gateway container (`CONTAINER_HOST_IP`, `WSL_HOST_IP`, `WSL_HOST_NAME`). Each can be fixed in `settings.conf`.
- WSL host (Windows): detected only under WSL, as the WSL default gateway (`ip -4 route show default`). On plain Linux the default gateway is the LAN router, not a WSL host, so `@wsl-host` is not detected and its allowlist entries are skipped unless `WSL_HOST_IP` is set in `settings.conf`. In WSL2 NAT mode it can change after a WSL or Windows restart.
- WSL host name: `<WSL hostname>.local`, derived only under WSL. WSL takes its hostname from the Windows computer name, and Windows answers this mDNS name.
- Container host (the box running podman; on plain Linux this is the Linux host itself): 169.254.1.2, the address pasta (podman's rootless network) maps to it, detected when pasta is present. A service on it must listen on 0.0.0.0 to be reachable; 127.0.0.1-only services are not.

### Why the container host has a stand-in address
Sing-box's TUN drops packets to link-local destinations (169.254.0.0/16) before its route rules run. Tested: sandbox packets to 169.254.1.2 enter tun0 and are never answered, and sing-box logs no connection. So sandboxes never see 169.254.1.2:
1. The gateway's DNS answers `host.docker.internal` with 198.18.0.2
   (RFC 2544 benchmark range; never used on a real network).
2. The sandbox connects to `198.18.0.2:<port>` through the tunnel.
3. nftables checks the address: the sandbox's IP set lists
   `@container-host:<port>` as the stand-in 198.18.0.2 with that port
   (the address the sandbox connects to). Not listed → drop.
4. sing-box route rule `route-options` with `override_address`
   rewrites the destination to 169.254.1.2. This rule only rewrites;
   it does not route or allow.
5. Direct outbound to 169.254.1.2 → pasta → container host.

Connecting to 169.254.1.2 directly from the sandbox does not work
(tested).

### Generated sing-box config

```json
"dns": {
  "servers": [
    {"type": "tls", "tag": "default-dns", "server": "1.1.1.1"},
    {"type": "hosts", "tag": "local-hosts", "predefined": {
      "host.containers.internal": ["198.18.0.2"],
      "host.docker.internal": ["198.18.0.2"],
      "openet-pc.local": ["172.20.192.1"]}}
  ],
  "rules": [
    {"query_type": ["HTTPS", "SVCB"], "action": "predefined", "rcode": "NOERROR"},
    {"domain": ["host.containers.internal", "host.docker.internal",
                "openet-pc.local"], "server": "local-hosts"}],
  "final": "default-dns"
},
"inbounds": [{"type": "direct", "tag": "dns-up", "listen": "127.0.0.1", "listen_port": 5300}, ...],
"route": {"rules": [
  {"inbound": ["dns-up"], "action": "hijack-dns"},
  {"ip_cidr": ["198.18.0.2/32"], "action": "route-options",
   "override_address": "169.254.1.2"},
  {"action": "sniff"},
  {"rule_set": ["sandbox-allow-domain"], "action": "route", "outbound": "direct"},
  {"protocol": ["http", "tls", "quic"], "domain_regex": ["<a name, not an IP literal>"],
   "action": "reject"},
  {"action": "route", "outbound": "direct"}
]}
```

All other names go to `SINGBOX_DNS_SERVER` (`final`). The DNS filter forwards a local host name only if it is allowed for the sandbox. If an address is unknown, its names are left out and its keyword entries are skipped with a warning.

### Access control
Access is decided by the IP allowlist, and the port is required. An `@wsl-host` / `@container-host` entry also allows the host's names on the same ports, so they resolve for that sandbox:

```
# global_rules/allowed_ips.conf (all sandboxes)
@wsl-host:8080
```

Other ports on both hosts stay blocked. A rule can also go into one
sandbox's project allowlist instead of the baseline.

### When an address changes
Restart the gateway (stop_gateway.sh, then `start_gateway.py`). It detects the new addresses and updates the DNS answers and the keyword rules. Agent configuration (for example Pi's `http://openet-pc.local:8080/v1`) does not change. The gateway answers use sing-box's default DNS TTL, so a sandbox that caches DNS may keep an old address briefly; restart it if needed.

### Bypass mode
With `--bypass-egress`, the gateway is not used and none of this applies. Podman's `/etc/hosts` maps `host.containers.internal` to the container host (169.254.1.2, all ports). The WSL host (Windows) is reachable on every port by address (see Bypass mode).

## Sandbox lifecycle and garbage collection
### Sandbox identity
Every `agent_sandbox_start.py` launch creates a new sandbox with:
- A random 3-character hex sandbox ID (e.g. `a42`), checked
  against existing sandboxes to avoid collisions (4096 possible
  values; retries on collision).
- A fresh WireGuard keypair (no key reuse between runs).
- A unique WireGuard tunnel address (10.100.0.N).
- Its own isolated podman network (`sandbox-net-<sandbox-id>`).
- A container named `<project>-<harness>-<sandbox-id>`.

The sandbox state lives in `egress/gateway/sandboxes/<sandbox-id>/`: `sandbox.json` (metadata: `sandbox_id`, `project`, `wg_address`, `net_name`, ...), `cidfile` (podman container ID), `wg.key`, `wg.pub`, `wg0.conf`.

Multiple sandboxes can run simultaneously for the same project.
They share the project's allowlist but are isolated from each other (separate WireGuard identities, separate networks).

### Normal cleanup
When the container exits, agent_sandbox_start's `finally` block:
1. Removes the sandbox's network (`sandbox-net-<sandbox-id>`; the gateway is disconnected first). It goes first, so the WireGuard index and subnet are not reused while the network still exists.
2. Removes the sandbox from `sandboxes.json` (under `.sandboxes.lock`).
3. Deletes the sandbox directory (keys, config, metadata).
Podman's `--rm` removes the container itself and the cidfile.

### Abnormal exit
If agent_sandbox_start is killed (SIGKILL, host crash), the `finally` block does not run. The sandbox directory, `sandboxes.json` entry and network remain. The container may or may not still exist (depending on whether podman cleaned it up).

### Garbage collection
`egress/gc_sandboxes.py` is a manual script (not a daemon) that cleans up stale sandboxes. Run it when needed:
```
egress/gc_sandboxes.py           # clean up stale sandboxes
egress/gc_sandboxes.py --dry-run # show what would be cleaned
```

For each sandbox directory, it checks:
1. Does the cidfile exist? If not, the container exited.
2. If the cidfile exists, is the container running (`podman ps`)?
   If not, the container was removed but the cidfile was not.

Stale sandboxes are cleaned up:
- Removed from `sandboxes.json`.
- Sandbox directory deleted (keys, config, metadata).
- Orphaned sandbox networks removed (their `net_name`, if no remaining sandbox uses it; the gateway is disconnected first).

## Pi configuration and harness integrity
The Pi harness is what Pi loads: extensions, settings, and model definitions.
The agent must not change these, because they run with the agent's permissions in every later session.

### Where the files live
Pi's agent folder in the container is `/opt/pi-agent`, in the image.
The pi Containerfile sets `ENV PI_CODING_AGENT_DIR=/opt/pi-agent`, so the `pi install` lines of the build write there (`npm/`, `git/`, and `packages` in `settings.json`), and Pi reads the same folder at run
Time. 
A project image (`FROM ${AGENT_IMAGE}`) adds its own `pi install` lines; they append to the same `packages` list.

Not `~/.pi/agent`: HOME is a mount (`project_mounts/<project-id>/home`), which
would hide anything the image puts there, and the image does not know
the host user's `$HOME`. `/opt` is not mounted.

The global Pi config dir is `pi/agent/` on the host. `pi/` is the pi harness runtime dir — `<AGENT_SANDBOX_ROOT>/<harness>/`, selected by `--harness` — so the same layout (`agent/`, `persist.conf`) applies to any harness that follows it; today only `pi` is wired up. Its `settings.json` holds only preferences (no `packages`). The build passes the folder as the build context `host-settings` (`podman build --build-context`); the containerfile copies `settings.json` and merges it into the image's, keeping the image's `packages`. This step comes after the installs, so a settings change does not rerun them (the ownership/chmod and the  .built `stamp run after it). It changes the harness image ID, so project images go stale and must be rebuilt.

In the image, `npm/`, `git/` and `settings.json` are owned by root and
not writable by the container user. `/opt/pi-agent` itself is mode 1777
(like `/tmp`), so Pi and the extensions can write their own files there.
The last build step creates the stamp `/opt/pi-agent/.built`.

HOME is the host user's own `$HOME` path, and the project is
`~/<project folder name>`, the working folder, with its project config
in `~/<project>/.pi`.

### Sandbox container mounts

| Container path | Source | Access |
|---|---|---|
| `~` (the host's `$HOME` path, HOME) | `project_mounts/<project-id>/home` | read-write |
| `/opt/pi-agent/<entry>`, each top-level entry of `pi/agent/` except those below | `pi/agent/<entry>` | read-only |
| `/opt/pi-agent/auth.json` | `pi/agent/auth.json` | read-write |
| `/opt/pi-agent/sessions` | `project_mounts/<project-id>/pi/sessions` | read-write |
| `/opt/pi-agent/trust.json` | `project_mounts/<project-id>/pi/trust.json` | read-write |
| `/opt/pi-agent/settings.json`, `npm/`, `git/` | the image | read-only (root's) |
| `/opt/pi-agent/<entry>` listed in `pi/persist.conf` | link to `/harness-store/<entry>` | read-write, kept per project |
| anything else in `/opt/pi-agent` (extension state, `tmp`, `bin`, `models-store.json`, lock files) | the container's own layer | read-write, lost at exit |
| `~/<project>` (working folder) | the project | read-write |
| `~/<project>/.pi` | `project_mounts/<project-id>/pi/.pi` (hides the project's own `.pi`) | read-write |

`/opt/pi-agent` is never mounted as a whole: that would hide the
image's `npm/`, `git/` and `settings.json`. The mount points of the
single entries are in the container's own layer, so nothing is created
on the host for them. Mount points inside host folders must exist, or
podman creates them owned by a container UID the user cannot remove.
The start script creates them as the user: `<project>/` in the HOME
folder and `.pi/` in the project (removed after the run if it created
it).

The read-only list is built when the container starts, from whatever is
in `pi/agent/` at that time. Only `AGENT_DIR_NOT_READ_ONLY` in the start
script is excluded: `settings.json`, `npm` and `git` (in the image),
`auth.json` (read-write), `sessions` and `trust.json` (per project), and
`tmp`, `bin` and `models-store.json`, which Pi writes while it runs. So
anything added later (`skills/`, `prompts/`, `themes/`, `extensions/`,
`mcp.json`, `AGENTS.md`, `SYSTEM.md`, ...) reaches sandbox containers
read-only without a script change.

The start script stops if `pi/agent/settings.json` has `packages`: it
would be ignored. `build_sandbox_image.py` stops too.

### Extension state: lost unless listed in persist.conf

Pi and its extensions write files of their own into their agent folder (for example `models-store.json`, `pi-web-access/`, `web-search-cache/`, `tmp/`, `bin/`, lock files).
In the container, whatever is written in `/opt/pi-agent` outside the mounted entries lands in the container's own layer and is deleted when the container stops

Entries worth keeping (caches that save tokens, API calls and time) are listed in `persist.conf`: `<store-name> <container-path>` per line,  a trailing `/` on either token for a folder. The harness-level `pi/persist.conf` is the default list; a per-project `project_mounts/<project-id>/pi/persist.conf` adds or overrides. The two are merged; a conflict (same store-name or container-path with a different mapping) errors. What is kept is stored per project, in that project's `project_mounts/<project-id>/pi/` dir. The shipped default keeps only `pi-web-access/`; 

At start:
1. The start script merges the two confs and checks each entry (`read_persist(harness_conf, project_conf, mounted)`, with `mounted = mounted_entries(pi/agent)`: the read-only entries from `read_only_entries()` plus `auth.json`, `sessions`, `trust.json`). It stops  with an error on a container-path whose final component is `npm`,  `git`, `settings.json`, `extensions`, `skills`, `prompts`, `themes`, `auth.json`, `models.json`, `.built` (PERSIST_FORBIDDEN), the mounted  entries, or a malformed line.
2. As the user, it creates a folder in `project_mounts/<project-id>/pi/<store-name>` for each folder entry. A folder created by root in the container would not be the user's.
3. It passes the merged list to the container in `PI_PERSIST` as `<name>=<container-path>` pairs (space-separated), the mounted entry names in `PI_AGENT_MOUNTS`, and the host paths of the two confs in `PI_PERSIST_HARNESS_CONF` / `PI_PERSIST_PROJECT_CONF` (for the exit report's hint).
4. The entrypoint, still root, replaces each `<container-path>` with a symlink to `/harness-store/<store-name>` (`/harness-store` is a read-write mount of `project_mounts/<project-id>/pi/`). Then it drops to the user and runs the command.

A folder entry keeps everything written in it. A file entry is created
in the store by the first write through the link. A file saved by
writing a temp file and renaming it over the original replaces the link
with a plain file, so that save is lost; keep its folder instead.

At exit, the entrypoint (root again, after the command ends, also after
a non-zero exit) prints what was written in `/opt/pi-agent` and is lost:
top-level entries that hold anything newer than `.built` and not owned
by root, except the mounted ones, the links, `npm`, `git`,
`settings.json`, `tmp` and `*.lock`; and listed entries whose link was
replaced by a plain file. It keeps the command's exit status. The
`root` filter leaves out what a project image's `pi install` wrote at
build time (newer than the harness's `.built`, but owned by root).

The report goes to stderr (prefix `[sandbox]`), with a hint to add the
entries to the project's `project_mounts/<project-id>/<harness>/persist.conf`,
to `pi/persist.conf` (every project), or in the TUI. The same list is saved,
machine-readable, as `/harness-store/.persist_report.tsv`
(`project_mounts/<project-id>/<harness>/.persist_report.tsv` on the host):
one line per entry, `<name>\t<type>\t<files>\t<kb>`, where type is `dir`,
`file`, or `relinked` (listed in persist.conf but replaced by a rename);
files and kb are empty unless dir. It is written as the host user (via
`setpriv`), atomically (temp file + `mv`), and removed when there is
nothing to report. A name with a tab or newline is printed but not saved.

The entrypoint runs as PID 1 (`sh`). It traps INT and QUIT, so Ctrl+C
ends only the command and the report still runs (without the trap, sh
ends too). The command runs in the background and sh waits for it, so
the TERM of `podman stop` (and HUP) is passed on at once and the report
runs; with the command in the foreground, sh could not pass it on and
podman killed the container after 10 s. A background command gets
`/dev/null` as stdin and ignores INT and QUIT, so stdin is passed
through fd 3 and `env --default-signal=INT,QUIT` resets the signals.
Only SIGKILL (`podman kill`, or `podman stop` when the command does not
exit within 10 s) skips the report.

The persist store is the per-project harness dir
(`project_mounts/<project-id>/pi/`), mounted read-write at
`/harness-store`. The agent can change the cached content, but nothing
Pi loads code or settings from can be listed (PERSIST_FORBIDDEN). For
project-specific skills, `SYSTEM.md` and so on,
use the project's `.pi` (`project_mounts/<project-id>/pi/.pi`).

### Project trust

`trust.json` is per project: `project_mounts/<project-id>/pi/trust.json`, a single-file
mount at `/opt/pi-agent/trust.json`. Pi rewrites it in place
(`writeFileSync`, no rename), so a file mount works. Trusting or
declining a project in one container is kept for every later container
of that project, and no other project sees it. The file starts as `{}`,
so Pi asks for trust at the first start of each project.

`auth.json` stays writable so that OAuth token refresh works. The agent
can read and change it, so keep only credentials that the agent may use.

### Project-level Pi config

Pi reads project-level config only from `<cwd>/.pi` (`settings.json`,
`extensions/`, `skills/`, `prompts/`, `themes/`, `SYSTEM.md`,
`APPEND_SYSTEM.md`, project packages in `npm/` and `git/`). The start
script mounts `project_mounts/<project-id>/pi/.pi` read-write at `~/<project>/.pi`, so
`pi config`, settings changes and project packages persist on the host,
in the sandbox, and never in the project folder. This keeps the project
folder free of harness files, so it can be used with other harnesses.

If the project has its own `.pi` (for example from running Pi on the
host), it is hidden under the mount and left unchanged; the start script
logs a NOTE. If the project has no `.pi`, the start script creates an
empty `.pi` as the mount point (podman would otherwise create it owned
by a container UID the user cannot remove) and removes it after the run.

The agent can change its project's `.pi`, including adding extensions
or replacing `SYSTEM.md`. The change applies to later runs of the same
project only: no other project and no host Pi reads `project_mounts/<project-id>/pi/.pi`.
Pi loads project resources only after project trust is granted (see
Project trust).

### Container HOME
`project_mounts/<project-id>/home` (`PROJECT_MOUNTS_DIR` in `paths.env`) is the container's `$HOME`, mounted at the host's `$HOME` path with the same `HOME`. Pi's config and sessions are in `/opt/pi-agent`, and the project is a separate mount, so neither lands in this folder. It is for other tools that write under `~`. (Persisted `/opt/pi-agent` caches live in `project_mounts/<project-id>/pi/`, not here — see "Extension state".)
- Extension caches, for example pi-lens (`~/.pi-lens`: downloaded tools, grammars, logs),
- Npm and yarn caches (`~/.npm`, `~/.yarn`), `~/.cache`
- shell history (`~/.bash_history`) in `--exec` shells.

The container runs as the host user, so it needs a writable HOME; it is
on disk rather than tmpfs so caches survive between runs (otherwise
pi-lens downloads its tools at every start). It is one folder per
project, so nothing written there is shared between projects. It sits
outside `pi/` because it is not specific to Pi: other agent harnesses
can use the same per-project HOME.

### Project image

Images are built in three layers: `localhost/sandbox-base` (network
tools), `localhost/<harness>` from `image_build/harness_layer/<harness>/`
(chosen with `--harness`, which is required: there is no default
harness), and an optional project image.
A project normally runs on `localhost/<harness>:latest`. If
`image_build/project_layer/<project-id>/Containerfile` exists
(`PROJECT_LAYER_DIR` in `paths.env`), the project runs on its own image
built from it, for system packages the agent cannot install itself.

Building and running are separate. `image_build/build_sandbox_image.py`
builds; `agent_sandbox_start.py` only runs and never builds. Both use
`helper_scripts/project_image.py` for the project image's name and tag, so
the start script looks for exactly the image the build script made.

- The image is named `localhost/<harness>/<project name>-<3 hex>`, for
  example `localhost/pi/home-user-my_project-photo_merge-c15`. The 3 hex
  characters are a hash of the project id, so the name stays the same at
  every build and two folders with the same name still differ. It is tagged with a fingerprint of every file in
  `image_build/project_layer/<project-id>/` and the ID of the agent
  image. An image with that tag is up to date.
- The start script checks that `sandbox-base`, the harness image and (if
  the project has a layer) the up-to-date project image exist. If one is
  missing or out of date, it stops, lists what is missing and prints the
  `build_sandbox_image.py` command that builds it. It does the same for
  the gateway image, pointing to `image_build/egress/build.sh`.
- `build_sandbox_image.py --harness <harness> --project <id or folder>` builds
  `sandbox-base`, the harness and the project image (with `--pull=never`,
  so the base is always the local harness image), and removes the
  project's older builds that no container uses. A `Containerfile` that
  is unchanged is not built again, even if the packages it installs have
  newer versions. `--rebuild` builds every image the command involves
  (`sandbox-base`, the harness, the project) again with `--no-cache` under
  the same tags; for `sandbox-base` it also pulls a newer
  `debian:bookworm-slim` if there is one. The images the rebuild
  replaced are removed, except one a container still uses.
- The build runs on the host network as root inside the build, outside
  the egress gateway. `image_build/` is never mounted into a container,
  so the agent cannot change what is built.
- The project `Containerfile` starts with `ARG AGENT_IMAGE` and
  `FROM ${AGENT_IMAGE}`. `project_image.build()` passes the `--harness`
  image as `--build-arg AGENT_IMAGE=localhost/<harness>:latest`,
  so one `Containerfile` works with every harness; each harness gets its
  own project image, because the agent image ID is part of the tag.
  `project_layer/Containerfile.example` is a template.
- After the build, `build_sandbox_image.py` checks that the agent image's
  layers are the start of the project image's layers. A `Containerfile`
  `FROM sandbox-base` (or any other image) would build, but the container
  would have no harness in it, so the script removes that image and
  stops with an error naming the two lines to use.
- `--base-image` runs the project on the agent image anyway.
- The runtime config dir and mounts are harness-parameterized: the start
  script derives `<AGENT_SANDBOX_ROOT>/<harness>/` from `--harness` and uses
  the same `agent/`, `persist.conf` layout for any
  harness. Today only the `pi` harness has an image and an agent contract
  (`/opt/pi-agent`, the `pi` command, the entrypoint); a second harness needs
  its own Containerfile in `image_build/harness_layer/<name>/` and its own
  agent contract before it can run.

### Environment and command

`PI_CODING_AGENT_DIR` comes from the image, so `pi` behaves the
same whether it is the default command or run with `--exec`:

| Variable / option | Value |
|---|---|
| `HOME` | the host's `$HOME` (for example `/home/user`) |
| `PI_CODING_AGENT_DIR` | `/opt/pi-agent` (`ENV` in the pi Containerfile) |
| `PI_PERSIST` | the checked entries of `pi/persist.conf` |
| `PI_AGENT_MOUNTS` | the entry names mounted on `/opt/pi-agent` (for the exit report) |
| `PI_PERSIST_HARNESS_CONF`, `PI_PERSIST_PROJECT_CONF` | host paths of the two persist.conf files (for the exit report's hint) |
| working folder (`--workdir`) | `$HOME/<project folder name>` |

The entrypoint (`ENTRYPOINT` in the start script, run by `/bin/sh` as
root) creates the persist links, drops root (`setpriv` to the host
user) and runs the command without `exec`, then prints the exit report
(and saves it to `/harness-store/.persist_report.tsv`) and exits with the command's status. The command is `pi` by default, or `sh -c "<command>"` with `--exec "<command>"`.
The start script does not pass arguments
through `--`; options for Pi go in the `--exec` command, for example
`--exec "pi --resume"`.

### Session isolation

Each container sees only its own project's state. The start script
mounts `project_mounts/<project-id>/pi/sessions`, `project_mounts/<project-id>/pi/trust.json`,
`project_mounts/<project-id>/pi/.pi` and `project_mounts/<project-id>/home`, and
never mounts `project_mounts/<id>/pi/` or `project_mounts/<id>/home/`, which hold every
project's. Sessions are not stored inside the config dir. `pi/agent/sessions/` is
never mounted; the start script refuses to run if it is not empty (the
old layout).

As on a host, Pi files sessions in a subfolder named after the working
folder, for example `project_mounts/<project-id>/pi/sessions/--home-node-photo_merge--/`.
