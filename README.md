# Agent Sandbox

This stack runs AI agents (Pi) in sandboxed containers. An egress gateway controls all network traffic.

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
| `localhost/sandbox-base` | `image_build/sandbox_base/` | Debian slim and the network tools (boringtun, WireGuard tools, `sandbox_wg_up`). Shared by every harness. |
| `localhost/<harness>` | `image_build/harness_layer/<harness>/` | One per harness, `FROM localhost/sandbox-base`. `pi/` adds Node, Pi, the development tools, the Pi extensions and `pi/agent/settings.json` (in `/opt/pi-agent`). |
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

### How to pass arguments to Pi

Use the `--exec` option. Put the full command in quotes. The command must start with `pi`.

```bash
~/agent-sandbox/agent_sandbox_start.py --harness pi --exec "pi --resume"
~/agent-sandbox/agent_sandbox_start.py --harness pi --exec "pi -p 'explain this project'"
```

`--exec` can also run other commands in the sandbox container, for example the network tests. The command has the same limits as Pi: the same network rules and the same read-only files. Pi uses the sessions of the project for each command, because the project's sessions are mounted at `/opt/pi-agent/sessions`.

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
- The port and protocol are `-` when the name was blocked at DNS: the client never connected.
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

Extensions are installed in the images, not on the host. Pi's agent folder in the container is `/opt/pi-agent` (`PI_CODING_AGENT_DIR`). The images install the extensions there.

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

### How to change the Pi settings

The Pi configuration on the host is in `~/agent-sandbox/pi/agent/`. It holds `settings.json`, `models.json`, `auth.json` and other files such as `APPEND_SYSTEM.md` and `web-search.json`.

- `settings.json` (model, theme, thinking levels, ...) is copied into the image when it is built. After you change it, build again (`build_sandbox_image.py --harness pi`, with `--project` for a project image). Only the settings step and the project layer run again. `settings.json` must not have `packages`: the build and the start script stop with an error if it has. The image's `packages` come from the `pi install` lines.
- The other files are mounted at `/opt/pi-agent/<name>` when the container starts. A change applies to the next container. No build is needed.

A sandbox container cannot change the extensions or the settings. `settings.json`, `npm/` and `git/` in `/opt/pi-agent` belong to root, and the other files are mounted read-only. Do not use the Pi settings screens for global settings in a sandbox container. They fail because the global settings are read-only. Project-level settings and `/trust` work there (see below).

### Project-level Pi settings

HOME in the container is your own `$HOME` path (for example `/home/user`), the project is `~/<project folder name>` (the working folder), the global config is `/opt/pi-agent`, and the project config is `~/<project>/.pi`.

Each project has its own Pi config in `project_mounts/<project-id>/pi/.pi/`. The container sees it as `~/<project>/.pi`, read-write. Change it in a sandbox container (`pi config`, or a shell with `--exec bash`) or edit the files on the host. The changes persist and apply only to that project. Nothing is written to the project folder.

Project trust is also per project: `project_mounts/<project-id>/pi/trust.json`, seen as `/opt/pi-agent/trust.json`. Whether you trust or decline a project in Pi, the answer is kept for every later container of that project, and no other project sees it.

If the project folder has its own `.pi` (for example from running Pi on the host), the container does not see it. The start script prints a NOTE when it hides one.

### What a sandbox container can write

