"""Pocket printers, tickets, more label makers, old Apple printers and Ghostscript's drivers.

The first tests show that the decoders are right, on data that somebody else's software or a real
printer's own app produced.  The rest compare our output with the page, dot for dot.
"""
import io
import os
import re
import struct
import subprocess
import xml.etree.ElementTree as ET

import numpy as np
import pytest
from PIL import Image

import decoders as D
import more_decoders as M
import truth
from printglot import langs
from printglot.errors import LanguageError, SendFailed, Unreachable
from printglot.langs import external
from printglot.langs.pocket import Cat, Niimbot, Paperang
from printglot.langs.ticket import topix
from printglot.media import lookup
from printglot.page import JobOptions, Page
from printglot.render import Document
from printglot.talk import Step, in_turns
from test_languages import ink, make, run, same

HERE = os.path.dirname(__file__)
LABELS = os.path.join(HERE, "fixtures", "labels")


class Quiet:
    sent = 0

    def check(self):
        pass


def talk(data, printer):
    """Send a job of steps to a stand-in printer that answers."""
    box = []

    def pour(chunks):
        for c in chunks:
            box.append(printer.hear(bytes(c), getattr(c, "lane", "")))

    def read(seconds):
        out = b"".join(box)
        box.clear()
        return out
    in_turns(iter(data), pour, read, Quiet())
    return printer


def steps(sample, printer, job=None, limit=1):
    job = job or JobOptions()
    lang = langs.get(printer.language)
    with Document(sample) as doc:
        pages = list(doc.pages(lang.target(printer, job), job))[:limit]
    return pages, list(lang.encode(iter(pages), job, printer))


def dots(array, dpi=203, media="roll_58mm"):
    return Page(Image.fromarray(~np.asarray(array, bool)), dpi, dpi, lookup(media))


def recorded(job):
    with open(os.path.join(HERE, "fixtures", "niimbot", "recorded.txt")) as f:
        part = f.read().split("# job %s" % job)[1].split("# job")[0]
    return [bytes.fromhex(line) for line in part.splitlines()[1:] if line.strip()]


# ---------------------------------------------------------------- decoders on other people's output

def test_label_decoders_on_another_program():
    """Plakette wrote one label in three languages; read by our decoders they are one picture."""
    three = [M.drawn_label(M.golden(os.path.join(LABELS, "b17_%s.golden" % x)), x, 160, 320) for x in ("epl2", "tspl", "sbpl")]
    assert three[0].sum() == 7664 and all((x == three[0]).all() for x in three)


@pytest.mark.parametrize("language", ["tspl", "sbpl"])
def test_tspl_and_sbpl_with_a_proven_decoder(sample, evidence, language):
    pages, data = run(sample, make(language))
    parts = re.split(rb"(?=SIZE )" if language == "tspl" else rb"(?<=\x1bZ)(?=\x1bA)", data)
    parts = [x for x in parts if x]
    assert len(parts) == len(pages) == 2
    first = 1 if language == "sbpl" else 0               # SATO counts positions from one
    for p, part in zip(pages, parts):
        same(M.drawn_label(part, language, p.height + 9, p.width + 9)[first:, first:], p)
    evidence(language, "our decoder, which also reads the same label out of Plakette's EPL2, TSPL and SBPL files",
             "2 pages, 0 differing dots", second_driver=True)


def test_jscript(sample, evidence):
    (theirs, size, copies, _), = M.jscript(M.golden(os.path.join(LABELS, "c2_jscript_sample.golden")))
    assert theirs.shape == (160, 320) and theirs.sum() == 7248 and size.startswith("l1;0,0,") and copies == 2
    for kw, kind, cut in ((dict(), "l1", False), (dict(options={"media_tracking": "mark", "cut": "true", "speed": 80, "darkness": -3}), "l2", True),
                          (dict(media="roll_100mm"), "e", False)):
        pages, data = run(sample, make("jscript", **kw), JobOptions(copies=3))
        got = M.jscript(data)
        assert len(got) == 2
        for p, (picture, size, copies, cuts) in zip(pages, got):
            same(picture, p)
            assert copies == 3 and cuts == cut
            assert size == "%s;0,0,%.2f,%.2f,%.2f" % (kind, p.height * 25.4 / 300, p.height * 25.4 / 300 + (3 if kind != "e" else 0), p.width * 25.4 / 300)
    # every byte of the picture that looks like the end mark is doubled
    noisy = np.unpackbits(np.full((40, 30), 0xE4, np.uint8), axis=1)          # 0x1B once white is 1
    (got, *_), = M.jscript(b"".join(langs.get("jscript").encode(iter([dots(noisy, 300, "om_40x30_40x30mm")]), JobOptions(), make("jscript"))))
    assert (got == noisy.astype(bool)).all()
    evidence("jscript", "our decoder, which also reads a cab label that Plakette made", "2 pages, 0 differing dots", second_driver=True)


