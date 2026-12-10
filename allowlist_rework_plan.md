# Allowlist enforcement rework: per-sandbox DNS + address check

Status: in progress. This document tracks the design, the reasons for it, the
tests, and the implementation steps. Update the checklist at the end as work
is done.

## 1. Policy

Every sandbox has a domain allowlist (`name:ports`, `*.name:ports`) and an IP
allowlist (`address-or-CIDR:ports`). The gateway enforces:

1. A name that is not in the sandbox's domain allowlist is not allowed. It does
   not resolve, and a connection that carries it (TLS SNI, HTTP Host, QUIC SNI)
   is refused.
2. A destination address is allowed only if the sandbox's own DNS lookup of an
   allowed name returned it (on the ports of that name), or it is in the
   sandbox's IP allowlist (on the listed ports).
3. Anything else is refused (default deny).

All enforcement is at the egress gateway. The sandbox only runs the WireGuard
tunnel (boringtun); it has no filtering of its own and no way to change the
gateway's decisions.

## 2. Why the current design is not enough

The current gateway (sing-box only) checks the name in the connection and the
IP allowlist separately. Tests in `network_rule_tests/` show three problems:

| Problem | Example | Evidence |
|---|---|---|
| Fake SNI: an allowed name can be sent to any address | `curl -k --resolve github.com:443:203.0.113.50 https://github.com/` is allowed | `sandbox_sni_spoof_test.py` (cases marked GAP) |
| DNS answers every name | `example.com` resolves although it is not listed; DNS can carry data out | manual check in a sandbox |
| Protocols without a name (SSH, plain LDAP, raw TCP) can only be matched by sing-box's reverse DNS cache | `ssh git.example.com` to a host behind a CNAME is refused although `git.example.com:22` is listed | sing-box 1.14.4 source, `dns/router.go` |

### Why sing-box alone cannot fix it

The only address-to-name data sing-box has is `dns.reverse_mapping`. In
sing-box 1.14.4 (`dns/router.go`):

- It is `freelru.Cache[netip.Addr, string]` with a fixed size of 1024 entries:
  one name per address, oldest dropped first. The size is hard-coded; no option
  changes it (`dns.cache_capacity` sizes a different cache).
- It stores the owner name of the A/AAAA record. For a CNAME chain that is the
  last name in the chain, not the name the client asked for:
  `files.pythonhosted.org` is stored as `dualstack.python.map.fastly.net`.
- Entries expire with the DNS TTL (Fastly: 23 s).

An address check built on it (tried, then removed) refused 14 of 15 allowed
names behind CDNs (`sandbox_cdn_test.py`, CNAME part). sing-box has no route
rule that compares the SNI's DNS answer with the destination address.

### Options considered

| Option | Result | Why not |
|---|---|---|
| sing-box SNI check only (today) | fake SNI open | the address is never checked |
| Check only the looked-up name, ignore the SNI | other sites on a shared CDN address become reachable | the CDN routes by the name in the request; see `sandbox_cdn_test.py` case c |
| sing-box address check using `reverse_mapping` | CNAME names refused, 1024-entry limit | see above |
| MITM (decrypt TLS) | sees Host, catches fronting | breaks certificate pinning; out of scope |
| **dnsmasq per sandbox + nftables address check + sing-box name check** | closes fake SNI, handles CNAME, SSH/LDAP by name | chosen |

## 3. Design

### Components and their jobs

| Component | Where | Job |
|---|---|---|
| boringtun + `sandbox_wg_up.sh` | sandbox | WireGuard tunnel only. Default route and DNS (`10.100.0.1`) point into the tunnel. Unchanged. |
| nftables, `prerouting` (nat) | gateway | Redirects all DNS (UDP/TCP port 53, any destination) from each sandbox to the DNS filter. |
| DNS filter (one of two variants, `DNS_FILTER` in `settings.conf`) | gateway | Answers only names in the asking sandbox's domain allowlist (others: NXDOMAIN). Adds every returned address to that sandbox's nftables address sets, keyed by the name asked for. |
| sing-box DNS | gateway | Upstream for the DNS filter (`127.0.0.1:5300`). DNS-over-TLS to the configured server; empty HTTPS/SVCB answers (no ECH); local host names; test names. |
| nftables, `forward` | gateway | Address and port check for every new sandbox connection: the destination must be in the sandbox's DNS address set for that port, or in its IP allowlist for that port. Otherwise drop. |
| sing-box route | gateway | Name check: if the connection carries a name (TLS SNI, HTTP Host, QUIC SNI), it must be in the sandbox's domain allowlist for that port. Connections without a name were already checked by nftables. |

