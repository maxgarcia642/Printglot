"""Low-cost lasers that leave all the work to the computer.

They have no fonts and no page language.  The computer sends finished dots, squeezed
with JBIG (see jbig.py), inside a wrapping that each maker invented and few wrote down.

zjs       ZjStream: HP LaserJet 1000 to 1022, P1102, P1606, CP1025, 2600n; Minolta magicolor 2300
xqx       XQX: HP LaserJet P1005 to P1008, P1505, M1005, M1120
qpdl      QPDL, also called SPL-C: Samsung CLP and CLX color lasers, Xerox Phaser 6110
hbpl      HBPL version 2: small Fuji Xerox engines, sold by Dell, Epson and Xerox too
lavaflow  Konica Minolta magicolor 1600 and 2500 families, Xerox Phaser 6121, Oki C110
hiperc    Oki C3000 and C5000 families
oakt      HP Color LaserJet 1500, Kyocera KM-1635 and KM-2035
slx       Lexmark C500

What is known about these formats comes from the foo2zjs project, which worked them out
over many years.  Its facts are used here, not its code (see NOTICE).
"""
from __future__ import annotations

import struct
import time
from typing import Dict, Iterable, Iterator, List, Tuple

import numpy as np
from PIL import Image

from .. import jbig
from ..halftone import ink_bits, separate
from ..media import SIZES, Media
from ..page import LONG_EDGE, ONE_SIDED, SHORT_EDGE, JobOptions, Page
from .base import Language, ascii_name, number
from .pcl import UEL

C, M, Y, K = 1, 2, 3, 4
Edges = Tuple[int, int, int, int]                       # left, top, right, bottom

ALL_TYPICAL = jbig.LRLTWO | jbig.TPDON | jbig.TPBON | jbig.DPON
_CLOCKWISE = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}


