"""What a printer speaks, worked out from its brand and model name.

Most printers say for themselves (see deviceid.py and ipp/client.py), and what a
printer says comes first.  This is for the rest: old printers, printers behind a
serial port or a plain network box, and printers nobody has unpacked yet.

The rules describe families, not single models, so a model that nobody wrote down
still gets an answer when its family is known.  docs/brands.md says how often the
answers were right when they were checked against public model lists.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Tuple

from .langs.pocket import NIIMBOT


@dataclass(frozen=True)
class Answer:
    brand: str = ""
    languages: Tuple[str, ...] = ()       # Printglot's own languages, best first
    driver: str = ""                      # whose driver to borrow when there is none, or when the printer says it only takes a private format
    device: str = ""                      # a driver inside Ghostscript that fits, which also works on Windows and macOS
    note: str = ""
    settings: Dict[str, Any] = field(default_factory=dict)      # options, dpi, color, media
    known: bool = True                    # False: only the brand was recognized, this is its usual language

    @property
    def language(self) -> Optional[str]:
        return self.languages[0] if self.languages else None


def _own(languages: str, note: str = "", dpi=None, color=None, media=None, **options) -> Answer:
    s = {k: v for k, v in (("dpi", dpi), ("color", color), ("media", media), ("options", options or None)) if v is not None}
    return Answer(languages=tuple(languages.split()), note=note, settings=s)


def _borrow(driver: str, note: str = "") -> Answer:
    return Answer(driver=driver, note=note)


def _closed(note: str) -> Answer:
    return Answer(note=note)


def _hp(offset: int, edges: str = "9", tray: int = 7, photo: int = 3, detailed: bool = False, color=None) -> Answer:
    """An HP inkjet since about 2000.  The numbers are the ones HP's own driver uses for the family."""
    o: Dict[str, Any] = {"feed_offset": offset, "edges": edges, "photo_kind": photo}
    if tray != 7:
        o["tray"] = tray
    if detailed:
        o["detailed_paper"] = True
    return _own("pcl3gui2 pcl3", color=color, **o)


# ---------------------------------------------------------------- drivers inside Ghostscript

# For models whose own format is private or forgotten.  Rule for the model name -> Ghostscript's name for its driver.
GHOSTSCRIPT: Dict[str, List[Tuple[str, str]]] = {
    "Alps": [(r"md-?(1300|1500)", "md1xMono"), (r"md-?5\d00", "md50Eco"), (r"md-?(1000|2000|4000)", "md2k")],
    "Apple": [(r"dot matrix|\bdmp", "appledmp"), (r"imagewriter.*lq", "iwlq"), (r"imagewriter", "iwhi"), (r"stylewriter 2[24]00", "bjc600")],
    "Brother": [(r"hl-?(720|730|820|1020|7x0)\b|mfc[- ]?9050", "hl7x0"), (r"mfc[- ]?7150", "epsonc")],
    "C.Itoh": [(r"", "m8510")],
    "Canon": [(r"bjc-?880j", "bjc880j"), (r"bjc-?(240|7[01]\d\d|800|4550)\b|\bi450\b", "bjc800"),
              (r"bjc-?6000", "bjc6000a1.upp"), (r"bjc-?820\d", "bj8pa06n.upp"),
              (r"bjc-?(2[01]\d\d|3000|4\d\d\d|5[05]|6[012]0|70|8[05])\b|multipass c?(2500|3\d00|5\d00)|\bs[14]00\b", "bjc600"),
              (r"\bbj-?(5|30|1[03]0|200|230|300|330)\b|bjc-?(1000|2[15]\d\w*)\b", "bj200"), (r"\bbj-?(10|15|20)", "bj10e"),
              (r"lbp-?310\b", "lbp310"), (r"lbp-?(320|350)\b", "lbp320"), (r"lips-?ii\+|lbp-?a40[45]", "lips2p"),
              (r"lips-?iii\b", "lips3"), (r"lips-?ivv", "lips4v"), (r"lips-?iv|lbp-?(470|7[2-5]0|830|880|930|950|2030|2160|2260|2360|2410)\b", "lips4"),
              (r"lbp-?(4u|4\+|8(?!\d))", "lbp8")],
    "Compaq": [(r"ij-?750", "lxm3200"), (r"ij-?900", "lex7000")],
    "DEC": [(r"la-?75 ?plus", "la75plus"), (r"la-?75", "la75"), (r"la-?70", "la70"), (r"la-?(50|1\d\d|2\d\d)", "la50"), (r"lj-?25[02]", "declj250"),
            (r"\bln-?0?3", "ln03")],
    "Epson": [(r"^lp[- ]?(1800|1900|2000|2200|2400|2500|7500|7700|7900|8000|8100|8300f|8400f|8600f?|8700|8900|9000b|9100|9200b|9300|9400|9600s?"
               r"|3000c|8000c|8200c|8300c|8500c|8800c|9000c|9200c|9500c|9800c|s4500|s6500)$", "lp\\1"), (r"^lp[- ]?(3000|7000g?)$", "lp2000"),
              (r"al-?c(1900|2000|4000|4100|8500|8600|9100)|aculaser c(1900|2000|4000|4100|8500|8600|9100)", "alc\\1\\2"),
              (r"^lp[- ]?xx00$", "escpage")],
    "Fujitsu": [(r"fmlbp", "fmlbp"), (r"fmpr", "fmpr"), (r"\b(1200|2400|3400)\b", "epsonc")],
    "HP": [(r"designjet.*\b(30|70|90|100|110|111|120|130)(?!\d)", "cdnj500"), (r"laserjet 3100", "lj3100sw")],
    "Lexmark": [(r"^(3200|z12|z22|z3[12])\b", "lxm3200"), (r"^(5700)\b", "lxm5700m"), (r"^(7000)\b", "lex7000"), (r"^(2050|2070)\b", "lex2050"),
                (r"^e210", "gdi")],
    "NEC": [(r"pr-?1000|pr-?100\b", "pr1000"), (r"pr-?2000|multiwriter|npdl", "npdl"), (r"pr-?150", "pr150"), (r"pr-?201", "pr201"), (r"picty-?180", "picty180")],
    "Oki": [(r"(ol|okipage) ?-?(400w|4w|6w|8w|8z|8iml)", "oki4w"), (r"(microline|\bml) ?-?6[02]0 ?cl", "ml600"), (r"\bdp[- ]?5000", "md50Eco")],
    "Ricoh": [(r"rpdl", "rpdl"), (r"^(4081|4801|6000)$", "r4081")],
    "Samsung": [(r"ml-?(200|210|4500|5080|6040|1[0246]\d0|1[57][124]0|2010)\b", "gdi"), (r"ml-?600\b", "ml600")],
    "Generic": [(r"\bgdi\b", "gdi")], "Imagen": [(r"", "imagen")],
    "SiPix": [(r"", "sipixa6.upp")],
    "Star": [(r"jj-?100", "jj100"), (r"starjet|sj-?48", "sj48")],
    "Tektronix": [(r"4693", "t4693d4"), (r"469\d", "tek4696")],
    "Xerox": [(r"phaser (3110|3124)", "gdi"), (r"4045|[23]700", "xes"), (r"docuprint xj[68]c|workcentre 470", "lxm5700m"), (r"xk35", "lex7000")],
}

# Ghostscript has these wherever it runs.  The others are "contributed" drivers: Linux distributions and Homebrew on a
# Mac build them in, while its makefile for Windows leaves them out unless told otherwise, and so do the usual downloads.
ON_WINDOWS_TOO = {"bjc600", "bjc800", "cdj550", "declj250", "epsonc", "lbp8", "lj3100sw", "oce9050", "picty180", "r4081", "sj48", "t4693d4", "tek4696"}


def on_windows_too(device: str) -> bool:
    return device in ON_WINDOWS_TOO or device.endswith(".upp")


# ---------------------------------------------------------------- answers that several brands share

LASER = _own("pclxl pcl5 postscript")
OLD_LASER = _own("pcl5")
PS = _own("postscript")
PS_FIRST = _own("postscript pclxl pcl5")
NINE = _own("escp9 proprinter", "Set the printer to Epson FX mode, or choose Proprinter if it is set to IBM mode.")
TWENTY_FOUR = _own("escp24 proprinter", "Set the printer to Epson LQ mode, or choose Proprinter if it is set to IBM mode.")
IBM = _own("proprinter escp9", "Choose Epson ESC/P instead if the printer is set to Epson mode.")
RECEIPT = _own("escpos")
TICKET = _own("fgl", "FGL is the usual language of ticket printers. If tickets come out with text such as <RC0,0>, set the printer to FGL.")
TSPL = _own("tspl zpl epl2")
WIDE = _own("hprtl")
PEN = _own("hpgl")
TEXT = _own("text", "A daisywheel or typewriter prints letters only, so documents come out as plain text.")
BRAILLE = _own("braille")
DYE_SUB = _borrow("Gutenprint", "Dye-sublimation photo printer.")
CARD = _borrow("the maker's driver", "ID card printers use private formats.")
APP_ONLY = _closed("It is made for its maker's phone app. Its format is private, and Printglot does not speak it.")
CBM = "It hangs on Commodore's own bus. Connect it with an adapter such as ZoomFloppy and the free OpenCBM, and add it as cbm://4."
PLAIN = _own("text", "It prints plain text. Its own graphics commands are not covered.")
BUS = _closed("It plugs into a home computer's own bus, which no modern computer has.")
FILM = _closed("A medical imager that takes jobs by DICOM, a hospital protocol that Printglot does not speak.")
CODER = _closed("This machine marks products on a line and is run from its maker's program.")
BUILDER = _closed("This is a 3D printer. It builds objects from G-code and cannot print pages.")
CUTTER = _closed("This is a cutter that only works with its maker's program.")
FOO = "foo2zjs"
FIRMWARE = ("It forgets its firmware when it is switched off, and prints nothing until it has it again. HP's own driver and HPLIP send it. "
            "Printglot does too if you give HP's file as the option firmware.")

