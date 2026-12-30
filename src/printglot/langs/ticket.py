"""More label, tag and ticket printers: Boca, Toshiba TEC, cab, Intermec and Dymo's tape machines."""
from __future__ import annotations

import struct

import numpy as np

from ..errors import SendFailed
from ..halftone import ink_bits
from ..talk import Step
from .base import Language, each_copy, flag, number
from .escp import _columns
from .label import _Label


class FGL(_Label):
    id = "fgl"
    title = "FGL (tickets)"
    group = "Ticket"
    examples = "Boca Lemur, Mini, Micro and Ghostwriter; Practical Automation ITX and LTX; other printers in FGL or BOCA mode"
    dpis = (203, 300, 305, 600)
    # A ticket lies on its side: its long edge runs with the paper.
    default_media = "oe_ticket_5.5x2in"
    media_names = ("oe_ticket_5.5x2in", "oe_ticket-wide_8x3.25in", "oe_ticket-short_4x2in", "om_ticket_150x80mm",
                   "om_wristband_250x25mm")
    options = {"cut": "false leaves the tickets in one strip.", "darkness": "-5 to 5; leave out to keep the printer's own setting."}

    def encode(self, pages, job, printer):
        cut = b"<p>" if flag(printer, "cut", True) else b"<q>"
        if "darkness" in printer.options:
            yield b"<lve%d>" % number(printer, "darkness", 0, -5, 5)
        for p in each_copy(pages, job.copies):
            bits = ink_bits(p.image)
            for y in range(0, bits.shape[0], 8):             # strips of eight rows, one byte to a column
                strip = _columns(bits[y:y + 8], p.width, 8).reshape(-1)
                used = np.flatnonzero(strip)
                if used.size:
                    a, b = int(used[0]), int(used[-1]) + 1
                    yield b"<RC%d,%d><G%d>" % (y, a, b - a) + strip[a:b].tobytes()
            yield cut


def topix(rows: np.ndarray) -> "tuple[bytes, int]":
    """As many rows as fit in one packed picture, the way Toshiba TEC packs them, and how many that was.

    Each row is compared with the one above.  Only bytes that differ are sent, below three
    levels of bytes whose bits say which of the next level follow.
    """
    h = min(len(rows), 4096)
    full = np.zeros((h, 512), np.uint8)
    full[:, :rows.shape[1]] = rows[:h]
    full[1:] ^= full[:-1].copy()
    cells = full.reshape(h, 8, 8, 8)
    low = np.packbits(cells != 0, axis=3)                    # h, 8, 8, 1
    middle = np.packbits(low[..., 0] != 0, axis=2)           # h, 8, 1
    top = np.packbits(middle[..., 0] != 0, axis=1)           # h, 1
    line = np.concatenate([low, cells], axis=3).reshape(h, 8, 72)
    line = np.concatenate([middle, line], axis=2).reshape(h, 584)
    keep = np.concatenate([np.ones((h, 1), bool), line != 0], axis=1)
    line = np.concatenate([top, line], axis=1)
    ends = np.cumsum(keep.sum(axis=1))
    n = int(np.searchsorted(ends, 65000, side="right"))
    return line[:n][keep[:n]].tobytes(), n


class TPCL(_Label):
    id = "tpcl"
    title = "Toshiba TEC TPCL"
    examples = "Toshiba TEC B-EV4, B-FV4, B-SA4, B-SX, BA400, B-852, B-EX and newer models that are not set to ZPL"
    dpis = (203, 300, 305, 600)
    options = {"darkness": "-10 to 10; leave out to keep the printer's own setting.",
               "gap_mm": "Gap between labels in millimeters (default 3).",
               "media_tracking": "gap (default), mark or continuous.", "transfer": "true when a ribbon is fitted.",
               "speed": "Print speed, 1 to 9 as in the printer's manual (default 3).", "cut": "true cuts after each label.",
               "graphics": "packed (default) or plain, for printers that do not know Toshiba's compression."}

    def encode(self, pages, job, printer):
        track = str(printer.options.get("media_tracking", "")).lower()
        plain = str(printer.options.get("graphics", "")).lower() == "plain"
        for p in pages:
            bits = ink_bits(p.image)
            h, bw = bits.shape
            tenths = lambda dots, dpi: int(round(dots * 254.0 / dpi))
            wide, high = tenths(p.width, p.dpi_x), tenths(h, p.dpi_y)
            endless = p.media.is_roll or track == "continuous"
            gap = 0 if endless else number(printer, "gap_mm", 3, 0, 40) * 10
            yield b"{D%04d,%04d,%04d|}\n" % (min(9999, high + gap), min(9999, wide), min(9999, high))
            if "darkness" in printer.options:
                yield b"{AY;%+03d,%d|}\n" % (number(printer, "darkness", 0, -10, 10), 0 if flag(printer, "transfer") else 1)
            yield b"{C|}\n"
            if plain:
                yield b"{SG;0000,0000,%04d,%04d,1," % (bw * 8, h) + bits.tobytes() + b"|}\n"
            else:
                y = 0
                while y < h:
                    data, n = topix(bits[y:])
                    if bits[y:y + n].any():
                        at = b"%04dD" % y if y else b"0000"
                        yield b"{SG;0000,%s,%04d,%04d,3," % (at, bw * 8, 300) + struct.pack(">H", len(data)) + data + b"|}\n"
                    y += n
            sensor = 0 if endless else 1 if track == "mark" else 2
            yield b"{XS;I,%04d,%03d%dC%d%d00|}\n" % (min(9999, max(1, job.copies)), 1 if flag(printer, "cut") else 0, sensor,
                                                     number(printer, "speed", 3, 1, 9), 1 if flag(printer, "transfer") else 0)


