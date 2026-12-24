import os
from io import BytesIO
from struct import pack, unpack_from
from unittest.mock import Mock

import pytest

from scanner_drive_bridge.smb1_server.connection import Session
from scanner_drive_bridge.smb1_server.errors import ProtocolError
from scanner_drive_bridge.smb1_server.framing import Transport, encode_message, read_frame
from scanner_drive_bridge.smb1_server.handler import ScannerHandler
from scanner_drive_bridge.smb1_server.multipart import MultipartWriter, publish_ready
from scanner_drive_bridge.smb1_server.netbios import POSITIVE_RESPONSE, encode_name
from scanner_drive_bridge.smb1_server.probe import Probe
from scanner_drive_bridge.smb1_server.wire import Block, Header, encode_blocks, parse_blocks


def session(path):
    return Session(uid=29, share="scans", inbox=path, max_bytes=1024)


def message(cmd, words=b"", data=b"", *, tid=0, uid=29, flags2=0x4000):
    header = Header(cmd, uid=uid, tid=tid, mid=17, pid_low=42, flags2=flags2)
    return encode_blocks(header, [Block(cmd, words, data)])


def connect(path=r"\\printer\SCANS", *, unicode=False, service=b"A:", uid=29):
    data = b"\0" + (path + "\0").encode("utf-16-le" if unicode else "ascii") + service + b"\0"
    return message(0x75, bytes(6) + b"\1\0", data, uid=uid, flags2=0xC000 if unicode else 0x4000)


def create(tid, name="scan.pdf", *, unicode=False, disposition=2, access=2, options=0, root=0):
    filename = name.encode("utf-16-le" if unicode else "ascii")
    words = bytearray(48)
    words[5:7] = pack("<H", len(filename))
    words[11:19] = pack("<II", root, access)
    words[35:43] = pack("<II", disposition, options)
    data = b"\0" + filename + b"\0\0" if unicode else filename + b"\0"
    return message(0xA2, bytes(words), data, tid=tid, flags2=0xC000 if unicode else 0x4000)


def start(client, **kwargs):
    reply = client.handle(connect())
    header = Header.parse(reply)
    assert (header.uid, header.mid, header.pid_low) == (29, 17, 42)
    assert header.flags & 0x80
    assert header.tid
    assert parse_blocks(reply)[0].data == b"A:\0\0"
    return header.tid, open_scan(client, header.tid, **kwargs)


def open_scan(client, tid, **kwargs):
    reply = client.handle(create(tid, **kwargs))
    words = parse_blocks(reply)[0].words
    assert len(words) == 68
    assert words[4] == 0
    fid, action = unpack_from("<HI", words, 5)
    assert action == 2
    assert fid
    return fid


def write(tid, fid, *, uid=29):
    return message(0x2F, bytes(4) + pack("<H", fid) + bytes(14) + pack("<HH", 3, 60), b"\0PDF", tid=tid, uid=uid)


def close(tid, fid):
    return message(4, pack("<HI", fid, 0), tid=tid)


@pytest.mark.parametrize("name,unicode", [("scan.pdf", False), ("Łódź.pdf", True)])
def test_full_session(tmp_path, name, unicode):
    with session(tmp_path) as client:
        reply = client.handle(connect(unicode=unicode, service=b"?????"))
        tid = Header.parse(reply).tid
        fid = open_scan(client, tid, name=name, unicode=unicode)
        client.handle(write(tid, fid))
        assert not (tmp_path / name).exists()
        client.handle(close(tid, fid))
        assert (tmp_path / name).read_bytes() == b"PDF"
        client.handle(message(0x71, tid=tid))
        client.handle(message(0x74, bytes(4)))
        reconnect = connect()
        with pytest.raises(ProtocolError):
            client.handle(reconnect)


