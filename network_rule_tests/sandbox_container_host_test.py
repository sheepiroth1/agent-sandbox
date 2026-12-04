#!/usr/bin/env python3
"""Container host access: host.containers.internal / host.docker.internal and @container-host:<port>.

The runner starts two TCP servers on the container host (listening on 0.0.0.0): 9301 is
listed in the test allowlist as @container-host:9301, 9302 is not. The expected address
is passed as argv[1]: the stand-in 198.18.0.2 that the gateway gives sandboxes for
the container host (sing-box cannot route link-local 169.254.1.2 itself).
"""
import socket
import sys

from nrt_common import _record, tcp, finish

EXPECTED_IP = sys.argv[1]

for name in ("host.containers.internal", "host.docker.internal"):
    try:
        ip = socket.gethostbyname(name)
        _record(f"DNS {name} -> Container host", True, ip == EXPECTED_IP, ip)
    except Exception as exc:
        _record(f"DNS {name} -> Container host", True, False, type(exc).__name__)

tcp("tcp host.docker.internal:9301 (@container-host:9301 listed)", EXPECTED_IP, 9301, True)
tcp("tcp host.containers.internal:9302 (not listed)", EXPECTED_IP, 9302, False)
tcp("tcp Container host :22 (not listed)", EXPECTED_IP, 22, False)
# The real link-local address must not work directly (sing-box drops it).
tcp("tcp 169.254.1.2:9301 directly", "169.254.1.2", 9301, False)
finish()
