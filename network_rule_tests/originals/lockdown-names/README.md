# Agent Sandbox

This stack runs AI agents (Pi) in sandboxed containers. An egress gateway controls all network traffic.

By default, the agent container has no internet access. The egress gateway must run to give the agent filtered network connectivity. You set the rules with allowlist files.

## Prerequisites

You must install these on the host:

- WSL2 (Ubuntu)
- Podman (rootless)

The containers include all other dependencies. No other software is necessary on the host.

Both the agent and the gateway run rootless under the same user. No sudo is required at any step.

## Build

Build the images in this order.

### Step 1: Build boringtun

boringtun is a userspace WireGuard client. Both the agent and gateway containers use it to create a network tunnel.

```bash
cd ~/agent-sandbox/image-build/boringtun-cli
./build.sh
```

This command compiles boringtun from source. It puts the binary at `image-build/pi/packages/boringtun-cli` and `image-build/egress/packages/boringtun-cli`.

### Step 2: Build the agent image

```bash
cd ~/agent-sandbox/image-build/pi
./build.sh
```

### Step 3: Get the sing-box package

Download the sing-box `.deb` package for linux-amd64. Put it at:

```
image-build/egress/packages/sing-box_1.14.4_linux_amd64.deb
```

### Step 4: Build the gateway image

```bash
cd ~/agent-sandbox/image-build/egress
./build.sh
```

This script also creates the gateway WireGuard key. It writes the key to `egress/wireguard/keys/` (`gateway.key` and `gateway.pub`). The key is not stored in the image.

If the key already exists, the script reuses it. The gateway keeps the same key when you rebuild the image.

To generate a new gateway key, delete the old key. Then run `build.sh` again.

```bash
rm ~/agent-sandbox/egress/wireguard/keys/gateway.key ~/agent-sandbox/egress/wireguard/keys/gateway.pub
cd ~/agent-sandbox/image-build/egress
./build.sh
```

**WARNING:** A new gateway key breaks the WireGuard connection of agent containers that are running. Restart the gateway. Then restart each agent so that it gets the new key.

## How to start

You can start the gateway and the agent in any order. The gateway can run before any agent is registered. Agents connect to it when they start.

### Start the gateway

Run the gateway script.

```bash
~/agent-sandbox/egress/gateway/start-gateway.py
```

The script reads `paths.env` itself. You do not need to source it first.

The gateway starts and waits for agents to connect.

### Start the agent

Open another terminal. Go to your project directory. Run the start script.

```bash
cd ~/myproject
~/agent-sandbox/pi-podman-start.py
```

The script creates an isolated network for this agent, connects the gateway to it, and registers the WireGuard peer. The agent connects to the gateway through the tunnel and gains filtered network access.

Each agent runs on its own isolated network. The gateway joins all agent networks. Agents cannot reach each other.

### How to pass arguments to Pi

Add `--` before the Pi arguments.

```bash
~/agent-sandbox/pi-podman-start.py -- --resume
```

### How to enable IPv6

Use the `--ipv6` flag. IPv6 traffic goes through the tunnel and the same rules apply.

```bash
~/agent-sandbox/pi-podman-start.py --ipv6
```

By default, IPv6 is disabled inside the agent container. The agent cannot use IPv6 to bypass the gateway.

### How to bypass the gateway

Use the `--no-egress` flag. The agent gets unrestricted internet access.

```bash
~/agent-sandbox/pi-podman-start.py --no-egress
```

With `--no-egress`, the agent does not get the special host addresses of podman. The names `host.docker.internal` and `host.containers.internal` do not resolve.

### How to reach the Windows host

The agent uses the name `host.docker.internal` for the Windows host. The gateway answers this name with the current address of the Windows host.

For example, Pi reaches a local LLM inference engine on port 8080 of the Windows host with this URL:

```
http://host.docker.internal:8080/v1
```

The gateway permits only the Windows host ports in the IP allowlist. The baseline allowlist contains `@windows-host:8080`. To permit another port, add a line, for example `@windows-host:11434`.

The gateway finds the address of the Windows host when it starts. In WSL2 NAT mode, the address can change after a restart of WSL or Windows. After a restart, stop and start the gateway. To set a fixed address, set `WINDOWS_HOST_IP` in `paths.env`.

The agent container starts without a podman-written `/etc/hosts` file (`--no-hosts`). Podman would map `host.docker.internal` to the WSL VM, not to the Windows host.

If the inference engine rejects requests with HTTP 403 for an unknown host name, add `host.docker.internal` to the allowed host names of the inference engine.

### How to stop the gateway

```bash
~/agent-sandbox/egress/gateway/stop-gateway.sh
```

The gateway stays active between agent sessions. You do not need to restart it to add a new agent. The gateway detects new agents automatically.

### How to add agents while the gateway runs

Start a new agent in another terminal. The gateway detects it within 2 seconds.

```bash
cd ~/another-project
~/agent-sandbox/pi-podman-start.py
```

The start script creates a new isolated network, connects the gateway to it, and registers the WireGuard peer. The gateway adds the peer and applies the new agent's rules. No restart is necessary.

### How to change the DNS upstream