@pytest.mark.parametrize("packet", [
    connect(uid=0), connect(path=r"\\printer\other"), connect(path=r"\\printer\scans\child"),
    connect(service=b"IPC"), connect(path="scans"), connect(path=r"\\printer\IPC$"),
    message(0x75, bytes(4)), message(0x75, bytes(8)), connect() + b"x",
    create(1), write(1, 2), close(1, 2),
])
def test_no_implicit_access(tmp_path, packet):
    with session(tmp_path) as client, pytest.raises(ProtocolError):
        client.handle(packet)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("kwargs", [
    {"name": "../x"}, {"name": "x\0y"}, {"root": 3}, {"disposition": 1}, {"access": 1},
    {"access": 0x10002}, {"options": 1}, {"options": 0x1000}, {"options": 0x2000},
])
def test_create_rejects_non_scan_operations(tmp_path, kwargs):
    with session(tmp_path) as client:
        tid = Header.parse(client.handle(connect())).tid
        packet = create(tid, **kwargs)
        with pytest.raises(ProtocolError):
            client.handle(packet)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("end", ["disconnect", "logoff", "eof", "wrong_uid", "wrong_tid", "second_open"])
def test_teardown_discards_open_file(tmp_path, end):
    with session(tmp_path) as client:
        tid, fid = start(client)
        client.handle(write(tid, fid))
        if end == "disconnect":
            client.handle(message(0x71, tid=tid))
            new_tid = Header.parse(client.handle(connect())).tid
            assert new_tid != tid
            stale_close = close(tid, fid)
            with pytest.raises(ProtocolError):
                client.handle(stale_close)
        elif end == "logoff":
            client.handle(message(0x74, bytes(4)))
        elif end != "eof":
            bad = {"wrong_uid": write(tid, fid, uid=30), "wrong_tid": write(tid+1, fid), "second_open": create(tid)}
            with pytest.raises(ProtocolError):
                client.handle(bad[end])
    assert not list(tmp_path.iterdir())


def test_stale_close_does_not_publish_new_writer(tmp_path):
    with session(tmp_path) as client:
        tid, first = start(client)
        client.handle(write(tid, first))
        client.handle(close(tid, first))
        second = open_scan(client, tid, name="new.pdf")
        assert second != first
        client.handle(write(tid, second))
        stale_close = close(tid, first)
        with pytest.raises(ProtocolError):
            client.handle(stale_close)
    assert list(tmp_path.iterdir()) == [tmp_path / "scan.pdf"]


@pytest.mark.parametrize("options", [2, 8])
def test_create_write_through(tmp_path, monkeypatch, options):
    with session(tmp_path) as client:
        tid, fid = start(client, options=options)
        calls = []
        monkeypatch.setattr(os, "fsync", calls.append)
        client.handle(write(tid, fid))
        assert len(calls) == 1


@pytest.mark.parametrize("flags2,status", [(0x4000, 0xC00000BB), (0, 0xFFFF0002)])
def test_locking_reports_unsupported_without_dropping_session(tmp_path, flags2, status):
    with session(tmp_path) as client:
        tid, fid = start(client)
        reply = client.handle(message(0x24, bytes(16), tid=tid, flags2=flags2))
        assert Header.parse(reply).status == status
        assert parse_blocks(reply) == [Block(0x24, b"", b"")]
        client.handle(write(tid, fid))
        client.handle(close(tid, fid))


@pytest.mark.parametrize("bad", [b"\0\x00\xd8\0\0", b"xx\0\0\0", b"\0a\0"])
def test_malformed_unicode(tmp_path, bad):
    with session(tmp_path) as client:
        tid = Header.parse(client.handle(connect())).tid
        packet = create(tid, name="a", unicode=True)
        malformed = packet[:81] + pack("<H", len(bad)) + bad
        with pytest.raises(ProtocolError):
            client.handle(malformed)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("uid,share,limit", [
    (0, "scans", 1), (0xFFFF, "scans", 1), (29, "", 1), (29, "a/b", 1),
    (29, "a\\b", 1), (29, "scan\0s", 1), (29, "scans", 0), (29, "scans", -1),
])
def test_invalid_session_configuration(tmp_path, uid, share, limit):
    with pytest.raises(ValueError, match="invalid session configuration"):
        Session(uid=uid, share=share, inbox=tmp_path, max_bytes=limit)
    assert not list(tmp_path.iterdir())


