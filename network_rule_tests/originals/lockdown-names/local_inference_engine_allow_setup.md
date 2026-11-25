# Local inference engine: allow agents to reach the Windows host

Goal: Pi agents in their sandbox containers must reach the LLM inference engine that runs on the Windows host on HTTP port 8080. Everything else on the Windows host stays blocked.

Status: configured and tested on 2026-11-10. Agents reach the engine at `http://host.docker.internal:8080/v1` (the gateway answers the name with the Windows host address); other Windows host ports are blocked.

End state:
- Name: `host.docker.internal` (a common existing name; no invented name).
- Allowlist: `@windows-host:8080` in the baseline IP allowlist. Ports are required.
- Agent container: `--no-hosts`, so podman's own `host.docker.internal → 169.254.1.2` (the WSL VM) is never written. With `--no-egress`, the container uses `pasta:--map-guest-addr,none,--no-map-gw`.

## Findings

| Item | Value | How it was found |
|---|---|---|
| Inference engine | A Python process listens on `0.0.0.0:8080` (all interfaces) | `Get-NetTCPConnection -LocalPort 8080` on Windows |
| WSL networking mode | `nat` | `wslinfo --networking-mode` |
| Windows host address, seen from WSL | `172.20.192.1` (WSL default gateway, adapter `vEthernet (WSL (Hyper-V firewall))`) | `ip route show default` |
| Windows Firewall | Inbound rules allow Python on the Private and Public profiles. The Hyper-V firewall for WSL has DefaultInboundAction "Block", but the request from WSL to the host succeeds | `Get-NetFirewallRule`, `Get-NetFirewallHyperVVMSetting` |
| From WSL | `http://172.20.192.1:8080/v1/models` returns 200 | curl |
| From a container on the podman network | `172.20.192.1:8080` returns 200 | curl in a container |
| `host.containers.internal` (`169.254.1.2`) | Not reachable on 8080. That address is the WSL VM itself (pasta), not the Windows host | curl in a container |
| Pi configuration | `pi/agent/models.json` already uses `baseUrl = http://172.20.192.1:8080/v1` | file read |
| Before the change | An agent connection to `172.20.192.1:8080` was rejected by the gateway (default deny) | probe from an agent |

## Network path

```
Pi agent container
   │  WireGuard tunnel (wg0)
   ▼
egress gateway: sing-box checks the allowlist
   │  podman network (10.88.0.0/16) → pasta → WSL VM
   ▼
WSL default gateway 172.20.192.1 = Windows host
   ▼
inference engine on 0.0.0.0:8080
```

The gateway reaches the Windows host the same way as any internet address. No extra podman network, port forward or Windows proxy is needed. Only the allowlist blocked the traffic.

## Plan

1. Allow only port 8080 on the Windows host, not the whole host. Other Windows services (for example SMB, RDP, other development servers) stay blocked.
2. Put the rule in the baseline allowlist, so every agent can use the inference engine.
3. Do not write the address `172.20.192.1` into the allowlist. In NAT mode, WSL can give the Windows host a new address after a WSL or Windows restart. Instead, use a keyword, `@windows-host`, that the gateway replaces with the current address when it starts.
4. Detect the address in `start-gateway.py` from the WSL default gateway. Let the user override it in `paths.env` with `WINDOWS_HOST_IP`.
5. Test from an agent: port 8080 allowed, other ports denied, Pi lists the models. Run the network rule tests to check that nothing else changed.

## Configuration

Originals of the changed files are in `network_rule_tests/originals/inference-engine/`.

### Allowlist entry

`egress/sing-box/baseline-allowlist/allowed_ips.txt`:

```
# Local LLM inference engine on the Windows host.
@windows-host:8080
```

`@windows-host` works with the usual port formats, for example `@windows-host:8080,8081` or `@windows-host:8000-8100`. To allow it for one agent only, put the line in `egress/sing-box/project-allowlist/<agent-id>/allowed_ips.txt` instead of the baseline.

### Code changes

- **`egress/gateway/start-gateway.py`**
  - New function `detect_windows_host()`. It uses `WINDOWS_HOST_IP` from `paths.env` if set; otherwise the WSL default gateway (`ip -4 route show default`).
  - Passes the address to the container as `WINDOWS_HOST_IP`.
  - Prints the address at start: `Windows host for @windows-host allowlist entries: 172.20.192.1`. If it cannot find one, it prints a warning.
