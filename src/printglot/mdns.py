"""Bonjour (multicast DNS): announcing Printglot's printers, and finding real ones.

A small responder and browser following RFC 6762 and RFC 6763.  It is separate
from any responder the operating system runs, and it can answer for the
"_universal" and "_print" subtypes that iPhones and IPP Everywhere clients ask for.
"""
from __future__ import annotations

import ctypes
import errno
import select
import socket
import struct
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

GROUP, PORT = "224.0.0.251", 5353
A, PTR, TXT, SRV, ANY = 1, 12, 16, 33, 255
FLUSH = 0x8001
MAX_PACKET = 9000


# ---------------------------------------------------------------- wire format

def pack_name(labels: Tuple[bytes, ...]) -> bytes:
    return b"".join(bytes((len(x),)) + x for x in labels) + b"\0"


def split(name: str) -> Tuple[bytes, ...]:
    """'_ipp._tcp.local' to labels.  Only for names without dots inside a label."""
    return tuple(p.encode("utf-8")[:63] for p in name.strip(".").split("."))


def read_name(d: bytes, i: int) -> Tuple[Tuple[bytes, ...], int]:
    labels, end, hops = [], None, 0
    while True:
        if i >= len(d):
            raise ValueError("name runs past the packet")
        n = d[i]
        if n & 0xC0 == 0xC0:
            if i + 1 >= len(d) or hops > 30:
                raise ValueError("bad name pointer")
            end = end if end is not None else i + 2
            i = (n & 0x3F) << 8 | d[i + 1]
            hops += 1
            continue
        if n & 0xC0:
            raise ValueError("bad label")
        i += 1
        if n == 0:
            return tuple(labels), end if end is not None else i
        if i + n > len(d) or len(labels) > 60:
            raise ValueError("bad label length")
        labels.append(d[i:i + n])
        i += n


def low(labels: Iterable[bytes]) -> Tuple[bytes, ...]:
    return tuple(x.lower() for x in labels)


def parse_packet(d: bytes):
    """Returns (id, flags, questions, records)."""
    qid, flags, qd, an, ns, ar = struct.unpack(">6H", d[:12])
    i = 12
    questions, records = [], []
    for _ in range(min(qd, 200)):
        name, i = read_name(d, i)
        t, c = struct.unpack(">HH", d[i:i + 4])
        i += 4
        questions.append((name, t, c))
    for _ in range(min(an + ns + ar, 400)):
        name, i = read_name(d, i)
        t, c, ttl, n = struct.unpack(">HHIH", d[i:i + 10])
        i += 10
        if i + n > len(d):
            raise ValueError("record runs past the packet")
        if t == PTR:
            data = read_name(d, i)[0]
        elif t == SRV and n >= 7:
            data = (struct.unpack(">H", d[i + 4:i + 6])[0], read_name(d, i + 6)[0])
        elif t == TXT:
            data, k = {}, i
            while k < i + n:
                m = d[k]
                item = d[k + 1:min(k + 1 + m, i + n)]
                key, eq, val = item.partition(b"=")
                if key:
                    data.setdefault(key.decode("ascii", "replace").lower(), val.decode("utf-8", "replace"))
                k += 1 + m
        elif t == A and n == 4:
            data = socket.inet_ntoa(d[i:i + 4])
        else:
            data = d[i:i + n]
        records.append((name, t, c, ttl, data))
        i += n
    return qid, flags, questions, records


def _record(name, t, cls, ttl, data: bytes) -> bytes:
    return pack_name(name) + struct.pack(">HHIH", t, cls, ttl, len(data)) + data


def pack_txt(txt: Dict[str, str]) -> bytes:
    out = b""
    for k, v in txt.items():
        b = ("%s=%s" % (k, v)).encode("utf-8")[:255]
        out += bytes((len(b),)) + b
    return out or b"\0"


# ---------------------------------------------------------------- local addresses

class _Interface(ctypes.Structure):
    """struct ifaddrs of the C library, the same on Linux, macOS and the BSDs."""


_Interface._fields_ = [("next", ctypes.POINTER(_Interface)), ("name", ctypes.c_char_p), ("flags", ctypes.c_uint),
                       ("address", ctypes.c_void_p), ("netmask", ctypes.c_void_p), ("peer", ctypes.c_void_p), ("data", ctypes.c_void_p)]