def test_niimbot_says_what_others_said(evidence):
    """Read two jobs recorded on their way to real label makers, print the label again, and get the same messages."""
    for job, model, head in (("d110", "D110", 96), ("b1", "B1", 384)):
        theirs = recorded(job)
        printer = M.NiimbotPrinter(head, counts=False)
        for message in theirs:
            printer.hear(message)
        page = printer.pages[0]
        assert page.shape == ((120, 240) if job == "d110" else (160, 240))
        if job == "d110":                                # this app sends one message to a row and counts nothing
            rows = [m for m in theirs if m[2] == 0x85]
            assert len(rows) == 120 and all(m[6:9] == b"\0\0\0" for m in rows)
            continue
        want = make("niimbot", options={"model": model, "darkness": 2})
        ours = list(langs.get("niimbot").encode(iter([dots(page, media="om_30x20-label_30x20mm")]), JobOptions(), want))
        sent = [bytes(m) for m in _split(b"".join(ours)[1:])]
        assert sent[0] == bytes.fromhex("5555c10101c1aaaa")

        def plain(m):                                    # programs count the dots of a row in different ways, so leave the count out
            return m[:6] + m[9:-3] if m[2] == 0x85 else m
        assert [plain(m) for m in sent[1:]] == [plain(m) for m in theirs]
    evidence("niimbot", "a job recorded on its way from another program to a real Niimbot B1",
             "the same label gives the same messages, all but the dot count in each row", second_driver=True)


def _split(data):
    i = 0
    while i < len(data):
        n = 7 + data[i + 3]
        yield data[i:i + n]
        i += n


@pytest.mark.parametrize("model,head,sideways", [("B1", 384, False), ("D11", 96, True), ("D110", 96, True), ("B21 Pro", 591, False),
                                                 ("B21-C2B", 384, False), ("D110_M", 120, True), ("H1S", 96, True), ("b3s", 576, False)])
def test_niimbot(sample, evidence, model, head, sideways):
    media = "om_12x40-label_12x40mm" if sideways else "om_50x30-label_50x30mm"
    p = make("niimbot", media=media, options={"model": model})
    pages, job = steps(sample, p, JobOptions(copies=2), limit=2)
    printer = talk(job, M.NiimbotPrinter(head))
    way = Niimbot().model(p)[0]
    repeat = 2 if way == "b21" else 1
    assert len(printer.pages) == 2 * repeat and set(printer.copies) == {1 if way == "b21" else 2}
    for k, page in enumerate(pages):
        same(printer.pages[k * repeat], page)
    assert printer.log[0] == 0xC1 and printer.log[-1] == 0xF3 and printer.settings[0x23] == 1
    evidence("niimbot", "our decoder", "%s: 2 labels, 0 differing dots" % model)


def test_niimbot_trouble():
    page = [dots(np.ones((40, 96), bool), media="om_12x5-label_12x5mm")]
    p = make("niimbot", options={"model": "D110"})
    job = list(langs.get("niimbot").encode(iter(page), JobOptions(), p))

    class OutOfLabels(M.NiimbotPrinter):
        def one(self, cmd, body):
            return M.niimbot_reply(0xDB, b"\2") if cmd == 0xE3 else super().one(cmd, body)
    with pytest.raises(SendFailed, match="no labels"):
        talk(job, OutOfLabels(96))
    for s in job:
        if isinstance(s, Step):
            s.timeout = 0.2
    with pytest.raises(SendFailed, match="stopped answering"):
        talk(job, M.NiimbotPrinter(96, answers=False))
    assert langs.pocket.niimbot_model("Niimbot D11 S") == "D11" and langs.pocket.niimbot_model("B21_Pro") == "B21_PRO"


# ---------------------------------------------------------------- pocket printers

