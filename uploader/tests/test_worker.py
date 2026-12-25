import hashlib
import json
import logging
from datetime import datetime

import pytest

from scanner_drive_bridge.scanner import StabilityTracker
from scanner_drive_bridge.state import StateStore
from scanner_drive_bridge.synology import SynologyAPIError, UploadRejected
from scanner_drive_bridge.worker import Worker


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeSynologyClient:
    def __init__(self, team_folders=None, remote_files=None, upload_outcomes=None, always_fail=None):
        self.upload_calls = []
        self.destinations = []
        self.listings = []
        self.team_folders = team_folders if team_folders is not None else [{"name": "printer"}]
        self.remote_files = remote_files if remote_files is not None else []
        self._upload_outcomes = list(upload_outcomes or [])
        self._always_fail = always_fail

    def login(self):
        pass

    def list_team_folders(self):
        return self.team_folders

    def list_folder(self, path):
        self.listings.append(path)
        if isinstance(self.remote_files, Exception):
            raise self.remote_files
        return self.remote_files

    def upload_file(self, fileobj, filename, dest_folder_path, conflict_action="autorename"):
        self.upload_calls.append(filename)
        self.destinations.append(dest_folder_path)
        if self._always_fail is not None:
            raise self._always_fail
        if self._upload_outcomes:
            outcome = self._upload_outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return {"name": filename, "file_id": f"id-{filename}"}


def _build_worker(config, client, clock=None):
    state = StateStore(config.state_db_path)
    stability = StabilityTracker(config.stability_checks)
    clock = clock or FakeClock()
    worker = Worker(config, client, state, stability, clock=clock, sleep=lambda s: None)
    return worker, state, clock


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def test_startup_records_successful_authentication(make_config):
    # startup() swallows a failed login (it keeps retrying in the loop), so a
    # broken fake client would otherwise leave every startup()-based test
    # silently running the failure path.
    config = make_config()
    worker, state, _ = _build_worker(config, FakeSynologyClient())

    worker.startup()

    assert worker.last_auth_success_at is not None
    assert worker.last_error is None
    state.close()


def test_source_file_removed_after_successful_upload(make_config):
    config = make_config()
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"scan-content")
    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    worker._loop_once()
    worker._loop_once()  # second unchanged poll satisfies stability_checks=2

    assert not (config.incoming_dir / "SCN_0001.pdf").exists()
    assert client.upload_calls == ["SCN_0001.pdf"]
    record = state.get(_sha(b"scan-content"))
    assert record.state == "uploaded"
    state.close()


def test_upload_filename_gets_date_prefix_when_enabled(make_config):
    # The date prefix is purely for organizing the Team Folder -- it must
    # never touch the local /incoming filename, which the scanner may rely
    # on staying exactly as it wrote it (see delete_after_upload).
    config = make_config(timestamp_upload_filename=True)
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"scan-content")
    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    worker._loop_once()
    worker._loop_once()

    expected_date = datetime.fromtimestamp(clock.now).strftime("%Y-%m-%d")
    expected_name = f"{expected_date}_SCN_0001.pdf"
    assert client.upload_calls == [expected_name]

    record = state.get(_sha(b"scan-content"))
    assert record.original_name == "SCN_0001.pdf"
    assert record.uploaded_name == expected_name
    assert not (config.incoming_dir / "SCN_0001.pdf").exists()  # local delete unaffected
    state.close()


def test_upload_filename_unchanged_by_default(make_config):
    config = make_config()  # timestamp_upload_filename defaults to False
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"scan-content")
    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    worker._loop_once()
    worker._loop_once()

    assert client.upload_calls == ["SCN_0001.pdf"]
    state.close()


def test_source_file_kept_after_successful_upload_when_delete_disabled(make_config):
    # Some scanners infer their next filename by listing the destination
    # folder; if we always clear it, they can get stuck re-using the same
    # name. DELETE_AFTER_UPLOAD=false lets the local copy persist while
    # still never being re-uploaded (dedup is by content hash, not
    # presence/absence of the file).
    config = make_config(delete_after_upload=False)
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"scan-content")
    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    worker._loop_once()
    worker._loop_once()

    assert (config.incoming_dir / "SCN_0001.pdf").exists()
    assert client.upload_calls == ["SCN_0001.pdf"]
    assert state.get(_sha(b"scan-content")).state == "uploaded"

    # a later poll re-discovering the same still-present file must not
    # trigger a second upload, and must not delete it either
    worker._loop_once()
    worker._loop_once()
    assert client.upload_calls == ["SCN_0001.pdf"]
    assert (config.incoming_dir / "SCN_0001.pdf").exists()
    state.close()


