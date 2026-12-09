#!/usr/bin/env python3
"""Category files (allowed_*.d/*.conf) and allowed_domains.conf, changed while the sandbox runs.

Run by run_network_tests.py. At each WAITING_FOR_<STEP> line the runner changes
the project allowlist (see CATEGORY_STEPS in run_network_tests.py):

  CATEGORY_ADD      create allowed_domains.d/custom-test.conf  (catfile.nrt.test:9443)
                    and    allowed_ips.d/custom-test.conf      (10.89.77.10:9102)
  CATEGORY_DISABLE  rename both to custom-test.conf.off
  CATEGORY_ENABLE   rename both back to custom-test.conf
  TXT_ADD           append maintxt.nrt.test:9443 to allowed_domains.conf
  RESTORE           remove the category files, restore allowed_domains.conf

Each step polls for up to 8 s, so a missed reload fails instead of passing late.
Servers (remote container): HTTPS 9443 (any SNI), TCP 9102.
"""
import time

from nrt_common import HOST4, _record, tcp, https, finish
import nrt_common

CAT_DOMAIN = "catfile.nrt.test"
TXT_DOMAIN = "maintxt.nrt.test"
CAT_PORT = 9102


def probe_cat_domain(name, want):
    https(name, CAT_DOMAIN, HOST4, 9443, want)


def probe_cat_ip(name, want):
    tcp(name, HOST4, CAT_PORT, want)


def probe_txt_domain(name, want):
    https(name, TXT_DOMAIN, HOST4, 9443, want)


def poll(name, probe, want_allowed, seconds=8):
    """Repeat the probe until it gives want_allowed; record the result and the delay."""
    start = time.time()
    while True:
        before = len(nrt_common.results)
        probe("_probe", want_allowed)
        ok = nrt_common.results.pop() if len(nrt_common.results) > before else False
        if ok or time.time() - start > seconds:
            _record(f"{name} ({time.time() - start:.1f}s)", want_allowed,
                    want_allowed if ok else not want_allowed, "")
            return
        time.sleep(0.5)


def step(marker):
    print(f"WAITING_FOR_{marker}", flush=True)


probe_cat_domain(f"{CAT_DOMAIN}:9443 before (not listed)", False)
probe_cat_ip(f"tcp {HOST4}:{CAT_PORT} before (not listed)", False)
probe_txt_domain(f"{TXT_DOMAIN}:9443 before (not listed)", False)

step("CATEGORY_ADD")
poll(f"{CAT_DOMAIN}:9443 after allowed_domains.d/custom-test.conf created", probe_cat_domain, True)
poll(f"tcp :{CAT_PORT} after allowed_ips.d/custom-test.conf created", probe_cat_ip, True)
probe_txt_domain(f"{TXT_DOMAIN}:9443 (only the category was added)", False)

step("CATEGORY_DISABLE")
poll(f"{CAT_DOMAIN}:9443 after rename to .conf.off", probe_cat_domain, False)
poll(f"tcp :{CAT_PORT} after rename to .conf.off", probe_cat_ip, False)

step("CATEGORY_ENABLE")
poll(f"{CAT_DOMAIN}:9443 after rename back to .conf", probe_cat_domain, True)
poll(f"tcp :{CAT_PORT} after rename back to .conf", probe_cat_ip, True)

step("TXT_ADD")
poll(f"{TXT_DOMAIN}:9443 after line added to allowed_domains.conf", probe_txt_domain, True)
probe_cat_domain(f"{CAT_DOMAIN}:9443 still allowed (category still on)", True)

step("RESTORE")
poll(f"{CAT_DOMAIN}:9443 after category file removed", probe_cat_domain, False)
poll(f"tcp :{CAT_PORT} after category file removed", probe_cat_ip, False)
poll(f"{TXT_DOMAIN}:9443 after allowed_domains.conf restored", probe_txt_domain, False)
finish()
