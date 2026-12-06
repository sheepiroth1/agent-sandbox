#!/usr/bin/env python3
"""Allowed name in TLS SNI / HTTP Host sent to an address that is not the name's.

The gateway checks the destination address (nftables: the address must have been
returned by the sandbox's own DNS lookup of an allowed name, or be IP-listed)
and the name (sing-box: SNI / Host must be allowed). An allowed name sent to an
address that is not the name's is denied. See allowlist_rework_plan.md.

What still holds:
  - an allowed name on a port not allowed for it is denied
  - an unlisted name is denied even to a listed IP (sandbox_domain_ip_separation_test.py)

Rules under test (network_rule_tests/allowlist/):
  allowed_domains.conf  sep-dom.nrt.test:9470    github.com:443,22
  allowed_ips.conf      10.89.77.10:9471,9473
Servers (remote container): HTTPS 9470-9472 (accept any SNI), HTTP 9473.
"""
import socket
import ssl

from nrt_common import HOST4, NOPORT4, _record, https, http, finish


def internet(name, ip, sni, expect_allowed):
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection((ip, 443), 6) as raw, \
                ctx.wrap_socket(raw, server_hostname=sni) as s:
            s.sendall(f"HEAD / HTTP/1.1\r\nHost: {sni}\r\nConnection: close\r\n\r\n".encode())
            line = s.recv(100).split(b"\r\n")[0].decode()
        _record(name, expect_allowed, line.startswith("HTTP/"), line)
    except Exception as exc:
        _record(name, expect_allowed, False, type(exc).__name__)


# Allowed name + port, address not the name's -> denied by the address check.
https("SNI sep-dom.nrt.test -> .11:9470 (not its address)", "sep-dom.nrt.test", NOPORT4, 9470, False)
internet("internet SNI github.com -> 1.1.1.1:443 (not its address)", "1.1.1.1", "github.com", False)

# Still denied: the port is not allowed for the name, whatever the address.
https("SNI github.com -> .11:9470 (port not allowed for name)", "github.com", NOPORT4, 9470, False)
https("SNI github.com -> .10:9472 (port not allowed for name)", "github.com", HOST4, 9472, False)
http("Host github.com -> .11:9473 (port not allowed for name)", "github.com", NOPORT4, 9473, False)
https("SNI github.com -> listed IP .10:9471 (port not allowed for name)", "github.com", HOST4, 9471, False)

# Controls: the real address of the allowed name works.
gh = socket.gethostbyname("github.com")
internet(f"internet: SNI github.com -> {gh} (resolved address)", gh, "github.com", True)
https("SNI sep-dom.nrt.test -> .10:9470 (resolved address)", "sep-dom.nrt.test", HOST4, 9470, True)
finish()
