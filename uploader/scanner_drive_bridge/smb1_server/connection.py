"""File and share lifetimes after the scanner has been admitted."""

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from types import TracebackType

from .commands import CLOSE, WRITE, WRITE_ANDX, Close, parse_file_request, write_reply
from .errors import ProtocolError
from .files import IncomingFileWriter
from .framing import Reader, Transport, encode_message, next_message
from .multipart import MultipartWriter
from .probe import DELETE, FIND, FIND_CLOSE, Probe
from .setup import parse_setup, setup_reply
from .share import LOCKING, LOGOFF, NT_CREATE, TREE_CONNECT, TREE_DISCONNECT, connect_share, create_reply, parse_create
from .wire import Block, Header, encode_blocks, parse_blocks

_LOG = logging.getLogger(__name__)


def _command_code(packet: bytes) -> str:
    if len(packet) < 32 or not packet.startswith(b"\xffSMB"):
        return "invalid"
    return f"0x{packet[4]:02X}"


class OpenFile:
    """Bind one writer to identifiers assigned by the server after admission."""

    def __init__(self, writer: IncomingFileWriter, *, uid: int, tid: int, fid: int, through: bool = False):
        self._writer = writer
        self._through = through
        self._owner = (uid, tid, fid)
        self.published: Path | None = None

    def __enter__(self) -> "OpenFile":
        return self

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        self.abort()

    def abort(self) -> None:
        self._writer.abort()

    def handle(self, packet: bytes) -> Block:
        """Abort on a failed operation so a later CLOSE cannot publish a prefix."""
        try:
            header, request = parse_file_request(packet)
            if (header.uid, header.tid, request.fid) != self._owner:
                raise ProtocolError("invalid file handle")
            if isinstance(request, Close):
                self.published = self._writer.close_and_promote()
                return Block(CLOSE, b"", b"")
            if header.command == WRITE and not request.payload:
                self._writer.set_end(request.offset)
            else:
                self._writer.write(request.offset, request.payload, through=self._through or request.through)
            return write_reply(header.command, len(request.payload))
        except (ProtocolError, OSError):
            self.abort()
            raise


@dataclass
class Tree:
    tid: int
    current: OpenFile | None = None

    def abort(self) -> None:
        if self.current is not None:
            current, self.current = self.current, None
            current.abort()


