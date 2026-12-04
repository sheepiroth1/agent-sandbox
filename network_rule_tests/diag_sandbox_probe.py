#!/usr/bin/env python3
"""Diagnostic run inside the sandbox: one TCP probe per argument host:port (IPv6 as [addr]:port)."""
import socket
import sys

for target in sys.argv[1:]:
    host, port = target.rsplit(":", 1)
    host = host.strip("[]")
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(4)
            s.connect((host, int(port)))
            print(target, "->", s.recv(60))
    except Exception as exc:
        print(target, "->", type(exc).__name__)
