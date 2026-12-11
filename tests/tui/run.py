#!/usr/bin/env python3
"""Run the headless TUI test suites.

    .venv/bin/python tests/run.py              # UI suites (safe: no real changes)
    .venv/bin/python tests/run.py --podman     # + podman integration (throwaway containers)
    .venv/bin/python tests/run.py rules nav    # only suites whose name contains a word

Exit code = number of failed checks (0 = all passed).
"""
from __future__ import annotations

import asyncio
import contextlib
import importlib
import io
import logging
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import harness  # noqa: E402

SUITES = ["test_navigation", "test_sandboxes", "test_rules", "test_global_build", "test_rule_files",
          "test_inputs", "test_settings", "test_network_log", "test_gateway_status",
          "test_podman_integration"]


def main(argv: list[str]) -> int:
    # merge_allowlist logs "@wsl-host skipped" warnings on every load.
    logging.disable(logging.WARNING)
    with_podman = "--podman" in argv
    words = [a for a in argv if not a.startswith("--")]
    total_failed = total = 0
    for name in SUITES:
        if words and not any(w in name for w in words):
            continue
        mod = importlib.import_module(name)
        if getattr(mod, "NEEDS_PODMAN", False) and not with_podman:
            print(f"\n== {name}: skipped (needs --podman)")
            continue
        print(f"\n== {name}")
        t = harness.Checker(name)
        # merge_allowlist prints "@wsl-host skipped" warnings on stderr; keep
        # the report readable.
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                asyncio.run(mod.run(t))
        except Exception:
            traceback.print_exc()
            t.check("suite ran to completion", False, "exception")
        finally:
            harness.restore_side_effects()
        total += len(t.results)
        total_failed += t.failed
    print(f"\n{total - total_failed}/{total} checks passed")
    return total_failed


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
