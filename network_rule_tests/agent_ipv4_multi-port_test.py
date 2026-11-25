#!/usr/bin/env python3
"""IPv4 allowlist entry with several ports.  Rule under test:  10.89.77.10:9120,9122,9124

Servers: TCP 9120-9124.
"""
from nrt_common import HOST4, tcp, finish

tcp("tcp 9120 (listed)", HOST4, 9120, True)
tcp("tcp 9121 (gap)", HOST4, 9121, False)
tcp("tcp 9122 (listed)", HOST4, 9122, True)
tcp("tcp 9123 (gap)", HOST4, 9123, False)
tcp("tcp 9124 (listed)", HOST4, 9124, True)
finish()
