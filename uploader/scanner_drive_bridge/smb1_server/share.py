"""Tree and file commands for a single write-only disk share."""

from dataclasses import dataclass
from struct import Struct, pack

from .errors import ProtocolError
from .files import sanitize_filename
from .wire import Block, Header

TREE_CONNECT = 0x75
TREE_DISCONNECT = 0x71
NT_CREATE = 0xA2
LOGOFF = 0x74
LOCKING = 0x24
_UNICODE = 0x8000
_TREE = Struct("<4xHH")
_CREATE = Struct("<5xHIIIQIIIIIB")
_WRITE_ACCESS = 0x40000000 | 0x00000002  # GENERIC_WRITE or FILE_WRITE_DATA
_UNSUPPORTED_OPTIONS = 0x00000001 | 0x00001000 | 0x00002000  # directory, delete on close, open by ID


def _text(raw: bytes, unicode: bool) -> str:
    try:
        text = raw.decode("utf-16-le" if unicode else "ascii")
    except UnicodeDecodeError:
        raise ProtocolError("unsupported SMB string encoding") from None
    if not text or "\x00" in text:
        raise ProtocolError("invalid SMB string")
    return text


def connect_share(header: Header, block: Block, share: str, *, offset: int = 32) -> Block:
    """User-level tree connect. The session has already been admitted."""
    if len(block.words) != _TREE.size:
        raise ProtocolError("invalid tree connect parameters")
    flags, password_length = _TREE.unpack(block.words)
    if flags & 1 or password_length != 1 or not block.data.startswith(b"\0"):
        raise ProtocolError("unsupported tree connect mode")
    # The path follows WordCount, eight parameter bytes, ByteCount and a null password.
    unicode = bool(header.flags2 & _UNICODE)
    start = 1
    if unicode and (offset + 12) % 2:
        if block.data[1:2] != b"\0":
            raise ProtocolError("missing tree path alignment")
        start += 1
    terminator = b"\0\0" if unicode else b"\0"
    for service in (b"A:\0", b"?????\0"):
        tail = terminator + service
        if block.data.endswith(tail):
            path = _text(block.data[start:-len(tail)], unicode)
            break
    else:
        raise ProtocolError("expected disk service")
    parts = path.split("\\")
    if len(parts) != 4 or parts[:2] != ["", ""] or not parts[2] or parts[3].casefold() != share.casefold():
        raise ProtocolError("unknown share")
    return Block(TREE_CONNECT, bytes(6), b"A:\0" + terminator)


@dataclass(frozen=True)
class Create:
    name: str
    through: bool
    reopen: bool = False


def parse_create(header: Header, block: Block, *, multipart: bool = False) -> Create:
    """Decode a standalone NT_CREATE_ANDX without opening an existing path."""
    if len(block.words) != _CREATE.size:
        raise ProtocolError("invalid create parameters")
    size, flags, root, access, _, attrs, _, disposition, options, _, _ = _CREATE.unpack(block.words)
    if root or flags & 0x18 or attrs & 0x10 or options & _UNSUPPORTED_OPTIONS:
        raise ProtocolError("unsupported create target")
    if disposition not in ((1, 2, 3, 5) if multipart else (2, 3, 5)) or not access & _WRITE_ACCESS or access & 0x10000:
        raise ProtocolError("expected a new writable scan")
    unicode = bool(header.flags2 & _UNICODE)
    # Standalone filename begins at offset 83, so UTF-16 needs one pad byte.
    raw = block.data
    if unicode:
        if not raw.startswith(b"\0"):
            raise ProtocolError("missing filename alignment")
        raw = raw[1:]
    terminator = b"\0\0" if unicode else b"\0"
    if not raw.endswith(terminator) or size not in (len(raw), len(raw) - len(terminator)):
        raise ProtocolError("invalid filename length")
    # Samba counts the terminated name and appends one extra empty string.
    if size == len(raw) - len(terminator) and raw.endswith(terminator * 2):
        raw = raw[:size]
    name = sanitize_filename(_text(raw[:-len(terminator)], unicode))
    # FILE_WRITE_THROUGH and FILE_NO_INTERMEDIATE_BUFFERING both require sync.
    return Create(name, through=bool(options & 0x0A), reopen=disposition == 1)


def create_reply(fid: int, size: int = 0) -> Block:
    if size:
        allocation = (size + 4095) // 4096 * 4096
        return Block(NT_CREATE, pack("<5xHI32xIQQ5x", fid, 1, 0x80, allocation, size), b"")
    # MS-CIFS 2.2.4.64.2: 34 words, no oplock, created, normal disk file.
    return Block(NT_CREATE, pack("<5xHI32xI21x", fid, 2, 0x80), b"")