def test_rediscovered_uploaded_file_kept_when_delete_disabled(make_config):
    # Directly exercises the "duplicate content, already uploaded" branch
    # (e.g. after a restart, where the in-memory StabilityTracker forgets
    # it already reported this file and re-surfaces it) rather than relying
    # on the tracker's own no-repeat-reporting behavior to keep it from
    # being touched again.
    config = make_config(delete_after_upload=False)
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"scan-content")
    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)
    worker.startup()
    worker._loop_once()
    worker._loop_once()
    assert client.upload_calls == ["SCN_0001.pdf"]

    # simulate a restart: fresh StabilityTracker, same StateStore/content
    fresh_stability = StabilityTracker(config.stability_checks)
    worker._stability = fresh_stability
    worker._loop_once()
    worker._loop_once()

    assert client.upload_calls == ["SCN_0001.pdf"]  # no second upload
    assert (config.incoming_dir / "SCN_0001.pdf").exists()  # not deleted
    state.close()


def test_local_retention_cleans_up_expired_kept_copy(make_config):
    config = make_config(delete_after_upload=False, local_retention_hours=24.0)
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"scan-content")
    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    worker._loop_once()
    worker._loop_once()
    assert (config.incoming_dir / "SCN_0001.pdf").exists()

    clock.advance(23 * 3600)  # not expired yet
    worker._loop_once()
    assert (config.incoming_dir / "SCN_0001.pdf").exists()

    clock.advance(2 * 3600)  # now past the 24h retention window
    worker._loop_once()
    assert not (config.incoming_dir / "SCN_0001.pdf").exists()
    state.close()


def test_local_retention_unset_keeps_file_forever(make_config):
    config = make_config(delete_after_upload=False, local_retention_hours=None)
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"scan-content")
    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    worker._loop_once()
    worker._loop_once()

    clock.advance(365 * 24 * 3600)
    worker._loop_once()
    assert (config.incoming_dir / "SCN_0001.pdf").exists()
    state.close()


def test_source_file_not_removed_after_failed_upload(make_config):
    config = make_config()
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"scan-content")
    client = FakeSynologyClient(always_fail=UploadRejected("authentication rejected"))
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    worker._loop_once()
    worker._loop_once()

    assert (config.incoming_dir / "SCN_0001.pdf").exists()
    record = state.get(_sha(b"scan-content"))
    assert record.state == "pending"
    assert record.attempts == 1
    assert record.next_retry_at == clock.now + 5
    state.close()


def test_retry_backoff_sequence_matches_config(make_config):
    config = make_config(retry_backoff_seconds=[5, 15, 30, 60, 300])
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"scan-content")
    client = FakeSynologyClient(always_fail=UploadRejected("authentication rejected"))
    worker, state, clock = _build_worker(config, client)
    digest = _sha(b"scan-content")

    worker.startup()
    worker._loop_once()
    worker._loop_once()  # attempt 1 fails

    expected_delays = [5, 15, 30, 60, 300, 300, 300]
    for attempt_index, delay in enumerate(expected_delays, start=1):
        record = state.get(digest)
        assert record.attempts == attempt_index
        clock.advance(delay)
        worker._loop_once()

    state.close()


def test_permanent_failure_logged_after_exhausting_backoff(make_config, caplog):
    caplog.set_level(logging.WARNING)
    config = make_config(retry_backoff_seconds=[1, 1])
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"scan-content")
    client = FakeSynologyClient(always_fail=UploadRejected("authentication rejected"))
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    worker._loop_once()
    worker._loop_once()  # attempt 1
    clock.advance(1)
    worker._loop_once()  # attempt 2
    clock.advance(1)
    worker._loop_once()  # attempt 3 -> exhausts [1, 1], should log ERROR "permanent"

    permanent_logs = [r for r in caplog.records if "permanent upload failure" in r.message]
    assert len(permanent_logs) == 1
    assert permanent_logs[0].levelname == "ERROR"
    state.close()


