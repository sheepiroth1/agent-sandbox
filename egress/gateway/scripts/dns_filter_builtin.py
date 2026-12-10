"""DNS filter, single-process variant (DNS_FILTER=builtin).

One DNS filter for all projects, built into the gateway controller (no extra
process), instead of one dnsmasq per project
(dns_filter_dnsmasq.py). nftables redirects all DNS (port 53, any address,
UDP/TCP) from every sandbox to this filter on BUILTIN_PORT. The redirect keeps the
source address, so the filter knows which sandbox, and so which project, asked.
Per query:

  1. The name must be in that project's domain allowlist (plan.resolves).
     Otherwise: NXDOMAIN, nothing is sent upstream.
  2. The query goes to sing-box's DNS (127.0.0.1:5300), which does the upstream
     (DNS-over-TLS), the HTTPS/SVCB blanking and the local names.
  3. Every A/AAAA address in the answer is added to the project's nftables set
     for the asked name's port group (plan.group_for) BEFORE the answer is sent,
     so the client cannot connect before the address check knows the address.
     The answer may be a CNAME chain: the asked name decides, not the A owner.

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


def answer_addresses(data: bytes):
    """A/AAAA addresses in the answer section (any owner name: CNAME chains)."""
    ancount = struct.unpack(">H", data[6:8])[0]
    pos = _skip_name(data, 12) + 4
    out = []
    for _ in range(ancount):
        pos = _skip_name(data, pos)
        rtype, _, _, rdlen = struct.unpack(">HHIH", data[pos:pos + 10])
        pos += 10
        rdata = data[pos:pos + rdlen]
        if rtype == QTYPE_A and rdlen == 4:
            out.append(str(ipaddress.IPv4Address(rdata)))
        elif rtype == QTYPE_AAAA and rdlen == 16:
            out.append(str(ipaddress.IPv6Address(rdata)))
        pos += rdlen
    return out


def nxdomain(query: bytes, qend: int) -> bytes:
    """NXDOMAIN reply to `query`: same id, question echoed, no records."""
    rd = query[2] & 0x01
    flags = struct.pack(">BB", 0x80 | rd, 0x80 | 3)      # QR, RD copied; RA, RCODE=3
    return query[:2] + flags + struct.pack(">HHHH", 1, 0, 0, 0) + query[12:qend]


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

    def check(self):
        dead = [t for t in self.threads if not t.is_alive()]
        if dead:
            raise RuntimeError("built-in DNS filter: server thread exited")

    def stop(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()

    # ── query handling ──
    def _learn(self, plan, group, addresses):
        if not addresses:
            return
        by_version = {"4": [], "6": []}
        for a in addresses:
            by_version["6" if ":" in a else "4"].append(a)
        for v, items in by_version.items():
            if not items:
                continue
            cmd = f"add element inet {addr.TABLE} {plan.dns_set(group, v)} {{ {', '.join(items)} }}"
            with self.nft_lock:
                rc, _, err = self.nft.cmd(cmd)
            if rc != 0:
                log.warning("built-in DNS filter: %s failed: %s", cmd, err.strip())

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

    def handle(self, query: bytes, source: str) -> bytes | None:
        with self.lock:
            plan = self.by_source.get(source)
        try:
            qname, qtype, qend = parse_question(query)
        except (ValueError, IndexError, UnicodeDecodeError):
            return None                                   # malformed: drop
        if plan is None:
            return nxdomain(query, qend)
        if not plan.resolves(qname):
            self._log(plan, source, qtype, qname, "NXDOMAIN")
            return nxdomain(query, qend)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as up:
                up.settimeout(UPSTREAM_TIMEOUT)
                up.sendto(query, UPSTREAM)
                reply = up.recv(65535)
        except OSError:
            return None                                   # the client retries
        if qtype in (QTYPE_A, QTYPE_AAAA):
            group = plan.group_for(qname)
            try:
                addresses = answer_addresses(reply)
            except (IndexError, struct.error, ValueError):
                if group:
                    return None       # cannot learn the addresses: no answer
                addresses = []
            if group:
                self._learn(plan, group, addresses)
            if addresses:
                self._log(plan, source, qtype, qname, "ok " + ",".join(addresses))
        return reply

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
                        reply = proxy.handle(data, self.client_address[0])
                        if not reply:
                            return
                        conn.sendall(struct.pack(">H", len(reply)) + reply)
                except OSError:
                    return

        for family, address in ((socket.AF_INET, self.listen4), (socket.AF_INET6, self.listen6)):
            if not address:
                continue
            for base, handler in ((socketserver.UDPServer, Udp), (socketserver.TCPServer, Tcp)):
                cls = type(f"{base.__name__}{family.name}", (socketserver.ThreadingMixIn, base),
                           {"address_family": family, "allow_reuse_address": True,
                            "daemon_threads": True})
                server = cls((address, self.port), handler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                self.servers.append(server)
                self.threads.append(thread)
        log.info("built-in DNS filter listening on port %d (%s)", self.port,
                 ", ".join(a for a in (self.listen4, self.listen6) if a))
