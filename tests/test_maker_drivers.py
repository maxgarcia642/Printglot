"""The makers' own drivers and Printglot, given exactly the same dots.

These are the strictest checks there are without a printer.  Epson's driver, HP's
driver and Gutenprint's Datamax driver each get a page of known dots, Printglot gets
the same page, and the two jobs have to agree: every setup command, and every dot.

Needs CUPS (cups-filters, cups-ppdc) and printer-driver-escpr, printer-driver-hpcups
and printer-driver-gutenprint.  Each part is skipped where its driver is missing.
"""
import functools
import os
import re
import shutil
import struct
import subprocess

import numpy as np
import pytest
from PIL import Image

import decoders as D
import mode10
from printglot import guide, langs
from printglot.config import Printer
from printglot.media import lookup
from printglot.page import LONG_EDGE, SHORT_EDGE, JobOptions, Page

FILTERS = "/usr/lib/cups/filter/"


# ---------------------------------------------------------------- Epson

EPSON = FILTERS + "epson-escpr"
epson = pytest.mark.skipif(not os.path.exists(EPSON), reason="printer-driver-escpr is not installed")


def epson_driver(pages, dpi, paper, ink="COLOR", quality="PLAIN_NORMAL", duplex="None", tray="Unknown"):
    """The job Epson's driver makes from these pixels, started the way its CUPS wrapper starts it."""
    height, width = pages[0].shape[:2]
    data = bytes((min(2, len(pages)),))
    for k, page in enumerate(pages):
        left = len(pages) - 1 - k
        data += bytes((left if left < 2 else 99,)) + (page[:, :, 0] if ink == "MONO" else page).tobytes()
    return subprocess.run([EPSON, "any", str(width), str(height), str(dpi), ink, paper, quality, duplex, tray,
                           "0", "0", "0"], input=data, check=True, capture_output=True, timeout=120).stdout


