"""Paper and label sizes, using the PWG 5101.1 self-describing names.

Sizes are held in hundredths of a millimeter because that is what IPP uses.
Each size also carries the code that older printer languages need: the PCL 5
page-size number, the PCL XL media enumeration and the PostScript name.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, List, Optional


@dataclass(frozen=True)
class Media:
    name: str              # PWG name, for example na_letter_8.5x11in
    width: int             # hundredths of a millimeter
    height: int
    title: str
    pcl: Optional[int] = None      # ESC &l # A
    pclxl: Optional[int] = None    # PCL XL MediaSize enumeration
    ps: Optional[str] = None       # PostScript / PPD name

    @property
    def width_pt(self) -> float:
        return self.width * 72.0 / 2540.0

    @property
    def height_pt(self) -> float:
        return self.height * 72.0 / 2540.0

    @property
    def width_in(self) -> float:
        return self.width / 2540.0

    @property
    def height_in(self) -> float:
        return self.height / 2540.0

    @property
    def is_roll(self) -> bool:
        return self.name.startswith("roll_")


def _in(v: float) -> int:
    return int(round(v * 2540))


_T = [
    Media("na_letter_8.5x11in", _in(8.5), _in(11), "US Letter", 2, 0, "Letter"),
    Media("na_legal_8.5x14in", _in(8.5), _in(14), "US Legal", 3, 1, "Legal"),
    Media("na_executive_7.25x10.5in", _in(7.25), _in(10.5), "Executive", 1, 3, "Executive"),
    Media("na_ledger_11x17in", _in(11), _in(17), "Tabloid / Ledger", 6, 4, "Tabloid"),
    Media("na_invoice_5.5x8.5in", _in(5.5), _in(8.5), "Statement", 15, None, "Statement"),
    Media("na_foolscap_8.5x13in", _in(8.5), _in(13), "Folio / F4", 10, None, "FanFoldGermanLegal"),
    Media("na_fanfold-us_11x14.875in", _in(11), _in(14.875), "Fanfold, wide", None, None, "FanFoldUS"),
    Media("na_c_17x22in", _in(17), _in(22), "ANSI C", None, None, "AnsiC"),
    Media("na_d_22x34in", _in(22), _in(34), "ANSI D", None, None, "AnsiD"),
    Media("na_e_34x44in", _in(34), _in(44), "ANSI E", None, None, "AnsiE"),
    Media("na_number-10_4.125x9.5in", _in(4.125), _in(9.5), "Envelope #10", 81, 6, "Env10"),
    Media("na_monarch_3.875x7.5in", _in(3.875), _in(7.5), "Envelope Monarch", 80, 7, "EnvMonarch"),
    Media("na_index-3x5_3x5in", _in(3), _in(5), "Index 3 x 5", 78, None, "3x5"),
    Media("na_index-4x6_4x6in", _in(4), _in(6), "4 x 6 in", 74, None, "4x6"),
    Media("na_index-5x8_5x8in", _in(5), _in(8), "Index 5 x 8", 75, None, "5x8"),
    Media("na_5x7_5x7in", _in(5), _in(7), "5 x 7 in", 122, None, "5x7"),
    Media("na_govt-letter_8x10in", _in(8), _in(10), "8 x 10 in", 7, None, "8x10"),
    Media("iso_a0_841x1189mm", 84100, 118900, "A0", None, None, "A0"),
    Media("iso_a1_594x841mm", 59400, 84100, "A1", None, None, "A1"),
    Media("iso_a2_420x594mm", 42000, 59400, "A2", None, None, "A2"),
    Media("iso_a3_297x420mm", 29700, 42000, "A3", 27, 5, "A3"),
    Media("iso_a4_210x297mm", 21000, 29700, "A4", 26, 2, "A4"),
    Media("iso_a5_148x210mm", 14800, 21000, "A5", 25, 16, "A5"),
    Media("iso_a6_105x148mm", 10500, 14800, "A6", 24, 17, "A6"),
    Media("iso_b5_176x250mm", 17600, 25000, "B5 (ISO)", 100, 12, "ISOB5"),
    Media("jis_b4_257x364mm", 25700, 36400, "B4 (JIS)", 46, 10, "B4"),
    Media("jis_b5_182x257mm", 18200, 25700, "B5 (JIS)", 45, 11, "B5"),
    Media("jpn_hagaki_100x148mm", 10000, 14800, "Postcard (Hagaki)", 71, 14, "Postcard"),
    Media("iso_dl_110x220mm", 11000, 22000, "Envelope DL", 90, 9, "EnvDL"),
    Media("iso_c5_162x229mm", 16200, 22900, "Envelope C5", 91, 8, "EnvC5"),
    Media("iso_c6_114x162mm", 11400, 16200, "Envelope C6", 92, None, "EnvC6"),
    # Labels
    Media("oe_4x8-label_4x8in", _in(4), _in(8), "Label 4 x 8 in"),
    Media("oe_4x4-label_4x4in", _in(4), _in(4), "Label 4 x 4 in"),
    Media("oe_4x3-label_4x3in", _in(4), _in(3), "Label 4 x 3 in"),
    Media("oe_4x2-label_4x2in", _in(4), _in(2), "Label 4 x 2 in"),
    Media("oe_3x2-label_3x2in", _in(3), _in(2), "Label 3 x 2 in"),
    Media("oe_3x1-label_3x1in", _in(3), _in(1), "Label 3 x 1 in"),
    Media("oe_2-25x1-25-label_2.25x1.25in", _in(2.25), _in(1.25), "Label 2.25 x 1.25 in"),
    Media("oe_2x1-label_2x1in", _in(2), _in(1), "Label 2 x 1 in"),
    Media("oe_address-label_1.125x3.5in", _in(1.125), _in(3.5), "Address label 1.125 x 3.5 in"),
    Media("om_62x100-label_62x100mm", 6200, 10000, "Label 62 x 100 mm"),
    Media("om_62x29-label_62x29mm", 6200, 2900, "Label 62 x 29 mm"),
    Media("om_29x90-label_29x90mm", 2900, 9000, "Label 29 x 90 mm"),
]

SIZES = {m.name: m for m in _T}
_ALIASES = {
    "letter": "na_letter_8.5x11in", "usletter": "na_letter_8.5x11in",
    "legal": "na_legal_8.5x14in", "executive": "na_executive_7.25x10.5in",
    "tabloid": "na_ledger_11x17in", "ledger": "na_ledger_11x17in", "11x17": "na_ledger_11x17in",
    "statement": "na_invoice_5.5x8.5in", "env10": "na_number-10_4.125x9.5in",
    "monarch": "na_monarch_3.875x7.5in", "envdl": "iso_dl_110x220mm", "envc5": "iso_c5_162x229mm",
    "4x6": "na_index-4x6_4x6in", "5x7": "na_5x7_5x7in", "8x10": "na_govt-letter_8x10in",
    "postcard": "jpn_hagaki_100x148mm", "hagaki": "jpn_hagaki_100x148mm",
    "4x8": "oe_4x8-label_4x8in", "4x4": "oe_4x4-label_4x4in", "4x3": "oe_4x3-label_4x3in",
    "4x2": "oe_4x2-label_4x2in", "3x2": "oe_3x2-label_3x2in", "3x1": "oe_3x1-label_3x1in",
    "2x1": "oe_2x1-label_2x1in", "2.25x1.25": "oe_2-25x1-25-label_2.25x1.25in",
}
for _m in _T:
    if _m.ps:
        _ALIASES.setdefault(_m.ps.lower(), _m.name)

_SELF = re.compile(r"^([a-z0-9]+)_([a-z0-9.\-]+)_([0-9.]+)x([0-9.]+)(in|mm)$")
_LOOSE = re.compile(r"^([0-9.]+) ?[x*] ?([0-9.]+) ?(in|mm|cm|\")?$")
_ROLL = re.compile(r"^roll[_ -]*(?:[a-z0-9][a-z0-9.-]*_)?([0-9.]+) ?(mm|in)$")
MAX_DIM = 600000     # 6 meters; anything larger is a mistake or an attack


def lookup(name: str) -> Media:
    """Turn any reasonable spelling of a size into a Media.

    Accepts PWG names, everyday names ("A4", "letter"), "100x150mm",
    "4x6in" and "roll_80mm" for receipt or label rolls.
    """
    if not name:
        raise ValueError("no paper size given")
    if not isinstance(name, str) or len(name) > 120:
        raise ValueError("that is not the name of a paper size")
    if name in SIZES:
        return SIZES[name]
    key = " ".join(name.lower().split())
    if key in _ALIASES:
        return SIZES[_ALIASES[key]]
    m = _ROLL.match(key)
    if m:
        w = _whole(float(m.group(1)) * (2540 if m.group(2) == "in" else 100))
        if not 500 <= w <= MAX_DIM:
            raise ValueError("roll width is out of range: %s" % name)
        # A roll has no fixed length.  Height is only the longest single page.
        return Media("roll_%gmm" % (w / 100.0), w, 200000, "Roll, %g mm wide" % (w / 100.0))
    m = _SELF.match(key)
    if m:
        unit = 2540.0 if m.group(5) == "in" else 100.0
        return _custom(float(m.group(3)) * unit, float(m.group(4)) * unit, key)
    m = _LOOSE.match(key)
    if m:
        unit = {"in": 2540.0, '"': 2540.0, "cm": 1000.0, "mm": 100.0, None: 2540.0}[m.group(3)]
        return from_size(float(m.group(1)) * unit, float(m.group(2)) * unit)
    raise ValueError("unknown paper size: %s" % name)


def lookup_all(names: Iterable) -> List[Media]:
    """The sizes these names stand for.  Those that stand for none are left out."""
    out = []
    for n in names:
        try:
            out.append(lookup(n))
        except ValueError:
            pass
    return out


def _whole(v) -> int:
    """A length in whole hundredths of a millimeter.  ValueError for anything that is not a sensible number."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not -1e9 <= v <= 1e9:      # nan is not between them either
        raise ValueError("paper size is out of range")
    return int(round(v))


def _custom(w: float, h: float, name: str) -> Media:
    w, h = _whole(w), _whole(h)
    if not (300 <= w <= MAX_DIM and 300 <= h <= MAX_DIM):
        raise ValueError("paper size is out of range: %s" % name)
    return Media(name, w, h, "%.4g x %.4g mm" % (w / 100.0, h / 100.0))


def from_size(width: float, height: float, tolerance: int = 100) -> Media:
    """Closest known size to width x height (hundredths of mm), else a custom one."""
    width, height = _whole(width), _whole(height)
    best = None
    for m in _T:
        d = max(abs(m.width - width), abs(m.height - height))
        if d <= tolerance and (best is None or d < best[0]):
            best = (d, m)
    if best:
        return best[1]
    w, h = width, height
    size = "%gx%gmm" % (w / 100.0, h / 100.0)
    # PWG 5101.1 allows no dots in the middle part of a name.
    return _custom(w, h, "custom_%s_%s" % (size.replace(".", "-"), size))