UP, TUNNEL = 1, 16                               # its flags: in use; a line to one other computer, as a VPN has


def _interfaces() -> List[Tuple[bool, str]]:
    """(tunnel, IPv4 address) of every network interface in use.  Windows does not have this call."""
    libc = ctypes.CDLL(None)
    libc.freeifaddrs.argtypes, libc.freeifaddrs.restype = [ctypes.POINTER(_Interface)], None
    first, found = ctypes.POINTER(_Interface)(), []
    if libc.getifaddrs(ctypes.byref(first)):
        return []
    try:
        at = first
        while at:
            e = at.contents
            head = ctypes.string_at(e.address, 8) if e.address and e.flags & UP else b""
            if head[:2] in (b"\2\0", b"\0\2", b"\x10\2"):    # an IPv4 address, as little-endian and big-endian Linux and a Mac write it
                found.append((bool(e.flags & TUNNEL), socket.inet_ntoa(head[4:])))
            at = e.next
    finally:
        libc.freeifaddrs(first)
    return found


def local_addresses() -> List[str]:
    """This computer's IPv4 addresses, without loopback.  The one that other devices most likely reach comes first.

    This never asks a name server: a Mac can take half a minute to look up its own name.
    """
    found: List[Tuple[bool, str]] = []
    try:
        if sys.platform == "win32":                      # here the answer comes from the computer itself
            found = [(False, ip) for ip in socket.gethostbyname_ex(socket.gethostname())[2]]
        else:
            found = _interfaces()
    except (OSError, AttributeError, UnicodeError):
        pass
    tunnels = {ip for tunnel, ip in found if tunnel}
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))                  # no packet is sent; this only picks a route
            ip = s.getsockname()[0]
            found.insert(0, (ip in tunnels, ip))
    except OSError:
        pass
    ordered = [ip for wanted in (False, True) for tunnel, ip in found if tunnel == wanted]
    return [ip for ip in dict.fromkeys(ordered) if not ip.startswith(("127.", "0.", "169.254."))]


# ---------------------------------------------------------------- sending to everyone

ANY_ADDRESS = "0.0.0.0"
refused = False                                  # does macOS keep this program off the local network?


def _send(packet: bytes, to: Tuple[str, int], ways: Iterable[Tuple[socket.socket, str]]):
    """Multicast a packet through each of these sockets, from the address of this computer that is given with it.

    Since macOS 15 a program that starts at login needs the user's permission for the local network.  Without it no
    packet gets out, and the reason given is "No route to host".  Nobody would guess that, so `refused` remembers it.
    """
    global refused
    kept = []
    for s, ip in ways:
        try:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
            s.sendto(packet, to)
            kept.append(False)
        except OSError as e:
            kept.append(sys.platform == "darwin" and ip != ANY_ADDRESS and e.errno in (errno.EHOSTUNREACH, errno.EPERM))
    refused = bool(kept) and all(kept)


# ---------------------------------------------------------------- announcing

@dataclass
class Service:
    instance: str
    port: int
    txt: Dict[str, str]
    type: str = "_ipp._tcp"
    subtypes: Tuple[str, ...] = ()

    def type_name(self):
        return split(self.type) + (b"local",)

    def name(self):
        return (self.instance.encode("utf-8")[:63],) + self.type_name()

    def sub_names(self):
        return [(s.encode(), b"_sub") + self.type_name() for s in self.subtypes]


