"""Dot-matrix and early inkjet languages: Epson ESC/P, ESC/P 2 and IBM Proprinter.

Command formats follow Epson's ESC/P Reference Manual.
"""
from __future__ import annotations

from typing import Iterator

import numpy as np

from .. import rle
from ..halftone import ink_bits, separate
from .base import Language, each_copy, flag


def _columns(bits: np.ndarray, width: int, pins: int) -> np.ndarray:
    """Turn `pins` rows of dots into one group of bytes per column, top pin first."""
    un = np.unpackbits(bits, axis=1)[:, :width]
    if un.shape[0] < pins:
        un = np.vstack([un, np.zeros((pins - un.shape[0], width), np.uint8)])
    return np.packbits(un, axis=0).T.reshape(-1)


def _strike(command: bytes, col: np.ndarray, dpi: int) -> bytes:
    """One line of 8-dot columns, sent as often as the pins need.

    At 240 dpi a pin cannot fire in two neighboring columns, and the printer drops
    the second dot.  So the even columns go in one pass and the odd ones in another.
    """
    last = int(np.flatnonzero(col)[-1]) + 1
    head = b"\r\x1b" + command + bytes((last & 255, last >> 8))
    if dpi < 240:
        return head + col[:last].tobytes() + b"\r"
    out = b""
    for start in (0, 1):
        some = np.zeros(last, np.uint8)
        some[start::2] = col[start:last:2]
        if some.any():
            out += head + some.tobytes()
    return out + b"\r"


class _Matrix(Language):
    group = "Dot matrix"
    mono_mode = "1"
    default_media = "na_letter_8.5x11in"
    options = {"one_way": "true prints left to right only: slower, but columns line up better.",
               "feed": "false for continuous (fanfold) paper that should not eject each page."}

    def _finish(self, printer) -> bytes:
        return b"\x0c" if flag(printer, "feed", True) else b""


class ESCP9(_Matrix):
    id = "escp9"
    title = "Epson ESC/P, 9-pin"
    examples = "Epson MX, FX, LX, RX; Star Gemini, Citizen, Panasonic KX-P1xxx, OKI in Epson mode"
    dpis = (60, 120, 240)
    default_dpi = (120, 72)
    MODES = {60: 0, 120: 1, 240: 3, 72: 5, 90: 6, 80: 4}

    def resolution(self, printer, job=None):
        dx, dy = super().resolution(printer, job)
        dx = dx if dx in self.MODES else 120
        # Vertical dots are 1/72 inch apart; 144 and 216 are made by tiny feeds.
        dy = 216 if dy >= 216 or (job and job.quality == 5) else (144 if dy == 144 else 72)
        return dx, dy

    def encode(self, pages, job, printer):
        yield b"\x1b@"
        if flag(printer, "one_way"):
            yield b"\x1bU1"
        for p in each_copy(pages, job.copies):
            yield b"\x1bC\x00" + bytes((min(22, max(1, int(round(p.media.height_in)))),))
            passes = p.dpi_y // 72
            step = 216 // p.dpi_y                    # feeds are counted in 1/216 inch
            bits = ink_bits(p.image)
            mode = self.MODES.get(p.dpi_x, 1)
            owed = 0
            for y in range(0, bits.shape[0], 8 * passes):
                band = bits[y:y + 8 * passes]
                for k in range(passes):
                    part = band[k::passes]
                    if part.any():
                        yield from self._feed(owed)
                        owed = 0
                        yield _strike(b"*" + bytes((mode,)), _columns(part, p.width, 8), p.dpi_x)
                    owed += step
                owed += 24 - passes * step
            yield self._finish(printer)
        yield b"\x1b@"

    @staticmethod
    def _feed(units: int) -> Iterator[bytes]:
        while units > 0:
            n = min(255, units)
            yield b"\x1bJ" + bytes((n,))
            units -= n


