
# Architecture Overview
Two rootless containers work together: an **agent container** runs thecoding agent, and an **egress gateway** controls its network.
- The **egress gateway** is a router and firewall. It uses WireGuard to tell agents apart and sing-box to enforce the network allowlist.
- The **agent container** runs the agent. `agent-sandbox-start.py` generates WireGuard keys, mounts the project, and starts the container.
- Each agent reaches the gateway through its own isolated network (`agent-net-N`, where `N` identifies the instance). Agents cannot talk to each other, and an agent can reach the internet only through the gateway.

The connection:
```
Agent container                          Gateway container
┌──────────────────┐                     ┌──────────────────────────────┐
│  boringtun-cli   │    WireGuard UDP    │  boringtun-cli (wg0)         │
│  (userspace)     │◄──────────────────► │  10.100.0.1/24               │
│  10.100.0.N/32   │ via isolated net    │  fd10:100::1/64 (IPv6)       │
│  fd10:100::N/128 │ (10.90.N.0/24)      │                              │
│  (if --ipv6)     │                     │  sing-box (TUN inbound)      │
│                  │                     │  combined rule set           │
│  default route   │                     │  → source_ip_cidr per agent  │
│  → wg0           │                     │  → default deny              │
└──────────────────┘                     │                              │
                                         │  nftables (traffic filter)   │
                                         └──────────────────────────────┘
```

# Main Considerations
## Rootless
Both containers run rootless. Increases security as compromise of container runs as user

### Default Deny
All agent traffic goes through the Egress Gateway which applies network ACL based on the project that the agent is working on
To provide modularity and scalability, the design uses a baseline and per-project network ACL
To provide further modularity, the baseline network ACL supports ACL categories

### Traffic Identification
WireGuard identifies the agent container network traffic as it is a cryptographically strong authentication.
Even if an agent container manages to change its network configuration, it cannot spoof as another agent container without getting the WireGuard keys of that other agent container.

### Fail-Closed
The agent container connects to the Egress Gateway via WireGuard. 
If the Egress Gateway is down, the agent container loses all network connection. 
If the agent manages to modify the routing settings, the network traffic does not route as the agent cannot reach any other gateway

## Layered Image
To provide modularity, the agent container images are built on layers. 
An `agent-base` layer provides the tools that all agent containers require.
A harness-layer builds on the `agent-base` layer to install the harness
A project-layer builds on the `agent-base` + harness to install per-project tools and packages

## Supports Multiple Harnesses per Project
This design supports running multiple harnesses to work on the project as each container instance has a harness-project-3-hex-character identification.

## Easy to Use
User requires minimal configuration to start using this agent-sandbox
A starter script `agent-sandbox-start.py` runs the agent container, sets everything properly, then shows the harness TUI just like how a user would run `claude`, `codex` on the project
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
- ▣ = mounted to agent container
- ⇄ = mounted to egress gateway
- ro = read-only, rw = read-write
- icon on a folder = the whole folder is mounted; icon on a file = only that file is mounted