def test_duplicate_content_is_not_reuploaded(make_config, caplog):
    caplog.set_level(logging.INFO)
    config = make_config()
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"same-bytes")
    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    worker._loop_once()
    worker._loop_once()
    assert client.upload_calls == ["SCN_0001.pdf"]

    (config.incoming_dir / "SCN_0002.pdf").write_bytes(b"same-bytes")
    worker._loop_once()
    worker._loop_once()

    assert client.upload_calls == ["SCN_0001.pdf"]  # no second upload
    assert not (config.incoming_dir / "SCN_0002.pdf").exists()
    assert any("duplicate content detected" in r.message for r in caplog.records)
    state.close()


def test_crash_recovery_does_not_reupload_when_remote_already_succeeded(make_config):
    config = make_config()
    content = b"scan-content"
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(content)
    digest = _sha(content)

    prior, state, _ = _build_worker(config, FakeSynologyClient())
    state.upsert_pending(digest, "SCN_0001.pdf", len(content), now=900.0)
    state.mark_uploading(digest, 901.0, config.synology_destination, "SCN_0001.pdf", prior._account_key)
    state.close()

    item = {"name": "SCN_0001.pdf", "size": len(content), "file_id": "remote-1", "sha256": digest}
    client = FakeSynologyClient(remote_files=[item])
    worker, state, clock = _build_worker(config, client)

    worker.startup()  # runs _reconcile_in_flight

    record = state.get(digest)
    assert record.state == "uploaded"
    assert client.upload_calls == []
    state.close()


def test_crash_recovery_keeps_bytes_when_listing_empty(make_config):
    config = make_config()
    content = b"scan-content"
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(content)
    digest = _sha(content)

    prior, state, _ = _build_worker(config, FakeSynologyClient())
    state.upsert_pending(digest, "SCN_0001.pdf", len(content), now=900.0)
    state.mark_uploading(digest, 901.0, config.synology_destination, "SCN_0001.pdf", prior._account_key)
    state.close()

    client = FakeSynologyClient(remote_files=[])
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    record = state.get(digest)
    assert record.state == "unresolved"
    worker._loop_once()
    worker._loop_once()
    assert client.upload_calls == []
    assert (config.incoming_dir / "SCN_0001.pdf").read_bytes() == content
    state.close()


def test_broken_file_does_not_crash_worker_loop(make_config, monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    config = make_config()
    (config.incoming_dir / "good.pdf").write_bytes(b"good-content")
    (config.incoming_dir / "bad.pdf").write_bytes(b"bad-content")

    import scanner_drive_bridge.worker as worker_module
    real_hash_file = worker_module.hash_file

    def flaky_hash_file(path):
        if path.name == "bad.pdf":
            raise OSError("simulated unreadable file")
        return real_hash_file(path)

    monkeypatch.setattr(worker_module, "hash_file", flaky_hash_file)

    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    worker._loop_once()
    worker._loop_once()

    assert client.upload_calls == ["good.pdf"]
    assert not (config.incoming_dir / "good.pdf").exists()
    assert (config.incoming_dir / "bad.pdf").exists()  # never lost, just skipped
    assert any("could not read file for hashing" in r.message for r in caplog.records)
    state.close()


def test_destination_not_found_logs_warning_but_does_not_crash(make_config, caplog):
    caplog.set_level(logging.WARNING)
    config = make_config()
    client = FakeSynologyClient(team_folders=[{"name": "some-other-folder"}])
    worker, state, clock = _build_worker(config, client)

    worker.startup()

    assert any("was not found" in r.message for r in caplog.records)
    state.close()


@pytest.mark.parametrize("fails", [False, True])
def test_nested_destination_verification(make_config, caplog, fails):
    config = make_config(synology_destination="/team-folders/printer/test-folder")
    client = FakeSynologyClient(remote_files=SynologyAPIError("private-marker") if fails else [])
    worker, state, _ = _build_worker(config, client)
    with caplog.at_level(logging.INFO):
        worker.startup()
    assert client.listings == [config.synology_destination]
    expected = "could not verify destination folder" if fails else "destination folder verified"
    assert expected in caplog.text
    assert "private-marker" not in caplog.text
    assert "was not found" not in caplog.text
    state.close()


def test_local_retention_does_not_delete_new_file_reusing_expired_filename(make_config):
    # Regression test: the scanner reuses filenames across genuinely
    # different scans (see state.py). If an old, already-expired "uploaded"
    # record shares a filename with a brand-new, not-yet-uploaded scan,
    # retention cleanup must never delete the new file just because *a*
    # file exists at that path -- it must verify the content hash first.
    config = make_config(delete_after_upload=False, local_retention_hours=24.0)
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"old-scan-content")
    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    worker._loop_once()
    worker._loop_once()
    assert client.upload_calls == ["SCN_0001.pdf"]
    old_sha = _sha(b"old-scan-content")
    assert state.get(old_sha).state == "uploaded"

    clock.advance(25 * 3600)  # past the 24h retention window
    worker._loop_once()
    assert not (config.incoming_dir / "SCN_0001.pdf").exists()  # old copy cleaned up

    # scanner reuses the same filename for a brand-new, different scan
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"brand-new-scan-content")
    worker._loop_once()  # first sighting only -- not yet stability-confirmed

    assert (config.incoming_dir / "SCN_0001.pdf").exists(), (
        "retention cleanup must not delete a file just because it shares a "
        "name with an old, expired upload record -- it must verify content first"
    )
    assert client.upload_calls == ["SCN_0001.pdf"]  # no new upload attempted yet
    assert state.get(old_sha) is None  # stale record discarded, not left dangling

    worker._loop_once()  # second unchanged poll satisfies stability_checks=2

    new_sha = _sha(b"brand-new-scan-content")
    assert state.get(new_sha).state == "uploaded"
    assert client.upload_calls == ["SCN_0001.pdf", "SCN_0001.pdf"]
    state.close()


