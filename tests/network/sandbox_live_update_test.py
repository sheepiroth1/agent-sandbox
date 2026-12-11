#!/usr/bin/env python3
"""Live allowlist changes while the sandbox runs (no sandbox or gateway restart).

Run by run_network_tests.py: when this test prints WAITING_FOR_ADD the runner
appends 10.89.77.10:9103; on WAITING_FOR_REMOVE it restores the original list.
Each step polls for up to 8 s, so a missed reload fails instead of passing late.

A connection opened while the rule exists is held open across the removal: the
gateway checks every packet, so it must stop working once the rule is gone.
"""
import socket
import time

from nrt_common import HOST4, _record, tcp, finish
import nrt_common


def echo(sock, name, want_allowed):
    """Send a line on the held connection; allowed = it comes back."""
    try:
        sock.settimeout(4)
        sock.sendall(b"still-there\n")
        got = sock.recv(100).decode(errors="replace").strip()
        ok = got == "still-there"
        _record(name, want_allowed, ok, got or "connection closed")
    except Exception as exc:
        _record(name, want_allowed, False, type(exc).__name__)


def poll(name, want_allowed, seconds=8):
    """Probe 9103 until it matches want_allowed; record the result and the delay."""
    start = time.time()
    while True:
        before = len(nrt_common.results)
        tcp("_probe", HOST4, 9103, want_allowed)
        ok = nrt_common.results.pop() if len(nrt_common.results) > before else False
        if ok or time.time() - start > seconds:
            _record(f"{name} ({time.time() - start:.1f}s)", want_allowed,
                    want_allowed if ok else not want_allowed, "")
            return
        time.sleep(0.5)


tcp("tcp 9103 before the change (not listed)", HOST4, 9103, False)
print("WAITING_FOR_ADD", flush=True)
poll("tcp 9103 after the rule is added", True)
held = socket.create_connection((HOST4, 9103), timeout=4)
held.recv(100)                                    # the banner
echo(held, "held connection works while the rule exists", True)
print("WAITING_FOR_REMOVE", flush=True)
poll("tcp 9103 after the rule is removed", False)
echo(held, "held connection stops once the rule is removed", False)
held.close()
finish()
