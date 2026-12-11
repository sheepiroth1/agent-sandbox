#!/usr/bin/env python3
"""Offline check of the builtin DNS filter's transport and isolation
(egress/gateway/scripts/dns_filter_builtin.py), against a fake upstream on
127.0.0.1 that answers UDP truncated (TC) and TCP in full, like sing-box does
for an answer too large for UDP.

  1. a query over UDP goes upstream over UDP; the truncated answer is passed
     on as it is (the client asks again over TCP)
  2. a query over TCP goes upstream over TCP and gets the whole answer; its
     addresses are learned
  3. a query that fails inside the filter is answered SERVFAIL, and the next
     query works
  4. an address that cannot be added to the firewall's set is not handed out
     (SERVFAIL)
  5. a sandbox with MAX_INFLIGHT_PER_SOURCE queries in progress: its next one
     is dropped, another sandbox's is answered
  6. a server thread that exits is started again
"""
import socket
import socketserver
import struct
import sys
import threading
import types
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "egress/gateway/scripts"))
import address_check as addr  # noqa: E402
import dns_filter_builtin as fb  # noqa: E402

checks = []


def check(name, got, want):
    checks.append((name, got, want))


def query(name, qid=0x4242):
    q = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    q += b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"
    return q + struct.pack(">HH", 1, 1)


def reply(q, addresses, truncated=False):
    flags = 0x8180 | (0x0200 if truncated else 0)
    out = q[:2] + struct.pack(">HHHHH", flags, 1, len(addresses), 0, 0) + q[12:]
    for a in addresses:
        out += b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 300, 4) + socket.inet_aton(a)
    return out


FULL = [f"192.0.2.{i}" for i in range(1, 41)]          # 40 addresses: too large for UDP
seen = []


class FakeUdp(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        seen.append("udp")
        sock.sendto(reply(data, FULL[:2], truncated=True), self.client_address)


class FakeTcp(socketserver.BaseRequestHandler):
    def handle(self):
        n = struct.unpack(">H", self.request.recv(2))[0]
        data = self.request.recv(n)
        seen.append("tcp")
        r = reply(data, FULL)
        self.request.sendall(struct.pack(">H", len(r)) + r)


udp = socketserver.ThreadingUDPServer(("127.0.0.1", 0), FakeUdp)
port = udp.server_address[1]
tcp = socketserver.ThreadingTCPServer(("127.0.0.1", port), FakeTcp)
for srv in (udp, tcp):
    threading.Thread(target=srv.serve_forever, daemon=True).start()
fb.UPSTREAM = ("127.0.0.1", port)

policy = {"exact_domains": {"big.test": addr.ac.services([443], ("tcp",))},
          "domain_suffixes": {}, "ip_port_entries": []}
plan = addr.build_plan("P", 5, [{"id": "s", "wg_address": "10.100.0.2", "wg6_address": None}],
                       policy, host_names_by_network={}, stand_in_by_real={})

f = fb.BuiltinFilter.__new__(fb.BuiltinFilter)
f.lock, f.nft_lock, f.inflight_lock = threading.Lock(), threading.Lock(), threading.Lock()
f.expiry, f.inflight, f.log_dir = {}, {}, None
f.by_source = {"10.100.0.2": plan, "10.100.0.3": plan}
sent = []
nft_ok = [True]
f.nft = types.SimpleNamespace(cmd=lambda c: (sent.append(c), (0 if nft_ok[0] else 1, "", "err"))[1])

# 1. UDP: truncated answer passed on
q = query("big.test")
r = f.handle(q, "10.100.0.2")
check("1 UDP query: upstream over UDP", seen[-1:], ["udp"])
check("1 UDP: the truncated answer (TC) is passed on", (r[2] & 0x02, struct.unpack(">H", r[6:8])[0]),
      (0x02, 2))

# 2. TCP: whole answer, all learned
sent.clear()
r = f.handle(q, "10.100.0.2", tcp=True)
check("2 TCP query: upstream over TCP", seen[-1:], ["tcp"])
check("2 TCP: the whole answer", (r[2] & 0x02, struct.unpack(">H", r[6:8])[0]), (0, 40))
check("2 TCP: every address learned", sum(c.count("192.0.2.") for c in sent), 40)

# 3. a failure inside the filter: SERVFAIL, then the next query works
real = fb.answer_records
fb.answer_records = lambda data: 1 / 0
r = f.handle(q, "10.100.0.2", tcp=True)
fb.answer_records = real
check("3 a failing query is answered SERVFAIL", (r[:2], r[3] & 0x0F), (q[:2], 2))
r = f.handle(q, "10.100.0.2", tcp=True)
check("3 the next query works", struct.unpack(">H", r[6:8])[0], 40)

# 4. the address cannot be added to the set: not handed out
nft_ok[0] = False
r = f.handle(q, "10.100.0.2", tcp=True)
nft_ok[0] = True
check("4 address not in the firewall's set -> SERVFAIL, no address", (r[3] & 0x0F, r[6:8]),
      (2, b"\x00\x00"))

# 5. per-sandbox limit
f.inflight["10.100.0.2"] = fb.MAX_INFLIGHT_PER_SOURCE
check("5 a sandbox at its limit: its query is dropped", f.handle(q, "10.100.0.2"), None)
check("5 another sandbox is still answered", f.handle(q, "10.100.0.3") is not None, True)
check("5 the counter is back where it was", f.inflight,
      {"10.100.0.2": fb.MAX_INFLIGHT_PER_SOURCE})
f.inflight = {}

# 6. a server thread that exits is started again
class Dead:
    name = "dns-udp-test"

    def is_alive(self):
        return False


started = []
f.servers, f.threads = [types.SimpleNamespace(server_close=lambda: None)], [Dead()]
f.factories = [lambda: (started.append(1), ("server", types.SimpleNamespace(
    is_alive=lambda: True, name="new")))[1]]
check("6 a dead server thread is started again, no problem reported", (f.check(), started), ([], [1]))
f.servers, f.threads = [types.SimpleNamespace(server_close=lambda: None)], [Dead()]
f.factories = [lambda: (_ for _ in ()).throw(OSError("address in use"))]
check("6 cannot start it again -> a problem for every project",
      [p for p, _ in f.check()], [None])

ok = True
for name, got, want in checks:
    status = "PASS" if got == want else "FAIL"
    ok &= got == want
    print(f"{status}  {name:<62} got={got} expected={want}")
sys.exit(0 if ok else 1)
