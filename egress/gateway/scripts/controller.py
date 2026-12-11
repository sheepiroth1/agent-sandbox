#!/usr/bin/env python3

import ipaddress
import json
import logging
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time

from pathlib import Path

# Shared allowlist merge core (parsers / loaders / union-merge / conflict
# detection). Host path: helper_scripts/merge_allowlist.py (added to sys.path
# below); in the gateway container all scripts are flattened into /opt/gateway/scripts/.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
# Host layout: egress/gateway/scripts/ -> repo/helper_scripts (merge_allowlist)
# and repo/egress/sing-box/scripts (singbox_loader).
_REPO = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
for _sub in (os.path.join(_REPO, "helper_scripts"),
             os.path.join(_REPO, "egress", "sing-box", "scripts")):
    if os.path.isdir(_sub) and _sub not in sys.path:
        sys.path.insert(0, _sub)
import merge_allowlist as ac
import singbox_loader as sl
import address_check as addr

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler


SANDBOXES_FILE = Path(os.getenv("SANDBOXES_FILE", "/etc/egress/sandboxes.json"))
BASELINE_DIR = Path(os.getenv("BASELINE_DIR", "/etc/egress/global_rules"))
PROJECT_DIR = Path(os.getenv("PROJECT_DIR", "/etc/egress/project_rules"))
MERGED_DIR = Path(os.getenv("MERGED_DIR", "/etc/egress/merged"))
RUNTIME_DIR = Path(os.getenv("RUNTIME_DIR", "/var/lib/egress"))
WG_KEYS_DIR = Path(os.getenv("WG_KEYS_DIR", "/etc/egress/wg-keys"))
RULE_DIR = RUNTIME_DIR / "rules"
CONFIG_FILE = RUNTIME_DIR / "config.json"
# Project -> slot (address_check.ProjectSlots). On the host (RUNTIME_DIR is a
# host folder), so a restarted gateway gives every project the same slot.
PROJECT_SLOTS_FILE = RUNTIME_DIR / "project_slots.json"

WG_LISTEN_PORT = int(os.getenv("WG_LISTEN_PORT", "51820"))
WG_GATEWAY_IP = os.getenv("WG_GATEWAY_IP", "10.100.0.1")
WG_SUBNET = os.getenv("WG_SUBNET", "10.100.0.0/24")
WG6_GATEWAY_IP = os.getenv("WG6_GATEWAY_IP", "fd10:100::1")
WG6_SUBNET = os.getenv("WG6_SUBNET", "fd10:100::/64")
SINGBOX_DNS_SERVER = os.getenv("SINGBOX_DNS_SERVER", "tls://1.1.1.1")
SANDBOX_NET_PREFIX = os.getenv("SANDBOX_NET_PREFIX", "10.90")
# Local hosts the sandboxes may reach, all set by start_gateway.py (empty when unknown).
# Each has an allowlist keyword (replaced by the address) and DNS names the gateway
# answers. Sandboxes run with --no-hosts, so these answers are the only mapping.
# CONTAINER_HOST: ip or domain name of the host running the container (the podman
# host). Platform-independent: WSL Linux side on WSL, the box itself on plain Linux.
CONTAINER_HOST_IP = os.getenv("CONTAINER_HOST_IP", "")
# WSL_HOST: ip or domain name of the WSL host (the Windows machine hosting WSL).
# WSL-only: not detected on plain Linux.
WSL_HOST_IP = os.getenv("WSL_HOST_IP", "")
WSL_HOST_NAME = os.getenv("WSL_HOST_NAME", "")      # "<hostname>.local"
# sing-box's TUN drops link-local destinations (169.254.0.0/16) before routing, so
# sandboxes cannot use the container host address (pasta's 169.254.1.2) directly. They
# get this stand-in address instead (RFC 2544 benchmark range, never on a real
# network); the allowlist matches it, then a route rule rewrites it to the real
# address.
CONTAINER_HOST_SANDBOX_IP = os.getenv("CONTAINER_HOST_SANDBOX_IP", "198.18.0.2")


def sandbox_address(real):
    return CONTAINER_HOST_SANDBOX_IP if real and ipaddress.ip_address(real).is_link_local else real


# @container-host / @wsl-host keyword table (shared with merge_allowlist so the
# merge/load logic is identical). Computed from the same env vars.
LOCAL_HOSTS = ac.LOCAL_HOSTS
# Stand-in address -> real address. sing-box rewrites the destination first; the
# allowlist then matches the real address, so keywords expand to the real address.
ADDRESS_OVERRIDES = {sandbox_address(real): real for real in (CONTAINER_HOST_IP, WSL_HOST_IP)
                     if real and sandbox_address(real) != real}
# The container shares the host kernel, so this reflects whether the host has IPv6.
HAS_IPV6 = Path("/proc/sys/net/ipv6").is_dir()

DEBOUNCE_SECONDS = 0.5
SANDBOX_POLL_SECONDS = 2.0
# An update that failed or left nftables, the DNS filter and the sing-box rule
# set on different versions (out_of_sync() finds something) is redone up to
# SYNC_RETRIES times, SYNC_RETRY_SECONDS apart. Still failing: the projects to
# blame are cut off (their WireGuard peers removed); a failure not tied to a
# project stops the gateway. Failures count as one run until the gateway has
# been in sync for SYNC_STABLE_SECONDS (so a dnsmasq that keeps exiting soon
# after it starts is not retried forever).
SYNC_RETRIES = 3
SYNC_RETRY_SECONDS = 1
SYNC_STABLE_SECONDS = 10
# Changes made by hand are noticed at once (nft monitor, inotify on the rule set
# folder, dnsmasq exits); this full check is the backstop.
SYNC_CHECK_SECONDS = 300
# The controller's log (also in `podman logs`), kept on the host after the
# gateway stops: every update, retry, blocked project and why the gateway
# stopped, with the next step to take.
CONTROLLER_LOG = Path(os.getenv("LOG_DIR", "/var/log/egress")) / "controller.log"
# Blocked projects and why the gateway stopped, for the TUI.
STATUS_FILE = Path(os.getenv("LOG_DIR", "/var/log/egress")) / "gateway_status.json"
# Container path -> host path of the gateway's mounts (start_gateway.py).
try:
    HOST_PATHS = json.loads(os.getenv("HOST_PATHS", "{}"))
