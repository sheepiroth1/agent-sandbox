#!/usr/bin/env python3
"""IPv6 allowlist entry with several ports.  Rule under test:  [fd00:6e72:7400::10]:9220,9222

Servers: TCP 9220-9222.
"""
from nrt_common import HOST6, tcp, finish

tcp("tcp [v6]:9220 (listed)", HOST6, 9220, True)
tcp("tcp [v6]:9221 (gap)", HOST6, 9221, False)
tcp("tcp [v6]:9222 (listed)", HOST6, 9222, True)
finish()