def test_cat_frames_match_published_ones():
    f = Cat.frame
    for want, cmd, data in (("5178a3000100000 0ff", 0xA3, b"\0"), ("5178a400010032 9eff", 0xA4, b"\x32"), ("5178a1000200 3000 f9ff", 0xA1, b"\x30\0"),
                            ("5178be00010001 07ff", 0xBE, b"\1"), ("5178a10002000100 15ff", 0xA1, b"\1\0"), ("5178a600010005 1bff", 0xA6, b"\5")):
        assert f(cmd, data) == bytes.fromhex(want.replace(" ", ""))
    assert f(0xA6, bytes.fromhex("aa551738445f5f5f44382c"))[-2] == 0xA1 and f(0xA6, b"\xaa\x55\x17" + bytes(7) + b"\x17")[-2] == 0x11


@pytest.mark.parametrize("head,media", [(384, "roll_58mm"), (576, "roll_80mm"), (1728, "roll_216mm")])
def test_cat(sample, evidence, head, media):
    pages, job = steps(sample, make("cat", media=media, options={"head_dots": head}))
    got, fed = M.cat(b"".join(job), head)
    same(got, pages[0])
    assert got.shape[1] == head and fed >= 48
    evidence("cat", "our decoder and frames published by others", "%d dots wide, 0 differing dots" % head)


def test_cat_newer(sample, evidence):
    p = make("cat", options={"dialect": "22"})
    pages, job = steps(sample, p, JobOptions(copies=2), limit=2)
    printer = talk(job, M.MXW01())
    assert len(printer.pages) == 4 and printer.log == [0xA2, 0xA1, 0xA9, 0xAD] * 4
    same(printer.pages[1], pages[0])
    same(printer.pages[2], pages[1])
    with pytest.raises(Unreachable, match="no paper"):
        talk(steps(sample, p)[1], M.MXW01(trouble=1))
    short = list(langs.get("cat").encode(iter([dots(np.ones((5, 384)))]), JobOptions(), p))
    assert talk(short, M.MXW01()).pages[0].shape == (90, 384)
    evidence("cat", "our stand-in for an MXW01", "4 pages, 0 differing dots")


@pytest.mark.parametrize("kind,media,head", [("m02", "roll_58mm", 384), ("m110", "om_40x30-label_40x30mm", 384), ("d30", "om_12x40-label_12x40mm", 96),
                                             ("m02", "roll_58mm", 624)])
def test_phomemo(sample, evidence, kind, media, head):
    p = make("phomemo", media=media, dpi=300 if head == 624 else None, options={"kind": kind, "head_dots": head})
    pages, job = steps(sample, p)
    got, rest = M.bit_images(b"".join(job))
    want = ink(pages[0])
    if kind == "m02":                                    # it may move a lone dot pair by one, to keep line feeds out of the picture
        assert b"\n" not in np.packbits(got, axis=1).tobytes()
        assert got.shape[1] == head and (got != want).mean() < 0.02
        assert rest.startswith(b"\x1b@\x1ba\x01\x1f\x11\x02\x03") and rest.endswith(b"\x1f\x11\x08\x1f\x11\x0e\x1f\x11\x07\x1f\x11\x09")
    else:
        same(got, pages[0])
        assert b"\x1f\x11\x0a" in rest
    evidence("phomemo", "our decoder", "%s: the page, dot for dot" % kind)


def test_peripage(sample, evidence):
    pages, job = steps(sample, make("peripage", media="roll_80mm", options={"head_dots": 576, "darkness": 3}))
    got, rest = M.bit_images(b"".join(job))
    assert (got == ink(pages[0])).all() and rest == b"\x10\xff\xfe\x01" + bytes(12) + b"\x10\xff\x10\0\2\x1bJ\x60"
    evidence("peripage", "our decoder", "1 page, 0 differing dots")


def test_paperang(sample, evidence):
    pages, job = steps(sample, make("paperang"))
    raw, seen = M.paperang(b"".join(job))
    assert (M.rows(raw, 48) == ink(pages[0])).all() and seen[0] == 24 and seen[-1] == 26
    assert Paperang.message(24, struct.pack("<I", Paperang.OURS ^ Paperang.KEY), Paperang.KEY)[1] == 24
    evidence("paperang", "our decoder", "1 page, 0 differing dots, all checksums right")


