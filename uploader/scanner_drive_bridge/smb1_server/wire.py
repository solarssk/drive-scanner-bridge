"""SMB1 header and command blocks (MS-CIFS section 2.2.3).

Offsets are absolute inside one SMB payload, excluding the transport prefix.
Keep parsing independent of session policy and file operations.
"""

from dataclasses import dataclass
from struct import Struct

from .errors import ProtocolError

_HEADER = Struct("<4sBIBHH8sHHHHH")
_U16 = Struct("<H")
_ANDX = Struct("<BBH")
_ANDX_COMMANDS = frozenset({0x24, 0x2F, 0x73, 0x74, 0x75, 0xA2})
_REPLY = 0x80
_END = 0xFF
_MAX_BLOCKS = 8


@dataclass(frozen=True)
class Header:
    command: int
    status: int = 0
    flags: int = 0
    flags2: int = 0
    pid_high: int = 0
    signature: bytes = bytes(8)
    reserved: int = 0
    tid: int = 0
    pid_low: int = 0
    uid: int = 0
    mid: int = 0

    @classmethod
    def parse(cls, packet: bytes) -> "Header":
        if len(packet) < _HEADER.size or packet[:4] != b"\xffSMB":
            raise ProtocolError("invalid SMB1 header")
        return cls(*_HEADER.unpack_from(packet)[1:])

    def encode(self) -> bytes:
        if len(self.signature) != 8:
            raise ValueError("the signature field must contain eight bytes")
        return _HEADER.pack(
            b"\xffSMB", self.command, self.status, self.flags, self.flags2, self.pid_high,
            self.signature, self.reserved, self.tid, self.pid_low, self.uid, self.mid,
        )


@dataclass(frozen=True)
class Block:
    """Raw parameter words (including any AndX prefix) and the byte area."""

    command: int
    words: bytes
    data: bytes


def _empty_error(header: Header, block: Block) -> bool:
    # MS-CIFS 3.3.4.1.2: an ordinary error ends the chain without an AndX prefix.
    return bool(header.flags & _REPLY) and header.status != 0 and not block.words and not block.data


def _read_block(packet: bytes, start: int, command: int) -> tuple[Block, int]:
    if start >= len(packet):
        raise ProtocolError("missing word count")
    words_start = start + 1
    words_end = words_start + packet[start] * 2
    data_start = words_end + _U16.size
    if data_start > len(packet):
        raise ProtocolError("truncated parameter words or byte count")
    end = data_start + _U16.unpack_from(packet, words_end)[0]
    if end > len(packet):
        raise ProtocolError("truncated byte area")
    words = packet[words_start:words_end]
    block = Block(command, words, packet[data_start:end])
    return block, end


def parse_blocks(packet: bytes) -> list[Block]:
    header = Header.parse(packet)
    command = header.command
    start = _HEADER.size
    blocks = []
    for _ in range(_MAX_BLOCKS):
        block, end = _read_block(packet, start, command)
        blocks.append(block)
        if end == len(packet) and _empty_error(header, block):
            return blocks
        if command not in _ANDX_COMMANDS:
            return blocks
        if len(block.words) < _ANDX.size:
            raise ProtocolError("missing AndX prefix")
        command, _, start = _ANDX.unpack_from(block.words)
        if command == _END:
            return blocks
        if start < end or start >= len(packet):
            raise ProtocolError("invalid AndX offset")
    raise ProtocolError("too many chained commands")


def _append_block(packet: bytearray, block: Block) -> int:
    """Append one command and return the offset of its parameter words."""
    if len(block.words) % 2 or len(block.words) > 510 or len(block.data) > 65535:
        raise ValueError("invalid block length")
    packet.append(len(block.words) // 2)
    words_start = len(packet)
    packet.extend(block.words)
    packet.extend(_U16.pack(len(block.data)))
    packet.extend(block.data)
    return words_start


def _patch_link(packet: bytearray, block: Block, words_start: int, following: Block | None) -> None:
    if block.command not in _ANDX_COMMANDS:
        if following is not None:
            raise ValueError("only AndX commands can be chained")
        return
    if len(block.words) < _ANDX.size or (following is not None and len(packet) > 65535):
        raise ValueError("invalid AndX block")
    command = following.command if following is not None else _END
    offset = len(packet) if following is not None else 0
    _ANDX.pack_into(packet, words_start, command, 0, offset)


def encode_blocks(header: Header, blocks: list[Block]) -> bytes:
    """Build a message and patch the AndX links without modifying caller data."""
    if not blocks or len(blocks) > _MAX_BLOCKS or header.command != blocks[0].command:
        raise ValueError("invalid command chain")
    packet = bytearray(header.encode())
    for index, block in enumerate(blocks):
        words_start = _append_block(packet, block)
        more = index + 1 < len(blocks)
        if not more and _empty_error(header, block):
            return bytes(packet)
        _patch_link(packet, block, words_start, blocks[index + 1] if more else None)
    return bytes(packet)
