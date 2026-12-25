"""Exercise the installed connection command with an in-memory Drive destination."""

import json
import os
import runpy
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

destination = {}
calls = []


def respond(request, **kwargs):
    query = urlsplit(request.url).query
    method = parse_qs(query)["method"][0]
    calls.append(method)
    assert all(value not in query for value in ("_sid", "test-account", "test-credential", "test-session"))
    data = {}
    if method == "login":
        data = {"sid": "test-session"}
    elif method == "list":
        data = {"items": list(destination.values())}
    elif method == "upload":
        body = request.body.decode()
        name = body.split('filename="')[1].split('"')[0]
        assert "/disposable/" + name in body
        data = {"name": name, "file_id": "probe-id", "revisions": 1}
        destination["probe-id"] = data
    elif method == "delete":
        ids = json.loads(parse_qs(request.body)["files"][0])
        assert ids == ["id:probe-id"]
        assert parse_qs(request.body)["revisions"] == ["1"]
        assert parse_qs(request.body)["permanent"] == ["false"]
        data = {"async_task_id": "cleanup-task"}
    elif method == "get":
        assert parse_qs(request.body)["task_id"] == ["cleanup-task"]
        del destination["probe-id"]
        data = {"status": "finished", "result": {"errors": None}}
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps({"success": True, "data": data}).encode()
    return response


settings = {
    "SYNOLOGY_HOST": "https://drive.invalid",
    "SYNOLOGY_USERNAME": "test-account",
    "SYNOLOGY_PASSWORD": "test-credential",
    "SYNOLOGY_DESTINATION": "/disposable",
    "SCANNER_BRIDGE_TEST_UPLOAD": "true",
}
with patch.dict(os.environ, settings, clear=True), patch.object(requests.Session, "send", side_effect=respond):
    try:
        runpy.run_module("scanner_drive_bridge.test_connection", run_name="__main__")
    except SystemExit as result:
        if result.code:
            raise

assert calls == ["query", "login", "list", "list", "upload", "list", "delete", "get", "list", "logout"]
assert not destination
print("Packaged connection check passed")
