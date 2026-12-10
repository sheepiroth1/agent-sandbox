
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
WireGuard identifies the sandbox container network traffic as it is a cryptographically strong authentication.
Even if a sandbox container manages to change its network configuration, it cannot spoof as another sandbox container without getting the WireGuard keys of that other sandbox container.

### Fail-Closed
The sandbox container connects to the Egress Gateway via WireGuard. 
If the Egress Gateway is down, the sandbox container loses all network connection. 
If the harness manages to modify the routing settings, the network traffic does not route as the sandbox cannot reach any other gateway

## Layered Image
To provide modularity, the sandbox container images are built on layers. 
An `sandbox-base` layer provides the tools that all sandbox containers require.
A harness_layer builds on the `sandbox-base` layer to install the harness
A project_layer builds on the `sandbox-base` + harness to install per-project tools and packages

## Supports Multiple Harnesses per Project
This design supports running multiple harnesses to work on the project as each sandbox has a harness-project-3-hex-character identification.

## Easy to Use
User requires minimal configuration to start using agent-sandbox
A starter script `agent_sandbox_start.py` runs the sandbox container, sets everything properly, then shows the harness TUI just like how a user would run `claude`, `codex` on the project
User still needs to do some setup and maintenance such as
- Putting the API Key's environment variable in secrets.env
- Per-project packages to install
- Harness extensions
- Rebuilding the container image if required (the starter script will indicate and provide command)

## Minimal Disruption for Runtime Config Changes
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
To provide cryptographic source identification of the sandbox for per-project network allowlist enforcement, WireGuard is used to achieve this objective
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
All the network traffic takes this path 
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
│ ║ Port 53 TCP/UDP → redirect to nftable INPUT chain
  ║ All else        → redirect to nftable FORWARD chain
