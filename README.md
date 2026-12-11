# Agent Sandbox

This stack runs AI coding harnesses (pi, Claude Code, Codex) in sandboxed containers. An egress gateway controls all network traffic.

By default, the sandbox container has no internet access. The egress gateway must run to give the sandbox filtered network connectivity. You set the rules with allowlist files.

## Prerequisites

You must install these on the host:

- WSL2 (Ubuntu)
- Podman (rootless)
- Python 3.11 or later with the `venv` module (`python3-venv`), only for the TUI (see "Start the TUI")

The containers include all other dependencies. No other software is necessary on the host.

Both the sandboxes and the gateway run rootless under the same user. No sudo is required at any step.

## Build

| Script | Builds |
|---|---|
| `image_build/boringtun_cli/build.sh` | `image_build/packages/boringtun-cli` |
| `image_build/egress/build.sh` | the gateway image and its WireGuard key |
| `image_build/build_sandbox_image.py` | the sandbox images: `sandbox-base`, a harness, a project |

`build_sandbox_image.py` options (`--help` lists the choices, taken from the folders in `image_build/harness_layer/` and `image_build/project_layer/`):

| Command | Builds |
|---|---|
| `build_sandbox_image.py --sandbox-base` | `localhost/sandbox-base` |
| `build_sandbox_image.py --harness pi` | `sandbox-base`, then `localhost/pi` on it |
| `build_sandbox_image.py --harness pi --project <project-id or folder>` | `sandbox-base`, `localhost/pi`, then the project's image on it |
| add `--rebuild` to any of these | every image the command builds, without the build cache, so `apt-get` installs current package versions |

The script builds the highest layer you name and every layer below it, from the bottom up. Layers that did not change come from podman's build cache, so this is quick. There is only one `sandbox-base`, so `--harness` builds it without being asked. There are several harnesses, so `--project` needs `--harness` to say which one; there is no default, and `--project` alone stops with an error.

For a first setup, follow the steps below in order.

### Step 1: Build boringtun

boringtun is a userspace WireGuard client. Both the sandbox and gateway containers use it to create a network tunnel.

```bash
~/agent-sandbox/image_build/boringtun_cli/build.sh
```

This command compiles boringtun from source. It puts the binary at `image_build/packages/boringtun-cli`.

### Step 2: Build the sandbox images

The sandbox images are built in layers:

| Image | Folder | Contents |
|---|---|---|
| `localhost/sandbox-base` | `image_build/sandbox_base/` | Debian slim, the network tools (boringtun, WireGuard tools, `sandbox_wg_up`) and the entrypoint with its startup scripts (see "Startup scripts"). Shared by every harness. |
| `localhost/<harness>` | `image_build/harness_layer/<harness>/` | One per harness, `FROM localhost/sandbox-base`. `pi/` adds Node, pi, the development tools and the pi extensions (in `/opt/pi`). |
| `localhost/<harness>/<project>-<3 hex>` | `image_build/project_layer/<project-id>/` | Optional, per project. Built with `build_sandbox_image.py --harness <harness> --project <project>` (see "How to add system packages to one project"). |

```bash
~/agent-sandbox/image_build/build_sandbox_image.py --harness pi
```

This builds `sandbox-base` and then `localhost/pi`. After you change `sandbox-base`, run it again for each harness.

### Step 3: Get the sing-box package

Download the sing-box `.deb` package for linux-amd64. Put it at:

```
image_build/packages/sing-box_1.14.4_linux_amd64.deb
```

### Step 4: Build the gateway image

```bash
~/agent-sandbox/image_build/egress/build.sh
```

This script also creates the gateway WireGuard key. It writes the key to `egress/wireguard/keys/` (`gateway.key` and `gateway.pub`). The key is not stored in the image.

If the key already exists, the script reuses it. The gateway keeps the same key when you rebuild the image.

To generate a new gateway key, delete the old key. Then run `egress/build.sh` again.

```bash
rm ~/agent-sandbox/egress/wireguard/keys/gateway.key ~/agent-sandbox/egress/wireguard/keys/gateway.pub
~/agent-sandbox/image_build/egress/build.sh
```

WARNING: A new gateway key breaks the WireGuard connection of sandbox containers that are running. Restart the gateway. Then restart each sandbox so that it gets the new key.

## How to start

You can start the gateway and the sandbox in any order. The gateway can run before any sandbox is registered. Sandboxes connect to it when they start.

### Start the gateway

Run the gateway script.

```bash
~/agent-sandbox/egress/gateway/start_gateway.py
```

The script reads `paths.env` itself. You do not need to source it first.

The gateway starts and waits for sandboxes to connect.

### Start a sandbox

Open another terminal. Go to your project directory. Run the start script.

```bash
cd ~/myproject
~/agent-sandbox/agent_sandbox_start.py --harness pi
```

The script creates an isolated network for this sandbox (`sandbox-net-<sandbox-id>`), connects the gateway to it, and registers the WireGuard peer. The sandbox connects to the gateway through the tunnel and gains filtered network access. When the sandbox exits, the script removes its network and registration.

