"""Formats that modern "driverless" printers accept directly."""
from __future__ import annotations

import io
import zlib
from typing import Iterator, List


from .. import rasterfmt
from ..errors import LanguageError
from .base import Language, number
from .postscript import ccitt_g4


class _Offsets:
    """Writes PDF objects while remembering where each one starts."""

    def __init__(self, first: bytes):
        self.pos = len(first)
        self.offs: List[int] = [0]

    def obj(self, num: int, body: bytes) -> bytes:
        while len(self.offs) <= num:
            self.offs.append(0)
        self.offs[num] = self.pos
        b = b"%d 0 obj\n%s\nendobj\n" % (num, body)
        self.pos += len(b)
        return b

    def tail(self, root: int = 1) -> bytes:
        x = b"xref\n0 %d\n0000000000 65535 f \n" % len(self.offs)
        x += b"".join(b"%010d 00000 n \n" % o for o in self.offs[1:])
        return x + b"trailer<</Size %d/Root %d 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (len(self.offs), root, self.pos)


class PDF(Language):
    id = "pdf"
    title = "PDF"
    group = "Driverless"
    examples = "Printers with PDF Direct, print-to-file, and any app that opens PDF"
    native = ("application/pdf",)
    mono_mode = "1"
    color_mode = "RGB"
    dpis = (300, 600)
    default_dpi = 300
    duplex = True

    def encode(self, pages, job, printer):
        head = b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n"
        yield head
        w = _Offsets(head)
        kids = []
        num = 3
        for p in pages:
            img = p.image
            if img.mode == "1":
                data, inv = ccitt_g4(img)
                spec = (b"/ColorSpace/DeviceGray/BitsPerComponent 1/Filter/CCITTFaxDecode/DecodeParms<</K -1/Columns %d"
                        b"/Rows %d>>/Decode%s" % (img.width, img.height, b"[1 0]" if inv else b"[0 1]"))
            else:
                space = b"/DeviceRGB" if img.mode == "RGB" else b"/DeviceGray"
                flat = zlib.compress(img.tobytes(), 6)
                b = io.BytesIO()
                img.save(b, "JPEG", quality=92, subsampling=0)
                data, flt = (flat, b"/FlateDecode") if len(flat) <= b.tell() else (b.getvalue(), b"/DCTDecode")
                spec = b"/ColorSpace%s/BitsPerComponent 8/Filter%s" % (space, flt)
            pw, ph = img.width * 72.0 / p.dpi_x, img.height * 72.0 / p.dpi_y
            yield w.obj(num, b"<</Type/XObject/Subtype/Image/Width %d/Height %d%s/Length %d>>stream\n%s\nendstream"
                        % (img.width, img.height, spec, len(data), data))
            draw = b"q %.4f 0 0 %.4f 0 0 cm /I Do Q" % (pw, ph)
            yield w.obj(num + 1, b"<</Length %d>>stream\n%s\nendstream" % (len(draw), draw))
            yield w.obj(num + 2, b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 %.4f %.4f]/Contents %d 0 R"
                                 b"/Resources<</XObject<</I %d 0 R>>>>>>" % (pw, ph, num + 1, num))
            kids.append(num + 2)
            num += 3
        yield w.obj(1, b"<</Type/Catalog/Pages 2 0 R>>")
        yield w.obj(2, b"<</Type/Pages/Count %d/Kids[%s]>>" % (len(kids), b" ".join(b"%d 0 R" % k for k in kids)))
        yield w.tail()


