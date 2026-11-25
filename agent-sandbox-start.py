#!/usr/bin/env python3
"""Start the Pi AI agent in a sandboxed rootless podman container."""

import argparse
import fcntl
import json
import os
import re
import secrets
import shlex
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
# Project image naming, shared with image-build/build-sandbox-image.py. This script
# only uses it to find the image; it never builds.
sys.path.insert(0, str(SCRIPT_DIR / "helper-scripts"))
sys.dont_write_bytecode = True  # no __pycache__ in helper-scripts/
import project_image  # noqa: E402
WG_SUBNET_PREFIX = "10.100.0."
WG6_SUBNET_PREFIX = "fd10:100::"
HOST_HAS_IPV6 = Path("/proc/sys/net/ipv6").is_dir()
# State folder name of --admin containers, used in place of a project id
# (PI_PROJECT_FILES_DIR/--admin--/, CONTAINER_HOME_DIR/--admin--/). Admin still uses the
# project's allowlist.
ADMIN_STATE_NAME = "--admin--"
# HOME in the container is the host user's own $HOME path (and user name, from
# --passwd-entry), and the project is a folder in HOME with its project-level
# config in <project>/.pi. The image needs no user of its own.
# Pi's agent folder is /opt/pi-agent, in the image (PI_CODING_AGENT_DIR, set by
# the pi Containerfile). The image fills it with the extensions (npm/, git/) and
# settings.json; the start script mounts single entries on top of it.
CONTAINER_HOME = str(Path.home())
CONTAINER_AGENT_DIR = "/opt/pi-agent"
# The image's PATH plus ~/.local/bin (in the project's HOME, so kept on the host)
# for tools the agent installs. It goes last, so a file placed there cannot
# replace a system command or pi itself.
CONTAINER_PATH = ("/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:"
                  f"{CONTAINER_HOME}/.local/bin")
# Top-level entries of PI_AGENT_DIR that are not mounted read-only at
# /opt/pi-agent/<entry>. Every other entry (models.json, APPEND_SYSTEM.md,
# web-search.json, skills, prompts, ...) is.
#   settings.json, npm, git: come from the image
#   auth.json:  mounted read-write (OAuth refresh)
#   sessions, trust.json: per project, from PI_PROJECT_FILES_DIR/<project-id>/ (read-write)
#   tmp, bin, models-store.json: Pi writes them at run time, in the image's folder
AGENT_DIR_NOT_READ_ONLY = {"settings.json", "npm", "git", "auth.json", "sessions",
                           "trust.json", "tmp", "bin", "models-store.json"}
# Home cache: entries of /opt/pi-agent kept per project in HOME. HOME_CACHE_FILE
# (in PI_DIR) lists them; each becomes a link /opt/pi-agent/<entry> ->
# ~/HOME_CACHE_DIR/<entry>. The list goes to the entrypoint in HOME_CACHE_ENV.
HOME_CACHE_FILE = "home-cache.conf"
HOME_CACHE_DIR = ".cache/pi-agent"
HOME_CACHE_ENV = "PI_HOME_CACHE"
# Never allowed in the home cache: they would let the agent change what Pi
# loads. The mounted entries are refused too (checked at start).
HOME_CACHE_FORBIDDEN = {"npm", "git", "settings.json", "extensions", "skills", "prompts",
                        "themes", "auth.json", "models.json", "APPEND_SYSTEM.md",
                        "web-search.json", "sessions", "trust.json", ".built"}
# Names of the entries mounted on /opt/pi-agent, for the exit report.
MOUNTS_ENV = "PI_AGENT_MOUNTS"

