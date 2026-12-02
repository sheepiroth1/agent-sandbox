#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<EOF
Usage: $(basename "$0") [container-name]

Stop and remove the egress gateway container.

Arguments:
  container-name   Name of the gateway container (default: egress-gateway)
EOF
    exit 0
}

if [[ "${1:-}" == "-h" ]] || [[ "${1:-}" == "--help" ]]; then
    usage
fi

GATEWAY_CONTAINER="${1:-egress-gateway}"

echo "[gateway] Stopping ${GATEWAY_CONTAINER}"
podman stop "$GATEWAY_CONTAINER" 2>/dev/null || true
podman rm -f "$GATEWAY_CONTAINER" 2>/dev/null || true
echo "[gateway] Stopped"
