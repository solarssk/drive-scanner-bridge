"""SMB_COM_NEGOTIATE dialect selection, independent of session admission."""

from .errors import ProtocolError
from .wire import Header, parse_blocks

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
