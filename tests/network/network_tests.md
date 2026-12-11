# Network allowlist tests

These tests check that the egress gateway allows only what the allowlists permit. All tests start the sandbox with `agent_sandbox_start.py` (the `.sh` script is not used).

Result (2026-11-14, allowlists renamed to `.conf`, category files added): all 17 test files pass, 111 checks, plus 21 offline checks in `unit_domain_ports.py`.

Intermittent (2026-11-14): in one earlier run, the IPv6 tests that ran right after `sandbox_ipv6_disabled_test.py` failed. Their allowed connections timed out, and each passed when rerun. The next full run passed. Not yet explained.

Result (2026-11-10): all 16 test files pass, 96 checks in total, plus 13 offline checks in `unit_domain_ports.py`. The two ICMP checks are skipped (see "Limits"). `sandbox_wsl_host_test.py` needs the inference engine running on the WSL host (Windows).

Allowlist rule under test: every entry must name its ports. An entry without ports allows nothing.

## How to run

```bash
cd ~/agent-sandbox/tests/network
python3 run_network_tests.py                         # all tests, then 2 sandboxes at the same time
python3 run_network_tests.py sandbox_ipv4_single_port_test.py   # one test
python3 run_network_tests.py --multi                 # only the 2-sandbox check
python3 run_network_tests.py --keep                  # keep the test servers and test files afterwards
```

The runner exits with code 0 only if every test passes. `last_run.log` holds the output of the last full run.

A run leaves no files behind. Without `--keep`, the runner removes everything it created: the test project allowlists, the merged allowlists the gateway wrote for them, the project state folders `agent_sandbox_start.py` created (`project_mounts/<project-id>/`), the two multi-sandbox project folders and `__pycache__/` in this folder.

## Test setup

