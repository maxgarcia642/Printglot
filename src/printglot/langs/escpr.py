"""Epson ESC/P-R: the language of most Epson inkjets made since about 2005.

The printer takes ordinary RGB pixels and works out the ink by itself, so a job is
a short setup, then rows of pixels.  The command layout was learned by reading the
source of Epson's own Linux driver and by feeding that driver known dots; the tests
compare the two byte for byte.  None of Epson's code is used here (see NOTICE).
"""
from __future__ import annotations

from struct import pack
from typing import Iterator, Tuple

import numpy as np
from PIL import Image

from .. import rle
from ..errors import DocumentError
from ..page import LONG_EDGE, JobOptions, Page
from .base import Language, each_sheet, flag, number

RESET = b"\x1b@"
# Leaves the packet mode that USB connections start in, then resets.
WAKE = b"\x00\x00\x00\x1b\x01@EJL 1284.4\n@EJL     \n" + RESET
RESOLUTION = {360: 0, 300: 2}
# Which way the paper comes in: two bytes of the "PP" command.
TRAYS = {"auto": b"\x01\xff", "rear": b"\x01\x00", "1": b"\x01\x01", "2": b"\x01\x02", "3": b"\x01\x03",
         "4": b"\x01\x04", "manual": b"\x02\x00", "roll": b"\x03\x00"}
# Paper sizes in dots where Epson's own figures are a dot or two away from plain rounding.
PAPER = {("na_5x7_5x7in", 300): (1500, 2102), ("na_5x7_5x7in", 360): (1800, 2522),
         ("na_executive_7.25x10.5in", 360): (2611, 3780), ("iso_a4_210x297mm", 300): (2480, 3507),
         ("iso_a3_297x420mm", 300): (3507, 4960), ("jis_b5_182x257mm", 300): (2149, 3035)}
ENVELOPES = ("na_number-10_", "na_monarch_", "iso_dl_", "iso_c5_", "iso_c6_")
# Unprinted edges in dots: 3 mm all round; on envelopes 5 mm at the sides and 20 mm at the foot.
EDGE = {360: (42, 70, 283), 300: (35, 59, 236)}
# Borderless pages aim a little past the paper, so no white line shows when it sits off by a hair:
# top, foot, sides, and sides on paper 10 inches wide or more.
BLEED = {360: (42, 70, 36, 48), 300: (35, 59, 30, 42)}


def _command(kind: bytes, name: bytes, data: bytes = b"") -> bytes:
    """ESC, a class letter, the length, a four-letter name, then the parameters."""
    return b"\x1b" + kind + pack("<I", len(data)) + name + data


def _row(y: int, packed: int, data: bytes) -> bytes:
    """One row of pixels, `y` dots below the top of the printed part."""
    return _command(b"d", b"dsnd", pack(">HHBH", 0, y, packed, len(data)) + data)


def _remote(*commands: Tuple[bytes, bytes]) -> bytes:
    """Setup in Epson's older "remote mode": two letters, a length, then the data."""
    body = b"".join(name + pack("<H", len(data)) + data for name, data in commands)
    return b"\x1b(R\x08\x00\x00REMOTE1" + body + b"\x1b\x00\x00\x00"