| Path in the container | Host location | Access |
|---|---|---|
| `~` (your `$HOME` path) | `project_mounts/<project>/home` | read-write (HOME of this project only: extension caches, npm cache, shell history) |
| `~/<project>` (working folder) | the project folder | read-write |
| `~/<project>/.pi` | `project_mounts/<project>/pi/.pi` | read-write (project-level Pi config; the project's own `.pi` is hidden) |
| `/opt/pi-agent/<entry>` for each file and folder in `pi/agent/`, except the ones below | `pi/agent/<entry>` | read-only (`models.json`, `APPEND_SYSTEM.md`, `web-search.json`, ...) |
| `/opt/pi-agent/auth.json` | `pi/agent/auth.json` | read-write (for the OAuth refresh) |
| `/opt/pi-agent/sessions` | `project_mounts/<project>/pi/sessions` | read-write (the sessions of this project only) |
| `/opt/pi-agent/trust.json` | `project_mounts/<project>/pi/trust.json` | read-write (project trust of this project only) |
| `/opt/pi-agent/settings.json`, `npm/`, `git/` | in the image | read-only (owned by root) |
| `/opt/pi-agent/<entry>` listed in `persist.conf` | link to `/harness-store/<store-name>`, in `project_mounts/<project>/pi` | read-write, kept for this project |
| rest of `/opt/pi-agent` (extension state, `tmp`, `bin`, `models-store.json`, lock files) | none | read-write, lost when the container stops |

The read-only list is not fixed. The start script mounts each file and folder that is in `pi/agent/` when the container starts, except `settings.json`, `npm`, `git`, `tmp`, `bin` and `models-store.json`. For example, if you add `skills/`, `prompts/` or `AGENTS.md`, the next sandbox container gets them read-only. The list of exceptions is `AGENT_DIR_NOT_READ_ONLY` in `agent_sandbox_start.py`.

### How to keep extension state (persist)

What Pi and the extensions write in `/opt/pi-agent` (caches, state) is lost when the container stops. When the container stops, the start script lists what was lost:

```
[sandbox] Not kept (written in /opt/pi-agent):
          pi-web-access/   (2 files, 14 KB)
          models-store.json
        To keep them for the next starts of this project, add them to its persist.conf:
          ~/agent-sandbox/project_mounts/<project-id>/pi/persist.conf
        (or to ~/agent-sandbox/pi/persist.conf for every project), or add them in the TUI.
        This list is saved in ~/agent-sandbox/project_mounts/<project-id>/pi/.persist_report.tsv.
```

The same list is saved, machine-readable, in the per-project harness store: `project_mounts/<project-id>/pi/.persist_report.tsv` (`/harness-store/.persist_report.tsv` in the container). It has one line per entry, `<name>\t<type>\t<files>\t<kb>`: `type` is `dir`, `file` or `relinked` (listed in `persist.conf` but replaced by a rename, see below); `files` and `kb` are empty unless `type` is `dir`. The file is written atomically (temp file + rename) as your user, and removed when there is nothing to report. The TUI reads it.

To keep an entry, add a line to `pi/persist.conf` (the harness-level default) or `project_mounts/<project-id>/pi/persist.conf` (per-project override). Each line is `<store-name> <container-path>`; add a `/` to either token for a folder:

```
pi-web-access/    /opt/pi-agent/pi-web-access/
models-store.json /opt/pi-agent/models-store.json
```

At each start, `<container-path>` becomes a link to `/harness-store/<store-name>`, a read-write mount of `project_mounts/<project-id>/pi/`. Each project keeps its own copy there. The harness-level list applies to every project; the per-project list adds or overrides, and a conflict (same store-name or container-path with a different mapping) errors.

- If a file is saved by writing a temp file and renaming it over the old one, the rename replaces the link, and the file is not kept. The exit report says so. Keep its folder instead, if it has one.
- The start script stops with an error if a container-path ends in `npm`, `git`, `settings.json`, `extensions`, `skills`, `prompts`, `themes`, `auth.json`, `models.json`, a mounted entry, or a malformed line.
- The report also runs after Ctrl+C and `podman stop`. Only `podman kill` skips it.

A container cannot read or change the sessions, `.pi` or HOME of other projects. Only the folders of the current project are mounted.

### How to add system packages to one project

The agent cannot run `apt-get`, because it is not root. To give one project extra system packages, create `image_build/project_layer/<project-id>/Containerfile`. Copy `image_build/project_layer/Containerfile.example` as a start. The project ID is the project's folder in `project_mounts/<id>/pi/`, for example `--home-user-my_project-photo_merge--`.

```dockerfile
# AGENT_IMAGE is passed in by build_sandbox_image.py: the --harness image,
# for example localhost/pi:latest. Keep these two lines first.
ARG AGENT_IMAGE
FROM ${AGENT_IMAGE}
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libtiff-dev \
    && rm -rf /var/lib/apt/lists/*
# Pi extensions for this project only (added to the harness's)
RUN pi install npm:<package>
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
- The agent cannot change the `Containerfile`: `image_build/` is not mounted into any container.
- `build_sandbox_image.py --harness pi --project ... --rebuild` builds `sandbox-base`, `localhost/pi` and the project image again without the build cache, so `apt-get` installs the current package versions. Use it to pick up security updates: an unchanged `Containerfile` is otherwise not built again.
- `--base-image` starts the project with `localhost/pi:latest` instead, for example to check whether a problem comes from the project's image.

### How to enable IPv6

Use the `--ipv6` flag. IPv6 traffic goes through the tunnel and the same rules apply.

```bash
~/agent-sandbox/agent_sandbox_start.py --harness pi --ipv6
```

By default, IPv6 is disabled inside the sandbox container. The agent cannot use IPv6 to bypass the gateway.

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

Use the `--bypass-sandbox-dir-check` flag to start anyway. The network tests use it, because they start sandboxes from `network_rule_tests/`.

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

The DNS filter answers the sandbox's DNS queries and tells the firewall which addresses the allowed names resolve to. There are two DNS filters. They apply the same rules and pass the same tests. Set one in `settings.conf`:

```
DNS_FILTER="dnsmasq"
```

| Value | What runs | Memory |
|---|---|---|
| `dnsmasq` (default) | One dnsmasq program for each running sandbox. The gateway starts and stops it with the sandbox. | About 5 MB for each sandbox |
| `builtin` | One DNS filter in the gateway controller, for all sandboxes. This is the project's own code. | Does not increase with the number of sandboxes |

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

The effective policy is the union of the baseline and the project allowlists (most-permissive — no rule overrides another). The merge is in `helper_scripts/merge_allowlist.py`. `controller.py` is the gateway daemon. It watches the allowlist files and, after each change, merges them again and updates the DNS filter, the nftables sets and the sing-box rule set. The `agent-sandbox` TUI (see "Start the TUI") and the `merge_allowlist.py` CLI both call `merge_allowlist` directly, so the gateway and the TUI share one merge implementation and cannot drift.

### How the gateway enforces the allowlists

The domain allowlist and the IP allowlist are separate. Everything that is not permitted is blocked.

1. DNS. The gateway answers only the names in the sandbox's domain allowlist. Other names get "no such domain" (NXDOMAIN). This also applies to DNS queries to other servers, for example `1.1.1.1:53`: the gateway answers them. The gateway does not return HTTPS or SVCB records, so clients do not use Encrypted Client Hello (ECH) and send the real name in the TLS SNI.
2. Destination address (nftables). A new connection must go to an address that the gateway's DNS returned to this sandbox for an allowed name, on a port of that name. Or it must go to an address and port in the sandbox's IP allowlist. Other connections are dropped.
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

A sandbox can use only the addresses of its own DNS lookups. An address that another sandbox looked up is not permitted. An address stays permitted for one hour after the last lookup of its name or the last new connection to it (`DNS_SET_TIMEOUT`).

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

The test `network_rule_tests/sandbox_tunnel_bypass_test.py` checks these points.

If a sandbox network with the same name already exists (a sandbox id reused after a crash) with another subnet or without `--internal`/`--disable-dns`, the start script removes and recreates it; a stale sandbox network on the same subnet is removed too. If containers still use such a network, the script stops with an error: stop them, remove the network (`podman network rm <name>`), and start again.

### IPv6 enforcement

By default, IPv6 is disabled inside sandbox containers. The agent cannot use IPv6 to bypass the gateway.

When you start a sandbox with `--ipv6`, IPv6 traffic goes through the WireGuard tunnel. The gateway applies the same rules to IPv6 as to IPv4:

- DNS: AAAA queries get answers only for names in the domain allowlist.
- Destination address: an address that the gateway's DNS returned for an allowed name, or an address in the IP allowlist.
- Name in the connection (SNI, Host header): checked against the domain allowlist.
- Unmatched traffic: blocked.

### Domain allowlist format

Put one entry on each line in `allowed_domains.conf`.

```
example.com:443               # Exact domain, one port
*.example.com:443             # All subdomains, one port
example.com:9000-9005         # Exact domain, port range
example.com:80,443            # Exact domain, two ports
```

You must specify the ports. The gateway permits only the ports that you specify. An entry without ports (for example `example.com`) permits nothing: the gateway ignores it and writes a warning to its log. IP entries use the same rule.

A wildcard entry (`*.example.com`) does not include the domain itself (`example.com`). Add a separate entry for it. An exact entry (`example.com`) does not include its subdomains. The subdomains do not resolve.

A domain entry permits the name for all protocols. For HTTPS and HTTP, the gateway also checks the name in the TLS SNI or the HTTP Host header. For other protocols (for example SSH), the gateway permits the addresses that the DNS lookup of the name returned. This also works for names that resolve through a CNAME.

If an allowed site sends the client to another host name (a redirect or a download from a CDN), add that host name too. For example, `pypi.org` sends package downloads to `files.pythonhosted.org`.

### IP allowlist format

Put one entry on each line in `allowed_ips.conf`.

```
192.168.1.1:443               # One IP, one port
10.0.0.0/8:80,443             # CIDR range, two ports
10.0.0.0/8:80-443             # CIDR range, port range
[2001:db8::1]:443             # IPv6 address, one port
[2001:db8::/32]:443           # IPv6 CIDR range, one port
@wsl-host:8080                # WSL host (Windows), one port
@container-host:11434         # Container host, one port
```

You must specify the ports. An entry without ports (for example `192.168.1.1` or `2001:db8::1`) permits nothing.

The IP rules apply to TCP and UDP. An IP entry does not permit a name: a connection that sends a name (SNI, Host header) that is not in the domain allowlist is blocked, also to an address in the IP allowlist.

`@wsl-host` and `@container-host` are the addresses of the WSL host (Windows) and the container host. The gateway finds these addresses when it starts. See "How to reach the container host and the WSL host".

### How to test the network rules

The `network_rule_tests/` folder contains automated tests for the allowlists. See `network_rule_tests/network_tests.md` for details.

```bash
cd ~/agent-sandbox/network_rule_tests
python3 run_network_tests.py
python3 run_network_tests.py --dns-filter builtin   # test the other DNS filter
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

For the folders and files of the sandbox, see [Directory layout in architecture.md](architecture.md#2-directory-layout).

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

The sets `d_<sandbox-id>_*` contain the addresses that the gateway's DNS returned to the sandbox. The sets `i_<sandbox-id>_*` contain the IP allowlist.

### Show the DNS filter log

Each running sandbox has a DNS query log, `dns-<sandbox-id>.log`, with both DNS filters. The gateway deletes the lines once it has read them into the network log, so the file holds only recent queries:

```bash
ls ~/agent-sandbox/egress/gateway/logs/dns-*.log
```

With `DNS_FILTER="dnsmasq"`, each sandbox also has a config file:

```bash
podman exec egress-gateway cat /var/lib/egress/dnsmasq/<sandbox-id>.conf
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
