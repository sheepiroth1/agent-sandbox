#!/usr/bin/env python3
"""Protocol in a rule: /tcp, /udp, /tcp,udp. No protocol = allows nothing.

Rules under test (tests/network/allowlist/):
  allowed_domains.conf  proto-tcp.nrt.test:9140/tcp
                        proto-udp.nrt.test:9141/udp
                        proto-tls.nrt.test:9449/tcp      (HTTPS: sing-box rule with network tcp)
  allowed_ips.conf      10.89.77.10:9142/tcp
                        10.89.77.10:9143/udp
                        10.89.77.10:9144/tcp,udp
                        10.89.77.10:9145             (no protocol)
The names resolve to 10.89.77.10. Servers: TCP and UDP 9140-9145, HTTPS 9449.
"""
from nrt_common import HOST4, https, resolve, tcp, udp, finish

# Domain rules: the addresses the DNS lookup returned are reachable only on the
# rule's protocol.
resolve("proto-tcp.nrt.test")
resolve("proto-udp.nrt.test")
tcp("proto-tcp.nrt.test tcp 9140 (rule /tcp)", HOST4, 9140, True)
udp("proto-tcp.nrt.test udp 9140 (rule /tcp)", HOST4, 9140, False)
udp("proto-udp.nrt.test udp 9141 (rule /udp)", HOST4, 9141, True)
tcp("proto-udp.nrt.test tcp 9141 (rule /udp)", HOST4, 9141, False)
https("proto-tls.nrt.test:9449 over TCP (rule /tcp)", "proto-tls.nrt.test", HOST4, 9449, True)

# IP rules.
tcp("ip tcp 9142 (rule /tcp)", HOST4, 9142, True)
udp("ip udp 9142 (rule /tcp)", HOST4, 9142, False)
udp("ip udp 9143 (rule /udp)", HOST4, 9143, True)
tcp("ip tcp 9143 (rule /udp)", HOST4, 9143, False)
tcp("ip tcp 9144 (rule /tcp,udp)", HOST4, 9144, True)
udp("ip udp 9144 (rule /tcp,udp)", HOST4, 9144, True)
tcp("ip tcp 9145 (no protocol: denied)", HOST4, 9145, False)
udp("ip udp 9145 (no protocol: denied)", HOST4, 9145, False)
finish()
