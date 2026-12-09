# AI Agent Egress Gateway

Status: Initial implementation
Gateway runtime: Rootless Podman
Agent runtime: Rootless Podman (same user as gateway)
Network isolation: Podman --internal networks (per-agent)
Proxy engine: sing-box (TUN mode)
Tunnel: WireGuard (boringtun-cli userspace on both sides)
Firewall: nftables
Policy source: Per-agent allowed_domains.txt and allowed_ips.txt

## 1. Architecture

The egress gateway is a dedicated container, separate from all agent
containers. It has its own lifecycle, configuration, runtime state,
and logs.

Each agent connects to the gateway via a WireGuard tunnel. The gateway
identifies agents by their WireGuard IP and applies per-agent policies.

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

All agent traffic — HTTP, HTTPS, DNS, SSH, any protocol — flows through
the WireGuard tunnel transparently. No proxy env vars needed.

Both the agent and the gateway run rootless under the same user. This
lets them share podman networks. Each agent gets its own `--internal`
podman network (`agent-net-N`), which has no external connectivity.
The gateway joins every agent network so agents can reach it, but
agents on separate networks cannot reach each other (structural
isolation — see section 6).

## 2. Directory layout

~/agent-sandbox/
├── pi-podman-start.sh                 # Pi container entry point
├── pi-podman-start.py                 # Pi container entry point (Python)
├── paths.env                          # Shared path definitions
├── architecture.md
│
├── egress/
│   ├── gateway/                       # Shared by sing-box and WireGuard (GATEWAY_DIR)
│   │   ├── start-gateway.py
│   │   ├── stop-gateway.sh
│   │   ├── agents.json                # Agent registry (WG identity + IPs) — generated
│   │   ├── .agents.lock               # Serialises agents.json updates
│   │   ├── logs/                      # boringtun.log
│   │   └── scripts/
│   │       ├── entrypoint.sh          # Container entrypoint (checks wg + sing-box)
│   │       └── controller.py          # Runs WireGuard, sing-box and nftables
│   │
│   ├── sing-box/                      # sing-box only (SINGBOX_DIR)
│   │   ├── baseline-allowlist/        # Shared across all agents (committed)
│   │   │   ├── allowed_domains.txt
│   │   │   └── allowed_ips.txt
│   │   ├── project-allowlist/         # Per-project overrides (not committed)
│   │   │   └── <agent-id>/
│   │   │       ├── allowed_domains.txt
│   │   │       └── allowed_ips.txt
│   │   ├── merged/                    # baseline + project combined (generated)
│   │   │   └── <agent-id>/
│   │   ├── runtime/                   # sing-box native config + rule sets (generated)
│   │   │   ├── config.json
│   │   │   └── rules/
│   │   └── scripts/
│   │       └── merge-allowlists.py
│   │
│   └── wireguard/                     # WireGuard only (WIREGUARD_DIR)
│       ├── keys/                      # Keypairs — generated, secret, not committed
│       │   ├── gateway.key            # Created by image-build/egress/build.sh
│       │   ├── gateway.pub
│       │   ├── <agent-id>.key         # Created by pi-podman-start
│       │   ├── <agent-id>.pub
│       │   └── <agent-id>.conf        # Mounted into agent container
│       └── scripts/
│           └── wg-keygen.sh
│
├── pi/                                # Agent (Pi) configuration
│   ├── settings.json
│   ├── models.json
│   ├── auth.json
│   └── npm/
│
├── image-build/
│   ├── egress/
│   │   ├── Dockerfile
│   │   ├── build.sh
│   │   └── packages/
│   │       └── boringtun-cli
│   └── pi/
│       ├── Dockerfile
│       └── packages/
│           └── boringtun-cli
│
└── sessions/                          # Agent session logs

Shared files: `agents.json` is read by both parts. WireGuard uses each
agent's address and public key to add peers; sing-box uses the same
address (source_ip_cidr) to tell agents apart in the rule set.
`controller.py` and `entrypoint.sh` belong to the gateway container,
which runs both. Inside the image, the scripts from all three
`scripts/` folders are in `/opt/gateway/scripts/`; container mount
paths (`/etc/egress/...`, `/var/lib/egress`, `/var/log/egress`) did
not change when the host folders were split.