def test_exhausted_ids_close_session_without_reusing_a_handle(tmp_path):
    with session(tmp_path) as client:
        tid = Header.parse(client.handle(connect())).tid
        # Start at the final usable ID rather than opening thousands of files.
        client._next_id = 0xFFFE
        fid = open_scan(client, tid)
        assert fid == 0xFFFE
        client.handle(write(tid, fid))
        client.handle(close(tid, fid))
        new_scan = create(tid, name="new.pdf")
        with pytest.raises(ProtocolError, match="session identifiers exhausted"):
            client.handle(new_scan)
        reconnect = connect()
        with pytest.raises(ProtocolError, match="invalid session request"):
            client.handle(reconnect)
    assert list(tmp_path.iterdir()) == [tmp_path / "scan.pdf"]
    assert (tmp_path / "scan.pdf").read_bytes() == b"PDF"


@pytest.mark.parametrize("word_count", [23, 25])
def test_create_requires_exact_parameter_size(tmp_path, word_count):
    with session(tmp_path) as client:
        tid = Header.parse(client.handle(connect())).tid
        valid = parse_blocks(create(tid))[0]
        words = valid.words[:word_count * 2].ljust(word_count * 2, b"\0")
        packet = message(0xA2, words, valid.data, tid=tid)
        with pytest.raises(ProtocolError, match="invalid create parameters"):
            client.handle(packet)
    assert not list(tmp_path.iterdir())


def frames(*packets):
    return BytesIO(b"".join(map(encode_message, packets)))


@pytest.mark.parametrize("packet,expected", [
    (connect(path=r"\\printer\private"), "0x75"),
    (b"private", "invalid"),
])
def test_session_reports_rejected_command_without_packet_data(tmp_path, caplog, packet, expected):
    client = session(tmp_path)
    stream = frames(packet)
    with caplog.at_level("INFO"), pytest.raises(ProtocolError):
        client.serve(stream, Transport.DIRECT, pytest.fail)
    assert caplog.messages == [
        f"SMB session interrupted on port 445 stage=request last_command={expected} error=ProtocolError"
    ]


def test_session_distinguishes_eof_after_setup(tmp_path, caplog):
    with caplog.at_level("INFO"):
        session(tmp_path).serve(frames(), Transport.NETBIOS, pytest.fail)
    assert caplog.messages == ["SMB peer disconnected immediately after setup on port 139"]


def test_session_reports_reply_failure_without_exception_text(tmp_path, caplog):
    def fail(reply):
        raise OSError("private")

    client = session(tmp_path)
    stream = frames(connect())
    with caplog.at_level("INFO"), pytest.raises(OSError):
        client.serve(stream, Transport.DIRECT, fail)
    assert caplog.messages == ["SMB session interrupted on port 445 stage=reply last_command=0x75 error=OSError"]


@pytest.mark.parametrize("transport", list(Transport))
def test_serve_stops_after_logoff(tmp_path, transport):
    client = session(tmp_path)
    tid, fid = start(client)
    stream = frames(write(tid, fid), close(tid, fid), message(0x74, bytes(4)), connect())
    replies = []
    client.serve(stream, transport, replies.append)
    assert [Header.parse(read_frame(BytesIO(reply), transport)).command for reply in replies] == [0x2F, 4, 0x74]
    assert stream.read() == encode_message(connect())
    assert (tmp_path / "scan.pdf").read_bytes() == b"PDF"


@pytest.mark.parametrize("tail", [b"", b"\0\0", b"\0\0\0\x04ab"])
def test_serve_aborts_on_eof(tmp_path, tail, caplog):
    client = session(tmp_path)
    tid, fid = start(client)
    stream = BytesIO(encode_message(write(tid, fid)) + tail)
    replies = []
    reason = "incomplete transport frame" if tail else "disconnect during open scan"
    with caplog.at_level("INFO"), pytest.raises(ProtocolError, match=reason):
        client.serve(stream, Transport.DIRECT, replies.append)
    assert caplog.messages == [
        "SMB session interrupted on port 445 stage=receive last_command=0x2F error=ProtocolError"
    ]
    assert len(replies) == 1
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("published", [False, True])
def test_serve_timeout_sending_reply(tmp_path, published):
    client = session(tmp_path)
    tid, fid = start(client)
    client.handle(write(tid, fid))

    def timeout(reply):
        raise TimeoutError

    packet = close(tid, fid) if published else write(tid, fid)
    stream = frames(packet)
    with pytest.raises(TimeoutError):
        client.serve(stream, Transport.DIRECT, timeout)
    if published:
        assert (tmp_path / "scan.pdf").read_bytes() == b"PDF"
    else:
        assert not list(tmp_path.iterdir())
    reconnect = connect()
    with pytest.raises(ProtocolError):
        client.handle(reconnect)


