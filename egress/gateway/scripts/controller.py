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
# detection). Sibling layout on host: egress/sing-box/scripts/merge_allowlist.py;
# in the gateway container all scripts are flattened into /opt/gateway/scripts/.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
# Host layout: egress/gateway/scripts/ -> repo/helper-scripts (merge_allowlist)
# and repo/egress/sing-box/scripts (singbox_loader).
_REPO = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
for _sub in (os.path.join(_REPO, "helper-scripts"),
             os.path.join(_REPO, "egress", "sing-box", "scripts")):
    if os.path.isdir(_sub) and _sub not in sys.path:
        sys.path.insert(0, _sub)
import merge_allowlist as ac
import singbox_loader as sl

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler


AGENTS_FILE = Path(os.getenv("AGENTS_FILE", "/etc/egress/agents.json"))
BASELINE_DIR = Path(os.getenv("BASELINE_DIR", "/etc/egress/global_rules"))
PROJECT_DIR = Path(os.getenv("PROJECT_DIR", "/etc/egress/project_rules"))
MERGED_DIR = Path(os.getenv("MERGED_DIR", "/etc/egress/merged"))
RUNTIME_DIR = Path(os.getenv("RUNTIME_DIR", "/var/lib/egress"))
WG_KEYS_DIR = Path(os.getenv("WG_KEYS_DIR", "/etc/egress/wg-keys"))
RULE_DIR = RUNTIME_DIR / "rules"
CONFIG_FILE = RUNTIME_DIR / "config.json"

WG_LISTEN_PORT = int(os.getenv("WG_LISTEN_PORT", "51820"))
WG_GATEWAY_IP = os.getenv("WG_GATEWAY_IP", "10.100.0.1")
WG_SUBNET = os.getenv("WG_SUBNET", "10.100.0.0/24")
WG6_GATEWAY_IP = os.getenv("WG6_GATEWAY_IP", "fd10:100::1")
WG6_SUBNET = os.getenv("WG6_SUBNET", "fd10:100::/64")
SINGBOX_DNS_SERVER = os.getenv("SINGBOX_DNS_SERVER", "tls://1.1.1.1")
AGENT_NET_PREFIX = os.getenv("AGENT_NET_PREFIX", "10.90")
# Local hosts the agents may reach, all set by start_gateway.py (empty when unknown).
# Each has an allowlist keyword (replaced by the address) and DNS names the gateway
# answers. Agents run with --no-hosts, so these answers are the only mapping.
# CONTAINER_HOST: ip or domain name of the host running the container (the podman
# host). Platform-independent: WSL Linux side on WSL, the box itself on plain Linux.
CONTAINER_HOST_IP = os.getenv("CONTAINER_HOST_IP", "")
# WSL_HOST: ip or domain name of the WSL host (the Windows machine hosting WSL).
# WSL-only: not detected on plain Linux.
WSL_HOST_IP = os.getenv("WSL_HOST_IP", "")
WSL_HOST_NAME = os.getenv("WSL_HOST_NAME", "")      # "<hostname>.local"
# sing-box's TUN drops link-local destinations (169.254.0.0/16) before routing, so
# agents cannot use the container host address (pasta's 169.254.1.2) directly. They
# get this stand-in address instead (RFC 2544 benchmark range, never on a real
# network); the allowlist matches it, then a route rule rewrites it to the real
# address.
CONTAINER_HOST_AGENT_IP = os.getenv("CONTAINER_HOST_AGENT_IP", "198.18.0.2")


def agent_address(real):
    return CONTAINER_HOST_AGENT_IP if real and ipaddress.ip_address(real).is_link_local else real


# @container-host / @wsl-host keyword table (shared with merge_allowlist so the
# merge/load logic is identical). Computed from the same env vars.
LOCAL_HOSTS = ac.LOCAL_HOSTS
# Stand-in address -> real address. sing-box rewrites the destination first; the
# allowlist then matches the real address, so keywords expand to the real address.
ADDRESS_OVERRIDES = {agent_address(real): real for real in (CONTAINER_HOST_IP, WSL_HOST_IP)
                     if real and agent_address(real) != real}
