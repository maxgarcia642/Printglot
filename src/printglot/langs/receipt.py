"""Receipt printers: ESC/POS (Epson TM and its many clones), Star, and the two forms that printers fetch from a server."""
from __future__ import annotations

import base64
import io

import numpy as np
from PIL import Image

from ..halftone import ink_bits
from .base import Language, each_copy, flag


class _Receipt(Language):
    group = "Receipt"
    mono_mode = "1"
    roll = True
    head_dots = 576
    default_media = "roll_80mm"
    media_names = ("roll_80mm", "roll_58mm")

    def target(self, printer, job):
        t = super().target(printer, job)
        if not printer.options.get("head_dots") and t.media.width <= 6000:
            t.max_dots = 384                         # what printers for 58 mm paper have
        return t


class ESCPOS(_Receipt):
    id = "escpos"
    title = "ESC/POS receipt"
    examples = "Epson TM-T20/T88, Bixolon, Citizen CT, Rongta, Xprinter, most 58 and 80 mm printers"
    dpis = (180, 203)
    default_dpi = 203
    options = {"head_dots": "Dots across the head: 576 for 80 mm paper, 384 for 58 mm, 512 for 180 dpi Epson.",
               "cut": "true cuts the paper after each page.",
               "drawer": "true opens the cash drawer before printing.",
               "old": "true uses the older bit-image command for printers that print garbage otherwise."}

    def encode(self, pages, job, printer):
        yield b"\x1b@"
        if flag(printer, "drawer"):
            yield b"\x1bp\x00\x32\xfa"
        for p in each_copy(pages, job.copies):
            bits = ink_bits(p.image)
            h, bw = bits.shape
            if flag(printer, "old"):
                from .escp import _columns
                yield b"\x1b3\x18"
                for y in range(0, h, 24):
                    col = _columns(bits[y:y + 24], p.width, 24)
                    yield b"\x1b*\x21" + bytes((p.width & 255, p.width >> 8)) + col.tobytes() + b"\n"
                yield b"\x1b2"
            else:
                # Small blocks, because cheap printers have tiny buffers.
                for y in range(0, h, 128):
                    n = min(128, h - y)
                    yield b"\x1dv0\x00" + bytes((bw & 255, bw >> 8, n & 255, n >> 8)) + bits[y:y + n].tobytes()
            if flag(printer, "cut", True):
                yield b"\x1dVB\x00"
            else:
                yield b"\x1bd\x04"


class Star(_Receipt):
    id = "starprnt"
    title = "StarPRNT / Star raster"
    examples = "Star TSP100/143, TSP650II, mC-Print, SM-L"
    dpis = (203,)
    default_dpi = 203
    options = {"head_dots": "Dots across the head: 576 for 80 mm paper, 384 for 58 mm.",
               "cut": "true cuts the paper after each page.",
               "mode": "raster for TSP100/TSP650 (default) or prnt for mC-Print and SM-L."}

    def encode(self, pages, job, printer):
        if str(printer.options.get("mode", "raster")).lower() == "prnt":
            return self._prnt(pages, job, printer)
        return self._raster(pages, job, printer)

    @staticmethod
    def _raster(pages, job, printer):
        """Commands in the order Star's own CUPS driver sends them.

        ESC FF ends a page and EOT ends the document. Without them nothing is cut.
        """
        cut = b"13" if flag(printer, "cut", True) else b"1"
        yield b"\x1b@\x1b*rR\x1b*rA\x1b*rP0\x00\x1b*rF" + cut + b"\x00\x1b*rE" + cut + b"\x00"
        for p in each_copy(pages, job.copies):
            yield b"\x00"
            blank = 0
            for row in ink_bits(p.image):
                if not row.any():
                    blank += 1
                    continue
                if blank:
                    yield b"\x1b*rY%d\x00" % blank
                    blank = 0
                r = row.tobytes().rstrip(b"\0")
                yield b"b" + bytes((len(r) & 255, len(r) >> 8)) + r
            yield b"\x1b*rY1\x00\x1b\x0c"
        yield b"\x04\x1b*rB"

    @staticmethod
    def _prnt(pages, job, printer):
        yield b"\x1b@"
        for p in each_copy(pages, job.copies):
            bits = ink_bits(p.image)
            h, bw = bits.shape
            for y in range(0, h, 128):
                n = min(128, h - y)
                yield (b"\x1b\x1dS\x01" + bytes((bw & 255, bw >> 8, n & 255, n >> 8)) + b"\x00"
                       + bits[y:y + n].tobytes())
            yield b"\x1bd\x03" if flag(printer, "cut", True) else b"\x1ba\x04"


class EposXML(_Receipt):
    id = "epos"
    title = "Epson ePOS-Print XML"
    examples = "Epson TM-i printers, TM-T88VI and VII, TM-m30 and TM-m50 that fetch jobs with Server Direct Print"
    dpis = (180, 203)
    default_dpi = 203
    options = {"head_dots": ESCPOS.options["head_dots"], "cut": "true cuts the paper after each page."}

    def encode(self, pages, job, printer):
        yield b'<epos-print xmlns="http://www.epson-pos.com/schemas/2011/03/epos-print">'
        for p in each_copy(pages, job.copies):
            bits = ink_bits(p.image)
            for y in range(0, len(bits), 1024):
                part = bits[y:y + 1024]
                yield (b'<image width="%d" height="%d" color="color_1" mode="mono">' % (part.shape[1] * 8, len(part))
                       + base64.b64encode(part.tobytes()) + b"</image>")
            yield b'<cut type="feed"/>' if flag(printer, "cut", True) else b'<feed line="4"/>'
        yield b"</epos-print>"


class PNG(_Receipt):
    id = "png"
    title = "PNG picture"
    examples = "Star mC-Print, mC-Label3, TSP100IV and TSP650II that fetch jobs with CloudPRNT"
    dpis = (203,)
    default_dpi = 203
    native = ("image/png",)
    options = {"head_dots": "Dots across the head: 576 for 80 mm paper, 384 for 58 mm."}

    def encode(self, pages, job, printer):
        rows = [np.asarray(p.image, bool) for p in each_copy(pages, job.copies)]     # one job is one picture, so stack them
        f = io.BytesIO()
        Image.fromarray(np.vstack(rows)).save(f, "PNG")
        yield f.getvalue()
