#!/usr/bin/env python3
"""Runs the network allowlist tests end to end.

Test layout (see network_tests.md for why):
  - The remote_server_*.py servers run in a "remote" container on a separate
    dual-stack podman network, nrt-remote-net (10.89.77.0/24, fd00:6e72:7400::/64).
    The gateway joins that network, so it plays the part of an internet server
    with both an IPv4 and an IPv6 address.
  - The sandbox is started with the real agent_sandbox_start.py (--ipv6 --exec), and
    each sandbox_*_test.py runs inside it. This folder is the sandbox's working folder (/work/network).

Steps:
  1. Start the gateway if needed; create nrt-remote-net and the remote container.
  2. Start the sandbox once so it is registered; install allowlist/ as its project allowlist.
  3. Run each test; print a summary.
  4. Remove the remote container, disconnect the gateway, restore the allowlist.

Usage: run_network_tests.py [--keep] [--multi] [--dns-filter dnsmasq|builtin] [TEST_FILE ...]
  --dns-filter: run the gateway with this DNS filter (default: settings.conf)
  default: all sandbox_*_test.py, then the multi-sandbox check (2 sandboxes at once)
  --multi: only the multi-sandbox check
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]   # tests/network -> the repo
SINGBOX = ROOT / "egress/sing-box"
NETWORK_RULES = ROOT / "network_rules"
GATEWAY_DIR = ROOT / "egress/gateway"
GATEWAY = "egress-gateway"
REMOTE = "nrt-remote"
NET = "nrt-remote-net"
REMOTE4, REMOTE6 = "10.89.77.10", "fd00:6e72:7400::10"
# Second address pair on the same container, listed WITHOUT ports in the test allowlist.
NOPORT4, NOPORT6 = "10.89.77.11", "fd00:6e72:7400::11"
PROJECT_ID = "--" + str(HERE).lstrip("/").replace("/", "-") + "--"
# The test sandboxes start from this folder (inside the sandbox folder), which
# agent_sandbox_start.py refuses without this flag.
START = [sys.executable, str(ROOT / "agent_sandbox_start.py"), "--harness", "pi",
         "--bypass-sandbox-dir-check"]

SERVERS = [
    ["remote_server_tcp.py", "9101-9103", "9109-9113", "9120-9124", "9130", "9140-9145", "9190",
     "9201-9203", "9209-9213", "9220-9222", "9230", "9299"],
    ["remote_server_udp.py", "9101-9102", "9110", "9113", "9140-9145", "9190", "9201-9202"],
    ["remote_server_https.py", "9443-9444", "9449-9453", "9460-9462", "9470-9472"],
    ["remote_server_http.py", "9463", "9473"],
]
# Emulated CDN edge (sandbox_cdn_test.py): its own address, several sites on it.
# Started separately (remote_server_cdn.py uses --tls/--http, not a port list).
CDN4 = "10.89.77.20"
# Protocol servers (sandbox_app_protocols_test.py): real SSH, FTP, SMTP, IMAP,
# LDAP, SMB, MQTT, PostgreSQL, QUIC ... servers in their own container
# (image built from protocol_servers/), on their usual ports.
PROTO4 = "10.89.77.40"
PROTO_CONTAINER = "nrt-protocols"
PROTO_IMAGE = "localhost/nrt-protocol-servers:latest"
PROTO_NAMES = ["proto.nrt.test"]
# The test project's image (the clients, protocol_clients/Containerfile),
# installed as PROJECT_LAYER_DIR/<project-id>/ for the run, built on pi.
CLIENT_LAYER = HERE / "protocol_clients"
DEPS = HERE / ".deps"          # files the sandbox reads (gitignored, removed after the run)
CDN_TLS_PORT, CDN_HTTP_PORT = 9480, 9481
CDN_NAMES = ["cdn-allowed.nrt.test", "cdn-other.nrt.test"]
# "Attacker" address: the same servers, never returned by DNS for any name and in
# no IP allowlist (sandbox_address_check_test.py, sandbox_sni_spoof_test.py).
ATTACKER4 = "10.89.77.30"


def sh(*cmd, check=True):
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


def gateway_running():
    out = sh("podman", "ps", "--filter", f"name=^{GATEWAY}$", "--format", "{{.Names}}", check=False)
    return out.stdout.strip() == GATEWAY


# The gateway lets a name reach only an address its DNS returned for that name, so
# the test names must resolve to the remote container. The gateway reads
# extra_hosts (controller.py) at start; start_gateway() restarts it to load them.
EXTRA_HOSTS = SINGBOX / "runtime" / "extra_hosts"
TEST_NAMES = [
    "single.nrt.test", "sub.single.nrt.test", "other.nrt.test", "unlisted.nrt.test",
    "a.wild.nrt.test", "wild.nrt.test", "range.nrt.test", "multi.nrt.test", "http.nrt.test",
    "noport.nrt.test", "a.noport-wild.nrt.test", "catfile.nrt.test", "maintxt.nrt.test",
    "sep-dom.nrt.test", "sep-unlisted.nrt.test",
    "xl-allowed.nrt.test", "xl-denied.nrt.test", "cname-target.nrt.test",
    "ssh.nrt.test-target", "dnsf.nrt.test", "sub.dnsf.nrt.test", "dnsf-wild.nrt.test",
    "a.dnsf-wild.nrt.test", "proto-tcp.nrt.test", "proto-udp.nrt.test", "proto-tls.nrt.test",
    "life.nrt.test", "life-b.nrt.test",
]
# Names answered with a CNAME to a test name (sandbox_cdn_test.py,
# sandbox_address_check_test.py).
TEST_CNAMES = {"cname.nrt.test": "cname-target.nrt.test",
               "ssh.nrt.test": "ssh.nrt.test-target"}


def run_start_gateway(dns_filter=None, check=True):
    """start_gateway.py; dns_filter overrides settings.conf's DNS_FILTER."""
    env = dict(os.environ)
    if dns_filter:
        env["DNS_FILTER"] = dns_filter
    else:
        env.pop("DNS_FILTER", None)
    result = subprocess.run([sys.executable, str(GATEWAY_DIR / "start_gateway.py")],
                            text=True, capture_output=True, env=env)
    if check and result.returncode != 0:
        raise RuntimeError(f"start_gateway.py failed:\n{result.stdout}{result.stderr}")


