#!/usr/bin/env python3
"""Address check: a destination is allowed only if the sandbox's own DNS lookup of
an allowed name returned it (on that name's ports), or it is IP-listed.

Closes the fake-SNI gap: an allowed name in the TLS SNI does not make an
arbitrary address reachable. Also covers protocols without a name (SSH-like
raw TCP): they are allowed by the address the lookup returned, which works
through CNAME chains.

Rules under test (network_rule_tests/allowlist/):
  allowed_domains.conf  ssh.nrt.test:9101      (CNAME -> ssh.nrt.test-target -> 10.89.77.10)
                        sep-dom.nrt.test:9470  github.com:443,22
  allowed_ips.conf      10.89.77.10:9471,9473
Addresses (run_network_tests.py):
  10.89.77.10  returned by DNS for the test names
  10.89.77.30  attacker: same servers, never returned by DNS, never listed
Servers: TCP 9101-9103 (banner 'tcp-ok'), HTTPS 9470-9472 (any SNI), HTTP 9473.
"""
import socket
import ssl

import nrt_common
from nrt_common import ATTACKER4, HOST4, _record, https, http, tcp, finish


def internet(name, ip, sni, expect_allowed, verify=False):
    try:
        ctx = ssl.create_default_context()
        if not verify:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection((ip, 443), 6) as raw, \
                ctx.wrap_socket(raw, server_hostname=sni) as s:
            s.sendall(f"HEAD / HTTP/1.1\r\nHost: {sni}\r\nConnection: close\r\n\r\n".encode())
            line = s.recv(100).split(b"\r\n")[0].decode()
        _record(name, expect_allowed, line.startswith("HTTP/"), line)
    except Exception as exc:
        _record(name, expect_allowed, False, type(exc).__name__)


# ── Fake SNI: an allowed name, an address DNS never returned ──────────────
https("fake SNI sep-dom.nrt.test -> attacker .30:9470", "sep-dom.nrt.test", ATTACKER4, 9470, False)
https("fake SNI github.com -> attacker .30:9470", "github.com", ATTACKER4, 9470, False)
http("fake Host sep-dom.nrt.test -> attacker .30:9473", "sep-dom.nrt.test", ATTACKER4, 9473, False)
internet("fake SNI github.com -> 1.1.1.1:443", "1.1.1.1", "github.com", False)
# Control: the same name to the address DNS returned for it.
https("SNI sep-dom.nrt.test -> its address .10:9470", "sep-dom.nrt.test", HOST4, 9470, True)
gh = socket.gethostbyname("github.com")
internet(f"SNI github.com -> its address {gh}", gh, "github.com", True, verify=True)

# ── Protocols without a name, through a CNAME ─────────────────────────────
# ssh.nrt.test is listed for 9101; its A record belongs to ssh.nrt.test-target.
try:
    ip = socket.gethostbyname("ssh.nrt.test")
    _record("ssh.nrt.test resolves through its CNAME", True, ip == HOST4, ip)
except Exception as exc:
    _record("ssh.nrt.test resolves through its CNAME", True, False, type(exc).__name__)
tcp("raw TCP by name ssh.nrt.test:9101 (CNAME, listed)", HOST4, 9101, True)
tcp("raw TCP ssh.nrt.test address, port 9102 (not listed)", HOST4, 9102, False)
tcp("raw TCP attacker .30:9101 (never returned)", ATTACKER4, 9101, False)

# ── Lookup required: an allowed name's address is not usable before a lookup ──
# github.com:22: real SSH. Look it up first -> allowed.
try:
    with socket.create_connection((socket.gethostbyname("github.com"), 22), 6) as s:
        s.settimeout(6)
        banner = s.recv(20)
    _record("ssh github.com:22 after lookup", True, banner.startswith(b"SSH-"), repr(banner))
except Exception as exc:
    _record("ssh github.com:22 after lookup", True, False, type(exc).__name__)

# IP-listed address: allowed on listed ports without any lookup, denied on others.
nrt_common.LOOKUP = False
https("IP-listed .10:9471, no lookup, no SNI", None, HOST4, 9471, True)
https("IP-listed .10:9472 (port not listed), no lookup", None, HOST4, 9472, False)
finish()