~/agent-sandbox/
├─ agent-sandbox-start.py                 # Starter script to run the agent-sandbox
├─ paths.env                              # Shared path definitions and internal constants
├─ settings.conf                          # User-tunable settings (DNS upstream, @wsl-host / @container-host overrides)
├─ architecture.md
├─ helper-scripts/
│  └─ project_image.py                    # helper script to manage image name, tag and build
│                                         
├─ egress/                                # Egress gateway: runtime files and folders
│  ├─ gc-instances.py                     # Manual garbage collection for stale agent instances
│  ├─ gateway/                            # Shared by sing-box and WireGuard (GATEWAY_DIR)
│  │  ├─ start-gateway.py
│  │  ├─ stop-gateway.sh
│  │  ├─ agents.json ---------------  ⇄ro  # Instance registry (WG identity + IPs)
│  │  ├─ .agents.lock                      # Serialises agents.json updates
│  │  ├─ instances/                        # Per-instance files. Removed once container exits
│  │  │  └─ <instance-id>/
│  │  │     ├─ instance.json               # Instance metadata (project, WG address, etc.)
│  │  │     ├─ cidfile                     # Podman container ID
│  │  │     ├─ wg.key                      # Instance WireGuard private key
│  │  │     ├─ wg.pub                      # Instance WireGuard public key
│  │  │     └─ wg0.conf ------------- ▣ro  # /etc/wireguard/wg0.conf
│  │  ├─ logs/ ---------------------- ⇄rw  # boringtun.log
│  │  └─ scripts/                          # Baked into the gateway image (flat /opt/gateway/scripts/)
│  │     ├─ entrypoint.sh                  # Gateway entrypoint (checks wg + sing-box)
│  │     └─ controller.py                  # Daemon: WireGuard, sing-box, nftables; watches allowlists → merge → load → reload
│  │
│  ├─ sing-box/                            # sing-box only (SINGBOX_DIR)
│  │  ├─ baseline-allowlist/ -------- ⇄ro  # Baseline network ACL
│  │  │  ├─ allowed_domains.conf           # Network ACL domain
│  │  │  ├─ allowed_domains.d/             # Network ACL doamin categories
│  │  │  │  └─ <category>.conf
│  │  │  ├─ allowed_ips.conf               # Network ACL IP
│  │  │  └─ allowed_ips.d/                 # Network ACL IP categories
│  │  │     └─ <category>.conf
│  │  ├─ project-allowlist/ --------- ⇄ro  # Per-project network ACL
│  │  │  └─ <project-id>/
│  │  │     ├─ allowed_domains.conf
│  │  │     └─ allowed_ips.conf
│  │  ├─ merged/ -------------------- ⇄rw  # For merged rules of baseline and per-project. Generated by script
│  │  │  └─ <project-id>/
│  │  ├─ runtime/ ------------------- ⇄rw  # sing-box config + rule sets. Generated by script
│  │  │  ├─ config.json
│  │  │  └─ rules/
│  │  └─ scripts/
│  │     ├─ allowlist_core.py              # Pure merge logic (union, source-tagged originals, coverage bounds). Shared by controller, CLI, TUI
│  │     ├─ singbox_loader.py              # Loads merged rules into sing-box format (agent-allow.json, merged/ .conf)
│  │     └─ merge-allowlists.py            # CLI over allowlist_core; emits merged JSON (the TUI's source of truth)
│  │
│  └─ wireguard/                            # WireGuard only (WIREGUARD_DIR)
│     ├─ keys/ ---------------------- ⇄ro  # Gateway keypair. Generated during image build
│     │  ├─ gateway.key
│     │  └─ gateway.pub
│     └─ scripts/
│        └─ wg-keygen.sh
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
├─ project-mounts/                          # Per-project data mounted onto containers for persist on host
│  └─ <project-id>/
│     ├─ home/ ---------------------- ▣rw   # $HOME (shared across harnesses)
│     └─ pi/                                # Per-project Pi state + persist store (mounted at /harness-store)
│        ├─ persist.conf                    # Per-project persist list (optional; merged with harness-level, conflicts error)
│        ├─ sessions/ --------------- ▣rw   # /opt/pi-agent/sessions
│        ├─ trust.json -------------- ▣rw   # /opt/pi-agent/trust.json
│        ├─ .pi/ -------------------- ▣rw   # ~/<project>/.pi
│        └─ <persist entries> ------- ▣rw   # e.g. pi-web-access/ — /opt/pi-agent/<name> symlinked here via persist.conf
│
├─ image-build/                             # To build image
│  ├─ build-sandbox-image.py                # Builds the agent images
│  │                                          
│  ├─ packages/                             # boringtun-cli, sing-box .deb (shared build inputs)
│  ├─ boringtun-cli/
│  │  ├─ Containerfile                      # Compiles packages/boringtun-cli
│  │  └─ build.sh
│  ├─ egress/                               # Gateway image (localhost/egress-gateway)
│  │  ├─ Containerfile
│  │  └─ build.sh
│  ├─ agent-base/                           # For baseline packages and tools
│  │  ├─ Containerfile                       
│  │  └─ agent-wg-up.sh                     
│  ├─ harness-layer/                        # For harness-specific packages and extensions
│  │  └─ pi/                                
│  │     └─ Containerfile                                                      
│  └─ project-layer/                        # For per-project packages (PROJECT_LAYER_DIR)
│     ├─ Containerfile.example              
│     └─ <project-id>/                      
```

# Network addressing
## WireGuard tunnel addresses
- WireGuard IPv4 subnet: `10.100.0.0/24`
- WireGuard IPv6 subnet: `fd10:100::/64` (used when agent enables `--ipv6`)
- Gateway WireGuard IP: `10.100.0.1` / `fd10:100::1`
- Instance IPs: `10.100.0.2`, `10.100.0.3`, ... (assigned per instance)
- Instance IPv6 IPs: `fd10:100::2`, `fd10:100::3`, ... (when `--ipv6`)
- WireGuard UDP port: `51820`

## Isolated podman networks
- Network prefix: `10.90.0.0/16` (configured via `AGENT_NET_PREFIX`)
- Per-instance network: `agent-net-N` where `N` is the last octet of the instance's WireGuard IP (`10.100.0.N` → `agent-net-N`)
- Per-agent subnet: `10.90.N.0/24`
- Gateway IP on each agent network: `10.90.N.254`
- Agent IP on its network: `10.90.N.2`
- Agent WireGuard endpoint: `10.90.N.254:51820` (gateway's IP on the agent's isolated network)

## Other addresses
- Sing-box TUN interface: `tun0` (`172.19.0.1/30`, `fd19::1/126`)
- DNS upstream: configurable via `SINGBOX_DNS_SERVER` (default `tls://1.1.1.1`)
- Container host (where podman runs): `169.254.1.2`, the address pasta maps to it. Agents see it as `198.18.0.2` and reach it by the names `host.containers.internal` / `host.docker.internal` (see Local host access).
- WSL host (the Windows machine hosting WSL): the WSL default gateway in WSL2 NAT mode (for example `172.20.192.1`). Agents reach it by `<hostname>.local`, for example `openet-pc.local` (see Local host access).
Network constants (`WG_LISTEN_PORT`, `AGENT_NET_PREFIX`, `WG6_SUBNET`, `WG6_GATEWAY_IP`) are in `paths.env`. User-tunable settings (`SINGBOX_DNS_SERVER`, `CONTAINER_HOST_IP`, `WSL_HOST_IP`, `WSL_HOST_NAME`) are in `settings.conf`. `@container-host` is detected by `start-gateway.py` on any host where pasta is present (WSL or plain Linux); `@wsl-host` is detected only under WSL (`is_wsl()` checks the kernel release for `microsoft`), and on plain Linux it is skipped unless `WSL_HOST_IP` is set explicitly. The last three are detected by `start-gateway.py` when not set.

# Network Policy
The network policy uses two files: `allowed_domains.conf` and `allowed_ips.conf`.
- `allowed_domains.conf` applies when the agent connects to the server by domain name.
- `allowed_ips.conf` applies when the agent connects to the server by IP address.
If there are entries of the same domain or network, the script performs a union. 
> [!NOTE]
> The more permissive policy will take effect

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
# only used when agent-sandbox runs on WSL. Lets the agent container reach services on the WSL host (Windows)
# @wsl-host is dynamically translated at runtime
@wsl-host:8080

# Container host:port-spec
# the host running the container (podman host). Lets the agent container reach services on it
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
Are replaced with the host addresses when the gateway starts If an address is unknown, the line is skipped with a warning. Any other `@keyword` is an error.

## Category Files `(allowed_*.d/)`
Each allowlist directory (baseline or project) can also hold `allowed_domains.d/` and `allowed_ips.d/`. 
Every `*.conf` file in them is merged together with `allowed_domains.conf` / `allowed_ips.conf`, with the same format
To add a category, create a folder in `allowed_domains.d/` and create a conf file in the folder. 
The controller watches these folders and reloads at once.
The baseline categories are the rules of the Docker sbx "balanced" preset (`sbx_policy.txt`)

## Allowlist merge
Each agent's effective policy is the union of the baseline allowlist and the project's allowlist. The merge is **pure union (most-permissive)** — no rule overrides another; overlapping rules keep their separate scopes and sing-box evaluates all of them.

The merge logic lives in three layers so the gateway and the management TUI share one implementation and cannot drift:

- **`egress/sing-box/scripts/allowlist_core.py`** — sing-box-agnostic merge logic. Parsers (domain via `idna`+`validators`, IP/CIDR via stdlib `ipaddress`, port specs), source-tagged loaders, `union_port_maps`/`merge_domain_sets`/`merge_ip_port_maps`, `normalize_ip_entries` (collapse same-port-set CIDRs only — no precedence), conflict detection, `coverage_bounds` (groups overlapping rules for display), and `merge() → MergedResult` (merged maps + source-tagged original rules + bounds). The source-tagged originals + bounds are retained for accounting, since the merged maps discard source.
- **`egress/sing-box/scripts/singbox_loader.py`** — sing-box-specific formatting only: turns a `MergedResult` into the `all_rules` structure and writes `runtime/rules/agent-allow.json` (the combined rule set sing-box watches) and the human-readable `merged/<project-id>/` inspection files. Other enforcement stacks would get their own loader.
- **`egress/gateway/scripts/controller.py`** — the daemon. It runs WireGuard/sing-box/nftables and `watchdog`-watches the allowlist dirs; on change it calls `allowlist_core.merge()` then `singbox_loader` to regenerate `agent-allow.json` + `merged/`, and sing-box reloads automatically. No merge or sing-box-formatting logic lives in `controller.py` itself.
- **`egress/sing-box/scripts/merge-allowlists.py`** — a thin CLI over `allowlist_core` that writes one JSON output (merged maps + source-tagged originals + bounds). The TUI runs this as a subprocess and parses the JSON as its single source of truth.

