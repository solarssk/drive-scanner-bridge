import signal
from unittest.mock import Mock

import pytest

from scanner_drive_bridge import main


@pytest.fixture
def runtime(make_config, monkeypatch):
    config = make_config(scan_interval_seconds=0)
    monkeypatch.setattr(main.Config, "from_env", lambda: config)
    monkeypatch.setenv("SMB1_STATIC_IP", "192.0.2.20")
    monkeypatch.setenv("SMB1_SCANNER_IP", "192.0.2.21")
    client = Mock()
    client.list_team_folders.return_value = [{"name": "printer"}]
    monkeypatch.setattr(main, "SynologyDriveClient", Mock(return_value=client))
    server = Mock()
    server.return_value.status.return_value = "ready"
    monkeypatch.setattr(main, "SMB1Server", server)
    return config, client, server


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_service_lifetime(runtime, signum, monkeypatch):
    config, client, server = runtime
    partial = config.incoming_dir / (".smb-" + "d" * 32 + ".partial")
    partial.write_bytes(b"unfinished")
    previous = signal.getsignal(signum)
    events = []

    def start():
        assert not partial.exists()
        events.append("start")

    server.return_value.start.side_effect = start
    server.return_value.stop.side_effect = lambda: events.append("stop")
    client.close.side_effect = lambda: events.append("close")

    def poll(worker):
        events.append("poll")
        signal.getsignal(signum)(signum, None)
        assert worker._stop

    monkeypatch.setattr(main.Worker, "_loop_once", poll)
    admit = Mock()
    assert main.main([], admit=admit) == 0
    network, handler = server.call_args.args
    assert network.permits("192.0.2.20", "192.0.2.21")
    assert handler.share == "printshare"
    assert handler.admit is admit
    assert events == ["start", "poll", "stop", "close"]
    assert signal.getsignal(signum) is previous
    server.return_value.status.assert_called_once()
    assert main.main(["healthcheck"]) == 1
    server.assert_called_once()


def test_addresses_alone_never_enable_receiver(runtime, monkeypatch):
    _, client, server = runtime
    monkeypatch.setattr(main.Worker, "_loop_once", main.Worker.request_stop)
    assert main.main([]) == 0
    server.assert_not_called()
    client.close.assert_called_once()


def test_invalid_network_prevents_start(runtime, monkeypatch):
    _, client, server = runtime
    monkeypatch.delenv("SMB1_SCANNER_IP")
    admit = Mock()
    assert main.main([], admit=admit) == 1
    server.assert_not_called()
    client.login.assert_not_called()


def test_bind_failure_closes_resources(runtime):
    _, client, server = runtime
    previous = signal.getsignal(signal.SIGTERM)
    server.return_value.start.side_effect = OSError("address in use")
    admit = Mock()
    with pytest.raises(OSError):
        main.main([], admit=admit)
    client.login.assert_not_called()
    client.close.assert_called_once()
    assert signal.getsignal(signal.SIGTERM) is previous


def test_worker_failure_stops_receiver(runtime, monkeypatch):
    _, client, server = runtime
    monkeypatch.setattr(main.Worker, "_loop_once", Mock(side_effect=RuntimeError("poll failed")))
    admit = Mock()
    with pytest.raises(RuntimeError):
        main.main([], admit=admit)
    server.return_value.stop.assert_called_once()
    client.close.assert_called_once()


def test_receiver_requires_credentials_before_listening(runtime, monkeypatch, capsys):
    config, client, server = runtime
    monkeypatch.setattr(main, "receiver_settings", lambda: (config, "private-marker"))
    store = Mock(side_effect=OSError("private-marker"))
    monkeypatch.setattr(main, "credentials", store)
    assert main.main(["receiver"]) == 1
    store.assert_called_once_with("private-marker")
    assert isinstance(server.call_args.args[1], main.AuthenticatedHandler)
    server.return_value.start.assert_not_called()
    client.login.assert_not_called()
    error = capsys.readouterr().err
    assert "receiver dependencies" in error
    assert "private-marker" not in error


def test_multipart_receiver(runtime, monkeypatch):
    from contextlib import nullcontext
    from dataclasses import replace

    config, _, server = runtime
    config = replace(config, multipart_pdf=True)
    monkeypatch.setattr(main, "receiver_settings", lambda: (config, "private-marker"))
    monkeypatch.setattr(main, "credentials", lambda password: nullcontext())
    monkeypatch.setattr(main.Worker, "_write_heartbeat", lambda worker, status: worker.request_stop())
    assert main.main(["receiver"]) == 0
    assert server.call_args.args[1].probe is not None