# The container shares the host kernel, so this reflects whether the host has IPv6.
HAS_IPV6 = Path("/proc/sys/net/ipv6").is_dir()

DEBOUNCE_SECONDS = 0.5
AGENT_POLL_SECONDS = 2.0
# Fallback re-merge interval. Recursive inotify watches on bind-mounted trees
# don't auto-watch subdirectories created AFTER the watch started (a new
# project's <id>/ folder, created mid-run); a periodic re-merge catches those.
# Re-merging is idempotent — it only picks up changes the watchdog missed.
REMERGE_FALLBACK_SECONDS = 3.0

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)

log = logging.getLogger("egress-controller")

running = True
singbox_process = None
boringtun_process = None


def stop_handler(signum, frame):
    global running
    running = False


signal.signal(signal.SIGTERM, stop_handler)
signal.signal(signal.SIGINT, stop_handler)


def load_agents():
    if not AGENTS_FILE.exists():
        return []
    data = json.loads(AGENTS_FILE.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("agents.json must contain an array")
    agents, seen_ids, seen_addrs = [], set(), set()
    for item in data:
        if "wg_address" not in item or "wg_public_key" not in item:
            logging.warning("Skipping agents.json entry without wg_address/wg_public_key: %s", item.get("id", "<unknown>"))
            continue
        agent_id = item["id"]
        project = item.get("project", agent_id)
        wg_address = item["wg_address"]
        wg_public_key = item["wg_public_key"]
        wg6_address = item.get("wg6_address")
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", agent_id):
            raise ValueError(f"Invalid agent ID: {agent_id}")
        if agent_id in seen_ids:
            raise ValueError(f"Duplicate agent ID: {agent_id}")
        if wg_address in seen_addrs:
            raise ValueError(f"Duplicate WireGuard address: {wg_address}")
        try:
            ipaddress.ip_address(wg_address)
        except ValueError:
            raise ValueError(f"Invalid WireGuard address for {agent_id}: {wg_address}")
        if wg6_address:
            if wg6_address in seen_addrs:
                raise ValueError(f"Duplicate WireGuard IPv6 address: {wg6_address}")
            try:
                ipaddress.ip_address(wg6_address)
            except ValueError:
                raise ValueError(f"Invalid WireGuard IPv6 for {agent_id}: {wg6_address}")
            seen_addrs.add(wg6_address)
        if not wg_public_key:
            raise ValueError(f"Missing WireGuard public key for {agent_id}")
        seen_ids.add(agent_id)
        seen_addrs.add(wg_address)
        agents.append({
            "id": agent_id,
            "project": project,
            "wg_address": wg_address,
            "wg_public_key": wg_public_key,
            "wg6_address": wg6_address,
        })
    return agents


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


def compile_policies(agents):
    cache = {}
    result = {}
    for agent in agents:
        project = agent["project"]
        if project not in cache:
            cache[project] = compile_project_policy(project)
        result[agent["id"]] = cache[project]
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


def generate_static_config():
    tun_addresses = ["172.19.0.1/30"]
    if HAS_IPV6:
        tun_addresses.append("fd19::1/126")
    exclude = [f"{AGENT_NET_PREFIX}.0.0/16", WG_SUBNET]
    if HAS_IPV6:
        exclude.append(WG6_SUBNET)
    dns = {"servers": [dns_server_config(SINGBOX_DNS_SERVER)], "final": "default-dns"}
    # Agents resolve the local host names through the gateway's DNS (hijack-dns).
    # Resolving a name grants nothing: the IP allowlist still decides access.
    predefined = {name: [agent_address(address)]
                  for _, address, names in LOCAL_HOSTS if address for name in names}
    if predefined:
        dns["servers"].append({"type": "hosts", "tag": "local-hosts", "predefined": predefined})
        dns["rules"] = [{"domain": sorted(predefined), "server": "local-hosts"}]
    # Stand-in -> real address. route-options only rewrites; it does not route. The
    # allowlist rule right after sees the real address and still decides.
    allowed_rules = [{"ip_cidr": [f"{stand_in}/32"], "action": "route-options",
                      "override_address": real}
                     for stand_in, real in ADDRESS_OVERRIDES.items()]
    # The agents' nameserver is the gateway's tunnel address. Traffic to the
    # gateway itself does not pass through the TUN, so a separate inbound listens
    # there; its queries reach the same hijack-dns rule as all other DNS.
    dns_inbounds = [{"type": "direct", "tag": "dns-in",
                     "listen": WG_GATEWAY_IP, "listen_port": 53, "network": "udp"}]
    if HAS_IPV6:
        dns_inbounds.append({"type": "direct", "tag": "dns-in-v6",
                             "listen": WG6_GATEWAY_IP, "listen_port": 53, "network": "udp"})
    return {
        "log": {"level": "info", "timestamp": True},
        "dns": dns,
        "inbounds": [*dns_inbounds, {
            "type": "tun",
            "tag": "tun-in",
            "interface_name": "tun0",
            "address": tun_addresses,
            "auto_route": True,
            "strict_route": True,
            # Replies to agents (WG_SUBNET via wg0) and boringtun's UDP to the
            # agent networks must use the main table, not loop back into the TUN.
            "route_exclude_address": exclude,
        }],
        "outbounds": [{"type": "direct", "tag": "direct"}],
        "route": {
            "auto_detect_interface": True,
            "default_domain_resolver": "default-dns",
            "rule_set": [{
                "type": "local", "tag": "agent-allow",
                "format": "source", "path": str(RULE_DIR / "agent-allow.json"),
            }],
            "rules": [
                {"inbound": [i["tag"] for i in dns_inbounds], "action": "hijack-dns"},
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                *allowed_rules,
                {"rule_set": ["agent-allow"], "action": "route", "outbound": "direct"},
                {"action": "reject"},
            ],
        },
    }


# ── WireGuard setup (userspace via boringtun) ──────────────────────────

def setup_wireguard(agents):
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
        raise RuntimeError(f"{WG_KEYS_DIR / 'gateway.key'} is empty; delete it and run image-build/egress/build.sh to generate a new key")
    wg_conf_lines = [
        "[Interface]",
        f"PrivateKey = {gateway_private_key}",
        f"ListenPort = {WG_LISTEN_PORT}",
        "",
    ]
    for agent in agents:
        allowed = agent["wg_address"] + "/32"
        if agent.get("wg6_address") and HAS_IPV6:
            allowed += ", " + agent["wg6_address"] + "/128"
        wg_conf_lines.extend([
            "[Peer]",
            f"PublicKey = {agent['wg_public_key']}",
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
    log.info("WireGuard interface wg0 (boringtun) configured with %d peer(s)", len(agents))


def add_wg_peer(agent):
    allowed = agent["wg_address"] + "/32"
    if agent.get("wg6_address") and HAS_IPV6:
        allowed += "," + agent["wg6_address"] + "/128"
    subprocess.run(
        ["wg", "set", "wg0", "peer", agent["wg_public_key"], "allowed-ips", allowed],
        check=True,
    )
    log.info("Added WireGuard peer %s (%s)", agent["id"], agent["wg_address"])


def remove_wg_peer(agent):
    subprocess.run(
        ["wg", "set", "wg0", "peer", agent["wg_public_key"], "remove"],
        check=True,
    )
    log.info("Removed WireGuard peer %s", agent["id"])


def sync_wg_peers(old_agents, new_agents):
    old_map = {a["id"]: a for a in old_agents}
    new_map = {a["id"]: a for a in new_agents}
    for aid in set(old_map) - set(new_map):
        remove_wg_peer(old_map[aid])
    for aid in set(new_map) - set(old_map):
        add_wg_peer(new_map[aid])
    for aid in set(old_map) & set(new_map):
        old, new = old_map[aid], new_map[aid]
        if (old["wg_public_key"] != new["wg_public_key"]
                or old["wg_address"] != new["wg_address"]
                or old.get("wg6_address") != new.get("wg6_address")):
            remove_wg_peer(old)
            add_wg_peer(new)


# ── nftables (simplified — agent isolation is structural) ──────────────

def apply_nftables():
    rules = f"""
table inet egress_gateway {{
    chain input {{
        type filter hook input priority 0;
        policy drop;

        iifname "lo" accept
        ct state established,related accept

        iifname "wg0" accept
        # sing-box's TUN stack re-injects agent connections via tun0 to its local listener.
        iifname "tun0" accept
        udp dport {WG_LISTEN_PORT} accept

        ip protocol icmp accept
        ip6 nexthdr icmpv6 accept
    }}

    chain forward {{
        type filter hook forward priority 0;
        policy drop;

        # Agent traffic may only pass between wg0 and sing-box's tun0. Anything
        # else (wg0 -> wg0, wg0 -> agent networks, wg0 -> host network) would
        # let one agent reach another agent or bypass sing-box.
        iifname "wg0" oifname "tun0" accept
        iifname "tun0" oifname "wg0" accept
    }}

    chain output {{
        type filter hook output priority 0;
        policy accept;

        oifname "wg0" ct state new drop
    }}
}}
"""
    subprocess.run(
        ["nft", "delete", "table", "inet", "egress_gateway"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    )
    subprocess.run(["nft", "-f", "-"], input=rules, text=True, check=True)
    log.info("Installed nftables gateway rules")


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
    observer.daemon = True
    observer.start()
    return observer, handler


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

    agents = load_agents()
    setup_wireguard(agents)

    policies = compile_policies(agents)
    sl.write_rule_set(agents, policies, RULE_DIR)

    config = generate_static_config()
    sl.atomic_json(CONFIG_FILE, config)

    apply_nftables()

    singbox_process = start_singbox()
    observer, handler = start_watcher()

    try:
        agents_mtime = AGENTS_FILE.stat().st_mtime
    except FileNotFoundError:
        agents_mtime = 0
    last_agent_poll = time.monotonic()
    last_remerge = time.monotonic()

    log.info("Gateway started with %d agent(s) — DNS upstream: %s", len(agents), SINGBOX_DNS_SERVER)

    while running:
        if singbox_process.poll() is not None:
            raise RuntimeError("sing-box exited unexpectedly")
        if boringtun_process and boringtun_process.poll() is not None:
            raise RuntimeError("boringtun exited unexpectedly")

        need_policy_update = False
        agents_changed = False

        now = time.monotonic()
        if now - last_agent_poll >= AGENT_POLL_SECONDS:
            last_agent_poll = now
            try:
                current_mtime = AGENTS_FILE.stat().st_mtime
            except FileNotFoundError:
                current_mtime = agents_mtime
            if current_mtime != agents_mtime:
                agents_mtime = current_mtime
                agents_changed = True
                need_policy_update = True

        if handler.wait(timeout=0):
            time.sleep(DEBOUNCE_SECONDS)
            handler.clear()
            need_policy_update = True

        # Fallback: periodically re-merge even without an inotify event, so
        # changes inside newly-created project subdirs (not auto-watched) are
        # picked up and written to agent-allow.json.
        if now - last_remerge >= REMERGE_FALLBACK_SECONDS:
            need_policy_update = True

        if need_policy_update:
            try:
                if agents_changed:
                    new_agents = load_agents()
                    sync_wg_peers(agents, new_agents)
                    old_ids = {a["id"] for a in agents}
                    for a in new_agents:
                        if a["id"] not in old_ids:
                            proj_dir = PROJECT_DIR / a["project"]
                            proj_dir.mkdir(parents=True, exist_ok=True)
                            for name in ("allowed_domains.conf", "allowed_ips.conf"):
                                f = proj_dir / name
                                if not f.exists():
                                    f.touch()
                    agents = new_agents
                    log.info("Agent list updated (%d agents)", len(agents))

                policies = compile_policies(agents)
                sl.write_rule_set(agents, policies, RULE_DIR)
                last_remerge = time.monotonic()
                log.info("Combined rule set updated; sing-box will reload automatically")
            except Exception:
                log.exception("Update rejected; previous policy remains active")

        if not need_policy_update:
            handler.wait(timeout=1.0)

    log.info("Stopping gateway")
    observer.stop()
    observer.join(timeout=5)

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
    except Exception:
        log.exception("Gateway startup/runtime failure")
        if singbox_process:
            singbox_process.terminate()
        if boringtun_process:
            boringtun_process.terminate()
        sys.exit(1)