def start_gateway(dns_filter=None):
    EXTRA_HOSTS.write_text("".join(f"{name} {REMOTE4}\n" for name in TEST_NAMES)
                           + "".join(f"{name} {CDN4}\n" for name in CDN_NAMES)
                           + "".join(f"{name} {PROTO4}\n" for name in PROTO_NAMES)
                           + "".join(f"{name} CNAME {target}\n" for name, target in TEST_CNAMES.items()))
    sh("bash", str(GATEWAY_DIR / "stop_gateway.sh"), check=False)
    run_start_gateway(dns_filter)


def stop_gateway_test_hosts():
    """Remove the test names and restart the gateway without them, with the
    DNS filter from settings.conf."""
    if EXTRA_HOSTS.exists():
        EXTRA_HOSTS.unlink()
        sh("bash", str(GATEWAY_DIR / "stop_gateway.sh"), check=False)
        run_start_gateway(check=False)


GATEWAY_SETTLE = 5  # seconds for the gateway to poll sandboxes.json + compile rules + sing-box reload


def start_sandbox(*args, ipv6=True, settle=GATEWAY_SETTLE):
    flags = ["--ipv6"] if ipv6 else []
    command = "exec " + " ".join(shlex.quote(a) for a in args)
    if settle:
        command = f"sleep {settle} && {command}"
    return subprocess.run(
        [*START, *flags, "--exec", command],
        cwd=HERE, text=True, capture_output=True, stdin=subprocess.DEVNULL,
    )


def start_remote():
    if sh("podman", "network", "exists", NET, check=False).returncode != 0:
        sh("podman", "network", "create", "--ipv6",
           "--subnet", "10.89.77.0/24", "--subnet", "fd00:6e72:7400::/64", NET)
    sh("podman", "rm", "-f", REMOTE, check=False)
    # TCP/UDP servers bind once per address family (they set IPV6_V6ONLY on "::").
    # The HTTP/HTTPS servers only need IPv4: the domain tests use the IPv4 address.
    cmds = []
    for server in SERVERS:
        binds = ("0.0.0.0", "::") if server[0] in ("remote_server_tcp.py", "remote_server_udp.py") else ("0.0.0.0",)
        for bind in binds:
            cmds.append(f"python3 /srv/{server[0]} --bind {bind} {' '.join(server[1:])} &")
    cmds.append(f"python3 /srv/remote_server_cdn.py --bind {CDN4} "
                f"--tls {CDN_TLS_PORT} --http {CDN_HTTP_PORT} &")
    # The CDN server binds to CDN4, so that address must exist before it starts.
    sh("podman", "run", "-d", "--name", REMOTE, "--cap-add", "NET_ADMIN",
       "--network", f"{NET}:ip={REMOTE4},ip6={REMOTE6}",
       "-v", f"{HERE}:/srv:ro", "--entrypoint", "sh", "localhost/egress-gateway:latest",
       "-c", f"ip addr add {CDN4}/24 dev eth0; " + " ".join(cmds) + " wait")
    # Servers bind to the wildcard addresses, so they also answer on the second pair.
    # UDP servers on "::" reply from the kernel's preferred source address. Mark the
    # extra IPv6 address deprecated (preferred_lft 0) so replies keep coming from
    # REMOTE6; otherwise the client drops them as coming from the wrong address.
    sh("podman", "exec", REMOTE, "ip", "addr", "add", f"{NOPORT4}/24", "dev", "eth0", check=False)
    sh("podman", "exec", REMOTE, "ip", "addr", "add", f"{ATTACKER4}/24", "dev", "eth0", check=False)
    sh("podman", "exec", REMOTE, "ip", "-6", "addr", "add", f"{NOPORT6}/64", "dev", "eth0", "nodad",
       "preferred_lft", "0", check=False)
    sh("podman", "network", "connect", NET, GATEWAY, check=False)
    time.sleep(2)


