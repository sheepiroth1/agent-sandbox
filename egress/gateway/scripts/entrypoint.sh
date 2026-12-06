#!/usr/bin/env bash
set -euo pipefail

SANDBOXES_FILE="${SANDBOXES_FILE:-/etc/egress/sandboxes.json}"
RUNTIME_DIR="${RUNTIME_DIR:-/var/lib/egress}"
LOG_DIR="${LOG_DIR:-/var/log/egress}"

mkdir -p "$RUNTIME_DIR/rules" "$LOG_DIR"

if [[ ! -f "$SANDBOXES_FILE" ]]; then
    echo "ERROR: Missing $SANDBOXES_FILE" >&2
    exit 1
fi

if [[ "$(id -u)" -ne 0 ]]; then
    echo "ERROR: Gateway must run as root inside its container." >&2
    exit 1
fi

if ! command -v nft >/dev/null 2>&1; then
    echo "ERROR: nftables is not installed." >&2
    exit 1
fi

if ! command -v wg >/dev/null 2>&1; then
    echo "ERROR: wireguard-tools is not installed." >&2
    exit 1
fi

if ! command -v dnsmasq >/dev/null 2>&1; then
    echo "ERROR: dnsmasq is not installed (per-sandbox DNS filter). Rebuild the gateway image." >&2
    exit 1
fi

if ! command -v sing-box >/dev/null 2>&1; then
    echo "ERROR: sing-box is not installed." >&2
    exit 1
fi

echo "[gateway] Starting policy controller"
exec python3 /opt/gateway/scripts/controller.py
