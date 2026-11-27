#!/bin/sh
# Finalize /opt/pi-agent after the installs and settings merge.
#
# Goal: the agent must not change its own config or extensions (harness
# integrity), but must be able to write its own runtime state (caches, tmp/).
# Runtime writes are lost at container exit (--rm) unless listed in
# pi/persist.conf (symlinked to /harness-store).
set -e

# Keep only npm/, git/, settings.json; remove install leftovers (lock files,
# tmp/, ...) so Pi recreates them as the user at run time.
mkdir -p /opt/pi-agent/npm /opt/pi-agent/git
find /opt/pi-agent -mindepth 1 -maxdepth 1 \
     ! -name npm ! -name git ! -name settings.json -exec rm -rf {} +
rm -rf /root/.npm

# Config + extensions: root-owned, not agent-writable.
chown -R root:root /opt/pi-agent
chmod -R go-w /opt/pi-agent/npm /opt/pi-agent/git
chmod 644 /opt/pi-agent/settings.json

# The folder itself is writable by everyone (sticky, like /tmp): Pi and the
# extensions write their own files there at run time.
chmod 1777 /opt/pi-agent
