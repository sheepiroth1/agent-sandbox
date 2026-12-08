# Network log plan

Goal: give the TUI's Network Log tab (and scripts) a record of what each
project's sandboxes tried to reach and whether it was allowed or blocked.

Status: implemented (branch `network-log`); see "Implementation notes" and
the checklist. architecture.md not yet updated.

## Decisions

| Decision | Reason |
|---|---|
| The log is per **project**, not per sandbox | The allowlist is per project (`project_rules/<project-id>` + global rules), so allowed/blocked is a project decision. A project can have several sandboxes at once (e.g. two harnesses); they use the same rules, so their traffic shows together as one log. Which sandbox or harness made a connection is not shown. |
| Everything stays in the gateway folder (`egress/gateway/logs/`, mounted in the gateway at `/var/log/egress`) | Already mounted; no new mounts. |
| Logs are never mounted into a sandbox | The agent must not read or change its own log. Sandboxes mount only their home, harness folders, the WireGuard config and the project folder. |
| Each tool writes a minimal raw log file through its own settings | No changes inside sing-box, dnsmasq or ulogd2; no pipe from sing-box, so logging can never stall traffic. |
| A new process, `netlog`, in the gateway joins the raw files into a SQLite database | Joins happen once, as events arrive; the TUI and scripts only query. Separate from the controller, so a logging problem can never affect enforcement (nftables, DNS filter). |
| `netlog` is written in **Python** (standard library only) | Fast enough (measured: 1.2 million sing-box lines per second); same language as the controller and TUI; nothing new to build. A Go version may replace it later (see "Future"). |
| nftables drops are written to a file by **ulogd2** (JSON output) | Every source is then a file, so `netlog` needs no netlink code; ulogd2 reopens its file on `SIGHUP`, so rotation is simple. Cost: one small process and two Debian packages. |
| SQLite (`netlog.db`, WAL mode) | Grouping, counts, search and the "new" badge are single queries; readers and the writer work at the same time; scripts can use the `sqlite3` command. |
| History: 3 days, by time | A blocked host is normally fixed within that time. `NETLOG_RETENTION_DAYS` in settings.conf (default 3). |
| sing-box logs at `debug`, straight to its own file | Debug has the name sing-box read (TLS SNI / HTTP Host / QUIC) and the matched rule, so a name-check rejection shows the name and no status is guessed. Measured: no slowdown against info; 818 bytes per connection (info: 323). A file (not a pipe, not `podman logs`) means traffic never waits on logging. |

## What the Network Log needs

One row per (host, port, protocol, status), for the selected project: time (latest),
host (domain or IP), port, hits (count), status (allowed / blocked /
blocked (name)).

## Where each row comes from

| Row | What happened | Raw source |
|---|---|---|
| blocked domain (most common; shows what to add to the allowlist) | DNS filter answered NXDOMAIN; the client never connected, so there is no port | DNS log (`config <name> is NXDOMAIN`) |
| blocked IP or port (TCP or UDP) | nftables address check dropped it | `nft-drops.json` (ulogd2) |
| allowed (TCP or UDP) | passed all checks | sing-box log ("outbound connection" / "outbound packet connection" line); name from the sniffed name, else the DNS log |
| blocked (name) (rare: a name not allowed, sent to an allowed address; TLS, HTTP or QUIC) | sing-box rejected it | sing-box log (`match[..] ... => reject` line + sniffed name) |

## Architecture

```
gateway container
  sing-box (debug)   ─► singbox.log ─────────────┐
  dnsmasq / builtin  ─► dns-<id>.log ────────────┤
  nftables ─► NFLOG ─► ulogd2 ─► nft-drops.json ─┼─► netlog (Python) ─► netlog.db (SQLite, 3 days)
  sandboxes.json (start/stop) ───────────────────┘                          │
                                                                            ▼
host                                                    TUI / scripts (read-only queries)
```

- The controller starts `ulogd2` and `netlog` and restarts them if they exit
  (like dnsmasq). If either is down, traffic is not affected; raw files keep
  growing up to their cap and are read when `netlog` is back.
- `netlog` is the only writer of `netlog.db`.

## Raw sources and settings