Each sandbox runs on its own isolated network. The gateway joins all sandbox networks. Sandboxes cannot reach each other.

### Harnesses: pi, Claude Code, Codex

`--harness` selects the harness. Each harness is a folder in `image_build/harness_layer/` with a Containerfile; build its image first (`build_sandbox_image.py --harness <name>`).

| Harness | Command | Config folder in the sandbox | Env var (set in the image) | Global config | Login |
|---|---|---|---|---|---|
| `pi` | `pi` (pi coding agent) | `/opt/pi` | `PI_CODING_AGENT_DIR` | `pi/config/` | per project: `/login` in the sandbox |
| `claude` | `claude` (Claude Code) | `/opt/claude` | `CLAUDE_CONFIG_DIR` | `claude/config/` | per project: `/login` in the sandbox, or `ANTHROPIC_API_KEY` in `claude/secrets.env` |
| `codex` | `codex` (OpenAI Codex) | `/opt/codex` | `CODEX_HOME` | `codex/config/` | per project: `codex login --device-auth` in the sandbox, or `OPENAI_API_KEY` in `codex/secrets.env` |

- The project is at `/work/<project folder name>` (the working folder). HOME is the project's own folder `project_mounts/<project-id>/home/`, shared by all harnesses. The config folder is not in HOME.
- Global config for every project goes in `<harness>/config/` (for example `claude/config/settings.json` or `CLAUDE.md`, `codex/config/config.toml` or `AGENTS.md`). The sandbox never changes it.
- The config folder is the global config with the project's own layer on top. What the harness or you change in it (login, sessions, `claude mcp add`, `codex mcp add`, `pi install`, settings) is kept in `project_mounts/<project-id>/<harness>/config/` and applies only to that project. See "Per-project config changes".
- Project config is the project's own `.pi`, `.claude` or `.codex` in the project folder, used as it is. The harness merges the global and the project config itself.
- The global allowlist already allows their APIs (`api.anthropic.com`, `*.openai.com`).

#### How to add a harness

Add a folder `image_build/harness_layer/<name>/` with a Containerfile and an empty `startup_scripts.d/root/` and `startup_scripts.d/user/` (each with a `.gitkeep`). Nothing else names a harness. The Containerfile is a plain one:

```dockerfile
FROM localhost/sandbox-base:latest

# Install the harness (and what it needs, e.g. Node).
RUN npm install -g <package>

# Its config folder: /opt/<name>, set with the harness's own env var.
ENV <NAME>_CONFIG_DIR=/opt/<name>

# This layer's startup scripts (100-199), checked.
COPY --chmod=755 startup_scripts.d/ /etc/sandbox/startup_scripts.d/
RUN sandbox-startup-check harness

CMD ["<name>"]
```

