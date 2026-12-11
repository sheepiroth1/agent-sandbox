
# Architecture Overview
Two rootless containers work together: a **sandbox container** runs the harness (pi, Claude Code or Codex), and an **egress gateway** controls its network.
- The **egress gateway** is a router and firewall. It uses WireGuard to tell sandboxes apart. It enforces the network allowlist with a DNS filter (answers only allowed names), nftables (checks the destination address) and sing-box (checks the name in the connection). See `allowlist_rework_plan.md`.
- The **sandbox container** runs the harness. `agent_sandbox_start.py` generates WireGuard keys, mounts the project, and starts the container.
- Each sandbox reaches the gateway through its own isolated network (`sandbox-net-<id>`, where `<id>` is the sandbox id). Sandboxes cannot talk to each other, and a sandbox can reach the internet only through the gateway.

# Main Considerations
## Rootless
Both containers run rootless. Increases security as compromise of container runs as user

### Default Deny
All sandbox traffic goes through the Egress Gateway which applies network ACL based on the project that the sandbox is working on
To provide modularity and scalability, the design uses a baseline and per-project network ACL
To provide further modularity, the baseline network ACL supports ACL categories

### Traffic Identification
The sandbox container connects to the Egress Gateway via WireGuard. 
WireGuard identifies the sandbox container network traffic as it is a cryptographically strong authentication.
Even if a sandbox container manages to change its network configuration, it cannot spoof as another sandbox container without getting the WireGuard keys of that other sandbox container.

### Fail-Closed
The sandbox container's only network interface (besides loopback) is on its isolated podman network. This network is created with `--internal`, which means it has no gateway to external networks. The only host reachable from the sandbox is the gateway container at `10.90.N.254`.
If the Egress Gateway is down, the sandbox container loses all network connection. 
If the harness manages to modify the routing settings, the network traffic does not route as the sandbox cannot reach any other gateway

## Modular Images
To provide modularity, the sandbox container images are built on layers. 
An `sandbox-base` layer provides the tools that all sandbox containers require.
A harness_layer builds on the `sandbox-base` layer to install the harness
A project_layer builds on the `sandbox-base` + harness to install per-project tools and packages

### Supports Multiple Harnesses per Project
This design supports running multiple harnesses to work on the project as each sandbox has a harness-project-3-hex-character identification.

### Easy to Use
User requires minimal configuration to start using agent-sandbox
A starter script `agent_sandbox_start.py` runs the sandbox container, sets everything properly, then shows the harness TUI just like how a user would run `claude`, `codex` on the project
User still needs to do some setup and maintenance such as
- Putting the API Key's environment variable in secrets.env
- Per-project packages to install
- Harness extensions
- Rebuilding the container image if required (the starter script will indicate and provide command)

### Minimal Disruption for Runtime Changes
As the user uses agent-sandbox, some runtime config may change. For example
- Adding or removing a network ACL
- Initializing a new container which creates a new WireGuard connection
Hence, this design uses software stack that supports runtime configuration reload without requiring a restart. It also has helper scripts to cover feature gaps by compiling the changes and triggering the reload 

