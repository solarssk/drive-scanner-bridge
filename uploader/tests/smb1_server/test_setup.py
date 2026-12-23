from struct import pack_into

import pytest

from scanner_drive_bridge.smb1_server.errors import ProtocolError
from scanner_drive_bridge.smb1_server.setup import validate_setup
from scanner_drive_bridge.smb1_server.wire import Block, Header, encode_blocks

TREE = Block(0x75, bytes(6) + b"\1\0", b"\0\\\\scanner\\scans\0A:\0")
FIELDS = b"scanner\0\0device\0\0"


def request(data=FIELDS, *, sizes=(0, 0), words=26, chain=(), **header):
    params = bytearray(words)
    pack_into("<HH", params, 14, *sizes)
    return encode_blocks(Header(0x73, **header), [Block(0x73, bytes(params), data), *chain])


@pytest.mark.parametrize("chain", [(), (TREE,)])
def test_setup_envelope(chain):
    assert validate_setup(request(chain=chain)) is None


@pytest.mark.parametrize("prefix,pad", [(b"xx", b"\0"), (b"x", b"")])
def test_setup_unicode_alignment(prefix, pad):
    strings = "Łódź\0\0device\0\0".encode("utf-16-le")
    validate_setup(request(prefix + pad + strings, sizes=(1, len(prefix) - 1), flags2=0x8000))


def padded_chain(padding):
    packet = bytearray(request(chain=(TREE,)))
    offset = len(request())
    packet[offset:offset] = padding
    pack_into("<H", packet, 35, offset + len(padding))
    return bytes(packet)


def test_setup_aligned_chain():
    validate_setup(padded_chain(bytes(2)))


@pytest.mark.parametrize("packet", [
    encode_blocks(Header(0x75), [TREE]), request(flags=0x80), request(status=1), request(uid=1),
    request(flags2=0x0800), request(words=24), request(words=28),
    request(chain=(Block(0x74, bytes(4), b""),)), request(chain=(TREE, TREE)),
    request(chain=(Block(0x75, bytes(4), b""),)), padded_chain(b"x"), padded_chain(bytes(4)),
    request() + b"x", request(chain=(TREE,)) + b"x",
    request(sizes=(65535, 1)), request(sizes=(1, 65535)), request(flags2=0x8000),
    request(b"\0x", flags2=0x8000), request(b"\xff" + FIELDS),
    request(FIELDS[:-1]), request(FIELDS + b"x"), request(FIELDS + b"\0"),
])
def test_invalid_setup(packet):
    with pytest.raises(ProtocolError):
        validate_setup(packet)


def test_opaque_fields_are_skipped():
    validate_setup(request(b"\xff\0\xfe" + FIELDS, sizes=(2, 1)))
