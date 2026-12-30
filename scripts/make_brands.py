"""Writes docs/brands.md: every brand the guide knows, and how often the guide is right.

    python scripts/make_brands.py                      write the page from docs/brands.json
    python scripts/make_brands.py --database DIR       measure again first, against a checkout of
                                                       https://github.com/OpenPrinting/foomatic-db

The OpenPrinting database lists the languages and drivers that people and makers have
reported for about 6,000 printers.  It is GPL software and is not part of Printglot:
only the counts below are kept.
"""
import argparse
import collections
import json
import pathlib
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from printglot import __version__, guide, langs             # noqa: E402

# What a driver's name in the database says about the language of the printers it is listed for.
DRIVERS = [
    (r"^(ljet|lj4dith|lj5gray|laserjet|hl1250|pcl5|cljet5|hpijs-pcl5)", "pcl5"),
    (r"^pxl(mono|color)", "pclxl"), (r"^pcl6", "pclxl"), (r"^postscript", "postscript"), (r"^pdf-", "pdf"),
    (r"^(pcl3|hpdj|deskjet|djet500|cdj(5[05]0|670|690|850|88|890|1600)|hpijs-pcl3|dj505j)", "pcl3"),
    (r"^epson-escpr", "escpr"), (r"^(stcolor|st[cp]\w*\.upp|st6?\d+\w*\.upp|st800|mj\d+c|mj700|pm\d+\w*\.upp)", "escp2"),
    (r"^(lq850|ap3250|necp|epson$)", "escp24"), (r"^(eps9|epson$)", "escp9"), (r"^(ibmpro|okiibm|jetp3852|bj10)", "proprinter"),
    (r"^(iw(hi|lo|lq)|appledmp|m8510)$", "imagewriter"), (r"^dnj(650|750)", "hprtl"), (r"^pbm2lwxl", "dymo"), (r"^ptouch", "ptouch"), (r"^ptouch", "brother_ql"),
    (r"^foo2(zjs|hp$)|^pbmtozjs", "zjs"), (r"^foo2xqx", "xqx"), (r"^foo2qpdl", "qpdl"), (r"^foo2hbpl2", "hbpl"), (r"^foo2lava", "lavaflow"),
    (r"^foo2hiperc", "hiperc"), (r"^foo2oak", "oakt"), (r"^foo2slx", "slx")]
TOKENS = [
    (r"^(PCLXL|PCL6|PXL|XL$)", "pclxl"), (r"^(POSTSCRIPT|PS[23]?$|BR-?SCRIPT|KPDL)", "postscript"), (r"^PCL3", "pcl3"),
    (r"^ESCPR", "escpr"), (r"^ESC/?PL?2", "escp2"), (r"^ZPL", "zpl"), (r"^EPL", "epl2")]
# Label brands looked up by hand: (brand, model, what the page says, whose page, link).
LOOKED_UP = [
    ("Argox", "CP-2140EX Pro", "PPLA, PPLB, PPLZ", "maker", "https://www.argox.com/docfile/brochure/CP-2140EX%20Pro%20brochure%20en%20v2.4.pdf"),
    ("Arkscan", "2054N", "TSPL, EPL, ZPL, DPL", "maker",
     "https://www.arkscan.com/product/shipping-label-printer/shipping-label-printer/2054n-thermal-shipping-label-printer"),
    ("Bixolon", "XL5-40", "SLCS, BPL-Z (ZPL II), BPL-E (EPL)", "maker", "https://www.bixolon.com/_upload/product/BR_XL5-40_EN_JAN22_V1[0].pdf"),
    ("Citizen", "CL-S521", "ZPL II, Datamax, switches by itself", "maker", "https://www.citizen-systems.com/en/products/printer/label/cl-s521/"),
    ("GoDEX", "EZ2250i", "EZPL, GEPL, GZPL, switches by itself", "maker's manual",
     "https://www.koncept-l.pl/file/19841/godex-ez2250i-ez2350i-user-manual-en.pdf"),
    ("Honeywell", "PC42t", "ESim (EPL), ZSim (ZPL II), DPL, Direct Protocol", "maker",
     "https://sps.honeywell.com/us/en/products/productivity/printers/desktop/pc42t-desktop-thermal-transfer-barcode-printer"),
    ("iDPRT", "SP410", "TSPL", "maker", "https://hr.idprt.com/Products/4x6-Shipping-Label-Printer.html"),
    ("Munbyn", "ITPP941", "TSPL", "maker", "https://pos.munbyn.com/munbyn-itpp941-series-thermal-label-printer"),
    ("Polono", "PL60", "TSPL (it is an HPRT N41 inside)", "a programmer who wrote a driver for it",
     "https://dans-blog.pages.dev/articles/writing-a-printer-driver-in-javascript.html"),
    ("Postek", "all", "PPLE; its N, q, Q, D and GW commands match EPL2", "maker's manual", "https://www.manualslib.com/manual/923085/Postek-Pple.html"),
    ("Rollo", "X1038", "TSPL", "the LPrint driver", "https://github.com/michaelrsweet/lprint"),
    ("Xprinter", "XP-420B", "TSPL, EPL, ZPL, DPL", "a shop", "https://egyptlaptop.com/xprinter-xp-420b-barcode-printer"),
]
ALIKE = {"EPSON": "Epson", "Apollo": "HP", "Minolta QMS": "Minolta", "KONICA MINOLTA": "Konica Minolta", "Dymo-CoStar": "Dymo"}


