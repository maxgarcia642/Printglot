"""The brand and model guide, and what a printer's introduction of itself leads to."""
import importlib.util
import os
import re
import shutil

import pytest

from printglot import guide, langs
from printglot.config import Printer
from printglot.deviceid import COMMAND_MAP, HOST_BASED, best_language, parse
from printglot.discovery import recognize
from printglot.ipp.client import choose_language
from printglot.langs import external
from printglot.pipeline import content_type

# Brand and model, and the first language the guide should name.  An empty string means: borrow a driver.
MODELS = """
HP DeskJet 500|pcl3
HP DeskJet 840C|pcl3
HP DeskJet 1000 J110 series|pcl3gui2
HP DeskJet 2130|pcl3gui2
HP DeskJet Plus 4155|pcl3gui2
HP OfficeJet 5740 series|pcl3gui2
HP OfficeJet Pro 8610|pcl3gui2
HP ENVY 4520|pcl3gui2
HP Smart Tank 7301|pcl3gui2
HP PSC 1350|
HP LaserJet 4|pcl5
HP LaserJet III|pcl5
HP LaserJet 4000|pclxl
HP LaserJet Pro M404dn|pclxl
HP Color LaserJet CP2025|pclxl
HP LaserJet 1020|zjs
HP LaserJet Pro P1102w|zjs
HP LaserJet P1006|xqx
HP LaserJet Professional P1108|
HP Color LaserJet 2600n|zjs
HP Color LaserJet 1500L|oakt
HP DesignJet 500|hprtl
HP 7475A|hpgl
Epson Stylus Color 740|escp2
Epson Stylus Photo R300|escp2
Epson Stylus Photo R340|escpr
Epson Stylus CX8400|escpr
Epson ET-2850|escpr
Epson L3250|escpr
Epson WorkForce WF-7720|escpr
Epson Expression Home XP-4200|escpr
Epson WP-4530|escpr
Epson LQ-590II|escp24
Epson FX-890II|escp9
Epson LX-350|escp9
Epson TM-T88VI|escpos
Epson AL-M2000|postscript
Epson LP-S3500|
Brother HL-1240|pcl5
Brother HL-5250DN|pclxl
Brother HL-L2300D|
Brother MFC-J995DW|
Brother QL-820NWB|brother_ql
Brother PT-P750W|ptouch
Canon PIXMA MG3620|
Canon imageRUNNER 2270|pclxl
Canon LBP-2900|
Canon SELPHY CP1300|
Canon BJ-10e|proprinter
Samsung ML-2010|
Samsung ML-3471ND|pclxl
Samsung Xpress M2070FW|
Samsung CLP-315|qpdl
Samsung CLX-3185FN|qpdl
Samsung CLP-620ND|pclxl
Xerox Phaser 8560|postscript
Xerox VersaLink C405|pclxl
Xerox Phaser 3117|
Xerox Phaser 6110|qpdl
Xerox Phaser 6121MFP|lavaflow
Xerox Phaser 3040|hbpl
Xerox Phaser 6000|
Lexmark MS431dn|pclxl
Lexmark E320|pcl5
Lexmark Z53|
Lexmark C500n|slx
Lexmark Forms Printer 2590|proprinter
Kyocera FS-1920|pcl5
Kyocera TASKalfa 250ci|pcl5
Kyocera FS-1041|
Ricoh Aficio MP C3000|pclxl
Savin 8045|pclxl
Lanier LD345|pclxl
NRG DSm735|pclxl
Gestetner MP C4500|pclxl
Infotec IS 2325|pclxl
Sharp AR-M355N|pclxl
Toshiba e-STUDIO 453|pclxl
Konica Minolta bizhub C250|postscript
Konica Minolta magicolor 2430 DL|zjs
Konica Minolta magicolor 1690MF|lavaflow
Kyocera KM-1635|oakt
Minolta PagePro 1250W|
OKI Microline 320 Turbo|proprinter
OKI C3200|hiperc
OKI C3100|hiperc
OKI C310dn|hiperc
OKI C110|lavaflow
OKI B410dn|pclxl
Panasonic KX-P1124|escp24
Panasonic KX-P1150|escp9
Panasonic KX-P4410|pcl5
NEC Pinwriter P7|escp24
IBM Proprinter XL|proprinter
IBM 4019|pcl5
Apple LaserWriter IINTX|postscript
Apple StyleWriter 2400|
Star NX-1001|escp9
Star LC24-200|escp24
Star TSP143IIIU|starprnt
Citizen CT-S310II|escpos
Citizen CL-S521|zpl
Zebra ZD420|zpl
Zebra ZP 450|zpl
Zebra LP 2844|epl2
Zebra QLn320|zpl
TSC TTP-244 Pro|tspl
Rollo X1038|tspl
SATO CL4NX|sbpl
Datamax E-4204B|dpl
Honeywell PC42t|zpl
Argox CP-2140EX Pro|epl2
GoDEX EZ2250i|zpl
Bixolon XL5-40|zpl
Postek C168|epl2
iDPRT SP410|tspl
Munbyn ITPP941|tspl
Polono PL60|tspl
Arkscan 2054N|tspl
Xprinter XP-420B|tspl
Xprinter XP-N160II|escpos
Dymo LabelWriter 450|dymo
Dymo LabelWriter 550|
Bixolon SRP-350III|escpos
Tektronix Phaser 850DP|postscript
Oce VarioPrint 2050|pclxl
Kodak ESP 5250|
Dell 3100cn|pclxl
Dell 1110|
Dell C1765nfw|hbpl
Dell C1660w|
Epson AcuLaser CX17|hbpl
Fujitsu DL3750+|escp24
Mitsubishi CP-D70DW|
Roland DXY-1100|hpgl
Diablo 630|text
Teletype Model 33|teletype
Index Everest-D|braille
"""
MODELS = [tuple(line.split("|")) for line in MODELS.strip().splitlines()]


