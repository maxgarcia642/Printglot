"""Waking HP lasers that forget their own software when they are switched off.

The LaserJet 1000, 1005, 1018, 1020, P1005 to P1008 and P1505 were built without memory for
it.  Until the computer has sent HP's firmware again they swallow every job and print nothing.
HP's driver does that, and so does this, with a file the owner has: it belongs to HP, so it
does not come with Printglot.

A printer that is awake names its version in its device ID, as FWVER.
"""
from __future__ import annotations

import gzip
import os
import struct
import time
import zlib

import numpy as np

from .config import Printer
from .errors import PrintglotError, SendFailed, Unreachable
from .langs.pcl import UEL
from .transports.base import Sending, Transport

LARGEST = 16_000_000
_WRAPPED = (b"\xbe\xefAB", UEL)                         # how files begin that can be sent as they are


def read(path: str) -> bytes:
    """HP's file, ready to send: sihp1020.dl or .img from a driver, or hp_laserjet_1020.fw.gz from HPLIP."""
    try:
        with open(path, "rb") as f:
            data = f.read(LARGEST + 1)
        if data[:2] == b"\x1f\x8b":
            with gzip.open(path, "rb") as g:
                data = g.read(LARGEST + 1)
    except (OSError, EOFError, zlib.error) as e:
        raise PrintglotError("The firmware file %s cannot be read (%s)." % (path, getattr(e, "strerror", None) or type(e).__name__))
    if len(data) <= LARGEST and data.startswith(_WRAPPED):
        return data
    if len(data) <= LARGEST and data.startswith(b"\x7fELF"):
        return _program(data)
    if len(data) <= LARGEST and data.startswith(b"20"):
        return UEL + b"@PJL ENTER LANGUAGE=ACL\r\n\x00\xac\xc0\xde" + struct.pack(">I", len(data) - 8) + data + UEL
    raise PrintglotError("%s is not a firmware file for an HP LaserJet. It should be called something like sihp1020.dl, "
                         "sihp1020.img or hp_laserjet_1020.fw.gz." % os.path.basename(path))


def _program(data: bytes) -> bytes:
    """A bare program in the envelope that the printer expects, with its checksum."""
    data += bytes(len(data) % 2)
    body = b"\xc0\xdeABCDEFGH\0\0" + data
    total = int(np.frombuffer(body, "<u2").sum(dtype=np.uint64))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return b"\xbe\xefABCDEFGH" + struct.pack(">I", len(data) + 16) + bytes(3) + body + b"\xff\xff" + struct.pack("<H", ~total & 0xFFFF)


def wake(printer: Printer, link: Transport, ctx: Sending, patience: float = 45.0) -> None:
    """Send the firmware if this printer has a file for it and says that it is missing."""
    path = printer.options.get("firmware")
    if not path:
        return
    did = link.device_id()
    if not did or "FWVER" in did:                       # awake, or no way to tell: better not to disturb it
        return
    data = read(str(path))
    ctx.report("Sending '%s' its firmware, which it forgets when it is switched off." % printer.name)
    try:
        link.send([data], Sending(job=ctx.job, cancel=ctx.cancel, report=ctx.report))
    except SendFailed as e:                             # nothing of the document is out yet, so another try is safe
        raise Unreachable("The printer did not take its firmware. %s" % e)
    end = time.monotonic() + patience
    while time.monotonic() < end:                       # it starts again, and leaves the USB bus for a moment
        ctx.check()
        time.sleep(1.0)
        if "FWVER" in (link.device_id() or {}):
            time.sleep(1.0)
            ctx.report("")
            return
    raise Unreachable("'%s' has been sent its firmware but did not start with it. Is %s the file for exactly this model?"
                      % (printer.name, os.path.basename(str(path))))
