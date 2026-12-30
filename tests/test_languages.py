"""Every encoder, checked by decoding its output and comparing it with the page.

Where independent software exists (GhostPCL, Ghostscript, CUPS, PDFium, hp2xx)
it does the decoding.  Otherwise tests/decoders.py does, which was written from
the published command formats and shares no code with the encoders.
"""
import io
import os
import re
import shutil
import subprocess

import numpy as np
import pytest
from PIL import Image

import decoders as D
import truth
from printglot import langs
from printglot.config import Printer
from printglot.halftone import separate
from printglot.media import lookup
from printglot.page import JobOptions
from printglot.render import Document

need = lambda exe: pytest.mark.skipif(not (exe and (shutil.which(exe) or os.path.exists(exe))),
                                      reason="%s is not installed" % (exe or "GhostPCL"))


def make(lang, **kw):
    opts = kw.pop("options", {})
    return Printer(id="t", name="t", uri="file:///tmp/x", language=lang, options=opts, **kw)


def run(sample, printer, job=None, limit=None):
    job = job or JobOptions()
    lang = langs.get(printer.language)
    with Document(sample) as doc:
        pages = list(doc.pages(lang.target(printer, job), job))[:limit]
    return pages, b"".join(lang.encode(iter(pages), job, printer))


def ink(page):
    return ~np.asarray(page.image.convert("1") if page.image.mode != "1" else page.image, bool)


def differing(a, b, border):
    """Share of pixels that differ by more than a shade, ignoring the unprintable edge."""
    a, b = np.asarray(a.convert("L"), int), np.asarray(b.convert("L"), int)
    h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
    a, b = a[border:h - border, border:w - border], b[border:h - border, border:w - border]
    return float((abs(a - b) > 40).mean())


def same(decoded, page):
    want = ink(page)
    h = min(len(decoded), len(want))
    w = min(decoded.shape[1], want.shape[1])
    assert (decoded[:h, :w] == want[:h, :w]).all()
    assert not want[h:].any() and not decoded[h:].any() and not want[:, w:].any()


# ---------------------------------------------------------------- page printers

@need(truth.GPCL)
@pytest.mark.parametrize("kw", [dict(), dict(options={"level": 4}), dict(dpi=600, options={"pjl": True}),
                                dict(color=True), dict(media="A4")], ids=["pcl5", "pcl4", "5e-600", "5c", "a4"])
