import json
import logging
from io import BytesIO
from pathlib import Path

import pytest
import requests

from scanner_drive_bridge import test_connection
from scanner_drive_bridge.config import ConfigError
from scanner_drive_bridge.synology import SynologyAPIError, SynologyDriveClient, UploadRejected, _extract_items


class FakeResponse:
    def __init__(self, json_data, status_code=200):
        self._json_data = json_data
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"status {self.status_code}")

    def json(self):
        return self._json_data


class FakeSession:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []
        self.cookies = {}
        self.closed = False

    def close(self):
        self.closed = True

    def get(self, url, params=None, timeout=None, verify=None, allow_redirects=True):
        assert allow_redirects is False
        self.calls.append(
            {"method": "GET", "url": url, "params": params, "timeout": timeout, "verify": verify}
        )
        return self._next()

    def post(self, url, params=None, data=None, files=None, timeout=None, verify=None, allow_redirects=True):
        assert allow_redirects is False
        self.calls.append(
            {
                "method": "POST", "url": url, "params": params, "data": data, "files": files,
                "timeout": timeout, "verify": verify,
            }
        )
        return self._next()

    def _next(self):
        item = self._responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item() if callable(item) else item


def _discovery_response(versions=None):
    versions = versions or {
        "SYNO.API.Auth": 6,
        "SYNO.SynologyDrive.Files": 2,
        "SYNO.SynologyDrive.TeamFolders": 1,
    }
    data = {name: {"maxVersion": v, "minVersion": 1} for name, v in versions.items()}
    return FakeResponse({"success": True, "data": data})


def _login_response(sid="sid-123"):
    return FakeResponse({"success": True, "data": {"sid": sid}})


def _error_response(code=400):
    return FakeResponse({"success": False, "error": {"code": code}})


def make_client(responses, **kwargs):
    session = FakeSession(responses)
    client = SynologyDriveClient(
        host="https://192.0.2.10:5001",
        username="prt01",
        password="super-secret-pw",
        session=session,
        **kwargs,
    )
    return client, session


def test_login_success_sets_sid_and_discovers_versions():
    client, session = make_client([_discovery_response(), _login_response("sid-abc")])

    client.login()

    assert client.authenticated is True
    discovery_call = session.calls[0]
    assert discovery_call["params"]["api"] == "SYNO.API.Info"
    assert discovery_call["params"]["query"] == (
        "SYNO.API.Auth,SYNO.SynologyDrive.Files,SYNO.SynologyDrive.TeamFolders"
    )
    login_call = session.calls[1]
    assert login_call["method"] == "POST"
    assert login_call["params"]["api"] == "SYNO.API.Auth"
    # credentials must travel in the POST body, never the query string
    assert "account" not in login_call["params"]
    assert "passwd" not in login_call["params"]
    assert login_call["data"]["account"] == "prt01"
    assert login_call["data"]["passwd"] == "super-secret-pw"


def test_login_uses_discovered_api_version_instead_of_hardcoded_default():
    client, session = make_client(
        [_discovery_response({
            "SYNO.API.Auth": 7,
            "SYNO.SynologyDrive.Files": 2,
            "SYNO.SynologyDrive.TeamFolders": 1,
        }), _login_response()]
    )

    client.login()

    assert session.calls[1]["params"]["version"] == 7


def test_login_failure_raises_with_error_code():
    client, session = make_client([_discovery_response(), _error_response(code=400)])

    try:
        client.login()
        raise AssertionError("expected SynologyAPIError")
    except SynologyAPIError as exc:
        assert exc.code == 400


def test_verify_tls_true_by_default():
    client, session = make_client([_discovery_response(), _login_response()])
    client.login()
    assert session.calls[0]["verify"] is True


def test_client_refuses_disabled_verification():
    with pytest.raises(ConfigError, match="SYNOLOGY_VERIFY_TLS"):
        make_client([], verify=False)


def test_ca_file_used_as_verify_argument():
    bundle = requests.certs.where()
    client, session = make_client([_discovery_response(), _login_response()], ca_file=bundle)
    client.login()
    assert all(call["verify"] == bundle for call in session.calls)


