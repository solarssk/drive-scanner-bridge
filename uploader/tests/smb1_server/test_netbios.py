from io import BytesIO

import pytest

from scanner_drive_bridge.smb1_server.errors import ProtocolError
from scanner_drive_bridge.smb1_server.framing import MAX_PAYLOAD, Transport, encode_message, read_frame
from scanner_drive_bridge.smb1_server.netbios import POSITIVE_RESPONSE, decode_name, encode_name, read_session_request

CALLED = b"\x20FDEFFCFGEFFCCACACACACACACACACACA\x00"
CALLING = b"\x20FAFCFEDDDBCACACACACACACACACACAAA\x00"


def test_session_request_known_names():
    assert encode_name("server", 0x20) == CALLED
    assert encode_name("prt31", 0) == CALLING
    assert read_session_request(BytesIO(b"\x81\0\0D" + CALLED + CALLING)) == ((b"SERVER", 32), (b"PRT31", 0))
    assert POSITIVE_RESPONSE == bytes.fromhex("82000000")


@pytest.mark.parametrize("bad", [b"", CALLED[:-1], CALLED[:-1] + b"X", b" " + b"Z" * 32 + b"\0"])
def test_invalid_name(bad):
    with pytest.raises(ProtocolError):
        decode_name(bad)
    with pytest.raises(ValueError):
        encode_name("A" * 16, 0)


class Fragmented(BytesIO):
    def read(self, size=-1):
        return super().read(min(3, size))


@pytest.mark.parametrize("transport", list(Transport))
def test_exact_read_and_extended_length(transport):
    data = bytes(65536)
    assert encode_message(data)[:4] == b"\0\1\0\0"
    stream = Fragmented(encode_message(data) + encode_message(b"next"))
    assert read_frame(stream, transport) == data
    assert read_frame(stream, transport) == b"next"


@pytest.mark.parametrize("prefix", [b"", bytes(4), b"\x81\0\0D", b"\0\2\0\0", b"\0\0\0\3ab"])
def test_frame_rejected(prefix):
    with pytest.raises(ProtocolError):
        read_frame(BytesIO(prefix), Transport.NETBIOS)


def test_oversize_rejected_before_body():
    packet = BytesIO((MAX_PAYLOAD + 1).to_bytes(4, "big") + b"body")
    with pytest.raises(ProtocolError):
        read_frame(packet, Transport.DIRECT)
    assert packet.tell() == 4
    with pytest.raises(ProtocolError):
        read_session_request(BytesIO(b"\x81\0\0\1X"))
    with pytest.raises(ValueError):
        read_frame(BytesIO(), Transport.DIRECT, session_request=True)
    with pytest.raises(ValueError):
        encode_message(bytes(MAX_PAYLOAD + 1))