### Decision table

| Connection | nftables (address, port) | sing-box (name, port) | Result |
|---|---|---|---|
| By allowed name (looked up), SNI = that name | in DNS set | allowed | allow |
| By allowed name, SNI = other allowed name on the same address | in DNS set | allowed | allow (both names allowed) |
| By allowed name, SNI = unlisted name (shared CDN) | in DNS set | not allowed | deny |
| Fake SNI: allowed SNI, address never returned for an allowed name, not IP-listed | not in any set | - | **deny** (was allow) |
| By IP, IP-listed, no name | in IP set | no name | allow |
| By IP, IP-listed, unlisted SNI | in IP set | not allowed | deny |
| By IP, not listed, no lookup | not in any set | - | deny |
| SSH by allowed name behind a CNAME | in DNS set (asked-for name) | no name | **allow** (was deny) |
| Lookup of an unlisted name | - | - | NXDOMAIN |
| DNS to any other resolver on port 53 | redirected to the sandbox's dnsmasq | - | filtered |
| Domain fronting: allowed SNI, other Host inside TLS | in DNS set | allowed | allow: known limit, needs MITM |

### Why per sandbox (now per project)

The DNS filter must know which sandbox asked: otherwise every sandbox's
addresses go into one set, and every sandbox can resolve every allowed name.
Each sandbox has its own nftables sets, and only names in its own allowlist
resolve for it.

Changed (2026-12): the allowlist is per project, so the DNS filter, the sets
and the chain are now per project (`pNN`, NN = the project's slot 1-99, dnsmasq
port 5300 + NN). Sandboxes of one project share the addresses their lookups
returned; they are allowed the same names, so nothing new is permitted.
Projects stay apart. The slots are kept in `project_slots.json` (see
architecture.md). The sections below describe the per-sandbox version.

### DNS filter variants

Both variants use the same rules (`address_check.SandboxPlan`) and the same
nftables sets and chains; only the process that answers DNS differs. The same
tests run against both (`run_network_tests.py --dns-filter dnsmasq|builtin`).

| | `dnsmasq` (default) | `builtin` |
|---|---|---|
| Module | `dns_filter_dnsmasq.py` | `dns_filter_builtin.py` |
| Processes | one dnsmasq per sandbox | none extra: runs inside the controller |
| How it knows the sandbox | each dnsmasq listens on its own port (5300 + WireGuard index); nftables redirects each sandbox to its port | nftables redirects every sandbox to port 5299; the redirect keeps the source address |
| How addresses reach the sets | dnsmasq `--nftset` | libnftables (`python3-nftables`), about 0.03 ms per answer, before the answer is sent |
| Memory | about 5 MB per sandbox | constant (part of the controller) |
| Allowlist change | restart that sandbox's dnsmasq | in-memory update, no restart |
| Code we maintain | config generation | a small DNS server (parsing, forwarding, UDP/TCP) |
| Maturity | widely used DNS server | new code; tested here only |

Module layout (`egress/gateway/scripts/`):

| File | Role |
|---|---|
| `address_check.py` | pure: allowlist -> `SandboxPlan` (names, port groups, IP sets) -> nftables scripts |
| `dns_filter_dnsmasq.py` | plan -> dnsmasq config; runs one dnsmasq per sandbox |
| `dns_filter_builtin.py` | the built-in DNS filter, inside the controller, shared by all sandboxes |
| `controller.py` | picks the variant (`DNS_FILTER`), applies plans on every change |

