#!/usr/bin/env python3
"""Windows host access: the `windows-host` name and the baseline rule @windows-host:8080.

Needs the LLM inference engine running on the Windows host on port 8080.
Checks: the name resolves through the gateway; port 8080 works (real API call);
other Windows host ports are denied.
"""
import json
import socket
import urllib.error
import urllib.request

from nrt_common import _record, finish

try:
    host_ip = socket.gethostbyname("windows-host")
    _record("DNS windows-host resolves", True, True, host_ip)
except Exception as exc:
    host_ip = None
    _record("DNS windows-host resolves", True, False, type(exc).__name__)

def get(url, host_header=None):
    request = urllib.request.Request(url, headers={"Host": host_header} if host_header else {})
    try:
        with urllib.request.urlopen(request, timeout=8) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


# 1. Gateway: port 8080 is allowed. Any HTTP answer proves the connection reached the engine.
#    The Host header is set to the address so the engine's own Host check does not interfere.
try:
    status, body = get("http://windows-host:8080/v1/models", host_header=f"{host_ip}:8080")
    models = [m.get("id") for m in json.loads(body).get("data", [])] if status == 200 else []
    _record("gateway allows windows-host:8080 (real API call)", True, status == 200, f"HTTP {status} models={models}")
except Exception as exc:
    _record("gateway allows windows-host:8080 (real API call)", True, False, f"{type(exc).__name__}: {exc}")

# 2. Engine: accepts the name "windows-host" in the Host header (what Pi sends).
#    Fails with HTTP 403 if the engine's DNS-rebinding protection does not allow the name.
try:
    status, body = get("http://windows-host:8080/v1/models")
    detail = f"HTTP {status}" + ("" if status == 200 else f" {body[:120]!r}")
    _record("engine accepts Host: windows-host (as Pi sends it)", True, status == 200, detail)
except Exception as exc:
    _record("engine accepts Host: windows-host (as Pi sends it)", True, False, f"{type(exc).__name__}: {exc}")

if host_ip:
    # Raw TCP to other ports. A denied connection never returns data.
    for port in (8081, 445, 3389, 22):
        try:
            with socket.create_connection((host_ip, port), 4) as s:
                s.sendall(b"GET / HTTP/1.0\r\n\r\n")
                data = s.recv(20)
            _record(f"tcp windows-host:{port} (not listed)", False, bool(data), repr(data[:20]))
        except Exception as exc:
            _record(f"tcp windows-host:{port} (not listed)", False, False, type(exc).__name__)
finish()
