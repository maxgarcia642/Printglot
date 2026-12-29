"""Odd pages with odd settings, in every language.

A one-dot picture, a page a meter long, tape set as wide as a sheet, a resolution the printer
does not have, settings that are words where numbers belong.  Nothing may break: a job either
comes out as bytes or is refused with a plain message (a PrintglotError).  The tests try a few
jobs per language (test_hostile_input.py); for a long run:

    python3 tests/odd_pages.py [language ...] [--n 40] [--seed 1]
"""
import collections
import os
import random
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "src"), HERE]

from PIL import Image, ImageDraw                        # noqa: E402

from printglot import langs, textpdf                    # noqa: E402
from printglot.config import Printer                    # noqa: E402
from printglot.errors import PrintglotError             # noqa: E402
from printglot.media import lookup                      # noqa: E402
from printglot.page import JobOptions                   # noqa: E402
from printglot.pipeline import print_file               # noqa: E402

found = collections.OrderedDict()
refused = collections.Counter()
made = collections.Counter()


def picture(rnd, path):
    w, h = rnd.choice(((1, 1), (7, 3), (8, 8), (9, 1), (1, 900), (640, 1), (203, 203), (577, 311), (1200, 1800), (2551, 3301), (31, 4000)))
    mode = rnd.choice(("1", "L", "RGB", "RGBA", "P", "LA", "CMYK"))
    kind = rnd.choice(("white", "black", "noise", "lines", "edge"))
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    if kind == "black":
        d.rectangle([0, 0, w, h], fill="black")
    elif kind == "noise":
        img = Image.frombytes("RGB", (w, h), bytes(rnd.getrandbits(8) for _ in range(min(w * h * 3, 30000))) * (w * h * 3 // min(w * h * 3, 30000) + 1))
    elif kind == "lines":
        for y in range(0, h, 7):
            d.line([0, y, w, y], fill=rnd.choice(("black", "red", "#3366ff")))
    elif kind == "edge":
        d.rectangle([0, 0, w - 1, h - 1], outline="black")
        d.point([(0, 0), (w - 1, h - 1), (w - 1, 0), (0, h - 1)], fill="black")
    img = img.convert(mode)
    fmt = rnd.choice(("PNG", "PNG", "JPEG", "TIFF", "BMP", "GIF"))
    if fmt in ("JPEG", "BMP") and mode in ("RGBA", "LA", "P", "1", "CMYK") or fmt == "GIF" and mode in ("CMYK", "RGBA", "LA") or \
            fmt == "PNG" and mode == "CMYK" or fmt == "BMP" and mode == "LA":
        img = img.convert("RGB")
    img.save(path, fmt)
    return "%s %dx%d %s %s" % (fmt, w, h, mode, kind)


def text_pdf(rnd, path):
    words = ["Printglot", "été", "x" * 90, "", "1234567890", "ÄÖÜ ß €", "tab\there", "form\ffeed", "日本語", "🙂", "end"]
    text = "\n".join(" ".join(rnd.choice(words) for _ in range(rnd.randrange(0, 12))) for _ in range(rnd.choice((0, 1, 3, 70, 200))))
    m = lookup(rnd.choice(("letter", "a4", "na_index-4x6_4x6in", "iso_a6_105x148mm")))
    with open(path, "wb") as f:
        f.write(textpdf.build(text, m))
    return "PDF text %d chars on %s" % (len(text), m.name)


def one(rnd, lang, tmp):
    src = os.path.join(tmp, "in")
    out = os.path.join(tmp, "out")
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    what = text_pdf(rnd, src) if lang.text_only or rnd.random() < .3 else picture(rnd, src)
    names = list(lang.media_names) or ["na_letter_8.5x11in", "iso_a4_210x297mm", "na_index-4x6_4x6in", "iso_a6_105x148mm", "na_legal_8.5x14in"]
    odd = ["roll_80mm", "roll_58mm", "roll_12mm", "roll_300mm", "30x30mm", "300x3000mm", "4x6", "2x1", "iso_a3_297x420mm", "3x3mm"]
    dpi = rnd.choice((None, None, None, 75, 150, 203, 300, 360, 600, [360, 180], [240, 216], [600, 300], 40))
    opts = {}
    for k in lang.options:
        if rnd.random() < .5:
            opts[k] = rnd.choice((0, 1, 2, 15, 30, 99, -1, "x", "", "1e999", "nan", True, False, "yes", "no", 3.5, "24", "auto", "cut", "none", "full",
                                  "diffuse", "threshold", "cluster", "continuous", "gap", "mark", 100000, "A", "b", "zz9", [1], {"a": 1}, None))
    try:
        p = Printer("x", "X", "file://" + out + "/", lang.id, dpi=dpi, color=rnd.choice((None, True, False)), duplex=rnd.choice((None, True, False)),
                    media=rnd.choice([None] + names + odd[:4]), options=opts).check()
        job = JobOptions(title=rnd.choice(("Job", "", "é/\\..", "CON", "x" * 300)), copies=rnd.choice((1, 1, 2, 3)),
                         sides=rnd.choice(("one-sided", "one-sided", "two-sided-long-edge", "two-sided-short-edge")),
                         media=lookup(rnd.choice(names + odd)).name if rnd.random() < .7 else None, color=rnd.choice(("auto", "color", "monochrome")),
                         quality=rnd.choice((3, 4, 5)), scaling=rnd.choice(("auto", "fit", "fill", "none", "auto-fit")),
                         orientation=rnd.choice((3, 3, 4, 5, 6)), page_ranges=rnd.choice(([], [], [(1, 1)], [(2, 9)], [(1, 2), (5, 5)])),
                         media_type=rnd.choice(("stationery", "labels", "photographic-glossy", "continuous", "x" * 80)))
    except PrintglotError:
        return
    desc = "%s | dpi=%r media=%r/%r opts=%r sides=%s copies=%d scaling=%s orient=%d ranges=%r" % (
        what, dpi, p.media, job.media, opts, job.sides, job.copies, job.scaling, job.orientation, job.page_ranges)
    try:
        print_file(p, src, job)
        made[lang.id] += 1
        files = [f for f in os.listdir(out) if not f.endswith(".part")]
        if not files or not all(os.path.getsize(os.path.join(out, f)) for f in files):
            raise RuntimeError("no output file (%r)" % files)
    except PrintglotError as e:
        refused[(lang.id, type(e).__name__, str(e)[:70])] += 1
    except MemoryError:
        refused[(lang.id, "MemoryError", "")] += 1
    except Exception as e:
        tb = traceback.extract_tb(e.__traceback__)
        where = next((f for f in reversed(tb) if "/printglot/src/" in f.filename), tb[-1])
        key = (lang.id, type(e).__name__, os.path.basename(where.filename), where.lineno)
        if key not in found:
            found[key] = (str(e)[:100], desc)


OWN = [x.id for x in langs.everything() if x.id not in ("system", "ppd", "ghostscript")]     # those three hand the page to another program


def run(language: str, jobs: int, seed: int = 1) -> None:
    tmp = tempfile.mkdtemp(prefix="odd-")
    try:
        rnd = random.Random("%s-%d" % (language, seed))
        for _ in range(jobs):
            one(rnd, langs.get(language), tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    args = sys.argv[1:]
    n, seed = 40, 1
    for flag in ("--n", "--seed"):
        if flag in args:
            v = int(args[args.index(flag) + 1])
            del args[args.index(flag):args.index(flag) + 2]
            n, seed = (v, seed) if flag == "--n" else (n, v)
    for language in args or OWN:
        run(language, n, seed)
        print("%-10s made %3d" % (language, made[language]), flush=True)
    for (lang, kind, where, line), (text, desc) in found.items():
        print("FOUND %-9s %-16s %s:%d  %s\n      %s" % (lang, kind, where, line, text, desc[:400]))
    print("--- refusals (most common)")
    for (lang, kind, text), n in refused.most_common(40):
        print("%4d %-9s %-14s %s" % (n, lang, kind, text))