class Session:
    """One already authorized UID per connection. Never derive it from a request."""

    def __init__(self, *, uid: int, share: str, inbox: Path, max_bytes: int):
        if not 0 < uid < 0xFFFF or max_bytes <= 0 or not share or any(c in share for c in "/\\\0"):
            raise ValueError("invalid session configuration")
        self._uid = uid
        self._share = share
        self._inbox = inbox
        self._limit = max_bytes
        self._tree: Tree | None = None
        self._next_id = 1
        self._closed = False
        self.probe: Probe | None = None

    @classmethod
    def establish(
        cls, packet: bytes, *, admit: Callable[[bytes], int | None], share: str, inbox: Path, max_bytes: int,
    ) -> tuple["Session", bytes]:
        """The caller must authenticate this request and assign its UID or return None."""
        header, tree, offset = parse_setup(packet)
        uid = admit(packet)
        if uid is None or isinstance(uid, bool):
            raise ProtocolError("session admission denied")
        session = cls(uid=uid, share=share, inbox=inbox, max_bytes=max_bytes)
        replies = [setup_reply(header)]
        if tree is not None:
            replies.append(session._connect(header, tree, offset))
        return session, session._reply(replace(header, tid=0), replies, 0)

    def _connect(self, header: Header, block: Block, offset: int = 32) -> Block:
        response = connect_share(header, block, self._share, offset=offset)
        self._tree = Tree(self._allocate())
        return response

    def _reply(self, header: Header, blocks: list[Block], status: int) -> bytes:
        reply = Header(
            header.command, status=status, flags=0x80 | (header.flags & 0x18), flags2=header.flags2 & 0xC001,
            pid_high=header.pid_high, pid_low=header.pid_low, mid=header.mid, uid=self._uid,
            tid=self._tree.tid if self._tree else header.tid,
        )
        return encode_blocks(reply, blocks)

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        self.close()

    def close(self) -> None:
        self._closed = True
        if self._tree is not None:
            self._tree.abort()
            self._tree = None

    def serve(self, stream: Reader, transport: Transport, sendall: Callable[[bytes], None]) -> None:
        """Serve one admitted connection. The caller owns deadlines and socket cleanup."""
        command = "none"
        with self:
            while not self._closed:
                stage = "receive"
                try:
                    packet = next_message(stream, transport)
                    if packet is None:
                        self._peer_closed(command, transport)
                        return
                    stage = "request"
                    command = _command_code(packet)
                    reply = encode_message(self.handle(packet))
                    stage = "reply"
                    sendall(reply)
                except (OSError, ProtocolError) as error:
                    # Packet data and exception messages may contain private paths or document contents.
                    _LOG.info(
                        "SMB session interrupted on port %d stage=%s last_command=%s error=%s",
                        transport.value, stage, command, type(error).__name__,
                    )
                    raise

    def _peer_closed(self, command: str, transport: Transport) -> None:
        if self._tree is not None and self._tree.current is not None:
            raise ProtocolError("disconnect during open scan")
        if command == "none":
            _LOG.info("SMB peer disconnected immediately after setup on port %d", transport.value)

    def _allocate(self) -> int:
        if self._next_id >= 0xFFFF:
            raise ProtocolError("session identifiers exhausted")
        value = self._next_id
        self._next_id += 1
        return value

    def handle(self, packet: bytes) -> bytes:
        """Return one reply. The transport must close on an exception or EOF."""
        try:
            header = Header.parse(packet)
            if self._closed or header.uid != self._uid or header.flags & 0x80 or header.status:
                raise ProtocolError("invalid session request")
            blocks = parse_blocks(packet)
            block = blocks[0]
            if len(blocks) != 1 or len(packet) != 35 + len(block.words) + len(block.data):
                raise ProtocolError("expected one complete command")
            response, status = self._dispatch(header, block, packet)
            return self._reply(header, [response], status)
        except (OSError, ProtocolError):
            self.close()
            raise

    def _dispatch(self, header: Header, block: Block, packet: bytes) -> tuple[Block, int]:
        if block.command == LOGOFF and len(block.words) == 4 and not block.data:
            self.close()
            return Block(LOGOFF, bytes(4), b""), 0
        if block.command == TREE_CONNECT and self._tree is None:
            return self._connect(header, block), 0
        tree = self._tree
        if tree is None or header.tid != tree.tid:
            raise ProtocolError("invalid tree")
        if block.command == TREE_DISCONNECT and not block.words and not block.data:
            tree.abort()
            self._tree = None
            return Block(TREE_DISCONNECT, b"", b""), 0
        if self.probe and not tree.current and header.flags2 & 0x8000 and block.command in (FIND, FIND_CLOSE, DELETE):
            return self.probe.handle(block)
        if block.command == LOCKING:
            # STATUS_NOT_SUPPORTED or the legacy ERRSRV/ERRnosupport equivalent.
            return Block(LOCKING, b"", b""), 0xC00000BB if header.flags2 & 0x4000 else 0xFFFF0002
        return self._dispatch_file(tree, header, block, packet), 0

    def _dispatch_file(self, tree: Tree, header: Header, block: Block, packet: bytes) -> Block:
        if block.command == NT_CREATE and tree.current is None:
            create = parse_create(header, block, multipart=self.probe is not None)
            fid = self._allocate()
            writer: IncomingFileWriter
            if self.probe:
                writer = MultipartWriter(self._inbox, create.name, max_bytes=self._limit,
                                         probe=self.probe, reopen=create.reopen)
            else:
                writer = IncomingFileWriter(self._inbox, create.name, max_bytes=self._limit)
            tree.current = OpenFile(writer, uid=self._uid, tid=tree.tid, fid=fid, through=create.through)
            return create_reply(fid, writer.initial_size if isinstance(writer, MultipartWriter) else 0)
        if block.command in (WRITE, WRITE_ANDX, CLOSE) and tree.current is not None:
            result = tree.current.handle(packet)
            if block.command == CLOSE:
                tree.current = None
            return result
        raise ProtocolError("unexpected command for current file state")
