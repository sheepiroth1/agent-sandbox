#!/usr/bin/env python3
"""The domain allowlist and the IP allowlist are checked separately.

A connection that carries a domain is checked against the domain allowlist only.
The domain is sniffed from the connection (TLS SNI, HTTP Host, QUIC SNI). If the
protocol has no name to sniff (e.g. SSH), the gateway falls back to the name the
sandbox resolved through its DNS. A connection without a domain (by IP) is
checked against the IP allowlist only. Anything not allowed is denied.

The test names resolve to 10.89.77.10 through the gateway's DNS (extra_hosts,
written by run_network_tests.py); 10.89.77.11 is never returned for any name.

Rules under test (network_rule_tests/allowlist/):
  allowed_domains.conf  sep-dom.nrt.test:9470    github.com:22
  allowed_ips.conf      10.89.77.10:9471,9473    1.0.0.1:443
Servers (remote container): HTTPS 9470-9472, HTTP 9473. It also answers on 10.89.77.11.
"""
import socket
import ssl

from nrt_common import HOST4, NOPORT4, _record, https, http, finish

# 1. Domain listed, IP not listed -> allowed (the IP list does not matter).
https("domain listed, IP not listed (sep-dom -> .10:9470)", "sep-dom.nrt.test", HOST4, 9470, True)

# 2. Domain not listed, IP listed -> denied (the IP list does not apply to a domain).
https("domain not listed, IP listed (SNI -> .10:9471)", "sep-unlisted.nrt.test", HOST4, 9471, False)
http("domain not listed, IP listed (Host -> .10:9473)", "sep-unlisted.nrt.test", HOST4, 9473, False)

# 3. By IP (no domain), IP listed -> allowed.
https("by IP, IP listed (no SNI -> .10:9471)", None, HOST4, 9471, True)
http("by IP, IP listed (Host: <ip> -> .10:9473)", None, HOST4, 9473, True)

# 4. By IP (no domain), IP not listed -> denied.
https("by IP, IP not listed (no SNI -> .10:9472)", None, HOST4, 9472, False)


def internet(name, ip, sni, expect_allowed):
    """Real internet, certificate checked against `sni` (or the IP when there is no SNI)."""
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((ip, 443), 6) as raw, \
                ctx.wrap_socket(raw, server_hostname=sni or ip) as s:
            s.sendall(f"HEAD / HTTP/1.1\r\nHost: {sni or ip}\r\nConnection: close\r\n\r\n".encode())
            line = s.recv(100).split(b"\r\n")[0].decode()
        _record(name, expect_allowed, line.startswith("HTTP/"), line)
    except Exception as exc:
        _record(name, expect_allowed, False, type(exc).__name__)


def banner(name, host, port, prefix, expect_allowed):
    """Server-speaks-first protocol (nothing for the gateway to sniff)."""
    try:
        with socket.create_connection((host, port), 6) as s:
            s.settimeout(6)
            data = s.recv(100)
        _record(name, expect_allowed, data.startswith(prefix), repr(data[:30]))
    except Exception as exc:
        _record(name, expect_allowed, False, type(exc).__name__)


# The same four cases on the real internet. 1.0.0.1 and 1.1.1.1 serve a
# certificate for their IP address and for one.one.one.one.
internet("internet: domain listed (github.com), IP not listed", socket.gethostbyname("github.com"),
         "github.com", True)
internet("internet: domain not listed (one.one.one.one), IP listed 1.0.0.1", "1.0.0.1",
         "one.one.one.one", False)
internet("internet: by IP 1.0.0.1, IP listed", "1.0.0.1", None, True)
internet("internet: by IP 1.1.1.1, IP not listed", "1.1.1.1", None, False)

# SSH sends no name. github.com:22 is listed as a domain; GitHub's IP is not
# listed: the address returned by the lookup allows it.
banner("ssh github.com:22 (looked up, domain listed for 22)", "github.com", 22, b"SSH-", True)
# Raw TCP (nothing to sniff) to an IP-listed address: the IP allowlist decides.
banner("raw TCP to IP-listed .10:9101", HOST4, 9101, b"tcp-ok", True)
finish()
