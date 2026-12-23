"""Rehearse the ledger upgrade on an isolated copy with no network access."""
import sqlite3
from contextlib import closing
from hashlib import sha256
from shutil import copytree
from unittest.mock import Mock

import pytest

from scanner_drive_bridge.scanner import StabilityTracker
from scanner_drive_bridge.state import StateStore
from scanner_drive_bridge.worker import Worker

# Frozen from tag 0.1.7. Never initialize the rollback set with the new store.
LEGACY_SCHEMA = """
CREATE TABLE files (
    sha256 TEXT PRIMARY KEY,
    original_name TEXT NOT NULL,
    size INTEGER NOT NULL,
    state TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_retry_at REAL NOT NULL DEFAULT 0,
    last_error TEXT,
    uploaded_name TEXT,
    uploaded_file_id TEXT,
    first_seen_at REAL NOT NULL,
    updated_at REAL NOT NULL
)
"""
SCANS = {
    "fresh.pdf": ("pending", 0),
    "retry.pdf": ("pending", 2),
    "interrupted.pdf": ("uploading", 1),
    "done.pdf": ("uploaded", 1),
}


def _snapshot(directory):
    inbox = directory / "incoming"
    inbox.mkdir(parents=True)
    digests = {}
    with closing(sqlite3.connect(directory / "source.db")) as source:
        source.execute("PRAGMA journal_mode=WAL")
        source.execute(LEGACY_SCHEMA)
        for name, (status, attempts) in SCANS.items():
            content = b"synthetic " + name.encode()
            (inbox / name).write_bytes(content)
            digests[name] = sha256(content).hexdigest()
            source.execute(
                """INSERT INTO files (sha256, original_name, size, state, attempts,
                   first_seen_at, updated_at) VALUES (?, ?, ?, ?, ?, 900, 900)""",
                (digests[name], name, len(content), status, attempts),
            )
        source.execute("UPDATE files SET uploaded_name=original_name, uploaded_file_id='old' WHERE state='uploaded'")
        source.commit()
        with closing(sqlite3.connect(directory / "state.db")) as backup:
            source.backup(backup)
    (directory / "source.db").unlink()
    return digests


@pytest.mark.parametrize("delete, hours", [(True, None), (False, None), (False, 24)])
def test_upgrade_and_restore(tmp_path, make_config, delete, hours):
    snapshot = tmp_path / "snapshot"
    digests = _snapshot(snapshot)
    candidate = copytree(snapshot, tmp_path / "candidate")
    config = make_config(
        incoming_dir=candidate / "incoming",
        state_db_path=candidate / "state.db",
        delete_after_upload=delete,
        local_retention_hours=hours,
    )
    client = Mock()
    client.list_team_folders.return_value = [{"name": "printer"}]
    client.upload_file.return_value = {"name": "fresh.pdf", "file_id": "new"}
    for now in (1000, 1400):  # Restart after the verification delay.
        with closing(StateStore(config.state_db_path)) as store:
            tracker = StabilityTracker(config.stability_checks)
            worker = Worker(config, client, store, tracker, clock=Mock(return_value=now))
            worker.startup()
            for _ in range(config.stability_checks + 1):
                worker._loop_once()
            for name in ("retry.pdf", "interrupted.pdf"):
                assert store.get(digests[name]).state == "unresolved"
                assert sha256((config.incoming_dir / name).read_bytes()).hexdigest() == digests[name]
            for name, receipt in (("fresh.pdf", "new"), ("done.pdf", "old")):
                record = store.get(digests[name])
                assert (record.state, record.uploaded_file_id) == ("uploaded", receipt)
                assert (config.incoming_dir / name).exists() == (not delete)

    client.upload_file.assert_called_once()
    assert client.upload_file.call_args.kwargs["filename"] == "fresh.pdf"

    # Preserve a reused name outside the rollback inbox before restoring.
    arrival = config.incoming_dir / "done.pdf"
    arrival.write_bytes(b"later scan")
    quarantine = copytree(config.incoming_dir, tmp_path / "quarantine")
    restored = copytree(snapshot, tmp_path / "restored")
    assert (quarantine / arrival.name).read_bytes() == b"later scan"
    for name, digest in digests.items():
        assert sha256((restored / "incoming" / name).read_bytes()).hexdigest() == digest
    with closing(sqlite3.connect(restored / "state.db")) as legacy:
        assert legacy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert "destination" not in {row[1] for row in legacy.execute("PRAGMA table_info(files)")}
        rows = legacy.execute("SELECT original_name, state, attempts FROM files")
        assert {name: (status, attempts) for name, status, attempts in rows} == SCANS