The build (`image-build/egress/build.sh`) copies `gateway/scripts`, `sing-box/scripts`, and `wireguard/scripts` as **flat files** into `/opt/gateway/scripts/` in the image, so `controller.py` imports `allowlist_core` and `singbox_loader` as flat siblings there.

## Data flow
From the source allowlists to sing-box enforcement:
```
baseline-allowlist/ + project-allowlist/   (source, human-authored)
        │
        ▼
    allowlist_core.merge()                 (pure union; retains source-tagged originals + bounds)
        │
        ▼
    singbox_loader                         (formats for sing-box; writes merged/ + agent-allow.json)
    merged/<project-id>/                   (combined, human-readable — output only)
    runtime/config.json                    (static — written once at startup)
    runtime/rules/agent-allow.json         (combined rule set — all instances)
        │
        ▼
    sing-box TUN                           (reads config, reloads rule set on change)
    enforcement                            (source IP → project policy → allow/reject)
```
`controller.py` orchestrates: watch → `allowlist_core.merge()` → `singbox_loader` → sing-box reloads.
`merge-allowlists.py` (the CLI) and the TUI call `allowlist_core` directly for the merged view; neither touches `agent-allow.json`.

The `merged/` directory is output only — nothing reads from it. The sing-box main config is static. It references a single combined rule set file (`agent-allow.json`) that contains all instances' allow rules with `source_ip_cidr` to scope each rule to its instance. When the combined rule set changes, sing-box reloads it automatically. No sing-box restart is needed for policy changes or new instances.

Step by step:
1. `image-build/egress/build.sh`
    - Builds the gateway image and creates the gateway WireGuard keypair in `egress/wireguard/keys/gateway.key` and , `egress/wireguard/keys/gateway.pub`
2. `egress/gateway/start-gateway.py` 
    - Starts the gateway container, joining the default podman network and any existing agent networks. It creates an empty `egress/gateway/agents.json` if none exists. The gateway entry point validates prerequisites and starts `controller.py`.
3. `controller.py` 
    - Starts `boringtun-cli` to create the `wg0` interface, then configures WireGuard with any registered peers. If no agents are registered yet, WireGuard starts with zero peers and sing-box starts with an empty rule set (default deny).
4. `agent-sandbox-start.py`
    - Generates a random 3-character hex instance ID (E.g. `a42`), checked against existing instances to avoid collisions.
    - Ceates a WireGuard keypair in `egress/gateway/instances/<instance-id>/` and registers the instance in `agents.json` with both `id` (instance) and `project` (directory path)
    - Creates an isolated podman network (`agent-net-N`) and connects the gateway container to it. The container is named `<project>-<harness>-<instance-id>` and starts with a WireGuard tunnel configured. A `--cidfile` inside the instance. Directory tracks the container's podman ID.
  5. `controller.py` polls `agents.json` every 2 seconds and detects the new instance. It hot-adds the WireGuard peer and regenerates the combined rule set.
  6. For each project with at least one instance, `controller.py` calls `allowlist_core.merge(baseline, project)` — the pure union of `egress/sing-box/baseline-allowlist/*` and `egress/sing-box/project-allowlist/<project-id>/*`.
  7. `singbox_loader` writes the merged result to `merged/<project-id>/*` (inspection) and generates the combined rule set with `source_ip_cidr` per instance.
  8. `controller.py` watches `baseline-allowlist/` and `project-allowlist/` for changes (inotify via watchdog). When a source file changes, it re-merges via `allowlist_core`, updates `merged/` + `agent-allow.json` via `singbox_loader`. Sing-box reloads it automatically.
10. When the agent container exits (`--rm`), `agent-sandbox-start` performs cleanup and removes the instance from `agents.json` and deletes the instance directory. The cidfile is also removed by podman's `--rm`. If the process is killed before cleanup runs, run `egress/gc-instances.py` to remove stale instances (see Instance lifecycle and garbage collection).
To dynamically add rules, edit the files in `project-allowlist/<project-id>/` on the host.

## Enforcement responsibilities
### Sing-box (TUN mode)
- Single TUN inbound capturing all tunnel traffic (IPv4 and IPv6).
- SNI/Host header sniffing for domain identification.
- Single combined rule set with source_ip_cidr per instance.
- Domain rules and IP rules scoped by instance source address.
- Independent destination-port restrictions.
- Default-deny routing (reject all unmatched).
- Runtime reload of local rule-set file (`agent-allow.json`).
- Static main config (no restart needed for policy or agent changes).
- DNS forwarding to configurable upstream (default tls://1.1.1.1). sing-box must be the DNS resolver because it uses DNS query interception to map resolved IPs back to domains for SNI-based rule matching. Set `SINGBOX_DNS_SERVER` in `settings.conf` to forward queries to the host's resolver for VPN DNS zones.

### Nftables
- Gateway input filtering.
- Allow traffic from wg0 interface.
- Permit established traffic and loopback.
- Forward chain allows wg0 traffic (for TUN processing).
- Default-deny forwarded traffic from other sources.
- Output chain blocks new connections into the tunnel (`oifname "wg0" ct state new drop`). This prevents sing-box from originating connections to agent WireGuard IPs.

### Agent Isolation
Each agent runs on its own isolated podman network (`agent-net-N`, created with `--internal`). `--internal` means the network has no route to the outside. The egress gateway joins every agent network, so the agent can reach the internet only through it.

The nftables output rule (`oifname "wg0" ct state new drop`) provides defense in depth: even if the gateway routes a packet from one agent's WireGuard IP toward another, the output chain drops it.

### WireGuard
- Cryptographic instance identity via keypairs. Each container launch generates a fresh keypair (no key reuse between runs).
- Each instance has a unique tunnel IP (10.100.0.N).
- All instance traffic routed through the tunnel.
- No proxy env vars; transparent interception of all protocols.
- Both agent and gateway use `boringtun-cli` (userspace) because Rootless podman cannot use the kernel WireGuard module.

### Policy controller (`controller.py`, the daemon)
- Starts `boringtun-cli` and waits for the wg0 interface.
- Configures WireGuard peers on startup.
- Orchestrates the merge: on change, calls `allowlist_core.merge(baseline, project)` (pure union, with conflict warnings) then `singbox_loader` to format for sing-box. Instances of the same project share one compiled policy.
- `allowlist_core` validates domains, IPs, CIDRs and ports (`idna`+`validators` for domains, stdlib `ipaddress` for IPs/CIDRs); a stdlib fallback keeps it host-runnable without the libraries.
- `singbox_loader` writes combined human-readable output to `merged/` for inspection, generates the sing-box TUN-mode config with `source_ip_cidr` routing, and the local rule sets in `runtime/`.
- Writes generated files atomically (`merged/` and `config.json` via rename); the combined rule set is overwritten in place, because sing-box reloads an in-place write but not a renamed file.
- Watches source allowlist files for changes (inotify).
- Polls `agents.json` every 2 seconds for new instances.
- Hot-adds WireGuard peers and regenerates rules for new instances.
- Monitors both sing-box and `boringtun-cli` processes.
- Logs successful and rejected policy updates.

## Runtime policy updates
When an allowlist changes:
1. Controller detects the change (inotify, with 0.5s debounce).
2. Controller validates the complete policy.
3. Controller regenerates the combined rule set (`agent-allow.json`).
4. Controller overwrites the combined rule set in place. Sing-box reloads an in-place write, not a renamed file).
5. sing-box automatically reloads the rule set.
6. Controller records the update.