```
sandbox container (this folder = /work/network, the working folder)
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

`sandbox_wsl_host_test.py` does not use the remote container. It calls the real inference engine on the WSL host (Windows) through `<hostname>.local`.

`sandbox_container_host_test.py` uses two TCP servers that the runner starts on the container host itself (`remote_server_tcp.py 9301-9302`, listening on 0.0.0.0).

The runner passes the names and addresses the gateway uses (from the gateway container's environment) to these two tests as arguments.

The runner (`run_network_tests.py`) does the following:

1. Starts the gateway if it is not running.
2. Creates the dual-stack podman network `nrt-remote-net` and starts the `nrt-remote` container. The container runs the `remote_server_*.py` scripts from this folder. The gateway joins `nrt-remote-net`, so the remote container acts as an internet server with an IPv4 and an IPv6 address.
3. Copies `allowlist/allowed_ips.conf` and `allowlist/allowed_domains.conf` into the project allowlist of this folder.
4. Runs each `sandbox_*_test.py` in a new sandbox with `agent_sandbox_start.py --harness pi --ipv6 --exec "sleep 5 && exec python3 <test>"`. The 5 seconds give the gateway time to register the new sandbox.
5. Runs the multi-sandbox check (see below).
6. Removes the remote container, disconnects the gateway from `nrt-remote-net` and removes the test files (see "How to run").

### Two sandboxes at the same time

The multi-sandbox check starts two sandboxes together, from two project folders it creates in this folder (`multi_sandbox_a/`, `multi_sandbox_b/`). Each project has its own allowlist: `10.89.77.10:9101` for A and `10.89.77.10:9102` for B. Both sandboxes run `sandbox_multi_sandbox_probe.py` after both are registered with the gateway. Each sandbox checks that:

- the port in its own allowlist is allowed,
- the port in the other sandbox's allowlist is denied,
- it cannot reach the other sandbox at its tunnel address or its sandbox network address,
- `/opt/pi-agent/sessions` holds only its own project's sessions, and no other project's state folder is mounted,
- `HOME` is the host user's `$HOME` path, and it holds the marker file the runner put in this project's HOME (`project_mounts/<project-id>/home/nrt-home-marker-<name>`),
- `HOME` holds no other project's folder, and the other sandbox's marker file is nowhere in the container's filesystem (all of `/` is searched, except `/proc`, `/sys` and `/dev`).

Each sandbox counts as one entry in the summary (10 checks each).

### Two sandboxes of one project

`run_same_project()` starts two sandboxes from one project folder it creates (`same_project/`, allowlist `xl-allowed.nrt.test:9470/tcp`). Both run `sandbox_same_project_probe.py`. It checks that:

- the project has one slot in `egress/sing-box/runtime/project_slots.json` and one dnsmasq (`pNN.conf`), also while both sandboxes run,
- the second sandbox, which never looks the name up, can use the address the first sandbox's lookup returned (one set per project), but nothing outside the project's allowlist,
- after the gateway is stopped and started again (as after a crash), the project has the same slot (restored from the state file), its dnsmasq is back, and the first sandbox's DNS and connections work again,
- after the last sandbox stops, the slot is released and the dnsmasq stopped.

The dnsmasq checks are skipped with `--dns-filter builtin`.

### Application protocols

`sandbox_app_protocols_test.py` uses real clients against real servers, not
the Python test servers:

- **Servers**: the container `nrt-protocols` at 10.89.77.40 on
  `nrt-remote-net`, from the image `localhost/nrt-protocol-servers`
  (`protocol_servers/Containerfile`, Debian packages: openssh, vsftpd,
  dovecot, slapd, samba, mosquitto, postgresql, redis, tftpd-hpa, nghttp2,
  inetutils telnetd; aiosmtpd and aioquic from PyPI). The runner builds the
  image (cached after the first run) and starts the container. Usual ports;
  see the Containerfile. One self-signed certificate for every TLS server; the
  runner copies it to `.deps/proto-cert.pem` for the clients that verify it.
- **Clients**: the test project's image. The runner copies
  `protocol_clients/` to `image_build/project_layer/<project-id>/` and builds
  it on the pi image (skipped when up to date), so every test of the run
  starts in it. It adds ssh/sshpass, ldap-utils, smbclient,
  mosquitto-clients, postgresql-client, redis-tools, telnet and aioquic to
  the pi image's curl and openssl. The folder and the image are removed
  after the run (the TUI would list an image it cannot rebuild), so every run
  builds it again (about a minute).
- **Name checks**: `openssl s_client -servername unlisted-proto.nrt.test`
  (straight TLS, or `-starttls smtp|imap|pop3|ftp|ldap|postgres`) and an
  aioquic client send a name that is not in the allowlist to the listed
  address and port.

What the run found (also in `architecture.md`, "Limitations"):

| Case | Result |
|---|---|
| TLS from the first byte on FTPS 990, LDAPS 636, MQTTS 8883, QUIC 443 | name checked: unlisted name rejected |
| SMTPS 465, IMAPS 993, POP3S 995 | not name-checked: sing-box never sniffs ports 25, 465, 587, 110, 995, 143, 993 (hard-coded "server-first" list) |
| STARTTLS (FTP AUTH TLS, LDAP, PostgreSQL; SMTP/IMAP/POP3 also by port) | not name-checked: plain text when sing-box looks |
| HTTP/2 cleartext (h2c) | not name-checked: sing-box reads HTTP/1 Host only |
| TFTP | does not work: the server answers from another port, which is not part of the client's flow |
| QUIC to a port listed for TCP only | dropped (nftables) |

### Why the servers do not run on the container host

The first plan was to run the servers on the container host. This did not work:

- The gateway reaches the host only at `169.254.1.2` (`host.containers.internal`, provided by pasta). This address has no IPv6 equivalent.
- The container host has no global IPv6 address, so IPv6 tests cannot reach it.

A separate container on a dual-stack podman network gives one test target for both IPv4 and IPv6.

### How results are judged

- A check is "allowed" only if the client receives the server's reply (`tcp-ok`, `udp-ok`, `https-ok`).
- A successful TCP connect alone does not count. sing-box accepts every TCP connection first, then closes it if no rule permits it (see `agent_sandbox_start_fix.md`, "Open issue").
- Domain tests connect to the remote server's IPv4 address and send the domain name as the TLS SNI or HTTP Host header. This is what a real client sends after a DNS lookup. The gateway matches domains by this name, so no DNS entry is needed for the `.nrt.test` names.

## Test allowlist

`allowlist/allowed_ips.conf`:

```
10.89.77.10:9101/tcp,udp
10.89.77.10:9110-9112/tcp,udp
10.89.77.10:9120,9122,9124/tcp
[fd00:6e72:7400::10]:9201/tcp,udp
[fd00:6e72:7400::10]:9210-9212/tcp
[fd00:6e72:7400::10]:9220,9222/tcp
@container-host:9301/tcp
10.89.77.11
[fd00:6e72:7400::11]
```

`allowlist/allowed_domains.conf`:

```
noport.nrt.test
*.noport-wild.nrt.test
single.nrt.test:9443/tcp
*.wild.nrt.test:9443/tcp
range.nrt.test:9450-9452/tcp
multi.nrt.test:9460,9462/tcp
http.nrt.test:9463/tcp
```

## Test files

| File | What it checks | Checks |
|---|---|---|
| `sandbox_address_lifetime_test.py` | `life.nrt.test` and `life-b.nrt.test` (9113/tcp, one group, listed for this test only). The address's timeout is the DNS answer's TTL + 5 s (`builtin`; skipped with `dnsmasq`); a held connection keeps working after its address expires while a new connection is refused until the next lookup; removing `life-b` (same group) cuts the held connection | 7 (+2 runner checks) |
| `sandbox_ipv4_single_port_test.py` | `10.89.77.10:9101`: TCP and UDP on 9101 allowed; 9102, 9103 denied | 5 |
| `sandbox_ipv4_range_port_test.py` | `:9110-9112`: both ends and the middle allowed; 9109 and 9113 denied; UDP in and out of range | 7 |
| `sandbox_ipv4_multi_port_test.py` | `:9120,9122,9124`: listed ports allowed; gaps 9121, 9123 denied | 5 |
| `sandbox_ipv6_single_port_test.py` | `[fd00:6e72:7400::10]:9201`: TCP and UDP allowed; 9202 denied | 4 |
| `sandbox_ipv6_range_port_test.py` | `:9210-9212`: range allowed; 9209 and 9213 denied | 5 |
| `sandbox_ipv6_multi_port_test.py` | `:9220,9222`: listed ports allowed; 9221 denied | 3 |
| `sandbox_no_port_deny_test.py` | Entries without ports allow nothing: `noport.nrt.test`, `*.noport-wild.nrt.test`, `10.89.77.11`, `[fd00:6e72:7400::11]` are denied on every tested port. The same servers work where a port is listed (control) | 9 |
| `sandbox_wsl_host_test.py` | `/etc/hosts` holds only the loopback names and the sandbox's own hostname (`--no-hosts`); `<hostname>.local` resolves through the gateway to the WSL host (Windows); a real `GET http://<hostname>.local:8080/v1/models` returns the model (`@wsl-host:8080` in the baseline); WSL host ports 8081, 445, 3389, 22 are denied | 7 |
| `sandbox_container_host_test.py` | `host.containers.internal` and `host.docker.internal` resolve to the container host's stand-in address 198.18.0.2; `@container-host:9301` is allowed; 9302 and 22 are denied; the real address 169.254.1.2 does not work directly | 6 |
| `sandbox_tunnel_bypass_test.py` | All traffic goes through the tunnel: default route is wg0; sending out of eth0 to the internet or Windows is refused; the podman bridge has no DNS server (`--disable-dns`) and refuses connections; the gateway does not answer on the sandbox network; 169.254.1.2 is not reachable; the sandbox user cannot change routes or take wg0 down | 11 |
| `sandbox_domain_single_port_test.py` | `single.nrt.test:9443` allowed; wrong port, other domain and subdomain denied; `*.wild.nrt.test` allows `a.wild.nrt.test` but not `wild.nrt.test` | 6 |
| `sandbox_domain_range_port_test.py` | `range.nrt.test:9450-9452`: range allowed; 9449 and 9453 denied; other domain denied | 6 |
| `sandbox_domain_multi_port_test.py` | `multi.nrt.test:9460,9462`: listed ports allowed; 9461 denied; plain HTTP with Host header allowed and denied | 5 |
| `sandbox_default-deny_test.py` | Everything unlisted is denied: unlisted ports, unlisted domains, the container host, the other sandbox, the gateway, the podman host network, example.com, 1.1.1.1. github.com (baseline allowlist) works as a control | 12 |
| `sandbox_ipv6_disabled_test.py` | Sandbox started without `--ipv6`: an allowlisted IPv6 address is not reachable; IPv4 still works | 2 |
| `sandbox_live_update_test.py` | A rule added while the sandbox runs takes effect, and removing it blocks the port again, without a restart. Each step must happen within 8 seconds. A connection opened while the rule exists stops once the rule is removed (every packet is checked, not only the first) | 5 |
| `sandbox_category_files_test.py` | Category files and `allowed_domains.conf`, changed while the sandbox runs. The runner creates `allowed_domains.d/custom-test.conf` (`catfile.nrt.test:9443`) and `allowed_ips.d/custom-test.conf` (`10.89.77.10:9102`) in the project allowlist: both become allowed. Renaming them to `.conf.off` denies them, renaming back allows them again. A line `maintxt.nrt.test:9443` appended to `allowed_domains.conf` is allowed. Removing the files and restoring `allowed_domains.conf` denies all three. Each step must happen within 8 seconds | 15 |
| `sandbox_protocol_test.py` | The protocol in a rule: `/tcp`, `/udp`, `/tcp,udp`, for domain and IP rules; the other protocol on the same port is denied; a rule without a protocol allows nothing; HTTPS through a `/tcp` domain rule | 13 |
| `sandbox_app_protocols_test.py` | Application protocols with real clients and servers (see "Application protocols"): SSH, telnet, FTP (passive, AUTH TLS), FTPS, SMTP, SMTP STARTTLS, SMTPS, IMAP, IMAP STARTTLS, IMAPS, POP3, POP3S, LDAP, LDAP StartTLS, LDAPS, SMB, MQTT, MQTTS, PostgreSQL (TLS), Redis, HTTP/2 cleartext, TFTP, QUIC. Each works on its listed port; unlisted ports are dropped; TLS with a name not in the allowlist is rejected where sing-box can read it | 40 |
| `sandbox_multi_sandbox_probe.py` | Run by the multi-sandbox check in 2 sandboxes at once (see "Two sandboxes at the same time"); not run on its own | 6 per sandbox |

