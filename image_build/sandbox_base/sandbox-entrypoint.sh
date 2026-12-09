#!/bin/sh
# Entrypoint of every sandbox image (ENTRYPOINT of sandbox-base). The command
# is the image's CMD (the harness, e.g. pi) or what --exec gives.
#
#   1. check the startup scripts (sandbox-startup-check --verify)
#   2. run /etc/sandbox/startup_scripts.d/root/* in order, as root
#      (base: 010-wireguard brings up the tunnel to the egress gateway)
#   3. drop root: become the host user (HOST_UID/HOST_GID, set by
#      agent_sandbox_start.py) with no capabilities
#   4. run /etc/sandbox/startup_scripts.d/user/* in order, as that user
#   5. run the command as that user (exec: it replaces this script)
#
# A failing script stops the start. Signals: the start script runs the
# container with --init, so a small init is PID 1 and passes Ctrl+C and
# podman stop on to the command.
set -eu

D=/etc/sandbox/startup_scripts.d

[ "$(id -u)" = 0 ] || { echo "[sandbox] ERROR: the entrypoint must start as root (podman run --user 0)" >&2; exit 1; }
[ -n "${HOST_UID:-}" ] && [ -n "${HOST_GID:-}" ] \
  || { echo "[sandbox] ERROR: HOST_UID and HOST_GID are not set (start with agent_sandbox_start.py)" >&2; exit 1; }
[ "$#" -gt 0 ] || { echo "[sandbox] ERROR: no command (the image has no CMD)" >&2; exit 1; }

sandbox-startup-check --verify

for s in "$D"/root/[0-9][0-9][0-9]-*; do
  [ -e "$s" ] || continue
  "$s" || { echo "[sandbox] ERROR: startup script $s failed (exit $?)" >&2; exit 1; }
done

exec setpriv --reuid="$HOST_UID" --regid="$HOST_GID" --clear-groups \
  --inh-caps=-all --bounding-set=-all \
  /usr/local/lib/sandbox/run-user "$@"