HP: List[Tuple[str, Answer]] = [
    # Printers that leave the work to the computer, in private formats
    (r"deskjet (71[02]|72[02]|820)|deskjet 1000c", _borrow("pnm2ppa", "HP's PPA format.")),
    (r"deskjet (3[34]\d\d|35[035]\d|3528|36(?!3)\d\d|374\d|384\d|39\d\d|d1[3-6]\d\d|d2[346]\d\d|d4[1-3]\d\d|f2[12]\d\d|f3\d\d|f41\d\d|.*k109)",
     _borrow("HPLIP", "HP's LIDIL format.")),
    (r"officejet (4[0-3]\d\d(?!.*(k410|g510|k710))|550\d|551\d|56\d\d|j3[56]\d\d|j55\d\d)|psc 1[0-4]\d\d|^9(10|15)\b",
     _borrow("HPLIP", "HP's LIDIL format.")),
    (r"photosmart a(53|63|64)\d", _borrow("HPLIP", "HP's QuickConnect format.")),
    (r"color laserjet 1500", _own("oakt", color=True, model="1500")),
    (r"color laserjet (1600|2600|cp121\d)", _own("zjs", color=True, model="2600")), (r"laserjet.* cp1025", _own("zjs", color=True, model="cp1025")),
    (r"color laserjet 3(50|55|60)0", _borrow("HPLIP or pxljr")),
    (r"^laserjet 100[05]\b", _own("zjs", FIRMWARE, model="1000")), (r"^laserjet (1018s?|1020)\b", _own("zjs", FIRMWARE, model="1020")),
    (r"^laserjet 1022n?w?\b|laserjet (professional |pro )?(p ?2035n?|m1319f?)\b", _own("zjs", model="1020")),
    (r"laserjet (professional |pro )?p ?(1102w?|1566|1606(dn)?)\b(?! plus)", _own("zjs", model="p1102")),
    (r"laserjet (professional |pro )?(p ?100[5-8]|p ?1505)\b", _own("xqx", FIRMWARE)),
    (r"laserjet (professional |pro )?(p ?1505n|p ?2014n?|m1005|m1120n?|m1212(nf)?)\b", _own("xqx")),
    (r"^laserjet 101[02]\b", _borrow("HPLIP or Gutenprint")),
    (r"laserjet (professional |pro )?(p ?110[2-9]|p15[56]\d|p160\d|p100\d|m11[23]\d|m121\d)|hotspot",
     _borrow("HPLIP or " + FOO, "HP's ZjStream or XQX format.")),
    (r"laserjet (pro )?(m[pf]+ )?m(1[4-7]|2[5-9]|3[01])[a-z-]|laserjet (pro )?(m[pf]+ )?m(10[1-9]|11[0-2]|12[5-9]|13[0-9]|14[0-2]|17[67]|20[7-9]|21[0-2]|23[2-7])\b",
     _borrow("HPLIP", "Host-based. The models with Wi-Fi or a network socket take AirPrint, which needs no driver.")),
    (r"laserjet (pro )?(m[pf]+ )?m(1[4-7]|2[5-9]|3[01]|10[1-9]|11[0-2]|12[5-9]|13[0-9]|14[0-2]|17[67]|20[7-9]|21[0-2]|23[2-7])[a-z]",
     _borrow("HPLIP", "Host-based. The models with Wi-Fi or a network socket take AirPrint, which needs no driver.")),
    (r"lasejet m211|laserjet tank|neverstop|laser ns|p110[68] plus",
     _borrow("HPLIP", "Host-based. The models with Wi-Fi or a network socket take AirPrint, which needs no driver.")),
    (r"^(color )?laser (mfp )?(1[0-79]\d|4\d\d)", _borrow("Samsung's or HP's Unified Linux Driver",
     "A Samsung design. The models with Wi-Fi or a network socket take AirPrint, which needs no driver.")),
    (r"sprocket", APP_ONLY),
    # Large format
    (r"designjet colorpro", _own("pcl3")),
    (r"designjet (30|70|90|100|110|111|120|130|colorpro|10ps|20ps|50ps)", _borrow("Foomatic's cdnj500, or HP's driver")),
    (r"designjet|^t\d{3,4}", _own("hprtl postscript")),
    (r"^256[3-7]|^2934", OLD_LASER),
    (r"^7(440|470|475|55\d|57\d|58\d|59\d)|draft(pro|master)|colorpro", PEN),
    # Lasers and page-wide machines
    (r"laserjet (ii|iii|2|3|4|5|6)(?!\d)|laserjet$|laserjet (plus|1100|1150|1015)", _own("pcl5 postscript")),
    (r"color laserjet( 5| 5m)?$|color laserjet (4500|8500)", _own("pcl5 postscript", color=True)),
    (r"color laser", replace(LASER, settings={"color": True})),
    (r"laserjet|mopier|pagewide|officejet.* x\d{3}|officejet pro (251|276|8000.* a811|8210|8216|8730|8732|874\d|8000 a811)|cm80[56]0|^cp(3505|3525|4005|5225|6015)", LASER),
    (r"officejet( pro)? 91[0-3]0(?!b)", _own("postscript pclxl pcl5", color=True)),
    (r"business inkjet (2300|2600|2800|3000)|deskjet (1200c|1600)|paintjet xl ?300", _own("pcl5 pclxl postscript", color=True)),
    (r"2500cm", PS),
    # Inkjets that speak plain PCL 3
    (r"^p-?[12]\d{3}\b|^e-? ?e?\d\d$", _own("pcl3")),
    (r"deskjet( plus)?$|deskjet( plus)? (4(?![56]0)\d\d|[2356]\d\d|8\d\d|9[1-5]\d|97\d|11[02]\d|122\d|1280|381\d|382\d|3870|9300)(?!\d)|^dj ?3\d\d",
     _own("pcl3")),
    (r"officejet( all.*)?$|officejet (lx|[3-7]\d\d|pro 11\d\d|g\d\d|k\d\d|r\d\d|t\d\d|v\d\d|51\d\d)(?!\d)", _own("pcl3")),
    (r"psc (3\d\d|5\d\d|7\d\d|9\d\d)|photosmart p?1[01]00|^300\b|^2[05]00c|paintjet|^e-?printer", _own("pcl3")),
    # Inkjets since about 2000, by the settings they need
    (r"business inkjet 22|cp1160|cp1700|deskjet (450|9[689]0|995|612\d)(?!\d)|officejet (d|71(00|05|15|3\d|4\d))|photosmart p?1[23]\d\d|photosmart p?1115|psc 21\d\d|^dj ?450",
     _hp(70, "18,9,18,36")),
    (r"deskjet (460|555[01])|officejet h470", _hp(70, "18,9,18,27")),
    (r"officejet 1[05]0", _hp(70, "18,8.6,18,33.8", 1)),
    (r"deskjet f24", _hp(70, "9,5,9,36")),
    (r"officejet 6500.* e710n", _hp(69, tray=1)),
    (r"deskjet .*\b(3520|3070|46[12]\d|552\d|652\d)|officejet (46[12]\d|6000|6500|7000|7500)|photo?smart .*\b(55[12]\d|65[12]\d|75[12]\d|b8[358]\d\d|c309|c53\d\d|c63\d\d|d75\d\d|c[345]10\b)",
     _hp(69)),
    (r"deskjet .*\b(202\d|25[12]\d|35[12]\d)", _hp(71, "9", photo=5)),
    (r"deskjet .*\b(1000|101\d|105\d|151\d|2000|2010|205\d|2060|254\d|264\d|3000|305\d)|officejet 262", _hp(60, "9,4.3,9,41", photo=5)),
    (r"deskjet .*\b(111\d|213\d)", _hp(117, "8.4,8.4,8.4,41", 1, 5)),
    (r"deskjet .*\b(22\d\d|37\d\d)", _hp(588, "8.4,41,8.4,8.4", photo=5)),
    (r"^amp\b|deskjet .*\b(26\d\d|27\d\d|28\d\d|41\d\d|42\d\d|48\d\d|49\d\d)", _hp(497, "8.4,36,8.4,8.4", photo=5)),
    (r"deskjet .*564\d|envy (56[46]\d|76[46]\d|80\d\d|inspire)|officejet (574\d|804\d)", _hp(140, "8.4", photo=5, detailed=True)),
    (r"deskjet .*557\d|envy 554\d|envy photo", _hp(117, "8.4", photo=5)),
    (r"deskjet .*\b(1200|2300|363\d|383\d|453\d|467\d|47[23]\d|5[02]\d\d|57[23]\d|58[12]\d)|envy (45[12]\d|50\d\d)|officejet (2\d\d|383\d|465\d|52\d\d)|officejet pro 77|tango",
     _hp(117, "8.4", 1, 5)),
    (r"smart tank.* (21\d|22\d|5[24]\d|5[89]\d|66\d|67\d|7[1259]\d|[567]\d\d\d)", _hp(140, "8.4", 1, 5, True)),
    (r"(smart|ink) tank", _hp(117, "8.4", 1, 5, True)),
    (r"officejet( pro)? (80[123]\d|87\d\d|90[12]\d|91[123]\db)", _hp(192, "8.4", 1, 5)),
    (r"officejet( pro)? (62[36]\d(?!.*(xi|v))|68\d\d|69\d\d)", _hp(71, "8.4", photo=5)),
    (r"officejet pro 36[12]0", _hp(130, "9.36", 1, 5, color=False)),
    (r"officejet pro (8\d\d\d)", _hp(130, "9.36")),
    (r"officejet 751\d", _hp(130, "9.36", 1, 5)),
    (r"officejet (6100(?! series)|66\d\d|67\d\d|7110|76\d\d)", _hp(130, "9.36", 1)),
    (r"photosmart (100|130|14\d|230|24\d)(?!\d)", _hp(70, "9,9,9,36")),
    (r"photosmart 87", _hp(70, "9", 1)),
    (r"deskjet|officejet|photosmart|psc|envy|business inkjet", _hp(70)),
]