@pytest.mark.parametrize("film,size", [("mini", (600, 800)), ("square", (800, 800)), ("wide", (1260, 840))])
def test_instax(sample, evidence, film, size):
    p = make("instax", options={"film": film, "max_kb": 60})
    pages, job = steps(sample, p, JobOptions(media="letter"))
    for s in job:
        s.pause = 0
    printer = talk(job, M.InstaxPrinter())
    picture, = printer.pictures
    assert picture.size == size and picture.format == "JPEG" and printer.size <= 60000
    want = pages[0].image.resize((size[1], size[0]) if film == "wide" else size, Image.LANCZOS)
    if film == "wide":
        want = want.transpose(Image.ROTATE_90)
    assert abs(np.asarray(picture.convert("L"), int) - np.asarray(want.convert("L"), int)).mean() < 6
    with pytest.raises(SendFailed, match="film"):
        talk(job, M.InstaxPrinter(film_left=0))
    evidence("instax", "our stand-in and Pillow", "%s: the picture arrives whole, %d x %d" % (film, *size))


@pytest.mark.skipif(not os.environ.get("ESCPOS_PHP"), reason="set ESCPOS_PHP to a copy of github.com/mike42/escpos-php")
def test_receipt_decoder_on_another_program(sample, evidence):
    """The decoder that checks our receipts also reads a receipt that somebody else's program wrote, dot for dot."""
    there = os.environ["ESCPOS_PHP"]
    pictures = []
    with open(os.path.join(there, "test/integration/resources/output/bit-image.bin"), "rb") as f:
        _, cuts = D.escpos(f.read(), 128, pictures)
    gray, alpha = (np.asarray(x) for x in Image.open(os.path.join(there, "example/resources/tux.png")).convert("LA").split())
    want = np.pad((gray < 128) & (alpha > 127), ((0, 0), (0, 128 - gray.shape[1])))
    assert cuts == 1 and len(pictures) == 4
    for got, (down, across) in zip(pictures, ((1, 1), (1, 2), (2, 1), (2, 2))):
        assert np.array_equal(got, want.repeat(down, 0).repeat(across, 1))
    pages, data = run(sample, make("escpos"))
    assert np.array_equal(D.escpos(data, 576)[0], np.vstack([ink(p) for p in pages]))
    evidence("escpos", "our decoder, which also reads a receipt that escpos-php made", "2 pages, 0 differing dots", second_driver=True)


# ---------------------------------------------------------------- tickets and labels

def test_fgl(sample, evidence):
    pages, data = run(sample, make("fgl"), JobOptions(copies=2))
    got = M.fgl(data, pages[0].height, pages[0].width)
    assert len(got) == 4 and all(cut for _, cut in got)
    for k, p in enumerate(pages):
        same(got[2 * k][0], p)
        assert p.width > p.height                        # tickets lie on their side
    _, data = run(sample, make("fgl", options={"cut": "false", "darkness": 3}))
    assert data.startswith(b"<lve3>") and data.endswith(b"<q>")
    evidence("fgl", "our decoder", "2 tickets, 0 differing dots")


@pytest.mark.parametrize("graphics", ["packed", "plain"])
@pytest.mark.parametrize("dpi", [203, 300])
def test_tpcl(sample, evidence, graphics, dpi):
    p = make("tpcl", dpi=dpi, options={"graphics": graphics, "darkness": -2, "cut": "yes"})
    pages, data = run(sample, p, JobOptions(copies=7))
    got, issues = M.tpcl(data, pages[0].height + 8)
    assert len(got) == 2
    for g, page, (size, issue) in zip(got, pages, issues):
        same(g, page)
        assert size == [1554, 1016, 1524] and issue == "XS;I,0007,0012C3000"
    assert b"{AY;-02,1|}" in data
    evidence("tpcl", "our decoder", "%s pictures at %d dpi: 2 labels, 0 differing dots" % (graphics, dpi))


def test_topix_fills_several_pictures():
    """A page of noise does not pack at all and has to be cut into pieces of 64 KB."""
    rng = np.random.default_rng(7)
    page = dots(rng.integers(0, 2, (1500, 832)), media="na_index-4x6_4x6in")
    data = b"".join(langs.get("tpcl").encode(iter([page]), JobOptions(), make("tpcl")))
    assert data.count(b"{SG;") == 3
    got, _ = M.tpcl(data, 1500)
    assert (got[0][:, :832] == ink(page)).all()
    packed, n = topix(np.zeros((10, 104), np.uint8))
    assert (packed, n) == (bytes(10), 10)