@pytest.mark.parametrize("model,language", MODELS, ids=[m for m, _ in MODELS])
def test_well_known_models(model, language):
    a = guide.lookup(model)
    assert a, "not in the guide"
    assert (a.language or "") == language
    assert a.languages or a.driver


def test_nothing_is_said_about_unknown_names():
    for name in ("", "Mystery 3000", "printer", "192.168.1.20", "office"):
        assert guide.lookup(name) is None
        assert guide.find(name)["languages"] == [] and "manual" in guide.find(name)["text"]


def test_things_that_cannot_print_pages_say_so():
    for name in ("Prusa MK4", "Atari 1029", "Commodore 1526", "Cricut Maker", "Marklife P50", "Codonics Horizon", "Videojet 1580", "IER 400"):
        a = guide.lookup(name)
        assert a.languages == () and not a.driver and a.note


@pytest.mark.parametrize("model,language,settings", [
    ("Niimbot B21 Pro", "niimbot", {"model": "B21 PRO"}), ("NIIMBOT D110", "niimbot", {"model": "D110"}), ("GB03", "cat", {}),
    ("Cat printer MXW01", "cat", {"dialect": "22"}), ("GT08", "cat", {"head_dots": 1728}), ("Phomemo M110", "phomemo", {"kind": "m110"}),
    ("Phomemo D30", "phomemo", {"kind": "d30"}), ("PeriPage A6+", "peripage", {"head_dots": 576}), ("Paperang P2S", "paperang", {"head_dots": 576}),
    ("Fujifilm Instax Mini Link 3", "instax", {"film": "mini", "max_kb": 55}), ("instax Link WIDE", "instax", {"film": "wide"}),
    ("Boca Lemur", "fgl", {}), ("Practical Automation ITX 3000", "fgl", {}), ("Toshiba TEC B-EV4T", "tpcl", {}), ("TEC B-SX5T", "tpcl", {}),
    ("cab SQUIX 4", "jscript", {}), ("Intermec 3400E", "ipl", {}), ("Intermec PM43", "zpl", {}), ("Dymo LabelManager PnP", "dymo_lm", {}),
    ("Dymo LetraTag 200B", "letratag", {}), ("Apple ImageWriter II", "imagewriter", {}), ("Apple ImageWriter LQ", "imagewriter", {"mode": "lq"}),
    ("C. Itoh 8510", "imagewriter", {"mode": "citoh"}), ("Graphtec CE6000", "gpgl", {}), ("Silhouette Cameo 4", "gpgl", {}), ("Polaroid PoGo", "jpeg", {}),
    ("Commodore MPS-803", "commodore", {}), ("VIC-1525", "commodore", {"model": "801"}), ("Commodore MPS-1230", "escp9", {})])
def test_new_in_version_3(model, language, settings):
    a = guide.lookup(model)
    assert a and a.language == language and (a.settings.get("options") or {}) == settings


