import os
from struct import pack

import pytest

from scanner_drive_bridge.smb1_server.commands import Close, Write, parse_file_request
from scanner_drive_bridge.smb1_server.connection import OpenFile
from scanner_drive_bridge.smb1_server.errors import ProtocolError
from scanner_drive_bridge.smb1_server.files import IncomingFileWriter
from scanner_drive_bridge.smb1_server.wire import Block, Header, encode_blocks

# Independent fixture: TID 2, UID 3, FID 0x1234, one pad byte and three data bytes.
WRITE = bytes.fromhex(
    "ff534d42 2f 00000000 18 0140 0000 0000000000000000 0000 0200 0100 0300 0400 "
    "0c ff000000 3412 00000000 00000000 0000 0300 0000 0300 3c00 0400 00 616263"
)
CLOSE = WRITE[:4] + b"\x04" + WRITE[5:32] + bytes.fromhex("03 3412 ffffffff 0000")


def change(packet, index, value):
    return packet[:index] + pack("<H", value) + packet[index + 2:]


def opened(tmp_path):
    writer = IncomingFileWriter(tmp_path, "scan.pdf", max_bytes=1024)
    return OpenFile(writer, uid=3, tid=2, fid=0x1234)


def test_fixed_fields_and_full_32_bit_offset():
    assert parse_file_request(WRITE)[1] == Write(0x1234, 0, b"abc", False)
    assert parse_file_request(change(WRITE, 41, 1))[1] == Write(0x1234, 65536, b"abc", False)
    assert parse_file_request(CLOSE)[1] == Close(0x1234)


def test_complete_transfer(tmp_path):
    with opened(tmp_path) as file:
        reply = file.handle(WRITE)
        assert reply == Block(0x2F, bytes.fromhex("ff000000 0300 ffff 00000000"), b"")
        file.handle(change(WRITE, 39, 3)[:-3] + b"def")
        assert not (tmp_path / "scan.pdf").exists()
        assert file.handle(CLOSE) == Block(4, b"", b"")
        assert file.published == tmp_path / "scan.pdf"
        with pytest.raises(ProtocolError):
            file.handle(CLOSE)
    assert (tmp_path / "scan.pdf").read_bytes() == b"abcdef"


@pytest.mark.parametrize("packet", [
    change(WRITE, 55, 1), change(WRITE, 55, len(WRITE)), change(WRITE, 55, 58),
    change(WRITE, 53, 4), change(WRITE, 53, 65535), change(WRITE, 53, 2),
    change(WRITE, 51, 1), change(WRITE, 47, 4), WRITE[:-1], WRITE + b"x",
    change(WRITE, 24, 9), change(WRITE, 28, 9), change(WRITE, 37, 9), change(CLOSE, 33, 9),
    change(WRITE, 5, 1), WRITE[:9] + b"\x80" + WRITE[10:], CLOSE + b"x",
    WRITE[:32] + b"\x02\xff\0\0\0\0\0", CLOSE[:32] + bytes(3),
    encode_blocks(Header(0x2F), [Block(0x2F, bytes(24), b""), Block(4, bytes(6), b"")]),
])
def test_bad_request_aborts_previous_bytes(tmp_path, packet):
    file = opened(tmp_path)
    file.handle(WRITE)
    with pytest.raises(ProtocolError):
        file.handle(packet)
    with pytest.raises(ProtocolError):
        file.handle(CLOSE)
    assert file.published is None
    assert list(tmp_path.iterdir()) == []


def test_disconnect_without_close(tmp_path):
    with opened(tmp_path) as file:
        file.handle(WRITE)
    assert not list(tmp_path.iterdir())


def test_disk_failure_on_write_through(tmp_path, monkeypatch):
    def fail(_fd):
        raise OSError("sync failed")

    with opened(tmp_path) as file:
        monkeypatch.setattr(os, "fsync", fail)
        packet = change(WRITE, 47, 1)
        with pytest.raises(OSError, match="sync failed"):
            file.handle(packet)
    assert not list(tmp_path.iterdir())


def test_zero_length_write_does_not_change_file(tmp_path):
    with opened(tmp_path) as file:
        file.handle(WRITE)
        empty = change(change(WRITE[:-3], 53, 0), 57, 1)
        assert file.handle(empty).words[4:6] == bytes(2)
        file.handle(CLOSE)
    assert (tmp_path / "scan.pdf").read_bytes() == b"abc"