### Other files

| File | Purpose |
|---|---|
| `remote_server_tcp.py` | TCP server; replies `tcp-ok <port>` |
| `remote_server_udp.py` | UDP server; replies `udp-ok <port>` |
| `remote_server_https.py` | HTTPS server with a self-signed certificate; replies `https-ok <port> sni=<name>` |
| `remote_server_http.py` | Plain HTTP server; replies `https-ok <port> host=<Host>` |
| `nrt_common.py` | Shared client checks (`tcp`, `udp`, `https`, `http`) and result output |
| `run_network_tests.py` | Test runner (see "Test setup") |
| `unit_domain_ports.py` | Offline check of the allowlist parsing in `controller.py`: ports for domains and IPs, entries without ports allow nothing, `@wsl-host`, every generated rule has a port, category files (`allowed_*.d/*.conf` loaded; `.conf.off`, `.txt` and hidden files ignored). Needs no containers |
| `diag_sandbox_probe.py` | Diagnostic: TCP probe to `host:port` arguments from inside the sandbox |
| `bypass_egress_check.sh` | Manual check of `--bypass-egress` (no gateway): WSL services via `host.containers.internal` and via the default gateway, the Windows engine, the internet. Not part of `run_network_tests.py`. Result 2026-11-10: as designed (see `architecture.md`, section 10) |
| `diag_udp6.sh` | Diagnostic: IPv6 UDP to the remote server right after sandbox start |
| `originals/` | Copies of changed files before each round of changes (`inference-engine/`, `explicit-ports/`, `host-docker-internal/`, `lockdown-names/`) |
| `last_run.log` | Output of the last full run |

