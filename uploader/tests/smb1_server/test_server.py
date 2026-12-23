from collections import deque
from contextlib import closing
from threading import Event
from unittest.mock import Mock

import pytest

from scanner_drive_bridge.config import ScannerNetwork
from scanner_drive_bridge.smb1_server import server
from scanner_drive_bridge.smb1_server.framing import Transport

NETWORK = ScannerNetwork("192.0.2.20", "192.0.2.21")


class Socket(closing):
    def __init__(self, *, local=NETWORK.receiver, peer=NETWORK.scanner):
        super().__init__(self)
        self.closed = Event()
        self.interrupted = Event()
        self.entered = Event()
        self.getsockname = Mock(return_value=(local, 445))
        self.getpeername = Mock(return_value=(peer, 12345))
        self.settimeout = Mock()
        self.bind = Mock()
        self.setblocking = Mock()
        self.setsockopt = Mock()
        self.listen = Mock()
        self.accept = Mock()

    def shutdown(self, how):
        assert how == server.SHUT_RDWR
        self.interrupted.set()

    def close(self):
        self.closed.set()


def test_both_listeners_and_shutdown(monkeypatch):
    listeners = [Socket(), Socket()]
    clients = [Socket(), Socket()]
    for sock, client in zip(listeners, clients, strict=True):
        sock.accept.return_value = client, client.getpeername()
    monkeypatch.setattr(server, "socket", Mock(side_effect=listeners))
    pending = deque([listeners])
    calls = []

    def ready(read, write, errors, timeout):
        if pending:
            return pending.popleft(), [], []
        receiver._stop.wait(timeout)
        return [], [], []

    def handle(client, transport):
        calls.append((client, transport))
        client.entered.set()
        client.interrupted.wait(5)

    monkeypatch.setattr(server, "select", ready)
    receiver = server.SMB1Server(NETWORK, handle)
    receiver.start()
    try:
        with pytest.raises(RuntimeError, match="already started"):
            receiver.start()
        for listener, client, transport in zip(listeners, clients, Transport, strict=True):
            listener.bind.assert_called_once_with((NETWORK.receiver, transport.value))
            listener.listen.assert_called_once_with(4)
            assert client.entered.wait(2)
            assert (client, transport) in calls
            client.settimeout.assert_called_once_with(30)
    finally:
        receiver.stop()
    receiver.stop()
    assert all(sock.closed.is_set() for sock in listeners + clients)
    assert all(client.interrupted.is_set() for client in clients)
    assert not receiver._clients


def test_second_bind_failure_rolls_back(monkeypatch):
    first, second = Socket(), Socket()
    second.bind.side_effect = OSError("unavailable")
    monkeypatch.setattr(server, "socket", Mock(side_effect=[first, second]))
    receiver = server.SMB1Server(NETWORK, Mock())
    with pytest.raises(OSError, match="unavailable"):
        receiver.start()
    first.listen.assert_not_called()
    assert first.closed.is_set()
    assert second.closed.is_set()


@pytest.mark.parametrize("endpoint", ["local", "peer"])
def test_denied_before_handler(endpoint):
    client = Socket(**{endpoint: "192.0.2.23"})
    handler = Mock()
    receiver = server.SMB1Server(NETWORK, handler)
    receiver._dispatch(client, Transport.NETBIOS)
    assert client.closed.is_set()
    client.settimeout.assert_not_called()
    handler.assert_not_called()


def test_shared_connection_limit():
    clients = [Socket() for _ in range(5)]
    receiver = server.SMB1Server(NETWORK, lambda client, transport: client.interrupted.wait(5))
    try:
        for client in clients[:4]:
            receiver._dispatch(client, Transport.DIRECT)
        receiver._dispatch(clients[-1], Transport.NETBIOS)
        assert clients[-1].closed.is_set()
        assert len(receiver._clients) == 4
    finally:
        receiver._interrupt()
    assert not receiver._clients


def test_failed_thread_start_releases_slot(monkeypatch):
    client = Socket()
    monkeypatch.setattr(server.Thread, "start", Mock(side_effect=RuntimeError))
    receiver = server.SMB1Server(NETWORK, Mock())
    receiver._dispatch(client, Transport.NETBIOS)
    assert client.closed.is_set()
    assert not receiver._clients


@pytest.mark.parametrize("error", [TimeoutError, RuntimeError])
def test_handler_failure_closes_socket(error, caplog):
    client = Socket()
    receiver = server.SMB1Server(NETWORK, Mock(side_effect=error("private input")))
    receiver._dispatch(client, Transport.DIRECT)
    receiver._interrupt()
    assert client.closed.is_set()
    assert not receiver._clients
    assert "private input" not in caplog.text


def test_accept_error_then_stop(monkeypatch):
    listener = Socket()
    receiver = server.SMB1Server(NETWORK, Mock())
    monkeypatch.setattr(server, "select", Mock(side_effect=[OSError(), ([listener], [], [])]))
    monkeypatch.setattr(receiver._stop, "is_set", Mock(side_effect=[False, False, True]))
    monkeypatch.setattr(receiver._stop, "wait", Mock())
    receiver._accept({listener: Transport.DIRECT})
    receiver._stop.wait.assert_called_once_with(0.5)
    listener.accept.assert_not_called()


def test_receiver_reports_both_ports_and_accept_progress(monkeypatch):
    direct, netbios = Socket(), Socket()
    netbios.getsockname.return_value = (NETWORK.receiver, 139)
    for listener in (direct, netbios):
        listener.getsockopt = Mock(return_value=1)
    monkeypatch.setattr(server, "socket", Mock(side_effect=[direct, netbios]))
    clock = Mock(return_value=100)
    monkeypatch.setattr(server, "monotonic", clock)
    entered, resume, polled = Event(), Event(), Event()

    def idle(*args):
        if entered.is_set():
            polled.set()
            receiver._stop.wait(0.1)
        else:
            entered.set()
            resume.wait(5)
        return [], [], []

    monkeypatch.setattr(server, "select", idle)
    receiver = server.SMB1Server(NETWORK, Mock())
    assert receiver.status() == "stopped"
    receiver.start()
    try:
        assert entered.wait(2)
        assert receiver.status() == "ready"
        direct.getsockopt.return_value = 0
        assert receiver.status() == "listener_445"
        direct.getsockopt.return_value = 1
        netbios.getsockopt.side_effect = OSError("closed")
        assert receiver.status() == "listener_139"
        netbios.getsockopt.side_effect = None
        netbios.getsockname.return_value = ("0.0.0.0", 139)
        assert receiver.status() == "listener_139"
        netbios.getsockname.return_value = (NETWORK.receiver, 139)
        clock.return_value += 31
        assert receiver.status() == "stalled"
        resume.set()
        assert polled.wait(2)
        assert receiver.status() == "ready"
    finally:
        resume.set()
        receiver.stop()
    assert receiver.status() == "stopped"
