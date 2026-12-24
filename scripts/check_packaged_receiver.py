"""CI harness mounted only into an isolated container with disposable volumes."""

import json
import os
import socket
import sys
from contextlib import closing
from email import policy
from email.parser import BytesParser
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

from scanner_drive_bridge.config import Config
from scanner_drive_bridge.main import main, run_healthcheck
from scanner_drive_bridge.smb1_server.preflight import main as preflight
from scanner_drive_bridge.state import StateStore

expected = {f"scan-{port}.pdf": str(port).encode() + bytes(range(256)) * 769 for port in (445, 139)}
if sys.argv[2:] == ["--authenticated"]:
    expected.update({f"classic-{port}.pdf": f"classic-{port}".encode() + bytes(range(256)) * 769
                     for port in (445, 139)})
received = {}


def upload(request):
    header = f"Content-Type: {request.headers['Content-Type']}\r\n\r\n".encode()
    message = BytesParser(policy=policy.default).parsebytes(header + request.body)
    parts = {part.get_param("name", header="content-disposition"): part for part in message.iter_parts()}
    name = parts["file"].get_filename()
    assert name not in received
    assert parts["path"].get_payload(decode=True) == f"/disposable/{name}".encode()
    data = parts["file"].get_payload(decode=True)
    assert data == expected[name]
    assert (Path("/incoming") / name).read_bytes() == data
    received[name] = data
    print(name, len(data), "bytes verified in Drive request")
    if received == expected:
        print("All scans received", flush=True)
    return {"name": name, "file_id": f"id-{name}"}


def respond(request, **kwargs):
    method = parse_qs(urlsplit(request.url).query)["method"][0]
    replies = {"query": {}, "login": {"sid": "synthetic"}, "list": [{"name": "disposable"}], "logout": {}}
    data = upload(request) if method == "upload" else replies[method]
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps({"success": True, "data": data}).encode()
    return response


def check():
    assert (os.geteuid(), os.getegid()) == (1048, 100)
    config = Config.from_env()
    if sys.argv[2:] == ["--authenticated"]:
        result = main(["receiver"])
    else:
        # Only the legacy transport test injects a synthetic decision.
        result = main([], admit=lambda offer, packet: 29)
    assert result == 0
    assert received == expected
    with closing(StateStore(config.state_db_path)) as state:
        assert state.counts()["uploaded"] == len(expected)
    assert not list(config.incoming_dir.iterdir())
    heartbeat = json.loads(config.heartbeat_path.read_text())
    assert heartbeat["receiver_status"] == "stopped"
    assert run_healthcheck(config) == 1
    print("Packaged receiver passed")


if __name__ == "__main__":
    settings = {
        "SYNOLOGY_HOST": "https://drive.invalid",
        "SYNOLOGY_USERNAME": "test-account",
        "SYNOLOGY_DESTINATION": "/disposable",
        "SMB1_STATIC_IP": socket.gethostbyname(socket.gethostname()),
        "SMB1_SCANNER_IP": sys.argv[1],
        "SCAN_INTERVAL_SECONDS": "0.2",
        "STABILITY_INTERVAL_SECONDS": "0.1",
    }
    with TemporaryDirectory(dir="/data") as root:
        for key in ("SYNOLOGY_PASSWORD_FILE", "SMB1_PASSWORD_FILE"):
            secret = Path(root) / key
            secret.write_text(f"synthetic-{key}\n")
            settings[key] = str(secret)
        with patch.dict(os.environ, settings, clear=True), patch.object(requests.Session, "send", side_effect=respond):
            assert preflight(["--deployment"]) == 0
            check()
