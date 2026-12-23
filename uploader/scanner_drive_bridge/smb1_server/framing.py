"""Direct TCP (MS-SMB 2.1) and NetBIOS Session Service (RFC 1002)."""

from enum import Enum
from typing import Protocol

from .errors import ProtocolError


class Reader(Protocol):
    def read(self, size: int, /) -> bytes: ...


class Transport(Enum):
    DIRECT = 445
    NETBIOS = 139


# The scanner subset accepts one 16-bit byte area plus the SMB header and words.
MAX_PAYLOAD = 32 + 1 + 510 + 2 + 65535


def _read_exact(stream: Reader, size: int) -> bytes:
    buf = bytearray()
    while len(buf) < size:
        chunk = stream.read(size - len(buf))
        if not chunk:
            raise ProtocolError("incomplete transport frame")
        buf.extend(chunk)
    return bytes(buf)


def read_frame(stream: Reader, transport: Transport, *, session_request: bool = False) -> bytes:
    """Read one bounded blocking frame. The caller sets connection deadlines."""
    if session_request and transport is not Transport.NETBIOS:
        raise ValueError("session requests require NetBIOS")
    return _payload(stream, transport, _read_exact(stream, 4), session_request)


def next_message(stream: Reader, transport: Transport) -> bytes | None:
    """Only EOF before the next prefix can represent a clean disconnect."""
    first = stream.read(1)
    if first == b"":
        return None
    return _payload(stream, transport, first + _read_exact(stream, 3), False)


def _payload(stream: Reader, transport: Transport, prefix: bytes, session_request: bool) -> bytes:
    if prefix[0] != (0x81 if session_request else 0):
        raise ProtocolError("unexpected frame type")
    if transport is Transport.NETBIOS and prefix[1] & 0xFE:
        raise ProtocolError("reserved NetBIOS flags")
    length = int.from_bytes(prefix[1:], "big")
    if not 0 < length <= MAX_PAYLOAD or (session_request and length != 68):
        raise ProtocolError("invalid frame length")
    return _read_exact(stream, length)


def encode_message(payload: bytes) -> bytes:
    """A bounded session message uses the same prefix on both transports."""
    if not 0 < len(payload) <= MAX_PAYLOAD:
        raise ValueError("invalid message length")
    return len(payload).to_bytes(4, "big") + payload