def test_ipl(sample, evidence):
    # First the worked example in Intermec's own IPL Command Reference Manual, "Using Direct Graphics Mode".  Its text and its
    # bytes disagree about one byte, D5, which holds dots 14 to 20 of the first line, so those are left out.
    theirs = M._ipl_picture(bytes.fromhex("21 80 43 C2 27 90 A8 D5 90 22 26 84 96 22 22 26 8C 84 22 24 82 25 88 22 28"), empty=True)
    theirs[0, 14:21] = False
    assert theirs.shape == (7, 451) and [np.flatnonzero(x).tolist() for x in theirs] == [
        [4, 10, 12, 25], list(range(4, 26)), [], *[[12, 13, 14, 15]] * 3, list(range(8))]
    pages, data = run(sample, make("ipl"))
    got = M.ipl(data)
    assert len(got) == 2
    for g, p in zip(got, pages):
        want = ink(p).copy()
        want[0, 0] = True                                # the dot that holds the blank lines at the top
        assert (g == want[:len(g)]).all() and not want[len(g):].any()
    evidence("ipl", "our decoder, which also reads the example in Intermec's own manual", "2 labels, 0 differing dots", second_driver=True)


@pytest.mark.parametrize("tape,size", [(12, 64), (19, 96), (6, 32)])
def test_dymo_tape(sample, evidence, tape, size):
    pages, data = run(sample, make("dymo_lm", media="roll_%dmm" % tape), limit=1)
    got, blank, asked = M.dymo_tape(data)
    assert got.shape[1] == size and blank == 57 and asked == (len(got) + 63) // 64
    same(got, pages[0])
    evidence("dymo_lm", "our decoder", "%d mm tape, 0 differing dots" % tape)


def wide_label(tmp_path):
    """A label as people draw it: 40 mm long and 12 mm high, lying on its side."""
    path = tmp_path / "label.png"
    im = Image.new("L", (320, 96), 255)
    im.paste(0, (20, 10, 120, 30))
    im.paste(0, (20, 10, 30, 80))
    im.save(path, dpi=(203, 203))
    return str(path)


def test_labels_on_their_side(tmp_path, evidence):
    """Tape and narrow labels: a page wider than high is turned, and reads left to right along the tape."""
    page, job = steps(wide_label(tmp_path), make("letratag"))
    printer = talk(job, M.LetraTagPrinter())
    label, = printer.labels
    assert label.shape[0] == 30 and 75 <= label.shape[1] <= 110            # blank tape at the end is left out
    assert label[4:8, 14:72].all() and label[12:24, 14:17].all()          # a bar on top, and one down from its left end
    assert not label[12:, 25:].any() and not label[:3].any()
    evidence("letratag", "our stand-in for the printer", "a label arrives upright, 0 differing dots")
    with pytest.raises(SendFailed, match="cassette"):
        talk(job, M.LetraTagPrinter(result=7))
    for language, opts in (("ptouch", {}), ("dymo_lm", {}), ("niimbot", {"model": "D110"})):
        p = make(language, media=None if language != "niimbot" else "om_12x40-label_12x40mm", options=opts)
        pages, _ = steps(wide_label(tmp_path), p)
        assert pages[0].height > pages[0].width, language


# ---------------------------------------------------------------- old Apple printers, checked against Ghostscript's drivers

PS = b"""%!
/Times-Roman findfont 40 scalefont setfont 36 700 moveto (ImageWriter 8510) show
36 600 200 60 rectfill 300 400 3 200 rectfill 40 380 moveto 500 200 lineto 5 setlinewidth stroke showpage
"""


def drawing(a):
    """Where the first dot is, and the dots from the first to the last, down and across."""
    rows, cols = np.flatnonzero(a.any(axis=1)), np.flatnonzero(a.any(axis=0))
    return (rows[0], cols[0]), a[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]


@pytest.mark.parametrize("device,mode,dpi,pins", [("iwlo", "fast", (160, 72), 8), ("iwhi", "dense", (160, 144), 8), ("iwlq", "lq", (320, 216), 24),
                                                  ("m8510", "citoh", (160, 72), 8)])
