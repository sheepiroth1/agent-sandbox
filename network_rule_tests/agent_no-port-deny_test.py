#!/usr/bin/env python3
"""Entries without ports allow nothing (default deny). Replaces agent_domain_all-port_test.py.

Rules under test (no ports):
  noport.nrt.test          *.noport-wild.nrt.test
  10.89.77.11              [fd00:6e72:7400::11]
The remote container also answers on 10.89.77.11 / fd00:6e72:7400::11.
"""
from nrt_common import HOST4, NOPORT4, NOPORT6, https, http, tcp, finish

https("noport.nrt.test:9443 (domain, no port)", "noport.nrt.test", HOST4, 9443, False)
https("noport.nrt.test:443-like 9449 (domain, no port)", "noport.nrt.test", HOST4, 9449, False)
http("http Host=noport.nrt.test:9463", "noport.nrt.test", HOST4, 9463, False)
https("a.noport-wild.nrt.test:9443 (wildcard, no port)", "a.noport-wild.nrt.test", HOST4, 9443, False)
tcp(f"tcp {NOPORT4}:9130 (IPv4, no port)", NOPORT4, 9130, False)
tcp(f"tcp {NOPORT4}:9101 (IPv4, no port)", NOPORT4, 9101, False)
tcp(f"tcp [{NOPORT6}]:9230 (IPv6, no port)", NOPORT6, 9230, False)
# Control: the same server is reachable where a port is listed.
https("single.nrt.test:9443 (control, port listed)", "single.nrt.test", HOST4, 9443, True)
tcp("tcp 10.89.77.10:9101 (control, port listed)", HOST4, 9101, True)
finish()
