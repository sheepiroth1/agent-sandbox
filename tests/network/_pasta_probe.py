import socket


def c(h, p):
    try:
        s = socket.create_connection((h, p), 3)
        s.sendall(b"GET / HTTP/1.0\r\n\r\n")
        d = s.recv(12)
        s.close()
        return d.decode(errors="replace").strip() or "connected"
    except Exception as e:
        return type(e).__name__


try:
    hosts = [l for l in open("/etc/hosts").read().splitlines() if "host." in l]
except OSError as e:
    hosts = [type(e).__name__]
print("  /etc/hosts host entries:", hosts)
for name in ("host.containers.internal",):
    try:
        print(f"  {name} ->", socket.gethostbyname(name))
    except Exception as e:
        print(f"  {name} ->", type(e).__name__)
for label, h, p in (("WSL 0.0.0.0 svc via host.containers.internal", "host.containers.internal", 9876),
                    ("WSL 127.0.0.1 svc via host.containers.internal", "host.containers.internal", 9877),
                    ("WSL 0.0.0.0 svc via gateway 172.20.192.1", "172.20.192.1", 9876),
                    ("WSL 127.0.0.1 svc via gateway 172.20.192.1", "172.20.192.1", 9877),
                    ("Windows engine 172.20.192.1:8080", "172.20.192.1", 8080),
                    ("internet github.com:443", "github.com", 443)):
    print(f"  {label:<48} -> {c(h, p)}")
