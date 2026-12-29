"""One job, start to finish: open, render, translate, send."""
from __future__ import annotations

import os
import struct
import tempfile
from dataclasses import replace
from typing import Callable, Iterator, Optional

from . import firmware, langs, rasterfmt
from .config import Printer
from .errors import DocumentError, LanguageError, PrintglotError, SendFailed, Unreachable
from .media import lookup
from .page import ONE_SIDED, JobOptions
from .render import OCTET, PDF, PWG, URF, Document, sniff
from .transports import Sending, open_transport

RAW_TYPES = ("application/vnd.hp-pcl", "application/vnd.hp-pclxl", "application/postscript",
             "application/vnd.zebra-zpl", "application/vnd.epson.escp")


def content_type(printer: Printer) -> str:
    """The name for our output that this printer knows, or the general one."""
    lang = langs.get(printer.language)
    if lang.id == "system":
        return PDF
    known = {f.lower() for f in (printer.caps or {}).get("formats", [])}
    return next((f for f in lang.native if not known or f.lower() in known), OCTET)


def tuned(printer: Printer, job: JobOptions) -> Printer:
    """A copy of the printer with details the real device reported about itself."""
    from .ipp.client import pick_resolution
    caps = printer.caps or {}
    p = Printer(**dict(printer.__dict__))
    p.options = dict(printer.options)
    if printer.language in ("urf", "pwg"):
        p.options.setdefault("sheet_back", caps.get(printer.language + "_back", "normal"))
    if printer.language == "pclm" and caps.get("pclm_strip"):
        p.options.setdefault("strip", caps["pclm_strip"])
    if p.dpi is None and caps:
        r = pick_resolution(caps, printer.language, job.quality)
        if r and r in range(100, 1201):
            p.dpi = r
    if p.color is None and caps.get("formats"):
        p.color = bool(caps.get("color"))
    return p


def _simple(job: JobOptions) -> bool:
    return not job.page_ranges and job.orientation == 3 and job.scaling in ("auto", "none")


def can_pass_through(printer: Printer, path: str, fmt: str, job: JobOptions, ticket: bool) -> bool:
    """True when the printer can take this file exactly as it is."""
    lang = langs.get(printer.language)
    accepted = {f.lower() for f in lang.native}
    if ticket:
        accepted |= {f.lower() for f in printer.caps.get("formats", [])} - {OCTET}
    if fmt.lower() not in accepted:
        return False
    if fmt in RAW_TYPES and fmt.lower() in {f.lower() for f in lang.native}:
        return True                              # already in the printer's own language
    if not _simple(job) or (not ticket and (job.copies > 1 or job.duplex)):
        return False
    if fmt in (PWG, URF):
        # Raster is only right for the exact resolution and color it was made for.
        caps = printer.caps
        try:
            rf = rasterfmt.RasterFile(path)
            try:
                p = next(rf.pages(), None)
            finally:
                rf.close()
        except DocumentError:
            return False
        if p is None or p.dpi_x != p.dpi_y:
            return False
        if fmt == URF:
            kind = "SRGB24" if p.image.mode == "RGB" else "W8"
            return p.dpi_x in caps.get("urf_res", []) and kind in caps.get("urf", []) and not job.duplex
        kind = {"RGB": "srgb_8", "L": "sgray_8", "1": "black_1"}[p.image.mode]
        return p.dpi_x in caps.get("pwg_res", []) and kind in caps.get("pwg_types", []) and not job.duplex
    if job.color == "monochrome" and fmt.startswith(("image/", PDF)) and not ticket:
        return False
    return True


def _file(path: str) -> Iterator[bytes]:
    with open(path, "rb") as f:
        while True:
            b = f.read(65536)
            if not b:
                return
            yield b


def translate(printer: Printer, path: str, fmt: str, job: JobOptions,
              on_page: Callable[[int, Optional[int]], None] = lambda n, total: None) -> Iterator[bytes]:
    """The document in the printer's own language."""
    lang = langs.get(printer.language)
    try:
        yield from _translate(printer, lang, path, fmt, job, on_page)
    except PrintglotError:
        raise
    except (ValueError, TypeError, IndexError, KeyError, ArithmeticError, struct.error) as e:
        # A language can only say what its printers can do.  Paper far wider or longer than they take, or a
        # resolution they do not have, ends here: say so in plain words instead of naming a fault inside.
        size = lookup(job.media or printer.media or lang.default_media).title
        raise LanguageError("This page cannot be written for '%s' as it is set up (%s, paper %s). Check the paper size and "
                            "the resolution set for this printer. (%s: %s)"
                            % (printer.name, lang.title, size, type(e).__name__, str(e)[:120]))