def facts(where):
    """(brand, model, languages it accepts, names of the drivers listed) for every printer in the database."""
    source = pathlib.Path(where) / "db" / "source"
    drivers = collections.defaultdict(set)
    for f in sorted((source / "driver").glob("*.xml")):
        d = ET.parse(f).getroot()
        for p in d.iter("printer"):
            if p.findtext("id"):
                drivers[p.findtext("id")].add(d.findtext("name") or "")
    for f in sorted((source / "printer").glob("*.xml")):
        r = ET.parse(f).getroot()
        inkjet = r.find("mechanism/inkjet") is not None
        takes = set()
        for tag in (r.find("lang") if r.find("lang") is not None else []):
            level = (tag.get("level") or "").upper()
            if tag.tag in ("postscript", "pdf"):
                takes.add(tag.tag)
            elif tag.tag == "hpgl2":
                takes.add("hprtl")
            elif tag.tag == "escp":                          # some kind of ESC/P; the database does not say which
                takes |= {"escp2", "escpr"} if inkjet else {"escp9", "escp24", "escp2"}
            elif tag.tag == "pcl":
                takes |= {"pclxl", "pcl5"} if "6" in level else {"pcl3"} if level.startswith("3") else {"pcl5"} \
                    if level or not inkjet else set()
        for token in re.split(r"[,;\s]+", " ".join(e.text or "" for e in r.iter("commandset")).upper()):
            takes |= {lang for pattern, lang in TOKENS if re.match(pattern, token)}
            if re.match(r"^(PCL5|PCL4|PCL$|MPCL)", token):
                takes.add("pcl3" if inkjet else "pcl5")
        mine = drivers[r.get("id")] | ({r.findtext("driver")} if r.findtext("driver") else set())
        for name in mine:
            takes |= {lang for pattern, lang in DRIVERS if re.match(pattern, name.lower())}
        yield (r.findtext("make") or "").strip(), (r.findtext("model") or "").strip(), takes, {name.lower() for name in mine}


def judge(answer, takes, drivers):
    """True or False, or None when the database itself has nothing to compare with."""
    if not takes and not drivers:
        return None
    if answer is None:
        return False
    if not takes:
        return not answer.languages
    return bool(set(answer.languages) & takes)


def measure(where, only=lambda brand, model: True, lookup=guide.lookup):
    rows = [r for r in facts(where) if only(r[0], r[1])]
    brands = collections.defaultdict(collections.Counter)
    for brand, model, takes, drivers in rows:
        c = brands[ALIKE.get(brand, brand)]
        c["models"] += 1
        kind = "own" if takes & set(langs.LANGUAGES) else "borrowed" if drivers else "neither"
        c[kind] += 1
        answer = lookup("%s %s" % (brand, model))
        device = answer.device.lower() if answer and kind != "own" else ""
        if device:                                           # Ghostscript has a driver, so it prints on any system
            c["ghostscript"] += 1
            c["ghostscript_windows"] += guide.on_windows_too(answer.device)
            c["ghostscript_listed"] += device in drivers or device.replace(".upp", "") in drivers
        verdict = judge(answer, takes, drivers)
        if verdict is not None:
            c["judged"] += 1
            c["right"] += verdict
    total = collections.Counter()
    for c in brands.values():
        total.update(c)
    return dict(total, brands={b: dict(c) for b, c in sorted(brands.items(), key=lambda x: (-x[1]["models"], x[0].lower()))})


