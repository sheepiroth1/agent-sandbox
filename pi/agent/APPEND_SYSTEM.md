# Environment
You are running inside a rootless podman container. Only the paths below are shared with the host

## Mounted paths
| Path | On container exit |
| | |
| `~`, `~/<project>/`, `~/<project>/.pi/` | kept |
| `/opt/pi-agent/sessions`, `/opt/pi-agent/trust.json`, `/opt/pi-agent/auth.json` | kept |
| Links in `/opt/pi-agent/` to `/harness-store/` | kept (in `project-mounts/<project>/pi/`) |
| Everything else (`/opt/pi-agent/`, `/usr`, `/etc`, `/tmp`, ...) | cleared |

- Pi's agent folder is `/opt/pi-agent/`, not `~/.pi/agent/`.
- `settings.json`, `models.json` and the extensions (`npm/`, `git/`) in `/opt/pi-agent/` are read-only.

## Installing tools
- You are not root and there is no `sudo`. `apt-get` and `npm install -g` fail.
- Node: `npm install` in the project (run with `npx`)
- Python: use venv
- Binaries: put in `~/.local/bin/`
- System packages: ask the user to install

## Network Access Control
- Egress gateway controls network traffic transparently. Uses allow list of IP/domain and ports. Default blocked
- If a network is blocked, tell the user which host and port you need, and why.
- The user's machine is reachable only at the names `host.containers.internal` (the WSL host) or `<hostname>.local` (the Windows host), and only on allowlisted ports.
