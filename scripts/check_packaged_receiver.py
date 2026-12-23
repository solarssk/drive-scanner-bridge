"""CI harness mounted only into an isolated container with disposable volumes."""

import json
import os
import socket
import sys
import time
from contextlib import closing
from email import policy
from email.parser import BytesParser
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

from scanner_drive_bridge.config import Config, ScannerNetwork
from scanner_drive_bridge.main import _build_worker, run_healthcheck
from scanner_drive_bridge.smb1_server import SMB1Server
from scanner_drive_bridge.smb1_server.handler import ScannerHandler

expected = {f"scan-{port}.pdf": str(port).encode() + bytes(range(256)) * 769 for port in (445, 139)}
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
    received[name] = data
    print(name, len(data), "bytes verified in Drive request")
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
    address = socket.gethostbyname(socket.gethostname())
    network = ScannerNetwork(address, sys.argv[1])
    config = Config.from_env()
    # Synthetic admission is confined to this unshipped harness.
    handler = ScannerHandler(config.incoming_dir, "scans", lambda offer, packet: 29)
    server = SMB1Server(network, handler)
    server.start()
    try:
        print("Receiver ready", flush=True)
        deadline = time.monotonic() + 75
        while not all((config.incoming_dir / name).exists() for name in expected):
            if time.monotonic() > deadline:
                raise TimeoutError("missing completed scan")
            time.sleep(0.1)
    finally:
        server.stop()
    for name, data in expected.items():
        assert (config.incoming_dir / name).read_bytes() == data

    worker = _build_worker(config)
    with closing(worker._client), closing(worker._state):
        worker.startup()
        worker._loop_once()
        worker._loop_once()
        worker._write_heartbeat()
        assert received == expected
        assert worker._state.counts()["uploaded"] == 2
        assert not list(config.incoming_dir.iterdir())
        assert run_healthcheck(config) == 0
    print("Packaged receiver passed")


if __name__ == "__main__":
    settings = {
        "SYNOLOGY_HOST": "https://drive.invalid",
        "SYNOLOGY_USERNAME": "test-account",
        "SYNOLOGY_PASSWORD": "test-credential",
        "SYNOLOGY_DESTINATION": "/disposable",
        "STABILITY_INTERVAL_SECONDS": "0",
    }
    with patch.dict(os.environ, settings, clear=True), patch.object(requests.Session, "send", side_effect=respond):
        check()
