#!/usr/bin/env bash
# Brings up the sandbox's WireGuard tunnel (boringtun) and routes all traffic through it.
# Replaces wg-quick, which writes to /proc/sys (read-only in a rootless container).
set -euo pipefail

CONF=/etc/wireguard/wg0.conf

boringtun-cli wg0 --disable-drop-privileges >/dev/null

for _ in $(seq 50); do
    [[ -e /sys/class/net/wg0 ]] && break
    sleep 0.1
done
if [[ ! -e /sys/class/net/wg0 ]]; then
    echo "[sandbox] ERROR: wg0 did not appear after boringtun start" >&2
    exit 1
fi

wg setconf wg0 <(wg-quick strip "$CONF")

for addr in $(sed -n 's/^Address *= *//p' "$CONF" | tr ',' ' '); do
    ip addr add "$addr" dev wg0
done

ip link set wg0 mtu 1420 up

# The gateway endpoint stays reachable through the more specific route of the
# isolated network, so a plain default route is enough (no fwmark rules).
ip route replace default dev wg0
if grep -q '::/0' "$CONF"; then
    ip -6 route replace default dev wg0
fi

# The isolated network has no podman resolver (--disable-dns). The gateway's
# sing-box is the only resolver: it listens on its tunnel address (DNS lines in
# wg0.conf) and also answers DNS sent to any other address through the tunnel.
: > /etc/resolv.conf
for ns in $(sed -n 's/^DNS *= *//p' "$CONF" | tr ',' ' '); do
    echo "nameserver $ns" >> /etc/resolv.conf
done
if [[ ! -s /etc/resolv.conf ]]; then
    echo "[sandbox] ERROR: no DNS line in $CONF" >&2
    exit 1
fi

# The container runs with --no-hosts, so the image has no /etc/hosts. Provide only
# the loopback names and the container's own hostname; every other name
# (host.docker.internal included) comes from the gateway's DNS, so the sandbox
# has a single source of name resolution. The own hostname (the container id)
# maps to 127.0.1.1 (the Debian convention): tools that look it up (smbclient,
# sudo, hostname -f) get an answer locally instead of a blocked DNS lookup.
SANDBOX_HOSTNAME="$(cat /proc/sys/kernel/hostname)"
cat > /etc/hosts <<EOF
127.0.0.1	localhost
127.0.1.1	${SANDBOX_HOSTNAME}
::1	localhost ip6-localhost ip6-loopback
EOF
