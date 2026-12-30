"""PostScript: from Apple's first LaserWriters to today's office copiers."""
from __future__ import annotations

import base64
import io

from PIL import Image

from ..page import SHORT_EDGE
from .base import Language, ascii_name, flag, number
from .pcl import UEL


def ccitt_g4(img: Image.Image):
    """Fax Group 4 data for a bilevel image, through libtiff inside Pillow.

    Returns (data, inverted).  inverted is True when the fax "white" runs stand
    for ink, which depends on how the TIFF writer labeled the picture.
    """
    buf = io.BytesIO()
    img.save(buf, "TIFF", compression="group4", tiffinfo={278: img.height})
    buf.seek(0)
    t = Image.open(buf)
    off, cnt = t.tag_v2[273], t.tag_v2[279]
    raw = buf.getvalue()
    if len(off) != 1:
        raise ValueError("expected a single fax strip")
    return raw[off[0]:off[0] + cnt[0]], t.tag_v2[262] == 1


class PostScript(Language):
    id = "postscript"
    title = "PostScript"
    examples = "Apple LaserWriter, office lasers and copiers from almost every maker"
    native = ("application/postscript",)
    color_mode = "RGB"
    mono_mode = "1"
    dpis = (300, 600, 1200)
    default_dpi = 600
    duplex = True
    options = {"level": "1 for an early LaserWriter, 2 for most printers, 3 for modern ones.",
               "pjl": "Send a PJL header (needed by some printers that also speak PCL)."}

    def is_color(self, printer, job):
        return printer.color is True and job.color != "monochrome"

    def encode(self, pages, job, printer):
        level = number(printer, "level", 2, 1, 3)
        pjl = flag(printer, "pjl")
        if pjl:
            yield UEL + b'@PJL JOB NAME="%s"\r\n@PJL ENTER LANGUAGE=POSTSCRIPT\r\n' % ascii_name(job.title)
        yield (b"%%!PS-Adobe-3.0\n%%%%Title: %s\n%%%%Creator: Printglot\n%%%%LanguageLevel: %d\n"
               b"%%%%Pages: (atend)\n%%%%EndComments\n" % (ascii_name(job.title), level))
        n = 0
        last = None
        for p in pages:
            n += 1
            w, h = p.media.width_pt, p.media.height_pt
            yield b"%%%%Page: %d %d\n" % (n, n)
            if (w, h) != last and level >= 2:
                duplex = b"/Duplex %s /Tumble %s" % (
                    (b"true", b"true" if job.sides == SHORT_EDGE else b"false") if job.duplex
                    else (b"false", b"false"))
                # Each request stands alone, so a printer without a duplexer or
                # without that paper size still prints the page.
                for want in (b"/PageSize [%.2f %.2f] /ImagingBBox null" % (w, h), duplex,
                             b"/NumCopies %d" % max(1, job.copies)):
                    yield b"mark {<< %s >> setpagedevice} stopped cleartomark\n" % want
                last = (w, h)
            elif level < 2 and n == 1:
                yield b"/#copies %d def\n" % max(1, job.copies)
            yield b"gsave %.4f %.4f scale\n" % (w, h)
            yield from self._image(p, level)
            yield b"\ngrestore showpage\n"
        yield b"%%%%Trailer\n%%%%Pages: %d\n%%%%EOF\n" % n
        if pjl:
            yield UEL + b"@PJL EOJ\r\n" + UEL
        else:
            yield b"\x04"

    def _image(self, p, level):
        img = p.image
        w, h = img.size
        if level < 2:
            if img.mode == "RGB":
                img = img.convert("L")
            bits = 1 if img.mode == "1" else 8
            yield (b"/pgline %d string def\n%d %d %d [%d 0 0 -%d 0 %d] {currentfile pgline readhexstring pop} image\n"
                   % ((w * bits + 7) // 8, w, h, bits, w, h, h))
            raw = img.tobytes()
            for i in range(0, len(raw), 36000):
                block = raw[i:i + 36000]
                yield b"\n".join(block[j:j + 36].hex().encode() for j in range(0, len(block), 36)) + b"\n"
            return
        if img.mode == "1":
            data, inverted = ccitt_g4(img)
            flt = b"<< /K -1 /Columns %d /Rows %d >> /CCITTFaxDecode filter" % (w, h)
            space, bpc, decode = b"/DeviceGray", 1, b"[1 0]" if inverted else b"[0 1]"
        else:
            b = io.BytesIO()
            img.save(b, "JPEG", quality=92, subsampling=0)
            data = b.getvalue()
            flt = b"/DCTDecode filter"
            space, bpc = (b"/DeviceRGB", 8) if img.mode == "RGB" else (b"/DeviceGray", 8)
            decode = b"[0 1 0 1 0 1]" if img.mode == "RGB" else b"[0 1]"
        yield (b"%s setcolorspace\n<< /ImageType 1 /Width %d /Height %d /BitsPerComponent %d\n"
               b"/ImageMatrix [%d 0 0 -%d 0 %d] /Decode %s\n/DataSource currentfile /ASCII85Decode filter %s\n>> image\n"
               % (space, w, h, bpc, w, h, h, decode, flt))
        for i in range(0, len(data), 60000):
            enc = base64.a85encode(data[i:i + 60000], wrapcol=76)
            yield enc + b"\n"
        yield b"~>"
