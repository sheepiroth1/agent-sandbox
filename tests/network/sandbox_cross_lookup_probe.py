#!/usr/bin/env python3
"""Probe for the cross-sandbox DNS check in run_network_tests.py (run_cross_lookup).

Each sandbox has its own DNS (dnsmasq) and its own address sets on the gateway.
One sandbox's lookup must not make an address usable by another sandbox. Roles:

  resolver  allowlist has both names; looks them up, so ITS sets now hold the
            address.
  user      allowlist: only xl-allowed.nrt.test:9470. Never looks the names up;
            connects straight to the address. Its own sets are empty, and the
            address is not IP-listed for it, so everything is denied.

Names (gateway DNS, extra_hosts): xl-allowed.nrt.test and xl-denied.nrt.test
both -> 10.89.77.10. Server: HTTPS 9470-9471, TCP 9101.
Usage: sandbox_cross_lookup_probe.py resolver|user
"""
import socket
import sys
import time

import nrt_common
from nrt_common import HOST4, _record, https, tcp, finish

role = sys.argv[1]
nrt_common.LOOKUP = role == "resolver"

if role == "resolver":
    for name in ("xl-allowed.nrt.test", "xl-denied.nrt.test"):
        try:
            ip = socket.gethostbyname(name)
            _record(f"resolver: {name} -> {ip}", True, ip == HOST4, ip)
        except Exception as exc:
            _record(f"resolver: {name}", True, False, type(exc).__name__)
    # Its own lookup makes the address usable for itself (control).
    https("resolver: SNI xl-allowed.nrt.test after its lookup", "xl-allowed.nrt.test", HOST4, 9470, True)
    print("RESOLVED", flush=True)
    time.sleep(20)          # stay up while the user sandbox runs
    finish()

# user: no DNS lookups of the shared names, ever. The resolver's lookups filled
# only the resolver's sets; the address is not IP-listed for the user.
tcp("user: tcp .10:9101, no own lookup", HOST4, 9101, False)
https("user: no SNI .10:9470, no own lookup", None, HOST4, 9470, False)
https("user: SNI xl-denied.nrt.test .10:9470 (not in its list)", "xl-denied.nrt.test", HOST4, 9470, False)
# Its own allowed name, without its own lookup: denied (the address is in the
# resolver's set, not the user's).
https("user: SNI xl-allowed.nrt.test .10:9470, no own lookup", "xl-allowed.nrt.test", HOST4, 9470, False)
# After its own lookup: allowed.
nrt_common.LOOKUP = True
https("user: SNI xl-allowed.nrt.test .10:9470 after own lookup", "xl-allowed.nrt.test", HOST4, 9470, True)
# The name not in its list does not resolve for it, even though the resolver
# sandbox could resolve it.
try:
    socket.gethostbyname("xl-denied.nrt.test")
    _record("user: xl-denied.nrt.test does not resolve", False, True, "resolved")
except OSError as exc:
    _record("user: xl-denied.nrt.test does not resolve", False, False, type(exc).__name__)
finish()
