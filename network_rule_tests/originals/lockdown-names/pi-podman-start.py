#!/usr/bin/env python3
"""Start the Pi AI agent in a sandboxed rootless podman container."""

import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
WG_SUBNET_PREFIX = "10.100.0."
WG6_SUBNET_PREFIX = "fd10:100::"
HOST_HAS_IPV6 = Path("/proc/sys/net/ipv6").is_dir()

ENTRYPOINT_RUN_PI = (
    'exec setpriv --reuid="${HOST_UID}" --regid="${HOST_GID}" --clear-groups '
    'env HOME=/pi-agent pi --session-dir /pi-session "$@"'
)
ENTRYPOINT_RUN_CMD = (
    'exec setpriv --reuid="${HOST_UID}" --regid="${HOST_GID}" --clear-groups '
    'env HOME=/pi-agent "$@"'
)


def log(msg: str):
    print(f"[agent] {msg}", flush=True)


def load_paths_env() -> dict:
    result = subprocess.run(
        ["bash", "-c", 'set -a; source "$1"; env -0', "_", str(SCRIPT_DIR / "paths.env")],
        capture_output=True,
        check=True,
    )
    env = {}
    for entry in result.stdout.split(b"\0"):
        if b"=" in entry:
            key, value = entry.split(b"=", 1)
            env[key.decode()] = value.decode()
    return env


def parse_args():
    parser = argparse.ArgumentParser(
        description=(
            "Start the Pi AI agent in a sandboxed container. Run this from the "
            "project directory. By default the container has no internet access "
            "until the egress gateway starts."
        ),
        epilog="Arguments after -- are passed to pi (e.g. -- --resume).",
    )
    parser.add_argument(
        "--no-egress",
        action="store_true",
        help="bypass the egress gateway (unrestricted network access)",
    )
    parser.add_argument(
        "--ipv6",
        action="store_true",
        help="enable IPv6 in the agent container (routed through the tunnel)",
    )
    parser.add_argument(
        "--exec",
        action="store_true",
        help="run the arguments after -- as a command instead of pi (for testing)",
    )
    argv = sys.argv[1:]
    pi_args = []
    if "--" in argv:
        split = argv.index("--")
        argv, pi_args = argv[:split], argv[split + 1:]
    args = parser.parse_args(argv)
    args.pi_args = pi_args
    return args


def project_identity(project_dir: Path):
    project_name = re.sub(r"[/\\:]", "-", str(project_dir).lstrip("/"))
    return project_name, f"--{project_name}--"


def copy_if_missing(src: Path, dst: Path):
    if not dst.exists() and src.is_file():
        dst.write_bytes(src.read_bytes())


@contextmanager
def locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def write_private(path: Path, content: str):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(content)
    os.chmod(path, 0o600)


def generate_keypair(gateway_image: str) -> tuple:
    result = subprocess.run(
        ["podman", "run", "--rm", "--network", "none",
         "--entrypoint", "/opt/gateway/scripts/wg-keygen.sh", gateway_image],
        capture_output=True,
        text=True,
        check=True,
    )
    lines = result.stdout.split()
    if len(lines) != 2:
        raise RuntimeError("WireGuard key generation returned unexpected output. Rebuild the gateway image.")
    return lines[0], lines[1]


def ensure_keypair(gateway_image: str, keys_dir: Path, name: str) -> bool:
    key_file = keys_dir / f"{name}.key"
    pub_file = keys_dir / f"{name}.pub"
    if key_file.exists() and key_file.stat().st_size and pub_file.exists() and pub_file.stat().st_size:
        return False
    private, public = generate_keypair(gateway_image)
    write_private(key_file, private + "\n")
    pub_file.write_text(public + "\n")
    return True


def wg_index(address: str) -> int:
    return int(address.rsplit(".", 1)[-1])


def register_agent(agents_file: Path, agent_id: str, public_key: str,
                   enable_ipv6: bool = False) -> tuple:
    agents = json.loads(agents_file.read_text()) if agents_file.exists() else []

    for agent in agents:
        if (agent["id"] == agent_id and agent.get("wg_address")
                and agent.get("wg_public_key") == public_key):
            v6 = agent.get("wg6_address")
            if enable_ipv6 and not v6:
                break
            if not enable_ipv6 and v6:
                break
            log(f"Reusing WireGuard identity ({agent['wg_address']})")
            return agent["wg_address"], v6

    # Keep this agent's IPv4 address (and so its network) when it re-registers.
    previous = next((a for a in agents if a["id"] == agent_id and a.get("wg_address")), None)
    used_v4 = {a.get("wg_address") for a in agents if a is not previous}
    if previous:
        address = previous["wg_address"]
    else:
        address = next(
            (f"{WG_SUBNET_PREFIX}{i}" for i in range(2, 255) if f"{WG_SUBNET_PREFIX}{i}" not in used_v4),
            None,
        )
    if address is None:
        raise RuntimeError("No available WireGuard addresses")

    v6_address = None
    if enable_ipv6:
        used_v6 = {a.get("wg6_address") for a in agents if a is not previous}
        v6_address = next(
            (f"{WG6_SUBNET_PREFIX}{i}" for i in range(2, 255) if f"{WG6_SUBNET_PREFIX}{i}" not in used_v6),
            None,
        )
        if v6_address is None:
            raise RuntimeError("No available WireGuard IPv6 addresses")

    agents = [a for a in agents if a["id"] != agent_id and "wg_address" in a]
    entry = {"id": agent_id, "wg_address": address, "wg_public_key": public_key}
    if v6_address:
        entry["wg6_address"] = v6_address
    agents.append(entry)
    write_private(agents_file, json.dumps(agents, indent=2) + "\n")
    log(f"Registered with WireGuard address {address}" +
        (f" + {v6_address}" if v6_address else ""))
    return address, v6_address