def busy_page(width, height, seed):
    """Noise, a color ramp, solid blocks of odd lengths, thin lines and white gaps: every way a row can pack."""
    rng = np.random.default_rng(seed)
    a = np.full((height, width, 3), 255, np.uint8)
    a[50:80, 90:width - 90] = rng.integers(0, 256, (30, width - 180, 3))
    a[100:110] = np.linspace(0, 255, width).astype(np.uint8)[None, :, None]
    for y in range(150, height - 300, 90):
        x, n = int(rng.integers(40, width // 2)), int(rng.integers(1, width // 2))
        a[y:y + int(rng.integers(1, 5)), x:x + n] = rng.integers(0, 256, 3)
    a[height - 280:height - 276, ::2] = 0
    a[height - 250:height - 200, width - 60:] = 9
    return a


def our_epson_job(pages, dpi, media, job, **options):
    lang = langs.get("escpr")
    printer = Printer("t", "t", "file:///tmp/x", "escpr", dpi=dpi, options=options)
    gray = job.color == "monochrome"
    sides = [Page(Image.fromarray(a[:, :, 0] if gray else a), dpi, dpi, lookup(media), k + 1, len(pages),
                  job.duplex and k % 2 == 1) for k, a in enumerate(pages)]
    return b"".join(lang.encode(iter(sides), job, printer))


PAPERS = [("na_letter_8.5x11in", "Letter"), ("iso_a4_210x297mm", "A4"), ("na_legal_8.5x14in", "Legal"),
          ("na_index-4x6_4x6in", "4X6FULL"), ("na_5x7_5x7in", "2L"), ("na_govt-letter_8x10in", "8x10"),
          ("iso_a5_148x210mm", "A5"), ("iso_a6_105x148mm", "A6"), ("jis_b5_182x257mm", "B5"),
          ("jpn_hagaki_100x148mm", "Postcard"), ("na_number-10_4.125x9.5in", "ENV10"),
          ("iso_dl_110x220mm", "EnvDL"), ("iso_c6_114x162mm", "ENVC6"), ("na_index-5x8_5x8in", "INDEX5"),
          ("na_invoice_5.5x8.5in", "HLT"), ("na_executive_7.25x10.5in", "EXE"), ("iso_a3_297x420mm", "A3"),
          ("na_ledger_11x17in", "USB"), ("jis_b4_257x364mm", "B4")]
BOTH, SHORT = dict(sides=LONG_EDGE), dict(sides=SHORT_EDGE)
JOBS = [("1-page", 1, {}, {}, {}), ("5-pages", 5, {}, {}, {}),
        ("two-sided", 4, BOTH, {}, dict(duplex="DuplexNoTumble")),
        ("two-sided-odd", 3, BOTH, {}, dict(duplex="DuplexNoTumble")),
        ("two-sided-short-edge", 3, SHORT, {}, dict(duplex="DuplexTumble")),
        ("gray", 3, dict(color="monochrome"), {}, dict(ink="MONO")),
        ("draft", 1, dict(quality=3), {}, dict(quality="PLAIN_DRAFT")),
        ("high", 1, dict(quality=5), {}, dict(quality="PLAIN_HIGH")),
        ("photo", 1, dict(media_type="photographic-glossy", quality=5), {}, dict(quality="PMPHOTO_HIGH")),
        ("matte", 1, dict(media_type="photographic-matte"), {}, dict(quality="PMMATT_NORMAL")),
        ("ultra-glossy", 1, {}, dict(media_kind=38), dict(quality="PLATINA_NORMAL")),
        ("rear-tray", 1, {}, dict(tray="rear"), dict(tray="RearPaperFeed")),
        ("tray-2", 1, {}, dict(tray=2), dict(tray="Lower")),
        ("manual", 1, {}, dict(tray="manual"), dict(tray="Rear"))]


def same_job(ours, theirs):
    (a, setup), (b, reference) = D.escpr(ours), D.escpr(theirs)
    assert setup == reference
    assert len(a) == len(b) and all((x == y).all() for x, y in zip(a, b))
    return a


@epson
@pytest.mark.parametrize("dpi", [360, 300])
@pytest.mark.parametrize("media,paper", PAPERS, ids=[p for _, p in PAPERS])
def test_escpr_matches_epsons_driver_on_every_paper(evidence, media, paper, dpi):
    m = lookup(media)
    page = busy_page(round(m.width_in * dpi), round(m.height_in * dpi), dpi)
    ours = our_epson_job([page], dpi, media, JobOptions())
    setup = dict(c for c in D.escpr(ours)[1] if isinstance(c, tuple))[b"jsetj"]
    top, left = (int.from_bytes(setup[k:k + 2], "big") for k in (8, 10))
    width, height = (int.from_bytes(setup[k:k + 4], "big") for k in (12, 16))
    inside = np.full((height, width, 3), 255, np.uint8)
    part = page[top:top + height, left:left + width]
    inside[:len(part)] = part
    (got,) = same_job(ours, epson_driver([inside], dpi, paper))
    assert (got == inside).all()
    evidence("escpr", "Epson's own driver (epson-inkjet-printer-escpr 1.7.17), given the same dots",
             "identical job commands and identical dots on 19 paper sizes at 300 and 360 dpi", True)


@epson
@pytest.mark.parametrize("name,count,job,options,theirs", JOBS, ids=[j[0] for j in JOBS])
def test_escpr_matches_epsons_driver_on_every_kind_of_job(evidence, name, count, job, options, theirs):
    pages = [busy_page(1440, 2160, k) for k in range(count)]            # 4 x 6 inches
    ours = our_epson_job(pages, 360, "na_index-4x6_4x6in", JobOptions(**job), **options)
    inside = [p[42:42 + 2076, 42:42 + 1356] for p in pages]
    same_job(ours, epson_driver(inside, 360, "4X6FULL", **theirs))
    evidence("escpr", "Epson's own driver, given the same dots",
             "identical two-sided, gray, draft, high, photo and tray jobs", True)


@epson
def test_escpr_copies_and_blank_sides(evidence):
    a, b, c, d = (busy_page(1440, 2160, k) for k in range(4))
    white = np.full_like(a, 255)
    cut = lambda pages: [p[42:42 + 2076, 42:42 + 1356] for p in pages]
    size = (360, "na_index-4x6_4x6in")
    same_job(our_epson_job([a, b, c, d], *size, JobOptions(copies=2, **BOTH)),
             epson_driver(cut([a, b, a, b, c, d, c, d]), 360, "4X6FULL", duplex="DuplexNoTumble"))
    same_job(our_epson_job([a, b], *size, JobOptions(copies=3)), epson_driver(cut([a] * 3 + [b] * 3), 360, "4X6FULL"))
    for pages in ([white, b], [a, white]):
        same_job(our_epson_job(pages, *size, JobOptions(**BOTH)),
                 epson_driver(cut(pages), 360, "4X6FULL", duplex="DuplexNoTumble"))
    evidence("escpr", "Epson's own driver, given the same dots", "copies repeat whole sheets; blank sides kept", True)


@epson
@pytest.mark.parametrize("dpi", [360, 300])
@pytest.mark.parametrize("media,paper", [("na_index-4x6_4x6in", "T4X6FULL"), ("na_5x7_5x7in", "T2L"),
                                         ("na_letter_8.5x11in", "TLetter"), ("iso_a4_210x297mm", "TA4"),
                                         ("iso_a3_297x420mm", "TA3")])
def test_escpr_borderless(media, paper, dpi):
    """Epson enlarges the picture in its own way, so compare the setup exactly and the picture closely."""
    m = lookup(media)
    page = np.full((round(m.height_in * dpi), round(m.width_in * dpi), 3), 255, np.uint8)
    page[:, :page.shape[1] // 2] = (200, 30, 30)
    page[len(page) // 3:len(page) // 2] = (0, 90, 200)
    (got,), setup = D.escpr(our_epson_job([page], dpi, media, JobOptions(), borderless="true"))
    (want,), reference = D.escpr(epson_driver([page], dpi, paper))
    assert setup == reference and got.shape == want.shape
    assert (np.abs(got.astype(int) - want).max(axis=2) > 8).mean() < 0.002


# ---------------------------------------------------------------- a CUPS driver on dots of our choice

@functools.lru_cache(None)
def page_header(ppd, options):
    """The raster page CUPS would hand this driver: (sync word, header, width, height, bytes a row, color space)."""
    args = ["cupsfilter", "-p", ppd, "-m", "application/vnd.cups-raster"]
    for o in options:
        args += ["-o", o]
    ras = subprocess.run(args + [os.path.join(os.path.dirname(__file__), "fixtures", "sample.pdf")], check=True,
                         capture_output=True, timeout=120).stdout
    order = {b"3SaR": "<", b"RaS3": ">"}[ras[:4]]
    head = ras[4:1800]
    return (ras[:4], head) + tuple(struct.unpack(order + "I", head[k:k + 4])[0] for k in (372, 376, 392, 400))


def cups_driver(filt, ppd, draw, count, *options):
    """Runs a CUPS driver on `count` pages of pixels made by draw(width, height, page number)."""
    sync, head, width, height, row, space = page_header(str(ppd), options)
    data = sync
    pages = [draw(width, height, k) for k in range(count)]
    for a in pages:
        if row == 4 * width:                         # RGB plus white: a white channel that changes nothing
            a = np.dstack([a, np.full((height, width), 255, np.uint8)])
        assert a.nbytes == row * height
        data += head + a.tobytes()
    out = subprocess.run([FILTERS + filt, "1", "test", "sample", "1", " ".join(options)], input=data, check=True,
                         capture_output=True, timeout=120, env=dict(os.environ, PPD=str(ppd))).stdout
    return out, pages


# ---------------------------------------------------------------- HP

HP_MODELS = "/usr/share/cups/drv/hpcups.drv"
hp = pytest.mark.skipif(not (os.path.exists(FILTERS + "hpcups") and os.path.exists(HP_MODELS) and shutil.which("ppdc")),
                        reason="printer-driver-hpcups is not installed")
# One model for each set of settings that HP's inkjets since about 2000 need.
FAMILIES = ["business_inkjet_1000", "deskjet_3520_series", "business_inkjet_2200", "deskjet_990c", "deskjet_1200_series",
            "deskjet_1010_series", "officejet_8010_series", "officejet_pro_8720", "officejet_pro_8000_a809",
            "officejet_pro_8610", "deskjet_2600_series", "deskjet_5640_series", "officejet_5740_series",
            "officejet_6800", "deskjet_5570_series", "officejet_6100", "deskjet_2510_series", "deskjet_460",
            "deskjet_2130_series", "deskjet_3700_series", "officejet_100_mobile_l411", "officejet_pro_3610",
            "officejet_6500_e710n-z", "officejet_7510_series", "photosmart_8700_series", "envy_4520_series",
            "envy_photo_7100_series", "psc_2350_series", "photosmart_c4200_series"]


@pytest.fixture(scope="session")
def hp_ppds(tmp_path_factory):
    folder = tmp_path_factory.mktemp("hp")
    subprocess.run(["ppdc", "-d", str(folder), HP_MODELS], check=True, capture_output=True, timeout=300)
    return folder


def hp_commands(job):
    """Every command after the job header, in order, without the pixels."""
    job = job[job.index(b"ENTER LANGUAGE=PCL3GUI") + 23:]
    out, at = [], 0
    while at < len(job):
        m = re.match(rb"\x1b([&*][a-z])(-?\d+)([A-Z])", job[at:at + 20])
        if not m:
            out.append(job[at:at + 1])
            at += 1
            continue
        at += m.end()
        body = b""
        if m.group(3) == b"W":
            body = job[at:at + int(m.group(2))]
            at += len(body)
        if m.group(1) + m.group(3) not in (b"*bW", b"*bY"):
            out.append(m.group(0) + body)
    return out


def bold_page(width, height, number):
    """Strong flat colors only, because HP's driver evens out neighbors that are nearly the same color."""
    a = np.full((height, width, 3), 255, np.uint8)
    a[100:160, 40:width - 300] = 0
    for k, color in enumerate(((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (0, 0, 0))):
        a[300 + 200 * k:380 + 200 * k, 60 + 97 * k:900 + 131 * k + 50 * number] = color
    a[1500:1502, ::2] = 0
    a[height - 90:height - 40, :40] = 0
    return a


def letter(ppd):
    """This model's name for a Letter page with edges."""
    text = ppd.read_text(errors="replace")
    for name in re.findall(r"^\*PageSize ([^/:]+)[^\n]*cupsInteger0 2/PageSize ?\[612 792\]", text, re.M):
        area = re.search(r"^\*ImageableArea %s(/[^:\n]*)?: *\"([^\"]*)\"" % re.escape(name), text, re.M)
        if area and float(area.group(2).split()[0]) > 0 and "Card" not in name:
            return name
    raise AssertionError("no Letter page")


def our_hp_job(model, inside, job):
    answer = guide.lookup("HP " + model.replace("_", " "))
    assert answer.languages[0] == "pcl3gui2", model
    p = Printer("t", "t", "file:///tmp/x", "pcl3gui2", dpi=600, color=answer.settings.get("color"),
                options=answer.settings["options"])
    lang = langs.get("pcl3gui2")
    left, top, _, _ = (int(round(v * 600 / 72 + 1e-6)) for v in lang._points(p))
    sides = []
    for k, a in enumerate(inside):
        sheet = np.full((6600, 5100, 3), 255, np.uint8)
        sheet[top:top + a.shape[0], left:left + a.shape[1]] = a
        sides.append(Page(Image.fromarray(sheet), 600, 600, lookup("letter"), k + 1, len(inside), job.duplex and k % 2 == 1))
    return b"".join(lang.encode(iter(sides), job, p))


def same_hp_job(ours, theirs):
    assert hp_commands(ours) == hp_commands(theirs)
    a, b = mode10.decode(ours), mode10.decode(theirs)
    assert len(a) == len(b)
    for x, y in zip(a, b):
        n = min(len(x), len(y))
        assert n and (x[:n] == y[:n]).all() and (x[n:] == mode10.WHITE).all() and (y[n:] == mode10.WHITE).all()


@hp
@pytest.mark.parametrize("model", FAMILIES)
def test_hp_inkjets_match_hps_driver(evidence, hp_ppds, model):
    ppd = hp_ppds / ("hp-%s.ppd" % model)
    theirs, inside = cups_driver("hpcups", ppd, bold_page, 1, "PageSize=" + letter(ppd), "OutputMode=Best", "MediaType=Plain")
    same_hp_job(our_hp_job(model, inside, JobOptions(quality=5)), theirs)
    evidence("pcl3gui2", "HP's own driver (hpcups 3.23.12), given the same dots",
             "identical commands and dots for %d models, one from each family" % len(FAMILIES), True)


@hp
@pytest.mark.parametrize("sides,theirs", [(LONG_EDGE, "DuplexNoTumble"), (SHORT_EDGE, "DuplexTumble")])
def test_hp_two_sided_jobs_match_hps_driver(evidence, hp_ppds, sides, theirs):
    """CUPS turns the back of a book-style sheet before HP's driver sees it, so turn it here too."""
    ppd = hp_ppds / "hp-officejet_pro_8610.ppd"
    turned = sides == LONG_EDGE
    draw = lambda w, h, k: bold_page(w, h, k)[::-1, ::-1] if turned and k % 2 else bold_page(w, h, k)
    job, inside = cups_driver("hpcups", ppd, draw, 2, "PageSize=" + letter(ppd), "OutputMode=Best", "MediaType=Plain",
                              "Duplex=" + theirs)
    upright = [a[::-1, ::-1] if turned and k % 2 else a for k, a in enumerate(inside)]
    same_hp_job(our_hp_job("officejet_pro_8610", upright, JobOptions(quality=5, sides=sides)), job)
    evidence("pcl3gui2", "HP's own driver (hpcups 3.23.12), given the same dots", "identical two-sided jobs", True)


def test_hp_two_sided_copies_repeat_whole_sheets():
    page = lambda color: Page(Image.new("RGB", (2550, 3300), color), 300, 300, lookup("letter"))
    lang, printer = langs.get("pcl3gui2"), Printer("t", "t", "file:///tmp/x", "pcl3gui2")
    front, back = page((255, 0, 0)), page((0, 255, 0))
    back.back = True
    colors = lambda job: [tuple(mode10.rgb(p)[100, 100]) if len(p) else "blank" for p in mode10.decode(job)]
    red, green = (254, 0, 0), (0, 254, 0)
    ours = colors(b"".join(lang.encode([front, back], JobOptions(copies=2, sides=LONG_EDGE), printer)))
    assert [tuple(int(v) & 254 for v in c) for c in ours] == [red, green, red, green]
    ours = colors(b"".join(lang.encode([front], JobOptions(copies=2, sides=LONG_EDGE), printer)))
    assert [c if c == "blank" else tuple(int(v) & 254 for v in c) for c in ours] == [red, "blank", red, "blank"]


# ---------------------------------------------------------------- Datamax

GUTENPRINT = "/usr/lib/cups/driver/gutenprint.5.3"
datamax = pytest.mark.skipif(not os.path.exists(GUTENPRINT), reason="printer-driver-gutenprint is not installed")


@datamax
def test_datamax_labels_match_gutenprint(evidence, tmp_path):
    ppd = tmp_path / "datamax.ppd"
    ppd.write_bytes(subprocess.run([GUTENPRINT, "cat", "gutenprint.5.3://datamax_oneil_E4204B/expert"], check=True,
                                   capture_output=True, timeout=60).stdout)
    rng = np.random.default_rng(4)

    def draw(width, height, number):
        ink = np.zeros((height, width), bool)
        ink[200:260, 50:700] = rng.random((60, 650)) < 0.3
        ink[30:60, 20:300 + 99 * number] = ink[900:905] = ink[1000:1100, 5:9] = ink[1005:1100:2, ::3] = True
        return np.where(ink, 0, 255).astype(np.uint8)
    theirs, drawn = cups_driver("rastertogutenprint.5.3", ppd, draw, 2, "PageSize=d-o400x600", "StpLabelSeparator=GAP",
                                "StpDarkness=12")
    labels, commands = D.dpl(theirs)
    for (dots, copies), a in zip(labels, drawn):
        assert copies == 1 and (dots == (a == 0)).all()
    evidence("dpl", "Gutenprint's Datamax driver, read by the same decoder", "every dot of both labels", second_driver=True)
    pages = [Page(Image.fromarray(a).convert("1"), 203, 203, lookup("4x6"), k + 1, 2) for k, a in enumerate(drawn)]
    printer = Printer("t", "t", "file:///tmp/x", "dpl", options={"media_tracking": "gap", "darkness": 12})
    ours, own = D.dpl(b"".join(langs.get("dpl").encode(iter(pages), JobOptions(), printer)))
    assert len(ours) == 2 and all((x == y).all() for (x, _), (y, _) in zip(ours, labels))
    # The same commands, apart from the picture's name and where the label is left for tearing off.
    plain = lambda cs: sorted(re.sub(rb"cups\d+|page", b"*", c) for c in cs if not c.startswith(b"Kf"))
    assert plain(own) == plain(commands)
    evidence("dpl", "Gutenprint's Datamax driver, given the same dots", "identical commands and dots", True)
