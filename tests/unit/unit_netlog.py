#!/usr/bin/env python3
"""Offline check of netlog.py (network log): raw gateway log lines in, events
in netlog.db out. No gateway or sandbox needed; the lines are the formats
captured from sing-box 1.14 (debug), dnsmasq 2.90 (log-queries=extra), the
builtin DNS filter and ulogd2 JSON (network_log_plan.md, "Raw line formats").

Cases:
  1. allowed TCP (TLS name), allowed QUIC, blocked (name) TLS and QUIC,
     HTTP Host with a port, connection by IP named from the DNS answer
  2. blocked lookup (dnsmasq NXDOMAIN): A + AAAA count once, no port
  3. nftables drop: retransmissions count once; named from the DNS answer
  4. builtin DNS filter lines
  5. two sandboxes of one project share its log; other project sees nothing
  6. reuse: a stopped sandbox's id and address given to another project
  7. restart: a new netlog on the same database neither skips nor repeats
  8. rotation: sing-box log truncated, DNS log renamed and drained
  9. retention: old events deleted
"""
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True     # keep egress/gateway/scripts free of __pycache__

ROOT = Path(__file__).resolve().parents[2]   # tests/unit -> the repo
spec = importlib.util.spec_from_file_location("netlog", ROOT / "egress/gateway/scripts/netlog.py")
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)

tmp = Path(tempfile.mkdtemp(prefix="nrt-netlog-"))
LOGS = tmp / "logs"
LOGS.mkdir()
SBX = tmp / "sandboxes.json"
DB = tmp / "netlog.db"

clock = [time.time() * 1000 // 1000 * 1000]          # whole seconds, ms
nl.now_ms = lambda: int(clock[0])
signals = []
nl.signal_processes = lambda comm, sig: signals.append(comm)

failures = []


def check(name, got, want):
    ok = got == want
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"\n      got  {got!r}\n      want {want!r}"))
    if not ok:
        failures.append(name)


def sandboxes(*entries):
    SBX.write_text(json.dumps([{"id": i, "project": p, "wg_address": a, "wg_public_key": "k",
                                "wg6_address": a6} for i, p, a, a6 in entries]))
    os.utime(SBX, ns=(int(clock[0] * 1e6), int(clock[0] * 1e6)))


def sb_time(ms):
    return time.strftime("%z %Y-%m-%d %H:%M:%S", time.localtime(ms / 1000))


def dm_time(ms):
    t = time.localtime(ms / 1000)
    return time.strftime("%b ", t) + f"{t.tm_mday:2d}" + time.strftime(" %H:%M:%S", t)


def append(name, lines):
    with open(LOGS / name, "a") as fh:
        fh.write("".join(line + "\n" for line in lines))


def singbox_conn(cid, src, dst, name=None, *, udp=False, outcome="allowed", proto="tls"):
    t, p = sb_time(clock[0]), "packet " if udp else ""
    lines = [f"{t} INFO [{cid} 0ms] inbound/tun[tun-in]: inbound {p}connection from {src}",
             f"{t} INFO [{cid} 0ms] inbound/tun[tun-in]: inbound {p}connection to {dst}",
             f"{t} DEBUG [{cid} 0ms] router: match[0] => sniff"]
    if name:
        lines.append(f"{t} DEBUG [{cid} 1ms] router: sniffed {p}protocol: {proto}, domain: {name}"
                     + (", client: firefox" if udp else ""))
    if outcome == "allowed":
        lines.append(f"{t} DEBUG [{cid} 1ms] router: match[1] rule_set=[x] => route(direct)")
        lines.append(f"{t} INFO [{cid} 1ms] outbound/direct[direct]: outbound "
                     + ("packet connection" if udp else f"connection to {dst}"))
    else:
        lines.append(f"{t} DEBUG [{cid} 1ms] router: match[2] protocol=[http tls quic] "
                     "domain_regex=[^[^:]*[^0-9.:][^:]*$] => reject")
        if not udp:
            lines.append(f"{t} DEBUG [{cid} 1ms] connection: connection closed: rejected")
    append("singbox.log", lines)


