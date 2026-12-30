"""Host-based lasers: the JBIG compression and the eight formats built around it.

Three kinds of check.  The bytes are compared with what foo2zjs's programs write for the
same dots (hostlaser_reference.py).  Whole pages are read back with separate readers
(hostlaser_readers.py).  And where foo2zjs is installed, its own decoders read them too.
"""
import base64
import functools
import glob
import json
import os
import shutil
import subprocess
import tempfile

import numpy as np
import pytest
from PIL import Image

import hostlaser_readers as R
import hostlaser_reference as F
from printglot import jbig, langs
from printglot.config import Printer
from printglot.langs.hostlaser import HostLaser, ZjStream
from printglot.media import lookup
from printglot.page import LONG_EDGE, ONE_SIDED, SHORT_EDGE, JobOptions, Page

HERE = os.path.dirname(__file__)
with open(F.STORE, encoding="utf-8") as _f:
    REFERENCE = json.load(_f)
with open(os.path.join(HERE, "fixtures", "jbigkit.json"), encoding="utf-8") as _f:
    JBIGKIT = json.load(_f)
HOSTED = [x.id for x in langs.everything() if x.group == "Host-based lasers"]
C, M, Y, K = 1, 2, 3, 4


def make(lang, color=False, **options):
    return Printer(id="t", name="t", uri="file:///tmp/x", language=lang, color=color, options=options)


def as_page(a, n=1, total=1, media="letter", back=False, color=True):
    im = Image.fromarray(a)
    return Page(im if color else im.convert("L").convert("1", dither=Image.Dither.NONE), 600, 600, lookup(media), n, total, back)


def encode(printer, pages, **job):
    return b"".join(langs.get(printer.language).encode(iter(pages), JobOptions(**job), printer))


# ---------------------------------------------------------------- JBIG by itself

def drawing(name):
    y, x = np.mgrid[0:300, 0:264]
    if name.startswith("screen"):                       # a halftone, where the movable dot pays off
        a = ((x % 8 - 4) ** 2 + (y % 8 - 4) ** 2) * 264 < 800 + 9 * x
        return a[:, :261] if name.endswith("261") else a  # a width that leaves part of a byte
    a = (x * 5 + y * 3) % 211 < 40
    a[90:140] = a[89]                                   # rows like the one above
    a[200:240] = False
    a[250:280, 40:200] = F.picture(900, 700, 3, False)[500:530, 200:360, 0] == 0
    return a[:, :259] if name.endswith("259") else a


@pytest.mark.parametrize("case", JBIGKIT, ids=lambda c: "%(drawing)s-%(options)02x-%(stripe)d" % c)
def test_jbig_is_what_jbig_kit_writes(case):
    """Fixtures made with JBIG-KIT, so this needs no program."""
    a = drawing(case["drawing"])
    theirs = base64.b64decode(case["data"])
    head = jbig.header(a.shape[1], a.shape[0], case["stripe"], case["mx"], options=case["options"])
    assert theirs[:20] == head and (R.jbig(head, theirs[20:]) == a).all()
    mine = jbig.encode(np.packbits(a, axis=1), a.shape[1], case["stripe"], case["options"], case["mx"])
    assert (R.jbig(head, mine) == a).all()
    if not case["mx"]:                                  # where the movable dot goes is each writer's own choice
        assert mine == theirs[20:]


@pytest.mark.skipif(not shutil.which("jbgtopbm"), reason="JBIG-KIT is not installed")
def test_jbig_kit_reads_it(tmp_path):
    for name in ("screen", "lines"):
        a = drawing(name)
        for options, mx in ((jbig.LRLTWO | jbig.TPBON, 0), (jbig.LRLTWO, 16), (jbig.TPBON, 16), (0, 0)):
            (tmp_path / "x.jbg").write_bytes(jbig.header(a.shape[1], a.shape[0], 128, mx, options=options)
                                             + jbig.encode(np.packbits(a, axis=1), a.shape[1], 128, options, mx))
            subprocess.run(["jbgtopbm", str(tmp_path / "x.jbg"), str(tmp_path / "x.pbm")], check=True, timeout=60)
            assert (np.asarray(Image.open(tmp_path / "x.pbm")) == ~a).all()


