import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from scanner_drive_bridge.scanner import StabilityTracker
from scanner_drive_bridge.smb1_server.errors import ProtocolError
from scanner_drive_bridge.smb1_server.files import IncomingFileWriter, sanitize_filename


@pytest.mark.parametrize("name", [
    "", ".", "..", ".hidden", "~doc", "scan.tmp", "scan.PART", "x.Partial", "scan.crdownload",
    "../x", "/tmp/file", "a/b", r"a\b", r"\\host\share", r"C:\file", "x:alt", "a\0b", "a\nb",
    "doc.", "doc ", "ą" * 128, "a." + "a" * 32,
])
def test_bad_leaf(name):
    with pytest.raises(ProtocolError):
        sanitize_filename(name)


def test_partial_is_invisible_and_close_preserves_bytes(tmp_path):
    tracker = StabilityTracker(stability_checks=1)
    with IncomingFileWriter(tmp_path, r"\Łódź.pdf", max_bytes=8) as writer:
        writer.write(4, b"efgh")
        assert tracker.poll(tmp_path) == []
        writer.write(0, b"ab")
        writer.write(0, b"ab")
        writer.write(2, b"cd")
        assert tracker.poll(tmp_path) == []
        final = writer.close_and_promote()
    assert final.name == "Łódź.pdf"
    assert final.read_bytes() == b"abcdefgh"
    assert tracker.poll(tmp_path) == [final]
    assert list(tmp_path.iterdir()) == [final]
    with pytest.raises(ProtocolError):
        writer.close_and_promote()


@pytest.mark.parametrize("chunks", [[], [(0, b"")], [(1, b"x")], [(0, b"a"), (2, b"b")]])
def test_incomplete_files_never_appear(tmp_path, chunks):
    writer = IncomingFileWriter(tmp_path, "x", max_bytes=10)
    for offset, chunk in chunks:
        writer.write(offset, chunk)
    with pytest.raises(ProtocolError):
        writer.close_and_promote()
    assert not list(tmp_path.iterdir())


def test_teardown_aborts(tmp_path):
    with IncomingFileWriter(tmp_path, "x", max_bytes=10) as writer:
        writer.write(0, b"abc")
    writer.abort()
    assert not list(tmp_path.iterdir())


def test_shared_name_preserves_all_scans(tmp_path):
    def send(data):
        with IncomingFileWriter(tmp_path, "scan.pdf", max_bytes=10) as writer:
            writer.write(0, data)
            return writer.close_and_promote()

    with ThreadPoolExecutor(max_workers=4) as pool:
        paths = list(pool.map(send, [b"one", b"two", b"three", b"four"]))
    assert tmp_path / "scan.pdf" in paths
    assert all(p.suffix == ".pdf" for p in paths)
    assert [p.read_bytes() for p in paths] == [b"one", b"two", b"three", b"four"]
    assert set(tmp_path.iterdir()) == set(paths)


def test_destination_symlink_is_never_followed(tmp_path):
    other = tmp_path / "other"
    other.write_bytes(b"old")
    (tmp_path / "doc").symlink_to(other)
    with IncomingFileWriter(tmp_path, "doc", max_bytes=3) as writer:
        writer.write(0, b"new")
        assert writer.close_and_promote().read_bytes() == b"new"
    assert other.read_bytes() == b"old"


@pytest.mark.parametrize("offset", [-1, 3])
def test_invalid_write_poison_transfer(tmp_path, offset):
    with pytest.raises(ValueError):
        IncomingFileWriter(tmp_path, "doc", max_bytes=0)
    writer = IncomingFileWriter(tmp_path, "doc", max_bytes=3)
    writer.write(0, b"ok")
    with pytest.raises(ProtocolError):
        writer.write(offset, b"x")
    with pytest.raises(ProtocolError):
        writer.close_and_promote()
    assert not list(tmp_path.iterdir())


def test_sparse_range_limit(tmp_path):
    writer = IncomingFileWriter(tmp_path, "doc", max_bytes=1024)
    for i in range(256):
        writer.write(2 * i, b"a")
    with pytest.raises(ProtocolError):
        writer.write(512, b"a")
    assert not list(tmp_path.iterdir())


def test_short_write_aborts(tmp_path, monkeypatch):
    writer = IncomingFileWriter(tmp_path, "doc", max_bytes=3)
    monkeypatch.setattr(os, "pwrite", lambda *_: 1)
    with pytest.raises(OSError):
        writer.write(0, b"abc")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("failure", ["fsync", "link"])
def test_failed_publication_is_not_acknowledged(tmp_path, monkeypatch, failure):
    def fail(*args):
        raise OSError("storage failure")

    with IncomingFileWriter(tmp_path, "doc", max_bytes=10) as writer:
        writer.write(0, b"abc")
        monkeypatch.setattr(os, failure, fail)
        with pytest.raises(OSError):
            writer.close_and_promote()
    assert not list(tmp_path.iterdir())


def test_directory_sync_failure_keeps_complete_scan(tmp_path, monkeypatch):
    sync = os.fsync
    calls = []

    def fail_second_sync(fd):
        calls.append(fd)
        if len(calls) == 2:
            raise OSError("directory sync failed")
        sync(fd)

    with IncomingFileWriter(tmp_path, "doc", max_bytes=10) as writer:
        writer.write(0, b"abc")
        monkeypatch.setattr(os, "fsync", fail_second_sync)
        with pytest.raises(OSError, match="directory sync failed"):
            writer.close_and_promote()
    assert (tmp_path / "doc").read_bytes() == b"abc"
    assert list(tmp_path.iterdir()) == [tmp_path / "doc"]
