"""DNS filter, single-process variant (DNS_FILTER=builtin, the default).

One DNS filter for all projects, built into the gateway controller (no extra
process), instead of one dnsmasq per project
(dns_filter_dnsmasq.py). nftables redirects all DNS (port 53, any address,
UDP/TCP) from every sandbox to this filter on BUILTIN_PORT. The redirect keeps the
source address, so the filter knows which sandbox, and so which project, asked.
Per query:

  1. The name must be in that project's domain allowlist (plan.resolves).
     Otherwise: NXDOMAIN, nothing is sent upstream.
  2. The query goes to sing-box's DNS (127.0.0.1:5300), which does the upstream
     (DNS-over-TLS), the HTTPS/SVCB blanking and the local names. Over the
     transport the client used: a UDP answer too large for UDP comes back
     truncated (TC) and is passed on as it is, so the client asks again over
     TCP, and that query goes upstream over TCP and gets the whole answer.
  3. Every A/AAAA address in the answer is added to the project's nftables set
     for the asked name's port group (plan.group_for) BEFORE the answer is sent,
     so the client cannot connect before the address check knows the address.
     The answer may be a CNAME chain: the asked name decides, not the A owner.
  4. The address expires when the answer does: its record's TTL plus
     TTL_GRACE_SECONDS (for TTL 0/1 answers and clients that connect a moment
     after the lookup). A later answer renews it; a later answer with less
     time left (the set is shared by the project's sandboxes) does not shorten
     what an earlier answer gave.

Isolation: every query runs in its own thread. A query that fails is answered
SERVFAIL (and logged with its project); the other queries are not affected. An
address that cannot be added to the firewall's set is not handed out
(SERVFAIL). A sandbox may have at most MAX_INFLIGHT_PER_SOURCE queries in
progress, so one sandbox cannot use up the threads of the others. A server
thread that exits is started again.

Same rules and nftables sets as the dnsmasq variant (address_check.ProjectPlan);
the cost does not grow with the number of sandboxes. Set elements are added
through libnftables (python3-nftables), about 0.03 ms each.

Network log: each blocked query and each allowed A/AAAA answer is appended to
the project's dns-pNN.log (read by netlog.py), one line each, with the asking
sandbox's tunnel address:
  <unix ms> <source> <qtype> <name> NXDOMAIN
  <unix ms> <source> <qtype> <name> ok <address>,<address>...
The file is opened for every line, so renaming it (rotation) needs no signal.
"""
from __future__ import annotations

import ipaddress
import logging
import math
import socket
import socketserver
import struct
import threading
import time
from pathlib import Path

import address_check as addr

log = logging.getLogger("egress-controller")

BUILTIN_PORT = 5299                 # below the dnsmasq ports (5300 + slot)
UPSTREAM = ("127.0.0.1", addr.DNS_UPSTREAM_PORT)
UPSTREAM_TIMEOUT = 5.0
QTYPE_A, QTYPE_AAAA = 1, 28
# An address stays allowed for its DNS record's TTL plus this.
TTL_GRACE_SECONDS = 5
# Queries one sandbox may have in progress; more are dropped (the client retries).
MAX_INFLIGHT_PER_SOURCE = 32


# ── minimal DNS wire format ──────────────────────────────────────────────

def _skip_name(data: bytes, pos: int) -> int:
    while True:
        length = data[pos]
        if length == 0:
            return pos + 1
        if length & 0xC0 == 0xC0:
            return pos + 2
        pos += length + 1


def parse_question(data: bytes):
    """(qname lowercase without trailing dot, qtype, end offset of the question)."""
    if len(data) < 12 or struct.unpack(">H", data[4:6])[0] != 1:
        raise ValueError("need exactly one question")
    labels, pos = [], 12
    while True:
        length = data[pos]
        if length == 0:
            pos += 1
            break
        if length & 0xC0:
            raise ValueError("compressed question name")
        labels.append(data[pos + 1:pos + 1 + length].decode("ascii").lower())
        pos += length + 1
    qtype = struct.unpack(">H", data[pos:pos + 2])[0]
    return ".".join(labels), qtype, pos + 4


def answer_records(data: bytes):
    """[(address, ttl)] of the A/AAAA records in the answer section (any owner
    name: CNAME chains). An address listed twice keeps its longest TTL."""
    ancount = struct.unpack(">H", data[6:8])[0]
    pos = _skip_name(data, 12) + 4
    out = {}
    for _ in range(ancount):
        pos = _skip_name(data, pos)
        rtype, _, ttl, rdlen = struct.unpack(">HHIH", data[pos:pos + 10])
        pos += 10
        rdata = data[pos:pos + rdlen]
        address = None
        if rtype == QTYPE_A and rdlen == 4:
            address = str(ipaddress.IPv4Address(rdata))
        elif rtype == QTYPE_AAAA and rdlen == 16:
            address = str(ipaddress.IPv6Address(rdata))
        if address:
            out[address] = max(out.get(address, 0), ttl & 0x7FFFFFFF)  # RFC 2181: top bit 0
        pos += rdlen
    return list(out.items())