def test_imagewriter(sample, evidence, tmp_path, device, mode, dpi, pins):
    p = make("imagewriter", media="custom_8x11_8x11in", options={"mode": mode})
    pages, data = run(sample, p)
    got = M.imagewriter(data, dpi, pins, 8 * dpi[0])
    assert len(got) == 2
    for g, page in zip(got, pages):
        same(g, page)
    if not truth.GS:
        return
    src = tmp_path / "t.ps"
    src.write_bytes(PS)
    twice = mode == "citoh"                              # its driver knows only the dense form, in two passes
    fine = (160, 144) if twice else dpi

    def gs(dev, out):
        # With fixed media there is only paper source 0.  Since version 10.06 the driver for the LQ takes 0, 1 and 2, and nothing else.
        subprocess.run([truth.GS, "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dGraphicsAlphaBits=1", "-dFIXEDMEDIA", "-dDEVICEWIDTHPOINTS=576",
                        "-dDEVICEHEIGHTPOINTS=792", "-sDEVICE=" + dev, "-r%dx%d" % fine, "-sOutputFile=" + str(tmp_path / out), str(src)],
                       check=True, timeout=60)
        return (tmp_path / out).read_bytes()
    theirs = M.imagewriter(gs(device, "job"), fine, pins, 8 * dpi[0], twice, home=True)
    gs("pbmraw", "page.pbm")
    want = np.asarray(Image.open(tmp_path / "page.pbm").convert("L")) == 0
    (at, dots), (start, wanted) = drawing(theirs[0]), drawing(want)
    assert len(theirs) == 1 and want.sum() > 1000 and dots.shape == wanted.shape and (dots == wanted).all()
    for i in (0, 1):                                    # each driver has its own idea of where the paper starts
        assert abs(at[i] - start[i]) <= fine[1 - i] // 2
    evidence("imagewriter", "our decoder, which reads Ghostscript's own %s driver without a wrong dot" % device,
             "%s: 2 pages, 0 differing dots" % mode, second_driver=True)


CAR = """\
......##........
..##########....
..##..##..##....
####..##..####..
##############..
..##..##..##....
..##..##..##...."""


