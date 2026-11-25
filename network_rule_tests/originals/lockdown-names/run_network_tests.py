#!/usr/bin/env python3
"""Runs the network allowlist tests end to end.

Test layout (see network_tests.md for why):
  - The remote_server_*.py servers run in a "remote" container on a separate
    dual-stack podman network, nrt-remote-net (10.89.77.0/24, fd00:6e72:7400::/64).
    The gateway joins that network, so it plays the part of an internet server
    with both an IPv4 and an IPv6 address.
  - The agent is started with the real pi-podman-start.py (--ipv6 --exec), and
    each agent_*_test.py runs inside it. This folder is the agent's /workspace.

Steps:
  1. Start the gateway if needed; create nrt-remote-net and the remote container.
  2. Start the agent once so it is registered; install allowlist/ as its project allowlist.
  3. Run each test; print a summary.
  4. Remove the remote container, disconnect the gateway, restore the allowlist.

Usage: run_network_tests.py [--keep] [TEST_FILE ...]   (default: all agent_*_test.py)
"""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SINGBOX = ROOT / "egress/sing-box"
GATEWAY_DIR = ROOT / "egress/gateway"
GATEWAY = "egress-gateway"
REMOTE = "nrt-remote"
NET = "nrt-remote-net"
REMOTE4, REMOTE6 = "10.89.77.10", "fd00:6e72:7400::10"
# Second address pair on the same container, listed WITHOUT ports in the test allowlist.
NOPORT4, NOPORT6 = "10.89.77.11", "fd00:6e72:7400::11"
AGENT_ID = "--" + str(HERE).lstrip("/").replace("/", "-") + "--"

SERVERS = [
    ["remote_server_tcp.py", "9101-9103", "9109-9113", "9120-9124", "9130", "9190",
     "9201-9203", "9209-9213", "9220-9222", "9230", "9299"],
    ["remote_server_udp.py", "9101-9102", "9110", "9113", "9190", "9201-9202"],
    ["remote_server_https.py", "9443-9444", "9449-9453", "9460-9462"],
    ["remote_server_http.py", "9463"],
]


def sh(*cmd, check=True):
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


def gateway_running():
    out = sh("podman", "ps", "--filter", f"name=^{GATEWAY}$", "--format", "{{.Names}}", check=False)
    return out.stdout.strip() == GATEWAY