def test_retention_cleanup_never_confuses_files_of_different_extensions(make_config):
    # The scanner produces different formats depending on job settings (PDF,
    # JPEG, and others seen in practice). Filenames are compared as exact
    # strings including the extension, so "SCN_0001.pdf" and "SCN_0001.jpg"
    # are unrelated files from the first byte onward -- retention cleanup
    # for one must never touch the other, even though the numeric part
    # scanners use to build these names is identical.
    config = make_config(delete_after_upload=False, local_retention_hours=24.0)
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(b"old-pdf-content")
    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    worker._loop_once()
    worker._loop_once()
    assert client.upload_calls == ["SCN_0001.pdf"]

    clock.advance(25 * 3600)  # SCN_0001.pdf is now past its retention window

    # a different scan, same numeric name but a different format, lands
    # right as the old .pdf record expires
    (config.incoming_dir / "SCN_0001.jpg").write_bytes(b"new-jpg-content")
    worker._loop_once()
    worker._loop_once()

    assert not (config.incoming_dir / "SCN_0001.pdf").exists()  # old .pdf cleaned up on schedule
    assert (config.incoming_dir / "SCN_0001.jpg").exists()  # new .jpg untouched and kept
    assert client.upload_calls == ["SCN_0001.pdf", "SCN_0001.jpg"]
    assert state.get(_sha(b"new-jpg-content")).state == "uploaded"
    state.close()


def test_rescan_of_identical_content_after_retention_removal_is_uploaded(make_config):
    # Regression: after retention removed the kept copy, a new scan with the
    # same name and bytes matched the stale record and was deleted on arrival.
    config = make_config(delete_after_upload=False, local_retention_hours=24.0)
    path = config.incoming_dir / "SCN_0001.pdf"
    path.write_bytes(b"scan-content")
    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)

    worker.startup()
    worker._loop_once()
    worker._loop_once()
    clock.advance(25 * 3600)
    worker._loop_once()
    assert not path.exists()

    path.write_bytes(b"scan-content")
    worker._loop_once()
    assert path.exists()
    worker._loop_once()
    assert client.upload_calls == ["SCN_0001.pdf", "SCN_0001.pdf"]
    state.close()


def _uploaded_worker(make_config, content=b"scan-content"):
    config = make_config(delete_after_upload=False, local_retention_hours=24.0)
    (config.incoming_dir / "SCN_0001.pdf").write_bytes(content)
    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)
    worker.startup()
    worker._loop_once()
    worker._loop_once()
    assert state.get(_sha(content)).state == "uploaded"
    return config, client, worker, state, clock


def test_retention_cleanup_keeps_file_overwritten_with_new_content(make_config, caplog):
    # The kept copy is replaced by a different scan under the same name before
    # its record expires: the file must survive and the stale record go.
    caplog.set_level(logging.WARNING)
    config, client, worker, state, clock = _uploaded_worker(make_config, b"old-scan")
    path = config.incoming_dir / "SCN_0001.pdf"
    path.write_bytes(b"new-scan")

    clock.advance(25 * 3600)
    worker._loop_once()

    assert path.read_bytes() == b"new-scan"
    assert state.get(_sha(b"old-scan")) is None
    assert any("name reused by a newer scan" in r.message for r in caplog.records)
    state.close()


