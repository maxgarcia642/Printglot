"""Saved printers and settings, in one readable JSON file."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
import uuid as _uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from . import PRODUCT
from .errors import PrintglotError

ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


def data_dir() -> str:
    """Where settings and waiting jobs live.  Override with PRINTGLOT_HOME."""
    home = os.environ.get("PRINTGLOT_HOME")
    if home:
        return home
    if os.name == "nt":
        # not AppData: Python from the Microsoft Store writes there to a private copy that other programs cannot see
        return os.path.join(os.path.expanduser("~"), "." + PRODUCT.lower())
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/" + PRODUCT)
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), PRODUCT.lower())


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]
    return s or "printer"


@dataclass
class Printer:
    id: str
    name: str
    uri: str
    language: str
    make_model: str = ""
    location: str = ""
    dpi: Any = None                   # None: the language's usual resolution
    color: Optional[bool] = None      # None: the language's usual choice
    duplex: Optional[bool] = None
    media: Optional[str] = None       # default paper
    media_ready: List[str] = field(default_factory=list)  # other paper that is loaded
    options: Dict[str, Any] = field(default_factory=dict)
    caps: Dict[str, Any] = field(default_factory=dict)   # what the printer reported about itself
    uuid: str = field(default_factory=lambda: str(_uuid.uuid4()))
    shared: bool = True
    accepting: bool = True

    def tidy(self) -> "Printer":
        """Give every field the kind of value the rest of the program counts on.

        The file can be edited by hand and the control page sends what it likes, so nothing
        here is taken on trust.  What cannot be mended raises a PrintglotError.
        """
        for f in ("id", "name", "uri", "language"):
            if not isinstance(getattr(self, f), str):
                raise PrintglotError("A printer's %s must be text." % f)
        if not ID.match(self.id):
            raise PrintglotError("Printer IDs use small letters, digits and dashes only.")
        self.name = _text(self.name, 100) or self.id
        self.make_model = _text(self.make_model, 127)
        self.location = _text(self.location, 127)
        self.color, self.duplex = _flag(self.color, None), _flag(self.duplex, None)
        self.shared, self.accepting = _flag(self.shared, True), _flag(self.accepting, True)
        if self.media is not None and not isinstance(self.media, str):
            raise PrintglotError("A paper size must be a name such as A4 or 4x6in.")
        self.media = self.media or None
        ready = self.media_ready if isinstance(self.media_ready, (list, tuple)) else []
        self.media_ready = [m for m in ready if isinstance(m, str) and len(m) <= 120][:30]
        if self.dpi is not None:
            d = [self.dpi, self.dpi] if isinstance(self.dpi, int) else list(self.dpi) if isinstance(self.dpi, (list, tuple)) else []
            if len(d) != 2 or not all(isinstance(v, int) and not isinstance(v, bool) and 40 <= v <= 2400 for v in d):
                raise PrintglotError("Resolution must be between 40 and 2400 dots per inch.")
            self.dpi = d[0] if d[0] == d[1] else d
        try:
            if not isinstance(self.options, dict) or not all(isinstance(k, str) for k in self.options) or \
                    len(json.dumps(self.options, allow_nan=False)) > 20000:
                raise ValueError
        except (ValueError, TypeError, RecursionError):
            raise PrintglotError("Printer options are not valid.")
        if not isinstance(self.caps, dict):
            self.caps = {}
        if not isinstance(self.uuid, str) or not re.match(r"^[0-9A-Fa-f-]{8,64}$", self.uuid):
            self.uuid = str(_uuid.uuid5(_uuid.NAMESPACE_URL, "printglot:" + self.id))     # the same one every time
        return self

    def check(self) -> "Printer":
        from . import langs
        from .media import lookup
        self.tidy()
        if self.language not in langs.LANGUAGES:
            raise PrintglotError("Unknown printer language: %s" % self.language[:40])
        try:
            self.media = self.media and lookup(self.media).name
            self.media_ready = [lookup(n).name for n in self.media_ready]
        except ValueError as e:
            raise PrintglotError(str(e))
        from .transports import open_transport
        open_transport(self.uri)      # raises if the address makes no sense
        return self


def _flag(value: Any, default: Optional[bool]) -> Optional[bool]:
    """Yes or no, as a person editing the file may have written it."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, str)):
        word = str(value).strip().lower()
        if word in ("1", "true", "yes", "on"):
            return True
        if word in ("0", "false", "no", "off"):
            return False
    return default