def setup_exchange():
    offer = message(0x72, data=b"\x02NT LM 0.12\0", uid=0)
    setup = message(0x73, bytes(26), b"printer\0\0device\0\0", uid=0)
    return offer, setup


@pytest.mark.parametrize("transport", list(Transport))
def test_connection_upload(tmp_path, transport):
    offer, setup = setup_exchange()
    data = frames(
        offer, setup, connect(), create(1), write(1, 2), close(1, 2), message(0x74, bytes(4)),
    ).getvalue()
    if transport is Transport.NETBIOS:
        data = b"\x81\0\0D" + encode_name("server", 32) + encode_name("scanner", 0) + data
    client = Mock()
    stream = BytesIO(data)
    client.recv.side_effect = stream.read
    admit = Mock(return_value=29)
    ScannerHandler(tmp_path, "scans", admit, max_bytes=1024)(client, transport)
    assert (tmp_path / "scan.pdf").read_bytes() == b"PDF"
    replies = [call.args[0] for call in client.sendall.call_args_list]
    if transport is Transport.NETBIOS:
        assert replies.pop(0) == POSITIVE_RESPONSE
    negotiation, raw = admit.call_args.args
    assert raw == setup
    assert negotiation.challenge
    assert encode_message(negotiation.reply) == replies[0]
    headers = [Header.parse(read_frame(BytesIO(reply), transport)) for reply in replies]
    assert [h.command for h in headers] == [0x72, 0x73, 0x75, 0xA2, 0x2F, 4, 0x74]
    assert all(h.status == 0 and h.uid == 29 for h in headers[1:])


def test_refused_dialect_stops_before_admission(tmp_path):
    client = Mock()
    client.recv.side_effect = frames(message(0x72, data=b"\x02other\0", uid=0)).read
    admit = Mock()
    ScannerHandler(tmp_path, "scans", admit, max_bytes=1024)(client, Transport.DIRECT)
    admit.assert_not_called()
    assert client.sendall.call_count == 1


@pytest.mark.parametrize("uid", [None, 29])
def test_denial_or_interrupted_upload_never_publishes(tmp_path, uid):
    client = Mock()
    client.recv.side_effect = frames(*setup_exchange(), connect(), create(1), write(1, 2)).read
    handler = ScannerHandler(tmp_path, "scans", lambda offer, raw: uid)
    with pytest.raises(ProtocolError):
        handler(client, Transport.DIRECT)
    assert client.sendall.call_count == (1 if uid is None else 5)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("unicode", [False, True])
def test_samba_create_counts_first_terminator(tmp_path, unicode):
    with session(tmp_path) as client:
        tid = Header.parse(client.handle(connect())).tid
        original = create(tid, unicode=unicode)
        block = parse_blocks(original)[0]
        terminator = bytes(2 if unicode else 1)
        words = bytearray(block.words)
        words[5:7] = pack("<H", len(block.data) - int(unicode))
        packet = encode_blocks(Header.parse(original), [Block(0xA2, bytes(words), block.data + terminator)])
        fid = unpack_from("<H", parse_blocks(client.handle(packet))[0].words, 5)[0]
        client.handle(write(tid, fid))
        client.handle(close(tid, fid))
    assert (tmp_path / "scan.pdf").read_bytes() == b"PDF"


@pytest.mark.parametrize("suffix", [b"\0\0", b"X\0", b"\0hidden\0"])
def test_create_rejects_unaccounted_trailing_bytes(tmp_path, suffix):
    with session(tmp_path) as client:
        tid = Header.parse(client.handle(connect())).tid
        original = create(tid)
        block = parse_blocks(original)[0]
        packet = encode_blocks(Header.parse(original), [Block(0xA2, block.words, block.data + suffix)])
        with pytest.raises(ProtocolError):
            client.handle(packet)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("transport", list(Transport))
