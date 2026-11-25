#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
source "${SCRIPT_DIR}/../../paths.env"

podman build --output "type=local,dest=${IMAGE_BUILD_DIR}/packages" \
    -f "${SCRIPT_DIR}/Containerfile" "${SCRIPT_DIR}"

echo "[build] boringtun-cli copied to ${IMAGE_BUILD_DIR}/packages"
