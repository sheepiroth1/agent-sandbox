#!/usr/bin/env bash
# Diagnostic: does IPv6 UDP fail only when sent immediately after the sandbox starts?
# Alternates rounds: send at once vs. wait 1 s first. Also shows the gateway's
# IPv6 neighbor entry for the remote server.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"
python3 - <<'PY'
import run_network_tests as r
r.start_remote(); r.install_allowlist()
PY
cat > "$HERE/diag_udp6_probe.py" <<'PY'
import socket, sys, time
time.sleep(float(sys.argv[1]))
s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM); s.settimeout(0.5)
start = time.time()
for attempt in range(1, 9):
    s.sendto(b"ping", ("fd00:6e72:7400::10", 9201))
    try:
        s.recvfrom(100); print(f"delay={sys.argv[1]}s: reply after {attempt} send(s)"); break
    except socket.timeout:
        pass
else:
    print(f"delay={sys.argv[1]}s: NO reply after 8 sends")
PY
for delay in 0 1 0 1 0 1; do
  python3 ../agent_sandbox_start.py --harness pi --bypass-sandbox-dir-check --ipv6 --exec "python3 diag_udp6_probe.py $delay" 2>&1 | grep -v '^\[sandbox\]'
done
echo "== gateway neighbor entry for remote"
podman exec egress-gateway ip -6 neigh show fd00:6e72:7400::10
rm -f "$HERE/diag_udp6_probe.py"
python3 - <<'PY'
import run_network_tests as r
r.clean_up_files(); r.stop_remote()
PY
rm -rf __pycache__
