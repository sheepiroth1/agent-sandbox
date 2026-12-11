#!/usr/bin/env python3
"""Emulated CDN edge: one address serves several customer sites.

Like a real CDN, it picks the site from the request, not from the address:
  - TLS ports: the site is the HTTP Host header if present, else the TLS SNI
    (a CDN that allows domain fronting routes by Host)
  - HTTP ports: the site is the Host header
A site that is not a customer gets 421 Misdirected Request.

Replies 'cdn-ok site=<site> sni=<sni> host=<host>' so the test can see which
site was served and what the client sent.

Usage: remote_server_cdn.py [--bind ADDR] [--tls PORT ...] [--http PORT ...]
"""
import argparse
import http.server
import ssl
import subprocess
import tempfile
import threading
from pathlib import Path

SITES = {"cdn-allowed.nrt.test", "cdn-other.nrt.test"}


def make_cert(directory):
    cert, key = Path(directory) / "cert.pem", Path(directory) / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=nrt-cdn", "-keyout", str(key), "-out", str(cert)],
        check=True, capture_output=True,
    )
    return cert, key


def handler_for(port):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            sni = getattr(self.connection, "nrt_sni", None) or ""
            host = (self.headers.get("Host") or "").split(":")[0].lower()
            site = host or sni
            if site in SITES:
                body = f"cdn-ok site={site} sni={sni} host={host}\n".encode()
                self.send_response(200)
            else:
                body = f"cdn-misdirected site={site} sni={sni} host={host}\n".encode()
                self.send_response(421)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def serve_tls(bind, port, cert, key):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)

    def remember_sni(sock, server_name, _ctx):
        sock.nrt_sni = (server_name or "").lower()

    ctx.sni_callback = remember_sni

    class TLSServer(http.server.ThreadingHTTPServer):
        def finish_request(self, request, client_address):
            # The TLS handshake runs here, in the connection's own thread, with
            # a timeout: a client that stops mid-handshake (e.g. the gateway cut
            # its connection when a rule was removed) blocks only itself.
            request.settimeout(10)
            try:
                tls = ctx.wrap_socket(request, server_side=True)
            except (ssl.SSLError, OSError):
                return
            self.RequestHandlerClass(tls, client_address, self)

    TLSServer((bind, port), handler_for(port)).serve_forever()


def serve_http(bind, port):
    http.server.ThreadingHTTPServer((bind, port), handler_for(port)).serve_forever()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--tls", type=int, nargs="*", default=[])
    parser.add_argument("--http", type=int, nargs="*", default=[])
    args = parser.parse_args()
    cert, key = make_cert(tempfile.mkdtemp(prefix="nrt-cdn-"))
    for port in args.tls:
        threading.Thread(target=serve_tls, args=(args.bind, port, cert, key), daemon=True).start()
    for port in args.http:
        threading.Thread(target=serve_http, args=(args.bind, port), daemon=True).start()
    print(f"[cdn] {args.bind} tls={args.tls} http={args.http} sites={sorted(SITES)}", flush=True)
    threading.Event().wait()


if __name__ == "__main__":
    main()