@pytest.mark.parametrize("model,device", [
    ("Canon BJC-4200", "bjc600"), ("Canon BJC-7000", "bjc800"), ("Samsung ML-1210", "gdi"), ("Brother HL-820", "hl7x0"), ("Oki Okipage 8w", "oki4w"),
    ("HP DesignJet 120", "cdnj500"), ("Lexmark 3200", "lxm3200"), ("Epson LP-8000C", "lp8000c"), ("Epson LP-S4500", "lps4500"),
    ("Tektronix 4696", "tek4696"), ("DEC LA75 Plus", "la75plus"), ("Alps MD-1300", "md1xMono"), ("Xerox 4045", "xes"), ("HP LaserJet P1108", ""),
    ("HP DesignJet 700", ""), ("Canon LBP-810", ""), ("HP LaserJet 4", "")])
def test_drivers_inside_ghostscript(model, device):
    from printglot.langs import external
    assert guide.lookup(model).device == device
    if device and external.ghostscript():
        assert device in external.ghostscript_devices()


def test_every_ghostscript_driver_in_the_guide_exists():
    from printglot.langs import external
    have = external.ghostscript_devices()
    if len(have) < 150:
        pytest.skip("needs a full Ghostscript")
    names = {d for rules in guide.GHOSTSCRIPT.values() for _, d in rules if "\\" not in d and not d.endswith(".upp")}
    assert names <= set(have) and set(guide.GHOSTSCRIPT) <= set(guide.BRANDS)


def test_a_driver_inside_ghostscript_is_used_by_itself(app, monkeypatch):
    """Without a Linux driver, as on Windows and macOS, Ghostscript's own one is chosen."""
    from printglot.errors import PrintglotError
    from printglot.langs import external
    if not external.ghostscript():
        pytest.skip("Ghostscript is not installed")
    monkeypatch.setattr(external, "driver_for", lambda model: None)
    assert "comes without that driver" in guide.find("Samsung ML-1210")["text"]
    r = guide.find("Canon BJC-4200")
    assert r["device"] == "bjc600" and "Ghostscript's bjc600 driver" in r["installed_driver"] and "Windows" in r["text"]
    monkeypatch.setattr("printglot.app.identify", lambda uri: {"make_model": "", "caps": {}, "options": {}, "why": "", "language": None})
    p = app.add("socket://127.0.0.1:9", model="Canon BJC-4200")
    assert (p.language, p.options) == ("ghostscript", {"device": "bjc600"})
    monkeypatch.setattr(external, "ghostscript", lambda: None)
    monkeypatch.setattr(external, "ghostscript_devices", lambda: [])
    with pytest.raises(PrintglotError, match="Ghostscript .free"):
        app.add("socket://127.0.0.1:9", model="Canon BJC-4300")
    with pytest.raises(PrintglotError, match="On Linux or a Mac, the easiest way is to install Ghostscript"):
        app.add("socket://127.0.0.1:9", model="Samsung ML-1210")


@pytest.mark.parametrize("uri,model,language", [
    ("obex://00:11:22:33:44:55", None, "jpeg"), ("mail://shop@print.epsonconnect.com?server=smtp.example.com:587&from=me@example.com", None, "pdf"),
    ("pickup://kitchen-7f3a", None, "png"), ("pickup://kitchen-7f3a", "Star mC-Print3", "png"), ("pickup://bar-51c0", "Epson TM-m30III", "epos"),
    ("obex://00:11:22:33:44:55", "Polaroid PoGo", "jpeg"), ("ble://D110-1234", "Niimbot D110", "niimbot"),
    ("ftp://127.0.0.1:9/", "HP LaserJet 4250", "pclxl"), ("bjnp://127.0.0.1", "Canon PIXMA iP100", None)])
def test_a_language_for_connections_that_cannot_be_asked(app, monkeypatch, uri, model, language):
    from printglot.errors import PrintglotError
    from printglot.langs import external
    if language:
        assert app.add(uri, model=model).language == language
    else:                                                 # the road is known, the format is private
        monkeypatch.setattr(external, "driver_for", lambda model: None)
        with pytest.raises(PrintglotError, match="private format"):
            app.add(uri, model=model)


def every_answer():
    for brand, rules in guide.RULES.items():
        for pattern, answer in rules:
            yield brand, pattern, answer
    for brand, answer in guide._KNOWN.items():
        yield brand, "", answer