## 4. Verified facts (probes in `debian:bookworm-slim`, the gateway's base)

| Fact | Result |
|---|---|
| Debian bookworm `dnsmasq-base` 2.90 has nftset support | `compile time options: ... ipset nftset` |
| `--nftset` adds CNAME-chain addresses under the asked-for name | `nftset add 4 inet t b4 151.101.192.223 files.pythonhosted.org` (A owner: `dualstack.python.map.fastly.net`) |
| Address is in the set when the client has the answer | 0 of 200 lookups missing on an immediate `nft get element` |
| `server=/X/` matches X and subdomains; `/*.X/` subdomains only; most specific wins; `address=/#/` gives NXDOMAIN | `api.github.com` NOERROR with `/github.com/`; `wild.test` NXDOMAIN with only `/*.wild.test/`; `a.github.com` NXDOMAIN with `address=/*.github.com/` |
| `nftset=/*.X/` is **not** supported (matches nothing); `nftset=/X/` covers X and subdomains; more specific wins | probe 7, cases C and E |
| dnsmasq adds into `flags dynamic,timeout` sets | probe 6 |
| With `cache-size=0` every lookup is forwarded and re-adds | 3 `nftset add` lines for 2 lookups |
| Re-adding an element does **not** refresh its timeout | `expires 6s992ms` then `6s988ms` |
| `update @set { ip daddr }` in the packet path **does** refresh it | `expires 14s996ms` then `expires 20s` |
| nat `redirect` and per-sandbox chains load in a rootless container; re-applying an `add`/`flush` script keeps set elements | probe `nft_probe.sh`, `APPLY_OK`, element kept |

## 5. Details

### 5.1 dnsmasq configuration (per sandbox, `DNS_FILTER=dnsmasq`)

Generated by the controller from the sandbox's merged policy:

```
no-resolv
no-hosts
cache-size=0                       # every lookup re-adds to the sets
listen-address=10.100.0.1[,fd10:100::1]
port=<5300 + WireGuard index>      # 5302..5554
bind-interfaces
user= / group=                     # stay root: no SETUID/SETGID caps in the
                                   # container; --nftset needs NET_ADMIN
server=/<exact name>/127.0.0.1#5300
server=/*.<wildcard>/127.0.0.1#5300
address=/*.<exact name>/           # refuse subdomains of an exact-only name
nftset=/<key>/4#inet#egress_gateway#<v4 set>,6#inet#egress_gateway#<v6 set>
address=/#/                        # everything else: NXDOMAIN
```

Name matching:
- Exact `d:P` gives `server=/d/`. If no wildcard covers d's subdomains (no
  `*.d`, no `*.p` with d under p), also `address=/*.d/` so subdomains of d do
  not resolve.
- Wildcard `*.p:P` gives `server=/*.p/` (the apex p does not resolve unless it
  is listed exactly).

Ports for the address sets: `nftset` has no `*.` form, so a key `k` (each exact
name, and `p` for each `*.p`) gets the union of the ports of exact `k`, `*.k`,
and every `*.p` that covers k. Keys with the same port set share one nftables
set. Limit: subdomains of an exact name `d` under a wildcard also get `d`'s
exact ports at the address level. This only matters for connections without
a name; sing-box still checks exact ports for names.

`@container-host` / `@wsl-host` IP entries also allow their host names
(`host.containers.internal`, `<hostname>.local`) as exact names with the same
ports, so clients that use the name keep working.

### 5.1b Built-in DNS filter (`DNS_FILTER=builtin`)

The controller listens on the tunnel addresses, port 5299, UDP and TCP. Per query:
1. Look up the sandbox by source address. Unknown source, or a name the
   sandbox's plan does not resolve: NXDOMAIN, nothing sent upstream.
2. Forward the query unchanged to sing-box (`127.0.0.1:5300`).
3. For A/AAAA queries, add every address in the answer (any owner name, so
   CNAME chains work) to the set of the asked name's port group, through
   libnftables, then send the answer.

