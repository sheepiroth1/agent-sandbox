#!/usr/bin/env python3
"""netlog: builds the network log database from the gateway's raw logs.

See network_log_plan.md. Runs in the gateway container, started (and restarted
when it exits) by controller.py. It is the only writer of netlog.db; the TUI
and scripts only query it. Python standard library only.

Raw files it reads (all in LOG_DIR, never mounted into a sandbox):
  singbox.log           sing-box at debug level: every connection through the
                        TUN, the name sniffed from it and the rule that matched
  dns-pNN.log           a project's DNS filter (NN: the project's slot):
                        lookups, answers, NXDOMAIN (dnsmasq log-queries=extra,
                        or the builtin filter's lines). Every line has the
                        asking sandbox's tunnel address.
  nft-drops.json        ulogd2: connections the nftables address check dropped
and sandboxes.json, for which project a tunnel address belongs to (at a time:
addresses and slots are reused).

One event per connection, UDP flow or blocked lookup:
  allowed       sing-box "outbound (packet) connection" line
  blocked_name  sing-box "match[..] => reject" line (name not allowed)
  blocked       nftables drop (address or port), or DNS NXDOMAIN (no port)

Read positions are saved in the database in the same transaction as the
events, so a restart neither skips nor repeats lines.
"""
from __future__ import annotations

import glob
import ipaddress
import json
import logging
import os
import re
import signal
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

LOG_DIR = Path(os.getenv("LOG_DIR", "/var/log/egress"))
SANDBOXES_FILE = Path(os.getenv("SANDBOXES_FILE", "/etc/egress/sandboxes.json"))
DB_FILE = Path(os.getenv("NETLOG_DB", str(LOG_DIR / "netlog.db")))
RETENTION_DAYS = float(os.getenv("NETLOG_RETENTION_DAYS", "3") or 3)
# A raw file is rotated once read to the end and at least this big.
RAW_CAP = int(os.getenv("NETLOG_RAW_CAP", str(20 * 1024 * 1024)))
POLL_SECONDS = 0.5
RETENTION_EVERY = 3600
# A renamed raw file is read for this long after rotation (lines its writer
# wrote before it reopened the file), then deleted.
ROTATE_DRAIN_SECONDS = 3.0
# Repeats counted once: a blocked lookup (A + AAAA, retries) and the
# retransmissions of one dropped connection (same source port).
DNS_BLOCK_DEDUPE_MS = 2000
DROP_DEDUPE_MS = 120_000
# sing-box connection state is kept this long waiting for its outcome line.
CONN_STATE_MS = 120_000
# DNS logs of sandboxes that stopped are deleted when read and idle this long.
IDLE_DELETE_SECONDS = 300

SINGBOX_LOG = "singbox.log"
NFT_LOG = "nft-drops.json"
DNS_GLOB = "dns-*.log"

log = logging.getLogger("netlog")

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  ts      INTEGER NOT NULL,
  project TEXT    NOT NULL,
  host    TEXT    NOT NULL,
  ip      TEXT,
  port    INTEGER,
  proto   TEXT,
  status  TEXT    NOT NULL,
  source  TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS events_project_ts ON events (project, ts);
CREATE TABLE IF NOT EXISTS dns_answers (project TEXT, name TEXT, ip TEXT, ts INTEGER);
CREATE INDEX IF NOT EXISTS dns_answers_lookup ON dns_answers (project, ip, ts);
CREATE TABLE IF NOT EXISTS sandboxes (id TEXT, wg4 TEXT, wg6 TEXT, project TEXT,
                                      started INTEGER, stopped INTEGER);
