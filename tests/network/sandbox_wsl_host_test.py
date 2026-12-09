#!/usr/bin/env python3
"""WSL host access: the name <hostname>.local and the baseline rule @wsl-host:8080.

Needs the LLM inference engine running on the WSL host (Windows) on port 8080.
The runner passes the expected name and address as argv[1] and argv[2].
"""
import json
import socket
import sys
import urllib.error
import urllib.request

from nrt_common import _record, finish

NAME, EXPECTED_IP = sys.argv[1], sys.argv[2]

try:
    hosts = open("/etc/hosts").read()
except OSError:
    hosts = ""
_record("/etc/hosts holds no host names besides loopback and its own", True,
        all(n not in hosts for n in (NAME, "host.docker.internal", "host.containers.internal")),
        "loopback + own hostname only")

try:
    host_ip = socket.gethostbyname(NAME)
    _record(f"DNS {NAME} -> WSL host", True, host_ip == EXPECTED_IP, host_ip)
except Exception as exc:
    host_ip = None
    _record(f"DNS {NAME} -> WSL host", True, False, type(exc).__name__)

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
    for port in (8081, 445, 3389, 22):
        try:
            with socket.create_connection((host_ip, port), 4) as s:
                s.sendall(b"GET / HTTP/1.0\r\n\r\n")
                data = s.recv(20)
            _record(f"tcp {NAME}:{port} (not listed)", False, bool(data), repr(data[:20]))
        except Exception as exc:
            _record(f"tcp {NAME}:{port} (not listed)", False, False, type(exc).__name__)
finish()