def dnsmasq(key, n, name, answers=None, qtype="A", client="10.100.0.2"):
    """Lines of the project's dnsmasq (dns-<key>.log, key = pNN), asked by `client`."""
    t = dm_time(clock[0])
    pre = f"{t} dnsmasq[41]: {n} {client}/5000"
    lines = [f"{pre} query[{qtype}] {name} from {client}"]
    if answers is None:
        lines.append(f"{pre} config {name} is NXDOMAIN")
    else:
        lines.append(f"{pre} forwarded {name} to 127.0.0.1#5300")
        for ip in answers:
            lines.append(f"{pre} reply {name} is {ip}")
    append(f"dns-{key}.log", lines)


def nft_drop(key, src, sport, dst, dport, proto=6):
    append("nft-drops.json", [json.dumps({
        "oob.prefix": f"D {key} ", "oob.time.sec": int(clock[0] // 1000), "oob.time.usec": 5000,
        "ip.protocol": proto, "src_ip": src, "src_port": sport, "dest_ip": dst, "dest_port": dport})])


def rows(project):
    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    out = db.execute("SELECT host, port, status, COUNT(*) FROM events WHERE project = ? "
                     "GROUP BY host, port, status ORDER BY host, port, status", (project,)).fetchall()
    db.close()
    return out


def tick(netlog, seconds=1):
    clock[0] += seconds * 1000
    netlog.run_once()


A, B, C = "--proj-a--", "--proj-b--", "--proj-c--"
sandboxes(("abc", A, "10.100.0.2", "fd10:100::2"), ("def", A, "10.100.0.3", None),
          ("ghi", B, "10.100.0.4", None))
log = nl.NetLog(LOGS, SBX, DB)

# 1. sing-box connections
dnsmasq("p01", 1, "api.example.com", ["93.184.216.34"])
tick(log, 0)
singbox_conn(1, "10.100.0.2:40000", "93.184.216.34:443", "api.example.com")
singbox_conn(2, "[fd10:100::2]:40001", "[2606:4700::1]:443", "cloudflare-quic.com", udp=True, proto="quic")
singbox_conn(3, "10.100.0.2:40002", "93.184.216.34:443", "evil.example.net", outcome="reject")
singbox_conn(4, "10.100.0.2:40003", "93.184.216.34:443", "www.google.com", udp=True, proto="quic",
             outcome="reject")
singbox_conn(5, "10.100.0.2:40004", "93.184.216.34:8080", "api.example.com:8080", proto="http")
singbox_conn(6, "10.100.0.2:40005", "93.184.216.34:22")                 # by IP, no name sent
singbox_conn(7, "10.100.0.2:40006", "1.1.1.1:22")                       # never looked up
singbox_conn(8, "127.0.0.1:40007", "1.1.1.1:53")                        # not a sandbox
tick(log)
check("1 sing-box events", rows(A), [
    ("1.1.1.1", 22, "allowed", 1),
    ("api.example.com", 22, "allowed", 1),
    ("api.example.com", 443, "allowed", 1),
    ("api.example.com", 8080, "allowed", 1),
    ("cloudflare-quic.com", 443, "allowed", 1),
    ("evil.example.net", 443, "blocked_name", 1),
    ("www.google.com", 443, "blocked_name", 1)])

# 2. blocked lookup, A + AAAA once
dnsmasq("p01", 2, "blocked.test")
dnsmasq("p01", 3, "blocked.test", qtype="AAAA")
tick(log)
check("2 DNS blocked once, no port",
      [r for r in rows(A) if r[0] == "blocked.test"], [("blocked.test", None, "blocked", 1)])

# 3. nftables drop with retransmissions; named from the DNS answer
nft_drop("p01", "10.100.0.2", 50000, "93.184.216.34", 9999)
tick(log)
nft_drop("p01", "10.100.0.2", 50000, "93.184.216.34", 9999)            # SYN retransmission
nft_drop("p01", "10.100.0.2", 50001, "198.51.100.7", 53, proto=17)
tick(log)
check("3 nftables drops", [r for r in rows(A) if r[2] == "blocked" and r[1]], [
    ("198.51.100.7", 53, "blocked", 1), ("api.example.com", 9999, "blocked", 1)])

# 4. builtin DNS filter lines (sandbox def, same project A, same file as abc)
append("dns-p01.log", [f"{nl.now_ms()} 10.100.0.3 A pkg.example.org ok 203.0.113.5,203.0.113.6",
                       f"{nl.now_ms()} 10.100.0.3 AAAA denied.example.org NXDOMAIN"])
tick(log)
singbox_conn(9, "10.100.0.3:40010", "203.0.113.6:80")
tick(log)
check("4 builtin lines + 5 second sandbox of the project",
      [r for r in rows(A) if r[0] in ("pkg.example.org", "denied.example.org")],
      [("denied.example.org", None, "blocked", 1), ("pkg.example.org", 80, "allowed", 1)])
check("5 other project sees nothing", rows(B), [])

# 5b. one project file, lines of several sandboxes and projects: the address decides
dnsmasq("p01", 4, "def-blocked.test", client="10.100.0.3")      # A's second sandbox
dnsmasq("p01", 5, "b-blocked.test", client="10.100.0.4")        # B (slot reused later)
nft_drop("p02", "10.100.0.4", 50002, "198.51.100.8", 25)
# Logs of the per-sandbox design: no address in the line, the file name is the sandbox id.
append("dns-ghi.log", [f"{nl.now_ms()} A old-format.test NXDOMAIN"])
nft_drop("ghi", "", 50003, "198.51.100.9", 26)
tick(log)
check("5b line's address decides the project (A)",
      [r for r in rows(A) if r[0] == "def-blocked.test"], [("def-blocked.test", None, "blocked", 1)])
check("5b line's address decides the project (B)", rows(B), [
    ("198.51.100.8", 25, "blocked", 1), ("198.51.100.9", 26, "blocked", 1),
    ("b-blocked.test", None, "blocked", 1), ("old-format.test", None, "blocked", 1)])

# 6. reuse: abc stops; a project C sandbox gets id abc and the same address
sandboxes(("def", A, "10.100.0.3", None), ("ghi", B, "10.100.0.4", None))
tick(log, 5)
sandboxes(("abc", C, "10.100.0.2", None), ("def", A, "10.100.0.3", None),
          ("ghi", B, "10.100.0.4", None))
tick(log, 5)
singbox_conn(10, "10.100.0.2:40020", "93.184.216.34:443", "reused.example.com")
dnsmasq("p03", 1, "c-blocked.test")
tick(log)
check("6 reuse: new owner gets the events", rows(C), [
    ("c-blocked.test", None, "blocked", 1), ("reused.example.com", 443, "allowed", 1)])
check("6 reuse: old owner unchanged",
      [r for r in rows(A) if r[0] in ("c-blocked.test", "reused.example.com")], [])

# 7. restart: lines written while netlog is down are read once
before = sum(r[3] for r in rows(C))
singbox_conn(11, "10.100.0.2:40021", "93.184.216.34:443", "reused.example.com")
log.store.db.close()
log = nl.NetLog(LOGS, SBX, DB)
tick(log)
tick(log)
check("7 restart: no lost or repeated lines", sum(r[3] for r in rows(C)), before + 1)

# 8. rotation
nl.RAW_CAP = 1                       # rotate as soon as read
singbox_conn(12, "10.100.0.2:40022", "93.184.216.34:443", "reused.example.com")
dnsmasq("p03", 2, "rot1.test")
tick(log)
check("8 sing-box log truncated", (LOGS / "singbox.log").stat().st_size, 0)
check("8 DNS log renamed, writer signalled", ((LOGS / "dns-p03.log.old").exists(), "dnsmasq" in signals),
      (True, True))
dnsmasq_old = LOGS / "dns-p03.log.old"
with open(dnsmasq_old, "a") as fh:   # the writer had not reopened yet
    fh.write(f"{dm_time(clock[0])} dnsmasq[41]: 3 10.100.0.2/5 config rot2.test is NXDOMAIN\n")
dnsmasq("p03", 4, "rot3.test")       # after reopen: the new file
singbox_conn(13, "10.100.0.2:40023", "93.184.216.34:443", "reused.example.com")
tick(log)
tick(log, nl.ROTATE_DRAIN_SECONDS + 1)
time.sleep(nl.ROTATE_DRAIN_SECONDS + 0.2)   # the drain timer is monotonic
tick(log)
check("8 rotation: nothing lost", [r[0] for r in rows(C) if r[0].startswith("rot")],
      ["rot1.test", "rot2.test", "rot3.test"])
check("8 rotation: old file deleted", dnsmasq_old.exists(), False)
check("8 sing-box after truncate", [r[3] for r in rows(C) if r[0] == "reused.example.com"], [4])

# 9. retention
nl.RAW_CAP = 20 * 1024 * 1024
log.store.begin()
log.store.expire(nl.now_ms() + 1)
log.store.commit()
check("9 retention", (rows(A), rows(C)), ([], []))

print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all passed'}")
sys.exit(1 if failures else 0)
