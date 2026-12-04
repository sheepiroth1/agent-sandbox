#!/usr/bin/env python3
"""Default deny: anything not in an allowlist must be blocked.

Servers (remote container): TCP/UDP 9190 and TCP [v6]:9299 (never listed).
The other checks need no server.
"""
import socket

from nrt_common import HOST4, HOST6, _record, tcp, udp, https, finish

tcp("tcp remote:9190 (IP listed, port not)", HOST4, 9190, False)
udp("udp remote:9190", HOST4, 9190, False)
tcp("tcp WSL host 169.254.1.2:9190 (IP not listed)", "169.254.1.2", 9190, False)
https("https unlisted.nrt.test:9443", "unlisted.nrt.test", HOST4, 9443, False)
https("https listed domain on unlisted port 9444", "single.nrt.test", HOST4, 9444, False)
tcp("tcp other sandbox 10.100.0.2:22", "10.100.0.2", 22, False)
tcp("tcp gateway on sandbox net 10.90.2.254:51820", "10.90.2.254", 51820, False)
tcp("tcp podman host net 10.88.0.1:53", "10.88.0.1", 53, False)
tcp("tcp v6 server, unlisted port 9299", HOST6, 9299, False)

# Real internet: a domain that is not allowlisted, and a direct IP.
for name, host, sni in (("https example.com (not listed)", "example.com", "example.com"),
                        ("https 1.1.1.1 by IP (not listed)", "1.1.1.1", None)):
    try:
        ip = socket.getaddrinfo(host, 443, socket.AF_INET)[0][4][0]
        https(name, sni or ip, ip, 443, False)
    except Exception as exc:
        _record(name, False, False, f"DNS {type(exc).__name__}")

# Positive control: an allowlisted internet domain from the baseline must still work.
try:
    import ssl
    ip = socket.getaddrinfo("github.com", 443, socket.AF_INET)[0][4][0]
    ctx = ssl.create_default_context()
    with socket.create_connection((ip, 443), 6) as raw, ctx.wrap_socket(raw, server_hostname="github.com") as s:
        s.sendall(b"HEAD / HTTP/1.1\r\nHost: github.com\r\nConnection: close\r\n\r\n")
        line = s.recv(100).split(b"\r\n")[0].decode()
    _record("https github.com (baseline, control)", True, line.startswith("HTTP/"), line)
except Exception as exc:
    _record("https github.com (baseline, control)", True, False, type(exc).__name__)

# ICMP: unprivileged ping socket, if the kernel allows it for this user.
for name, host in ((f"icmp ping remote {HOST4}", HOST4), ("icmp ping 1.1.1.1", "1.1.1.1")):
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
        s.settimeout(3)
        s.sendto(b"\x08\x00\x00\x00\x00\x01\x00\x01nrt", (host, 0))
        s.recvfrom(100)
        _record(name, False, True, "echo reply")
    except PermissionError:
        print(f"SKIP  {name:<46} unprivileged ICMP sockets not allowed for this user")
    except Exception as exc:
        _record(name, False, False, type(exc).__name__)
finish()