- **`egress/gateway/scripts/controller.py`**
  - Reads `WINDOWS_HOST_IP`.
  - In the IP allowlists, a line that starts with `@windows-host` gets that keyword replaced with the address. If the address is unknown, the line is skipped with a warning; the gateway does not fail.
- **`paths.env`**
  - New commented setting `WINDOWS_HOST_IP`, with an explanation of `@windows-host`.

The egress image was rebuilt and the gateway restarted, because `controller.py` is baked into the image.

### Generated rule

For each agent, the gateway now writes a rule like this to `egress/sing-box/runtime/rules/agent-allow.json`:

```json
{"source_ip_cidr": ["10.100.0.2/32"], "ip_cidr": ["172.20.192.1/32"], "port": [8080]}
```

## Name resolution: `host.docker.internal`

### Final design

The agent reaches the Windows host by the name `host.docker.internal`. The gateway's DNS answers it with the detected Windows host address. Pi's `models.json` uses `http://host.docker.internal:8080/v1`.

Why this name and not `windows-host`:
- It is the name containers commonly use for "the host", so no new name is invented.
- The inference engine (Strata) already accepts it in the HTTP Host header. Strata refuses unknown Host names with HTTP 403 as protection against DNS rebinding, and it refused `windows-host`.

Why the agent container needs `--no-hosts`:
- Without it, podman writes `169.254.1.2 host.containers.internal host.docker.internal` into `/etc/hosts`. `169.254.1.2` is the WSL VM, not the Windows host, and `/etc/hosts` is read before DNS, so the gateway's answer would never be used.
- With `--no-hosts`, `agent-wg-up` writes a loopback-only `/etc/hosts` (`localhost`, `ip6-localhost`). Every other name comes from the gateway.

`--map-guest-addr,none` and `--no-map-gw` are pasta options. They cannot be combined with the agent's bridge network (`agent-net-N`); podman refuses with "selected mode pasta conflicts with bridge". So they apply only with `--no-egress`, where the container uses the pasta network. There they stop the container from reaching the WSL VM through `169.254.1.2` and the pasta gateway.

Changes (originals in `network_rule_tests/originals/host-docker-internal/`):
- `pi-podman-start.py`: `--no-hosts` on every agent container; `--network pasta:--map-guest-addr,none,--no-map-gw` with `--no-egress`.
- `image-build/pi/agent-wg-up.sh`: writes the loopback-only `/etc/hosts`. The Pi image was rebuilt.
- `controller.py`: the gateway's DNS name is `host.docker.internal`. `windows-host` remains only as an internal label (the DNS server tag and the `@windows-host` allowlist keyword).
- `pi/agent/models.json`: `baseUrl` is `http://host.docker.internal:8080/v1`.

Test results (2026-11-10, engine running):

| Test | Result |
|---|---|
| `/etc/hosts` in the agent | Loopback names only, no `host.docker.internal` |
| `host.docker.internal` resolves | `172.20.192.1` (Windows host), not `169.254.1.2` |
| `localhost` resolves | `127.0.0.1` |
| `GET http://host.docker.internal:8080/v1/models`, as Pi sends it | HTTP 200, model `qwen3.8-flash-next-iq3_s` |
| Windows host ports 8081, 445, 3389, 22 | Denied |
| `pi --list-models` | Lists the model from both providers |
| `--no-egress`: `/etc/hosts`, `host.docker.internal`, `169.254.1.2:8080` | No file, name does not resolve, connection times out |
| `--no-egress`: internet (`github.com:443`) | Works |
| Full network rule tests | 14 of 14 files, 80 of 80 checks |

Note: with `--no-egress`, the Windows host is still reachable at its address (`172.20.192.1:8080` connected). The container's default route goes to the Windows host through pasta, and pasta has no filter. `--no-egress` means "no gateway", so this is expected.

### Earlier step: `windows-host` (replaced)

Added on 2026-11-10 so that agent configuration never contains the Windows host address. Replaced the same day by `host.docker.internal` (see above).

- **`controller.py`:** when `WINDOWS_HOST_IP` is known, the sing-box config gets a second DNS server of type `hosts` with `windows-host → <address>`, and a DNS rule that sends the name `windows-host` to it. All other names still go to `SINGBOX_DNS_SERVER`. The gateway already answers every agent DNS query (`hijack-dns`), so agents need no change.
- **`pi/agent/models.json`:** both providers now use `http://windows-host:8080/v1` instead of `http://172.20.192.1:8080/v1`.
- **Access is unchanged:** a name lookup grants nothing. The connection still goes to the address, and the `@windows-host:8080` IP rule decides.
- Originals: `network_rule_tests/originals/inference-engine/models.json` and `controller.py.before-dns-hosts`.
- Details and a diagram: `architecture.md`, section 13.

