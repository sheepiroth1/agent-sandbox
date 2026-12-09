#!/usr/bin/env python3
"""CDN cases: names behind a CNAME chain, and several sites on one shared address.

PART 1 - shared CDN address (emulated: remote_server_cdn.py on 10.89.77.20).
One address serves cdn-allowed.nrt.test and cdn-other.nrt.test; like a real CDN,
it serves the site named in the request (Host header, else SNI). Only
cdn-allowed.nrt.test:9480,9481 is listed; 10.89.77.20 is in no IP list. Both
names resolve to 10.89.77.20 through the gateway's DNS.

  a. by name, allowed site          -> allowed
  b. by name, other site            -> denied: cdn-other does not resolve (NXDOMAIN);
                                       connecting anyway with its name is denied by
                                       the SNI / Host check
  c. other site's name on the allowed
     site's address, never looked up -> denied (the SNI is still checked)
  d. by IP, no name                 -> the address was returned for cdn-allowed, so it
                                       passes the address check; with no name to route
                                       by, the CDN itself refuses (421)
  e. domain fronting: allowed SNI,
     other site's Host inside TLS   -> ALLOWED - known limit: the Host is
     encrypted, the gateway sees only the SNI. Real CDNs increasingly refuse
     SNI/Host mismatches; this emulated CDN does not. Only MITM could see it.

PART 2 - allowed names that resolve through a CNAME chain must connect.

DNS answers for these names hold one or more CNAME records and then A records
whose owner is the LAST name in the chain (e.g. files.pythonhosted.org ->
dualstack.python.map.fastly.net -> A ...). Only the name the client asked for
is in the allowlist; the CNAME targets are not. The client sends the asked-for
name in the TLS SNI, so the domain allowlist must match that name.

Real internet (global allowlist, baseline): one name per CDN and chain shape,
taken from a survey of the allowlist (see network_tests.md):
  Fastly 1 hop      files.pythonhosted.org, deb.debian.org, dl-cdn.alpinelinux.org
  Fastly 2 hops     static.crates.io, index.crates.io
  Cloudflare 1 hop  deb.nodesource.com
  Cloudflare 2 hops repo.maven.apache.org
  CloudFront        sh.rustup.rs, production.cloudfront.docker.com
  Azure Front Door  packages.microsoft.com, dotnet.microsoft.com (4 hops)
  Traffic Manager   mcr.microsoft.com
  Akamai            vscode.download.prss.microsoft.com (3 hops)
Local (no internet needed): cname.nrt.test -> cname-target.nrt.test -> 10.89.77.10
(gateway DNS, see run_network_tests.py). Only cname.nrt.test:9470 is listed.

Plain HTTP on port 80 through a CNAME: crl.sectigo.com (CRL, Cloudflare 1 hop).
"""
import socket
import ssl

from nrt_common import HOST4, _record, https, finish

INTERNET = [
    "files.pythonhosted.org", "deb.debian.org", "dl-cdn.alpinelinux.org",
    "static.crates.io", "index.crates.io", "deb.nodesource.com",
    "repo.maven.apache.org", "sh.rustup.rs", "production.cloudfront.docker.com",
    "packages.microsoft.com", "dotnet.microsoft.com", "mcr.microsoft.com",
    "vscode.download.prss.microsoft.com",
]


