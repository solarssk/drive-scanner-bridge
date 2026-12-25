"""Minimal direct client for the Synology Drive API.

We intentionally do not depend on the `synology-drive-api` PyPI package:
as of this writing it has had no commits since December 2023, it silently
forces `verify=False` for any HTTPS host addressed by an IP literal (which
is exactly how this NAS is reached), and it pulls in an unrelated hard
dependency on Selenium for a spreadsheet-conversion feature this service
never uses. This module re-implements only the handful of calls the bridge
needs, directly on top of `requests`, with TLS verification always
mandatory and API versions discovered from the NAS itself (via
SYNO.API.Info) instead of hardcoded -- which also hedges against
version-mismatch errors like the wrapper's open, unresolved "error_code
103 at login" issue.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, BinaryIO, Optional

import requests

from .config import validate_transport

logger = logging.getLogger(__name__)

_AUTH_SESSION_NAME = "SynologyDrive"
_AUTH_ERROR_CODES = {105, 106, 107, 119}
_READ_RETRY_CODES = _AUTH_ERROR_CODES | {1002}  # Files v11 returns 1002 after logout.

_API_AUTH = "SYNO.API.Auth"
_API_FILES = "SYNO.SynologyDrive.Files"
_API_TEAM_FOLDERS = "SYNO.SynologyDrive.TeamFolders"
_CGI_ENTRY = "entry.cgi"

_DEFAULT_API_VERSIONS = {
    _API_AUTH: 6,
    _API_FILES: 2,
    _API_TEAM_FOLDERS: 1,
}


class SynologyAPIError(Exception):
    def __init__(self, message: str, code: Optional[int] = None):
        super().__init__(message)
        self.code = code


class UploadRejected(SynologyAPIError):
    """Authentication failed before Drive could accept the upload."""


def _session_rejected(code: int, method: str) -> bool:
    """Treat ambiguous Files v11 errors as session failures only for reads."""
    return code in (_READ_RETRY_CODES if method == "list" else _AUTH_ERROR_CODES)


def _extract_items(data: Any) -> list[dict]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("items", "list", "folders", "files"):
            value = data.get(key)
            if isinstance(value, list):
                return value
    raise SynologyAPIError("invalid folder listing")


class TransportError(SynologyAPIError):
    """The configured endpoint cannot be used for this connection."""


class SynologyDriveClient:
    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        *,
        verify: bool = True,
        ca_file: Optional[str] = None,
        otp_code: Optional[str] = None,
        timeout: float = 30.0,
        session: Optional[Any] = None,
    ) -> None:
        validate_transport(host, verify, ca_file)
        self._host = host.rstrip("/")
        self._username = username
        self._password = password
        self._otp_code = otp_code
        self._timeout = timeout
        self._session = session if session is not None else requests.Session()
        self._sid: Optional[str] = None
        self._api_versions: dict[str, int] = {}

        self._verify = ca_file or verify

    @property
    def authenticated(self) -> bool:
        return self._sid is not None

    def _version_for(self, api: str) -> int:
        return self._api_versions.get(api, _DEFAULT_API_VERSIONS[api])

    def _call(
        self,
        http_method: str,
        cgi: str,
        api: str,
        version: int,
        method: str,
        *,
        params: Optional[dict] = None,
        data: Optional[dict] = None,
        files: Optional[dict] = None,
        auth_required: bool = True,
    ) -> Any:
        if auth_required and self._sid is None:
            self.login()

        query: dict = {"api": api, "version": version, "method": method}
        if params:
            query.update(params)
        # Drive Files v11 can reject multipart _sid fields (1002). The session
        # carries DSM's login cookie to the same verified origin for uploads.
        if self._sid is not None and not files and (auth_required or method == "logout"):
            data = {**(data or {}), "_sid": self._sid}

        url = f"{self._host}/webapi/{cgi}"
        try:
            if http_method == "GET":
                resp = self._session.get(
                    url, params=query, timeout=self._timeout, verify=self._verify, allow_redirects=False,
                )
            else:
                resp = self._session.post(
                    url, params=query, data=data, files=files, timeout=self._timeout, verify=self._verify,
                    allow_redirects=False,
                )
        except requests.exceptions.SSLError:
            raise TransportError("TLS handshake failed") from None
        except requests.RequestException:
            raise SynologyAPIError(f"network error calling {api}.{method}") from None

        if 300 <= resp.status_code < 400:
            raise TransportError("configure the final HTTPS endpoint directly")
        try:
            resp.raise_for_status()
        except requests.HTTPError:
            raise SynologyAPIError(f"HTTP {resp.status_code} calling {api}.{method}") from None

        try:
            payload = resp.json()
        except ValueError:
            raise SynologyAPIError(f"non-JSON response calling {api}.{method}") from None

        return self._response_data(payload, api, method)

    def _response_data(self, payload: Any, api: str, method: str) -> Any:
        if not isinstance(payload, dict) or not isinstance(payload.get("success"), bool):
            raise SynologyAPIError("invalid response envelope")
        if not payload["success"]:
            error = payload.get("error") or {}
            code = error.get("code") if isinstance(error, dict) else None
            if not isinstance(code, int):
                raise SynologyAPIError("invalid error response")
            if _session_rejected(code, method):
                self._clear_session()
                if method == "upload":
                    raise UploadRejected("upload authentication rejected", code=code)
            raise SynologyAPIError(f"{api}.{method} failed", code=code)

        if payload.get("error"):
            raise SynologyAPIError("contradictory response envelope")
        return payload.get("data")

    def discover_api_versions(self) -> None:
        try:
            data = self._call(
                "GET", "query.cgi", "SYNO.API.Info", 1, "query",
                params={"query": ",".join(_DEFAULT_API_VERSIONS)},
                auth_required=False,
            )
        except TransportError:
            raise
        except SynologyAPIError as exc:
            logger.warning("could not discover Synology API versions, using defaults: %s", exc)
            return
        if not isinstance(data, dict):
            return
        for api_name in _DEFAULT_API_VERSIONS:
            info = data.get(api_name)
            version = info.get("maxVersion") if isinstance(info, dict) else None
            if isinstance(version, int) and 0 < version < 1000:
                self._api_versions[api_name] = version
        logger.info("discovered Synology API versions: %s", self._api_versions)

    def login(self) -> None:
        if not self._api_versions:
            self.discover_api_versions()

        # Credentials go in the POST body, never the query string: the
        # query string ends up in `requests`/urllib3 connection-error
        # messages (and in DSM's own access logs) verbatim.
        secret_fields = {
            "account": self._username,
            "passwd": self._password,
            "session": _AUTH_SESSION_NAME,
            "format": "cookie",
        }
        if self._otp_code:
            secret_fields["otp_code"] = self._otp_code

        data = self._call(
            "POST", "auth.cgi", _API_AUTH, self._version_for(_API_AUTH), "login",
            data=secret_fields, auth_required=False,
        )
        if not isinstance(data, dict) or not isinstance(data.get("sid"), str) or not data["sid"].strip():
            raise SynologyAPIError("missing session ID")
        self._sid = data["sid"]
        logger.info("authenticated to Synology DSM")

    def _clear_session(self) -> None:
        self._sid = None
        self._session.cookies.clear()

    def close(self) -> None:
        try:
            self.logout()
        finally:
            self._session.close()

    def logout(self) -> None:
        if self._sid is None:
            return
        try:
            self._call(
                "POST", "auth.cgi", _API_AUTH, self._version_for(_API_AUTH), "logout",
                data={"session": _AUTH_SESSION_NAME}, auth_required=False,
            )
        except SynologyAPIError as exc:
            logger.warning("logout call failed, ignoring: %s", exc)
        finally:
            self._clear_session()

    def _list(self, api: str, fields: dict) -> list[dict]:
        if not self.authenticated:
            self.login()
        try:
            return self._list_once(api, fields)
        except SynologyAPIError as exc:
            if exc.code not in _READ_RETRY_CODES:
                raise
        self.login()
        return self._list_once(api, fields)

    def _list_once(self, api: str, fields: dict) -> list[dict]:
        data = self._call("POST", _CGI_ENTRY, api, self._version_for(api), "list", data=fields)
        items = _extract_items(data)
        if any(not isinstance(item, dict) for item in items):
            raise SynologyAPIError("invalid folder entry")
        return items

    def list_team_folders(self) -> list[dict]:
        return self._list(_API_TEAM_FOLDERS, {})

    def list_folder(self, path: str) -> list[dict]:
        return self._list(_API_FILES, {"path": path, "offset": 0, "limit": 1000})

    def upload_file(
        self,
        fileobj: BinaryIO,
        filename: str,
        dest_folder_path: str,
        conflict_action: str = "autorename",
    ) -> dict:
        # Confirmed against a real DSM 7.4.1 / Drive Server 4.0.3 (API
        # version 11): `upload` wants the full destination file path in
        # `path` (folder + filename, not just the folder) plus a `type`
        # discriminator -- not `dest_folder_path` alone, which is what the
        # reference library's older API version used and which this
        # version rejects with error code 120 ("path": "required"), then
        # 114 ("path and type are both required") once `path` alone was
        # supplied as just the folder.
        if not self.authenticated:
            try:
                self.login()
            except SynologyAPIError as exc:
                raise UploadRejected("login failed before upload") from exc
        full_path = f"{dest_folder_path.rstrip('/')}/{filename}"
        data = self._call(
            "POST", _CGI_ENTRY, _API_FILES,
            self._version_for(_API_FILES), "upload",
            data={"path": full_path, "type": "file", "conflict_action": conflict_action},
            files={"file": (filename, fileobj)},
        )
        return data if isinstance(data, dict) else {}

    def delete_path(self, path: str, *, expected_id: str) -> None:
        parent, _, name = path.rpartition("/")
        parent = parent or "/"
        items = self.list_folder(parent)
        matches = [item for item in items if item.get("name") == name]
        if len(matches) != 1 or not expected_id.strip() or matches[0].get("file_id") != expected_id:
            raise SynologyAPIError("could not verify test file identity")
        revision = matches[0].get("revisions")
        if type(revision) is not int or revision < 0:
            raise SynologyAPIError("missing test file revision")
        result = self._call(
            "POST", _CGI_ENTRY, _API_FILES,
            self._version_for(_API_FILES), "delete",
            data={"files": json.dumps(["id:" + expected_id]), "revisions": revision, "permanent": "false"},
        )
        # Drive Files v11 acknowledges a queued task even when deletion fails.
        # Require a finished task and a fresh listing before claiming cleanup.
        task_id = result.get("async_task_id") if isinstance(result, dict) else None
        if not isinstance(task_id, str) or not task_id.strip():
            raise SynologyAPIError("test cleanup task unconfirmed")
        self._confirm_cleanup(task_id)
        if any(item.get("name") == name or item.get("file_id") == expected_id
               for item in self.list_folder(parent)):
            raise SynologyAPIError("test file still present after cleanup")

    def _confirm_cleanup(self, task_id: str) -> None:
        for attempt in range(10):
            if attempt:
                time.sleep(1)
            task = self._call(
                "POST", _CGI_ENTRY, "SYNO.SynologyDrive.Tasks", 1, "get", data={"task_id": task_id},
            )
            if not isinstance(task, dict):
                raise SynologyAPIError("invalid test cleanup task")
            if task.get("status") == "finished":
                result = task.get("result")
                if not isinstance(result, dict) or "errors" not in result or result["errors"]:
                    raise SynologyAPIError("test cleanup failed")
                return
            if task.get("status") not in ("running", "waiting", "pending"):
                raise SynologyAPIError("test cleanup task failed")
        raise SynologyAPIError("test cleanup task timed out")
