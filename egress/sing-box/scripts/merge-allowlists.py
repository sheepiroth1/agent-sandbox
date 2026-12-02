#!/usr/bin/env python3
"""Merge baseline + project allowlists into the canonical JSON representation.

Thin CLI over ``allowlist_core`` (the shared merge implementation also used by
the gateway's ``controller.py``), so the CLI/TUI and the gateway can never drift.

The output is ONE JSON object written to ``--out <path>`` (or stdout):
  * the merged maps (``exact_domains`` / ``suffix_domains`` / ``ip_port_entries``)
    — the union, most-permissive, which is what sing-box effectively enforces;
  * the source-tagged original rules (``rules``) and coverage bound grouping
    (``bounds``) — accounting retained because the union merge destroys
    source/per-rule identity;
  * a conflict report string (``conflicts``).

This is the TUI's source of truth. sing-box outputs (agent-allow.json, merged
.conf) are produced by ``singbox_loader`` in the gateway, not here.

Exit codes: 0 success, 1 fatal error.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# allowlist_core is a sibling in this folder (egress/sing-box/scripts/).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import allowlist_core as ac


def main():
    parser = argparse.ArgumentParser(description="Merge baseline + project allowlists to JSON.")
    parser.add_argument("--baseline-dir", required=True,
                        help="Directory containing baseline allowed_domains.conf / allowed_ips.conf (+ .d/)")
    parser.add_argument("--project-dir", required=True,
                        help="Directory containing project-specific allowlists")
    parser.add_argument("--project-id", default="",
                        help="Project id (recorded in the output JSON)")
    parser.add_argument("--out", default="-",
                        help="Output JSON file path, or '-' for stdout (default)")
    args = parser.parse_args()

    try:
        result = ac.merge(Path(args.baseline_dir), Path(args.project_dir))
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    data = ac.merged_to_json(result, args.project_id)
    text = json.dumps(data, indent=2)

    if args.out == "-":
        print(text)
    else:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        print(f"wrote {out} ({len(data['rules'])} rules, {len(data['bounds'])} bounds, "
              f"{len(data['exact_domains']) + len(data['suffix_domains'])} merged domains, "
              f"{len(data['ip_port_entries'])} merged IPs)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
