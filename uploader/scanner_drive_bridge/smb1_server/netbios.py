"""Unscoped first-level NetBIOS names for the port 139 handshake."""

from typing import BinaryIO

from .errors import ProtocolError
from .framing import Transport, read_frame

POSITIVE_RESPONSE = b"\x82\x00\x00\x00"


def encode_name(name: str, suffix: int) -> bytes:
    raw = name.upper().encode("ascii")
    if not 1 <= len(raw) <= 15 or not 0 <= suffix <= 255:
        raise ValueError("invalid NetBIOS name or suffix")
    value = raw.ljust(15, b" ") + bytes([suffix])
    pairs = bytes(65 + nibble for byte in value for nibble in (byte >> 4, byte & 15))
    return b"\x20" + pairs + b"\x00"


def decode_name(field: bytes) -> tuple[bytes, int]:
    if len(field) != 34 or field[0] != 32 or field[-1] != 0:
        raise ProtocolError("expected an unscoped NetBIOS name")
    pairs = field[1:-1]
    if any(n < 65 or n > 80 for n in pairs):
        raise ProtocolError("invalid NetBIOS encoding")
    raw = bytes((hi - 65) * 16 + lo - 65 for hi, lo in zip(pairs[::2], pairs[1::2], strict=True))
    return raw[:15].rstrip(b" "), raw[15]


def read_session_request(stream: BinaryIO) -> tuple[tuple[bytes, int], tuple[bytes, int]]:
    """Return called and calling names. Neither proves client identity."""
    data = read_frame(stream, Transport.NETBIOS, session_request=True)
    return decode_name(data[:34]), decode_name(data[34:])
