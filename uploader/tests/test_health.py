import json
from pathlib import Path

import pytest

from scanner_drive_bridge import health
from scanner_drive_bridge.main import run_healthcheck


@pytest.fixture
def ready(make_config, monkeypatch):
    config = make_config()
    monkeypatch.setattr(health.time, "time", lambda: 1000)
    heartbeat(config)
    return config


def heartbeat(config, **fields):
    payload = {"last_loop_at": 1000, "oldest_pending_age_seconds": None, "unresolved_count": 0}
    config.heartbeat_path.write_text(json.dumps({**payload, **fields}))


@pytest.mark.parametrize(("fields", "reason"), [
    ({"last_loop_at": 879}, "heartbeat stale"),
    ({"last_loop_at": 1001}, "clock incorrect"),
    ({"oldest_pending_age_seconds": 21601}, "backlog too old"),
    ({"unresolved_count": 1}, "unverified Drive delivery"),
    ({"unresolved_count": True}, "invalid"),
    ({"last_loop_at": float("nan")}, "invalid"),
    ({"oldest_pending_age_seconds": -1}, "invalid"),
    ({"last_loop_at": 10**400}, "invalid"),
])
def test_failure_clears_on_current_heartbeat(ready, fields, reason, capsys):
    heartbeat(ready, last_error="private-marker", **fields)
    assert run_healthcheck(ready) == 1
    output = capsys.readouterr().out
    assert reason in output
    assert "private-marker" not in output
    heartbeat(ready, last_upload_at=None)
    assert run_healthcheck(ready) == 0
    assert not list(ready.incoming_dir.iterdir())


def test_missing_or_corrupt_heartbeat(ready):
    ready.heartbeat_path.unlink()
    assert run_healthcheck(ready) == 1
    for data in ("[]", "{", "{}"):
        ready.heartbeat_path.write_text(data)
        assert run_healthcheck(ready) == 1


def test_configuration_errors_are_private(monkeypatch, capsys):
    monkeypatch.setenv("SYNOLOGY_HOST", "http://private-marker")
    monkeypatch.setenv("SYNOLOGY_USERNAME", "sample")
    monkeypatch.setenv("SYNOLOGY_PASSWORD", "sample")
    assert run_healthcheck() == 1
    assert capsys.readouterr().out.strip() == "UNHEALTHY: invalid configuration"


def test_inbox_missing_and_restored(ready):
    ready.incoming_dir.rmdir()
    assert health.failure_reason(ready) == "inbox volume missing"
    ready.incoming_dir.mkdir()
    assert health.failure_reason(ready) is None


@pytest.mark.parametrize("volume", ["inbox", "state"])
def test_failed_write_and_recovery(ready, monkeypatch, volume):
    sync = health.os.fsync
    calls = []

    def fail(fd):
        calls.append(fd)
        if volume == "inbox" or len(calls) == 2:
            raise OSError("private-marker")
        sync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(health.os, "fsync", fail)
        assert health.failure_reason(ready) == f"{volume} write failed"
    assert health.failure_reason(ready) is None


def test_mount_check_requires_exact_container_target(tmp_path, monkeypatch):
    table = tmp_path / "mountinfo"
    monkeypatch.setattr(health, "_MOUNTINFO", table)
    table.write_text("invalid\n12 14 0:44 / /incoming-old rw - ext4 /dev/example rw\n")
    assert not health._mounted(Path("/incoming"))
    table.write_text("12 14 0:44 / /data rw - ext4 /dev/example rw\n")
    assert health._mounted(Path("/data"))


@pytest.mark.parametrize(("status", "reason"), [
    ("stalled", "accept loop stalled"),
    ("stopped", "receiver stopped"),
    ("listener_139", "TCP 139"),
    ("listener_445", "TCP 445"),
    ("private-marker", "invalid receiver status"),
    ([], "invalid receiver status"),
])
def test_receiver_health_and_recovery(ready, status, reason, capsys):
    heartbeat(ready, receiver_status=status)
    assert run_healthcheck(ready) == 1
    output = capsys.readouterr().out
    assert reason in output
    assert "private-marker" not in output
    heartbeat(ready, receiver_status="ready")
    assert run_healthcheck(ready) == 0


def test_inbox_limit_includes_reserved_bytes_only_for_receiver(ready, monkeypatch):
    monkeypatch.setattr(health, "MAX_INBOX_BYTES", 10)
    (ready.incoming_dir / "scan.pdf").write_bytes(b"123456")
    partial = ready.incoming_dir / ".smb-test.partial"
    partial.write_bytes(b"1234")
    assert run_healthcheck(ready) == 0
    heartbeat(ready, receiver_status="ready")
    assert health.failure_reason(ready) == "scanner inbox full"
    partial.unlink()
    assert run_healthcheck(ready) == 0


def test_cannot_measure_inbox(ready, monkeypatch):
    def unreadable(path):
        raise PermissionError("private-marker")

    heartbeat(ready, receiver_status="ready")
    monkeypatch.setattr(health, "inbox_bytes", unreadable)
    assert health.failure_reason(ready) == "scanner inbox unreadable"