# Run by /bin/sh as root, the command in "$@". Creates the home cache links,
# drops root and runs the command as the host user (no exec: sh waits, so the
# report below runs, also after a non-zero exit). Then it prints what was
# written in /opt/pi-agent and is lost (newer than the image's .built stamp,
# not owned by root, not mounted, not a link).
# Signals: sh is PID 1. Without the INT/QUIT trap, Ctrl+C ends sh too and the
# report is skipped. The command runs in the background so that sh can pass on
# podman stop's TERM (and HUP) at once; otherwise podman kills it after 10 s.
# A background command gets /dev/null as stdin and ignores INT/QUIT, so stdin
# is passed through fd 3 and env resets INT/QUIT (Ctrl+C reaches the command).
ENTRYPOINT = f"""\
A={CONTAINER_AGENT_DIR}
S=$A/.built
nl='
'
set -f
for e in ${{{HOME_CACHE_ENV}}}; do
  n=${{e%/}}
  rm -rf "$A/$n" && ln -s "$HOME/{HOME_CACHE_DIR}/$n" "$A/$n" || exit 1
done
set +f
trap : INT QUIT
exec 3<&0
setpriv --reuid="$HOST_UID" --regid="$HOST_GID" --clear-groups \\
  env --default-signal=INT,QUIT "$@" <&3 3<&- &
child=$!
exec 3<&-
trap 'kill -TERM "$child" 2>/dev/null' TERM
trap 'kill -HUP "$child" 2>/dev/null' HUP
wait "$child"; status=$?
while kill -0 "$child" 2>/dev/null; do wait "$child"; status=$?; done
if [ -f "$S" ]; then
  report=""
  for p in "$A"/* "$A"/.[!.]* "$A"/..?*; do
    [ -e "$p" ] || [ -L "$p" ] || continue
    n=${{p##*/}}
    case " npm git settings.json tmp .built ${{{MOUNTS_ENV}}} " in *" $n "*) continue ;; esac
    case $n in *.lock) continue ;; esac
    [ -L "$p" ] && continue
    case " ${{{HOME_CACHE_ENV}}} " in
      *" $n "*|*" $n/ "*)
        report="$report$nl          $n   (listed, but saved by rename over its link: not kept; keep its folder instead)"
        continue ;;
    esac
    [ -n "$(find "$p" -newer "$S" ! -user 0 2>/dev/null | head -n 1)" ] || continue
    if [ -d "$p" ]; then
      files=$(find "$p" -type f 2>/dev/null | wc -l)
      kb=$(du -sk "$p" 2>/dev/null | cut -f1)
      report="$report$nl          $n/   ($files files, $kb KB)"
    else
      report="$report$nl          $n"
    fi
  done
  if [ -n "$report" ]; then
    echo "[agent] Not kept (written in $A):$report" >&2
    echo "        To keep them for the next starts of this project, add them to pi/{HOME_CACHE_FILE}." >&2
  fi
fi
exit $status
"""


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


def available_agents(env: dict) -> list:
    """Harnesses that can be started: the folders in HARNESS_ADDON_DIR with a Containerfile."""
    addon_dir = Path(env["HARNESS_ADDON_DIR"])
    if not addon_dir.is_dir():
        return []
    return sorted(p.name for p in addon_dir.iterdir() if (p / "Containerfile").is_file())


