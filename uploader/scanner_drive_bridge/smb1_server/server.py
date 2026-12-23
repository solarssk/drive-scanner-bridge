"""Bounded dual-port receiver. Instantiation does not open sockets."""

import logging
from collections.abc import Callable
from contextlib import ExitStack, suppress
from select import select
from socket import SHUT_RDWR, SO_ACCEPTCONN, SO_REUSEADDR, SOL_SOCKET, socket
from threading import Event, Lock, Thread
from time import monotonic

from ..config import ScannerNetwork
from .errors import ProtocolError
from .framing import Transport
from .network import bind_receiver

_LOG = logging.getLogger(__name__)
_MAX_CLIENTS = 4
IDLE_SECONDS = 30


class SMB1Server:
    """One owner serializes start and stop. A handler owns one accepted stream until return."""

    def __init__(self, network: ScannerNetwork, handle: Callable[[socket, Transport], None]):
        self._network = network
        self._handle = handle
        self._stop = Event()
        self._lock = Lock()
        self._clients: dict[socket, Thread] = {}
        self._resources: ExitStack | None = None
        self._listeners: dict[socket, Transport] = {}
        self._acceptor: Thread | None = None
        self._last_poll = 0.0

    def status(self) -> str:
        """Sample local sockets and accept-loop progress without opening a connection."""
        if self._acceptor is None or not self._acceptor.is_alive():
            return "stopped"
        for listener, transport in self._listeners.items():
            try:
                bound = listener.getsockname() == (self._network.receiver, transport.value)
                if bound and listener.getsockopt(SOL_SOCKET, SO_ACCEPTCONN):
                    continue
            except OSError:
                pass
            return f"listener_{transport.value}"
        if monotonic() - self._last_poll > IDLE_SECONDS:
            return "stalled"
        return "ready"

    def start(self) -> None:
        if self._resources is not None:
            raise RuntimeError("receiver already started")
        self._stop.clear()
        with ExitStack() as stack:
            stack.callback(self._interrupt)
            listeners = {}
            for transport in Transport:
                listener = stack.enter_context(socket())
                listener.setsockopt(SOL_SOCKET, SO_REUSEADDR, 1)
                bind_receiver(listener, self._network, transport)
                listener.setblocking(False)
                listeners[listener] = transport
            for listener in listeners:
                listener.listen(_MAX_CLIENTS)
            thread = Thread(target=self._accept, args=(listeners,), name="scanner-accept")
            self._last_poll = monotonic()
            thread.start()
            self._acceptor = thread
            self._listeners = listeners
            stack.callback(thread.join)
            stack.callback(self._stop.set)
            self._resources = stack.pop_all()

    def stop(self) -> None:
        if self._resources is not None:
            self._resources.close()
            self._resources = None
            self._listeners = {}
            self._acceptor = None

    def _interrupt(self) -> None:
        # The accept thread has exited. Wake blocking reads before joining workers.
        with self._lock:
            workers = list(self._clients.values())
            for client in self._clients:
                with suppress(OSError):
                    client.shutdown(SHUT_RDWR)
        for worker in workers:
            worker.join()

    def _accept(self, listeners: dict[socket, Transport]) -> None:
        while not self._stop.is_set():
            try:
                ready, _, _ = select(list(listeners), [], [], 0.2)
                for listener in ready:
                    if self._stop.is_set():
                        return
                    with suppress(BlockingIOError, ConnectionAbortedError):
                        client, _ = listener.accept()
                        self._dispatch(client, listeners[listener])
                self._last_poll = monotonic()
            except OSError:
                _LOG.warning("Scanner accept failed")
                self._stop.wait(0.5)

    def _dispatch(self, client: socket, transport: Transport) -> None:
        with ExitStack() as pending:
            pending.callback(client.close)
            if not self._network.permits(client.getsockname()[0], client.getpeername()[0]):
                return
            client.settimeout(IDLE_SECONDS)
            with self._lock:
                if len(self._clients) >= _MAX_CLIENTS:
                    return
                worker = Thread(target=self._serve, args=(client, transport), name="scanner-client")
                self._clients[client] = worker
                try:
                    worker.start()
                except (RuntimeError, OSError):
                    del self._clients[client]
                    _LOG.error("Scanner worker unavailable")
                    return
                pending.pop_all()

    def _serve(self, client: socket, transport: Transport) -> None:
        try:
            with client:
                self._handle(client, transport)
        except (OSError, ProtocolError):
            _LOG.debug("Scanner connection interrupted")
        except Exception:
            _LOG.error("Scanner handler failed")
        finally:
            with self._lock:
                del self._clients[client]
