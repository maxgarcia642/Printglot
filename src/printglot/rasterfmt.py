"""PWG Raster (PWG 5102.4) and Apple Raster (URF): the driverless page formats.

These are what phones, tablets and modern computers send, and what AirPrint and
IPP Everywhere printers accept.
"""
from __future__ import annotations

import mmap
import struct
from typing import Iterable, Iterator, Optional

import numpy as np
from PIL import Image

from . import rle
from .errors import DocumentError
from .halftone import ink_bits
from .media import from_size
from .page import SHORT_EDGE, JobOptions, Page

PWG_HEADER = 1796
MAX_PAGE_BYTES = 1_300_000_000
MAX_SIDE = 200_000


# ---------------------------------------------------------------- writing

def _prepare_back(img: Image.Image, back: bool, sheet_back: str, tumble: bool):
    """Turn the reverse side the way the printer's paper path needs it.

    Returns (image, cross-feed transform, feed transform), PWG 5102.4 table 10.
    """
    if not back or sheet_back == "normal":
        return img, 1, 1
    if sheet_back == "rotated" and not tumble or sheet_back == "manual-tumble" and tumble:
        return img.transpose(Image.Transpose.ROTATE_180), -1, -1
    if sheet_back == "flipped":
        if tumble:
            return img.transpose(Image.Transpose.FLIP_LEFT_RIGHT), -1, 1
        return img.transpose(Image.Transpose.FLIP_TOP_BOTTOM), 1, -1
    return img, 1, 1


def _lines(arr: np.ndarray) -> Iterator[bytes]:
    """Line-repeat byte plus PackBits data, in bands to keep memory flat."""
    n = arr.shape[0]
    for y0 in range(0, n, 256):
        band = arr[y0:y0 + 256]
        groups = rle.group_rows(band)
        data, off = rle.pack_rows(band[[g[0] for g in groups]], "pwg")
        parts = []
        for i, (_, count) in enumerate(groups):
            parts.append(bytes((count - 1,)))
            parts.append(data[off[i]:off[i + 1]])
        yield b"".join(parts)


def _pixels(img: Image.Image) -> np.ndarray:
    if img.mode == "1":
        return ink_bits(img)
    return np.asarray(img)


def write_pwg(pages: Iterable[Page], job: JobOptions, sheet_back: str = "normal") -> Iterator[bytes]:
    yield b"RaS2"
    tumble = job.sides == SHORT_EDGE
    for p in pages:
        img, cross, feed = _prepare_back(p.image, p.back, sheet_back, tumble)
        bpp, bpc, space, colors = {"1": (1, 1, 3, 1), "L": (8, 8, 18, 1), "RGB": (24, 8, 19, 3)}[img.mode]
        w, h = img.size
        bpl = (w * bpp + 7) // 8
        hdr = bytearray(PWG_HEADER)

        def text(off, s):
            b = s.encode("ascii", "replace")[:63]
            hdr[off:off + len(b)] = b

        def u32(off, *vals):
            struct.pack_into(">%dI" % len(vals), hdr, off, *[v & 0xFFFFFFFF for v in vals])

        text(0, "PwgRaster")
        text(128, job.media_type)
        u32(272, int(job.duplex))
        u32(276, p.dpi_x, p.dpi_y)
        u32(340, 1)
        u32(352, int(round(p.media.width_pt)), int(round(h * 72.0 / p.dpi_y)))
        u32(368, int(tumble))
        u32(372, w, h)
        u32(384, bpc, bpp, bpl, 0, space)
        u32(420, colors)
        u32(452, p.total or 0, cross, feed)
        u32(480, 0xFFFFFF, job.quality)
        text(1732, p.media.name)
        yield bytes(hdr)
        yield from _lines(_pixels(img))


def write_urf(pages: Iterable[Page], job: JobOptions, sheet_back: str = "normal") -> Iterator[bytes]:
    first = True
    tumble = job.sides == SHORT_EDGE
    for p in pages:
        img, _, _ = _prepare_back(p.image, p.back, sheet_back, tumble)
        if img.mode == "1":
            img = img.convert("L")          # URF has no 1-bit form
        if first:
            yield b"UNIRAST\0" + struct.pack(">I", p.total or 0)
            first = False
        rgb = img.mode == "RGB"
        yield struct.pack(">8B4xIII8x", 24 if rgb else 8, 1 if rgb else 0,
                          (2 if tumble else 3) if job.duplex else 1, job.quality, 0, 0, 0, 0,
                          img.width, img.height, p.dpi_x)
        yield from _lines(_pixels(img))


# ---------------------------------------------------------------- reading

