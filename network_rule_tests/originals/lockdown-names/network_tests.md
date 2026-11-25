# Network allowlist tests

These tests check that the egress gateway allows only what the allowlists permit. All tests start the agent with `pi-podman-start.py` (the `.sh` script is not used).

Result (2026-11-10): all 14 test files pass, 80 checks in total, plus 13 offline checks in `unit_domain_ports.py`. The two ICMP checks are skipped (see "Limits"). `agent_windows-host_test.py` needs the inference engine running on the Windows host.

Allowlist rule under test: every entry must name its ports. An entry without ports allows nothing.

## How to run

```bash
cd ~/agent-sandbox/network_rule_tests
python3 run_network_tests.py                         # all tests
python3 run_network_tests.py agent_ipv4_single-port_test.py   # one test
python3 run_network_tests.py --keep                  # keep the test servers and allowlist afterwards
```

The runner exits with code 0 only if every test passes. `last_run.log` holds the output of the last full run.

## Test setup

```
agent container (this folder = /workspace)
   │  WireGuard tunnel
   ▼
egress gateway (sing-box applies the allowlist)
   │  nrt-remote-net (10.89.77.0/24, fd00:6e72:7400::/64)
   ▼
remote container nrt-remote: 10.89.77.10, fd00:6e72:7400::10
                              10.89.77.11, fd00:6e72:7400::11 (listed without ports)
   remote_server_tcp.py, remote_server_udp.py, remote_server_https.py, remote_server_http.py
```

The second address pair is added with `ip addr add` (the container gets `NET_ADMIN`). The extra IPv6 address is marked deprecated (`preferred_lft 0`), so UDP replies keep coming from `fd00:6e72:7400::10`.

`agent_windows-host_test.py` does not use the remote container. It calls the real inference engine on the Windows host through `host.docker.internal`.

The runner (`run_network_tests.py`) does the following:

1. Starts the gateway if it is not running.
2. Creates the dual-stack podman network `nrt-remote-net` and starts the `nrt-remote` container. The container runs the `remote_server_*.py` scripts from this folder. The gateway joins `nrt-remote-net`, so the remote container acts as an internet server with an IPv4 and an IPv6 address.
3. Starts the agent once with `pi-podman-start.py --ipv6`, so it is registered.
4. Copies `allowlist/allowed_ips.txt` and `allowlist/allowed_domains.txt` into the agent's project allowlist. It waits until the gateway's rule set contains the new rules.
5. Runs each `agent_*_test.py` inside the agent with `pi-podman-start.py --ipv6 --exec -- python3 /workspace/<test>`.
6. Clears the agent's project allowlist, removes the remote container and disconnects the gateway from `nrt-remote-net`.

### Why the servers do not run on the WSL host

The first plan was to run the servers on the WSL host. This did not work:

- The gateway reaches the host only at `169.254.1.2` (`host.containers.internal`, provided by pasta). This address has no IPv6 equivalent.
- The WSL host has no global IPv6 address, so IPv6 tests cannot reach it.

A separate container on a dual-stack podman network gives one test target for both IPv4 and IPv6.

### How results are judged

- A check is "allowed" only if the client receives the server's reply (`tcp-ok`, `udp-ok`, `https-ok`).
- A successful TCP connect alone does not count. sing-box accepts every TCP connection first, then closes it if no rule permits it (see `pi-podman-start_fix.md`, "Open issue").
- Domain tests connect to the remote server's IPv4 address and send the domain name as the TLS SNI or HTTP Host header. This is what a real client sends after a DNS lookup. The gateway matches domains by this name, so no DNS entry is needed for the `.nrt.test` names.

## Test allowlist

`allowlist/allowed_ips.txt`:

```
10.89.77.10:9101
10.89.77.10:9110-9112
10.89.77.10:9120,9122,9124
[fd00:6e72:7400::10]:9201
[fd00:6e72:7400::10]:9210-9212
[fd00:6e72:7400::10]:9220,9222
10.89.77.11
[fd00:6e72:7400::11]
```