def parse_args(env: dict):
    agents = available_agents(env)
    parser = argparse.ArgumentParser(
        description=(
            "Start the Pi AI agent in a sandboxed container. Run this from the "
            "project directory. By default the container has no internet access "
            "until the egress gateway starts."
        ),
        epilog='To pass options to pi, run it with --exec (e.g. --exec "pi --resume").',
    )
    parser.add_argument(
        "--harness",
        choices=agents,
        help=("agent harness to run (required), one of the folders in "
              "HARNESS_ADDON_DIR (image localhost/<harness>:latest)"),
    )
    parser.add_argument(
        "--bypass-egress",
        dest="bypass_egress",
        action="store_true",
        help=("do not use the egress gateway: plain podman networking, direct "
              "connections, no allowlist. WSL services are reachable only through "
              "host.containers.internal"),
    )
    parser.add_argument(
        "--bypass-sandbox-dir-check",
        dest="bypass_sandbox_dir_check",
        action="store_true",
        help=("allow starting from AGENT_SANDBOX_ROOT or any folder inside it. "
              "Such a folder is mounted read-write in the container, which can expose "
              "the Pi config, auth.json, every project's sessions, .pi and HOME "
              "folders, and the gateway files"),
    )
    parser.add_argument(
        "--ipv6",
        action="store_true",
        help="enable IPv6 in the agent container (routed through the tunnel)",
    )
    parser.add_argument(
        "--admin",
        action="store_true",
        help=("maintenance mode: open a shell with the entries of the Pi config "
              "folder mounted read-write at /opt/pi-agent (models.json, ...). "
              "Extensions and settings.json are in the image: change them on the "
              "host and rebuild. Same network rules as an agent. Sessions and the "
              f"admin's own .pi are in PI_PROJECT_FILES_DIR/{ADMIN_STATE_NAME}; the project's "
              "Pi config is not mounted"),
    )
    parser.add_argument(
        "--base-image",
        dest="base_image",
        action="store_true",
        help=("use the agent's image even if the project has its own "
              "(PROJECT_ADDON_DIR/<project-id>/Containerfile)"),
    )
    parser.add_argument(
        "--exec",
        metavar="COMMAND",
        help=('run COMMAND (one quoted string, run by sh) instead of pi, '
              'e.g. --exec "pi --resume"'),
    )
    args = parser.parse_args()
    if args.harness is None:
        # One example per harness, with the rest of the command as given.
        rest = " ".join(shlex.quote(a) for a in sys.argv[1:])
        examples = "\n".join(f"  {Path(sys.argv[0]).name} --harness {a}{' ' + rest if rest else ''}"
                             for a in agents)
        parser.error("--harness is required: pick the harness to run:\n"
                     + (examples or f"  (no harness in {env['HARNESS_ADDON_DIR']})"))
    if args.harness != "pi":
        # The mounts below (/opt/pi-agent, sessions, trust.json, <project>/.pi)
        # are Pi's. Another harness needs its own layout here first.
        parser.error(f"--harness {args.harness}: the start script only knows how to "
                     "mount Pi's files so far")
    if args.admin and not sys.stdin.isatty():
        parser.error("--admin needs an interactive terminal")
    if args.admin and args.exec:
        parser.error("--admin cannot be used with --exec")
    return args


def read_home_cache(conf: Path, mounted: set) -> list:
    """Entries of PI_DIR/home-cache.conf, checked. A trailing / marks a folder.

    Stops with an error on an entry that would let the agent change what Pi
    loads, on a mounted entry, and on a name that is not a plain file name.
    Only letters, digits and ._+@- are accepted, so the entrypoint can split
    the list on spaces.
    """
    if not conf.is_file():
        return []
    entries = []
    for number, line in enumerate(conf.read_text().splitlines(), 1):
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        name = entry[:-1] if entry.endswith("/") else entry
        where = f"{conf}, line {number}: {entry}"
        if not re.fullmatch(r"[A-Za-z0-9._+@-]+", name) or name in (".", ".."):
            raise RuntimeError(f"{where}: not a plain entry name of {CONTAINER_AGENT_DIR} "
                               "(no / inside, no .., no spaces)")
        if name in HOME_CACHE_FORBIDDEN or name in mounted:
            raise RuntimeError(f"{where}: not allowed in the home cache (it is mounted, "
                               "or it would let the agent change what Pi loads)")
        if name not in (e.rstrip("/") for e in entries):
            entries.append(entry)
    return entries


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


def generate_instance_id(gateway_dir: Path) -> str:
    instances_dir = gateway_dir / "instances"
    for _ in range(20):
        candidate = secrets.token_hex(2)[:3]
        if not (instances_dir / candidate).exists():
            return candidate
    raise RuntimeError("Could not generate a unique instance ID after 20 attempts")


def wg_index(address: str) -> int:
    return int(address.rsplit(".", 1)[-1])


def register_agent(agents_file: Path, instance_id: str, project_id: str,
                   public_key: str, enable_ipv6: bool = False) -> tuple:
    agents = json.loads(agents_file.read_text()) if agents_file.exists() else []

    used_v4 = {a.get("wg_address") for a in agents}
    address = next(
        (f"{WG_SUBNET_PREFIX}{i}" for i in range(2, 255) if f"{WG_SUBNET_PREFIX}{i}" not in used_v4),
        None,
    )
    if address is None:
        raise RuntimeError("No available WireGuard addresses")

    v6_address = None
    if enable_ipv6:
        used_v6 = {a.get("wg6_address") for a in agents}
        v6_address = next(
            (f"{WG6_SUBNET_PREFIX}{i}" for i in range(2, 255) if f"{WG6_SUBNET_PREFIX}{i}" not in used_v6),
            None,
        )
        if v6_address is None:
            raise RuntimeError("No available WireGuard IPv6 addresses")

    entry = {
        "id": instance_id, "project": project_id,
        "wg_address": address, "wg_public_key": public_key,
    }
    if v6_address:
        entry["wg6_address"] = v6_address
    agents.append(entry)
    write_private(agents_file, json.dumps(agents, indent=2) + "\n")
    log(f"Registered instance {instance_id} with WireGuard address {address}" +
        (f" + {v6_address}" if v6_address else ""))
    return address, v6_address


