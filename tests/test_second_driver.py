"""A second opinion on tests/decoders.py.

Those decoders were written by the same hand as the encoders, so one misreading of
a manual could sit in both and cancel out.  Here drivers written by other people
print the sample page, and the same decoders have to read back exactly the dots
those drivers were given.  A decoder that passes understands the language the way
CUPS, Ghostscript or the Brother driver do, and so does the encoder it checks.

Needs CUPS with its sample drivers (cups, cups-filters, cups-ppdc), tests/rasdump.c,
and for the last tests printer-driver-ptouch and Ghostscript.
"""
import os
import shutil
import subprocess

import numpy as np
import pytest
from PIL import Image

import decoders as D

FILTERS = "/usr/lib/cups/filter/"
SAMPLE_DRV = "/usr/share/cups/drv/sample.drv"
RASDUMP = os.environ.get("RASDUMP", "")

cups = pytest.mark.skipif(not (RASDUMP and shutil.which("ppdc") and shutil.which("cupsfilter")
                               and os.path.exists(SAMPLE_DRV) and os.path.exists(FILTERS + "rastertolabel")),
                          reason="needs CUPS, its sample drivers and RASDUMP")
ghostscript = pytest.mark.skipif(not shutil.which("gs"), reason="Ghostscript is not installed")


