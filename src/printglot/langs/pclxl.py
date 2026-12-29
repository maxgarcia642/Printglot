"""PCL XL, sold as PCL 6: compact binary pages for office lasers."""
from __future__ import annotations

import io
import struct

import numpy as np

from .. import rle
from ..page import SHORT_EDGE
from .base import Language, ascii_name, flag
from .pcl import UEL


def _ub(v, attr):
    return struct.pack("<BBBB", 0xC0, v, 0xF8, attr)


def _us(v, attr):
    return struct.pack("<BHBB", 0xC1, v, 0xF8, attr)


def _usxy(x, y, attr):
    return struct.pack("<BHHBB", 0xD1, x, y, 0xF8, attr)


def _realxy(x, y, attr):
    return struct.pack("<BffBB", 0xD5, x, y, 0xF8, attr)


class PCLXL(Language):
    id = "pclxl"
    title = "PCL 6 / PCL XL"
    examples = "Many office lasers: HP, Xerox, Ricoh, Canon, Konica Minolta, Samsung, Brother"
    native = ("application/vnd.hp-pclxl",)
    color_mode = "RGB"
    dpis = (300, 600, 1200)
    default_dpi = 600
    duplex = True
    options = {"jpeg": "Set false for a monochrome printer that rejects compressed photos."}

    def is_color(self, printer, job):
        return printer.color is True and job.color != "monochrome"

    def encode(self, pages, job, printer):
        jpeg = flag(printer, "jpeg", True)
        yield UEL + b'@PJL JOB NAME="%s"\r\n@PJL ENTER LANGUAGE=PCLXL\r\n' % ascii_name(job.title)
        yield b") HP-PCL XL;2;0;Comment Printglot\n"
        started = False
        side = 0
        for p in pages:
            if not started:
                # One unit is one dot, so positions are exact.
                yield (_ub(0, 0x86) + _usxy(p.dpi_x, p.dpi_y, 0x89) + _ub(3, 0x8F) + b"\x41"
                       + _ub(0, 0x88) + _ub(1, 0x82) + b"\x48")
                started = True
            yield self._begin(p, job, side)
            side += 1
            yield _usxy(0, 0, 0x2A) + b"\x75"
            yield from self._image(p, jpeg)
            yield _us(max(1, min(999, job.copies)), 0x31) + b"\x44"
        if started:
            yield b"\x49\x42"
        yield UEL + b"@PJL EOJ\r\n" + UEL

    def _begin(self, p, job, side):
        m = p.media
        s = _ub(0, 0x28)
        if m.pclxl is not None:
            s += _ub(m.pclxl, 0x25)
        else:
            s += _realxy(m.width_in, m.height_in, 0x2F) + _ub(0, 0x30)
        s += _ub(1, 0x26)
        if job.duplex:
            s += _ub(0 if job.sides == SHORT_EDGE else 1, 0x35) + _ub(side % 2, 0x36)
        else:
            s += _ub(0, 0x34)
        return s + b"\x43"

    def _image(self, p, jpeg):
        img = p.image
        w, h = img.size
        rgb = img.mode == "RGB"
        yield _ub(2 if rgb else 1, 0x03) + b"\x6A"
        if img.mode == "1":
            a = np.frombuffer(img.tobytes(), np.uint8).reshape(h, (w + 7) // 8)
        else:
            a = np.asarray(img).reshape(h, -1)
        pad = -a.shape[1] % 4
        # Each band is an image of its own.  Printers may refuse a change of
        # compression inside one image, and this lets every band pick the best.
        for y in range(0, h, 128):
            band = a[y:y + 128]
            n = band.shape[0]
            if (band == 255).all():
                continue
            if pad:
                band = np.pad(band, ((0, 0), (0, pad)), constant_values=255)
            data, _ = rle.pack_rows(band, "tiff")
            comp = 1
            if img.mode != "1" and jpeg and len(data) > 4096:
                b = io.BytesIO()
                img.crop((0, y, w, y + n)).save(b, "JPEG", quality=92, subsampling=0)
                if b.tell() < len(data):
                    data, comp = b.getvalue(), 2
            yield (_usxy(0, y, 0x4C) + b"\x6B"
                   + _ub(0, 0x64) + _ub(2 if img.mode != "1" else 0, 0x62) + _us(w, 0x6C) + _us(n, 0x6B)
                   + _usxy(w, n, 0x67) + b"\xB0"
                   + _us(0, 0x6D) + _us(n, 0x63) + _ub(comp, 0x65) + b"\xB1"
                   + b"\xFA" + struct.pack("<I", len(data)) + data + b"\xB2")