def test_retention_cleanup_removes_local_copy_and_its_record(make_config):
    config, client, worker, state, clock = _uploaded_worker(make_config)

    clock.advance(25 * 3600)
    worker._loop_once()

    assert not (config.incoming_dir / "SCN_0001.pdf").exists()
    assert state.get(_sha(b"scan-content")) is None
    state.close()


def test_retention_cleanup_purges_expired_record_whose_file_is_already_gone(make_config):
    # Rows left behind by an older version's cleanup must not make identical
    # content scanned later look like an already-handled duplicate.
    config, client, worker, state, clock = _uploaded_worker(make_config)
    path = config.incoming_dir / "SCN_0001.pdf"
    path.unlink()

    clock.advance(25 * 3600)
    worker._loop_once()
    assert state.get(_sha(b"scan-content")) is None

    path.write_bytes(b"scan-content")
    worker._loop_once()
    worker._loop_once()
    assert path.exists()
    assert client.upload_calls == ["SCN_0001.pdf", "SCN_0001.pdf"]
    state.close()


def test_retention_cleanup_keeps_record_when_unlink_fails(make_config, monkeypatch):
    config, client, worker, state, clock = _uploaded_worker(make_config)
    clock.advance(25 * 3600)

    def refuse(self):
        raise PermissionError("read-only file system")

    monkeypatch.setattr("pathlib.Path.unlink", refuse)
    worker._loop_once()
    monkeypatch.undo()

    assert (config.incoming_dir / "SCN_0001.pdf").exists()
    assert state.get(_sha(b"scan-content")).state == "uploaded"  # retried later

    worker._loop_once()
    assert not (config.incoming_dir / "SCN_0001.pdf").exists()
    assert state.get(_sha(b"scan-content")) is None
    state.close()


def test_retention_cleanup_survives_failing_record_delete(make_config, monkeypatch, caplog):
    caplog.set_level(logging.ERROR)
    config, client, worker, state, clock = _uploaded_worker(make_config)
    clock.advance(25 * 3600)

    def locked(sha256):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(state, "delete", locked)
    worker._loop_once()  # must not raise

    assert any("retention cleanup for file=SCN_0001.pdf" in r.message for r in caplog.records)
    state.close()


def test_retention_cleanup_leaves_file_alone_when_it_cannot_be_hashed(make_config, monkeypatch):
    config, client, worker, state, clock = _uploaded_worker(make_config)
    clock.advance(25 * 3600)

    def unreadable(path):
        raise OSError("input/output error")

    monkeypatch.setattr("scanner_drive_bridge.worker.hash_file", unreadable)
    worker._loop_once()

    assert (config.incoming_dir / "SCN_0001.pdf").exists()
    assert state.get(_sha(b"scan-content")).state == "uploaded"
    state.close()


def test_retention_cleanup_error_does_not_break_the_loop(make_config, monkeypatch, caplog):
    caplog.set_level(logging.ERROR)
    config, client, worker, state, clock = _uploaded_worker(make_config)

    def broken(cutoff):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(state, "uploaded_before", broken)
    clock.advance(25 * 3600)
    worker._loop_once()

    assert (config.incoming_dir / "SCN_0001.pdf").exists()
    assert any("local retention cleanup" in r.message for r in caplog.records)
    state.close()


def test_retention_cleanup_keeps_records_while_incoming_volume_is_missing(make_config):
    import shutil

    config, client, worker, state, clock = _uploaded_worker(make_config)
    saved = config.incoming_dir.with_name("incoming-saved")
    shutil.move(str(config.incoming_dir), str(saved))
    clock.advance(25 * 3600)

    worker._loop_once()

    assert state.get(_sha(b"scan-content")).state == "uploaded"
    state.close()


def test_retention_cleanup_keeps_record_while_identical_copy_under_another_name_remains(make_config):
    config, client, worker, state, clock = _uploaded_worker(make_config)
    other = config.incoming_dir / "SCN_0002.pdf"
    other.write_bytes(b"scan-content")  # identical bytes, different name
    (config.incoming_dir / "SCN_0003.pdf").write_bytes(b"unrelated-and-longer")  # skipped by size
    (config.incoming_dir / "subdir").mkdir()  # skipped: not a file

    clock.advance(25 * 3600)
    worker._loop_once()

    assert not (config.incoming_dir / "SCN_0001.pdf").exists()
    assert other.exists()
    assert state.get(_sha(b"scan-content")).state == "uploaded"  # dedup state outlives the first name
    state.close()


