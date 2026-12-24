"""NT1 authentication with extended or classic session setup."""

import hmac
import importlib
import logging
import os
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from socket import socket
from struct import pack, unpack_from
from tempfile import NamedTemporaryFile

from ..config import ConfigError
from .connection import Session
from .errors import ProtocolError
from .framing import MAX_PAYLOAD, Transport, encode_message, read_frame
from .handler import _TimedStream
from .inbox import MAX_SCAN_BYTES
from .negotiate import _CAPABILITIES, _FILETIME_EPOCH, _NT_RESPONSE, NEGOTIATE, NO_DIALECT, negotiate, select_dialect
from .netbios import POSITIVE_RESPONSE, read_session_request
from .probe import Probe
from .setup import SESSION_SETUP, classic_fields
from .wire import Block, Header, encode_blocks, parse_blocks

_LOG = logging.getLogger(__name__)
_NTLM = "1.3.6.1.4.1.311.2.2.10"
_SPNEGO = "1.3.6.1.5.5.2"
_EXTENDED = 0x0800
_MORE = 0xC0000016
_DENIED = 0xC000006D


@contextmanager
def credentials(password: str) -> Iterator[None]:
    """Own the process-wide acceptor store for the lifetime of the service."""
    if not password or ":" in password or "\0" in password or password.splitlines() != [password]:
        raise ConfigError("SMB1_PASSWORD_FILE must contain a single password without a colon")
    try:
        gssapi = importlib.import_module("gssapi")
    except ImportError:
        raise ConfigError("Install GSS-NTLMSSP and python3-gssapi to use the embedded receiver") from None
    settings = ("NTLM_USER_FILE", "LM_COMPAT_LEVEL")
    previous = {key: os.getenv(key) for key in settings}
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir="/tmp") as store:
        store.write(f"WORKGROUP:prt01:{password}\n:prt01:{password}\n")
        store.flush()
        try:
            os.environ.update(NTLM_USER_FILE=store.name, LM_COMPAT_LEVEL="5")
            try:
                _acceptor(gssapi)
            except Exception:
                raise ConfigError("GSS-NTLMSSP unavailable") from None
            yield
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def _acceptor(gssapi):
    oid = gssapi.OID.from_int_seq(_NTLM)
    creds = gssapi.Credentials(usage="accept", mechs=[oid, gssapi.OID.from_int_seq(_SPNEGO)])
    if oid not in creds.mechs:
        raise ConfigError("missing NTLM mechanism")
    return gssapi.SecurityContext(usage="accept", creds=creds)


def _reply(request: Header, uid: int, status: int, block: Block) -> bytes:
    header = Header(
        request.command, status=status, flags=0x80 | (request.flags & 0x18), flags2=request.flags2 & 0xC801,
        pid_high=request.pid_high, pid_low=request.pid_low, mid=request.mid, uid=uid,
    )
    return encode_message(encode_blocks(header, [block]))


def _offer(packet: bytes, guid: bytes) -> tuple[bytes, bool]:
    index = select_dialect(packet)
    header = Header.parse(packet)
    if index == NO_DIALECT or header.flags2 & 0x10 or not header.flags2 & _EXTENDED:
        return _reply(header, 0, 0, Block(NEGOTIATE, pack("<H", NO_DIALECT), b"")), False
    words = _NT_RESPONSE.pack(
        index, 3, 1, 1, MAX_PAYLOAD & ~3, 0, 0, _CAPABILITIES | 0x80000000,
        _FILETIME_EPOCH + time.time_ns() // 100, 0, 0,
    )
    return _reply(header, 0, 0, Block(NEGOTIATE, words, guid)), True


def _request(packet: bytes, expected_uid: int) -> tuple[Header, bytes]:
    header = Header.parse(packet)
    if (header.command != SESSION_SETUP or header.flags & 0x80 or header.status
            or header.uid != expected_uid or not header.flags2 & _EXTENDED):
        raise ProtocolError("invalid extended session header")
    blocks = parse_blocks(packet)
    block = blocks[0]
    if len(blocks) != 1 or len(block.words) != 24 or len(packet) != 59 + len(block.data):
        raise ProtocolError("expected one extended session request")
    size = unpack_from("<H", block.words, 14)[0]
    if not 0 < size <= min(len(block.data), 16384):
        raise ProtocolError("invalid security token length")
    return header, block.data[:size]


