"""Detect stable files, journal upload attempts and verify interrupted deliveries."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from contextlib import ExitStack, closing
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from .cleanup import recover_cleanup, remove_verified
from .config import Config
from .scanner import StabilityTracker
from .smb1_server import SMB1Server
from .smb1_server.inbox import recover_partials
from .smb1_server.multipart import publish_ready
from .state import FileRecord, StateStore, hash_file
from .synology import SynologyAPIError, SynologyDriveClient, UploadRejected

logger = logging.getLogger(__name__)


def _receipt(item: dict, name: str, digest: str, size: int) -> bool:
    """A direct receipt needs an ID. Any supplied content evidence must agree."""
    if not isinstance(item, dict) or item.get("name") != name or item.get("conflict"):
        return False
    file_id = item.get("file_id")
    if not isinstance(file_id, str) or not file_id.strip():
        return False
    return item.get("sha256", digest) == digest and item.get("size", size) == size


class Worker:
    def __init__(
        self,
        config: Config,
        client: SynologyDriveClient,
        state: StateStore,
        stability: StabilityTracker,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._config = config
        account = (config.synology_host.rstrip("/"), config.synology_username)
        self._account_key = hashlib.sha256(json.dumps(account).encode()).hexdigest()
        self._client = client
        self._state = state
        self._stability = stability
        self._clock = clock
        self._sleep = sleep
        self._stop = False

        self.last_auth_success_at: Optional[float] = None
        self.last_upload_at: Optional[float] = None
        self.last_error: Optional[str] = None

    def request_stop(self) -> None:
        self._stop = True

    # -- startup -----------------------------------------------------------

    def startup(self) -> None:
        logger.info("starting scanner-drive-bridge worker")
        try:
            self._client.login()
            self.last_auth_success_at = self._clock()
            logger.info("authenticated to Synology Drive")
        except Exception:
            self.last_error = "initial authentication failed"
            logger.warning("initial authentication failed, will retry")
        try:
            recover_cleanup(self._config.incoming_dir)
        except OSError:
            logger.warning("inbox unavailable during cleanup recovery")
        self._verify_destination()
        self._reconcile_in_flight()
        logger.info("startup complete, entering polling loop")

    def _verify_destination(self) -> None:
        try:
            folders = self._client.list_team_folders()
        except Exception:
            logger.warning("could not verify destination team folder at startup")
            return
        destination = self._config.synology_destination.rstrip("/")
        # TeamFolders lists roots, not nested folders. Check the actual path
        # for subfolders and non-Team-Folder destinations.
        parts = destination.split("/")
        if len(parts) != 3 or parts[1] != "team-folders":
            try:
                self._client.list_folder(destination)
            except Exception:
                logger.warning("could not verify destination folder at startup")
            else:
                logger.info("destination folder verified")
            return
        name = parts[-1]
        if any(folder.get("name") == name for folder in folders):
            logger.info("destination team folder '%s' verified", name)
        else:
            logger.warning(
                "destination team folder '%s' was not found in SYNO.SynologyDrive.TeamFolders "
                "listing; uploads will fail until this is corrected",
                name,
            )

    def _reconcile_in_flight(self) -> None:
        for record in self._state.in_flight_uploading(self._clock()):
            self._verify_delivery(record)

    def _verify_delivery(self, record: FileRecord) -> None:
        match = self._find_delivery(record)
        if match is None:
            self._defer(record)
            return
        self._state.mark_uploaded(record.sha256, match["name"], match["file_id"], self._clock())
        self.last_upload_at = self._clock()
        self._stability.forget(self._config.incoming_dir / record.original_name)

    def _defer(self, record: FileRecord) -> None:
        self.last_error = "delivery unverified"
        logger.warning("delivery unverified, keeping local file=%s", record.original_name)
        self._state.defer_verification(record.sha256, self._clock(), self._config.retry_backoff_seconds[-1])

    def _find_delivery(self, record: FileRecord) -> dict | None:
        if not record.destination or not record.upload_name or record.account_key != self._account_key:
            return None
        try:
            items = self._client.list_folder(record.destination)
        except (OSError, SynologyAPIError):
            return None
        return next((
            item for item in items
            if _receipt(item, record.upload_name, record.sha256, record.size)
            and item.get("sha256") == record.sha256
        ), None)

    # -- main loop -----------------------------------------------------------

    def run_forever(self, receiver: SMB1Server | None = None) -> None:
        with closing(self._client), ExitStack() as resources:
            if receiver is not None:
                recover_partials(self._config.incoming_dir)
                receiver.start()
                resources.callback(receiver.stop)
                logger.info("Scanner receiver listening")
            self.startup()
            while not self._stop:
                self._loop_once()
                self._write_heartbeat(receiver.status() if receiver is not None else None)
                if not self._stop:
                    self._sleep(self._config.scan_interval_seconds)
            self._write_heartbeat("stopped" if receiver is not None else None)
            logger.info("worker stopped cleanly")

    def _loop_once(self) -> None:
        try:
            if self._config.multipart_pdf:
                publish_ready(self._config.incoming_dir)
            stable_paths = self._stability.poll(self._config.incoming_dir)
        except Exception:  # noqa: BLE001
            logger.exception("unexpected error while polling incoming directory")
            return

        for path in stable_paths:
            try:
                self._handle_new_stable_file(path)
            except Exception:  # noqa: BLE001
                logger.exception("unexpected error handling file %s, skipping this cycle", path.name)

        try:
            self._reconcile_in_flight()
            due = self._state.due_pending(self._clock())
        except Exception:  # noqa: BLE001
            logger.exception("unexpected error reading due uploads")
            return

        for record in due:
            try:
                self._attempt_upload_for_record(record)
            except Exception:  # noqa: BLE001
                logger.exception("unexpected error uploading %s, will retry next cycle", record.original_name)

        if not self._config.delete_after_upload and self._config.local_retention_hours is not None:
            self._cleanup_expired_local_copies()

    def _cleanup_expired_local_copies(self) -> None:
        retention_hours = self._config.local_retention_hours
        if retention_hours is None:
            return
        cutoff = self._clock() - retention_hours * 3600
        try:
            expired = self._state.uploaded_before(cutoff)
        except Exception:  # noqa: BLE001
            logger.exception("unexpected error checking local retention cleanup")
            return
        for record in expired:
            try:
                self._expire_record(record, retention_hours)
            except Exception:  # noqa: BLE001
                logger.exception(
                    "unexpected error in retention cleanup for file=%s, will retry next cycle",
                    record.original_name,
                )

    def _expire_record(self, record: FileRecord, retention_hours: float) -> None:
        incoming = self._config.incoming_dir
        if not incoming.is_dir():
            # The volume is missing or unmounted for now: a path that "does not
            # exist" says nothing about the file, so keep every record.
            return
        path = incoming / record.original_name
        if not path.exists():
            # Nothing left on disk (removed by an older version's cleanup, or
            # by hand). The expired record would only make identical content
            # scanned later look like a duplicate that is removed on arrival.
            self._forget(record)
            return
        try:
            digest, _size = hash_file(path)
        except OSError:
            return
        if digest != record.sha256:
            # The scanner reuses filenames across genuinely different
            # scans (see state.py). This name now belongs to a newer,
            # not-yet-uploaded file: the expired record no longer
            # describes what is on disk, so discard the record but never
            # touch the file itself.
            logger.warning(
                "retention cleanup skipped file=%s: current content no longer matches "
                "the uploaded record it was kept for (name reused by a newer scan), "
                "discarding the stale record instead of touching the file",
                record.original_name,
            )
            self._forget(record)
            return
        if not self._safe_remove(path, record.sha256):
            return  # still on disk: keep the record so cleanup retries next cycle
        # The local copy is gone, so the record has nothing left to protect.
        # Keeping it would make a later scan of identical content (e.g.
        # re-scanning a page deleted from Drive) match this stale record and
        # be removed on arrival, before it was ever uploaded.
        self._forget(record)
        logger.info(
            "removed local copy past retention window (%.1fh) file=%s",
            retention_hours, record.original_name,
        )

    def _forget(self, record: FileRecord) -> None:
        """Drop an expired record, unless a byte-identical file under another
        name is still kept in the inbox: its deduplication state must outlive
        the first name, or it would be uploaded again after a restart."""
        if self._has_other_local_copy(record):
            return
        self._state.delete(record.sha256)

    def _has_other_local_copy(self, record: FileRecord) -> bool:
        try:
            for entry in self._config.incoming_dir.iterdir():
                if entry.name == record.original_name or not entry.is_file():
                    continue
                if entry.stat().st_size != record.size:
                    continue
                if hash_file(entry)[0] == record.sha256:
                    return True
        except OSError:
            return True  # cannot tell: keeping a record is the safe side
        return False

    # -- per-file handling ---------------------------------------------------

    def _handle_new_stable_file(self, path: Path) -> None:
        try:
            digest, size = hash_file(path)
        except OSError as exc:
            logger.warning(
                "could not read file for hashing, will retry next cycle file=%s error=%s", path.name, exc
            )
            self._stability.forget(path)
            return

        now = self._clock()
        record = self._state.upsert_pending(digest, path.name, size, now)

        if record.state == "uploaded":
            if self._config.delete_after_upload:
                logger.info(
                    "duplicate content detected file=%s matches previously uploaded file=%s, "
                    "removing local duplicate without re-upload",
                    path.name, record.uploaded_name,
                )
                self._safe_remove(path, record.sha256)
            else:
                logger.info(
                    "duplicate content detected file=%s matches previously uploaded file=%s, "
                    "leaving it in place (DELETE_AFTER_UPLOAD=false) without re-upload",
                    path.name, record.uploaded_name,
                )
            return

        if record.state in {"uploading", "unresolved"}:
            logger.warning("file %s awaiting delivery verification", path.name)
            return

        if record.attempts == 0 and record.retry_failures == 0:
            self._attempt_upload(path, record)

    def _attempt_upload_for_record(self, record: FileRecord) -> None:
        path = self._config.incoming_dir / record.original_name
        try:
            digest, _size = hash_file(path)
        except OSError as exc:
            self._handle_upload_failure(record, exc)
            return

        if digest != record.sha256:
            logger.warning(
                "file content changed since it was queued, abandoning stale record file=%s "
                "(will be re-detected as a new file)",
                record.original_name,
            )
            self._state.delete(record.sha256)
            self._stability.forget(path)
            return

        self._attempt_upload(path, record)

    def _upload_filename(self, original_name: str) -> str:
        """Name sent to Synology Drive. Never affects the local /incoming
        filename (the scanner may depend on that staying exactly as it
        wrote it -- see delete_after_upload)."""
        if not self._config.timestamp_upload_filename:
            return original_name
        date_str = datetime.fromtimestamp(self._clock()).strftime("%Y-%m-%d")
        return f"{date_str}_{original_name}"

    def _attempt_upload(self, path: Path, record: FileRecord) -> None:
        now = self._clock()
        if record.account_key and record.account_key != self._account_key:
            self._defer(record)
            return
        upload_filename = record.upload_name or self._upload_filename(path.name)
        destination = record.destination or self._config.synology_destination
        self._state.mark_uploading(record.sha256, now, destination, upload_filename, self._account_key)
        logger.info("uploading %s to %s", upload_filename, destination)
        try:
            source = path.open("rb")
        except OSError as exc:
            self._handle_upload_failure(record, exc)
            return

        # Only failures after entering the client can mean a lost receipt.
        try:
            with source as fh:
                result = self._client.upload_file(
                    fh,
                    filename=upload_filename,
                    dest_folder_path=destination,
                    conflict_action=self._config.conflict_action,
                )
            self.last_auth_success_at = self._clock()
        except UploadRejected as exc:
            self._handle_upload_failure(record, exc)
            return
        except (SynologyAPIError, OSError):
            self._reconcile_in_flight()
            return

        if not _receipt(result, upload_filename, record.sha256, record.size):
            self._reconcile_in_flight()
            return
        uploaded_name = result["name"]
        uploaded_file_id = result.get("file_id")
        self._state.mark_uploaded(record.sha256, uploaded_name, uploaded_file_id, self._clock())
        self.last_upload_at = self._clock()
        logger.info("upload successful file=%s", path.name)
        if self._config.delete_after_upload:
            if self._safe_remove(path, record.sha256):
                logger.info("removed local file %s", path.name)
        else:
            logger.info("kept local file %s (DELETE_AFTER_UPLOAD=false)", path.name)

    def _handle_upload_failure(self, record: FileRecord, exc: Exception) -> None:
        failure_count = record.retry_failures + 1
        backoff = self._config.retry_backoff_seconds
        delay = backoff[min(failure_count - 1, len(backoff) - 1)]
        self.last_error = "upload rejected" if isinstance(exc, UploadRejected) else "local file unavailable"

        if failure_count == len(backoff) + 1:
            logger.error(
                "permanent upload failure file=%s after %d failures, will keep retrying every %ss error=%s",
                record.original_name, failure_count, delay, self.last_error,
            )
        elif failure_count > len(backoff) + 1:
            logger.error(
                "upload still failing file=%s attempt=%d retry_in=%ss error=%s",
                record.original_name, failure_count, delay, self.last_error,
            )
        else:
            logger.warning(
                "upload failed attempt=%d retry_in=%ss file=%s error=%s",
                failure_count, delay, record.original_name, self.last_error,
            )
        self._state.schedule_retry(record.sha256, delay, self.last_error, self._clock())

    def _safe_remove(self, path: Path, expected_digest: str) -> bool:
        try:
            if not remove_verified(path, expected_digest):
                self._stability.forget(path)
                return False
        except OSError as exc:
            logger.warning(
                "could not remove local file after upload (will not be re-uploaded) file=%s error=%s",
                path.name, exc,
            )
            return False
        return True

    # -- observability ---------------------------------------------------

    def _write_heartbeat(self, receiver_status: str | None = None) -> None:
        counts = self._state.counts(self._clock())
        payload = {
            "last_loop_at": self._clock(),
            "receiver_status": receiver_status,
            "last_auth_success_at": self.last_auth_success_at,
            "last_upload_at": self.last_upload_at,
            "last_error": self.last_error,
            "pending_count": counts["pending"],
            "failed_count": counts["failed"],
            "unresolved_count": counts["unresolved"],
            "uploading_count": counts["uploading"],
            "uploaded_count": counts["uploaded"],
            "oldest_pending_age_seconds": counts["oldest_pending_age_seconds"],
        }
        try:
            tmp_path = self._config.heartbeat_path.with_suffix(".tmp")
            tmp_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path.write_text(json.dumps(payload))
            tmp_path.replace(self._config.heartbeat_path)
        except OSError as exc:
            logger.warning("could not write heartbeat file: %s", exc)