| Tool | Setting | Writes | Volume |
|---|---|---|---|
| dnsmasq (DNS_FILTER=dnsmasq) | `log-queries=extra`, `log-facility=/var/log/egress/dns-<sandbox-id>.log` | query, source, answers or NXDOMAIN, query number | about 3 lines per query |
| builtin filter (DNS_FILTER=builtin) | own code, same file name | one line per query | 1 line |
| nftables | `log group <n>` on the final drop of each `sb_<id>` chain, prefix `D <sandbox-id>`, new connections only (`ct state new`, TCP and UDP), rate-limited | NFLOG events (to ulogd2) | 1 event per blocked connection or UDP flow |
| ulogd2 | NFLOG input (group `<n>`) → JSON output to `/var/log/egress/nft-drops.json` | time, prefix (sandbox id), source/destination IP, ports, protocol | 1 line per blocked connection |
| sing-box | `log.level: debug`, `log.output: /var/log/egress/singbox.log` | per connection id: source, destination, sniffed protocol + name, matched rule, "outbound" line when allowed | about 6–8 lines per connection |
| sandboxes.json | already written at sandbox start/stop; already records the project | `netlog` watches it and keeps a start/stop history | — |

Gateway image: add `ulogd2` and `ulogd2-json` (Debian bookworm, 2.0.8).

With `log.output` set, sing-box messages no longer appear in `podman logs`
(they are in `singbox.log`).

## Raw line formats (captured in the prototype)

sing-box (`<zone> <date> <time> <LEVEL> [<connection id> <elapsed>] <message>`;
one TCP connection, one UDP flow, one QUIC rejection):

```
INFO  [3581573069 0ms]  inbound/tun[tun-in]: inbound connection from 10.100.0.3:37956
INFO  [3581573069 0ms]  inbound/tun[tun-in]: inbound connection to 172.66.147.243:443
DEBUG [3581573069 0ms]  router: sniffed protocol: tls, domain: example.com
DEBUG [3581573069 0ms]  router: match[1] domain=[...] => route(direct)
INFO  [3581573069 1ms]  outbound/direct[direct]: outbound connection to 172.66.147.243:443

INFO  [1707902771 0ms]  inbound/tun[tun-in]: inbound packet connection from ...
INFO  [1707902771 0ms]  inbound/tun[tun-in]: inbound packet connection to ...:443
DEBUG [1707902771 0ms]  router: sniffed packet protocol: quic, domain: cloudflare-quic.com, client: firefox
DEBUG [1707902771 0ms]  router: match[1] domain=[...] => route(direct)
INFO  [1707902771 0ms]  outbound/direct[direct]: outbound packet connection

DEBUG [1463415822 0ms]  router: sniffed packet protocol: quic, domain: www.google.com, client: firefox
DEBUG [1463415822 0ms]  router: match[2] protocol=[http tls quic] domain_regex=... => reject
```

- The UDP "outbound packet connection" line has no destination: take it from
  the "inbound packet connection to" line of the same id.
- A rejection is the `=> reject` match line. TCP also logs
  `connection closed: rejected`; UDP/QUIC does not.
- A rejected QUIC client retries (3 ids in the test): 3 hits.
- Plain DNS over UDP shows `sniffed packet protocol: dns` (no name).