class ESCP24(_Matrix):
    id = "escp24"
    title = "Epson ESC/P, 24-pin"
    examples = "Epson LQ and SQ, NEC Pinwriter, Panasonic KX-P2xxx, Fujitsu DL, OKI in Epson mode"
    dpis = (180,)
    default_dpi = 180

    def encode(self, pages, job, printer):
        yield b"\x1b@"
        if flag(printer, "one_way"):
            yield b"\x1bU1"
        for p in each_copy(pages, job.copies):
            yield b"\x1bC\x00" + bytes((min(22, max(1, int(round(p.media.height_in)))),))
            bits = ink_bits(p.image)
            owed = 0
            for y in range(0, bits.shape[0], 24):
                band = bits[y:y + 24]
                if band.any():
                    while owed > 0:                  # ESC J counts 1/180 inch on 24-pin heads
                        n = min(255, owed)
                        yield b"\x1bJ" + bytes((n,))
                        owed -= n
                    col = _columns(band, p.width, 24)
                    last = int(np.flatnonzero(col)[-1]) // 3 + 1
                    yield b"\r\x1b*\x27" + bytes((last & 255, last >> 8)) + col[:last * 3].tobytes() + b"\r"
                owed += 24
            yield self._finish(printer)
        yield b"\x1b@"


class Proprinter(_Matrix):
    id = "proprinter"
    title = "IBM Proprinter"
    examples = "IBM Proprinter and Graphics Printer, Lexmark Forms Printer, OKI and TallyGenicom in IBM mode"
    dpis = (60, 120, 240)
    default_dpi = (120, 72)
    CODES = {60: b"K", 120: b"L", 240: b"Z"}

    def resolution(self, printer, job=None):
        dx, _ = super().resolution(printer, job)
        return (dx if dx in self.CODES else 120), 72

    def encode(self, pages, job, printer):
        yield b"\x1b3\x18"                           # 24/216 inch per line: 8 dots at 72 dpi
        for p in each_copy(pages, job.copies):
            yield b"\x1bC\x00" + bytes((min(22, max(1, int(round(p.media.height_in)))),))
            bits = ink_bits(p.image)
            code = self.CODES.get(p.dpi_x, b"L")
            lines = 0
            for y in range(0, bits.shape[0], 8):
                band = bits[y:y + 8]
                if band.any():
                    yield b"\n" * lines
                    lines = 0
                    yield _strike(code, _columns(band, p.width, 8), p.dpi_x)
                lines += 1
            yield self._finish(printer)
        yield b"\x1b2"


class ESCP2(Language):
    id = "escp2"
    title = "Epson ESC/P 2 raster"
    group = "Inkjet"
    examples = "Epson Stylus Color and Photo, LQ-570 and later 24-pin, and Epson-compatible inkjets"
    mono_mode = "1"
    color_mode = "RGB"
    dpis = (180, 360)
    default_dpi = 360
    options = {"microweave": "true reduces banding on Stylus printers; false for dot matrix."}
    # ESC r codes.  Epson's manual says to lay yellow down first, black last.
    INK = (4, 1, 2, 0)                               # yellow, magenta, cyan, black

    def encode(self, pages, job, printer):
        yield b"\x1b@"
        for p in each_copy(pages, job.copies):
            yield from self._page(p, printer)
        yield b"\x1b@"

    def _page(self, p, printer):
        dpi = p.dpi_x
        unit = 3600 // dpi
        n = p.height
        bottom = n
        yield b"\x1b@\x1b(G\x01\x00\x01"
        yield b"\x1b(U\x01\x00" + bytes((unit,))
        rows = 24
        if flag(printer, "microweave"):
            yield b"\x1b(i\x01\x00\x01"
            rows = 1                                 # the only height Epson allows with MicroWeave
        yield b"\x1b(C\x02\x00" + bytes((n & 255, n >> 8 & 255))
        yield b"\x1b(c\x04\x00\x00\x00" + bytes((bottom & 255, bottom >> 8 & 255))
        color = p.image.mode == "RGB"
        planes = separate(p.image, "diffuse", dpi)[::-1] if color else [p.image]
        bits = [ink_bits(x) for x in planes]
        bw = bits[0].shape[1]
        at = 0
        for y in range(0, n, rows):
            wrote = False
            for k, b in enumerate(bits):
                band = b[y:y + rows]
                if not band.any():
                    continue
                if not wrote:
                    if y > at:                       # move down, in units of one dot
                        d = y - at
                        yield b"\x1b(v\x02\x00" + bytes((d & 255, d >> 8 & 255))
                        at = y
                    wrote = True
                if band.shape[0] < rows:
                    band = np.vstack([band, np.zeros((rows - band.shape[0], bw), np.uint8)])
                data, _ = rle.pack_rows(band, "tiff")
                if color:
                    yield b"\x1br" + bytes((self.INK[k],))
                yield b"\r\x1b." + bytes((1, unit, unit, rows, p.width & 255, p.width >> 8)) + data
            if wrote:
                yield b"\r"
        yield b"\x0c"