# ---------------------------------------------------------------- the same bytes as foo2zjs

def ours(name, sides, copies, width, height, count):
    lang, options, color = F.CASES[name][:3]
    pages = [as_page(F.picture(width, height, n, color), n + 1, count, back=sides != F.ONE and n % 2 == 1, color=color) for n in range(count)]
    return encode(make(lang, color, **options), pages, title="a job", user="someone", copies=copies, sides=sides)


@pytest.mark.parametrize("job", list(F.jobs()), ids=lambda j: F.key(*j))
def test_same_bytes_as_foo2zjs(monkeypatch, evidence, job):
    monkeypatch.setattr(HostLaser, "cut", lambda self, printer, media: F.CUT)
    monkeypatch.delattr(ZjStream, "cut")
    data = ours(*job)
    if shutil.which(F.CASES[job[0]][3]):                # at hand, so a difference can be seen and not only noticed
        assert F.clean(data) == F.clean(F.reference(None, *job))
    assert F.checksum(data) == REFERENCE[F.key(*job)]
    evidence(F.CASES[job[0]][0], "foo2zjs's own program (%s)" % F.CASES[job[0]][3], "the same bytes for the same dots", True)


# ---------------------------------------------------------------- whole pages, read back

def poster(width, height, color, n=0):
    """A page that shows at once when it is mirrored, turned, shifted or cut."""
    a = np.full((height, width, 3), 255, np.uint8)
    for i, (x, y, w, h) in enumerate(((150, 200, 900, 40), (width - 500, 220, 300, 30), (180, height - 400, 200, 60), (width // 2, height // 2, 60, 300))):
        a[y:y + h, x:x + w] = ((0, 0, 0), (255, 0, 0), (0, 0, 255), (0, 255, 0))[(i + n) % 4] if color else 0
    a[900:930, 400:600] = F.picture(900, 700, n, False)[500:530, 200:400]
    a[1000:1004, 300:310] = (255, 255, 0) if color else 0
    return a


def expected(a, clip, wide, color):
    left, top, right, bottom = clip
    out = {}
    for ink, plane in zip((C, M, Y, K), F.inks(a)):
        plane = plane[top:plane.shape[0] - bottom, left:plane.shape[1] - right]
        if color or ink == K:
            out[ink] = np.pad(plane, ((0, 0), (0, wide - plane.shape[1])))
    return out


WHOLE = [                                               # language, options, color, reader, the program of foo2zjs that reads it
    ("zjs", {"model": "1000"}, False, R.zjs, "zjsdecode"), ("zjs", {"model": "2300"}, True, R.zjs, "zjsdecode"),
    ("zjs", {"model": "1020"}, False, R.zjs, "zjsdecode"), ("zjs", {"model": "p1102"}, False, R.zjs, "zjsdecode"),
    ("zjs", {"model": "cp1025"}, True, R.zjs, "zjsdecode"), ("zjs", {"model": "2600"}, True, R.zjs, "zjsdecode"),
    ("xqx", {}, False, R.xqx, "xqxdecode"),
    ("qpdl", {"model": "300"}, True, R.qpdl, "qpdldecode"), ("qpdl", {"model": "600"}, False, R.qpdl, "qpdldecode"),
    ("qpdl", {"model": "310"}, True, R.qpdl, "qpdldecode"), ("qpdl", {"model": "620"}, True, R.qpdl, "qpdldecode"),
    ("hbpl", {}, True, R.hbpl, "hbpldecode"), ("hbpl", {}, False, R.hbpl, "hbpldecode"),
    ("lavaflow", {}, True, R.lavaflow, "lavadecode"), ("lavaflow", {"model": "2480"}, True, R.opl, "opldecode"),
    ("hiperc", {}, True, R.hiperc, "hipercdecode"), ("hiperc", {"model": "c810"}, False, R.hiperc, "hipercdecode"),
    ("oakt", {}, True, R.oakt, "oakdecode"), ("oakt", {"model": "km1635"}, False, R.oakt, "oakdecode"),
    ("slx", {}, True, R.slx, "slxdecode"), ("slx", {}, False, R.slx, "slxdecode")]


def read(reader, data, height):
    got = reader(data, height) if reader is R.qpdl else reader(data)
    return got if reader is R.slx else got[1]


@pytest.mark.parametrize("media", ["letter", "custom_card_90x60mm"])
@pytest.mark.parametrize("case", WHOLE, ids=lambda c: " ".join([c[0], *c[1].values(), "color" * c[2]]).strip())
def test_whole_pages_read_back(case, media, evidence):
    lang, options, color, reader, _ = case
    printer, m = make(lang, color, **options), lookup(media)
    enc = langs.get(lang)
    w, h = round(m.width * 600 / 2540), round(m.height * 600 / 2540)
    a = poster(w, h, color)
    across = enc.across(printer, m)
    clip = enc.cut(printer, m)
    count = 1 if media == "letter" else 2
    data = encode(printer, [as_page(a, 1, count, media, color=color), as_page(poster(w, h, color, 1), 2, count, media, color=color)][:count], title="t", user="u")
    sent = np.rot90(a, -1) if across else a
    sides = read(reader, data, sent.shape[0] - clip[1] - clip[3])
    assert len(sides) == count
    got = sides[0]["inks"]
    want = expected(sent, clip, got[K].shape[1], color)
    assert set(got) == set(want)
    for ink, dots in want.items():
        if lang == "oakt" and not across:
            dots = dots[:, ::-1]
        assert not got[ink][len(dots):].any() and (got[ink][:len(dots)] == dots).all(), ink
    if media == "letter":
        assert sides[0].get("paper", 1) in (enc.code(m), "na_letter_8.5x11in")
        evidence(lang, "separate readers for the format and for JBIG", "every dot of a Letter page is back in its place", False)


def bitmap(path):
    """The dots of a PBM file.  qpdldecode forgets the last band in the height it writes, so the file's own size counts."""
    with open(path, "rb") as f:
        head, size, dots = f.read().split(b"\n", 2)
    assert head == b"P4"
    wide = int(size.split()[0])
    row = -(-wide // 8)
    return np.unpackbits(np.frombuffer(dots, np.uint8, len(dots) // row * row).reshape(-1, row), axis=1)[:, :wide].astype(bool)


def decoded(program, data, folder):
    done = subprocess.run([program, "-d", "p"], input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=folder, timeout=300)
    return done, [bitmap(f) for f in sorted(glob.glob(os.path.join(str(folder), "p*.pbm")))]


@functools.lru_cache(maxsize=None)
def reads_its_own(program, lang):
    """Ubuntu's decoders come with another version of the JBIG code than they were written for, and some fall over with it."""
    name = next(n for n, case in F.CASES.items() if case[0] == lang and case[2])
    if not shutil.which(F.CASES[name][3]):
        return True                                     # there is nothing to try it with
    with tempfile.TemporaryDirectory() as folder:
        done, found = decoded(program, F.reference(None, name, F.ONE, 1, 904, 704, 1), folder)
    return done.returncode == 0 and len(found) == 4


@pytest.mark.parametrize("case", WHOLE, ids=lambda c: " ".join([c[0], *c[1].values(), "color" * c[2]]).strip())
def test_foo2zjs_reads_it(case, evidence, tmp_path):
    lang, options, color, _, program = case
    if not shutil.which(program):
        pytest.skip("%s is not installed" % program)
    falls_over = program == "opldecode"                 # after the first pictures, on the padding, and on foo2lava's own output too
    if lang != "xqx" and not falls_over and not reads_its_own(program, lang):
        pytest.skip("this %s cannot read the pages of foo2zjs either" % program)
    color = color and not falls_over
    printer, m = make(lang, color, **options), lookup("letter")
    a = poster(5100, 6600, color)
    enc = langs.get(lang)
    if enc.across(printer, m):
        a = np.rot90(a, -1)
    data = encode(printer, [as_page(poster(5100, 6600, color), color=color)], title="t", user="u")
    done, found = decoded(program, data, tmp_path)
    assert done.returncode == 0 or falls_over, done.stderr[-300:]
    want = expected(a, enc.cut(printer, m), found[0].shape[1], color)
    assert len(found) == len(want)
    for ink, dots in want.items():
        if lang == "oakt" and not enc.across(printer, m):
            dots = dots[:, ::-1]
        assert any((f[:len(dots)] == dots).all() and not f[len(dots):].any() for f in found), ink
    evidence(lang, "foo2zjs's own decoder (%s)" % program, "reads the page, every dot in its place", True)


# ---------------------------------------------------------------- two sides, copies, trays

@pytest.mark.parametrize("lang,options,turned", [
    ("zjs", {"model": "2300"}, True), ("zjs", {"model": "p1102"}, True), ("qpdl", {"model": "310"}, False), ("lavaflow", {}, True),
    ("lavaflow", {"model": "2480"}, True), ("hiperc", {}, True), ("oakt", {}, False)])
def test_backs_are_the_right_way_up(lang, options, turned):
    """A page of a book lies upside down behind the front, seen from the edge that goes in first."""
    reader = {"zjs": R.zjs, "qpdl": R.qpdl, "lavaflow": R.opl if options else R.lavaflow, "hiperc": R.hiperc, "oakt": R.oakt}[lang]
    printer = make(lang, **options)
    assert langs.get(lang).two_sided(printer)
    m = lookup("custom_card_90x60mm")
    w, h = round(m.width * 600 / 2540), round(m.height * 600 / 2540)
    pages = [as_page(poster(w, h, False, n), n + 1, 3, m.name, n == 1, False) for n in range(3)]
    clip = langs.get(lang).cut(printer, m)
    for sides in (LONG_EDGE, SHORT_EDGE):
        got = read(reader, encode(printer, pages, sides=sides, title="t", user="u"), h - clip[1] - clip[3])
        if options.get("model") == "p1102":             # it prints the back of each sheet first, and so it needs whole sheets
            assert len(got) == 4 and not got[2]["inks"][K].any()
            got = [got[1], got[0], got[3]]
        assert len(got) == 3
        for n, side in enumerate(got):
            a = poster(w, h, False, n)
            if n == 1 and turned and sides == LONG_EDGE:
                a = a[::-1, ::-1]
            want = expected(a, clip, side["inks"][K].shape[1], False)[K]
            assert (side["inks"][K][:len(want)] == (want[:, ::-1] if lang == "oakt" else want)).all(), (sides, n)


def test_a_sheet_that_goes_in_sideways_is_flipped_over_its_other_edge():
    printer, m = make("oakt", model="km1635"), lookup("letter")
    assert langs.get("oakt").across(printer, m) and not langs.get("oakt").across(printer, lookup("iso_a3_297x420mm"))
    printer = make("hiperc", model="c810")
    clip = langs.get("hiperc").cut(printer, m)
    pages = [as_page(poster(5100, 6600, False, n), n + 1, 2, back=n == 1, color=False) for n in range(2)]
    for sides in (LONG_EDGE, SHORT_EDGE):
        back = read(R.hiperc, encode(printer, pages, sides=sides), 0)[1]["inks"][K]
        want = expected(np.rot90(poster(5100, 6600, False, 1), 1 if sides == SHORT_EDGE else -1), clip, back.shape[1], False)[K]
        assert (back[:len(want)] == want).all()


@pytest.mark.parametrize("lang,options", [("zjs", {"model": "1020"}), ("zjs", {"model": "2600"}), ("zjs", {"model": "cp1025"}), ("xqx", {}), ("hbpl", {}), ("slx", {})])
def test_printers_without_a_two_sided_unit_say_so(lang, options):
    """And a job that asks for it comes out on one side of each sheet instead of failing."""
    from printglot.ipp.server import Offer
    from printglot.pipeline import translate
    printer = make(lang, **options)
    printer.duplex = True
    assert not langs.get(lang).two_sided(printer) and not Offer(printer).duplex
    asked = b"".join(translate(printer, os.path.join(HERE, "fixtures", "sample.pdf"), "application/pdf", JobOptions(sides=LONG_EDGE, page_ranges=[(1, 1)])))
    plain = b"".join(translate(printer, os.path.join(HERE, "fixtures", "sample.pdf"), "application/pdf", JobOptions(sides=ONE_SIDED, page_ranges=[(1, 1)])))
    assert F.checksum(asked) == F.checksum(plain)


def test_only_languages_that_can_offer_two_sides():
    from printglot.ipp.server import Offer
    for enc in langs.everything():
        if enc.id not in ("ppd", "system"):
            p = make(enc.id)
            p.duplex = True
            assert Offer(p).duplex == bool(enc.two_sided(p)), enc.id


@pytest.mark.parametrize("lang,options,reader", [
    ("zjs", {"model": "1000"}, R.zjs), ("zjs", {"model": "2600"}, R.zjs), ("qpdl", {}, R.qpdl), ("lavaflow", {}, R.lavaflow), ("oakt", {}, R.oakt), ("slx", {}, R.slx)])
def test_copies_and_trays(lang, options, reader):
    page = as_page(poster(2126, 1417, False), media="custom_card_90x60mm", color=False)
    clip = langs.get(lang).cut(make(lang, **options), page.media)
    got = read(reader, encode(make(lang, tray=3, **options), [page], copies=7), 1417 - clip[1] - clip[3])
    assert len(got) == 1 and got[0]["copies"] == 7 and got[0]["tray"] == 3


@pytest.mark.parametrize("lang,options,reader", [("xqx", {}, R.xqx), ("lavaflow", {"model": "2480"}, R.opl)])
def test_formats_without_a_copy_counter_send_the_pages_again(lang, options, reader):
    pages = [as_page(poster(2126, 1417, False, n), n + 1, 2, "custom_card_90x60mm", color=False) for n in range(2)]
    got = read(reader, encode(make(lang, **options), pages, copies=3), 0)
    first = [bool((side["inks"][K] == got[0]["inks"][K]).all()) for side in got]
    assert first == [True] * 3 + [False] * 3


# ---------------------------------------------------------------- the rest

@pytest.mark.parametrize("lang", HOSTED)
def test_names_cannot_give_the_printer_orders(lang):
    page = as_page(poster(2126, 1417, False), media="custom_card_90x60mm", color=False)
    nasty = 'x"\r\n@PJL SET PASSWORD=1\r\n\x1b%-12345X;Event=EndOfJob;\x00\u202e' + "y" * 500
    data = encode(make(lang), [page], title=nasty, user=nasty)
    assert b"\n@PJL SET PASSWORD" not in data and data.count(R.UEL) == encode(make(lang), [page], title="t", user="u").count(R.UEL)


@pytest.mark.parametrize("lang", HOSTED)
def test_draft_saves_toner(lang):
    """A setting of the printer where there is one, fewer dots where there is none."""
    page = as_page(poster(2126, 1417, False), media="custom_card_90x60mm", color=False)
    assert F.clean(encode(make(lang), [page], quality=3)) != F.clean(encode(make(lang), [page], quality=4))


@pytest.mark.parametrize("lang", HOSTED)
def test_nothing_printed_is_still_a_page(lang):
    blank = as_page(np.full((1417, 2126, 3), 255, np.uint8), media="custom_card_90x60mm")
    reader = {"zjs": R.zjs, "xqx": R.xqx, "qpdl": R.qpdl, "hbpl": R.hbpl, "lavaflow": R.lavaflow, "hiperc": R.hiperc, "oakt": R.oakt, "slx": R.slx}[lang]
    enc = langs.get(lang)
    clip = enc.cut(make(lang), blank.media)
    got = read(reader, encode(make(lang, enc.color_mode is not None), [blank]), 1417 - clip[1] - clip[3])
    assert len(got) == 1 and set(got[0]["inks"]) == {K} and not got[0]["inks"][K].any()
    encode(make(lang), [])                              # and a job without pages is no crash


def test_other_resolutions_are_refused():
    page = Page(Image.new("1", (850, 1100), 1), 100, 100, lookup("letter"), 1, 1)
    with pytest.raises(ValueError, match="600"):
        encode(make("xqx"), [page])


def test_paper_sizes_are_offered():
    for lang in HOSTED:
        names = langs.get(lang).media_names
        assert {"na_letter_8.5x11in", "iso_a4_210x297mm"} <= set(names)
        for name in names:
            left, top, right, bottom = langs.get(lang).edges(make(lang), lookup(name))
            assert 0 < left < 800 and 0 < top < 800 and 0 < right < 800 and 0 < bottom < 800
