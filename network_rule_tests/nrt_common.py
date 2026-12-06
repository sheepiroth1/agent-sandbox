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


# Never returned by DNS for any name and in no IP allowlist (run_network_tests.py).
ATTACKER4 = "10.89.77.30"
DNS_TYPES = {"A": 1, "AAAA": 28, "CNAME": 5, "SVCB": 64, "HTTPS": 65}
RCODES = {0: "NOERROR", 2: "SERVFAIL", 3: "NXDOMAIN", 5: "REFUSED"}


def nameserver():
    with open("/etc/resolv.conf") as fh:
        return next(l.split()[1] for l in fh if l.startswith("nameserver"))


def dns_query(name, qtype="A", server=None, tcp=False, timeout=TIMEOUT):
    """Raw DNS query. Returns (rcode name, [(type, rdata bytes), ...]).
    server defaults to the sandbox's nameserver."""
    import random
    import struct
    server = server or nameserver()
    qid = random.randint(0, 0xFFFF)
    packet = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    packet += b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"
    packet += struct.pack(">HH", DNS_TYPES[qtype], 1)
    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    if tcp:
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect((server, 53))
            s.sendall(struct.pack(">H", len(packet)) + packet)
            length = struct.unpack(">H", s.recv(2))[0]
            data = b""
            while len(data) < length:
                data += s.recv(length - len(data))
    else:
        with socket.socket(family, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            s.sendto(packet, (server, 53))
            data = s.recv(4096)
    rcode = RCODES.get(data[3] & 0x0F, str(data[3] & 0x0F))
    ancount = struct.unpack(">H", data[6:8])[0]
    pos = 12
    while data[pos]:
        pos += data[pos] + 1
    pos += 5
    answers = []
    for _ in range(ancount):
        if data[pos] & 0xC0 == 0xC0:
            pos += 2
        else:
            while data[pos]:
                pos += data[pos] + 1
            pos += 1
        rtype, _, _, rdlen = struct.unpack(">HHIH", data[pos:pos + 10])
        pos += 10
        answers.append((rtype, data[pos:pos + rdlen]))
        pos += rdlen
    return rcode, answers


def a_records(answers):
    return [socket.inet_ntoa(r) for t, r in answers if t == 1]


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


LOOKUP = True     # set False in a test that must not look names up itself


def resolve(hostname):
    """Look the name up through the gateway's DNS first, like a real client. The
    gateway only lets a name reach an address its DNS returned for that name.
    The test names resolve to the remote container (see run_network_tests.py)."""
    if hostname and LOOKUP:
        try:
            socket.getaddrinfo(hostname, None)
        except OSError:
            pass


def https(name, hostname, ip, port, expect_allowed):
    """Connects to ip:port but sends hostname as TLS SNI, like a real client after DNS.
    hostname=None sends no SNI (a client connecting by IP address)."""
    resolve(hostname)
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        with socket.socket(family, socket.SOCK_STREAM) as raw:
            raw.settimeout(TIMEOUT)
            raw.connect((ip, port))
            with ctx.wrap_socket(raw, server_hostname=hostname) as s:
                s.sendall(f"GET / HTTP/1.1\r\nHost: {hostname or ip}\r\nConnection: close\r\n\r\n".encode())
                data = _read_all(s)
        body = data.rsplit("\r\n\r\n", 1)[-1].strip()
        _record(name, expect_allowed, body.startswith("https-ok"), body or "no body")
    except Exception as exc:
        _record(name, expect_allowed, False, type(exc).__name__)


def http(name, hostname, ip, port, expect_allowed):
    """Plain HTTP to ip:port with a Host header (the gateway sniffs it as the domain).
    hostname=None sends the IP address as Host (a client connecting by IP)."""
    resolve(hostname)
    try:
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(TIMEOUT)
            s.connect((ip, port))
            s.sendall(f"GET / HTTP/1.1\r\nHost: {hostname or ip}\r\nConnection: close\r\n\r\n".encode())
            data = _read_all(s)
        body = data.rsplit("\r\n\r\n", 1)[-1].strip()
        _record(name, expect_allowed, body.startswith("https-ok"), body or "no body")
    except Exception as exc:
        _record(name, expect_allowed, False, type(exc).__name__)


def finish():
    total, passed = len(results), sum(results)
    print(f"RESULT {passed}/{total} passed", flush=True)
    sys.exit(0 if passed == total else 1)
