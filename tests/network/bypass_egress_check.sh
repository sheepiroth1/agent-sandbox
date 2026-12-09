#!/usr/bin/env bash
# Manual check of agent_sandbox_start.py --bypass-egress (plain podman networking, no gateway).
# Starts two web servers on the WSL host (one on 0.0.0.0, one on 127.0.0.1), then probes
# from a --bypass-egress sandbox. Run from anywhere: bash bypass_egress_check.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
A="$(dirname "$(dirname "$HERE")")"   # tests/network -> the repo
python3 -m http.server 9876 --bind 0.0.0.0 >/dev/null 2>&1 & S1=$!
python3 -m http.server 9877 --bind 127.0.0.1 >/dev/null 2>&1 & S2=$!
trap 'kill $S1 $S2 2>/dev/null; rm -f "$HERE/_bypass_probe.py"' EXIT
sleep 1
cat > "$HERE/_bypass_probe.py" <<'PY'
import socket


def probe(host, port):
    try:
        with socket.create_connection((host, port), 3) as s:
            s.sendall(b"GET / HTTP/1.0\r\n\r\n")
            return s.recv(12).decode(errors="replace").strip() or "connected, no data"
    except Exception as exc:
        return type(exc).__name__


try:
    hosts = [l for l in open("/etc/hosts").read().splitlines() if "host." in l]
except OSError as exc:
    hosts = [type(exc).__name__]
gw = next((l.split()[2] for l in open("/proc/net/route").read().splitlines()[1:]
           if l.split()[1] == "00000000"), None)
gw = socket.inet_ntoa(bytes.fromhex(gw)[::-1]) if gw else "none"
print("/etc/hosts host entries:", hosts)
print("default gateway:", gw)
for label, host, port in (
        ("WSL 0.0.0.0 service via host.containers.internal", "host.containers.internal", 9876),
        ("WSL 127.0.0.1 service via host.containers.internal", "host.containers.internal", 9877),
        (f"WSL 0.0.0.0 service via default gateway {gw}", gw, 9876),
        (f"WSL 127.0.0.1 service via default gateway {gw}", gw, 9877),
        ("Windows engine 172.20.192.1:8080", "172.20.192.1", 8080),
        ("internet github.com:443", "github.com", 443)):
    print(f"{label:<55} -> {probe(host, port)}")
PY
cd "$HERE"
python3 "$A/agent_sandbox_start.py" --harness pi --bypass-sandbox-dir-check --bypass-egress --exec "python3 _bypass_probe.py" </dev/null
