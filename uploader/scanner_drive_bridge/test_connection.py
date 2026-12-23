"""Non-destructive connectivity check against a real Synology Drive instance.

Run with:

    docker compose exec drive-uploader python -m scanner_drive_bridge.test_connection

By default this only performs read-only calls (login, list team folders,
list the destination folder). Set SCANNER_BRIDGE_TEST_UPLOAD=true to also
upload a tiny, uniquely-named test file and then delete it again.
"""
from __future__ import annotations

import os
import sys
from contextlib import closing
from io import BytesIO
from uuid import uuid4

from .config import Config, ConfigError
from .synology import SynologyAPIError, SynologyDriveClient


def _probe(client: SynologyDriveClient, destination: str) -> None:
    name = f"scanner-drive-bridge-test-{uuid4().hex}.txt"
    result = client.upload_file(
        BytesIO(b"scanner-drive-bridge connectivity test\n"),
        filename=name,
        dest_folder_path=destination,
        conflict_action="autorename",
    )
    file_id = result.get("file_id")
    if result.get("name") != name or not isinstance(file_id, str) or result.get("conflict"):
        raise SynologyAPIError("test upload unconfirmed")
    client.delete_path(f"{destination.rstrip('/')}/{name}", expected_id=file_id)


def main() -> int:
    try:
        config = Config.from_env()
        client = SynologyDriveClient(
            host=config.synology_host,
            username=config.synology_username,
            password=config.synology_password,
            verify=config.synology_verify_tls,
            ca_file=config.synology_ca_file,
            otp_code=config.synology_otp_code,
            timeout=config.http_timeout_seconds,
        )
    except ConfigError:
        print("FAILED: invalid configuration")
        return 1

    try:
        with closing(client):
            client.login()
            client.list_team_folders()
            client.list_folder(config.synology_destination)
            print("Destination listing succeeded")
            if os.environ.get("SCANNER_BRIDGE_TEST_UPLOAD", "false").strip().lower() == "true":
                print("Checking upload and cleanup")
                _probe(client, config.synology_destination)
    except SynologyAPIError:
        print("FAILED: check the connection and inspect the test destination")
        return 1

    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