def ensure_agent_network(net_prefix: str, idx: int):
    net_name = f"agent-net-{idx}"
    subnet = f"{net_prefix}.{idx}.0/24"

    check = subprocess.run(
        ["podman", "network", "inspect", net_name],
        capture_output=True,
    )
    if check.returncode == 0:
        return net_name

    subprocess.run(
        ["podman", "network", "create", "--internal",
         "--subnet", subnet, net_name],
        check=True,
    )
    log(f"Created isolated network {net_name} ({subnet})")
    return net_name


def connect_gateway_to_network(gateway_container: str, net_name: str,
                               gateway_ip: str):
    check = subprocess.run(
        ["podman", "inspect", gateway_container, "--format",
         "{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}"],
        capture_output=True,
        text=True,
    )
    if check.returncode == 0 and net_name in check.stdout:
        return

    result = subprocess.run(
        ["podman", "network", "connect", "--ip", gateway_ip,
         net_name, gateway_container],
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        log(f"Connected gateway to {net_name} ({gateway_ip})")
    else:
        log(f"Gateway not running or connect failed — will join on next start")


def prepare_egress(env: dict, agent_id: str, enable_ipv6: bool = False) -> tuple:
    gateway_dir = Path(env["GATEWAY_DIR"])
    singbox_dir = Path(env["SINGBOX_DIR"])
    gateway_image = env["GATEWAY_IMAGE"]
    gateway_container = env.get("GATEWAY_CONTAINER", "egress-gateway")
    listen_port = env.get("WG_LISTEN_PORT", "51820")
    net_prefix = env.get("AGENT_NET_PREFIX", "10.90")
    keys_dir = Path(env["WIREGUARD_DIR"]) / "keys"
    agents_file = gateway_dir / "agents.json"
    project_allowlist = singbox_dir / "project-allowlist" / agent_id

    for directory in (
        singbox_dir / "baseline-allowlist",
        project_allowlist,
        singbox_dir / "merged" / agent_id,
        singbox_dir / "runtime",
        gateway_dir / "logs",
    ):
        directory.mkdir(parents=True, exist_ok=True)
    keys_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(keys_dir, 0o700)

    for name in ("allowed_domains.txt", "allowed_ips.txt"):
        (project_allowlist / name).touch()

    # The gateway key is created only by image-build/egress/build.sh.
    gateway_pub_file = keys_dir / "gateway.pub"
    if not (gateway_pub_file.is_file() and gateway_pub_file.read_text().strip()):
        raise RuntimeError("egress gateway wireguard key not found. Run build.sh to generate wireguard key")

    with locked(gateway_dir / ".agents.lock"):
        ensure_keypair(gateway_image, keys_dir, agent_id)

        agent_public = (keys_dir / f"{agent_id}.pub").read_text().strip()
        address, v6_address = register_agent(
            agents_file, agent_id, agent_public, enable_ipv6,
        )

    idx = wg_index(address)
    net_name = ensure_agent_network(net_prefix, idx)

    # .1 belongs to podman's bridge for this network, so the gateway uses .254.
    gateway_net_ip = f"{net_prefix}.{idx}.254"
    agent_net_ip = f"{net_prefix}.{idx}.2"

    connect_gateway_to_network(gateway_container, net_name, gateway_net_ip)

    agent_private = (keys_dir / f"{agent_id}.key").read_text().strip()
    gateway_public = gateway_pub_file.read_text().strip()

    iface_lines = [
        "[Interface]",
        f"PrivateKey = {agent_private}",
        f"Address = {address}/32",
    ]
    if v6_address:
        iface_lines.append(f"Address = {v6_address}/128")

    allowed_ips = "0.0.0.0/0"
    if v6_address:
        allowed_ips += ", ::/0"

    conf_path = keys_dir / f"{agent_id}.conf"
    write_private(
        conf_path,
        "\n".join(iface_lines) + "\n"
        "\n"
        "[Peer]\n"
        f"PublicKey = {gateway_public}\n"
        f"Endpoint = {gateway_net_ip}:{listen_port}\n"
        f"AllowedIPs = {allowed_ips}\n"
        "PersistentKeepalive = 25\n",
    )

    network_args = [
        "--network", f"{net_name}:ip={agent_net_ip}",
        "--device", "/dev/net/tun",
        "--cap-add", "NET_ADMIN",
        "-v", f"{conf_path}:/etc/wireguard/wg0.conf:ro",
        "-e", "WG_QUICK_USERSPACE_IMPLEMENTATION=boringtun-cli",
    ]

    # Without host IPv6 the sysctl does not exist (and IPv6 is already absent).
    if not enable_ipv6 and HOST_HAS_IPV6:
        network_args.extend(["--sysctl", "net.ipv6.conf.all.disable_ipv6=1"])

    return network_args, net_name


def require_image(image: str, build_hint: str):
    result = subprocess.run(
        ["podman", "image", "exists", image],
        capture_output=True,
    )
    if result.returncode != 0:
        print(f"ERROR: container image '{image}' not found.", file=sys.stderr)
        print(f"Build it with:\n  {build_hint}", file=sys.stderr)
        sys.exit(1)


def main() -> int:
    args = parse_args()
    env = load_paths_env()

    if args.ipv6 and not HOST_HAS_IPV6:
        print("[agent] WARNING: --ipv6 is ignored because IPv6 is not enabled on the host.",
              file=sys.stderr, flush=True)
        args.ipv6 = False

    require_image(env["PI_IMAGE"],
                  "cd ~/agent-sandbox/image-build/pi && ./build.sh")
    if not args.no_egress:
        require_image(env["GATEWAY_IMAGE"],
                      "cd ~/agent-sandbox/image-build/egress && ./build.sh")

    project_dir = Path.cwd().resolve()
    project_name, agent_id = project_identity(project_dir)

    pi_agent_dir = Path(env["PI_AGENT_DIR"])
    pi_session_dir = pi_agent_dir / "sessions" / agent_id
    host_pi_dir = Path.home() / ".pi" / "agent"
    host_npm_dir = host_pi_dir / "npm"

    pi_session_dir.mkdir(parents=True, exist_ok=True)
    for name in ("settings.json", "models.json"):
        copy_if_missing(host_pi_dir / name, pi_agent_dir / name)

    entrypoint = ENTRYPOINT_RUN_CMD if args.exec else ENTRYPOINT_RUN_PI
    if args.no_egress:
        # pasta network mode: no mapped host or gateway address, so the host is
        # not reachable through 169.254.1.2 / the pasta gateway.
        network_args = ["--network", "pasta:--map-guest-addr,none,--no-map-gw"]
        log("Network: unrestricted (egress bypass)")
    else:
        network_args, net_name = prepare_egress(env, agent_id, enable_ipv6=args.ipv6)
        entrypoint = "agent-wg-up && " + entrypoint
        mode = f"isolated network ({net_name}) + WireGuard tunnel"
        if args.ipv6:
            mode += " [IPv6 enabled]"
        log(f"Network: {mode}")

    container = f"pi-{project_name}"
    log(f"Starting container: {container}")

    command = [
        "podman", "run", "--rm", "-i",
        *(["-t"] if sys.stdin.isatty() else []),
        "--name", container,
        "--userns=keep-id",
        "--user", "0",
        "--tz=local",
        # No podman-written /etc/hosts: it would map host.containers.internal and
        # host.docker.internal to the WSL VM (169.254.1.2), not the Windows host.
        # With egress, agent-wg-up writes a loopback-only /etc/hosts and the
        # gateway's DNS answers host.docker.internal.
        "--no-hosts",
        *network_args,
        "-v", f"{pi_agent_dir}:/pi-agent:rw",
        "-v", f"{pi_session_dir}:/pi-session:rw",
        "-v", f"{project_dir}:/workspace:rw",
        "-v", f"{host_npm_dir}:/pi-agent/npm:ro",
        "-e", "PI_CODING_AGENT_DIR=/pi-agent",
        "-e", "PI_CODING_AGENT_DIR_SESSIONS=/pi-session",
        "-e", "HOME=/pi-agent",
        "-e", f"HOST_UID={os.getuid()}",
        "-e", f"HOST_GID={os.getgid()}",
        "--workdir", "/workspace",
        "--entrypoint", "/bin/sh",
        env["PI_IMAGE"],
        "-c", entrypoint,
        "--", *args.pi_args,
    ]

    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        return subprocess.run(command).returncode
    finally:
        signal.signal(signal.SIGINT, previous)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        print(f"ERROR: command failed ({exc.returncode}): {' '.join(exc.cmd)}", file=sys.stderr)
        if exc.stderr:
            print(exc.stderr, file=sys.stderr)
        sys.exit(1)
    except (RuntimeError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
