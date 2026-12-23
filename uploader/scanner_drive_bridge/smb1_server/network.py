"""Socket binding for the embedded receiver. The caller owns the socket."""

from socket import socket

from ..config import ScannerNetwork
from .framing import Transport


def bind_receiver(listener: socket, network: ScannerNetwork, transport: Transport) -> None:
    """Propagate bind errors so startup fails without a wildcard fallback."""
    listener.bind((network.receiver, transport.value))