def test_every_language_that_can_be_named_exists():
    """The first version could recognize an Epson inkjet and then name a language it did not have."""
    for _, language in COMMAND_MAP:
        assert language in langs.LANGUAGES
    for brand, pattern, answer in every_answer():
        assert re.compile(pattern) and set(answer.languages) <= set(langs.LANGUAGES), (brand, pattern)
        assert answer.languages or answer.driver or answer.note, (brand, pattern)
    offers = ["image/urf", "image/pwg-raster", "application/pclm", "application/pdf", "application/vnd.hp-pclxl",
              "application/postscript", "application/vnd.hp-pcl", "application/vnd.pcl", "image/jpeg"]
    for mime in offers:
        assert choose_language({"formats": [mime], "urf": ["W8"]})[0] in langs.LANGUAGES


def test_every_brand_answers_and_every_setting_is_valid():
    assert set(guide.RULES) <= set(guide.BRANDS) and set(guide._KNOWN) <= set(guide.BRANDS)
    for brand, _, answer in every_answer():
        s = answer.settings
        if answer.languages:
            Printer("t", "t", "file:///tmp/x", answer.languages[0], dpi=s.get("dpi"), color=s.get("color"),
                    options=dict(s.get("options") or {})).check()
            known = langs.get(answer.languages[0]).options
            assert set(s.get("options") or {}) <= set(known), brand


@pytest.mark.parametrize("device_id,language,settings", [
    ("MFG:HP;MDL:officejet 5740 series;CMD:PCL3GUI,PCL3,PJL,URF,JPEG;CLS:PRINTER;", "pcl3gui2", {"feed_offset": 140, "detailed_paper": True}),
    ("MFG:HP;MDL:Deskjet 990C;CMD:MLC,PCL,PML,DESKJET;", "pcl3gui2", {"edges": "18,9,18,36"}),
    ("MFG:HP;MDL:DeskJet 840C;CMD:MLC,PCL,PML;", "pcl3", {}),
    ("MFG:HP;MDL:LaserJet 4000;CMD:MLC,PCL,PJL;", "pcl5", {}),
    ("MFG:HP;MDL:deskjet 5650;CMD:MLC,PCL3GUI,PJL;", "pcl3gui2", {"feed_offset": 70, "edges": "9"}),
    ("MFG:EPSON;CMD:ESCPL2,BDC,D4,D4PX,ESCPR1;MDL:WF-3520 Series;CLS:PRINTER;", "escpr", {}),
    ("MFG:EPSON;CMD:ESCPL2,BDC,D4,D4PX;MDL:Stylus C84;CLS:PRINTER;", "escp2", {}),
    ("MFG:Hewlett-Packard;MDL:HP LaserJet 1020;CMD:ACL;CLS:PRINTER;", "zjs", {"model": "1020"}),
    ("MFG:Hewlett-Packard;MDL:HP LaserJet Professional P1102w;CMD:ZJS,PJL,ACL,HTTP;CLS:PRINTER;FWVER:20091029;", "zjs", {"model": "p1102"}),
    ("MFG:Hewlett-Packard;MDL:HP LaserJet P1006;CMD:ACL;CLS:PRINTER;", "xqx", {}),
    ("MFG:Hewlett-Packard;MDL:HP LaserJet Professional P1108;CMD:ZJS,PJL,ACL;CLS:PRINTER;", None, {}),
    ("MFG:Samsung;MDL:CLP-310 Series;CMD:SPLC,FWV,PIC,EXT;CLS:PRINTER;", "qpdl", {"model": "310"}),
    ("MFG:Dell;MDL:Color Laser Printer 3010cn;CMD:DPL;CLS:PRINTER;", None, {}),
    ("MFG:Datamax;MDL:E-4204B;CMD:DPL;CLS:PRINTER;", "dpl", {}),
    ("MFG:Brother;MDL:HL-5250DN series;CMD:PJL,PCL,PCLXL,POSTSCRIPT;CLS:PRINTER;", "pclxl", {}),
    ("MFG:SomebodyNew;MDL:LP-1;CMD:TSPL;", "tspl", {}),
    ("MFG:EPSON;MDL:LX-350;", "escp9", {})])
def test_what_a_printer_says_comes_first(device_id, language, settings):
    got = recognize(parse(device_id))
    assert got["language"] == language and got["why"]
    options = got["settings"].get("options") or {}
    assert all(options.get(k) == v for k, v in settings.items())