CREATE TABLE IF NOT EXISTS positions (file TEXT PRIMARY KEY, inode INTEGER, offset INTEGER);
"""


def now_ms() -> int:
    return int(time.time() * 1000)


def is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def split_hostport(text: str):
    """'1.2.3.4:443' / '[fd00::1]:443' -> ('1.2.3.4', 443)."""
    host, _, port = text.rpartition(":")
    host = host.strip("[]")
    try:
        return host, int(port)
    except ValueError:
        return text, None


def signal_processes(comm: str, sig):
    """Send `sig` to every process named `comm` (same container, same user)."""
    for pid_dir in glob.glob("/proc/[0-9]*"):
        try:
            if Path(pid_dir, "comm").read_text().strip() == comm:
                os.kill(int(pid_dir[6:]), sig)
        except (OSError, ValueError):
            pass


# ── database ───────────────────────────────────────────────────────────────

class Store:
    """netlog.db: events, DNS answers (IP -> name), sandbox history, read positions."""

    def __init__(self, path: Path):
        self.db = sqlite3.connect(str(path), isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        self.sandboxes = []          # (id, wg4, wg6, project, started, stopped)
        self._load_sandboxes()

    def begin(self):
        self.db.execute("BEGIN")

    def commit(self):
        self.db.execute("COMMIT")

    # positions
    def position(self, file: str):
        row = self.db.execute("SELECT inode, offset FROM positions WHERE file = ?",
                              (file,)).fetchone()
        return row if row else (None, 0)

    def set_position(self, file: str, inode, offset):
        self.db.execute("INSERT OR REPLACE INTO positions VALUES (?, ?, ?)",
                        (file, inode, offset))

    def drop_position(self, file: str):
        self.db.execute("DELETE FROM positions WHERE file = ?", (file,))

    # events
    def add_event(self, ts, project, host, ip, port, proto, status, source):
        self.db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (ts, project, host, ip, port, proto, status, source))

    def add_answer(self, project, name, ip, ts):
        self.db.execute("INSERT INTO dns_answers VALUES (?, ?, ?, ?)", (project, name, ip, ts))

    def name_for(self, project, ip, ts):
        """The last name `project` looked up that returned `ip`, before `ts`
        (DNS log times are whole seconds, so up to 1 s after)."""
        row = self.db.execute(
            "SELECT name FROM dns_answers WHERE project = ? AND ip = ? AND ts <= ? "
            "ORDER BY ts DESC LIMIT 1", (project, ip, ts + 1000)).fetchone()
        return row[0] if row else None

    # sandbox history
    def _load_sandboxes(self):
        self.sandboxes = self.db.execute(
            "SELECT id, wg4, wg6, project, started, stopped FROM sandboxes").fetchall()

    def sync_sandboxes(self, entries, ts):
        """Record starts and stops: `entries` is the current sandboxes.json."""
        current = {(e.get("id"), e.get("wg_address"), e.get("wg6_address"),
                    e.get("project", e.get("id"))) for e in entries if e.get("id")}
        open_rows = {r[:4] for r in self.sandboxes if r[5] is None}
        for key in open_rows - current:
            self.db.execute("UPDATE sandboxes SET stopped = ? WHERE id IS ? AND wg4 IS ? "
                            "AND wg6 IS ? AND project IS ? AND stopped IS NULL", (ts, *key))
        for key in current - open_rows:
            self.db.execute("INSERT INTO sandboxes VALUES (?, ?, ?, ?, ?, NULL)", (*key, ts))
        if open_rows != current:
            self._load_sandboxes()

    def project_for(self, ts, *, sandbox_id=None, address=None):
        """Project of the sandbox with this id or tunnel address at time `ts`.
        Ids and addresses are reused after a sandbox stops, so the history row
        whose run [started, stopped] is closest to `ts` wins (0 = inside)."""
        best, best_key = None, None
        for sid, wg4, wg6, project, started, stopped in self.sandboxes:
            if sandbox_id is not None and sid != sandbox_id:
                continue
            if address is not None and address not in (wg4, wg6):
                continue
            if ts < started:
                distance = started - ts
            elif stopped is not None and ts > stopped:
                distance = ts - stopped
            else:
                distance = 0
            key = (distance, -started)
            if best_key is None or key < best_key:
                best, best_key = project, key
        return best

    def expire(self, cutoff_ms):
        self.db.execute("DELETE FROM events WHERE ts < ?", (cutoff_ms,))
        self.db.execute("DELETE FROM dns_answers WHERE ts < ?", (cutoff_ms,))
        self.db.execute("DELETE FROM sandboxes WHERE stopped IS NOT NULL AND stopped < ?",
                        (cutoff_ms,))
        self._load_sandboxes()


# ── raw file reading + rotation ──────────────────────────────────────────────

class Tail:
    """Reads complete new lines of one raw file from the saved position.

    Rotation (only once everything is read and the file is at least RAW_CAP):
      "truncate"  truncate in place (sing-box opens its log with O_APPEND, so
                  its next line starts at 0; it cannot reopen without a reload)
      "rename"    rename to <file>.old, call `reopen` (signal the writer), keep
                  reading the old file for ROTATE_DRAIN_SECONDS, then delete it
    """

    def __init__(self, store: Store, path: Path, mode: str, reopen=None):
        self.store, self.path, self.mode, self.reopen = store, path, mode, reopen
        self.old_path = Path(str(path) + ".old")
        self.fh = None
        self.inode = None
        self.offset = 0
        self.reading_old = False      # self.fh is the renamed file
        self.rotated_at = 0.0
        self.last_data = time.monotonic()
        self._open_saved()

    def _open_saved(self):
        inode, offset = self.store.position(str(self.path))
        for candidate, is_old in ((self.path, False), (self.old_path, True)):
            try:
                st = candidate.stat()
            except FileNotFoundError:
                continue
            if inode is not None and st.st_ino == inode:
                self._open(candidate, offset if offset <= st.st_size else 0)
                if is_old:            # stopped mid-rotation: finish the old file
                    self.reading_old, self.rotated_at = True, time.monotonic()
                return
        if self.path.exists():
            self._open(self.path, 0)

    def _open(self, path, offset):
        self.close()
        try:
            self.fh = open(path, "rb")
        except FileNotFoundError:
            return
        self.inode = os.fstat(self.fh.fileno()).st_ino
        self.offset = offset

    def close(self):
        if self.fh:
            self.fh.close()
        self.fh = None

    def _read(self):
        """New complete lines from self.fh; advances self.offset past them."""
        if not self.fh:
            return []
        size = os.fstat(self.fh.fileno()).st_size
        if size < self.offset:        # truncated by someone else
            self.offset = 0
        if size == self.offset:
            return []
        self.fh.seek(self.offset)
        data = self.fh.read(size - self.offset)
        end = data.rfind(b"\n")
        if end < 0:
            return []
        self.offset += end + 1
        self.last_data = time.monotonic()
        return data[:end].decode("utf-8", "replace").split("\n")

    def poll(self):
        lines = self._read()
        try:
            st = self.path.stat()
        except FileNotFoundError:
            st = None
        if self.reading_old:
            if time.monotonic() - self.rotated_at >= ROTATE_DRAIN_SECONDS:
                lines += self._read()
                self.close()
                try:
                    self.old_path.unlink()
                except FileNotFoundError:
                    pass
                self.reading_old = False
                if st:
                    self._open(self.path, 0)
                    lines += self._read()
        elif st is not None and st.st_ino != self.inode:
            # Replaced by someone else (or it appeared): finish the old, take the new.
            lines += self._read()
            self._open(self.path, 0)
            lines += self._read()
        elif self.fh and self.offset >= RAW_CAP and st and st.st_size == self.offset:
            self._rotate()
        self.save()
        return lines

    def _rotate(self):
        if self.mode == "truncate":
            # Only if nothing was written since the read (sizes equal above).
            if os.stat(self.path).st_size == self.offset:
                os.truncate(self.path, 0)
                self.offset = 0
            return
        os.replace(self.path, self.old_path)
        self.reading_old, self.rotated_at = True, time.monotonic()
        if self.reopen:
            self.reopen()

    def save(self):
        if self.fh:
            self.store.set_position(str(self.path), self.inode, self.offset)

    def idle_for(self):
        return time.monotonic() - self.last_data


# ── parsers ────────────────────────────────────────────────────────────────

class Events:
    """Turns parsed records into events; shared name lookup and dedupe."""

    def __init__(self, store: Store):
        self.store = store
        self.recent_blocked_dns = {}      # (project, name) -> ts
        self.recent_drops = {}            # flow key -> ts

    def host_for(self, project, ip, ts, sniffed=None):
        if sniffed and not is_ip(sniffed):
            return sniffed
        return self.store.name_for(project, ip, ts) or ip

    def dns_blocked(self, ts, project, name):
        key = (project, name)
        last = self.recent_blocked_dns.get(key)
        self.recent_blocked_dns[key] = ts
        if last is not None and 0 <= ts - last < DNS_BLOCK_DEDUPE_MS:
            return
        self.store.add_event(ts, project, name, None, None, None, "blocked", "dns")

    def dns_answer(self, ts, project, name, ip):
        self.store.add_answer(project, name, ip, ts)

    def dropped(self, ts, project, sandbox_id, src, sport, ip, port, proto):
        key = (sandbox_id, src, sport, ip, port, proto)
        last = self.recent_drops.get(key)
        self.recent_drops[key] = ts
        if last is not None and 0 <= ts - last < DROP_DEDUPE_MS:
            return
        self.store.add_event(ts, project, self.host_for(project, ip, ts), ip, port, proto,
                             "blocked", "nft")

    def connection(self, ts, project, ip, port, proto, name, status):
        self.store.add_event(ts, project, self.host_for(project, ip, ts, name), ip, port,
                             proto, status, "singbox")

    def forget_old(self, ts):
        for table, keep in ((self.recent_blocked_dns, DNS_BLOCK_DEDUPE_MS),
                            (self.recent_drops, DROP_DEDUPE_MS)):
            for k in [k for k, t in table.items() if ts - t > keep]:
                del table[k]


# sing-box: "<zone> <date> <time> <LEVEL> [<id> <elapsed>] <message>"
SB_LINE = re.compile(r"^(\S+) (\S+) (\S+) \w+ \[(\d+) [^\]]*\] (.*)$")
SB_INBOUND = re.compile(r"^inbound/tun\[[^\]]*\]: inbound (packet )?connection (from|to) (\S+)$")
SB_SNIFFED = re.compile(r"^router: sniffed (?:packet )?protocol: [^,]+, domain: ([^,\s]+)")
SB_REJECT = re.compile(r"^router: match\[\d+\].* => reject$")
SB_OUTBOUND = re.compile(r"^outbound/\S+: outbound (?:packet )?connection\b")


class SingboxParser:
    def __init__(self, events: Events):
        self.events = events
        self.store = events.store
        self.conns = {}               # connection id -> state
        self._ts_cache = (None, 0)

    def _ts(self, zone, date, clock):
        key = (zone, date, clock)
        if self._ts_cache[0] != key:
            dt = datetime.strptime(f"{date} {clock} {zone}", "%Y-%m-%d %H:%M:%S %z")
            self._ts_cache = (key, int(dt.timestamp() * 1000))
        return self._ts_cache[1]

    def feed(self, line):
        m = SB_LINE.match(line)
        if not m:
            return
        zone, date, clock, cid, msg = m.groups()
        im = SB_INBOUND.match(msg)
        if im:
            packet, direction, hostport = im.groups()
            if direction == "from":
                ip, _ = split_hostport(hostport)
                self.conns[cid] = {"ts": self._ts(zone, date, clock), "src": ip,
                                   "proto": "udp" if packet else "tcp",
                                   "dst": None, "port": None, "name": None}
            elif cid in self.conns:
                self.conns[cid]["dst"], self.conns[cid]["port"] = split_hostport(hostport)
            return
        state = self.conns.get(cid)
        if state is None:
            return
        sm = SB_SNIFFED.match(msg)
        if sm:
            name = sm.group(1)
            if name.count(":") == 1:          # HTTP Host with a port
                name = name.split(":")[0]
            state["name"] = name.strip("[]").lower()
            return
        if SB_REJECT.match(msg):
            self._event(self.conns.pop(cid), "blocked_name")
        elif SB_OUTBOUND.match(msg):
            self._event(self.conns.pop(cid), "allowed")

    def _event(self, state, status):
        if not state["dst"]:
            return
        project = self.store.project_for(state["ts"], address=state["src"])
        if project is None:
            return                     # not from a sandbox (e.g. the gateway itself)
        self.events.connection(state["ts"], project, state["dst"], state["port"],
                               state["proto"], state["name"], status)

    def forget_old(self, ts):
        for cid in [c for c, s in self.conns.items() if ts - s["ts"] > CONN_STATE_MS]:
            del self.conns[cid]


# dnsmasq log-queries=extra: "<Mon> <day> <time> dnsmasq[pid]: <n> <client>/<port> <what>"
DM_LINE = re.compile(r"^(\w{3} +\d+ \d\d:\d\d:\d\d) dnsmasq\[\d+\]: (\d+) (\S+) (.*)$")
DM_QUERY = re.compile(r"^query\[(\w+)\] (\S+) from ")
DM_REPLY = re.compile(r"^reply (\S+) is (\S+)$")
DM_BLOCKED = re.compile(r"^config (\S+) is NXDOMAIN$")
# builtin filter: "<unix ms> <source> <qtype> <name> NXDOMAIN" / "... ok <ip>,<ip>"
# (lines from before per-project filters have no <source>)
BI_LINE = re.compile(r"^(\d+) (?:(\S+) )?(\S+) (\S+) (NXDOMAIN|ok)(?: (\S+))?$")


def dnsmasq_time(stamp: str, now: float | None = None) -> int:
    """dnsmasq's 'Dec  8 04:42:56' (local time, no year) -> unix ms. A time in the
    future means the line is from last year (read on 1 Jan, written 31 Dec)."""
    now = time.time() if now is None else now
    year = time.localtime(now).tm_year
    t = time.mktime(time.strptime(f"{year} {stamp}", "%Y %b %d %H:%M:%S"))
    if t > now + 86400:
        t = time.mktime(time.strptime(f"{year - 1} {stamp}", "%Y %b %d %H:%M:%S"))
    return int(t * 1000)


class DnsParser:
    """One per dns-<key>.log (both DNS filters). The project of a line is the
    one of the sandbox that asked (its tunnel address in the line). Lines
    without an address (logs of the per-sandbox design, dns-<sandbox-id>.log)
    use the file's sandbox id."""

    def __init__(self, events: Events, key: str):
        self.events, self.store, self.key = events, events.store, key
        self.queries = {}             # dnsmasq query number -> asked name

    def _project(self, ts, source=None):
        if source:
            return self.store.project_for(ts, address=source.split("/")[0])
        return self.store.project_for(ts, sandbox_id=self.key)

    def feed(self, line):
        m = BI_LINE.match(line)
        if m:
            ts, source, _, name, result, ips = m.groups()
            ts = int(ts)
            project = self._project(ts, source)
            if project is None:
                return
            if result == "NXDOMAIN":
                self.events.dns_blocked(ts, project, name)
            else:
                for ip in (ips or "").split(","):
                    if ip:
                        self.events.dns_answer(ts, project, name, ip)
            return
        m = DM_LINE.match(line)
        if not m:
            return
        stamp, num, client, what = m.groups()
        qm = DM_QUERY.match(what)
        if qm:
            self.queries[num] = qm.group(2).lower()
            if len(self.queries) > 10000:
                self.queries.pop(next(iter(self.queries)))
            return
        rm = DM_REPLY.match(what)
        if rm:
            if not is_ip(rm.group(2)):
                return                 # NXDOMAIN, NODATA, <CNAME>
            ts = dnsmasq_time(stamp)
            project = self._project(ts, client)
            if project is not None:
                # The asked name, not the CNAME target: that is what the
                # allowlist has and what the client used.
                name = self.queries.get(num, rm.group(1).lower())
                self.events.dns_answer(ts, project, name, rm.group(2))
            return
        bm = DM_BLOCKED.match(what)
        if bm:
            ts = dnsmasq_time(stamp)
            project = self._project(ts, client)
            if project is not None:
                self.events.dns_blocked(ts, project, bm.group(1).lower())
            self.queries.pop(num, None)


