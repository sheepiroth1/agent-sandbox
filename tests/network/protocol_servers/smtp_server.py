#!/usr/bin/env python3
"""SMTP test server (aiosmtpd): 25 plain (STARTTLS offered), 587 STARTTLS
required, 465 SMTPS (TLS from the first byte). Every message gets '250 smtp-ok'."""
import ssl
import time

from aiosmtpd.controller import Controller

CERT, KEY = "/etc/nrt/cert.pem", "/etc/nrt/key.pem"


class Handler:
    async def handle_DATA(self, server, session, envelope):
        return "250 smtp-ok"


def context():
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(CERT, KEY)
    return ctx


servers = [
    Controller(Handler(), hostname="0.0.0.0", port=25, tls_context=context()),
    Controller(Handler(), hostname="0.0.0.0", port=587, tls_context=context(),
               require_starttls=True),
    Controller(Handler(), hostname="0.0.0.0", port=465, ssl_context=context()),
]
for s in servers:
    s.start()
print("smtp ready: 25 587 465", flush=True)
while True:
    time.sleep(3600)