def test_300_dpi_epsons():
    got = recognize(parse("MFG:EPSON;CMD:ESCPL2,ESCPR1;MDL:WP-4530 Series;"))
    assert got["language"] == "escpr" and got["settings"]["dpi"] == 300


# Brother's small lasers look alike, but not all take PCL.  What they say about themselves, as collected by brlaser (github.com/Owl-Maintain/brlaser).
OWN_FORMAT = """DCP-1510 DCP-1600 DCP-1610W DCP-7030 DCP-7040 DCP-7055 DCP-7055W DCP-7060D DCP-7065DN DCP-7080 DCP-7080D DCP-L2500D DCP-L2510D
    DCP-L2520D DCP-L2520DW DCP-L2530DW DCP-L2537DW DCP-L2540DW FAX-2820 FAX-2840 HL-1110 HL-1200 HL-1210W HL-2130 HL-2220 HL-2230 HL-2240 HL-2240D
    HL-2260 HL-2260D HL-L1232W HL-L2300D HL-L2305 HL-L2310D HL-L2320D HL-L2325DW HL-L2335D HL-L2340D HL-L2350DW HL-L2390DW HL-L2400D HL-L2400DW
    HL-L2400DWE HL-L2402D HL-L2405W HL-L2440DW MFC-1810 MFC-1910W MFC-7240 MFC-7320 MFC-7340 MFC-7360N MFC-7365DN MFC-7420 MFC-7440N MFC-7460DN
    MFC-L2685DW MFC-L2690DW MFC-L2700DN MFC-L2700DW MFC-L2710DN MFC-L2710DW MFC-L2800DW""".split()
TAKE_PCL = """DCP-7070DW DCP-8065DN DCP-B7500D DCP-L2550DW DCP-L2560DW HL-2250DN HL-2270DW HL-2280DW HL-5030 HL-5040 HL-5140 HL-5250DN HL-5350DN
    HL-5370DW HL-5450DN HL-L2360D HL-L2370DN HL-L2375DW HL-L2380DW HL-L2460DW HL-L2480DW HL-L5000D MFC-7860DW MFC-8440 MFC-8710DW MFC-8860DN
    MFC-9160 MFC-L2740DW MFC-L2750DW MFC-L5800DW""".split()


def test_which_brother_lasers_take_pcl(evidence):
    assert [m for m in OWN_FORMAT if guide.lookup("Brother " + m).languages or guide.lookup("Brother " + m).driver != "brlaser"] == []
    assert [m for m in TAKE_PCL if guide.lookup("Brother " + m).language not in ("pcl5", "pclxl")] == []
    # These too say that they only take the private format.  OpenPrinting's database has reports of people who print on them with PCL 5e.
    assert all((guide.lookup("Brother " + m).language, guide.lookup("Brother " + m).driver) == ("pcl5", "brlaser") for m in ("HL-2030", "HL-2140", "DCP-7010"))
    evidence("guide", "the names that %d Brother lasers send about themselves, collected by brlaser" % len(OWN_FORMAT + TAKE_PCL),
             "the right answer to whether they take PCL", True)


def test_private_formats_name_the_driver():
    got = recognize(parse("MFG:Hewlett-Packard;MDL:HP LaserJet Professional M1132 MFP;CMD:ACL;"))
    assert "foo2zjs" in got["driver"]
    for token in HOST_BASED:
        assert best_language({"CMD": token, "MFG": "Dell"})[0] is None


def test_guide_against_the_openprinting_database(evidence):
    """Needs FOOMATIC_DB=a checkout of github.com/OpenPrinting/foomatic-db.  The database is not part of Printglot."""
    where = os.environ.get("FOOMATIC_DB")
    if not where:
        pytest.skip("set FOOMATIC_DB")
    path = os.path.join(os.path.dirname(__file__), "..", "scripts", "make_brands.py")
    spec = importlib.util.spec_from_file_location("make_brands", path)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    m = tool.measure(where)
    assert m["models"] > 6000 and m["right"] / m["judged"] > 0.98 and m["own"] / m["models"] > 0.9
    evidence("guide", "the OpenPrinting database", "%d of %d models: the right language, or rightly none (%.1f%%)" % (
        m["right"], m["judged"], 100 * m["right"] / m["judged"]), True)


