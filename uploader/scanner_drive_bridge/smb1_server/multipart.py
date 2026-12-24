"""Private, restart-safe staging for scanners that reopen PDFs between pages."""

import os
import re
import time
from pathlib import Path
from stat import S_ISREG
from uuid import uuid4

from .errors import ProtocolError
from .files import IncomingFileWriter, sanitize_filename
from .inbox import locked_inbox
from .probe import Probe

QUIET_SECONDS = 60
_PENDING = re.compile(r"\.dsb-([a-f0-9]{32})-(.+\.[pP][dD][fF])")


def _complete(path: Path) -> bool:
    """Check the classic cross-reference footer emitted by MAXIFY, without loading the PDF."""
    with path.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            return False
        size = stream.seek(0, os.SEEK_END)
        stream.seek(max(0, size - 2048))
        marker = re.search(rb"startxref\s+(\d{1,10})\s+%%EOF\s*\Z", stream.read())
        if not marker:
            return False
        stream.seek(int(marker[1]))
        return stream.read(4) == b"xref"


def _pending(folder: Path) -> list[tuple[Path, str]]:
    return [(p, m[2]) for p in folder.iterdir()
            if (m := _PENDING.fullmatch(p.name)) and S_ISREG(p.lstat().st_mode)]


def _link_once(source: Path, destination: Path) -> bool:
    try:
        os.link(source, destination)
    except FileExistsError:
        # A previous process may have synced the link but not removed staging.
        return os.path.samestat(source.lstat(), destination.lstat())
    return True


def publish_ready(folder: Path) -> None:
    with locked_inbox(folder) as directory:
        for path, leaf in _pending(folder):
            if time.time() - path.stat().st_mtime < QUIET_SECONDS or not _complete(path):
                continue
            target = folder / sanitize_filename(leaf)
            fallback = folder / f"scan-{path.name[5:37]}.pdf"
            if not _link_once(path, target) and not _link_once(path, fallback):
                os.link(path, folder / f"scan-{uuid4().hex}.pdf")
            os.fsync(directory)
            path.unlink()
            os.fsync(directory)


def _claim(folder: Path, name: str) -> Path:
    with locked_inbox(folder) as directory:
        matches = [p for p, leaf in _pending(folder) if leaf.casefold() == name.casefold()]
        if len(matches) != 1:
            raise ProtocolError("no unique staged scan")
        path = matches[0]
        # The staging name can already occupy all 255 bytes. Keep the held copy independent of the leaf.
        held = path.with_name(f".held-{uuid4().hex}.pdf")
        path.rename(held)
        os.fsync(directory)
        return held


class MultipartWriter(IncomingFileWriter):
    def __init__(self, inbox: Path, name: str, *, max_bytes: int, probe: Probe, reopen: bool):
        if name.lower().endswith(".pdf") and len(name.encode("utf-8")) > 217:
            raise ProtocolError("PDF name too long for multipart staging")
        self.initial_size = 0
        self._probe = probe
        self._previous: Path | None = None
        super().__init__(inbox, name, max_bytes=max_bytes)
        if reopen:
            try:
                self._previous = _claim(inbox, name)
                with self._previous.open("rb") as stream:
                    while chunk := stream.read(262144):
                        self.write(self.initial_size, chunk)
                        self.initial_size += len(chunk)
            except (OSError, ProtocolError):
                self.abort()
                raise

    def _publish(self) -> Path:
        # Called under the directory lock. A reused scanner name starts a new job.
        if self.target.name.startswith(".dsb-"):
            for path, leaf in _pending(self.target.parent):
                if leaf.casefold() == self.target.name[38:].casefold():
                    prefix = f".dsb-{uuid4().hex}-scan-" if _complete(path) else ".held-"
                    path.rename(path.with_name(prefix + path.name[5:37] + ".pdf"))
            os.utime(self._fd)
        return super()._publish()

    def close_and_promote(self) -> Path | None:
        if self._requested_end == 1 and self._ranges == [(0, 1)] and not self._previous:
            self._probe.record(self.target.name)
            self.abort()
            return None
        if self.target.suffix.lower() == ".pdf":
            self.target = self.target.with_name(f".dsb-{uuid4().hex}-{self.target.name}")
        result = super().close_and_promote()
        if self._previous and result:
            self._previous.unlink()
        return result