def test_disconnect_after_close_is_clean(tmp_path, transport):
    client = session(tmp_path)
    tid, fid = start(client)
    replies = []
    client.serve(frames(write(tid, fid), close(tid, fid)), transport, replies.append)
    assert len(replies) == 2
    assert (tmp_path / "scan.pdf").read_bytes() == b"PDF"
    reconnect = connect()
    with pytest.raises(ProtocolError):
        client.handle(reconnect)


def test_truncated_prefix_after_close_still_fails(tmp_path):
    client = session(tmp_path)
    stream = BytesIO(b"\0")
    with pytest.raises(ProtocolError, match="incomplete transport frame"):
        client.serve(stream, Transport.DIRECT, pytest.fail)


@pytest.mark.parametrize("transport", list(Transport))
def test_trickle_cannot_extend_handshake(tmp_path, monkeypatch, transport):
    clock = Mock(return_value=100)
    monkeypatch.setattr("scanner_drive_bridge.smb1_server.handler.monotonic", clock)
    client = Mock()

    packet = frames(setup_exchange()[0])
    if transport is Transport.NETBIOS:
        packet = BytesIO(b"\x81\0\0D" + encode_name("server", 32) + encode_name("scanner", 0))

    def trickle(size):
        clock.return_value += 20
        return packet.read(1)

    client.recv.side_effect = trickle
    handler = ScannerHandler(tmp_path, "scans", Mock())
    with pytest.raises(TimeoutError):
        handler(client, transport)
    assert client.recv.call_count == 45
    client.sendall.assert_not_called()


@pytest.mark.parametrize("late_close", [True, False])
def test_deadline_during_close(tmp_path, monkeypatch, late_close):
    clock = Mock(return_value=0)
    monkeypatch.setattr("scanner_drive_bridge.smb1_server.handler.monotonic", clock)
    client = Mock()
    prefix = frames(*setup_exchange(), connect(), create(1), write(1, 2))
    final = frames(close(1, 2))

    def receive(size):
        if client.sendall.call_count < 5:
            return prefix.read(size)
        data = final.read(size)
        if final.tell() == len(final.getvalue()) and late_close:
            clock.return_value = 900
        return data

    def reply(data):
        if client.sendall.call_count == 5:
            clock.return_value = 898
        elif client.sendall.call_count == 6:
            clock.return_value = 900

    client.recv.side_effect = receive
    client.sendall.side_effect = reply
    handler = ScannerHandler(tmp_path, "scans", lambda offer, raw: 29)
    with pytest.raises(TimeoutError):
        handler(client, Transport.DIRECT)
    client.settimeout.assert_called_with(2)
    if late_close:
        assert client.sendall.call_count == 5
        assert not list(tmp_path.iterdir())
    else:
        assert client.sendall.call_count == 6
        assert (tmp_path / "scan.pdf").read_bytes() == b"PDF"


def core_write(tid, fid, offset=0, payload=b""):
    words = pack("<HHIH", fid, len(payload), offset, 0)
    return message(0x0B, words, pack("<BH", 1, len(payload)) + payload, tid=tid)


def test_scanner_empty_probe_and_real_scan(tmp_path):
    with session(tmp_path) as client:
        tid, fid = start(client, disposition=5, access=0x112, options=0x40)
        packet = core_write(tid, fid)
        assert len(packet) == 48
        assert parse_blocks(client.handle(packet)) == [Block(0x0B, bytes(2), b"")]
        client.handle(close(tid, fid))
        assert not list(tmp_path.iterdir())
        fid = open_scan(client, tid)
        client.handle(core_write(tid, fid, 6))
        client.handle(write(tid, fid))
        result = client.handle(core_write(tid, fid, 3, b"end"))
        assert parse_blocks(result) == [Block(0x0B, pack("<H", 3), b"")]
        client.handle(close(tid, fid))
    assert (tmp_path / "scan.pdf").read_bytes() == b"PDFend"


@pytest.mark.parametrize("end", [0, 1, 2])
def test_core_write_shrinks_private_file(tmp_path, end):
    original = tmp_path / "scan.pdf"
    original.write_bytes(b"existing")
    with session(tmp_path) as client:
        tid, fid = start(client)
        client.handle(write(tid, fid))
        client.handle(core_write(tid, fid, end))
        assert next(tmp_path.glob("*.partial")).stat().st_size == end
        client.handle(core_write(tid, fid, end, b"new"))
        client.handle(close(tid, fid))
    assert next(tmp_path.glob("scan-*.pdf")).read_bytes() == b"PDF"[:end] + b"new"
    assert original.read_bytes() == b"existing"