- The config folder is always `/opt/<name>`, where `<name>` is the folder name. The start script mounts it as an overlay (see "What a sandbox container can write").
- `CMD` is the command the sandbox runs. `--exec` replaces it.
- If the image puts files in `/opt/<name>` (like pi's extensions), they become the bottom of the config folder, under the global config.

### How to pass arguments to the harness

Use the `--exec` option. Put the full command in quotes, starting with the harness's command.

```bash
~/agent-sandbox/agent_sandbox_start.py --harness pi --exec "pi --resume"
~/agent-sandbox/agent_sandbox_start.py --harness pi --exec "pi -p 'explain this project'"
~/agent-sandbox/agent_sandbox_start.py --harness claude --exec "claude --continue"
```

`--exec` can also run other commands in the sandbox container, for example the network tests. The command has the same limits as the harness: the same network rules, the same mounts and the same startup scripts. Each command uses the sessions of the project, because `/opt/<harness>` is the project's config folder.

### Start the TUI

The TUI (terminal user interface) is the `agent-sandbox` command. Use it to manage the sandboxes, the network rules, the images and the gateway. The TUI runs on the host, not in a container. It uses the scripts in this folder and adds no new operations.

The TUI shows the keys for each screen at the bottom. Press `?` to show all the keys.

#### Install the TUI (one time)

You must have Python 3.11 or later with the `venv` module (`python3-venv` on Ubuntu).

1. Create the Python environment:

   ```bash
   python3 -m venv ~/agent-sandbox/tui-python/.venv
   ```

2. Install the TUI into this environment:

   ```bash
   ~/agent-sandbox/tui-python/.venv/bin/pip install -e ~/agent-sandbox/tui-python
   ```

This installs the TUI in editable mode (`-e`). A change to the TUI code applies at the next start. You do not have to install the TUI again.

#### Start and stop the TUI

To start the TUI, run this command from any folder:

```bash
~/agent-sandbox/agent-sandbox
```

To stop the TUI, press `ctrl+c`.

Before you start a sandbox, build the images (see "Build"). The TUI can start without the gateway.

#### What the TUI does not do

- The TUI does not run a sandbox in its own terminal. When you start a sandbox, the TUI copies the start command to the clipboard. Paste the command into a different terminal.

#### Network Log tab

The Network Log tab shows what the sandboxes of the selected sandbox's project connected to, and whether the gateway allowed or blocked it. See "Network log" below.

- One row for each host, port, protocol (`tcp` or `udp`) and status, with the number of hits and the time of the latest one.
- The protocol is the one the gateway saw on the connection (sing-box or nftables), not the one in a rule.
- The port and protocol are `-` when the name was blocked at DNS: the client never connected, and no rule matches the name.
- `blocked (name)`: the address is allowed, but the name in the connection (TLS, HTTP or QUIC) is not.
- The tab label counts the new entries since you last looked at the tab, for example `Network Log (7)`.
- Press `s` to sort. `/` (search) shows only the hosts that contain the text.

#### Theme

The TUI uses a dark or a light theme. At the first start, it selects the theme from the background color of the terminal.

- To change the theme, press `S` (or click `⚙` at the top right).
- The TUI keeps your selection in `~/.config/agent-sandbox/settings.json`.
- To set the theme for one start, set `AGENT_SANDBOX_THEME` to `dark` or `light`:

  ```bash
  AGENT_SANDBOX_THEME=light ~/agent-sandbox/agent-sandbox
  ```

#### Podman connection

The TUI uses the podman API of your user. If no podman service runs, the TUI starts a private podman service for itself. The TUI stops this service when the TUI stops. The TUI does not change the system configuration and does not enable `podman.socket`.

### How to add an extension

Extensions for every project are installed in the images, not on the host. Pi's config folder in the container is `/opt/pi` (`PI_CODING_AGENT_DIR`). `pi install` in a Containerfile writes the extension to `/opt/pi/npm` (or `git`) and lists it in `packages` of `/opt/pi/settings.json`.

1. Add the install command, with `RUN ` in front, to one of the two Containerfiles:
   - `image_build/harness_layer/pi/Containerfile`: every project gets it.
   - `image_build/project_layer/<project-id>/Containerfile`: only that project (see "How to add system packages to one project").

   ```dockerfile
   RUN pi install npm:<package>
   RUN pi install https://github.com/<user>/<repo>
   ```

   The same applies to other commands that change extensions, for example `pi remove <source>` or a pinned `pi install npm:<package>@1.2.3`.
2. Build: `image_build/build_sandbox_image.py --harness pi [--project <project>]`
3. Start the container again.

The build runs on the host network, without the egress gateway.

`pi install` also works in a sandbox container. The extension is kept in the project's config layer and applies only to that project (see "Per-project config changes").

### How to change the harness settings

The global config of a harness is in `~/agent-sandbox/<harness>/config/`. For pi it holds `settings.json`, `models.json` and other files such as `APPEND_SYSTEM.md` and `web-search.json`.

- The files are in `/opt/<harness>/<name>` when the container starts. A change applies to the next container. No build is needed.
- The image is not built from these files. For pi, the image's `/opt/pi` (extensions, `settings.json` with their `packages`) is the bottom of the config folder and `pi/config/` goes on top. A JSON file in both (`settings.json`) is merged: objects key by key, lists joined (so the image's `packages` and yours are both kept), your value wins for anything else.

Settings changed in a sandbox container (the settings screens, `pi install`, `mcp add`) go into the project's config layer, not into `<harness>/config/`. They apply only to that project.

### Project-level settings

HOME in the container is your own `$HOME` path (for example `/home/user`), the project is `/work/<project folder name>` (the working folder) and the config folder is `/opt/<harness>`.

The project config is the project's own `.pi`, `.claude` or `.codex` in the project folder, at `/work/<project>/.pi` (and so on). It is used as it is: no copy, no extra mount. A change made in the sandbox is a change of the project folder.

Project trust and the other state of the harness are in the config folder, so they are per project: for pi, `/opt/pi/trust.json` is kept in `project_mounts/<project-id>/pi/config/trust.json`.

### What a sandbox container can write

| Path in the container | Host location | Access |
|---|---|---|
| `~` (your `$HOME` path) | `project_mounts/<project-id>/home` | read-write (HOME of this project, shared by its harnesses: caches, npm cache, shell history) |
| `/work/<project>` (working folder) | the project folder | read-write (with its own `.pi`, `.claude`, `.codex`) |
| `/opt/<harness>` | overlay: the global config (read-only) with `project_mounts/<project-id>/<harness>/config` on top | read-write; every change is kept in the project's layer |

The global config under the overlay is `<harness>/config/` itself. When the image has files in `/opt/<harness>` (pi), it is a cached folder in `<harness>/.cache/`: the image's files (hard links) with `<harness>/config/` on top, built once per image and global content. The start script removes the cached folders no container uses.

- A change in `<harness>/config/` shows in every project at the next start, unless the project changed the same file. The project then keeps its own copy, which no longer follows the global file.
- Each run gets its own overlay work folder, `project_mounts/<project-id>/<harness>/.work/<run>/`, removed after the run. It holds no data and is not visible in the container.

A container cannot read or change the sessions, config or HOME of other projects. Only the folders of the current project are mounted.

### Per-project config changes