@pytest.mark.parametrize("model", ["Samsung ML-2010", "HP LaserJet Professional P1108", "Brother HL-L2300D series", "Canon PIXMA MG2520",
                                   "Xerox Phaser 3117", "HP Color LaserJet 3500", "Mitsubishi CP-D70DW", "Lexmark Z53", "Dell 1110"])
def test_an_installed_driver_is_borrowed_by_itself(app, evidence, model):
    if not external.available() or not external.driver_for(model):
        pytest.skip("no driver for it is installed")
    p = app.add("file:///tmp/", model, model=model)               # a folder cannot say what it is
    assert p.language == "pdf"                                    # so its own language stays
    p = app.add(SILENT, model + " 2", model=model)
    assert p.language == "ppd" and p.options["driver"] == external.driver_for(model)[0]


RASTER = '*cupsFilter: "application/vnd.cups-raster 0 %s"\n'
RIP = '*cupsFilter: "application/vnd.cups-postscript 0 foomatic-rip"\n*FoomaticRIPCommandLine: "%s"\n*End\n'
LISTED = {                                             # a driver as CUPS lists it: its description, and the lines that say what it starts
    "foomatic:0/HL-2140-hpijs.ppd": ("Brother HL-2140 Foomatic/hpijs-pcl5e (recommended)", RIP % "gs -q -sDEVICE=ijs -sIjsServer=hpijs%A%B -dIjsUse&&\nOutputFD%Z -"),
    "drv:///brlaser.drv/br2140.ppd": ("Brother HL-2140 series, using brlaser v6", RASTER % "rastertobrlaser"),
    "foomatic:0/ML-2010-gdi.ppd": ("Samsung ML-2010 Foomatic/gdi", RIP % "gs -q -sDEVICE=gdi%A%Z -sOutputFile=-%C - | perl -p -e &apos;%E; x | y&apos;"),
    "samsung/ml2010.ppd": ("Samsung ML-2010, 2.0.0", RASTER % "rastertoqpdl"),
    "drv:///hpcups.drv/hp-laserjet_1020.ppd": ("HP LaserJet 1020, hpcups 3.23.12, requires proprietary plugin", RASTER % "hpcups"),
    "foo2zjs:0/HP-LaserJet_1020.ppd": ("HP LaserJet 1020 Foomatic/foo2zjs-z1 (recommended)", RIP % "foo2zjs-wrapper %A"),
    "lsb/usr/dell1110.ppd": ("Dell 1110", "*LanguageLevel: \"3\"\n")}


@pytest.mark.parametrize("model,missing,driver", [
    ("Brother HL-2140", "", "drv:///brlaser.drv/br2140.ppd"), ("Brother HL-2140", "hpijs", "drv:///brlaser.drv/br2140.ppd"),
    ("Brother HL-2140", "rastertobrlaser", "foomatic:0/HL-2140-hpijs.ppd"), ("Brother HL-2140", "rastertobrlaser hpijs", None),
    ("Samsung ML-2010", "", "samsung/ml2010.ppd"), ("Samsung ML-2010", "rastertoqpdl", "foomatic:0/ML-2010-gdi.ppd"),
    ("Samsung ML-2010", "rastertoqpdl gdi", None), ("Samsung ML-2010", "foomatic-rip", "samsung/ml2010.ppd"),
    ("HP LaserJet 1020", "", "foo2zjs:0/HP-LaserJet_1020.ppd"), ("HP LaserJet 1020", "foo2zjs-wrapper", "drv:///hpcups.drv/hp-laserjet_1020.ppd"),
    ("Dell 1110", "rastertoqpdl gdi", "lsb/usr/dell1110.ppd"), ("Dell 1100", "", None)])
def test_the_best_driver_that_can_run(monkeypatch, model, missing, driver):
    """Linux lists thousands of drivers whose programs are not there, and recommends some that do not suit the printer."""
    def description(name, folder):
        path = os.path.join(folder, "driver.ppd")
        with open(path, "w", encoding="ascii") as f:
            f.write('*PPD-Adobe: "4.3"\n' + LISTED[name][1])
        return path
    gone = missing.split()
    monkeypatch.setattr(external, "available", lambda: True)
    monkeypatch.setattr(external, "installed_drivers", lambda: [(name, title) for name, (title, _) in LISTED.items()])
    monkeypatch.setattr(external.ClassicDriver, "_ppd", staticmethod(description))
    monkeypatch.setattr(external, "_started", {})
    monkeypatch.setattr(external, "_all_devices", lambda: [d for d in ("bit", "gdi", "ijs") if d not in gone])
    monkeypatch.setattr(external.shutil, "which", lambda program, path=None: None if os.path.basename(program) in gone else program)
    assert (external.driver_for(model) or (None,))[0] == driver


