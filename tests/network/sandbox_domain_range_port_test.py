#!/usr/bin/env python3
"""Domain allowlist entry with a port range.  Rule under test:  range.nrt.test:9450-9452

Servers (host): HTTPS 9449-9453.
"""
from nrt_common import HOST4, https, finish

https("range.nrt.test:9449 (below range)", "range.nrt.test", HOST4, 9449, False)
https("range.nrt.test:9450 (range start)", "range.nrt.test", HOST4, 9450, True)
https("range.nrt.test:9451 (inside range)", "range.nrt.test", HOST4, 9451, True)
https("range.nrt.test:9452 (range end)", "range.nrt.test", HOST4, 9452, True)
https("range.nrt.test:9453 (above range)", "range.nrt.test", HOST4, 9453, False)
https("other.nrt.test:9451 (domain not listed)", "other.nrt.test", HOST4, 9451, False)
finish()
