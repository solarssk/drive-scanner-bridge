"""Structural checks for initial NT1 session setup. No admission or authentication."""

from struct import unpack_from

from .errors import ProtocolError
from .share import TREE_CONNECT
from .wire import Block, Header, parse_blocks

SESSION_SETUP = 0x73
_UNICODE = 0x8000
_EXTENDED_SECURITY = 0x0800
_DATA_START = 32 + 1 + 26 + 2  # SMB header, WordCount, 13 words, ByteCount


def validate_setup(packet: bytes) -> None:
    """Check the classic NT1 envelope before admission. Never dispatch a chained command."""
    parse_setup(packet)


def parse_setup(packet: bytes) -> tuple[Header, Block | None, int]:
    """Return only the header, optional tree request and its absolute offset."""
    header = Header.parse(packet)
    if header.command != SESSION_SETUP or header.flags & 0x80 or header.status or header.uid:
        raise ProtocolError("expected initial session setup")
    blocks = parse_blocks(packet)
    setup = blocks[0]
    if header.flags2 & _EXTENDED_SECURITY or len(setup.words) != 26:
        raise ProtocolError("unsupported session setup format")

    tree, offset = _parse_chain(packet, blocks)
    _validate_strings(setup, bool(header.flags2 & _UNICODE))
    return header, tree, offset


def _parse_chain(packet: bytes, blocks: list[Block]) -> tuple[Block | None, int]:
    setup = blocks[0]
    end = _DATA_START + len(setup.data)
    tree = None
    offset = 0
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
    return tree, offset


def _validate_strings(setup: Block, unicode: bool) -> tuple[str, str]:
    # MS-CIFS 2.2.4.53.1. Account and domain follow both response fields.
    first, second = unpack_from("<HH", setup.words, 14)
    start = first + second
    if start > len(setup.data):
        raise ProtocolError("session setup field exceeds byte area")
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
    account, domain, _ = text.split("\0", 2)
    return account, domain


def classic_fields(packet: bytes) -> tuple[str, str, bytes]:
    """Called by Session.establish only after structural validation."""
    block = parse_blocks(packet)[0]
    account, domain = _validate_strings(block, bool(Header.parse(packet).flags2 & _UNICODE))
    first, second = unpack_from("<HH", block.words, 14)
    return account, domain, block.data[first:first + second]


def setup_reply(header: Header) -> Block:
    """MS-CIFS 2.2.4.53.2. Authenticated session, no guest fallback."""
    # Three empty, terminated strings. The byte area starts at odd offset 41.
    data = bytes(7 if header.flags2 & _UNICODE else 3)
    return Block(SESSION_SETUP, bytes(6), data)
