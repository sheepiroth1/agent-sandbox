#!/usr/bin/env python3
"""IPv4 allowlist entry with one port.  Rule under test:  10.89.77.10:9101

Servers: TCP 9101-9103, UDP 9101-9102.
"""
from nrt_common import HOST4, tcp, udp, finish

tcp("tcp 9101 (listed)", HOST4, 9101, True)
udp("udp 9101 (listed; rules are protocol-agnostic)", HOST4, 9101, True)
tcp("tcp 9102 (not listed)", HOST4, 9102, False)
tcp("tcp 9103 (not listed)", HOST4, 9103, False)
udp("udp 9102 (not listed)", HOST4, 9102, False)
finish()
