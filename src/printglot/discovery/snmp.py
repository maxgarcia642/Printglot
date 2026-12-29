"""Just enough SNMP v1 to ask an old network printer what it is."""
from __future__ import annotations

import select
import socket
import time
from typing import Dict, List, Optional, Tuple

SYS_DESCR = "1.3.6.1.2.1.1.1.0"
DEVICE_DESCR = "1.3.6.1.2.1.25.3.2.1.3.1"
DEVICE_TYPE = "1.3.6.1.2.1.25.3.2.1.2.1"
IEEE1284 = "1.3.6.1.4.1.2699.1.2.1.2.1.1.3.1"        # PWG 5107.2, ppmPrinterIEEE1284DeviceId
HP_ID = "1.3.6.1.4.1.11.2.3.9.1.1.7.0"
IS_PRINTER = "1.3.6.1.2.1.25.3.1.5"


def _tlv(tag: int, body: bytes) -> bytes:
    n = len(body)
    if n < 128:
        return bytes((tag, n)) + body
    size = (n.bit_length() + 7) // 8
    return bytes((tag, 0x80 | size)) + n.to_bytes(size, "big") + body


def _int(v: int) -> bytes:
    return _tlv(2, v.to_bytes(max(1, v.bit_length() // 8 + 1), "big"))


def _oid(text: str) -> bytes:
    p = [int(x) for x in text.split(".")]
    out = bytearray((p[0] * 40 + p[1],))
    for v in p[2:]:
        part = [v & 127]
        while v > 127:
            v >>= 7
            part.append(v & 127 | 128)
        out += bytes(reversed(part))
    return _tlv(6, bytes(out))


def request(oid: str, rid: int, community: bytes = b"public") -> bytes:
    bind = _tlv(0x30, _tlv(0x30, _oid(oid) + b"\x05\x00"))
    return _tlv(0x30, _int(0) + _tlv(4, community) + _tlv(0xA0, _int(rid) + _int(0) + _int(0) + bind))


def _read(d: bytes, i: int) -> Tuple[int, bytes, int]:
    tag, n = d[i], d[i + 1]
    i += 2
    if n & 0x80:
        k = n & 0x7F
        if not 1 <= k <= 3:
            raise ValueError("bad length")
        n = int.from_bytes(d[i:i + k], "big")
        i += k
    if i + n > len(d):
        raise ValueError("cut short")
    return tag, d[i:i + n], i + n


def _oid_text(b: bytes) -> str:
    out, v = [b[0] // 40, b[0] % 40], 0
    for x in b[1:]:
        v = v << 7 | x & 127
        if not x & 128:
            out.append(v)
            v = 0
    return ".".join(map(str, out))


def reply(d: bytes) -> Tuple[int, str, Optional[bytes]]:
    """Returns (request id, oid, value); value is None when the printer has no answer."""
    _, body, _ = _read(d, 0)
    _, _, i = _read(body, 0)
    _, _, i = _read(body, i)
    tag, pdu, _ = _read(body, i)
    if tag != 0xA2:
        raise ValueError("not a response")
    _, rid, i = _read(pdu, 0)
    _, err, i = _read(pdu, i)
    _, _, i = _read(pdu, i)
    _, binds, _ = _read(pdu, i)
    _, one, _ = _read(binds, 0)
    _, oid, i = _read(one, 0)
    tag, val, _ = _read(one, i)
    good = int.from_bytes(err, "big") == 0 and tag in (4, 6)
    return int.from_bytes(rid, "big"), _oid_text(oid), (_oid_text(val).encode() if tag == 6 else val) if good else None


def get(host: str, oids: List[str], seconds: float = 1.5, port: int = 161) -> Dict[str, bytes]:
    out: Dict[str, bytes] = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for n, oid in enumerate(oids, 1):
            s.sendto(request(oid, n), (host, port))
        end = time.monotonic() + seconds
        waiting = len(oids)
        while waiting and time.monotonic() < end:
            if not select.select([s], [], [], max(0, end - time.monotonic()))[0]:
                break
            try:
                _, oid, val = reply(s.recv(8192))
            except (ValueError, IndexError, OSError):
                continue
            waiting -= 1
            if val is not None:
                out[oid] = val
    except OSError:
        pass
    finally:
        s.close()
    return out


def broadcast(addresses: List[str], seconds: float = 2.0, port: int = 161) -> List[str]:
    """Hosts on the local network that say they are printers."""
    found = []
    socks = []
    for ip in addresses:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            s.bind((ip, 0))
            s.sendto(request(DEVICE_TYPE, 1), ("255.255.255.255", port))
            socks.append(s)
        except OSError:
            s.close()
    end = time.monotonic() + seconds
    try:
        while socks and time.monotonic() < end:
            for s in select.select(socks, [], [], max(0, end - time.monotonic()))[0]:
                try:
                    d, who = s.recvfrom(8192)
                    _, _, val = reply(d)
                except (ValueError, IndexError, OSError):
                    continue
                if val == IS_PRINTER.encode() and who[0] not in found:
                    found.append(who[0])
    finally:
        for s in socks:
            s.close()
    return found