def test_what_a_driver_description_starts():
    line = ("if [ %C = color ]; then opt=&quot;%D %E; rm&quot;; else exec /opt/x/first -a; fi; RES=600 (printf &apos;a|b&apos;; second -r${dpi}x600)&&\n"
            " | third%B - &amp;&amp; cat 1&gt;/dev/null")
    filters, programs, devices = external.needs('*cupsFilter2: "application/pdf application/vnd.x 0 rastertox"\n*cupsFilter: "text/plain 0 -"\n' + RIP % line)
    assert filters == ["rastertox", "foomatic-rip"] and not devices
    assert programs == ["/opt/x/first", "second", "third", "cat"]


def test_a_borrowed_driver_says_what_went_wrong():
    log = b"DEBUG: x\nERROR: old\nERROR: /usr/lib/cups/filter/foomatic-rip (PID 12) could not make image/pwg-raster.\nINFO: done\n"
    assert external._reason(log) == " (foomatic-rip (PID 12) could not make image/pwg-raster)"
    assert external._reason(b"DEBUG: nothing\n") == ""


# A connection that cannot say what hangs on it
SILENT = "parallel://LPT1" if os.name == "nt" else "parallel:///dev/null"


@pytest.fixture
def app(tmp_path):
    from printglot.app import App
    a = App(str(tmp_path / "home"), 0, announce=False)
    yield a


USB = {"HL-L2300D": "MFG:Brother;CMD:PJL,HBP;MDL:HL-L2300D series;CLS:PRINTER;",
       "HL-2140": "MFG:Brother;CMD:PJL,HBP;MDL:HL-2140 series;CLS:PRINTER;",
       "HL-L2350DW": "MFG:Brother;CMD:PJL,HBP,URF;MDL:HL-L2350DW series;CLS:PRINTER;URF:W8,CP1,IS4-1,MT1-3-4-5-8,OB10,PQ4,RS300-600,V1.4,DM1;",
       "ET-2850": "MFG:EPSON;CMD:ESCPL2,BDC,D4,D4PX,ESCPR7,END4,GENEP,URF;MDL:ET-2850 Series;CLS:PRINTER;",
       "2130": "MFG:HP;MDL:DeskJet 2130 series;CMD:PCL3GUI,PJL,Automatic,DW-PCL,DESKJET,DYN;CLS:PRINTER;",
       "5740": "MFG:HP;MDL:OfficeJet 5740 series;CMD:PCL3GUI,PJL,Automatic,JPEG,PCLM,URF,DESKJET,DYN;CLS:PRINTER;",
       "MG3600": "MFG:Canon;CMD:BJL,BJRaster3,BSCCe,NCCe,IVEC;MDL:MG3600 series;CLS:PRINTER;"}


@pytest.mark.parametrize("brlaser", [True, False], ids=["brlaser", "no brlaser"])
def test_printers_on_a_cable_are_recognized_and_can_be_added(app, monkeypatch, brlaser):
    from printglot import discovery
    from printglot.deviceid import parse as read
    monkeypatch.setattr(discovery, "usb_printers", lambda: [{"id": read(i), "uri": "usb://x/" + k} for k, i in USB.items()])
    monkeypatch.setattr(discovery, "system_queues", lambda: [])

    class Cable:
        scheme = "usb"

        def __init__(self, uri):
            self.device_id = lambda: read(USB[uri.rsplit("/", 1)[1]])
    monkeypatch.setattr(discovery, "open_transport", Cable)
    monkeypatch.setattr(external, "driver_for", lambda model: ("brlaser.ppd", model + ", using brlaser v6") if brlaser and "Brother" in model else None)
    found = {e["uri"][8:]: e for e in discovery.discover(0.1) if e["source"] == "USB"}
    # The HL-2140 says it only takes Brother's own format, but it prints PCL 5 too, so it needs no driver.  One made for it is still surer.
    assert [found[k]["language"] for k in USB] == [None, None if brlaser else "pcl5", None if brlaser else "urf", "escpr", "pcl3gui2", "pcl3gui2", None]
    assert found["HL-L2300D"]["driver_needed"] and found["MG3600"]["driver_needed"] and found["HL-2140"]["driver_needed"] == brlaser
    assert app.add("usb://x/ET-2850").language == "escpr"
    p = app.add("usb://x/5740")
    assert p.language == "pcl3gui2" and p.options["feed_offset"] == 140 and p.make_model.startswith("HP OfficeJet 5740")
    if brlaser:
        for name in ("HL-L2300D", "HL-2140", "HL-L2350DW"):
            assert "brlaser" in found[name]["installed_driver"]
            p = app.add("usb://x/" + name)
            assert p.language == "ppd" and "brlaser" in p.options["driver"]
    else:
        from printglot.errors import PrintglotError
        with pytest.raises(PrintglotError, match="private format"):
            app.add("usb://x/HL-L2300D")
        assert app.add("usb://x/HL-2140").language == "pcl5" and app.add("usb://x/HL-L2350DW").language == "urf"


