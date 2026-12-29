"""A test page drawn for the printer's own paper size."""
from __future__ import annotations

import time

from . import PRODUCT, __version__, langs
from .media import lookup
from .textpdf import _esc


def test_page(printer) -> bytes:
    from .ipp.server import Offer
    lang = langs.get(printer.language)
    offer = Offer(printer)
    m = lookup(printer.media or offer.default)
    w, h = m.width_pt, (m.height_pt if not m.is_roll else 260.0)
    if lang.roll and not m.is_roll and h > w * 3:
        h = w * 1.6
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
