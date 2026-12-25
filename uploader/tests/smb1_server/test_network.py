import runpy
import sys
from unittest.mock import Mock

import pytest

from scanner_drive_bridge.config import ConfigError, ScannerNetwork
from scanner_drive_bridge.smb1_server.framing import Transport
from scanner_drive_bridge.smb1_server.network import bind_receiver

RECEIVER = "192.0.2.20"
SCANNER = "192.0.2.21"


@pytest.fixture(autouse=True)
def addresses(monkeypatch):
    monkeypatch.setenv("SMB1_STATIC_IP", RECEIVER)
    monkeypatch.setenv("SMB1_SCANNER_IP", SCANNER)


@pytest.mark.parametrize("name", ["SMB1_STATIC_IP", "SMB1_SCANNER_IP"])
@pytest.mark.parametrize("value", [
    None, "", "  ", "*", "0.0.0.0", "0.1.2.3", "127.0.0.1", "169.254.1.2", "224.0.0.1",
    "240.0.0.1", "255.255.255.255", "::", "::ffff:192.0.2.21", "printer.example",
    "192.0.2.0/24", "192.0.2.21:445", "192.0.2.21,192.0.2.22", "192.0.2.021",
])
def test_invalid_scanner_addresses(monkeypatch, name, value):
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError, match=name):
        ScannerNetwork.from_env()


def test_same_endpoint(monkeypatch):
    monkeypatch.setenv("SMB1_SCANNER_IP", RECEIVER)
    with pytest.raises(ConfigError, match="must differ"):
        ScannerNetwork.from_env()


def test_both_socket_addresses_must_match():
    network = ScannerNetwork.from_env()
    assert network.permits(RECEIVER, SCANNER)
    assert not network.permits("198.51.100.10", SCANNER)
    assert not network.permits(RECEIVER, "192.0.2.22")
    assert not network.permits(SCANNER, RECEIVER)


@pytest.mark.parametrize("valid", [True, False])
def test_preflight(monkeypatch, capsys, valid):
    monkeypatch.setattr(sys, "argv", ["preflight"])
    monkeypatch.delenv("SYNOLOGY_HOST", raising=False)
    if not valid:
        monkeypatch.setenv("SMB1_SCANNER_IP", "invalid-private-input")
    with pytest.raises(SystemExit) as result:
        runpy.run_module("scanner_drive_bridge.smb1_server.preflight", run_name="__main__")
    output = capsys.readouterr()
    if valid:
        assert result.value.code == 0
        assert "settings valid" in output.out
    else:
        assert result.value.code == 1
        assert "SMB1_SCANNER_IP" in output.err
        assert "invalid-private-input" not in output.err


@pytest.mark.parametrize("transport,port", [(Transport.NETBIOS, 139), (Transport.DIRECT, 445)])
def test_bind_receiver(transport, port):
    listener = Mock()
    bind_receiver(listener, ScannerNetwork.from_env(), transport)
    listener.bind.assert_called_once_with((RECEIVER, port))


def test_unavailable_interface_has_no_fallback():
    listener = Mock()
    listener.bind.side_effect = OSError("address unavailable")
    with pytest.raises(OSError, match="address unavailable"):
        bind_receiver(listener, ScannerNetwork.from_env(), Transport.DIRECT)
    listener.bind.assert_called_once_with((RECEIVER, 445))


@pytest.fixture
def deployment(monkeypatch, tmp_path):
    monkeypatch.setenv("SYNOLOGY_HOST", "https://drive.invalid")
    monkeypatch.setenv("SYNOLOGY_USERNAME", "scanner-test")
    monkeypatch.setenv("SYNOLOGY_DESTINATION", "/team-folders/printer")
    for setting in ("SMB1_PASSWORD_FILE", "SYNOLOGY_PASSWORD_FILE"):
        path = tmp_path / setting
        path.write_text(f"private-marker-{setting}\n")
        monkeypatch.setenv(setting, str(path))
    return tmp_path


def test_deployment_preflight(deployment, capsys):
    from scanner_drive_bridge.smb1_server.preflight import main

    assert main(["--deployment"]) == 0
    assert "Deployment settings valid" in capsys.readouterr().out
    assert main(["--unknown"]) == 2


@pytest.mark.parametrize("setting", ["SMB1_PASSWORD_FILE", "SYNOLOGY_PASSWORD_FILE"])
@pytest.mark.parametrize("value", [None, b"", b" \n", b"private-marker\xff", b"private-marker\nsecond", b"a\0b"])
def test_deployment_requires_files(deployment, setting, value, monkeypatch, capsys):
    from scanner_drive_bridge.smb1_server.preflight import main

    monkeypatch.setenv("SYNOLOGY_PASSWORD", "private-marker")
    path = deployment / setting
    if value is None:
        path.unlink()
    else:
        path.write_bytes(value)
    assert main(["--deployment"]) == 1
    error = capsys.readouterr().err
    assert setting in error
    assert "private-marker" not in error
    assert str(deployment) not in error


@pytest.mark.parametrize("override", [None, "false", "invalid"])
def test_deployment_separates_passwords(deployment, capsys, monkeypatch, override):
    from scanner_drive_bridge.smb1_server.preflight import main

    if override is None:
        monkeypatch.delenv("SMB1_ALLOW_SHARED_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("SMB1_ALLOW_SHARED_PASSWORD", override)
    (deployment / "SMB1_PASSWORD_FILE").write_bytes((deployment / "SYNOLOGY_PASSWORD_FILE").read_bytes())
    assert main(["--deployment"]) == 1
    assert "different passwords" in capsys.readouterr().err


def test_deployment_explicitly_allows_shared_password(deployment, monkeypatch, capsys):
    from scanner_drive_bridge.smb1_server.preflight import main

    monkeypatch.setenv("SMB1_ALLOW_SHARED_PASSWORD", "true")
    (deployment / "SMB1_PASSWORD_FILE").write_bytes((deployment / "SYNOLOGY_PASSWORD_FILE").read_bytes())
    assert main(["--deployment"]) == 0
    assert "Deployment settings valid" in capsys.readouterr().out


@pytest.mark.parametrize("destination", ["relative", "/", "/team-folders/../private", "/a//b"])
def test_deployment_rejects_invalid_paths(deployment, destination, monkeypatch, capsys):
    from scanner_drive_bridge.smb1_server.preflight import main

    monkeypatch.setenv("SYNOLOGY_DESTINATION", destination)
    assert main(["--deployment"]) == 1
    assert "SYNOLOGY_DESTINATION" in capsys.readouterr().err


def test_deployment_rejects_scanner_password_with_colon(deployment, capsys):
    from scanner_drive_bridge.smb1_server.preflight import main

    (deployment / "SMB1_PASSWORD_FILE").write_text("private:marker")
    assert main(["--deployment"]) == 1
    error = capsys.readouterr().err
    assert "without a colon" in error
    assert "private:marker" not in error