Invalid policies do not replace the last valid policy.

### Adding instances at runtime
The controller polls `agents.json` every 2 seconds. When it detects a new instance, it does the following
1. Controller hot-adds the WireGuard peer (`wg set wg0 peer ...`).
2. Controller creates the project allowlist directory if it is missing. No new watch is needed: the controller watches the whole `project-allowlist/` directory (recursively) from the start, so a project directory that is removed and created again is still seen.
3. Controller regenerates the combined rule set with the new instance's rules.
4. sing-box reloads the rule set automatically.

No sing-box restart or gateway restart is needed. The main config is static — the single combined rule set file contains all instances' rules scoped by `source_ip_cidr`.

The agent start script also connects the gateway container to the new instance's isolated network via `podman network connect`. If the gateway is not running, it joins the network on next start.

## Security boundaries
- Both agent and gateway containers run rootless (no sudo anywhere).
- Agent containers get NET_ADMIN for WireGuard interface setup.
- Gateway container gets NET_ADMIN only.
- Agent-controlled project directories cannot modify gateway policy.
- Baseline and project allowlists are mounted read-only inside the gateway.
- WireGuard keys directory is mounted read-only inside the gateway.
- Merged policies, runtime-generated files and logs are mounted separately.
- Each instance has a separate WireGuard keypair and tunnel address. Instances of the same project share the project's allowlists.
- Instances cannot reach each other (structural isolation via separate networks — see Agent isolation), even when they belong to the same project.
- Instance traffic is cryptographically identified (WireGuard keypair).

### Tunnel escape prevention
In the isolated network design, tunnel escape is structurally impossible. There is no alternative route for traffic to take.

The agent container's only network interface (besides loopback) is on its isolated podman network (agent-net-N). This network is created with `--internal`, which means it has no gateway to external networks. The only host reachable from the agent is the gateway container at `10.90.N.254`.

If `boringtun` crashes and the `wg0` TUN device disappears, the routes via `wg0` are removed. The agent is left with only the isolated network interface. Traffic to any destination outside `10.90.N.0/24` has no route and is dropped by the kernel.

Contrast with the pasta networking model where `boringtun` crash would expose the pasta default route to the internet. The isolated network has no such fallback route.

No iptables rules are needed in the agent container to prevent escape. The network topology itself prevents it.

## Networking model
Both the agent and gateway containers run rootless under the same user. This allows them to share podman networks.
```
Agent (rootless, agent-net-N)       Gateway (rootless, multi-network)
boringtun-cli ─ UDP ─► 10.90.N.254:51820 ─► boringtun-cli (wg0)
                       (gateway's IP on
                        the agent's network)
```

Each agent has its own isolated network:
```
agent-net-2 (10.90.2.0/24, --internal)
├── agent container: 10.90.2.2
└── gateway container: 10.90.2.254

agent-net-3 (10.90.3.0/24, --internal)
├── agent container: 10.90.3.2
└── gateway container: 10.90.3.254

(no route between agent-net-2 and agent-net-3)
```

- Each agent network is created with `podman network create --internal`.   The `--internal` flag prevents external connectivity.
- The gateway container joins every agent network via  `podman network connect` (hot-add) or `--network` at start.
- The agent's WireGuard config uses  `Endpoint = 10.90.N.254:51820` (the gateway's IP on that agent's isolated network).
- No pasta, no `host.containers.internal`, no host port publishing.

The WireGuard UDP packets from the agent travel over the isolated podman network to the gateway. `boringtun-cli` on the gateway side decrypts them and hands them to the wg0 interface. sing-box's TUN captures all traffic from wg0 and enforces per-agent policies based on the source WireGuard IP.

This provides transparent interception of ALL protocols — HTTP, HTTPS, SSH, DNS, WebSocket, gRPC, raw TCP, UDP — without relying on proxy environment variables.

