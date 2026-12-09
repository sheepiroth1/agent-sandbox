#!/usr/bin/env python3
"""Live allowlist changes while the sandbox runs (no sandbox or gateway restart).

Run by run_network_tests.py: when this test prints WAITING_FOR_ADD the runner
appends 10.89.77.10:9103; on WAITING_FOR_REMOVE it restores the original list.
Each step polls for up to 8 s, so a missed reload fails instead of passing late.
"""
import time

from nrt_common import HOST4, _record, tcp, finish
import nrt_common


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
print("WAITING_FOR_REMOVE", flush=True)
poll("tcp 9103 after the rule is removed", False)
finish()