# Files and Folders
```
Legend
- ▣ = mounted to sandbox container
- ⇄ = mounted to egress gateway
- ro = read-only, rw = read-write, ov = overlay (read-only lower folder + read-write upper folder, seen as one folder)
- icon on a folder = the whole folder is mounted; icon on a file = only that file is mounted
- → <path> = where it is mounted in the container

~/agent-sandbox/
├─ agent_sandbox_start.py                 # Starter script: runs a sandbox
├─ paths.env                              # Shared path definitions and internal constants
├─ settings.conf                          # User-tunable settings (DNS upstream, @wsl-host / @container-host overrides)
├─ architecture.md
├─ helper_scripts/
│  ├─ project_image.py                    # helper script to manage image name, tag and build
│  ├─ harness_config.py                   # Config folder overlay, lower folder cache (JSON merge), changes, undo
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
│  │  │  ├─ dns-pNN.log                    # Raw: a project's DNS queries (NN = project slot; both DNS filters)
│  │  │  ├─ nft-drops.json                 # Raw: connections nftables dropped (ulogd2)
│  │  │  └─ boringtun.log, ulogd.log       # Daemon logs
│  │  └─ scripts/                          # Baked into the gateway image (flat /opt/gateway/scripts/)
│  │     ├─ entrypoint.sh                  # Gateway entrypoint (checks wg, dnsmasq, sing-box)
│  │     ├─ controller.py                  # Daemon: WireGuard, sing-box, nftables, DNS filter, ulogd2, netlog; watches allowlists → merge → apply
│  │     ├─ address_check.py               # Allowlist → per-sandbox plan → nftables sets/chains (shared by both DNS filters)
│  │     ├─ dns_filter_dnsmasq.py          # DNS filter: one dnsmasq per project (DNS_FILTER=dnsmasq)
│  │     ├─ dns_filter_builtin.py          # DNS filter: built into the controller (DNS_FILTER=builtin)
│  │     └─ netlog.py                      # Network log: raw logs → netlog.db
│  │
│  ├─ sing-box/                            # sing-box only (SINGBOX_DIR) — generated outputs + loader
│  │  ├─ merged/ -------------------- ⇄rw  # Merged rules of global + per-project. Generated by singbox_loader
│  │  │  └─ <project-id>/
│  │  ├─ runtime/ ------------------- ⇄rw  # Generated at run time
│  │  │  ├─ config.json                    # sing-box config
│  │  │  ├─ rules/                         # sandbox-allow-domain.json (sing-box name check)
│  │  │  ├─ dnsmasq/                       # pNN.conf per project slot (DNS_FILTER=dnsmasq)
│  │  │  ├─ project_slots.json             # Project -> slot (1-99); restored when the gateway restarts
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
├─ pi/                                      # pi harness runtime dir (claude/, codex/ alike)
│  ├─ secrets.env.example                   # Secrets template
│  ├─ secrets.env                           # Runtime secrets via env vars (read by start script, passed as --env-file)
│  ├─ config/ ----------------------- ▣ov   # Global harness config, the overlay's lower (read-only) folder:
│  │  │                                     #   claude/config → /opt/claude, codex/config → /opt/codex.
│  │  │                                     #   For pi, its copy in .cache/ (below) → /opt/pi. Never written by a sandbox
│  │  ├─ settings.json                      # pi: merged with the image's /opt/pi/settings.json in .cache/ (JSON merge)
│  │  └─ models.json, other files           # → /opt/pi/<name> (APPEND_SYSTEM.md, web-search.json, ...), read-only
│  └─ .cache/ ----------------------- ▣ov   # Only when the image has files in /opt/<harness> (pi): the overlay's lower
│     │                                     #   folder is built here instead of config/ → /opt/pi
│     ├─ image-<image id>/                  # /opt/pi copied out of the image (extensions npm/ git/, settings.json)
│     └─ lower-<image id>-<hash>/           # image-<id>/ (hard links) with config/ copied on top, JSON files merged:
│                                           #   the lower folder used. Rebuilt when the image or config/ changes;
│                                           #   unused ones removed
│
├─ project_mounts/                          # Per-project data mounted onto containers, kept on host
│  └─ <project-id>/
│     ├─ home/ ---------------------- ▣rw   # → $HOME (the host's $HOME path, e.g. /home/user), shared across harnesses
│     └─ pi/                                # Per-project harness folder; never mounted as a whole (claude/, codex/ alike)
│        ├─ config/ ----------------- ▣ov   # Upper (read-write) folder of the overlay → /opt/pi: what this project
│        │                                  #   wrote there (login, sessions, trust.json, pi install, mcp add,
│        │                                  #   settings changes). Kept
│        └─ .work/<run>/                    # Scratch folder the overlay needs while one container runs (podman's
│                                           #   "workdir"; not visible in the container, holds no data). The start
│                                           #   script deletes it when that container exits
│
│  (outside ~/agent-sandbox)
│  <your project>/ ------------------ ▣rw   # → /work/<project folder name> (the working folder), with its own
│                                           #   project config (.pi, .claude, .codex) used as it is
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
│  ├─ sandbox_base/                         # Baseline packages and tools (localhost/sandbox-base)
│  │  ├─ Containerfile                      # ENTRYPOINT sandbox-entrypoint
│  │  ├─ sandbox_wg_up.sh                   # → /usr/local/bin/sandbox_wg_up: brings up the tunnel
│  │  ├─ sandbox-entrypoint.sh              # → /usr/local/bin/sandbox-entrypoint: check, root scripts, drop root
│  │  ├─ sandbox-run-user.sh                # → /usr/local/lib/sandbox/run-user: user scripts, then the command
│  │  ├─ sandbox-startup-check.sh           # → /usr/local/bin/sandbox-startup-check: build and start checks
│  │  └─ startup_scripts.d/                 # → /etc/sandbox/startup_scripts.d/ (copied at build), 000-099
│  │     ├─ root/010-wireguard              # Brings up the tunnel when SANDBOX_EGRESS=1
│  │     └─ user/                           # (.gitkeep)
│  ├─ harness_layer/                        # One folder per harness (HARNESS_LAYER_DIR)
│  │  └─ pi/, claude/, codex/
│  │     ├─ Containerfile                   # Installs the harness, ENV <its var>=/opt/<harness>, CMD
│  │     └─ startup_scripts.d/root/, user/  # Harness startup scripts, 100-199 (none yet: .gitkeep)
│  └─ project_layer/                        # For per-project packages (PROJECT_LAYER_DIR)
│     ├─ Containerfile.example              
│     └─ <project-id>/
│        ├─ Containerfile                   # ARG HARNESS_IMAGE / FROM ${HARNESS_IMAGE}
│        └─ startup_scripts.d/root/, user/  # Optional project startup scripts, 200-299
│
└─ tests/                                   # All tests (tests/README.md: what each needs, how to run)
   ├─ unit/                                 # Gateway parts without containers (merge, ports, network log)
   ├─ tui/                                  # The TUI, headless (run.py)
   ├─ images/                               # Startup scripts of the sandbox images
   └─ network/ ---------------------- ▣rw   # Network rules end to end (run_network_tests.py) → /work/network
      ├─ allowlist/                         #   the test allowlists
      └─ originals/                         #   older versions, kept for reference (not run)
```

# Network Architecture
## Overview
To ensure all outbound traffic routes through the egress gateway, each sandbox is deployed on a dedicated and isolated Podman network connected exclusively to the gateway, with cross-container DNS resolution disabled via `--disable-dns`.
To provide cryptographic source identification of the sandbox for per-project network allowlist enforcement, WireGuard is used
> [!NOTE]
> Technically we can use IP-MAC as the identity also. E.g., during startup, we can setup project-A-pi to use `X.Y.1.Z` and project-B-pi to use `X.Y.2.Z`. If the sandbox managed to modify that IP, it can't route. But IP is not meant to identify the source. Hence, WireGuard is used instead. 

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
- WireGuard network IP convention – `10.100.0.N/24` where `N` is the subnet allocated to the sandbox-egress isolated network
    - `10.100.0.1` – egress gateway WireGuard IP
    - `10.100.0.N` – sandbox WireGuard IP where `N` is the subnet allocated to the sandbox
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
- DNS filter ports on the tunnel addresses – `5300 + N` per project, N = the project's slot 1-99 (`DNS_FILTER=dnsmasq`), or `5299` shared (`DNS_FILTER=builtin`). nftables redirects port 53 of every sandbox of the project there.
- Project slots – a project gets the next free slot after the last one given (1-99, then 1 again) when its first sandbox starts, keeps it while any of its sandboxes runs, and loses it after the last one stops. The slots are saved in `egress/sing-box/runtime/project_slots.json`, so a restarted gateway gives every project the slot it had. The slot names the project's chain, sets, dnsmasq config and DNS log (`pNN`).
Network constants are in `paths.env`
- `WG_LISTEN_PORT`
- `SANDBOX_NET_PREFIX`
- `WG6_SUBNET`
- `WG6_GATEWAY_IP` 
User-tunable settings are in `settings.conf`.
- `SINGBOX_DNS_SERVER` 
- `DNS_FILTER` – `dnsmasq` (one dnsmasq per project, default) or `builtin` (one filter in the controller for all projects)
- `NETLOG_RETENTION_DAYS` – days of network log kept in `netlog.db` (default 3)
- `CONTAINER_HOST_IP` – IP of host that is running the container. Autodetected. If set, override autodetected value
- `WSL_HOST_IP` – IP of WSL host. Autodetected by checking kernel release for `microsoft`. If set, override autodetected value
- `WSL_HOST_NAME` – Hostname of WSL host. Autodetected by checking kernel release for `microsoft`. If set, override autodetected value

