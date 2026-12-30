"""The contract every printer language follows.

An encoder says what kind of pages it wants (resolution, color depth, trimmed
or full sheets), then turns those pages into the bytes the printer understands.
Adding support for a new family of printers means writing one of these classes.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Iterator, Optional, Tuple

from ..media import Media, lookup
from ..page import JobOptions, Page
from ..render import Target, fit_resolution


class Language:
    id = ""
    title = ""
    group = "Page printers"
    examples = ""
    native: Tuple[str, ...] = ()      # document formats the printer takes as they are
    mono_mode = "1"
    color_mode: Optional[str] = None  # None: black only
    dpis: Tuple[int, ...] = (300, 600)
    default_dpi: Any = 300            # an int, or (x, y)
    roll = False
    head_dots: Optional[int] = None
    default_media = "na_letter_8.5x11in"
    media_names: Tuple[str, ...] = ()
    duplex = False
    options: Dict[str, str] = {}      # option name -> plain-language help
    text_only = False                 # receives lines of text instead of pictures
    file_based = False                # receives a PDF file instead of pictures
    edge = 423                        # unprinted edge on every side, in hundredths of a millimeter

    # -- what the renderer should produce
    def resolution(self, printer, job: Optional[JobOptions] = None) -> Tuple[int, int]:
        d = printer.dpi or self.default_dpi
        return (d, d) if isinstance(d, int) else (int(d[0]), int(d[1]))

    def is_color(self, printer, job: JobOptions) -> bool:
        return bool(self.color_mode) and printer.color is not False and job.color != "monochrome"

    def two_sided(self, printer) -> bool:
        """Whether this printer can be told to print on both sides of a sheet."""
        return self.duplex

    def media(self, printer, job: JobOptions) -> Media:
        m = lookup(job.media or printer.media or self.default_media)
        if self.roll and not m.is_roll and m.name not in self.media_names:
            # Computers ask for a sheet such as 80 x 200 mm.  On a roll only the width
            # means anything, so use the roll and stop after the last printed line.
            loaded = lookup(printer.media or self.default_media)
            rolls = [loaded] + [lookup(n) for n in self.media_names]
            m = next((r for r in rolls if r.is_roll and abs(r.width - m.width) <= 150), m)
        return m

    def target(self, printer, job: JobOptions) -> Target:
        dx, dy = self.resolution(printer, job)
        m = self.media(printer, job)
        if dx == dy:
            dx = dy = fit_resolution(dx, m)
        head = number(printer, "head_dots", self.head_dots or 0, 0, 100000) or None
        return Target(dx, dy, self.color_mode if self.is_color(printer, job) else self.mono_mode, m,
                      printer.options.get("halftone", "auto"), head,
                      trim=self.roll and m.is_roll)

    def edges(self, printer, media: Media) -> Tuple[int, int, int, int]:
        """Unprinted edges to announce: left, top, right and bottom, in hundredths of a millimeter."""
        return (self.edge,) * 4

    # -- what the printer should receive
    def encode(self, pages: Iterable[Page], job: JobOptions, printer) -> Iterator[bytes]:
        raise NotImplementedError


def flag(printer, name: str, default: bool = False) -> bool:
    v = printer.options.get(name, default)
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)


def number(printer, name: str, default: int, low: int, high: int) -> int:
    try:
        v = int(float(printer.options.get(name, default)))
    except (TypeError, ValueError, OverflowError):      # not a number, or not a sensible one
        v = default
    return max(low, min(high, v))


def ascii_name(text: str, limit: int = 60) -> bytes:
    """Text that is safe inside a printer command: letters, digits and a few marks."""
    keep = "".join(c if c.isascii() and (c.isalnum() or c in " ._-") else "_" for c in text)
    return keep[:limit].strip().encode("ascii") or b"job"


def each_copy(pages: Iterable[Page], copies: int) -> Iterator[Page]:
    """Repeat pages for printers that have no copy counter of their own."""
    for p in pages:
        for _ in range(max(1, copies)):
            yield p


def each_sheet(pages: Iterable[Page], job: JobOptions) -> Iterator[Tuple[Page, Optional[Page]]]:
    """Sheets of paper as (front, back), every copy in turn, for printers that count neither.

    Two-sided copies have to repeat the whole sheet.  Repeating single pages would put
    page 1 on both sides of the first sheet.  The back is None when nothing goes there.
    """
    pages = iter(pages)
    for front in pages:
        back = next(pages, None) if job.duplex else None
        for _ in range(max(1, job.copies)):
            yield front, back