│ ╚═══════════════╤══════════════════════════════════════════════════════╤═════════════════╝                                │
│         DNS (a) │                                       everything else│ (b)                                              │
│                 ▼                                                      ▼                                                  │
│ ╔═ nftables INPUT ══════════════════╗              routing: wg0 → tun0                                                      │
│ ║ rewrite dst port (53) to 5300+slot║                                    │                                                  │
│ ║ so that one DNS Filter handles    ║                                    ▼ 
│ ║ handles one sandbox only to       ║              ╔═ nftables FORWARD ═══════════════════════════════════════════════╗    │
│ ╚═══════════════╤═══════════════════╝              ║ only wg0 → tun0 (and replies tun0 → wg0); anything else: drop    ║    │
│                 ▼                                ║ NEW connection → jump sb_pNN (project, by source address):      ║    │
│ ┌─ DNS FILTER [1] ───────────────────┐           ║   dst addr in d_pNN_<ports> (DNS-learned) and port allowed → ✔ ║    │
│ │ name in project's domain allowlist?│           ║   dst addr in i_pNN_<ports> (IP allowlist) and port allowed → ✔║    │
│ │  no  → return NXDOMAIN ────────────┼─► back   ║   otherwise → NFLOG "D <id>" [5] → DROP ✘                        ║    │
│ │  yes → forward to ask sing-box DNS     │  to      ╚═══════════════════════════════════╤══════════════════════════════╝    │
│ │         (127.0.0.1:5300)           │  sandbox                                     ▼                                   │
│ │         │                          │                                       tun0 (sing-box TUN)                        │
│ │         ▼                          │                                              ▼                                   │
│ │   sing-box DNS ── DoT ──► 1.1.1.1 ─┼──► upstream               ┌─ SING-BOX [3] ─────────────────────────────────────┐   │
│ │   (HTTPS/SVCB answered empty:      │                           │ sniff the first bytes: TLS SNI / HTTP Host / QUIC  │   │
│ │                              │                           │   name found (not an IP literal)?                  │   │
│ │         │ addresses                │                           │     in sandbox's domain allowlist on this port?   │   │
│ │         ▼                          │                           │        yes → route ✔        no → REJECT ✘         │   │
│ │ add them to nftables d_pNN_<ports>├──► (sets used by FORWARD) │   no name (SSH, DB, raw TCP/UDP, IP literal)       │   │
│ │ BEFORE answering [2]               │                           │        → route ✔ (FORWARD already decided)         │   │
│ │         │                          │                           └──────────────────────┬─────────────────────────────┘   │
│ │         ▼ answer to the sandbox    │                                                  ▼ sing-box opens its own conn.    │
│ └────────────────────────────────────┘                           ╔═ nftables OUTPUT ═══════════════════════════════╗     │
│                                                                   ║ new connection into wg0 → drop (no gateway →    ║     │
│                                                                   ║ sandbox connections); everything else → accept  ║     │
│                                                                   ╚══════════════════════╤══════════════════════════╝     │
│                                                                                          ▼                                │
│                                                                                    eth0 (podman default network)          │
└──────────────────────────────────────────────────────────────────────────────────────────┼────────────────────────────────┘
                                                                                           ▼
                                                                                       INTERNET / host services

┌─────────────────────────── RULES: how the checks get their data [4] ─────────────────────────────────────────────────┐
│ network_rules/global_rules/*  +  network_rules/project_rules/<project-id>/*                                          │
│        │  (watched; any change applies within seconds, no restart)                                                   │
│        ▼                                                                                                             │
│ controller.py → merge_allowlist.merge()  (union global + project, per sandbox's project)                             │
│        ├──► address_check  → nftables: sb_pNN chain, i_pNN_* sets (IP allowlist), empty d_pNN_* sets, DNS redirect│
│        ├──► DNS filter     → which names resolve, and into which d_pNN_<ports> set their addresses go               │
│        └──► singbox_loader → sandbox-allow-domain.json: domain + port rules per sandbox source address               │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘

┌─────────────────────────── NETWORK LOG [5] (gateway only; never visible to a sandbox) ───────────────────────────────┐
│ DNS filter log (blocked/allowed names)  ┐                                                                            │
│ sing-box log (connections, sniffed names)├──► netlog.py ──► logs/netlog.db ──► TUI "Network Log" tab, per project    │
│ nftables drops (NFLOG → ulogd2)          ┘                                                                           │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

- Sandbox WireGuard (wg0) → egress gateway WireGuard (wg0)→ DNS filter → nftables prerouting IP address check → tun0 → sing-box name check → internet
Each sandbox is identified by the IP address allocated to it by the WireGuard on the egress gatewa

`@container-host` is detected by `start_gateway.py` on any host where pasta is present (WSL or plain Linux)
`@wsl-host` is detected only under WSL by checking kernel release for `microsoft`. On plain Linux, it is skipped unless `WSL_HOST_IP` is set explicitly
The last three are detected by `start_gateway.py` when not set.

## Enforcement
The enforcement of network policy uses three mechanisms
- DNS filter (dnsmasq or a custom-made python script) 
  - Tracks and maintains the Domain-IP mapping for other mechanisms to enforce the allowlist correctly and accurately
  - Enforces the first layer of domain allowlist by returning NXDOMAIN for domains not in the allowlist.
- Nftable
  - Enforces protocol (TCP/UDP), IP, and port. A rule without a protocol is not added: its traffic reaches the chain's final drop and is logged.
- Sing-Box
  - Enforces the subsequent layers of domain allowlist by extracting SNI
The enforcement differs for HTTP and non-HTTP

### HTTP
For HTTP, the enforcement process is as follows
1. DNS filter - dnsmasq only resolves domain names that are in the domain allowlist

The full design, the reasons for it and the verified facts are in `allowlist_rework_plan.md`. In short, three checks, all on the gateway. The sandbox only runs the WireGuard tunnel.
1. DNS filter – nftables redirects all DNS from a sandbox to the DNS filter. For domain names in the sandbox allowlist, the DNS filter resolves it.  For domain names not in the sandbox allowlist, the DNS filter returns NXDOMAIN. It forwards allowed names to sing-box's DNS, and adds every returned address to that sandbox's nftables address set for the name's ports, before the answer reaches the client. It keys on the name asked for, so names behind a CNAME chain work. HTTPS/SVCB records are answered empty, so clients do not use ECH and send the real name in the SNI.
2. **Address check (nftables).** A new connection from the sandbox must go to an address + protocol + port in one of its sets: addresses that DNS lookups of its project's sandboxes returned for allowed names (`d_pNN_*`), or the project's IP allowlist (`i_pNN_*`). Everything else is dropped. A DNS-learned address stays allowed for `DNS_SET_TIMEOUT` (1 hour) after its last lookup or new connection.
3. **Name check (sing-box).** If the connection carries a name (TLS SNI, HTTP Host, QUIC SNI), it must be in the sandbox's domain allowlist on that port and protocol (a rule for one protocol sets sing-box's `network`). A connection without a name (SSH, raw TCP) was decided by step 2.

The domain and IP allowlists are separate. A name not in the domain allowlist is denied even to an address in the IP allowlist (step 3). A connection by IP is decided by the IP allowlist. An allowed name sent to an address that the gateway's DNS never returned for it (fake SNI) is denied (step 2).

Known limits (no decryption, so certificate pinning works):
- Domain fronting: an allowed name in the SNI and another site's name in the encrypted Host header, to a CDN that serves both. Only MITM could see the Host header. Many CDNs refuse this, but not all.
- HTTP/2 connection reuse across names (mainly browsers), for the same reason.

### DNS filter variants
Two implementations, the same rules (`address_check.SandboxPlan`) and the same nftables sets. Selected with `DNS_FILTER` in `settings.conf`.

| | `dnsmasq` (default) | `builtin` |
|---|---|---|
| What runs | one dnsmasq per project, port `5300 + slot` | one filter inside `controller.py`, port 5299 |
| How it knows the sandbox | its own port; nftables redirects each sandbox to its port | the redirect keeps the source address |
| How addresses reach the sets | dnsmasq `--nftset` | libnftables (`python3-nftables`) |
| Memory | about 5 MB per project | constant |
| Allowlist change | restarts that sandbox's dnsmasq | in-memory update |

The network policy uses two files: `allowed_domains.conf` and `allowed_ips.conf`.
- `allowed_domains.conf` applies when the sandbox connects to the server by domain name: the name resolves, its addresses become reachable on its ports, and the name in the connection is checked.
- `allowed_ips.conf` applies when the sandbox connects to the server by IP address.
- `@wsl-host` / `@container-host` entries in `allowed_ips.conf` also allow the host's names (for example `<hostname>.local`) on the same ports.
If there are entries of the same domain or network, the script performs a union. 
> [!NOTE]
> The more permissive rule will take effect as it encompasses the less permissive rule

The config files use these formats. Every entry needs ports and a protocol:
`/tcp`, `/udp` or `/tcp,udp` after the ports. There is no default: an entry
without a protocol is skipped with a warning (like one without ports), so it
allows nothing. For a domain that also means the name does not resolve.
Merged entries keep each protocol's ports apart: `a.com:443/tcp` plus
`a.com:443/udp` is `a.com:443/tcp,udp`; `a.com:80/tcp` plus `a.com:443/tcp,udp`
is `a.com:443/tcp,udp` and `a.com:80/tcp`.
## Allowed_domains.conf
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

# Allowed_ips.conf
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
        └──► address_check.build_plan()     ProjectPlan per project (slot from ProjectSlots)
                 ├─► nftables               d_pNN_* / i_pNN_* sets, sb_pNN chain,
                 │                          DNS redirect per sandbox (one transaction)
                 └─► DNS filter             dnsmasq config per project, or the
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
  7. `singbox_loader` writes the merged result to `merged/<project-id>/*` (inspection) and the domain rule set with `source_ip_cidr` per sandbox. If the sandbox is its project's first, the project gets a slot, `address_check` creates the project's nftables sets and chain, and the DNS filter starts answering for the project (a new dnsmasq, or a new entry in the built-in filter). Every sandbox gets its DNS redirect and its entry in the source-address dispatch to the project's chain.
  8. `controller.py` watches `global_rules/` and `project_rules/` for changes (inotify via watchdog). When a source file changes, it re-merges and repeats step 7.
10. When the sandbox container exits (`--rm`), `agent_sandbox_start` performs cleanup: it removes the sandbox's network, removes the sandbox from `sandboxes.json` and deletes the sandbox directory. The cidfile is also removed by podman's `--rm`. If the process is killed before cleanup runs, run `egress/gc_sandboxes.py` to remove stale sandboxes (see Sandbox lifecycle and garbage collection).
To dynamically add rules, edit the files in `project_rules/<project-id>/` on the host.

## Enforcement responsibilities
### DNS filter (dnsmasq per project, or built-in)
- Receives all sandbox DNS (nftables redirect of port 53, any address, UDP and TCP).
- Answers only names in the project's domain allowlist; NXDOMAIN for the rest, nothing sent upstream.
- Adds every returned address to the project's nftables set for the name's ports before the answer is sent (keyed on the asked name, so CNAME chains work).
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
- Forward chain: only wg0 ↔ tun0. New connections from a sandbox jump to its project's `sb_pNN` chain: destination address + protocol + port must be in the project's DNS-learned sets (`d_pNN_*`, refreshed on use) or its IP allowlist sets (`i_pNN_*`); otherwise drop. Each set's rule matches `meta l4proto { tcp, udp }` (or only `tcp` / `udp`) and `th dport`; a set whose ports differ by protocol gets one rule per protocol. Before the drop, a new TCP/UDP connection is logged to NFLOG group 1 (prefix `D pNN`, rate-limited; netlog finds the project from the source address) for the network log.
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
  dnsmasq / builtin  ─► dns-pNN.log ────────────┤
  nftables ─► NFLOG ─► ulogd2 ─► nft-drops.json ─┼─► netlog.py ─► netlog.db (SQLite WAL)
  sandboxes.json (start/stop history) ───────────┘                    │
host                                                     TUI / scripts (read-only)
```

- Per project, not per sandbox: the allowlist is per project, so all its
  sandboxes (e.g. two harnesses) share one log.
- Everything stays in `egress/gateway/logs/` (`/var/log/egress` in the
  gateway). It is never mounted into a sandbox, so a sandbox cannot read or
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
- Project directories (writable by the sandbox) cannot modify gateway policy.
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

1. `agent_sandbox_start.py` generates a random sandbox ID (3 hex chars, collision-checked), creates a fresh WireGuard keypair, and registers the sandbox in `sandboxes.json`. It creates an isolated podman network (`sandbox-net-<sandbox-id>`) and connects the gateway to it if the gateway is running.
2. `agent_sandbox_start.py` passes `--network sandbox-net-<sandbox-id>:ip=10.90.N.2`, `--device /dev/net/tun`, `--cap-add NET_ADMIN`, `--no-hosts`, and the WireGuard config to the sandbox container. The container is named `<project>-<harness>-<sandbox-id>`.
3. The container mounts the sandbox's WireGuard config at `/etc/wireguard/wg0.conf`.
4. The entrypoint (`sandbox-entrypoint`, running as root inside the user namespace) runs the base startup script `root/010-wireguard`, which runs `sandbox_wg_up` (built into the sandbox-base image) because `SANDBOX_EGRESS=1` (see "Startup scripts"). `wg-quick up` is not used: it writes to /proc/sys, which is read-only in a rootless container. Only `wg-quick strip` is called, to parse `wg0.conf` into a `wg setconf` payload.
5. sandbox_wg_up starts `boringtun-cli`, which creates a userspace TUN
   device and establishes the WireGuard tunnel to the gateway at
   10.90.N.254:51820.
6. sandbox_wg_up sets the default route through wg0, writes the DNS
   servers from `wg0.conf` (the gateway's tunnel addresses, 10.100.0.1
   and fd10:100::1 with --ipv6) to `/etc/resolv.conf`, and writes a
   loopback-only `/etc/hosts`.
7. After the other startup scripts, the entrypoint drops privileges via setpriv and runs the harness
   (see "Startup scripts"). The harness cannot kill boringtun after this point (it runs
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
`tests/network/sandbox_tunnel_bypass_test.py`):

- The default route is wg0. The only other route is the sandbox's own /24 on eth0, which leads nowhere outside the network.
- The harness process runs as the host user (setpriv) without NET_ADMIN or NET_RAW in effect. It cannot change routes, take wg0 down, or bind a socket to eth0 (SO_BINDTODEVICE).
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

Tested 2026-11-10 (`tests/network/bypass_egress_check.sh`):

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
  (`d_pNN_<group>_6`); A answers into the IPv4 sets.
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

### Can the sandbox bypass the DNS filter?
- Plain DNS (UDP/TCP 53) to any resolver: redirected to the DNS filter. The sandbox can set any nameserver in `/etc/resolv.conf`; the answer still comes from the filter.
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
Restart the gateway (stop_gateway.sh, then `start_gateway.py`). It detects the new addresses and updates the DNS answers and the keyword rules. Harness configuration (for example pi's `http://openet-pc.local:8080/v1`) does not change. The gateway answers use sing-box's default DNS TTL, so a sandbox that caches DNS may keep an old address briefly; restart it if needed.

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

## Harness configuration and integrity
The harness config is what the harness loads: extensions, settings, MCP
servers, hooks and model definitions. It runs with the harness's
permissions in every later session. Each project has its own layer of it:
whatever is changed in a sandbox stays with that project.

### Where the files live
Each harness has one config folder in the container, `/opt/<harness>`:
`/opt/pi`, `/opt/claude`, `/opt/codex`. The harness's Containerfile
points the harness there with its own env var (`ENV PI_CODING_AGENT_DIR=/opt/pi`,
`ENV CLAUDE_CONFIG_DIR=/opt/claude`, `ENV CODEX_HOME=/opt/codex`), so it is
set for the default command and for `--exec` alike.

Not in HOME: HOME is a mount (`project_mounts/<project-id>/home`), which
would hide anything the image puts there, and the image does not know
the host user's `$HOME`. `/opt` is not mounted as a whole.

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

### Old layout

`migrate_legacy_layout()` moves a project's files from the layout before
the overlay, at its next start:
- `project_mounts/<project-id>/<harness>/<entry>` (pi's `sessions/`,
  `trust.json`, other stores) to `config/<entry>`; `persist.conf`,
  `.persist_report.tsv` and `approved.json` are removed; an old `.pi` or
  `project/` copy is left in place with a NOTE (the project's own config is
  used now);
- `.claude`, `.claude.json` (claude) and `.codex` (codex) from the
  project's HOME to `config/`;
- pi's session folder `--home-<user>-<name>--` to `--work-<name>--` (the
  project moved to `/work/<name>`);
- the old mount point `home/<name>/`, if empty.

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