class Dots:
    """The printable part of one side as rows of dots, 1 = ink, for every ink it uses."""

    def __init__(self, page: Page, clip: Edges, fill: int = 1, turn: int = 0, halftone: str = "auto", thin: bool = False):
        if (page.dpi_x, page.dpi_y) != (600, 600):
            raise ValueError("these printers take 600 dots per inch and nothing else")
        img = page.image.transpose(_CLOCKWISE[turn]) if turn else page.image
        self.sheet = img.size                           # the whole side in dots, turned as it is sent
        left, top, right, bottom = clip
        self.width, self.height = img.width - left - right, img.height - top - bottom
        self.full = -(-self.width // fill) * fill       # rows are filled up to a multiple of so many dots
        size = -(-self.full // 8)
        self.inks: Dict[int, np.ndarray] = {}
        for y in range(0, self.height, 1024):           # in bands, because a color page is large
            part = img.crop((left, top + y, left + self.width, top + min(self.height, y + 1024)))
            sheets = zip((K, C, M, Y), separate(part, halftone, page.dpi_x)) if img.mode == "RGB" else [(K, part)]
            for ink, sheet in sheets:
                bits = ink_bits(sheet)
                if ink == K or bits.any():
                    rows = self.inks.setdefault(ink, np.zeros((self.height, size), np.uint8))
                    rows[y:y + len(bits), :bits.shape[1]] = bits
        if len(self.inks) > 1:                          # these printers want all four, or black alone
            for ink in (C, M, Y):
                self.inks.setdefault(ink, np.zeros_like(self.inks[K]))
        if thin:                                        # saves toner on printers without a setting for it
            for rows in self.inks.values():
                rows[::2] &= 0x55
                rows[1::2] &= 0xAA

    @property
    def color(self) -> bool:
        return len(self.inks) > 1

    def order(self, *inks: int) -> List[Tuple[int, np.ndarray]]:
        """The inks in the order a printer wants them; black alone when there is no color."""
        return [(i, self.inks[i]) for i in inks if i in self.inks]

    def count(self, ink: int) -> int:
        """How many dots of an ink there are."""
        return int(np.unpackbits(self.inks[ink]).sum(dtype=np.int64)) if ink in self.inks else 0

    def mirror(self) -> None:
        """Swap left and right, for a printer whose light runs the other way."""
        for rows in self.inks.values():
            for y in range(0, self.height, 1024):       # dot by dot, as the last byte of a row may be only partly used
                part = np.unpackbits(rows[y:y + 1024], axis=1)[:, :self.width]
                rows[y:y + 1024, :-(-self.width // 8)] = np.packbits(part[:, ::-1], axis=1)


def _blocks(data: bytes, size: int) -> Iterator[Tuple[bytes, bool]]:
    """Data in pieces of at most this size, each with whether it is the last."""
    for i in range(0, len(data), size):
        yield data[i:i + size], i + size >= len(data)


def _pad(data: bytes, unit: int, extra: int = 0) -> bytes:
    return data + bytes(-len(data) % unit + extra)


def _whole_sheets(pages: Iterable[Page], job: JobOptions) -> Iterator[Page]:
    """The pages, and a blank one when a job on both sides ends with an empty back."""
    n, p = 0, None
    for n, p in enumerate(pages, 1):
        yield p
    if p and job.duplex and n % 2:
        yield Page(Image.new("1", p.image.size, 1), p.dpi_x, p.dpi_y, p.media, n + 1, p.total, True)


class HostLaser(Language):
    """What these printers have in common: finished dots at 600 per inch, black or four inks."""
    group = "Host-based lasers"
    color_mode = "RGB"
    dpis = (600,)
    default_dpi = 600
    duplex = True
    turns_backs = True                                  # False: the printer sees to that itself
    paper: Dict[str, int] = {}                          # PostScript name of a size -> this format's number for it
    custom = 0                                          # number for any other size
    clip: Tuple[int, int] = (75, 100)                   # unprinted dots at the sides, and at top and bottom
    clips: Dict[str, Tuple[int, int]] = {}              # sizes that differ
    auto_tray = 7
    options = {"tray": "Paper source number, if the automatic choice is wrong."}

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        cls.media_names = tuple(m.name for m in SIZES.values() if m.ps in cls.paper)

    def is_color(self, printer, job):
        return bool(self.color_mode) and printer.color is True and job.color != "monochrome"

    def resolution(self, printer, job=None):
        return 600, 600

    def code(self, media: Media) -> int:
        return self.paper.get(media.ps or "", self.custom)

    def cut(self, printer, media: Media) -> Edges:
        side, end = self.clips.get(media.ps or "", self.clip)
        return side, end, side, end

    def across(self, printer, media: Media) -> bool:
        """True when a sheet travels through the printer with its long edge first."""
        return False

    def edges(self, printer, media):
        left, top, right, bottom = self.cut(printer, media)
        if self.across(printer, media):
            left, top, right, bottom = top, right, bottom, left
        return tuple(round(v * 2540 / 600) for v in (left, top, right, bottom))

    def tray(self, printer) -> int:
        return number(printer, "tray", self.auto_tray, 0, 255)

    def dots(self, p: Page, job: JobOptions, printer, fill: int = 128, thin: bool = True) -> Dots:
        """One side ready to send.

        A printer flips the sheet over the edge that goes in first.  When that is the short edge,
        the back of a sheet that turns like a page of a book has to go in upside down.
        """
        across = self.across(printer, p.media)
        over = p.back and self.turns_backs and job.sides == (SHORT_EDGE if across else LONG_EDGE)
        return Dots(p, self.cut(printer, p.media), fill, 90 * across + 180 * over,
                    str(printer.options.get("halftone", "auto")), thin and job.quality == 3)


def _copies(job: JobOptions, most: int = 999) -> int:
    return max(1, min(most, job.copies))


def _two(job: JobOptions) -> int:
    """How Windows numbers the ways to print on two sides."""
    return {ONE_SIDED: 1, LONG_EDGE: 2, SHORT_EDGE: 3}.get(job.sides, 1)


# ---------------------------------------------------------------- HP and Minolta

# Windows' own numbers for paper sizes, which several of these formats use.
_WINDOWS = {"Letter": 1, "Legal": 5, "Executive": 7, "A4": 9, "A5": 11, "B5": 13, "Env10": 20, "EnvDL": 27, "EnvC5": 28,
            "ISOB5": 34, "EnvMonarch": 37}
_ENVELOPES = {"Env10": (85, 78), "EnvDL": (88, 84), "EnvC5": (85, 80), "ISOB5": (87, 74), "EnvMonarch": (87, 78)}


def _hp_start(job: JobOptions, printer) -> bytes:
    return (UEL + b"@PJL JOB\n@PJL SET JAMRECOVERY=OFF\n@PJL SET DENSITY=%d\n@PJL SET ECONOMODE=%s\n@PJL SET RET=MEDIUM\n"
            b"@PJL INFO STATUS\n@PJL USTATUS DEVICE = ON\n@PJL USTATUS JOB = ON\n@PJL USTATUS PAGE = ON\n@PJL USTATUS TIMED = 30\n"
            b'@PJL SET JOBATTR="JobAttr4=%s"\0' % (number(printer, "density", 3, 1, 5), b"ON" if job.quality == 3 else b"OFF",
                                                   time.strftime("%Y%m%d%H%M%S").encode()) + UEL)


HP_END = UEL + b"@PJL EOJ\n" + UEL


def _item(kind: int, value: int) -> bytes:
    return struct.pack(">IHBBI", 12, kind, 1, 0, value)


class ZjStream(HostLaser):
    id = "zjs"
    title = "ZjStream"
    examples = ("HP LaserJet 1000, 1005, 1018, 1020, 1022, P1102, P1566, P1606, P2035, M1319, Color LaserJet 1600, 2600n, CP1025, CP1215, "
                "Minolta magicolor 2200, 2300, 2430 DL")
    paper = dict(_WINDOWS, A6=262, Postcard=260, FanFoldGermanLegal=258)
    custom = 256
    clip = (96, 96)
    clips = dict(_ENVELOPES, A6=(87, 78), Postcard=(63, 87))
    options = dict(HostLaser.options, **{
        "model": "1000, 2300, 1020, p1102, cp1025 or 2600. The model list sets it.",
        "density": "1 (light) to 5 (dark).",
        "firmware": "HP's firmware file, for the models that forget it when they are switched off. Set it from the command line.",
    })
    # Record types and item numbers
    START_DOC, END_DOC, START_PAGE, END_PAGE, BIH, BID, END_JBIG = range(7)
    START_PLANE, END_PLANE, BANDS = 9, 10, 12
    PAGECOUNT, COLLATE, DUPLEX, PAPER, COPIES, SOURCE, MEDIATYPE, NBIE, RES_X, RES_Y, OFFSET_X, OFFSET_Y, RASTER_X, RASTER_Y = range(14)
    QUANTITY, BPP, VIDEO_X, VIDEO_Y, PLANE, RET, ECONOMODE = 15, 16, 17, 18, 20, 22, 23
    PAGE_NUMBER, CUSTOM_X, CUSTOM_Y = 0x8110, 0x8113, 0x8114

    @staticmethod
    def model(printer) -> str:
        m = str(printer.options.get("model", "1020")).lower()
        return m if m in ("1000", "2300", "1020", "p1102", "cp1025", "2600") else "1020"

    def two_sided(self, printer):
        return self.model(printer) in ("2300", "p1102")

    def cut(self, printer, media):
        model, ps = self.model(printer), media.ps or ""
        if model == "2600":
            side, end = dict(_ENVELOPES, A4=(88, 84), A5=(88, 80), B5=(86, 83), Executive=(87, 78)).get(ps, (86, 80))
        elif model in ("1000", "2300") and ps not in _ENVELOPES:
            if ps in ("Letter", "Legal"):
                return 102, 102, 102, 106
            side, end = {"Executive": (103, 102), "A4": (112, 100), "B5": (103, 107)}.get(ps, (100, 100))
        else:
            return super().cut(printer, media)
        return side, end, side, end

    def _paper(self, model: str, media: Media) -> int:
        other = {"p1102": {"A6": 70, "Postcard": 43}, "cp1025": {"A6": 70, "Postcard": 43, "4x6": 268, "5x8": 269}}.get(model, {})
        if model in ("1000", "2300", "2600"):
            return _WINDOWS.get(media.ps or "", 1 if model == "2600" else 256)
        return other.get(media.ps or "", self.code(media))

    def _record(self, model: str, kind: int, items: Iterable[Tuple[int, int]] = (), data: bytes = b"", more: bytes = b"") -> bytes:
        """more is one item that is not a plain number."""
        body = b"".join(_item(*i) for i in items)
        count = len(body) // 12 + bool(more)
        body += more
        told = 0 if model in ("1000", "2300") else len(body)
        return struct.pack(">3IH2s", 16 + len(body) + len(data), kind, count, told, b"ZZ") + body + data

    def encode(self, pages, job, printer):
        model, two = self.model(printer), _two(job)
        pjl = model in ("1020", "p1102", "cp1025")
        if pjl:
            yield _hp_start(job, printer)
        items = [(self.COLLATE, 0)]
        if model != "p1102":
            items += [(self.DUPLEX, two), (self.PAGECOUNT, 0)]
        elif two == 1:
            items.append((self.DUPLEX, 1))
        if model in ("1000", "2300"):
            items.append((self.QUANTITY, 1))
        yield b"JZJZ" + self._record(model, self.START_DOC, items)
        page = self._page_in_bands if model == "2600" else self._page
        front = b""
        for n, p in enumerate(_whole_sheets(pages, job) if model == "p1102" else pages, 1):
            d = self.dots(p, job, printer, 1 if model in ("1000", "2300") else 128, thin=not pjl)
            side = page(d, p, n, model, job, printer)
            if model == "p1102" and job.duplex and n % 2:       # it wants the back of each sheet first
                front = b"".join(side)
            else:
                yield from side
                yield front
                front = b""
        yield self._record(model, self.END_DOC)
        if pjl:
            yield HP_END

    def _page(self, d: Dots, p: Page, n: int, model: str, job: JobOptions, printer) -> Iterator[bytes]:
        old, code, draft = model in ("1000", "2300"), self._paper(model, p.media), job.quality == 3
        two = [(self.DUPLEX, _two(job))] if job.duplex and model == "p1102" else []
        planes = 4 if d.color else 1
        items = [(self.PLANE, planes)] if model == "cp1025" else []
        items += two
        if old or model == "1020" or draft:
            items.append((self.ECONOMODE, int(draft and not old)))
        if old:
            items.append((self.RET, 1))
        items += [(self.VIDEO_X, d.width), (self.VIDEO_Y, d.height), (self.BPP, 1),
                  (self.RASTER_X, d.full if model == "cp1025" else d.width), (self.RASTER_Y, d.height)]
        if old:
            left, top = self.cut(printer, p.media)[:2]
            items += [(self.OFFSET_X, left), (self.OFFSET_Y, top),
                      (self.CUSTOM_X, p.width if code == 256 else 0), (self.CUSTOM_Y, p.height if code == 256 else 0)]
        items += [(self.NBIE, planes), (self.RES_X, 600), (self.RES_Y, 600)]
        if model == "p1102":
            items.append((self.RET, 1))
        items += [(self.SOURCE, self.tray(printer)), (self.COPIES, _copies(job)), (self.PAPER, code), (self.MEDIATYPE, 1)]
        if old:
            items.append((self.PAGE_NUMBER, n))
        yield self._record(model, self.START_PAGE, items)
        mx = 0 if model in ("p1102", "cp1025") else 16
        for ink, rows in d.order(Y, M, C, K):
            named = old or d.color
            if named:
                yield self._record(model, self.START_PLANE, [(self.PLANE, ink)])
            yield self._record(model, self.BIH, data=jbig.header(d.full, d.height, 128, mx, options=ALL_TYPICAL))
            for block, last in _blocks(jbig.encode(rows, d.full, 128, ALL_TYPICAL, mx), 65536):
                yield self._record(model, self.BID, data=_pad(block, 4, 16) if last else block)
            yield self._record(model, self.END_JBIG, two)
            if named:
                yield self._record(model, self.END_PLANE, [(self.PLANE, ink)] if model == "cp1025" else ())
        if model == "cp1025":
            inks = [d.count(i) for i in (C, Y, M, K)]
            yield self._record(model, self.END_PAGE, [(0x8200 + i, v) for i, v in enumerate(inks * 2)])
        else:
            yield self._record(model, self.END_PAGE, two)

    def _page_in_bands(self, d: Dots, p: Page, n: int, model: str, job: JobOptions, printer) -> Iterator[bytes]:
        """The Color LaserJet 2600n and its relatives take all inks together, 100 rows at a time."""
        planes = 4 if d.color else 1
        yield self._record(model, self.START_PAGE, [
            (self.PLANE, planes), (self.PAPER, self._paper(model, p.media)), (self.COPIES, _copies(job)), (self.SOURCE, self.tray(printer)),
            (self.MEDIATYPE, 1), (self.NBIE, planes), (self.RES_X, 600), (self.RES_Y, 600), (self.RASTER_X, d.width),
            (self.RASTER_Y, d.height), (self.BPP, 1), (self.VIDEO_X, d.width), (self.VIDEO_Y, d.height)])
        head = struct.pack(">IHBB", 32, 0x66, 4, 0) + struct.pack(">I", 20) + jbig.header(d.full, 100, 128, 16, options=ALL_TYPICAL)
        inks = d.order(C, M, Y, K)
        for ink, _ in inks:
            yield self._record(model, self.BANDS, [(0x65, 1), (0x68, d.full), (0x6B, d.full), (0x69, 100), (0x6A, 1),
                                                   (self.BPP, 1), (self.PLANE, ink)], more=head)
        for y in range(0, d.height, 100):
            last = y + 100 >= d.height
            for ink, rows in inks:
                band = rows[y:y + 100]
                items = [(self.PLANE, ink)] + ([(0x69, len(band)), (0x67, 1)] if last else [])
                yield self._record(model, self.BANDS, items, _pad(jbig.encode(band, d.full, 128, ALL_TYPICAL), 4))
        yield self._record(model, self.END_PAGE, [(0x8200 + i, int(d.color or i in (3, 7))) for i in range(8)])


class XQX(HostLaser):
    id = "xqx"
    title = "XQX"
    examples = "HP LaserJet P1005, P1006, P1007, P1008, P1505, P2014, M1005, M1120, M1212nf"
    color_mode = None
    duplex = False
    paper = _WINDOWS
    custom = 359
    clip = (96, 96)
    clips = dict(_ENVELOPES, Letter=(88, 84), Legal=(88, 96), A4=(88, 84))
    options = dict(HostLaser.options, density="1 (light) to 5 (dark).", firmware=ZjStream.options["firmware"])
    END = (0x80000001, 0xDEADBEEF)

    @staticmethod
    def _record(kind: int, items: Iterable[Tuple[int, int]], picture: bytes = b"") -> bytes:
        out = [struct.pack(">3I", i, 4, v) for i, v in items]
        if picture:
            out.insert(2, struct.pack(">2I", 0x40000002, len(picture)) + picture)
        return struct.pack(">2I", kind, len(out)) + b"".join(out)

    def encode(self, pages, job, printer):
        yield _hp_start(job, printer) + b",XQX" + self._record(1, [
            (0x80000000, 84), (0x10000005, 1), (0x10000001, 0), (0x10000002, 0), (0x10000000, 0), (0x10000003, 1), self.END])
        for p in pages:
            d = self.dots(p, job, printer, thin=False)
            side = self._record(3, [
                (0x80000000, 180), (0x20000005, 1), (0x20000006, self.tray(printer)), (0x20000000, 1), (0x20000007, 1),
                (0x20000008, 600), (0x20000009, 600), (0x2000000D, d.full), (0x2000000E, d.height), (0x2000000A, 1),
                (0x2000000F, d.width), (0x20000010, d.height), (0x20000011, int(job.quality == 3)),
                (0x20000001, self.code(p.media)), self.END])
            header = jbig.header(d.full, d.height, 128, 16, options=ALL_TYPICAL)
            first = True
            for block, _ in _blocks(jbig.encode(d.inks[K], d.full, 128, ALL_TYPICAL, 16), 65536):
                if first:
                    side += self._record(5, [(0x80000000, 64), (0x40000000, 0), self.END], header)
                else:
                    side += self._record(5, [(0x80000000, 48), (0x40000000, 0), (0x40000003, 1), self.END])
                side += struct.pack(">2I", 7, len(block)) + block + self._record(6, ())
                first = False
            for _ in range(_copies(job)):               # the format has no copy counter
                yield side + self._record(4, ())
        yield self._record(2, ()) + HP_END


# ---------------------------------------------------------------- Samsung

class QPDL(HostLaser):
    id = "qpdl"
    title = "QPDL (Samsung SPL-C)"
    examples = "Samsung CLP-300, CLP-310, CLP-315, CLP-325, CLP-365, CLP-600, CLP-610, CLP-620, CLX-2160, CLX-3160, CLX-3175, CLX-3185, Xerox Phaser 6110"
    paper = {"Letter": 0, "Legal": 1, "A4": 2, "Executive": 3, "Env10": 6, "EnvMonarch": 7, "EnvC5": 8, "EnvDL": 9, "B5": 11, "ISOB5": 12,
             "A5": 16, "A6": 17, "EnvC6": 23, "FanFoldGermanLegal": 24}
    custom = 21
    turns_backs = False
    clips = {"A5": (84, 100), "B5": (69, 100), "Env10": (85, 100), "EnvDL": (84, 100), "ISOB5": (94, 100), "A6": (88, 100)}
    auto_tray = 1
    options = dict(HostLaser.options, model="300, 600, 310 or 620, the nearest of the CLP models. The model list sets it.")

    @staticmethod
    def model(printer) -> str:
        m = str(printer.options.get("model", "310"))
        return m if m in ("300", "600", "310", "620") else "310"

    def encode(self, pages, job, printer):
        model, color = self.model(printer), self.is_color(printer, job)
        setup = [b"DEFAULT SERVICEDATE=" + time.strftime("%Y%m%d").encode(), b'SET USERNAME="%s"' % ascii_name(job.user),
                 b'SET JOBNAME="%s"' % ascii_name(job.title), b"SET COLORMODE=" + (b"COLOR" if color else b"MONO")]
        if model == "620":
            setup += [b"SET RESOLUTION=600", b"SET BITSPERPIXEL=1"]
        if job.duplex:
            setup += [b"SET DUPLEX=ON", b"SET BINDING=" + (b"SHORTEDGE" if job.sides == SHORT_EDGE else b"LONGEDGE")]
        setup += [b"SET PAPERTYPE = NORMAL", b"ENTER LANGUAGE = QPDL"]
        yield UEL + b"".join(b"@PJL " + s + b"\r\n" for s in setup)
        for p in pages:
            yield from self._page(p, model, job, printer)
        yield b"\x09" + UEL

    def _page(self, p: Page, model: str, job: JobOptions, printer) -> Iterator[bytes]:
        d = self.dots(p, job, printer)
        banded = model in ("310", "620")
        copies = _copies(job)
        yield struct.pack(">BBHBHHBBBBBB", 0, 6, copies, self.code(p.media), p.width // 2, p.height // 2, self.tray(printer), 0,
                          int(job.duplex), 0, 0, 5 if banded else 2) + b"\x01\x06"
        if banded:
            lines = min(128, d.height)
            yield b"\x13\x00\x00\x00\x23\x15" + bytes(9)
            yield b"\x14" + jbig.header(d.full, lines, lines, 0, 0, jbig.LRLTWO) + bytes((0, 0, 1, (d.full >> 8) + 65))
            for ink, rows in d.order(C, M, Y, K):
                for y in range(0, d.height, 128):
                    band = rows[y:y + 128]
                    yield self._data(y // 128, d.full, ink, 0x15, jbig.encode(band, d.full, len(band), jbig.LRLTWO))
        else:
            header = jbig.header(d.full, d.height, d.height, 0, 0)
            for ink, _ in d.order(K, C, M, Y):
                yield self._sealed(0, d.full, ink, header, 0)
            for ink, rows in d.order(C, M, Y, K):
                data = jbig.encode(rows, d.full, d.height)
                for i, (block, last) in enumerate(_blocks(data, 0x80000), 1):
                    yield self._sealed(i, d.full, ink, block, 0x02000000 if last else 0x01000000)
        yield (b"\x14\x10\x16\x04\x0f\x00\x00\x00" if model == "620" else b"") + b"\x01" + struct.pack(">H", copies)

    @staticmethod
    def _data(stripe: int, width: int, ink: int, kind: int, body: bytes) -> bytes:
        return struct.pack(">BBHHBBI", 12, stripe & 255, width // 8, 128, ink, kind, len(body) + 4) + body + struct.pack(">I", sum(body))

    @staticmethod
    def _sealed(stripe: int, width: int, ink: int, data: bytes, part: int) -> bytes:
        body = struct.pack(">3I", 0x39ABCDEF, len(data), part) + bytes(20) + data
        return QPDL._data(stripe, width, ink, 0x13, body)


# ---------------------------------------------------------------- Fuji Xerox

class HBPL(HostLaser):
    id = "hbpl"
    title = "HBPL 2"
    examples = "Dell 1355, C1765, Epson AcuLaser M1400, CX17, Fuji Xerox DocuPrint CM205, M215, P205, Xerox Phaser 3010, 3040, WorkCentre 3045, 6015"
    duplex = False
    paper = {"A4": 1, "B5": 2, "Letter": 4, "Executive": 5, "FanFoldGermanLegal": 6, "Legal": 7, "Env10": 9, "EnvMonarch": 10, "EnvC5": 11, "EnvDL": 12}
    custom = 21
    clips = {"B5": (69, 100), "Env10": (85, 100), "EnvDL": (84, 100)}
    options = {}

    @staticmethod
    def _block(name: bytes, size: int, *head) -> bytes:
        body = b"".join(head)
        return b"\x1b" + name + struct.pack("<B", size) + body + bytes(size - len(body))

    def encode(self, pages, job, printer):
        user, title = ascii_name(job.user), ascii_name(job.title)
        setup = [b"JOB NAME=PRINTER", b'SET JOBATTR="USER:%s"' % user, b'SET JOBATTR="DOCU:%s"' % title, b'SET JOBATTR="OWNR:%s"' % user,
                 b"SET DUPLEX=OFF", b"SET IWAMANUALDUP=OFF", b"SET MEDIASOURCE=0",
                 b"SET RENDERMODE=" + (b"COLOR" if self.is_color(printer, job) else b"GRAYSCALE"),
                 b"SET RESOLUTION=600", b"SET BITSPERPIXEL=1", b"SET COPIES=%d" % _copies(job), b"ENTER LANGUAGE=HBPL"]
        yield UEL + b"".join(b"@PJL " + s + b"\r\n" for s in setup) + self._block(b"JP", 60, struct.pack("<I", 0x01000001))
        for n, p in enumerate(pages, 1):
            d = self.dots(p, job, printer)
            header = jbig.header(d.full, d.height, 128, 0, 0, jbig.LRLTWO)
            planes = {ink: header + jbig.encode(rows, d.full, 128, jbig.LRLTWO) for ink, rows in d.inks.items()}
            sizes = [len(planes.get(i, b"")) for i in (Y, M, C, K)]
            if n % 4 == 0:
                yield self._block(b"DM", 4)
            yield self._block(b"PS", 60, struct.pack("<4I4BH4I", d.full, d.height, d.full * d.height // (2 if d.color else 8), sum(sizes),
                                                     self.code(p.media), 1, int(d.color), 0, 600, *sizes))
            for ink in (Y, M, C, K):
                yield planes.get(ink, b"")
            yield self._block(b"PE", 60)
        yield UEL + b"@PJL EOJ\r\n"


# ---------------------------------------------------------------- Konica Minolta

class Lavaflow(HostLaser):
    id = "lavaflow"
    title = "LAVAFLOW"
    examples = "Konica Minolta magicolor 1600W, 1680MF, 1690MF, 2480MF, 2490MF, 2530DL, 4690MF, Xerox Phaser 6115MFP, 6121MFP, Oki C110"
    paper = {"Executive": 1, "Letter": 2, "Legal": 3, "A5": 25, "A4": 26, "B5": 45, "ISOB5": 65, "EnvMonarch": 80, "Env10": 81, "EnvDL": 90,
             "EnvC5": 91, "EnvC6": 92, "4x6": 835}
    custom = 101
    clip = (1, 100)
    clips = {"Executive": (103, 110), "Letter": (102, 100), "Legal": (102, 104), "A5": (108, 112), "A4": (104, 100), "B5": (102, 107),
             "ISOB5": (103, 105), "EnvMonarch": (107, 106), "Env10": (102, 114), "EnvDL": (108, 104), "EnvC5": (105, 112),
             "EnvC6": (107, 105), "4x6": (112, 104)}
    auto_tray = 255
    options = dict(HostLaser.options, model="2530, or 2480 for the magicolor 2480MF. The model list sets it.")

    def encode(self, pages, job, printer):
        old = str(printer.options.get("model", "2530")) == "2480"
        two = _two(job) - 1
        if old:
            yield (b"Event=StartOfJob;OSVersion=Linux;DrvVersion=2.0.1410.0;Resolution=600x600;RasterObject.Compression=JBIG;Sides=%sSided;"
                   % (b"Two" if two else b"One"))
        else:
            setup = [b'JOB NAME="%s"' % ascii_name(job.title), b'JOB USERNAME="%s"' % ascii_name(job.user),
                     b'JOB TIMESTAMP="%s"' % time.strftime("%m/%d/%Y").encode(), b'JOB OSINFO="Unknown"', b"ENTER LANGUAGE=LAVAFLOW"]
            yield b"".join(UEL + b"@PJL " + s + b"\n" for s in setup)
            yield b"\x1bE\x1b&l%dS\x1b&l0G\x1b&u600D\x1b&l%dX\x1b&x1X" % (two, _copies(job))
        sheet: List[bytes] = []
        for p in _whole_sheets(pages, job) if old and _copies(job) > 1 else pages:
            d = self.dots(p, job, printer, 1)
            if not old:
                yield from self._page(p, d, printer)
                continue
            sheet += self._old_page(p, d)               # no copy counter here, so whole sheets are sent again
            if p.back or not two:
                for _ in range(_copies(job)):
                    yield from sheet
                sheet = []
        yield from sheet
        yield b"Event=EndOfJob;" if old else b"\x1bE" + UEL

    def _planes(self, d: Dots, *order: int) -> Iterator[Tuple[int, List[bytes]]]:
        """Each ink as its header followed by blocks of data."""
        header = jbig.header(d.full, d.height, 128, 0, options=ALL_TYPICAL)
        for ink, rows in d.order(*order):
            data = jbig.encode(rows, d.full, 128, ALL_TYPICAL)
            yield ink, [header] + [_pad(b, 32) if last else b for b, last in _blocks(data, 65536)]

    def _page(self, p: Page, d: Dots, printer) -> Iterator[bytes]:
        n = 4 if d.color else 1
        code = self.code(p.media)
        yield b"\x1b&l0O\x1b*r%dU\x1b*g%dW\x02" % (-1004 if d.color else 1, 2 + 6 * n) + bytes((n,)) + struct.pack(">3H", 600, 600, 2) * n
        yield b"\x1b*b1234M\x1b&l%dA" % code
        if code == 101:
            yield b"\x1b&f%dG\x1b&f%dF" % (d.sheet[1] * 720 // 600, d.sheet[0] * 720 // 600)
        yield (b"\x1b&l%dH\x1b&l0M\x1b&l0E\x1b*r%dS\x1b*r%dT\x1b&l0U\x1b&l0Z\x1b*p100X\x1b*p100Y\x1b*r1A"
               % (self.tray(printer), d.full, d.height))
        for ink, (header, *blocks) in self._planes(d, Y, M, C, K):
            yield b"\x1b*b20V" + header
            for i, block in enumerate(blocks, 1):
                yield b"\x1b*b%d%s" % (len(block), b"W" if i == len(blocks) else b"V") + block
            used, letters = d.count(ink), {C: (b"C", b"Z"), M: (b"M", b"V"), Y: (b"Y", b"U"), K: (b"K", b"W")}[ink]
            yield b"\x1b*x%d%s\x1b*x%d%s" % (used, letters[0], d.full * d.height - used, letters[1])
        yield b"\x1b*rC\x1b&l0H"

    def _old_page(self, p: Page, d: Dots) -> Iterator[bytes]:
        yield b"MediaSize=%s;MediaType=plain;MediaInputTrayCheck=top;RasterObject.BitsPerPixel=1;" % p.media.name.encode()
        for ink, parts in self._planes(d, C, M, Y, K):
            yield (b"RasterObject.Planes=%06X,0,0,0,0,0,0;RasterObject.Width=%d;RasterObject.Height=%d;"
                   % ({C: 0x00FFFF, M: 0xFF00FF, Y: 0xFFFF00, K: 0}[ink], d.full, d.height))
            for part in parts:
                yield b"RasterObject.Data#%d=" % len(part) + part + b";"
        yield b"Event=EndOfPage;"


# ---------------------------------------------------------------- Oki

class Hiperc(HostLaser):
    id = "hiperc"
    title = "HIPERC"
    examples = "Oki C301, C310, C511, C3100, C3200, C3300, C3400, C3530, C5100, C5200, C5500, C5600, C5650, C5800, C810, Olivetti d-Color P160W"
    NAMES = {"A4": b"A4", "Letter": b"LETTER", "Legal": b"LEGAL", "FanFoldGermanLegal": b"LEGAL13", "A5": b"A5", "B5": b"B5", "A6": b"A6",
             "EnvMonarch": b"MONARCH", "EnvDL": b"DL", "EnvC5": b"C5", "Env10": b"COM10", "Executive": b"EXECUTIVE", "A3": b"A3", "Tabloid": b"TABLOID"}
    paper = {name: i for i, name in enumerate(NAMES)}
    auto_tray = 0
    options = {"tray": "1 the main tray, 2 the second tray, 3 the front tray; automatic if left out.",
               "model": "c810 for a printer that takes A3 paper. The model list sets it."}

    def across(self, printer, media):
        return str(printer.options.get("model", "")).lower() == "c810" and media.height <= 29700

    def encode(self, pages, job, printer):
        user, title, tray = ascii_name(job.user), ascii_name(job.title), self.tray(printer)
        begun = False
        for n, p in enumerate(pages, 1):
            if not begun:
                begun = True
                setup = [b'RDYMSG DISPLAY = "%s"' % user, b'SET OKIJOBACCOUNTJOB USERID="%s" JOBNAME="%s"' % (user, title),
                         b'SET OKIAUXJOBINFO DATA="DocumentName=%s"' % title,
                         b'SET OKIAUXJOBINFO DATA="ReceptionTime=%s"' % time.strftime("00:00:00 %Y/%m/%d").encode(),
                         b"SET OKIAUTOTRAYSWITCH=" + (b"OFF" if tray else b"ON"), b"SET OKIPAPERSIZECHECK=ENABLE", b"SET RESOLUTION=600",
                         b"SET PAPER=" + self.NAMES.get(p.media.ps or "", b"CUSTOM"), b"SET OKITRAYSEQUENCE=PAPERFEEDTRAY",
                         b"SET OKIPAPERFEED=" + {2: b"TRAY2", 3: b"FRONTTRAY"}.get(tray, b"TRAY1"), b"SET OKIMEDIATYPE = PLAIN",
                         b"SET LPARM:PCL OKIPRINTMARGIN=INCH1D6", b"SET COPIES=%d" % _copies(job), b"SET QTY=1",
                         b"SET HIPERCEFFECTIVEBLOCKSIZE=%d" % (p.width * p.height // 8)] + ([b"SET DUPLEX=ON"] if job.duplex else [])
                yield UEL + b"@PJL\r\n" + b"".join(b"@PJL " + s + b"\r\n" for s in setup) + b"@PJL ENTER LANGUAGE=HIPERC\n"
            yield from self._page(self.dots(p, job, printer), n, job)
        yield UEL + b'@PJL\r\n@PJL EOJ NAME = "End "\n' + UEL

    @staticmethod
    def _page(d: Dots, n: int, job: JobOptions) -> Iterator[bytes]:
        """Dots go as they are, not compressed."""
        inks = d.order(C, M, Y, K)
        lines = -(-d.height // 256) * 256
        side = (0x200 if n % 2 == 0 else 0x100) if job.duplex else 0
        for ink, _ in inks:
            yield struct.pack(">13I", 52, 0, 16, len(inks) << 24 | (ink - 1) << 16 | 17, d.full, 0, side, 20,
                              0x30303130, d.full, lines, 256, 0)
        for ink, rows in inks:
            for y in range(0, lines, 256):
                data = _pad(rows[y:y + 256].tobytes(), d.full * 32)
                yield struct.pack(">5I", len(data) + 20, 1, 4, (ink - 1) << 24, len(data)) + data
        yield struct.pack(">2I", 8, 255)


# ---------------------------------------------------------------- the rest

class OAKT(HostLaser):
    id = "oakt"
    title = "OAKT"
    examples = "HP Color LaserJet 1500, Kyocera KM-1635, KM-2035"
    paper = dict({k: v for k, v in _WINDOWS.items() if k != "ISOB5"}, Tabloid=3, Statement=6, A3=8, B4=12, FanFoldGermanLegal=14, A6=257, ISOB5=259)
    custom = 296
    turns_backs = False
    clip = (70, 100)
    clips = {"A3": (80, 100), "A4": (80, 100)}
    options = dict(HostLaser.options, model="1500 or km1635. The model list sets it.")

    @staticmethod
    def kyocera(printer) -> bool:
        return str(printer.options.get("model", "1500")).lower() == "km1635"

    def across(self, printer, media):
        return self.kyocera(printer) and media.height <= 29700

    @staticmethod
    def _record(kind: int, body: bytes = b"") -> bytes:
        size = 12 + len(body)
        return struct.pack("<4s2I", b"OAKT", size + -size % 16, kind) + body + (b"PAD_" * 4)[:-size % 16]

    def encode(self, pages, job, printer):
        rec, km = self._record, self.kyocera(printer)
        order, options, mx = (8, jbig.LRLTWO | jbig.TPBON, 32) if km else (jbig.ILEAVE | jbig.SMID, jbig.LRLTWO | jbig.TPDON | jbig.TPBON, 16)
        two, now = _two(job) - 1, time.localtime()
        if km:
            yield rec(0x1F, struct.pack("<36s", b"Printglot"))
        yield rec(0x0D, struct.pack("<H64s", 1, b"OTHER"))
        yield rec(0x0C, struct.pack("<32sI6H", time.asctime(now).encode() + b"\n", int(time.mktime(now)), *(now.tm_year, now.tm_mon - 1),
                                    now.tm_mday, now.tm_hour, now.tm_min, now.tm_sec))
        yield rec(0x0A, struct.pack("<64s", ascii_name(job.title)))
        yield rec(0x0F, struct.pack("<2I", int(two > 0), int(two == 2)))
        for p in pages:
            d = self.dots(p, job, printer, 1)
            if not km:
                d.mirror()
            code = self.code(p.media)
            scale = 1 if km else 2
            yield rec(0x14) + rec(0x28, struct.pack("<I", self.tray(printer))) + rec(0x29, b"\x01\x02\x00\x00\x00" + b" " * 63)
            yield rec(0x2A, struct.pack("<2I", _copies(job), two))
            yield rec(0x2B, struct.pack("<4I", code, d.sheet[0] * scale, d.sheet[1] * scale, int(km and code in (1, 9, 13))))
            plane = struct.pack("<5I", d.width, d.height, 600, 600, 1) + bytes(range(16))
            if d.color:
                yield rec(0x32, (struct.pack("<2I", 0, 0) + plane) * 4)
            else:
                yield rec(0x33, struct.pack("<2I", 0, 1) + plane)
            yield rec(0x15)
            for y in range(0, d.height, 256):
                for ink, rows in d.order(Y, M, C, K):
                    band = rows[y:y + 256]
                    data = jbig.encode(band, d.width, len(band), options)
                    head = struct.pack("<4B3I4B", 0, 0, 1, 0, d.width, len(band), len(band), mx, 0, order, options)
                    yield rec(0x3C, head + struct.pack("<6I", len(data), len(data) + -len(data) % 16, 0, y, 0 if km else (Y, M, C, K).index(ink), 0))
                    yield data + (b"PAD_" * 4)[:-len(data) % 16]
            yield rec(0x17) + rec(0x18, struct.pack("<H", int(d.color)))
        yield rec(0x0B)


class SLX(HostLaser):
    id = "slx"
    title = "SLX"
    examples = "Lexmark C500"
    duplex = False
    paper = {"A4": 2, "B5": 4, "ISOB5": 5, "Letter": 6, "Executive": 8, "Legal": 9, "Env10": 10, "EnvDL": 11, "A5": 13, "EnvC5": 28, "EnvMonarch": 37}
    custom = 255
    clip = (100, 100)
    clips = dict(_ENVELOPES, Letter=(102, 104), Legal=(102, 104), Executive=(103, 102), B5=(103, 107), ISOB5=(103, 107))
    auto_tray = 0

    @staticmethod
    def _record(kind: int, items: Iterable[Tuple[int, int]] = (), data: bytes = b"") -> bytes:
        body = b"".join(_item(*i) for i in items)
        return struct.pack(">3IHH", 16 + len(body) + len(data), kind, len(body) // 12, 0, 0xA5A5) + body + data

    def encode(self, pages, job, printer):
        rec = self._record
        items = [_item(0, 0xFFFFFFFF), _item(2, 0), _item(1, 0), struct.pack(">IHBBI", 24, 3, 2, 0, 0) + bytes(12), struct.pack(">IHBBI", 12, 4, 2, 0, 0)]
        items += [_item(*i) for i in ((5, 0), (6, 0), (7, 1), (8, 0), (9, 0), (10, 1), (14, 0))]
        body = b"".join(items)
        yield b"\xa5SLX" + struct.pack(">3IHH", 16 + len(body), 0, len(items), 0, 0xA5A5) + body
        for p in pages:
            d, code = self.dots(p, job, printer, 1), self.code(p.media)
            left, top = self.cut(printer, p.media)[:2]
            yield rec(2, [(0x100, code), (0x10B, p.width if code == 255 else 0), (0x10C, p.height if code == 255 else 0), (0x101, _copies(job)),
                          (0x102, self.tray(printer)), (0x103, 0), (0x104, 14 if d.color else 0), (0x105, 600), (0x106, 600), (0x107, left),
                          (0x108, top), (0x109, d.width), (0x10A, d.height), (0x10D, d.width), (0x10E, d.height), (0x10F, 1)])
            header = jbig.header(d.full, d.height, 128, 0, 0, jbig.TPBON)
            for _, rows in d.order(K, C, M, Y):
                yield rec(4, data=header)
                for block, last in _blocks(jbig.encode(rows, d.full, 128, jbig.TPBON), 65536):
                    yield rec(5, data=_pad(block, 4) if last else block)
                yield rec(6)
            yield rec(3)
        yield rec(1)
