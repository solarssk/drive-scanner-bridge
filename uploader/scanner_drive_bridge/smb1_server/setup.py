"""Structural checks for initial NT1 session setup. No admission or authentication."""

from struct import unpack_from

from .errors import ProtocolError
from .share import TREE_CONNECT
from .wire import Header, parse_blocks

SESSION_SETUP = 0x73
_UNICODE = 0x8000
_EXTENDED_SECURITY = 0x0800
_DATA_START = 32 + 1 + 26 + 2  # SMB header, WordCount, 13 words, ByteCount


def validate_setup(packet: bytes) -> None:
    """Check the classic NT1 envelope before admission. Never dispatch a chained command."""
    header = Header.parse(packet)
    if header.command != SESSION_SETUP or header.flags & 0x80 or header.status or header.uid:
        raise ProtocolError("expected initial session setup")
    blocks = parse_blocks(packet)
    setup = blocks[0]
    if header.flags2 & _EXTENDED_SECURITY or len(setup.words) != 26:
        raise ProtocolError("unsupported session setup format")

    end = _DATA_START + len(setup.data)
    if len(blocks) > 1:
        tree = blocks[1]
        if len(blocks) != 2 or tree.command != TREE_CONNECT or len(tree.words) != 8:
            raise ProtocolError("unsupported session setup chain")
        offset = unpack_from("<H", setup.words, 2)[0]
        if offset - end > 3 or any(packet[end:offset]):
            raise ProtocolError("invalid setup chain padding")
        end = offset + 1 + len(tree.words) + 2 + len(tree.data)
    if end != len(packet):
        raise ProtocolError("trailing session setup data")

    # MS-CIFS 2.2.4.53.1. Skip both opaque fields without retaining their contents.
    first, second = unpack_from("<HH", setup.words, 14)
    start = first + second
    if start > len(setup.data):
        raise ProtocolError("session setup field exceeds byte area")
    unicode = bool(header.flags2 & _UNICODE)
    if unicode and (_DATA_START + start) % 2:
        if setup.data[start:start + 1] != b"\0":
            raise ProtocolError("invalid session setup alignment")
        start += 1
    try:
        text = setup.data[start:].decode("utf-16-le" if unicode else "ascii")
    except UnicodeDecodeError:
        raise ProtocolError("invalid session setup encoding") from None
    # Account, primary domain, native OS and LAN manager. Empty fields are possible.
    if text.count("\0") != 4 or not text.endswith("\0"):
        raise ProtocolError("invalid session setup strings")
