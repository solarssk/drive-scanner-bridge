"""Private, offline tests. No authentication data from scanners or live accounts."""

import os
from io import BytesIO
from pathlib import Path
from struct import pack
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scanner_drive_bridge.config import ConfigError
from scanner_drive_bridge.smb1_server import auth
from scanner_drive_bridge.smb1_server.errors import ProtocolError
from scanner_drive_bridge.smb1_server.framing import Transport, encode_message
from scanner_drive_bridge.smb1_server.wire import Block, Header, encode_blocks

FLAGS = 0x4800


def offer(flags=FLAGS):
    return encode_blocks(Header(0x72, flags2=flags), [Block(0x72, b"", b"\x02NT LM 0.12\0")])


def setup(uid=0, size=1, flags=FLAGS):
    words = pack("<14xH8x", size)
    return encode_blocks(Header(0x73, flags2=flags, uid=uid), [Block(0x73, words, b"x")])


@pytest.mark.parametrize("flags", [0, 0x4000, FLAGS | 0x10])
def test_refuse_non_extended_or_required_signing(flags):
    _, accepted = auth._offer(offer(flags), bytes(16))
    assert not accepted


@pytest.mark.parametrize("packet", [setup(2), setup(size=0), setup(size=2), setup(flags=0), setup() + b"x"])
def test_require_complete_session_request(packet):
    with pytest.raises(ProtocolError):
        auth._request(packet, 0)


@pytest.mark.parametrize("password", ["", "a:b", "a\0b", "a\nb", "a\u2028b"])
def test_reject_ambiguous_store_entries(password):
    with pytest.raises(ConfigError, match="SMB1_PASSWORD_FILE"), auth.credentials(password):
        pass


def test_private_store_lifetime(monkeypatch):
    monkeypatch.setenv("LM_COMPAT_LEVEL", "3")
    monkeypatch.delenv("NTLM_USER_FILE", raising=False)
    monkeypatch.setattr(auth.importlib, "import_module", lambda _: object())
    monkeypatch.setattr(auth, "_acceptor", lambda _: None)
    with auth.credentials("synthetic-test"):
        path = Path(os.environ["NTLM_USER_FILE"])
        assert path.stat().st_mode & 0o077 == 0
        assert os.environ["LM_COMPAT_LEVEL"] == "5"
    assert not path.exists()
    assert "NTLM_USER_FILE" not in os.environ
    assert os.environ["LM_COMPAT_LEVEL"] == "3"


@pytest.mark.parametrize("principal", ["", "other", "OTHER\\prt01", "prt01\0other", "prt01\0\0"])
def test_refuse_other_principals(monkeypatch, tmp_path, principal):
    source = BytesIO(encode_message(offer()) + encode_message(setup()))
    client = Mock()
    client.recv.side_effect = source.read
    ctx = Mock(complete=True, mech="ntlm", initiator_name=principal)
    ctx.step.return_value = b""
    module = SimpleNamespace(OID=SimpleNamespace(from_int_seq=lambda _: "ntlm"))
    monkeypatch.setattr(auth.importlib, "import_module", lambda _: module)
    monkeypatch.setattr(auth, "_acceptor", lambda _: ctx)
    auth.AuthenticatedHandler(tmp_path, bytes(16), "synthetic")(client, Transport.DIRECT)
    reply = Header.parse(client.sendall.call_args.args[0][4:])
    assert reply.status == 0xC000006D
    assert reply.uid == 0
    assert not list(tmp_path.iterdir())


def test_missing_mechanism_restores_environment(monkeypatch, tmp_path):
    module = Mock()
    module.Credentials.return_value.mechs = []
    monkeypatch.setattr(auth.importlib, "import_module", lambda _: module)
    monkeypatch.setenv("NTLM_USER_FILE", str(tmp_path / "original"))
    monkeypatch.delenv("LM_COMPAT_LEVEL", raising=False)
    with pytest.raises(ConfigError, match="GSS-NTLMSSP unavailable"), auth.credentials("synthetic-test"):
        pytest.fail("started without NTLM")
    module.SecurityContext.assert_not_called()
    assert os.environ["NTLM_USER_FILE"] == str(tmp_path / "original")
    assert "LM_COMPAT_LEVEL" not in os.environ


@pytest.mark.parametrize("flags,principal", [(FLAGS, "prt01"), (FLAGS | 0x8000, "WORKGROUP\\PRT01\0")])
def test_session_starts_only_after_final_token(monkeypatch, tmp_path, flags, principal):
    module = Mock()
    module.OID.from_int_seq.side_effect = str
    module.Credentials.return_value.mechs = [auth._NTLM]
    ctx = module.SecurityContext.return_value
    ctx.mech, ctx.initiator_name = auth._NTLM, principal
    session = Mock()

    def step(token):
        session.assert_not_called()
        assert token == b"x"
        ctx.complete = ctx.step.call_count == 2
        return None if ctx.complete else b"challenge"

    ctx.step.side_effect = step
    monkeypatch.setattr(auth.importlib, "import_module", lambda _: module)
    monkeypatch.setattr(auth.secrets, "randbelow", lambda _: 41)
    monkeypatch.setattr(auth, "Session", session)
    source = BytesIO(b"".join(map(encode_message, [offer(flags), setup(flags=flags), setup(42, flags=flags)])))
    client = Mock()
    client.recv.side_effect = source.read
    auth.AuthenticatedHandler(tmp_path, bytes(16), "synthetic")(client, Transport.DIRECT)
    replies = [Header.parse(call.args[0][4:]) for call in client.sendall.call_args_list]
    assert [(r.uid, r.status) for r in replies] == [(0, 0), (42, 0xC0000016), (42, 0)]
    session.assert_called_once_with(uid=42, share="printshare", inbox=tmp_path, max_bytes=auth.MAX_SCAN_BYTES)
    session.return_value.serve.assert_called_once()