except ValueError:
    HOST_PATHS = {}
# dnsmasq filter only: how long an address returned by a sandbox's DNS stays
# allowed after its first answer or the last new connection to it (dnsmasq
# cannot pass the DNS TTL to nftables, and adding an address again does not
# renew its timer). The builtin filter uses each answer's TTL + 5 s instead.
DNS_SET_TIMEOUT = int(os.getenv("DNS_SET_TIMEOUT", "3600"))
# Which DNS filter answers the sandboxes (address_check.py):
#   builtin  one filter inside this controller for all projects, default
#            (dns_filter_builtin.py); addresses expire with the DNS answer's TTL
#   dnsmasq  one dnsmasq per project, port 5300 + project slot
#            (dns_filter_dnsmasq.py); addresses expire after DNS_SET_TIMEOUT
DNS_FILTER = os.getenv("DNS_FILTER", "builtin")
DNSMASQ_CONF_DIR = RUNTIME_DIR / "dnsmasq"
LOG_DIR = Path(os.getenv("LOG_DIR", "/var/log/egress"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
try:
    import logging.handlers
    CONTROLLER_LOG.parent.mkdir(parents=True, exist_ok=True)
    _file_log = logging.handlers.RotatingFileHandler(
        CONTROLLER_LOG, maxBytes=5_000_000, backupCount=2, encoding="utf-8")
    _file_log.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.getLogger().addHandler(_file_log)
except OSError as _e:
    logging.warning("Cannot write %s: %s (log only in podman logs)", CONTROLLER_LOG, _e)


def host_path(text: str) -> str:
    """`text` with the gateway's container paths replaced by the host paths."""
    for inside, outside in sorted(HOST_PATHS.items(), key=lambda kv: -len(kv[0])):
        text = text.replace(inside, outside)
    return text

log = logging.getLogger("egress-controller")

running = True
singbox_process = None
boringtun_process = None


def stop_handler(signum, frame):
    global running
    running = False


signal.signal(signal.SIGTERM, stop_handler)
signal.signal(signal.SIGINT, stop_handler)


def load_sandboxes():
    if not SANDBOXES_FILE.exists():
        return []
    data = json.loads(SANDBOXES_FILE.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("sandboxes.json must contain an array")
    sandboxes, seen_ids, seen_addrs = [], set(), set()
    for item in data:
        if "wg_address" not in item or "wg_public_key" not in item:
            logging.warning("Skipping sandboxes.json entry without wg_address/wg_public_key: %s", item.get("id", "<unknown>"))
            continue
        sandbox_id = item["id"]
        project = item.get("project", sandbox_id)
        wg_address = item["wg_address"]
        wg_public_key = item["wg_public_key"]
        wg6_address = item.get("wg6_address")
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", sandbox_id):
            raise ValueError(f"Invalid sandbox ID: {sandbox_id}")
        if sandbox_id in seen_ids:
            raise ValueError(f"Duplicate sandbox ID: {sandbox_id}")
        if wg_address in seen_addrs:
            raise ValueError(f"Duplicate WireGuard address: {wg_address}")
        try:
            ipaddress.ip_address(wg_address)
        except ValueError:
            raise ValueError(f"Invalid WireGuard address for {sandbox_id}: {wg_address}")
        if wg6_address:
            if wg6_address in seen_addrs:
                raise ValueError(f"Duplicate WireGuard IPv6 address: {wg6_address}")
            try:
                ipaddress.ip_address(wg6_address)
            except ValueError:
                raise ValueError(f"Invalid WireGuard IPv6 for {sandbox_id}: {wg6_address}")
            seen_addrs.add(wg6_address)
        if not wg_public_key:
            raise ValueError(f"Missing WireGuard public key for {sandbox_id}")
        seen_ids.add(sandbox_id)
        seen_addrs.add(wg_address)
        sandboxes.append({
            "id": sandbox_id,
            "project": project,
            "wg_address": wg_address,
            "wg_public_key": wg_public_key,
            "wg6_address": wg6_address,
        })
    return sandboxes


def compile_project_policy(project):
    """Merge baseline+project (merge_allowlist) and format for sing-box (singbox_loader).
    Thin delegator: the merge is pure union (most-permissive); the source-tagged
    accounting is retained in the MergedResult. Behavior identical to the
    inlined version (unit_union_merge.py oracle passes)."""
    proj_dir = PROJECT_DIR / project
    result = ac.merge(BASELINE_DIR, proj_dir)
    if result.conflicts:
        log.warning("Project %s: network rule conflicts:\n%s", project, result.conflicts)
    sl.write_merged_files(project, result, MERGED_DIR)
    return sl.policy_dict(result)


def compile_policies(sandboxes):
    cache = {}
    result = {}
    for sandbox in sandboxes:
        project = sandbox["project"]
        if project not in cache:
            cache[project] = compile_project_policy(project)
        result[sandbox["id"]] = cache[project]
    return result


def dns_server_config(spec):
    """Turn 'tls://1.1.1.1', 'udp://10.88.0.1:53', '1.1.1.1' etc. into a sing-box 1.12+ server object."""
    scheme, sep, rest = spec.partition("://")
    if not sep:
        scheme, rest = "udp", spec
    if scheme not in ("udp", "tcp", "tls", "https", "quic", "h3"):
        raise ValueError(f"Unsupported SINGBOX_DNS_SERVER scheme: {spec}")
    hostport, _, path = rest.partition("/")
    server = {"type": scheme, "tag": "default-dns"}
    if hostport.startswith("["):
        host, _, port = hostport[1:].partition("]")
        port = port.lstrip(":")
    elif hostport.count(":") == 1:
        host, port = hostport.split(":")
    else:
        host, port = hostport, ""
    server["server"] = host
    if port:
        server["server_port"] = int(port)
    if path and scheme in ("https", "h3"):
        server["path"] = "/" + path
    return server


DOMAIN_NAME_REGEX = r"^[^:]*[^0-9.:][^:]*$"
# Optional extra DNS records, read at start. One per line:
#   <name> <address>          A/AAAA record
#   <name> CNAME <target>     CNAME, followed by the target's own records
# tests/network/run_network_tests.py uses it for its test names.
EXTRA_HOSTS_FILE = RUNTIME_DIR / "extra_hosts"


def read_extra_hosts():
    """Returns ({name: address}, {name: cname_target})."""
    hosts, cnames = {}, {}
    try:
        lines = EXTRA_HOSTS_FILE.read_text().splitlines()
    except FileNotFoundError:
        return hosts, cnames
    for line in lines:
        parts = line.split("#", 1)[0].split()
        if len(parts) == 2:
            ipaddress.ip_address(parts[1])
            hosts[parts[0].lower()] = parts[1]
        elif len(parts) == 3 and parts[1].upper() == "CNAME":
            cnames[parts[0].lower()] = parts[2].lower()
    return hosts, cnames


def extra_cname_rules(hosts, cnames):
    """DNS rules answering each CNAME name like a real resolver: the CNAME
    record, then the target's A/AAAA records (owner = the target)."""
    rules = []
    for name, target in sorted(cnames.items()):
        address = hosts.get(target)
        if not address:
            raise ValueError(f"{EXTRA_HOSTS_FILE}: CNAME target {target} has no address line")
        kind = "AAAA" if ":" in address else "A"
        for qtype in ("A", "AAAA"):
            answer = [f"{name}. 60 IN CNAME {target}."]
            if qtype == kind:
                answer.append(f"{target}. 60 IN {kind} {address}")
            rules.append({"domain": [name], "query_type": [qtype], "action": "predefined",
                          "rcode": "NOERROR", "answer": answer})
    return rules


def generate_static_config():
    tun_addresses = ["172.19.0.1/30"]
    if HAS_IPV6:
        tun_addresses.append("fd19::1/126")
    exclude = [f"{SANDBOX_NET_PREFIX}.0.0/16", WG_SUBNET]
    if HAS_IPV6:
        exclude.append(WG6_SUBNET)
    # sing-box's DNS is only the upstream of the DNS filter (dnsmasq per sandbox,
    # or the built-in filter), which does the filtering and feeds the address check.
    dns = {"servers": [dns_server_config(SINGBOX_DNS_SERVER)], "final": "default-dns"}
    # No ECH: HTTPS/SVCB records carry the ECH key. Without them a client sends
    # the real name in the TLS SNI (where the domain allowlist can see it)
    # instead of only a public outer name. Nothing is decrypted.
    dns["rules"] = [{"query_type": ["HTTPS", "SVCB"], "action": "predefined",
                     "rcode": "NOERROR"}]
    # Local host names (and test names) are answered here; the DNS filter
    # forwards them only if they are in the sandbox's allowlist.
    predefined = {name: [sandbox_address(address)]
                  for _, address, names in LOCAL_HOSTS if address for name in names}
    extra_hosts, extra_cnames = read_extra_hosts()
    for name, address in extra_hosts.items():
        predefined.setdefault(name, []).append(address)
    dns["rules"].extend(extra_cname_rules(extra_hosts, extra_cnames))
    if predefined:
        dns["servers"].append({"type": "hosts", "tag": "local-hosts", "predefined": predefined})
        dns["rules"].append({"domain": sorted(predefined), "server": "local-hosts"})
    # Stand-in -> real address. route-options only rewrites; it does not route. The
    # allowlist rule right after sees the real address and still decides.
    allowed_rules = [{"ip_cidr": [f"{stand_in}/32"], "action": "route-options",
                      "override_address": real}
                     for stand_in, real in ADDRESS_OVERRIDES.items()]
    # Upstream for the DNS filter, on loopback only. Sandbox DNS never reaches
    # sing-box directly: nftables redirects it to the DNS filter.
    dns_inbounds = [{"type": "direct", "tag": "dns-up", "listen": "127.0.0.1",
                     "listen_port": addr.DNS_UPSTREAM_PORT}]
    return {
        # Network log (netlog.py): debug has the name sniffed from each
        # connection and the rule that matched it. A file, not a pipe, so
        # traffic never waits on logging; netlog truncates it once read.
        "log": {"level": "debug", "timestamp": True, "output": str(LOG_DIR / "singbox.log")},
        "dns": dns,
        "inbounds": [*dns_inbounds, {
            "type": "tun",
            "tag": "tun-in",
            "interface_name": "tun0",
            "address": tun_addresses,
            "auto_route": True,
            "strict_route": True,
            # Replies to sandboxes (WG_SUBNET via wg0) and boringtun's UDP to the
            # sandbox networks must use the main table, not loop back into the TUN.
            "route_exclude_address": exclude,
        }],
        "outbounds": [{"type": "direct", "tag": "direct"}],
        "route": {
            "auto_detect_interface": True,
            "default_domain_resolver": "default-dns",
            "rule_set": [{
                "type": "local", "tag": sl.DOMAIN_RULE_SET,
                "format": "source", "path": str(RULE_DIR / f"{sl.DOMAIN_RULE_SET}.json"),
            }],
            # Two checks (allowlist_rework_plan.md):
            #   nftables (before this, address_check.py): the destination address
            #     and port must have been returned by the sandbox's own DNS lookup
            #     of an allowed name, or be in its IP allowlist. Everything that
            #     reaches sing-box passed it.
            #   here: a name in the connection (TLS SNI, HTTP Host, QUIC SNI) must
            #     be in the sandbox's domain allowlist on that port. A connection
            #     without a name was decided by nftables alone.
            # Nothing is decrypted. ECH is turned off in DNS (dns.rules), so
            # clients send the real name in the TLS SNI.
            "rules": [
                {"inbound": [i["tag"] for i in dns_inbounds], "action": "hijack-dns"},
                *allowed_rules,
                # Every sniffer (http, tls, quic and the rest); only HTTP, TLS and
                # QUIC carry a domain name.
                {"action": "sniff"},
                {"rule_set": [sl.DOMAIN_RULE_SET], "action": "route", "outbound": "direct"},
                # A name in the connection that did not match above: reject. The
                # regex skips IP literals (HTTP "Host: 10.0.0.1" is sniffed as the
                # domain "10.0.0.1"): a name has no ':' and at least one character
                # that is not a digit or a dot.
                {"protocol": ["http", "tls", "quic"], "domain_regex": [DOMAIN_NAME_REGEX],
                 "action": "reject"},
                # No name: nftables already checked address and port.
                {"action": "route", "outbound": "direct"},
            ],
        },
    }


# ── WireGuard setup (userspace via boringtun) ──────────────────────────

def setup_wireguard(sandboxes):
    global boringtun_process

    boringtun_log = Path("/var/log/egress/boringtun.log")
    # --foreground keeps boringtun as our child so we can supervise it; its
    # output goes to the log file because an unread pipe would eventually block it.
    with boringtun_log.open("ab") as log_fh:
        boringtun_process = subprocess.Popen(
            ["boringtun-cli", "wg0", "--foreground", "--disable-drop-privileges"],
            stdout=log_fh,
            stderr=subprocess.STDOUT,
        )

    for _ in range(50):
        if boringtun_process.poll() is not None:
            tail = boringtun_log.read_text(errors="replace")[-2000:]
            raise RuntimeError(f"boringtun exited (rc={boringtun_process.returncode}). Log tail:\n{tail}")
        if Path("/sys/class/net/wg0").exists():
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("wg0 interface did not appear after boringtun start")

    subprocess.run(["ip", "addr", "add", f"{WG_GATEWAY_IP}/24", "dev", "wg0"], check=True)
    if HAS_IPV6:
        subprocess.run(["ip", "-6", "addr", "add", f"{WG6_GATEWAY_IP}/64", "dev", "wg0"], check=True)
    else:
        log.info("IPv6 is not enabled on the host; gateway runs IPv4 only")

    gateway_private_key = (WG_KEYS_DIR / "gateway.key").read_text().strip()
    if not gateway_private_key:
        raise RuntimeError(f"{WG_KEYS_DIR / 'gateway.key'} is empty; delete it and run image_build/egress/build.sh to generate a new key")
    wg_conf_lines = [
        "[Interface]",
        f"PrivateKey = {gateway_private_key}",
        f"ListenPort = {WG_LISTEN_PORT}",
        "",
    ]
    for sandbox in sandboxes:
        allowed = sandbox["wg_address"] + "/32"
        if sandbox.get("wg6_address") and HAS_IPV6:
            allowed += ", " + sandbox["wg6_address"] + "/128"
        wg_conf_lines.extend([
            "[Peer]",
            f"PublicKey = {sandbox['wg_public_key']}",
            f"AllowedIPs = {allowed}",
            "",
        ])

    conf_path = Path("/tmp/wg0.conf")
    conf_path.write_text("\n".join(wg_conf_lines) + "\n")
    subprocess.run(["wg", "setconf", "wg0", str(conf_path)], check=True)
    subprocess.run(["ip", "link", "set", "wg0", "up"], check=True)

    # /proc/sys is read-only in the container; start_gateway.py sets these via --sysctl.
    knobs = ["/proc/sys/net/ipv4/ip_forward"]
    if HAS_IPV6:
        knobs.append("/proc/sys/net/ipv6/conf/all/forwarding")
    for knob in knobs:
        if Path(knob).read_text().strip() != "1":
            raise RuntimeError(f"{knob} is not 1; start the gateway with start_gateway.py (sets --sysctl)")

    conf_path.unlink()
    log.info("WireGuard interface wg0 (boringtun) configured with %d sandbox peer(s)", len(sandboxes))


def add_wg_peer(sandbox):
    allowed = sandbox["wg_address"] + "/32"
    if sandbox.get("wg6_address") and HAS_IPV6:
        allowed += "," + sandbox["wg6_address"] + "/128"
    subprocess.run(
        ["wg", "set", "wg0", "peer", sandbox["wg_public_key"], "allowed-ips", allowed],
        check=True,
    )
    log.info("Added WireGuard peer for sandbox %s (%s)", sandbox["id"], sandbox["wg_address"])


def remove_wg_peer(sandbox):
    subprocess.run(
        ["wg", "set", "wg0", "peer", sandbox["wg_public_key"], "remove"],
        check=True,
    )
    log.info("Removed WireGuard peer of sandbox %s", sandbox["id"])


def sync_wg_peers(old_sandboxes, new_sandboxes):
    old_map = {s["id"]: s for s in old_sandboxes}
    new_map = {s["id"]: s for s in new_sandboxes}
    for sid in set(old_map) - set(new_map):
        remove_wg_peer(old_map[sid])
    for sid in set(new_map) - set(old_map):
        add_wg_peer(new_map[sid])
    for sid in set(old_map) & set(new_map):
        old, new = old_map[sid], new_map[sid]
        if (old["wg_public_key"] != new["wg_public_key"]
                or old["wg_address"] != new["wg_address"]
                or old.get("wg6_address") != new.get("wg6_address")):
            remove_wg_peer(old)
            add_wg_peer(new)


# ── nftables address check + DNS filter ──────────────────────────────────

def apply_nftables():
    subprocess.run(
        ["nft", "delete", "table", "inet", addr.TABLE],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    )
    addr.nft_apply(addr.base_script(WG_LISTEN_PORT))
    log.info("Installed nftables gateway rules")


def host_names_by_network():
    """Address (as merge_allowlist writes it) -> names of @container-host / @wsl-host."""
    names = {}
    for _, address, host_names in LOCAL_HOSTS:
        if address and host_names:
            names.setdefault(str(ipaddress.ip_network(address)), []).extend(host_names)
    return names


def make_dns_filter():
    """The DNS filter selected by DNS_FILTER. Both variants take the same plans,
    fill the same nftables sets and expose ports/start/apply/check/stop."""
    if DNS_FILTER == "dnsmasq":
        import dns_filter_dnsmasq
        return dns_filter_dnsmasq.DnsmasqFilter(
            conf_dir=DNSMASQ_CONF_DIR, log_dir=LOG_DIR,
            listen4=WG_GATEWAY_IP, listen6=WG6_GATEWAY_IP, has_ipv6=HAS_IPV6)
    if DNS_FILTER == "builtin":
        import dns_filter_builtin
        return dns_filter_builtin.BuiltinFilter(
            listen4=WG_GATEWAY_IP, listen6=WG6_GATEWAY_IP, has_ipv6=HAS_IPV6,
            log_dir=LOG_DIR)
    raise ValueError(f"DNS_FILTER must be 'dnsmasq' or 'builtin', not {DNS_FILTER!r}")


class AddressCheck:
    """Keeps the nftables sets/chains and the DNS filter in line with the
    sandboxes. Everything is per project: the sandboxes of a project share its
    rules, sets, chain and DNS filter."""

    def __init__(self, slots_file=PROJECT_SLOTS_FILE):
        self.plans = {}            # project -> ProjectPlan: what nftables has
        self.wanted = {}           # project -> ProjectPlan: the last update asked for
        self.state = None          # addr.table_state() right after the last nftables update
        self.marks = addr.ConnectionMarks()
        self.slots = addr.ProjectSlots(slots_file)
        self.dns_filter = make_dns_filter()
        self.dns_filter.start()
        log.info("DNS filter: %s", self.dns_filter.name)

    def apply(self, sandboxes, policies, blocked=()):
        """nftables first (one transaction), then the DNS filter. `blocked`:
        projects left out on purpose (named in the log). Raises
        addr.UpdateError naming the projects to blame where it can.

        The transaction rewrites everything the gateway owns in its table (its
        own chains, every project's chain, sets and dispatch) and deletes any
        other chain or set, so it also undoes changes made by hand. self.plans
        is what nftables has: updated as soon as nftables succeeds, so a DNS
        filter failure does not make the next update remove things twice."""
        by_project = {}
        for s in sandboxes:
            by_project.setdefault(s["project"], []).append(s)
        listing = addr.nft_list()
        # A slot whose chain is still in nftables (its project left in an
        # update that failed) is not given to another project.
        in_use = {p.slot for p in self.plans.values()} | addr.used_slots(listing)
        slots = self.slots.update(by_project, in_use=in_use, blocked=blocked)
        new_plans = {}
        for project, members in by_project.items():
            if project not in slots:
                continue           # no free slot (logged): its sandboxes reach nothing
            new_plans[project] = addr.build_plan(
                project, slots[project], members, policies[members[0]["id"]],
                host_names_by_network=host_names_by_network(),
                stand_in_by_real={real: stand_in for stand_in, real in ADDRESS_OVERRIDES.items()})
        self.wanted = new_plans
        # A plan is only an update of the previous one if the slot is the same.
        previous = {pr: p for pr, p in self.plans.items()
                    if pr in new_plans and new_plans[pr].slot == p.slot}
        # 1. the table's own chains, 2. sets and chains of current projects,
        # 3. dispatch/redirects, 4. removals: one transaction, so no packet sees
        # a half-updated table.
        base = addr.base_script(WG_LISTEN_PORT)
        # Connection marks: a group that lost a name gets a new one (its open
        # connections are cut); the others keep theirs.
        marks, keys = {}, set()
        for pr, p in new_plans.items():
            narrowed = addr.narrowed_groups(p, previous.get(pr))
            marks[pr] = {}
            for g in p.dns_groups:
                key = (pr, p.slot, g)
                keys.add(key)
                marks[pr][g] = self.marks.get(key, renew=g in narrowed)
        self.marks.keep(keys)
        parts = {pr: addr.project_script(p, previous.get(pr), has_ipv6=HAS_IPV6,
                                         set_timeout=DNS_SET_TIMEOUT, marks=marks[pr],
                                         refresh_on_new=DNS_FILTER == "dnsmasq")
                 for pr, p in new_plans.items()}
        script = base + "".join(parts.values())
        script += addr.dispatch_script(new_plans, self.dns_filter.ports(new_plans),
                                       has_ipv6=HAS_IPV6)
        script += addr.cleanup_script(
            listing, {p.chain for p in new_plans.values()},
            set().union(*(p.all_sets(HAS_IPV6) for p in new_plans.values())))
        try:
            addr.nft_apply(script)
        except RuntimeError as e:
            log.error("%s", e)
            raise addr.UpdateError(addr.nft_failure(base, parts, str(e))) from e
        self.plans = new_plans
        self.state = addr.table_state(addr.nft_list())
        self.dns_filter.apply(new_plans)

    def check(self):
        """[(project or None, text)]: DNS filter processes that exited."""
        return self.dns_filter.check()

    def out_of_sync(self):
        """[(project or None, text)]: what nftables (the live table) and the DNS
        filter have that differs from the plans of the last update, and any
        change to the table since then that the controller did not make."""
        ports = self.dns_filter.ports(self.wanted)
        listing = addr.nft_list()
        if listing is None:
            problems = [(None, f"nftables: table {addr.TABLE} is missing")]
        else:
            problems = addr.table_problems(listing, self.wanted, ports, has_ipv6=HAS_IPV6)
            if self.state is not None:
                problems += addr.state_changes(self.state, addr.table_state(listing), self.wanted)
        return problems + self.dns_filter.out_of_sync(self.wanted)

    def stop(self):
        self.dns_filter.stop()


def out_of_sync(sandboxes, policies, address_check):
    """[(project or None, text)]: whether the three mechanisms are on the same
    version: nftables and the DNS filter match the last update's plans
    (AddressCheck.out_of_sync) and the sing-box rule set file holds that
    update's rules. [] when all three match. sing-box itself has no way to tell
    which rules it loaded: it reloads the file when it changes."""
    problems = address_check.out_of_sync()
    want = json.loads(json.dumps({"version": 3, "rules": sl.build_rules(sandboxes, policies)}))
    try:
        have = json.loads((RULE_DIR / f"{sl.DOMAIN_RULE_SET}.json").read_text())
    except (OSError, ValueError):
        have = None
    if have != want:
        problems.append((None, "sing-box rule set file does not hold the current rules"))
    return problems


def describe(problems):
    return host_path("; ".join(f"[{p}] {t}" if p else t for p, t in problems))


BLOCKED_NEXT_STEP = ("To try again: fix the cause, then edit one of the project's rule files "
                     "or start or stop one of its sandboxes.")
STOPPED_NEXT_STEP = ("Fix the cause, then start the gateway: g then s in the TUI, or "
                     "egress/gateway/start_gateway.py.")


def write_status(blocked, stopped=None):
    """gateway_status.json (read by the TUI): the projects cut off (with why)
    and, when the gateway stopped itself, why. The details are in
    controller.log."""
    try:
        sl.atomic_json(STATUS_FILE, {
            "updated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "log": host_path(str(CONTROLLER_LOG)),
            "blocked_projects": blocked,
            "stopped": stopped,
        })
    except OSError as e:
        log.warning("Cannot write %s: %s", STATUS_FILE, e)


def sync_peers(peers, sandboxes, blocked):
    """WireGuard peers for every sandbox whose project is not blocked. Returns
    the new peer list."""
    target = [s for s in sandboxes if s["project"] not in blocked]
    sync_wg_peers(peers, target)
    return target


class GatewayStopped(Exception):
    """The gateway cannot get nftables, the DNS filter and the sing-box rule set
    in line, for a reason not tied to one project."""


class NftMonitor:
    """`nft monitor`: flags any change to the gateway table except the
    addresses the DNS filter adds to the d_ sets, so the controller checks it at
    once. The controller's own updates are flagged too (their check finds
    nothing). Restarted when it exits (at most once every RESTART_SECONDS)."""

    RESTART_SECONDS = 10

    def __init__(self):
        self.proc = None
        self.started = 0.0
        self.event = threading.Event()

    @staticmethod
    def relevant(line):
        if f"inet {addr.TABLE}" not in line:
            return False
        return not re.match(rf"\s*(add|delete|destroy) element inet {addr.TABLE} d_", line)

    def start(self):
        self.started = time.monotonic()
        try:
            self.proc = subprocess.Popen(["nft", "monitor"], stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, text=True)
        except OSError as e:
            self.proc = None
            log.warning("Cannot start nft monitor: %s (changes found by the periodic check)", e)
            return
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def _read(self, proc):
        for line in proc.stdout:
            if self.relevant(line):
                self.event.set()

    def changed(self):
        if self.event.is_set():
            self.event.clear()
            return True
        return False

    def check(self):
        if self.proc is not None and self.proc.poll() is None:
            return
        if time.monotonic() - self.started < self.RESTART_SECONDS:
            return
        if self.proc is not None:
            log.warning("nft monitor exited (rc=%s); restarting", self.proc.returncode)
        self.start()
        self.event.set()           # a change may have been missed

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


# ── network log: ulogd2 (nftables drops) and netlog.py ─────────────────────

ULOGD_CONF = RUNTIME_DIR / "ulogd.conf"


def ulogd_conf():
    plugins = next(iter(sorted(Path("/usr/lib").glob("*/ulogd"))), Path("/usr/lib/ulogd"))
    return "\n".join([
        "# Generated by controller.py: nftables drops (NFLOG) -> nft-drops.json (netlog.py)",
        "[global]",
        f'logfile="{LOG_DIR / "ulogd.log"}"',
        "loglevel=5",
        *(f'plugin="{plugins}/ulogd_{name}.so"' for name in
          ("inppkt_NFLOG", "raw2packet_BASE", "filter_IP2STR", "output_JSON")),
        "stack=log1:NFLOG,base1:BASE,ip2str1:IP2STR,json1:JSON",
        "",
        "[log1]",
        f"group={addr.NFLOG_GROUP}",
        "",
        "[json1]",
        "sync=1",
        f'file="{LOG_DIR / "nft-drops.json"}"',
        "",
    ])


class Helper:
    """A network-log process. Restarted when it exits (at most once every
    RESTART_SECONDS); a failure never stops the gateway or affects traffic,
    the raw logs just wait for it."""

    RESTART_SECONDS = 10

    def __init__(self, name, argv, env=None):
        self.name, self.argv, self.env = name, argv, env
        self.proc = None
        self.started = 0.0

    def start(self):
        self.started = time.monotonic()
        try:
            self.proc = subprocess.Popen(self.argv, env=self.env)
            log.info("Started %s", self.name)
        except OSError as e:
            self.proc = None
            log.warning("Cannot start %s: %s (network log incomplete)", self.name, e)

    def check(self):
        if self.proc is not None and self.proc.poll() is None:
            return
        if time.monotonic() - self.started < self.RESTART_SECONDS:
            return
        if self.proc is not None:
            log.warning("%s exited (rc=%s); restarting", self.name, self.proc.returncode)
        self.start()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def start_network_log():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    # Logs of the previous design: one dnsmasq-<sandbox-id>.log per sandbox
    # ever started, never deleted. Query logs are now dns-<sandbox-id>.log.
    for old in LOG_DIR.glob("dnsmasq-*.log"):
        old.unlink(missing_ok=True)
    ULOGD_CONF.write_text(ulogd_conf())
    helpers = [
        Helper("ulogd2", ["ulogd", "-c", str(ULOGD_CONF)]),
        Helper("netlog", [sys.executable, os.path.join(_HERE, "netlog.py")],
               env={**os.environ, "LOG_DIR": str(LOG_DIR),
                    "SANDBOXES_FILE": str(SANDBOXES_FILE)}),
    ]
    for helper in helpers:
        helper.start()
    return helpers


# ── filesystem watcher ──────────────────────────────────────────────────

class PolicyChangeHandler(FileSystemEventHandler):
    def __init__(self):
        self._event = threading.Event()

    def on_any_event(self, event):
        # Reading the allowlists fires inotify open/close events; reacting to
        # them makes every policy reload trigger the next one.
        if event.event_type in ("opened", "closed_no_write"):
            return
        self._event.set()

    def wait(self, timeout=None):
        return self._event.wait(timeout=timeout)

    def clear(self):
        self._event.clear()


def start_watcher():
    # The whole project_rules folder is watched, not one folder per project:
    # a watch on a project folder stops working when that folder is removed and
    # created again, and new projects need no new watch.
    handler = PolicyChangeHandler()
    observer = Observer()
    # Recursive so the allowed_*.d/ category folders are watched too.
    observer.schedule(handler, str(BASELINE_DIR), recursive=True)
    observer.schedule(handler, str(PROJECT_DIR), recursive=True)
    # The sing-box rule set: a change (also the controller's own writes) only
    # starts a check.
    rule_set_handler = PolicyChangeHandler()
    observer.schedule(rule_set_handler, str(RULE_DIR), recursive=False)
    observer.daemon = True
    observer.start()
    return observer, handler, rule_set_handler


def start_singbox():
    subprocess.run(["sing-box", "check", "-c", str(CONFIG_FILE)], check=True)
    log.info("Starting sing-box")
    return subprocess.Popen(["sing-box", "run", "-c", str(CONFIG_FILE)])


# ── main ────────────────────────────────────────────────────────────────

def main():
    global singbox_process

    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    RULE_DIR.mkdir(parents=True, exist_ok=True)
    MERGED_DIR.mkdir(parents=True, exist_ok=True)

    sandboxes = load_sandboxes()
    setup_wireguard(sandboxes)
    peers = list(sandboxes)    # sandboxes with a WireGuard peer

    # sing-box needs the rule set file to start; nftables lets nothing through
    # until the first update below.
    policies = compile_policies(sandboxes)
    sl.write_rule_set(sandboxes, policies, RULE_DIR)

    config = generate_static_config()
    sl.atomic_json(CONFIG_FILE, config)

    apply_nftables()
    helpers = start_network_log()

    singbox_process = start_singbox()
    address_check = AddressCheck()
    monitor = NftMonitor()
    monitor.start()
    observer, handler, rule_set_handler = start_watcher()

    try:
        sandboxes_mtime = SANDBOXES_FILE.stat().st_mtime
    except FileNotFoundError:
        sandboxes_mtime = 0
    last_sandbox_poll = time.monotonic()

    applied = list(sandboxes)  # the sandboxes (and `policies`) of the last update
    blocked = {}               # project -> {"since", "problems"}: cut off
    trying = set()             # blocked projects included again in this run of attempts
    failures = 0               # failed attempts in a row
    last_failure = 0.0
    retry_at = None
    need_update = True         # the first update: nftables, DNS filter, rule set
    last_sync_check = time.monotonic()
    write_status(blocked)

    log.info("Gateway started with %d sandbox(es) — DNS upstream: %s", len(sandboxes), SINGBOX_DNS_SERVER)

    def attempt(active, active_policies):
        """One full update; [] when nftables, the DNS filter and the rule set
        are on the same version afterwards."""
        try:
            address_check.apply(active, active_policies,
                                blocked={p for p in blocked if p not in trying})
            sl.write_rule_set(active, active_policies, RULE_DIR)
        except addr.UpdateError as e:
            return e.problems
        except Exception as e:
            log.exception("Policy update failed")
            return [(None, f"update failed: {e}")]
        return check(active, active_policies)

    def check(active, active_policies):
        try:
            return out_of_sync(active, active_policies, address_check)
        except Exception as e:
            return [(None, f"cannot check: {e!r}")]

    while running:
        if singbox_process.poll() is not None:
            raise RuntimeError("sing-box exited unexpectedly")
        if boringtun_process and boringtun_process.poll() is not None:
            raise RuntimeError("boringtun exited unexpectedly")
        for helper in helpers:
            helper.check()
        monitor.check()

        now = time.monotonic()
        sandboxes_changed = changed = False
        if now - last_sandbox_poll >= SANDBOX_POLL_SECONDS:
            last_sandbox_poll = now
            try:
                current_mtime = SANDBOXES_FILE.stat().st_mtime
            except FileNotFoundError:
                current_mtime = sandboxes_mtime
            if current_mtime != sandboxes_mtime:
                sandboxes_mtime = current_mtime
                sandboxes_changed = changed = True

        if handler.wait(timeout=0):
            time.sleep(DEBOUNCE_SECONDS)
            handler.clear()
            changed = True

        if changed:
            need_update = True
            trying = set(blocked)  # a change gives blocked projects another try
        if retry_at is not None and now >= retry_at:
            retry_at = None
            need_update = True

        problems = None            # None: nothing was applied or checked
        updated = False
        if need_update:
            need_update = False
            try:
                if sandboxes_changed:
                    new_sandboxes = load_sandboxes()
                    old_ids = {s["id"] for s in sandboxes}
                    for s in new_sandboxes:
                        if s["id"] not in old_ids:
                            proj_dir = PROJECT_DIR / s["project"]
                            proj_dir.mkdir(parents=True, exist_ok=True)
                            for name in ("allowed_domains.conf", "allowed_ips.conf"):
                                f = proj_dir / name
                                if not f.exists():
                                    f.touch()
                    sandboxes = new_sandboxes
                    log.info("Sandbox list updated (%d sandboxes)", len(sandboxes))
                    running_projects = {s["project"] for s in sandboxes}
                    for project in [p for p in blocked if p not in running_projects]:
                        log.info("Project %s: no sandbox left; no longer blocked", project)
                        blocked.pop(project)
                        trying.discard(project)
                    write_status(blocked)
                active = [s for s in sandboxes
                          if s["project"] not in blocked or s["project"] in trying]
                # Every allowlist is checked first: an invalid one rejects the
                # update before anything is applied (nothing to retry: the
                # previous policy is still applied everywhere).
                new_policies = compile_policies(active)
            except Exception:
                log.exception("Update rejected; previous policy remains active")
                trying = set()     # blocked projects stay blocked until the next change
                # Sandboxes that stopped lose their peer anyway; new ones get
                # theirs and reach nothing until an update applies.
                try:
                    peers = sync_peers(peers, sandboxes, blocked)
                except Exception as e:
                    problems = [(None, f"WireGuard peers: {e}")]
            else:
                applied, policies = active, new_policies
                try:
                    peers = sync_peers(peers, sandboxes, blocked)
                except Exception as e:
                    problems = [(None, f"WireGuard peers: {e}")]
                else:
                    problems = attempt(applied, policies)
                    updated = True
        elif retry_at is None:
            # In sync: check when something may have changed it.
            due = now - last_sync_check >= SYNC_CHECK_SECONDS
            if monitor.changed() | rule_set_handler.wait(timeout=0) | due:
                rule_set_handler.clear()
                problems = check(applied, policies)
            else:
                problems = address_check.check() or None

        if problems is not None:
            last_sync_check = now
            # Only a project being applied can be blamed; anything else (a
            # left-over of a project that left, the table, the rule set file)
            # concerns every project.
            active_projects = {s["project"] for s in applied}
            problems = [(p if p in active_projects else None, t) for p, t in problems]

        if problems:
            if now - last_failure > SYNC_STABLE_SECONDS:
                failures = 0
            last_failure = now
            failures += 1
            if failures <= SYNC_RETRIES:
                log.warning("Out of sync (attempt %d of %d), retrying in %d s: %s",
                            failures, SYNC_RETRIES + 1, SYNC_RETRY_SECONDS, describe(problems))
                retry_at = now + SYNC_RETRY_SECONDS
            else:
                failures = 0
                to_block = {p for p, _ in problems}
                if None in to_block:
                    reason = describe(problems)
                    log.error("Out of sync after %d retries, not tied to one project; "
                              "stopping the gateway: %s\n%s", SYNC_RETRIES, reason,
                              STOPPED_NEXT_STEP)
                    write_status(blocked, {"since": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                           "problems": [host_path(t) for _, t in problems],
                                           "next_step": STOPPED_NEXT_STEP})
                    raise GatewayStopped(reason)
                since = time.strftime("%Y-%m-%dT%H:%M:%S%z")
                for project in sorted(to_block):
                    blocked[project] = {"since": since,
                                        "problems": [host_path(t) for p, t in problems
                                                     if p == project],
                                        "next_step": BLOCKED_NEXT_STEP}
                    log.error("Project %s: out of sync after %d retries; its sandboxes are "
                              "cut off: %s\n%s", project, SYNC_RETRIES,
                              describe([x for x in problems if x[0] == project]),
                              BLOCKED_NEXT_STEP)
                trying -= to_block
                try:
                    peers = sync_peers(peers, sandboxes, blocked)
                except Exception as e:
                    write_status(blocked, {"since": since,
                                           "problems": [f"cannot cut off {sorted(to_block)}: {e}"],
                                           "next_step": STOPPED_NEXT_STEP})
                    raise GatewayStopped(f"cannot remove the WireGuard peers of "
                                         f"{sorted(to_block)}: {e}") from e
                write_status(blocked)
                need_update = True     # apply again without them
        elif problems == []:
            # Blocked projects tried again whose rules are now applied and in sync.
            back = trying & {s["project"] for s in applied}
            if back:
                for project in sorted(back):
                    log.info("Project %s: in sync again; its sandboxes are connected", project)
                    blocked.pop(project, None)
                trying -= back
                try:
                    peers = sync_peers(peers, sandboxes, blocked)
                except Exception as e:
                    write_status(blocked, {"since": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                           "problems": [f"WireGuard peers: {e}"],
                                           "next_step": STOPPED_NEXT_STEP})
                    raise GatewayStopped(f"WireGuard peers: {e}") from e
                write_status(blocked)
            if updated:
                log.info("Policy updated; nftables, DNS filter and sing-box rule set in sync%s",
                         f" (after {failures} failed attempt(s))" if failures else "")
            # failures is not reset here: only SYNC_STABLE_SECONDS in sync does
            # that (a dnsmasq that exits soon after each start is not retried forever).

        if not need_update and retry_at is None:
            handler.wait(timeout=1.0)
        elif retry_at is not None:
            handler.wait(timeout=max(0.0, retry_at - time.monotonic()))

    log.info("Stopping gateway")
    observer.stop()
    observer.join(timeout=5)
    monitor.stop()
    address_check.stop()
    for helper in helpers:
        helper.stop()

    if singbox_process:
        singbox_process.terminate()
        try:
            singbox_process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            singbox_process.kill()

    if boringtun_process:
        boringtun_process.terminate()
        try:
            boringtun_process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            boringtun_process.kill()


if __name__ == "__main__":
    try:
        main()
    except GatewayStopped as e:
        log.error("Gateway stopped: %s\n%s", e, STOPPED_NEXT_STEP)
        if singbox_process:
            singbox_process.terminate()
        if boringtun_process:
            boringtun_process.terminate()
        sys.exit(1)
    except Exception as e:
        log.exception("Gateway startup/runtime failure")
        write_status({}, {"since": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                          "problems": [host_path(f"{type(e).__name__}: {e}")],
                          "next_step": STOPPED_NEXT_STEP})
        if singbox_process:
            singbox_process.terminate()
        if boringtun_process:
            boringtun_process.terminate()
        sys.exit(1)