def test_commodore(sample, evidence):
    # The picture and the numbers for it are the example in Commodore's own MPS-803 User's Guide, "Bit Image Printing Mode".
    numbers = bytes([152, 152, 254, 254, 146, 146, 255, 255, 146, 146, 254, 254, 152, 152, 128, 128])
    car = np.array([[c == "#" for c in row] for row in CAR.split("\n")])
    assert np.array_equal(M.commodore(b"\x08" + numbers + b"\r\x0f")[:, :16], car)
    wide = np.zeros((7, 480), bool)
    wide[:, :16] = car
    said = b"".join(langs.get("commodore").encode([Page(Image.fromarray(~wide), 60, 72, lookup("letter"))], JobOptions(), make("commodore")))
    assert said == b"\x08" + numbers.rstrip(b"\x80") + b"\r\x0f"
    for model, high in (("803", 72), ("801", 63)):
        pages, data = run(sample, make("commodore", options={"model": model}), JobOptions(copies=3))
        assert (pages[0].dpi_x, pages[0].dpi_y, len(pages)) == (60, high, 2)
        got = M.commodore(data)
        assert abs(len(got) - 6 * 11 * high) < 7             # six pages later the paper is still where it should be
        for n, page in enumerate([p for p in pages for _ in range(3)]):
            want = ink(page)[:, (page.width - 480) // 2:][:, :480]
            assert not ink(page)[:, :(page.width - 480) // 2].any() and not ink(page)[:, (page.width + 480) // 2:].any()
            top = min(range(max(0, n * 11 * high - 4), n * 11 * high + 5), key=lambda y: (got[y:y + 600] != want[:600]).sum())
            assert (got[top:top + 600] == want[:600]).all()
    evidence("commodore", "our decoder, which also reads the example in Commodore's own manual", "6 pages, 0 differing dots, no drift", second_driver=True)


def test_gpgl(sample, evidence):
    pages, data = run(sample, make("gpgl", options={"speed": 5, "force": 9}), limit=1)
    p = pages[0]
    got = M.gpgl(data, p.dpi_x, p.width, p.height)
    assert (got == ink(p)).all() and data.startswith(b"\x1b\x04J1\x03!5,1\x03FX9,1\x03")
    evidence("gpgl", "our decoder", "1 page of pen strokes, 0 differing dots")


# ---------------------------------------------------------------- receipts that printers fetch

def test_epos_and_png(sample, evidence):
    pages, data = run(sample, make("epos"), JobOptions(copies=2))
    got = M.epos(data)
    assert len(got) == 4 and data.count(b'<cut type="feed"/>') == 4
    same(got[0], pages[0])
    same(got[3], pages[1])
    ET.fromstring(data)
    evidence("epos", "Python's XML reader and our decoder", "2 pages, 0 differing dots")
    pages, data = run(sample, make("png"))
    im = Image.open(io.BytesIO(data))
    assert im.format == "PNG" and im.mode == "1" and im.width == 576
    a = ~np.asarray(im, bool)
    assert (a == np.vstack([ink(p) for p in pages])).all()
    evidence("png", "Pillow", "2 pages in one picture, 0 differing dots", True)


# ---------------------------------------------------------------- Ghostscript's own drivers

@pytest.mark.skipif(not external.ghostscript(), reason="Ghostscript is not installed")
def test_ghostscript_drivers(sample, evidence, tmp_path):
    names = external.ghostscript_devices()
    assert {"bjc800", "epson", "laserjet"} <= set(names) and not {"ijs", "opvp", "pdfwrite", "x11", "txtwrite", "png16m"} & set(names)
    p = make("ghostscript", dpi=300, options={"device": "ljet4"})
    data = b"".join(langs.get("ghostscript").encode_file(sample, JobOptions(copies=2), p))
    assert data.count(b"\x1b%-12345X") == 0 and data.startswith(b"\x1bE") and len(data) > 5000
    assert len(data) % 2 == 0 and data[:len(data) // 2] == data[len(data) // 2:]         # two copies
    if truth.GPCL:
        got = truth.ghost(truth.GPCL, data[:len(data) // 2], 300)
        with Document(sample) as doc:
            ours = [np.asarray(p.image.convert("L"), int) for p in doc.pages(langs.get("pcl5").target(make("pcl5", dpi=300), JobOptions()), JobOptions())]
        # The words have to be in the same place.  The driver has its own idea of the top margin, so allow for a small shift,
        # and its own way of making grays, so leave the pictures out.
        small = lambda a, down=0: np.roll(a, down, 0)[200:1440, 240:1740].reshape(310, 4, 375, 4).mean((1, 3))
        off = lambda a, b: min((abs(small(a) - small(b, down)).mean(), down) for down in range(0, 25))
        theirs = [np.asarray(im.convert("L"), int) for im in got]
        assert len(theirs) == len(ours) == 2 and [im.shape for im in theirs] == [a.shape for a in ours]
        assert off(theirs[0], ours[0])[0] < 3 < 12 < off(theirs[1], ours[0])[0]
    upp = b"".join(langs.get("ghostscript").encode_file(sample, JobOptions(), make("ghostscript", options={"device": "bj8pa06n.upp"})))
    assert upp.startswith(b"\x1b") and len(upp) > 1000
    evidence("ghostscript", "GhostPCL 10.0.0" if truth.GPCL else "Ghostscript", "its ljet4 driver prints the page through us", True)


@pytest.mark.skipif(not external.ghostscript(), reason="Ghostscript is not installed")
def test_ghostscript_refuses_tricks(sample):
    lang = langs.get("ghostscript")
    for device in ("", "ijs", "opvp", "pdfwrite", "../x.upp", "-dNOSAFER", "x11", "nothere"):
        with pytest.raises(LanguageError):
            list(lang.encode_file(sample, JobOptions(), make("ghostscript", options={"device": device})))
    p = make("ghostscript", options={"device": "ljet4", "settings": "OutputFile=/tmp/bad,PermitFileAll=true,NOSAFER=true,IjsServer=sh, Quality=1,"
                                                                    "x y=1,ColorModel=DeviceGray"})
    args = lang.command(sample, "/tmp/o", p, lookup("a4"))
    assert "-dQuality=1" in args and "-sColorModel=DeviceGray" in args and sum("utputFile" in a for a in args) == 1
    assert not any(re.search("Permit|NOSAFER|Ijs", a) for a in args) and "-dSAFER" in args
