#!/usr/bin/env python3
"""Probe for the same-project check in run_network_tests.py (run_same_project).

Two sandboxes of one project share the project's DNS filter and address sets
(one slot). Allowlist: xl-allowed.nrt.test:9470/tcp. Names (gateway DNS,
extra_hosts): xl-allowed.nrt.test and xl-denied.nrt.test -> 10.89.77.10.
Server: HTTPS 9470, TCP 9101. Roles:

  first   looks xl-allowed.nrt.test up (fills the project's set), prints
          RESOLVED, then waits for the runner to restart the gateway (file
          gateway-restarted in this folder) and checks DNS and a connection
          work again.
  second  never looks a name up: the address the first sandbox's lookup
          returned is usable (same project), nothing else is.
Usage: sandbox_same_project_probe.py first|second
"""
import os
import socket
import sys
import time

import nrt_common
from nrt_common import HOST4, _record, https, tcp, finish

role = sys.argv[1]

if role == "first":
    ip = None
    try:
        ip = socket.gethostbyname("xl-allowed.nrt.test")
    except OSError as exc:
        ip = type(exc).__name__
    _record("first: xl-allowed.nrt.test resolves", True, ip == HOST4, ip)
    https("first: SNI xl-allowed.nrt.test after its lookup", "xl-allowed.nrt.test", HOST4, 9470, True)
    print("RESOLVED", flush=True)
    for _ in range(240):                 # the runner restarts the gateway meanwhile
        if os.path.exists("gateway-restarted"):
            break
        time.sleep(0.5)
    else:
        _record("first: runner restarted the gateway", True, False, "no signal")
        finish()
    # The tunnel comes back with the gateway (WireGuard handshakes again).
    answer = None
    for _ in range(45):
        try:
            answer = socket.gethostbyname("xl-allowed.nrt.test")
            break
        except OSError as exc:
            answer = type(exc).__name__
            time.sleep(2)
    _record("first: DNS works after the gateway restart", True, answer == HOST4, answer)
    # Right after a restart the gateway's own route to the test network may not
    # be ready yet (sing-box: "no route to host", the sandbox sees a reset):
    # retry for up to 15 s, record the result once.
    start = time.time()
    while True:
        before = len(nrt_common.results)
        https("_probe", "xl-allowed.nrt.test", HOST4, 9470, True)
        ok = nrt_common.results.pop() if len(nrt_common.results) > before else False
        if ok or time.time() - start > 15:
            break
        time.sleep(1)
    _record(f"first: SNI xl-allowed.nrt.test after the restart ({time.time() - start:.1f}s)",
            True, ok, "")
    finish()

# second: no lookups of the shared name. The first sandbox's lookup filled the
# project's set, which this sandbox uses too.
nrt_common.LOOKUP = False
https("second: SNI xl-allowed.nrt.test, address learned by the first sandbox",
      "xl-allowed.nrt.test", HOST4, 9470, True)
tcp("second: tcp .10:9101 (not in the project's list)", HOST4, 9101, False)
try:
    socket.gethostbyname("xl-denied.nrt.test")
    _record("second: xl-denied.nrt.test does not resolve", False, True, "resolved")
except OSError as exc:
    _record("second: xl-denied.nrt.test does not resolve", False, False, type(exc).__name__)
finish()