def test_extended_file_requires_new_bytes_after_shrink(tmp_path):
    with session(tmp_path) as client:
        tid, fid = start(client)
        client.handle(write(tid, fid))
        client.handle(core_write(tid, fid, 1))
        client.handle(core_write(tid, fid, 3))
        request = close(tid, fid)
        with pytest.raises(ProtocolError):
            client.handle(request)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("offset", [1025, 65536])
def test_core_write_rejects_oversize(tmp_path, offset):
    with session(tmp_path) as client:
        tid, fid = start(client)
        client.handle(write(tid, fid))
        request = core_write(tid, fid, offset)
        with pytest.raises(ProtocolError):
            client.handle(request)
    assert not list(tmp_path.iterdir())


def test_core_write_does_not_publish_unwritten_tail(tmp_path):
    with session(tmp_path) as client:
        tid, fid = start(client)
        client.handle(core_write(tid, fid, 4))
        client.handle(write(tid, fid))
        request = close(tid, fid)
        with pytest.raises(ProtocolError):
            client.handle(request)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("index", [33, 35, 45, 46])
def test_invalid_core_write_aborts_transfer(tmp_path, index):
    with session(tmp_path) as client:
        tid, fid = start(client)
        client.handle(write(tid, fid))
        packet = bytearray(core_write(tid, fid, 3, b"end"))
        packet[index] ^= 1
        request = bytes(packet)
        with pytest.raises(ProtocolError):
            client.handle(request)
    assert not list(tmp_path.iterdir())


def find(name):
    params = pack("<4HI", 0, 8, 0, 260, 0) + (name + "\0").encode("utf-16-le")
    words = pack("<4H", len(params), 0, 10, 7676) + bytes(10) + pack("<4H", len(params), 66, 0, 0) + bytes([1, 0, 1, 0])
    return Block(50, words, b"\0" + params)


def test_virtual_probe(tmp_path):
    probe = Probe()
    s = session(tmp_path)
    s.probe = probe
    tid, fid = start(s, name="abc.tmpx")
    s.handle(write(tid, fid))
    s.handle(core_write(tid, fid, 1))
    s.handle(close(tid, fid))
    assert not list(tmp_path.iterdir())
    other = session(tmp_path)
    other.probe = probe
    tid = Header.parse(other.handle(connect())).tid
    b = find("\\abc.tmpx")
    response = other.handle(message(50, b.words, b.data, tid=tid, flags2=0xc041))
    assert parse_blocks(response)[0].data.endswith("abc.tmpx".encode("utf-16-le"))
    assert probe.handle(find("*"))[1] != 0
    assert probe.handle(Block(52, b"\1\0", b""))[1] == 0
    delete = Block(6, bytes(2), b"\4" + "\\abc.tmpx\0".encode("utf-16-le"))
    assert probe.handle(delete)[1] == 0
    assert probe.handle(delete)[1] != 0
    assert probe.handle(b)[1] != 0


def test_invalid_queries():
    probe = Probe()
    probe.record("abc.pdf")
    b = find("abc.pdf")
    for pos in (0, 4, 6, 20, 28):
        words = bytearray(b.words)
        words[pos:pos + 2] = bytes(2)
        bad = Block(50, bytes(words), b.data)
        with pytest.raises(ProtocolError):
            probe.handle(bad)
    for data in (b"\4\xff", b"\4a\0", b""):
        bad = Block(6, bytes(2), data)
        with pytest.raises(ProtocolError):
            probe.handle(bad)


def age(folder):
    for path in folder.glob(".dsb-*"):
        os.utime(path, (1, 1))


