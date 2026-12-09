#!/usr/bin/env python3
"""Sandbox started WITHOUT --ipv6: IPv6 must be unusable, even to an allowlisted address.

Run by run_network_tests.py with ipv6=False. Rule [fd00:6e72:7400::10]:9201 is listed.
"""
from nrt_common import HOST4, HOST6, tcp, finish

tcp("tcp [v6]:9201 (listed, but IPv6 is off)", HOST6, 9201, False)
tcp("tcp v4 9101 (control, still allowed)", HOST4, 9101, True)
finish()
