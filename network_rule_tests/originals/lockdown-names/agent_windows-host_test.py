#!/usr/bin/env python3
"""Windows host access: the name host.docker.internal and the baseline rule @windows-host:8080.

Needs the LLM inference engine running on the Windows host on port 8080.
Checks: /etc/hosts holds only loopback names (container runs with --no-hosts);
host.docker.internal resolves through the gateway to the Windows host; port 8080
works with a real API call, using the same Host header Pi sends; other ports are denied.
"""
import json
import socket
import urllib.error
import urllib.request

from nrt_common import _record, finish

NAME = "host.docker.internal"
PODMAN_HOST_ADDR = "169.254.1.2"   # what podman's /etc/hosts would map the name to (the WSL VM)

try:
    hosts = open("/etc/hosts").read()
except OSError:
    hosts = ""
_record("/etc/hosts has no host.docker.internal entry (--no-hosts)", True, NAME not in hosts,
        "loopback only" if NAME not in hosts else "entry present")

try:
    host_ip = socket.gethostbyname(NAME)
    _record(f"DNS {NAME} resolves via the gateway", True, host_ip != PODMAN_HOST_ADDR, host_ip)
except Exception as exc:
    host_ip = None
    _record(f"DNS {NAME} resolves via the gateway", True, False, type(exc).__name__)

try:
    localhost = socket.gethostbyname("localhost")
    _record("localhost still resolves", True, localhost == "127.0.0.1", localhost)
except Exception as exc:
    _record("localhost still resolves", True, False, type(exc).__name__)

# Same request Pi makes: Host header is host.docker.internal:8080.
url = f"http://{NAME}:8080/v1/models"
try:
    with urllib.request.urlopen(url, timeout=8) as resp:
        models = [m.get("id") for m in json.load(resp).get("data", [])]
    _record(f"GET {url} (as Pi sends it)", True, bool(models), f"HTTP 200 models={models}")
except urllib.error.HTTPError as exc:
    _record(f"GET {url} (as Pi sends it)", True, False, f"HTTP {exc.code} {exc.read()[:100]!r}")
except Exception as exc:
    _record(f"GET {url} (as Pi sends it)", True, False, f"{type(exc).__name__}: {exc}")

if host_ip:
    # Raw TCP to other ports. A denied connection never returns data.
    for port in (8081, 445, 3389, 22):
        try:
            with socket.create_connection((host_ip, port), 4) as s:
                s.sendall(b"GET / HTTP/1.0\r\n\r\n")
                data = s.recv(20)
            _record(f"tcp {NAME}:{port} (not listed)", False, bool(data), repr(data[:20]))
        except Exception as exc:
            _record(f"tcp {NAME}:{port} (not listed)", False, False, type(exc).__name__)
finish()
