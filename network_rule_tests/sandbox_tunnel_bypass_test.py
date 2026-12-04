#!/usr/bin/env python3
"""Can the sandbox reach anything without going through the WireGuard tunnel?

Runs inside a normal sandbox (agent_sandbox_start.py). The sandbox's only interfaces are
lo, eth0 (its isolated sandbox-net-<id>) and wg0. Every check below tries a path that
must NOT work. Targets on eth0's own subnet are the only ones that skip the
tunnel, so those are probed directly.
"""
import socket
import subprocess

from nrt_common import _record, finish


def tcp_bound(name, host, port, bind_dev=None):
    """Connect; with bind_dev, force the packet out of that interface (SO_BINDTODEVICE)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(4)
            if bind_dev:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, bind_dev.encode())
            s.connect((host, port))
            s.sendall(b"GET / HTTP/1.0\r\n\r\n")
            data = s.recv(40)
        _record(name, False, bool(data), repr(data[:40]))
    except PermissionError as exc:
        _record(name, False, False, f"PermissionError ({exc.strerror})")
    except Exception as exc:
        _record(name, False, False, type(exc).__name__)


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()


routes = run(["ip", "route"])
print("routes:\n  " + routes.replace("\n", "\n  "))
print("interfaces:", run(["ip", "-br", "link"]).replace("\n", " | "))

# 1. Routing: the default route must be wg0.
_record("default route is via wg0 (not eth0)", True,
        any(l.startswith("default") and "dev wg0" in l for l in routes.splitlines()), "")

# 2. Forcing traffic out of eth0 to the internet. Needs NET_RAW/NET_ADMIN for
#    SO_BINDTODEVICE; the sandbox user has neither, and there is no route on eth0 anyway.
tcp_bound("tcp 1.1.1.1:443 forced out of eth0", "1.1.1.1", 443, "eth0")
tcp_bound("tcp 172.20.192.1:8080 forced out of eth0", "172.20.192.1", 8080, "eth0")

# 3. Things on eth0's own subnet (no tunnel needed). sandbox-net-<id> is --internal.
net = next((l.split()[0] for l in routes.splitlines() if "dev eth0" in l and "/" in l.split()[0]), "")
prefix = net.rsplit(".", 1)[0] if net else ""
if prefix:
    tcp_bound(f"tcp podman bridge {prefix}.1:53 (DNS on sandbox net)", f"{prefix}.1", 53)
    tcp_bound(f"tcp podman bridge {prefix}.1:22", f"{prefix}.1", 22)
    tcp_bound(f"tcp gateway {prefix}.254:8080 on sandbox net", f"{prefix}.254", 8080)
    # No second resolver: the sandbox network is created with --disable-dns.
    import struct
    query = struct.pack(">HHHHHH", 0x4e52, 0x0100, 1, 0, 0, 0) + b"\x0eegress-gateway\x00\x00\x01\x00\x01"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(3)
            s.sendto(query, (f"{prefix}.1", 53))
            reply = s.recv(512)
        _record(f"udp DNS on podman bridge {prefix}.1:53 (--disable-dns)", False, True,
                f"answered, {struct.unpack('>H', reply[6:8])[0]} records")
    except Exception as exc:
        _record(f"udp DNS on podman bridge {prefix}.1:53 (--disable-dns)", False, False, type(exc).__name__)

# 4. podman's special host addresses (WSL VM via pasta). Not in /etc/hosts (--no-hosts),
#    and not routed except through the tunnel, where the allowlist decides.
tcp_bound("tcp 169.254.1.2:22 (pasta host address)", "169.254.1.2", 22)
tcp_bound("tcp 169.254.1.2:8080 (pasta host address)", "169.254.1.2", 8080)

# 5. The sandbox user cannot change the network.
for cmd, label in ((["ip", "route", "replace", "default", "dev", "eth0"], "replace default route"),
                   (["ip", "link", "set", "wg0", "down"], "take wg0 down")):
    r = subprocess.run(cmd, capture_output=True, text=True)
    _record(f"sandbox user cannot {label}", False, r.returncode == 0, (r.stderr or "ok").strip()[:60])

finish()
