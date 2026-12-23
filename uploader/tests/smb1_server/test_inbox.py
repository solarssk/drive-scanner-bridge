import errno
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from scanner_drive_bridge.smb1_server import files, inbox
from scanner_drive_bridge.smb1_server.errors import ProtocolError
from scanner_drive_bridge.smb1_server.files import IncomingFileWriter
from scanner_drive_bridge.smb1_server.inbox import recover_partials


def test_limits_include_pending_and_partial_files(tmp_path):
    (tmp_path / "queued.pdf").write_bytes(b"old")
    with IncomingFileWriter(tmp_path, "a.pdf", max_inbox_bytes=7) as first:
        first.write(3, b"d")
        with IncomingFileWriter(tmp_path, "b.pdf", max_inbox_bytes=7) as second:
            with pytest.raises(ProtocolError, match="inbox byte limit"):
                second.write(0, b"x")
        first.write(0, b"abc")
        first.write(0, b"a")
        assert first.close_and_promote().read_bytes() == b"abcd"
    assert (tmp_path / "queued.pdf").read_bytes() == b"old"


def test_competing_scans_cannot_spend_same_capacity(tmp_path):
    ready = Barrier(4, timeout=5)

    def transfer(index):
        with IncomingFileWriter(tmp_path, "same.pdf", max_inbox_bytes=8) as writer:
            ready.wait()
            try:
                writer.write(0, bytes([index]) * 4)
            except ProtocolError as exc:
                assert "inbox byte limit" in str(exc)
                return None
            return writer.close_and_promote()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(transfer, range(4)))
    saved = {p for p in results if p}
    assert len(saved) == 2
    assert saved == set(tmp_path.iterdir())
    assert sum(p.stat().st_size for p in saved) == 8


def test_abort_releases_room_and_symlink_is_ignored(tmp_path):
    (tmp_path / "link").symlink_to(tmp_path / "missing")
    with IncomingFileWriter(tmp_path, "aborted.pdf", max_inbox_bytes=2) as first:
        first.write(0, b"ab")
    with IncomingFileWriter(tmp_path, "next.pdf", max_inbox_bytes=2) as second:
        second.write(0, b"cd")
        assert second.close_and_promote().read_bytes() == b"cd"


def test_decimal_limits(tmp_path):
    assert inbox.MAX_INBOX_BYTES == 1_000_000_000
    with IncomingFileWriter(tmp_path, "large.pdf") as writer:
        with pytest.raises(ProtocolError, match="outside transfer limit"):
            writer.write(100_000_000, b"x")
    with pytest.raises(ValueError):
        IncomingFileWriter(tmp_path, "bad.pdf", max_inbox_bytes=0)


def test_disk_full_removes_partial(tmp_path, monkeypatch):
    writer = IncomingFileWriter(tmp_path, "failed.pdf")
    writer.write(0, b"first")

    def fail(*args):
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(os, "pwrite", fail)
    with pytest.raises(OSError) as exc:
        writer.write(5, b"second")
    assert exc.value.errno == errno.ENOSPC
    assert not list(tmp_path.iterdir())


def test_lock_failure_leaves_no_partial(tmp_path, monkeypatch):
    def fail(*args):
        raise OSError("no lock")

    monkeypatch.setattr(files, "flock", fail)
    with pytest.raises(OSError, match="no lock"):
        IncomingFileWriter(tmp_path, "failed.pdf")
    assert not list(tmp_path.iterdir())


def staging(path):
    return path / f".smb-{uuid4().hex}.partial"


def test_restart_removes_only_unlocked_receiver_names(tmp_path):
    abandoned = staging(tmp_path)
    abandoned.write_bytes(b"unfinished")
    published = tmp_path / "done.pdf"
    published.write_bytes(b"complete")
    os.link(published, staging(tmp_path))
    foreign = tmp_path / ".smb-other.partial"
    foreign.touch()
    link = staging(tmp_path)
    link.symlink_to(published)
    with IncomingFileWriter(tmp_path, "running.pdf") as writer:
        writer.write(0, b"one")
        assert recover_partials(tmp_path) == 2
        assert recover_partials(tmp_path) == 0
        writer.write(3, b"two")
        assert writer.close_and_promote().read_bytes() == b"onetwo"
    assert not abandoned.exists()
    assert published.read_bytes() == b"complete"
    assert link.is_symlink()
    assert foreign.exists()


@pytest.mark.parametrize("stage", ["open", "lock"])
def test_concurrent_abort_during_recovery(tmp_path, monkeypatch, stage):
    path = staging(tmp_path)
    path.touch()
    original = os.open

    def disappearing(name, flags, **kwargs):
        if name == path.name and stage == "open":
            path.unlink()
        fd = original(name, flags, **kwargs)
        if name == path.name and stage == "lock":
            path.unlink()
        return fd

    monkeypatch.setattr(os, "open", disappearing)
    assert recover_partials(tmp_path) == 0


def test_worker_deletion_during_accounting(tmp_path, monkeypatch):
    path = tmp_path / "uploaded.pdf"
    path.write_bytes(b"old")
    stat = os.DirEntry.stat

    def disappearing(entry, **kwargs):
        if entry.name == path.name:
            path.unlink()
        return stat(entry, **kwargs)

    monkeypatch.setattr(os.DirEntry, "stat", disappearing)
    with IncomingFileWriter(tmp_path, "new.pdf", max_inbox_bytes=3) as writer:
        writer.write(0, b"new")
        assert writer.close_and_promote().read_bytes() == b"new"


def test_reservations_bound_directory_scans_and_never_pad_final_file(tmp_path, monkeypatch):
    reservations = []
    reserve = files.reserve

    def counted(*args):
        reserved = reserve(*args)
        reservations.append(reserved)
        return reserved

    monkeypatch.setattr(files, "reserve", counted)
    block = bytes(32_000)
    with IncomingFileWriter(tmp_path, "pages.pdf") as writer:
        for index in range(64):
            writer.write(index * len(block), block)
        assert writer.close_and_promote().read_bytes() == block * 64
    assert len(reservations) == 2


def test_crashed_process_releases_staging_lock(tmp_path):
    import subprocess
    import sys

    subprocess.run([
        sys.executable, "-c",
        "import os, sys\n"
        "from pathlib import Path\n"
        "from scanner_drive_bridge.smb1_server.files import IncomingFileWriter\n"
        "writer = IncomingFileWriter(Path(sys.argv[1]), 'lost.pdf')\n"
        "writer.write(0, b'first page')\n"
        "os._exit(0)",
        str(tmp_path),
    ], check=True, timeout=10)
    assert recover_partials(tmp_path) == 1
    assert not list(tmp_path.iterdir())