class Responder:
    """Answers "who prints here?" on the local network."""
    TTL, HOST_TTL = 4500, 120

    def __init__(self, host: str, addresses: Callable[[], List[str]] = local_addresses, port: int = PORT,
                 group: str = GROUP):
        self.host = (host.encode("ascii")[:63], b"local")
        self.addresses = addresses
        self.port, self.group = port, group
        self.services: List[Service] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._joined: Set[str] = set()

    def start(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        s.bind(("", self.port))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        self._sock = s
        self._join()
        self._thread = threading.Thread(target=self._run, name="bonjour", daemon=True)
        self._thread.start()

    def _join(self):
        for ip in self.addresses() or [ANY_ADDRESS]:
            if ip in self._joined:
                continue
            try:
                self._sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                      socket.inet_aton(self.group) + socket.inet_aton(ip))
                self._joined.add(ip)
            except OSError:
                pass

    def stop(self):
        if self._sock and self.services:
            self._multicast(self._answers(self.services, goodbye=True))
        self._stop.set()
        if self._thread:
            self._thread.join(3)
        if self._sock:
            self._sock.close()
            self._sock = None

    def set_services(self, services: List[Service]):
        """Replace the announced printers, saying goodbye to any that vanished."""
        with self._lock:
            old, self.services = self.services, list(services)
        if not self._sock:
            return
        names = {low(s.name()) for s in services}
        gone = [s for s in old if low(s.name()) not in names]
        if gone:
            self._multicast(self._answers(gone, goodbye=True))
        if services:
            self._multicast(self._answers(services))
            self._again = time.monotonic() + 1.0

    _again = 0.0

    def _addr_records(self, ttl: int) -> List[bytes]:
        return [_record(self.host, A, FLUSH, ttl, socket.inet_aton(ip)) for ip in self.addresses()]

    def _answers(self, services: List[Service], goodbye=False) -> bytes:
        ttl, host_ttl = (0, 0) if goodbye else (self.TTL, self.HOST_TTL)
        rec = []
        for s in services:
            rec += self._service_records(s, ttl, host_ttl)
        if not goodbye:
            rec += self._addr_records(host_ttl)
        return struct.pack(">6H", 0, 0x8400, 0, len(rec), 0, 0) + b"".join(rec)

    def _service_records(self, s: Service, ttl: int, host_ttl: int) -> List[bytes]:
        me = pack_name(s.name())
        rec = [_record(s.type_name(), PTR, 1, ttl, me)]
        rec += [_record(n, PTR, 1, ttl, me) for n in s.sub_names()]
        rec.append(_record(s.name(), SRV, FLUSH, host_ttl, struct.pack(">HHH", 0, 0, s.port) + pack_name(self.host)))
        rec.append(_record(s.name(), TXT, FLUSH, ttl, pack_txt(s.txt)))
        return rec

    def _multicast(self, packet: bytes):
        _send(packet, (self.group, self.port), [(self._sock, ip) for ip in list(self._joined) or [ANY_ADDRESS]])

    def _run(self):
        check = time.monotonic() + 15
        while not self._stop.is_set():
            r, _, _ = select.select([self._sock], [], [], 0.5)
            now = time.monotonic()
            if self._again and now >= self._again:
                self._again = 0.0
                self._multicast(self._answers(self.services))
            if now >= check:
                check = now + 15
                before = set(self._joined)
                self._join()                       # Wi-Fi came up or the address changed
                if (self._joined != before or refused) and self.services:
                    self._multicast(self._answers(self.services))
            if not r:
                continue
            try:
                d, who = self._sock.recvfrom(MAX_PACKET)
                self._handle(d, who)
            except (OSError, ValueError, struct.error, IndexError):
                continue

    def _handle(self, d: bytes, who):
        qid, flags, questions, known = parse_packet(d)
        if flags & 0x8000 or not questions:
            return
        with self._lock:
            services = list(self.services)
        ans, extra, seen = [], [], set()
        for name, t, cls in questions:
            n = low(name)
            if n == (b"_services", b"_dns-sd", b"_udp", b"local") and t in (PTR, ANY):
                for ty in {s.type_name() for s in services}:
                    ans.append(_record(name, PTR, 1, self.TTL, pack_name(ty)))
                continue
            if n == low(self.host) and t in (A, ANY):
                ans += self._addr_records(self.HOST_TTL)
                continue
            for s in services:
                me = pack_name(s.name())
                if t in (PTR, ANY) and n in [low(s.type_name())] + [low(x) for x in s.sub_names()]:
                    # RFC 6762 7.1: stay quiet about answers the asker already has.
                    if any(low(kn) == n and kt == PTR and isinstance(kd, tuple) and low(kd) == low(s.name())
                           and ttl > self.TTL // 2 for kn, kt, _, ttl, kd in known):
                        continue
                    ans.append(_record(name, PTR, 1, self.TTL, me))
                    if s.instance not in seen:
                        seen.add(s.instance)
                        extra += self._service_records(s, self.TTL, self.HOST_TTL)[1 + len(s.subtypes):]
                elif n == low(s.name()) and t in (SRV, TXT, ANY):
                    srv, txt = self._service_records(s, self.TTL, self.HOST_TTL)[-2:]
                    ans += [srv] if t == SRV else [txt] if t == TXT else [srv, txt]
        if not ans:
            return
        extra += self._addr_records(self.HOST_TTL)
        legacy = who[1] != self.port
        if legacy:                                 # an ordinary DNS client asked: reply to it directly
            q = b"".join(pack_name(n) + struct.pack(">HH", t, c & 0x7FFF) for n, t, c in questions)
            head = struct.pack(">6H", qid, 0x8400, len(questions), len(ans), 0, len(extra)) + q
        else:
            head = struct.pack(">6H", 0, 0x8400, 0, len(ans), 0, len(extra))
        packet = head + b"".join(ans) + b"".join(extra)
        if legacy or any(c & 0x8000 for _, _, c in questions):
            self._sock.sendto(packet, who)
        if not legacy:
            self._multicast(packet)


# ---------------------------------------------------------------- finding

@dataclass
class Found:
    instance: str
    type: str
    host: str = ""
    port: int = 0
    addresses: List[str] = field(default_factory=list)
    txt: Dict[str, str] = field(default_factory=dict)


PRINTER_TYPES = ("_ipp._tcp", "_ipps._tcp", "_pdl-datastream._tcp", "_printer._tcp")


def browse(types: Iterable[str] = PRINTER_TYPES, seconds: float = 3.0, port: int = PORT, group: str = GROUP,
           addresses: Optional[List[str]] = None) -> List[Found]:
    """Ask the local network for services and collect the answers."""
    socks: Dict[socket.socket, str] = {}
    for ip in (addresses if addresses is not None else local_addresses()) or [ANY_ADDRESS]:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind((ip, 0))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            socks[s] = ip
        except OSError:
            s.close()
    want = {split(t) + (b"local",): t for t in types}
    ptr: Dict[Tuple[bytes, ...], str] = {}
    srv, txt, hosts = {}, {}, {}
    start = time.monotonic()
    ask_at = [0.0, 0.6, 1.6]
    asked: Set[tuple] = set()

    def ask(questions):
        q = b"".join(pack_name(n) + struct.pack(">HH", t, 1) for n, t in questions)
        _send(struct.pack(">6H", 0x5047, 0, len(questions), 0, 0, 0) + q, (group, port), socks.items())

    try:
        while time.monotonic() - start < seconds and socks:
            if ask_at and time.monotonic() - start >= ask_at[0]:
                ask_at.pop(0)
                ask([(n, PTR) for n in want])
            r, _, _ = select.select(list(socks), [], [], 0.1)
            for s in r:
                try:
                    _, flags, _, records = parse_packet(s.recvfrom(MAX_PACKET)[0])
                except (OSError, ValueError, struct.error, IndexError):
                    continue
                for name, t, _, ttl, data in records:
                    n = low(name)
                    if t == PTR and n in want and isinstance(data, tuple) and ttl:
                        ptr[data] = want[n]
                    elif t == SRV and isinstance(data, tuple):
                        srv[n] = data
                    elif t == TXT and isinstance(data, dict):
                        txt[n] = data
                    elif t == A and isinstance(data, str):
                        hosts.setdefault(n, [])
                        if data not in hosts[n]:
                            hosts[n].append(data)
            more = []
            for inst in ptr:                       # some printers need to be asked twice
                n = low(inst)
                if n not in srv:
                    more.append((inst, SRV))
                elif low(srv[n][1]) not in hosts:
                    more.append((srv[n][1], A))
                if n not in txt:
                    more.append((inst, TXT))
            fresh = [m for m in more if m not in asked]
            if fresh and time.monotonic() - start > 0.3:
                asked.update(fresh)
                ask(fresh[:20])
    finally:
        for s in socks:
            s.close()
    out = []
    for inst, ty in ptr.items():
        n = low(inst)
        p, h = srv.get(n, (0, ()))
        out.append(Found(inst[0].decode("utf-8", "replace"), ty, ".".join(x.decode("utf-8", "replace") for x in h),
                         p, hosts.get(low(h), []), txt.get(n, {})))
    return out


