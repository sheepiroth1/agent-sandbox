#!/usr/bin/env python3
"""How long a DNS-learned address stays allowed, and what happens to open
connections (gateway: address_check.py, dns_filter_builtin.py).

Run by run_network_tests.py (run_address_lifetime), which adds
life.nrt.test:9113/tcp and life-b.nrt.test:9113/tcp (one DNS group) to the
project's allowlist for this test only. Server: TCP 9113 (banner, then echo).

  1. after a lookup of life.nrt.test (a raw DNS query: it prints the answer's
     TTL as "DNS_TTL <n>"), a connection is opened and held
  2. WAITING_FOR_EXPIRE: the runner checks the address's timeout is that TTL
     + 5 s (builtin filter), then empties the project's DNS sets, as when the
     address expires:
       - the held connection keeps working (it ends when the client ends it)
       - a new connection to the address is refused until the name is looked
         up again; then it works
  3. WAITING_FOR_NARROW: the runner removes life-b.nrt.test (same group):
       - the held connection is cut (its group lost a name)
       - life.nrt.test still works after a new lookup
The runner writes lifetime-<step>-done in this folder when a step is applied.
"""
import os
import socket
import struct
import time

from nrt_common import HOST4, _record, finish, tcp

PORT = 9113


def wait_for(step):
    for _ in range(60):
        if os.path.exists(f"lifetime-{step}-done"):
            return True
        time.sleep(0.5)
    _record(f"runner applied {step}", True, False, "no signal")
    return False


def echo(sock, name, want_allowed):
    try:
        sock.settimeout(4)
        sock.sendall(b"still-there\n")
        got = sock.recv(100).decode(errors="replace").strip()
        _record(name, want_allowed, got == "still-there", got or "connection closed")
    except Exception as exc:
        _record(name, want_allowed, False, type(exc).__name__)


def lookup(name):
    try:
        return socket.gethostbyname(name)
    except OSError as exc:
        return type(exc).__name__


def raw_lookup(name):
    """(address, ttl) of the first A record, asked of the sandbox's resolver."""
    server = next(l.split()[1] for l in open("/etc/resolv.conf") if l.startswith("nameserver"))
    q = struct.pack(">HHHHHH", 9, 0x0100, 1, 0, 0, 0)
    q += b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"
    q += struct.pack(">HH", 1, 1)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(5)
        s.sendto(q, (server, 53))
        r = s.recv(4096)
    pos = len(q)
    for _ in range(struct.unpack(">H", r[6:8])[0]):
        pos += 2 if r[pos] & 0xC0 == 0xC0 else r.index(b"\0", pos) - pos + 1
        rtype, _, ttl, rdlen = struct.unpack(">HHIH", r[pos:pos + 10])
        if rtype == 1 and rdlen == 4:
            return socket.inet_ntoa(r[pos + 10:pos + 14]), ttl
        pos += 10 + rdlen
    return None, None


ip, ttl = raw_lookup("life.nrt.test")
_record("life.nrt.test resolves", True, ip == HOST4, f"{ip} TTL {ttl}")
print(f"DNS_TTL {ttl}", flush=True)
held = socket.create_connection((HOST4, PORT), timeout=4)
held.recv(100)                                     # the banner
echo(held, "held connection works", True)

print("WAITING_FOR_EXPIRE", flush=True)
if wait_for("expire"):
    echo(held, "held connection keeps working after its address expired", True)
    tcp("new connection to the expired address (no lookup) is refused", HOST4, PORT, False)
    ip = lookup("life.nrt.test")
    tcp("after a new lookup, a new connection works", HOST4, PORT, ip == HOST4)

print("WAITING_FOR_NARROW", flush=True)
if wait_for("narrow"):
    echo(held, "held connection is cut once a name of its group is removed", False)
    ip = lookup("life.nrt.test")
    tcp("life.nrt.test (still listed) works after a new lookup", HOST4, PORT, ip == HOST4)
held.close()
finish()