def start_protocol_servers():
    """Build (cached) and start the protocol servers; copy their certificate
    where the sandbox can read it (MQTTS client verifies it)."""
    print("[runner] protocol servers: building image (cached after the first run)", flush=True)
    sh("podman", "build", "-q", "-t", PROTO_IMAGE, str(HERE / "protocol_servers"))
    sh("podman", "rm", "-f", PROTO_CONTAINER, check=False)
    sh("podman", "run", "-d", "--name", PROTO_CONTAINER, "--network", f"{NET}:ip={PROTO4}",
       PROTO_IMAGE)
    for _ in range(60):
        if "protocol servers started" in sh("podman", "logs", PROTO_CONTAINER, check=False).stdout:
            break
        time.sleep(1)
    time.sleep(3)                 # the started servers open their ports
    DEPS.mkdir(exist_ok=True)
    sh("podman", "cp", f"{PROTO_CONTAINER}:/etc/nrt/cert.pem", str(DEPS / "proto-cert.pem"))


def paths_env():
    out = subprocess.run(["bash", "-c", 'set -a; source "$1"; env -0', "_", str(ROOT / "paths.env")],
                         capture_output=True, check=True).stdout
    return dict(e.decode().split("=", 1) for e in out.split(b"\0") if b"=" in e)


def install_project_image():
    """Make protocol_clients/ the test project's image layer and build it on pi.
    Every test of the run uses it. remove_project_layer() removes both after
    the run (an image without its layer folder could not be rebuilt)."""
    sys.path.insert(0, str(ROOT / "helper_scripts"))
    import project_image
    env = paths_env()
    layer = Path(env["PROJECT_LAYER_DIR"]) / PROJECT_ID
    shutil.rmtree(layer, ignore_errors=True)
    shutil.copytree(CLIENT_LAYER, layer)
    image = project_image.build(env, "pi", PROJECT_ID,
                                log=lambda m: print(f"[runner] {m}", flush=True))
    print(f"[runner] test project image: {image}", flush=True)


def remove_project_layer():
    """Remove the test project's layer folder and its images."""
    sys.path.insert(0, str(ROOT / "helper_scripts"))
    import project_image
    try:
        layer = Path(paths_env()["PROJECT_LAYER_DIR"]) / PROJECT_ID
    except (subprocess.CalledProcessError, KeyError):
        return
    shutil.rmtree(layer, ignore_errors=True)
    images = sh("podman", "image", "ls", "-q", project_image.repository("pi", PROJECT_ID),
                check=False).stdout.split()
    if images:
        sh("podman", "rmi", "-f", *sorted(set(images)), check=False)


def stop_remote():
    sh("podman", "rm", "-f", PROTO_CONTAINER, check=False)
    sh("podman", "rm", "-f", REMOTE, check=False)
    sh("podman", "network", "disconnect", NET, GATEWAY, check=False)


def install_allowlist():
    proj = NETWORK_RULES / "project_rules" / PROJECT_ID
    proj.mkdir(parents=True, exist_ok=True)
    for name in ("allowed_ips.conf", "allowed_domains.conf"):
        shutil.copy(HERE / "allowlist" / name, proj / name)



def run_live_update(test):
    """Adds a rule while the sandbox test runs, after it prints WAITING_FOR_ADD/REMOVE.

    The test and runner share a marker contract: the test prints WAITING_FOR_ADD
    then WAITING_FOR_REMOVE, and this handler acts on each. If a marker never
    arrives (the test crashed, or — the historical rabbit hole — the dispatch
    silently routed a dynamic test to the static handler), we surface a loud
    RUNNER ERROR rather than letting the test report a misleading deny."""
    ips = NETWORK_RULES / "project_rules" / PROJECT_ID / "allowed_ips.conf"
    command = f"sleep {GATEWAY_SETTLE} && exec python3 {test}"
    proc = subprocess.Popen(
        [*START, "--ipv6", "--exec", command],
        cwd=HERE, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
    )
    EXPECTED = ("WAITING_FOR_ADD", "WAITING_FOR_REMOVE")
    out = []
    seen = set()
    for line in proc.stdout:
        out.append(line)
        if line.startswith("WAITING_FOR_ADD"):
            seen.add("WAITING_FOR_ADD")
            ips.write_text(ips.read_text() + "10.89.77.10:9103/tcp\n")
        elif line.startswith("WAITING_FOR_REMOVE"):
            seen.add("WAITING_FOR_REMOVE")
            shutil.copy(HERE / "allowlist" / "allowed_ips.conf", ips)
    err = proc.stderr.read()
    proc.wait()
    shutil.copy(HERE / "allowlist" / "allowed_ips.conf", ips)
    missing = [m for m in EXPECTED if m not in seen]
    if missing:
        err = (err + "\n" if err else "") + (
            f"RUNNER ERROR: run_live_update never saw {missing}. The test did not emit "
            f"the expected markers (it crashed, or this dynamic test was mis-dispatched).")
        return subprocess.CompletedProcess(proc.args, 1, "".join(out), err)
    return subprocess.CompletedProcess(proc.args, proc.returncode, "".join(out), err)


def project_dir():
    return NETWORK_RULES / "project_rules" / PROJECT_ID


def category_files(suffix):
    return [project_dir() / d / f"custom-test{suffix}" for d in ("allowed_domains.d", "allowed_ips.d")]


def category_add():
    dom, ips = category_files(".conf")
    for f in (dom, ips):
        f.parent.mkdir(exist_ok=True)
    dom.write_text("# Custom category created by sandbox_category_files_test.py\ncatfile.nrt.test:9443/tcp\n")
    ips.write_text("# Custom category created by sandbox_category_files_test.py\n10.89.77.10:9102/tcp\n")