## 3. Network addressing

### WireGuard tunnel addresses

- WireGuard IPv4 subnet: 10.100.0.0/24
- WireGuard IPv6 subnet: fd10:100::/64 (used when agent enables --ipv6)
- Gateway WireGuard IP: 10.100.0.1 / fd10:100::1
- Agent IPs: 10.100.0.2, 10.100.0.3, ... (assigned per agent)
- Agent IPv6 IPs: fd10:100::2, fd10:100::3, ... (when --ipv6)
- WireGuard UDP port: 51820

### Isolated podman networks

- Network prefix: 10.90.0.0/16 (configured via AGENT_NET_PREFIX)
- Per-agent network: agent-net-N where N is the last octet of the
  agent's WireGuard IP (10.100.0.N → agent-net-N)
- Per-agent subnet: 10.90.N.0/24
- Gateway IP on each agent network: 10.90.N.254
- Agent IP on its network: 10.90.N.2
- Agent WireGuard endpoint: 10.90.N.254:51820 (gateway's IP on the
  agent's isolated network)

### Other addresses

- sing-box TUN interface: tun0 (172.19.0.1/30, fd19::1/126)
- DNS upstream: configurable via SINGBOX_DNS_SERVER (default tls://1.1.1.1)
- Windows host: the WSL default gateway in WSL2 NAT mode (for example
  172.20.192.1). Detected by start-gateway.py at start, or set with
  WINDOWS_HOST_IP. Agents reach it by the DNS name
  `host.docker.internal` (see section 13).

These values are set in paths.env (WG_LISTEN_PORT, AGENT_NET_PREFIX,
WG6_SUBNET, WG6_GATEWAY_IP, SINGBOX_DNS_SERVER, WINDOWS_HOST_IP).

## 4. Policy semantics

The allowlists are the source of truth.

Every entry must name its ports. An entry without ports allows
nothing: controller.py skips it and logs a warning
("'example.com' has no port and allows nothing; add ports").

allowed_domains.txt:
- Exact domain:ports       example.com:443
- Subdomains:ports         *.example.com:443 (not example.com itself)

allowed_ips.txt:
- IPv4:port                192.168.1.1:443
- IPv4 CIDR:ports          10.0.0.0/8:80,443
- [IPv6]:port              [2001:db8::1]:443
- [IPv6 CIDR]:ports        [2001:db8::/32]:80-443
- Windows host:port        @windows-host:8080

Ports can be a single port (443), a range (80-443) or a list
(80,443). Several lines for the same domain or network add their
ports together.

`@windows-host` is replaced with the Windows host address when the
gateway starts (see section 13). If the address is unknown, the
line is skipped with a warning.

Authorization is strictly separated:
- Domain destination -> allowed_domains.txt only
- IP-literal destination -> allowed_ips.txt only

A domain must never be authorized through allowed_ips.txt.
An IP literal must never be authorized through allowed_domains.txt.
There is no domain-to-IP authorization fallback.

Only the listed ports are allowed. Every rule in the generated rule
set has a port condition; there is no "all ports" rule.
All unmatched requests are rejected.

## 5. Allowlist merge

Each agent's effective policy is the union of the baseline and
project-specific allowlists. The merge happens inside controller.py
at startup and again whenever source files change.

### Merge rules

- Domains: set union with deduplication.
- IP entries: set union; when the same network appears in both
  lists with different port sets, the ports are unioned.

### Conflict detection

The merge script detects and reports the following conditions:

- An exact domain in one list covered by a wildcard in the other
  (redundancy — not blocking, but surfaced for review).
- Same IP/CIDR with different port restrictions between baseline
  and project (resolved by port union, reported as warning).
- Overlapping CIDRs across baseline and project.

In default mode, conflicts produce warnings but the merge proceeds
with union semantics.

### Data flow

There are three stages between the source allowlists and sing-box
enforcement. The controller reads the source directories directly,
merges them internally, and writes the combined result to `merged/`
as a human-readable inspection point. The `merged/` directory is
output only — the controller never reads from it.

```
baseline-allowlist/ + project-allowlist/   (source, human-authored)
        │
        ▼  
    controller.py                          (merges, writes inspection output, generates rules)
    merged/<agent-id>/                     (combined, human-readable — output only)
    runtime/config.json                    (static — written once at startup)
    runtime/rules/agent-allow.json         (combined rule set — all agents)
        │
        ▼  
    sing-box TUN                           (reads config, reloads rule set on change)
    enforcement                            (source IP → agent policy → allow/reject)
```

The sing-box main config is static. It references a single combined
rule set file (`agent-allow.json`) that contains all agents' allow
rules with `source_ip_cidr` to scope each rule to its agent. When
the combined rule set changes, sing-box reloads it automatically.
No sing-box restart is needed for policy changes or new agents.

The gateway and agents can start in any order.

Step by step:

0. image-build/egress/build.sh builds the gateway image and creates
   the gateway WireGuard keypair in egress/wireguard/keys/ (gateway.key,
   gateway.pub) if it does not exist yet. The key lives on the host,
   never in the image, and is reused on every rebuild. It is the only
   script that creates the gateway key; start-gateway.py and
   pi-podman-start only read it and stop if it is missing.
1. egress/gateway/start-gateway.py starts the gateway container, joining the
   default podman network and any existing agent networks. It
   creates an empty egress/gateway/agents.json if none exists. The gateway
   entrypoint validates prerequisites and starts controller.py.
2. controller.py starts boringtun-cli to create the wg0 interface,
   then configures WireGuard with any registered peers. If no
   agents are registered yet, WireGuard starts with zero peers
   and sing-box starts with an empty rule set (default deny).
3. pi-podman-start generates agent WireGuard keypairs in
   egress/wireguard/keys/ and registers the agent in agents.json. It creates an isolated podman network
   (agent-net-N) and connects the gateway container to it. The
   agent container starts with a WireGuard tunnel configured.
4. controller.py polls agents.json every 2 seconds and detects the
   new agent. It hot-adds the WireGuard peer and regenerates the
   combined rule set.
5. For each agent, controller.py merges:
   - egress/sing-box/baseline-allowlist/* (mounted read-only)
   - egress/sing-box/project-allowlist/<agent-id>/* (mounted read-only)
6. controller.py writes the merged result to merged/<agent-id>/*
   (mounted read-write) for human inspection.
7. controller.py generates the static sing-box config (written once)
   and the combined rule set with source_ip_cidr per agent.
8. controller.py watches baseline-allowlist/ and project-allowlist/
   for changes (inotify via watchdog); when a source file changes it
   re-merges, updates merged/, regenerates the combined rule set,
   and sing-box reloads it automatically.

To dynamically add rules, edit the files in project-allowlist/<agent-id>/
on the host. The controller detects the change immediately via inotify,
re-merges, updates merged/ and runtime/, and sing-box reloads.
merge-allowlists.py remains available as a standalone CLI tool for
manual inspection or one-off merges outside the gateway.

## 6. Enforcement responsibilities

### sing-box (TUN mode)

- Single TUN inbound capturing all tunnel traffic (IPv4 and IPv6).
- SNI/Host header sniffing for domain identification.
- Single combined rule set with source_ip_cidr per agent.
- Domain rules and IP rules scoped by agent source address.
- Independent destination-port restrictions.
- Default-deny routing (reject all unmatched).
- Runtime reload of local rule-set file (agent-allow.json).
- Static main config (no restart needed for policy or agent changes).
- DNS forwarding to configurable upstream (default tls://1.1.1.1).
  sing-box must be the DNS resolver because it uses DNS query
  interception to map resolved IPs back to domains for SNI-based
  rule matching. Set SINGBOX_DNS_SERVER in paths.env to forward
  queries to the host's resolver for VPN DNS zones.

### nftables

- Gateway input filtering.
- Allow traffic from wg0 interface.
- Permit established traffic and loopback.
- Forward chain allows wg0 traffic (for TUN processing).
- Default-deny forwarded traffic from other sources.
- Output chain blocks new connections into the tunnel
  (`oifname "wg0" ct state new drop`). This prevents sing-box
  from originating connections to agent WireGuard IPs.

### Agent isolation (structural)

Agents never have network connectivity to other agents. This is
enforced structurally by the network topology:

Each agent runs on its own isolated podman network (`agent-net-N`,
created with `--internal`). The `--internal` flag means the network
has no gateway to external networks. The gateway container joins
every agent network, but each agent is on a separate network from
every other agent. There is no route between agent-net-2 and
agent-net-3 — they are separate L2 segments with separate subnets.

This isolation is structural, not rule-based:
- No firewall rule can be misconfigured to break it.
- No process inside any container can change it.
- The agent has no network interface on any other agent's network.

The nftables output rule (`oifname "wg0" ct state new drop`)
provides defense in depth: even if the gateway routes a packet
from one agent's WireGuard IP toward another, the output chain
drops it.

### WireGuard

- Cryptographic agent identity via keypairs.
- Each agent has a unique tunnel IP (10.100.0.N).
- All agent traffic routed through the tunnel.
- No proxy env vars; transparent interception of all protocols.
- Both agent and gateway use boringtun-cli (userspace) because
  rootless podman cannot use the kernel WireGuard module.

### Policy controller

- Starts boringtun-cli and waits for the wg0 interface.
- Configures WireGuard peers on startup.
- Reads baseline-allowlist/ and project-allowlist/ directly.
- Merges allowlists per agent (union semantics with conflict warnings).
- Writes combined human-readable output to merged/ for inspection.
- Validates domains, IPs, CIDRs and ports.
- Generates sing-box TUN-mode config with source_ip_cidr routing.
- Generates sing-box local rule sets in runtime/.
- Writes generated files atomically.
- Watches source allowlist files for changes (inotify).
- Polls agents.json every 2 seconds for new agents.
- Hot-adds WireGuard peers and regenerates rules for new agents.
- Monitors both sing-box and boringtun-cli processes.
- Logs successful and rejected policy updates.

## 7. Runtime policy updates

When an allowlist changes:

1. Controller detects the change (inotify, with 0.5s debounce).
2. Controller validates the complete policy.
3. Controller regenerates the combined rule set (agent-allow.json).
4. Controller atomically replaces the generated file.
5. sing-box automatically reloads the rule set.
6. Controller records the update.

Invalid policies do not replace the last valid policy.

### Adding agents at runtime

The controller polls agents.json every 2 seconds. When it detects
a new agent:

1. Controller hot-adds the WireGuard peer (`wg set wg0 peer ...`).
2. Controller starts watching the new agent's project-allowlist
   directory.
3. Controller regenerates the combined rule set with the new
   agent's rules.
4. sing-box reloads the rule set automatically.

No sing-box restart or gateway restart is needed. The main config
is static — the single combined rule set file contains all agents'
rules scoped by source_ip_cidr.

The agent start script also connects the gateway container to the
new agent's isolated network via `podman network connect`. If the
gateway is not running, it joins the network on next start.

## 8. Security boundaries

- Both agent and gateway containers run rootless (no sudo anywhere).
- Agent containers get NET_ADMIN for WireGuard interface setup.
- Gateway container gets NET_ADMIN only.
- Agent-controlled project directories cannot modify gateway policy.
- Baseline and project allowlists are mounted read-only inside the gateway.
- WireGuard keys directory is mounted read-only inside the gateway.
- Merged policies, runtime-generated files and logs are mounted separately.
- Each agent has separate WireGuard keypair and allowlists.
- Agents cannot reach each other (structural isolation via separate
  networks — see section 6).
- Agent traffic is cryptographically identified (WireGuard keypair).

### Tunnel escape prevention

In the isolated network design, tunnel escape is structurally
impossible. There is no alternative route for traffic to take.

The agent container's only network interface (besides loopback) is
on its isolated podman network (agent-net-N). This network is
created with `--internal`, which means it has no gateway to external
networks. The only host reachable from the agent is the gateway
container at 10.90.N.254.

If boringtun crashes and the wg0 TUN device disappears, the routes
via wg0 are removed. The agent is left with only the isolated
network interface. Traffic to any destination outside 10.90.N.0/24
has no route and is dropped by the kernel.

Contrast with the pasta networking model where boringtun crash
would expose the pasta default route to the internet. The isolated
network has no such fallback route.

No iptables rules are needed in the agent container to prevent
escape. The network topology itself prevents it.

## 9. Networking model

Both the agent and gateway containers run rootless under the same
user. This allows them to share podman networks.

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

- Each agent network is created with `podman network create --internal`.
  The `--internal` flag prevents external connectivity.
- The gateway container joins every agent network via
  `podman network connect` (hot-add) or `--network` at start.
- The agent's WireGuard config uses
  `Endpoint = 10.90.N.254:51820` (the gateway's IP on that agent's
  isolated network).
- No pasta, no host.containers.internal, no host port publishing.

The WireGuard UDP packets from the agent travel over the isolated
podman network to the gateway. boringtun-cli on the gateway side
decrypts them and hands them to the wg0 interface. sing-box's TUN
captures all traffic from wg0 and enforces per-agent policies based
on the source WireGuard IP.

This provides transparent interception of ALL protocols — HTTP,
HTTPS, SSH, DNS, WebSocket, gRPC, raw TCP, UDP — without relying
on proxy environment variables.

## 10. Agent container WireGuard setup

The agent container uses boringtun-cli (Cloudflare's userspace
WireGuard implementation) because rootless podman cannot use the
kernel WireGuard module. The setup flow:

1. pi-podman-start creates an isolated podman network (agent-net-N)
   and connects the gateway to it if the gateway is running.
2. pi-podman-start passes `--network agent-net-N:ip=10.90.N.2`,
   `--device /dev/net/tun`, `--cap-add NET_ADMIN`, `--no-hosts`, and
   the WireGuard config to the agent container.
3. The container mounts the agent's WireGuard config at
   /etc/wireguard/wg0.conf (read-only).
4. The entrypoint (running as root inside the user namespace) runs
   `agent-wg-up` (built into the Pi image). wg-quick is not used: it
   writes to /proc/sys, which is read-only in a rootless container.
5. agent-wg-up starts boringtun-cli, which creates a userspace TUN
   device and establishes the WireGuard tunnel to the gateway at
   10.90.N.254:51820.
6. agent-wg-up sets the default route through wg0, points
   /etc/resolv.conf at an address routed through the tunnel (the
   gateway answers all DNS), and writes a loopback-only /etc/hosts.
7. The entrypoint drops privileges via setpriv and execs the Pi
   agent. The agent cannot kill boringtun after this point (it runs
   as root inside the container and an unprivileged process cannot
   signal a root process).

No iptables rules are needed in the agent container. The isolated
network provides structural tunnel-escape prevention (see section 8).

By default the agent always starts with WireGuard configured.
If the gateway is not running, the tunnel has no peer to connect
to, so the agent has no internet access. When the gateway starts,
the tunnel connects via PersistentKeepalive and the agent gains
filtered network access.

The --no-egress flag to pi-podman-start bypasses WireGuard
entirely, giving the agent unrestricted internet access. The
container then uses podman's pasta network mode with
`pasta:--map-guest-addr,none,--no-map-gw`:

- `--map-guest-addr,none`: pasta maps no address to the WSL VM, so
  169.254.1.2 (host.containers.internal) reaches nothing.
- `--no-map-gw`: traffic to the gateway address is not redirected
  to the WSL VM's own services.

### Agent /etc/hosts (--no-hosts)

Every agent container runs with `--no-hosts`. Without it, podman
writes an /etc/hosts that maps `host.containers.internal` and
`host.docker.internal` to 169.254.1.2, the WSL VM itself, not the
Windows host. That entry would shadow the gateway's DNS answer for
`host.docker.internal` (section 13).

The Pi image has no /etc/hosts of its own, so with egress
agent-wg-up writes one with only the loopback names (`localhost`,
`ip6-localhost`). All other names come from the gateway's DNS. With
--no-egress the container has no /etc/hosts; `host.docker.internal`
and `host.containers.internal` do not resolve.

## 11. IPv6 support

By default, IPv6 is disabled inside agent containers via the sysctl
`net.ipv6.conf.all.disable_ipv6=1`. This prevents agents from using
IPv6 to bypass the tunnel.

The `--ipv6` flag to pi-podman-start enables IPv6:

1. The agent gets an IPv6 tunnel address (fd10:100::N/128) in
   addition to its IPv4 address (10.100.0.N/32).
2. The WireGuard config sets AllowedIPs to `0.0.0.0/0, ::/0`,
   routing both IPv4 and IPv6 through the tunnel.
3. The disable_ipv6 sysctl is omitted.

The gateway always has IPv6 enabled on wg0 (fd10:100::1/64) and
on the sing-box TUN (fd19::1/126). This is harmless when no agent
uses IPv6.

Policy evaluation is the same for both protocols:

- IPv6 traffic to a domain (identified via SNI) uses the domain
  allowlist, the same as IPv4.
- IPv6 traffic to a literal IPv6 address uses the IP allowlist.
  IPv6 entries in allowed_ips.txt use bracket notation:
  `[2001:db8::1]:443` or `[2001:db8::/32]:80-443`.
- The combined rule set includes both the agent's IPv4 and IPv6
  source addresses in source_ip_cidr, so the same rules apply
  regardless of which protocol the agent uses.
- The nftables rules use `inet` family (covers both IPv4 and IPv6).

## 12. DNS resolve flow

### Why all agent traffic goes through the tunnel

The agent's wg0.conf contains `AllowedIPs = 0.0.0.0/0` (and
`::/0` when IPv6 is enabled). When `wg-quick up wg0` runs inside
the agent container, it reads this setting and sets the default
route to point through the WireGuard interface. All traffic —
including DNS — enters the tunnel.

The only exception is the WireGuard UDP packets themselves
(to the gateway endpoint at 10.90.N.254:51820). wg-quick marks
these with `fwmark` so they bypass the tunnel and go out via the
isolated network interface directly to the gateway.

### DNS interception by sing-box

sing-box must be the DNS resolver for all agent traffic. It
intercepts DNS queries, resolves them, and maps the resolved IPs
back to the original domain names. Without this interception,
sing-box only sees raw IPs and cannot apply domain allowlists.

```
Agent container                    Gateway container
/etc/resolv.conf                   sing-box TUN (sniff: true)
  nameserver X.X.X.X
       │
       │ DNS query (UDP 53)
       ▼
     wg0 (AllowedIPs = 0.0.0.0/0 routes all traffic here)
       │
       │ WireGuard UDP via isolated network → gateway
       ▼
     wg0 (gateway side)
       │
       ▼
     sing-box TUN
       │ detects DNS protocol (sniff: true)
       │ INTERCEPTS the query regardless of destination IP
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

The destination IP in the agent's `/etc/resolv.conf` does not
matter. sing-box hijacks the DNS query before it reaches that
destination and resolves it using its own configured upstream.

### Can the agent bypass DNS interception?

The agent cannot bypass enforcement through alternative DNS
methods:

- Plain DNS (UDP 53): intercepted by sing-box regardless of
  destination IP. The agent can set any nameserver in
  `/etc/resolv.conf` — sing-box still hijacks the query.

- DoT (port 853) or DoH (port 443): these encrypt the DNS query
  inside TLS/HTTPS. sing-box cannot see the query content.
  However, the DoT/DoH server (e.g., dns.google) must be in the
  allowlist or the connection is rejected. When the agent later
  connects to the resolved IP, sing-box still sniffs the TLS SNI
  on that connection and enforces domain rules. DNS resolution
  via DoH/DoT does not bypass domain enforcement.

- Direct IP (no DNS): if the agent connects to a raw IP address
  without DNS, there is no SNI to sniff. sing-box checks the
  connection against the IP allowlist (allowed_ips.txt)
  only. This is by design.

sing-box enforces at two layers: DNS interception and SNI
sniffing on connections. Even if the agent bypasses one, the
other still enforces. The only case where domain rules do not
apply is a direct IP connection with no SNI, which falls to
IP rules.

### DNS upstream configuration

The upstream DNS server is configurable via SINGBOX_DNS_SERVER in
paths.env. The default is `tls://1.1.1.1` (Cloudflare DoT).

To use the host's DNS resolver (for example, to resolve domains
exposed through a VPN), set SINGBOX_DNS_SERVER to the host's
resolver address. The gateway reaches the host's resolver via
the default podman network (the gateway joins both the default
podman network and the agent isolated networks). For rootless
podman, the host resolver is typically reachable at the podman
bridge gateway IP (e.g., `udp://10.88.0.1:53`).

## 13. Windows host access (local inference engine)

Agents can reach services on the Windows host, for example a local
LLM inference engine on port 8080. Access is opt-in through the IP
allowlist, and only for the ports listed.

### Windows host address

In WSL2 NAT mode, the Windows host is the WSL default gateway
(for example 172.20.192.1). This address can change after a WSL or
Windows restart. start-gateway.py detects it when the gateway
starts (`ip -4 route show default`), or uses WINDOWS_HOST_IP from
paths.env if set. It passes the address to the gateway container
as the WINDOWS_HOST_IP environment variable and prints it.

Podman's own `host.containers.internal` / `host.docker.internal`
address (169.254.1.2, written into /etc/hosts by podman) is not the
Windows host. It is the WSL VM itself (pasta), so it cannot be used
for this. Agents run with `--no-hosts` (section 10), so podman's
mapping is never written.

### Name resolution: `host.docker.internal`

The agent reaches the Windows host by the name `host.docker.internal`.
This is the name containers commonly use for "the host", so no new
name is invented. The gateway answers it with the Windows host
address. Agent configuration (for example Pi's models.json)
therefore uses `http://host.docker.internal:8080/v1` and never
contains the address.

Many local servers already accept `host.docker.internal` in the HTTP
Host header (for example Strata does, as protection against DNS
rebinding), so no server change is needed.

```
agent: GET http://host.docker.internal:8080/v1/models
   │ /etc/hosts: loopback names only (--no-hosts), so ask DNS
   │ DNS query "host.docker.internal" (UDP 53, through the tunnel)
   ▼
sing-box hijack-dns
   │ DNS rule: domain "host.docker.internal" → server "windows-host"
   ▼
hosts DNS server (predefined: host.docker.internal → WINDOWS_HOST_IP)
   │ answer 172.20.192.1, returned to the agent
   ▼
agent connects to 172.20.192.1:8080 (through the tunnel)
   ▼
sing-box route rules: IP rule 172.20.192.1/32 port 8080
   ├─ in the agent's allowlist → direct outbound → Windows host
   └─ not listed → reject
```

controller.py generates this in the static sing-box config:

```json
"dns": {
  "servers": [
    {"type": "tls", "tag": "default-dns", "server": "1.1.1.1"},
    {"type": "hosts", "tag": "windows-host",
     "predefined": {"host.docker.internal": ["172.20.192.1"]}}
  ],
  "rules": [{"domain": ["host.docker.internal"], "server": "windows-host"}],
  "final": "default-dns"
}
```

All other names still go to SINGBOX_DNS_SERVER (`final`). If the
Windows host address is unknown, the hosts server and rule are left
out, and `host.docker.internal` does not resolve.

`windows-host` survives only as an internal label: the tag of the
hosts DNS server and the `@windows-host` allowlist keyword. Agents
never use it as a name.

### Access control

Resolving `host.docker.internal` grants nothing. Access is decided
only by the IP allowlist, and the port is required:

```
# baseline-allowlist/allowed_ips.txt (all agents)
@windows-host:8080
```

The keyword is replaced with the same address, so the name and the
rule always agree. Other Windows host ports stay blocked. The rule
can also go into one agent's project allowlist instead of the
baseline.

### When the address changes

Restart the gateway (stop-gateway.sh, then start-gateway.py). It
detects the new address and updates both the `host.docker.internal`
DNS answer and the `@windows-host` rules. Agent configuration does not
change. The gateway answers with a TTL of 600 seconds, so an agent
that caches DNS can keep the old address for up to 10 minutes;
restart it if it keeps using the old address.