@pytest.mark.parametrize("formats,model,language", [
    (["application/octet-stream"], "HP LaserJet 4200", "pclxl"), (["application/octet-stream"], "KONICA MINOLTA bizhub C250", "postscript"),
    (["application/octet-stream", "image/jpeg", "application/vnd.epson.escpr"], "EPSON SX420W Series", "escpr"),
    (["application/octet-stream", "application/vnd.zebra-zpl"], "Zebra ZD621", "zpl"),
    (["application/octet-stream"], "HP LaserJet P1102w", "zjs"), (["application/octet-stream"], "HP LaserJet P1108", None),
    (["application/octet-stream"], "Front desk", None)])
def test_ipp_printers_with_no_standard_format(monkeypatch, formats, model, language):
    from printglot import discovery
    caps = {"formats": formats, "urf": [], "make_model": model, "sides": ["one-sided"], "location": "", "device_id": {}}

    class Client:
        seen_pin, http = None, 11

        def __init__(self, uri):
            self.attributes = lambda: {}
    monkeypatch.setattr(discovery, "IppClient", Client)
    monkeypatch.setattr(discovery, "capabilities", lambda attributes: dict(caps))
    got = discovery.identify("ipp://192.0.2.7/ipp/print")
    assert got["language"] == language and bool(got.get("driver_needed")) == ("P1108" in model)
    if language:                                                  # and the job is labeled with a name the printer knows
        assert content_type(Printer("t", "t", "ipp://192.0.2.7/ipp/print", language, caps=got["caps"])) in formats


@pytest.mark.parametrize("service,txt,language", [
    ("_pdl-datastream._tcp", {"ty": "Zebra ZD420", "note": ""}, "zpl"), ("_printer._tcp", {"ty": "Kyocera FS-1920", "rp": "lp"}, "pcl5"),
    ("_pdl-datastream._tcp", {"ty": "HP LaserJet 1020"}, "zjs"), ("_pdl-datastream._tcp", {"ty": "HP LaserJet P1108"}, None),
    ("_printer._tcp", {"ty": "Front desk"}, None),
    ("_pdl-datastream._tcp", {"ty": "Brother HL-5250DN series", "pdl": "application/postscript"}, "postscript")])
def test_announcements_without_a_language_are_filled_in(service, txt, language):
    from printglot.discovery import _from_bonjour
    from printglot.mdns import Found
    e = _from_bonjour(Found(instance="x", type=service, host="p.local.", port=9100, addresses=["192.0.2.9"], txt=txt))
    assert e["language"] == language and bool(e.get("driver_needed")) == ("P1108" in txt["ty"])


def test_a_named_model_fills_in_for_a_silent_printer(app):
    p = app.add(SILENT, "Old one", model="Epson LX-350")
    assert p.language == "escp9" and p.make_model == "Epson LX-350"
    p = app.add(SILENT, "Inkjet", model="HP DeskJet 2130")
    assert p.language == "pcl3gui2" and p.options["feed_offset"] == 117
    p = app.add(SILENT, "Mine", language="pcl5", model="HP DeskJet 2130")
    assert p.language == "pcl5" and not p.options                 # the person's own choice, without the other language's settings


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_control_page_script_is_valid():
    import subprocess
    subprocess.run(["node", "--check", os.path.join(os.path.dirname(__file__), "..", "src", "printglot", "web", "app.js")], check=True)