def test_retention_cleanup_keeps_record_when_other_files_cannot_be_inspected(make_config, monkeypatch):
    config, client, worker, state, clock = _uploaded_worker(make_config)
    (config.incoming_dir / "SCN_0002.pdf").write_bytes(b"scan-content")
    clock.advance(25 * 3600)

    real_iterdir = type(config.incoming_dir).iterdir

    def flaky_iterdir(self):
        if self == config.incoming_dir and flaky_iterdir.armed:
            raise OSError("input/output error")
        return real_iterdir(self)

    flaky_iterdir.armed = False
    monkeypatch.setattr(type(config.incoming_dir), "iterdir", flaky_iterdir)
    # arm only for the cleanup's own listing, after the stability poll ran
    real_poll = worker._stability.poll

    def poll_then_arm(directory):
        result = real_poll(directory)
        flaky_iterdir.armed = True
        return result

    monkeypatch.setattr(worker._stability, "poll", poll_then_arm)
    worker._loop_once()

    assert state.get(_sha(b"scan-content")).state == "uploaded"
    state.close()


def test_retention_cleanup_ignores_unrelated_files_when_forgetting_record(make_config):
    config, client, worker, state, clock = _uploaded_worker(make_config)
    (config.incoming_dir / "SCN_0002.pdf").write_bytes(b"different-size-content")
    (config.incoming_dir / "SCN_0003.pdf").write_bytes(b"same-size-xx")  # same length, other bytes
    (config.incoming_dir / "subdir").mkdir()
    clock.advance(25 * 3600)

    worker._loop_once()

    assert not (config.incoming_dir / "SCN_0001.pdf").exists()
    assert state.get(_sha(b"scan-content")) is None
    state.close()


def test_attempt_committed_before_send_and_reused_after_midnight(make_config):
    config = make_config(timestamp_upload_filename=True)
    path = config.incoming_dir / "page.pdf"
    path.write_bytes(b"page")
    digest = _sha(b"page")
    clock = FakeClock(datetime(2026, 12, 21, 23, 59, 59).timestamp())
    name = "2026-12-21_page.pdf"

    class InspectClient(FakeSynologyClient):
        def upload_file(self, fileobj, filename, dest_folder_path, conflict_action):
            observer = StateStore(config.state_db_path)
            row = observer.get(digest)
            observer.close()
            assert row.attempts == 1
            assert row.state == "uploading"
            assert row.destination == dest_folder_path
            assert row.upload_name == filename
            assert filename == name
            assert fileobj.read() == b"page"
            raise UploadRejected("session expired")

    worker, state, _ = _build_worker(config, InspectClient(), clock)
    worker._handle_new_stable_file(path)
    state.close()
    clock.advance(10)
    client = FakeSynologyClient()
    changed = make_config(synology_destination="/another")
    worker, state, _ = _build_worker(changed, client, clock)
    worker.startup()
    worker._loop_once()
    assert client.upload_calls == [name]
    assert client.destinations == [config.synology_destination]
    assert state.get(digest).attempts == 2
    assert state.get(digest).retry_failures == 0
    state.close()


@pytest.mark.parametrize("outcome", [
    SynologyAPIError("lost reply"), TimeoutError(), SynologyAPIError("conflict", code=409),
    {}, {"name": "page.pdf"}, {"name": "other.pdf", "file_id": "other"},
    {"name": "page.pdf", "file_id": "id", "sha256": "wrong"},
])
def test_unknown_delivery_only_rechecks_until_verified(make_config, outcome):
    config = make_config()
    path = config.incoming_dir / "page.pdf"
    path.write_bytes(b"page")
    digest = _sha(b"page")
    client = FakeSynologyClient(remote_files=SynologyAPIError("offline"), upload_outcomes=[outcome])
    worker, state, clock = _build_worker(config, client)
    worker._handle_new_stable_file(path)
    worker._write_heartbeat()
    assert json.loads(config.heartbeat_path.read_text())["unresolved_count"] == 1
    assert state.get(digest).state == "unresolved"
    state.close()

    item = {"name": path.name, "size": 4, "file_id": "1"}
    client.remote_files = [None, item, dict(item, sha256="wrong"), dict(item, name="page (1).pdf", sha256=digest)]
    worker, state, _ = _build_worker(make_config(synology_destination="/team-folders/other"), client, clock)
    worker.startup()
    assert len(client.listings) == 1
    clock.advance(300)
    worker._loop_once()
    assert state.get(digest).state == "unresolved"
    assert path.read_bytes() == b"page"
    client.remote_files = [dict(item, sha256=digest)]
    clock.advance(300)
    worker._loop_once()
    assert state.get(digest).state == "uploaded"
    assert client.listings == [config.synology_destination] * 3
    assert client.upload_calls == [path.name]
    state.close()