`allowlist/allowed_domains.txt`:

```
noport.nrt.test
*.noport-wild.nrt.test
single.nrt.test:9443
*.wild.nrt.test:9443
range.nrt.test:9450-9452
multi.nrt.test:9460,9462
http.nrt.test:9463
```

## Test files

| File | What it checks | Checks |
|---|---|---|
| `agent_ipv4_single-port_test.py` | `10.89.77.10:9101`: TCP and UDP on 9101 allowed; 9102, 9103 denied | 5 |
| `agent_ipv4_range-port_test.py` | `:9110-9112`: both ends and the middle allowed; 9109 and 9113 denied; UDP in and out of range | 7 |
| `agent_ipv4_multi-port_test.py` | `:9120,9122,9124`: listed ports allowed; gaps 9121, 9123 denied | 5 |
| `agent_ipv6_single-port_test.py` | `[fd00:6e72:7400::10]:9201`: TCP and UDP allowed; 9202 denied | 4 |
| `agent_ipv6_range-port_test.py` | `:9210-9212`: range allowed; 9209 and 9213 denied | 5 |
| `agent_ipv6_multi-port_test.py` | `:9220,9222`: listed ports allowed; 9221 denied | 3 |
| `agent_no-port-deny_test.py` | Entries without ports allow nothing: `noport.nrt.test`, `*.noport-wild.nrt.test`, `10.89.77.11`, `[fd00:6e72:7400::11]` are denied on every tested port. The same servers work where a port is listed (control) | 9 |
| `agent_windows-host_test.py` | `/etc/hosts` has no podman host entry (`--no-hosts`); `host.docker.internal` resolves through the gateway to the Windows host; `localhost` still resolves; a real `GET http://host.docker.internal:8080/v1/models` returns the model; Windows host ports 8081, 445, 3389, 22 are denied | 8 |
| `agent_domain_single-port_test.py` | `single.nrt.test:9443` allowed; wrong port, other domain and subdomain denied; `*.wild.nrt.test` allows `a.wild.nrt.test` but not `wild.nrt.test` | 6 |
| `agent_domain_range-port_test.py` | `range.nrt.test:9450-9452`: range allowed; 9449 and 9453 denied; other domain denied | 6 |
| `agent_domain_multi-port_test.py` | `multi.nrt.test:9460,9462`: listed ports allowed; 9461 denied; plain HTTP with Host header allowed and denied | 5 |
| `agent_default-deny_test.py` | Everything unlisted is denied: unlisted ports, unlisted domains, the WSL host, the other agent, the gateway, the podman host network, example.com, 1.1.1.1. github.com (baseline allowlist) works as a control | 12 |
| `agent_ipv6_disabled_test.py` | Agent started without `--ipv6`: an allowlisted IPv6 address is not reachable; IPv4 still works | 2 |
| `agent_live-update_test.py` | A rule added while the agent runs takes effect, and removing it blocks the port again, without a restart. Each step must happen within 8 seconds | 3 |

### Other files

| File | Purpose |
|---|---|
| `remote_server_tcp.py` | TCP server; replies `tcp-ok <port>` |
| `remote_server_udp.py` | UDP server; replies `udp-ok <port>` |
| `remote_server_https.py` | HTTPS server with a self-signed certificate; replies `https-ok <port> sni=<name>` |
| `remote_server_http.py` | Plain HTTP server; replies `https-ok <port> host=<Host>` |
| `nrt_common.py` | Shared client checks (`tcp`, `udp`, `https`, `http`) and result output |
| `run_network_tests.py` | Test runner (see "Test setup") |
| `unit_domain_ports.py` | Offline check of the allowlist parsing in `controller.py`: ports for domains and IPs, entries without ports allow nothing, `@windows-host`, every generated rule has a port. Needs no containers |
| `diag_agent_probe.py` | Diagnostic: TCP probe to `host:port` arguments from inside the agent |
| `diag_udp6.sh` | Diagnostic: IPv6 UDP to the remote server right after agent start |
| `originals/` | Copies of changed files before each round of changes (`inference-engine/`, `explicit-ports/`, `host-docker-internal/`) |
| `last_run.log` | Output of the last full run |

