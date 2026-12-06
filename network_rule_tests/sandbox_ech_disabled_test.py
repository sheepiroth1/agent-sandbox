#!/usr/bin/env python3
"""ECH is turned off: the gateway's DNS returns no HTTPS/SVCB records.

ECH clients get the ECH key from the HTTPS (type 65) record. Without it they send
the real name in the TLS SNI, which the domain allowlist can check; nothing is
decrypted. Cloudflare publishes an ECH key for crypto.cloudflare.com.
"""
import random
import socket
import struct

from nrt_common import _record, finish

NAMESERVER = next(l.split()[1] for l in open("/etc/resolv.conf") if l.startswith("nameserver"))
TYPES = {"A": 1, "HTTPS": 65, "SVCB": 64}


def query(name, qtype):
    """Raw DNS query to the gateway. Returns (rcode, [(type, rdata), ...])."""
    qid = random.randint(0, 0xFFFF)
    packet = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    packet += b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"
    packet += struct.pack(">HH", TYPES[qtype], 1)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(4)
        s.sendto(packet, (NAMESERVER, 53))
        data = s.recv(4096)
    rcode = data[3] & 0x0F
    ancount = struct.unpack(">H", data[6:8])[0]
    pos = 12
    while data[pos]:                       # skip the question name
        pos += data[pos] + 1
    pos += 5
    answers = []
    for _ in range(ancount):
        if data[pos] & 0xC0 == 0xC0:       # compressed name
            pos += 2
        else:
            while data[pos]:
                pos += data[pos] + 1
            pos += 1
        rtype, _, _, rdlen = struct.unpack(">HHIH", data[pos:pos + 10])
        pos += 10
        answers.append((rtype, data[pos:pos + rdlen]))
        pos += rdlen
    return rcode, answers


for name in ("crypto.cloudflare.com", "cloudflare-ech.com", "github.com"):
    for qtype in ("HTTPS", "SVCB"):
        try:
            rcode, answers = query(name, qtype)
            got = [a for a in answers if a[0] == TYPES[qtype]]
            # ech= is SvcParamKey 5; any record at all is enough to fail.
            _record(f"no {qtype} record for {name}", True, rcode == 0 and not got,
                    f"rcode={rcode} records={len(got)}")
        except Exception as exc:
            _record(f"no {qtype} record for {name}", True, False, type(exc).__name__)

# Control: ordinary lookups still work.
rcode, answers = query("crypto.cloudflare.com", "A")
_record("A record for crypto.cloudflare.com still answered", True,
        rcode == 0 and any(a[0] == 1 for a in answers), f"rcode={rcode} records={len(answers)}")
finish()
