#!/usr/bin/env python3
"""Domain allowlist entry with one port.  Rule under test:  single.nrt.test:9443

The client connects to the host IP and sends the domain as TLS SNI (what a real
client does after DNS). Servers (host): HTTPS 9443-9444.
"""
from nrt_common import HOST4, https, finish

https("single.nrt.test:9443 (listed)", "single.nrt.test", HOST4, 9443, True)
https("single.nrt.test:9444 (wrong port)", "single.nrt.test", HOST4, 9444, False)
https("other.nrt.test:9443 (domain not listed)", "other.nrt.test", HOST4, 9443, False)
https("sub.single.nrt.test:9443 (exact rule, no subdomains)", "sub.single.nrt.test", HOST4, 9443, False)
https("*.wild.nrt.test -> a.wild.nrt.test:9443", "a.wild.nrt.test", HOST4, 9443, True)
https("*.wild.nrt.test -> wild.nrt.test:9443 (apex)", "wild.nrt.test", HOST4, 9443, False)
finish()
