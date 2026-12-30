"""A test page and a sign, drawn for the printer's own paper size."""
from __future__ import annotations

import time

from . import PRODUCT, __version__, langs, qr
from .media import lookup
from .textpdf import _esc


def _sheet(printer, roll: float):
    """The paper in the printer, and its width and height in points.  Rolls get the height given."""
    from .ipp.server import Offer
    lang = langs.get(printer.language)
    m = lookup(printer.media or Offer(printer).default)
    w, h = m.width_pt, (m.height_pt if not m.is_roll else roll)
    if lang.roll and not m.is_roll and h > w * 3:
        h = w * 1.6
    return m, w, h


def test_page(printer) -> bytes:
    lang = langs.get(printer.language)
    m, w, h = _sheet(printer, 260.0)
    s = min(w / 612.0, h / 792.0)
    small = w < 330 or h < 330
    ops = []

    def text(x, y, size, words, bold=False):
        ops.append(b"BT /%s %.2f Tf %.2f %.2f Td (%s) Tj ET" % (b"F2" if bold else b"F1", size, x, y, _esc(words)))

    def rect(x, y, rw, rh, rgb):
        ops.append(b"%.3f %.3f %.3f rg %.2f %.2f %.2f %.2f re f" % (*rgb, x, y, rw, rh))

    edge = 6 if small else 18
    ops.append(b"0 0 0 RG 1 w %.2f %.2f %.2f %.2f re S" % (edge, edge, w - 2 * edge, h - 2 * edge))
    ops.append(b"0 0 0 rg")
    pad = edge + (8 if small else 36)
    if small:
        y = h - pad - 10
        text(pad, y, 12, PRODUCT + " test", True)
        for words in (printer.name[:34], lang.title[:34], time.strftime("%Y-%m-%d %H:%M")):
            y -= 11
            text(pad, y, 8, words)
        bar = min(14.0, max(6.0, (y - edge) / 5))
        y -= bar + 6
        n = 16
        cell = (w - 2 * pad) / n
        for i in range(n):
            g = i / (n - 1.0)
            rect(pad + i * cell, y, cell + .3, bar, (g, g, g))
        y -= bar + 4
        x = pad
        for lw in (1, 2, 3, 4, 6, 8):
            rect(x, y, lw, bar, (0, 0, 0))
            x += lw * 2 + 4
    else:
        y = h - pad - 26 * s
        text(pad, y, 26 * s, PRODUCT + " test page", True)
        y -= 30 * s
        rows = [("Printer", printer.name), ("Model", printer.make_model or "not reported"),
                ("Language", lang.title), ("Connection", printer.uri[:70]), ("Paper", m.title),
                ("Printed", time.strftime("%Y-%m-%d %H:%M") + "   version " + __version__)]
        for k, v in rows:
            text(pad, y, 11 * s, k, True)
            text(pad + 90 * s, y, 11 * s, str(v)[:80])
            y -= 16 * s
        y -= 34 * s
        full = w - 2 * pad
        for name, colors in (("Color", ((1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 1, 1), (1, 0, 1), (1, 1, 0), (0, 0, 0))),
                             ("Gray", [(i / 15.0,) * 3 for i in range(16)])):
            cell = full / len(colors)
            for i, rgb in enumerate(colors):
                rect(pad + i * cell, y, cell + .3, 34 * s, rgb)
            ops.append(b"0 0 0 rg")
            text(pad, y - 12 * s, 9 * s, name)
            y -= 62 * s
        x = pad
        for lw in (0.25, 0.5, 1, 1.5, 2, 3, 4):
            ops.append(b"%.2f w %.2f %.2f m %.2f %.2f l S" % (lw, x, y, x, y + 34 * s))
            text(x - 4, y - 12 * s, 7 * s, "%g" % lw)
            x += 34 * s
        text(x + 6 * s, y + 12 * s, 9 * s, "Line widths in points")
        y -= 44 * s
        for size in (6, 8, 10, 12, 18):
            text(pad, y, size * s, "%d pt  The quick brown fox jumps over the lazy dog" % size)
            y -= (size + 7) * s
        text(pad, pad, 9 * s, "The frame should sit the same distance from every edge of the sheet.")
    return _pdf(w, h, ops)


