"""Shared helpers for the sandbox_* tests. Runs inside the sandbox container."""
import socket
import ssl
import sys

TIMEOUT = 4
results = []

# The "remote" test server container on nrt-remote-net (see run_network_tests.py).
HOST4 = "10.89.77.10"
HOST6 = "fd00:6e72:7400::10"
# Second address pair of the same container; listed without ports in the test allowlist.
NOPORT4 = "10.89.77.11"
NOPORT6 = "fd00:6e72:7400::11"


def _read_all(sock):
    """HTTP replies may arrive in several pieces (headers, then body)."""
    data = b""
    while len(data) < 4096:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
    return data.decode(errors="replace")


def _record(name, expect_allowed, ok, detail):
    passed = ok == expect_allowed
    want = "allow" if expect_allowed else "deny"
    got = "allowed" if ok else "denied"
    results.append(passed)
    if name.startswith("_"):
        return
    print(f"{'PASS' if passed else 'FAIL'}  {name:<46} expect={want:<5} got={got:<7} {detail}", flush=True)


def tcp(name, host, port, expect_allowed):
    """Allowed means the server's banner was received (a bare connect is not enough:
    sing-box accepts TCP before it applies the rules)."""
    try:
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(TIMEOUT)
            s.connect((host, port))
            data = s.recv(100).decode(errors="replace").strip()
        ok = data.startswith("tcp-ok")
        _record(name, expect_allowed, ok, data or "connected, no data")
    except Exception as exc:
        _record(name, expect_allowed, False, type(exc).__name__)


def udp(name, host, port, expect_allowed, tries=3):
    """UDP has no retransmit, and the first datagram of a new flow can be lost while
    the path warms up (e.g. IPv6 neighbor discovery). Send up to `tries` times."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    error = "no reply"
    with socket.socket(family, socket.SOCK_DGRAM) as s:
        s.settimeout(TIMEOUT / tries if tries > 1 else TIMEOUT)
        for _ in range(tries):
            try:
                s.sendto(b"ping", (host, port))
                data = s.recvfrom(100)[0].decode(errors="replace").strip()
                _record(name, expect_allowed, data.startswith("udp-ok"), data)
                return
            except Exception as exc:
                error = type(exc).__name__
    _record(name, expect_allowed, False, error)


def https(name, hostname, ip, port, expect_allowed):
    """Connects to ip:port but sends hostname as TLS SNI, like a real client after DNS."""
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        with socket.socket(family, socket.SOCK_STREAM) as raw:
            raw.settimeout(TIMEOUT)
            raw.connect((ip, port))
            with ctx.wrap_socket(raw, server_hostname=hostname) as s:
                s.sendall(f"GET / HTTP/1.1\r\nHost: {hostname}\r\nConnection: close\r\n\r\n".encode())
                data = _read_all(s)
        body = data.rsplit("\r\n\r\n", 1)[-1].strip()
        _record(name, expect_allowed, body.startswith("https-ok"), body or "no body")
    except Exception as exc:
        _record(name, expect_allowed, False, type(exc).__name__)


def http(name, hostname, ip, port, expect_allowed):
    """Plain HTTP to ip:port with a Host header (the gateway sniffs it as the domain)."""
    try:
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(TIMEOUT)
            s.connect((ip, port))
            s.sendall(f"GET / HTTP/1.1\r\nHost: {hostname}\r\nConnection: close\r\n\r\n".encode())
            data = _read_all(s)
        body = data.rsplit("\r\n\r\n", 1)[-1].strip()
        _record(name, expect_allowed, body.startswith("https-ok"), body or "no body")
    except Exception as exc:
        _record(name, expect_allowed, False, type(exc).__name__)


def finish():
    total, passed = len(results), sum(results)
    print(f"RESULT {passed}/{total} passed", flush=True)
    sys.exit(0 if passed == total else 1)