def tls_by_name(host):
    """What a real client does: resolve the name, connect, send the name as SNI,
    verify the certificate for that name."""
    try:
        ip = socket.gethostbyname(host)
        ctx = ssl.create_default_context()
        with socket.create_connection((ip, 443), 8) as raw, \
                ctx.wrap_socket(raw, server_hostname=host) as s:
            s.sendall(f"HEAD / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
            line = s.recv(60).split(b"\r\n")[0].decode()
        _record(f"cname: https {host}", True, line.startswith("HTTP/"), f"{ip} {line}")
    except Exception as exc:
        _record(f"cname: https {host}", True, False, type(exc).__name__)


def http_by_name(host, path="/"):
    try:
        ip = socket.gethostbyname(host)
        with socket.create_connection((ip, 80), 8) as s:
            s.sendall(f"HEAD {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
            line = s.recv(60).split(b"\r\n")[0].decode()
        _record(f"cname: http {host}:80", True, line.startswith("HTTP/"), f"{ip} {line}")
    except Exception as exc:
        _record(f"cname: http {host}:80", True, False, type(exc).__name__)


# ── Part 1: shared CDN address ───────────────────────────────────────────
CDN4 = "10.89.77.20"
CDN_TLS, CDN_HTTP = 9480, 9481


def cdn(name, ip, port, sni, host, expect_allowed, expect_site=None, tls=True, lookup=None):
    """Connect to ip:port. sni=None: no SNI. host=None: no Host header.
    lookup: a name to resolve first (what a real client does)."""
    if lookup:
        try:
            socket.gethostbyname(lookup)
        except OSError:
            pass
    try:
        with socket.create_connection((ip, port), 4) as raw:
            raw.settimeout(4)
            conn = raw
            if tls:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                conn = ctx.wrap_socket(raw, server_hostname=sni)
            hdr = f"Host: {host}\r\n" if host else ""
            conn.sendall(f"GET / HTTP/1.1\r\n{hdr}Connection: close\r\n\r\n".encode())
            data = b""
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
        body = data.decode(errors="replace").rsplit("\r\n\r\n", 1)[-1].strip()
        ok = body.startswith("cdn-ok") and (expect_site is None or f"site={expect_site}" in body)
        _record(name, expect_allowed, ok, body or "no body")
    except Exception as exc:
        _record(name, expect_allowed, False, type(exc).__name__)


A, O = "cdn-allowed.nrt.test", "cdn-other.nrt.test"
# a. by name, allowed site
cdn("cdn a: https by name, allowed site", CDN4, CDN_TLS, A, A, True, A, lookup=A)
cdn("cdn a: http by name, allowed site", CDN4, CDN_HTTP, None, A, True, A, tls=False, lookup=A)
# b. by name, other site on the same address
cdn("cdn b: https by name, other site", CDN4, CDN_TLS, O, O, False, lookup=O)
cdn("cdn b: http by name, other site", CDN4, CDN_HTTP, None, O, False, tls=False, lookup=O)
# c. look up only the allowed site, then send the other site's name to that address
cdn("cdn c: allowed site's address, other site's SNI", CDN4, CDN_TLS, O, O, False, lookup=A)
cdn("cdn c: allowed site's address, other site's Host", CDN4, CDN_HTTP, None, O, False,
    tls=False, lookup=A)
# b2. the other site does not resolve at all
try:
    socket.gethostbyname(O)
    _record("cdn b: other site does not resolve", False, True, "resolved")
except OSError as exc:
    _record("cdn b: other site does not resolve", False, False, type(exc).__name__)
# d. by IP, no name at all (address learned from the cdn-allowed lookup)
cdn("cdn d: by IP, no SNI, no Host (CDN refuses)", CDN4, CDN_TLS, None, None, False, lookup=A)
# e. domain fronting: allowed SNI outside, other site's Host inside the TLS
cdn("cdn e: KNOWN LIMIT fronting (SNI allowed, Host other)", CDN4, CDN_TLS, A, O, True, O, lookup=A)

# ── Part 2: CNAME chains ─────────────────────────────────────────────────
# Local chain: the asked-for name is listed, the target is not.
try:
    ip = socket.gethostbyname("cname.nrt.test")
    _record("local: cname.nrt.test resolves through its CNAME", True, ip == HOST4, ip)
except Exception as exc:
    _record("local: cname.nrt.test resolves through its CNAME", True, False, type(exc).__name__)
https("local: SNI cname.nrt.test (listed, via CNAME)", "cname.nrt.test", HOST4, 9470, True)
https("local: SNI cname-target.nrt.test (target, not listed)", "cname-target.nrt.test", HOST4, 9470, False)

for host in INTERNET:
    tls_by_name(host)
http_by_name("crl.sectigo.com")
finish()