EPSON: List[Tuple[str, Answer]] = [
    (r"tm-?[clj]\d|colorworks|cw-?c\d", _own("zpl", "Epson's ESC/Label language follows ZPL II.")),
    (r"tm-?[a-z]*\d|eu-?t|\bba-?t", RECEIPT),
    (r"(sc|sure ?color)[- ]?t\d|surelab|stylus pro 1[01]880.*gl", _own("hprtl")),
    (r"surelab|\bsl-?d\d", _borrow("the maker's driver")),
    (r"lp-?\S*(ps\d?|pd)$|lp-?9[28]00c$", PS),
    (r"^lp[- ]?\w", _borrow("Epson's eplaser-jp", "A laser for Japan that speaks ESC/Page.")),
    (r"epl-?\d{4}l\b", _borrow("epsonepl")),
    (r"^epl|actionlaser", _own("pcl5 pclxl postscript")),
    (r"(al-?|aculaser ?)(m14|mx14)", _own("hbpl", color=False)), (r"(al-?|aculaser ?)cx17", _own("hbpl", color=True)),
    (r"(al-?|aculaser ?)(m12|c17|c9\d\d\b|c11\d\d)", _borrow(FOO + " (foo2hbpl1), or Epson's driver")),
    (r"^al-|aculaser", replace(PS_FIRST, note="PostScript was an option on some models; PCL is the safe second choice.")),
    (r"(?<!photo )\b(fx|lx|mx|ex|jx|dfx|hs|homewriter)-?\d|\brx-?(80|100)\b|actionprinter [2t]|spectrum", NINE),
    (r"\b(lq|sq|dlq|plq|tlq|vp|sd|ap|hg|gq)-?\d|actionprinter", TWENTY_FOUR),
    (r"\bl-?(750|1000|10000)\b(?!.*series)", TWENTY_FOUR),
    (r"wf-?(c5[27]90|c579|c529|c8190|c8690|c869|c87[89]|c17590|c20[567]\d\d|c21000|5190|5690|6090|6590|8090|8590|m5190|m5[26]90|m5[27]99|m2[01]\d{3})",
     replace(LASER, languages=("pclxl", "postscript", "escpr"), settings={"color": True})),
    (r"\b(wp-?[4m]\d{3}|wp-?m?4\d{3}|px-?b7[05]0|ew-?m5071)", _own("escpr escp2", dpi=300)),
    (r"stylus (color|colou?r)|stylus c\d\d(ux)?\b|stylus scan|stylus (pro|\d{3,4})\b|stylus cx ?(3[1267]|38|46|5[1348]|6[356])\d\d(?!\d)|stylus d(68|88|x ?(3[89]|4[02]5))",
     _own("escp2 escpr")),
    (r"stylus photo( |$)(?!(r2[4-9]0|r3[4-9]0|rx?5[3-9]|rx6[4-9]|p|t|1390|14[0-9]0|1500|r285|r29\d|r3000|r1900|r2000|r2880))",
     _own("escp2 escpr")),
    (r"^(pm|em|mc|mj|cl)-? ?(?!a|d|t|g[48])[a-z]?\d|px-?(g|v5|v7|v6)|sure ?color|\bsc-?\w\d|picturemate$", _own("escp2 escpr")),
    (r"\b(et|l|xp|wf|ew|ep|px|pf|sx|bx|nx|tx|cx|dx|me|m|k|b|t|e|n)-? ?[a-z]?\d{2,5}|stylus|artisan|workforce|expression|ecotank|picturemate|office \w",
     _own("escpr escp2")),
    (r"", _own("escpr escp2")),
]

CANON: List[Tuple[str, Answer]] = [
    (r"lbp-?430\b", OLD_LASER),
    (r"selphy|\bcp-?\d|\bes\d|mini photo|zoemini|ivy", DYE_SUB),
    (r"\bbj-?(5|10|15|20|30|35|100|130|200|230|300|330)(?!\d)", _own("proprinter escp24", "In its IBM or Epson mode, which most start in.")),
    (r"(imageprograf|ipf).*(6[0-9]\d|7\d\d|8[0-4]\d|t[amxz]|gp)\b|\bt[amxz]-?\d|prograf t", WIDE),
    (r"bjc-?(2[1-6]\d|3000|4\d\d\d)", _borrow("Gutenprint, or Canon's driver",
     "It also has an Epson LQ mode, in black only. If you set it to that, choose Epson 24-pin.")),
    (r"lips|lbp-?(4|8)(?!sx|30)[a-z+\d]{0,2}\b\+?(?!\d)|lbp-?(310|4(?!30)\d\d|7\d\d|2030|2160|2260|2360|2410)\b", _borrow("Foomatic (lips4, lbp8)")),
    (r"lbp-?(32\d|35\d|46\d|66\d|8[01]0|1[12](?!60)\d0|2900|3000|3010|3018|3050|31\d\d|32\d\d|33[01]\d|3500|5000|50[15]0|5[13]00|6000|60[1-4]\d|6[23]\d\d|70[1-9]\d|72\d\d|9[12]\d\d)[a-z]*\b",
     _borrow("Canon's CAPT or UFR II driver", "Canon's CAPT format.")),
    (r"\bmf ?\d|imageclass|i-sensys|satera|laser ?class|laserbase|laser shot|\bd\d{3,4}\b|pc-?d|\bl\d{2,3}\b|fax",
     _borrow("Canon's UFR II driver", "Models with Wi-Fi or a network socket since about 2012 take AirPrint.")),
    (r"lbp|imagerunner|\bir|image ?press|\bipr|\bgp|\bnp|color ?wave|plotwave", replace(LASER, note=(
        "Canon's office machines speak UFR II first. PCL and PostScript are options, so check the settings page the machine prints."))),
    (r"\d|pixma|pixus|maxify|imageprograf|bubble",
     _borrow("Gutenprint, or Canon's driver", "Canon's inkjet format changes from model to model. Models with Wi-Fi since about 2011 take AirPrint.")),
]

BROTHER: List[Tuple[str, Answer]] = [
    (r"hl-?630\b", OLD_LASER),
    (r"\bql-?\d|\btd-?[24][01]\d\d", _own("brother_ql")),
    (r"\btd-?4[45]|\btj-?4|\brj-?[234]", _own("zpl brother_ql", "Switch the printer to ZPL in Brother's setup program if it prints text instead of a label.")),
    (r"\bpt-?[a-z]*\d|\bpt-pc|p-touch|\brl-?7", _own("ptouch")),
    (r"\bpj-?\d|pocketjet|mw-?\d", _borrow("Brother's driver")),
    (r"\bhr-?\d|\bem-?\d|\bce-?\d", TEXT),
    (r"\bm-?(1[0-9]24|18\d4|19\d4|2024|25\d8|35\d\d|45\d\d)", TWENTY_FOUR),
    (r"^hj-?\d", TWENTY_FOUR),
    (r"^mc?-?\d{4}", NINE),
    (r"\b(dcp|mfc|hl)-?[jt]\d|dcp-?(1[1-9]\d|3\d\d|[56]\d\d)c|mfc-?(2\d\d|3\d\d\d?|4\d\d|5\d\d\d?|6\d\d|7\d\d|8\d\d|9\d\d)c|mp-?21c|mfc[- ]?(7150|9100) ?c",
     _borrow("Brother's driver", "Brother's inkjet format is private. Models with Wi-Fi since about 2011 take AirPrint.")),
    (r"hl-?(6[34][01]|720|730|820|1020|p2)\b|mfc-?9050", _borrow("Foomatic (hl7x0)", "Brother's own old format.")),
    # What these say about themselves was collected by brlaser, a free driver for them: HBP is Brother's own format.
    (r"hl-?(1435|8[13]0|11[12]\d|12[01]\d[we]?\b(?!0)|213\d|22[1-4]\d|226\d|l12\d\d|l23[0-5]\d|l2390|l24(0\d|40))|"
     r"dcp-?(1[56]\d\d|70[3-6]\d(?!n)|7080|l25[0-3]\d|l2540dw)|fax-?28[24]\d|"
     r"mfc-?(18\d\d|19\d\d|7240|7[23]60|73[24]0|7365|74[246]0|9070|l26[89]\d|l27[01]\d|l280\d)",
     _borrow("brlaser", "Host-based. The models with Wi-Fi or a network socket often take PCL or AirPrint as well.")),
    (r"hl-?(3040|3045|3075|31[1-5]\d|l3[23]\d\d)|mfc-?(9130|l37\d\d)|dcp-?(9020|l35\d\d)",
     _borrow("Brother's driver", "Host-based color. The models with Wi-Fi take AirPrint.")),
    (r"hl-?(20[34]\d|21[45]\d)(?!\d)|dcp-?70[12]0\b",
     replace(_own("pcl5", "It calls itself host-based, but people print on it with PCL 5e. On Linux, brlaser drives it too."), driver="brlaser")),
    (r"hl-?(\d{3}|10[0-6]\d|10h|1230|1240|1250|14[34]0|2170|5030)(?!\d)|mfc-?(4\d{3}|6\d{3}|p2\d{3}|8[3567]00|9160|9[567]\d\d)|dcp-?1[02]\d\d",
     _own("pcl5 pclxl")),
    (r"", LASER),
]

