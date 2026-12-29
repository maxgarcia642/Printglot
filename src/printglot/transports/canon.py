"""Canon's own network protocol (BJNP), for PIXMA printers that know neither IPP nor LPD.

Short questions go by UDP, the job goes by TCP in numbered pieces, and the printer says for
every piece how much of it it took.  Nothing of cups-bjnp's code is used here, only what its
source says about the messages.
"""
from __future__ import annotations

import socket
import struct
import time
from typing import Dict, List, NamedTuple, Optional

from ..deviceid import parse
from ..errors import SendFailed, Unreachable
from .base import Sending, Transport, pieces
from .network import connect

PORT = 8611
DISCOVER, JOB, CLOSE, STATUS, IDENTITY, PRINT = 0x01, 0x10, 0x11, 0x20, 0x30, 0x21
_HEAD = struct.Struct(">4sBBHHHI")
PIECE = 4096
_START = b"\x1b[K\x02\x00\x00"                             # a Canon job starts with this, and has to start a piece


class Reply(NamedTuple):
    command: int
    trouble: int
    number: int
    session: int
    data: bytes


def pack(command: int, number: int, session: int, data: bytes = b"") -> bytes:
    return _HEAD.pack(b"BJNP", 1, command, 0, number, session, len(data)) + data


def unpack(raw: bytes) -> Optional[Reply]:
    if len(raw) < _HEAD.size:
        return None
    magic, kind, command, trouble, number, session, size = _HEAD.unpack(raw[:_HEAD.size])
    if magic != b"BJNP" or kind != 0x81 or size > 1 << 20:
        return None
    return Reply(command, trouble, number, session, raw[_HEAD.size:_HEAD.size + size])


def _wide(text: str, size: int) -> bytes:
    """Text as the printer wants it: two bytes to a letter, filled up with zeros."""
    return text.encode("utf-16-be", "replace")[:size - 2].ljust(size, b"\0")


def ask(host: str, command: int, port: int = PORT, session: int = 0, data: bytes = b"", tries: int = 3, wait: float = 2.0) -> Reply:
    try:
        family, kind, proto, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)[0]
    except OSError:
        raise Unreachable("The name %s was not found on the network." % host)
    with socket.socket(family, kind, proto) as s:
        s.settimeout(wait)
        for number in range(1, tries + 1):
            try:
                s.sendto(pack(command, number, session, data), address)
                while True:
                    r = unpack(s.recv(65536))
                    if r and r.command == command and r.number == number:
                        return r
            except OSError:
                continue
    raise Unreachable("The Canon printer at %s is not answering. Check that it is on and connected." % host)


def nearby(seconds: float = 1.5) -> List[Dict[str, object]]:
    """Canon printers that answer a call to everyone on this network."""
    found: Dict[str, Dict[str, object]] = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.settimeout(0.3)
        try:
            for _ in range(2):
                s.sendto(pack(DISCOVER, 1, 0), ("255.255.255.255", PORT))
        except OSError:
            return []
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                raw, who = s.recvfrom(2048)
            except OSError:
                continue
            if unpack(raw):
                found.setdefault(who[0], {"host": who[0]})
    for host, entry in found.items():
        try:
            entry["id"] = parse(ask(host, IDENTITY, tries=1).data)
        except Unreachable:
            entry["id"] = {}
    return list(found.values())


class BJNP(Transport):
    scheme = "bjnp"
    title = "Canon's own network protocol (BJNP), for older PIXMA printers"

    def __init__(self, a):
        super().__init__(a)
        self.host = a.need_host()
        self.port = a.port or PORT

    def device_id(self) -> Optional[Dict[str, str]]:
        try:
            return parse(ask(self.host, IDENTITY, self.port, tries=2).data) or None
        except Unreachable:
            return None

    def send(self, chunks, ctx: Sending):
        details = bytes(8) + _wide(socket.gethostname(), 64) + _wide(ctx.job.user, 64) + _wide(ctx.job.title, 256)
        session = ask(self.host, JOB, self.port, data=details).session
        s = connect(self.host, self.port)
        try:
            s.settimeout(60)
            number = 0
            for piece in pieces(chunks, PIECE):
                piece = bytes(piece)
                at = piece.find(_START, 1)
                for part in ((piece[:at], piece[at:]) if at > 0 else (piece,)):
                    number = self._put(s, part, number, session, ctx)
            s.close()
            try:
                ask(self.host, CLOSE, self.port, session)
            except Unreachable:
                pass                                       # everything has arrived; it only did not say goodbye
        finally:
            s.close()

    @staticmethod
    def _read(s: socket.socket, n: int) -> bytes:
        out = b""
        while len(out) < n:
            b = s.recv(n - len(out))
            if not b:
                raise OSError("closed")
            out += b
        return out

    def _put(self, s, data: bytes, number: int, session: int, ctx: Sending) -> int:
        since, warned = time.monotonic(), False
        while data:
            ctx.check()
            number = number + 1 & 0xFFFF
            ctx.begin()
            try:
                s.sendall(pack(PRINT, number, session, data))
                head = self._read(s, _HEAD.size)
                size = _HEAD.unpack(head)[6]
                r = unpack(head + self._read(s, min(size, 65536)))
            except OSError:
                raise SendFailed("The connection to the printer was lost in the middle of the job.")
            if r is None or r.command != PRINT or r.number != number or len(r.data) < 4:
                raise SendFailed("The printer answered in a way that Canon's network protocol does not allow.")
            taken = min(len(data), struct.unpack(">I", r.data[:4])[0])
            if taken:
                data = data[taken:]
                ctx.sent += taken
                since = time.monotonic()
                if warned:
                    ctx.report("")
                    warned = False
                continue
            time.sleep(0.2)                                # it is busy, or it wants paper or ink
            if not warned and time.monotonic() - since > 20:
                ctx.report("The printer has stopped accepting data. Check for a paper, ink or cover problem.")
                warned = True
        return number