def test_missing_gssapi_reports_configuration_error(monkeypatch):
    monkeypatch.setattr(auth.importlib, "import_module", Mock(side_effect=ImportError))
    with pytest.raises(ConfigError, match="python3-gssapi"), auth.credentials("synthetic-test"):
        pytest.fail("started without GSSAPI")


def test_netbios_refuses_required_signing_before_acceptor(monkeypatch, tmp_path):
    from scanner_drive_bridge.smb1_server.netbios import encode_name

    prefix = b"\x81\0\0D" + encode_name("server", 32) + encode_name("scanner", 0)
    source = BytesIO(prefix + encode_message(offer(0x10)))
    client = Mock()
    client.recv.side_effect = source.read
    module = Mock()
    monkeypatch.setattr(auth.importlib, "import_module", lambda _: module)
    auth.AuthenticatedHandler(tmp_path, bytes(16), "synthetic")(client, Transport.NETBIOS)
    positive, refusal = client.sendall.call_args_list
    assert positive.args[0] == auth.POSITIVE_RESPONSE
    assert refusal.args[0] == auth._offer(offer(0x10), bytes(16))[0]
    module.Credentials.assert_not_called()


def classic(response, user="prt01", domain="WORKGROUP", unicode=False, tree=False):
    lm = bytes(24)
    fields = f"{user}\0{domain}\0scanner\0test\0"
    data = lm + response
    if unicode and (61 + len(data)) % 2:
        data += b"\0"
    data += fields.encode("utf-16-le" if unicode else "ascii")
    words = pack("<14xHH8x", len(lm), len(response))
    blocks = [Block(0x73, words, data)]
    if tree:
        blocks.append(Block(0x75, bytes(6) + b"\1\0", b"\0\\\\scanner\\printshare\0A:\0"))
    return encode_blocks(Header(0x73, flags2=0xC000 if unicode else 0x4000), blocks)


@pytest.mark.parametrize("user,domain", [("", ""), ("other", ""), ("prt01", "OTHER")])
def test_classic_requires_scanner_identity(user, domain):
    assert auth._classic_uid(classic(bytes(48), user, domain), bytes(8), "synthetic") is None


@pytest.mark.parametrize("response", [b"", bytes(24), bytes(48), bytes(16) + b"\1\1" + bytes(29) + b"x"])
def test_classic_refuses_invalid_response(tmp_path, response):
    client = Mock()
    source = BytesIO(encode_message(offer(0x4000)) + encode_message(classic(response, tree=True)))
    client.recv.side_effect = source.read
    handler = auth.AuthenticatedHandler(tmp_path, bytes(16), "private-marker")
    assert "private-marker" not in repr(handler)
    handler(client, Transport.DIRECT)
    reply = Header.parse(client.sendall.call_args.args[0][4:])
    assert reply.status == 0xC000006D
    assert reply.uid == 0
    assert reply.tid == 0


@pytest.mark.parametrize("unicode,domain", [(True, ""), (False, "WORKGROUP")])
def test_classic_binds_session_to_fresh_challenge(tmp_path, monkeypatch, unicode, domain):
    import hmac

    # Synthetic key substitutes for the image-only provider. CI uses a real SMB client.
    provider = Mock()
    provider.new.return_value.digest.return_value = bytes(16)
    monkeypatch.setattr(auth.importlib, "import_module", lambda _: provider)
    challenge = b"testonly"
    monkeypatch.setattr(auth.secrets, "token_bytes", lambda _: challenge)
    blob = b"\1\1" + bytes(30)
    key = hmac.digest(bytes(16), ("PRT01" + domain).encode("utf-16-le"), "md5")
    response = hmac.digest(key, challenge + blob, "md5") + blob
    packet = classic(response, "PrT01", domain, unicode, tree=not unicode)
    assert auth._classic_uid(packet, bytes(8), "synthetic") is None
    source = BytesIO(encode_message(offer(0xC000 if unicode else 0x4000)) + encode_message(packet))
    client = Mock()
    client.recv.side_effect = source.read
    auth.AuthenticatedHandler(tmp_path, bytes(16), "synthetic")(client, Transport.DIRECT)
    reply = Header.parse(client.sendall.call_args.args[0][4:])
    assert reply.status == 0
    assert 0 < reply.uid < 65535
    assert bool(reply.tid) == (not unicode)
    provider.new.assert_called_with("synthetic".encode("utf-16-le"))