def _verify_step(ctx, token: bytes, gssapi) -> bytes:
    output = ctx.step(token) or b""
    if ctx.complete:
        # GSS-NTLMSSP may include a single terminating NUL in the display name.
        principal = str(ctx.initiator_name).removesuffix("\x00").lower()
        if ctx.mech != gssapi.OID.from_int_seq(_NTLM) or principal not in ("prt01", "workgroup\\prt01"):
            raise ProtocolError("session admission denied")
    return output


def _setup_result(request: Header, output: bytes) -> Block:
    padding = bytes((43 + len(output)) % 2) if request.flags2 & 0x8000 else b""
    strings = bytes(4 if request.flags2 & 0x8000 else 2)
    return Block(SESSION_SETUP, pack("<6xH", len(output)), output + padding + strings)


def _classic_uid(packet: bytes, challenge: bytes, password: str) -> int | None:
    """Verify only the NTLMv2 proof for this connection (MS-NLMP 3.3.2)."""
    user, domain, response = classic_fields(packet)
    if not user.isascii() or user.lower() != "prt01" or domain.upper() not in ("", "WORKGROUP"):
        return None
    # Ignore the LM field. Never accept a 24-byte NTLMv1 response or an empty proof.
    proof, blob = response[:16], response[16:]
    if len(blob) < 32 or not blob.startswith(b"\x01\x01" + bytes(6)) or not blob.endswith(bytes(4)):
        return None
    md4 = importlib.import_module("Cryptodome.Hash.MD4")
    secret = md4.new(password.encode("utf-16-le")).digest()
    identity = (user.upper() + domain).encode("utf-16-le")
    key = hmac.digest(secret, identity, "md5")
    if not hmac.compare_digest(proof, hmac.digest(key, challenge + blob, "md5")):
        return None
    return secrets.randbelow(65534) + 1


@dataclass(frozen=True)
class AuthenticatedHandler:
    inbox: Path
    guid: bytes
    password: str = field(repr=False)

    probe: Probe | None = None

    def with_multipart(self) -> "AuthenticatedHandler":
        return replace(self, probe=Probe())

    def _classic(self, packet: bytes, stream: _TimedStream, transport: Transport) -> None:
        offer = negotiate(packet)
        stream.sendall(encode_message(offer.reply))
        challenge = offer.challenge
        if challenge is None:
            return
        setup = read_frame(stream, transport)
        try:
            session, reply = Session.establish(
                setup, admit=lambda raw: _classic_uid(raw, challenge, self.password),
                share="printshare", inbox=self.inbox, max_bytes=MAX_SCAN_BYTES,
            )
        except ProtocolError:
            _LOG.info("Classic session setup rejected on port %d", transport.value)
            stream.sendall(_reply(Header.parse(setup), 0, _DENIED, Block(SESSION_SETUP, b"", b"")))
            return
        with session:
            _LOG.info("Classic NTLMv2 session accepted on port %d", transport.value)
            stream.sendall(encode_message(reply))
            session.probe = self.probe
            session.serve(stream, transport, stream.sendall)

    def __call__(self, client: socket, transport: Transport) -> None:
        stream = _TimedStream(client)
        if transport is Transport.NETBIOS:
            read_session_request(stream)
            stream.sendall(POSITIVE_RESPONSE)
        packet = read_frame(stream, transport)
        if not Header.parse(packet).flags2 & _EXTENDED:
            self._classic(packet, stream, transport)
            return
        self._extended(packet, stream, transport)

    def _extended(self, packet: bytes, stream: _TimedStream, transport: Transport) -> None:
        gssapi = importlib.import_module("gssapi")
        response, accepted = _offer(packet, self.guid)
        stream.sendall(response)
        if not accepted:
            return

        ctx = _acceptor(gssapi)
        uid = secrets.randbelow(65534) + 1
        for turn in range(4):
            request, token = _request(read_frame(stream, transport), uid if turn else 0)
            try:
                output = _verify_step(ctx, token, gssapi)
            except Exception:
                _LOG.info("Extended session setup rejected on port %d", transport.value)
                stream.sendall(_reply(request, 0, _DENIED, Block(SESSION_SETUP, b"", b"")))
                return
            result = _setup_result(request, output)
            stream.sendall(_reply(request, uid, 0 if ctx.complete else _MORE, result))
            if ctx.complete:
                _LOG.info("Extended NTLMv2 session accepted on port %d", transport.value)
                session = Session(uid=uid, share="printshare", inbox=self.inbox, max_bytes=MAX_SCAN_BYTES)
                session.probe = self.probe
                session.serve(stream, transport, stream.sendall)
                return