NFT_PROTO = {6: "tcp", 17: "udp"}


class NftParser:
    """ulogd2 JSON lines: one per connection dropped by the address check."""

    def __init__(self, events: Events):
        self.events, self.store = events, events.store

    def feed(self, line):
        try:
            rec = json.loads(line)
        except ValueError:
            return
        prefix = (rec.get("oob.prefix") or "").split()
        if len(prefix) != 2 or prefix[0] != "D":
            return
        key = prefix[1]               # pNN (project slot); a sandbox id in old logs
        ts = int(rec.get("oob.time.sec", 0)) * 1000 + int(rec.get("oob.time.usec", 0)) // 1000
        src = rec.get("src_ip")
        project = (self.store.project_for(ts, address=src) if src else None) \
            or self.store.project_for(ts, sandbox_id=key)
        ip = rec.get("dest_ip")
        if project is None or not ip:
            return
        proto = NFT_PROTO.get(rec.get("ip.protocol"), str(rec.get("ip.protocol", "")))
        self.events.dropped(ts, project, key, src, rec.get("src_port"),
                            ip, rec.get("dest_port"), proto)


# ── main loop ───────────────────────────────────────────────────────────────

class NetLog:
    def __init__(self, log_dir: Path = LOG_DIR, sandboxes_file: Path = SANDBOXES_FILE,
                 db_file: Path = DB_FILE):
        self.log_dir, self.sandboxes_file = Path(log_dir), Path(sandboxes_file)
        self.store = Store(Path(db_file))
        self.events = Events(self.store)
        self.sandboxes_mtime = None
        self.current_ids = set()
        self.last_expire = 0.0
        self.store.begin()
        self._sync_sandboxes()
        self.singbox = (Tail(self.store, self.log_dir / SINGBOX_LOG, "truncate"),
                        SingboxParser(self.events))
        self.nft = (Tail(self.store, self.log_dir / NFT_LOG, "rename",
                         reopen=lambda: signal_processes("ulogd", signal.SIGHUP)),
                    NftParser(self.events))
        self.dns = {}                 # file key (pNN) -> (Tail, DnsParser)
        self.store.commit()

    def _sync_sandboxes(self):
        try:
            mtime = self.sandboxes_file.stat().st_mtime_ns
        except FileNotFoundError:
            mtime = 0
        if mtime == self.sandboxes_mtime:
            return
        try:
            entries = json.loads(self.sandboxes_file.read_text()) if mtime else []
        except (OSError, ValueError):
            return                    # being written: next round
        if not isinstance(entries, list):
            return
        self.sandboxes_mtime = mtime
        self.current_ids = {e.get("id") for e in entries}
        self.store.sync_sandboxes(entries, now_ms())

    def _dns_tails(self):
        for path in self.log_dir.glob(DNS_GLOB):
            sid = path.name[4:-4]
            if sid not in self.dns:
                self.dns[sid] = (Tail(self.store, path, "rename",
                                      reopen=lambda: signal_processes("dnsmasq", signal.SIGUSR2)),
                                 DnsParser(self.events, sid))
        return self.dns

    def run_once(self):
        self.store.begin()
        try:
            self._sync_sandboxes()
            # DNS first: a connection's name comes from the lookup before it.
            for sid, (tail, parser) in list(self._dns_tails().items()):
                for line in tail.poll():
                    parser.feed(line)
                if (sid not in self.current_ids and not tail.reading_old
                        and tail.idle_for() > IDLE_DELETE_SECONDS):
                    self._drop_dns(sid)
            for tail, parser in (self.nft, self.singbox):
                for line in tail.poll():
                    parser.feed(line)
            ts = now_ms()
            self.events.forget_old(ts)
            self.singbox[1].forget_old(ts)
            if time.monotonic() - self.last_expire >= RETENTION_EVERY:
                self.last_expire = time.monotonic()
                self.store.expire(ts - int(RETENTION_DAYS * 86400 * 1000))
            self.store.commit()
        except BaseException:
            self.store.db.execute("ROLLBACK")
            raise

    def _drop_dns(self, sid):
        """The sandbox stopped and its DNS log is read: delete the log."""
        tail, _ = self.dns.pop(sid)
        tail.close()
        for p in (tail.path, tail.old_path):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
        self.store.drop_position(str(tail.path))


running = True


def _stop(signum, frame):
    global running
    running = False


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s netlog %(levelname)s %(message)s")
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    netlog = NetLog()
    log.info("network log: %s (raw logs in %s, %g days kept)", DB_FILE, LOG_DIR, RETENTION_DAYS)
    while running:
        try:
            netlog.run_once()
        except sqlite3.OperationalError as e:      # e.g. locked by a writer from outside
            # Rolled back: start again from the saved positions, so the lines
            # of the failed round are read again, not skipped.
            log.warning("database: %s; retrying", e)
            netlog.store.db.close()
            time.sleep(POLL_SECONDS)
            netlog = NetLog()
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log.exception("netlog failed")
        sys.exit(1)