def test_retry_does_not_cross_accounts(make_config):
    config = make_config()
    path = config.incoming_dir / "page.pdf"
    path.write_bytes(b"page")
    client = FakeSynologyClient(always_fail=UploadRejected("session expired"))
    worker, state, clock = _build_worker(config, client)
    worker._handle_new_stable_file(path)
    state.close()
    clock.advance(10)
    worker, state, _ = _build_worker(make_config(synology_username="another"), client, clock)
    worker._loop_once()
    clock.advance(300)
    worker._loop_once()
    assert state.get(_sha(b"page")).state == "unresolved"
    assert client.upload_calls == [path.name]
    assert client.listings == []
    state.close()


def test_reused_path_during_upload_keeps_replacement(make_config):
    config = make_config()
    path = config.incoming_dir / "page.pdf"
    path.write_bytes(b"first")

    class ReusingClient(FakeSynologyClient):
        def upload_file(self, fileobj, filename, dest_folder_path, conflict_action):
            assert fileobj.read() == b"first"
            path.write_bytes(b"other")
            return {"name": filename, "file_id": "first-id"}

    worker, state, _ = _build_worker(config, ReusingClient())
    worker._handle_new_stable_file(path)
    assert state.get(_sha(b"first")).state == "uploaded"
    assert path.read_bytes() == b"other"
    state.close()