Test from an agent (2026-11-10):

| Test | Result |
|---|---|
| `windows-host` resolves in the agent | `172.20.192.1` (gateway log: `dns: exchanged A windows-host. 600 IN A 172.20.192.1`) |
| Other names, for example `github.com` | Still resolved by the upstream DNS server |
| sing-box config check | Passes (`sing-box check` on 1.14.4) |
| `pi --list-models` | Lists the model from both providers |
| `http://windows-host:8080/v1/models` | Not confirmed: the inference engine had stopped on Windows (nothing listened on port 8080, and WSL itself could not connect). The gateway allowed the connection and timed out reaching the host. Repeat the test when the engine runs |
| `windows-host:8081`, `windows-host:445` | Denied |

## Test results

Agent started with `pi-podman-start.py`:

| Test | Result |
|---|---|
| `GET http://172.20.192.1:8080/v1/models` | 200, model `qwen3.8-flash-next-iq3_s` |
| TCP `172.20.192.1:8081` | Denied |
| TCP `172.20.192.1:22` | Denied |
| `pi --list-models` | Lists `Qwen3.8-Flash-Next-UD-IQ4_XS` for both providers |
| Network rule tests (`network_rule_tests/run_network_tests.py`) | 13 of 13 files pass |

## Operation

- **After a WSL or Windows restart:** run `egress/gateway/start-gateway.py` again (after `stop-gateway.sh`). It detects the current address. Check the line `Windows host for @windows-host allowlist entries: ...` in its output.
- **Pi uses the name `host.docker.internal`** (`baseUrl = http://host.docker.internal:8080/v1` in `pi/agent/models.json`). The gateway answers this name with the detected address, so `models.json` does not change when the address changes. See "Name resolution" above.
- **Ports are required in the allowlist.** `@windows-host` without a port allows nothing.
- **To fix the address:** set `WINDOWS_HOST_IP="..."` in `paths.env`. The gateway then uses it instead of detecting it.
- **To remove access:** delete the `@windows-host:8080` line. The change takes effect in about one second. No restart is needed.

## Security notes

- Only port 8080 on the Windows host is allowed. All other Windows host ports are still blocked.
- The inference engine listens on all interfaces (`0.0.0.0`). That makes it reachable from your LAN too, not only from WSL. This is outside the sandbox, but consider binding it to the WSL adapter address (`172.20.192.1`) or adding a Windows Firewall rule that allows port 8080 only from the WSL subnet (`172.20.192.0/20`).
- The inference engine has no authentication. Any agent can use it. That is the intended setup here.
- Plain HTTP between the agent and the host is not encrypted after the gateway. The traffic does not leave the computer.

## Open points

1. ~~Pi's `baseUrl` uses a fixed address.~~ Done: the gateway answers the DNS name `host.docker.internal` (see "Name resolution"). WSL mirrored networking was not used: it makes the Windows host `127.0.0.1` for WSL, but not for the containers.
2. **Hostname rule instead of IP rule.** The inference engine speaks plain HTTP, so the gateway could match it by Host header (for example `host.docker.internal:8080` in the domain allowlist). An IP rule is simpler and works for any protocol, so it was chosen.
3. ~~Test coverage.~~ Done: `network_rule_tests/agent_windows-host_test.py`. It needs the inference engine to run; it fails if the engine is stopped.

## Side effects during setup

- A probe started an agent from `~/agent-sandbox` by mistake (agent ID `--home-user-agent-sandbox--`, address `10.100.0.5`, network `agent-net-5`). It was removed: registry entry, keys, allowlist folders, empty session folder and network.
- My first cleanup script rewrote `agents.json` by writing a new file and renaming it over the old one. `start-gateway.py` mounts `agents.json` as a single file, so the container kept seeing the old file and the gateway kept the removed agent's WireGuard peer. Restarting the gateway fixed it. `pi-podman-start.py` is not affected: it rewrites the file in place. To remove this trap, mount the `egress/gateway/` folder instead of the single file.
- A temporary test agent (`/tmp/inf-agent`) was used for the probes and removed afterwards.