def answer_addresses(data: bytes):
    """A/AAAA addresses in the answer section (any owner name: CNAME chains)."""
    return [address for address, _ in answer_records(data)]


def error_reply(query: bytes, qend: int, rcode: int) -> bytes:
    """Reply to `query` with `rcode` and no records: same id, question echoed."""
    rd = query[2] & 0x01
    flags = struct.pack(">BB", 0x80 | rd, 0x80 | rcode)  # QR, RD copied; RA, RCODE
    return query[:2] + flags + struct.pack(">HHHH", 1, 0, 0, 0) + query[12:qend]


def nxdomain(query: bytes, qend: int) -> bytes:
    """NXDOMAIN reply to `query` (the name is not allowed)."""
    return error_reply(query, qend, 3)


def servfail(query: bytes, qend: int) -> bytes:
    """SERVFAIL reply to `query` (the filter could not answer it)."""
    return error_reply(query, qend, 2)


def _recv_exact(sock, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise OSError("connection closed")
        data += chunk
    return data


def ask_upstream(query: bytes, tcp: bool) -> bytes:
    """sing-box's answer to `query`, over the same transport as the client."""
    if tcp:
        with socket.create_connection(UPSTREAM, timeout=UPSTREAM_TIMEOUT) as up:
            up.sendall(struct.pack(">H", len(query)) + query)
            length = struct.unpack(">H", _recv_exact(up, 2))[0]
            return _recv_exact(up, length)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as up:
        up.settimeout(UPSTREAM_TIMEOUT)
        up.sendto(query, UPSTREAM)
        return up.recv(65535)


# ── the filter ────────────────────────────────────────────────────────────

class BuiltinFilter:
    name = "builtin"

    def __init__(self, *, listen4, listen6, has_ipv6, log_dir=None, port=BUILTIN_PORT):
        self.log_dir = Path(log_dir) if log_dir else None
        self.listen4 = listen4
        self.listen6 = listen6 if has_ipv6 else None
        self.port = port
        self.lock = threading.Lock()
        self.by_source = {}         # sandbox tunnel address -> its project's ProjectPlan
        self.servers = []
        self.threads = []
        import nftables             # python3-nftables (libnftables binding)
        self.nft = nftables.Nftables()
        self.nft_lock = threading.Lock()
        # (set, address) -> when it expires (time.monotonic()), as last added.
        self.expiry = {}
        self.inflight = {}          # source address -> queries in progress
        self.inflight_lock = threading.Lock()
        self.factories = []         # (thread index -> how to start that server again)

    # ── interface used by controller.py (same as DnsmasqFilter) ──
    def ports(self, plans: dict) -> dict:
        return {project: self.port for project in plans}

    def apply(self, plans: dict):
        by_source = {}
        for plan in plans.values():
            for _, address in plan.addresses():
                by_source[address] = plan
        with self.lock:
            self.by_source = by_source
        # The update may have emptied or recreated sets: what was added before
        # may be gone, so the next answer adds it again whatever its TTL.
        with self.nft_lock:
            self.expiry = {}

    def out_of_sync(self, plans: dict) -> list:
        """[(project or None, text)]: what differs from `plans`: every sandbox
        address answered with its project's current plan, and no other address."""
        want = {address: plan for plan in plans.values() for _, address in plan.addresses()}
        with self.lock:
            have = dict(self.by_source)
        problems = [(p.project, f"builtin DNS filter: {a} not answered with project "
                                f"{p.project}'s rules")
                    for a, p in want.items() if have.get(a) is not p]
        problems += [(None, f"builtin DNS filter: still answers removed address {a}")
                     for a in have if a not in want]
        return problems

    def check(self) -> list:
        """Start again any server thread that exited. [(None, text)] only if
        that fails: the filter serves every project."""
        problems = []
        for i, thread in enumerate(self.threads):
            if thread.is_alive():
                continue
            log.warning("built-in DNS filter: server thread %s exited; starting it again",
                        thread.name)
            try:
                self.servers[i].server_close()
            except OSError:
                pass
            try:
                self.servers[i], self.threads[i] = self.factories[i]()
            except OSError as e:
                problems.append((None, f"built-in DNS filter: cannot start {thread.name} "
                                       f"again: {e}"))
        return problems

    def stop(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()

    # ── query handling ──
    def _learn(self, plan, group, records) -> bool:
        """Add each (address, ttl) to the group's set with the timeout TTL +
        TTL_GRACE_SECONDS, or with the time it still has if an earlier answer
        gave it longer (adding an address again sets its timer to the given
        value, shorter or not). Always added, so an address that is gone from
        the set (emptied by an update or by hand) is there again."""
        if not records:
            return True
        now = time.monotonic()
        ok = True
        with self.nft_lock:
            if len(self.expiry) > 100_000:
                self.expiry = {k: t for k, t in self.expiry.items() if t > now}
            by_set = {}
            for address, ttl in records:
                name = plan.dns_set(group, "6" if ":" in address else "4")
                left = math.ceil(self.expiry.get((name, address), 0) - now)
                timeout = max(ttl + TTL_GRACE_SECONDS, left)
                by_set.setdefault(name, []).append((address, timeout))
            for name, items in by_set.items():
                elements = ", ".join(f"{a} timeout {t}s" for a, t in items)
                cmd = f"add element inet {addr.TABLE} {name} {{ {elements} }}"
                rc, _, err = self.nft.cmd(cmd)
                if rc != 0:
                    log.warning("built-in DNS filter: %s failed: %s", cmd, err.strip())
                    ok = False
                    continue
                for a, t in items:
                    self.expiry[(name, a)] = now + t
        return ok

    def _log(self, plan, source, qtype, qname, result):
        """One network-log line (see the module docstring). Never raises."""
        if self.log_dir is None:
            return
        kind = {QTYPE_A: "A", QTYPE_AAAA: "AAAA"}.get(qtype, f"TYPE{qtype}")
        line = f"{int(time.time() * 1000)} {source} {kind} {qname or '.'} {result}\n"
        try:
            # O_APPEND: lines from several threads never interleave.
            with open(self.log_dir / f"dns-{plan.key}.log", "a") as fh:
                fh.write(line)
        except OSError:
            pass

    def handle(self, query: bytes, source: str, tcp: bool = False) -> bytes | None:
        """The reply to one query from `source` (None: no reply). Never raises:
        a failure answers this query SERVFAIL and leaves the others alone."""
        with self.inflight_lock:
            busy = self.inflight.get(source, 0)
            if busy >= MAX_INFLIGHT_PER_SOURCE:
                return None                               # flooding: dropped, it retries
            self.inflight[source] = busy + 1
        try:
            return self._answer(query, source, tcp)
        finally:
            with self.inflight_lock:
                left = self.inflight.get(source, 1) - 1
                if left > 0:
                    self.inflight[source] = left
                else:
                    self.inflight.pop(source, None)

    def _answer(self, query: bytes, source: str, tcp: bool) -> bytes | None:
        with self.lock:
            plan = self.by_source.get(source)
        try:
            qname, qtype, qend = parse_question(query)
        except (ValueError, IndexError, UnicodeDecodeError):
            return None                                   # malformed: drop
        try:
            if plan is None:
                return nxdomain(query, qend)
            if not plan.resolves(qname):
                self._log(plan, source, qtype, qname, "NXDOMAIN")
                return nxdomain(query, qend)
            try:
                reply = ask_upstream(query, tcp)
            except OSError:
                return None                               # the client retries
            if qtype in (QTYPE_A, QTYPE_AAAA):
                group = plan.group_for(qname)
                try:
                    records = answer_records(reply)
                except (IndexError, struct.error, ValueError):
                    if group:
                        return servfail(query, qend)      # cannot learn the addresses
                    records = []
                if group and not self._learn(plan, group, records):
                    # Not handed out: the firewall does not know the address.
                    return servfail(query, qend)
                addresses = [a for a, _ in records]
                if addresses:
                    self._log(plan, source, qtype, qname, "ok " + ",".join(addresses))
            return reply
        except Exception:
            log.exception("built-in DNS filter: query %s from %s (project %s) failed",
                          qname, source, plan.project if plan else "-")
            return servfail(query, qend)

    # ── sockets ──
    def start(self):
        proxy = self

        class Udp(socketserver.BaseRequestHandler):
            def handle(self):
                data, sock = self.request
                reply = proxy.handle(data, self.client_address[0])
                if reply:
                    sock.sendto(reply, self.client_address)

        class Tcp(socketserver.BaseRequestHandler):
            def handle(self):
                conn = self.request
                conn.settimeout(10)
                try:
                    while True:
                        head = conn.recv(2)
                        if len(head) < 2:
                            return
                        length = struct.unpack(">H", head)[0]
                        data = b""
                        while len(data) < length:
                            chunk = conn.recv(length - len(data))
                            if not chunk:
                                return
                            data += chunk
                        reply = proxy.handle(data, self.client_address[0], tcp=True)
                        if not reply:
                            return
                        conn.sendall(struct.pack(">H", len(reply)) + reply)
                except OSError:
                    return

        def factory(cls, address, handler, name):
            def start_one():
                server = cls((address, proxy.port), handler)
                thread = threading.Thread(target=server.serve_forever, daemon=True, name=name)
                thread.start()
                return server, thread
            return start_one

        for family, address in ((socket.AF_INET, self.listen4), (socket.AF_INET6, self.listen6)):
            if not address:
                continue
            for base, handler in ((socketserver.UDPServer, Udp), (socketserver.TCPServer, Tcp)):
                cls = type(f"{base.__name__}{family.name}", (socketserver.ThreadingMixIn, base),
                           {"address_family": family, "allow_reuse_address": True,
                            "daemon_threads": True})
                start_one = factory(cls, address, handler,
                                    f"dns-{'udp' if base is socketserver.UDPServer else 'tcp'}-{address}")
                server, thread = start_one()
                self.servers.append(server)
                self.threads.append(thread)
                self.factories.append(start_one)
        log.info("built-in DNS filter listening on port %d (%s)", self.port,
                 ", ".join(a for a in (self.listen4, self.listen6) if a))