def _text(value: Any, limit: int) -> str:
    """One line of printable text, however it was written down."""
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c if c.isprintable() else " " for c in value).split())[:limit]


class _Busy(PrintglotError):
    """The settings file could not be opened just now."""


class Store:
    """Thread-safe printer list.  Every change is written to disk at once.

    The service and the command line may run at the same time, so each looks at the
    file again before answering and before changing anything.
    """

    def __init__(self, folder: Optional[str] = None):
        self.folder = folder or data_dir()
        os.makedirs(self.folder, mode=0o700, exist_ok=True)
        self.path = os.path.join(self.folder, "printers.json")
        self._lock = threading.RLock()
        self._printers: Dict[str, Printer] = {}
        self.settings: Dict[str, Any] = {}
        self._seen: Any = None
        self._load()

    def _stamp(self) -> Any:
        try:
            s = os.stat(self.path)
            return s.st_mtime_ns, s.st_size, s.st_ino
        except OSError:
            return None

    def sync(self) -> bool:
        """Pick up changes made by another copy of the program.  True if there were any."""
        with self._lock:
            before = self._seen
            if self._stamp() in (None, before):
                return False
            try:
                self._load()
            except _Busy:                    # the other copy is writing it this instant: look again next time
                self._seen = before
                return False
            except PrintglotError:           # half-edited by hand: keep what we have until it changes again
                return False
            return True

    def _load(self):
        self._seen = self._stamp()
        if self._seen is None:
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
        except OSError as e:
            raise _Busy("The settings file %s cannot be read (%s)." % (self.path, e.strerror or e))
        except (ValueError, RecursionError) as e:
            raise PrintglotError("The settings file %s is damaged (%s). Fix or delete it, then start again."
                                 % (self.path, str(e)[:200]))
        try:
            if not isinstance(raw, dict) or not isinstance(raw.get("printers", []), list) or \
                    not isinstance(raw.get("settings", {}), dict):
                raise TypeError("it does not hold a list of printers and a set of settings")
            known = set(Printer.__dataclass_fields__)
            printers = []
            for n, d in enumerate(raw.get("printers", []), 1):
                if not isinstance(d, dict):
                    raise TypeError("printer %d is not written as a set of fields" % n)
                try:
                    printers.append(Printer(**{k: v for k, v in d.items() if k in known}).tidy())
                except PrintglotError as e:
                    raise TypeError("printer %d: %s" % (n, e))
            if len({p.id for p in printers}) != len(printers):
                raise TypeError("two printers have the same ID")
        except TypeError as e:
            raise PrintglotError("The settings file %s is damaged (%s). Fix or delete it, then start again."
                                 % (self.path, str(e)[:200]))
        self._printers = {p.id: p for p in printers}
        self.settings.clear()                # others hold on to this same dictionary
        self.settings.update(raw.get("settings", {}))

    def save(self):
        with self._lock:
            body = json.dumps({"printers": [asdict(p) for p in self._printers.values()],
                               "settings": self.settings}, indent=2)
            fd, tmp = tempfile.mkstemp(dir=self.folder, prefix=".printers-")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(body)
                for attempt in range(40):
                    try:
                        os.replace(tmp, self.path)
                        break
                    except PermissionError:  # Windows: the other copy is reading the file this instant
                        if attempt == 39:
                            raise
                        time.sleep(0.05)
            except OSError as e:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise PrintglotError("The settings could not be saved to %s (%s)." % (self.path, e.strerror or e))
            self._seen = self._stamp()

    def all(self) -> List[Printer]:
        with self._lock:
            self.sync()
            return list(self._printers.values())

    def get(self, pid: str) -> Optional[Printer]:
        with self._lock:
            self.sync()
            return self._printers.get(pid)

    def need(self, pid: str) -> Printer:
        p = self.get(pid)
        if not p:
            raise PrintglotError("There is no printer called '%s'. Run 'printglot list' to see them." % pid)
        return p

    def put(self, p: Printer) -> Printer:
        p.check()
        with self._lock:
            self.sync()
            self._printers[p.id] = p
            self.save()
        return p

    def remove(self, pid: str):
        with self._lock:
            self.need(pid)
            del self._printers[pid]
            self.save()

    def fresh_id(self, name: str) -> str:
        base, n, out = slug(name), 2, slug(name)
        with self._lock:
            self.sync()
            while out in self._printers:
                out = "%s-%d" % (base, n)
                n += 1
        return out
