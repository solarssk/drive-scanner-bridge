"""Lifetime of a single upload owned by an established SMB connection."""

from pathlib import Path
from types import TracebackType

from .commands import CLOSE, Close, parse_file_request, write_reply
from .errors import ProtocolError
from .files import IncomingFileWriter
from .wire import Block


class OpenFile:
    """Bind one writer to identifiers assigned by the server after admission."""

    def __init__(self, writer: IncomingFileWriter, *, uid: int, tid: int, fid: int):
        self._writer = writer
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
            self._writer.write(request.offset, request.payload, through=request.through)
            return write_reply(len(request.payload))
        except (ProtocolError, OSError):
            self.abort()
            raise
