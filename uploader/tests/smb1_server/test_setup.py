from struct import pack_into

import pytest

from scanner_drive_bridge.smb1_server.connection import Session
from scanner_drive_bridge.smb1_server.errors import ProtocolError
from scanner_drive_bridge.smb1_server.setup import validate_setup
from scanner_drive_bridge.smb1_server.wire import Block, Header, encode_blocks, parse_blocks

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


def establish(path, packet, admit):
    return Session.establish(packet, admit=admit, share="scans", inbox=path, max_bytes=1024)


@pytest.mark.parametrize("tid", [0, 0xFFFF])
def test_setup_then_separate_tree(tmp_path, tid):
    packet = request(tid=tid, mid=7, pid_high=4, pid_low=5, flags2=0x4000)
    seen = []

    def admit(raw):
        seen.append(raw)
        return 29

    client, reply = establish(tmp_path, packet, admit)
    assert seen == [packet]
    assert Header.parse(reply) == Header(0x73, flags=0x80, flags2=0x4000, uid=29, mid=7, pid_high=4, pid_low=5)
    assert reply[32:] == b"\x03\xff\0\0\0\0\0\x03\0" + bytes(3)
    with client:
        response = client.handle(encode_blocks(Header(0x75, uid=29), [TREE]))
        assert Header.parse(response).tid
        with pytest.raises(ProtocolError):
            client.handle(packet)


@pytest.mark.parametrize("decision", [None, False, True])
def test_denial_precedes_tree_processing(tmp_path, decision):
    bad_tree = Block(0x75, bytes(8), b"")
    packet = request(chain=(bad_tree,))
    with pytest.raises(ProtocolError, match="admission denied"):
        establish(tmp_path, packet, lambda _: decision)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("packet", [request(status=5), request(uid=5), request()[:-1]])
def test_invalid_request_never_reaches_admission(tmp_path, packet):
    with pytest.raises(ProtocolError):
        establish(tmp_path, packet, lambda _: pytest.fail("unexpected admission"))


def unicode_chain(gap, pad):
    fields = b"\0" + FIELDS.decode().encode("utf-16-le")
    path = "\\\\scanner\\scans\0".encode("utf-16-le")
    tree = Block(0x75, TREE.words, b"\0" + pad + path + b"A:\0")
    packet = bytearray(request(fields, flags2=0x8000, chain=(tree,)))
    offset = len(request(fields, flags2=0x8000))
    packet[offset:offset] = gap
    pack_into("<H", packet, 35, offset + len(gap))
    return bytes(packet)


@pytest.mark.parametrize("packet,offset", [
    (request(chain=(TREE,)), 44),
    (unicode_chain(b"", b""), 48),
    (unicode_chain(b"\0", b"\0"), 48),
])
def test_chained_setup_assigns_usable_tree(tmp_path, packet, offset):
    client, reply = establish(tmp_path, packet, lambda _: 29)
    header = Header.parse(reply)
    assert header.uid == 29
    assert header.tid
    assert header.flags == 0x80
    setup, tree = parse_blocks(reply)
    assert setup.words == bytes([0x75, 0, offset, 0, 0, 0])
    assert setup.data == bytes(offset - 41)
    assert tree.command == 0x75
    assert tree.data.startswith(b"A:\0")
    with client:
        drop = encode_blocks(Header(0x71, uid=29, tid=header.tid), [Block(0x71, b"", b"")])
        assert Header.parse(client.handle(drop)).status == 0


@pytest.mark.parametrize("packet", [
    unicode_chain(b"\0", b""),
    request(chain=(Block(0x75, TREE.words, TREE.data.replace(b"scans", b"other")),)),
])
def test_invalid_chained_share_returns_no_session(tmp_path, packet):
    with pytest.raises(ProtocolError):
        establish(tmp_path, packet, lambda _: 29)
    assert not list(tmp_path.iterdir())