# How wide Helvetica's letters are, in thousandths of the type size.  All others are 556.
_WIDTHS = {c: k for k, group in {191: "'", 222: "ijl", 260: "|", 278: " !,./:;I[\\]ft", 333: "()-`r", 334: "{}", 355: '"', 389: "*", 469: "^",
                                 500: "Jcksvxyz", 584: "+<=>~", 611: "FTZ", 667: "&ABEKPSVXY", 722: "CDHNRUw", 778: "GOQ", 833: "Mm",
                                 889: "%", 944: "W", 1015: "@"}.items() for c in group}


def _width(words: str) -> float:
    return sum(_WIDTHS.get(c, 556) for c in words) / 1000.0


def sign(printer, address: str) -> bytes:
    """A sheet to hang beside the printer.  Its code opens the print page on a phone."""
    m, w, h = _sheet(printer, 10_000.0)
    short = min(w, h)
    small = short < 250                                  # a receipt or a label has no room for instructions
    steps = [] if small else ["1.  Join the same Wi-Fi network as this printer.", "2.  Point the camera of your phone at the code.",
                              "3.  Choose a photo or document, and tap Print."]

    def fit(most, *lines):
        """The type size asked for, or the largest at which each of these lines fits on the paper."""
        return min(most, w * .88 / max(1.0, *(_width(x) for x in lines)))

    head, name = fit(short * .11, "Print here"), fit(short * .06, printer.name)
    step, foot = fit(short * .042, *steps) if steps else 0.0, fit(short * .035, address)
    margin, gaps = short * .06, 3 if steps else 2
    lines = (head + name) * 1.4 + step * 1.5 * len(steps) + foot * 1.2
    side = min(w * .8, h - 2 * margin - lines - gaps * short * .03)
    if m.is_roll or langs.get(printer.language).roll:    # no longer than it has to be
        h = min(h, 2 * margin + lines + side + gaps * short * .05)
    spare = h - 2 * margin - lines - side
    gap = min(spare / gaps, short * .07)
    y = h - margin - (spare - gap * gaps) / 2
    ops = [b"0 0 0 rg"]

    def text(x, size, words, face=b"F1"):
        ops.append(b"BT /%s %.2f Tf %.2f %.2f Td (%s) Tj ET" % (face, size, x, y - size, _esc(words)))

    text((w - head * _width("Print here") * 1.08) / 2, head, "Print here", b"F2")      # bold is a little wider
    y -= head * 1.4
    text((w - name * _width(printer.name)) / 2, name, printer.name)
    y -= name * 1.4 + gap
    size, squares = qr.rectangles(address)
    dot = side / size
    for qx, qy, qw in squares:
        ops.append(b"%.3f %.3f %.3f %.3f re" % ((w - side) / 2 + qx * dot, y - (qy + 1) * dot, qw * dot, dot))
    ops.append(b"f")
    y -= side + gap
    left = (w - step * max([_width(x) for x in steps] or [0.0])) / 2
    for words in steps:
        text(left, step, words)
        y -= step * 1.5
    y -= gap if steps else 0
    text((w - foot * _width(address)) / 2, foot, address)
    return _pdf(w, h, ops)


def _pdf(w: float, h: float, ops) -> bytes:
    """A document of one page with these drawing commands."""
    body = b"\n".join(ops)
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Count 1/Kids[3 0 R]>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 %.2f %.2f]/Contents 4 0 R/Resources<</Font<</F1 5 0 R/F2 6 0 R>>>>>>"
            % (w, h), b"<</Length %d>>stream\n%s\nendstream" % (len(body), body),
            b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>",
            b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica-Bold/Encoding/WinAnsiEncoding>>"]
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, o)
    x = len(out)
    out += b"xref\n0 7\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offs)
    return bytes(out + b"trailer<</Size 7/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % x)
