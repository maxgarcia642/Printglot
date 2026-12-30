"""Documents in, printer-resolution pages out.

PDF is rendered by PDFium (the engine inside Chrome).  Photos, text, PWG and
Apple raster are handled directly.  Office files go through LibreOffice, and
PostScript through Ghostscript, but only if those programs are installed; both
run as separate programs, so their licenses do not reach into this code.
"""
from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import zipfile
import zlib
from dataclasses import dataclass
from typing import Iterator, List, Optional

from PIL import Image, ImageOps

from .errors import DocumentError
from .halftone import to_bilevel
from .media import Media, from_size, lookup
from .page import JobOptions, Page
from .rasterfmt import RasterFile
from . import textpdf

PDF = "application/pdf"
PS = "application/postscript"
PWG = "image/pwg-raster"
URF = "image/urf"
JPEG = "image/jpeg"
PNG = "image/png"
TEXT = "text/plain"
OCTET = "application/octet-stream"
OFFICE = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".doc": "application/msword", ".xls": "application/vnd.ms-excel", ".ppt": "application/vnd.ms-powerpoint",
    ".rtf": "application/rtf", ".html": "text/html", ".htm": "text/html",
}
_OFFICE_EXT = {v: k for k, v in OFFICE.items() if k != ".htm"}
OFFICE_TYPES = frozenset(_OFFICE_EXT)     # opening one of these starts LibreOffice
MAX_PIXELS = 520_000_000          # resolution is lowered on huge sheets to stay under this


@dataclass
class Target:
    """What the printer needs each page to look like."""
    dpi_x: int
    dpi_y: int
    mode: str                         # "1", "L" or "RGB"
    media: Media
    halftone: str = "auto"
    max_dots: Optional[int] = None    # print-head width, for receipt and label printers
    trim: bool = False                # cut blank space off the end (rolls)
    wide: int = 90                    # which way to turn a page that lies on its side
    tape: bool = False                # narrow tape: turn such pages on a roll too


# ------------------------------------------------------------ what is this file?

def sniff(path: str) -> str:
    """Work out a file's format from its contents, never from its name."""
    with open(path, "rb") as f:
        head = f.read(4096)
    if not head:
        raise DocumentError("The document is empty.")
    if b"%PDF-" in head[:1024]:
        return PDF
    if head[:4] in (b"RaS2", b"2SaR"):
        return PWG
    if head[:8] == b"UNIRAST\0":
        return URF
    if head[:3] == b"\xff\xd8\xff":
        return JPEG
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return PNG
    if head[:4] in (b"II*\0", b"MM\0*"):
        return "image/tiff"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if head[:2] == b"BM" and len(head) > 26:
        return "image/bmp"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    body = head.lstrip(b"\x04\0\r\n \t")
    if body[:4] == b"%!PS" or body[:2] == b"%!":
        return PS
    if head[:9] == b"\x1b%-12345X" or head[:4] == b"@PJL":
        m = re.search(rb"ENTER\s+LANGUAGE\s*=\s*([A-Za-z0-9]+)", head)
        lang = m.group(1).upper() if m else b""
        if lang == b"POSTSCRIPT":
            return PS
        if lang == b"PDF":
            return PDF
        if lang == b"PCLXL":
            return "application/vnd.hp-pclxl"
        return "application/vnd.hp-pcl"
    if b"HP-PCL XL" in head[:64]:
        return "application/vnd.hp-pclxl"
    if head[:2] in (b"\x1bE", b"\x1b&", b"\x1b*", b"\x1b("):
        return "application/vnd.hp-pcl"
    if b"^XA" in head[:256]:
        return "application/vnd.zebra-zpl"
    if head[:2] == b"\x1b@":
        return "application/vnd.epson.escp"
    if head[:4] == b"PK\x03\x04":
        return _office_kind(path)
    if head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "application/msword"
    if head[:5] == b"{\\rtf":
        return "application/rtf"
    low = body[:512].lower()
    if low.startswith((b"<!doctype html", b"<html")):
        return "text/html"
    control = sum(1 for c in head if c < 32 and c not in (9, 10, 12, 13))
    if control == 0 or control / len(head) < 0.002 and b"\0" not in head:
        return TEXT
    return OCTET