SAMSUNG: List[Tuple[str, Answer]] = [
    (r"\bsrp|\bstp|\bslp|\bspp|bixolon|ellix|giant|\bsam4s|\ber-", RECEIPT),
    (r"\bspp|\bsf-?3\d|\bmj", _closed("An old inkjet or fax with its own driver.")),
    (r"ml-?(1250|1450|165\d|1750|215[0-2]|225[01]|255[0-2]|2580|4600)", _own("pclxl pcl5 postscript")),
    (r"clp-?300|clx-?(21[67]\d|316\d)", _own("qpdl", color=True, model="300")), (r"clp-?600(?!\w*n)", _own("qpdl", color=True, model="600")),
    (r"clp-?(31\d|32\d|61\d)|clx-?(317\d|318\d)", _own("qpdl", color=True, model="310")),
    (r"clp-?36\d", _own("qpdl", "The models with Wi-Fi take AirPrint as well.", color=True, model="620")),
    (r"\b[mq]l-?85g\b", _borrow("Foomatic (ml85p)")), (r"ml-?(85|5000)", _own("pcl5")), (r"\bsi-?\d", _own("pcl3")),
    (r"ml-?(80|200|210|4500|5080|6040|10\d\d|1[2-9]\d\d|20[01]\d|21[56]\d|22[04]\d|25[1248]\d|3310(?!nd))\w*|scx-?(1\d\d\d|3[24]\d\d|4[0-3]\d\d(?!x)|45\d\d|4600|4623)|clp-?(2\d\d|3(?!5)\d\d|5[01]\d|600(?!\w*n))|clx-?(2\d\d\d|31\d\d)|\bsf-?5|(m20[27]\d|c4[13]\d|m20[27]x)",
     _borrow("SpliX or Samsung's Unified Linux Driver", "Samsung's SPL format. The models with Wi-Fi since about 2013 take AirPrint.")),
    (r"ql-?\d", OLD_LASER),
    (r"", LASER),
]

XEROX: List[Tuple[str, Answer]] = [
    (r"8[18]\d\d ?(ws|wide)?$|68\d\d|72[13]\d wide|\b(510|6204|6279|6604|6605|6622)\b.*(wide|engineer)|wide format", _own("hprtl postscript")),
    (r"docuprint (c20|p1202)\b", _own("pcl5 pclxl postscript")),
    (r"phaser 6110(?!mfp)", _own("qpdl", color=True, model="300")), (r"phaser 61(15|21) ?mfp", _own("lavaflow", color=True, model="2530")),
    (r"phaser 30[14]0|workcentre 3045|docuprint [mp]2[01]5", _own("hbpl", color=False)),
    (r"workcentre 6015|docuprint cm2[01]5", _own("hbpl", color=True)),
    (r"docuprint (c[4-9]\b|c1\d\b|m750|m760)|workcentre 4[5-9]\dc(?!x)", _own("pcl3")),
    (r"phaser (30[0-9]\d|311\d|312\d|313\d|314\d|3155|60\d\d|611\d|612[125]|6140)|workcentre (304\d|3119|385|390|470|60[12]\d|pe1[16]\d?e?\b(?<!120))|docuprint (cm?2\d\d|cp[12]\d\d|m2\d\d|p2\d\d|p1\d\d\d?|203|204)|workcentre xe|^xe\d",
     _borrow(FOO + ", SpliX, or Xerox's driver", "Host-based. The models with Wi-Fi take AirPrint.")),
    (r"able 1406|docuprint (4508|n?4512(?!ps)|p8|p12|p\d)|document cent(re|er)|docuprint 4\d\d\d", _own("pcl5 postscript")),
    (r"4045|^[23]700\b", _borrow("Foomatic (xes)")),
    (r"docuprint xj6|document homecent", _own("pcl3")), (r"docuprint xj|workcentre (470cx|xk)|^xk", _borrow("Lexmark's driver, or Foomatic", "A Lexmark inkjet.")),
    (r"phaser (3150|3160|3250|3260|33\d\d|34\d\d|3500|3600|36[13]\d|46\d\d|550\d|555\d)|workcentre (32\d\d|33\d\d|4\d\d\d)|\b[bc](2[0-3]\d|3[0-1]\d|4\d\d)\b", LASER),
    (r"", PS_FIRST),
]

LEXMARK: List[Tuple[str, Answer]] = [
    (r"^3000\b|^4076|1020 business", _own("pcl3")), (r"winwriter 400", OLD_LASER),
    (r"\b(23|24|25)[89]\d|forms ?printer|\b42(27|0\d)\b", _own("proprinter escp9")),
    (r"^[zxp][- ]?\d\d[a-z]?\b|^[zxps][1-9]\d{3}\b|^z\d{3,4}|^p[s79]\d\d|x125|^s[3456789]\d\d\b|pro ?\d{3}|intuition|impact|interact|interpret|prevail|prestige|pinnacle|platinum|prospect|genesis|winwriter|jet ?printer|^(1000|1020|1100|20[2357]0|3[02]00|5[07]00|7[02]00)\b",
     _borrow("Lexmark's driver, or Foomatic for some old models", "Lexmark's inkjets use private formats.")),
    (r"^c500n?\b", _own("slx", color=True)),
    (r"^e210|^x215", _borrow("SpliX, or Lexmark's driver", "Host-based.")),
    (r"40[12]9|valuewriter|^e3[02]\d|optra e\b|laserprinter", _own("pcl5 postscript")),
    (r"", LASER),
]

KYOCERA: List[Tuple[str, Answer]] = [
    (r"km-?(1635|2035)", _own("oakt", color=False, model="km1635")),
    (r"fs-?(1016|10[24]0|1025|1041|106[01]|11[12][05]|1220|132[05])(mfp|dn|d|n)?$(?<!1020d)(?<!1020dn)(?<!1100n)(?<!1100)|ecosys (m1[0-9]{3}|p1[0-9]{3}|[mp]a2[01]0[01])",
     _borrow("Kyocera's driver", "Host-based. The models with Wi-Fi take AirPrint.")),
    (r"^f-?\d{3,4}", OLD_LASER),
    (r"", replace(LASER, languages=("pcl5", "pclxl", "postscript"))),
]

OKI: List[Tuple[str, Answer]] = [
    (r"\bdp[- ]?5000", _borrow("Foomatic (md50Eco)", "An Alps dry printer.")),
    (r"(microline|\bml) ?-?(6\d\d ?cl)", _borrow("Foomatic (ml600)")),
    (r"(microline|\bml) ?-?(38\d|39\d|59\d|1120|1190|33[29][01]|44[91]0|55\d\d|57\d\d|63\d\d|77\d\d|79\d\d|88\d\d|184.*24)|24.?pin", TWENTY_FOUR),
    (r"microline|\bml ?-?\d|9.?pin|\bpacemark|okimate|\bmx-?\d", replace(NINE, languages=("proprinter", "escp9"))),
    (r"okijet 2500", _own("pcl3")), (r"okijet|okidata ?jet", _closed("An old inkjet that only works with its own driver.")),
    (r"(ol|okipage) ?\d+w|okipage (4w|6w|8w|8iml|8z)|b2[02]00|b2540(?! mfp)|b4100", _borrow("oki4linux, or Oki's driver")),
    (r"\bc810", _own("hiperc pclxl", color=True, model="c810")), (r"\bc110", _own("lavaflow", color=True, model="2530")),
    (r"\bc(301|310|511)(?!\d)\w*", _own("hiperc pclxl", "The models with a network socket since about 2012 take AirPrint as well.", color=True)),
    (r"\bc(3[1234]00|3530|5[12]00|5500|56[05]0|5800)\w*", _own("hiperc", color=True)),
    (r"\bc(130|321|33[12]|510|3[1-5]\d\d|5[125]\d\d(?!\s*mfp)|56\d\d|58\d\d)\w*|mc(160|3[36]\d|56[12]?)",
     _borrow(FOO + " (foo2hiperc, foo2lava)", "Host-based Hiper-C. The models with a network socket since about 2012 take AirPrint, PCL or PostScript as well.")),
    (r"okipage|^ol ?\d", _own("pcl5 pclxl postscript")),
    (r"", LASER),
]