def bmp(bits: np.ndarray, width: int, dpi: int) -> bytes:
    """A one-bit BMP picture.  In `bits`, 1 means ink; in the file 1 means white, and the last row comes first."""
    h, bw = bits.shape
    row = (width + 31) // 32 * 4
    a = np.zeros((h, row), np.uint8)
    a[:, :bw] = ~bits
    if width % 8:
        a[:, bw - 1] &= 0xFF << 8 - width % 8 & 0xFF
    data = a[::-1].tobytes()
    meter = int(round(dpi / 0.0254))
    return (struct.pack("<2sIHHI", b"BM", 62 + len(data), 0, 0, 62)
            + struct.pack("<IiiHHIIiiII", 40, width, h, 1, 1, 0, len(data), meter, meter, 2, 0) + b"\0\0\0\0\xff\xff\xff\0" + data)


class JScript(_Label):
    id = "jscript"
    title = "cab JScript"
    examples = "cab SQUIX, MACH 4S, EOS, A+, Hermes and XC; older cab Apollo"
    dpis = (203, 300, 600)
    default_dpi = 300
    options = {"darkness": "Heat, -20 to 20, sent together with speed.", "speed": "Print speed in mm/s; leave out for the printer's own.",
               "gap_mm": "Gap between labels in millimeters (default 3).", "media_tracking": "gap (default), mark or continuous.",
               "cut": "true cuts after each label."}

    def encode(self, pages, job, printer):
        track = str(printer.options.get("media_tracking", "")).lower()
        for i, p in enumerate(pages):
            bits = ink_bits(p.image)
            wide, high = p.width * 25.4 / p.dpi_x, p.height * 25.4 / p.dpi_y
            name = b"PG%05d" % (i % 100000)
            yield b"d BMP;" + name + b"\r\n\x1b." + bmp(bits, p.width, p.dpi_x).replace(b"\x1b", b"\x1b\x1b") + b"\x1b.\r\n"
            yield b"m m\r\nJ\r\n"
            if "speed" in printer.options:
                yield b"H %d" % number(printer, "speed", 100, 30, 300)
                yield (b",%d" % number(printer, "darkness", 0, -20, 20) if "darkness" in printer.options else b"") + b"\r\n"
            endless = p.media.is_roll or track == "continuous"
            kind = b"e" if endless else b"l2" if track == "mark" else b"l1"
            step = high + (0 if endless else number(printer, "gap_mm", 3, 0, 40))
            yield b"S %s;0,0,%.2f,%.2f,%.2f\r\n" % (kind, high, step, wide)
            if flag(printer, "cut"):
                yield b"C 1\r\n"
            yield b"I 0,0,0;" + name + b"\r\nA %d\r\ne IMG;" % max(1, job.copies) + name + b"\r\n"


def _ipl_number(n: int) -> bytes:
    return bytes((0x80 | n,)) if n < 128 else bytes((0x40 | n >> 7, 0x80 | n & 0x7F))


