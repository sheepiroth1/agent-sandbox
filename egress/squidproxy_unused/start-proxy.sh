#!/usr/bin/env bash
set -euo pipefail

source "${HOME}/agent-container/paths.env"

PROJECT_DIR="$(realpath "${1:-$(pwd)}")"
PROJECT_NAME="$(printf '%s' "$PROJECT_DIR" | sed 's|^/||; s|[/\\:]|-|g')"
SESSION_DIR_NAME="--${PROJECT_NAME}--"

BASELINE_DIR="${SQUIDPROXY_ROOT}/baseline"
SESSION_SQUIDPROXY_DIR="${SQUIDPROXY_PROJECT_DIR}/${SESSION_DIR_NAME}"
RUNTIME_DIR="${SQUIDPROXY_RUNTIME_DIR}/${SESSION_DIR_NAME}"

EGRESS_NETWORK="agent-egress"
INTERNAL_NETWORK="agent-internal-${PROJECT_NAME}"
PROXY_CONTAINER="egress-${PROJECT_NAME}"
PROXY_IMAGE="agent-egress"

die() {
    echo "ERROR: $*" >&2
    exit 1
}

# Prepare policy directories.
mkdir -p "$BASELINE_DIR" "$SESSION_SQUIDPROXY_DIR" "$RUNTIME_DIR"

for file in domains.txt ips.txt ssl_bump_exceptions.txt; do
    touch "${BASELINE_DIR}/${file}" "${SESSION_SQUIDPROXY_DIR}/${file}"
done

# Merge baseline and project-specific policy, ignoring comments and blanks.
merge_policy() {
    local filename="$1"
    local output="$2"
    echo "merging policy ${filename} ${output}"

    {
        for file in \
            "${BASELINE_DIR}/${filename}" \
            "${SESSION_SQUIDPROXY_DIR}/${filename}"; do
            sed 's/[[:space:]]*#.*$//' "$file"
        done
    } | awk 'NF {print $1}' | sort -u > "$output"
}

merge_policy domains.txt "${RUNTIME_DIR}/allowed_domains.txt"
merge_policy ips.txt "${RUNTIME_DIR}/allowed_ips.txt"
merge_policy ssl_bump_exceptions.txt "${RUNTIME_DIR}/ssl_bump_exceptions.txt"

# Validate domain names and IPv4 addresses/CIDRs.
python3 - "${RUNTIME_DIR}" <<'PY'
import ipaddress
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
domain_re = re.compile(
    r"^\.?(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)"
    r"(?:\.(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?))*\.?$"
)

for line in (root / "allowed_domains.txt").read_text().splitlines():
    if not domain_re.fullmatch(line) or len(line.lstrip(".").rstrip(".")) > 253:
        raise SystemExit(f"Invalid domain policy entry: {line!r}")

for line in (root / "allowed_ips.txt").read_text().splitlines():
    try:
        network = ipaddress.ip_network(line, strict=False)
    except ValueError:
        raise SystemExit(f"Invalid IP policy entry: {line!r}")
    if network.version != 4:
        raise SystemExit(f"IPv6 policy entry is unsupported: {line!r}")
PY

# Create the shared external network.
if ! podman network exists "$EGRESS_NETWORK"; then
    podman network create "$EGRESS_NETWORK"
fi

# Create an isolated internal network for this project.
if ! podman network exists "$INTERNAL_NETWORK"; then
    podman network create --internal "$INTERNAL_NETWORK"
else
    internal="$(podman network inspect --format '{{.Internal}}' "$INTERNAL_NETWORK")"
    [[ "$internal" == "true" ]] ||
        die "Existing network $INTERNAL_NETWORK is not internal."
fi

# Build the Squid image once, if it doesn't exist.
if ! podman image exists "$PROXY_IMAGE"; then
    podman build \
        -t "$PROXY_IMAGE" \
        -f "${DOCKERFILE_ROOT}/egress/Dockerfile" \
        "$SQUIDPROXY_ROOT"
fi


if [[ ! -f "${SQUIDPROXY_ROOT}/ssl_db/index.txt" ]]; then
    podman run --rm \
        -u root \
        -v "${SQUIDPROXY_ROOT}:/squid-data:rw,Z" \
        "$PROXY_IMAGE" \
        /usr/lib/squid/security_file_certgen -c \
            -s /squid-data/ssl_db \
            -M 4MB

    podman run --rm \
        -u root \
        -v "${SQUIDPROXY_ROOT}/ssl_db:/var/spool/squid/ssl_db:rw" \
        "$PROXY_IMAGE" \
        chown -R proxy:proxy /var/spool/squid/ssl_db
fi

# Create the proxy with the external network first, so it has external routing.
if ! podman container exists "$PROXY_CONTAINER"; then
    podman run -d \
        --name "$PROXY_CONTAINER" \
        --network "$EGRESS_NETWORK" \
        --restart=unless-stopped \
        -v "${SQUIDPROXY_ROOT}/squid.conf:/etc/squid/squid.conf:ro,Z" \
        -v "${RUNTIME_DIR}/allowed_domains.txt:/etc/squid/allowed_domains.txt:ro" \
        -v "${RUNTIME_DIR}/allowed_ips.txt:/etc/squid/allowed_ips.txt:ro" \
        -v "${RUNTIME_DIR}/ssl_bump_exceptions.txt:/etc/squid/ssl_bump_exceptions.txt:ro" \
        -v "${SQUIDPROXY_ROOT}/ssl_db:/var/spool/squid/ssl_db:rw,Z" \
        -v "${SQUIDPROXY_ROOT}/ca/:/etc/squid/ca:ro,Z" \
        "$PROXY_IMAGE"
fi

# Attach this proxy to its project's internal network.
networks="$(podman inspect --format '{{json .NetworkSettings.Networks}}' "$PROXY_CONTAINER")"

if ! grep -Fq "\"${INTERNAL_NETWORK}\"" <<< "$networks"; then
    podman network connect --alias egress-proxy "$INTERNAL_NETWORK" "$PROXY_CONTAINER"
fi

# Start an existing stopped proxy if necessary.
running="$(podman inspect --format '{{.State.Running}}' "$PROXY_CONTAINER")"
if [[ "$running" != "true" ]]; then
    podman start "$PROXY_CONTAINER" >/dev/null
else
    # Reload the effective policy; restart if reconfiguration fails.
    if ! podman exec "$PROXY_CONTAINER" \
        squid -k reconfigure -f /etc/squid/squid.conf; then
        podman restart "$PROXY_CONTAINER" >/dev/null
    fi
fi

echo "Project:          $PROJECT_DIR"
echo "Session policy:   $SESSION_DIR_NAME"
echo "Internal network: $INTERNAL_NETWORK"
echo "Proxy container:  $PROXY_CONTAINER"
echo "Proxy URL:        http://egress-proxy:3128"