PANASONIC: List[Tuple[str, Answer]] = [
    (r"kx-?p(112[34]|1624|1654|2\d\d\d|3\d\d\d)|24.?pin", TWENTY_FOUR),
    (r"kx-?p1\d\d\d", NINE),
    (r"kx-?p(6100|6300|8\d10|7100)\b|gdi|kx-?(mb|flb|flm|mc|cl|ps)(?!600)", _borrow("Panasonic's driver")),
    (r"kx-?p(4455|5400|8475)", PS),
    (r"kx-?p", _own("pcl5 postscript")),
    (r"", LASER),
]

KONICA: List[Tuple[str, Answer]] = [
    (r"\blpk", NINE),
    (r"pagepro (1[1-4]\d\d ?(w|mf))", _borrow("min12xxw")),
    (r"magicolor (2200|2300|2430) ?dl|color pageworks", _own("zjs", color=True, model="2300")),
    (r"magicolor 2480", _own("lavaflow", color=True, model="2480")),
    (r"magicolor (2490|2530|1600|1680|1690|4690)", _own("lavaflow", color=True, model="2530")),
    (r"magicolor (2[2-5]\d\d|16\d\d|46\d\d ?mf|54[34]0|7450 ?dl|4650 ?dl).*(w|dl|mf|en)?", _borrow("m2300w or " + FOO)),
    (r"pagepro|pageworks|^sp ?\d", _own("pcl5 pclxl postscript")),
    (r"", PS_FIRST),
]

DELL: List[Tuple[str, Answer]] = [
    (r"^(1100|1110|113[05]|123[05]|b116\d)", _borrow("SpliX, or Dell's driver", "A Samsung design.")),
    (r"^1355", _own("hbpl", "A Fuji Xerox design.", color=True)), (r"^c1765", _own("hbpl", "A Fuji Xerox design.", color=True)),
    (r"^(1250|1320|1350|c16\d\d|c17\d\d|c525|e525|3010)", _borrow(FOO + " (foo2hbpl1), or Dell's driver", "A Fuji Xerox design.")),
    (r"^([av]\d{3}|v\d|p[57]\d\d|7\d\d\b|8\d\d\b|9\d\d\b|photo)", _borrow("Dell's driver", "A Lexmark inkjet.")),
    (r"", LASER),
]

APPLE: List[Tuple[str, Answer]] = [
    (r"laserwriter (select )?3[01]0|personal laserwriter (300|ls)|laserwriter (sc|iisc)", _closed("A QuickDraw printer that only worked with a Mac's own driver.")),
    (r"laserwriter|\b\d+[/ ]\d+ ?ps\b", _own("postscript pcl5")),
    (r"imagewriter.*lq", _own("imagewriter", mode="lq")), (r"imagewriter|dot matrix|\bdmp\b", _own("imagewriter")),
    (r"stylewriter", _borrow("Foomatic (lpstyl), or Gutenprint")),
]

NEC: List[Tuple[str, Answer]] = [
    (r"spinwriter", TEXT), (r"\b8023", _own("imagewriter", mode="citoh")),
    (r"pinwriter|\bp-?\d{1,4}x?\b", TWENTY_FOUR),
    (r"(superscript|silentwriter) ?(1[05]0c|6[57]0c|7[05]0c)", _own("pcl3")),
    (r"multiwriter|pc-pr|picty|npdl", _borrow("Foomatic (npdl, pr201)", "A printer for Japan.")),
    (r"silentwriter|4600n", _own("postscript pcl5")),
    (r"superscript 660 ?plus", _borrow("NEC's driver")),
    (r"superscript", _own("pcl5 pclxl postscript")),
    (r"", LASER),
]

IBM_RULES: List[Tuple[str, Answer]] = [
    (r"46[1-9]\d|suremark", _own("escpos", "In its ESC/POS mode.")),
    (r"infoprint|info ?color|network printer|43\d\d|\bpro \d{3,4}|^pro\d", LASER),
    (r"40[12]9|page ?printer|laserprinter|31\d\d", _own("pcl5 postscript")),
    (r"wheel ?printer|selectric|52(16|18|23)", TEXT),
    (r"64\d\d|65\d\d", _own("proprinter escp9")),
    (r"", IBM),
]

LABEL_TSPL = replace(TSPL, note="If it prints text instead of a label, switch the printer to TSPL, or choose ZPL.")

