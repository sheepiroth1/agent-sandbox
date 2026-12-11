#!/usr/bin/env python3
"""Start the egress gateway container (rootless podman).

The gateway can start before any sandbox is registered. Sandboxes that start
later connect it to their isolated network themselves, and the gateway picks them
up from sandboxes.json.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PATHS_ENV = SCRIPT_DIR.parent.parent / "paths.env"
# User-tunable settings (DNS upstream, @wsl-host / @container-host overrides),
# sourced after paths.env so its values win and may reference paths.env vars.
SETTINGS_ENV = SCRIPT_DIR.parent.parent / "settings.conf"
HOST_HAS_IPV6 = Path("/proc/sys/net/ipv6").is_dir()


def is_wsl() -> bool:
    """True when running under WSL. The WSL2 kernel release contains
    'microsoft' (e.g. '5.15.153.1-microsoft-standard-WSL2'); plain Linux does
    not. Used to gate @wsl-host auto-detection: on plain Linux the default
    gateway is the LAN router, not a WSL host."""
    try:
        release = Path("/proc/sys/kernel/osrelease").read_text().lower()
    except OSError:
        return False
    return "microsoft" in release


def log(msg: str):
    print(f"[gateway] {msg}", flush=True)


def fail(msg: str):
    print(f"ERROR: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def load_paths_env() -> dict:
    # Source paths.env, then settings.conf if it exists, in the same shell so
    # settings.conf may reference paths.env vars and its values take precedence.
    result = subprocess.run(
        ["bash", "-c",
         'set -a; source "$1"; [ -f "$2" ] && source "$2"; env -0',
         "_", str(PATHS_ENV), str(SETTINGS_ENV)],
        capture_output=True,
        check=True,
    )
    env = {}
    for entry in result.stdout.split(b"\0"):
        if b"=" in entry:
            key, value = entry.split(b"=", 1)
            env[key.decode()] = value.decode()
    return env


def podman_ok(*args) -> bool:
    return subprocess.run(["podman", *args], capture_output=True).returncode == 0


def is_running(container: str) -> bool:
    result = subprocess.run(
        ["podman", "ps", "--filter", f"name=^{container}$", "--filter", "status=running",
         "--format", "{{.Names}}"],
        capture_output=True, text=True,
    )
    return container in result.stdout.split()


def require_gateway_keypair(keys_dir: Path):
    """The gateway key is created only by image_build/egress/build.sh."""
    for name in ("gateway.key", "gateway.pub"):
        path = keys_dir / name
        if not (path.is_file() and path.read_text().strip()):
            fail("egress gateway wireguard key not found. Run image_build/egress/build.sh to generate it")
    # Also tightens key files left world-readable by older versions of these scripts.
    os.chmod(keys_dir / "gateway.key", 0o600)


def detect_wsl_host(env: dict) -> str:
    """The WSL host (the Windows machine hosting WSL), as seen from WSL2 in NAT
    mode: the WSL default gateway.

    Only auto-detected under WSL. On plain Linux the default gateway is the LAN
    router, not a WSL host, so this returns "" (and @wsl-host allowlist entries
    are skipped) unless WSL_HOST_IP is set explicitly. Returns "" whenever it
    cannot be found.
    """
    if env.get("WSL_HOST_IP"):
        return env["WSL_HOST_IP"]
    if not is_wsl():
        return ""
    result = subprocess.run(["ip", "-4", "route", "show", "default"], capture_output=True, text=True)
    fields = result.stdout.split()
    return fields[fields.index("via") + 1] if "via" in fields else ""


def wsl_host_name(env: dict) -> str:
    """'<hostname>.local': under WSL, the hostname comes from the Windows
    computer name and Windows answers this mDNS name (WSL resolves it the same
    way). Not derived on plain Linux; returns "" there unless set explicitly."""
    if env.get("WSL_HOST_NAME"):
        return env["WSL_HOST_NAME"].lower()
    if not is_wsl():
        return ""
    return f"{os.uname().nodename.split('.')[0].lower()}.local"


def detect_container_host(env: dict) -> str:
    """The host running the container (the podman host), as seen from containers:
    the address pasta maps to it (host.containers.internal). Platform-independent
    (WSL Linux side on WSL, the box itself on plain Linux). Services must listen
    on 0.0.0.0."""
    if env.get("CONTAINER_HOST_IP"):
        return env["CONTAINER_HOST_IP"]
    result = subprocess.run(
        ["podman", "info", "--format", "{{.Host.Pasta.Executable}}"], capture_output=True, text=True)
    # pasta's default --map-guest-addr for podman's rootless network (podman 5).
    return "169.254.1.2" if result.returncode == 0 and result.stdout.strip() else ""


def sandbox_network_args(sandboxes_file: Path, net_prefix: str) -> list:
    """--network options for every registered sandbox network that already exists.
    The network name is the entry's net_name (sandbox-net-<id>); its subnet, and
    so the gateway's address on it, comes from the WireGuard index."""
    try:
        sandboxes = json.loads(sandboxes_file.read_text())
    except (OSError, ValueError) as exc:
        fail(f"cannot read {sandboxes_file}: {exc}")
    args = []
    for sandbox in sandboxes:
        address = sandbox.get("wg_address")
        net_name = sandbox.get("net_name")
        if not address:
            continue
        if not net_name:
            log(f"WARNING: sandbox {sandbox.get('id', '?')} in {sandboxes_file} has no "
                "net_name; skipped")
            continue
        idx = address.rsplit(".", 1)[-1]
        # .1 belongs to podman's bridge for this network, so the gateway uses .254.
        if podman_ok("network", "exists", net_name):
            args += ["--network", f"{net_name}:ip={net_prefix}.{idx}.254"]
        else:
            log(f"WARNING: network {net_name} does not exist (sandbox may not have started)")
    return args


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Start the egress gateway container (rootless). The gateway can start "
            "before any sandbox; sandboxes connect to it when they start."
        ),
    )
    parser.parse_args()

    env = load_paths_env()
    log(f"WSL Autodetect - {'WSL' if is_wsl() else 'Not WSL'}")
    gateway_dir = Path(env["GATEWAY_DIR"])
    singbox_dir = Path(env["SINGBOX_DIR"])
    network_rules_dir = Path(env["NETWORK_RULES_DIR"])
    wireguard_dir = Path(env["WIREGUARD_DIR"])
    image = env["GATEWAY_IMAGE"]
    container = env.get("GATEWAY_CONTAINER", "egress-gateway")
    net_prefix = env.get("SANDBOX_NET_PREFIX", "10.90")
    dns_server = env.get("SINGBOX_DNS_SERVER", "tls://1.1.1.1")
    # DNS filter variant (controller.py): dnsmasq (one per sandbox) or builtin (one
    # process). The shell environment overrides paths.env.
    dns_filter = os.environ.get("DNS_FILTER") or env.get("DNS_FILTER", "builtin")
    if dns_filter not in ("dnsmasq", "builtin"):
        fail(f"DNS_FILTER must be 'dnsmasq' or 'builtin', not '{dns_filter}'")
    # Network log history (netlog.py in the gateway), in days.
    retention = env.get("NETLOG_RETENTION_DAYS", "3")
    try:
        if float(retention) <= 0:
            raise ValueError
    except ValueError:
        fail(f"NETLOG_RETENTION_DAYS must be a number of days above 0, not '{retention}'")
    wg6_gateway_ip = env.get("WG6_GATEWAY_IP", "fd10:100::1")
    wg6_subnet = env.get("WG6_SUBNET", "fd10:100::/64")
    WSL_HOST = detect_wsl_host(env)
    WSL_HOST_NAME = wsl_host_name(env)
    CONTAINER_HOST = detect_container_host(env)

    if not podman_ok("image", "exists", image):
        fail(f"container image '{image}' not found.\n"
             "Build it with:\n  ~/agent-sandbox/image_build/egress/build.sh")

    if is_running(container):
        log("Already running")
        return 0

    log("Starting gateway container (rootless)")

    keys_dir = wireguard_dir / "keys"
    for directory in (network_rules_dir / "global_rules", network_rules_dir / "project_rules",
                      singbox_dir / "merged", singbox_dir / "runtime"):
        directory.mkdir(parents=True, exist_ok=True)
    (gateway_dir / "logs").mkdir(parents=True, exist_ok=True)
    keys_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(keys_dir, 0o700)

    require_gateway_keypair(keys_dir)

    sandboxes_file = gateway_dir / "sandboxes.json"
    if not sandboxes_file.exists():
        sandboxes_file.write_text("[]\n")

    for name in ("allowed_domains.conf", "allowed_ips.conf"):
        (network_rules_dir / "global_rules" / name).touch()

    subprocess.run(["podman", "rm", "-f", container], capture_output=True)

    # Default podman network for upstream access, plus every existing sandbox network.
    network_args = ["--network", "podman", *sandbox_network_args(sandboxes_file, net_prefix)]

    # The IPv6 sysctl only exists when the host kernel has IPv6 enabled.
    ipv6_args = []
    if HOST_HAS_IPV6:
        ipv6_args = ["--sysctl", "net.ipv6.conf.all.forwarding=1"]
    else:
        log("IPv6 is not enabled on the host; gateway runs IPv4 only")

    # Paths inside the container are unchanged; only the host folders moved.
    mounts = [
        (sandboxes_file, "/etc/egress/sandboxes.json", "ro"),
        (keys_dir, "/etc/egress/wg-keys", "ro"),
        (network_rules_dir / "global_rules", "/etc/egress/global_rules", "ro"),
        (network_rules_dir / "project_rules", "/etc/egress/project_rules", "ro"),
        (singbox_dir / "merged", "/etc/egress/merged", "rw"),
        (singbox_dir / "runtime", "/var/lib/egress", "rw"),
        (gateway_dir / "logs", "/var/log/egress", "rw"),
    ]
    command = [
        "podman", "run", "-d",
        "--name", container,
        "--hostname", container,
        "--cap-drop", "ALL",
        "--cap-add", "NET_ADMIN",
        "--cap-add", "NET_BIND_SERVICE",
        "--device", "/dev/net/tun",
        "--tz=local",
        "--sysctl", "net.ipv4.ip_forward=1",
        *ipv6_args,
        *network_args,
        "-e", f"WG6_GATEWAY_IP={wg6_gateway_ip}",
        "-e", f"WG6_SUBNET={wg6_subnet}",
        "-e", f"SINGBOX_DNS_SERVER={dns_server}",
        "-e", f"DNS_FILTER={dns_filter}",
        "-e", f"NETLOG_RETENTION_DAYS={retention}",
        "-e", f"SANDBOX_NET_PREFIX={net_prefix}",
        "-e", f"WSL_HOST_IP={WSL_HOST}",
        "-e", f"WSL_HOST_NAME={WSL_HOST_NAME}",
        "-e", f"CONTAINER_HOST_IP={CONTAINER_HOST}",
    ]
    for source, target, mode in mounts:
        command += ["-v", f"{source}:{target}:{mode}"]
    # The controller writes host paths, not its own, in the problems it reports.
    command += ["-e", "HOST_PATHS=" + json.dumps({t: str(s) for s, t, _ in mounts})]
    command.append(image)

    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        fail(f"podman run failed:\n{result.stderr}")

    time.sleep(2)
    if not is_running(container):
        logs = subprocess.run(["podman", "logs", container], capture_output=True, text=True)
        fail("Gateway container failed to start. Logs:\n" + logs.stdout + logs.stderr)

    log(f"Running (rootless, DNS {dns_server}, DNS filter {dns_filter})")
    for label, keyword, address, names in (
        ("WSL host", "@wsl-host", WSL_HOST, WSL_HOST_NAME),
        ("Container host", "@container-host", CONTAINER_HOST, "host.containers.internal, host.docker.internal"),
    ):
        if address:
            note = ""
            if address.startswith("169.254."):
                note = ", sandboxes see it as 198.18.0.2 (sing-box drops link-local addresses)"
            log(f"{label}: {address} (DNS: {names}; allowlist keyword: {keyword}{note})")
        else:
            reason = "not WSL and not set in settings.conf" if keyword == "@wsl-host" else "address not found"
            log(f"WARNING: {label} unavailable ({reason}); {keyword} entries are skipped")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        fail(f"command failed ({exc.returncode}): {' '.join(map(str, exc.cmd))}")
    except KeyError as exc:
        fail(f"{exc} is not set in {PATHS_ENV}")