def category_rename(old, new):
    for src, dst in zip(category_files(old), category_files(new)):
        src.rename(dst)


def txt_add():
    f = project_dir() / "allowed_domains.conf"
    f.write_text(f.read_text() + "maintxt.nrt.test:9443/tcp\n")


def category_restore():
    for suffix in (".conf", ".conf.off"):
        for f in category_files(suffix):
            f.unlink(missing_ok=True)
    shutil.copy(HERE / "allowlist" / "allowed_domains.conf", project_dir() / "allowed_domains.conf")


CATEGORY_STEPS = {
    "WAITING_FOR_CATEGORY_ADD": category_add,
    "WAITING_FOR_CATEGORY_DISABLE": lambda: category_rename(".conf", ".conf.off"),
    "WAITING_FOR_CATEGORY_ENABLE": lambda: category_rename(".conf.off", ".conf"),
    "WAITING_FOR_TXT_ADD": txt_add,
    "WAITING_FOR_RESTORE": category_restore,
}


def run_category_files(test):
    """Changes the project allowlist at each WAITING_FOR_<STEP> line the test prints.

    Same marker contract as run_live_update: every key in CATEGORY_STEPS must
    arrive. If one doesn't, surface a RUNNER ERROR instead of a misleading
    deny (see run_live_update for the rationale)."""
    command = f"sleep {GATEWAY_SETTLE} && exec python3 {test}"
    proc = subprocess.Popen(
        [*START, "--ipv6", "--exec", command],
        cwd=HERE, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
    )
    out = []
    seen = set()
    try:
        for line in proc.stdout:
            out.append(line)
            key = line.strip()
            action = CATEGORY_STEPS.get(key)
            if action:
                seen.add(key)
                action()
        err = proc.stderr.read()
        proc.wait()
    finally:
        category_restore()
    missing = [m for m in CATEGORY_STEPS if m not in seen]
    if missing:
        err = (err + "\n" if err else "") + (
            f"RUNNER ERROR: run_category_files never saw {missing}. The test did not emit "
            f"the expected markers (it crashed, or this dynamic test was mis-dispatched).")
        return subprocess.CompletedProcess(proc.args, 1, "".join(out), err)
    return subprocess.CompletedProcess(proc.args, proc.returncode, "".join(out), err)


# sandbox_address_lifetime_test.py: two names of one DNS group, listed for that
# test only (removing them afterwards deletes their set, so 9113 stays denied
# for the other tests).
LIFETIME_RULES = "life.nrt.test:9113/tcp\nlife-b.nrt.test:9113/tcp\n"
def lifetime_check(lines, name, ok, detail=""):
    lines.append(f"{'PASS' if ok else 'FAIL'}  runner: {name:<44} {detail}\n")
    return ok


def lifetime_expire(lines):
    """Check the address's timeout (builtin: TTL + 5 s), then empty the
    project's DNS sets, as when the address expires."""
    key = f"p{project_slot(PROJECT_ID):02d}"
    sets = json.loads(sh("podman", "exec", GATEWAY, "nft", "-j", "list", "sets", "table", "inet",
                         "egress_gateway").stdout)
    names = [i["set"]["name"] for i in sets["nftables"]
             if "set" in i and i["set"]["name"].startswith(f"d_{key}_")]
    # The set of life.nrt.test's group (9113/tcp), named as the gateway names it.
    sys.path.insert(0, str(ROOT / "egress" / "gateway" / "scripts"))
    import address_check as gw_addr
    group = gw_addr.group_id(gw_addr.ac.services([9113], ("tcp",)))
    life_sets = [f"d_{key}_{group}_4", f"d_{key}_{group}_6"]
    elems = []
    for n in [n for n in names if n in life_sets]:
        listing = json.loads(sh("podman", "exec", GATEWAY, "nft", "-j", "list", "set", "inet",
                                "egress_gateway", n).stdout)
        for item in listing["nftables"]:
            for e in item.get("set", {}).get("elem", []):
                if isinstance(e, dict) and e.get("elem", {}).get("val") == REMOTE4:
                    elems.append(e["elem"])
    ok = True
    if gateway_env("DNS_FILTER") == "builtin":
        # The TTL of the answer the sandbox got (it prints DNS_TTL <n>).
        ttl = next((int(l.split()[1]) for l in lines if l.startswith("DNS_TTL ")
                    and l.split()[1].isdigit()), None)
        got = [e.get("timeout") for e in elems]
        ok &= lifetime_check(lines, "address timeout = the answer's TTL + 5 s",
                             ttl is not None and bool(got) and all(t == ttl + 5 for t in got),
                             f"TTL {ttl} s, timeouts {got} s")
    else:
        lines.append("SKIP  runner: address timeout = the answer's TTL + 5 s (dnsmasq: fixed timeout)\n")
    ok &= lifetime_check(lines, "the address was learned", bool(elems), f"{len(names)} DNS sets")
    for n in names:
        sh("podman", "exec", GATEWAY, "nft", "flush", "set", "inet", "egress_gateway", n)
    return ok


def lifetime_narrow():
    f = project_dir() / "allowed_domains.conf"
    f.write_text(f.read_text().replace("life-b.nrt.test:9113/tcp\n", ""))
    time.sleep(GATEWAY_SETTLE)            # the gateway applies the change


