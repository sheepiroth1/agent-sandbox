#!/usr/bin/env python3
"""Offline check of a policy update that fails part-way, and of the check that
nftables, the DNS filter and the sing-box rule set are on the same version
(controller.AddressCheck, controller.out_of_sync, address_check).

  1. the DNS filter fails after nftables succeeded: the controller's record of
     what nftables has (AddressCheck.plans) is already the new one, so the next
     update does not remove a project's chain and sets a second time
  2. nftables fails while a project leaves: its chain and sets stay in
     nftables, and its slot is not given to another project until a later
     update has removed them
  3. the controller applies nftables and the DNS filter before writing the
     sing-box rule set
  4. out_of_sync() finds where nftables (a listing in the live JSON format),
     the DNS filter or the sing-box rule set file differ from the last update,
     and names the project when the difference is that project's
  5. every update rewrites the table's own chains and deletes chains and sets
     that are not the gateway's
  6. a change made by hand (a rule, a static set's elements) is found and
     blamed on the project that owns the chain or set; DNS-learned addresses
     are not a change
  7. a refused nftables transaction is blamed on the projects whose part nft
     refuses alone, else on no project
  8. nft monitor lines: what starts a check
  9. what the user reads: nft's error lines with the refused statement, host
     paths instead of the gateway's, dnsmasq's own error when it exits, the
     slot log line of a blocked project
 10. connection marks: a DNS group keeps its mark while it only gains names or
     another group changes (open connections continue), and gets a new one
     when it loses a name (open connections are cut)
 11. builtin DNS filter: an address's timeout is its record's TTL + 5 s; a
     later answer renews it but never shortens it, and always adds it again
     (it may have been emptied); an update forgets what was added
"""
import importlib.util
import json
import os
import re
import sys
import tempfile
import threading
import types
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
tmp = Path(tempfile.mkdtemp(prefix="nrt-apply-"))
for name in ("watchdog", "watchdog.observers", "watchdog.events"):
    sys.modules[name] = types.ModuleType(name)
sys.modules["watchdog.observers"].Observer = object
sys.modules["watchdog.events"].FileSystemEventHandler = object
os.environ.update({"BASELINE_DIR": str(tmp / "base"), "PROJECT_DIR": str(tmp / "proj"),
                   "MERGED_DIR": str(tmp / "merged"), "RUNTIME_DIR": str(tmp / "rt"),
                   "LOG_DIR": str(tmp / "log")})
