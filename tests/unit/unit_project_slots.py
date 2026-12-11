#!/usr/bin/env python3
"""Offline check of the per-project DNS filter slots (address_check.ProjectSlots)
and the per-project nftables plan.

  1. a project gets a slot when its first sandbox appears, keeps it while any
     of its sandboxes runs, and loses it after the last one stops
  2. new slots go round 1..99 after the last one given (a released slot is
     not reused at once), skipping slots in use
  3. the state file restores the slots after a gateway restart; a broken
     state file is ignored
  4. a full table (99 projects) gives the next project no slot
  5. two sandboxes of one project: one chain, one set of sets, one DNS port
"""
import json
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "egress/gateway/scripts"))
import address_check as addr          # noqa: E402
import dns_filter_dnsmasq as fd       # noqa: E402

tmp = Path(tempfile.mkdtemp(prefix="nrt-slots-"))
state = tmp / "project_slots.json"
checks = []


def check(name, got, want):
    checks.append((name, got, want))


# 1 + 2: first sandbox, more sandboxes, last sandbox gone; rotation
slots = addr.ProjectSlots(state)
check("1 first project gets slot 1", slots.update({"A"}), {"A": 1})
check("1 second project gets slot 2", slots.update({"A", "B"}), {"A": 1, "B": 2})
check("1 slot kept while the project runs", slots.update({"A", "B"}), {"A": 1, "B": 2})
check("1 last sandbox gone: slot released", slots.update({"B"}), {"B": 2})
check("2 next project gets 3, not the released 1", slots.update({"B", "C"}), {"B": 2, "C": 3})
check("2 project back after stopping: a new slot", slots.update({"A", "B", "C"}),
      {"A": 4, "B": 2, "C": 3})
check("2 state file written", json.loads(state.read_text()),
      {"last": 4, "slots": {"A": 4, "B": 2, "C": 3}})

# 3: restart restores; broken file ignored
restored = addr.ProjectSlots(state)
check("3 restart: same slots", dict(restored.slots), {"A": 4, "B": 2, "C": 3})
check("3 restart: rotation continues after the last one", restored.update({"A", "B", "C", "D"})["D"], 5)
state.write_text("{not json")
check("3 broken state file: start empty", addr.ProjectSlots(state).slots, {})
state.write_text(json.dumps({"last": 3, "slots": {"A": 1, "B": 1}}))
check("3 slot used twice: ignored", addr.ProjectSlots(state).slots, {})

# 2: wrap around 99 -> 1, skipping slots in use
state.write_text(json.dumps({"last": 98, "slots": {"X": 99, "Y": 1}}))
wrap = addr.ProjectSlots(state)
check("2 wrap: 99 in use, 1 in use -> 2", wrap.update({"X", "Y", "Z"})["Z"], 2)

# 4: full
full = addr.ProjectSlots(None)
got = full.update({f"P{i:03d}" for i in range(99)})
check("4 99 projects fit", sorted(got.values()), list(range(1, 100)))
got = full.update({f"P{i:03d}" for i in range(100)})
check("4 the 100th project gets no slot", ("P099" in got, len(got)), (False, 99))

# A released slot is never handed to another project in the same update.
one = addr.ProjectSlots(None)
one.update({"A"})
one.last = 99                                   # next candidate would be 1 (A's)
check("1 no slot moves between projects in one update", one.update({"B"}), {"B": 2})

# 5: two sandboxes of one project
policy = {"exact_domains": {"example.com": addr.ac.services([443], ("tcp",))},
          "domain_suffixes": {}, "ip_port_entries": []}
sbs = [{"id": "s2", "wg_address": "10.100.0.2", "wg6_address": "fd10:100::2"},
       {"id": "s3", "wg_address": "10.100.0.3", "wg6_address": None}]
plan = addr.build_plan("proj", 7, sbs, policy, host_names_by_network={}, stand_in_by_real={})
script = addr.project_script(plan, None, has_ipv6=True, set_timeout=60,
                             marks={g: 1 for g in plan.dns_groups})
dispatch = addr.dispatch_script({"proj": plan}, {"proj": fd.dns_port(plan)}, has_ipv6=True)
check("5 key and DNS port", (plan.key, fd.dns_port(plan)), ("p07", 5307))
check("5 one chain", script.count("add chain inet egress_gateway sb_p07"), 1)
check("5 both sandboxes jump to it",
      ("10.100.0.2 : jump sb_p07" in dispatch, "10.100.0.3 : jump sb_p07" in dispatch,
       "fd10:100::2 : jump sb_p07" in dispatch), (True, True, True))
check("5 both sandboxes' DNS go to the project port",
      sum(f"th dport 53 redirect to :5307" in l for l in dispatch.splitlines()), 3)
check("5 both may reach only that port",
      sum(l.endswith("th dport 5307 accept") for l in dispatch.splitlines()), 3)
check("5 dnsmasq config names the project's sets",
      "#d_p07_" in fd.dnsmasq_conf(plan, listen4="10.100.0.1", listen6=None, has_ipv6=False), True)
check("5 drop log prefix", '"D p07 "' in script, True)

ok = True
for name, got, want in checks:
    status = "PASS" if got == want else "FAIL"
    ok &= got == want
    print(f"{status}  {name:<55} got={got} expected={want}")
sys.exit(0 if ok else 1)