def run_address_lifetime(test):
    """sandbox_address_lifetime_test.py: lists life.nrt.test and life-b.nrt.test
    for this test, and applies each step the test asks for (WAITING_FOR_EXPIRE,
    WAITING_FOR_NARROW), then writes lifetime-<step>-done in this folder.
    Same marker contract as run_live_update."""
    allow = project_dir() / "allowed_domains.conf"
    allow.write_text(allow.read_text() + LIFETIME_RULES)
    command = f"sleep {GATEWAY_SETTLE} && exec python3 {test}"
    proc = subprocess.Popen(
        [*START, "--exec", command],
        cwd=HERE, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
    )
    out, seen, runner_ok = [], set(), True
    try:
        for line in proc.stdout:
            out.append(line)
            key = line.strip()
            if key == "WAITING_FOR_EXPIRE":
                seen.add(key)
                runner_ok &= lifetime_expire(out)
                (HERE / "lifetime-expire-done").write_text("")
            elif key == "WAITING_FOR_NARROW":
                seen.add(key)
                lifetime_narrow()
                (HERE / "lifetime-narrow-done").write_text("")
        err = proc.stderr.read()
        proc.wait()
    finally:
        shutil.copy(HERE / "allowlist" / "allowed_domains.conf", allow)
        for step in ("expire", "narrow"):
            (HERE / f"lifetime-{step}-done").unlink(missing_ok=True)
    missing = [m for m in ("WAITING_FOR_EXPIRE", "WAITING_FOR_NARROW") if m not in seen]
    if missing:
        err = (err + "\n" if err else "") + (
            f"RUNNER ERROR: run_address_lifetime never saw {missing}. The test did not emit "
            f"the expected markers (it crashed, or this dynamic test was mis-dispatched).")
        return subprocess.CompletedProcess(proc.args, 1, "".join(out), err)
    code = proc.returncode if runner_ok else 1
    return subprocess.CompletedProcess(proc.args, code, "".join(out), err)


# Two sandboxes that run at the same time, each from its own project folder (created
# under this folder, removed afterwards) with its own allowlist. TCP ports 9101 and
# 9102 are served by the remote container; each project allows only one of them.
MULTI_SANDBOXES = [("multi_sandbox_a", 9101, 9102), ("multi_sandbox_b", 9102, 9101)]
MULTI_PROBE = "sandbox_multi_sandbox_probe.py"
# Marker file the runner puts in each project's HOME (project_mounts/<project-id>/home) so the
# probe can check it reads its own HOME and cannot find the other sandbox's.
HOME_MARKER = "nrt-home-marker-"


def multi_project_id(name):
    return "--" + str(HERE / name).lstrip("/").replace("/", "-") + "--"


def run_multi_sandbox():
    """Starts both sandboxes together. Each waits until the other is registered with
    the gateway, then checks its own allowlist, the other's allowlist, that it
    cannot reach the other sandbox, and that it sees only its own sessions and HOME."""
    sandboxes_file = GATEWAY_DIR / "sandboxes.json"
    procs = []
    for i, (name, own, other) in enumerate(MULTI_SANDBOXES):
        other_name = MULTI_SANDBOXES[1 - i][0]
        folder = HERE / name
        folder.mkdir(exist_ok=True)
        shutil.copy(HERE / "nrt_common.py", folder)
        shutil.copy(HERE / MULTI_PROBE, folder)
        allow = NETWORK_RULES / "project_rules" / multi_project_id(name)
        allow.mkdir(parents=True, exist_ok=True)
        (allow / "allowed_ips.conf").write_text(f"{REMOTE4}:{own}/tcp\n")
        (allow / "allowed_domains.conf").write_text("")
        home = ROOT / "project_mounts" / multi_project_id(name) / "home"
        home.mkdir(parents=True, exist_ok=True)
        (home / (HOME_MARKER + name)).write_text(f"HOME of {name}\n")
        command = (f"sleep {GATEWAY_SETTLE} && HOST_HOME={Path.home()} python3 {MULTI_PROBE} "
                   f"{own} {other} {name} {other_name} PEERS")
        procs.append((name, folder, command))

    started = []
    for name, folder, command in procs:
        started.append(subprocess.Popen(
            [*START, "--exec",
             # The peer list is filled in from sandboxes.json once both are registered.
             f'while [ ! -s peers ]; do sleep 1; done; '
             f'{command.replace("PEERS", "$(cat peers)")}'],
            cwd=folder, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL))

    by_project = {}
    for _ in range(60):
        try:
            entries = json.loads(sandboxes_file.read_text())
        except (OSError, ValueError):
            entries = []
        by_project = {e["project"]: e for e in entries}
        if all(multi_project_id(n) in by_project for n, _, _ in MULTI_SANDBOXES):
            break
        time.sleep(1)
    for i, (name, folder, _) in enumerate(procs):
        other = MULTI_SANDBOXES[1 - i][0]
        peer = by_project.get(multi_project_id(other), {})
        idx = peer.get("wg_address", "0.0.0.0").rsplit(".", 1)[-1]
        addresses = [peer.get("wg_address", "0.0.0.0"), f"10.90.{idx}.2"]
        (folder / "peers").write_text(" ".join(addresses) + "\n")

    results = []
    for (name, folder, _), proc in zip(procs, started):
        out, _ = proc.communicate(timeout=180)
        results.append((name, proc.returncode, out))
    return results


