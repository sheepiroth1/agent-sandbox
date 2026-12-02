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
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
# Project image naming, shared with image-build/build_sandbox_image.py. This script
# only uses it to find the image; it never builds.
sys.path.insert(0, str(SCRIPT_DIR / "helper-scripts"))
sys.dont_write_bytecode = True  # no __pycache__ in helper-scripts/
import project_image  # noqa: E402
WG_SUBNET_PREFIX = "10.100.0."
WG6_SUBNET_PREFIX = "fd10:100::"
HOST_HAS_IPV6 = Path("/proc/sys/net/ipv6").is_dir()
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
# Top-level entries of <harness>/agent/ that are not mounted read-only at
# /opt/pi-agent/<entry>. Every other entry (models.json, APPEND_SYSTEM.md,
# web-search.json, skills, prompts, ...) is.
#   settings.json, npm, git: come from the image
#   auth.json:  mounted read-write (OAuth refresh)
#   sessions, trust.json: per project, from <project-mounts>/<id>/<harness>/ (read-write)
#   tmp, bin, models-store.json: Pi writes them at run time, in the image's folder
AGENT_DIR_NOT_READ_ONLY = {"settings.json", "npm", "git", "auth.json", "sessions",
                           "trust.json", "tmp", "bin", "models-store.json"}
# Persist: <store-name> <container-path> entries that the entrypoint symlinks
# from the container path to /harness-store/<store-name> (a read-write mount of
# the per-project harness dir), so Pi's writes under /opt/pi-agent/<entry> persist
# on the host per project without making the config dir writable. PERSIST_FILE is
# the harness-level default list (in <harness>/); a per-project override lives at
# <project-mounts>/<id>/<harness>/persist.conf. The two are merged; a conflict
# errors. The merged list goes to the entrypoint in PERSIST_ENV as name=path pairs.
PERSIST_FILE = "persist.conf"
HARNESS_STORE = "/harness-store"
PERSIST_ENV = "PI_PERSIST"
# Never allowed to be persisted: they would let the agent change what Pi loads.
# Checked against the container-path's final component. The mounted entries are
# refused too (checked at start).
PERSIST_FORBIDDEN = {"npm", "git", "settings.json", "extensions", "skills", "prompts",
                     "themes", "auth.json", "models.json", "APPEND_SYSTEM.md",
                     "web-search.json", "sessions", "trust.json", ".built"}
# Names of the entries mounted on /opt/pi-agent, for the exit report.
MOUNTS_ENV = "PI_AGENT_MOUNTS"

# Run by /bin/sh as root, the command in "$@". Creates the persist links,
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
names=""
set -f
for e in ${{{PERSIST_ENV}}}; do
  name=${{e%%=*}}
  path=${{e#*=}}
  names="$names $name"
  rm -rf "$path" && ln -s "{HARNESS_STORE}/$name" "$path" || exit 1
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
    case " $names " in
      *" $n "*|*" $n/ "*)
        report="$report$nl          $n   (listed in persist.conf, but saved by rename over its link: not kept; keep its folder instead)"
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
    echo "        To keep them for the next starts of this project, add them to pi/{PERSIST_FILE}." >&2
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
    """Harnesses that can be started: the folders in HARNESS_LAYER_DIR with a Containerfile."""
    layer_dir = Path(env["HARNESS_LAYER_DIR"])
    if not layer_dir.is_dir():
        return []
    return sorted(p.name for p in layer_dir.iterdir() if (p / "Containerfile").is_file())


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
              "HARNESS_LAYER_DIR (image localhost/<harness>:latest)"),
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
        "--base-image",
        dest="base_image",
        action="store_true",
        help=("use the agent's image even if the project has its own "
              "(PROJECT_LAYER_DIR/<project-id>/Containerfile)"),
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
                     + (examples or f"  (no harness in {env['HARNESS_LAYER_DIR']})"))
    return args


