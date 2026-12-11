#!/usr/bin/env python3
"""Application protocols through the gateway, with real clients (the test
project image, tests/network/protocol_clients/) against real servers
(container nrt-protocols, tests/network/protocol_servers/).

Rules under test (tests/network/allowlist/allowed_domains.conf):
  proto.nrt.test:21,22,23,25,110,143,389,445,465,587,636,990,993,995,1883,5432,6379,8080,8443,8883,30000-30009/tcp
  proto.nrt.test:69,443,30010-30019/udp
proto.nrt.test resolves to 10.89.77.40. Not listed: TCP 2222 (SSH), UDP 8443 (QUIC).

Three kinds of check:
  works     the protocol's own client, listed name and port: allowed
  port      a served port that is not listed: dropped by nftables
  name      a TLS connection with a name that is NOT in the allowlist
            (unlisted-proto.nrt.test, sent as SNI with openssl s_client or
            aioquic) to the listed address and port:
              TLS from the first byte (LDAPS, FTPS 990, MQTTS, QUIC): sing-box
              reads the SNI and rejects the connection
              STARTTLS (FTP AUTH TLS, LDAP, PostgreSQL): the connection starts
              in plain text, sing-box finds no name, and only nftables
              (address + port) decides: allowed
              ports 25, 465, 587, 110, 995, 143, 993: sing-box never sniffs
              them (hard-coded as "server-first" in sing-box's sniff.Skip), so
              there is no name check, not even for SMTPS/IMAPS/POP3S: allowed
HTTP/2 without TLS (h2c, prior knowledge): sing-box reads no name from it.
TFTP: the server answers from another port (its transfer port), which is not
part of the client's flow, so the gateway does not pass the answer back.
Usage: sandbox_app_protocols_test.py (in the sandbox; run_network_tests.py)
"""
import asyncio
import os
import ssl
import subprocess

from nrt_common import _record, finish, resolve

NAME = "proto.nrt.test"
OTHER = "unlisted-proto.nrt.test"      # not in any allowlist; never resolved
IP = "10.89.77.40"
CERT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".deps", "proto-cert.pem")
TIMEOUT = 15
ENV = {**os.environ, "LDAPTLS_REQCERT": "never", "PGCONNECT_TIMEOUT": "8"}


def run(name, expect, cmd, want, stdin=None):
    """Run a client; allowed = exit code 0 and `want` in its output."""
    try:
        p = subprocess.run(cmd, input=stdin, capture_output=True, text=True,
                           timeout=TIMEOUT, env=ENV)
        out = p.stdout + p.stderr
        ok = p.returncode == 0 and want in out
        detail = want if ok else (out.strip().splitlines() or [f"exit {p.returncode}"])[-1][:70]
    except subprocess.TimeoutExpired:
        ok, detail = False, "timeout"
    _record(name, expect, ok, detail)


def curl(name, expect, url, want, *extra, stdin=None):
    run(name, expect, ["curl", "-sS", "-v", "-k", "--max-time", "12", "--connect-timeout", "6",
                       *extra, url], want, stdin)


def tls(name, expect, port, sni, starttls=None):
    """TLS handshake with any SNI (openssl s_client), straight or after STARTTLS."""
    cmd = ["openssl", "s_client", "-brief", "-connect", f"{IP}:{port}", "-servername", sni]
    if starttls:
        cmd += ["-starttls", starttls]
    run(name, expect, ["timeout", "10", *cmd], "CONNECTION ESTABLISHED", stdin="")


def quic(name, expect, port, sni):
    from aioquic.asyncio import connect
    from aioquic.quic.configuration import QuicConfiguration

    async def go():
        config = QuicConfiguration(is_client=True, alpn_protocols=["h3"],
                                   verify_mode=ssl.CERT_NONE, server_name=sni)
        async with connect(IP, port, configuration=config) as client:
            reader, writer = await client.create_stream()
            writer.write(b"ping")
            writer.write_eof()
            return await reader.read()
    try:
        data = asyncio.run(asyncio.wait_for(go(), 8))
        ok, detail = data.startswith(b"quic-ok"), data.decode(errors="replace").strip()
    except Exception as exc:
        ok, detail = False, type(exc).__name__
    _record(name, expect, ok, detail)


resolve(NAME)                  # the address is reachable only after a lookup
MAIL = "From: a@nrt.test\r\nTo: b@nrt.test\r\nSubject: t\r\n\r\nhi\r\n"
SMTP = ["--mail-from", "a@nrt.test", "--mail-rcpt", "b@nrt.test", "-T", "-"]
SSH = ["sshpass", "-p", "demo", "ssh", "-o", "StrictHostKeyChecking=no",
       "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=8",
       "-o", "PubkeyAuthentication=no", "-o", "LogLevel=ERROR"]

# SSH (server speaks first)
run("SSH 22", True, [*SSH, "-p", "22", f"demo@{NAME}", "echo ssh-ok"], "ssh-ok")
run("SSH 2222 (port not listed)", False, [*SSH, "-p", "2222", f"demo@{NAME}", "echo ssh-ok"], "ssh-ok")