def _translate(printer: Printer, lang, path: str, fmt: str, job: JobOptions, on_page) -> Iterator[bytes]:
    media = lookup(job.media or printer.media or lang.default_media)
    if job.duplex and not lang.two_sided(printer):
        job = replace(job, sides=ONE_SIDED)                 # so no page is drawn as the back of another
    with Document(path, fmt, media) as doc:
        def counted(pages):
            for i, p in enumerate(pages, 1):
                on_page(i, doc.count)
                yield p
        if lang.text_only:
            if doc.count and not any(job.wants_page(i) for i in range(1, doc.count + 1)):
                raise DocumentError("The page range does not match any page of this document.")
            pages = (p for i, p in enumerate(doc.text_pages(*lang.grid(printer)), 1) if job.wants_page(i))
            yield from lang.encode_text(counted(pages), job, printer)
        elif lang.file_based:
            if fmt == PDF and _simple(job):
                yield from lang.encode_file(path, job, printer)
                on_page(doc.count or 1, doc.count)
                return
            # Draw the pages first, then hand the driver a clean PDF.
            maker = langs.get("pdf")
            tmp_printer = Printer("tmp", "tmp", printer.uri, "pdf", dpi=300, media=printer.media,
                                  color=job.color != "monochrome")
            fd, name = tempfile.mkstemp(prefix="pg-", suffix=".pdf")
            try:
                with os.fdopen(fd, "wb") as f:
                    for b in maker.encode(counted(doc.pages(maker.target(tmp_printer, job), job)), job, tmp_printer):
                        f.write(b)
                yield from lang.encode_file(name, job, printer)
            finally:
                os.unlink(name)
        else:
            yield from lang.encode(counted(doc.pages(lang.target(printer, job), job)), job, printer)


def print_file(printer: Printer, path: str, job: JobOptions, fmt: Optional[str] = None,
               ctx: Optional[Sending] = None, on_page=lambda n, total: None) -> Sending:
    """Print one file.  Raises a PrintglotError with a readable message on failure."""
    printer = tuned(printer, job)
    lang = langs.get(printer.language)
    fmt = fmt if fmt and fmt != OCTET else sniff(path)
    ctx = ctx or Sending()
    ctx.job = job
    link = open_transport(printer.uri)
    ticket = getattr(link, "takes_ticket", False)
    if can_pass_through(printer, path, fmt, job, ticket):
        ctx.content_type = fmt

        def make():
            return _file(path)
    else:
        if fmt in RAW_TYPES and fmt != "application/postscript":
            raise DocumentError("This file is already in a printer language (%s) that '%s' does not speak."
                                % (fmt.split("/")[-1], printer.name))
        ctx.content_type = content_type(printer)
        if lang.id == "jpeg":
            _picture_by_picture(printer, path, fmt, job, ctx, link, on_page)
            return ctx

        def make():
            return translate(printer, path, fmt, job, on_page)
    if ticket:
        link.print_again(make, ctx, printer.caps)
        return ctx
    firmware.wake(printer, link, ctx)
    repeat = job.copies if lang.group == "Driverless" and ctx.content_type == content_type(printer) else 1
    _copy_by_copy(link, make, ctx, repeat)
    return ctx


def _copy_by_copy(link, make, ctx: Sending, copies: int) -> None:
    """For printers that do not count: the job once for every copy."""
    for n in range(max(1, copies)):
        try:
            link.send(make(), ctx)
        except Unreachable as e:
            if n == 0:
                raise
            raise SendFailed("The printer stopped answering after copy %d of %d. %s" % (n, copies, e))


def _picture_by_picture(printer: Printer, path: str, fmt: str, job: JobOptions, ctx: Sending, link, on_page) -> None:
    """Photo printers that only take JPEG get every page as a job of its own."""
    with Document(path, fmt, lookup(job.media or printer.media or "letter")) as doc:
        pages = [n for n in range(1, doc.length() + 1) if job.wants_page(n)]
    if not pages:
        raise DocumentError("The page range does not match any page of this document.")
    for i, n in enumerate(pages, 1):
        one = replace(job, page_ranges=[(n, n)], sides=ONE_SIDED)
        ctx.job = one

        def make():
            return translate(printer, path, fmt, one, lambda _n, _total: on_page(i, len(pages)))
        try:
            if getattr(link, "takes_ticket", False):
                link.print_again(make, ctx, printer.caps)
            else:
                _copy_by_copy(link, make, ctx, min(job.copies, 100))
        except Unreachable as e:
            if i == 1:
                raise
            raise SendFailed("The printer stopped answering after page %d. %s" % (pages[i - 2], e))
