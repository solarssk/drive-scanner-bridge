"""One connection, after both socket addresses passed the receiver policy."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from socket import socket
from time import monotonic

from .connection import Session
from .framing import Transport, encode_message, read_frame
from .inbox import MAX_SCAN_BYTES
from .negotiate import Negotiation, negotiate
from .netbios import POSITIVE_RESPONSE, read_session_request
from .server import IDLE_SECONDS

_CONNECTION_SECONDS = 15 * 60


class _TimedStream:
    """Apply one deadline across all frames, including fragmented reads."""

    def __init__(self, client: socket):
        self._client = client
        self._deadline = monotonic() + _CONNECTION_SECONDS

    def _remaining(self) -> float:
        remaining = self._deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("scanner connection deadline reached")
        return remaining

    def read(self, size: int) -> bytes:
        self._client.settimeout(min(IDLE_SECONDS, self._remaining()))
        data = self._client.recv(size)
        # A late final fragment must never dispatch a CLOSE.
        self._remaining()
        return data

    def sendall(self, data: bytes) -> None:
        self._client.settimeout(min(IDLE_SECONDS, self._remaining()))
        self._client.sendall(data)


@dataclass(frozen=True)
class ScannerHandler:
    inbox: Path
    share: str
    admit: Callable[[Negotiation, bytes], int | None] = field(repr=False)
    max_bytes: int = MAX_SCAN_BYTES

    def __call__(self, client: socket, transport: Transport) -> None:
        stream = _TimedStream(client)
        if transport is Transport.NETBIOS:
            read_session_request(stream)
            stream.sendall(POSITIVE_RESPONSE)
        offer = negotiate(read_frame(stream, transport))
        stream.sendall(encode_message(offer.reply))
        if offer.challenge is None:
            return
        session, reply = Session.establish(
            read_frame(stream, transport), admit=lambda packet: self.admit(offer, packet),
            share=self.share, inbox=self.inbox, max_bytes=self.max_bytes,
        )
        with session:
            stream.sendall(encode_message(reply))
            session.serve(stream, transport, stream.sendall)