The gateway resolves all DNS queries. By default, it forwards them to Cloudflare (tls://1.1.1.1).

To use the host's DNS resolver (for example, for VPN domains), edit `paths.env`:

```
SINGBOX_DNS_SERVER="udp://10.88.0.1:53"
```

Set the address to the host's resolver IP as seen from the gateway container (typically the podman bridge gateway IP). Restart the gateway after this change.

## Network policies

The gateway uses allowlist files to control network access. Each agent gets its own set of rules.

### Baseline allowlist

These rules apply to all agents. Edit these files:

```
egress/sing-box/baseline-allowlist/allowed_domains.txt
egress/sing-box/baseline-allowlist/allowed_ips.txt
```

### Project allowlist

These rules apply to one agent only. The start script creates these files automatically.

```
egress/sing-box/project-allowlist/<agent-id>/allowed_domains.txt
egress/sing-box/project-allowlist/<agent-id>/allowed_ips.txt
```

The effective policy is the union of the baseline and the project allowlists.

### Agent isolation

An agent cannot connect to another agent. Each agent runs on its own isolated podman network. There is no route between agent networks. This isolation is structural and cannot be overridden by allowlist entries.

For example, `10.0.0.0/8:80,443` in an allowlist includes the agent tunnel addresses (`10.100.0.0/24`). The gateway still blocks connections from one agent to another agent.

### IPv6 enforcement

By default, IPv6 is disabled inside agent containers. The agent cannot use IPv6 to bypass the gateway.

When you start an agent with `--ipv6`, IPv6 traffic goes through the WireGuard tunnel. The gateway applies the same rules to IPv6 as to IPv4:

- Domain traffic (identified by SNI): checked against the domain allowlist.
- Direct IPv6 address traffic: checked against the IP allowlist.
- Unmatched traffic: rejected.

### Domain allowlist format

Put one entry on each line in `allowed_domains.txt`.

```
example.com:443               # Exact domain, one port
*.example.com:443             # All subdomains, one port
example.com:9000-9005         # Exact domain, port range
example.com:80,443            # Exact domain, two ports
```

You must specify the ports. The gateway permits only the ports that you specify. An entry without ports (for example `example.com`) permits nothing: the gateway ignores it and writes a warning to its log. IP entries use the same rule.

A wildcard entry (`*.example.com`) does not include the domain itself (`example.com`). Add a separate entry for it.

The gateway identifies the domain from the TLS SNI (HTTPS) or the HTTP Host header. A connection without a domain name, for example a raw TCP connection, must match the IP allowlist.

### IP allowlist format

Put one entry on each line in `allowed_ips.txt`.

```
192.168.1.1:443               # One IP, one port
10.0.0.0/8:80,443             # CIDR range, two ports
10.0.0.0/8:80-443             # CIDR range, port range
[2001:db8::1]:443             # IPv6 address, one port
[2001:db8::/32]:443           # IPv6 CIDR range, one port
@windows-host:8080            # Windows host, one port
```

You must specify the ports. An entry without ports (for example `192.168.1.1` or `2001:db8::1`) permits nothing.

The IP rules apply to TCP and UDP.

`@windows-host` is the address of the Windows host. The gateway finds this address when it starts. See "How to reach the Windows host".

### How to test the network rules

The `network_rule_tests/` folder contains automated tests for the allowlists. See `network_rule_tests/network_tests.md` for details.

```bash
cd ~/agent-sandbox/network_rule_tests
python3 run_network_tests.py
```

### Live updates

You can change the allowlist files while the gateway runs. The controller detects changes automatically. New rules take effect within one second. You do not need to restart the gateway.

The controller writes a merged view to `egress/sing-box/merged/<agent-id>/`. Use these files for inspection only. Do not edit them.

## File layout

```
~/agent-sandbox/
├── pi-podman-start.py          # Start the agent container
├── pi-podman-start.sh          # Old shell version (not maintained)
├── paths.env                   # Shared configuration
├── egress/
│   ├── gateway/                # Used by sing-box and WireGuard
│   │   ├── start-gateway.py    # Start the gateway container
│   │   ├── stop-gateway.sh     # Stop the gateway container
│   │   ├── agents.json         # Agent registry (generated)
│   │   ├── logs/               # Gateway logs (boringtun.log)
│   │   └── scripts/            # controller.py, entrypoint.sh
│   ├── sing-box/               # Used by sing-box only
│   │   ├── baseline-allowlist/ # Shared rules (edit these)
│   │   ├── project-allowlist/  # Per-agent rules (edit these)
│   │   ├── merged/             # Combined output (read only)
│   │   ├── runtime/            # sing-box config and rule set (generated)
│   │   └── scripts/            # merge-allowlists.py
│   └── wireguard/              # Used by WireGuard only
│       ├── keys/               # Gateway and agent keys, agent configs (generated, secret)
│       └── scripts/            # wg-keygen.sh
└── image-build/
    ├── egress/                 # Gateway image files
    ├── pi/                     # Agent image files
    └── boringtun-cli/          # boringtun build files
```

The gateway image puts the scripts from all three `scripts/` folders in one folder, `/opt/gateway/scripts/`. `image-build/egress/build.sh` copies them. Rebuild the gateway image after you change any of these scripts.

## Troubleshooting

### The gateway does not start

Show the container logs:

```bash
podman logs egress-gateway
```

### The agent has no network access

1. Make sure the gateway runs: `podman ps`
2. Check that the gateway joined the agent's network: `podman inspect egress-gateway --format '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}'`
3. Show the tunnel status: `podman exec egress-gateway wg show`

### A domain is blocked

1. Check the merged allowlist: `cat egress/sing-box/merged/<agent-id>/allowed_domains.txt`
2. Add the domain to the project allowlist.
3. Wait one second for the change to take effect.

### An allowlist change does not apply

1. Show the gateway logs: `podman logs -f egress-gateway`
2. Check the rule-set files: `ls -la egress/sing-box/runtime/rules/`

### Show the nftables rules

```bash
podman exec egress-gateway nft list ruleset
```

### Show the sing-box config

```bash
cat ~/agent-sandbox/egress/sing-box/runtime/config.json | python3 -m json.tool
```