## Changes to existing files

Copies of the original files are in `originals/`.

### `agent_sandbox_start.py`

- New option `--exec "<command>"`: runs the command (one quoted string, run by `sh`) instead of Pi. The tests use it to run Python scripts inside the sandbox. The command runs as the host user, the same as Pi.
- `podman run` uses `-t` only when standard input is a terminal. Before this change, the script failed when it ran without a terminal, for example from the test runner.
- When a sandbox registers again, for example after you switch `--ipv6` on or off, it keeps its IPv4 address. Before this change, it could get a new address and a new sandbox network.

### `egress/gateway/scripts/controller.py` (was `egress/sing-box/scripts/controller.py`)

- **Ports for domains.** Domain entries now accept ports: `example.com:8443`, `example.com:9000-9005`, `example.com:8443,9443`. Before this change, every domain was limited to ports 80 and 443, and a port in the entry made it invalid. The gateway now writes one rule for each group of domains with the same ports.
- **Ports are required (2026-11-10).** An entry without ports, domain or IP, allows nothing. The controller skips it and logs a warning. Every generated rule has a port condition. Before this change, an entry without ports allowed all ports. The baseline domains got `:443`.
- **IP entries add up.** Several lines for the same IP address now add their ports together. Before this change, the last line replaced the earlier ones.
- **Live updates now take effect (bug fix).** The controller wrote the rule set to a new file and renamed it over the old one. sing-box never loaded a change made this way, so new sandboxes and allowlist changes had no effect until the gateway restarted. The controller now rewrites the file in place, and changes take effect in about one second. Found by `sandbox_live_update_test.py`.
  - How sing-box watches: with inotify, not polling. It has one watch on the `rules/` directory, and the event mask includes the rename events. So the watch itself does see the rename. Why sing-box 1.14.4 ignores it was not confirmed; most likely it reloads only on write events for the file. The fix (in-place write) was measured to work.

