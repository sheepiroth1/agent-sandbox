#!/usr/bin/env python3
"""Plain HTTP test server for domain rules on port 80 (the gateway reads the Host header).

Replies 'https-ok <port> host=<Host>' so the test client can share the HTTPS check.
Usage: remote_server_http.py [--bind ADDR] PORT [PORT ...]
"""
import argparse
import http.server
import threading


def serve(bind, port):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = f"https-ok {port} host={self.headers.get('Host', '')}\n".encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    http.server.ThreadingHTTPServer((bind, port), Handler).serve_forever()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("ports", nargs="+", type=int)
    args = parser.parse_args()
    for port in args.ports:
        threading.Thread(target=serve, args=(args.bind, port), daemon=True).start()
    print(f"[http] listening on {args.bind} ports {args.ports}", flush=True)
    threading.Event().wait()


if __name__ == "__main__":
    main()
