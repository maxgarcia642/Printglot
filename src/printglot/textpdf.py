"""Plain text to PDF, with no font files.

Uses the Courier font every PDF reader must supply, so text files print the same
on every system.
"""
from __future__ import annotations

import textwrap
from typing import List

from .media import Media, lookup


def _esc(s: str) -> bytes:
    b = s.encode("cp1252", "replace")
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def wrap_lines(text: str, cols: int) -> List[str]:
    out: List[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.expandtabs(8).rstrip()
        if len(line) <= cols:
            out.append(line)
        else:
            out.extend(textwrap.wrap(line, cols, drop_whitespace=False, replace_whitespace=False) or [""])
    return out


def build(text: str, media: Media, size: float = 10.0) -> bytes:
    """Lay text out on pages of the given size.  Form feeds start a new page."""
    if media.is_roll or media.width_pt < 260:
        margin, size = 6.0, 7.0
    else:
        margin = 54.0
    if media.is_roll:
        media = lookup("%gx%gmm" % (media.width / 100.0, 297))
    w, h = media.width_pt, media.height_pt
    cols = max(8, int((w - 2 * margin) / (size * 0.6)))
    lead = size * 1.2
    rows = max(1, int((h - 2 * margin) / lead))
    pages: List[List[str]] = []
    for part in text.split("\f"):
        lines = wrap_lines(part, cols)
        while lines and not lines[-1]:
            lines.pop()
        if not lines and pages:
            continue
        for i in range(0, max(1, len(lines)), rows):
            pages.append(lines[i:i + rows])
    objs: List[bytes] = []

    def add(b: bytes) -> int:
        objs.append(b)
        return len(objs)

    add(b"")                                  # 1: catalog
    add(b"")                                  # 2: page tree
    font = add(b"<</Type/Font/Subtype/Type1/BaseFont/Courier/Encoding/WinAnsiEncoding>>")
    kids = []
    for lines in pages:
        body = [b"BT /F1 %.2f Tf %.2f TL %.2f %.2f Td" % (size, lead, margin, h - margin - size)]
        body += [b"(" + _esc(s) + b") Tj T*" for s in lines]
        body.append(b"ET")
        stream = b"\n".join(body)
        c = add(b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream))
        kids.append(add(b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 %.2f %.2f]/Contents %d 0 R"
                        b"/Resources<</Font<</F1 %d 0 R>>>>>>" % (w, h, c, font)))
    objs[0] = b"<</Type/Catalog/Pages 2 0 R>>"
    objs[1] = b"<</Type/Pages/Count %d/Kids[%s]>>" % (len(kids), b" ".join(b"%d 0 R" % k for k in kids))
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, o)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)