class Commodore(Language):
    """Seven pins to a byte, the top one in the lowest bit, with the highest bit always set."""
    id = "commodore"
    title = "Commodore 7-pin graphics"
    group = "Impact"
    examples = "Commodore MPS-801, MPS-803 and VIC-1525, and printers that imitate them on Commodore's serial bus"
    dpis = (60,)
    default_dpi = (60, 72)
    options = {"model": "803 (default), or 801 for the MPS-801 and VIC-1525, which feed the paper a little further."}
    HEAD = 480

    def resolution(self, printer, job=None):
        return 60, 63 if str(printer.options.get("model", "803")).strip() in ("801", "1525") else 72

    def encode(self, pages, job, printer):
        left = 0.0                                           # paper owed by earlier pages, in dots
        for p in each_copy(pages, job.copies):
            un = np.unpackbits(ink_bits(p.image), axis=1)[:, :p.width]
            aside = max(0, (p.width - self.HEAD) // 2)       # the head covers the middle 8 inches
            un = un[:, aside:aside + self.HEAD]
            left += len(un)
            un = np.vstack([un, np.zeros((-len(un) % 7, un.shape[1]), np.uint8)])
            out = [b"\x08"]
            lines = int(round(left / 7))
            left -= 7 * lines
            for y in range(lines):
                cols = np.packbits(un[7 * y:7 * y + 7], axis=0, bitorder="little")
                used = np.flatnonzero(cols.any(axis=0)) if cols.size else np.zeros(0, int)
                out.append(((cols[0, :used[-1] + 1] | 0x80).tobytes() if used.size else b"") + b"\r")
            yield b"".join(out) + b"\x0f"


class ImageWriter(Language):
    id = "imagewriter"
    title = "Apple ImageWriter / C.Itoh 8510"
    group = "Impact"
    examples = "Apple ImageWriter, ImageWriter II, ImageWriter LQ and DMP; C.Itoh 8510 and 1550; NEC PC-8023"
    dpis = (160,)
    default_dpi = (160, 144)
    options = {"mode": "dense (default, two passes), fast (72 dots per inch down the page), lq for the ImageWriter LQ, "
                       "or citoh for a C.Itoh 8510."}

    def _mode(self, printer) -> str:
        m = str(printer.options.get("mode", "dense")).lower()
        return m if m in ("dense", "fast", "lq", "citoh") else "dense"

    def resolution(self, printer, job=None):
        return {"dense": (160, 144), "lq": (320, 216)}.get(self._mode(printer), (160, 72))

    def encode(self, pages, job, printer):
        mode = self._mode(printer)
        pins = 24 if mode == "lq" else 8
        count = b"\x1bC%04d" if mode == "lq" else b"\x1bG%04d"
        for p in each_copy(pages, job.copies):
            un = np.unpackbits(ink_bits(p.image), axis=1)[:, :p.width]
            high = 3 * 8 if mode == "lq" else 16 if mode == "dense" else 8
            un = np.vstack([un, np.zeros((-len(un) % high, un.shape[1]), np.uint8)])
            yield b"\r\x1b>\x1bT16\x1bP" + (b"\x1ba3" if mode == "lq" else b"")

            def pass_of(rows):
                """Eight pins to a byte, the top pin in the lowest bit; nothing for a blank pass."""
                cols = np.packbits(rows, axis=0, bitorder="little").T
                used = np.flatnonzero(cols.any(axis=1))
                if not used.size:
                    return b""
                cols = cols[:used[-1] + 1]
                if mode == "citoh":                          # it counts in groups of eight columns
                    cols = np.vstack([cols, np.zeros((-len(cols) % 8, 1), np.uint8)])
                    return b"\x1bg%03d" % (len(cols) // 8) + cols.tobytes()
                return count % len(cols) + cols.tobytes()
            out = []
            for y in range(0, len(un), high):
                if mode == "dense":                          # the second pass sits half a dot lower
                    out.append(pass_of(un[y:y + 16:2]) + b"\r\x1bT01\n" + pass_of(un[y + 1:y + 16:2]) + b"\r\x1bT15\n")
                else:
                    out.append(pass_of(un[y:y + pins]) + b"\r\n")
            yield b"".join(out)
            yield b"\x1bT16\x0c"
        yield b"\x1b<\x1bE"