RULES: Dict[str, List[Tuple[str, Answer]]] = {
    "HP": HP, "Epson": EPSON, "Canon": CANON, "Brother": BROTHER, "Samsung": SAMSUNG, "Xerox": XEROX, "Lexmark": LEXMARK,
    "Kyocera": KYOCERA, "Oki": OKI, "Panasonic": PANASONIC, "Konica Minolta": KONICA, "Dell": DELL, "Apple": APPLE, "NEC": NEC,
    "IBM": IBM_RULES,
    "Ricoh": [(r"^(4081|4801|6000)$|rpdl", _borrow("Foomatic (rpdl, r4081)", "A printer for Japan.")),
              (r"\bsp ?(1[0125]\d|20\d|21[01]|3[01]0|1[01]00s?f?)\b", _borrow("Ricoh's driver", "Host-based.")),
              (r"mp ?w|\bw\d{4}|wide|a[01]\b|240w|470w|480w|1170w|3150|3601|5100w|6700", _own("hprtl postscript")),
              (r"", replace(LASER, note="PostScript is an option on many models, so PCL comes first."))],
    "Sharp": [(r"^aj-?\d", _own("pcl3")), (r"^al-?\d", _borrow("Sharp's driver", "Host-based.")), (r"^jx", OLD_LASER),
              (r"", replace(LASER, note="PCL and PostScript are options on some models."))],
    "Toshiba": [(r"\bb-?(sa|sx|ex|fv|ev|fp|ep|sp|sv|lp|ba|8|4|5|6)\w*\d|\btec\b.*b-|\bba-?4\d\d", _own("tpcl zpl",
                 "On a network give its LPD address (lpd://): some models lose long jobs on the raw port. Choose ZPL if it is set to ZPL II mode.")),
                (r"trst|hsp|tcp?x", RECEIPT), (r"\bp-?3\d\d", TWENTY_FOUR), (r"e-studio ?18[02]s?\b", _borrow("SpliX")),
                (r"", LASER)],
    "Oce": [(r"plotwave|colorwave|tds|tcs|9[0-9]{3}|5\d{3}", _own("hprtl postscript")), (r"", LASER)],
    "Kodak": [(r"\besp|hero|office (?=\d)|easyshare (5\d\d\d|all)|verite", _borrow("c2esp")),
              (r"digi|\bis ?\d|\bim ?\d|nexpress|9110", PS), (r"diconix", NINE), (r"", DYE_SUB)],
    "Zebra": [(r"\b(zxp|zc\d|p1\d\d|p[2-7]\d0)", CARD), (r"\b(lp|tlp|hc|ht|gc) ?-?\d{3,4}(?!.*-?z\b)|eltron", _own("epl2 zpl")),
              (r"\b(ql|rw|mz|imz|ez) ?-?\d|cameo|encore|comtec|cpcl", _own("cpcl zpl")), (r"\bzsb", _own("urf zpl")),
              (r"kiosk|ttp ?\d|kr\d{3}", _borrow("Zebra's KR403 or TTP driver")), (r"", _own("zpl epl2"))],
    "Dymo": [(r"5[05]0|5xl|450 ?twin tape", _borrow("Dymo's driver", "The 500 series checks for Dymo's own labels, and only its driver is known to work.")),
             (r"labelwriter|\blw ?\d|\bel ?\d\d|\bse ?\d|turbo|^twin", _own("dymo")), (r"labelmanager|\blm\b|labelpoint|mobile", _own("dymo_lm", "Some models start as a small USB stick with Dymo's program on it; on Linux, usb_modeswitch turns them into a printer.")),
             (r"rhino", _borrow("Dymo's driver")), (r"letratag.*(200|\bb)", _own("letratag", "Over Bluetooth Low Energy: ble:// and its name.")),
             (r"letratag", _closed("This model has no connection to a computer.")), (r"", _own("dymo"))],
    "Tektronix": [(r"phaser", PS), (r"4\d\d\d", _borrow("Foomatic (tek4696)"))],
    "DEC": [(r"decwriter \d", _own("pcl3")), (r"\bla-?\d|lj2\d\d|\bln-?0[3-6]", _borrow("Foomatic (la50, la75, ln03)", "Prints DEC sixel graphics.")), (r"", _own("postscript pcl5"))],
    "Star": [(r"laser|\bls-?\d", OLD_LASER), (r"wintype", _closed("It only worked with its own Windows driver.")), (r"starjet|\bsj-?\d|\bjj-?\d", _borrow("Foomatic (sj48, jj100)")),
             (r"24|\blc-?(20|24|30)0? ?-?24|\bxb", TWENTY_FOUR), (r"\b(lc|nx|nl|nr|nb|sg|sd|sr|nd|xr|fr|gemini|radix|delta|powertype)[- ]?\d", NINE),
             (r"", _own("starprnt"))],
    "Citizen": [(r"\bcl-?[se]?\d|clp", _own("zpl dpl", "It switches between ZPL and Datamax by itself unless that was turned off.")),
                (r"\bc[xyzw](-?\d.*)?$|\bop900", DYE_SUB), (r"printiva", _own("pcl5", "In black. Color needs Foomatic's ppmtomd driver.")), (r"projet", _own("pcl3")),
                (r"24|swift ?2|gsx-?(14|23|24)", TWENTY_FOUR), (r"swift|gsx|\bmsp|\bhqp|120d|180d|prodot|\blsp", NINE),
                (r"", RECEIPT)],
    "Fujitsu": [(r"\bfp-?\d|receipt", RECEIPT), (r"\b(dl|dpk)-?\d", TWENTY_FOUR), (r"\bdx-?\d", NINE), (r"fmpr|fmlbp|\b(1200|2400|3400)\b", _borrow("Foomatic (fmpr, epsonc)")),
                (r"", LASER)],
    "Genicom": [(r"microlaser|\bln|\bml ?4", LASER), (r"", _own("proprinter escp9"))],
    "Tally": [(r"\bmt ?9\d\d|\bt ?9\d\d\d|\bln ?\d|\bml ?\d{3}|laser", _own("pcl5 pclxl postscript")), (r"22[246]\d|26[67]\d|24.?pin|2365|2380", TWENTY_FOUR), (r"", _own("proprinter escp9"))],
    "Texas Instruments": [(r"micro ?(laser|writer)", _own("postscript pcl5")), (r"", _own("escp9 proprinter"))],
    "Olivetti": [(r"\bjp ?\d", _own("pcl3")), (r"\bpr ?-?2|\bdm ?\d|\bpr ?40", _own("proprinter escp24")), (r"\bpg ?\d", _own("pcl5 pclxl")),
                 (r"prt ?\d|receipt", RECEIPT), (r"d-?color p?160 ?w", _own("hiperc", color=True)), (r"d-?color (p?140|p12)w", _borrow(FOO + " (foo2hiperc)")), (r"", replace(LASER, languages=("pcl5", "pclxl", "postscript")))],
    "Alps": [(r"", _borrow("Foomatic (ppmtomd)"))],
    "Pantum": [(r"[bp]m?(3[03]|33|5[1-5]|7[1-3]|8)\d\d|cp\d|cm\d", LASER),
               (r"", _borrow("Pantum's driver", "Host-based. The models with Wi-Fi or a network socket take AirPrint."))],
    "Printronix": [(r"\bt[2-8]\d*|thermal", _own("zpl")), (r"", _own("proprinter escp9"))],
    "Compaq": [(r"\bij", _borrow("Foomatic, or Lexmark's driver", "A Lexmark inkjet.")), (r"", _own("postscript pcl5"))],
    "Commodore": [(r"mps[- ]?(12\d\d|15\d\d|1000)|amiga", NINE), 
                  (r"mps[- ]?803", _own("commodore", CBM)), (r"mps[- ]?801|15[12]5", _own("commodore", CBM, model="801")),
                  (r"", _closed("It hangs on Commodore's own bus, and it has no picture mode that Printglot knows."))],
    "Bixolon": [(r"\bslp|\bxd|\bxt|\bxq|\bxl|label", _own("zpl epl2", "Bixolon calls these BPL-Z and BPL-E; choose one in the printer's settings.")), (r"\bspp", _own("escpos cpcl")), (r"", RECEIPT)],
    "Honeywell": [(r"\b(easycoder )?(3[24][04]0\w*|4[46]\d0\w*|41[04]0|p[fmx][246]i|pd4[12]|86\d\d|501|601)\b", _own("ipl zpl",
                   "With IPL firmware. The same printers were also sold with Fingerprint firmware, which Printglot does not speak.")),
                  (r"datamax|o'?neil|\b[eimhwa]-?(class|\d{4})|\brl\d|\bms\d\w{2}|microflash", _own("dpl")),
                  (r"", _own("zpl dpl epl2", "Honeywell calls these ZSim, DPL and ESim; choose one in the printer's settings."))],
    "Gprinter": [(r"gp-?[1239]\d{3}", LABEL_TSPL), (r"", RECEIPT)],
    "Nelko": [(r"\bpl\d", LABEL_TSPL), (r"", APP_ONLY)],
    "Rongta": [(r"\brp4|\brpp|label", LABEL_TSPL), (r"", RECEIPT)],
    "Xprinter": [(r"\bxp-?(d?4\d\d|3[0-9]{2}|2[0-9]{2}|dt|tt|h)", LABEL_TSPL), (r"", RECEIPT)],
    "Phomemo": [(r"pm-?2\d\d|d5\d\d", LABEL_TSPL), (r"\bm02 ?(s|pro)", _own("phomemo", dpi=300, kind="m02", head_dots=576)),
                (r"\bm03", _own("phomemo", kind="m02", head_dots=432)), (r"\b[mt]0\d", _own("phomemo", kind="m02")),
                (r"\bm(2[25]\d|260)", _own("phomemo", kind="m110", head_dots=576, media="om_50x30-label_50x30mm")),
                (r"\bm2\d\d", _own("phomemo", kind="m110", head_dots=608, media="om_50x30-label_50x30mm")),
                (r"\bm1\d\d", _own("phomemo", kind="m110", media="om_40x30-label_40x30mm")),
                (r"\b[dqp]\d\d\b", _own("phomemo", kind="d30", media="om_12x40-label_12x40mm")), (r"", APP_ONLY)],
    "Peripage": [(r"a40 ?(\+|plus)", _own("peripage", dpi=203, media="roll_210mm", head_dots=1848)), (r"a40", _own("peripage", media="roll_210mm", head_dots=1728)),
                 (r"a[69] ?(\+|plus|max|s)|300", _own("peripage", dpi=300, head_dots=576)), (r"", _own("peripage"))],
    "Paperang": [(r"\bp2", _own("paperang", dpi=300, head_dots=576)), (r"", _own("paperang"))],
    "Niimbot": [(r"\b" + re.sub("_", "[ -]?", name.lower()) + (r"(?![a-z0-9])" if name[-1:].isdigit() else r"\b"),
                 _own("niimbot", "It keeps one connection at a time, so close its phone app first.", model=name.replace("_", " "),
                      media="om_12x40-label_12x40mm" if about[3] else "om_50x30-label_50x30mm"))
                for name, about in sorted(NIIMBOT.items(), key=lambda t: -len(t[0]))]
               + [(r"", _own("niimbot", "Give the model in the printer's options, because every model has its own way of talking."))],
    "Cat printer": [(r"mxw01|kerui|jk01|bq17|c17|\bx[12]\b|hdmdt", _own("cat", dialect="22")),
                    (r"gt08|gw0[89]|xw005", _own("cat", media="roll_210mm", head_dots=1728)),
                    (r"gt09|gt10|pr88|\bx8|a4[12]i|a200|zpa4|jxm800", _own("cat", media="roll_210mm", head_dots=1664)),
                    (r"mv-?b530|zp801|pr89\b|mpa81|xw006", _own("cat", media="roll_210mm", head_dots=1632)),
                    (r"xw002|x2 ?pro", _own("cat", dpi=300, head_dots=576)), (r"ly05|pr3[05]|xw004|mx03", _own("cat", media="roll_80mm", head_dots=576)),
                    (r"", _own("cat", "The MXW01 and a few others need the option dialect=22."))],
    "Polaroid": [(r"pogo|cz[ab]-?1", _own("jpeg", "Pair it with this computer and give its address as obex://AA:BB:CC:DD:EE:FF.")), (r"", APP_ONLY)],
    "C.Itoh": [(r"starwriter|\bf-?10|printmaster", TEXT), (r"", _own("imagewriter", mode="citoh"))],
    "Graphtec": [(r"", _own("gpgl hpgl", "Choose HP-GL if the plotter is set to it."))],
    "Silhouette": [(r"", _own("gpgl", "With a sketch pen it draws. Use very little force."))],
    "Seiko": [(r"speedjet", _own("pcl3 pcl5")), (r"\bslp|label", _borrow("slap")), (r"colorpainter", _borrow("its maker's print software")), (r"", RECEIPT)],
    "Imagen": [(r"", _borrow("Foomatic (imagen)"))],
    "GCC": [(r"puma|jaguar|expert|sable|bengal|spirit|mercury|cutter", PEN), (r"", PS)],
    "Philips": [(r"\b(mfd|lff|lpf|sff|sfm|laser)", _borrow("Philips's driver")), (r"", PLAIN)],
    "Roland": [(r"\b(dxy|dpx|gx|cx|px|pnc|cm|stika|camm)", PEN), (r"", _borrow("Roland's VersaWorks"))],
    "Mimaki": [(r"\bcg|plotter", PEN), (r"", _borrow("Mimaki's RasterLink"))],
    "Sony": [(r"ijp", _own("pcl3")), (r"", DYE_SUB)],
    "Generic": [(r"\bgdi\b", _borrow("Foomatic (gdi)")), (r"\bzjstream\b", _own("zjs")),
                *((r"\b%s\b" % name, _own(name)) for name in ("oakt", "xqx", "hbpl", "hiperc", "slx", "qpdl", "lavaflow")),
                (r"esc/?pos|esc pos|receipt", RECEIPT), (r"tspl", TSPL), (r"zpl", _own("zpl")), (r"\bepl", _own("epl2")), (r"cpcl", _own("cpcl")),
                (r"sbpl", _own("sbpl")), (r"\bdpl", _own("dpl")), (r"postscript|\bps\b", PS), (r"pcl ?6|pcl ?xl", _own("pclxl")),
                (r"pcl ?3|deskjet", _own("pcl3")), (r"pcl", _own("pcl5")), (r"ibm", IBM), (r"24.?pin", TWENTY_FOUR), (r"esc p|dot matrix|9.?pin", NINE),
                (r"hp-?gl|plotter", PEN), (r"text", _own("text")), (r"pdf", _own("pdf")), (r"braille", BRAILLE)],
    "Fujifilm": [(r"(?=.*link)(?=.*square)", _own("instax", film="square")),
                 (r"(?=.*link)(?=.*wide)", _own("instax", film="wide")), (r"mini link ?3", _own("instax", film="mini", max_kb=55)),
                 (r"instax.*link|mini link", _own("instax", film="mini")),
                 (r"instax", _closed("Only the Link models take pictures over Bluetooth Low Energy; the Share models use an older private way.")), (r"apeos|docucentre|docuprint", PS_FIRST), (r"", DYE_SUB)],
}

