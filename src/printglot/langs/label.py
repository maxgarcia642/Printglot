"""Label printers: Zebra, Eltron, TSC, SATO, Datamax, Brother and Dymo."""
from __future__ import annotations

import base64
import re
import struct
import zlib
from typing import Tuple

import numpy as np

from .. import rle
from ..halftone import ink_bits
from .base import Language, each_copy, flag, number

_LABELS = ("na_index-4x6_4x6in", "oe_4x8-label_4x8in", "oe_4x4-label_4x4in", "oe_4x3-label_4x3in",
           "oe_4x2-label_4x2in", "oe_3x2-label_3x2in", "oe_3x1-label_3x1in",
           "oe_2-25x1-25-label_2.25x1.25in", "oe_2x1-label_2x1in", "iso_a6_105x148mm")


class _Label(Language):
    group = "Label"
    mono_mode = "1"
    dpis = (203, 300, 600)
    default_dpi = 203
    default_media = "na_index-4x6_4x6in"
    media_names = _LABELS

    @staticmethod
    def _gap_dots(printer, dpi) -> int:
        return int(round(number(printer, "gap_mm", 3, 0, 40) * dpi / 25.4))


def _zrun(m) -> str:
    n, c = len(m.group(0)), m.group(1)
    s = ""
    while n >= 400:
        s += "z"
        n -= 400
    if n >= 20:
        s += chr(ord("g") + n // 20 - 1)
        n %= 20
    if n:
        s += chr(ord("G") + n - 1)
    return s + c


def zpl_hex(bits: np.ndarray) -> bytes:
    """ZPL's own compressed hexadecimal, which needs no newer firmware.

    G to Y repeat the next digit 1 to 19 times, g to z repeat it 20 to 400
    times, a comma fills the rest of the line with white, an exclamation mark
    fills it with black, and a colon repeats the line above.
    """
    out = []
    prev = None
    for row in bits:
        h = row.tobytes().hex().upper()
        if h == prev:
            out.append(":")
            continue
        prev = h
        body, tail = h, ""
        white = h.rstrip("0")
        black = h.rstrip("F")
        if len(h) - len(white) >= 2:
            body, tail = white, ","
        elif len(h) - len(black) >= 2:
            body, tail = black, "!"
        out.append(re.sub(r"(.)\1{2,}", _zrun, body) + tail)
    return "".join(out).encode("ascii")


def crc16(data: bytes) -> int:
    """CRC-16/CCITT with a zero start, as ZPL's Z64 format expects."""
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = (crc << 1 ^ 0x1021) & 0xFFFF if crc & 0x8000 else crc << 1 & 0xFFFF
    return crc


class ZPL(_Label):
    id = "zpl"
    title = "Zebra ZPL II"
    examples = "Zebra GK, ZD, ZT, QLn; Honeywell, TSC, Bixolon and Godex in ZPL mode"
    native = ("application/vnd.zebra-zpl", "application/vnd.zebra.zpl")
    options = {"darkness": "0 to 30; leave out to keep the printer's own setting.",
               "media_tracking": "gap, mark or continuous; leave out to keep the printer's own setting.",
               "compress": "acs (default, any printer) or z64 (smaller, needs newer firmware)."}

    def encode(self, pages, job, printer):
        for p in pages:
            bits = ink_bits(p.image)
            h, bw = bits.shape
            yield b"^XA\n^PW%d\n^LL%d\n^LH0,0\n" % (p.width, h)
            track = {"gap": b"^MNY\n", "mark": b"^MNM\n", "continuous": b"^MNN\n"}.get(
                str(printer.options.get("media_tracking", "")).lower(), b"")
            if p.media.is_roll and not track:
                track = b"^MNN\n"
            yield track
            if "darkness" in printer.options:
                yield b"~SD%02d\n" % number(printer, "darkness", 15, 0, 30)
            packed = str(printer.options.get("compress", "acs")).lower() == "z64"
            rows = max(1, 99_999 // bw)              # the most one ^GF field may hold, says Zebra's manual
            for y in range(0, h, rows):
                band = bits[y:y + rows]
                if not band.any():
                    continue
                if packed:
                    b64 = base64.b64encode(zlib.compress(band.tobytes(), 9))
                    data = b":Z64:" + b64 + b":%04X" % crc16(b64)
                else:
                    data = zpl_hex(band)
                yield b"^FO0,%d^GFA,%d,%d,%d," % (y, band.size, band.size, bw) + data + b"^FS\n"
            yield b"^PQ%d,0,0,N\n^XZ\n" % max(1, job.copies)


class EPL2(_Label):
    id = "epl2"
    title = "Eltron EPL2"
    examples = "Zebra LP 2844, TLP 2844, GC420, LP 2824; older UPS and FedEx label printers"
    native = ("application/vnd.eltron-epl",)
    dpis = (203, 300)
    options = {"darkness": "0 to 15.", "gap_mm": "Gap between labels in millimeters (default 3)."}

    def encode(self, pages, job, printer):
        for p in pages:
            bits = ink_bits(p.image)
            h, bw = bits.shape
            yield b"\nN\nq%d\n" % (bw * 8)
            yield b"Q%d,%d\n" % (h, 0 if p.media.is_roll else max(16, self._gap_dots(printer, p.dpi_y)))
            if "darkness" in printer.options:
                yield b"D%d\n" % number(printer, "darkness", 8, 0, 15)
            # One row at a time and no blank rows, as CUPS has long done for these printers.
            blank = ~bits.any(axis=1)
            yield b"".join(b"GW0,%d,%d,1\n" % (y, bw) + (~bits[y]).tobytes() + b"\n"     # here 0 means ink
                           for y in range(h) if not blank[y])
            yield b"P%d\n" % max(1, job.copies)


class TSPL(_Label):
    id = "tspl"
    title = "TSC TSPL"
    examples = "TSC TTP and TE, Rollo, Munbyn, Xprinter XP-4xx, many low-cost shipping-label printers"
    options = {"darkness": "0 to 15.", "gap_mm": "Gap between labels in millimeters (default 3)."}

    def encode(self, pages, job, printer):
        for p in pages:
            bits = ink_bits(p.image)
            h, bw = bits.shape
            wmm, hmm = p.width * 25.4 / p.dpi_x, h * 25.4 / p.dpi_y
            yield b"SIZE %.1f mm,%.1f mm\r\n" % (wmm, hmm)
            yield b"GAP %d mm,0 mm\r\n" % (0 if p.media.is_roll else number(printer, "gap_mm", 3, 0, 40))
            if "darkness" in printer.options:
                yield b"DENSITY %d\r\n" % number(printer, "darkness", 8, 0, 15)
            yield b"DIRECTION 0\r\nCLS\r\n"
            yield b"BITMAP 0,0,%d,%d,0," % (bw, h) + (~bits).tobytes() + b"\r\n"   # here 0 means ink
            yield b"PRINT 1,%d\r\n" % max(1, job.copies)


class CPCL(_Label):
    id = "cpcl"
    title = "CPCL"
    examples = "Zebra QL, RW, MZ and iMZ mobile printers, Comtec, many Bluetooth label printers"

    def encode(self, pages, job, printer):
        for p in pages:
            bits = ink_bits(p.image)
            h, bw = bits.shape
            yield b"! 0 200 200 %d %d\r\nPAGE-WIDTH %d\r\n" % (h, max(1, job.copies), p.width)
            yield b"CG %d %d 0 0 " % (bw, h) + bits.tobytes() + b"\r\n"
            yield (b"" if p.media.is_roll else b"FORM\r\n") + b"PRINT\r\n"


class SBPL(_Label):
    id = "sbpl"
    title = "SATO SBPL"
    examples = "SATO CL, CG, WS4 and M84 series"

    def encode(self, pages, job, printer):
        for p in pages:
            bits = ink_bits(p.image)
            pad = -bits.shape[0] % 8
            if pad:
                bits = np.vstack([bits, np.zeros((pad, bits.shape[1]), np.uint8)])
            h, bw = bits.shape
            yield b"\x1bA\x1bV0001\x1bH0001"
            yield b"\x1bGB%03d%03d" % (bw, h // 8) + bits.tobytes()
            yield b"\x1bQ%d\x1bZ" % max(1, job.copies)


def pcx(bits: np.ndarray, width: int, dpi: int) -> bytes:
    """A one-bit PCX picture, the form Datamax printers load.  In `bits`, 1 means ink."""
    h, bw = bits.shape
    a = ~bits                                        # in PCX, 1 is white
    if width % 8:
        a[:, -1] |= 0xFF >> width % 8
    if bw % 2:
        a = np.hstack([a, np.full((h, 1), 255, np.uint8)])       # rows are an even number of bytes
        bw += 1
    head = struct.pack("<4B6H", 10, 5, 1, 1, 0, 0, width - 1, h - 1, dpi, dpi) + bytes(3) + b"\xff" * 45
    head += struct.pack("<2B2H", 0, 1, bw, 1)
    flat = a.reshape(-1)
    new = np.ones(flat.size, bool)
    new[1:] = flat[1:] != flat[:-1]
    new[::bw] = True                                 # a run may not cross into the next row
    start = np.flatnonzero(new)
    runs = np.diff(start, append=flat.size)
    pieces = (runs + 62) // 63                       # a run byte counts at most 63
    value = np.repeat(flat[start], pieces)
    left = np.repeat(runs, pieces) - 63 * (np.arange(pieces.sum()) - np.repeat(np.cumsum(pieces) - pieces, pieces))
    count = np.minimum(63, left)
    pair = (count > 1) | (value >= 0xC0)             # single small values stand for themselves
    at = np.cumsum(1 + pair) - 1                     # where each value lands
    out = np.empty(int(at[-1]) + 1, np.uint8)
    out[at] = value
    out[at[pair] - 1] = 0xC0 | count[pair]
    return head.ljust(128, b"\0") + out.tobytes()


class DPL(_Label):
    id = "dpl"
    title = "Datamax DPL"
    examples = "Datamax-O'Neil E, H, I, M and W class, and Honeywell label printers in DPL mode"
    options = {"darkness": "1 to 30; leave out to keep the printer's own setting.",
               "media_tracking": "gap or continuous; leave out to keep the printer's own setting."}

    def encode(self, pages, job, printer):
        for p in pages:
            bits = ink_bits(p.image)
            hundredths = lambda dots: int(round(dots * 100.0 / p.dpi_x))
            yield b"\x02n\r\x02M%04d\r\x02KcLW%04d\r" % (max(1800, hundredths(p.height)), hundredths(p.width))
            track = str(printer.options.get("media_tracking", "")).lower()
            if track == "continuous" or p.media.is_roll:
                yield b"\x02c%04d\r" % hundredths(p.height)
            elif track == "gap":
                yield b"\x02e\r"
            if "darkness" in printer.options:
                yield b"\x02KZH%02d\r" % number(printer, "darkness", 10, 1, 30)
            yield b"\x02IDPpage\r" + pcx(bits, p.width, p.dpi_x) + b"\r"
            yield b"\x02L\rD11\rR0000\rA2\r1Y1100000000000page\rQ%04d\rE\r\x02xDGpage\r" % max(1, min(9999, job.copies))


class BrotherQL(Language):
    id = "brother_ql"
    title = "Brother QL raster"
    group = "Label"
    examples = "Brother QL-500 to QL-820NWB (62 mm); QL-1050/1060N/1100 (102 mm, set head_dots 1296)"
    mono_mode = "1"
    dpis = (300,)
    default_dpi = 300
    roll = True
    default_media = "roll_62mm"
    media_names = ("roll_62mm", "roll_50mm", "roll_38mm", "roll_29mm", "roll_12mm",
                   "om_62x100-label_62x100mm", "om_62x29-label_62x29mm", "om_29x90-label_29x90mm")
    options = {"cut": "true cuts after each label.",
               "head_dots": "Dots across the print head: 720 for most models, 1296 for the wide ones."}
    # tape width in mm -> (printable dots, dots left unused on the right)
    TAPE = {12: (106, 29), 29: (306, 6), 38: (413, 12), 50: (554, 12), 54: (590, 0), 62: (696, 12),
            102: (1164, 12)}
    DIE = {(62, 100): 1109, (62, 29): 271, (29, 90): 991}

    def _tape(self, m) -> Tuple[int, int, int]:
        mm = int(round(m.width / 100.0))
        if mm not in self.TAPE:
            mm = min((k for k in self.TAPE if k >= mm), default=62)
        return (mm,) + self.TAPE[mm]

    def target(self, printer, job):
        t = super().target(printer, job)
        t.max_dots = self._tape(t.media)[1]
        return t

    def encode(self, pages, job, printer):
        head = number(printer, "head_dots", 720, 720, 1296)
        pages = list(each_copy(pages, job.copies))
        yield b"\0" * 400 + b"\x1b@"                # the QL-800 series wants 400, older ones fewer
        for i, p in enumerate(pages):
            mm, dots, right = self._tape(p.media)
            img = p.image
            length = 0
            if not p.media.is_roll:
                length = int(round(p.media.height / 100.0))
                want = self.DIE.get((mm, length))
                if want and want != img.height:
                    img = img.resize((img.width, want))
            canvas = np.zeros((img.height, head), np.uint8)
            ink = 1 - np.asarray(img, np.uint8)[:, :dots]
            w = ink.shape[1]
            left = head - dots - right + (dots - w) // 2
            canvas[:, left:left + w] = ink
            bits = np.packbits(canvas[:, ::-1], axis=1)       # the head prints right to left
            n = bits.shape[0]
            kind = 0x0A if p.media.is_roll else 0x0B
            yield b"\x1bia\x01"
            yield (b"\x1biz" + bytes((0xCE if length else 0xC6, kind, mm, length, n & 255, n >> 8 & 255,
                                      n >> 16 & 255, n >> 24 & 255, 0 if i == 0 else 1, 0)))
            if flag(printer, "cut", True):
                yield b"\x1biM\x40\x1biA\x01\x1biK\x08"
            else:
                yield b"\x1biM\x00\x1biK\x00"
            yield b"\x1bid" + (b"\x23\x00" if p.media.is_roll else b"\x00\x00")
            row = bytes((0x67, 0x00, bits.shape[1]))
            yield b"".join(row + r.tobytes() for r in bits)
            yield b"\x1a" if i == len(pages) - 1 else b"\x0c"


class PTouch(Language):
    id = "ptouch"
    title = "Brother P-touch raster"
    group = "Label"
    examples = "Brother PT-P700, PT-P750W, PT-H500, PT-E550W and other 128-dot tape printers"
    mono_mode = "1"
    dpis = (180,)
    default_dpi = 180
    roll = True
    default_media = "roll_24mm"
    media_names = ("roll_24mm", "roll_18mm", "roll_12mm", "roll_9mm", "roll_6mm")
    options = {"cut": "true cuts after each label.", "margin_dots": "Blank tape before and after (default 14)."}
    TAPE = {3.5: 24, 6: 32, 9: 50, 12: 70, 18: 112, 24: 128}

    def _dots(self, m) -> int:
        mm = m.width / 100.0
        return self.TAPE[min(self.TAPE, key=lambda k: abs(k - mm))]

    def target(self, printer, job):
        t = super().target(printer, job)
        t.max_dots = self._dots(t.media)
        t.tape = True
        return t

    def encode(self, pages, job, printer):
        pages = list(each_copy(pages, job.copies))
        yield b"\0" * 100 + b"\x1b@"
        for i, p in enumerate(pages):
            dots = self._dots(p.media)
            canvas = np.zeros((p.height, 128), np.uint8)
            ink = 1 - np.asarray(p.image, np.uint8)[:, :dots]
            left = (128 - dots) // 2 + (dots - ink.shape[1]) // 2
            canvas[:, left:left + ink.shape[1]] = ink
            bits = np.packbits(canvas[:, ::-1], axis=1)
            n = p.height
            mm = int(round(p.media.width / 100.0))
            m = number(printer, "margin_dots", 14, 0, 900)
            yield b"\x1bia\x01\x1biz" + bytes((0x84, 0, mm, 0, n & 255, n >> 8 & 255, n >> 16 & 255, 0,
                                               0 if i == 0 else 1, 0))
            yield b"\x1biM" + (b"\x40" if flag(printer, "cut", True) else b"\0") + b"\x1biK\x08"
            yield b"\x1bid" + bytes((m & 255, m >> 8)) + b"M\x02"
            data, off = rle.pack_rows(bits, "tiff")
            out = []
            used = bits.any(axis=1)
            for k in range(n):
                if not used[k]:
                    out.append(b"Z")
                    continue
                r = data[off[k]:off[k + 1]]
                out.append(b"G" + bytes((len(r) & 255, len(r) >> 8)) + r)
            yield b"".join(out)
            yield b"\x1a" if i == len(pages) - 1 else b"\x0c"


class Dymo(Language):
    id = "dymo"
    title = "Dymo LabelWriter"
    group = "Label"
    examples = ("Dymo LabelWriter 300, 400, 450 and 4XL (set head_dots 1248). "
                "Not the 550 series, which checks its labels.")
    mono_mode = "1"
    dpis = (300,)
    default_dpi = 300
    head_dots = 672
    default_media = "oe_address-label_1.125x3.5in"
    media_names = ("oe_address-label_1.125x3.5in", "oe_2-25x1-25-label_2.25x1.25in", "na_index-4x6_4x6in")
    options = {"head_dots": "Dots across the head: 672 for most models, 1248 for the 4XL."}

    def encode(self, pages, job, printer):
        yield b"\x1b" * 100 + b"\x1b@"
        for p in each_copy(pages, job.copies):
            bits = ink_bits(p.image)
            h, bw = bits.shape
            yield b"\x1bB\x00\x1bD" + bytes((bw,)) + b"\x1bL" + bytes((h >> 8 & 255, h & 255)) + b"\x1be"
            yield b"".join(b"\x16" + r.tobytes() for r in bits)
            yield b"\x1bE"