def start_agent(*args, ipv6=True):
    flags = ["--ipv6"] if ipv6 else []
    return subprocess.run(
        [sys.executable, str(ROOT / "pi-podman-start.py"), *flags, "--exec", "--", *args],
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
    sh("podman", "run", "-d", "--name", REMOTE, "--cap-add", "NET_ADMIN",
       "--network", f"{NET}:ip={REMOTE4},ip6={REMOTE6}",
       "-v", f"{HERE}:/srv:ro", "--entrypoint", "sh", "localhost/egress-gateway:latest",
       "-c", " ".join(cmds) + " wait")
    # Servers bind to the wildcard addresses, so they also answer on the second pair.
    # UDP servers on "::" reply from the kernel's preferred source address. Mark the
    # extra IPv6 address deprecated (preferred_lft 0) so replies keep coming from
    # REMOTE6; otherwise the client drops them as coming from the wrong address.
    sh("podman", "exec", REMOTE, "ip", "addr", "add", f"{NOPORT4}/24", "dev", "eth0", check=False)
    sh("podman", "exec", REMOTE, "ip", "-6", "addr", "add", f"{NOPORT6}/64", "dev", "eth0", "nodad",
       "preferred_lft", "0", check=False)
    sh("podman", "network", "connect", NET, GATEWAY, check=False)
    time.sleep(2)


def stop_remote():
    sh("podman", "rm", "-f", REMOTE, check=False)
    sh("podman", "network", "disconnect", NET, GATEWAY, check=False)


def install_allowlist():
    proj = SINGBOX / "project-allowlist" / AGENT_ID
    proj.mkdir(parents=True, exist_ok=True)
    for name in ("allowed_ips.txt", "allowed_domains.txt"):
        shutil.copy(HERE / "allowlist" / name, proj / name)
    wait_for_rules(present=True)


def wait_for_rules(present):
    """Wait until the gateway's rule set does (or does not) contain the test server rules."""
    rules_file = SINGBOX / "runtime/rules/agent-allow.json"
    for _ in range(40):
        text = rules_file.read_text() if rules_file.exists() else ""
        if (REMOTE6 in text) == present:
            time.sleep(1.5)  # sing-box reloads the rule set on its own after the file changes
            return
        time.sleep(0.5)
    raise RuntimeError(f"gateway rule set did not {'gain' if present else 'drop'} the test rules")


def ensure_mode(ipv6):
    """Switching --ipv6 on/off re-registers the agent. Wait until the gateway's rule
    set uses the agent's new source addresses, or tests race the gateway's 2 s poll."""
    warm = start_agent("true", ipv6=ipv6)
    if warm.returncode != 0:
        raise RuntimeError(f"agent start failed:\n{warm.stdout}{warm.stderr}")
    agents = json.loads((GATEWAY_DIR / "agents.json").read_text())
    me = next(a for a in agents if a["id"] == AGENT_ID)
    want = {f"{me['wg_address']}/32"} | ({f"{me['wg6_address']}/128"} if me.get("wg6_address") else set())
    rules_file = SINGBOX / "runtime/rules/agent-allow.json"
    for _ in range(40):
        rules = json.loads(rules_file.read_text())["rules"]
        if any(set(r["source_ip_cidr"]) == want and REMOTE4 + "/32" in r.get("ip_cidr", []) for r in rules):
            time.sleep(1.5)
            return
        time.sleep(0.5)
    raise RuntimeError(f"gateway did not apply the agent's addresses {want}")


def run_live_update(test):
    """Adds a rule while the agent test runs, after it prints WAITING_FOR_UPDATE."""
    ips = SINGBOX / "project-allowlist" / AGENT_ID / "allowed_ips.txt"
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "pi-podman-start.py"), "--ipv6", "--exec", "--",
         "python3", f"/workspace/{test}"],
        cwd=HERE, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
    )
    out = []
    for line in proc.stdout:
        out.append(line)
        if line.startswith("WAITING_FOR_ADD"):
            ips.write_text(ips.read_text() + "10.89.77.10:9103\n")
        elif line.startswith("WAITING_FOR_REMOVE"):
            shutil.copy(HERE / "allowlist" / "allowed_ips.txt", ips)
    err = proc.stderr.read()
    proc.wait()
    shutil.copy(HERE / "allowlist" / "allowed_ips.txt", ips)
    return subprocess.CompletedProcess(proc.args, proc.returncode, "".join(out), err)


def clear_allowlist():
    proj = SINGBOX / "project-allowlist" / AGENT_ID
    for name in ("allowed_ips.txt", "allowed_domains.txt"):
        (proj / name).write_text("")
    wait_for_rules(present=False)


def main():
    args = sys.argv[1:]
    keep = "--keep" in args
    tests = [a for a in args if a != "--keep"] or sorted(p.name for p in HERE.glob("agent_*_test.py"))
    installed = False
    try:
        if not gateway_running():
            sh(sys.executable, str(GATEWAY_DIR / "start-gateway.py"))
        start_remote()
        warm = start_agent("true")
        if warm.returncode != 0:
            raise RuntimeError(f"agent start failed:\n{warm.stdout}{warm.stderr}")
        time.sleep(3)  # the gateway polls agents.json every 2 s
        install_allowlist()
        installed = True
        mode = True
        ensure_mode(mode)

        summary = []
        for test in tests:
            print(f"\n===== {test}", flush=True)
            # Tests named *ipv6_disabled* need an agent started without --ipv6.
            ipv6 = "ipv6_disabled" not in test
            if ipv6 != mode:
                ensure_mode(ipv6)
                mode = ipv6
            if "live-update" in test:
                run = run_live_update(test)
            else:
                run = start_agent("python3", f"/workspace/{test}", ipv6=ipv6)
            lines = [l for l in run.stdout.splitlines() if not l.startswith("[agent]")]
            print("\n".join(lines))
            if run.stderr.strip():
                print(run.stderr.strip())
            result = next((l for l in lines if l.startswith("RESULT")), "no RESULT line")
            summary.append((test, run.returncode == 0, result))
        print("\n===== SUMMARY")
        for test, ok, result in summary:
            print(f"{'PASS' if ok else 'FAIL'}  {test:<36} {result}")
        return 0 if all(ok for _, ok, _ in summary) else 1
    finally:
        if not keep:
            if installed:
                clear_allowlist()
            stop_remote()


if __name__ == "__main__":
    sys.exit(main())
