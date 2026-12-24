"""Standalone disk writes and closes for an already opened scanner file."""

from dataclasses import dataclass
from struct import Struct

from .errors import ProtocolError
from .wire import Block, Header, parse_blocks

WRITE = 0x0B
_CLASSIC = Struct("<HHIH")
_COUNT = Struct("<H")
WRITE_ANDX = 0x2F
CLOSE = 0x04
# MS-CIFS 2.2.4.43.1, 12-word form. Offsets include the 32-byte SMB header.
_WRITE = Struct("<BBHHIIHHHHH")
_CLOSE = Struct("<HI")
_BYTE_AREA = 32 + 1 + _WRITE.size + 2


@dataclass(frozen=True)
class Write:
    fid: int
    offset: int
    payload: bytes
    through: bool


@dataclass(frozen=True)
class Close:
    fid: int


def _classic_write(block: Block, size: int) -> Write:
    # MS-CIFS 2.2.4.12.1. The count appears in both the words and the data buffer.
    if len(block.words) != _CLASSIC.size or not block.data.startswith(b"\x01"):
        raise ProtocolError("invalid WRITE format")
    fid, count, offset, _ = _CLASSIC.unpack(block.words)
    if len(block.data) != count + 3 or size != 48 + count or _COUNT.unpack_from(block.data, 1)[0] != count:
        raise ProtocolError("invalid WRITE length")
    return Write(fid, offset, block.data[3:], False)


def parse_file_request(packet: bytes) -> tuple[Header, Write | Close]:
    """Accept exactly one operation. Never partially execute an AndX chain."""
    header = Header.parse(packet)
    if header.flags & 0x80 or header.status:
        raise ProtocolError("expected an SMB request")
    blocks = parse_blocks(packet)
    if len(blocks) != 1:
        raise ProtocolError("expected a standalone file operation")
    block = blocks[0]
    if block.command == WRITE:
        return header, _classic_write(block, len(packet))
    if block.command == CLOSE:
        if len(block.words) != _CLOSE.size or block.data or len(packet) != 32 + 1 + _CLOSE.size + 2:
            raise ProtocolError("invalid CLOSE")
        fid, _ = _CLOSE.unpack(block.words)
        return header, Close(fid)
    if block.command != WRITE_ANDX or len(block.words) != _WRITE.size:
        raise ProtocolError("expected a 12-word WRITE_ANDX")
    _, _, _, fid, offset, _, mode, _, reserved, length, start = _WRITE.unpack(block.words)
    if reserved or mode & ~1:
        raise ProtocolError("unsupported disk write options")
    # Only the bytes after the padding in this block belong to the file.
    # A Python slice alone would silently truncate a short message.
    end = _BYTE_AREA + len(block.data)
    if len(packet) != end or start < _BYTE_AREA or start + length != end:
        raise ProtocolError("invalid WRITE_ANDX data range")
    return header, Write(fid, offset, block.data[start - _BYTE_AREA:], bool(mode & 1))


def write_reply(command: int, count: int) -> Block:
    if command == WRITE:
        return Block(WRITE, _COUNT.pack(count), b"")
    # MS-CIFS 2.2.4.43.2: Available is 0xffff for a disk file.
    return Block(WRITE_ANDX, Struct("<BBHHHI").pack(0xFF, 0, 0, count, 0xFFFF, 0), b"")
