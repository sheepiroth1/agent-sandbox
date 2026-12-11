#!/usr/bin/env python3
"""QUIC test server (aioquic) on UDP 443 and 8443. Answers 'quic-ok' on every
stream. ALPN h3 (what HTTP/3 clients offer) or nrt."""
import asyncio

from aioquic.asyncio import serve
from aioquic.asyncio.protocol import QuicConnectionProtocol
from aioquic.quic.configuration import QuicConfiguration
from aioquic.quic.events import StreamDataReceived


class Echo(QuicConnectionProtocol):
    def quic_event_received(self, event):
        if isinstance(event, StreamDataReceived) and event.end_stream:
            self._quic.send_stream_data(event.stream_id, b"quic-ok\n", end_stream=True)
            self.transmit()


async def main():
    config = QuicConfiguration(is_client=False, alpn_protocols=["h3", "nrt"])
    config.load_cert_chain("/etc/nrt/cert.pem", "/etc/nrt/key.pem")
    for port in (443, 8443):
        await serve("0.0.0.0", port, configuration=config, create_protocol=Echo)
    print("quic ready: 443 8443", flush=True)
    await asyncio.Future()


asyncio.run(main())