class PCLm(Language):
    id = "pclm"
    title = "PCLm"
    group = "Driverless"
    examples = "Wi-Fi Direct and Mopria inkjets, many HP models"
    native = ("application/PCLm",)
    mono_mode = "L"
    color_mode = "RGB"
    dpis = (300, 600)
    default_dpi = 300
    edge = 296
    duplex = True
    options = {"strip": "Lines per strip; the printer reports its preferred value over IPP (usually 16)."}

    def encode(self, pages, job, printer):
        strip = number(printer, "strip", 16, 1, 256)
        head = b"%PDF-1.7\n%PCLm 1.0\n"
        yield head
        w = _Offsets(head)
        kids = []
        num = 3
        for p in pages:
            img = p.image
            rgb = img.mode == "RGB"
            space = b"/DeviceRGB" if rgb else b"/DeviceGray"
            tops = list(range(0, img.height, strip))
            page_no, body_no, first = num, num + 1, num + 2
            num = first + len(tops)
            scale = 72.0 / p.dpi_x
            pw, ph = img.width * scale, img.height * 72.0 / p.dpi_y
            # Zero-padded, because some readers take strips in alphabetical order.
            names = b"".join(b"/Image%05d %d 0 R" % (i, first + i) for i in range(len(tops)))
            yield w.obj(page_no, b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 %.4f %.4f]/Contents[%d 0 R]"
                                 b"/Resources<</XObject<<%s>>>>>>" % (pw, ph, body_no, names))
            kids.append(page_no)
            # Work in dots so strips meet exactly.
            draw = [b"%.6f 0 0 %.6f 0 0 cm" % (scale, 72.0 / p.dpi_y)]
            for i, y in enumerate(tops):
                n = min(strip, img.height - y)
                draw.append(b"/P <</MCID 0>> BDC q\n%d 0 0 %d 0 %d cm\n/Image%05d Do Q" % (
                    img.width, n, img.height - y - n, i))
            body = b"\n".join(draw) + b"\n"
            yield w.obj(body_no, b"<</Length %d>>stream\n%sendstream" % (len(body), body))
            for i, y in enumerate(tops):
                n = min(strip, img.height - y)
                data = zlib.compress(img.crop((0, y, img.width, y + n)).tobytes(), 6)
                yield w.obj(first + i, b"<</Type/XObject/Subtype/Image/Width %d/Height %d/ColorSpace%s"
                                       b"/BitsPerComponent 8/Filter/FlateDecode/Name/ColorStrip/Length %d>>stream\n%s\nendstream"
                            % (img.width, n, space, len(data), data))
        yield w.obj(1, b"<</Type/Catalog/Pages 2 0 R>>")
        yield w.obj(2, b"<</Type/Pages/Count %d/Kids[%s]>>" % (len(kids), b" ".join(b"%d 0 R" % k for k in kids)))
        yield w.tail()


class JPEG(Language):
    id = "jpeg"
    title = "JPEG"
    group = "Driverless"
    examples = "Photo printers and most inkjets with IPP; one picture per job"
    native = ("image/jpeg",)
    mono_mode = "L"
    color_mode = "RGB"
    dpis = (300, 600)
    default_dpi = 300

    def encode(self, pages, job, printer):
        n = 0
        for p in pages:
            n += 1
            if n > 1:
                raise LanguageError("This printer takes one picture per job. Print one page at a time.")
            b = io.BytesIO()
            img = p.image.convert("L") if p.image.mode == "1" else p.image
            img.save(b, "JPEG", quality=93, subsampling=0, dpi=(p.dpi_x, p.dpi_y))
            yield b.getvalue()


class PWG(Language):
    id = "pwg"
    title = "PWG Raster (IPP Everywhere)"
    group = "Driverless"
    examples = "IPP Everywhere and Mopria printers"
    native = ("image/pwg-raster",)
    mono_mode = "L"
    color_mode = "RGB"
    dpis = (150, 300, 600)
    default_dpi = 300
    edge = 296
    duplex = True

    def encode(self, pages, job, printer) -> Iterator[bytes]:
        return rasterfmt.write_pwg(pages, job, str(printer.options.get("sheet_back", "normal")))


class URF(Language):
    id = "urf"
    title = "Apple Raster (AirPrint)"
    group = "Driverless"
    examples = "AirPrint printers, including the HP OfficeJet 5740"
    native = ("image/urf",)
    mono_mode = "L"
    color_mode = "RGB"
    dpis = (300, 600)
    default_dpi = 300
    edge = 296
    duplex = True

    def encode(self, pages, job, printer) -> Iterator[bytes]:
        return rasterfmt.write_urf(pages, job, str(printer.options.get("sheet_back", "normal")))