def ipl_row(row: np.ndarray) -> bytes:
    """One line of dots for Intermec's direct graphics: runs of black and white, or seven dots to a byte."""
    dots = np.unpackbits(row)
    last = np.flatnonzero(dots)
    if not last.size:
        return b"\x26" + _ipl_number(1)                      # an empty line has to hold something
    dots = dots[:last[-1] + 1]
    edges = np.concatenate(([0], np.flatnonzero(dots[1:] != dots[:-1]) + 1, [dots.size]))
    runs = (b"\x25" if dots[0] else b"\x26") + b"".join(_ipl_number(n) for n in np.diff(edges).tolist())
    sevens = np.zeros((dots.size + 6) // 7 * 7, np.uint8)
    sevens[:dots.size] = dots
    raw = b"\x27" + (np.packbits(sevens.reshape(-1, 7), axis=1, bitorder="little")[:, 0] | 0x80).tobytes()
    return min(runs, raw, key=len)


class IPL(_Label):
    id = "ipl"
    title = "Intermec IPL"
    examples = "Intermec EasyCoder 3400, 3440, 4420, 4440, PD41 and PM4i with IPL firmware"
    dpis = (203, 300, 406)
    options = {"darkness": "0 to 10; the printer keeps this setting."}

    def encode(self, pages, job, printer):
        def say(data: bytes) -> bytes:
            return b"\x02" + data + b"\x03"
        yield say(b"\x1bC")
        if "darkness" in printer.options:
            yield say(b"\x0fd%d" % number(printer, "darkness", 5, 0, 10))
        yield say(b"\x1bP") + say(b"E3;F3;") + say(b"R")         # an empty label to hang the picture on
        for p in each_copy(pages, job.copies):
            bits = ink_bits(p.image).copy()
            used = np.flatnonzero(bits.any(axis=1))
            bits = bits[:used[-1] + 1] if used.size else bits[:1]
            bits[0, 0] |= 0x80                                   # it would drop blank lines at the top, so hold them with one dot
            out = bytearray(b"\x1bg0\x21" + _ipl_number(0) + _ipl_number(max(0, p.width - 1)))
            same = np.flatnonzero(np.concatenate(([True], (bits[1:] != bits[:-1]).any(axis=1), [True])))
            for a, b in zip(same[:-1].tolist(), same[1:].tolist()):
                out += ipl_row(bits[a]) + b"\x22"
                n = b - a - 1
                while n > 0:
                    out += b"\x24" + _ipl_number(min(n, 8191))
                    n -= 8191
            out += b"\x28"
            yield say(b"\x1bE3\x18")
            yield b"".join(say(bytes(out[i:i + 250])) for i in range(0, len(out), 250))     # more than 255 bytes would jam it
            yield say(b"\x17")


# ---------------------------------------------------------------- Dymo tape machines

class _DymoTape(Language):
    group = "Label"
    mono_mode = "1"
    roll = True

    def target(self, printer, job):
        t = super().target(printer, job)
        t.max_dots = self._dots(t.media)
        t.tape, t.wide = True, 270
        return t


class DymoTape(_DymoTape):
    id = "dymo_lm"
    title = "Dymo LabelManager"
    examples = "Dymo LabelManager PnP, PC, PC II, 280, 420P and Wireless PnP, LabelPOINT 350, MobileLabeler"
    dpis = (180, 300)
    default_dpi = 180
    default_media = "roll_12mm"
    media_names = ("roll_12mm", "roll_19mm", "roll_24mm", "roll_9mm", "roll_6mm")
    options = {"margin_dots": "Blank tape after a label, so that all of it clears the cutter (default 57, which is 8 mm).",
               "cut": "true cuts the tape, on models with a motor cutter."}

    @staticmethod
    def _dots(m) -> int:
        return int(m.width / 100.0 * 8 / 12) * 8

    def encode(self, pages, job, printer):
        spare = number(printer, "margin_dots", 57, 0, 1000)
        for p in each_copy(pages, job.copies):
            bits = ink_bits(p.image)
            yield b"\x1bC\0\x1bD" + bytes((bits.shape[1],))
            for y in range(0, len(bits), 64):                    # its memory is small, so ask how it does now and then
                yield b"".join(b"\x16" + r.tobytes() for r in bits[y:y + 64])
                if y + 64 < len(bits):
                    yield Step(b"\x1bA", wait=lambda said: bool(said), timeout=5)
            yield b"\x1bD\0" + b"\x16" * spare if spare else b""
            yield b"\x1bE" if flag(printer, "cut") else b""
            yield Step(b"\x1bA", wait=lambda said: bool(said), timeout=10)


class LetraTag(_DymoTape):
    id = "letratag"
    title = "Dymo LetraTag 200B"
    examples = "Dymo LetraTag 200B, over Bluetooth Low Energy"
    dpis = (100,)
    default_dpi = (100, 200)                                 # its dots are twice as high as they are long
    default_media = "roll_12mm"
    media_names = ("roll_12mm",)

    @staticmethod
    def _dots(m) -> int:
        return 30

    @staticmethod
    def _done(said: bytes) -> bool:
        for i in range(len(said) - 2):
            if said[i:i + 2] == b"\x1bR":
                if said[i + 2] in (2, 4, 5, 6, 7):
                    raise SendFailed({6: "The label maker's battery is too low.", 7: "The label maker has no tape cassette."}.get(
                        said[i + 2], "The label maker could not print the label."))
                if said[i + 2] == 3:
                    return True
        return said.count(b"\x1bR") > 1                          # the first answer only says that the job arrived

    def encode(self, pages, job, printer):
        for p in each_copy(pages, job.copies):
            dots = ~np.asarray(p.image, bool)[:, :30]
            # Four bytes to a line across the tape: the last byte comes first, and the first dot stays free.
            line = np.zeros((len(dots), 32), np.uint8)
            line[:, 1:1 + dots.shape[1]] = dots[:, ::-1]
            data = np.packbits(line, axis=1)[:, ::-1].tobytes()
            body = (b"\x1bs\x9a\x02\0\0" + b"\x1bD\x01\x02" + struct.pack("<II", len(dots), 32) + data + b"\x1bE\x1bA\x1bQ")
            head = b"\xff\xf0\x12\x34" + struct.pack("<I", len(body))
            yield Step(head + bytes((sum(head) & 255,)))
            parts = [body[i:i + 500] for i in range(0, len(body), 500)]
            for i, part in enumerate(parts):
                last = i == len(parts) - 1
                piece = bytes((i + 1 if i >= 27 else i,)) + part + (b"\x12\x34" if last else b"")       # the number 27 would be an escape
                yield Step(piece, wait=self._done if last else None, timeout=30)
