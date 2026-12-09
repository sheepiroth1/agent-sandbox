#!/usr/bin/env python3
"""IPv6 allowlist entry with one port.  Rule under test:  [fd00:6e72:7400::10]:9201

The sandbox must be started with --ipv6. Servers: TCP 9201-9202, UDP 9201-9202.
"""
from nrt_common import HOST6, tcp, udp, finish

tcp("tcp [v6]:9201 (listed)", HOST6, 9201, True)
udp("udp [v6]:9201 (listed)", HOST6, 9201, True)
tcp("tcp [v6]:9202 (not listed)", HOST6, 9202, False)
udp("udp [v6]:9202 (not listed)", HOST6, 9202, False)
finish()
