"""CI-only interoperability test. Use isolated loopback sockets and disposable files."""

import select
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scanner_drive_bridge.smb1_server import SMB1Server
from scanner_drive_bridge.smb1_server.framing import Transport
from scanner_drive_bridge.smb1_server.handler import ScannerHandler

LOCAL = "127.0.0.1"
PAYLOAD = bytes(range(256)) * 769


class Loopback:
    """Test policy only. The production configuration rejects loopback."""

    def __init__(self):
        self.ports = {}

    def bind(self, listener, network, transport):
        assert network is self
        listener.bind((LOCAL, 0))
        self.ports[transport] = listener.getsockname()[1]

    def permits(self, local, peer):
        return local == peer == LOCAL


def relay(listener, port):
    # Samba's -p selects direct TCP on ephemeral ports. Issue the RFC 1002
    # session request here, then copy Samba's SMB bytes without modifying them.
    called = b"\x20FDEFFCFGEFFCCACACACACACACACACACA\0"
    calling = b"\x20FAFCFEDDDBCACACACACACACACACACAAA\0"
    with listener.accept()[0] as client, socket.create_connection((LOCAL, port), timeout=10) as receiver:
        client.settimeout(10)
        receiver.sendall(b"\x81\0\0D" + called + calling)
        with receiver.makefile("rb") as stream:
            if stream.read(4) != b"\x82\0\0\0":
                raise RuntimeError("NetBIOS session not accepted")
        peers = {client: receiver, receiver: client}
        while True:
            ready, _, _ = select.select(list(peers), [], [], 10)
            if not ready:
                raise TimeoutError("NetBIOS relay idle")
            for source in ready:
                data = source.recv(65536)
                if not data:
                    return
                peers[source].sendall(data)


def upload(port, name, directory):
    subprocess.run([
        "smbclient", "//server/scans", "-I", LOCAL, "-p", str(port),
        "--option=client min protocol=NT1", "-m", "NT1", "-U", "%", "-N",
        "-c", f"put source.bin {name}",
    ], cwd=directory, timeout=30, check=True)


def check(directory):
    inbox = directory / "inbox"
    inbox.mkdir()
    (directory / "source.bin").write_bytes(PAYLOAD)
    network = Loopback()
    handler = ScannerHandler(inbox, "scans", len(PAYLOAD), lambda offer, packet: 29)

    failures = []

    def serve(client, transport):
        try:
            handler(client, transport)
        except Exception as exc:
            failures.append(exc)
            raise

    receiver = SMB1Server(network, serve)
    with patch("scanner_drive_bridge.smb1_server.server.bind_receiver", network.bind):
        receiver.start()
    try:
        for transport, port in network.ports.items():
            name = transport.name.lower() + ".pdf"
            if transport is Transport.DIRECT:
                upload(port, name, directory)
            else:
                with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
                    listener.bind((LOCAL, 0))
                    listener.settimeout(10)
                    listener.listen(1)
                    task = pool.submit(relay, listener, port)
                    upload(listener.getsockname()[1], name, directory)
                    task.result()
            if (inbox / name).read_bytes() != PAYLOAD:
                raise RuntimeError("Uploaded bytes differ")
            print(transport.name, len(PAYLOAD), "bytes verified")
    finally:
        receiver.stop()
    if failures:
        raise failures[0]


if __name__ == "__main__":
    with TemporaryDirectory() as root:
        check(Path(root))
