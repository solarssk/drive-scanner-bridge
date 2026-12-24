"""Publish a scanner transfer only after a successful close on a private inbox."""

import os
from fcntl import LOCK_EX, flock
from pathlib import Path
from types import TracebackType
from uuid import uuid4

from ..scanner import _IGNORED_SUFFIXES
from .errors import ProtocolError
from .inbox import MAX_INBOX_BYTES, MAX_SCAN_BYTES, locked_inbox, reserve

_MAX_RANGES = 256


def sanitize_filename(name: str) -> str:
    """Accept a leaf name, optionally rooted at the SMB share."""
    leaf = name.removeprefix("\\")
    if (
        not leaf
        or leaf.startswith((".", "~"))
        or leaf.endswith((" ", "."))
        or any(c in "/\\:" or not c.isprintable() for c in leaf)
        or Path(leaf).suffix.lower() in _IGNORED_SUFFIXES
        or len(leaf.encode("utf-8")) > 255
        or len(Path(leaf).suffix.encode("utf-8")) > 32
    ):
        raise ProtocolError("unsupported scan filename")
    return leaf


def _add_range(ranges: list[tuple[int, int]], start: int, end: int) -> list[tuple[int, int]]:
    """Coalesce adjacent writes and bound memory even for sparse transfers."""
    merged: list[tuple[int, int]] = []
    for left, right in sorted([*ranges, (start, end)]):
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], right))
        else:
            merged.append((left, right))
    if len(merged) > _MAX_RANGES:
        raise ProtocolError("too many disjoint writes")
    return merged


class IncomingFileWriter:
    """One writer per open file. Connection teardown must abort unclosed files."""

    def __init__(
        self, inbox: Path, name: str, *, max_bytes: int = MAX_SCAN_BYTES, max_inbox_bytes: int = MAX_INBOX_BYTES,
    ):
        if max_bytes <= 0 or max_inbox_bytes <= 0:
            raise ValueError("byte limits must be positive")
        self.target = inbox / sanitize_filename(name)
        self._limit = max_bytes
        self._ranges: list[tuple[int, int]] = []
        self._inbox_limit = max_inbox_bytes
        self._reserved = 0
        self._requested_end: int | None = None
        self._temp = inbox / f".smb-{uuid4().hex}.partial"
        with locked_inbox(inbox):
            self._fd = os.open(self._temp, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            try:
                flock(self._fd, LOCK_EX)
            except OSError:
                self._release_temp()
                raise

    def __enter__(self) -> "IncomingFileWriter":
        return self

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        self.abort()

    def _ensure_open(self) -> None:
        if self._fd < 0:
            raise ProtocolError("transfer is closed")

    def set_end(self, end: int) -> None:
        """Set EOF only on this handle's private staging file."""
        self._ensure_open()
        if not 0 <= end <= self._limit:
            raise ProtocolError("unsupported scan resize")
        if end < self._reserved:
            with locked_inbox(self.target.parent):
                os.ftruncate(self._fd, end)
            self._reserved = end
            # A later extension must receive fresh bytes for the discarded range.
            self._ranges = [(a, min(b, end)) for a, b in self._ranges if a < end]
        else:
            self._reserve_to(end)
        self._requested_end = end

    def _reserve_to(self, end: int) -> None:
        if end > self._reserved:
            with locked_inbox(self.target.parent) as directory:
                self._reserved = reserve(directory, self._fd, end, self._limit, self._inbox_limit)

    def write(self, offset: int, data: bytes, *, through: bool = False) -> None:
        self._ensure_open()
        try:
            end = offset + len(data)
            if offset < 0 or end > self._limit:
                raise ProtocolError("write outside transfer limit")
            if not data:
                return
            ranges = _add_range(self._ranges, offset, end)
            self._reserve_to(end)
            if os.pwrite(self._fd, data, offset) != len(data):
                raise OSError("incomplete scan write")
            if through:
                os.fsync(self._fd)
            self._ranges = ranges
        except (OSError, ProtocolError):
            self.abort()
            raise

    def abort(self) -> None:
        self._release_temp()

    def _release_temp(self) -> None:
        if self._fd < 0:
            return
        fd, self._fd = self._fd, -1
        try:
            self._temp.unlink(missing_ok=True)
        finally:
            os.close(fd)

    def _publish(self) -> Path:
        # link() creates the final directory entry atomically and never replaces
        # a queued file or follows a pre-existing destination symlink.
        try:
            os.link(self._temp, self.target)
            return self.target
        except FileExistsError:
            suffix = self.target.suffix
            fallback = self.target.with_name(f"scan-{self._temp.stem.removeprefix('.smb-')}{suffix}")
            os.link(self._temp, fallback)
            return fallback

    def close_and_promote(self) -> Path | None:
        self._ensure_open()
        try:
            if not self._ranges and self._requested_end == 0:
                return None  # Explicit empty probe. Discard its private staging file.
            if len(self._ranges) != 1 or self._ranges[0][0] != 0 or self._ranges[0][1] < (self._requested_end or 0):
                raise ProtocolError("empty or incomplete scan")
            os.ftruncate(self._fd, self._ranges[0][1])
            os.fsync(self._fd)
            with locked_inbox(self.target.parent) as directory:
                result = self._publish()
                self._release_temp()
                os.fsync(directory)
                return result
        finally:
            self.abort()