def ensure_agent_network(net_prefix: str, idx: int):
    net_name = f"agent-net-{idx}"
    subnet = f"{net_prefix}.{idx}.0/24"

    check = subprocess.run(
        ["podman", "network", "inspect", net_name,
         "--format", "{{.DNSEnabled}} {{.Internal}}"],
        capture_output=True, text=True,
    )
    if check.returncode == 0:
        if check.stdout.split() != ["false", "true"]:
            raise RuntimeError(
                f"network {net_name} is not locked down (needs --internal and "
                f"--disable-dns). Stop its containers and remove it, then start "
                f"again:\n  podman network rm {net_name}")
        return net_name

    # --internal: no route out of the network. --disable-dns: no podman resolver
    # on the network, so the gateway (through the tunnel) is the agent's only DNS.
    subprocess.run(
        ["podman", "network", "create", "--internal", "--disable-dns",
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


def unregister_agent(agents_file: Path, instance_id: str):
    if not agents_file.exists():
        return
    agents = json.loads(agents_file.read_text())
    before = len(agents)
    agents = [a for a in agents if a.get("id") != instance_id]
    if len(agents) < before:
        write_private(agents_file, json.dumps(agents, indent=2) + "\n")


def prepare_egress(env: dict, instance_id: str, project_id: str,
                   enable_ipv6: bool = False) -> tuple:
    gateway_dir = Path(env["GATEWAY_DIR"])
    singbox_dir = Path(env["SINGBOX_DIR"])
    gateway_image = env["GATEWAY_IMAGE"]
    gateway_container = env.get("GATEWAY_CONTAINER", "egress-gateway")
    listen_port = env.get("WG_LISTEN_PORT", "51820")
    net_prefix = env.get("AGENT_NET_PREFIX", "10.90")
    keys_dir = Path(env["WIREGUARD_DIR"]) / "keys"
    agents_file = gateway_dir / "agents.json"
    instances_dir = gateway_dir / "instances"
    project_allowlist = singbox_dir / "project-allowlist" / project_id

    for directory in (
        singbox_dir / "baseline-allowlist",
        project_allowlist,
        singbox_dir / "runtime",
        gateway_dir / "logs",
        instances_dir,
    ):
        directory.mkdir(parents=True, exist_ok=True)
    keys_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(keys_dir, 0o700)

    for name in ("allowed_domains.conf", "allowed_ips.conf"):
        (project_allowlist / name).touch()

    gateway_pub_file = keys_dir / "gateway.pub"
    if not (gateway_pub_file.is_file() and gateway_pub_file.read_text().strip()):
        raise RuntimeError("egress gateway wireguard key not found. Run build.sh to generate the egress gateway wireguard key")

    instance_dir = instances_dir / instance_id
    instance_dir.mkdir(parents=True, exist_ok=True)

    with locked(gateway_dir / ".agents.lock"):
        private, public = generate_keypair(gateway_image)
        write_private(instance_dir / "wg.key", private + "\n")
        (instance_dir / "wg.pub").write_text(public + "\n")

        address, v6_address = register_agent(
            agents_file, instance_id, project_id, public, enable_ipv6,
        )

    idx = wg_index(address)
    net_name = ensure_agent_network(net_prefix, idx)

    gateway_net_ip = f"{net_prefix}.{idx}.254"
    agent_net_ip = f"{net_prefix}.{idx}.2"

    connect_gateway_to_network(gateway_container, net_name, gateway_net_ip)

    gateway_public = gateway_pub_file.read_text().strip()

    iface_lines = [
        "[Interface]",
        f"PrivateKey = {private}",
        f"Address = {address}/32",
    ]
    if v6_address:
        iface_lines.append(f"Address = {v6_address}/128")
    # The gateway's sing-box answers DNS on its tunnel addresses.
    dns_servers = [env.get("WG_GATEWAY_IP", "10.100.0.1")]
    if v6_address:
        dns_servers.append(env.get("WG6_GATEWAY_IP", "fd10:100::1"))
    iface_lines.append(f"DNS = {', '.join(dns_servers)}")

    allowed_ips = "0.0.0.0/0"
    if v6_address:
        allowed_ips += ", ::/0"

    conf_path = instance_dir / "wg0.conf"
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

    meta = {
        "instance_id": instance_id,
        "project": project_id,
        "wg_address": address,
        "net_name": net_name,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    if v6_address:
        meta["wg6_address"] = v6_address
    (instance_dir / "instance.json").write_text(json.dumps(meta, indent=2) + "\n")

    network_args = [
        "--network", f"{net_name}:ip={agent_net_ip}",
        "--device", "/dev/net/tun",
        "--cap-add", "NET_ADMIN",
        "-v", f"{conf_path}:/etc/wireguard/wg0.conf:ro",
        "-e", "WG_QUICK_USERSPACE_IMPLEMENTATION=boringtun-cli",
    ]

    if not enable_ipv6 and HOST_HAS_IPV6:
        network_args.extend(["--sysctl", "net.ipv6.conf.all.disable_ipv6=1"])

    return network_args, net_name, instance_id


def image_exists(image: str) -> bool:
    return subprocess.run(["podman", "image", "exists", image],
                          capture_output=True).returncode == 0


def select_image(env: dict, args, project_dir: Path) -> str:
    """The image to run. This script never builds: if an image is missing or
    out of date, it stops and prints the command that builds it.

    Without a project layer (or with --admin / --base-image) the image is the
    harness, localhost/<harness>:latest. With PROJECT_ADDON_DIR/<project-id>/
    Containerfile it is the project image, which must be up to date with that
    folder and with the harness image (see helper-scripts/project_image.py).
    """
    harness_image = f"localhost/{args.harness}:latest"
    build_dev = f"{env['IMAGE_BUILD_DIR']}/build-sandbox-image.py"
    project_id = project_image.project_identity(project_dir)[1]
    has_layer = project_image.containerfile(env, project_id).is_file()
    use_layer = has_layer and not (args.admin or args.base_image)

    missing = []
    only_project_missing = False
    if not image_exists(env["AGENT_BASE_IMAGE"]):
        missing.append(f"{env['AGENT_BASE_IMAGE']} (base of every harness)")
    if not image_exists(harness_image):
        missing.append(f"{harness_image} (the {args.harness} harness)")
    image = harness_image
    if use_layer and not missing:
        image = project_image.expected_image(env, args.harness, project_id)
        if not image_exists(image):
            # Any older build of this project means the current one is stale.
            built = subprocess.run(["podman", "image", "ls", "-q",
                                    project_image.repository(args.harness, project_id)],
                                   capture_output=True, text=True).stdout.strip()
            missing.append(f"the project image {image} "
                           + ("(out of date: its Containerfile folder or the harness changed)"
                              if built else "(not built yet)"))
            only_project_missing = True
    if missing:
        command = f"{build_dev} --harness {args.harness}"
        if use_layer:
            command += f" --project {shlex.quote(str(project_dir))}"
        lines = "\n".join(f"  - {m}" for m in missing)
        print(f"[agent] ERROR: cannot start, missing image:\n{lines}\n"
              f"Build it with:\n  {command}", file=sys.stderr, flush=True)
        if only_project_missing:
            print("(or start without the project layer: add --base-image)",
                  file=sys.stderr, flush=True)
        sys.exit(1)
    return image


def cleanup_instance(env: dict, instance_id: str):
    gateway_dir = Path(env["GATEWAY_DIR"])
    agents_file = gateway_dir / "agents.json"
    instance_dir = gateway_dir / "instances" / instance_id
    try:
        with locked(gateway_dir / ".agents.lock"):
            unregister_agent(agents_file, instance_id)
    except Exception:
        pass
    import shutil
    shutil.rmtree(instance_dir, ignore_errors=True)
    log(f"Cleaned up instance {instance_id}")


def inside_sandbox_dir(project_dir: Path, env: dict) -> bool:
    """True if project_dir is AGENT_SANDBOX_ROOT (from paths.env) or inside it."""
    sandbox_root = Path(env["AGENT_SANDBOX_ROOT"]).resolve()
    return project_dir == sandbox_root or sandbox_root in project_dir.parents


def main() -> int:
    env = load_paths_env()
    args = parse_args(env)

    project_dir = Path.cwd().resolve()
    if inside_sandbox_dir(project_dir, env):
        if not args.bypass_sandbox_dir_check:
            print(f"[agent] ERROR: refusing to start from {project_dir}, which is inside "
                  f"the sandbox folder {env['AGENT_SANDBOX_ROOT']}. It would be mounted "
                  "read-write in the container. Start from a project folder outside it, or "
                  "pass --bypass-sandbox-dir-check.", file=sys.stderr, flush=True)
            return 1
        log(f"WARNING: starting from {project_dir}, inside the sandbox folder "
            "(--bypass-sandbox-dir-check)")

    if args.ipv6 and not HOST_HAS_IPV6:
        print("[agent] WARNING: --ipv6 is ignored because IPv6 is not enabled on the host.",
              file=sys.stderr, flush=True)
        args.ipv6 = False

    # Admin manages the agent's config only, so it always uses the harness image.
    image = select_image(env, args, project_dir)
    if not args.bypass_egress and not image_exists(env["GATEWAY_IMAGE"]):
        print(f"[agent] ERROR: cannot start, missing image:\n  - {env['GATEWAY_IMAGE']} "
              f"(the egress gateway)\nBuild it with:\n  {env['IMAGE_BUILD_DIR']}/egress/build.sh\n"
              "(or start without the gateway: add --bypass-egress)", file=sys.stderr, flush=True)
        return 1

    project_name, project_id = project_image.project_identity(project_dir)

    pi_agent_dir = Path(env["PI_AGENT_DIR"])
    agent_sessions = pi_agent_dir / "sessions"
    if agent_sessions.is_dir() and any(agent_sessions.iterdir()):
        # Old layout: every project's sessions inside the config dir, which is
        # mounted into every container. Refuse rather than expose them.
        raise RuntimeError(f"{agent_sessions} is not empty (old layout). Move each "
                           f"sessions/<project-id> to {env['PI_PROJECT_FILES_DIR']}/<project-id>/sessions.")
    # Per-project state, keyed by project id (--admin has its own). Host -> container
    # (P = PI_PROJECT_FILES_DIR):
    #   CONTAINER_HOME_DIR/<id>  HOME                    -> ~ (the host's $HOME path)
    #   P/<id>/sessions          Pi sessions             -> /opt/pi-agent/sessions
    #   P/<id>/trust.json        Pi project trust        -> /opt/pi-agent/trust.json
    #   P/<id>/.pi               project-level Pi config -> ~/<project>/.pi
    #   the project folder                               -> ~/<project> (working dir)
    # HOME is outside PI_DIR because it is not Pi's: every tool in the
    # container (extensions, npm, shells) writes there. It also holds the home
    # cache (~/.cache/pi-agent, see HOME_CACHE_FILE).
    state_name = ADMIN_STATE_NAME if args.admin else project_id
    pi_state_dir = Path(env["PI_PROJECT_FILES_DIR"]) / state_name
    pi_session_dir = pi_state_dir / "sessions"
    project_config_dir = pi_state_dir / ".pi"
    trust_file = pi_state_dir / "trust.json"
    container_home_dir = Path(env["CONTAINER_HOME_DIR"]) / state_name
    host_pi_dir = Path.home() / ".pi" / "agent"

    workspace_name = project_dir.name
    if not workspace_name or workspace_name.startswith("."):
        raise RuntimeError(f"cannot use {project_dir} as a project: its folder name "
                           "would clash with HOME's dot folders")
    workspace = f"{CONTAINER_HOME}/{workspace_name}"

    for d in (pi_session_dir, project_config_dir, container_home_dir):
        d.mkdir(parents=True, exist_ok=True)
    if not trust_file.exists():
        write_private(trust_file, "{}\n")
    for name in ("settings.json", "models.json", "auth.json"):
        copy_if_missing(host_pi_dir / name, pi_agent_dir / name)
        if not (pi_agent_dir / name).exists():
            write_private(pi_agent_dir / name, "{}\n")
    # settings.json is in the image (the build merges the host's into it), so
    # the host's "packages" would never be used. Extensions are installed by
    # the Containerfiles.
    settings_file = pi_agent_dir / "settings.json"
    try:
        has_packages = "packages" in json.loads(settings_file.read_text())
    except ValueError as exc:
        raise RuntimeError(f"{settings_file} is not valid JSON: {exc}")
    if has_packages:
        raise RuntimeError(f"{settings_file} has \"packages\", which is ignored: extensions are "
                           "installed by the Containerfiles (RUN pi install ...). Move them to "
                           f"{env['HARNESS_ADDON_DIR']}/{args.harness}/Containerfile, remove "
                           "\"packages\" and rebuild.")
    # The project's mount point in HOME must exist, or podman creates it owned
    # by a container UID the user cannot remove. Create it as the user. The
    # mounts on /opt/pi-agent need nothing on the host: their mount points are
    # in the container's own layer.
    (container_home_dir / workspace_name).mkdir(exist_ok=True)
    # Entries of the global config mounted read-only at /opt/pi-agent/<entry>
    # (read-write for --admin).
    global_entries = sorted(p.name for p in pi_agent_dir.iterdir()
                            if p.name not in AGENT_DIR_NOT_READ_ONLY)
    mounted = set(global_entries) | {"auth.json", "sessions", "trust.json"}
    # Home cache: folders (and the parent folder, for file entries) are created
    # here as the user; a folder created by root in the container would not be
    # the user's. A file entry is created by the first write through its link.
    home_cache = read_home_cache(Path(env["PI_DIR"]) / HOME_CACHE_FILE, mounted)
    if home_cache:
        cache_dir = container_home_dir / HOME_CACHE_DIR
        cache_dir.mkdir(parents=True, exist_ok=True)
        for entry in home_cache:
            path = cache_dir / entry.rstrip("/")
            if entry.endswith("/"):
                if path.exists() and not path.is_dir():
                    raise RuntimeError(f"{path} is a file, but {HOME_CACHE_FILE} lists "
                                       f"{entry} as a folder. Move it away and start again.")
                path.mkdir(exist_ok=True)
            elif path.is_dir():
                raise RuntimeError(f"{path} is a folder, but {HOME_CACHE_FILE} lists {entry} "
                                   f"as a file. Add a / to the entry, or move the folder away.")

    instance_id = None
    if args.admin:
        run_command = ["bash"]
    elif args.exec:
        run_command = ["sh", "-c", args.exec]
    else:
        run_command = ["pi"]
    entrypoint = ENTRYPOINT
    if args.bypass_egress:
        network_args = ["--network", "pasta:--no-map-gw"]
        log("Network: direct (bypassing the egress gateway and its network rules)")
    else:
        instance_id = generate_instance_id(Path(env["GATEWAY_DIR"]))
        network_args, net_name, instance_id = prepare_egress(
            env, instance_id, project_id, enable_ipv6=args.ipv6,
        )
        entrypoint = "agent-wg-up || exit $?\n" + entrypoint
        mode = f"managed (isolated net {net_name}, routed through the egress gateway with network rules)"
        if args.ipv6:
            mode += " [IPv6 enabled]"
        log(f"Network: {mode}")

    # Same naming in both modes: with --bypass-egress there is no gateway
    # instance, so use a random suffix of the same form. Several containers of
    # one project can then run at the same time in either mode.
    container = f"{project_name}-{args.harness}-{instance_id or secrets.token_hex(2)[:3]}"
    log(f"Starting container  : {container}")
    log(f"Image               : {image}")
    log(f"Container HOME      : {container_home_dir} (at {CONTAINER_HOME})")
    log(f"Project             : {project_dir} (at {workspace})")
    log(f"Sessions            : {pi_session_dir}")
    if home_cache:
        log(f"Home cache ({CONTAINER_AGENT_DIR} entries kept): {' '.join(home_cache)} "
            f"in {container_home_dir / HOME_CACHE_DIR}")

    cidfile_path = None
    if instance_id:
        cidfile_path = Path(env["GATEWAY_DIR"]) / "instances" / instance_id / "cidfile"

    # Each container sees only its own state (HOME, sessions, trust, .pi).
    # PI_PROJECT_FILES_DIR and CONTAINER_HOME_DIR, which hold every project's,
    # are never mounted.
    # /opt/pi-agent itself is the image's (extensions in npm/ and git/,
    # settings.json), so it is never mounted as a whole; that would hide them.
    # Single entries are mounted on top of it instead: every top-level entry of
    # the global config dir except AGENT_DIR_NOT_READ_ONLY, read-only, so the
    # agent cannot change models, skills, prompts and so on. --admin gets them
    # read-write, to edit them; it cannot change the image's extensions or
    # settings.json either (rebuild for those).
    global_mode = "rw" if args.admin else "ro"
    mount_args = [
        "-v", f"{container_home_dir}:{CONTAINER_HOME}:rw",
        *[arg for name in global_entries
          for arg in ("-v", f"{pi_agent_dir / name}:{CONTAINER_AGENT_DIR}/{name}:{global_mode}")],
        "-v", f"{pi_agent_dir / 'auth.json'}:{CONTAINER_AGENT_DIR}/auth.json:rw",
    ]
    # Sessions and project trust are per project and persist on the host, so
    # every container of the project shares them and no other project sees them.
    # trust.json is a single-file mount; Pi rewrites it in place, so this works.
    mount_args += [
        "-v", f"{pi_session_dir}:{CONTAINER_AGENT_DIR}/sessions:rw",
        "-v", f"{trust_file}:{CONTAINER_AGENT_DIR}/trust.json:rw",
        "-v", f"{project_dir}:{workspace}:rw",
        # Project-level Pi config, read-write: changes (pi config, settings,
        # packages) persist in the sandbox. An agent gets its project's; --admin
        # gets its own, so admin never changes a project's config.
        "-v", f"{project_config_dir}:{workspace}/.pi:rw",
    ]

    # The .pi mount needs that folder in the project. If the project has its own
    # .pi (e.g. from running Pi on the host), it is hidden under the mount and
    # left unchanged. If it is missing, podman would create it owned by a
    # container UID the user cannot remove, so create it here as the user and
    # remove it again after the run.
    mount_point = project_dir / ".pi"
    created_mount_point = not mount_point.exists()
    if created_mount_point:
        mount_point.mkdir()
    else:
        log(f"NOTE: the project's own {mount_point} is hidden; the container sees "
            f"{project_config_dir} at {workspace}/.pi")

    command = [
        "podman", "run", "--rm",
        # stdin reaches the container only from a terminal, never from a pipe.
        *(["-i", "-t"] if sys.stdin.isatty() else []),
        "--name", container,
        *(["--cidfile", str(cidfile_path)] if cidfile_path else []),
        "--userns=keep-id",
        "--user", "0",
        "--tz=local",
        *([] if args.bypass_egress else ["--no-hosts"]),
        *network_args,
        *mount_args,
        # The host user's name and HOME in the container's /etc/passwd
        # (podman fills in $USERNAME, $UID and $GID with keep-id).
        "--passwd-entry", f"$USERNAME:*:$UID:$GID::{CONTAINER_HOME}:/bin/bash",
        "-e", f"HOME={CONTAINER_HOME}",
        "-e", f"USER={os.environ.get('USER', '')}",
        "-e", f"PATH={CONTAINER_PATH}",
        "-e", f"HOST_UID={os.getuid()}",
        "-e", f"HOST_GID={os.getgid()}",
        # For the entrypoint: the home cache entries to link, and the mounted
        # entries to leave out of the exit report.
        "-e", f"{HOME_CACHE_ENV}={' '.join(home_cache)}",
        "-e", f"{MOUNTS_ENV}={' '.join(sorted(mounted))}",
        "--workdir", workspace,
        "--entrypoint", "/bin/sh",
        image,
        "-c", entrypoint,
        "--", *run_command,
    ]

    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        return subprocess.run(command).returncode
    finally:
        signal.signal(signal.SIGINT, previous)
        if created_mount_point:
            try:
                mount_point.rmdir()  # only if still empty
            except OSError:
                log(f"WARNING: {mount_point} is not empty, left in place")
        if instance_id:
            cleanup_instance(env, instance_id)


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
