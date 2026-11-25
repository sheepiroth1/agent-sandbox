#!/usr/bin/env bash
# Prints a WireGuard keypair: private key on line 1, public key on line 2.
# Copied into the gateway image by image-build/egress/build.sh.
# Run with: podman run --rm --entrypoint /opt/gateway/scripts/wg-keygen.sh <gateway-image>
set -euo pipefail

private_key="$(wg genkey)"
public_key="$(printf '%s\n' "$private_key" | wg pubkey)"

printf '%s\n%s\n' "$private_key" "$public_key"