def _office_kind(path: str) -> str:
    """Which office format a ZIP container holds, or OCTET.

    This runs inside the service on files that anyone on the network may have sent, so it
    looks at the container's list of contents only when that list is small, and reads the
    one short member that names the format only when it is short.
    """
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 65536 - 22 - 20))
            tail = f.read()
        end = len(tail) - 22
        if not (end >= 0 and tail[end:end + 4] == b"PK\x05\x06" and tail[-2:] == b"\0\0"):
            end = tail.rfind(b"PK\x05\x06")
        if end < 0 or len(tail) - end < 22:
            raise zipfile.BadZipFile
        entries, listing = struct.unpack_from("<HI", tail, end + 10)
        if tail[max(0, end - 20):end][:4] == b"PK\x06\x07" or entries > 20000 or listing > 4_000_000:
            return OCTET                         # far larger than any office document's list of contents
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            for prefix, ext in (("word/", ".docx"), ("xl/", ".xlsx"), ("ppt/", ".pptx")):
                if any(n.startswith(prefix) for n in names):
                    return OFFICE[ext]
            if "mimetype" in names and z.getinfo("mimetype").file_size <= 200:
                mt = z.read("mimetype").decode("ascii", "replace").strip()
                if mt in _OFFICE_EXT:
                    return mt
    except (zipfile.BadZipFile, zlib.error, struct.error, OSError, ValueError, KeyError, EOFError, RuntimeError,
            NotImplementedError, OverflowError, MemoryError):
        raise DocumentError("This document is damaged (broken ZIP container).")
    return OCTET


# ------------------------------------------------------------ optional converters