# Brands with one kind of printer, or close enough: the usual answer for all of them.
_MAKER = "the maker's driver"
_OFFICE = replace(LASER, note="PCL and PostScript are options on some models.")
_NEWCOMER = _borrow(_MAKER, "If it has Wi-Fi or a network socket, add it as a network printer first: most new models take AirPrint.")
_LABELS = _borrow(_MAKER, "A label printer with its own command language.")
ONE_ANSWER: List[Tuple[Answer, str]] = [
    (LABEL_TSPL, "TSC|HPRT|iDPRT|Munbyn|Rollo|Polono|Jadens|Beeprt|MFLabel|Offnova|LabelRange|Vretti|Arkscan|Itari|Omezizy|Asprink|Jiose|K Comer|Wasp"),
    (_own("zpl epl2", "GoDEX calls these GZPL and GEPL; it switches to them by itself."), "Godex"),
    (_own("epl2 zpl", "PPLB is Argox's name for EPL2 and PPLZ its name for ZPL; pick one in the printer's settings."), "Argox"),
    (_own("epl2", "Its own language, PPLE, shares EPL2's main commands."), "Postek"),
    (_own("sbpl", "Newer models can also be switched to ZPL."), "SATO"),
    (_own("jscript zpl", "Choose ZPL if it is set to ZPL II, which newer firmware offers."), "cab|Tharo"),
    (TICKET, "Boca|Practical Automation"),
    (_LABELS, "Avery Dennison|Monarch|Paxar|Carl Valentin|Novexx|Brady|Primera|Afinia|VIPColor|Cognitive|Microcom|Panduit|Phoenix Contact|"
              "Weidmueller|HellermannTyton|Partex|Logopak|Weber Marking|Kroy|King Jim|Max Letatwin"),
    (RECEIPT, "Sewoo|Zjiang|POS-X|Posiflex|Bematech|Logic Controls|Elgin|Sunmi|Netum|Hoin|Partner Tech|SNBC|Sam4s|Aures|"
              "Metapace|Volcora|Goojprt|Milestone|Cashino|Ithaca|TransAct|Axiohm|NCR|Wincor|Woosim|Datecs|SPRT|Zonerich|Zywell|Masung|"
              "Everycom|Black Copper|Tysso|Firich|Telpo|Urovo|iMin|HSPOS|OCOM|Epos Now|Retsol|NGX|Core Innovations"),
    (_own("escpos", "Set it to its ESC/POS mode if it has more than one."), "Daruma|Nippon Primex|Hengstler|Nanoptix|Pyramid|Infinite Peripherals"),
    (_closed("Mobile receipt printers with their own graphics commands, which Printglot does not speak."), "Extech|Martel|Blue Bamboo"),
    (_borrow("Zebra's TTP driver"), "Swecoin"),
    (NINE, "Seikosha|Mannesmann|Amstrad|Riteman|Micronics|Compuprint|TVS|Lipi|WeP|Taxan|Kaga|Shinwa|Printek|PSi"),
    (PLAIN, "Centronics|Anadex|Integral Data Systems|Facit|Siemens|Data General|Wang|Unisys|Burroughs|Bull|Nixdorf"),
    (replace(NINE, note="Set the printer to IBM or Epson mode; in Tandy mode only plain text comes out."), "Tandy"),
    (BUS, "Atari|Sinclair|Alphacom|Timex|Coleco|Mattel"),
    (TWENTY_FOUR, "Jolimark|Dascom|Nantian|Anitech"),
    (PS, "Xante|LaserMaster|NewGen|Dataproducts|Heidelberg|Agfa|Varityper|Linotronic|Linotype|Compugraphic|Fiery|Splash|Creo|"
         "Hitachi|Xeikon|Digimaster|Indigo|Scitex|Printware"),
    (_OFFICE, "Triumph-Adler|Utax|Muratec|Murata|Sindoh|Imagistics|InfoPrint|Danka|Pitney Bowes|Raven|Troy|Source Technologies"),
    (_NEWCOMER, "Deli|G&G|Huawei|Xiaomi|Lenovo|Avision|Katusha|Founder|Toec|Aurora|Sagem|Hannto"),
    (_borrow("the maker's program", "A production machine that is fed by its maker's own print software."), "Kornit|Durst|Riso|Duplo|Ideal|EFI|Vutek|Colorspan|Sawgrass|Versatec|Gerber|Noritsu|Screen"),
    (BRAILLE, "Enabling Technologies|ViewPlus|Braillo|Embosser|American Thermoform|Nippon Telesoft|Harpo|Thiel"),
    (DYE_SUB, "Mitsubishi|DNP|HiTi|Shinko|Sinfonia|Olympus|Ciaat|Nidec|Stryker|Copal"),
    (FILM, "Codonics|Carestream|Drystar|DryView"),
    (CARD, "Evolis|Fargo|Datacard|Entrust|Magicard|Matica|Nisca|Swiftcolor|IDP|Edikio|Pointman|Ultra Electronics"),
    (APP_ONLY, "Marklife|Makeid|Memobird|Liene|Lifeprint|Poooli|Luck Jingle|Kodak Step|LG|Supvan|Katasymbol|Vixic"),
    (CUTTER, "Cricut|ScanNCut|Pazzles|Sizzix"),
    (_closed("A pen plotter with its own motor commands. Use its maker's program or Inkscape."), "AxiDraw|NextDraw|Bantam Tools"),
    (PEN, "CalComp|Houston Instrument|Mutoh|Summagraphics|Summa|Ioline|USCutter|Vevor|Redsail|Secabo|Liyu|Refine|Seikitech|Zund"),
    (_own("gpgl hpgl"), "Watanabe"),
    (_own("hprtl postscript"), "Encad|KIP"),
    (TEXT, "Diablo|Qume|Juki|Silver Reed|Daisywriter|Smith Corona|Olympia|Nakajima|Transtar|Dynax"),
    (BUILDER, "Prusa|Creality|Bambu Lab|MakerBot|Ultimaker|Formlabs|Anycubic|Elegoo|Flashforge|Stratasys|Qidi|Sovol"),
    (CODER, "Videojet|Domino|Markem|Imaje|Linx|KGK|Leibinger|Matthews|Citronix|Squid Ink|Rea Jet"),
    (_closed("Airline printers speak AEA or their maker's language, which are not public."), "IER|Vidtronix|Unimark"),
    (_closed("A franking machine. Only its maker's service can print with it."), "Neopost|Quadient|Francotyp|Hasler"),
    (_own("dymo"), "Avery"),
    (_borrow("Foomatic"), "Casio|SiPix|Pentax"), (OLD_LASER, "PCPI"),
]
_KNOWN: Dict[str, Answer] = {name: answer for answer, names in ONE_ANSWER for name in names.split("|")}
_KNOWN["Teletype"] = _own("teletype")
_KNOWN["Index Braille"] = BRAILLE
_KNOWN["Custom"] = RECEIPT