def test_fragment_restart_and_resume(tmp_path):
    payload = b"%PDF-1.3\n".ljust(389)
    footer = b"xref\n0 1\n0000000000 65535 f \ntrailer\n<< /Size 1 >>\nstartxref\n389\n%%EOF\n"
    for disposition, offset, part in [(5, 0, payload), (1, 389, footer)]:
        s = session(tmp_path)
        s.probe = Probe()
        tid = Header.parse(s.handle(connect())).tid
        reply = s.handle(create(tid, disposition=disposition))
        words = parse_blocks(reply)[0].words
        assert unpack_from("<Q", words, 55)[0] == offset
        fid = unpack_from("<H", words, 5)[0]
        s.handle(core_write(tid, fid, offset, part))
        s.handle(close(tid, fid))
        s.close()
        publish_ready(tmp_path)
        assert not (tmp_path / "scan.pdf").exists()
        age(tmp_path)
        publish_ready(tmp_path)
        if not offset:
            assert not (tmp_path / "scan.pdf").exists()
    assert (tmp_path / "scan.pdf").read_bytes() == payload + footer


def test_interrupted_reopen_keeps_previous_private(tmp_path):
    def writer(reopen):
        return MultipartWriter(tmp_path, "same.pdf", max_bytes=2048, probe=Probe(), reopen=reopen)

    with pytest.raises(ProtocolError):
        writer(True)
    with writer(False) as first:
        first.write(0, b"partial")
        first.close_and_promote()
    with writer(True) as second:
        second.write(7, b"never closed")
    age(tmp_path)
    publish_ready(tmp_path)
    assert next(tmp_path.glob(".held-*")).read_bytes() == b"partial"
    assert not (tmp_path / "same.pdf").exists()


def test_reused_name_never_overwrites(tmp_path):
    target = tmp_path / "same.pdf"
    target.write_bytes(b"old")
    pdf = b"%PDF-1.3\nxref\nstartxref\n9\n%%EOF"
    for data in [b"bad", pdf, pdf + b"\n"]:
        with MultipartWriter(tmp_path, target.name, max_bytes=2048, probe=Probe(), reopen=False) as writer:
            writer.write(0, data)
            writer.close_and_promote()
    age(tmp_path)
    publish_ready(tmp_path)
    assert target.read_bytes() == b"old"
    assert next(tmp_path.glob(".held-*")).read_bytes() == b"bad"
    assert len(list(tmp_path.glob("scan-*.pdf"))) == 2


@pytest.mark.parametrize("occupied", ["original", "fallback", "both"])
def test_restart_during_publication(tmp_path, occupied):
    pdf = b"%PDF-1.3\nxref\nstartxref\n9\n%%EOF"
    staged = tmp_path / (".dsb-" + "a" * 32 + "-scan.pdf")
    staged.write_bytes(pdf)
    original = tmp_path / "scan.pdf"
    fallback = tmp_path / ("scan-" + "a" * 32 + ".pdf")
    if occupied == "original":
        os.link(staged, original)
    else:
        original.write_bytes(b"old")
        if occupied == "fallback":
            os.link(staged, fallback)
        else:
            fallback.write_bytes(b"unrelated")
    age(tmp_path)
    publish_ready(tmp_path)
    assert not staged.exists()
    assert [p.read_bytes() for p in tmp_path.iterdir()].count(pdf) == 1
    if occupied == "both":
        assert fallback.read_bytes() == b"unrelated"


def test_reject_long_pdf_before_open(tmp_path):
    name = "ą" * 107 + ".pdf"
    probe = Probe()
    with pytest.raises(ProtocolError):
        MultipartWriter(tmp_path, name, max_bytes=2048, probe=probe, reopen=False)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("stem", ["a" * 213, "ą" * 106 + "a"])
def test_maximum_pdf_name_survives_reopen(tmp_path, stem):
    name = stem + ".pdf"
    assert len(name.encode("utf-8")) == 217
    probe = Probe()
    header = b"%PDF-1.3\n"
    footer = b"xref\nstartxref\n9\n%%EOF"
    with MultipartWriter(tmp_path, name, max_bytes=2048, probe=probe, reopen=False) as first:
        first.write(0, header)
        first.close_and_promote()
    with MultipartWriter(tmp_path, name, max_bytes=2048, probe=probe, reopen=True) as second:
        assert second.initial_size == len(header)
        second.write(second.initial_size, footer)
        second.close_and_promote()
    age(tmp_path)
    publish_ready(tmp_path)
    assert list(tmp_path.iterdir()) == [tmp_path / name]
    assert (tmp_path / name).read_bytes() == header + footer