# Telnet (server speaks first)
run("telnet 23", True, ["sh", "-c", f"sleep 3 | telnet {NAME} 23"], "login")

# FTP: control 21, passive data 30000-30004 (both through the gateway)
curl("FTP 21 (passive data)", True, f"ftp://demo:demo@{NAME}/", "Maildir")
curl("FTP 21 AUTH TLS (explicit FTPS)", True, f"ftp://demo:demo@{NAME}/", "Maildir", "--ssl-reqd")
tls("FTP 21 AUTH TLS, unlisted name: no name seen", True, 21, OTHER, "ftp")
curl("FTPS 990 (implicit)", True, f"ftps://demo:demo@{NAME}/", "Maildir")
tls("FTPS 990, unlisted name: rejected", False, 990, OTHER)

# SMTP
curl("SMTP 25", True, f"smtp://{NAME}:25", "smtp-ok", *SMTP, stdin=MAIL)
curl("SMTP 587 STARTTLS", True, f"smtp://{NAME}:587", "smtp-ok", "--ssl-reqd", *SMTP, stdin=MAIL)
tls("SMTP 587 STARTTLS, unlisted name: not sniffed (port)", True, 587, OTHER, "smtp")
curl("SMTPS 465", True, f"smtps://{NAME}:465", "smtp-ok", *SMTP, stdin=MAIL)
tls("SMTPS 465, unlisted name: not sniffed (port)", True, 465, OTHER)

# IMAP / POP3
curl("IMAP 143", True, f"imap://demo:demo@{NAME}/", "INBOX")
curl("IMAP 143 STARTTLS", True, f"imap://demo:demo@{NAME}/", "INBOX", "--ssl-reqd")
tls("IMAP 143 STARTTLS, unlisted name: not sniffed (port)", True, 143, OTHER, "imap")
curl("IMAPS 993", True, f"imaps://demo:demo@{NAME}/", "INBOX")
tls("IMAPS 993, unlisted name: not sniffed (port)", True, 993, OTHER)
curl("POP3 110", True, f"pop3://demo:demo@{NAME}/", "+OK")
tls("POP3 110 STLS, unlisted name: not sniffed (port)", True, 110, OTHER, "pop3")
curl("POP3S 995", True, f"pop3s://demo:demo@{NAME}/", "+OK")
tls("POP3S 995, unlisted name: not sniffed (port)", True, 995, OTHER)

# LDAP
LDAP = ["ldapsearch", "-x", "-o", "nettimeout=8", "-b", "dc=nrt,dc=test", "-s", "base"]
run("LDAP 389", True, [*LDAP, "-H", f"ldap://{NAME}"], "dc=nrt,dc=test")
run("LDAP 389 StartTLS", True, [*LDAP, "-ZZ", "-H", f"ldap://{NAME}"], "dc=nrt,dc=test")
tls("LDAP 389 StartTLS, unlisted name: no name seen", True, 389, OTHER, "ldap")
run("LDAPS 636", True, [*LDAP, "-H", f"ldaps://{NAME}"], "dc=nrt,dc=test")
tls("LDAPS 636, unlisted name: rejected", False, 636, OTHER)

# SMB
run("SMB 445", True, ["smbclient", "-N", "-t", "8", f"//{NAME}/public",
                      "-c", "get hello.txt /dev/stdout"], "hello from smb")

# MQTT
run("MQTT 1883", True, ["mosquitto_pub", "-h", NAME, "-p", "1883", "-t", "nrt", "-m", "hi",
                        "-d"], "CONNACK")
run("MQTTS 8883", True, ["mosquitto_pub", "-h", NAME, "-p", "8883", "--cafile", CERT,
                         "-t", "nrt", "-m", "hi", "-d"], "CONNACK")
tls("MQTTS 8883, unlisted name: rejected", False, 8883, OTHER)

# Databases
run("PostgreSQL 5432 (TLS)", True, ["psql", f"host={NAME} port=5432 user=postgres sslmode=require",
                                    "-Atc", "select 'pg-ok'"], "pg-ok")
tls("PostgreSQL 5432 TLS, unlisted name: no name seen", True, 5432, OTHER, "postgres")
run("Redis 6379", True, ["redis-cli", "-h", NAME, "-p", "6379", "ping"], "PONG")

# HTTP/2 without TLS (prior knowledge): the name is in an HTTP/2 frame
curl("HTTP/2 cleartext 8080", True, f"http://{NAME}:8080/ok.txt", "h2-ok",
     "--http2-prior-knowledge")
curl("HTTP/2 cleartext 8080, unlisted name: no name seen", True, f"http://{OTHER}:8080/ok.txt", "h2-ok",
     "--http2-prior-knowledge", "--resolve", f"{OTHER}:8080:{IP}")

# UDP
curl("TFTP 69/udp: answer from another server port, not carried", False,
     f"tftp://{NAME}/hello.txt", "tftp-ok")
quic("QUIC 443/udp", True, 443, NAME)
quic("QUIC 443/udp, unlisted name: rejected", False, 443, OTHER)
quic("QUIC 8443/udp (rule is 8443/tcp only)", False, 8443, NAME)
finish()