def find_program(*names: str) -> Optional[str]:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    if os.name == "nt":
        for base in filter(None, (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"))):
            for rel in ("LibreOffice\\program\\soffice.exe",):
                if "soffice" in names and os.path.exists(os.path.join(base, rel)):
                    return os.path.join(base, rel)
            gs = os.path.join(base, "gs")
            if "gs" in names and os.path.isdir(gs):
                for d in sorted(os.listdir(gs), reverse=True):
                    for exe in ("gswin64c.exe", "gswin32c.exe"):
                        p = os.path.join(gs, d, "bin", exe)
                        if os.path.exists(p):
                            return p
    if os.path.exists("/Applications/LibreOffice.app/Contents/MacOS/soffice") and "soffice" in names:
        return "/Applications/LibreOffice.app/Contents/MacOS/soffice"
    return None


def _run(cmd: List[str], timeout: int, what: str) -> None:
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise DocumentError("%s took too long and was stopped." % what)
    except OSError as e:
        raise DocumentError("%s could not be started (%s)." % (what, e.strerror or "error"))
    if r.returncode != 0:
        raise DocumentError("%s could not convert this document." % what)


def postscript_to_pdf(src: str, dst: str) -> None:
    gs = find_program("gs", "gswin64c", "gswin32c")
    if not gs:
        raise DocumentError("PostScript needs Ghostscript, which is not installed on this computer. "
                            "Print the document as a PDF instead.")
    _run([gs, "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pdfwrite", "-o", dst, src], 300, "Ghostscript")


def office_to_pdf(src: str, fmt: str, dst: str) -> None:
    so = find_program("soffice", "libreoffice")
    if not so:
        raise DocumentError("Office files need LibreOffice, which is not installed on this computer. "
                            "Save the document as a PDF and print that.")
    with tempfile.TemporaryDirectory(prefix="pg-office-") as tmp:
        name = os.path.join(tmp, "document" + _OFFICE_EXT.get(fmt, ".docx"))
        shutil.copyfile(src, name)
        profile = "file:///" + os.path.join(tmp, "profile").replace("\\", "/").lstrip("/")
        _run([so, "-env:UserInstallation=" + profile, "--headless", "--norestore", "--convert-to", "pdf",
              "--outdir", tmp, name], 300, "LibreOffice")
        made = os.path.join(tmp, "document.pdf")
        if not os.path.exists(made):
            raise DocumentError("LibreOffice could not convert this document.")
        shutil.move(made, dst)


# ------------------------------------------------------------ page sources

PDFIUM = threading.RLock()            # the PDF engine must never be entered twice at once


class _Source:
    """One page of input: a physical size, and a way to draw it at any pixel size."""
    natural = True                    # False when the file has no trustworthy physical size

    def __init__(self, width_pt: float, height_pt: float):
        self.width_pt, self.height_pt = width_pt, height_pt

    def draw(self, w: int, h: int, mode: str, crisp: bool) -> Image.Image:
        raise NotImplementedError


class _PdfSource(_Source):
    def __init__(self, page):
        self.page = page
        with PDFIUM:
            w, h = page.get_size()
        super().__init__(w, h)

    def draw(self, w, h, mode, crisp):
        with PDFIUM:
            return self._draw(w, h, mode, crisp)

    def _draw(self, w, h, mode, crisp):
        # Render at the larger scale, then squeeze: some printers have different
        # horizontal and vertical resolution.
        sx, sy = w / self.width_pt, h / self.height_pt
        scale = max(sx, sy) * (1 - 1e-9)     # stops 3300.0000000000005 becoming 3301 pixels
        bmp = self.page.render(scale=scale, grayscale=(mode != "RGB"), rev_byteorder=True,
                               fill_color=(255, 255, 255, 255), prefer_bgrx=False,
                               no_smoothtext=crisp, no_smoothpath=crisp)
        img = bmp.to_pil()
        if img.mode not in ("L", "RGB"):
            img = img.convert("L" if mode != "RGB" else "RGB")
        if img.size != (w, h):
            near = abs(img.width - w) <= 2 and abs(img.height - h) <= 2
            if near:                  # rounding only: pad or crop, never blur
                full = Image.new(img.mode, (w, h), 255 if img.mode == "L" else (255, 255, 255))
                full.paste(img, (0, 0))
                img = full
            else:
                img = img.resize((w, h), Image.Resampling.NEAREST if crisp else Image.Resampling.BOX)
        else:
            img = img.copy()          # detach from PDFium's buffer
        bmp.close()
        return img


class _ImageSource(_Source):
    def __init__(self, img: Image.Image, dpi=None, natural=True):
        self.img = img
        dx, dy = dpi or (150.0, 150.0)
        self.natural = natural
        super().__init__(img.width * 72.0 / dx, img.height * 72.0 / dy)

    def draw(self, w, h, mode, crisp):
        img = self.img
        if mode == "1" and img.mode == "1" and img.size == (w, h):
            return img
        if img.mode == "1" or mode != "RGB":
            img = img.convert("L")
        elif img.mode != "RGB":
            img = img.convert("RGB")
        if img.size == (w, h):
            return img
        shrink = w < img.width or h < img.height
        return img.resize((w, h), Image.Resampling.LANCZOS if shrink else Image.Resampling.BICUBIC)


class Document:
    """An opened document.  Use as a context manager."""

    def __init__(self, path: str, fmt: Optional[str] = None, media: Optional[Media] = None):
        self.path = path
        self.fmt = fmt if fmt and fmt != OCTET else sniff(path)
        self._tmp: List[str] = []
        self._pdf = None
        self._raster: Optional[RasterFile] = None
        self._image: Optional[Image.Image] = None
        self.count: Optional[int] = None
        self._open(media or lookup("na_letter_8.5x11in"))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def close(self):
        if self._pdf is not None:
            with PDFIUM:
                self._pdf.close()
            self._pdf = None
        if self._raster is not None:
            self._raster.close()
            self._raster = None
        if self._image is not None:
            self._image.close()
            self._image = None
        for p in self._tmp:
            try:
                os.unlink(p)
            except OSError:
                pass
        self._tmp = []

    def _temp(self) -> str:
        fd, p = tempfile.mkstemp(prefix="pg-", suffix=".pdf")
        os.close(fd)
        self._tmp.append(p)
        return p

    def _open(self, media: Media):
        fmt = self.fmt
        if fmt == PS:
            p = self._temp()
            postscript_to_pdf(self.path, p)
            return self._open_pdf(p)
        if fmt in _OFFICE_EXT:
            p = self._temp()
            office_to_pdf(self.path, fmt, p)
            return self._open_pdf(p)
        if fmt == TEXT:
            with open(self.path, "rb") as f:
                raw = f.read(20_000_000)
            for enc in ("utf-8-sig", "cp1252", "latin-1"):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            p = self._temp()
            with open(p, "wb") as f:
                f.write(textpdf.build(text, media))
            return self._open_pdf(p)
        if fmt == PDF:
            return self._open_pdf(self.path)
        if fmt in (PWG, URF):
            self._raster = RasterFile(self.path)
            return
        if fmt.startswith("image/"):
            try:
                self._image = Image.open(self.path)
                self.count = getattr(self._image, "n_frames", 1) if fmt == "image/tiff" else 1
                self._image.load()
            except Image.DecompressionBombError:
                raise DocumentError("This picture has more dots than Printglot can hold in memory. Save it smaller and print again.")
            except Exception:
                raise DocumentError("This picture is damaged or in an unsupported format.")
            return
        raise DocumentError("Printglot cannot open this kind of document (%s)." % fmt)

    def _open_pdf(self, path: str):
        import pypdfium2 as pdfium
        try:
            with PDFIUM:
                self._pdf = pdfium.PdfDocument(path)
                self._pdf.init_forms()
                self.count = len(self._pdf)
        except pdfium.PdfiumError as e:
            if "assword" in str(e):
                raise DocumentError("This PDF is protected by a password.")
            raise DocumentError("This PDF is damaged and cannot be opened.")
        if self.count == 0:
            raise DocumentError("This PDF has no pages.")

    def length(self) -> int:
        """The number of pages, counting them if the file does not say."""
        if self.count is None and self._raster is not None:
            f = RasterFile(self.path)
            try:
                self.count = sum(1 for _ in f.pages())
            finally:
                f.close()
        return self.count or 1

    # -------------------------------------------------------- text, for text-only printers

    def text_pages(self, cols: int, rows: int) -> Iterator[List[str]]:
        """Page text placed on a character grid, for daisy-wheel, line and teletype printers."""
        if self._pdf is None:
            raise DocumentError("Only documents with real text can go to a text-only printer, not pictures.")
        for number in range(self.count):
            with PDFIUM:
                page = self._pdf[number]
                w, h = page.get_size()
                tp = page.get_textpage()
                rects = [tp.get_rect(i) for i in range(tp.count_rects())]
                rects = [r + (tp.get_text_bounded(*r),) for r in rects]
                tp.close()
                page.close()
            grid = [[" "] * cols for _ in range(rows)]
            for l, b, r, t, s in rects:
                s = s.replace("\r", " ").replace("\n", " ").rstrip()
                if not s.strip():
                    continue
                y = min(rows - 1, max(0, int((h - (t + b) / 2) / h * rows)))
                x = min(cols - 1, max(0, int(round(l / w * cols))))
                for k, c in enumerate(s):
                    if x + k < cols:
                        grid[y][x + k] = c
            yield ["".join(line).rstrip() for line in grid]

    # -------------------------------------------------------- pixels

    def _sources(self) -> Iterator[_Source]:
        if self._pdf is not None:
            for number in range(self.count):
                with PDFIUM:
                    page = self._pdf[number]
                yield _PdfSource(page)
                with PDFIUM:
                    page.close()
        elif self._raster is not None:
            for p in self._raster.pages():
                self.count = p.total or self.count
                yield _ImageSource(p.image, (p.dpi_x, p.dpi_y))
        else:
            img = self._image
            for i in range(self.count or 1):
                img.seek(i) if i else None
                frame = ImageOps.exif_transpose(img) or img
                if frame.mode in ("RGBA", "LA", "PA") or "transparency" in frame.info:
                    rgba = frame.convert("RGBA")
                    frame = Image.new("RGB", rgba.size, "white")
                    frame.paste(rgba, mask=rgba.getchannel("A"))
                elif frame.mode not in ("1", "L", "RGB"):
                    frame = frame.convert("RGB")
                yield _ImageSource(frame, natural=False)

    def pages(self, target: Target, job: JobOptions) -> Iterator[Page]:
        number = 0
        out = 0
        wanted = None
        if self.count:
            wanted = sum(1 for i in range(1, self.count + 1) if job.wants_page(i))
            if wanted == 0:
                raise DocumentError("The page range does not match any page of this document.")
        for src in self._sources():
            number += 1
            if not job.wants_page(number):
                continue
            out += 1
            yield place(src, target, job, out, wanted)


def _rotate(img: Image.Image, deg: int) -> Image.Image:
    return img if not deg else img.transpose({90: Image.Transpose.ROTATE_90, 180: Image.Transpose.ROTATE_180,
                                             270: Image.Transpose.ROTATE_270}[deg])


def place(src: _Source, t: Target, job: JobOptions, number: int, total: Optional[int]) -> Page:
    """Scale, turn and center one source page on the printer's paper."""
    dx, dy = t.dpi_x, t.dpi_y
    crisp = t.mode == "1"
    mw = t.media.width_pt
    if t.max_dots:
        mw = min(mw, t.max_dots * 72.0 / dx)
    sw, sh = src.width_pt, src.height_pt
    if min(sw, sh) <= 0:
        raise DocumentError("Page %d has no size." % number)
    turn = {3: 0, 4: 90, 5: 270, 6: 180}.get(job.orientation, 0) if not src.natural else (
        180 if job.orientation == 6 else 0)

    if t.media.is_roll:
        if t.tape and turn in (0, 180) and sw > sh:
            turn = (turn + t.wide) % 360
        if turn in (90, 270):
            sw, sh = sh, sw
        cw = max(1, int(round(mw * dx / 72.0)))
        canvas = None
        if src.natural and sw > mw * 1.01 and sw <= t.media.width_pt * 1.03:
            # A page as wide as the paper, on a head that is a little narrower.  Cut off
            # blank edges rather than shrink, because shrinking spoils bar codes.
            canvas = _cut_edges(src, sw, sh, t, cw, turn, crisp)
        if canvas is None:
            scale = mw / sw if (not src.natural or sw > mw * 1.01) else 1.0
            ch = _roll_length(sh * scale, dy, number)
            w = min(cw, max(1, int(round(sw * scale * dx / 72.0))))
            img = _draw(src, w, ch, t.mode, crisp, turn)
            canvas = _canvas(t.mode, cw, ch)
            canvas.paste(img, ((cw - w) // 2, 0))
    else:
        mh = t.media.height_pt
        # A landscape page on portrait paper (or the reverse) is turned to fit.
        if turn in (0, 180) and (sw > sh) != (mw > mh) and abs(sw - sh) > 1 and abs(mw - mh) > 1:
            turn = (turn + t.wide) % 360
        if turn in (90, 270):
            sw, sh = sh, sw
        cw = max(1, int(round(mw * dx / 72.0)))
        ch = max(1, int(round(mh * dy / 72.0)))
        same = abs(sw - mw) <= max(3.0, mw * 0.012) and abs(sh - mh) <= max(3.0, mh * 0.012)
        mode = job.scaling
        if mode in ("auto", "auto-fit"):
            mode = "none" if src.natural and sw <= mw and sh <= mh else "fit"
        if same and mode != "none" or same and job.scaling in ("auto", "auto-fit"):
            w, h = cw, ch
        else:
            scale = {"none": 1.0, "fit": min(mw / sw, mh / sh), "fill": max(mw / sw, mh / sh)}.get(
                mode, min(mw / sw, mh / sh))
            w = max(1, int(round(sw * scale * dx / 72.0)))
            h = max(1, int(round(sh * scale * dy / 72.0)))
        if w * h > MAX_PIXELS * 2:
            raise DocumentError("Page %d is too large to print at this scale." % number)
        img = _draw(src, w, h, t.mode, crisp, turn)
        if (w, h) == (cw, ch):
            canvas = img
        else:
            canvas = _canvas(t.mode, cw, ch)
            canvas.paste(img, ((cw - w) // 2, (ch - h) // 2))
    if t.trim:
        # Computers center a short receipt on the long sheet they asked for; do not feed
        # that blank paper.  Someone who names the roll itself gets the page as drawn.
        canvas = _trim(canvas, dy, top=bool(job.media) and not lookup(job.media).is_roll)
    if t.mode == "1":
        canvas = to_bilevel(canvas, t.halftone, min(dx, dy))
    media = t.media
    return Page(canvas, dx, dy, media, number, total, back=job.duplex and number % 2 == 0)


def _draw(src: _Source, w: int, h: int, mode: str, crisp: bool, turn: int) -> Image.Image:
    if turn in (90, 270):
        return _rotate(src.draw(h, w, mode, crisp), turn)
    return _rotate(src.draw(w, h, mode, crisp), turn)


def _roll_length(points: float, dpi: int, number: int) -> int:
    dots = max(1, int(round(points * dpi / 72.0)))
    if dots > 60000:
        raise DocumentError("Page %d would be more than a few meters long." % number)
    return dots


def _cut_edges(src: _Source, sw: float, sh: float, t: Target, cw: int, turn: int, crisp: bool) -> Optional[Image.Image]:
    """The middle of a page at full size, or None when something is printed at its edges."""
    w = max(cw, int(round(sw * t.dpi_x / 72.0)))
    h = _roll_length(sh, t.dpi_y, 1)
    if w * h > MAX_PIXELS:
        return None
    img = _draw(src, w, h, t.mode, crisp, turn)
    left = (w - cw) // 2
    gray = img if img.mode == "L" else img.convert("L")
    for box in ((0, 0, left, h), (left + cw, 0, w, h)):
        if box[2] > box[0] and gray.crop(box).getextrema()[0] < 250:
            return None
    return img.crop((left, 0, left + cw, h))


def _canvas(mode: str, w: int, h: int) -> Image.Image:
    return Image.new("RGB", (w, h), (255, 255, 255)) if mode == "RGB" else Image.new("L", (w, h), 255)


def _trim(img: Image.Image, dpi: int, top: bool = False) -> Image.Image:
    """Drop blank space below the last mark (and above the first), leaving a small edge."""
    gray = img.convert("L") if img.mode != "L" else img
    box = gray.point(lambda v: 255 if v < 250 else 0).getbbox()
    edge = int(dpi * 0.08) + 1
    bottom = min(img.height, (box[3] if box else 0) + edge)
    first = max(0, box[1] - edge) if top and box else 0
    return img.crop((0, first, img.width, bottom))


def fit_resolution(dpi: int, media: Media) -> int:
    """Lower the resolution of poster-size sheets so a page always fits in memory."""
    h = 0 if media.is_roll else media.height_in
    while dpi > 150 and media.width_in * dpi * h * dpi > MAX_PIXELS:
        dpi //= 2
    return dpi


def page_media(doc: Document) -> Optional[Media]:
    """The size of the first page, when the document has a real physical size."""
    if doc._pdf is not None:
        with PDFIUM:
            w, h = doc._pdf[0].get_size()
        if w > h:
            w, h = h, w
        try:
            return from_size(w * 2540 / 72.0, h * 2540 / 72.0, 150)
        except ValueError:
            return None
    return None
