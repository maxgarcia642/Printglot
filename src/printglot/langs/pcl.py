"""HP PCL: LaserJets, DeskJets, and the many brands that copied them.

pcl5      LaserJet and compatibles (PCL 4, 5, 5e, 5c)
pcl3      DeskJets of the DeskJet 500 to 1600 kind
pcl3gui2  modern HP inkjets, including the OfficeJet 5740 (over USB or port 9100)

pcl3gui2 follows the job framing and "mode 10" color compression published in
HP's own open-source driver, HPLIP (BSD license; see NOTICE).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Iterator, List, Tuple

import numpy as np
from PIL import Image

from .. import rle
from ..halftone import ink_bits, separate
from ..media import Media
from ..page import SHORT_EDGE, JobOptions, Page
from .base import Language, ascii_name, each_sheet, flag, number

UEL = b"\x1b%-12345X"


def _margin(m: Media, dpi: int) -> int:
    """Left edge of the PCL logical page: 1/4 inch on US sizes, 71/300 on ISO/JIS."""
    us = m.name.startswith(("na_", "custom_", "oe_"))
    return int(round((75 if us else 71) * dpi / 300.0))


def _rows(bits: np.ndarray, modes: str) -> Iterator[bytes]:
    """Raster rows as PCL transfers, skipping blank rows and repeats.

    modes "0" sends plain rows (LaserJet II and older); "23" uses PackBits plus
    a zero-length delta row for repeats (LaserJet IIP and everything later).
    """
    n = bits.shape[0]
    used = bits.any(axis=1)
    skip = 0
    mode = 0
    if modes == "0":
        for y in range(n):
            if not used[y]:
                skip += 1
                continue
            if skip:
                yield b"\x1b*b%dY" % skip
                skip = 0
            row = bits[y].tobytes().rstrip(b"\0")
            yield b"\x1b*b%dW" % len(row) + row
        return
    for y0 in range(0, n, 256):
        band = bits[y0:y0 + 256]
        groups = rle.group_rows(band)
        data, off = rle.pack_rows(band[[g[0] for g in groups]], "tiff")
        for i, (r, count) in enumerate(groups):
            if not used[y0 + r]:
                skip += count
                continue
            if skip:
                yield b"\x1b*b%dY" % skip
                skip = 0
            row = data[off[i]:off[i + 1]]
            pre = b"" if mode == 2 else b"2m"
            yield b"\x1b*b" + pre + b"%dW" % len(row) + row
            mode = 2
            if count > 1:
                yield b"\x1b*b3m0W" + b"\x1b*b0W" * (count - 2)
                mode = 3


class PCL5(Language):
    id = "pcl5"
    title = "HP PCL 5"
    examples = "HP LaserJet, Brother HL, Kyocera, Lexmark, OKI, Ricoh lasers"
    native = ("application/vnd.hp-pcl",)
    color_mode = "RGB"
    dpis = (75, 100, 150, 300, 600)
    default_dpi = 300
    duplex = True
    options = {
        "pjl": "Send a job name first (LaserJet 4 and later). Leave off for older printers.",
        "level": "4 for a LaserJet II or older without compression, 5 for anything newer.",
        "tray": "Paper source number: 1 main tray, 2 manual, 4 lower, 7 automatic.",
    }

    def is_color(self, printer, job):
        return printer.color is True and job.color != "monochrome"

    def encode(self, pages, job, printer):
        pjl = flag(printer, "pjl")
        level = number(printer, "level", 5, 3, 5)
        if pjl:
            yield UEL + b'@PJL JOB NAME="%s"\r\n@PJL ENTER LANGUAGE=PCL\r\n' % ascii_name(job.title)
        yield b"\x1bE"
        setup = None
        for p in pages:
            want = (p.media.name, p.dpi_x)
            if want != setup:
                yield self._setup(p, job, printer)
                setup = want
            yield from self._page(p, level)
            yield b"\x0c"
        yield b"\x1bE"
        if pjl:
            yield UEL + b"@PJL EOJ\r\n" + UEL

    def _setup(self, p: Page, job: JobOptions, printer) -> bytes:
        s = b"\x1b&l%dX" % max(1, min(999, job.copies))
        m = p.media
        if m.pcl is not None:
            s += b"\x1b&l%dA" % m.pcl
        else:
            s += b"\x1b&l101A\x1b&f%dI\x1b&f%dJ" % (round(m.width_pt * 10), round(m.height_pt * 10))
        s += b"\x1b&l0O\x1b&l0E\x1b&l0L"
        tray = printer.options.get("tray")
        if tray is not None:
            s += b"\x1b&l%dH" % number(printer, "tray", 7, -2, 69)
        if job.duplex:
            s += b"\x1b&l%dS" % (2 if job.sides == SHORT_EDGE else 1)
        elif flag(printer, "has_duplexer"):
            s += b"\x1b&l0S"
        s += b"\x1b*t%dR" % p.dpi_x
        return s

    def _page(self, p: Page, level: int) -> Iterator[bytes]:
        left = _margin(p.media, p.dpi_x)
        if p.image.mode == "RGB":
            a = np.asarray(p.image)[:, left:p.width - left]
            yield b"\x1b*v6W\x00\x03\x00\x08\x08\x08\x1b*r0F\x1b*r%dS\x1b*r%dT\x1b*p0x0Y\x1b*r1A" % (
                a.shape[1], a.shape[0])
            # In direct color a skipped row prints black, so blank rows are sent
            # as repeats of a white row instead.
            for y0 in range(0, a.shape[0], 128):
                band = a[y0:y0 + 128].reshape(-1, a.shape[1] * 3)
                groups = rle.group_rows(band)
                data, off = rle.pack_rows(band[[g[0] for g in groups]], "tiff")
                for i, (_, count) in enumerate(groups):
                    row = data[off[i]:off[i + 1]]
                    yield b"\x1b*b2m%dW" % len(row) + row
                    if count > 1:
                        yield b"\x1b*b3m0W" + b"\x1b*b0W" * (count - 2)
            yield b"\x1b*rC"
            return
        img = p.image.crop((left, 0, max(left + 8, p.width - left), p.height))
        bits = ink_bits(img)
        yield b"\x1b*r0F"
        if level >= 5:
            yield b"\x1b*r%dS\x1b*r%dT" % (img.width, img.height)
        yield b"\x1b*p0x0Y\x1b*r1A"
        yield from _rows(bits, "23" if level >= 5 else "0")
        yield b"\x1b*rC" if level >= 5 else b"\x1b*rB"


class PCL3(Language):
    id = "pcl3"
    title = "HP PCL 3 (DeskJet)"
    examples = "HP DeskJet 500 to 1600 series, early OfficeJet, Apollo P-series"
    color_mode = "RGB"
    dpis = (150, 300)
    default_dpi = 300
    options = {"inks": "k (black only), cmy (color cartridge only) or kcmy (both cartridges)."}

    def encode(self, pages, job, printer):
        inks = str(printer.options.get("inks", "kcmy")).lower()
        yield b"\x1bE"
        quality = {3: 1, 4: 0, 5: 2}.get(job.quality, 0)
        for p in pages:
            for _ in range(max(1, job.copies)):
                yield b"\x1b&l%dA" % (p.media.pcl if p.media.pcl is not None else 2)
                yield b"\x1b&l0E\x1b&l0L\x1b*o%dM\x1b*t%dR" % (quality, p.dpi_x)
                left = _margin(p.media, p.dpi_x)
                img = p.image.crop((left, 0, max(left + 8, p.width - left), p.height))
                planes: List[Image.Image]
                if img.mode == "RGB" and inks != "k":
                    planes = separate(img, "diffuse", p.dpi_x, black=(inks != "cmy"))
                    yield b"\x1b*r-%dU" % len(planes)
                else:
                    from ..halftone import to_bilevel
                    planes = [to_bilevel(img, "diffuse", p.dpi_x)]
                    yield b"\x1b*r1U"
                yield b"\x1b*r%dS\x1b*r1A\x1b*b2M" % img.width
                bits = [ink_bits(x) for x in planes]
                used = np.logical_or.reduce([b.any(axis=1) for b in bits])
                skip = 0
                for y0 in range(0, img.height, 256):
                    packed = [rle.pack_rows(b[y0:y0 + 256], "tiff") for b in bits]
                    for i in range(min(256, img.height - y0)):
                        if not used[y0 + i]:
                            skip += 1
                            continue
                        if skip:
                            yield b"\x1b*b%dY" % skip
                            skip = 0
                        out = []
                        for k, (data, off) in enumerate(packed):
                            row = data[off[i]:off[i + 1]]
                            if not bits[k][y0 + i].any():
                                row = b""
                            out.append(b"\x1b*b%d%s" % (len(row), b"W" if k == len(packed) - 1 else b"V") + row)
                        yield b"".join(out)
                yield b"\x1b*rC\x0c"
        yield b"\x1bE"


class PCL3GUI2(Language):
    id = "pcl3gui2"
    title = "HP PCL 3 GUI (modern inkjet)"
    examples = "HP DeskJet, OfficeJet, ENVY, Photosmart, PSC, Smart Tank and Business Inkjet models since about 2000"
    mono_mode = "RGB"                 # these printers take RGB and make their own black
    color_mode = "RGB"
    dpis = (300, 600)
    default_dpi = 300
    edge = 296
    duplex = True
    options = {
        "feed_offset": "Top position correction in thousandths of an inch. The model list sets it for HP's own models.",
        "edges": "Unprinted edges in points, as left,top,right,bottom. 8.4 on every side unless set.",
        "tray": "Paper source number: 7 automatic, 1 the main tray.",
        "media_kind": "Paper type number: 0 plain, 1 light or recycled, 2 matte, 3 or 5 photo paper.",
        "photo_kind": "The number used for photo paper: 5 on newer models, 3 on older ones.",
        "detailed_paper": "true also sends the detailed paper type, for models such as the OfficeJet 5740 and Smart Tank.",
    }
    _SUB = {0: 1084, 1: 1121, 2: 1077, 4: 1083, 5: 1069, 8: 1076}

    def edges(self, printer, media) -> Tuple[int, int, int, int]:
        return tuple(int(round(v * 2540 / 72)) for v in self._points(printer))

    @staticmethod
    def _points(printer) -> Tuple[float, ...]:
        """Left, top, right and bottom edges in points."""
        try:
            v = [float(x) for x in str(printer.options.get("edges") or "8.4").replace(",", " ").split()]
        except ValueError:
            v = []
        v = v * 4 if len(v) == 1 else v
        return tuple(min(144.0, max(0.0, x)) for x in v) if len(v) == 4 else (8.4,) * 4

    def encode(self, pages, job, printer):
        yield (b"\x1bE" + UEL + b'@PJL JOBNAME="%s"\n@PJL SET JOBNAME="%s"\n'
               b"@PJL ENTER LANGUAGE=PCL3GUI\n" % (ascii_name(job.title), ascii_name(job.title)))
        for front, back in each_sheet(pages, job):
            yield from self._page(front, job, printer)
            if back is None and job.duplex:                # an empty back, so the next copy starts a new sheet
                back = replace(front, image=Image.new("L", front.image.size, 255), back=True)
            if back is not None:
                yield from self._page(back, job, printer)
        yield b"\x1bE" + UEL

    def _page(self, p: Page, job: JobOptions, printer) -> Iterator[bytes]:
        dpi = p.dpi_x
        m = p.media
        img = p.image if p.image.mode == "RGB" else p.image.convert("RGB")
        points = self._points(printer)
        left, top, right, bottom = (int(round(v * dpi / 72.0 + 1e-6)) for v in points)
        turned = p.back and job.sides != SHORT_EDGE
        if turned:                      # the sheet turns over end to end, so a book-style back goes in upside down
            left, top, right, bottom = right, bottom, left, top
        a = np.asarray(img)[top:p.height - bottom, left:p.width - right]
        if turned:
            a = a[::-1, ::-1]
        # The paper-feed zero line sits a model-specific distance below the top edge.
        # HP counts the top edge in whole points here.
        first = int(round(points[1])) * dpi // 72 - number(printer, "feed_offset", 70, 0, 1000) * dpi // 1000
        h, w = a.shape[:2]
        kind = number(printer, "photo_kind", 5, 0, 8) if "photo" in job.media_type else 0
        kind = number(printer, "media_kind", kind, 0, 8)
        code = m.pcl if m.pcl is not None else 101
        code = {24: 73}.get(code, code)
        quality = {3: -2, 4: 0, 5: 1}.get(job.quality, 0)
        sub = self._SUB.get(kind, 1084) if flag(printer, "detailed_paper") else 0
        s = b"\x1b&l%dH\x1b&l%dM\x1b&l%dA\x1b*o%dM" % (number(printer, "tray", 7, -2, 99), kind, code, quality)
        s += b"\x1b*o5W\x0d\x03\x00" + bytes((sub >> 8, sub & 255))
        if job.duplex:
            s += b"\x1b&l2S"
        res = bytes((dpi >> 8, dpi & 255)) * 2
        s += b"\x1b*g12W\x06\x07\x00\x01" + res + b"\x0a\x01\x20\x01"
        if job.color == "monochrome" or printer.color is False:
            s += b"\x1b*o5W\x0b\x01\x00\x00\x02"         # black ink only
        s += b"\x1b&u%dD\x1b*t%dR\x1b*r%dS" % (dpi, dpi, w)
        if code == 101:
            pw, ph = int(round(m.width_in * dpi)), int(round(m.height_in * dpi))
            s += b"\x1b*o5W\x0e\x05\x00" + bytes((pw >> 8 & 255, pw & 255))
            s += b"\x1b*o5W\x0e\x06\x00" + bytes((ph >> 8 & 255, ph & 255))
        s += b"\x1b&l-2H\x1b*r1A\x1b*p%dY" % first
        yield s
        white = np.full((1, w), 0xFFFFFE, np.uint32)
        px = np.empty((h, w), np.uint32)
        px[:] = (a[:, :, 0].astype(np.uint32) << 16) | (a[:, :, 1].astype(np.uint32) << 8) | (a[:, :, 2] & 0xFE)
        blank = (px == 0xFFFFFE).all(axis=1)
        seed = white[0]
        y = 0
        while y < h:
            if blank[y]:
                e = y
                while e < h and blank[e]:
                    e += 1
                if e == h:
                    break
                yield b"\x1b*b%dY" % (e - y)
                seed = white[0]
                y = e
                continue
            e = y
            while e < h and not blank[e] and e - y < 128:
                e += 1
            band = px[y:e]
            data, off = mode10_rows(band, np.vstack([seed[None], band[:-1]]))
            parts = []
            for i in range(e - y):
                row = data[off[i]:off[i + 1]]
                parts.append(b"\x1b*b%dW" % len(row))
                parts.append(row)
            yield b"".join(parts)
            seed = px[e - 1]
            y = e
        yield b"\x1b*rC\x0c"


def mode10_rows(rows: np.ndarray, seeds: np.ndarray):
    """HP raster compression method 10 for a band of 24-bit rows (as 0xRRGGBB).

    Each row is described relative to the row above it: runs that match are
    skipped, runs of one color are repeated, and single pixels are sent either
    as a 15-bit difference or as a full color.  Returns (bytes, row offsets).
    """
    n, w = rows.shape
    total = n * w
    cur = rows.reshape(-1)
    up = seeds.reshape(-1)
    same = cur == up
    # Runs break on row starts, color changes, and matching/not matching above.
    brk = np.empty(total, bool)
    brk[0] = True
    brk[1:] = (cur[1:] != cur[:-1]) & ~(same[1:] & same[:-1]) | (same[1:] != same[:-1])
    brk[::w] = True
    starts = np.flatnonzero(brk)
    lens = np.diff(starts, append=total)
    keep = ~same[starts]
    row_of = starts // w
    rs, rl, rr = starts[keep], lens[keep], row_of[keep]
    if len(rs) == 0:
        return b"", np.zeros(n + 1, np.int64)
    rep = rl >= 2
    # Join neighboring single pixels into literal groups.
    new = np.ones(len(rs), bool)
    new[1:] = rep[1:] | rep[:-1] | (rs[1:] != rs[:-1] + rl[:-1]) | (rr[1:] != rr[:-1])
    gi = np.flatnonzero(new)
    t_start = rs[gi]
    t_rep = rep[gi]
    t_count = np.add.reduceat(rl, gi)
    t_row = rr[gi]
    # Pixels copied from the row above, before each token.
    prev_end = np.empty_like(t_start)
    prev_end[0] = t_row[0] * w
    prev_end[1:] = np.where(t_row[1:] == t_row[:-1], t_start[:-1] + t_count[:-1], t_row[1:] * w)
    copy = t_start - prev_end

    # One atom per color sent: repeats send one, literals send all of them.
    natom = np.where(t_rep, 1, t_count)
    a_tok = np.repeat(np.arange(len(gi)), natom)
    a_first = np.cumsum(natom) - natom
    a_idx = np.arange(int(natom.sum())) - a_first[a_tok]
    a_pix = t_start[a_tok] + a_idx
    c, u = cur[a_pix].astype(np.int64), up[a_pix].astype(np.int64)
    dr = (c >> 16) - (u >> 16)
    dg = (c >> 8 & 255) - (u >> 8 & 255)
    db = (c & 255) - (u & 255)
    short = (dr <= 15) & (dr >= -16) & (dg <= 15) & (dg >= -16) & (db <= 30) & (db >= -32)
    a_len = np.where(short, 2, 3)
    # Trailing count bytes: after a repeat's color, or after literal 8, 263, 518...
    rcount = t_count[a_tok]
    trail = np.zeros(len(a_tok), np.int64)
    is_rep = t_rep[a_tok]
    big = is_rep & (rcount - 2 >= 7)
    trail[big] = (rcount[big] - 9) // 255 + 1
    k1 = a_idx + 1
    spill = ~is_rep & (k1 >= 8) & ((k1 - 8) % 255 == 0)
    trail[spill] = 1
    a_size = a_len + trail

    h_vli = np.where(copy >= 3, (copy - 3) // 255 + 1, 0)
    t_size = 1 + h_vli + np.add.reduceat(a_size, a_first)
    t_pos = np.cumsum(t_size) - t_size
    out = np.full(int(t_pos[-1] + t_size[-1]), 255, np.uint8)
    norm = np.where(t_rep, t_count - 2, t_count - 1)
    out[t_pos] = np.where(t_rep, 0x80, 0) | (np.minimum(copy, 3) << 3) | np.minimum(norm, 7)
    hv = h_vli > 0
    out[t_pos[hv] + h_vli[hv]] = (copy[hv] - 3) % 255
    a_cum = np.cumsum(a_size) - a_size
    a_pos = t_pos[a_tok] + 1 + h_vli[a_tok] + a_cum - a_cum[a_first[a_tok]]
    sh = np.flatnonzero(short)
    v = 0x8000 | ((dr[sh] & 31) << 10) | ((dg[sh] & 31) << 5) | ((db[sh] >> 1) & 31)
    out[a_pos[sh]] = v >> 8
    out[a_pos[sh] + 1] = v & 255
    lo = np.flatnonzero(~short)
    v = c[lo] >> 1
    out[a_pos[lo]] = v >> 16
    out[a_pos[lo] + 1] = v >> 8 & 255
    out[a_pos[lo] + 2] = v & 255
    b = np.flatnonzero(big)
    out[a_pos[b] + a_len[b] + trail[b] - 1] = (rcount[b] - 9) % 255
    s = np.flatnonzero(spill)
    out[a_pos[s] + a_len[s]] = np.minimum(255, rcount[s] - k1[s])

    first_tok = np.searchsorted(t_row, np.arange(n + 1))
    ends = np.append(t_pos, len(out))
    return out.tobytes(), ends[first_tok]