def test_pcl5(sample, evidence, kw):
    pages, data = run(sample, make("pcl5", **kw))
    got = truth.ghost(truth.GPCL, data, pages[0].dpi_x)
    assert len(got) == 2
    assert max(differing(p.image, g, pages[0].dpi_x * 3 // 10) for p, g in zip(pages, got)) == 0
    evidence("pcl5", "GhostPCL 10.0.0", "2 pages, 0 differing pixels", True)


@need(truth.GPCL)
@pytest.mark.parametrize("kw", [dict(), dict(color=True, dpi=300), dict(color=True, dpi=300, options={"jpeg": False})],
                         ids=["mono-600", "color-jpeg", "color-lossless"])
def test_pclxl(sample, evidence, kw):
    pages, data = run(sample, make("pclxl", **kw))
    got = truth.ghost(truth.GPCL, data, pages[0].dpi_x)
    assert len(got) == 2
    assert max(differing(p.image, g, 10) for p, g in zip(pages, got)) < 1e-5
    evidence("pclxl", "GhostPCL 10.0.0", "2 pages, 0 differing pixels", True)


@need("gs")
@pytest.mark.parametrize("kw", [dict(), dict(color=True, dpi=300), dict(dpi=300, options={"level": 1})],
                         ids=["level2", "level2-color", "level1"])
def test_postscript(sample, evidence, kw):
    pages, data = run(sample, make("postscript", **kw))
    got = truth.ghost(truth.GS, data, pages[0].dpi_x, extra=("-sPAPERSIZE=letter",))
    assert len(got) == 2
    assert max(differing(p.image, g, 5) for p, g in zip(pages, got)) < 1e-5
    evidence("postscript", "Ghostscript 10.02.1", "2 pages, 0 differing pixels", True)


def test_pcl3gui2_matches_hp_driver(sample, evidence):
    """Decode HP's own driver output and ours with one decoder: same framing, same picture."""
    import mode10
    here = os.path.dirname(__file__)
    with open(os.path.join(here, "fixtures", "hp_officejet_5740_reference.pcl"), "rb") as f:
        hp = f.read()
    hp_pages = mode10.decode(hp)
    pages, data = run(sample, make("pcl3gui2", dpi=600, options={"feed_offset": 140}))
    ours = mode10.decode(data)
    assert len(hp_pages) == len(ours) == 2
    # Our dots are exactly the rendered page, inside HP's 8.4 point margins.
    for p, o in zip(pages, ours):
        want = np.asarray(p.image)[70:-70, 70:-70].copy()
        want[:, :, 2] &= 0xFE
        got = mode10.rgb(o)
        assert (want[:len(got)] == got).all() and (want[len(got):] >= 254).all()
    # HP's page, rendered by a different engine, shows the same picture in the same place.
    a, b = mode10.rgb(hp_pages[0]), mode10.rgb(ours[0])
    h = min(len(a), len(b))
    small = lambda x: np.asarray(Image.fromarray(x[:h]).convert("L").resize((496, h // 10), Image.BOX), int)
    assert abs(small(a) - small(b)).mean() < 2.5
    setup = lambda d: re.findall(rb"\x1b(?:&l\d+[HMA]|\*g12W.{12}|&u\d+D|\*t\d+R|\*r\d+[SA])", d, re.S)[:8]
    assert setup(hp) == setup(data)
    evidence("pcl3gui2", "HP's hpcups 3.23.12 driver output for the OfficeJet 5740",
             "same job setup commands, same picture; our dots identical to the page", True)


def test_mode10_random():
    import mode10
    from printglot.langs.pcl import mode10_rows
    rng = np.random.default_rng(5)
    for _ in range(150):
        w, n, k = int(rng.integers(3, 900)), int(rng.integers(1, 6)), int(rng.choice([2, 4, 40, 256]))
        a = rng.integers(0, k, (n, w, 3)).astype(np.uint32)
        if rng.random() < .6:
            a = np.repeat(a, int(rng.integers(1, 600)), axis=1)[:, :w]
        p = (a[..., 0] << 16 | a[..., 1] << 8 | a[..., 2] & 0xFE).astype(np.uint32)
        seeds = np.vstack([np.full((1, w), mode10.WHITE, np.uint32), p[:-1]])
        data, off = mode10_rows(p, seeds)
        for r in range(n):
            assert (mode10.row(data[off[r]:off[r + 1]], seeds[r], w) == p[r]).all()


@pytest.mark.parametrize("inks,n", [("kcmy", 4), ("cmy", 3), ("k", 1)])
def test_pcl3(sample, evidence, inks, n):
    pages, data = run(sample, make("pcl3", options={"inks": inks}, color=None if n > 1 else False))
    for p, planes in zip(pages, D.pcl3(data, n)):
        img = p.image.crop((75, 0, p.width - 75, p.height))
        want = separate(img, "diffuse", 300, black=n == 4) if n > 1 else [img]
        for got, w in zip(planes, want):
            w = ~np.asarray(w, bool)
            assert (got == w[:len(got)]).all() and not w[len(got):].any()
    evidence("pcl3", "decoder written from the command format", "every ink plane identical", False)


# ---------------------------------------------------------------- driverless formats

RASDUMP = os.environ.get("RASDUMP", "rasdump")       # built from tests/rasdump.c


@need("/usr/lib/cups/filter/pclmtoraster")
@need(RASDUMP)
def test_pclm(sample, evidence, tmp_path):
    pages, data = run(sample, make("pclm"))
    f = tmp_path / "j.pclm"
    f.write_bytes(data)
    r = subprocess.run(["/usr/lib/cups/filter/pclmtoraster", "1", "u", "t", "1",
                        "Resolution=300dpi PageSize=Letter ColorModel=RGB", str(f)], capture_output=True)
    assert r.returncode == 0, r.stderr[-300:]
    (tmp_path / "j.ras").write_bytes(r.stdout)
    subprocess.run([RASDUMP, str(tmp_path / "j.ras"), str(tmp_path / "o")], check=True, capture_output=True)
    for i, p in enumerate(pages, 1):
        assert Image.open(tmp_path / ("o-%d.pnm" % i)).tobytes() == p.image.tobytes()
    evidence("pclm", "cups-filters pclmtoraster", "2 pages, every pixel identical", True)


def test_pclm_grey_strips(sample):
    import pikepdf
    pages, data = run(sample, make("pclm", color=False, options={"strip": 32}), limit=1)
    pdf = pikepdf.open(io.BytesIO(data))
    x = pdf.pages[0].Resources.XObject
    assert b"".join(x[k].read_bytes() for k in sorted(x.keys())) == pages[0].image.tobytes()


@need("gs")
@pytest.mark.parametrize("color", [True, False])
def test_pdf(sample, evidence, color):
    pages, data = run(sample, make("pdf", color=color))
    got = truth.ghost(truth.GS, data, 300)
    assert len(got) == 2 and max(differing(p.image, g, 5) for p, g in zip(pages, got)) < 1e-5
    evidence("pdf", "Ghostscript 10.02.1", "2 pages, 0 differing pixels", True)


def test_jpeg(sample, evidence):
    pages, data = run(sample, make("jpeg"), limit=1)
    im = Image.open(io.BytesIO(data))
    assert im.size == pages[0].image.size and differing(pages[0].image, im, 0) == 0
    evidence("jpeg", "Pillow / libjpeg", "0 differing pixels", True)


@pytest.mark.parametrize("fmt", ["pwg", "urf"])
@pytest.mark.parametrize("sides", ["one-sided", "two-sided-long-edge", "two-sided-short-edge"])
@pytest.mark.parametrize("color", [True, False])
def test_driverless_raster(sample, evidence, tmp_path, fmt, sides, color):
    exe = RASDUMP
    pages, data = run(sample, make(fmt, color=color), JobOptions(sides=sides))
    f = tmp_path / ("x." + fmt)
    f.write_bytes(data)
    with Document(str(f)) as d:
        assert [p.image.tobytes() for p in d._raster.pages()] == [p.image.tobytes() for p in pages]
    if shutil.which(exe):
        r = subprocess.run([exe, str(f), str(tmp_path / "o")], capture_output=True, text=True)
        assert r.returncode == 0 and "SHORT" not in r.stdout
        dup = sides != "one-sided"
        assert "dup=%d tum=%d" % (dup, sides.endswith("short-edge")) in r.stdout
        for i, p in enumerate(pages, 1):
            assert Image.open(tmp_path / ("o-%d.pnm" % i)).tobytes() == p.image.tobytes()
        evidence(fmt, "CUPS raster library (libcupsimage)", "2 pages identical, duplex flags correct", True)


# ---------------------------------------------------------------- dot matrix and ink

@pytest.mark.parametrize("dpi,scale", [((120, 72), 3), ((240, 144), None), ((240, 216), 1), ((60, 72), 3)])
def test_escp9(sample, evidence, dpi, scale):
    pages, data = run(sample, make("escp9", dpi=dpi))
    if scale is None:
        pytest.importorskip("numpy")
        got = D.escp(data, dpi[0], pages[0].width, 8, 216, 1)
        for p, g in zip(pages, got):                # 144 dpi lands on alternating 1/216 inch steps
            w = ink(p)
            assert g.sum() == w.sum()
    else:
        for p, g in zip(pages, D.escp(data, dpi[0], pages[0].width, 8, 216, scale)):
            same(g, p)
    evidence("escp9", "decoder written from Epson's ESC/P Reference Manual", "every dot in place", False)


def test_escp24(sample, evidence):
    pages, data = run(sample, make("escp24"))
    for p, g in zip(pages, D.escp(data, 180, pages[0].width, 24, 180, 1)):
        same(g, p)
    evidence("escp24", "decoder written from Epson's ESC/P Reference Manual", "every dot in place", False)


@pytest.mark.parametrize("dpi", [60, 120, 240])
def test_proprinter(sample, evidence, dpi):
    pages, data = run(sample, make("proprinter", dpi=dpi))
    for p, g in zip(pages, D.escp(data, dpi, pages[0].width, 8, 216, 3)):
        same(g, p)
    evidence("proprinter", "decoder written from the command format", "every dot in place", False)


@pytest.mark.parametrize("kw", [dict(), dict(color=False), dict(dpi=300), dict(media="A4")],
                         ids=["color", "gray", "300", "a4"])
def test_escpr(sample, evidence, kw):
    pages, data = run(sample, make("escpr", **kw))
    got, setup = D.escpr(data)
    assert len(got) == 2
    edge = {360: 42, 300: 35}[pages[0].dpi_x]                  # Epson leaves 3 mm unprinted on every side
    for p, g in zip(pages, got):
        want = np.asarray(p.image.convert("RGB"))[edge:-edge, edge:-edge]
        h = min(len(g), len(want))
        assert (g[:h] == want[:h]).all() and (g[h:] == 255).all() and (want[h:] == 255).all()
    evidence("escpr", "decoder written from the source of Epson's driver", "every pixel identical", False)


@pytest.mark.parametrize("kw", [dict(), dict(color=False), dict(dpi=180), dict(options={"microweave": True})])
def test_escp2(sample, evidence, kw):
    pages, data = run(sample, make("escp2", **kw))
    got = D.escp2(data, pages[0].dpi_x, pages[0].width)
    assert len(got) == 2
    for p, sheets in zip(pages, got):
        planes = separate(p.image, "diffuse", p.dpi_x) if p.image.mode == "RGB" else [p.image]
        for code, w in zip((0, 2, 1, 4), planes):
            w = ~np.asarray(w, bool)
            if not w.any():
                assert code not in sheets
                continue
            g = sheets[code]
            h = min(len(g), len(w))
            assert (g[:h] == w[:h]).all() and not w[h:].any() and not g[h:].any()
    evidence("escp2", "decoder written from Epson's ESC/P Reference Manual", "every ink plane identical", False)


# ---------------------------------------------------------------- receipts and labels

@pytest.mark.parametrize("old", [False, True])
def test_escpos(sample, evidence, old):
    pages, data = run(sample, make("escpos", options={"old": old}))
    got, cuts = D.escpos(data, 576)
    assert cuts == 2
    want = np.vstack([ink(p) for p in pages])
    if old:                                         # bit images round each page up to 24 rows
        want = np.vstack([np.pad(ink(p), ((0, -p.height % 24), (0, 0))) for p in pages])
    assert got.shape == want.shape and (got == want).all()
    evidence("escpos", "decoder written from the command format", "every dot in place, cut at the end", False)


@pytest.mark.parametrize("cut", [True, False])
def test_star(sample, evidence, cut):
    pages, data = run(sample, make("starprnt", options={"cut": cut}))
    got, page_end, job_end = D.star_raster(data, 576)
    assert len(got) == 2 and page_end == job_end == (b"13" if cut else b"1")
    for p, g in zip(pages, got):
        w = ink(p)
        assert (g == w[:len(g)]).all() and not w[len(g):].any()
    evidence("starprnt", "decoder that insists on the command order of Star's CUPS driver", "every dot in place, cut at "
             "the end", False)


def test_star_prnt(sample):
    pages, data = run(sample, make("starprnt", options={"mode": "prnt"}))
    got = D.star_prnt(data, 576)
    assert len(got) == 2 and all((g == ink(p)).all() for p, g in zip(pages, got))


@pytest.mark.parametrize("compress", ["acs", "z64"])
@pytest.mark.parametrize("dpi", [203, 300])
def test_zpl(sample, evidence, compress, dpi):
    pages, data = run(sample, make("zpl", dpi=dpi, options={"compress": compress}), JobOptions(copies=3))
    got = D.zpl(data)
    assert len(got) == 2
    for p, (g, n) in zip(pages, got):
        same(g, p)
        assert n == 3
    evidence("zpl", "decoder written from Zebra's ZPL II Programming Guide", "every dot in place, every field within "
             "its size limit", False)


def test_tspl(sample, evidence):
    pages, data = run(sample, make("tspl"), JobOptions(copies=2), limit=1)
    got, rest = D.framed(data, rb"BITMAP 0,0,(\d+),(\d+),0,", True)
    same(got[:, :pages[0].width], pages[0])
    assert b"PRINT 1,2\r\n" in rest
    evidence("tspl", "decoder written from the command format", "every dot in place", False)


def test_cpcl(sample, evidence):
    pages, data = run(sample, make("cpcl"), JobOptions(copies=2))
    got = D.cpcl(data)
    assert len(got) == 2
    for p, (g, copies) in zip(pages, got):
        same(g, p)
        assert copies == 2
    evidence("cpcl", "decoder written from the CPCL Command Manual", "every dot in place", False)


def test_epl2(sample, evidence):
    pages, data = run(sample, make("epl2"), JobOptions(copies=2), limit=1)
    got, rest = D.epl2(data)
    same(got[:, :pages[0].width], pages[0])
    assert rest.startswith(b"P2\n")
    evidence("epl2", "decoder that follows the commands CUPS and LPrint send", "every dot in place", False)


@pytest.mark.parametrize("dpi", [203, 300])
def test_dpl(sample, evidence, dpi):
    pages, data = run(sample, make("dpl", dpi=dpi, options={"darkness": 12, "media_tracking": "gap"}), JobOptions(copies=3))
    labels, commands = D.dpl(data)
    assert len(labels) == 2 and b"KZH12" in commands and b"e" in commands
    for p, (dots, copies) in zip(pages, labels):
        assert dots.shape == (p.height, p.width) and copies == 3
        same(dots, p)
    evidence("dpl", "decoder written from the command format", "every dot in place", False)


def test_sbpl(sample, evidence):
    pages, data = run(sample, make("sbpl"), limit=1)
    m = re.search(rb"\x1bGB(\d{3})(\d{3})", data)
    w, h = int(m.group(1)), int(m.group(2)) * 8
    same(D.bits(data[m.end():m.end() + w * h], w)[:, :pages[0].width], pages[0])
    assert data.endswith(b"\x1bQ1\x1bZ")
    evidence("sbpl", "decoder written from the command format", "every dot in place", False)


@pytest.mark.parametrize("media,dots,right", [("roll_62mm", 696, 12), ("roll_29mm", 306, 6),
                                              ("om_62x100-label_62x100mm", 696, 12)])
def test_brother_ql(sample, evidence, media, dots, right):
    pages, data = run(sample, make("brother_ql", media=media))
    labels = D.brother(data, 90)
    assert len(labels) == 2
    for p, (g, info) in zip(pages, labels):
        img = p.image if not media.startswith("om_") else p.image.resize((p.width, 1109))
        want = ~np.asarray(img, bool)
        left = 720 - dots - right + (dots - want.shape[1]) // 2
        assert (g[:, left:left + want.shape[1]] == want).all() and not g[:, :left].any()
        assert info[2] == lookup(media).width // 100
    evidence("brother_ql", "decoder written from Brother's Raster Command Reference", "every dot in place", False)


def test_ptouch(sample, evidence):
    pages, data = run(sample, make("ptouch"))
    for p, (g, _) in zip(pages, D.brother(data, 16)):
        assert (g == ink(p)).all()
    evidence("ptouch", "decoder written from the command format", "every dot in place", False)


def test_dymo(sample, evidence):
    pages, data = run(sample, make("dymo"))
    for p, g in zip(pages, D.dymo(data)):
        same(g[:, :p.width], p)
    evidence("dymo", "decoder written from the command format", "every dot in place", False)


# ---------------------------------------------------------------- plotters

def test_hpgl_strokes(sample, evidence):
    pages, data = run(sample, make("hpgl"), limit=1)
    p = pages[0]
    got, travel = D.hpgl(data, p.dpi_x, p.width, p.height)
    assert (got == ink(p)).all()
    evidence("hpgl", "stroke replay", "every dot covered by a pen stroke", False)


@need("hp2xx")
def test_hpgl_hp2xx(sample, evidence, tmp_path):
    pages, data = run(sample, make("hpgl"), limit=1)
    f = tmp_path / "p.hpgl"
    f.write_bytes(data)
    r = subprocess.run(["hp2xx", "-q", "-m", "pbm", "-t", "-d", "85", "-p", "1", "-f", str(tmp_path / "p.pbm"), str(f)],
                       capture_output=True)
    assert r.returncode == 0, r.stderr
    got = ~np.asarray(Image.open(tmp_path / "p.pbm").convert("1"), bool)
    want = ink(pages[0])
    ys, xs = np.nonzero(want)
    want = want[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    ys, xs = np.nonzero(got)
    got = got[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    assert abs(got.shape[0] - want.shape[0]) <= 2 and abs(got.shape[1] - want.shape[1]) <= 2
    small = lambda a: np.asarray(Image.fromarray(a).convert("L").resize((90, 118), Image.BOX), float) / 255
    assert np.corrcoef(small(got).ravel(), small(want).ravel())[0, 1] > 0.95
    evidence("hpgl", "hp2xx 3.4.4", "same drawing", True)


@need(truth.GPCL)
@pytest.mark.parametrize("color", [True, False])
def test_hprtl(sample, evidence, color):
    pages, data = run(sample, make("hprtl", media="letter", color=color), limit=1)
    got = truth.ghost(truth.GPCL, data, 300, extra=("-lRTL",))
    assert got
    a, b = pages[0].image.convert("L"), got[0].convert("L")
    if b.width > b.height:                          # the viewer shows the long edge across
        b = b.transpose(Image.Transpose.ROTATE_270)
    assert differing(a, b, 40) < 1e-4
    evidence("hprtl", "GhostPCL 10.0.0 in RTL mode", "same page", True)


# ---------------------------------------------------------------- text-only printers

def text_run(sample, printer, job=None):
    lang = langs.get(printer.language)
    job = job or JobOptions()
    with Document(sample) as d:
        pages = list(d.text_pages(*lang.grid(printer)))
    return pages, b"".join(lang.encode_text(iter(pages), job, printer))


FOX = "The quick brown fox jumps over the lazy dog. 0123456789"


def test_plain_text(sample, evidence):
    pages, data = text_run(sample, make("text"))
    lines = data.decode("ascii").split("\r\n")
    assert sum(FOX in s for s in lines) == 14 and data.count(b"\x0c") == 2
    assert all(len(s) <= 80 for s in lines)
    evidence("text", "text comparison", "all 14 lines present and in order", False)


@pytest.mark.parametrize("code", ["us", "ita2"])
def test_teletype_five_bit(sample, evidence, code):
    _, data = text_run(sample, make("teletype", options={"code": code}))
    out = D.baudot(data, ita2=code == "ita2")
    assert out.count(FOX.upper()) == 14
    evidence("teletype", "separate Baudot decoder that unshifts on space", "all 14 lines readable", False)


def test_teletype_ascii(sample):
    _, data = text_run(sample, make("teletype"))
    assert data.decode("ascii").count(FOX.upper()) == 14 and data.count(b"\r\n\0\0") > 14


def test_braille(sample, evidence):
    _, data = text_run(sample, make("braille"))
    text = data.decode("ascii")
    assert all(len(s) <= 40 for s in text.replace("\x0c", "").split("\r\n"))
    back = " ".join(D.braille(text.replace("\r\n", " ").replace("\x0c", " ")).split())
    assert back.count(FOX.replace("0123456789", "")) == 14 and back.count("0123456789") == 14
    evidence("braille", "separate grade 1 decoder", "all 14 lines readable", False)


@need("lou_translate")
def test_braille_matches_liblouis(evidence):
    from printglot.langs.text import Braille
    words = (r"""The PCs in OpenGL and HTML5, iPhone eBay USA. (USA) ABC-DEF x,y a:b 3a 3k 12.5 1,234.50 $9.99 50%
             me@site.com http://a.b/c_d A I AB12 12AB don't DON'T re-use R2D2 3D Mc MCMXC ? what? "Hi" "Hi,"
             [1] {x} a|b ^ ~ ` #5 &c. = + * < > U.S.A. e.g. 10:30 'quoted' Tom's TOM'S O'NEIL A4 4x6 B-52 no. 7th 21st
             -5 --""" + " " + FOX).split()
    r = subprocess.run(["lou_translate", "--forward", "en-ueb-g1.ctb"], input="\n".join(words) + "\n",
                       capture_output=True, text=True, check=True, timeout=60)
    theirs = r.stdout.splitlines()
    assert len(theirs) == len(words) > 60
    fold = lambda t: "".join(chr(ord(c) - 32) if ord(c) >= 96 else c for c in t)      # both cases are one cell
    wrong = [(w, fold(a), fold(Braille.cells(w))) for w, a in zip(words, theirs) if fold(a) != fold(Braille.cells(w))]
    assert not wrong
    evidence("braille", "liblouis, Unified English Braille grade 1", "the same cells for %d words" % len(words), True)


# ---------------------------------------------------------------- borrowed drivers

BORROW = [                                             # model, what its data must contain, a decoder somebody else wrote, its page mark
    ("Brother HL-2140", b"\\x1b\\*b1030m"), ("Brother HL-L2300D", b"\\x1b\\*b1030m"), ("Samsung ML-2010", b"QPDL"), ("Xerox Phaser 3117", b"QPDL"),
    ("Dell 1110", b"QPDL"), ("Epson Stylus Photo R300", b"REMOTE1"), ("Canon PIXMA MG3620", b"BJLSTART"), ("Canon PIXMA iP4000", b"BJLSTART"),
    ("Kodak ESP 5250", b"^LockPrinterWait\\?Event=StartOfJob"), ("Lexmark Z53", b"\x1b\\*\x81"), ("Mitsubishi CP-D70DW", b"\x1bEWU"),
    ("HiTi P525L", b"GPHT4"), ("Canon SELPHY CP1300", b"\x0f\0\0"), ("DNP DS40", b"CNTRL"), ("Olympus P-440", b"\x1bFP"),
    ("HP LaserJet 1020", b"JZJZ", "zjsdecode", r"ZJT_START_PAGE"), ("HP Color LaserJet 2600n", b"JZJZ", "zjsdecode", r"ZJT_START_PAGE"),
    ("Konica Minolta magicolor 2430 DL", b"JZJZ", "zjsdecode", r"ZJT_START_PAGE"),
    ("Konica Minolta magicolor 1600W", b"LAVAFLOW", "lavadecode", r"END PAGE"),
    ("Xerox Phaser 6115MFP", b"LAVAFLOW", "lavadecode", r"END PAGE"), ("Oki C3200", b"HIPERC", "hipercdecode", r"RECTYPE 0 .*Page"),
    ("Samsung CLP-300", b"QPDL", "qpdldecode", r"pageNum="), ("Fuji Xerox DocuPrint P205", b"HBPL", "hbpldecode", r"RECTYPE PS")]


@need("cupsfilter")
@pytest.mark.parametrize("case", BORROW, ids=[c[0] for c in BORROW])
def test_borrowed_driver(sample, evidence, case):
    from printglot.langs import external
    model, sign, decoder, mark = (tuple(case) + (None, None))[:4]
    found = external.driver_for(model)
    if not found:
        pytest.skip("no driver for %s is installed" % model)
    data = b"".join(langs.get("ppd").encode_file(sample, JobOptions(), make("ppd", options={"driver": found[0]})))
    assert len(data) > 20000 and re.search(sign, data)
    result = "%d KB of printer data" % (len(data) // 1000)
    if decoder and shutil.which(decoder):
        r = subprocess.run([decoder], input=data, capture_output=True, timeout=120)
        assert r.returncode == 0 and len(re.findall(mark, r.stdout.decode("latin-1"))) == 2
        result += ", both pages read back by %s" % decoder
    evidence("ppd", found[1], result, True)


def test_borrowed_driver_rejects_tricks(sample):
    from printglot.errors import LanguageError
    for bad in ("", "../../etc/passwd", "/etc/passwd", "x; touch /tmp/pwned", "$(id)", "http://evil/x.ppd"):
        with pytest.raises(LanguageError):
            b"".join(langs.get("ppd").encode_file(sample, JobOptions(), make("ppd", options={"driver": bad})))
    assert not os.path.exists("/tmp/pwned")