CROSS_SANDBOXES = [  # (folder, role, allowed_domains.conf)
    ("cross_lookup_resolver", "resolver", "xl-allowed.nrt.test:9470/tcp\nxl-denied.nrt.test:9470/tcp\n"),
    ("cross_lookup_user", "user", "xl-allowed.nrt.test:9470/tcp\n"),
]
CROSS_PROBE = "sandbox_cross_lookup_probe.py"


def run_cross_lookup():
    """The gateway's DNS cache (address -> name) is shared by all sandboxes. One
    sandbox looks names up; a second one that never looks them up connects to the
    addresses. The second must get nothing beyond its own allowlist."""
    procs = []
    for name, role, domains in CROSS_SANDBOXES:
        folder = HERE / name
        folder.mkdir(exist_ok=True)
        shutil.copy(HERE / "nrt_common.py", folder)
        shutil.copy(HERE / CROSS_PROBE, folder)
        allow = NETWORK_RULES / "project_rules" / multi_project_id(name)
        allow.mkdir(parents=True, exist_ok=True)
        (allow / "allowed_domains.conf").write_text(domains)
        (allow / "allowed_ips.conf").write_text("")
    results = []
    resolver = subprocess.Popen(
        [*START, "--exec", f"sleep {GATEWAY_SETTLE} && exec python3 {CROSS_PROBE} resolver"],
        cwd=HERE / CROSS_SANDBOXES[0][0], text=True, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    out = []
    for line in resolver.stdout:            # wait until the names are in the cache
        out.append(line)
        if line.startswith("RESOLVED"):
            break
    user = start_sandbox_in(HERE / CROSS_SANDBOXES[1][0], f"python3 {CROSS_PROBE} user")
    results.append(("user", user.returncode, user.stdout))
    rest, _ = resolver.communicate(timeout=120)
    results.insert(0, ("resolver", resolver.returncode, "".join(out) + rest))
    return results


SAME_PROJECT = "same_project"         # folder (= project) of run_same_project
SAME_PROBE = "sandbox_same_project_probe.py"
SLOTS_FILE = SINGBOX / "runtime" / "project_slots.json"


def project_slot(project):
    """The project's slot in the gateway's state file, or None."""
    try:
        return json.loads(SLOTS_FILE.read_text()).get("slots", {}).get(project)
    except (OSError, ValueError):
        return None


def dnsmasq_count(key):
    """Number of dnsmasq processes running with the config <key>.conf (pNN)."""
    out = sh("podman", "exec", GATEWAY, "sh", "-c", "cat /proc/[0-9]*/cmdline 2>/dev/null | tr '\\0' ' ' "
             "| grep -o 'conf-file=[^ ]*' ", check=False).stdout.split()
    return sum(1 for c in out if c.endswith(f"/{key}.conf"))


def run_same_project(dns_filter):
    """Two sandboxes of one project share one slot, one DNS filter and the
    project's address sets. The slot survives a gateway restart (state file)
    and is released after the last sandbox stops."""
    project = multi_project_id(SAME_PROJECT)
    folder = HERE / SAME_PROJECT
    folder.mkdir(exist_ok=True)
    (folder / "gateway-restarted").unlink(missing_ok=True)
    shutil.copy(HERE / "nrt_common.py", folder)
    shutil.copy(HERE / SAME_PROBE, folder)
    allow = NETWORK_RULES / "project_rules" / project
    allow.mkdir(parents=True, exist_ok=True)
    (allow / "allowed_domains.conf").write_text("xl-allowed.nrt.test:9470/tcp\n")
    (allow / "allowed_ips.conf").write_text("")
    checks = []

    def check(name, ok, detail=""):
        checks.append(f"{'PASS' if ok else 'FAIL'}  runner: {name:<50} {detail}")

    first = subprocess.Popen(
        [*START, "--exec", f"sleep {GATEWAY_SETTLE} && exec python3 {SAME_PROBE} first"],
        cwd=folder, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL)
    out = []
    for line in first.stdout:            # the project's set now holds the address
        out.append(line)
        if line.startswith("RESOLVED"):
            break
    slot = project_slot(project)
    check("project has a slot in the state file", slot is not None, f"slot={slot}")
    key = f"p{slot:02d}" if slot else "p??"
    builtin = (dns_filter or gateway_env("DNS_FILTER")) == "builtin"
    if not builtin:
        check("one dnsmasq for the project (1 sandbox)", dnsmasq_count(key) == 1, key)

    second = start_sandbox_in(folder, f"python3 {SAME_PROBE} second")
    check("second sandbox: same slot", project_slot(project) == slot, f"{project_slot(project)}")
    if not builtin:
        check("still one dnsmasq for the project (2 sandboxes)", dnsmasq_count(key) == 1, key)

    # Gateway stops (crash or by hand) and starts again: the slot is restored.
    start_gateway(dns_filter)
    sh("podman", "network", "connect", NET, GATEWAY, check=False)
    logs = sh("podman", "logs", GATEWAY, check=False)
    restored = f"{project}={slot}" in (logs.stdout + logs.stderr)
    check("gateway restart: slot restored from the state file",
          restored and project_slot(project) == slot, f"slot={project_slot(project)}")
    if not builtin:
        time.sleep(1)
        check("gateway restart: the project's dnsmasq is back", dnsmasq_count(key) == 1, key)
    (folder / "gateway-restarted").write_text("")
    rest, _ = first.communicate(timeout=180)

    # The last sandbox is gone: the gateway releases the slot (it polls every 2 s).
    for _ in range(20):
        if project_slot(project) is None:
            break
        time.sleep(1)
    check("last sandbox stopped: slot released", project_slot(project) is None,
          f"slot={project_slot(project)}")
    if not builtin:
        check("last sandbox stopped: dnsmasq stopped", dnsmasq_count(key) == 0, key)

    runner_out = "\n".join(checks + [f"RESULT {sum(c.startswith('PASS') for c in checks)}/"
                                      f"{len(checks)} passed"])
    return [("first", first.returncode, "".join(out) + rest),
            ("second", second.returncode, second.stdout),
            ("runner", 0 if all(c.startswith("PASS") for c in checks) else 1, runner_out)]


def start_sandbox_in(folder, command):
    return subprocess.run(
        [*START, "--exec", f"sleep {GATEWAY_SETTLE} && exec {command}"],
        cwd=folder, text=True, capture_output=True, stdin=subprocess.DEVNULL)


def clean_up_files():
    """Removes every file and folder a test run creates on the host, so the run
    does not leave anything behind in the sandbox folders or in this folder."""
    # The gateway rewrites merged/<project> until it has seen the sandboxes leave
    # sandboxes.json (it polls every 2 s). Wait for that so nothing is recreated.
    time.sleep(GATEWAY_SETTLE)
    for name, _, _ in MULTI_SANDBOXES + CROSS_SANDBOXES + [(SAME_PROJECT, None, None)]:
        project = multi_project_id(name)
        for path in (HERE / name,
                     NETWORK_RULES / "project_rules" / project,
                     SINGBOX / "merged" / project,
                     ROOT / "project_mounts" / project):          # home/, <harness>/
            shutil.rmtree(path, ignore_errors=True)
    for path in (
        NETWORK_RULES / "project_rules" / PROJECT_ID,   # test allowlist
        SINGBOX / "merged" / PROJECT_ID,              # written by the gateway
        ROOT / "project_mounts" / PROJECT_ID,         # created by agent_sandbox_start.py
        HERE / "__pycache__",                         # nrt_common imported in sandboxes
        DEPS,                                         # protocol server certificate
    ):
        shutil.rmtree(path, ignore_errors=True)
    remove_project_layer()


def gateway_env(name):
    """A value start_gateway.py passed to the gateway (CONTAINER_HOST_IP, WSL_HOST_NAME, ...)."""
    out = sh("podman", "exec", GATEWAY, "printenv", name, check=False).stdout.strip()
    if not out:
        raise RuntimeError(f"gateway has no {name}; restart it with start_gateway.py")
    return out


def test_args(test):
    """Extra arguments some tests need: the names and addresses the gateway uses."""
    if "wsl_host" in test:
        # sandbox_wsl_host_test.py: the WSL host (Windows). Gateway env WSL_HOST_NAME / WSL_HOST_IP.
        return [gateway_env("WSL_HOST_NAME"), gateway_env("WSL_HOST_IP")]
    if "container_host" in test:
        # sandbox_container_host_test.py: the container host. Sandboxes see it at the stand-in (see controller.py).
        real = gateway_env("CONTAINER_HOST_IP")
        return ["198.18.0.2" if real.startswith("169.254.") else real]
    return []


def start_container_host_servers():
    """TCP servers on the container host itself for sandbox_container_host_test.py (0.0.0.0, so the
    pasta-mapped address reaches them): 9301 is listed as @container-host:9301, 9302 is not."""
    return subprocess.Popen([sys.executable, str(HERE / "remote_server_tcp.py"), "9301-9302"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)


# Single source of truth for which test filenames get a dynamic handler.
# A test is "dynamic" iff one of these keywords is in its filename. Both the
# startup drift check (validate_dispatch) and the runtime dispatch in main()
# read this, so they cannot drift from each other.
DYNAMIC_HANDLERS = (
    ("live_update", run_live_update),
    ("category_files", run_category_files),
    ("address_lifetime", run_address_lifetime),
)

# Matches a print() that emits a WAITING_FOR_* marker, covering both literal
# and f/r-string forms: print("WAITING_FOR_ADD"...) / print(f"WAITING_FOR_{x}"...).
# We match only the prefix (not the marker name) so f-string interpolation like
# {marker} after the prefix is still detected.
_MARKER_PRINT_RE = re.compile(r'print\(\s*[frbu]*["\']WAITING_FOR_')


def validate_dispatch():
    """Static check, run before any test: catch dispatch/filename drift early.

    Contract: a sandbox_*_test.py is dynamic iff its filename contains a
    DYNAMIC_HANDLERS keyword, iff it prints WAITING_FOR_* markers its handler
    acts on. A rename that changes the separator (e.g. -→_) breaks the keyword
    match and would silently route a marker-emitting test to the static path —
    the exact failure that once looked like a sing-box reload bug. Fail fast,
    with the real cause, before starting the gateway or any sandbox.
    """
    keywords = [kw for kw, _ in DYNAMIC_HANDLERS]
    problems = []
    for path in sorted(HERE.glob("sandbox_*_test.py")):
        test = path.name
        src = path.read_text(errors="replace")
        emits_markers = bool(_MARKER_PRINT_RE.search(src))
        is_dynamic = any(kw in test for kw in keywords)
        if emits_markers and not is_dynamic:
            problems.append(
                f"{test}: prints WAITING_FOR_* markers but no dispatch keyword "
                f"({keywords}) is in its filename — it would run as a static test "
                f"and its markers would be ignored. Fix the keyword or the filename.")
        elif is_dynamic and not emits_markers:
            problems.append(
                f"{test}: matched a dispatch keyword but prints no WAITING_FOR_* "
                f"markers — the handler would wait for markers that never arrive.")
    if problems:
        raise SystemExit(
            "run_network_tests: dispatch/file drift detected (rename or keyword "
            "mismatch):\n  " + "\n  ".join(problems))


def main():
    args = sys.argv[1:]
    keep = "--keep" in args
    dns_filter = None
    if "--dns-filter" in args:
        i = args.index("--dns-filter")
        dns_filter = args[i + 1]
        del args[i:i + 2]
    names = [a for a in args if a not in ("--keep", "--multi")]
    tests = names if names else ([] if "--multi" in args else sorted(p.name for p in HERE.glob("sandbox_*_test.py")))
    validate_dispatch()  # fail fast on dispatch/filename drift before starting anything
    container_host_servers = start_container_host_servers()
    try:
        start_gateway(dns_filter)
        if dns_filter:
            print(f"[runner] gateway DNS filter: {dns_filter}", flush=True)
        start_remote()
        start_protocol_servers()
        install_project_image()
        install_allowlist()

        summary = []
        for test in tests:
            print(f"\n===== {test}", flush=True)
            ipv6 = "ipv6_disabled" not in test
            # Dynamic tests stream the sandbox's stdout and act on WAITING_FOR_*
            # markers mid-run. Dispatch is driven by DYNAMIC_HANDLERS (single
            # source of truth, also used by validate_dispatch). A rename that
            # changes the separator (e.g. -→_) would break the keyword match
            # and silently route a marker-emitting test to the static path —
            # validate_dispatch catches that at startup; the safety net below
            # is the runtime backstop in case a test prints markers another way.
            handler = next((fn for kw, fn in DYNAMIC_HANDLERS if kw in test), None)
            dynamic = handler is not None
            if dynamic:
                print(f"[runner] dispatched: {handler.__name__}", flush=True)
                run = handler(test)
            else:
                run = start_sandbox("python3", test, *test_args(test), ipv6=ipv6)
            if not dynamic:
                unhandled = [l.strip() for l in run.stdout.splitlines()
                             if l.startswith("WAITING_FOR_")]
                if unhandled:
                    # A dynamic test ran as static: its WAITING_FOR_* markers
                    # were never consumed. Fail loudly with the real cause
                    # instead of reporting misleading per-case denies.
                    run = subprocess.CompletedProcess(
                        run.args, 1, run.stdout,
                        (run.stderr + "\n" if run.stderr else "") + (
                            f"RUNNER ERROR: {test} printed WAITING_FOR_* markers ({unhandled}) "
                            f"but no dynamic handler matched its name, so it ran as a static test "
                            f"and the markers were ignored. Check the dispatch keywords "
                            f"(live_update/category_files) vs the test filename."))
            lines =[l for l in run.stdout.splitlines() if not l.startswith("[sandbox]")]
            print("\n".join(lines))
            if run.stderr.strip():
                print(run.stderr.strip())
            result = next((l for l in lines if l.startswith("RESULT")), "no RESULT line")
            summary.append((test, run.returncode == 0, result))
        if not names or "--multi" in args:
            print(f"\n===== {len(MULTI_SANDBOXES)} sandboxes at the same time", flush=True)
            for name, code, out in run_multi_sandbox():
                lines = [l for l in out.splitlines() if not l.startswith("[sandbox]")]
                print(f"--- {name}\n" + "\n".join(lines))
                result = next((l for l in lines if l.startswith("RESULT")), "no RESULT line")
                summary.append((f"multi-sandbox: {name}", code == 0, result))
            print("\n===== shared DNS cache across sandboxes", flush=True)
            for name, code, out in run_cross_lookup():
                lines = [l for l in out.splitlines()
                         if not l.startswith("[sandbox]") and not l.startswith("sandbox-net")]
                print(f"--- {name}\n" + "\n".join(lines))
                result = next((l for l in lines if l.startswith("RESULT")), "no RESULT line")
                summary.append((f"cross-lookup: {name}", code == 0, result))
            print("\n===== two sandboxes of one project (slot, restart, release)", flush=True)
            for name, code, out in run_same_project(dns_filter):
                lines = [l for l in out.splitlines()
                         if not l.startswith("[sandbox]") and not l.startswith("sandbox-net")]
                print(f"--- {name}\n" + "\n".join(lines))
                result = next((l for l in lines if l.startswith("RESULT")), "no RESULT line")
                summary.append((f"same-project: {name}", code == 0, result))
        print("\n===== SUMMARY")
        for test, ok, result in summary:
            print(f"{'PASS' if ok else 'FAIL'}  {test:<36} {result}")
        return 0 if all(ok for _, ok, _ in summary) else 1
    finally:
        container_host_servers.terminate()
        if not keep:
            clean_up_files()
            stop_remote()
            stop_gateway_test_hosts()


if __name__ == "__main__":
    sys.exit(main())
