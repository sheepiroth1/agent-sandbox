#!/usr/bin/env python3
"""IPv4 allowlist entry with a port range.  Rule under test:  10.89.77.10:9110-9112

Servers: TCP 9109-9113, UDP 9110, 9113.
"""
from nrt_common import HOST4, tcp, udp, finish

tcp("tcp 9109 (below range)", HOST4, 9109, False)
tcp("tcp 9110 (range start)", HOST4, 9110, True)
tcp("tcp 9111 (inside range)", HOST4, 9111, True)
tcp("tcp 9112 (range end)", HOST4, 9112, True)
tcp("tcp 9113 (above range)", HOST4, 9113, False)
udp("udp 9110 (inside range)", HOST4, 9110, True)
udp("udp 9113 (above range)", HOST4, 9113, False)
finish()
