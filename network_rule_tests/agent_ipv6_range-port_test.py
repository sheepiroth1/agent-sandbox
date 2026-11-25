#!/usr/bin/env python3
"""IPv6 allowlist entry with a port range.  Rule under test:  [fd00:6e72:7400::10]:9210-9212

Servers: TCP 9209-9213.
"""
from nrt_common import HOST6, tcp, finish

tcp("tcp [v6]:9209 (below range)", HOST6, 9209, False)
tcp("tcp [v6]:9210 (range start)", HOST6, 9210, True)
tcp("tcp [v6]:9211 (inside range)", HOST6, 9211, True)
tcp("tcp [v6]:9212 (range end)", HOST6, 9212, True)
tcp("tcp [v6]:9213 (above range)", HOST6, 9213, False)
finish()
