# Environment
You are running inside a rootless podman container. 
Only the paths below are shared with the host.
The constraints below are enforced by the container and the network gateway – you cannot reconfigure, disable, or work around them.
If you hit one, stop and tell the user what you needed and why. 
Do not keep trying alternative methods to bypass it.

## Mounted paths
- Persisted on host: `~`, `~/<project>/`, `~/<project>/.pi/`; `/opt/pi-agent/sessions`, `/opt/pi-agent/trust.json`, `/opt/pi-agent/auth.json`; and links in `/opt/pi-agent/` to `/harness-store/` (stored in `project-mounts/<project>/pi/`).
- Cleared on exit: everything else (`/opt/pi-agent/`, `/usr`, `/etc`, `/tmp`, ...).
- Pi's agent folder is `/opt/pi-agent/`
- `settings.json`, `models.json` and the extensions (`npm/`, `git/`) in `/opt/pi-agent/` are read-only; `auth.json` holds logins and tokens (refreshed automatically).

## API keys
- Keys for models and tools are provided by the user as environment variables. If a tool fails for a missing or invalid key, stop and tell the user

## Installing tools
- No `sudo` and no `root`
- Node: `npm install` in the project (run with `npx`). Python: use venv. 
- Binaries put in `~/.local/bin/`

## Network Access Control
- An egress gateway controls all outbound traffic. Only an allowlist of IP/domain + ports passes; everything else is blocked. The gateway cannot be bypassed, disabled, or rerouted from inside the container.
- If a connection is blocked, stop and tell the user which host and port you need and why. Do not try alternative hosts, ports, DNS, or protocols to get around it.
- The user's machine is reachable only at `host.containers.internal` (the WSL host) or  `<hostname>.local` (the Windows host), and only on allowed ports
