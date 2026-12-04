#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

source "${SCRIPT_DIR}/../../paths.env"

if [[ ! -f "${IMAGE_BUILD_DIR}/packages/boringtun-cli" ]]; then
    echo "ERROR: packages/boringtun-cli not found." >&2
    echo "Build it first with:" >&2
    echo "  cd ~/agent-sandbox/image_build/boringtun_cli && ./build.sh" >&2
    exit 1
fi

if ! ls "${IMAGE_BUILD_DIR}"/packages/sing-box_*_linux_amd64.deb >/dev/null 2>&1; then
    echo "ERROR: sing-box .deb package not found in packages/." >&2
    echo "Download the sing-box linux-amd64 .deb and place it at:" >&2
    echo "  ${IMAGE_BUILD_DIR}/packages/sing-box_<version>_linux_amd64.deb" >&2
    exit 1
fi

# The image keeps all gateway scripts in one folder (/opt/gateway/scripts).
# On the host they live in gateway/ (shared), sing-box/ and wireguard/.
SCRIPTS_DEST="${SCRIPT_DIR}/scripts"
rm -rf "$SCRIPTS_DEST"
mkdir -p "$SCRIPTS_DEST"
trap 'rm -rf "$SCRIPTS_DEST"' EXIT

for SCRIPTS_SRC in "${GATEWAY_DIR}/scripts" "${SINGBOX_DIR}/scripts" "${WIREGUARD_DIR}/scripts"; do
    if [[ ! -d "$SCRIPTS_SRC" ]]; then
        echo "ERROR: gateway scripts not found at ${SCRIPTS_SRC}" >&2
        exit 1
    fi
    # Files only: skip folders such as __pycache__ left by running the scripts.
    find "$SCRIPTS_SRC" -maxdepth 1 -type f -exec cp {} "$SCRIPTS_DEST"/ \;
done
# Shared merge module lives in helper_scripts/ (not egress); copy it flat so
# controller.py / singbox_loader.py import it as a sibling in /opt/gateway/scripts/.
cp "${AGENT_SANDBOX_ROOT}/helper_scripts/merge_allowlist.py" "$SCRIPTS_DEST"/
rm -rf "$SCRIPTS_DEST/__pycache__"

echo "[build] Building egress gateway image: ${GATEWAY_IMAGE}"

podman build \
    -t "${GATEWAY_IMAGE}" \
    -f "${SCRIPT_DIR}/Containerfile" \
    "${IMAGE_BUILD_DIR}"

echo ""
echo "[build] Done. Image: ${GATEWAY_IMAGE}"

# ── Gateway WireGuard keypair ──────────────────────────────────────────────
# Kept on the host, never in the image, and reused across rebuilds so that
# running sandboxes keep working after the image is rebuilt.
WG_KEYS_DIR="${WIREGUARD_DIR}/keys"
GATEWAY_KEY="${WG_KEYS_DIR}/gateway.key"
GATEWAY_PUB="${WG_KEYS_DIR}/gateway.pub"

mkdir -p "$WG_KEYS_DIR"
chmod 700 "$WG_KEYS_DIR"

echo ""
if [[ -s "$GATEWAY_KEY" && -s "$GATEWAY_PUB" ]]; then
    echo "[build] Gateway WireGuard key already exists in ${WG_KEYS_DIR}/"
    echo "        The existing key is reused (gateway.key, gateway.pub)."
else
    KEYPAIR="$(podman run --rm --network none \
        --entrypoint /opt/gateway/scripts/wg_keygen.sh "${GATEWAY_IMAGE}")"
    PRIV="$(sed -n 1p <<<"$KEYPAIR")"
    PUB="$(sed -n 2p <<<"$KEYPAIR")"
    if [[ -z "$PRIV" || -z "$PUB" ]]; then
        echo "ERROR: WireGuard key generation returned empty output." >&2
        exit 1
    fi
    (umask 077; printf '%s\n' "$PRIV" > "$GATEWAY_KEY")
    printf '%s\n' "$PUB" > "$GATEWAY_PUB"
    echo "[build] Generated a new gateway WireGuard key in ${WG_KEYS_DIR}/"
    echo "        (gateway.key, gateway.pub). Later builds reuse this key."
fi
chmod 600 "$GATEWAY_KEY"

echo ""
echo "To generate a new gateway key, delete the old key and run build.sh again:"
echo "  rm ${GATEWAY_KEY} ${GATEWAY_PUB}"
echo "  ${SCRIPT_DIR}/build.sh"
echo "WARNING: a new gateway key breaks the WireGuard connection of sandbox"
echo "         containers that are running. Restart the gateway, then restart"
echo "         each sandbox so it gets the new key."

echo ""
echo "To start the gateway:"
echo "  ~/agent-sandbox/egress/gateway/start_gateway.py"