# Network Policy
The network policy uses two files – `allowed_domains.conf` and `allowed_ips.conf`.
- `allowed_domains.conf` applies when the sandbox connects to the server by domain name or if the connection is a named connection like (HTTP, QUIC, TLS SNI)
- `allowed_ips.conf` applies when the sandbox connects to the server by IP address.

## Allowed_domains
```conf
# Exact domain:port-spec/protocol
example.com:443/tcp

# UDP only / both
example.com:3478/udp
example.com:443/tcp,udp

# Subdomains:port-spec
# This only matches the subdomain, not example.com
*.example.com:443/tcp
```

## Allowed_ips
```conf
# IPv4:port-spec
192.168.1.1:443/tcp

# IPv4 CIDR:port-spec
10.0.0.0/8:80,443/tcp

# IPv4:port-spec/protocol
10.0.0.53:53/udp

# [IPv6]:port-spec
[2001:db8::1]:443/tcp

# [IPv6 CIDR]:port-spec
[2001:db8::/32]:80-443/tcp

# WSL host:port-spec
# only used when agent-sandbox runs on WSL. Lets the sandbox container reach services on the WSL host (Windows)
# @wsl-host is dynamically translated at runtime
@wsl-host:8080/tcp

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
`start_gateway.py` detects the platform (WSL or plain Linux) and the addresses, and passes them to the gateway container (`CONTAINER_HOST_IP`, `WSL_HOST_IP`, `WSL_HOST_NAME`). Each can be override in `settings.conf`.

## Rules Merge
If there are entries of the same domain or network, the script performs a union. 
> [!NOTE]
> The more permissive rule will take effect as it encompasses the less permissive rule

The merge is done by a dedicated library `helper_scripts/merge_allowlist.py` for consistency. The gateway `controller.py` and TUI calls `merge()`  to get the rules

## Category Files `(allowed_*.d/)`
Each allowlist directory (baseline or project) can also hold `allowed_domains.d/` and `allowed_ips.d/`. 
Every `*.conf` file in them is merged together with `allowed_domains.conf` / `allowed_ips.conf`, with the same format
To add a category, create a folder in `allowed_domains.d/` and create a conf file in the folder. 
The controller watches these folders and reloads at once.
The baseline categories are the rules of the Docker sbx "balanced" preset (`sbx_policy.txt`)

# Network Policy Enforcement
## Enforcement Mechanisms
Three main mechanisms that enforce the allowlist
1. DNS Filter – dnsmasq or a custom-built Python script
2. Firewall – nftables
3. Sing-box - proxy

## How they work together
- DNS filter provides the first filter. If the sandbox wants to resolve a domain name
  - If the domain name is not in project's allowlist, return `NXDOMAIN`
  - If the domain name is in project's allowlist, return the resolved IP. Keyed on the asked name, so CNAME chains work. Then, add the resolved IP to the nftable ruleset of the project's protocol-port group. This binds the domain name to an IP for nftable to enforce as nftable only understands IP
- The nftable enforces the IP and non-named connections. Non-named connections are protocols that is not TLS, HTTP and QUIC
  - If connection matches the project's nftable rule, pass. It then sends the network traffic to sing-box
  - If connection did not match the project's nftable rule, drop
  - Every packet is checked, not only the first one of a connection (see "Address lifetime")
- Sing-box enforces the named connections (TLS, HTTP and QUIC) by extracting the name fields from it
  - If name in project's domain allowlist, pass
  - If name not in project's domain allowlist, drop
Together, the three mechanisms cover different types of network connections

```
┌──────────────────────────────────────────────────── SANDBOX CONTAINER  ────────────────────────────────────────────────────┐
│                                                                                                                            │
│   program (harness, curl, git, npm, ssh, ...)                                                                              │
│      │ (a) DNS lookup: resolv.conf → gateway's tunnel address                                                              │
│      │ (b) connection to an address:port (TCP or UDP)                                                                      │
│      ▼                                                                                                                     │
│   routing table: default route = wg0   (set by startup script 010-wireguard; the user can't change it: no capabilities)    │
│      ▼                                                                                                                     │
│   wg0 (boringtun) ─ encrypts with the sandbox's own WireGuard key ── sent over eth0 ──────────────────────────────┐        │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────────────┼────────┘
                                                                                                                    │ UDP 51820
┌──────────────────────────────────────────────── EGRESS GATEWAY CONTAINER ─────────────────────────────────────────┼───────┐
│                                                                                                                   ▼       │
│   wg0 (boringtun) ─ decrypts and identifies the sandbox by the assigned WireGuard IP of 10.100.0.N (.2 to .254)           │
│      │                                                                                                                    │
│      ▼                                                                                                                    │
│ ╔═ nftables PREROUTING ══════════════════════════════════════════════════════════════════╗                                │
│ ║ Port 53 TCP/UDP (DNS request) → rewrite dst port 53 to 5300 + X. Then, redirect to nftable INPUT chain 
│ ║ All else                      → redirect to nftable FORWARD chain
│ ╚═══════════════╤═══════════════════════════════════════════════════════════╤═════════════════╝                                │
│         DNS (a) │                                       everything else (b) │                                              │
│                 ▼                                                           ▼                                                  │
│ ╔═ nftables INPUT ════════════════════╗                                 wg0 → tun0                                                      │
│ ║ rewrite dst port 53 to 5300 + X so  ║                                     │                                                  │
│ ║ that one DNS Filter handles one     ║                                     ▼ 
│ ║ project only. This is to enforce    ║              ╔═ nftables FORWARD ══════════════════════════════════════════════════════╗ 
│ ║ strict separation between projects' ║              ║ dst IP-protocol-port in rule?
│ ║ sandboxes                           ║              ║ └─ no  → DROP
│ ║                                     ║              ║ └─ yes → PASS                                    ║              ║ 
│ ╚═══════════════╤═════════════════════╝              ║ 
│                 ▼                                    ║ 
│ ┌─ DNS FILTER ─────────────────────────────────┐     ║   
│ │ domain name in project's domain allowlist?   │     ║   
│ │ └─ no  → return NXDOMAIN                     │     ║                           
│ │ └─ yes → forward to sing-box DNS to resolve  │     ╚══════════════════════════════════╤══════════════════════════════╝    │
│ │          (127.0.0.1:5300)                    │                                         ▼                                   │
│ │             │                                │                                    sing-box tun0
│ │             ▼                                │                                         │
│ │ add resolved IP to the project's set for the │  
│ │ domaine name's protocol-port group           │                                         ▼                                   │
│ │                                                                ┌─ SING-BOX ─────────────────────────────────────┐
│ │                                                                │ Network traffic is HTTP, TLS, QUICK?
                                                                     └─ no  → PASS
                                                                     └─ yes → Extract TLS SNI / HTTP HOST / QUIC
                                                                    
                                                                     Extracted server name in project domain allowlist?
│ │                                    │                           │ └─ no  → DROP                                                │   │
│ │                                    │                           │ └─ yes → PASS
│ │                                    │                           └──────────────────────┬─────────────────────────────┘   │
│                                                                                         ▼                                │
│                                                                                    eth0 (podman default network)          │
└─────────────────────────────────────────────────────────────────────────────────────────┼────────────────────────────────┘
                                                                                          ▼
                                                                                 INTERNET / host services
```

`@container-host` is detected by `start_gateway.py` on any host where pasta is present (WSL or plain Linux)
`@wsl-host` is detected only under WSL by checking kernel release for `microsoft`. On plain Linux, it is skipped unless `WSL_HOST_IP` is set explicitly
The last three are detected by `start_gateway.py` when not set.

## Limitations
As this setup does not perform MitM to allow certificate pinning to work, some enforcement mechanisms may be bypassed
1. Domain fronting – an allowed name in the SNI and another site's name in the encrypted Host header to a CDN that serves both. Only MITM could see the Host header. Many CDNs refuse this, but not all.
2. HTTP/2 connection reuse across names (mainly browsers), for the same reason.
3. Extracting domain name from named connection is dependent on sing-box's implementation. If it doesn't handle that protocol, then even if that protocol is a named connection, sing-box won't handle it.

## DNS Filter
Two implementations, chosen with `DNS_FILTER` in `settings.conf`

|                              | `builtin` (default), custom-built python script | `dnsmasq`                                                 |
| ---------------------------- | ----------------------------------------------- | --------------------------------------------------------- |
| What runs                    | one filter inside `controller.py`, port 5299    | one dnsmasq per project, port `5300 + slot`               |
| How it knows the sandbox     | the redirect keeps the source address           | its own port; nftables redirects each sandbox to its port |
| How addresses reach the sets | libnftables (`python3-nftables`)                | dnsmasq `--nftset`                                        |
| Address lifetime             | the DNS answer's TTL + 5 s                      | fixed: 1 hour (`DNS_SET_TIMEOUT`)                         |
| Upstream transport           | the client's: UDP (a truncated answer is passed on, the client asks again over TCP) or TCP | dnsmasq's own handling |
| Failure isolation            | a thread per query: a failing query is answered SERVFAIL, the others are not affected; an address that cannot be added to the set is not handed out (SERVFAIL); at most 32 queries in progress per sandbox; a server thread that exits is started again | a process per project: a crash affects that project |
| Memory                       | constant                                        | about 5 MB per project                                    |
| Allowlist change             | in-memory update                                | restarts that project's dnsmasq                           |

## Address lifetime
How long an address returned by the DNS filter stays allowed, and what happens to connections that are open when it expires or when a rule changes. nftables checks every packet a sandbox sends; there are two cases.

**New connections** must go to an address in the project's set for that name's protocol-port group (`d_pNN_<group>_4/6`). An address stays in the set until it expires:
- `builtin`: the TTL of the DNS answer that returned it, plus 5 seconds. The 5 seconds are for answers with TTL 0 or 1 (otherwise the name would be unusable) and for clients that connect a moment after the lookup (IPv4/IPv6 racing, a slow TLS start, a retry). A new answer renews the address with its own TTL. A later answer with less time left (another sandbox of the project got it from sing-box's DNS cache) does not shorten what an earlier answer gave: the set is shared by the project's sandboxes.
- `dnsmasq`: the set's fixed timeout, `DNS_SET_TIMEOUT` (1 hour). dnsmasq cannot follow the TTL: its `--nftset` adds addresses without a timeout and never passes the TTL, and adding an address that is already in the set does not renew it (nftables keeps the running timer). So a new connection to the address renews it instead.
- Traffic never renews an address with `builtin`: once DNS stops returning it, a new connection to it is possible for at most the rest of its TTL + 5 seconds.

**Open connections** do not depend on the set. The first packet of a connection that the set allowed stamps the connection with its group's connection mark (`ct mark`, kept by the kernel with the connection). Every later packet passes while the mark is the group's current one, also after the address expired, so a long download or an idle SSH session keeps working until it ends.

When an update takes permission away from a group, its open connections are cut at their next packet:

| Change | Open connections of the group |
| --- | --- |
| A name removed from the group (or moved to other ports or another protocol) | cut: the group gets a new mark and its set is emptied (its addresses are learned again by the names that still use it) |
| A name added, or another group changed | kept |
| The group's last name removed | cut: the group and its rules are gone |
| An IP allowlist rule removed | cut: IP rules are checked on every packet against the static `i_` sets |
| The project blocked, or the gateway restarted | cut: the WireGuard peers are removed / the tunnel restarts |

Marks are numbers the controller hands out (`address_check.ConnectionMarks`), unique while the gateway runs and never 0, so an unstamped connection never passes on a mark. Only the gateway's own table sets and reads them.

Tested by `tests/network/sandbox_address_lifetime_test.py` (the timeout is the answer's TTL + 5 s, a held connection survives its address expiring while a new one is refused until the next lookup, and removing a name of the group cuts the held connection) and `sandbox_live_update_test.py` (removing an IP rule cuts a held connection).

# Policy Controller (`controller.py`)
## At start:
- Starts `boringtun-cli` and waits for the `wg0` interface; sets the gateway's tunnel addresses and adds a WireGuard peer for every sandbox in `sandboxes.json`.
- Installs the nftables base table.
- Writes the static sing-box config (`config.json`: DNS upstream, HTTPS/SVCB answered empty so there is no ECH, local host names, the container-host stand-in rewrite, the route rules), checks it with `sing-box check`, and starts sing-box.
- Starts the DNS filter selected by `DNS_FILTER`.
- Restores the project slots from `project_slots.json` (see "Project slots" under "Other addresses").
- Starts `ulogd` and `netlog.py` (network log).

## On a change
Triggers for an update:
- Sandbox started or stopped by polling `sandboxes.json` every 2 seconds (new, stopped and changed sandboxes)
- Allowlist file changed by watching `global_rules/` and `project_rules/` with `inotify` (0.5s debounce)
- A retry (see "Failures")

Triggers for a check (step 7 alone; a difference starts a retry):
- nftables changed: `nft monitor` reports any change to the gateway table, except the addresses the DNS filter adds to the DNS-learned sets
- The rule set folder changed (`inotify` on `rules/`)
- A `dnsmasq` exited
- Every 5 minutes, as a backstop

Actions, in this order:
1. Sandboxes changed: updates the WireGuard peers (adds new sandboxes, removes stopped ones, replaces a peer whose key or address changed; none for a blocked project) and creates an empty rule folder for a new sandbox's project.
2. Validates and merges the rules of every project with running sandboxes (`merge_allowlist`, see "Rules Merge") and writes the `merged/` inspection files. An invalid allowlist file rejects the whole update before anything is applied: it is logged as rejected and the previous policy stays active.
3. Gives a project a slot when its first sandbox appears and releases it after the last one stops; one `ProjectPlan` per project, shared by its sandboxes. A slot whose chain is still in nftables (a failed update) is not given to another project.
4. Applies nftables in one `nft -f` transaction that rewrites everything the gateway owns in its table: the table's own chains and rules, every project's chain and sets, the per-sandbox dispatch and DNS redirects. Any other chain or set in the table (a project that left, or one added by hand) is deleted. So every update also undoes changes made by hand. A DNS-learned set is flushed only if a name that used it was removed or moved to other ports or another protocol. The controller records what nftables now has right after the transaction succeeds, so a later step failing does not make the next update remove things twice.
5. Updates the DNS filter: starts or stops a project's dnsmasq, and restarts one whose config changed or that exited (dnsmasq does not re-read its name rules on SIGHUP); the builtin filter updates its rules in memory.
6. Writes the sing-box domain rule set (`sandbox-allow-domain.json`, `singbox_loader`). sing-box reloads the rule set by itself.
7. Checks that the three are on the same version (`out_of_sync`):
    - nftables: lists the live table (`nft -j`) and compares the project chains and sets, the dispatch of each sandbox address to its project's chain and the DNS redirect to its project's port. It also compares the whole table (every chain, rule and static set, without the DNS-learned addresses) with a copy taken right after step 4, which finds any change not made by the controller;
    - DNS filter: each project's `dnsmasq` is running with the current config and none is left for a removed project; the builtin filter's rules match the sandbox addresses;
    - sing-box: the rule set file holds the current rules (sing-box cannot report which rules it loaded; it reloads the file when it changes).

nftables and the DNS filter go first and the sing-box name check last, so if a step fails, what is applied is never more open than the old or the new policy.

### Failures
- **Rejected** (invalid allowlist, step 2): nothing was applied; the previous policy stays active everywhere. Nothing to retry until the file is fixed.
- **Failed** (steps 3-6 raised, or step 7 found a difference): the three may be on different versions. The controller redoes the whole update, up to 3 times, 1 second apart. Attempts count as one run until the gateway has been in sync for 10 seconds, so a `dnsmasq` that exits soon after each start is not retried forever.

Every problem is tied to a project where possible:

| Problem                                                                        | Tied to                     |
| ------------------------------------------------------------------------------ | --------------------------- |
| nftables refuses the transaction                                               | each project whose part `nft -c` refuses on its own; none if every part passes alone or the table's own part fails |
| A project's chain or sets missing or changed, its dispatch or DNS redirect wrong | that project              |
| The table's own chains changed, the table missing, a chain or set that is not the gateway's | none           |
| A project's `dnsmasq` cannot start, exited, or runs an old config              | that project                |
| A `dnsmasq` left for a project that left; the builtin filter's thread exited   | none                        |
| The rule set file cannot be written or holds other rules                       | none                        |

Still failing after the 3 retries:
- **Tied to projects only**: those projects are blocked. Their sandboxes' WireGuard peers are removed, which cuts every connection, including the DNS filter. The project is left out of nftables, the DNS filter and the rule set. The next change (any allowlist file, or a sandbox starting or stopping) tries it again; its peers come back only after that update is in sync. A blocked project whose last sandbox stops is no longer blocked.
- **Not tied to a project**: the gateway stops itself (the controller exits, so the container stops) and every sandbox loses its network. `start_gateway.py` starts it again.

Where the user sees it:
- `egress/gateway/logs/controller.log`: the controller's whole log (also in `podman logs egress-gateway`), kept after the gateway stops. Every retry, blocked project and stop is logged with the problems (dnsmasq's own error, every nft error with the statement it refused, host paths) and the next step to take.
- `egress/gateway/logs/gateway_status.json`: the blocked projects and why the gateway stopped, each with the problems and the next step, for the TUI.
- The TUI: the gateway status (top right) adds `· 1 project blocked (g)` or `by an error (g)`, a blocked project's running sandboxes show `⊘`, and the gateway popup (`g`) shows the problems and the next step, with `l` for the log.

Generated files are written atomically, by rename in the same folder (`merged/`, `config.json`, the domain rule set, `project_slots.json`). No restart of sing-box or of the gateway is needed.

## Sandbox Creation
1. `agent_sandbox_start.py`
    - Generates a random 3 hex char sandbox ID and WireGuard keypair. 
    - Registers the sandbox in `sandboxes.json`. 
    - Creates an isolated podman network and connects the gateway to it if the gateway is running.
    - Passes `--network sandbox-net-<sandbox-id>:ip=10.90.N.2`, `--device /dev/net/tun`, `--cap-add NET_ADMIN`, `--no-hosts`, and the WireGuard config to the sandbox container. The container is named `<project>-<harness>-<sandbox-id>`.
2. The container mounts the sandbox's WireGuard config at `/etc/wireguard/wg0.conf`.
3. The image entry point runs the base startup script `root/010-wireguard`, which runs `sandbox_wg_up` (built into the sandbox-base image) because `SANDBOX_EGRESS=1` (see "Startup scripts"). `wg-quick up` is not used: it writes to /proc/sys, which is read-only in a rootless container. Only `wg-quick strip` is called, to parse `wg0.conf` into a `wg setconf` payload.
4. `sandbox_wg_up`
    - Starts `boringtun-cli`, which creates a userspace TUN device and establishes the WireGuard tunnel to the gateway at `10.90.N.254:51820`.
5. `sandbox_wg_up` sets the default route through wg0, writes the DNS servers from `wg0.conf` (the gateway's tunnel addresses) to `/etc/resolv.conf`, and writes a loopback-only `/etc/hosts`.
6. After the other startup scripts, the entrypoint drops privileges via setpriv and runs the harness. 

## DNS resolve flow
The sandbox's `wg0.conf` contains `AllowedIPs = 0.0.0.0/0` (and `::/0` when IPv6 is enabled). 
`sandbox_wg_up` reads this setting and sets the default route to point through the WireGuard interface (`ip route replace default dev wg0`). All traffic enters the tunnel.

The only exception is the WireGuard UDP packets themselves (to the gateway endpoint at 10.90.N.254:51820). No `fwmark` rule is needed: the isolated network's more-specific route to 10.90.N.254 keeps the endpoint reachable outside the tunnel, so a plain default route via wg0 is enough.

### Addresses
`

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

# Garbage collection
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

# Container Mounts
All harness is mounted to the `/opt/<harness>` folder in the container. E.g., `/opt/pi`, `/opt/claude`, `/opt/codex`. The harness image `containerfile` points the harness there with its own env var
Container HOME is mounted over with `project_mounts/<project-id>/home` to allow persistent HOME for each project

The image may fill `/opt/<harness>`. For pi, the `pi install` lines of the
pi Containerfile write there (`npm/`, `git/`, and `packages` in
`settings.json`), then the Containerfile removes everything else there. A
project image (`FROM ${HARNESS_IMAGE}`) adds its own `pi install` lines;
they append to the same `packages` list. The host's config is not part of
any build.

The global config of a harness is `<harness>/config/` on the host
(`<harness>/` is the harness runtime dir `<AGENT_SANDBOX_ROOT>/<harness>/`,
selected by `--harness`). No sandbox writes to it.

### The config folder: an overlay per project

The config folder is a podman overlay mount
(`<lower>:/opt/<harness>:O,upperdir=<upper>,workdir=<work>`,
`helper_scripts/harness_config.py`):

| Layer | Host folder | Access |
|---|---|---|
| lower | the global config `<harness>/config/`; if the image has files in `/opt/<harness>` (pi), a cached folder `<harness>/.cache/lower-<image id>-<hash>/` | read-only |
| upper | `project_mounts/<project-id>/<harness>/config/` | read-write, kept |
| work | `project_mounts/<project-id>/<harness>/.work/<run>/` | one per run, removed after it |

- Everything the harness writes in the config folder lands in the
  project's upper folder: its state (sessions, history, logins, caches) and
  every config change (`pi install`, `pi mcp add`, `claude mcp add`,
  `codex mcp add`, settings). So these work in the sandbox, are kept, and
  apply only to that project. The global config and other projects never
  change.
- Logins are per project too (pi's `auth.json`, Claude Code's
  credentials, Codex's `auth.json`): there is no shared login.
- A change to the global config shows in every project at the next start,
  unless the project changed that same file: the project then keeps its
  own copy, which no longer follows the global file. A deleted global
  entry is a whiteout in the upper folder; a folder the project replaced
  as a whole is opaque (its global content is hidden).
- A path with `,` or `:` cannot be part of the mount; the start script
  refuses it (also the project folder name).

The lower folder (`lower_dir()`): the image's `/opt/<harness>` is copied
out once per image (`<harness>/.cache/image-<image id>/`, `podman create`
+ `podman cp`). If it is empty (claude, codex), the lower folder is
`<harness>/config/` itself. Otherwise it is a folder of hard links to the
image copy (`cp -al`) with the entries of `<harness>/config/` copied on top.
An entry in both is the global one, except a JSON file in both (pi's
`settings.json`), which is merged (`merge_json()`): objects key by key,
lists joined (image entries first, no duplicates), the global value wins
anything else. So the image's `packages` and the user's settings are both
kept. The folder is named after the image ID and a hash of the global
content, so a change in `<harness>/config/` or a new image builds a new one
at the next start. It is never written to. `gc_cache()` removes the cached
folders that no container names in its mounts (`podman inspect`).

Two sandboxes of the same project and harness at the same time share the
upper folder, each with its own work folder. This is allowed; the start
script prints a NOTE when another work folder exists.

### Sandbox container mounts

| Container path | Source | Access |
|---|---|---|
| `~` (the host's `$HOME` path, HOME) | `project_mounts/<project-id>/home` | read-write, shared by the project's harnesses |
| `/opt/<harness>` | overlay: lower (above) + upper `project_mounts/<project-id>/<harness>/config` | read-write, writes kept per project |
| `/work/<project>` (working folder) | the project | read-write |
| `/etc/wireguard/wg0.conf` | `egress/gateway/sandboxes/<sandbox-id>/wg0.conf` | read-only (not with `--bypass-egress`) |

`project_mounts/<project-id>/` and `project_mounts/<project-id>/<harness>/`
are never mounted as a whole.

`agent_sandbox_start.harness_mounts()` describes the config folder mount.
The TUI's Mounts tab uses it too (type `ovl`, host `<lower> + <upper>`).

### Config changes (no review)

Nothing is reviewed or approved for now. The TUI's Config tab lists the
project's layer, one row per top-level entry of `/opt/<harness>`
(`harness_config.changes()`: `changed`, `deleted` for a whiteout,
`replaced` for an opaque folder; state like sessions included). `d` undoes
an entry (`harness_config.reset()`: `podman unshare rm -rf`, since
whiteouts and copied-up folders can be owned by container UIDs); the global
version, if any, applies again at the next start.

Known gap: the harness in the sandbox can make the same changes as the
user (add an MCP server, install an extension, change the project's
`.pi`, `.claude`, `.codex`), and they run in later runs of that project.
Future: a review of these changes, and monitoring of the project folder
(`.git/hooks`, `.claude`, ...). Startup files in HOME (`.bashrc`,
`.gitconfig`) are not covered either.

### Project trust

Pi's `trust.json` is per project: it is state in the project's config
layer (`project_mounts/<project-id>/pi/config/trust.json`). Trusting or
declining a project in one container is kept for every later container of
that project, and no other project sees it. Pi loads project resources
only after project trust is granted.

### Project config

Harnesses read project-level config from a folder in the working folder
(pi's `.pi`, Claude Code's `.claude`, Codex's `.codex`). That is the
project's own folder at `/work/<project>/.pi` (and so on), used as it is:
no copy and no extra mount. The harness merges the global and the project
config itself. A change made in the sandbox is a change of the project
folder.

### Container HOME
`project_mounts/<project-id>/home` (`PROJECT_MOUNTS_DIR` in `paths.env`) is the container's `$HOME`, mounted at the host's `$HOME` path with the same `HOME`. The harness config is in its config folder and the project is at `/work/<project>`, so neither lands in this folder. It is for other tools that write under `~`:
- Extension caches, for example pi-lens (`~/.pi-lens`: downloaded tools, grammars, logs),
- Npm and yarn caches (`~/.npm`, `~/.yarn`), `~/.cache`
- shell history (`~/.bash_history`) in `--exec` shells.

The container runs as the host user, so it needs a writable HOME; it is
on disk rather than tmpfs so caches survive between runs (otherwise
pi-lens downloads its tools at every start). It is one folder per
project, so nothing written there is shared between projects. It sits
outside `<harness>/` because it is not specific to a harness: all harnesses
of a project use the same HOME.

### Project image

Images are built in three layers: `localhost/sandbox-base` (network
tools), `localhost/<harness>` from `image_build/harness_layer/<harness>/`
(chosen with `--harness`, which is required: there is no default
harness), and an optional project image.
A project normally runs on `localhost/<harness>:latest`. If
`image_build/project_layer/<project-id>/Containerfile` exists
(`PROJECT_LAYER_DIR` in `paths.env`), the project runs on its own image
built from it, for system packages the harness cannot install itself.

Building and running are separate. `image_build/build_sandbox_image.py`
builds; `agent_sandbox_start.py` only runs and never builds. Both use
`helper_scripts/project_image.py` for the project image's name and tag, so
the start script looks for exactly the image the build script made.

- The image is named `localhost/<harness>/<project name>-<3 hex>`, for
  example `localhost/pi/home-user-my_project-photo_merge-c15`. The 3 hex
  characters are a hash of the project id, so the name stays the same at
  every build and two folders with the same name still differ. It is tagged with a fingerprint of every file in
  `image_build/project_layer/<project-id>/` and the ID of the harness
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
  so a sandbox cannot change what is built.
- The project `Containerfile` starts with `ARG HARNESS_IMAGE` and
  `FROM ${HARNESS_IMAGE}`. `project_image.build()` passes the `--harness`
  image as `--build-arg HARNESS_IMAGE=localhost/<harness>:latest`,
  so one `Containerfile` works with every harness; each harness gets its
  own project image, because the harness image ID is part of the tag.
  `project_layer/Containerfile.example` is a template; it also shows
  per-project `pi install` lines and startup scripts (200-299).
- After the build, `build_sandbox_image.py` checks that the harness image's
  layers are the start of the project image's layers. A `Containerfile`
  `FROM sandbox-base` (or any other image) would build, but the container
  would have no harness in it, so the script removes that image and
  stops with an error naming the two lines to use.
- `--base-image` runs the project on the harness image anyway.
- The runtime config dir and mounts are harness-parameterized: the start
  script derives `<AGENT_SANDBOX_ROOT>/<harness>/` from `--harness` and uses
  the same `config/`, `.cache/`, `secrets.env` layout for any harness.

### Adding a harness
Nothing in the start script, the image build or the TUI names a harness.
A harness is `image_build/harness_layer/<name>/Containerfile` (plus its
`startup_scripts.d/`), a plain Containerfile:

```dockerfile
FROM localhost/sandbox-base:latest
RUN npm install -g <package>                 # install the harness (and Node etc.)
ENV <its own var>=/opt/<name>                # its config folder
COPY --chmod=755 startup_scripts.d/ /etc/sandbox/startup_scripts.d/
RUN sandbox-startup-check harness            # its startup scripts, 100-199
CMD ["<name>"]
```

| Harness | Config env var | CMD |
|---|---|---|
| pi | `PI_CODING_AGENT_DIR=/opt/pi` | `pi` |
| claude | `CLAUDE_CONFIG_DIR=/opt/claude` | `claude` |
| codex | `CODEX_HOME=/opt/codex` | `codex` |

The folder name is the harness name: the `--harness` choice, the image
`localhost/<name>:latest`, the config folder `/opt/<name>` and the host
folders `<name>/config/`, `project_mounts/<id>/<name>/`. What the image
puts in `/opt/<name>` becomes the bottom of the config folder (see "The
config folder: an overlay per project").

### Startup scripts

`sandbox-base` sets `ENTRYPOINT ["/usr/local/bin/sandbox-entrypoint"]`. The
start script runs the container with `--user 0`, `--init` and no
`--entrypoint`; the command is the image's `CMD` (the harness), or
`sh -c "<command>"` with `--exec "<command>"`.

1. `sandbox-entrypoint` (as root) runs `sandbox-startup-check --verify`.
2. It runs `/etc/sandbox/startup_scripts.d/root/*` in name order, as root.
3. It drops root: `setpriv` to `HOST_UID`/`HOST_GID`, no groups, no
   capabilities (inheritable and bounding sets cleared), and runs
   `/usr/local/lib/sandbox/run-user`.
4. `run-user` runs `/etc/sandbox/startup_scripts.d/user/*` in name order,
   as the host user.
5. It `exec`s the command, as the host user.

A failing script stops the start. `--init` makes a small init PID 1: it
passes Ctrl+C and the TERM of `podman stop` on to the command and reaps
children.

Each layer's build folder has `startup_scripts.d/root/` and
`startup_scripts.d/user/` (an empty one holds `.gitkeep`). The layer's
Containerfile copies them into `/etc/sandbox/startup_scripts.d/` and runs
the check for its layer:

| Layer | Folder | Range |
|---|---|---|
| base | `image_build/sandbox_base/startup_scripts.d/` | 000-099 |
| harness | `image_build/harness_layer/<harness>/startup_scripts.d/` | 100-199 |
| project | `image_build/project_layer/<project-id>/startup_scripts.d/` (optional) | 200-299 |

Base has `root/010-wireguard`: it runs `sandbox_wg_up` (the tunnel, see
"Sandbox container WireGuard setup") only when `SANDBOX_EGRESS=1`, which
the start script sets unless `--bypass-egress`. The harnesses have none yet.

`sandbox-startup-check` (`image_build/sandbox_base/sandbox-startup-check.sh`,
POSIX sh, one script for all layers):

| When | Fails on |
|---|---|
| build (`sandbox-startup-check base\|harness\|project`) | a name that is not `NNN-<letters, digits, . _ ->`; two scripts in one folder with the same number; a new script outside the layer's range; a script that is not a root-owned executable file writable only by root (or a folder `root/`, `user/` that is not root's); a lower layer's script changed or removed |
| start (`--verify`) | any script added, changed or removed since the build |

At build it appends each new script (layer, path, sha256) to
`/etc/sandbox/startup_scripts.d/.manifest`; `--verify` compares the scripts
with it. The image's files belong to root and the harness runs as the host
user without capabilities, so the scripts cannot be changed at run time
(verified); `--verify` checks it anyway.

### Environment and command

| Variable / option | Value |
|---|---|
| `HOME` | the host's `$HOME` (for example `/home/user`) |
| `USER` | the host user |
| `PATH` | the image's `PATH`, then `~/.local/bin` (last, so it cannot replace a system command) |
| `HOST_UID`, `HOST_GID` | the host user's IDs (the entrypoint drops root to them) |
| `SANDBOX_EGRESS` | `1` unless `--bypass-egress` (base `010-wireguard` brings up the tunnel) |
| the harness's config var | from the image's `ENV` (for example `PI_CODING_AGENT_DIR=/opt/pi`) |
| working folder (`--workdir`) | `/work/<project folder name>` |

The start script does not pass arguments through `--`; options for the
harness go in the `--exec` command, for example `--exec "pi --resume"`.

### Session isolation

Each container sees only its own project's state. The start script
mounts the project's config layer (`project_mounts/<project-id>/<harness>/config`,
as the overlay's upper folder) and `project_mounts/<project-id>/home`, and
never mounts `project_mounts/`, `project_mounts/<id>/` or
`project_mounts/<id>/<harness>/`. Sessions are state in the project's
config layer, never in the global config.

As on a host, pi files sessions in a subfolder named after the working
folder, for example `project_mounts/<project-id>/pi/config/sessions/--work-photo_merge--/`.