@pytest.mark.parametrize("failure", [
    requests.exceptions.SSLError("untrusted private-marker"),
    FakeResponse({}, status_code=307),
])
@pytest.mark.parametrize("discovered", [False, True])
def test_transport_failure_stops_login(failure, discovered, caplog):
    responses = [_discovery_response()] if discovered else []
    client, session = make_client([*responses, failure])
    with pytest.raises(SynologyAPIError) as error:
        client.login()
    assert "private-marker" not in str(error.value)
    assert "private-marker" not in caplog.text
    assert not client.authenticated
    assert len(session.calls) == len(responses) + 1


def test_upload_file_success_returns_data():
    client, session = make_client(
        [
            _discovery_response(),
            _login_response(),
            FakeResponse({"success": True, "data": {"name": "SCN_0001.pdf", "file_id": "abc"}}),
        ]
    )

    result = client.upload_file(
        BytesIO(b"scan-bytes"), "SCN_0001.pdf", "/team-folders/printer", "autorename"
    )

    assert result == {"name": "SCN_0001.pdf", "file_id": "abc"}
    upload_call = session.calls[-1]
    assert upload_call["method"] == "POST"
    assert upload_call["data"]["path"] == "/team-folders/printer/SCN_0001.pdf"
    assert upload_call["data"]["type"] == "file"
    assert upload_call["data"]["conflict_action"] == "autorename"
    assert upload_call["files"]["file"][0] == "SCN_0001.pdf"


def test_upload_file_failure_raises():
    client, session = make_client(
        [_discovery_response(), _login_response(), _error_response(code=119)]
    )

    try:
        client.upload_file(BytesIO(b"x"), "a.pdf", "/team-folders/printer")
        raise AssertionError("expected SynologyAPIError")
    except SynologyAPIError:
        pass

    # an auth-related error code must invalidate the cached session id
    assert client.authenticated is False


def _listing(*items):
    return FakeResponse({"success": True, "data": {"items": list(items)}})


def _task(status, result=None):
    return FakeResponse({"success": True, "data": {"status": status, "result": result}})


def test_delete_path_looks_up_file_id_then_deletes(monkeypatch):
    from scanner_drive_bridge import synology

    sleeps = []
    monkeypatch.setattr(synology.time, "sleep", sleeps.append)
    fixture = json.loads((Path(__file__).parent / "fixtures/drive-4.0.4-cleanup.json").read_text())
    client, session = make_client([
        _discovery_response(), _login_response(),
        _listing({"name": "test.txt", "file_id": "999", "revisions": 1}),
        FakeResponse(fixture["delete"]),
        _task("running"), FakeResponse(fixture["task"]), _listing(),
    ])
    client.delete_path("/team-folders/printer/test.txt", expected_id="999")
    delete_call = session.calls[3]
    assert delete_call["data"]["files"] == '["id:999"]'
    assert delete_call["data"]["revisions"] == 1
    assert delete_call["data"]["permanent"] == "false"
    assert session.calls[4]["data"]["task_id"] == "task-1"
    assert "task_id" not in session.calls[4]["params"]
    assert sleeps == [1]
    assert session.calls[-1]["params"]["method"] == "list"


@pytest.mark.parametrize("revisions", [None, -1, True, "1"])
def test_cleanup_refuses_unknown_revision(revisions):
    client, session = make_client([
        _discovery_response(), _login_response(),
        _listing({"name": "test.txt", "file_id": "999", "revisions": revisions}),
    ])
    with pytest.raises(SynologyAPIError, match="missing test file revision"):
        client.delete_path("/test.txt", expected_id="999")
    assert len(session.calls) == 3


@pytest.mark.parametrize("result", [None, {}, {"async_task_id": ""}, {"async_task_id": 1}])
def test_cleanup_rejects_missing_task(result):
    client, _ = make_client([
        _discovery_response(), _login_response(),
        _listing({"name": "test.txt", "file_id": "999", "revisions": 1}),
        FakeResponse({"success": True, "data": result}),
    ])
    with pytest.raises(SynologyAPIError, match="task unconfirmed"):
        client.delete_path("/test.txt", expected_id="999")