dnsmasq `log-queries=extra` (`<n>` = query number; timestamps have no year or
time zone, so `netlog` adds the year and uses the gateway's local zone):

```
Dec  8 04:42:56 dnsmasq[41]: 1 10.100.0.2/56344 query[A] example.com from 10.100.0.2
Dec  8 04:42:56 dnsmasq[41]: 1 10.100.0.2/56344 forwarded example.com to 127.0.0.1
Dec  8 04:42:56 dnsmasq[41]: 1 10.100.0.2/56344 nftset add 4 inet egress_gateway d_..._4 104.20.23.154 example.com
Dec  8 04:42:56 dnsmasq[41]: 1 10.100.0.2/56344 reply example.com is 104.20.23.154
Dec  8 04:42:56 dnsmasq[41]: 3 10.100.0.2/43609 query[A] blocked.test from 10.100.0.2
Dec  8 04:42:56 dnsmasq[41]: 3 10.100.0.2/43609 config blocked.test is NXDOMAIN
```

(A CNAME chain logs `reply <name> is <CNAME>` and then the target's addresses.)

ulogd2 JSON (one line per drop; fields used):

```json
{"oob.prefix": "D abc ", "oob.time.sec": 1796704973, "oob.time.usec": 789826,
 "ip.protocol": 6, "src_ip": "10.100.0.2", "src_port": 56858,
 "dest_ip": "192.0.2.1", "dest_port": 9999}
```

## netlog processing

Python standard library only (`sqlite3`, `json`, `re`); files are checked for
new lines about every 0.5 s.

1. Read new lines of each raw file from the saved position (position and
   file identity stored in the database, so a restart neither skips nor
   repeats lines).
2. Project of an event:
   - DNS and nftables events carry the sandbox id; sing-box connections carry
     the tunnel (WireGuard) address on their "inbound connection from" line.
   - Map with the sandbox history, using the time the query or connection
     started. Ids and addresses are reused after a sandbox stops, but a
     connection always starts while its own sandbox runs.
3. Name for an IP:
   - the name sing-box sniffed (TLS SNI / HTTP Host / QUIC), if any;
   - else the last name the same project looked up that returned this IP,
     before the connection;
   - else the IP.
4. Status:
   - sing-box "outbound connection" / "outbound packet connection" line:
     allowed.
   - sing-box `=> reject` match line: blocked (name).
   - nftables drop: blocked.
   - DNS `is NXDOMAIN`: blocked, no port.
5. Insert the event (batched in transactions).
6. Every hour: delete events older than the retention period.

## Database (`egress/gateway/logs/netlog.db`)

```sql
-- one row per connection, UDP flow or blocked lookup
CREATE TABLE events (
  ts      INTEGER NOT NULL,   -- unix ms, when it started
  project TEXT    NOT NULL,
  host    TEXT    NOT NULL,   -- name, or IP when no name is known
  ip      TEXT,               -- destination IP (NULL for DNS-blocked)
  port    INTEGER,            -- NULL for DNS-blocked
  proto   TEXT,               -- tcp / udp
  status  TEXT    NOT NULL,   -- allowed / blocked / blocked_name
  source  TEXT    NOT NULL    -- dns / nft / singbox
);
CREATE INDEX events_project_ts ON events (project, ts);

-- names each project looked up, for the IP -> name join (3 days)
CREATE TABLE dns_answers (project TEXT, name TEXT, ip TEXT, ts INTEGER);
CREATE INDEX dns_answers_lookup ON dns_answers (project, ip, ts);

-- sandbox start/stop history, for id/address -> project
CREATE TABLE sandboxes (id TEXT, wg4 TEXT, wg6 TEXT, project TEXT,
                        started INTEGER, stopped INTEGER);

-- read positions of the raw files
CREATE TABLE positions (file TEXT PRIMARY KEY, inode INTEGER, offset INTEGER);
```

TUI query for the table:

```sql
SELECT host, port, proto, status, COUNT(*) AS hits, MAX(ts) AS last
FROM events WHERE project = ? GROUP BY host, port, proto, status ORDER BY last DESC;
```

The "new" badge: `SELECT COUNT(*) FROM events WHERE project = ? AND ts > ?`
(last viewed time per project, kept in the TUI's settings).

Size estimate: 20,000 connections a day for a project is about 60,000 rows
over 3 days, about 6 MB (prototype: 72,700 rows = 7.5 MB with the index).

Readers open the database read-only. The database must stay on the Linux file
system (WSL ext4), not a Windows drive, so locking works between the gateway
and host processes.

## Raw log rotation

The raw files are only buffers until `netlog` has read them, so their caps are
small (for example 20 MB each; at debug level that is about 25,000 sing-box
connections).

| File | How |
|---|---|
| dnsmasq logs | rename, then `SIGUSR2` makes dnsmasq reopen its log |
| nft-drops.json | rename, then `SIGHUP` makes ulogd2 reopen its file (verified) |
| singbox.log | `netlog` truncates it after reading to the end. sing-box opens it with `O_APPEND` (verified), so after a truncate new lines start at the beginning, with no gap. sing-box reload would drop connections, so no reopen. A few lines written between the last read and the truncate can be lost. |
| builtin DNS logs | written by our code; rotate directly |

The old `dnsmasq-<id>.log` files (one per sandbox ever started, never
deleted) are removed.

## Known limits

- A connection by IP with no name at all (no lookup before it, not TLS/HTTP/
  QUIC, e.g. SSH to an IP or plain UDP) shows the IP: there is no name to show.
- History is 3 days (configurable).
- Truncating `singbox.log` can lose a few lines in rare cases.
- dnsmasq timestamps are to the second and have no year; `netlog` adds the
  year (a log line from 31 Dec read on 1 Jan gets the previous year).

## Prototype results (throwaway containers, gateway image, gateway capabilities)

| Check | Result |
|---|---|
| Line formats: sing-box debug TCP, UDP, QUIC; dnsmasq `log-queries=extra`; ulogd2 JSON | Captured; see "Raw line formats". Two design changes: rejection = `=> reject` line (UDP has no "connection closed: rejected"); UDP destination from the inbound line. |
| ulogd2 in the rootless gateway | Reads NFLOG, writes JSON, reopens on `SIGHUP` ("JSON: reopening logfile"). Only warning: cannot change its process priority (harmless). |
| sing-box log opened with `O_APPEND` | Yes (`flags=02102001`); truncating while it runs leaves no gap. |
| SQLite WAL, writer in a container, reader on the host | 176 reads during 72,700 inserts, 0 errors; TUI table query 9 ms over 72,700 rows. |
| sing-box debug under load (5,000 connections, 200 at a time) | debug and info both about 6,000 connections/s, same latency (p50 29 ms); debug 818 bytes/connection (info 323). Python parsed the 39,454 debug lines in 32 ms (1.2 million lines/s), all 5,000 with the right status. |

## Implementation notes

Details settled while implementing (code: `egress/gateway/scripts/netlog.py`,
`address_check.py`, `dns_filter_*.py`, `controller.py`):

- nftables: `meta l4proto { tcp, udp } ct state new limit rate 50/second
  burst 100 packets log group 1 prefix "D <sandbox-id> "` before the final
  drop of each `sb_<id>` chain. ICMP drops are not logged.
- A dropped packet is never confirmed in conntrack, so each TCP SYN
  retransmission is `ct state new` again: `netlog` counts drops with the same
  sandbox, source port, destination and protocol within 120 s once.
- A blocked lookup is usually A + AAAA (and retries): the same project and
  name within 2 s count once.
- dnsmasq also gets `log-async=50` (a slow disk never delays an answer).
  Errors before its log is open go to the controller's output.
- Builtin filter line format (opened per line, so rotation needs no signal):
  `<unix ms> <qtype> <name> NXDOMAIN` and `<unix ms> <qtype> <name> ok
  <ip>,<ip>...` (allowed A/AAAA answers only).
- Rename rotation: `<file>` → `<file>.old`, signal the writer (`SIGUSR2` to
  every dnsmasq, `SIGHUP` to ulogd), read the old file 3 more seconds, delete
  it. A restart in between finds the saved position on `<file>.old`.
- The DNS log of a sandbox that left sandboxes.json is deleted once read and
  idle for 5 minutes.
- Sandbox history lookup: the history row (same id or tunnel address) whose
  run `[started, stopped]` is closest to the event time.
- The controller starts `ulogd` (config generated in `/var/lib/egress/ulogd.conf`,
  daemon log `ulogd.log`) and `netlog.py`, and restarts either at most every
  10 s if it exits; neither affects traffic.
- The TUI keeps the last-viewed time per project in
  `~/.config/agent-sandbox/settings.json` (`netlog_viewed`) and refreshes
  every 2 s.

## Future

- A Go version of `netlog`: lower memory (about 10 MB instead of about 25 MB,
  estimate). The raw files and the database schema are the interface, so it
  can replace the Python version without other changes.

## Tests

- One test per row type, TCP and UDP where it applies:
  - allowed (TCP; UDP; QUIC)
  - blocked domain (NXDOMAIN)
  - blocked IP/port (nftables; TCP and UDP)
  - blocked (name) shows the name (TLS; HTTP Host; QUIC)
- Two sandboxes of one project (e.g. two harnesses) at once: traffic of both
  appears in that project's log; nothing appears in another project's log.
- Reuse: a sandbox of project A stops, one of project B gets the same tunnel
  address and sandbox id; B's events are not shown under A and A's are not
  shown under B.
- Both DNS filters (dnsmasq, builtin).
- `netlog` restart: no lost or repeated events.
- `netlog` or `ulogd2` stopped: traffic still works.
- Retention: events older than the limit are deleted.
- Load: burst of connections; gateway traffic is not slowed; no lost or
  misattributed rows.

## Checklist

- [x] Prototype the "To verify" items (see "Prototype results")
- [x] Gateway image: `ulogd2`, `ulogd2-json`
- [x] sing-box: debug level, file output
- [x] DNS: per-sandbox query logs for both filters
- [x] nftables: drop logging; ulogd2 config, started by the controller
- [x] `netlog` (Python) + database; started by the controller
- [x] Raw log rotation; remove old `dnsmasq-<id>.log` files
- [x] TUI: `controllers/logs.py` (queries), Network Log tab
- [x] Tests: `network_rule_tests/unit_netlog.py` (row types, two sandboxes,
      reuse, restart, rotation, retention), `tui-python/tests/test_network_log.py`;
      network suite with both DNS filters
- [ ] Tests not automated yet: load burst, netlog/ulogd stopped
- [x] Docs: README, `tui-design/ui_network_log.md`
- [ ] Docs: architecture.md (working copy has unrelated uncommitted changes)