## Agent container WireGuard setup
The agent container uses `boringtun-cli` (Cloudflare's userspace WireGuard implementation) because rootless podman cannot use the kernel WireGuard module. The setup flow:

1. Agent-sandbox-start generates a random instance ID (3 hex chars, collision-checked), creates a fresh WireGuard keypair, and registers the instance in `agents.json`. It creates an isolated podman network (`agent-net-N`) and connects the gateway to it if the gateway is running.
2. Agent-sandbox-start passes `--network agent-net-N:ip=10.90.N.2`, `--device /dev/net/tun`, `--cap-add NET_ADMIN`, `--no-hosts`, and the WireGuard config to the agent container. The container is named `<project>-<harness>-<instance-id>`.
3. The container mounts the instance's WireGuard config at `/etc/wireguard/wg0.conf`.
4. The entrypoint (running as root inside the user namespace) runs `agent-wg-up` (built into the agent base image). `wg-quick up` is not used: it writes to /proc/sys, which is read-only in a rootless container. Only `wg-quick strip` is called, to parse `wg0.conf` into a `wg setconf` payload.
5. agent-wg-up starts `boringtun-cli`, which creates a userspace TUN
   device and establishes the WireGuard tunnel to the gateway at
   10.90.N.254:51820.
6. agent-wg-up sets the default route through wg0, writes the DNS
   servers from `wg0.conf` (the gateway's tunnel addresses, 10.100.0.1
   and fd10:100::1 with --ipv6) to `/etc/resolv.conf`, and writes a
   loopback-only `/etc/hosts`.
7. The entrypoint drops privileges via setpriv and runs the Pi
   agent (see Pi configuration and harness integrity). The agent cannot kill boringtun after this point (it runs
   as root inside the container and an unprivileged process cannot
   signal a root process).

No iptables rules are needed in the agent container. The isolated
network provides structural tunnel-escape prevention (see Security boundaries).

### Agent network lockdown

agent-sandbox-start creates each agent network with
`podman network create --internal --disable-dns`:

- `--internal`: the network has no route out. The only members are
  the agent (10.90.N.2), the gateway (10.90.N.254) and podman's
  bridge (10.90.N.1).
- `--disable-dns`: podman runs no DNS server (aardvark-dns) on the
  network. Without it, 10.90.N.1:53 answers container names such as
  `egress-gateway`, a second resolver next to the gateway.

agent-sandbox-start refuses to use an existing agent network that lacks
either option and tells the user to remove it.

Why traffic cannot avoid the tunnel (checked by
`network_rule_tests/agent_tunnel-bypass_test.py`):

- The default route is wg0. The only other route is the agent's own /24 on eth0, which leads nowhere outside the network.
- The agent process runs as the host user (setpriv) without NET_ADMIN or NET_RAW in effect. It cannot change routes, take wg0 down, or bind a socket to eth0 (SO_BINDTODEVICE).
- On eth0, the bridge refuses connections, the bridge has no DNS
  server, and the gateway does not answer on its agent-network
  address.
- 169.254.1.2 (pasta's WSL host address) has no route except
  through the tunnel, and sing-box drops it there (see Local host access).

By default the agent always starts with WireGuard configured.
If the gateway is not running, the tunnel has no peer to connect
to, so the agent has no internet access. When the gateway starts,
the tunnel connects via PersistentKeepalive and the agent gains
filtered network access.

### Bypass mode: --bypass-egress

`--bypass-egress` is an `agent-sandbox-start.py` option, not a podman option.
The egress gateway is not used at all: no agent network, no WireGuard tunnel,
no entry in `agents.json`, no allowlist. The agent uses plain podman networking
(pasta) and connects directly: agent → pasta → WSL → Windows → internet.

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

| From a --bypass-egress agent | Result |
|---|---|
| Container-host service on 0.0.0.0 via `host.containers.internal` | reachable |
| Container-host service on 127.0.0.1 via `host.containers.internal` | refused |
| Container-host services via the default gateway 172.20.192.1 | not reachable (--no-map-gw) |
| WSL host (Windows) 172.20.192.1:8080 | reachable |
| Internet (github.com:443) | reachable |

`--no-map-gw` cannot be used on the normal agent: a container has one
network mode, and podman refuses to combine pasta with the agent's
bridge network ("selected mode pasta conflicts with bridge"). The
normal agent does not need it: its network is --internal and pasta
is not involved.

### Agent `/etc/hosts` (--no-hosts)

Every agent container that uses the gateway runs with `--no-hosts`.
Without it, podman
writes an `/etc/hosts` with `host.containers.internal` and
`host.docker.internal` → 169.254.1.2. `/etc/hosts` is read before DNS,
and agents cannot use 169.254.1.2 directly (see Local host access).

The Pi image has no `/etc/hosts` of its own, so with the gateway
agent-wg-up writes one with only the loopback names (`localhost`,
`ip6-localhost`). All other names come from the gateway's DNS. With
--bypass-egress the container keeps podman's `/etc/hosts`
(`host.containers.internal`, `host.docker.internal`); `<hostname>.local`
is not provided.

## IPv6 support

By default, IPv6 is disabled inside agent containers via the sysctl
`net.ipv6.conf.all.disable_ipv6=1`. This prevents agents from using
IPv6 to bypass the tunnel.

The `--ipv6` flag to agent-sandbox-start enables IPv6:

1. The agent gets an IPv6 tunnel address (fd10:100::N/128) in
   addition to its IPv4 address (10.100.0.N/32).
2. The WireGuard config sets AllowedIPs to `0.0.0.0/0, ::/0`,
   routing both IPv4 and IPv6 through the tunnel.
3. The disable_ipv6 sysctl is omitted.

When the host kernel has IPv6, the gateway enables it on wg0
(fd10:100::1/64) and on the sing-box TUN (fd19::1/126) without
needing any agent's `--ipv6` flag. This is harmless when no agent
uses IPv6. On a host without IPv6 the gateway runs IPv4 only.

Policy evaluation is the same for both protocols:

- IPv6 traffic to a domain (identified via SNI) uses the domain
  allowlist, the same as IPv4.
- IPv6 traffic to a literal IPv6 address uses the IP allowlist.
  IPv6 entries in `allowed_ips.conf` use bracket notation:
  `[2001:db8::1]:443` or `[2001:db8::/32]:80-443`.
- The combined rule set includes both the agent's IPv4 and IPv6
  source addresses in source_ip_cidr, so the same rules apply
  regardless of which protocol the agent uses.
- The nftables rules use `inet` family (covers both IPv4 and IPv6).

## DNS resolve flow
The agent's `wg0.conf` contains `AllowedIPs = 0.0.0.0/0` (and `::/0` when IPv6 is enabled). 
`agent-wg-up` reads this setting and sets the default route to point through the WireGuard interface (`ip route replace default dev wg0`). All traffic enters the tunnel.

The only exception is the WireGuard UDP packets themselves (to the gateway endpoint at 10.90.N.254:51820). No `fwmark` rule is needed: the isolated network's more-specific route to 10.90.N.254 keeps the endpoint reachable outside the tunnel, so a plain default route via wg0 is enough.

### DNS interception by sing-box
Sing-box must be the DNS resolver for all agent traffic. It intercepts DNS queries, resolves them, and maps the resolved IPs back to the original domain names. Without this interception, sing-box only sees raw IPs and cannot apply domain allowlists.

```
Agent container                    Gateway container
/etc/resolv.conf                   sing-box dns-in (10.100.0.1:53)
  nameserver 10.100.0.1            sing-box TUN (sniff: true)
       │
       │ DNS query (UDP 53)
       ▼
     wg0 (AllowedIPs = 0.0.0.0/0 routes all traffic here)
       │
       │ WireGuard UDP via isolated network → gateway
       ▼
     wg0 (gateway side)
       │
       ├─ to 10.100.0.1 (the gateway itself): dns-in inbound
       └─ to any other address: forwarded into the TUN, sniffed as DNS
       ▼
     hijack-dns (both paths)
       ▼
     sing-box DNS module
       │ forwards to SINGBOX_DNS_SERVER (default: tls://1.1.1.1)
       ▼
     upstream resolver
       │ answer
       ▼
     sing-box caches domain → IP mapping, returns answer to agent
       │
       │ agent connects to the resolved IP
       ▼
     sing-box sniffs TLS ClientHello → reads SNI
     matches domain against combined rule set (source_ip_cidr + domain)
       │
       ├─ match → route to direct outbound
       └─ no match → reject
```

The agent's nameserver is the gateway's tunnel address (the `DNS` line in `wg0.conf`, written by `agent-sandbox-start.py`). Traffic addressed to the gateway itself is delivered locally and does not pass through the TUN, so sing-box has a separate `direct` inbound (`dns-in`, and `dns-in-v6` with IPv6) listening on port 53 of the tunnel addresses. Binding port 53 needs `NET_BIND_SERVICE`, which `start-gateway.py` adds.

A query sent to any other address still goes through the tunnel and the TUN, where sniffing detects DNS and hijack-dns answers it. Both paths end in the same DNS module and upstream. The agent cannot  each a real outside resolver over plain DNS.

### Can the agent bypass DNS interception?
The agent cannot bypass enforcement through alternative DNS
- Plain DNS (UDP 53): intercepted by sing-box regardless of destination IP. The agent can set any nameserver in  `/etc/resolv.conf` — sing-box still hijacks the query.
- DoT (port 853) or DoH (port 443): these encrypt the DNS query inside TLS/HTTPS. sing-box cannot see the query content. However, the DoT/DoH server (e.g., dns.google) must be in the allowlist or the connection is rejected. When the agent later connects to the resolved IP, sing-box still sniffs the TLS SNI on that connection and enforces domain rules. DNS resolution via DoH/DoT does not bypass domain enforcement.
- Direct IP (no DNS): if the agent connects to a raw IP address without DNS, there is no SNI to sniff. sing-box checks the connection against the IP allowlist (`allowed_ips.conf`) only. This is by design.

Sing-box enforces at two layers: DNS interception and SNI sniffing on connections. Even if the agent bypasses one, the other still enforces. The only case where domain rules do not apply is a direct IP connection with no SNI, which falls to IP rules.

### DNS upstream configuration
The upstream DNS server is configurable via `SINGBOX_DNS_SERVER` in `settings.conf`. The default is `tls://1.1.1.1` (Cloudflare DoT).

To use the host's DNS resolver (for example, to resolve domains exposed through a VPN), set `SINGBOX_DNS_SERVER` to the host's resolver address. The gateway reaches the host's resolver via the default podman network (the gateway joins both the default podman network and the agent isolated networks). For rootless podman, the host resolver is typically reachable at the podman bridge gateway IP (e.g., `udp://10.88.0.1:53`).

## Local host access (Container host and WSL host)
Agents can reach services on two local hosts. Access is opt-in per port through the IP allowlist. Names come only from the gateway's DNS.

| Name in the agent                                  | Host                         | Agent sees   | Real address | Allowlist keyword      |
| -------------------------------------------------- | ---------------------------- | ------------ | ------------ | ---------------------- |
| `host.containers.internal`, `host.docker.internal` | Container host (podman host) | 198.18.0.2   | 169.254.1.2  | `@container-host:<port>` |
| `<hostname>.local`, e.g. `openet-pc.local`         | WSL host (Windows)           | 172.20.192.1 | 172.20.192.1 | `@wsl-host:<port>`     |
| `localhost`                                        | the agent itself             | 127.0.0.1    |              | (not routed)           |

The container names keep their usual meaning: `host.*.internal` is the machine that runs the containers. The WSL host (Windows) gets its own mDNS name, the one WSL itself uses for it.

### Addresses
Start-gateway.py detects the platform (`is_wsl()` checks `/proc/sys/kernel/osrelease` for `microsoft`) and the addresses, and passes them to the gateway container (`CONTAINER_HOST_IP`, `WSL_HOST_IP`, `WSL_HOST_NAME`). Each can be fixed in `settings.conf`.

- WSL host (Windows): detected only under WSL, as the WSL default gateway (`ip -4 route show default`). On plain Linux the default gateway is the LAN router, not a WSL host, so `@wsl-host` is not detected and its allowlist entries are skipped unless `WSL_HOST_IP` is set in `settings.conf`. In WSL2 NAT mode it can change after a WSL or Windows restart.
- WSL host name: `<WSL hostname>.local`, derived only under WSL. WSL takes its hostname from the Windows computer name, and Windows answers this mDNS name.
- Container host (the box running podman; on plain Linux this is the Linux host itself): 169.254.1.2, the address pasta (podman's rootless network) maps to it, detected when pasta is present. A service on it must listen on 0.0.0.0 to be reachable; 127.0.0.1-only services are not.

### Why the container host has a stand-in address

sing-box's TUN drops packets to link-local destinations
(169.254.0.0/16) before its route rules run. Tested: agent packets
to 169.254.1.2 enter tun0 and are never answered, and sing-box logs
no connection. So agents never see 169.254.1.2:

1. The gateway's DNS answers `host.docker.internal` with 198.18.0.2
   (RFC 2544 benchmark range; never used on a real network).
2. The agent connects to 198.18.0.2:<port> through the tunnel.
3. sing-box route rule `route-options` with `override_address`
   rewrites the destination to 169.254.1.2. This rule only rewrites;
   it does not route or allow.
4. The allowlist rule runs next and sees the real address. The rule
   set lists `@container-host:<port>` as 169.254.1.2/32 with that port.
5. Allowed → direct outbound to 169.254.1.2 → pasta → container host.
   Not listed → reject.

Connecting to 169.254.1.2 directly from the agent does not work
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
  "rules": [{"domain": ["host.containers.internal", "host.docker.internal",
                        "openet-pc.local"], "server": "local-hosts"}],
  "final": "default-dns"
},
"route": {"rules": [
  {"inbound": ["dns-in", "dns-in-v6"], "action": "hijack-dns"},
  {"action": "sniff"},
  {"protocol": "dns", "action": "hijack-dns"},
  {"ip_cidr": ["198.18.0.2/32"], "action": "route-options",
   "override_address": "169.254.1.2"},
  {"rule_set": ["agent-allow"], "action": "route", "outbound": "direct"},
  {"action": "reject"}
]}
```

All other names go to `SINGBOX_DNS_SERVER` (`final`). If an address
is unknown, its names are left out and its keyword entries are
skipped with a warning.

### Access control

Resolving a name grants nothing. Access is decided only by the IP
allowlist, and the port is required:

```
# baseline-allowlist/allowed_ips.conf (all agents)
@wsl-host:8080
```

Other ports on both hosts stay blocked. A rule can also go into one
agent's project allowlist instead of the baseline.

### When an address changes

Restart the gateway (stop-gateway.sh, then `start-gateway.py`). It
detects the new addresses and updates the DNS answers and the
keyword rules. Agent configuration (for example Pi's
`http://openet-pc.local:8080/v1`) does not change. The gateway
answers use sing-box's default DNS TTL, so an agent that caches DNS
may keep an old address briefly; restart it if needed.

### Bypass mode

With `--bypass-egress`, the gateway is not used and none of this
applies. podman's `/etc/hosts` maps `host.containers.internal` to the
container host (169.254.1.2, all ports). The WSL host (Windows) is reachable on
every port by address (see Bypass mode).

## Instance lifecycle and garbage collection

### Instance identity

Every `agent-sandbox-start.py` launch creates a new instance with:

- A random 3-character hex instance ID (e.g. `a42`), checked
  against existing instances to avoid collisions (4096 possible
  values; retries on collision).
- A fresh WireGuard keypair (no key reuse between runs).
- A unique WireGuard tunnel address (10.100.0.N).
- Its own isolated podman network (agent-net-N).
- A container named `<project>-<harness>-<instance-id>`.

The instance state lives in `egress/gateway/instances/<instance-id>/`:
`instance.json` (metadata), `cidfile` (podman container ID),
`wg.key`, `wg.pub`, `wg0.conf`.

Multiple instances can run simultaneously for the same project.
They share the project's allowlist but are isolated from each other
(separate WireGuard identities, separate networks).

### Normal cleanup

When the container exits, agent-sandbox-start's `finally` block:

1. Removes the instance from `agents.json` (under the agents lock).
2. Deletes the instance directory (keys, config, metadata).

Podman's `--rm` removes the container itself and the cidfile.

### Abnormal exit

If agent-sandbox-start is killed (SIGKILL, host crash), the `finally`
block does not run. The instance directory and `agents.json` entry
remain. The container may or may not still exist (depending on
whether podman cleaned it up).

### Garbage collection

`egress/gc-instances.py` is a manual script (not a daemon) that
cleans up stale instances. Run it when needed:

```
egress/gc-instances.py           # clean up stale instances
egress/gc-instances.py --dry-run # show what would be cleaned
```

For each instance directory, it checks:

1. Does the cidfile exist? If not, the container exited.
2. If the cidfile exists, is the container running (`podman ps`)?
   If not, the container was removed but the cidfile was not.

Stale instances are cleaned up:

- Removed from `agents.json`.
- Instance directory deleted (keys, config, metadata).
- Orphaned agent networks removed (networks not used by any
  remaining instance).

## Pi configuration and harness integrity

The Pi harness is what Pi loads: extensions, settings, and model definitions.
The agent must not change these, because they run with the agent's permissions
in every later session.

### Where the files live

Pi's agent folder in the container is `/opt/pi-agent`, in the image.
The pi Containerfile sets `ENV PI_CODING_AGENT_DIR=/opt/pi-agent`, so
the `pi install` lines of the build write there (`npm/`, `git/`, and
`packages` in `settings.json`), and Pi reads the same folder at run
time. A project image (`FROM ${AGENT_IMAGE}`) adds its own
`pi install` lines; they append to the same `packages` list.

Not `~/.pi/agent`: HOME is a mount (`project-mounts/<project-id>/home`), which
would hide anything the image puts there, and the image does not know
the host user's `$HOME`. `/opt` is not mounted.

The global Pi config dir is `pi/agent/` on the host. `pi/` is the pi harness
runtime dir — `<AGENT_SANDBOX_ROOT>/<harness>/`, selected by `--harness` — so
the same layout (`agent/`, `persist.conf`) applies to any
harness that follows it; today only `pi` is wired up.
Its `settings.json` holds only preferences (no `packages`). The build
passes the folder as the build context `host-settings`
(`podman build --build-context`); the Containerfile copies
`settings.json` and merges it into the image's, keeping the image's
`packages`. This step comes after the installs, so a settings change
does not rerun them (the ownership/chmod and the `.built` stamp run
after it). It changes the harness image ID, so project images go
stale and must be rebuilt.

In the image, `npm/`, `git/` and `settings.json` are owned by root and
not writable by the container user. `/opt/pi-agent` itself is mode 1777
(like `/tmp`), so Pi and the extensions can write their own files there.
The last build step creates the stamp `/opt/pi-agent/.built`.

HOME is the host user's own `$HOME` path, and the project is
`~/<project folder name>`, the working folder, with its project config
in `~/<project>/.pi`.

### Agent container mounts

| Container path | Source | Access |
|---|---|---|
| `~` (the host's `$HOME` path, HOME) | `project-mounts/<project-id>/home` | read-write |
| `/opt/pi-agent/<entry>`, each top-level entry of `pi/agent/` except those below | `pi/agent/<entry>` | read-only |
| `/opt/pi-agent/auth.json` | `pi/agent/auth.json` | read-write |
| `/opt/pi-agent/sessions` | `project-mounts/<project-id>/pi/sessions` | read-write |
| `/opt/pi-agent/trust.json` | `project-mounts/<project-id>/pi/trust.json` | read-write |
| `/opt/pi-agent/settings.json`, `npm/`, `git/` | the image | read-only (root's) |
| `/opt/pi-agent/<entry>` listed in `pi/persist.conf` | link to `/harness-store/<entry>` | read-write, kept per project |
| anything else in `/opt/pi-agent` (extension state, `tmp`, `bin`, `models-store.json`, lock files) | the container's own layer | read-write, lost at exit |
| `~/<project>` (working folder) | the project | read-write |
| `~/<project>/.pi` | `project-mounts/<project-id>/pi/.pi` (hides the project's own `.pi`) | read-write |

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
`mcp.json`, `AGENTS.md`, `SYSTEM.md`, ...) reaches agent containers
read-only without a script change.

The start script stops if `pi/agent/settings.json` has `packages`: it
would be ignored. `build-sandbox-image.py` stops too.

### Extension state: lost unless listed in persist.conf

Pi and its extensions write files of their own into their agent folder
(for example `models-store.json`, `pi-web-access/`, `web-search-cache/`,
`tmp/`, `bin/`, lock files). In the container, whatever is written in
`/opt/pi-agent` outside the mounted entries lands in the container's own
layer and is deleted when the container stops (`podman run --rm`).

This is also a security gain: Pi loads extensions from
`<agent folder>/extensions/` automatically, and a file the agent drops
there is gone when the container stops. It cannot load at later starts.

Entries worth keeping (caches that save tokens, API calls and time) are
listed in `persist.conf`: `<store-name> <container-path>` per line, `#`
comments allowed, a trailing `/` on either token for a folder. The
harness-level `pi/persist.conf` is the default list; a per-project
`project-mounts/<project-id>/pi/persist.conf` adds or overrides. The two
are merged; a conflict (same store-name or container-path with a
different mapping) errors. What is kept is stored per project, in that
project's `project-mounts/<project-id>/pi/` dir. The shipped default
keeps only `pi-web-access/`; an empty file keeps nothing.

At start:

1. The start script merges the two confs and checks each entry. It stops
   with an error on a container-path whose final component is `npm`,
   `git`, `settings.json`, `extensions`, `skills`, `prompts`, `themes`,
   `auth.json`, `models.json`, `.built` (PERSIST_FORBIDDEN), the mounted
   entries, or a malformed line.
2. As the user, it creates a folder in
   `project-mounts/<project-id>/pi/<store-name>` for each folder entry.
   A folder created by root in the container would not be the user's.
3. It passes the merged list to the container in `PI_PERSIST` as
   `<name>=<container-path>` pairs (space-separated), and the mounted
   entry names in `PI_AGENT_MOUNTS`.
4. The entrypoint, still root, replaces each `<container-path>` with a
   symlink to `/harness-store/<store-name>` (`/harness-store` is a
   read-write mount of `project-mounts/<project-id>/pi/`). Then it drops
   to the user and runs the command.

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
(`project-mounts/<project-id>/pi/`), mounted read-write at
`/harness-store`. The agent can change the cached content, but nothing
Pi loads code or settings from can be listed (PERSIST_FORBIDDEN). For
project-specific skills, `SYSTEM.md` and so on,
use the project's `.pi` (`project-mounts/<project-id>/pi/.pi`).

### Project trust

`trust.json` is per project: `project-mounts/<project-id>/pi/trust.json`, a single-file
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
script mounts `project-mounts/<project-id>/pi/.pi` read-write at `~/<project>/.pi`, so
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
project only: no other project and no host Pi reads `project-mounts/<project-id>/pi/.pi`.
Pi loads project resources only after project trust is granted (see
Project trust).

### Container HOME
`project-mounts/<project-id>/home` (`PROJECT_MOUNTS_DIR` in `paths.env`) is the container's `$HOME`, mounted at the host's `$HOME` path with the same `HOME`. Pi's config and sessions are in `/opt/pi-agent`, and the project is a separate mount, so neither lands in this folder. It is for other tools that write under `~`. (Persisted `/opt/pi-agent` caches live in `project-mounts/<project-id>/pi/`, not here — see "Extension state".)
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

Images are built in three layers: `localhost/agent-base` (network
tools), `localhost/<harness>` from `image-build/harness-layer/<harness>/`
(chosen with `--harness`, which is required: there is no default
harness), and an optional project image.
A project normally runs on `localhost/<harness>:latest`. If
`image-build/project-layer/<project-id>/Containerfile` exists
(`PROJECT_LAYER_DIR` in `paths.env`), the project runs on its own image
built from it, for system packages the agent cannot install itself.

Building and running are separate. `image-build/build-sandbox-image.py`
builds; `agent-sandbox-start.py` only runs and never builds. Both use
`helper-scripts/project_image.py` for the project image's name and tag, so
the start script looks for exactly the image the build script made.

- The image is named `localhost/<harness>/<project name>-<3 hex>`, for
  example `localhost/pi/home-user-my_project-photo_merge-c15`. The 3 hex
  characters are a hash of the project id, so the name stays the same at
  every build and two folders with the same name still differ. It is tagged with a fingerprint of every file in
  `image-build/project-layer/<project-id>/` and the ID of the agent
  image. An image with that tag is up to date.
- The start script checks that `agent-base`, the harness image and (if
  the project has a layer) the up-to-date project image exist. If one is
  missing or out of date, it stops, lists what is missing and prints the
  `build-sandbox-image.py` command that builds it. It does the same for
  the gateway image, pointing to `image-build/egress/build.sh`.
- `build-sandbox-image.py --harness <harness> --project <id or folder>` builds
  `agent-base`, the harness and the project image (with `--pull=never`,
  so the base is always the local harness image), and removes the
  project's older builds that no container uses. A `Containerfile` that
  is unchanged is not built again, even if the packages it installs have
  newer versions. `--rebuild` builds every image the command involves
  (`agent-base`, the harness, the project) again with `--no-cache` under
  the same tags; for `agent-base` it also pulls a newer
  `debian:bookworm-slim` if there is one. The images the rebuild
  replaced are removed, except one a container still uses.
- The build runs on the host network as root inside the build, outside
  the egress gateway. `image-build/` is never mounted into a container,
  so the agent cannot change what is built.
- The project `Containerfile` starts with `ARG AGENT_IMAGE` and
  `FROM ${AGENT_IMAGE}`. `project_image.build()` passes the `--harness`
  image as `--build-arg AGENT_IMAGE=localhost/<harness>:latest`,
  so one `Containerfile` works with every harness; each harness gets its
  own project image, because the agent image ID is part of the tag.
  `project-layer/Containerfile.example` is a template.
- After the build, `build-sandbox-image.py` checks that the agent image's
  layers are the start of the project image's layers. A `Containerfile`
  `FROM agent-base` (or any other image) would build, but the container
  would have no harness in it, so the script removes that image and
  stops with an error naming the two lines to use.
- `--base-image` runs the project on the agent image anyway.
- The runtime config dir and mounts are harness-parameterized: the start
  script derives `<AGENT_SANDBOX_ROOT>/<harness>/` from `--harness` and uses
  the same `agent/`, `persist.conf` layout for any
  harness. Today only the `pi` harness has an image and an agent contract
  (`/opt/pi-agent`, the `pi` command, the entrypoint); a second harness needs
  its own Containerfile in `image-build/harness-layer/<name>/` and its own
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
| working folder (`--workdir`) | `$HOME/<project folder name>` |

The entrypoint (`ENTRYPOINT` in the start script, run by `/bin/sh` as
root) creates the persist links, drops root (`setpriv` to the host
user) and runs the command without `exec`, then prints the exit report
and exits with the command's status. The command is `pi` by default, or `sh -c "<command>"` with `--exec "<command>"`.
The start script does not pass arguments
through `--`; options for Pi go in the `--exec` command, for example
`--exec "pi --resume"`.

### Session isolation

Each container sees only its own project's state. The start script
mounts `project-mounts/<project-id>/pi/sessions`, `project-mounts/<project-id>/pi/trust.json`,
`project-mounts/<project-id>/pi/.pi` and `project-mounts/<project-id>/home`, and
never mounts `project-mounts/<id>/pi/` or `project-mounts/<id>/home/`, which hold every
project's. Sessions are not stored inside the config dir. `pi/agent/sessions/` is
never mounted; the start script refuses to run if it is not empty (the
old layout).

As on a host, Pi files sessions in a subfolder named after the working
folder, for example `project-mounts/<project-id>/pi/sessions/--home-node-photo_merge--/`.