@pytest.mark.parametrize(("replies", "message"), [
    ([FakeResponse({"success": True, "data": []})], "invalid test cleanup task"),
    ([_task("finished", None)], "test cleanup failed"),
    ([_task("finished", {})], "test cleanup failed"),
    ([_task("finished", {"errors": ["private-marker"]})], "test cleanup failed"),
    ([_task("failed")], "test cleanup task failed"),
    ([_task({"private-marker": 1})], "test cleanup task failed"),
    ([_task("running")] * 10, "test cleanup task timed out"),
    ([_task("finished", {"errors": None}), _listing({"name": "test.txt", "file_id": "999"})],
     "test file still present"),
    ([_task("finished", {"errors": None}), _listing({"name": "renamed", "file_id": "999"})],
     "test file still present"),
])
def test_cleanup_requires_confirmed_removal(monkeypatch, replies, message):
    from scanner_drive_bridge import synology

    monkeypatch.setattr(synology.time, "sleep", lambda _: None)
    client, _ = make_client([
        _discovery_response(), _login_response(),
        _listing({"name": "test.txt", "file_id": "999", "revisions": 1}),
        FakeResponse({"success": True, "data": {"async_task_id": "task-1"}}),
        *replies,
    ])
    with pytest.raises(SynologyAPIError, match=message) as error:
        client.delete_path("/test.txt", expected_id="999")
    assert "private-marker" not in str(error.value)


def test_delete_path_raises_when_not_found():
    client, session = make_client(
        [
            _discovery_response(),
            _login_response(),
            FakeResponse({"success": True, "data": {"items": []}}),
        ]
    )

    try:
        client.delete_path("/team-folders/printer/missing.txt", expected_id="999")
        raise AssertionError("expected SynologyAPIError")
    except SynologyAPIError:
        pass


def test_password_never_appears_in_logs(caplog):
    caplog.set_level(logging.DEBUG)
    client, session = make_client(
        [
            _discovery_response(),
            _login_response(),
            FakeResponse({"success": True, "data": {"name": "a.pdf", "file_id": "1"}}),
        ]
    )

    client.upload_file(BytesIO(b"x"), "a.pdf", "/team-folders/printer")

    for record in caplog.records:
        assert "super-secret-pw" not in record.getMessage()


def test_network_error_message_never_leaks_password_from_url():
    # Regression test: a live smoke test against an unreachable host showed
    # that requests/urllib3 connection errors embed the full request URL
    # (including query string) in their message. This must never reach a
    # SynologyAPIError's text, since worker.py logs that text verbatim.
    leaking_exc = requests.exceptions.ConnectTimeout(
        "HTTPSConnectionPool(host='192.0.2.1', port=5001): Max retries exceeded with url: "
        "/webapi/auth.cgi?api=SYNO.API.Auth&account=prt01&passwd=super-secret-pw&session=x "
        "(Caused by ConnectTimeoutError(...))"
    )
    client, session = make_client([_discovery_response(), leaking_exc])

    try:
        client.login()
        raise AssertionError("expected SynologyAPIError")
    except SynologyAPIError as exc:
        assert "super-secret-pw" not in str(exc)


def test_extract_items_handles_multiple_shapes():
    assert _extract_items({"items": [1, 2]}) == [1, 2]
    assert _extract_items([1, 2]) == [1, 2]
    assert _extract_items({"list": [1]}) == [1]
    with pytest.raises(SynologyAPIError):
        _extract_items({"unknown": 123})
    with pytest.raises(SynologyAPIError):
        _extract_items(None)


