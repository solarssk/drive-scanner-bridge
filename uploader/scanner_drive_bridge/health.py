"""Local checks for the packaged worker. Never contact Drive or echo stored errors."""

import json
import math
import os
import time
from pathlib import Path
from tempfile import TemporaryFile

from .config import Config
from .smb1_server.inbox import MAX_INBOX_BYTES, inbox_bytes

_MOUNTINFO = Path("/proc/self/mountinfo")
_VOLUME_ROOTS = {Path("/incoming"), Path("/data")}


def _mounted(path: Path) -> bool:
    # Docker bind mounts can share a device number with the parent.
    if path not in _VOLUME_ROOTS:
        return True
    with _MOUNTINFO.open(encoding="utf-8", errors="replace") as mounts:
        for line in mounts:
            fields = line.split()
            if len(fields) >= 5 and fields[4] == str(path):
                return True
    return False


def _storage(path: Path, label: str) -> str | None:
    try:
        if not path.is_dir() or not _mounted(path):
            return f"{label} volume missing"
        with TemporaryFile(dir=path, prefix=".health-") as probe:
            probe.write(b"1")
            probe.flush()
            os.fsync(probe.fileno())
    except OSError:
        return f"{label} write failed"
    return None


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError
    if not math.isfinite(value) or value < 0:
        raise ValueError
    return value


_RECEIVER_ERRORS = {
    "listener_445": "scanner listener unavailable on TCP 445",
    "listener_139": "scanner listener unavailable on TCP 139",
    "stalled": "scanner accept loop stalled",
    "stopped": "scanner receiver stopped",
}


def _receiver(status: object, inbox: Path) -> str | None:
    if status is None:
        return None  # uploader-only deployments
    if not isinstance(status, str):
        return "invalid receiver status"
    if status != "ready":
        return _RECEIVER_ERRORS.get(status, "invalid receiver status")
    try:
        if inbox_bytes(inbox) >= MAX_INBOX_BYTES:
            return "scanner inbox full"
    except OSError:
        return "scanner inbox unreadable"
    return None


def _heartbeat(config: Config) -> str | None:
    try:
        payload = json.loads(config.heartbeat_path.read_text())
        if not isinstance(payload, dict):
            raise ValueError
        age = time.time() - _number(payload.get("last_loop_at"))
        backlog = payload.get("oldest_pending_age_seconds")
        pending_age = 0 if backlog is None else _number(backlog)
        unresolved = _number(payload.get("unresolved_count"))
    except (OSError, ValueError, OverflowError):
        return "heartbeat missing or invalid"
    if age < 0 or age > config.healthcheck_max_loop_age_seconds:
        return "worker heartbeat stale or clock incorrect"
    if unresolved:
        return "unverified Drive delivery"
    if pending_age > config.healthcheck_max_backlog_age_seconds:
        return "upload backlog too old"
    return _receiver(payload.get("receiver_status"), config.incoming_dir)


def failure_reason(config: Config) -> str | None:
    return (
        _storage(config.incoming_dir, "inbox")
        or _storage(config.state_db_path.parent, "state")
        or _heartbeat(config)
    )