def read_persist(harness_conf: Path, project_conf: Path, mounted: set) -> list:
    """Read and merge the harness-level and per-project persist.conf files.

    Each non-comment, non-blank line is: <store-name> <container-path>
    (whitespace-separated). store-name is the entry under /harness-store/ (and
    under the per-project harness dir on the host); container-path is the
    absolute path in the container to replace with a symlink to it.

    Both files are optional. They are merged by store-name. A conflict — the
    same store-name with a different container-path, or the same container-path
    with a different store-name — is a hard error naming the key and both files.

    An entry whose container-path's final component is in PERSIST_FORBIDDEN, or
    already directly mounted, is refused (it would let the agent change what Pi
    loads, or clash with a mount). Returns a list of (store-name, container-path).
    """
    merged = {}       # store-name -> (container-path, source Path)
    by_path = {}      # container-path -> (store-name, source Path)
    for conf in (harness_conf, project_conf):
        if not conf.is_file():
            continue
        for number, line in enumerate(conf.read_text().splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) != 2:
                raise RuntimeError(f"{conf}:{number}: malformed line (expected "
                                   f"'<store-name> <container-path>'): {line!r}")
            name, path = parts
            where = f"{conf}:{number}"
            is_folder = name.endswith("/") or path.endswith("/")
            name = name.rstrip("/")
            path = path.rstrip("/")
            if not re.fullmatch(r"[A-Za-z0-9._+@-]+", name) or name in (".", ".."):
                raise RuntimeError(f"{where}: invalid store-name {name!r}")
            if not path.startswith("/") or any(c.isspace() for c in path):
                raise RuntimeError(f"{where}: container-path must be absolute, no spaces: {path!r}")
            base = path.rsplit("/", 1)[-1]
            if base in PERSIST_FORBIDDEN:
                raise RuntimeError(f"{where}: {base!r} is not allowed to be persisted "
                                   "(it would let the agent change what Pi loads)")
            if base in mounted:
                raise RuntimeError(f"{where}: {base!r} is already mounted; cannot also persist it")
            if name in merged and merged[name][0] != path:
                raise RuntimeError(f'persist store-name "{name}" conflicts: '
                                   f"{path} ({where}) vs {merged[name][0]} ({merged[name][1]})")
            if path in by_path and by_path[path][0] != name:
                raise RuntimeError(f'persist container-path "{path}" conflicts: '
                                   f"{name} ({where}) vs {by_path[path][0]} ({by_path[path][1]})")
            merged[name] = (path, conf, is_folder)
            by_path[path] = (name, conf)
    return [(name, path, is_folder) for name, (path, _, is_folder) in merged.items()]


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
         "--entrypoint", "/opt/gateway/scripts/wg_keygen.sh", gateway_image],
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
    network_rules_dir = Path(env["NETWORK_RULES_DIR"])
    gateway_image = env["GATEWAY_IMAGE"]
    gateway_container = env.get("GATEWAY_CONTAINER", "egress-gateway")
    listen_port = env.get("WG_LISTEN_PORT", "51820")
    net_prefix = env.get("AGENT_NET_PREFIX", "10.90")
    keys_dir = Path(env["WIREGUARD_DIR"]) / "keys"
    agents_file = gateway_dir / "agents.json"
    instances_dir = gateway_dir / "instances"
    project_allowlist = network_rules_dir / "project_rules" / project_id

    for directory in (
        network_rules_dir / "global_rules",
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

    Without a project layer (or with --base-image) the image is the
    harness, localhost/<harness>:latest. With PROJECT_LAYER_DIR/<project-id>/
    Containerfile it is the project image, which must be up to date with that
    folder and with the harness image (see helper-scripts/project_image.py).
    """
    harness_image = f"localhost/{args.harness}:latest"
    build_dev = f"{env['IMAGE_BUILD_DIR']}/build_sandbox_image.py"
    project_id = project_image.project_identity(project_dir)[1]
    has_layer = project_image.containerfile(env, project_id).is_file()
    use_layer = has_layer and not args.base_image

    missing = []
    only_project_missing = False
    if not image_exists(env["SANDBOX_BASE_IMAGE"]):
        missing.append(f"{env['SANDBOX_BASE_IMAGE']} (base of every harness)")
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


def _parse_dotenv(path: Path) -> dict:
    """Strict dotenv parser -> {KEY: VALUE}.

    Blank lines and lines starting with '#' are skipped. An optional leading
    'export ' is accepted. Values may be bare or wrapped in one layer of
    matching single/double quotes (no escape expansion, no shell variable
    expansion, no inline comments). Lines without '=' raise RuntimeError naming
    file:line. Key names are not pattern-checked: any non-empty string left of
    '=' is accepted (including hyphens, dots, etc.). Newlines never appear in
    values (each line is one entry)."""
    result = {}
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            raise RuntimeError(f"{path}:{lineno}: malformed line (expected KEY=VALUE): {raw!r}")
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        result[key] = value
    return result


def load_secrets(env: dict, args, project_dir: Path):
    """Merge harness-level and project-level secrets.env into a podman env-file.

    Harness file : <harness>/secrets.env        (harness-level, shared by all projects)
    Project file : <project>/secrets.env         (optional, project-specific)
    Both optional; a missing file is silently skipped.

    A key present in BOTH files is a hard error (names the key and both paths)
    so one file can never silently shadow the other.

    "Required" keys are the uncommented KEY= lines of the committed
    <harness>/secrets.env.example. Any required key that is unset (absent or
    empty) after the merge produces a WARNING pointing the user at the
    harness-level file; it does NOT block startup. The harness fails on its own
    at runtime if the key is actually needed.

    Returns the Path to a 0600 tempfile (outside the repo) holding the merged
    KEY=VALUE lines, or None if there are no secrets. The caller must unlink it.
    Secret values are never logged: only key names and file paths appear in
    messages.

    Today only the pi harness is wired up; the path is harness-parameterized so
    a second harness following the same layout works without changes."""
    # Harness-level runtime config dir (<AGENT_SANDBOX_ROOT>/<harness>/). Not
    # HARNESS_LAYER_DIR, which is build-only (the layered image build:
    # sandbox-base -> harness -> project).
    harness_dir = Path(env["AGENT_SANDBOX_ROOT"]) / args.harness
    harness_file = harness_dir / "secrets.env"
    project_file = project_dir / "secrets.env"
    example_file = harness_dir / "secrets.env.example"

    merged = {}
    sources = {}

    for path in (harness_file, project_file):
        if not path.is_file():
            continue
        for key, value in _parse_dotenv(path).items():
            if key in merged:
                raise RuntimeError(
                    f'secret "{key}" is defined in both {sources[key]} and '
                    f"{path}; resolve the duplicate.")
            merged[key] = value
            sources[key] = path

    if merged:
        # Log the env-var names being passed to the container (values are never
        # logged). Grouped by source file so it is clear where each came from.
        by_source: dict[Path, list[str]] = {}
        for key, src in sources.items():
            by_source.setdefault(src, []).append(key)
        parts = []
        for src in (harness_file, project_file):
            keys = by_source.get(src)
            if keys:
                parts.append(f"{src}({', '.join(sorted(keys))})")
        log("Secrets env vars: " + "; ".join(parts))

    if example_file.is_file():
        for key in _parse_dotenv(example_file):
            if not merged.get(key):
                log(f'WARNING: secret "{key}" is unset. Add API keys to the '
                    f"harness-level file: {harness_file}\n"
                    f"  (template: {example_file})")

    if not merged:
        return None

    fd, tmp = tempfile.mkstemp(prefix="agent-secrets-", suffix=".env")
    os.chmod(tmp, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        # podman --env-file is literal KEY=VALUE per line; no quoting applied.
        for key in sorted(merged):
            fh.write(f"{key}={merged[key]}\n")
    return Path(tmp)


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

    # Harness runtime config dir, selected by --harness: <AGENT_SANDBOX_ROOT>/<harness>/.
    # Holds agent/ (global config) and persist.conf (harness-level persist list).
    # Today only the pi harness is wired up (its agent contract: /opt/pi-agent, the
    # `pi` command, the entrypoint); the path is harness-parameterized so a second
    # harness that follows the same layout works without changing this resolution.
    h_dir = Path(env["AGENT_SANDBOX_ROOT"]) / args.harness
    project_mounts = Path(env["PROJECT_MOUNTS_DIR"]) / project_id
    home_dir = project_mounts / "home"
    harness_proj_dir = project_mounts / args.harness

    pi_agent_dir = h_dir / "agent"
    agent_sessions = pi_agent_dir / "sessions"
    if agent_sessions.is_dir() and any(agent_sessions.iterdir()):
        # Old layout: every project's sessions inside the config dir, which is
        # mounted into every container. Refuse rather than expose them.
        raise RuntimeError(f"{agent_sessions} is not empty (old layout). Move each "
                           f"sessions/<project-id> to {harness_proj_dir}/sessions.")
    # Per-project state, keyed by project id. Host -> container
    # (PM = <project-mounts>/<id>):
    #   PM/home                  HOME                    -> ~ (the host's $HOME path)
    #   PM/<harness>/sessions    Pi sessions             -> /opt/pi-agent/sessions
    #   PM/<harness>/trust.json  Pi project trust        -> /opt/pi-agent/trust.json
    #   PM/<harness>/.pi         project-level Pi config -> ~/<project>/.pi
    #   the project folder                               -> ~/<project> (working dir)
    # home/ is shared across harnesses (a harness may install tools there the
    # user continues with in another). It is outside <harness>/ because it is
    # not Pi's: every tool in the container writes there.
    pi_session_dir = harness_proj_dir / "sessions"
    project_config_dir = harness_proj_dir / ".pi"
    trust_file = harness_proj_dir / "trust.json"
    container_home_dir = home_dir
    host_pi_dir = Path.home() / ".pi" / "agent"

    workspace_name = project_dir.name
    if not workspace_name or workspace_name.startswith("."):
        raise RuntimeError(f"cannot use {project_dir} as a project: its folder name "
                           "would clash with HOME's dot folders")
    workspace = f"{CONTAINER_HOME}/{workspace_name}"

    for d in (home_dir, harness_proj_dir, pi_session_dir, project_config_dir):
        d.mkdir(parents=True, exist_ok=True)
    if not trust_file.exists():
        write_private(trust_file, "{}\n")
    for name in ("settings.json", "models.json", "auth.json"):
        copy_if_missing(host_pi_dir / name, pi_agent_dir / name)
        if not (pi_agent_dir / name).exists():
            write_private(pi_agent_dir / name, "{}\n")
    # settings.json is in the image (the build merges the host's into it), so
    # the host's "packages" would never be used. Extensions are installed by
    # the Containerfiles. Warn (don't fail) if the host left "packages" in.
    settings_file = pi_agent_dir / "settings.json"
    try:
        has_packages = "packages" in json.loads(settings_file.read_text())
    except ValueError as exc:
        raise RuntimeError(f"{settings_file} is not valid JSON: {exc}")
    if has_packages:
        log(f"NOTE: {settings_file} has \"packages\", which is ignored. Specify packages to "
            f"install in the Containerfile ({env['HARNESS_LAYER_DIR']}/{args.harness}/Containerfile, "
            "RUN pi install ...) instead.")
    # The project's mount point in HOME must exist, or podman creates it owned
    # by a container UID the user cannot remove. Create it as the user. The
    # mounts on /opt/pi-agent need nothing on the host: their mount points are
    # in the container's own layer.
    (container_home_dir / workspace_name).mkdir(exist_ok=True)
    # Entries of the global config mounted read-only at /opt/pi-agent/<entry>.
    global_entries = sorted(p.name for p in pi_agent_dir.iterdir()
                            if p.name not in AGENT_DIR_NOT_READ_ONLY)
    mounted = set(global_entries) | {"auth.json", "sessions", "trust.json"}
    # Persist: merge the harness-level and per-project persist.conf (conflicts
    # error), and materialize folder entries in the per-project harness dir
    # (mounted at /harness-store) as the user — a folder created by root in the
    # container would not be the user's. A file entry is created by the first
    # write through its link.
    persist = read_persist(h_dir / PERSIST_FILE, harness_proj_dir / PERSIST_FILE, mounted)
    for name, _path, is_folder in persist:
        store_path = harness_proj_dir / name
        if is_folder:
            if store_path.exists() and not store_path.is_dir():
                raise RuntimeError(f"{store_path} is a file, but {PERSIST_FILE} lists "
                                   f"{name} as a folder. Move it away and start again.")
            store_path.mkdir(exist_ok=True)
        elif store_path.is_dir():
            raise RuntimeError(f"{store_path} is a folder, but {PERSIST_FILE} lists {name} "
                               f"as a file. Add a / to the entry, or move the folder away.")

    instance_id = None
    if args.exec:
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
        entrypoint = "agent_wg_up || exit $?\n" + entrypoint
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
    if persist:
        log(f"Persist ({CONTAINER_AGENT_DIR} entries kept): "
            f"{', '.join(name for name, _, _ in persist)} in {harness_proj_dir} (at {HARNESS_STORE})")

    cidfile_path = None
    if instance_id:
        cidfile_path = Path(env["GATEWAY_DIR"]) / "instances" / instance_id / "cidfile"

    # Each container sees only its own state (HOME, sessions, trust, .pi).
    # project-mounts/<id>/ is never mounted as a whole; only its home/ and
    # <harness>/ subfolders are.
    # /opt/pi-agent itself is the image's (extensions in npm/ and git/,
    # settings.json), so it is never mounted as a whole; that would hide them.
    # Single entries are mounted on top of it instead: every top-level entry of
    # the global config dir except AGENT_DIR_NOT_READ_ONLY, read-only, so the
    # agent cannot change models, skills, prompts and so on. The image's
    # extensions and settings.json cannot be changed at run time either (rebuild
    # for those).
    global_mode = "ro"
    mount_args = [
        "-v", f"{container_home_dir}:{CONTAINER_HOME}:rw",
        "-v", f"{harness_proj_dir}:{HARNESS_STORE}:rw",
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
        # packages) persist in the sandbox, never in the project folder.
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

    # Harness-level and project-level secrets (secrets.env) are merged into a
    # 0600 tempfile outside the repo and passed via --env-file so values never
    # appear on argv. Missing files are fine; a duplicate key across the two is
    # a hard error (raised above); an unset "required" key only warns.
    secrets_env_file = load_secrets(env, args, project_dir)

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
        *(["--env-file", str(secrets_env_file)] if secrets_env_file else []),
        # The host user's name and HOME in the container's /etc/passwd
        # (podman fills in $USERNAME, $UID and $GID with keep-id).
        "--passwd-entry", f"$USERNAME:*:$UID:$GID::{CONTAINER_HOME}:/bin/bash",
        "-e", f"HOME={CONTAINER_HOME}",
        "-e", f"USER={os.environ.get('USER', '')}",
        "-e", f"PATH={CONTAINER_PATH}",
        "-e", f"HOST_UID={os.getuid()}",
        "-e", f"HOST_GID={os.getgid()}",
        # For the entrypoint: the persist entries to link (name=path pairs), and
        # the mounted entry names to leave out of the exit report.
        "-e", f"{PERSIST_ENV}={' '.join(f'{name}={path}' for name, path, _ in persist)}",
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
        if secrets_env_file:
            try:
                secrets_env_file.unlink()
            except OSError:
                pass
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
