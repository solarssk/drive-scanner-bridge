"""One connection, after both socket addresses passed the receiver policy."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from socket import socket

from .connection import Session
from .framing import Transport, encode_message, read_frame
from .inbox import MAX_SCAN_BYTES
from .negotiate import Negotiation, negotiate
from .netbios import POSITIVE_RESPONSE, read_session_request


@dataclass(frozen=True)
class ScannerHandler:
    inbox: Path
    share: str
    admit: Callable[[Negotiation, bytes], int | None] = field(repr=False)
    max_bytes: int = MAX_SCAN_BYTES

    def __call__(self, client: socket, transport: Transport) -> None:
        with client.makefile("rb") as stream:
            if transport is Transport.NETBIOS:
                read_session_request(stream)
                client.sendall(POSITIVE_RESPONSE)
            offer = negotiate(read_frame(stream, transport))
            client.sendall(encode_message(offer.reply))
            if offer.challenge is None:
                return
            session, reply = Session.establish(
                read_frame(stream, transport), admit=lambda packet: self.admit(offer, packet),
                share=self.share, inbox=self.inbox, max_bytes=self.max_bytes,
            )
            with session:
                client.sendall(encode_message(reply))
                session.serve(stream, transport, client.sendall)
