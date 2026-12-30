"""How bytes reach a printer.  One small class per kind of connection."""
from __future__ import annotations

import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, Optional
from urllib.parse import parse_qsl, unquote, urlsplit

from ..errors import Canceled, PrintglotError
from ..page import JobOptions

CHUNK = 16384
PATIENCE = 20.0                                              # seconds in which a printer may take nothing before that is said
STOPPED = "The printer has stopped accepting data. Check for a paper, ink or cover problem."


def how_to_add(package: str) -> str:
    """The command that adds a package to the Python this runs in.  The installers make a private one, so plain pip would miss it."""
    exe = re.sub(r"(?i)pythonw(?=\.exe$)", "python", sys.executable or "python3")
    if " " in exe:
        exe = '%s"%s"' % ("& " if os.name == "nt" else "", exe)          # & is how PowerShell runs a quoted name
    return "%s -m pip install %s" % (exe, package)


@dataclass
class Sending:
    """What a transport may need to know about the job it is carrying."""
    job: JobOptions = field(default_factory=JobOptions)
    content_type: str = "application/octet-stream"
    cancel: threading.Event = field(default_factory=threading.Event)
    report: Callable[[str], None] = lambda message: None     # plain-language status
    starting: Callable[[], None] = lambda: None              # told once, just before the first byte leaves
    why: Callable[[], Optional[str]] = lambda: None          # asks the printer what is wrong ("" is nothing), if it can be asked
    begun: bool = False
    _sent: int = 0
    _due: Optional[float] = None                             # when to speak up, while the printer takes nothing
    _told: str = ""
    _lock: Any = field(default_factory=threading.Lock)

    def check(self):
        if self.cancel.is_set():
            raise Canceled("The job was canceled.")

    def begin(self):
        """Every connection calls this right before it hands over the first byte of a document.

        From then on the job may have printed, so it is never sent again without being asked.
        """
        if not self.begun:
            self.begun = True
            self.starting()

    def restart(self):
        """Another attempt, after one from which nothing reached the printer."""
        self.begun, self._sent, self._due, self._told = False, 0, None, ""

    def waits(self):
        """The printer takes nothing at the moment.  Every connection says so as often as it notices."""
        if self._due is None:
            self._due = time.monotonic() + PATIENCE
        self.tell()

    def tell(self, late: float = 0.0):
        """Say so once that has gone on for a while.  Where a write blocks, another thread has to call this meanwhile."""
        with self._lock:
            now = time.monotonic()
            if self._due is None or now < self._due + late:
                return
            self._due = due = now + PATIENCE
        trouble = self.why()                                 # which may take a while itself
        with self._lock:
            if self._due == due:                             # the printer did not go on in the meantime
                self._say(STOPPED if trouble is None else trouble)

    def moves(self):
        """The printer goes on."""
        if self._due is not None:
            with self._lock:
                self._due = None
                self._say("")

    def _say(self, message: str):
        if message != self._told:
            self._told = message
            self.report(message)

    @property
    def sent(self) -> int:
        """Bytes that the printer has taken."""
        return self._sent

    @sent.setter
    def sent(self, count: int):
        if count:
            self.begin()                                     # for a connection that did not say so itself
        if count != self._sent:
            self.moves()
        self._sent = count


class Address:
    """A printer address such as socket://192.168.1.20:9100?option=value."""

    def __init__(self, uri: str):
        if not isinstance(uri, str) or not uri or len(uri) > 1000 or any(ord(c) < 32 for c in uri):
            raise PrintglotError("That is not a valid printer address.")
        self.uri = uri
        head, sep, rest = uri.partition("://")
        if not sep:
            raise PrintglotError("A printer address looks like socket://192.168.1.20 or usb://HP/LaserJet. "
                                 "Run 'printglot discover' to find yours.")
        self.scheme = head.lower()
        # Names with spaces, backslashes or colons (COM ports, queues, MAC
        # addresses) do not survive strict URL parsing, so keep a plain copy.
        plain, _, query = rest.partition("?")
        self.plain = unquote(plain)
        self.query: Dict[str, str] = dict(parse_qsl(query))
        try:
            s = urlsplit(uri)
            self.host = s.hostname or ""
            self.port = s.port
            self.path = unquote(s.path)
        except ValueError:
            self.host, self.port, self.path = "", None, ""

    def need_host(self) -> str:
        h = self.host
        if not h or len(h) > 253 or not all(c.isalnum() or c in ".-_:%" for c in h):
            raise PrintglotError("The address '%s' is missing the printer's name or IP number." % self.uri[:80])
        return h

    def number(self, name: str, default: float) -> float:
        try:
            return float(self.query.get(name, default))
        except ValueError:
            raise PrintglotError("The value of '%s' in the printer address must be a number." % name)


class Transport:
    scheme = ""
    title = ""
    beside_the_web_server = False                            # True when it has to run in the service's own process

    def __init__(self, address: Address):
        self.address = address

    def send(self, chunks: Iterable[bytes], ctx: Sending) -> None:
        raise NotImplementedError

    def check_service(self) -> None:
        """Raise a PrintglotError when this connection needs the running service and this is not it."""

    def device_id(self) -> Optional[Dict[str, str]]:
        """Ask the printer who it is, when the connection allows that."""
        return None

    def describe(self) -> Dict[str, Any]:
        return {}


def pieces(chunks: Iterable[bytes], size: int = CHUNK):
    """Cut or join encoder output into pieces a slow port can swallow."""
    buf = bytearray()
    for c in chunks:
        if len(c) >= size and not buf:
            view = memoryview(c)
            whole = len(c) - len(c) % size
            for i in range(0, whole, size):
                yield view[i:i + size]
            buf += view[whole:]
            continue
        buf += c
        while len(buf) >= size:
            yield bytes(buf[:size])
            del buf[:size]
    if buf:
        yield bytes(buf)


def shut(pipe) -> None:
    """Close the way into another program, whether or not that program is still there."""
    try:
        pipe.close()
    except OSError:
        pass
