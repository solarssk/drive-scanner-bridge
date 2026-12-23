from struct import unpack_from

import pytest

from scanner_drive_bridge.smb1_server import negotiate as codec
from scanner_drive_bridge.smb1_server.errors import ProtocolError
from scanner_drive_bridge.smb1_server.framing import MAX_PAYLOAD
from scanner_drive_bridge.smb1_server.wire import Block, Header, encode_blocks

NT1 = b"\x02NT LM 0.12\0"
OTHER = b"\x02SMB 2.002\0"


def offer(data, flags2=0):
    header = Header(0x72, flags=0x18, flags2=flags2, mid=17, pid_high=4, pid_low=5, uid=8, tid=9)
    return encode_blocks(header, [Block(0x72, b"", data)])


@pytest.mark.parametrize("data,flags2", [(OTHER, 0), (NT1, 0x0010)])
def test_refusal_has_no_setup_state(data, flags2):
    result = codec.negotiate(offer(data, flags2))
    assert result.reply[32:] == b"\x01\xff\xff\0\0"
    assert result.challenge is None
    assert result.session_key is None


@pytest.mark.parametrize("data,flags2,index,expected_flags", [
    (NT1, 0, 0, 0),
    (OTHER + NT1 + NT1, 0xC805, 1, 0xC001),
])
def test_nt1_response(monkeypatch, data, flags2, index, expected_flags):
    monkeypatch.setattr(codec.time, "time_ns", lambda: 123456789)
    result = codec.negotiate(offer(data, flags2))
    packet = result.reply
    assert Header.parse(packet) == Header(0x72, flags=0x98, flags2=expected_flags, mid=17, pid_high=4, pid_low=5)
    assert packet[32] == 17
    assert unpack_from("<HBHH", packet, 33) == (index, 3, 1, 1)
    maximum, raw, key, caps = unpack_from("<IIII", packet, 40)
    assert 4356 <= maximum <= MAX_PAYLOAD
    assert maximum % 4 == 0
    assert raw == 0
    assert key == result.session_key
    assert caps == 0x54
    assert unpack_from("<QhB", packet, 56) == (116444736001234567, 0, 8)
    assert unpack_from("<H", packet, 67)[0] == len(packet) - 69
    assert packet[69:77] == result.challenge
    assert packet[77:] == "WORKGROUP\0".encode("utf-16-le")
    assert repr(result) == "Negotiation()"


def test_reconnect_uses_new_state(monkeypatch):
    values = iter([1, 2])
    keys = iter([3, 4])
    monkeypatch.setattr(codec.secrets, "token_bytes", lambda n: bytes([next(values)]) * n)
    monkeypatch.setattr(codec.secrets, "randbits", lambda n: next(keys))
    first = codec.negotiate(offer(NT1))
    second = codec.negotiate(offer(NT1))
    assert (first.challenge, first.session_key) == (b"\x01" * 8, 3)
    assert (second.challenge, second.session_key) == (b"\x02" * 8, 4)


def test_invalid_tail_is_not_a_dialect_refusal():
    packet = offer(NT1 + b"\x02unfinished")
    with pytest.raises(ProtocolError):
        codec.negotiate(packet)
