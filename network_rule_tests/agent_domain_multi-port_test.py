#!/usr/bin/env python3
"""Domain allowlist entry with several ports.  Rule under test:  multi.nrt.test:9460,9462

Servers (host): HTTPS 9460-9462, plain HTTP 9463.
Also checks plain HTTP, where the gateway reads the domain from the Host header:
multi.nrt.test:9463 is not listed, http.nrt.test:9463 is.
"""
from nrt_common import HOST4, https, http, finish

https("multi.nrt.test:9460 (listed)", "multi.nrt.test", HOST4, 9460, True)
https("multi.nrt.test:9461 (gap)", "multi.nrt.test", HOST4, 9461, False)
https("multi.nrt.test:9462 (listed)", "multi.nrt.test", HOST4, 9462, True)
http("http Host=http.nrt.test:9463 (listed)", "http.nrt.test", HOST4, 9463, True)
http("http Host=multi.nrt.test:9463 (not listed)", "multi.nrt.test", HOST4, 9463, False)
finish()
