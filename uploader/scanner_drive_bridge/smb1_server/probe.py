"""Answer the Canon write check without exposing inbox contents."""

from struct import pack, unpack_from
from threading import Lock
from time import monotonic, time

from .errors import ProtocolError
from .wire import Block

FIND = 0x32
FIND_CLOSE = 0x34
DELETE = 0x06


def _leaf(data: bytes) -> str:
    try:
        value = data.decode("utf-16-le")
    except UnicodeError:
        raise ProtocolError("invalid probe path") from None
    if not value.endswith("\0"):
        raise ProtocolError("unterminated probe path")
    return value[:-1].removeprefix("\\").casefold()


def _find(block: Block) -> tuple[str, int]:
    words = block.words
    if len(words) != 30 or words[26:] != bytes((1, 0, 1, 0)):
        raise ProtocolError("expected FIND_FIRST2")
    total, data, max_params, limit = unpack_from("<4H", words)
    length, offset, extra = unpack_from("<3H", words, 18)
    start = offset - 65
    if data or extra or length != total or start < 0 or start + length > len(block.data) or length < 14:
        raise ProtocolError("invalid search bounds")
    params = block.data[start:start + length]
    _, count, _, level = unpack_from("<4H", params)
    if not count or max_params < 10 or level != 0x104:
        raise ProtocolError("unsupported search")
    return _leaf(params[12:]), limit


def _entry(name: str, limit: int) -> Block:
    raw = name.encode("utf-16-le")
    stamp = int((time() + 11644473600) * 10000000)
    data = pack("<II6QII30x", 0, 0, stamp, stamp, stamp, stamp, 1, 4096, 32, len(raw)) + raw
    if len(data) > limit:
        raise ProtocolError("search buffer too small")
    params = pack("<5H", 1, 1, 1, 0, 94)
    words = pack("<10H", 10, len(data), 0, 10, 56, 0, len(data), 68, 0, 0)
    return Block(FIND, words, b"\0" + params + b"\0\0" + data)


class Probe:
    def __init__(self) -> None:
        self._lock = Lock()
        self._name = ""
        self._expires = 0.0

    def record(self, name: str) -> None:
        with self._lock:
            self._name = name
            self._expires = monotonic() + 120

    def handle(self, block: Block) -> tuple[Block, int]:
        empty = Block(block.command, b"", b"")
        with self._lock:
            name = self._name if monotonic() < self._expires else ""
            if block.command == FIND:
                pattern, limit = _find(block)
                if name and pattern == name.casefold():
                    return _entry(name, limit), 0
                return empty, 0xC000000F
            if block.command == FIND_CLOSE and block.words == b"\x01\0" and not block.data:
                return empty, 0
            if block.command == DELETE and len(block.words) == 2 and block.data.startswith(b"\x04"):
                if not name or _leaf(block.data[1:]) != name.casefold():
                    return empty, 0xC0000034
                self._name = ""
                return empty, 0
            raise ProtocolError("unsupported probe operation")