def test_drive_404_discovery_selects_advertised_versions():
    # Only discovery was captured on DSM. All other replies are synthetic.
    fixture = Path(__file__).with_name("fixtures") / "drive-4.0.4-discovery.json"
    discovered = FakeResponse(json.loads(fixture.read_text(encoding="utf-8")))
    empty = FakeResponse({"success": True, "data": []})
    uploaded = FakeResponse({"success": True, "data": {"name": "sample.pdf", "file_id": "test-id"}})
    client, session = make_client([discovered, _login_response(), empty, empty, uploaded])
    client.login()
    assert client.list_team_folders() == []
    destination = "/team-folders/example"
    assert client.list_folder(destination) == []
    result = client.upload_file(BytesIO(b"sample"), "sample.pdf", destination)
    assert result["file_id"] == "test-id"
    assert [(call["params"]["method"], call["params"]["version"]) for call in session.calls] == [
        ("query", 1), ("login", 7), ("list", 1), ("list", 11), ("upload", 11),
    ]
    assert session.calls[-1]["data"]["path"] == destination + "/sample.pdf"
    assert session.calls[-1]["data"]["type"] == "file"


@pytest.mark.parametrize("payload", [
    [], {"success": "false"}, {"success": True, "error": {"code": 409}},
])
def test_invalid_upload_envelope_is_ambiguous(payload):
    fixture = Path(__file__).with_name("fixtures") / "drive-4.0.4-discovery.json"
    discovered = FakeResponse(json.loads(fixture.read_text(encoding="utf-8")))
    client, session = make_client([discovered, _login_response(), FakeResponse(payload)])
    data = BytesIO(b"page")
    with pytest.raises(SynologyAPIError) as failure:
        client.upload_file(data, "page.pdf", "/dest")
    assert not isinstance(failure.value, UploadRejected)
    assert session.calls[-1]["params"]["version"] == 11


def test_bad_login_prevents_upload():
    client, session = make_client([_discovery_response(), FakeResponse({"success": True, "data": {}})])
    data = BytesIO(b"page")
    with pytest.raises(UploadRejected):
        client.upload_file(data, "page.pdf", "/dest")
    assert session.calls[-1]["params"]["method"] == "login"


@pytest.mark.parametrize("code", [119, 1002])
def test_read_renews_once_and_closes_session(caplog, code):
    caplog.set_level(logging.DEBUG)
    client, session = make_client([
        _discovery_response(), _login_response("first-marker"), _error_response(code),
        _login_response("second-marker"), FakeResponse({"success": True, "data": [{"name": "sample"}]}),
        _error_response(106),
    ], otp_code="otp-marker")
    session.cookies["session"] = "expired"
    assert client.list_folder("/sample") == [{"name": "sample"}]
    assert not session.cookies
    client.close()
    assert session.closed
    assert not client.authenticated
    assert session.calls[2]["data"]["_sid"] == "first-marker"
    assert session.calls[4]["data"]["_sid"] == "second-marker"
    assert session.calls[5]["data"]["_sid"] == "second-marker"
    for call in session.calls:
        for marker in ("first-marker", "second-marker", "otp-marker", "super-secret-pw", "prt01"):
            assert marker not in str(call["params"])
            assert marker not in call["url"]
            assert marker not in caplog.text


@pytest.mark.parametrize("code", [106, 1002])
def test_repeated_rejection_stops_after_one_renewal(code):
    client, session = make_client([
        _discovery_response(), _login_response(), _error_response(code), _login_response(), _error_response(code),
    ])
    with pytest.raises(SynologyAPIError):
        client.list_team_folders()
    client.close()
    assert len(session.calls) == 5
    assert not client.authenticated


@pytest.mark.parametrize("response", [
    FakeResponse({}, 503), _error_response("private-marker"), _error_response(409),
])
def test_read_errors_do_not_trigger_login(response):
    client, session = make_client([_discovery_response(), _login_response(), response])
    with pytest.raises(SynologyAPIError) as error:
        client.list_folder("/test")
    assert "private-marker" not in str(error.value)
    assert len(session.calls) == 3


def test_drive_v11_upload_conflict_listing_and_logged_out_session():
    fixture = json.loads((Path(__file__).parent / "fixtures/drive-4.0.4-files.json").read_text())
    client, session = make_client([
        _discovery_response(), _login_response(),
        FakeResponse(fixture["upload"]), FakeResponse(fixture["conflict"]),
        FakeResponse(fixture["logged_out"]), _login_response("renewed"),
        FakeResponse(fixture["listing"]),
    ])
    original = client.upload_file(BytesIO(b"a"), "sample.txt", "/test")
    conflict = client.upload_file(BytesIO(b"b"), "sample.txt", "/test")
    assert original["name"] == "sample.txt"
    assert conflict["name"] == "sample (1).txt"
    assert original["file_id"] != conflict["file_id"]
    assert client.list_folder("/test") == fixture["listing"]["data"]["items"]
    assert session.calls[-1]["data"]["_sid"] == "renewed"


