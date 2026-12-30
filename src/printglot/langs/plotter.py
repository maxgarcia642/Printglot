"""Pen plotters (HP-GL) and large-format raster plotters (HP-GL/2 + HP RTL)."""
from __future__ import annotations

import numpy as np

from .. import rle
from ..halftone import ink_bits
from .base import Language, ascii_name, each_copy, flag, number
from .pcl import UEL


class HPGL(Language):
    id = "hpgl"
    title = "HP-GL pen plotter"
    group = "Plotter"
    examples = "HP 7470A, 7475A, 7550A, DraftPro; Roland DXY, Graphtec, many vinyl cutters"
    mono_mode = "1"
    dpis = (50, 85, 100, 150)
    default_dpi = 85                               # one line per 0.3 mm pen width
    default_media = "na_letter_8.5x11in"
    options = {"origin": "corner (desktop plotters) or center (large roll plotters).",
               "pen": "Pen number (default 1).", "speed": "Pen speed in cm/s; leave out for the default."}

    def encode(self, pages, job, printer):
        """Draw every row of dots as pen strokes, back and forth."""
        pen = number(printer, "pen", 1, 1, 8)
        center = str(printer.options.get("origin", "corner")).lower().startswith("cent")
        for p in each_copy(pages, job.copies):
            img = np.asarray(p.image, bool)
            ux = 1016.0 / p.dpi_x                  # 40 plotter units per millimeter
            uy = 1016.0 / p.dpi_y
            h, w = img.shape
            ox, oy = (-w * ux / 2, -h * uy / 2) if center else (0.0, 0.0)
            yield b"IN;SP%d;" % pen
            if "speed" in printer.options:
                yield b"VS%d;" % number(printer, "speed", 20, 1, 80)
            out = []
            for a, b, y in strokes(img):
                py = int(round(oy + (h - y - 0.5) * uy))
                out.append(b"PU%d,%d;PD%d,%d;" % (round(ox + a * ux), py, round(ox + b * ux), py))
                if len(out) > 400:
                    yield b"".join(out)
                    out = []
            yield b"".join(out) + b"PU;SP0;"
            if flag(printer, "advance"):
                yield b"PG;"


def strokes(img: np.ndarray):
    """The dots of a page as horizontal pen strokes (x1, x2, row), back and forth to halve the travel."""
    forward = True
    for y in range(img.shape[0]):
        ink = np.concatenate(([False], ~img[y], [False]))
        edges = np.flatnonzero(ink[1:] != ink[:-1])
        if not edges.size:
            continue
        runs = edges.reshape(-1, 2)
        if not forward:
            runs = runs[::-1, ::-1]
        forward = not forward
        for a, b in runs.tolist():
            yield a, b, y


class GPGL(Language):
    id = "gpgl"
    title = "Graphtec GP-GL pen plotter"
    group = "Plotter"
    examples = "Graphtec MP and FP, CE5000 and FC in GP-GL mode; Silhouette Cameo, Portrait and Curio with a sketch pen"
    mono_mode = "1"
    dpis = (50, 85, 100, 150)
    default_dpi = 85
    options = {"pen": "Pen or tool number (default 1).", "speed": "1 to 10; leave out for the default.",
               "force": "1 to 33; leave out for the default. Use little force for a pen."}

    def encode(self, pages, job, printer):
        """Twenty steps to a millimeter, down the page first and across second, each command closed by ETX."""
        for p in each_copy(pages, job.copies):
            img = np.asarray(p.image, bool)
            down, across = 508.0 / p.dpi_y, 508.0 / p.dpi_x
            pen = number(printer, "pen", 1, 1, 8)
            yield b"\x1b\x04" + b"J%d\x03" % pen
            if "speed" in printer.options:
                yield b"!%d,%d\x03" % (number(printer, "speed", 5, 1, 10), pen)
            if "force" in printer.options:
                yield b"FX%d,%d\x03" % (number(printer, "force", 5, 1, 33), pen)
            out = []
            for a, b, y in strokes(img):
                at = round((y + 0.5) * down)
                out.append(b"M%d,%d\x03D%d,%d\x03" % (at, round(a * across), at, round(b * across)))
                if len(out) > 400:
                    yield b"".join(out)
                    out = []
            yield b"".join(out) + b"M0,0\x03" + (b"F%d\x03" % round(img.shape[0] * down) if flag(printer, "advance") else b"")


class HPRTL(Language):
    id = "hprtl"
    title = "HP-GL/2 + RTL (large format)"
    group = "Plotter"
    examples = "HP DesignJet, and Canon, Epson, Oce and KIP wide-format printers in HP mode"
    mono_mode = "1"
    color_mode = "RGB"
    dpis = (150, 300, 600)
    default_dpi = 300
    default_media = "na_d_22x34in"
    media_names = ("na_c_17x22in", "na_d_22x34in", "na_e_34x44in", "iso_a2_420x594mm", "iso_a1_594x841mm",
                   "iso_a0_841x1189mm", "na_ledger_11x17in", "iso_a3_297x420mm")

    def encode(self, pages, job, printer):
        yield UEL + b'@PJL JOB NAME="%s"\r\n@PJL ENTER LANGUAGE=HPGL2\r\n' % ascii_name(job.title)
        for p in each_copy(pages, job.copies):
            w, h = p.width, p.height
            yield b"\x1bE\x1b%%0BBP5,1;PS%d,%d;" % (round(h * 1016.0 / p.dpi_y), round(w * 1016.0 / p.dpi_x))
            yield b"\x1b%0A\x1b*p0x0Y"
            yield b"\x1b*t%dR" % p.dpi_x
            if p.image.mode == "RGB":
                a = np.asarray(p.image)
                yield b"\x1b*v6W\x00\x03\x00\x08\x08\x08"
            else:
                a = ink_bits(p.image)
            yield b"\x1b*r%dS\x1b*r%dT\x1b*r1A" % (w, h)
            for y0 in range(0, h, 128):
                band = a[y0:y0 + 128].reshape(min(128, h - y0), -1)
                groups = rle.group_rows(band)
                data, off = rle.pack_rows(band[[g[0] for g in groups]], "tiff")
                for i, (_, count) in enumerate(groups):
                    row = data[off[i]:off[i + 1]]
                    yield b"\x1b*b2m%dW" % len(row) + row
                    if count > 1:
                        yield b"\x1b*b3m0W" + b"\x1b*b0W" * (count - 2)
            yield b"\x1b*rC\x1b%0BPG;"
        yield b"\x1bE" + UEL
