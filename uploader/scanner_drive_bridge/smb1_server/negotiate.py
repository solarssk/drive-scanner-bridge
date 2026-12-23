"""SMB_COM_NEGOTIATE dialect selection and replies, independent of session admission."""

import secrets
import time
from dataclasses import dataclass, field
from struct import Struct, pack

from .errors import ProtocolError
from .framing import MAX_PAYLOAD
from .wire import Block, Header, encode_blocks, parse_blocks

NEGOTIATE = 0x72
NO_DIALECT = 0xFFFF
NT1 = b"NT LM 0.12"


def select_dialect(packet: bytes) -> int:
    """Return the first NT1 index or 0xffff for a well-formed unsupported offer."""
    header = Header.parse(packet)
    if header.command != NEGOTIATE or header.status or header.flags & 0x80:
        raise ProtocolError("expected an SMB1 negotiation request")
    block = parse_blocks(packet)[0]
    data = block.data
    if block.words or not data or len(packet) != 35 + len(data):
        raise ProtocolError("invalid negotiation byte area")

    # MS-CIFS 2.2.4.52.1. Check every entry even after finding a match.
    selected = NO_DIALECT
    index = 0
    start = 0
    while start < len(data):
        if data[start] != 0x02:
            raise ProtocolError("invalid dialect marker")
        end = data.find(b"\0", start + 1)
        if end <= start + 1:
            raise ProtocolError("missing or empty dialect")
        if selected == NO_DIALECT and data[start + 1:end] == NT1:
            selected = index
        index += 1
        start = end + 1
    return selected


# MS-CIFS 2.2.4.52.2, classic 17-word NT LAN Manager response.
_NT_RESPONSE = Struct("<HBHHIIIIQhB")
_CAPABILITIES = 0x04 | 0x10 | 0x40  # UNICODE, NT_SMBS, STATUS32
_USER_CHALLENGE = 0x03
_SIGNING_REQUIRED = 0x0010
_FILETIME_EPOCH = 116444736000000000


@dataclass(frozen=True)
class Negotiation:
    """Keep these values on the originating connection. No challenge means stop."""

    reply: bytes = field(repr=False)
    challenge: bytes | None = field(repr=False)
    session_key: int | None = field(repr=False)


def negotiate(packet: bytes) -> Negotiation:
    """Build one offline response. Only the admission policy may authorize setup."""
    index = select_dialect(packet)
    request = Header.parse(packet)
    header = Header(
        NEGOTIATE, flags=0x80 | (request.flags & 0x18), flags2=request.flags2 & 0xC001,
        pid_high=request.pid_high, pid_low=request.pid_low, mid=request.mid,
    )
    if index == NO_DIALECT or request.flags2 & _SIGNING_REQUIRED:
        refusal = Block(NEGOTIATE, pack("<H", NO_DIALECT), b"")
        return Negotiation(encode_blocks(header, [refusal]), None, None)

    challenge = secrets.token_bytes(8)
    session_key = secrets.randbits(32)
    now = _FILETIME_EPOCH + time.time_ns() // 100
    # One pending operation, one virtual circuit, no raw I/O. Report UTC.
    words = _NT_RESPONSE.pack(
        index, _USER_CHALLENGE, 1, 1, MAX_PAYLOAD & ~3, 0, session_key, _CAPABILITIES, now, 0, len(challenge),
    )
    # MS-CIFS Appendix A, note 89. NT sends Unicode here without alignment padding.
    domain = "WORKGROUP\0".encode("utf-16-le")
    reply = encode_blocks(header, [Block(NEGOTIATE, words, challenge + domain)])
    return Negotiation(reply, challenge, session_key)