def test_v11_error_1002_during_upload_is_not_an_auth_rejection():
    fixture = json.loads((Path(__file__).parent / "fixtures/drive-4.0.4-files.json").read_text())
    client, session = make_client([
        _discovery_response(), _login_response(), FakeResponse(fixture["permission_denied"]),
    ])
    with pytest.raises(SynologyAPIError) as failure:
        client.upload_file(BytesIO(b"x"), "scan.pdf", "/test")
    assert not isinstance(failure.value, UploadRejected)
    assert len(session.calls) == 3


def test_cleanup_refuses_replaced_file():
    listing = FakeResponse({"success": True, "data": [{"name": "test.txt", "file_id": "replacement"}]})
    client, session = make_client([_discovery_response(), _login_response(), listing])
    with pytest.raises(SynologyAPIError):
        client.delete_path("/test.txt", expected_id="original")
    assert session.calls[-1]["params"]["method"] == "list"


def test_connection_configuration_error(monkeypatch, capsys):
    monkeypatch.delenv("SYNOLOGY_HOST", raising=False)
    assert test_connection.main() == 1
    assert "invalid configuration" in capsys.readouterr().out


@pytest.mark.parametrize("upload", [False, True])
def test_connection_command(make_config, monkeypatch, capsys, upload):
    config = make_config()
    monkeypatch.setattr(test_connection.Config, "from_env", lambda: config)
    monkeypatch.setenv("SCANNER_BRIDGE_TEST_UPLOAD", str(upload))
    listing = FakeResponse({"success": True, "data": []})
    responses = [_discovery_response(), _login_response(), listing, listing]
    if upload:
        responses.append(FakeResponse({"success": True, "data": {"name": "private-marker"}}))
    session = FakeSession([*responses, listing])
    monkeypatch.setattr(requests, "Session", lambda: session)
    assert test_connection.main() == int(upload)
    assert session.closed
    assert "private-marker" not in capsys.readouterr().out
    assert session.calls[-1]["params"]["method"] == "logout"


def test_connection_successful_cleanup(monkeypatch):
    from unittest.mock import Mock

    client = Mock()
    client.upload_file.side_effect = lambda *args, **kw: {"name": kw["filename"], "file_id": "probe"}
    test_connection._probe(client, "/test")
    name = client.upload_file.call_args.kwargs["filename"]
    client.delete_path.assert_called_once_with(f"/test/{name}", expected_id="probe")


def test_malformed_listing_fails():
    client, _ = make_client([_discovery_response(), _login_response(), FakeResponse({"success": True, "data": [None]})])
    with pytest.raises(SynologyAPIError, match="invalid folder entry"):
        client.list_team_folders()


def test_non_json_read_error_omits_response_details():
    class InvalidResponse(FakeResponse):
        def json(self):
            raise ValueError("private-marker")

    client, _ = make_client([_discovery_response(), _login_response(), InvalidResponse(None)])
    with pytest.raises(SynologyAPIError, match="non-JSON") as error:
        client.list_team_folders()
    assert "private-marker" not in str(error.value)


def test_multipart_uses_dsm_cookie_without_sid_in_url_or_form():
    client, session = make_client([
        _discovery_response(), _login_response("session-marker"),
        FakeResponse({"success": True, "data": {"name": "scan.pdf", "file_id": "id"}}),
    ])
    client.upload_file(BytesIO(b"scan"), "scan.pdf", "/team-folders/printer")
    assert session.calls[1]["data"]["format"] == "cookie"
    upload = session.calls[2]
    assert "_sid" not in upload["params"]
    assert "_sid" not in upload["data"]
    assert "session-marker" not in repr(upload)