Everything written in the config folder stays with the project: sessions and logins, and also config changes like `pi install`, `pi mcp add`, `claude mcp add`, `codex mcp add` and settings. The global config and other projects never change.

- The TUI's Config tab lists what the project changed (one row per entry of `/opt/<harness>`, sessions included). `d` undoes the selected entry: the global version (if any) applies again at the next start.
- By hand: remove the entry from `project_mounts/<project-id>/<harness>/config/`. An entry may be owned by a container UID: use `podman unshare rm -rf <path>`.
- Two sandboxes of the same project and harness at the same time share the project's layer. This works; the start script prints a NOTE.

Known gap: there is no review for now. The harness in the sandbox can change the project's config like you can (add an MCP server, install an extension, change the project's `.pi`, `.claude`, `.codex`), and that runs in later runs of the project. Check the Config tab. A review and monitoring of the project folder (`.git/hooks`, `.claude`, ...) are planned.

Data from the old layout (per-project entries in `project_mounts/<project-id>/<harness>/`, `~/.claude`, `~/.claude.json` and `~/.codex` in the project's HOME) is moved to `config/` at the next start. Old files that are no longer used are removed; an old `.pi` or `project/` copy is left in place with a NOTE.

### Startup scripts

The sandbox image's entrypoint runs startup scripts before the harness. Each image layer has `startup_scripts.d/root/` (run as root) and `startup_scripts.d/user/` (run as you) in its build folder. They are copied to `/etc/sandbox/startup_scripts.d/` in the image.

| Layer | Folder | Numbers |
|---|---|---|
| base | `image_build/sandbox_base/startup_scripts.d/` | 000-099 |
| harness | `image_build/harness_layer/<harness>/startup_scripts.d/` | 100-199 |
| project | `image_build/project_layer/<project-id>/startup_scripts.d/` | 200-299 |

- Names are `NNN-<name>`, for example `210-seed-db`. Scripts run in name order: all `root/` scripts, then root is dropped, then all `user/` scripts, then the harness. A failing script stops the start.
- The base layer has `root/010-wireguard`: it brings up the tunnel to the gateway (not with `--bypass-egress`).
- `sandbox-startup-check` runs at build and stops it on: a bad name, two scripts with the same number in a folder, a new script outside the layer's range, a script that is not a root-owned executable file writable only by root, a lower layer's script changed or removed.
- At start, it checks that the scripts are exactly those of the build (`.manifest`). The scripts belong to root and the harness runs as you, so they cannot change at run time.

To add one to a project: put the script next to the project's Containerfile in `startup_scripts.d/root/` or `startup_scripts.d/user/`, add these lines to the Containerfile (see `Containerfile.example`) and build the project image:

```dockerfile
COPY --chmod=755 startup_scripts.d/ /etc/sandbox/startup_scripts.d/
RUN sandbox-startup-check project
```

### How to add system packages to one project

The harness cannot run `apt-get`, because it is not root. To give one project extra system packages, create `image_build/project_layer/<project-id>/Containerfile`. Copy `image_build/project_layer/Containerfile.example` as a start. The project ID is the project's folder name in `project_mounts/`, for example `--home-user-my_project-photo_merge--`.

```dockerfile
# HARNESS_IMAGE is passed in by build_sandbox_image.py: the --harness image,
# for example localhost/pi:latest. Keep these two lines first.
ARG HARNESS_IMAGE
FROM ${HARNESS_IMAGE}
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libtiff-dev \
    && rm -rf /var/lib/apt/lists/*
# pi extensions for this project only (added to the harness image's, in /opt/pi)
RUN pi install npm:<package>
# Startup scripts for this project (200-299), see "Startup scripts"
# COPY --chmod=755 startup_scripts.d/ /etc/sandbox/startup_scripts.d/
# RUN sandbox-startup-check project
```

Build the project's image:

```bash
~/agent-sandbox/image_build/build_sandbox_image.py --harness pi --project ~/my_project/photo_merge
```

The start script then runs the project on that image. It prints `Image: localhost/pi/<project>-<3 hex>:<tag>`. Projects without a `Containerfile` use `localhost/pi:latest`.

- The start script never builds. If the project image is missing or out of date, it stops and prints the `build_sandbox_image.py` command to run.
- The image is out of date when a file in `image_build/project_layer/<project-id>/` changes or `localhost/pi` is rebuilt. Run the build command again.
- `image_build/project_layer/<project-id>/` is the build context, so the `Containerfile` can `COPY` files you put next to it.
- The build runs on the host network, without the egress gateway.
- The sandbox cannot change the `Containerfile`: `image_build/` is not mounted into any container.
- `build_sandbox_image.py --harness pi --project ... --rebuild` builds `sandbox-base`, `localhost/pi` and the project image again without the build cache, so `apt-get` installs the current package versions. Use it to pick up security updates: an unchanged `Containerfile` is otherwise not built again.
- `--base-image` starts the project with `localhost/pi:latest` instead, for example to check whether a problem comes from the project's image.

### How to enable IPv6

Use the `--ipv6` flag. IPv6 traffic goes through the tunnel and the same rules apply.

```bash
~/agent-sandbox/agent_sandbox_start.py --harness pi --ipv6
```

By default, IPv6 is disabled inside the sandbox container. The sandbox cannot use IPv6 to bypass the gateway.

### How to bypass the gateway

Use the `--bypass-egress` flag. The sandbox does not use the gateway. It uses plain podman networking and connects directly. No allowlist applies.

```bash
~/agent-sandbox/agent_sandbox_start.py --harness pi --bypass-egress
```

WARNING: In this mode, the sandbox can reach the internet, the WSL host (Windows) and your LAN on all ports.

The sandbox reaches services on the container host through `host.containers.internal`. Podman writes this name into the sandbox's `/etc/hosts`. The service must listen on all interfaces (`0.0.0.0`). A service that listens only on `127.0.0.1` is not reachable.

The container uses the pasta option `--no-map-gw`. Without this option, the default gateway address of the container also leads to the services of the container host.

### Starting from inside the sandbox folder

`agent_sandbox_start.py` refuses to start if the current folder is the sandbox folder (`AGENT_SANDBOX_ROOT` in `paths.env`) or any folder inside it. The project folder is mounted read-write in the container. From inside the sandbox folder, that mount can expose the Pi config, `auth.json`, the sessions, `.pi` and HOME folders of every project, and the gateway files.

Use the `--bypass-sandbox-dir-check` flag to start anyway. The network tests use it, because they start sandboxes from `tests/network/`.

```bash
~/agent-sandbox/agent_sandbox_start.py --harness pi --bypass-sandbox-dir-check
```

### How to reach the container host and the WSL host

The gateway answers these names for the sandbox:

| Name | Host | Allowlist keyword |
|---|---|---|
| `host.docker.internal`, `host.containers.internal` | The container host, where podman runs | `@container-host:<port>` |
| `<hostname>.local`, for example `openet-pc.local` | The WSL host (Windows) | `@wsl-host:<port>` |

A name resolves only if the sandbox can use it: an `@wsl-host` or `@container-host` entry in the IP allowlist also permits the host's names, on the same ports. The sandbox can connect only to the ports in the IP allowlist. For example, the baseline allowlist contains `@wsl-host:8080`. Pi uses this URL for a local LLM inference engine on port 8080 of the WSL host (Windows):

```
http://openet-pc.local:8080/v1
```

To permit a port on the container host, add a line, for example `@container-host:11434`. The service on the container host must listen on all interfaces (`0.0.0.0`). A service that listens only on `127.0.0.1` is not reachable.

The gateway finds both addresses when it starts. `@container-host` is detected on any host where pasta is present (WSL or plain Linux — it is the box running podman). `@wsl-host` is detected only under WSL (the WSL default gateway); on plain Linux it is unavailable unless set explicitly. In WSL2 NAT mode, the address of the WSL host (Windows) can change after a restart of WSL or Windows. After a restart, stop and start the gateway. To set fixed values, use `WSL_HOST_IP`, `WSL_HOST_NAME` and `CONTAINER_HOST_IP` in `settings.conf`.

The sandbox container starts without a podman-written `/etc/hosts` file (`--no-hosts`). Its `/etc/hosts` holds only `localhost` and the sandbox's own hostname (the container id, as 127.0.1.1). The gateway is the only source of all other names.

If a service rejects requests with HTTP 403 for an unknown host name, add the name to the allowed host names of that service.

### How to stop the gateway

```bash
~/agent-sandbox/egress/gateway/stop_gateway.sh
```

The gateway stays active between sandbox sessions. You do not need to restart it to add a new sandbox. The gateway detects new sandboxes automatically.

### How to add sandboxes while the gateway runs

Start a new sandbox in another terminal. The gateway detects it within 2 seconds.

```bash
cd ~/another-project
~/agent-sandbox/agent_sandbox_start.py --harness pi
```

The start script creates a new isolated network, connects the gateway to it, and registers the WireGuard peer. The gateway adds the peer and applies the new sandbox's rules. No restart is necessary.

### How to clean up crashed sandboxes

If a start script is killed or the host crashes, its registration (`egress/gateway/sandboxes.json`), its folder (`egress/gateway/sandboxes/<sandbox-id>/`) and its network (`sandbox-net-<sandbox-id>`) remain. Remove them with:

```bash
~/agent-sandbox/egress/gc_sandboxes.py --dry-run   # list only
~/agent-sandbox/egress/gc_sandboxes.py
```

### How to change the DNS upstream

The gateway resolves all DNS queries. It answers only the names in the sandbox's domain allowlist (see "How the gateway enforces the allowlists"). It forwards those queries to Cloudflare (tls://1.1.1.1) by default.

To use the host's DNS resolver (for example, for VPN domains), edit `settings.conf`:

```
SINGBOX_DNS_SERVER="udp://10.88.0.1:53"
```

Set the address to the host's resolver IP as seen from the gateway container (typically the podman bridge gateway IP). Restart the gateway after this change.

### How to select the DNS filter

The DNS filter answers the sandbox's DNS queries and tells the firewall which addresses the allowed names resolve to. There are two DNS filters. They apply the same name rules and pass the same tests. Set one in `settings.conf`:

```
DNS_FILTER="builtin"
```

| Value | What runs | How long a returned address stays permitted | Memory |
|---|---|---|---|
| `builtin` (default) | One DNS filter in the gateway controller, for all projects. This is the project's own code. | The DNS answer's TTL plus 5 seconds; a new answer renews it | Does not increase with the number of projects |
| `dnsmasq` | One dnsmasq program for each project with running sandboxes. The gateway starts and stops it with them. | 1 hour after the first answer or the last new connection to it (dnsmasq cannot pass the TTL on) | About 5 MB for each project |

Restart the gateway after this change. For the design, see `allowlist_rework_plan.md`.

## Network policies

The gateway uses allowlist files to control network access. Each sandbox gets the rules of its project.

### Baseline allowlist

These rules apply to all sandboxes. Edit these files:

```
network_rules/global_rules/allowed_domains.conf
network_rules/global_rules/allowed_ips.conf
```

### Project allowlist

These rules apply to the sandboxes of one project only. The start script creates these files automatically.

```
network_rules/project_rules/<project-id>/allowed_domains.conf
network_rules/project_rules/<project-id>/allowed_ips.conf
```

The effective policy is the union of the baseline and the project allowlists (most-permissive — no rule overrides another). The merge is in `helper_scripts/merge_allowlist.py`. `controller.py` is the gateway daemon. It watches the allowlist files and, after each change, merges them again and updates the DNS filter, the nftables sets and the sing-box rule set. The `agent-sandbox` TUI (see "Start the TUI") imports the same module, so the gateway and the TUI share one merge implementation and cannot drift.

### How the gateway enforces the allowlists

The domain allowlist and the IP allowlist are separate. Everything that is not permitted is blocked.

1. DNS. The gateway answers only the names in the sandbox's domain allowlist. Other names get "no such domain" (NXDOMAIN). This also applies to DNS queries to other servers, for example `1.1.1.1:53`: the gateway answers them. The gateway does not return HTTPS or SVCB records, so clients do not use Encrypted Client Hello (ECH) and send the real name in the TLS SNI.
2. Destination address (nftables). Every packet must go to an address that the gateway's DNS returned to this sandbox for an allowed name, on a port of that name. Or it must go to an address and port in the sandbox's IP allowlist. Other packets are dropped. Every packet is checked, not only the first one of a connection: when a rule is removed, connections that are already open stop at once.
3. Name in the connection (sing-box). If the connection contains a name (TLS SNI, HTTP Host header, QUIC SNI), the name must be in the domain allowlist, on that port. A connection without a name (for example SSH) was already checked in step 2.

Examples:

| Connection | Result |
|---|---|
| `curl https://github.com` (`github.com:443` listed) | Permitted |
| `ssh git@github.com` (`github.com:22` listed) | Permitted. Step 2 uses the address that the DNS lookup returned. |
| `curl https://example.com` (not listed) | Blocked. The name does not resolve. |
| `curl -k --resolve github.com:443:203.0.113.50 https://github.com` | Blocked. The gateway's DNS did not return `203.0.113.50` for `github.com`. |
| `curl https://1.0.0.1` (`1.0.0.1:443` in the IP allowlist) | Permitted |
| Name not listed, sent to an address in the IP allowlist | Blocked. Step 3 checks the name. |

A sandbox can use only the addresses of its own DNS lookups. An address that another sandbox looked up is not permitted. An address stays permitted for new connections until its DNS answer expires: the answer's TTL plus 5 seconds with the default DNS filter (`builtin`), 1 hour with `dnsmasq`. A connection that is already open keeps working after that, until it ends. Removing a rule cuts the open connections it allowed. See "Address lifetime" in `architecture.md`.

The gateway does not decrypt traffic. Certificate pinning works. Because of this, the gateway cannot see the encrypted HTTP Host header. A client can send a permitted name in the SNI and another site's name in the Host header to a CDN that serves both (domain fronting). Many CDNs refuse this, but not all.

### Category files

Next to each `allowed_domains.conf` and `allowed_ips.conf` (baseline or
project) you can add a folder `allowed_domains.d/` or `allowed_ips.d/`.
Every `*.conf` file in it is loaded too, in the same format. Use one file
per category, so that you can switch a category off by renaming it:

```
mv allowed_domains.d/default_cloud_infrastructure.conf \
   allowed_domains.d/default_cloud_infrastructure.conf.off   # disable
mv allowed_domains.d/default_cloud_infrastructure.conf.off \
   allowed_domains.d/default_cloud_infrastructure.conf       # enable
```

The baseline domain categories are the rules of the Docker sbx "balanced"
preset: `default_ai_services`, `default_package_managers`,
`default_code_and_containers`, `default_cloud_infrastructure`,
`default_os_packages` and `default_cert_validation`. The gateway reloads
when a file is added, changed or renamed.


### Sandbox isolation

A sandbox cannot connect to another sandbox. Each sandbox runs on its own isolated podman network. There is no route between sandbox networks. This isolation is structural and cannot be overridden by allowlist entries.

For example, `10.0.0.0/8:80,443` in an allowlist includes the sandbox tunnel addresses (`10.100.0.0/24`). The gateway still blocks connections from one sandbox to another sandbox.

All sandbox traffic goes through the WireGuard tunnel to the gateway:

- The default route of the sandbox is the tunnel. The sandbox network (`sandbox-net-<sandbox-id>`, subnet `10.90.<N>.0/24` from the WireGuard address `10.100.0.<N>`; `SANDBOX_NET_PREFIX` in `paths.env`) is internal and has no route out.
- The sandbox network has no DNS server (`--disable-dns`). The gateway is the only DNS server for the sandbox.
- Pi runs as a normal user. It cannot change routes, stop the tunnel or send packets out of another interface.

The test `tests/network/sandbox_tunnel_bypass_test.py` checks these points.

If a sandbox network with the same name already exists (a sandbox id reused after a crash) with another subnet or without `--internal`/`--disable-dns`, the start script removes and recreates it; a stale sandbox network on the same subnet is removed too. If containers still use such a network, the script stops with an error: stop them, remove the network (`podman network rm <name>`), and start again.

### IPv6 enforcement

By default, IPv6 is disabled inside sandbox containers. The sandbox cannot use IPv6 to bypass the gateway.

When you start a sandbox with `--ipv6`, IPv6 traffic goes through the WireGuard tunnel. The gateway applies the same rules to IPv6 as to IPv4:

- DNS: AAAA queries get answers only for names in the domain allowlist.
- Destination address: an address that the gateway's DNS returned for an allowed name, or an address in the IP allowlist.
- Name in the connection (SNI, Host header): checked against the domain allowlist.
- Unmatched traffic: blocked.

### Domain allowlist format

Put one entry on each line in `allowed_domains.conf`.

```
example.com:443/tcp           # Exact domain, one port, TCP
*.example.com:443/tcp         # All subdomains, one port, TCP
example.com:9000-9005/tcp     # Exact domain, port range, TCP
example.com:80,443/tcp        # Exact domain, two ports, TCP
example.com:3478/udp          # UDP only
example.com:443/tcp,udp       # TCP and UDP
```

You must specify the ports and the protocol (`/tcp`, `/udp` or `/tcp,udp` after the ports). There is no default. The gateway permits only the ports and protocols that you specify. An entry without ports (for example `example.com`) or without a protocol (for example `example.com:443`) permits nothing: the gateway ignores it and writes a warning to its log. Traffic that only such an entry would match is blocked and appears in the network log. IP entries use the same rule.

If two entries for the same domain or address have different protocols, the gateway permits each port on the protocols that the entries give for it.

A wildcard entry (`*.example.com`) does not include the domain itself (`example.com`). Add a separate entry for it. An exact entry (`example.com`) does not include its subdomains. The subdomains do not resolve.

A domain entry permits the name for every application protocol on its ports (HTTPS, SSH, and so on). For HTTPS and HTTP, the gateway also checks the name in the TLS SNI or the HTTP Host header. For other protocols (for example SSH), the gateway permits the addresses that the DNS lookup of the name returned. This also works for names that resolve through a CNAME.

If an allowed site sends the client to another host name (a redirect or a download from a CDN), add that host name too. For example, `pypi.org` sends package downloads to `files.pythonhosted.org`.

### IP allowlist format

Put one entry on each line in `allowed_ips.conf`.

```
192.168.1.1:443/tcp           # One IP, one port, TCP
10.0.0.0/8:80,443/tcp         # CIDR range, two ports, TCP
10.0.0.0/8:80-443/tcp         # CIDR range, port range, TCP
[2001:db8::1]:443/tcp         # IPv6 address, one port, TCP
[2001:db8::/32]:443/tcp       # IPv6 CIDR range, one port, TCP
@wsl-host:8080/tcp            # WSL host (Windows), one port, TCP
@container-host:11434/tcp     # Container host, one port, TCP
10.0.0.53:53/udp              # UDP only
10.0.0.53:53/tcp,udp          # TCP and UDP
```

You must specify the ports and the protocol, as for domains. An entry without ports (for example `192.168.1.1` or `2001:db8::1`) or without a protocol (for example `192.168.1.1:443`) permits nothing. An IP entry does not permit a name: a connection that sends a name (SNI, Host header) that is not in the domain allowlist is blocked, also to an address in the IP allowlist.

`@wsl-host` and `@container-host` are the addresses of the WSL host (Windows) and the container host. The gateway finds these addresses when it starts. See "How to reach the container host and the WSL host".

### How to run the tests

All tests are in `tests/`, one folder per kind. `tests/README.md` lists them with what each needs.

```bash
cd ~/agent-sandbox
python3 tests/unit/unit_union_merge.py               # unit tests (also unit_domain_ports.py, unit_netlog.py)
tui-python/.venv/bin/python tests/tui/run.py         # the TUI, headless
tests/images/startup_scripts_test.sh                 # startup scripts of the sandbox images
cd tests/network && python3 run_network_tests.py     # network rules, end to end (see network_tests.md)
python3 run_network_tests.py --dns-filter builtin    # ... with the other DNS filter
```

### Network log

The gateway records each connection, UDP flow and blocked DNS lookup of every sandbox, for its project:

| Status | What happened |
|---|---|
| `allowed` | The connection passed all checks. |
| `blocked`, port `-` | The name is not in the domain allowlist. The DNS filter answered "no such name". |
| `blocked` | The address or the port is not allowed. |
| `blocked (name)` | The address is allowed, but the name in the connection (TLS, HTTP or QUIC) is not. |

The log is per project: all sandboxes of a project use the same rules, so they share one log. The host is the name in the connection, else the name the project looked up for that address, else the address.

The gateway keeps the log in `egress/gateway/logs/netlog.db` (SQLite) for 3 days. To keep it longer or shorter, set `NETLOG_RETENTION_DAYS` in `settings.conf` and restart the gateway. The log is never mounted into a sandbox.

The TUI's Network Log tab shows it. To query it yourself, open it read-only:

```bash
sqlite3 "file:$HOME/agent-sandbox/egress/gateway/logs/netlog.db?mode=ro" \
  "SELECT host, port, status, COUNT(*) FROM events WHERE project = '<project-id>' GROUP BY 1, 2, 3"
```

How it works: sing-box, the DNS filter and nftables (through ulogd2) write small raw logs in `egress/gateway/logs/`. A process in the gateway, `netlog.py`, reads them as they grow, writes the database and deletes the raw lines it has read. For the design, see `network_log_plan.md`.

### Live updates

You can change the allowlist files while the gateway runs. The controller detects changes automatically. New rules take effect within one second. You do not need to restart the gateway.

The controller writes a merged view to `egress/sing-box/merged/<project-id>/`. Use these files for inspection only. Do not edit them.

## File layout

For the folders and files of the sandbox, see [Files and Folders in architecture.md](architecture.md#files-and-folders).

The gateway image puts the scripts from all three `scripts/` folders in one folder, `/opt/gateway/scripts/`. `image_build/egress/build.sh` copies them. Rebuild the gateway image after you change any of these scripts.

## Troubleshooting

### The gateway does not start

Show the container logs:

```bash
podman logs egress-gateway
```

### The sandbox has no network access

1. Make sure the gateway runs: `podman ps`
2. Check that the gateway joined the sandbox's network (`sandbox-net-<sandbox-id>`): `podman inspect egress-gateway --format '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}'`
3. Show the tunnel status: `podman exec egress-gateway wg show`

### A domain is blocked

The TUI's Network Log tab shows what was blocked and why (see "Network log").

A blocked name shows as "could not resolve host" (the name is not in the domain allowlist). A blocked connection shows as "connection reset by peer" or a timeout (the address, the port or the name in the connection is not permitted).

1. Check the merged allowlist: `cat egress/sing-box/merged/<project-id>/allowed_domains.conf`
2. Add the domain to the project allowlist, with the port.
3. Wait one second for the change to take effect.
4. If the first request works and a later one fails, the site probably sends the client to another host name. Add that name too.

### An allowlist change does not apply

1. Show the gateway logs: `podman logs -f egress-gateway`
2. Check the rule-set files: `ls -la egress/sing-box/runtime/rules/`

### Show the nftables rules

```bash
podman exec egress-gateway nft list ruleset
```

The sets `d_pNN_*` contain the addresses that the gateway's DNS returned to the sandboxes of the project in slot NN. The sets `i_pNN_*` contain the project's IP allowlist.

### Show the DNS filter log

Each project with running sandboxes has a DNS query log, `dns-pNN.log` (NN: the project's slot, see `egress/sing-box/runtime/project_slots.json`), with both DNS filters. Each line has the address of the sandbox that asked. The gateway deletes the lines once it has read them into the network log, so the file holds only recent queries:

```bash
ls ~/agent-sandbox/egress/gateway/logs/dns-*.log
```

With `DNS_FILTER="dnsmasq"`, each project also has a config file:

```bash
podman exec egress-gateway cat /var/lib/egress/dnsmasq/pNN.conf   # NN: the project slot (project_slots.json)
```

Errors of the DNS filter are in the gateway log (`podman logs egress-gateway`).

### Show the sing-box log

sing-box writes to `egress/gateway/logs/singbox.log`, not to `podman logs`. The gateway empties the file once it has read it into the network log.

### The Network Log tab is empty

1. Make sure the gateway runs and was built with network logging: `podman exec egress-gateway sh -c 'cat /proc/[0-9]*/comm'` shows `ulogd` and two `python3` (the controller and `netlog`). If `ulogd` is missing, rebuild the gateway image and restart the gateway.
2. Show the gateway logs: `podman logs egress-gateway | grep -i -e netlog -e ulogd`
3. Check that the database exists: `ls -la ~/agent-sandbox/egress/gateway/logs/netlog.db`

### Show the sing-box config

```bash
cat ~/agent-sandbox/egress/sing-box/runtime/config.json | python3 -m json.tool
```