@pytest.fixture(scope="session")
def ppds(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ppds")
    subprocess.run(["ppdc", "-d", str(folder), SAMPLE_DRV], check=True, capture_output=True, timeout=120)
    return folder


def raster_pages(path):
    """What the driver was given, read with CUPS's own raster library."""
    stem = str(path)[:-4]
    subprocess.run([RASDUMP, str(path), stem], check=True, capture_output=True, timeout=60)
    out = []
    while os.path.exists("%s-%d.pnm" % (stem, len(out) + 1)):
        with Image.open("%s-%d.pnm" % (stem, len(out) + 1)) as im:
            out.append(~np.asarray(im.convert("1"), bool))
    return out


def through_cups(ppd, filt, sample, tmp_path, resolution=None):
    ras = tmp_path / "in.ras"
    extra = ["-o", "Resolution=" + resolution] if resolution else []
    with open(ras, "wb") as f:
        subprocess.run(["cupsfilter", "-p", str(ppd), *extra, "-m", "application/vnd.cups-raster", sample],
                       check=True, stdout=f, stderr=subprocess.DEVNULL, timeout=120)
    return ras, run_filter(filt, ras, ["1", "test", "sample", "1", ""], dict(os.environ, PPD=str(ppd)))


def run_filter(filt, ras, args, env=None):
    with open(ras, "rb") as f:
        return subprocess.run([FILTERS + filt, *args], stdin=f, check=True, capture_output=True, env=env,
                              timeout=60).stdout


def identical(got, want):
    assert len(got) == len(want) == 2
    for g, w in zip(got, want):
        h, x = min(len(g), len(w)), min(g.shape[1], w.shape[1])
        assert w.any() and (g[:h, :x] == w[:h, :x]).all()
        assert not (g[h:].any() or w[h:].any() or g[:, x:].any() or w[:, x:].any())


def epl2_pages(data, height=1015):
    out = []
    while b"GW" in data:
        dots, rest = D.epl2(data, height)
        out.append(dots)
        data = rest[rest.index(b"P1\n") + 2:]
    return out


CASES = [
    ("escp9", "epson9.ppd", "rastertoepson", "120x72dpi", lambda d: D.escp(d, 120, 960, 8, 216, 3, other=True)),
    ("escp9", "epson9.ppd", "rastertoepson", "240x72dpi", lambda d: D.escp(d, 240, 1920, 8, 216, 3, other=True)),
    ("escp24", "epson24.ppd", "rastertoepson", "180dpi", lambda d: D.escp(d, 180, 1440, 24, 180, 1, other=True)),
    ("zpl", "zebra.ppd", "rastertolabel", None, D.zpl_stored),
    ("cpcl", "zebracpl.ppd", "rastertolabel", None, lambda d: [g for g, _ in D.cpcl(d)]),
    ("epl2", "zebraep2.ppd", "rastertolabel", None, epl2_pages),
    ("dymo", "dymo.ppd", "rastertolabel", None, lambda d: D.dymo(d, other=True)),
]


@cups
@pytest.mark.parametrize("lang,ppd,filt,resolution,read", CASES, ids=["%s-%s" % (c[0], c[3] or c[2]) for c in CASES])
def test_decoder_reads_the_cups_driver(sample, evidence, ppds, tmp_path, lang, ppd, filt, resolution, read):
    ras, data = through_cups(ppds / ppd, filt, sample, tmp_path, resolution)
    identical(read(data), raster_pages(ras))
    evidence(lang, "CUPS's %s, read by the same decoder" % filt, "every dot of both pages", second_driver=True)


@cups
def test_decoder_reads_the_cups_deskjet_driver(sample, evidence, ppds, tmp_path):
    ras, data = through_cups(ppds / "deskjet.ppd", "rastertohp", sample, tmp_path)
    raw = ras.read_bytes()
    # CUPS raster version 3: a 4-byte mark, then for each page a 1796-byte header and its rows.
    assert raw[:4] in (b"RaS3", b"3SaR")
    at, pages = 4, []
    while at < len(raw):
        head = np.frombuffer(raw[at:at + 1796], ("<" if raw[:4] == b"3SaR" else ">") + "u4")
        width, height, row, order, space = (int(head[k // 4]) for k in (372, 376, 392, 396, 400))
        assert (order, space) == (1, 8)                 # banded: K, C, M and Y one after another in each row
        a = np.frombuffer(raw[at + 1796:at + 1796 + row * height], np.uint8).reshape(height, 4, row // 4)
        pages.append(np.unpackbits(a, axis=2)[:, :, :width].astype(bool).transpose(1, 0, 2))
        at += 1796 + row * height
    got = D.pcl3(data, 4)
    assert len(got) == len(pages) == 2
    for sheets, want in zip(got, pages):
        for g, w in zip(sheets, want):
            assert (g == w[:len(g)]).all() and not w[len(g):].any()
    evidence("pcl3", "CUPS's rastertohp, read by the same decoder", "every dot of all four inks", second_driver=True)


@cups
@pytest.mark.skipif(not os.path.exists(FILTERS + "rastertoptch"), reason="printer-driver-ptouch is not installed")
@pytest.mark.parametrize("lang,dpi,points,head,options", [
    ("brother_ql", 300, (167, 240), 90,
     " TransferMode=1 StatusNotification=1 QL PixelXfer=ULP BytesPerLine=90 Align=Right MediaType=Tape SoftwareMirror "
     "LabelPreamble MinMargin=8.4 Margin=0 CutLabel=0 noChainPrinting AutoCut PrintDensity=0 PrintQuality=High "),
    ("ptouch", 180, (51, 142), 16,
     " TransferMode=1 PT PixelXfer=RLE BytesPerLine=16 Align=Center LabelPreamble Margin=0 noChainPrinting AutoCut "
     "LabelRecovery ")])
def test_decoder_reads_the_ptouch_driver(sample, evidence, tmp_path, lang, dpi, points, head, options):
    ras = tmp_path / "in.ras"
    subprocess.run(["gs", "-q", "-dBATCH", "-dNOPAUSE", "-sDEVICE=cups", "-dFIXEDMEDIA", "-dPDFFitPage",
                    "-dcupsBitsPerColor=1", "-dcupsBitsPerPixel=1", "-dcupsColorSpace=3", "-dcupsColorOrder=0",
                    "-r%d" % dpi, "-dDEVICEWIDTHPOINTS=%d" % points[0], "-dDEVICEHEIGHTPOINTS=%d" % points[1],
                    "-o", str(ras), sample], check=True, capture_output=True, timeout=60)
    labels = D.brother(run_filter("rastertoptch", ras, [options]), head)
    want = raster_pages(ras)
    assert len(labels) == len(want) == 2
    for (got, info), w in zip(labels, want):
        assert int.from_bytes(info[4:8], "little") == len(got)
        placed = _find(got, w)
        assert placed, "the page is not in the driver's output"
    evidence(lang, "printer-driver-ptouch, read by the same decoder", "every dot of both labels", second_driver=True)


def _find(big, small):
    """Is `small` inside `big` exactly, somewhere, with nothing else around it?"""
    rows, cols = np.flatnonzero(small.any(axis=1)), np.flatnonzero(small.any(axis=0))
    s = small[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]
    rows, cols = np.flatnonzero(big.any(axis=1)), np.flatnonzero(big.any(axis=0))
    b = big[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]
    return b.shape == s.shape and (b == s).all()


# ---------------------------------------------------------------- Ghostscript's own drivers

def picture(sample, folder, res):
    """A piece of the sample page as exact dots, so that no driver has to round anything."""
    path = str(folder / "page.pbm")
    subprocess.run(["gs", "-q", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pbmraw", "-r" + res, "-dLastPage=1", "-o", path,
                    sample], check=True, timeout=60)
    with Image.open(path) as im:
        a = ~np.asarray(im.convert("1"), bool)
    h, w = a.shape
    return a[h // 8:h // 8 + h // 6, w // 5:w // 5 + w // 2 // 8 * 8]


def through_ghostscript(device, res, folder, dots, inks=(b"0 setgray",)):
    """Print the dots once in each ink, one above the other, starting two inches from the left."""
    rx, ry = map(int, res.split("x"))
    h, w = dots.shape
    ps = b"%!PS\n"
    for k, ink in enumerate(inks):
        ps += (b"gsave %s 144 %d translate %f %f scale %d %d true [%d 0 0 -%d 0 %d] currentfile /ASCIIHexDecode filter "
               b"imagemask\n" % (ink, 90 + 160 * k, w * 72 / rx, h * 72 / ry, w, h, w, h, h)
               + np.packbits(dots, axis=1).tobytes().hex().encode() + b">\ngrestore\n")
    out = folder / "out.prn"
    subprocess.run(["gs", "-q", "-dBATCH", "-dNOPAUSE", "-sDEVICE=" + device, "-r" + res, "-o", str(out), "-"],
                   input=ps + b"showpage\n", check=True, timeout=60)
    return out.read_bytes()


@ghostscript
@pytest.mark.parametrize("res", ["120x72", "240x72"])
def test_decoder_reads_the_ghostscript_proprinter_driver(sample, evidence, tmp_path, res):
    dots = picture(sample, tmp_path, res)
    data = through_ghostscript("ibmpro", res, tmp_path, dots)
    dpi = int(res.split("x")[0])
    pages = D.escp(data, dpi, dpi * 9, 8, 216, 3, other=True)
    assert len(pages) == 1 and _find(pages[0], dots)
    evidence("proprinter", "Ghostscript's ibmpro driver, read by the same decoder", "every dot", second_driver=True)


@ghostscript
def test_decoder_reads_the_ghostscript_stylus_driver(sample, evidence, tmp_path):
    dots = picture(sample, tmp_path, "360x360")
    data = through_ghostscript("stcolor", "360x360", tmp_path, dots,
                               (b"1 0 0 0 setcmykcolor", b"0 1 0 0 setcmykcolor", b"0 0 1 0 setcmykcolor",
                                b"0 0 0 1 setcmykcolor"))
    (sheets,) = D.escp2(data, 360, 3060, other=True)
    assert all(_find(sheets[code], dots) for code in (0, 1, 2, 4))
    top = {code: int(np.flatnonzero(a.any(axis=1))[0]) for code, a in sheets.items()}
    assert top[0] < top[4] < top[1] < top[2], "black, yellow, magenta and cyan are not where they were drawn"
    for res in ("180x180", "360x360"):                  # the 24-row blocks that dot-matrix printers use
        dots = picture(sample, tmp_path, res)
        dpi = int(res.split("x")[0])
        (sheets,) = D.escp2(through_ghostscript("st800", res, tmp_path, dots), dpi, dpi * 17 // 2, other=True)
        assert _find(sheets[0], dots)
    evidence("escp2", "Ghostscript's stcolor and st800 drivers, read by the same decoder",
             "every dot, all four inks", second_driver=True)
