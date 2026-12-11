#!/usr/bin/env python3
"""HTTPS test server for domain (SNI) rules.

Serves 'https-ok <port> sni=<name>' on each port with a self-signed certificate.
The gateway matches domains by the TLS SNI, so the client must connect with a
hostname; the test client maps that hostname to this server's IP.

Usage: remote_server_https.py [--bind ADDR] PORT [PORT ...]
"""
import argparse
import http.server
import ssl
import subprocess
import tempfile
import threading
from pathlib import Path


def expand(specs):
    ports = []
    for spec in specs:
        if "-" in spec:
            low, high = map(int, spec.split("-"))
            ports.extend(range(low, high + 1))
        else:
            ports.append(int(spec))
    return ports


def make_cert(directory):
    cert, key = Path(directory) / "cert.pem", Path(directory) / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=nrt-test", "-keyout", str(key), "-out", str(cert)],
        check=True, capture_output=True,
    )
    return cert, key


def serve(bind, port, cert, key):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            sni = getattr(self.connection, "nrt_sni", None) or self.headers.get("Host", "")
            body = f"https-ok {port} sni={sni}\n".encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)

    class TLSServer(http.server.ThreadingHTTPServer):
        def finish_request(self, request, client_address):
            # The TLS handshake runs here, in the connection's own thread, with
            # a timeout: a client that stops mid-handshake (e.g. the gateway cut
            # its connection when a rule was removed) blocks only itself, and
            # not for long. Wrapping the listening socket instead would do the
            # handshake in accept(), and one such client would block the port.
            request.settimeout(10)
            try:
                tls = ctx.wrap_socket(request, server_side=True)
            except (ssl.SSLError, OSError):
                return
            self.RequestHandlerClass(tls, client_address, self)

    TLSServer((bind, port), Handler).serve_forever()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("ports", nargs="+")
    args = parser.parse_args()
    ports = expand(args.ports)
    tmp = tempfile.mkdtemp(prefix="nrt-https-")
    cert, key = make_cert(tmp)
    for port in ports:
        threading.Thread(target=serve, args=(args.bind, port, cert, key), daemon=True).start()
    print(f"[https] listening on {args.bind} ports {ports}", flush=True)
    threading.Event().wait()


if __name__ == "__main__":
    main()
