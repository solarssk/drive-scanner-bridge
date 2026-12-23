import pytest

from scanner_drive_bridge.smb1_server.errors import ProtocolError
from scanner_drive_bridge.smb1_server.wire import Block, Header, encode_blocks, parse_blocks

HEADER = bytes.fromhex("ff534d42 73 00000000 18 01c8 3412 0001020304050607 0000 0100 0200 0300 0400")


def test_known_header_fields():
    header = Header.parse(HEADER)
    assert header == Header(0x73, 0, 0x18, 0xC801, 0x1234, bytes(range(8)), 0, 1, 2, 3, 4)
    assert header.encode() == HEADER
    with pytest.raises(ValueError):
        Header(0x73, signature=b"short").encode()


def test_chain_uses_absolute_offsets_and_preserves_input():
    blocks = [Block(0x73, bytes(4), b"abc"), Block(0x75, bytes(4), b"share")]
    packet = encode_blocks(Header.parse(HEADER), blocks)
    assert packet == HEADER + bytes.fromhex("02 75002a00 0300 616263 02 ff000000 0500") + b"share"
    result = parse_blocks(packet)
    assert [b.command for b in result] == [0x73, 0x75]
    assert [b.data for b in result] == [b"abc", b"share"]
    assert blocks[0].words == bytes(4)


def test_plain_command():
    block = Block(0x72, b"", b"NT LM 0.12")
    assert parse_blocks(encode_blocks(Header(0x72), [block])) == [block]


@pytest.mark.parametrize("offset", [0, 32, 38, 39, 65535])
def test_bad_chain_offset(offset):
    with pytest.raises(ProtocolError, match="offset"):
        parse_blocks(HEADER + b"\x02\x75\0" + offset.to_bytes(2, "little") + b"\0\0")


def test_truncated_messages_fail_cleanly():
    msg = encode_blocks(Header.parse(HEADER), [Block(0x73, bytes(4), b"abc")])
    for end in range(len(msg)):
        with pytest.raises(ProtocolError):
            parse_blocks(msg[:end])
    for packet in (bytes(32), HEADER + bytes(3)):
        with pytest.raises(ProtocolError):
            parse_blocks(packet)


def test_bounded_chain():
    block = Block(0x73, bytes(4), b"")
    packet = bytearray(encode_blocks(Header(0x73), [block] * 8))
    packet[-6:-2] = bytes([0x73, 0, len(packet), 0])
    with pytest.raises(ProtocolError, match="too many"):
        parse_blocks(bytes(packet) + bytes(7))


@pytest.mark.parametrize("blocks", [
    [], [Block(1, b"", b"")], [Block(0x73, bytes(4), b"")] * 9,
    [Block(0x73, bytes(3), b"")], [Block(0x73, bytes(2), b"")],
    [Block(0x73, bytes(512), b"")], [Block(0x73, bytes(4), bytes(65536))],
    [Block(0x73, bytes(4), bytes(65535)), Block(4, b"", b"")],
    [Block(0x73, bytes(4), b""), Block(4, b"", b""), Block(4, b"", b"")],
])
def test_invalid_output(blocks):
    with pytest.raises(ValueError):
        encode_blocks(Header(0x73), blocks)