The name and port-group rules are the same as dnsmasq's (`plan.resolves`,
`plan.group_for`); `unit_domain_ports.py` checks both from one plan.

### 5.2 nftables layout (table `inet egress_gateway`)

```
chain prerouting   (nat)     iifname wg0, ip[6] saddr <sandbox N>, th dport 53
                               -> redirect to :<5300+N>
chain forward      (filter, policy drop)
  iifname wg0 oifname tun0 ct state established,related accept
  iifname wg0 oifname tun0 jump sandboxes
  iifname tun0 oifname wg0 accept
chain sandboxes              ip saddr vmap { <wg addr N> : jump sb_<id> }
                             ip6 saddr vmap { ... }
chain sb_<id>                ip daddr @d_<id>_<g>_4 th dport {<ports of g>} update @d_<id>_<g>_4 { ip daddr } accept
                             ip daddr @i_<id>_<g>_4 th dport {<ports of g>} accept
                             (same for ip6)
                             drop
sets d_<id>_<g>_4/6          DNS-learned addresses; flags dynamic,timeout; timeout DNS_SET_TIMEOUT (default 3600 s)
sets i_<id>_<g>_4/6          IP allowlist; flags interval
```

- `<g>` is a short hash of the port set, so set names stay the same across
  regenerations and dnsmasq-added addresses survive unrelated changes.
- The input and output chains stay as today (input: wg0, tun0, WireGuard UDP,
  ICMP; output: no new connections into wg0).
- The container host's link-local address is stored as its stand-in
  (`198.18.0.2`): that is the address the sandbox connects to; sing-box rewrites
  it afterwards.

### 5.3 sing-box changes

- Remove `dns.reverse_mapping` and the `dns-in` listeners on the tunnel
  addresses (DNS now reaches dnsmasq through the redirect).
- Add a `direct` inbound `dns-up` on `127.0.0.1:5300` with `hijack-dns`: the
  upstream for every dnsmasq.
- Remove the `protocol: dns -> hijack-dns` route rule: DNS on port 53 never
  reaches sing-box now, and DNS on other ports must not get an unfiltered
  answer.
- Remove the IP rule set (`sandbox-allow-ip.json`): nftables does the IP check.
- Route rules: hijack `dns-up`; stand-in rewrite; sniff; domain rule set
  (per sandbox, with ports) -> direct; a sniffed name (http/tls/quic) that did
  not match -> reject; everything else -> direct.

### 5.4 Controller lifecycle

- Start: nftables base table, sing-box, then per sandbox: sets, chain,
  redirect, dnsmasq.
- Sandbox added: create its sets, chain and redirect; start its dnsmasq.
- Sandbox removed: stop its dnsmasq; delete its chain, sets and redirect.
- Allowlist changed: regenerate the sandbox's dnsmasq config and restart it
  (dnsmasq does not reload `server=` lines on SIGHUP); rebuild its chain and IP
  sets. Flush a DNS set only if a name that used it was removed or moved to
  another port set, so unrelated changes do not interrupt connections.
- All nftables changes for one update are applied in one `nft -f` transaction.

### 5.5 Timeouts

- A DNS-learned address stays allowed for `DNS_SET_TIMEOUT` (default 1 hour)
  after the last lookup or new connection to it. Established connections are
  not affected by expiry (conntrack).
- This replaces the DNS TTL as the lifetime, so clients that keep answers
  longer than the TTL (connection pools, Java, browsers) keep working.

## 6. Known limits

| Limit | Effect | Mitigation |
|---|---|---|
| Domain fronting (allowed SNI, other Host inside TLS) | reaches another site on the same CDN | needs MITM; many CDNs refuse SNI/Host mismatch |
| HTTP/2 connection reuse across names (browsers) | second site inside an allowed connection | same as above |
| An address stays allowed up to `DNS_SET_TIMEOUT` after its last use | if a CDN reassigns it, it stays reachable for that sandbox (names are still checked) | shorter timeout if needed |
| Subdomains of an exact name under a wildcard get the exact name's ports at the address level | only for connections without a name | none needed in practice |
| DNS-over-HTTPS, hard-coded addresses | the gateway never sees the lookup: denied unless IP-listed | intended |
| DNS on port 53 to a custom resolver | always answered by the gateway's dnsmasq | list the needed names instead |
| dnsmasq restart on allowlist change | queries during the restart (milliseconds) are retried by the client | - |