## Changes to existing files

Copies of the original files are in `originals/`.

### `pi-podman-start.py`

- New option `--exec`: runs the arguments after `--` as a command instead of Pi. The tests use it to run Python scripts inside the agent. The command runs as the host user, the same as Pi.
- `podman run` uses `-t` only when standard input is a terminal. Before this change, the script failed when it ran without a terminal, for example from the test runner.
- When an agent registers again, for example after you switch `--ipv6` on or off, it keeps its IPv4 address. Before this change, it could get a new address and a new agent network.

### `egress/gateway/scripts/controller.py` (was `egress/sing-box/scripts/controller.py`)

- **Ports for domains.** Domain entries now accept ports: `example.com:8443`, `example.com:9000-9005`, `example.com:8443,9443`. Before this change, every domain was limited to ports 80 and 443, and a port in the entry made it invalid. The gateway now writes one rule for each group of domains with the same ports.
- **Ports are required (2026-11-10).** An entry without ports, domain or IP, allows nothing. The controller skips it and logs a warning. Every generated rule has a port condition. Before this change, an entry without ports allowed all ports. The baseline domains got `:443`.
- **IP entries add up.** Several lines for the same IP address now add their ports together. Before this change, the last line replaced the earlier ones.
- **Live updates now take effect (bug fix).** The controller wrote the rule set to a new file and renamed it over the old one. sing-box never loaded a change made this way, so new agents and allowlist changes had no effect until the gateway restarted. The controller now rewrites the file in place, and changes take effect in about one second. Found by `agent_live-update_test.py`.
  - How sing-box watches: with inotify, not polling. It has one watch on the `rules/` directory, and the event mask includes the rename events. So the watch itself does see the rename. Why sing-box 1.14.4 ignores it was not confirmed; most likely it reloads only on write events for the file. The fix (in-place write) was measured to work.

### `README.md`

- Describes the domain port format and how to run these tests.

The egress image must be rebuilt after the `controller.py` changes. This was done for the test runs.

## Problems found while testing

In order of discovery:

1. **Servers on the WSL host were not reachable.** The gateway reaches the host only at `169.254.1.2`, and there is no IPv6 path. Fix: run the servers in a separate dual-stack container (see "Test setup").
2. **HTTPS replies looked empty (test bug).** The client read only the first part of the reply, which contained the headers but not the body. Fix: read until the server closes the connection.
3. **Tests failed after `--ipv6` was switched off or on (test bug).** The agent registered with new addresses, and the tests ran before the gateway had loaded them. Fix: the runner waits until the rule set contains the agent's current addresses.
4. **sing-box did not load rule changes (gateway bug).** See "Live updates now take effect" above. This also explains the timing problems in item 3.
5. **IPv6 UDP got no reply (test bug).** The IPv6 server bound to `::`, which also took the IPv4 port from the IPv4 server. Replies came from the wrong socket. Fix: the IPv6 servers set `IPV6_V6ONLY`.
6. **IPv6 UDP got no reply again (test bug).** After the second address `fd00:6e72:7400::11` was added, the remote container sent UDP replies from it instead of `::10`, and the client dropped them. Fix: the extra address is marked deprecated (`preferred_lft 0`).
7. **The inference engine refused the name `windows-host` (HTTP 403).** Strata accepts only Host names it knows, as protection against DNS rebinding. Fix: the agents now use `host.docker.internal`, a name Strata already accepts.

## Limits

- **ICMP is not tested.** The agent runs as a normal user, and the kernel does not allow unprivileged ICMP sockets for that user. The ICMP checks are skipped.
- **The TCP connect is always accepted.** sing-box accepts every TCP connection before it checks the rules. No data passes for denied connections, but a program sees "connected" for a moment. The tests therefore require the server's reply.
- **Domain tests use IPv4 only.** Domain rules do not depend on the IP version.
- **Only TCP, UDP, TLS and HTTP are tested.** These can be set up with the Python standard library.