def save(path, text):
    """The same bytes on every system: UTF-8, and lines that end in one character."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def row(*cells):
    return "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"


def page(m):
    n, k = guide.count(), len(m["brands"])
    out = ["# Brands and models", "",
           "Made by `python scripts/make_brands.py` for version %s." % __version__, "",
           "`printglot find BRAND MODEL` tells you what a printer speaks, or whose driver it needs, from its name alone. It knows "
           "%d brands. When a printer says itself which languages it takes, that comes first, and the guide only fills in the rest." % n, "",
           "## Checked against a public list", "",
           "The [OpenPrinting database](https://github.com/OpenPrinting/foomatic-db) lists %s printers from %d brands, with the "
           "languages and drivers people have reported for them. This was measured with its state of %s. It has few label or receipt "
           "printers." % (format(m["models"], ","), k, m["state"]), "",
           "- **%s models (%.1f%%)** take a language Printglot writes by itself." % (format(m["own"], ","), 100 * m["own"] / m["models"]),
           "- **%s (%.1f%%)** use a private format, so Printglot borrows an existing driver. It finds an installed one by itself on "
           "Linux." % (format(m["borrowed"], ","), 100 * m["borrowed"] / m["models"]),
           "- **%s (%.1f%%)** have no working driver in that database at all." % (m["neither"], 100 * m["neither"] / m["models"]),
           "- Of those last two groups together, **%d** have a driver inside Ghostscript, so they print from Linux and from a Mac without "
           "any other driver. **%d** of them print from Windows too. The usual Ghostscript for Windows comes without the drivers for the "
           "rest. The database names the same driver for %d of the %d. The others are lasers for Japan and a few more, where Ghostscript "
           "itself names the model." % (m["ghostscript"], m["ghostscript_windows"], m["ghostscript_listed"], m["ghostscript"]),
           "- The guide is right for **%s of %s (%.1f%%)**. Right means that a language it names is listed for that model, or that it "
           "rightly says a borrowed driver is needed." % (
               format(m["right"], ","), format(m["judged"], ","), 100 * m["right"] / m["judged"]),
           "- The rules were written while looking at one half of the list. On the other half, before anything was corrected with it, "
           "they were right for **%s of %s (%.1f%%)**. That is the fairer figure for a model nobody has checked." % (
               format(m["unseen"]["right"], ","), format(m["unseen"]["judged"], ","), 100 * m["unseen"]["right"] / m["unseen"]["judged"]),
           "", row("Brand", "Models", "Own language", "Borrowed driver", "Neither", "Guide right"), row("---", *["---:"] * 5)]
    for b, c in m["brands"].items():
        out.append(row(b, c["models"], c.get("own", 0), c.get("borrowed", 0), c.get("neither", 0),
                       "%d of %d" % (c.get("right", 0), c["judged"]) if c.get("judged") else "nothing to compare"))
    groups = collections.defaultdict(list)
    listed = {ALIKE.get(b, b).lower() for b in m["brands"]} | {x[0].lower() for x in LOOKED_UP}
    for b in guide.BRANDS:
        if b.lower() in listed or b in ("Generic", "Embosser"):
            continue
        a = guide._KNOWN.get(b)
        if a is None:
            a = next((x for pattern, x in guide.RULES[b] if not pattern), guide.RULES[b][-1][1])
        some = next((x for _, x in guide.RULES.get(b, ()) if x.languages), None)
        if some and not a.languages and not a.driver:            # only some of its models can be reached
            what = " or ".join(langs.get(x).title for x in some.languages[:2]) + ", but not for every model"
        else:
            why = a.note.split(". ")[0].rstrip(".")
            what = " or ".join(langs.get(x).title for x in a.languages[:2]) or (
                "a borrowed driver" if a.driver else "not possible: " + why[:1].lower() + why[1:])
        groups[what].append(b)
    out += ["", "## Label printers looked up by hand", "",
            "The database has almost no label printers, so one model of each of these %d brands was looked up. Each page agrees with the "
            "guide." % len(LOOKED_UP), "", row("Brand", "Model", "Languages on the page", "Whose page"), row(*["---"] * 4)]
    for brand, model, says, who, link in LOOKED_UP:
        out.append(row(brand, model, says, "[%s](%s)" % (who[0].upper() + who[1:], link)))
    out += ["", "## Not checked", "",
            "These brands are in neither list above. Their answers come from how these families usually work. Treat them as a good "
            "first guess.", "",
            row("Usual answer", "Brands"), row("---", "---")]
    for what, names in sorted(groups.items(), key=lambda x: (x[0].startswith("not possible"), -len(x[1]))):
        out.append(row(what[0].upper() + what[1:], ", ".join(sorted(names, key=str.lower))))
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Write docs/brands.md")
    ap.add_argument("--database", help="a checkout of github.com/OpenPrinting/foomatic-db")
    ap.add_argument("--state", help="its date and commit, when it is a copy without its history")
    a = ap.parse_args()
    store = ROOT / "docs" / "brands.json"
    if a.database:
        new = measure(a.database)
        new["state"] = a.state or subprocess.run(["git", "-C", a.database, "log", "-1", "--format=%cs, commit %h"], capture_output=True,
                                                 text=True).stdout.strip() or "an unknown date"
        new["unseen"] = json.loads(store.read_text(encoding="utf-8"))["unseen"] if store.exists() else {}
        save(store, json.dumps(new, indent=1) + "\n")
    text = page(json.loads(store.read_text(encoding="utf-8")))
    save(ROOT / "docs" / "brands.md", text)
    print("docs/brands.md:", re.sub(r"\*\*", "", re.search(r"- \*\*(.*?)\*\* take", text).group(1)), "take a language Printglot writes")