### `README.md`

- Describes the domain port format and how to run these tests.

The egress image must be rebuilt after the `controller.py` changes. This was done for the test runs.

## Problems found while testing

In order of discovery:

1. **Servers on the container host were not reachable.** The gateway reaches the host only at `169.254.1.2`, and there is no IPv6 path. Fix: run the servers in a separate dual-stack container (see "Test setup").
2. **HTTPS replies looked empty (test bug).** The client read only the first part of the reply, which contained the headers but not the body. Fix: read until the server closes the connection.
3. **Tests failed after `--ipv6` was switched off or on (test bug).** The sandbox registered with new addresses, and the tests ran before the gateway had loaded them. Fix: the runner waits until the rule set contains the sandbox's current addresses.
4. **sing-box did not load rule changes (gateway bug).** See "Live updates now take effect" above. This also explains the timing problems in item 3.
5. **IPv6 UDP got no reply (test bug).** The IPv6 server bound to `::`, which also took the IPv4 port from the IPv4 server. Replies came from the wrong socket. Fix: the IPv6 servers set `IPV6_V6ONLY`.
6. **IPv6 UDP got no reply again (test bug).** After the second address `fd00:6e72:7400::11` was added, the remote container sent UDP replies from it instead of `::10`, and the client dropped them. Fix: the extra address is marked deprecated (`preferred_lft 0`).
7. **The inference engine refused the name `windows-host` (HTTP 403).** Strata accepts only Host names it knows, as protection against DNS rebinding. Final fix: the WSL host is `<hostname>.local`, which Strata accepts.
8. **The container host was not reachable at 169.254.1.2 (gateway limitation).** sing-box's TUN drops link-local destinations before routing. Fix: sandboxes get the stand-in address 198.18.0.2; sing-box rewrites it to 169.254.1.2 (`override_address`). The allowlist then matches the real address, so `@container-host` expands to 169.254.1.2.
9. **Podman's DNS server answered on every sandbox network.** It resolved container names such as `egress-gateway` at `10.90.N.1:53`. It did not forward internet names, but it was a second resolver. Fix: sandbox networks are created with `--disable-dns`. Found by `sandbox_tunnel_bypass_test.py`.
10. **Allowlist changes were ignored after the test files were removed (gateway bug).** The gateway watched each project allowlist folder separately. When the runner removed the folder after a run and created it again in the next run, the old watch no longer worked, so live changes were missed. Fix: the gateway watches the whole `project_rules/` folder. Found by `sandbox_live_update_test.py`.

## Limits

- **ICMP is not tested.** The sandbox runs as a normal user, and the kernel does not allow unprivileged ICMP sockets for that user. The ICMP checks are skipped.
- **The TCP connect is always accepted.** sing-box accepts every TCP connection before it checks the rules. No data passes for denied connections, but a program sees "connected" for a moment. The tests therefore require the server's reply.
- **Domain tests use IPv4 only.** Domain rules do not depend on the IP version.
- **Application protocols** are tested with real servers and clients (`sandbox_app_protocols_test.py`). Not tested: protocols without a server package that runs in a container here (RDP), and server-initiated connections (active FTP, SIP/RTP), which cannot pass the gateway.
