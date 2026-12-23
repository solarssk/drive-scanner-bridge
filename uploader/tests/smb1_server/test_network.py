import runpy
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