class RasterFile:
    """Read PWG Raster, CUPS Raster v2 (byte-order aware) or Apple Raster pages."""

    def __init__(self, path: str):
        self._f = open(path, "rb")
        try:
            self._mm = mmap.mmap(self._f.fileno(), 0, access=mmap.ACCESS_READ)
        except ValueError:
            self._f.close()
            raise DocumentError("The raster file is empty.")
        head = self._mm[:12]
        self.kind: Optional[str] = None
        self.order = ">"
        self.total = None
        if head[:4] == b"RaS2":
            self.kind, self.pos = "pwg", 4
        elif head[:4] == b"2SaR":
            self.kind, self.pos, self.order = "pwg", 4, "<"
        elif head[:8] == b"UNIRAST\0" and len(head) == 12:
            self.kind, self.pos = "urf", 12
            self.total = struct.unpack(">I", head[8:12])[0] or None
        else:
            self.close()
            raise DocumentError("This is not PWG or Apple raster data.")

    def close(self):
        try:
            self._mm.close()
        finally:
            self._f.close()

    def pages(self) -> Iterator[Page]:
        n = 0
        while self.pos < len(self._mm):
            size = PWG_HEADER if self.kind == "pwg" else 32
            raw = self._mm[self.pos:self.pos + size]
            if len(raw) < size:
                if n and not raw.strip(b"\0"):
                    return
                raise DocumentError("The raster file ends in the middle of a page header.")
            self.pos += size
            n += 1
            yield self._page(raw, n)

    def _page(self, raw: bytes, number: int) -> Page:
        if self.kind == "pwg":
            def u(off):
                return struct.unpack_from(self.order + "I", raw, off)[0]
            xres, yres = u(276), u(280)
            w, h, bpc, bpp, bpl, order, space = (u(372), u(376), u(384), u(388), u(392), u(396), u(400))
            total = u(452) or None
            if order != 0:
                raise DocumentError("Planar and banded raster is not supported.")
            chans = {3: "K", 18: "W", 0: "W", 19: "RGB", 20: "RGB", 1: "RGB", 6: "CMYK"}.get(space)
        else:
            bpp, space = raw[0], raw[1]
            w, h, xres = struct.unpack_from(">III", raw, 12)
            yres, total = xres, self.total
            chans = {0: "W", 4: "W", 1: "RGB", 3: "RGB", 5: "RGB", 6: "CMYK"}.get(space)
            bpc = bpp // {"W": 1, "RGB": 3, "CMYK": 4}.get(chans or "", 1)
            bpl = (w * bpp + 7) // 8
        if chans is None:
            raise DocumentError("Raster color space %d is not supported." % space)
        want = {("K", 1): 1, ("K", 8): 8, ("K", 16): 16, ("W", 1): 1, ("W", 8): 8, ("W", 16): 16,
                ("RGB", 8): 24, ("RGB", 16): 48, ("CMYK", 8): 32, ("CMYK", 16): 64}.get((chans, bpc))
        if want is None or bpp != want or bpl != (w * bpp + 7) // 8:
            raise DocumentError("Raster page %d has inconsistent pixel settings." % number)
        if not (0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE and bpl * h <= MAX_PAGE_BYTES
                and 30 <= xres <= 5000 and 30 <= yres <= 5000):
            raise DocumentError("Raster page %d has an unreasonable size." % number)
        data = self._unpack(bpl, h, max(1, bpp // 8), b"\0" if chans in ("K", "CMYK") else b"\xff", number)
        img = self._image(data, chans, bpc, w, h, bpl)
        try:
            media = from_size(w * 2540.0 / xres, h * 2540.0 / yres, 60)
        except ValueError:
            raise DocumentError("Raster page %d has an unreasonable size." % number)
        return Page(img, xres, yres, media, number, total)

    def _unpack(self, bpl: int, height: int, unit: int, white: bytes, number: int) -> bytearray:
        mm, pos, end = self._mm, self.pos, len(self._mm)
        out = bytearray(white) * (bpl * height)
        y = 0
        while y < height:
            if pos >= end:
                raise DocumentError("Raster page %d is cut short." % number)
            rep = mm[pos] + 1
            pos += 1
            parts = []
            got = 0
            while got < bpl:
                if pos >= end:
                    raise DocumentError("Raster page %d is cut short." % number)
                c = mm[pos]
                pos += 1
                if c < 128:
                    parts.append(mm[pos:pos + unit] * (c + 1))
                    pos += unit
                    got += unit * (c + 1)
                elif c > 128:
                    n = unit * (257 - c)
                    parts.append(mm[pos:pos + n])
                    pos += n
                    got += n
                else:                       # Apple Raster: rest of the line is white
                    parts.append(white * (bpl - got))
                    got = bpl
            line = b"".join(parts)[:bpl]
            if len(line) < bpl:
                raise DocumentError("Raster page %d is cut short." % number)
            rep = min(rep, height - y)
            out[y * bpl:(y + rep) * bpl] = line * rep
            y += rep
        self.pos = pos
        return out

    @staticmethod
    def _image(data: bytearray, chans: str, bpc: int, w: int, h: int, bpl: int) -> Image.Image:
        if bpc == 1:
            a = np.frombuffer(data, np.uint8)
            if chans == "K":
                a = ~a
            return Image.frombytes("1", (w, h), a.tobytes())
        a = np.frombuffer(data, np.uint8)
        if bpc == 16:
            a = a[::2]                      # keep the high bytes (network order)
        if chans in ("W", "K"):
            a = a.reshape(h, w)
            return Image.fromarray(255 - a if chans == "K" else a.copy())       # 2-D bytes: gray
        if chans == "RGB":
            return Image.fromarray(a.reshape(h, w, 3).copy())                   # 3 bytes deep: RGB
        cmyk = a.reshape(h, w, 4).astype(np.uint16)
        k = 255 - cmyk[:, :, 3:4]
        rgb = ((255 - cmyk[:, :, :3]) * k + 127) // 255
        return Image.fromarray(rgb.astype(np.uint8))
