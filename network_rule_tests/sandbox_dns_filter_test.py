#!/usr/bin/env python3
"""The gateway's DNS answers only names in the sandbox's domain allowlist.

Every DNS query on port 53 from the sandbox - to the gateway or to any other
address, over UDP or TCP - is answered by the sandbox's own dnsmasq on the
gateway. Names not in the allowlist get NXDOMAIN; their lookups never leave
the gateway.

Rules under test (network_rule_tests/allowlist/allowed_domains.conf):
  dnsf.nrt.test:9443          exact name only: subdomains must not resolve
  *.dnsf-wild.nrt.test:9443   subdomains only: the apex must not resolve
  github.com:443              (also :22) a real internet name
Test names resolve to 10.89.77.10 in the gateway's DNS (run_network_tests.py),
including sub.dnsf.nrt.test and dnsf-wild.nrt.test, so NXDOMAIN for those can
only come from the filter.
"""
from nrt_common import HOST4, _record, a_records, dns_query, finish


def check(label, name, expect_resolves, qtype="A", **kw):
    try:
        rcode, answers = dns_query(name, qtype, **kw)
        resolves = rcode == "NOERROR" and bool(a_records(answers))
        detail = f"{rcode} {','.join(a_records(answers))}"
        _record(label, expect_resolves, resolves, detail)
    except Exception as exc:
        _record(label, expect_resolves, False, type(exc).__name__)


# Allowed names resolve.
check("allowed exact name resolves (dnsf.nrt.test)", "dnsf.nrt.test", True)
check("allowed wildcard subdomain resolves (a.dnsf-wild.nrt.test)", "a.dnsf-wild.nrt.test", True)
check("allowed internet name resolves (github.com)", "github.com", True)

# Not allowed: NXDOMAIN.
check("unlisted name (unlisted.nrt.test)", "unlisted.nrt.test", False)
check("unlisted internet name (example.com)", "example.com", False)
check("subdomain of an exact-only name (sub.dnsf.nrt.test)", "sub.dnsf.nrt.test", False)
check("apex of a wildcard-only name (dnsf-wild.nrt.test)", "dnsf-wild.nrt.test", False)
try:
    rcode, _ = dns_query("example.com")
    _record("unlisted name answer is NXDOMAIN", True, rcode == "NXDOMAIN", rcode)
except Exception as exc:
    _record("unlisted name answer is NXDOMAIN", True, False, type(exc).__name__)

# Another resolver address and TCP: still the sandbox's filter, not a bypass.
check("query to 1.1.1.1:53, unlisted name", "example.com", False, server="1.1.1.1")
check("query to 1.1.1.1:53, allowed name", "github.com", True, server="1.1.1.1")
check("query to a test server :53, allowed name", "dnsf.nrt.test", True, server=HOST4)
check("query over TCP, unlisted name", "example.com", False, tcp=True)
check("query over TCP, allowed name", "github.com", True, tcp=True)

# No ECH keys (HTTPS/SVCB records are empty), also for allowed names.
for qtype in ("HTTPS", "SVCB"):
    try:
        rcode, answers = dns_query("github.com", qtype)
        records = [a for a in answers if a[0] in (64, 65)]
        _record(f"no {qtype} record for github.com", True, not records, f"{rcode} records={len(records)}")
    except Exception as exc:
        _record(f"no {qtype} record for github.com", True, False, type(exc).__name__)
finish()
