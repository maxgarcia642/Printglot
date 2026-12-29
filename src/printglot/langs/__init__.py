"""Every printer language Printglot can speak."""
from __future__ import annotations

from typing import Dict, List

from .base import Language
from .driverless import JPEG, PDF, PWG, URF, PCLm
from .escp import ESCP2, ESCP9, ESCP24, Commodore, ImageWriter, Proprinter
from .escpr import ESCPR
from .external import ClassicDriver, Ghostscript, SystemDriver
from .hostlaser import HBPL, OAKT, QPDL, SLX, XQX, Hiperc, Lavaflow, ZjStream
from .label import CPCL, DPL, EPL2, SBPL, TSPL, ZPL, BrotherQL, Dymo, PTouch
from .pcl import PCL3, PCL3GUI2, PCL5
from .pclxl import PCLXL
from .plotter import GPGL, HPGL, HPRTL
from .pocket import Cat, Instax, Niimbot, Paperang, Peripage, Phomemo
from .postscript import PostScript
from .receipt import ESCPOS, PNG, EposXML, Star
from .text import Braille, PlainText, Teletype
from .ticket import FGL, IPL, TPCL, DymoTape, JScript, LetraTag

_ALL = (URF, PWG, PCLm, PDF, JPEG, PCLXL, PCL5, PostScript, PCL3GUI2, PCL3, ESCPR, ESCP2, ESCP24, ESCP9, Proprinter, ImageWriter, Commodore,
        ZjStream, XQX, QPDL, HBPL, Lavaflow, Hiperc, OAKT, SLX, ESCPOS, Star, EposXML, PNG, FGL, ZPL, EPL2, TSPL, CPCL, SBPL, DPL, TPCL, JScript, IPL, BrotherQL, PTouch, Dymo, DymoTape, LetraTag,
        Cat, Niimbot, Phomemo, Peripage, Paperang, Instax, HPGL, GPGL, HPRTL, PlainText, Teletype, Braille,
        Ghostscript, ClassicDriver, SystemDriver)
LANGUAGES: Dict[str, Language] = {c.id: c() for c in _ALL}


def get(lang_id: str) -> Language:
    try:
        return LANGUAGES[lang_id]
    except KeyError:
        raise KeyError("unknown printer language: %s (try 'printglot languages')" % lang_id)


def everything() -> List[Language]:
    return list(LANGUAGES.values())