spec = importlib.util.spec_from_file_location("controller", ROOT / "egress/gateway/scripts/controller.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
addr = c.addr
T = addr.TABLE

checks = []


def check(name, got, want):
    checks.append((name, got, want))


class FakeDns:
    """DNS filter stub: fails when told to."""
    name = "fake"
    fail = False

    def ports(self, plans):
        return {p: 5300 + plan.slot for p, plan in plans.items()}

    def apply(self, plans):
        if self.fail:
            raise RuntimeError("dnsmasq did not start")


class FakeTable:
    """The chain and set names nftables has, kept from the scripts applied."""

    def __init__(self):
        self.chains, self.sets = set(), set()

    def apply(self, script):
        chains, sets = set(self.chains), set(self.sets)
        for line in script.splitlines():
            m = re.match(rf"(add|delete) (chain|set) inet {T} (\S+)", line)
            if not m:
                continue
            target = chains if m.group(2) == "chain" else sets
            if m.group(1) == "add":
                target.add(m.group(3))
            elif m.group(3) in target:
                target.discard(m.group(3))
            else:
                raise RuntimeError(f"nft failed: Error: No such file or directory: {line}")
        self.chains, self.sets = chains, sets

    def listing(self):
        return {"nftables": [{"chain": {"table": T, "name": n}} for n in sorted(self.chains)]
                + [{"set": {"table": T, "name": n}} for n in sorted(self.sets)]}


table = FakeTable()
scripts = []
nft_fails = [False]


def fake_nft(script):
    if nft_fails[0]:
        raise RuntimeError("nft failed: Error: Could not process rule")
    table.apply(script)
    scripts.append(script)


addr.nft_apply = fake_nft
addr.nft_list = table.listing
check_ = c.AddressCheck.__new__(c.AddressCheck)
check_.plans = {}
check_.wanted = {}
check_.state = None
check_.marks = addr.ConnectionMarks()
check_.slots = addr.ProjectSlots(tmp / "slots.json")
check_.dns_filter = FakeDns()

policy = {"exact_domains": {"example.com": c.ac.services([443], ("tcp",))},
          "domain_suffixes": {}, "ip_port_entries": []}


def sb(sid, project, n):
    return {"id": sid, "project": project, "wg_address": f"10.100.0.{n}", "wg6_address": None}


def apply(*sandboxes):
    return check_.apply(list(sandboxes), {s["id"]: policy for s in sandboxes})


# 1. DNS filter fails after nftables succeeded
apply(sb("a1", "A", 2))
a_chain = check_.plans["A"].chain
check_.dns_filter.fail = True
try:
    apply(sb("b1", "B", 3))                    # A leaves, B joins
    check("1 DNS filter failure is raised (update rejected)", False, True)
except RuntimeError:
    check("1 DNS filter failure is raised (update rejected)", True, True)
check("1 A's chain removed by that nftables transaction",
      f"delete chain inet {T} {a_chain}" in scripts[-1], True)
check("1 record is what nftables has: B only", sorted(check_.plans), ["B"])
check_.dns_filter.fail = False
apply(sb("b1", "B", 3))                        # the next update
check("1 next update does not remove A a second time",
      f"delete chain inet {T} {a_chain}" in scripts[-1], False)

# 2. nftables fails while B leaves; C joins later and must not get B's slot
b_slot = check_.plans["B"].slot
nft_fails[0] = True
addr.nft_check = lambda script: False          # (attribution: see 7)
try:
    apply(sb("x1", "X", 4))                    # B leaves (fails)
    check("2 nftables failure is raised", False, True)
except addr.UpdateError:
    check("2 nftables failure is raised", True, True)
nft_fails[0] = False
check("2 failed nftables: record unchanged (B still applied)", sorted(check_.plans), ["B"])
check_.plans = {}                              # even without the record: the live table counts
check_.slots.last = b_slot - 1                 # next slot handed out would be B's
apply(sb("c1", "C", 5))
check("2 C does not get the slot still in nftables for B", check_.plans["C"].slot != b_slot, True)
check("2 that update removes B's chain", f"delete chain inet {T} sb_p{b_slot:02d}"
      in scripts[-1], True)

# 2b. a project's rules change so one of its sets is no longer used: the
# update deletes it once (twice is refused by nftables for the whole update)
policy_ip = {"exact_domains": {}, "domain_suffixes": {},
             "ip_port_entries": [("10.89.77.10/32", c.ac.services([9102], ("tcp",)))]}
policy_ip2 = {"exact_domains": {}, "domain_suffixes": {},
              "ip_port_entries": [("10.89.77.10/32", c.ac.services([9103], ("tcp",)))]}
check_.apply([sb("c1", "C", 5)], {"c1": policy_ip})
old_sets = check_.plans["C"].all_sets(c.HAS_IPV6)
try:
    check_.apply([sb("c1", "C", 5)], {"c1": policy_ip2})
    check("2b set no longer used: update accepted", True, True)
except Exception as e:
    check("2b set no longer used: update accepted", repr(e)[:120], True)
check("2b each old set deleted exactly once",
      sorted(scripts[-1].count(f"delete set inet {T} {n}\n") for n in old_sets), [1] * len(old_sets))
check("2b nftables has only the new sets", sorted(table.sets), sorted(check_.plans["C"].all_sets(c.HAS_IPV6)))

# 3. order in the controller's update (attempt() in main()): address check
# before the sing-box rule set
src = (ROOT / "egress/gateway/scripts/controller.py").read_text()
check("3 nftables + DNS filter before the sing-box rule set",
      src.index("address_check.apply(active, active_policies,")
      < src.index("sl.write_rule_set(active, active_policies, RULE_DIR)"), True)

# 4. out_of_sync()
plan = check_.plans["C"]
ports = {"C": 5300 + plan.slot}


def listing(chains, sets, dispatch, redirects):
    items = [{"chain": {"table": T, "name": n}} for n in [*addr.BASE_CHAINS, *chains]]
    items += [{"set": {"table": T, "name": n}} for n in sets]
    items.append({"rule": {"table": T, "chain": "sandboxes", "expr": [{"vmap": {
        "key": {"payload": {"protocol": "ip", "field": "saddr"}},
        "data": {"set": [[a, {"jump": {"target": ch}}] for a, ch in dispatch]}}}]}})
    for a, port in redirects:
        items.append({"rule": {"table": T, "chain": "prerouting", "expr": [
            {"match": {"op": "==", "left": {"payload": {"protocol": "ip", "field": "saddr"}},
                       "right": a}}, {"redirect": {"port": port}}]}})
    return {"nftables": items}


sets_c = sorted(plan.all_sets(False))
good = listing([plan.chain], sets_c, [("10.100.0.5", plan.chain)], [("10.100.0.5", ports["C"])])
probs = lambda lst: addr.table_problems(lst, {"C": plan}, ports, has_ipv6=False)  # noqa: E731
check("4 nft: matching table -> nothing", probs(good), [])
check("4 nft: missing chain -> project C", [p for p, t in probs(
    listing([], sets_c, [("10.100.0.5", plan.chain)], [("10.100.0.5", ports["C"])]))
    if "missing" in t], ["C"])
check("4 nft: chain and set not the gateway's -> no project", sorted(probs(
    listing([plan.chain, "sb_p97"], sets_c + ["d_p97_x_4"],
            [("10.100.0.5", plan.chain)], [("10.100.0.5", ports["C"])]))),
      [(None, "nftables: chain sb_p97 is not the gateway's"),
       (None, "nftables: set d_p97_x_4 is not the gateway's")])
check("4 nft: address dispatched to another chain -> project C", [p for p, t in probs(
    listing([plan.chain], sets_c, [("10.100.0.5", "sb_p97")], [("10.100.0.5", ports["C"])]))
    if "not dispatched" in t], ["C"])
check("4 nft: DNS redirected to another port -> project C", [p for p, t in probs(
    listing([plan.chain], sets_c, [("10.100.0.5", plan.chain)], [("10.100.0.5", 5399)]))
    if "not redirected" in t], ["C"])
check("4 nft: table missing -> no project", probs({"nftables": []}),
      [(None, f"nftables: table {T} is missing or incomplete")])

sys.path.insert(0, str(ROOT / "egress/gateway/scripts"))
import dns_filter_dnsmasq as fd  # noqa: E402
import dns_filter_builtin as fb  # noqa: E402


class Running:
    returncode = None

    def poll(self):
        return None


class Exited:
    returncode = 2

    def poll(self):
        return 2


dm = fd.DnsmasqFilter(conf_dir=tmp / "dm", log_dir=tmp, listen4="10.100.0.1", listen6=None,
                      has_ipv6=False)
conf = fd.dnsmasq_conf(plan, listen4="10.100.0.1", listen6=None, has_ipv6=False, log_dir=tmp)
dm.procs, dm.confs = {"C": Running()}, {"C": conf}
check("4 dnsmasq: running with the current config -> nothing", dm.out_of_sync({"C": plan}), [])
dm.confs["C"] = conf + "# old\n"
check("4 dnsmasq: old config -> project C", [p for p, _ in dm.out_of_sync({"C": plan})], ["C"])
dm.confs["C"] = conf
dm.procs["Z"] = Running()
check("4 dnsmasq: one left for a removed project -> no project",
      [p for p, t in dm.out_of_sync({"C": plan}) if "removed project Z" in t], [None])
check("4 dnsmasq: not running -> that project",
      [p for p, t in dm.out_of_sync({"C": plan, "D": plan}) if "not running" in t], ["D"])
dm.procs = {"C": Running(), "Z": Exited()}
check("4 dnsmasq: check() names the project whose dnsmasq exited",
      dm.check(), [("Z", "dnsmasq for project Z exited (rc=2)")])

bi = fb.BuiltinFilter.__new__(fb.BuiltinFilter)
bi.lock, bi.by_source = threading.Lock(), {"10.100.0.5": plan}
check("4 builtin: current rules -> nothing", bi.out_of_sync({"C": plan}), [])
bi.by_source = {"10.100.0.9": plan}
check("4 builtin: wrong addresses -> C and no project",
      sorted(str(p) for p, _ in bi.out_of_sync({"C": plan})), ["C", "None"])

# controller.out_of_sync: the rule set file
c.RULE_DIR.mkdir(parents=True, exist_ok=True)
sandboxes = [sb("c1", "C", 5)]
policies = {"c1": policy}
c.sl.write_rule_set(sandboxes, policies, c.RULE_DIR)
stub = types.SimpleNamespace(out_of_sync=lambda: [])
check("4 all three in sync -> nothing", c.out_of_sync(sandboxes, policies, stub), [])
(c.RULE_DIR / f"{c.sl.DOMAIN_RULE_SET}.json").write_text(json.dumps({"version": 3, "rules": []}))
check("4 rule set file with other rules -> no project", c.out_of_sync(sandboxes, policies, stub),
      [(None, "sing-box rule set file does not hold the current rules")])

# 5. base script and clean-up
base = addr.base_script(51820)
check("5 base script flushes every chain of its own",
      all(f"flush chain inet {T} {n}" in base for n in addr.BASE_CHAINS), True)
check("5 forward: open connections are checked too (no established accept before the check)",
      [l for l in base.splitlines() if "forward" in l and "ct state" in l],
      [f'add rule inet {T} forward iifname "wg0" oifname "tun0" ct state related accept'])
check("5 base script keeps the input/forward policy drop",
      "add chain inet egress_gateway input { type filter hook input priority 0; policy drop; }" in base
      and "forward { type filter hook forward priority 0; policy drop; }" in base, True)
live = {"nftables": [{"chain": {"table": T, "name": n}} for n in
                     [*addr.BASE_CHAINS, "sb_p05", "sb_p09", "handmade"]]
        + [{"set": {"table": T, "name": n}} for n in ["d_p05_aa_4", "i_p09_bb_4", "extra"]]}
cleanup = addr.cleanup_script(live, {"sb_p05"}, {"d_p05_aa_4"}).splitlines()
check("5 clean-up deletes what is not kept, chains flushed first", cleanup, [
    f"flush chain inet {T} handmade", f"flush chain inet {T} sb_p09",
    f"delete chain inet {T} handmade", f"delete chain inet {T} sb_p09",
    f"delete set inet {T} extra", f"delete set inet {T} i_p09_bb_4"])
check("5 nothing to clean -> empty", addr.cleanup_script(live, {"sb_p05", "sb_p09", "handmade"},
                                                          {"d_p05_aa_4", "i_p09_bb_4", "extra"}), "")
check("5 slots in the live table", addr.used_slots(live), {5, 9})

# 6. changes made by hand
plans = {"C": plan}
key = plan.key


def state(extra_rule=None, input_rule=None, d_elems=(), i_elems=("1.2.3.4",)):
    items = [{"metainfo": {"version": "1.0.6"}}, {"table": {"family": "inet", "name": T, "handle": 1}}]
    items += [{"chain": {"family": "inet", "table": T, "name": n, "handle": i}}
              for i, n in enumerate([*addr.BASE_CHAINS, plan.chain])]
    items.append({"set": {"family": "inet", "table": T, "name": f"d_{key}_g_4", "handle": 30,
                          "type": "ipv4_addr", "elem": list(d_elems)}})
    items.append({"set": {"family": "inet", "table": T, "name": f"i_{key}_g_4", "handle": 31,
                          "type": "ipv4_addr", "elem": list(i_elems)}})
    rules = [(plan.chain, "drop")]
    if extra_rule:
        rules.insert(0, (plan.chain, extra_rule))
    rules.append(("input", input_rule or "lo-accept"))
    items += [{"rule": {"family": "inet", "table": T, "chain": ch, "handle": 100 + i,
                        "expr": [{"x": e}]}} for i, (ch, e) in enumerate(rules)]
    return addr.table_state({"nftables": items})


before = state()
check("6 same table -> nothing", addr.state_changes(before, state(), plans), [])
check("6 DNS-learned addresses -> not a change",
      addr.state_changes(before, state(d_elems=["9.9.9.9"]), plans), [])
check("6 rule added in the project's chain -> project C",
      addr.state_changes(before, state(extra_rule="accept"), plans),
      [("C", f"nftables: chain {plan.chain} changed outside the controller")])
check("6 static set elements changed -> project C",
      addr.state_changes(before, state(i_elems=["1.2.3.4", "6.6.6.6"]), plans),
      [("C", f"nftables: set i_{key}_g_4 changed outside the controller")])
check("6 rule changed in the table's own chain -> no project",
      addr.state_changes(before, state(input_rule="accept-all"), plans),
      [(None, "nftables: chain input changed outside the controller")])

# 7. which project a refused transaction is blamed on
parts = {"C": f"add chain inet {T} sb_p05\n", "D": f"add chain inet {T} sb_p06\n"}
addr.nft_check = lambda script: "sb_p06" not in script
check("7 only D's part is refused -> D", [p for p, _ in addr.nft_failure(base, parts, "nft failed: x")],
      ["D"])
addr.nft_check = lambda script: True
check("7 every part passes alone -> no project",
      addr.nft_failure(base, parts, "nft failed: x"), [(None, "nft refused the update: nft failed: x")])
addr.nft_check = lambda script: False
check("7 the table's own part is refused -> no project",
      [p for p, _ in addr.nft_failure(base, parts, "nft failed: x")], [None])

# 8. nft monitor
rel = c.NftMonitor.relevant
check("8 monitor: rule added in the gateway table", rel(f"add rule inet {T} input accept\n"), True)
check("8 monitor: static set element", rel(f"add element inet {T} i_p05_g_4 {{ 6.6.6.6 }}\n"), True)
check("8 monitor: table deleted", rel(f"delete table inet {T}\n"), True)
check("8 monitor: DNS-learned address", rel(f"add element inet {T} d_p05_g_4 {{ 1.1.1.1 }}\n"), False)
check("8 monitor: other table", rel("add rule inet other input accept\n"), False)
check("8 monitor: generation line", rel("# new generation 5 by process 1 (nft)\n"), False)

# 9. what the user reads
msg = (f"nft failed: /dev/stdin:151:32-47: Error: No such file or directory; did you mean set "
       f"d_p07_a_4?\ndelete set inet {T} i_p07_b_4\n                               ^^^^^^^^\n"
       f"--- script ---\nadd table inet {T}\n")
check("9 nft error: the error and the refused statement", addr.nft_errors(msg),
      f"Error: No such file or directory; did you mean set d_p07_a_4? "
      f"(at: delete set inet {T} i_p07_b_4)")
c.HOST_PATHS = {"/var/lib/egress": "/home/u/agent-sandbox/egress/sing-box/runtime",
                "/var/lib/egress/rules": "/somewhere/else/rules"}
check("9 host paths (longest container path first)",
      c.describe([(None, "Is a directory: '/var/lib/egress/rules/x.json' and /var/lib/egress/y")]),
      "Is a directory: '/somewhere/else/rules/x.json' and "
      "/home/u/agent-sandbox/egress/sing-box/runtime/y")
dm2 = fd.DnsmasqFilter(conf_dir=tmp / "dm2", log_dir=tmp, listen4="10.100.0.1", listen6=None,
                       has_ipv6=False)
dm2.conf_dir.mkdir(parents=True, exist_ok=True)
dm2.procs, dm2.plans = {"C": Exited()}, {"C": plan}
(dm2.conf_dir / f"{plan.key}.err").write_text(
    "\ndnsmasq: failed to create listening socket for 10.100.0.1: Address already in use\n")
check("9 dnsmasq exit: its own last error line", dm2.check(),
      [("C", "dnsmasq for project C exited (rc=2): dnsmasq: failed to create listening "
             "socket for 10.100.0.1: Address already in use")])
check("9 dnsmasq exit in the sync check too", dm2.out_of_sync({"C": plan})[0][1],
      dm2.check()[0][1])
import logging  # noqa: E402
seen = []
handler = logging.Handler()
handler.emit = lambda record: seen.append(record.getMessage())
addr.log.addHandler(handler)
slots = addr.ProjectSlots(None)
slots.update({"K": [], "L": []})
slots.update({}, blocked={"K"})
addr.log.removeHandler(handler)
check("9 slot log line: blocked vs no sandbox left",
      sorted(m.split(" released ")[1] for m in seen if " released " in m),
      ["(no sandbox left)", "(project blocked)"])

# 10. connection marks
def pol(*names, port=443):
    return {"exact_domains": {n: c.ac.services([port], ("tcp",)) for n in names},
            "domain_suffixes": {}, "ip_port_entries": []}


def mark_rules():
    """{group: mark} from the last script's `ct mark <m> accept` rules."""
    out = {}
    for line in scripts[-1].splitlines():
        m = re.match(rf"add rule inet {T} sb_p\d\d ct mark (0x[0-9a-f]+) accept$", line)
        if m:
            out.setdefault("marks", []).append(int(m.group(1), 16))
    return sorted(out.get("marks", []))


m_apply = lambda policy_: check_.apply([sb("m1", "M", 6)], {"m1": policy_})  # noqa: E731
m_apply(pol("a.test", "b.test"))
first = mark_rules()
check("10 a DNS group gets a mark, never 0", (len(first), first[0] > 0), (1, True))
m_apply(pol("a.test", "b.test", "c.test"))
check("10 a name added: same mark (open connections continue)", mark_rules(), first)
m_apply(pol("a.test", "b.test", "c.test") | {"exact_domains": {
    **pol("a.test", "b.test", "c.test")["exact_domains"], **pol("d.test", port=22)["exact_domains"]}})
both = mark_rules()
check("10 another group added: this group keeps its mark", (first[0] in both, len(both)), (True, 2))
m_apply(pol("a.test", "c.test") | {"exact_domains": {
    **pol("a.test", "c.test")["exact_domains"], **pol("d.test", port=22)["exact_domains"]}})
after = mark_rules()
check("10 a name removed: that group gets a new mark, the other keeps its own",
      (first[0] in after, len(set(after) & set(both)), len(after)), (False, 1, 2))
check("10 and its set is emptied (addresses learned again)", "flush set inet" in scripts[-1], True)

# 11. builtin DNS filter: TTL timeouts
fbi = fb.BuiltinFilter.__new__(fb.BuiltinFilter)
fbi.lock, fbi.nft_lock, fbi.expiry, fbi.by_source = threading.Lock(), threading.Lock(), {}, {}
sent = []
fbi.nft = types.SimpleNamespace(cmd=lambda cmd: (sent.append(cmd), (0, "", ""))[1])
plan = check_.plans["M"]
g = next(iter(plan.dns_groups))
set4 = plan.dns_set(g, "4")
fbi._learn(plan, g, [("192.0.2.1", 20), ("2001:db8::1", 0)])
check("11 timeout = TTL + 5 s, per address family set", sorted(list(sent)), sorted([
    f"add element inet {T} {set4} {{ 192.0.2.1 timeout 25s }}",
    f"add element inet {T} {plan.dns_set(g, '6')} {{ 2001:db8::1 timeout 5s }}"]))
sent.clear()
fbi._learn(plan, g, [("192.0.2.1", 10)])
timeouts = [int(re.search(r"timeout (\d+)s", x).group(1)) for x in sent]
check("11 a later answer with less time left: added again, not shortened",
      [24 <= t <= 25 for t in timeouts], [True])
sent.clear()
fbi._learn(plan, g, [("192.0.2.1", 300)])
check("11 a later answer with more time: renewed",
      list(sent), [f"add element inet {T} {set4} {{ 192.0.2.1 timeout 305s }}"])
sent.clear()
fbi.apply({})
fbi._learn(plan, g, [("192.0.2.1", 10)])
check("11 after an update: added again whatever its TTL",
      list(sent), [f"add element inet {T} {set4} {{ 192.0.2.1 timeout 15s }}"])


def a_reply(ttls):
    import struct as _s
    q = _s.pack(">HHHHHH", 1, 0x8180, 1, len(ttls), 0, 0) + b"\x01x\x04test\x00" + _s.pack(">HH", 1, 1)
    for addr_, ttl in ttls:
        q += b"\xc0\x0c" + _s.pack(">HHIH", 1, 1, ttl, 4) + bytes(map(int, addr_.split(".")))
    return q


check("11 TTLs read from the answer; a repeated address keeps its longest TTL",
      fb.answer_records(a_reply([("192.0.2.1", 30), ("192.0.2.2", 60), ("192.0.2.1", 90)])),
      [("192.0.2.1", 90), ("192.0.2.2", 60)])

ok = True
for name, got, want in checks:
    status = "PASS" if got == want else "FAIL"
    ok &= got == want
    print(f"{status}  {name:<62} got={got} expected={want}")
sys.exit(0 if ok else 1)