class ESCPR(Language):
    id = "escpr"
    title = "Epson ESC/P-R"
    native = ("application/vnd.epson.escpr",)
    group = "Inkjet"
    examples = "Epson EcoTank ET and L, WorkForce, Expression XP, Stylus and Artisan, and most Epson inkjets since about 2005"
    mono_mode = "L"
    color_mode = "RGB"
    dpis = (300, 360)
    default_dpi = 360
    edge = 300
    duplex = True
    options = {
        "media_kind": "Paper type number: 0 plain, 5 matte, 11 premium glossy, 12 semigloss, 37 envelope, 38 ultra glossy.",
        "borderless": "true prints to the edge of the paper, on models that can.",
        "tray": "auto, rear, 1, 2, 3, 4, manual or roll.",
    }

    def edges(self, printer, media):
        if flag(printer, "borderless"):
            return 0, 0, 0, 0
        if media.name.startswith(ENVELOPES):
            return 500, 300, 500, 2000
        return (self.edge,) * 4

    def resolution(self, printer, job=None):
        d = super().resolution(printer, job)[0]
        return (d, d) if d in RESOLUTION else (360, 360)

    def encode(self, pages, job, printer):
        yield WAKE
        tray = TRAYS.get(str(printer.options.get("tray", "auto")).lower(), TRAYS["auto"])
        setup = [(b"TI", b"\x00\x07\x6c\x01\x01\x01\x01\x01"), (b"JS", bytes(4)), (b"JH", bytes(6) + b"ESCPRLib"),
                 (b"HD", b"\x00\x03\x04"), (b"PP", b"\x00" + tray)]
        yield _remote(*setup, *([(b"DP", b"\x00\x02")] if job.duplex else []))
        yield b"\x1b(R\x06\x00\x00ESCPR"
        sheets = each_sheet(pages, job)
        sheet = next(sheets, None)
        if sheet:
            yield self._setup(sheet[0], job, printer)
        sent = 0
        while sheet:
            front, back = sheet
            total = (front.total or 0) * max(1, job.copies)
            # Look ahead only when the document does not say how long it is: a page takes memory.
            ahead = None if total else next(sheets, None)
            for p in (front, back) if job.duplex else (front,):
                yield _command(b"p", b"sttp")
                rows = iter(())
                if p is not None:
                    sent += 1
                    left = total - sent if total else (2 if ahead else 0) + (1 if p is front and back else 0)
                    yield _command(b"p", b"setn", bytes((max(0, min(2, left)),)))     # 2 means two or more
                    rows = self._rows(p, job, printer)
                first = next(rows, None)
                if first is None and job.duplex:         # a side with no rows would not count as a side
                    first = _row(0, 0, b"\xff\xff\xff")
                if first is not None:
                    yield first
                yield from rows
                other_side = job.duplex and p is front   # 1: hold the sheet, its back is coming
                yield _command(b"p", b"endp", bytes((int(other_side),)))
            sheet = next(sheets, None) if total else ahead
        yield _command(b"j", b"endj") + RESET
        yield _remote(*([(b"LD", b"")] if job.duplex else []), (b"JE", b"\x00"))

    # ------------------------------------------------------------ one job's paper and quality
    def _area(self, p: Page, printer) -> Tuple[int, int, int, int, int, int]:
        """Paper width and height, then top, left, width and height of the part that prints."""
        dpi = p.dpi_x
        w, h = PAPER.get((p.media.name, dpi)) or (p.width, p.height)
        if flag(printer, "borderless"):
            top, foot, side, wide = BLEED[dpi]
            side = wide if w >= 10 * dpi else side
            return w, h, -top, -side, w + 2 * side, h + top + foot
        edge, side, foot = EDGE[dpi]
        if p.media.name.startswith(ENVELOPES):
            return w, h, edge, side, w - 2 * side, h - edge - foot
        return w, h, edge, edge, w - 2 * edge, h - 2 * edge

    def _setup(self, p: Page, job: JobOptions, printer) -> bytes:
        usual = 0
        if "photo" in job.media_type:
            usual = 5 if "matte" in job.media_type else 11
        if p.dpi_x not in RESOLUTION:
            raise DocumentError("%s is larger than Epson's ESC/P-R printers can take." % p.media.title)
        kind = number(printer, "media_kind", usual, 0, 255)
        quality = {3: 0, 5: 2}.get(job.quality, 1)
        w, h, top, left, pw, ph = self._area(p, printer)
        return (_command(b"q", b"setq", bytes((kind, quality, 0 if p.image.mode == "RGB" else 1, 0, 0, 0, 0, 0, 0)))
                + _command(b"j", b"setj", pack(">IIhhIIBB", w, h, top, left, pw, ph, RESOLUTION[p.dpi_x], 0)))

    # ------------------------------------------------------------ pixels
    def _rows(self, p: Page, job: JobOptions, printer) -> Iterator[bytes]:
        _, _, top, left, w, h = self._area(p, printer)
        if top < 0:
            a = np.asarray(p.image.resize((w, h), Image.Resampling.BICUBIC))
        else:
            a = np.asarray(p.image)[top:top + h, left:left + w]
        if p.back and job.sides == LONG_EDGE:
            a = np.rot90(_full(a, w, h), 2)      # the sheet turns over along its short edge inside the printer
        if a.ndim == 2:
            a = np.repeat(a[:, :, None], 3, axis=2)
        for y0 in range(0, len(a), 256):
            band = a[y0:y0 + 256]
            ink = (band != 255).any(axis=2)
            used = np.flatnonzero(ink.any(axis=1))
            if not len(used):
                continue
            band, ink = band[used], ink[used]
            width = band.shape[1]
            blank = np.argmax(ink[:, ::-1], axis=1).tolist()      # white pixels at the end of each row
            data, off = rle.pack_rows(band, "tiff")
            out = []
            for i, y in enumerate((used + y0).tolist()):
                row, packed, n = data[off[i]:off[i + 1]], 1, width - blank[i]
                if blank[i] > 1:                 # drop the runs that only say "white"
                    row = row[:len(row) - 4 * ((blank[i] + 127) >> 7)]
                if len(row) >= 3 * n:
                    row, packed = band[i, :n].tobytes(), 0
                out.append(_row(y, packed, row))
            yield b"".join(out)


def _full(a: np.ndarray, w: int, h: int) -> np.ndarray:
    """Exactly w x h pixels, white where the picture ends early."""
    if a.shape[0] == h and a.shape[1] == w:
        return a
    out = np.full((h, w) + a.shape[2:], 255, np.uint8)
    out[:a.shape[0], :a.shape[1]] = a[:h, :w]
    return out
