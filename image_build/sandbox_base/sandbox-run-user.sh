#!/bin/sh
# Second half of sandbox-entrypoint, as the host user: run
# /etc/sandbox/startup_scripts.d/user/* in order, then the command.
set -eu

for s in /etc/sandbox/startup_scripts.d/user/[0-9][0-9][0-9]-*; do
  [ -e "$s" ] || continue
  "$s" || { echo "[sandbox] ERROR: startup script $s failed (exit $?)" >&2; exit 1; }
done

exec "$@"