# How each brand is written, and the product lines that give it away without the brand.
BRANDS: Dict[str, Tuple[str, str]] = {
    "HP": (r"hp|hewlett.?packard|apollo", r"laserjet|deskjet|officejet|designjet|photosmart|\bpsc \d|\benvy \d|pagewide|neverstop|business inkjet|smart tank|ink tank"),
    "Epson": (r"epson", r"\bstylus|aculaser|workforce|ecotank|\bartisan|picturemate|\btm-?[tuml]\d|actionlaser|surecolor|colorworks"),
    "Canon": (r"canon", r"pixma|pixus|maxify|selphy|imageclass|imagerunner|i-sensys|imageprograf|bubble ?jet|\bbjc|imagepress"),
    "Brother": (r"brother", r"p-touch|\bhl-?(l|\d{4})|\bmfc-?[ljt\d]|\bdcp-?[ljt\d]|\bql-?\d{3}"),
    "Xerox": (r"(fuji ?)?xerox", r"\bphaser|workcentre|versalink|altalink|docuprint|docucolor|primelink"),
    "Fujifilm": (r"fujifilm|fuji", r"instax|\bapeos|docucentre"),
    "Tektronix": (r"tektronix|tek", ""),
    "Lexmark": (r"lexmark", r"optra"),
    "Samsung": (r"samsung", r"xpress (sl|m|c)"),
    "Kyocera": (r"kyocera|kyocera mita|copystar|mita", r"ecosys|taskalfa"),
    "Konica Minolta": (r"konica|minolta|konica minolta|qms|ineo|develop", r"bizhub|magicolor|pagepro"),
    "Ricoh": (r"ricoh|savin|lanier|gestetner|nrg|nashuatec|rex-?rotary|infotec", r"aficio"),
    "Sharp": (r"sharp", ""), "Toshiba": (r"toshiba|tec(?= (?:b|ba)-)", r"e-studio"), "Panasonic": (r"panasonic", r"\bkx-?[pmf]"),
    "Oki": (r"oki|okidata", r"okipage|microline|okijet"), "Dell": (r"dell", ""), "Pantum": (r"pantum", ""),
    "Apple": (r"apple", r"laserwriter|imagewriter|stylewriter"), "NEC": (r"nec", r"pinwriter|silentwriter|superscript"),
    "IBM": (r"ibm", r"proprinter|suremark"), "Oce": (r"oc[eé]", r"plotwave|colorwave"), "DEC": (r"dec|digital equipment", r"declaser"),
    "Kodak": (r"kodak", r"diconix"), "Fujitsu": (r"fujitsu", ""), "Olivetti": (r"olivetti", ""), "Citizen": (r"citizen", ""),
    "Star": (r"star|star micronics", r"\btsp ?\d{3}|mc-?print"), "Seiko": (r"seiko|sii", ""), "Alps": (r"alps", ""),
    "Sony": (r"sony", ""), "Genicom": (r"genicom", ""), "Tally": (r"tally|tallygenicom", ""), "Texas Instruments": (r"texas instruments|ti", ""),
    "Compaq": (r"compaq", ""), "Commodore": (r"commodore", r"\bmps[- ]?\d{3,4}|\bvic[- ]?15[12]5"), "Printronix": (r"printronix", ""),
    "Zebra": (r"zebra|eltron|comtec", r"\bz[dt]\d{3}|\bg[kx]4\d\d|\bzp ?\d{3}|\bzq\d{3}"),
    "Dymo": (r"dymo|dymo-costar|costar", r"labelwriter|labelmanager|letratag"), "Honeywell": (r"honeywell|datamax|datamax-?o'?neil|intermec", ""),
    "Bixolon": (r"bixolon", ""), "Gprinter": (r"gprinter|gainscha", ""), "Nelko": (r"nelko", ""), "Rongta": (r"rongta", ""), "Xprinter": (r"xprinter", r"\bxp-\w?\d{3}"), "Phomemo": (r"phomemo", ""),
    "Roland": (r"roland", ""), "Mimaki": (r"mimaki", ""),
    "Generic": (r"generic", r"\b(pcl|postscript|ibm-compatible|esc p(os)?|esc/?pos|tspl|zpl|epl2?|cpcl|sbpl|dpl)\b"),
}
BRANDS["Teletype"] = (r"teletype|teleprinter|telex|creed|asr-?3[35]|ksr-?3[35]", "")
BRANDS["Index Braille"] = (r"index(?= (?:braille|everest|basic|fanfold|4x4|4waves))", "")
BRANDS["C.Itoh"] = (r"c\.? ?itoh", "")
BRANDS["Graphtec"] = (r"graphtec", "")
BRANDS["Silhouette"] = (r"silhouette", r"\bcameo \d|\bcurio\b")
BRANDS["Imagen"] = (r"imagen", "")
BRANDS["Niimbot"] = (r"niimbot|nimbot", "")
BRANDS["Peripage"] = (r"peri ?page", "")
BRANDS["Paperang"] = (r"paperang|miaomiaoji", "")
BRANDS["Polaroid"] = (r"polaroid", "")
BRANDS["GCC"] = (r"gcc", "")
BRANDS["Philips"] = (r"philips", "")
BRANDS["Cat printer"] = (r"cat|kitty", r"^(gb0[1-6]\w*|gt0[1-9]|gt10|mx0[1-9]|mx1[0-3]|mxw01\S*|mxtp-?100|yt0[12]|jx00[1-6]|ly0[1-5]|"
                         r"xw00[1-9]|pr(02|07|30|35|88|89)|seznik\w*|iprintit)\b")
BRANDS["Boca"] = (r"boca( systems)?|ghostwriter", "")
BRANDS["Tandy"] = (r"tandy|radio ?shack|trs-?80", "")
BRANDS["Integral Data Systems"] = (r"integral data( systems)?|paper tiger|ids(?= \d)", "")
BRANDS["Weidmueller"] = (r"weidm(ue|\u00fc)ller", "")
BRANDS["King Jim"] = (r"king ?jim|tepra", "")
BRANDS["Zund"] = (r"z(\u00fc|u|ue)nd", "")
BRANDS["Hasler"] = (r"hasler", "")
BRANDS["LG"] = (r"lg", r"pocket ?photo|\bpd2\d\d")
BRANDS["Kodak Step"] = (r"kodak step", "")
BRANDS["Screen"] = (r"screen truepress|truepress", "")
BRANDS["DNP"] = (r"dnp|dai nippon( printing)?", "")
BRANDS["Custom"] = (r"custom(?= (?:vkp|kube|tg|tk|q3|k3|plus|modus))", "")
BRANDS.update({n: (re.escape(n.lower()).replace("\\ ", "[ -]?"), "") for n in _KNOWN if n not in BRANDS})

_SAME_THING = [(r"desk jet", "deskjet"), (r"laser jet", "laserjet"), (r"office jet", "officejet"), (r"photo smart", "photosmart"),
               (r"design jet", "designjet"), (r"label writer", "labelwriter"), (r"work ?cent(re|er)", "workcentre"),
               (r"image runner", "imagerunner"), (r"image class", "imageclass"), (r"e-?studio", "e-studio"),
               (r"page pro", "pagepro"), (r"magi color", "magicolor"), (r"p-touch|ptouch", "p-touch"), (r"psc-", "psc ")]


def count() -> int:
    """How many brands the guide knows.  "Generic" and "Embosser" are not brands."""
    return len(BRANDS) - 2


def _tidy(text: str) -> str:
    text = re.sub(r"[_/,()]+", " ", text.lower())
    for pattern, word in _SAME_THING:
        text = re.sub(pattern, word, text)
    text = re.sub(r"\b(all-in-one|e-all-in-one|aio|printers?|copiers?|scanners?|multifunction|wireless|color inkjet|mobile)\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def brand_of(text: str) -> str:
    """The maker: by name first, and by a well-known product line when nobody is named."""
    text = _tidy(text)
    named = [(m.start(), -len(m.group(0)), name) for name, (words, _) in BRANDS.items()
             for m in [re.search(r"\b(%s)(?![a-z0-9])" % words, text)] if m]
    if named:
        return min(named)[2]
    return next((name for name, (_, lines) in BRANDS.items() if lines and re.search(lines, text)), "")


def lookup(text: str) -> Optional[Answer]:
    """What to use for "brand model", or None when the name says nothing."""
    text = _tidy(text)
    brand = brand_of(text)
    if not brand:
        return None
    rest = re.sub(r"\s+", " ", re.sub(r"^(%s)\b" % BRANDS[brand][0], " ", text)).strip()
    found = None
    if brand not in RULES:
        found = replace(_KNOWN[brand], brand=brand)
    for rule, answer in RULES.get(brand, ()):
        if re.search(rule, rest):
            found = replace(answer, brand=brand, known=bool(rule) or not rest)
            break
    if found and not found.languages:
        found = replace(found, device=ghostscript_device(brand, rest))
    return found


def forgets_firmware(text: str) -> bool:
    """True for the few HP lasers that have to be sent their firmware after every start (see firmware.py)."""
    a = lookup(text)
    return bool(a and a.note == FIRMWARE)


def ghostscript_device(brand: str, rest: str) -> str:
    """The driver inside Ghostscript that fits this model, or nothing."""
    for rule, device in GHOSTSCRIPT.get(brand, ()):
        m = re.search(rule, rest)
        if m:
            return re.sub(r"\\(\d)", lambda n: m.group(int(n.group(1))) or "", device)
    return ""


def find(text: str) -> Dict[str, Any]:
    """The same answer in words, for the command line and the control page."""
    from . import langs
    name = re.sub(r"\s+", " ", "".join(c for c in text if c.isprintable())).strip()[:120]
    a = lookup(name) if name else None
    out: Dict[str, Any] = {"name": name, "brand": a.brand if a else "", "languages": [], "driver": "", "device": a.device if a else "", "installed_driver": "",
                           "certain": bool(a and a.known)}
    if a is None:
        out["text"] = ("That name is not in the guide. If the printer is on a network, add it by address and Printglot asks the printer "
                       "itself. Otherwise look in its manual for \u201cemulation\u201d or \u201cprinter language\u201d.")
        return out
    titles = [langs.get(x).title for x in a.languages]
    out["languages"] = [{"id": x, "title": t} for x, t in zip(a.languages, titles)]
    out["driver"] = a.driver
    words = []
    if titles:
        words.append("It speaks %s." % titles[0] if a.known else "Most %s printers speak %s, so start with that." % (a.brand, titles[0]))
        if len(titles) > 1:
            words.append("If the first page comes out as garbage, try %s." % titles[1])
    elif a.driver:
        out["installed_driver"] = langs.external.borrowed(name, a.device)[2]
        words.append("Its own format is private, so Printglot has to borrow a driver: %s." % a.driver)
        if a.device:
            words.append(("Ghostscript, a free program for Windows, macOS and Linux, has one too (%s)." if on_windows_too(a.device) else
                          "Ghostscript has one too (%s), as Linux and Homebrew on a Mac ship it. Its usual download for Windows "
                          "comes without that driver.") % a.device)
        if out["installed_driver"]:
            words.append("One is installed here, so you can add the printer now.")
    if a.note:
        words.append(a.note)
    out["text"] = " ".join(words)
    return out