def test_local_open_failure_retries_without_checking_drive(make_config, monkeypatch):
    config = make_config()
    path = config.incoming_dir / "page.pdf"
    path.write_bytes(b"page")
    digest = _sha(b"page")
    client = FakeSynologyClient()
    worker, state, clock = _build_worker(config, client)
    original_open = type(path).open
    reads = 0

    def temporary_failure(target, *args, **kwargs):
        nonlocal reads
        if target == path:
            reads += 1
            if reads in (2, 3):  # upload open, then the first retry's hash read
                raise PermissionError("temporarily locked")
        return original_open(target, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(type(path), "open", temporary_failure)
        worker._handle_new_stable_file(path)
        row = state.get(digest)
        assert row.state == "pending"
        assert row.next_retry_at == clock.now + 5
        clock.advance(5)
        worker._attempt_upload_for_record(row)
        retry = state.get(digest)
        assert retry.state == "pending"
        assert retry.next_retry_at > clock.now
        assert retry.upload_name == row.upload_name

    assert path.read_bytes() == b"page"
    assert client.listings == []
    assert client.upload_calls == []
    clock.advance(retry.next_retry_at - clock.now)
    worker._loop_once()
    worker._loop_once()
    assert client.upload_calls == [path.name]
    assert client.listings == []
    assert state.get(digest).state == "uploaded"
    assert not path.exists()
    state.close()


def test_unreadable_retry_advances_backoff_across_restart(make_config, caplog):
    config = make_config()
    path = config.incoming_dir / "locked.pdf"
    path.write_bytes(b"locked")
    digest = _sha(b"locked")
    client = FakeSynologyClient(upload_outcomes=[UploadRejected("session expired")])
    worker, state, clock = _build_worker(config, client)
    worker._handle_new_stable_file(path)
    path.unlink()
    for index, delay in enumerate([5, 15, 30, 60, 300, 300, 300]):
        if index == 3:
            state.close()
            worker, state, _ = _build_worker(config, client, clock)
            worker.startup()
        record = state.get(digest)
        assert record.next_retry_at == clock.now + delay
        assert record.attempts == 1
        clock.advance(delay)
        worker._loop_once()

    assert caplog.text.count("permanent upload failure") == 1
    assert "upload still failing" in caplog.text
    assert client.upload_calls == [path.name]
    path.write_bytes(b"locked")
    clock.advance(300)
    worker._loop_once()
    assert state.get(digest).state == "uploaded"
    assert state.get(digest).attempts == 2
    assert state.get(digest).retry_failures == 0
    state.close()


@pytest.mark.parametrize("mode", ["upload", "duplicate", "retention", "retry"])
def test_public_name_reused_just_before_unlink(make_config, monkeypatch, mode):
    config = make_config(delete_after_upload=mode != "retention", local_retention_hours=1)
    path = config.incoming_dir / "page.pdf"
    path.write_bytes(b"first")
    outcomes = [UploadRejected("session expired")] if mode == "retry" else []
    client = FakeSynologyClient(upload_outcomes=outcomes)
    worker, state, clock = _build_worker(config, client)
    if mode != "upload":
        worker._handle_new_stable_file(path)
    if mode == "duplicate":
        path.write_bytes(b"first")
    unlink = type(path).unlink

    def replace_before_unlink(target):
        path.write_bytes(b"other")
        unlink(target)

    monkeypatch.setattr(type(path), "unlink", replace_before_unlink)
    if mode in {"retry", "retention"}:
        clock.advance(3601)
        worker._loop_once()
    else:
        worker._handle_new_stable_file(path)
    assert path.read_bytes() == b"other"
    assert list(config.incoming_dir.iterdir()) == [path]
    state.close()


def test_startup_recovers_cleanup_without_overwriting_new_scan(make_config):
    config = make_config()
    inbox = config.incoming_dir
    token = "a" * 32
    folder = inbox / f".cleanup-{token}"
    folder.mkdir()
    (folder / "scan.pdf").write_bytes(b"old")
    (inbox / "scan.pdf").write_bytes(b"new")
    (folder / "other.pdf").write_bytes(b"other")
    (folder / "linked.pdf").write_bytes(b"linked")
    (inbox / "linked.pdf").hardlink_to(folder / "linked.pdf")
    worker, state, _ = _build_worker(config, FakeSynologyClient())
    worker.startup()
    assert (inbox / "scan.pdf").read_bytes() == b"new"
    assert (inbox / f"recovered-{token}.pdf").read_bytes() == b"old"
    assert (inbox / "other.pdf").read_bytes() == b"other"
    assert (inbox / "linked.pdf").read_bytes() == b"linked"
    assert not folder.exists()
    state.close()


def test_cleanup_recovery_collision_keeps_all_copies(make_config, caplog):
    config = make_config()
    inbox = config.incoming_dir
    token = "b" * 32
    folder = inbox / f".cleanup-{token}"
    folder.mkdir()
    (folder / "scan.pdf").write_bytes(b"old")
    (inbox / "scan.pdf").write_bytes(b"new")
    fallback = inbox / f"recovered-{token}.pdf"
    fallback.write_bytes(b"another")
    worker, state, _ = _build_worker(config, FakeSynologyClient())
    worker.startup()
    assert "could not restore interrupted cleanup" in caplog.text
    assert (folder / "scan.pdf").read_bytes() == b"old"
    assert (inbox / "scan.pdf").read_bytes() == b"new"
    assert fallback.read_bytes() == b"another"
    state.close()


def test_cleanup_recovery_unavailable_inbox(make_config, caplog):
    config = make_config()
    config.incoming_dir.rmdir()
    worker, state, _ = _build_worker(config, FakeSynologyClient())
    worker.startup()
    assert "inbox unavailable during cleanup recovery" in caplog.text
    state.close()


def test_worker_closes_client_and_limits_diagnostics(make_config, caplog):
    class FailingClient(FakeSynologyClient):
        closed = False

        def login(self):
            raise SynologyAPIError("private-marker")

        def list_team_folders(self):
            raise SynologyAPIError("private-marker")

        def close(self):
            self.closed = True

    config = make_config()
    client = FailingClient(always_fail=UploadRejected("private-marker"))
    worker, state, _ = _build_worker(config, client)
    path = config.incoming_dir / "sample.pdf"
    path.write_bytes(b"sample")
    worker._sleep = lambda seconds: worker.request_stop()
    worker.run_forever()
    assert client.closed
    assert "private-marker" not in config.heartbeat_path.read_text()
    worker._handle_new_stable_file(path)
    worker._write_heartbeat()
    assert "private-marker" not in state.get(_sha(b"sample")).last_error
    assert "private-marker" not in config.heartbeat_path.read_text()
    assert "private-marker" not in caplog.text
    state.close()
