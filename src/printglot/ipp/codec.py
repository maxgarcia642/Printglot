"""IPP messages as bytes (RFC 8010).

The reader treats every message as hostile: lengths, nesting and counts are all
checked, because print servers sit on networks with other people's devices.
"""
from __future__ import annotations

import datetime
import struct
from typing import Any, BinaryIO, Dict, Iterable, List, Optional, Tuple

# Group tags
OPERATION, JOB, END, PRINTER, UNSUPPORTED = 1, 2, 3, 4, 5
# Value tags
UNSUPPORTED_VALUE, UNKNOWN, NO_VALUE = 0x10, 0x12, 0x13
INTEGER, BOOLEAN, ENUM = 0x21, 0x22, 0x23
OCTETS, DATETIME, RESOLUTION, RANGE, BEGIN, TEXT_LANG, NAME_LANG, END_COLL = (
    0x30, 0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x37)
TEXT, NAME, KEYWORD, URI, URISCHEME, CHARSET, LANGUAGE, MIME, MEMBER = (
    0x41, 0x42, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49, 0x4A)
_OUT_OF_BAND = range(0x10, 0x20)
_STRINGS = (TEXT, NAME, KEYWORD, URI, URISCHEME, CHARSET, LANGUAGE, MIME, MEMBER)

MAX_ATTRIBUTES = 4000
MAX_BYTES = 2_000_000
MAX_DEPTH = 12


class IppError(ValueError):
    """The bytes are not a valid IPP message."""


class Attr:
    __slots__ = ("name", "tag", "values")

    def __init__(self, name: str, tag: int, values: List[Any]):
        self.name, self.tag, self.values = name, tag, values

    @property
    def value(self):
        return self.values[0] if self.values else None

    def __repr__(self):
        return "Attr(%s, 0x%02x, %r)" % (self.name, self.tag, self.values)


class Group(list):
    """A list of attributes with a tag, and lookup by name."""

    def __init__(self, tag: int, attrs: Iterable[Attr] = ()):
        super().__init__(attrs)
        self.tag = tag

    def attr(self, name: str) -> Optional[Attr]:
        for a in self:
            if a.name == name:
                return a
        return None

    def get(self, name: str, default=None):
        a = self.attr(name)
        return a.value if a and a.tag not in _OUT_OF_BAND else default

    def all(self, name: str) -> list:
        a = self.attr(name)
        return a.values if a and a.tag not in _OUT_OF_BAND else []


class Message:
    def __init__(self, code: int, request_id: int = 1, version: Tuple[int, int] = (2, 0),
                 groups: Optional[List[Group]] = None):
        self.version, self.code, self.request_id = version, code, request_id
        self.groups = groups or []

    def group(self, tag: int) -> Group:
        for g in self.groups:
            if g.tag == tag:
                return g
        return Group(tag)

    def many(self, tag: int) -> List[Group]:
        return [g for g in self.groups if g.tag == tag]

    # ------------------------------------------------------------ writing
    def encode(self) -> bytes:
        out = [struct.pack(">BBHI", self.version[0], self.version[1], self.code, self.request_id)]
        for g in self.groups:
            out.append(bytes((g.tag,)))
            for a in g:
                _put(out, a)
        out.append(bytes((END,)))
        return b"".join(out)


def _raw(tag: int, name: bytes, value: bytes) -> bytes:
    if len(value) > 32767:
        value = value[:32767]
    return struct.pack(">BH", tag, len(name)) + name + struct.pack(">H", len(value)) + value


