"""Coordinate receiver processes sharing a private, flat, Linux inbox."""

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path
from stat import S_ISREG

from .errors import ProtocolError

MAX_SCAN_BYTES = 100_000_000
MAX_INBOX_BYTES = 1_000_000_000
_RESERVATION = 1_000_000
_PARTIAL = re.compile(r"\.smb-[0-9a-f]{32}\.partial")


@contextmanager
def locked_inbox(path: Path) -> Iterator[int]:
    """Serialize growth, publication and cleanup across writers on the same volume."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        flock(fd, LOCK_EX)
        yield fd
    finally:
        os.close(fd)


def inbox_bytes(directory: int | Path) -> int:
    """Count logical lengths, including sparse gaps, pending scans and partials."""
    used = 0
    with os.scandir(directory) as entries:
        for entry in entries:
            try:
                info = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                # The uploader can remove a completed file during enumeration.
                continue
            if S_ISREG(info.st_mode):
                used += info.st_size
    return used


def reserve(directory: int, fd: int, end: int, file_limit: int, limit: int) -> int:
    used = inbox_bytes(directory) + end - os.fstat(fd).st_size
    if used > limit:
        raise ProtocolError("inbox byte limit exceeded")
    # Other processes see the reservation in st_size. Near capacity grow exactly
    # to the requested end so a small transfer can still fit.
    reserved = min(file_limit, end + _RESERVATION) if limit - used >= 4 * _RESERVATION else end
    os.ftruncate(fd, reserved)
    return reserved


def recover_partials(path: Path) -> int:
    """Remove only abandoned receiver staging names. Never promote incomplete data."""
    removed = 0
    with locked_inbox(path) as directory:
        with os.scandir(directory) as entries:
            for entry in entries:
                if not _PARTIAL.fullmatch(entry.name) or not entry.is_file(follow_symlinks=False):
                    continue
                try:
                    fd = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
                except FileNotFoundError:
                    continue
                try:
                    try:
                        flock(fd, LOCK_EX | LOCK_NB)
                    except BlockingIOError:
                        continue
                    if os.fstat(fd).st_nlink == 0:
                        continue
                    os.unlink(entry.name, dir_fd=directory)
                    removed += 1
                finally:
                    os.close(fd)
        if removed:
            os.fsync(directory)
    return removed
