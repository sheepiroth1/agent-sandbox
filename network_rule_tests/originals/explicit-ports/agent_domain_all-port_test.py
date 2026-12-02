#!/usr/bin/env python3
"""Domain allowlist entry without ports = all ports.  Rule under test:  anyport.nrt.test

Servers: HTTPS 9443, 9449-9453, 9460-9462 (ports no other rule gives this name).
"""
from nrt_common import HOST4, https, http, finish

https("anyport.nrt.test:9443", "anyport.nrt.test", HOST4, 9443, True)
https("anyport.nrt.test:9449", "anyport.nrt.test", HOST4, 9449, True)
https("anyport.nrt.test:9461", "anyport.nrt.test", HOST4, 9461, True)
http("http Host=anyport.nrt.test:9463", "anyport.nrt.test", HOST4, 9463, True)
https("sub.anyport.nrt.test:9443 (exact rule, no subdomains)", "sub.anyport.nrt.test", HOST4, 9443, False)
finish()
