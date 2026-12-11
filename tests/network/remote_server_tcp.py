#!/usr/bin/env python3
"""TCP test server: listens on several ports and replies 'tcp-ok <port>' to each connection,
then echoes what the client sends until it closes (a connection can be held open to
check that a rule removed later stops it).

Usage: remote_server_tcp.py [--bind ADDR] PORT [PORT ...]
Ports may be single numbers or ranges such as 9200-9205.
"""
import argparse
import socket
import threading


def expand(specs):
    ports = []
    for spec in specs:
        if "-" in spec:
            low, high = map(int, spec.split("-"))
            ports.extend(range(low, high + 1))
        else:
            ports.append(int(spec))
    return ports


def serve(bind, port):
    family = socket.AF_INET6 if ":" in bind else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if family == socket.AF_INET6:
        # Without this, "::" also claims IPv4 and races the 0.0.0.0 server for the port.
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
    sock.bind((bind, port))
    sock.listen()
    while True:
        conn, _ = sock.accept()
        threading.Thread(target=handle, args=(conn, port), daemon=True).start()


def handle(conn, port):
    with conn:
        try:
            conn.sendall(f"tcp-ok {port}\n".encode())
            while data := conn.recv(1024):
                conn.sendall(data)
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("ports", nargs="+")
    args = parser.parse_args()
    ports = expand(args.ports)
    for port in ports:
        threading.Thread(target=serve, args=(args.bind, port), daemon=True).start()
    print(f"[tcp] listening on {args.bind} ports {ports}", flush=True)
    threading.Event().wait()


if __name__ == "__main__":
    main()
