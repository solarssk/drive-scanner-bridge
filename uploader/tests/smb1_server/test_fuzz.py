"""Deterministic offline conformance checks for the two scanner input formats."""

import random
from struct import pack

import pytest

from scanner_drive_bridge.smb1_server.commands import Write, parse_file_request
from scanner_drive_bridge.smb1_server.errors import ProtocolError
from scanner_drive_bridge.smb1_server.negotiate import NO_DIALECT, select_dialect
from scanner_drive_bridge.smb1_server.wire import Block, Header, encode_blocks

NT1 = b"NT LM 0.12"


def offer(data, *, words=b"", flags=0):
    return encode_blocks(Header(0x72, flags=flags), [Block(0x72, words, data)])


@pytest.mark.parametrize("data", [b"", b"\x02", b"\x02\0", b"\x01NT LM 0.12\0", b"\x02NT LM 0.12\0\x02bad"])
def test_invalid_offer(data):
    packet = offer(data)
    with pytest.raises(ProtocolError):
        select_dialect(packet)


def test_offer_envelope():
    valid = b"\x02NT LM 0.12\0"
    assert select_dialect(offer(valid)) == 0
    assert select_dialect(offer(b"\x02SMB 2.002\0")) == NO_DIALECT
    for packet in (offer(valid, words=bytes(2)), offer(valid, flags=0x80), offer(valid) + b"x"):
        with pytest.raises(ProtocolError):
            select_dialect(packet)


def test_dialect_lists_fixed_seed():
    rng = random.Random(6501)
    for _ in range(5000):
        names = rng.choices([NT1, b"PC NETWORK PROGRAM 1.0", b"LANMAN1.0", b"SMB 2.002"], k=rng.randint(1, 10))
        data = b"".join(b"\x02" + name + b"\0" for name in names)
        expected = names.index(NT1) if NT1 in names else NO_DIALECT
        assert select_dialect(offer(data)) == expected
        # Keep the byte count consistent so the dialect parser sees the incomplete final entry.
        truncated = offer(data[:-1])
        with pytest.raises(ProtocolError):
            select_dialect(truncated)


def test_write_layouts_fixed_seed():
    rng = random.Random(6502)
    for _ in range(5000):
        fid = rng.randrange(1, 65535)
        offset = rng.getrandbits(32)
        mode = rng.randrange(2)
        padding = bytes(rng.randint(1, 8))
        data = rng.randbytes(rng.randrange(256))
        words = pack("<4xHIIHHHHH", fid, offset, 0, mode, 0, 0, len(data), 59 + len(padding))
        packet = encode_blocks(Header(0x2F), [Block(0x2F, words, padding + data)])
        assert parse_file_request(packet)[1] == Write(fid, offset, data, bool(mode))
        truncated = packet[:rng.randrange(len(packet))]
        with pytest.raises(ProtocolError):
            parse_file_request(truncated)