def _value(tag: int, v: Any) -> bytes:
    if tag in _OUT_OF_BAND:
        return b""
    if tag in (INTEGER, ENUM):
        return struct.pack(">i", int(v))
    if tag == BOOLEAN:
        return b"\1" if v else b"\0"
    if tag == RESOLUTION:
        x, y = v[0], v[1]
        return struct.pack(">iib", x, y, v[2] if len(v) > 2 else 3)
    if tag == RANGE:
        return struct.pack(">ii", *v)
    if tag == DATETIME:
        if isinstance(v, bytes):
            return v
        off = v.utcoffset() or datetime.timedelta()
        mins = int(off.total_seconds() // 60)
        return struct.pack(">HBBBBBBcBB", v.year, v.month, v.day, v.hour, v.minute, v.second,
                           v.microsecond // 100000, b"+" if mins >= 0 else b"-", abs(mins) // 60, abs(mins) % 60)
    if isinstance(v, bytes):
        return v
    return str(v).encode("utf-8")


def _put(out: List[bytes], a: Attr) -> None:
    name = a.name.encode("utf-8")
    values = a.values or [None]
    for i, v in enumerate(values):
        n = name if i == 0 else b""
        if a.tag == BEGIN:
            out.append(_raw(BEGIN, n, b""))
            _members(out, v)
            out.append(_raw(END_COLL, b"", b""))
        else:
            out.append(_raw(a.tag, n, _value(a.tag, v)))


def _members(out: List[bytes], members: Iterable[Attr]) -> None:
    for m in members:
        out.append(_raw(MEMBER, b"", m.name.encode("utf-8")))
        for v in m.values or [None]:
            if m.tag == BEGIN:
                out.append(_raw(BEGIN, b"", b""))
                _members(out, v)
                out.append(_raw(END_COLL, b"", b""))
            else:
                out.append(_raw(m.tag, b"", _value(m.tag, v)))


def sendable(a: Attr, limit: int = 4096) -> bool:
    """True when an attribute that a client sent can be written back as it is.

    A sender may mix kinds of values that this module keeps under one tag, and such an
    attribute cannot be written again.  Replies repeat only what passes this test.
    """
    try:
        out: List[bytes] = []
        _put(out, a)
        return sum(len(b) for b in out) <= limit
    except (struct.error, ValueError, TypeError, AttributeError, OverflowError):
        return False


# ---------------------------------------------------------------- reading

class _Reader:
    def __init__(self, f: BinaryIO):
        self.f, self.used, self.count = f, 0, 0

    def take(self, n: int) -> bytes:
        self.used += n
        if self.used > MAX_BYTES:
            raise IppError("message is too large")
        b = b""
        while len(b) < n:
            c = self.f.read(n - len(b))
            if not c:
                raise IppError("message is cut short")
            b += c
        return b

    def item(self) -> Tuple[int, bytes, bytes]:
        tag = self.take(1)[0]
        if tag < 0x10:
            return tag, b"", b""
        self.count += 1
        if self.count > MAX_ATTRIBUTES * 8:
            raise IppError("too many values")
        n = struct.unpack(">H", self.take(2))[0]
        if n > 32767:
            raise IppError("bad name length")
        name = self.take(n)
        n = struct.unpack(">H", self.take(2))[0]
        if n > 32767:
            raise IppError("bad value length")
        return tag, name, self.take(n)


def _decode(tag: int, b: bytes) -> Any:
    if tag in _OUT_OF_BAND:
        return None
    if tag in (INTEGER, ENUM):
        if len(b) != 4:
            raise IppError("integer must be 4 bytes")
        return struct.unpack(">i", b)[0]
    if tag == BOOLEAN:
        if len(b) != 1:
            raise IppError("boolean must be 1 byte")
        return b != b"\0"
    if tag == RESOLUTION:
        if len(b) != 9:
            raise IppError("resolution must be 9 bytes")
        return struct.unpack(">iib", b)
    if tag == RANGE:
        if len(b) != 8:
            raise IppError("range must be 8 bytes")
        return struct.unpack(">ii", b)
    if tag in (TEXT_LANG, NAME_LANG):
        if len(b) < 4:
            raise IppError("bad string with language")
        n = struct.unpack(">H", b[:2])[0]
        m = struct.unpack(">H", b[2 + n:4 + n])[0] if len(b) >= 4 + n else -1
        if m < 0 or 4 + n + m != len(b):
            raise IppError("bad string with language")
        return b[4 + n:].decode("utf-8", "replace")
    if tag in _STRINGS:
        return b.decode("utf-8", "replace")
    return b


def _collection(r: _Reader, depth: int) -> Group:
    if depth > MAX_DEPTH:
        raise IppError("collections are nested too deeply")
    out = Group(BEGIN)
    cur: Optional[Attr] = None
    while True:
        tag, name, value = r.item()
        if tag == END_COLL:
            return out
        if tag < 0x10 or name:
            raise IppError("unexpected content inside a collection")
        if tag == MEMBER:
            cur = Attr(value.decode("utf-8", "replace"), 0, [])
            out.append(cur)
            continue
        if cur is None:
            raise IppError("collection value without a member name")
        v = _collection(r, depth + 1) if tag == BEGIN else _decode(tag, value)
        cur.tag = cur.tag or tag
        if tag not in _OUT_OF_BAND:
            cur.values.append(v)


def read(f: BinaryIO) -> Message:
    """Read one message.  Document data, if any, stays unread in the file."""
    r = _Reader(f)
    major, minor, code, rid = struct.unpack(">BBHI", r.take(8))
    msg = Message(code, rid, (major, minor))
    group: Optional[Group] = None
    cur: Optional[Attr] = None
    while True:
        tag, name, value = r.item()
        if tag == END:
            return msg
        if tag < 0x10:
            if tag == 0:
                raise IppError("reserved group tag")
            group, cur = Group(tag), None
            msg.groups.append(group)
            if len(msg.groups) > 2000:
                raise IppError("too many groups")
            continue
        if group is None:
            raise IppError("attribute outside a group")
        if name:
            cur = Attr(name.decode("utf-8", "replace"), tag, [])
            group.append(cur)
        elif cur is None:
            raise IppError("value without an attribute")
        v = _collection(r, 1) if tag == BEGIN else _decode(tag, value)
        if tag not in _OUT_OF_BAND:
            cur.values.append(v)


# ---------------------------------------------------------------- short ways to write attributes

def integer(name, *v):
    return Attr(name, INTEGER, list(v))


def enum(name, *v):
    return Attr(name, ENUM, list(v))


def boolean(name, *v):
    return Attr(name, BOOLEAN, list(v))


def keyword(name, *v):
    return Attr(name, KEYWORD, list(v))


def text(name, *v):
    return Attr(name, TEXT, [str(x)[:1023] for x in v])


def name_(name, *v):
    return Attr(name, NAME, [str(x)[:255] for x in v])


def uri(name, *v):
    return Attr(name, URI, list(v))


def mime(name, *v):
    return Attr(name, MIME, list(v))


def charset(name, *v):
    return Attr(name, CHARSET, list(v))


def language(name, *v):
    return Attr(name, LANGUAGE, list(v))


def resolution(name, *v):
    return Attr(name, RESOLUTION, [(x, x, 3) if isinstance(x, int) else (x[0], x[1], 3) for x in v])


def rng(name, *v):
    return Attr(name, RANGE, list(v))


def when(name, *v):
    return Attr(name, DATETIME, list(v))


def octets(name, *v):
    return Attr(name, OCTETS, list(v))


def no_value(name):
    return Attr(name, NO_VALUE, [])


def unknown(name):
    return Attr(name, UNKNOWN, [])


def coll(name, *members_lists):
    return Attr(name, BEGIN, [Group(BEGIN, m) for m in members_lists])


def to_plain(g: Iterable[Attr]) -> Dict[str, Any]:
    """Attributes as ordinary Python values, for display and for saving."""
    out = {}
    for a in g:
        vals = [to_plain(v) if isinstance(v, Group) else (v.hex() if isinstance(v, bytes) else v) for v in a.values]
        out[a.name] = vals[0] if len(vals) == 1 else vals
    return out