## 7. Tests

Test servers run in the `nrt-remote` container on `nrt-remote-net`
(`run_network_tests.py`, Python servers shared by all tests). They need their
own addresses, separate from the host, so that "address returned by DNS" and
"address never returned" can be tested:

| Address | Role |
|---|---|
| `10.89.77.10` | test names resolve here; TCP/UDP/HTTP/HTTPS servers |
| `10.89.77.11` | same servers, never returned by DNS, IP-listed without ports |
| `10.89.77.20` | emulated CDN (`remote_server_cdn.py`) |
| `10.89.77.30` | "attacker" server: same servers, never returned by DNS, never listed |

New and changed tests:

| Test | Checks |
|---|---|
| `sandbox_dns_filter_test.py` (new) | listed names resolve; unlisted, exact-only subdomain, wildcard apex: NXDOMAIN; DNS to another resolver address and over TCP is filtered too; HTTPS records empty |
| `sandbox_address_check_test.py` (new) | fake SNI to `.30` and to `1.1.1.1` denied; by-name SSH-like TCP through a CNAME allowed; same address without a lookup denied; port not listed for the name denied |
| `sandbox_sni_spoof_test.py` | GAP cases flip to denied |
| `sandbox_cdn_test.py` | case b: other site does not resolve; case d: address passes, CDN refuses (no name) |
| `sandbox_ech_disabled_test.py` | uses names that are in the test allowlist |
| `sandbox_cross_lookup_probe.py` | per-sandbox sets: a sandbox that never looked a name up cannot use the address another sandbox looked up |
| `unit_domain_ports.py` | dnsmasq config and nftables script generation (offline) |
| all others | unchanged expectations; must still pass |

## 8. Implementation checklist

- [x] Probes: dnsmasq nftset, CNAME, timing, matching; nftables redirect, refresh
- [x] This plan
- [x] Tests written (section 7)
- [x] Gateway image: install `dnsmasq-base`; entrypoint checks for it
- [x] `address_check.py`: dnsmasq config + nftables script generation, dnsmasq process management
- [x] `controller.py`: base nftables table, sing-box config changes, lifecycle calls
- [x] `singbox_loader.py`: domain rule set only
- [x] Test runner: attacker address, new test names
- [x] Offline unit tests (`unit_domain_ports.py`): 48/48
- [x] `sandbox_dns_filter_test.py` 15/15, `sandbox_address_check_test.py` 13/13
- [x] Full test suite passes: 26/27. `sandbox_wsl_host_test.py` fails one check: the
      gateway allowed the request, but the inference engine on the WSL host now
      answers HTTP 401 (it requires an API key the test does not send).
- [ ] `sandbox_wsl_host_test.py`: send the API key, or accept 401 as "reached"
- [x] Split DNS filter into two variants: `dns_filter_dnsmasq.py`, `dns_filter_builtin.py`;
      `address_check.py` holds the shared plan and nftables generation
- [x] `DNS_FILTER` in `settings.conf` (default `dnsmasq`), passed to the gateway;
      `python3-nftables` in the gateway image
- [x] Offline unit tests cover both variants: 62/62
- [x] Proxy: `sandbox_dns_filter_test.py` 15/15, `sandbox_address_check_test.py` 13/13
- [x] Proxy: full suite 26/27, same results as dnsmasq (only the WSL host 401)
- [ ] Decide on the default variant
- [ ] `README.md`, `architecture.md`, `APPEND_SYSTEM.md` (blocked hosts show as NXDOMAIN or reset)

## 9. Rollback

The change is confined to the gateway image and its scripts. To roll back,
check out the previous `egress/` and `image_build/egress/` and rebuild the
gateway image; sandboxes need no change.
