"""The printglot command."""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import sys
import textwrap
import threading
from typing import Any

from . import PRODUCT, __version__, doctor, firmware, langs, mdns
from .app import PORT, App, page_ranges
from .config import Store
from .discovery import discover, identify, probe
from .errors import REFUSED, PrintglotError
from .guide import find
from .langs import external
from .page import LONG_EDGE, ONE_SIDED, SHORT_EDGE, JobOptions
from .render import sniff
from .transports import transports

_SIDES = {"1": ONE_SIDED, "2": LONG_EDGE, "2-short": SHORT_EDGE}


def _options(items):
    out = {}
    for item in items or []:
        k, eq, v = item.partition("=")
        if not eq or not k.strip():
            raise PrintglotError("Write options as name=value, for example --option cut=false")
        out[k.strip()] = v.strip()
    if out.get("firmware"):                             # the service runs in another folder, so it needs the whole path
        out["firmware"] = os.path.abspath(os.path.expanduser(out["firmware"]))
        firmware.read(out["firmware"])                  # says so now when it is not a firmware file
    return out


def _dpi(text):
    if text is None:
        return None
    a, x, b = text.lower().partition("x")
    try:
        return [int(a), int(b)] if x else int(a)
    except ValueError:
        raise PrintglotError("Write the resolution as 300 or 120x72.")


def _yes(text):
    return None if text is None else text.lower() in ("yes", "true", "on", "1")


def _papers(text):
    return None if text is None else [w.strip() for w in text.split(",") if w.strip()]


def _job(a) -> JobOptions:
    o = JobOptions(title=a.title or os.path.splitext(os.path.basename(a.file))[0], user=os.environ.get("USER") or
                   os.environ.get("USERNAME") or "me", copies=a.copies, sides=_SIDES[a.sides], color=a.color,
                   scaling=a.scaling, quality={"draft": 3, "normal": 4, "high": 5}[a.quality])
    if a.pages:
        o.page_ranges = page_ranges(a.pages)
    if a.media:
        from .media import lookup
        try:
            o.media = lookup(a.media).name
        except ValueError as e:
            raise PrintglotError(str(e))
    return o


def _table(rows, heads):
    rows = [[str(c) if c is not None else "" for c in r] for r in rows]
    w = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(heads)]
    line = "  ".join("%%-%ds" % min(x, 60) for x in w)
    print((line % tuple(heads)).rstrip())
    print((line % tuple("-" * min(x, 60) for x in w)).rstrip())
    for r in rows:
        print((line % tuple(r)).rstrip())


# ---------------------------------------------------------------- commands

def c_serve(a):
    app = App(a.home, a.port, a.share, not a.no_bonjour, quiet=not a.verbose,
              tls=(a.cert, a.key) if a.cert and a.key else None, bind=a.bind)
    app.start(a.raw, a.lpd, a.folder, a.folder_printer)
    here = "localhost:%d" % app.port
    print("%s %s is running." % (PRODUCT, __version__))
    print("  Control page:  http://localhost:%d" % app.port)
    if app.share:
        print("  Shared with this network%s." % (" and announced over Bonjour" if app.responder else ""))
        if not app.store.settings.get("no_print_page"):
            print("  Phones print from:  %s" % app.print_page())
    else:
        print("  Only this computer can print. Add --share to let phones and other computers in.")
    for p in app.store.all():
        print("  %-22s %s" % (p.name[:22], app.service.printer_uri(p, host=here)))
    if not app.store.all():
        print("  No printers yet. Open the control page, or run: printglot discover")
    left = sum(1 for j in app.spooler.jobs() if not j.done)
    if left:
        print("  Still waiting from last time, and printing now: %d job%s" % (left, "" if left == 1 else "s"))
    stop = threading.Event()
    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, lambda *_: stop.set())
    while not stop.wait(1):
        pass
    print("Stopping.")
    app.stop()


def c_discover(a):
    print("Looking for printers..." if not a.json else "", end="\n" if not a.json else "", file=sys.stderr)
    found = probe(a.host) if a.host else discover(a.seconds)
    if a.json:
        print(json.dumps(found, indent=2))
        return
    if mdns.refused:
        print(REFUSED)
    elif not found:
        print("Nothing found. Check that the printer is on and on the same network, or give its address: "
              "printglot discover --host 192.168.1.20")
    for n, e in enumerate(found, 1):
        print("%d. %s   (%s)" % (n, e["name"], e["source"]))
        print("   %s" % e["uri"])
        if e["language"]:
            print("   Language: %s, because %s" % (e.get("language_title") or langs.get(e["language"]).title, e["why"]))
            print('   Add it:   printglot add "%s" "%s"' % (e["name"], e["uri"]))
        elif e.get("installed_driver"):
            print("   Its format is private, and a driver for it is installed: %s" % e["installed_driver"])
            print('   Add it:   printglot add "%s" "%s"' % (e["name"], e["uri"]))
        elif e.get("driver_needed"):
            print("   %s%s" % (e["why"], " Borrow a driver: %s." % e["driver"] if e.get("driver") else ""))
            print("   Find one: printglot drivers %s" % e["name"])
        else:
            print("   Language not known: %s. Pick one with --language." % e["why"])


def c_add(a):
    app = App(a.home, 0)
    opts = _options(a.option)
    p = app.add(a.uri, a.name, a.language, a.model, id=a.id, media=a.media, media_ready=_papers(a.loaded), dpi=_dpi(a.dpi),
                color=_yes(a.color), options=opts, location=a.location, **({"duplex": _yes(a.duplex)} if a.duplex else {}))
    print("Added '%s' as %s, %s." % (p.name, p.id, "using the driver " + p.options["driver"] if p.options.get("driver") else
                                     "speaking " + langs.get(p.language).title))
    print("Print a test page:  printglot test %s" % p.id)


def c_list(a):
    ps = Store(a.home).all()
    if a.json:
        print(json.dumps([p.__dict__ for p in ps], indent=2))
    elif ps:
        _table([[p.id, p.name, langs.get(p.language).title, p.uri] for p in ps], ["ID", "Name", "Language", "Connection"])
    else:
        print("No printers yet. Run: printglot discover")


def c_set(a):
    app = App(a.home, 0)
    f = {k: v for k, v in (("name", a.name), ("uri", a.uri), ("language", a.language), ("media", a.media),
                           ("media_ready", _papers(a.loaded)), ("dpi", _dpi(a.dpi)), ("color", _yes(a.color)),
                           ("duplex", _yes(a.duplex)), ("location", a.location)) if v is not None}
    if a.option:
        f["options"] = dict(app.store.need(a.id).options, **_options(a.option))
        f["options"] = {k: v for k, v in f["options"].items() if v != ""}
    app.edit(a.id, f)
    print("Saved.")


def c_remove(a):
    App(a.home, 0).remove(a.id)
    print("Removed %s." % a.id)


SETTINGS = {
    "default": ("name", "The printer that is used when an address names none."),
    "office_from_network": ("yes/no", "Open office documents and web pages that other devices send, with LibreOffice on this computer."),
    "strict_users": ("yes/no", "Only the person who sent a job may cancel it."),
    "no_print_page": ("yes/no", "Switch off the page from which other devices print in their browser. They can still add the printers."),
    "allowed_hosts": ("names", "Other names this computer is reached by, with commas between them, when the control page says to "
                               "open it as http://localhost."),
    "announce_mopria": ("yes/no", "Tell Windows that this is a Mopria printer. It is not certified; see docs/testing.md."),
    "remote_admin": ("yes/no", "Let other computers on the network change printers. There is no password, so anyone there can."),
}


def c_setting(a):
    """The service's own settings.  A running service takes a change at once, without a restart."""
    store = Store(a.home)
    if not a.name:
        for name, (kind, text) in SETTINGS.items():
            value = store.settings.get(name)
            shown = "yes" if value is True else "no" if value is False else ", ".join(value) if isinstance(value, list) else value
            print("%-20s %-10s %s" % (name, shown if value not in (None, "", []) else "-", text))
        return
    if a.name not in SETTINGS:
        raise PrintglotError("There is no setting called '%s'. Run 'printglot setting' to see them all." % a.name[:40])
    kind = SETTINGS[a.name][0]
    if a.value is None:
        raise PrintglotError("Give the new value too: %s." % {"yes/no": "yes or no", "name": "a printer's ID, or none",
                                                               "names": "one or more names, or none"}[kind])
    value: Any
    if a.value.lower() in ("none", "-", ""):
        value = None
    elif kind == "yes/no":
        if a.value.lower() not in ("yes", "no", "true", "false", "on", "off", "1", "0"):
            raise PrintglotError("Say yes or no.")
        value = a.value.lower() in ("yes", "true", "on", "1")
    elif kind == "name":
        value = store.need(a.value).id
    else:
        value = [n.strip().lower() for n in a.value.split(",") if n.strip()]
        if not all(re.match(r"^[a-z0-9.\-:]{1,253}$", n) for n in value):
            raise PrintglotError("Names of this computer are made of letters, digits, dots and dashes.")
    store.sync()
    if value in (None, False, []):
        store.settings.pop(a.name, None)
    else:
        store.settings[a.name] = value
    store.save()
    print("Saved.")


def _print(a, path, options, fmt=None):
    app = App(a.home, 0)
    p = app.store.need(a.printer) if a.printer else app.service.default()
    if not p:
        raise PrintglotError("Add a printer first: printglot discover")
    job = app.spooler.submit_file(p, path, options, fmt)
    last = None
    while not job.done:
        app.spooler.wait(job, 0.5)
        if job.message and job.message != last:
            last = job.message
            print(last, file=sys.stderr)
    app.spooler.close()
    if job.state != 9:
        raise PrintglotError(job.message or "The job did not print.")
    print("%s: %d page%s sent (%d KB). %s" % (p.name, job.pages_done, "" if job.pages_done == 1 else "s",
                                              job.sending.sent // 1024, job.message))


def c_print(a):
    if not os.path.isfile(a.file):
        raise PrintglotError("There is no file called %s." % a.file)
    _print(a, a.file, _job(a))


def c_test(a):
    import tempfile
    from .testpage import test_page
    app = App(a.home, 0)
    p = app.store.need(a.printer) if a.printer else app.service.default()
    if not p:
        raise PrintglotError("Add a printer first: printglot discover")
    a.printer = p.id
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(test_page(p))
    try:
        _print(a, f.name, JobOptions(title="Test page"), "application/pdf")
    finally:
        os.unlink(f.name)


def c_convert(a):
    from .config import Printer
    from .pipeline import translate, tuned
    if a.language not in langs.LANGUAGES:
        raise PrintglotError("Unknown language '%s'. Run: printglot languages" % a.language)
    o = _job(a)
    p = Printer("convert", "convert", "file:///", a.language, dpi=_dpi(a.dpi), color=_yes(a.printer_color), media=o.media,
                options=_options(a.option))
    n = 0
    out = sys.stdout.buffer if a.output == "-" else open(a.output, "wb")
    try:
        for b in translate(tuned(p, o), a.file, sniff(a.file), o):
            out.write(b)
            n += len(b)
    finally:
        if a.output != "-":
            out.close()
            print("Wrote %s (%d KB of %s)." % (a.output, n // 1024, langs.get(a.language).title))


def c_languages(a):
    if a.json:
        print(json.dumps([{"id": x.id, "title": x.title, "group": x.group, "examples": x.examples,
                           "options": x.options} for x in langs.everything()], indent=2))
        return
    if a.id:
        x = langs.get(a.id)
        print("%s (%s)\n%s\nResolutions: %s" % (x.title, x.id, x.examples,
                                                              ", ".join(map(str, x.dpis))))
        for k, v in x.options.items():
            print("  --option %s=...   %s" % (k, v))
        return
    group = None
    for x in langs.everything():
        if x.group != group:
            group = x.group
            print("\n" + group)
        print("  %-12s %-34s %s" % (x.id, x.title, x.examples))
    print("\nMore about one: printglot languages ID")


def c_connections(a):
    _table([[k + "://", v.title] for k, v in transports().items()], ["Address", "Connection"])


def c_drivers(a):
    if a.ghostscript:
        names = external.ghostscript_devices()
        if not names:
            raise PrintglotError("Ghostscript is not installed. It is free: ghostscript.com, or 'brew install ghostscript' on a Mac.")
        print(textwrap.fill(" ".join(names), 100))
        print("\nThe manual says which printers they are for: https://ghostscript.readthedocs.io/en/latest/Devices.html\n"
              "Use one:  printglot add NAME CONNECTION --language ghostscript --option device=" + ("bjc600" if "bjc600" in names else names[0]))
        return
    if not external.available():
        raise PrintglotError("Borrowed drivers need CUPS, which is not installed on this computer.")
    found = external.search_drivers(" ".join(a.words), a.limit)
    if not found:
        print("No installed driver matches. On Debian or Ubuntu, more come from: "
              "sudo apt install printer-driver-all")
        return
    for name, title in found:
        print("%s\n    %s" % (title, name))
    print("\nUse one:  printglot add NAME CONNECTION --language ppd --option driver=\"%s\"" % found[0][0])


def c_find(a):
    r = find(" ".join(a.words))
    if a.json:
        print(json.dumps(r, indent=2))
        return
    print(r["name"])
    print(textwrap.fill(r["text"], 100, initial_indent="  ", subsequent_indent="  "))
    if r["languages"]:
        print('\nAdd it:  printglot add "%s" CONNECTION --model "%s"' % (r["name"], r["name"]))
    elif r["driver"]:
        if r["installed_driver"]:
            print('\nInstalled here: %s\nAdd it:  printglot add "%s" CONNECTION --model "%s"' % (r["installed_driver"], r["name"], r["name"]))
        else:
            print("\nLinux:           install the driver%s, then use the same command as for any printer, with --model \"%s\"\n"
                  "Windows or Mac:  install the driver, then: printglot add \"%s\" \"queue://ITS-NAME\"%s" % (
                      " or Ghostscript" if r["device"] else "", r["name"], r["name"],
                      ";\n                 or install Ghostscript, then: printglot add \"%s\" CONNECTION --model \"%s\"" % (r["name"], r["name"])
                      if r["device"] else ""))
    if r["languages"] or r["driver"]:
        print("On a network, add it by address first: Printglot asks the printer itself, and many need nothing else.")


def c_identify(a):
    i = identify(a.uri)
    if a.json:
        print(json.dumps(i, indent=2))
        return
    print("%s\nLanguage: %s\nBecause:  %s" % (i["make_model"] or "Unnamed printer",
                                              langs.get(i["language"]).title if i["language"] else "not known", i["why"]))
    caps = i.get("caps") or {}
    for k, t in (("formats", "Accepts"), ("urf", "AirPrint"), ("pwg_types", "PWG Raster"), ("sides", "Sides"),
                 ("ipp_versions", "IPP"), ("features", "Features")):
        if caps.get(k):
            print("%-9s %s" % (t + ":", ", ".join(caps[k])))


def c_doctor(a):
    mark = {"ok": "[ ok ]", "check": "[check]", "problem": "[FAIL]", "note": "[info]"}
    if not a.target:
        checks = doctor.computer(Store(a.home).path)
    else:
        p = Store(a.home).get(a.target)
        checks = doctor.printer(p) if p else doctor.address(a.target)
    bad = 0
    for level, line in checks:
        bad += level == "problem"
        print("%-7s %s" % (mark[level], line))
    return 1 if bad else 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="printglot", description="One print service that speaks every printer's language.")
    ap.add_argument("--version", action="version", version="%s %s" % (PRODUCT, __version__))
    ap.add_argument("--home", help="settings folder (default: the usual place for your system)")
    sub = ap.add_subparsers(dest="cmd", metavar="COMMAND", required=True)

    def cmd(name, fn, text):
        s = sub.add_parser(name, help=text, description=text)
        s.set_defaults(fn=fn)
        return s

    def settings(s):
        s.add_argument("--language", "-l", help="printer language; left out, Printglot asks the printer")
        s.add_argument("--media", "-m", help="usual paper, for example letter, a4, 4x6, roll_80mm")
        s.add_argument("--loaded", metavar="PAPERS", help="other paper it has loaded, for example legal,4x6. An iPhone offers no other")
        s.add_argument("--dpi", help="resolution, for example 300 or 120x72")
        s.add_argument("--color", choices=["yes", "no"])
        s.add_argument("--duplex", choices=["yes", "no"], help="the printer can print both sides by itself")
        s.add_argument("--location")
        s.add_argument("--option", "-o", action="append", metavar="NAME=VALUE", help="a setting for this language")

    def job(s):
        s.add_argument("--copies", "-n", type=int, default=1)
        s.add_argument("--sides", choices=list(_SIDES), default="1", help="1, 2 (long edge) or 2-short")
        s.add_argument("--pages", help="for example 1-3,7")
        s.add_argument("--color-mode", dest="color", choices=["auto", "color", "monochrome"], default="auto")
        s.add_argument("--scaling", choices=["auto", "fit", "fill", "none"], default="auto")
        s.add_argument("--quality", choices=["draft", "normal", "high"], default="normal")
        s.add_argument("--title")

    s = cmd("serve", c_serve, "Run the print service")
    s.add_argument("--port", type=int, default=PORT)
    s.add_argument("--share", action="store_true", help="let other devices on this network print")
    s.add_argument("--bind", help="listen on this address only")
    s.add_argument("--no-bonjour", action="store_true", help="share, but do not announce the printers")
    s.add_argument("--raw", metavar="PORT=PRINTER", help="also accept raw jobs, for example 9100=office")
    s.add_argument("--lpd", type=int, metavar="PORT", nargs="?", const=515, help="also accept LPD jobs (usual port 515)")
    s.add_argument("--folder", help="print every file dropped into this folder")
    s.add_argument("--folder-printer", metavar="PRINTER")
    s.add_argument("--cert", help="certificate file, to serve secure IPP")
    s.add_argument("--key", help="private key file for --cert")
    s.add_argument("--verbose", "-v", action="store_true")
    s = cmd("discover", c_discover, "Find printers on the network, USB and this computer")
    s.add_argument("--host", help="look at one address only")
    s.add_argument("--seconds", type=float, default=3.0)
    s.add_argument("--json", action="store_true")
    s = cmd("find", c_find, "Look up a brand and model: which language it speaks, or whose driver it needs")
    s.add_argument("words", nargs="+", metavar="BRAND MODEL")
    s.add_argument("--json", action="store_true")
    s = cmd("add", c_add, "Add a printer")
    s.add_argument("name")
    s.add_argument("uri", help="its address, as shown by 'printglot discover' or 'printglot connections'")
    s.add_argument("--id", help="short name used in addresses")
    s.add_argument("--model", help="brand and model, for printers that cannot say what they are, for example \"Epson LX-350\"")
    settings(s)
    s = cmd("set", c_set, "Change a printer")
    s.add_argument("id")
    s.add_argument("--name")
    s.add_argument("--uri")
    settings(s)
    s = cmd("list", c_list, "Show your printers")
    s.add_argument("--json", action="store_true")
    s = cmd("remove", c_remove, "Remove a printer")
    s.add_argument("id")
    s = cmd("setting", c_setting, "Show or change the service's own settings")
    s.add_argument("name", nargs="?", help="left out, all settings are shown")
    s.add_argument("value", nargs="?", help="yes, no, a name, or none")
    s = cmd("print", c_print, "Print a file")
    s.add_argument("file")
    s.add_argument("--printer", "-p")
    s.add_argument("--media", "-m")
    job(s)
    s = cmd("test", c_test, "Print a test page")
    s.add_argument("printer", nargs="?")
    s = cmd("convert", c_convert, "Save a file in a printer's language instead of printing it")
    s.add_argument("file")
    s.add_argument("output", help="output file, or - for standard output")
    s.add_argument("--language", "-l", required=True)
    s.add_argument("--media", "-m")
    s.add_argument("--dpi")
    s.add_argument("--printer-color", choices=["yes", "no"])
    s.add_argument("--option", "-o", action="append", metavar="NAME=VALUE")
    job(s)
    s = cmd("languages", c_languages, "List the printer languages")
    s.add_argument("id", nargs="?")
    s.add_argument("--json", action="store_true")
    cmd("connections", c_connections, "List the kinds of connection")
    s = cmd("drivers", c_drivers, "Search existing drivers to borrow")
    s.add_argument("words", nargs="*")
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--ghostscript", action="store_true", help="list the drivers inside Ghostscript, which work on every system")
    s = cmd("identify", c_identify, "Ask a printer what it is")
    s.add_argument("uri")
    s.add_argument("--json", action="store_true")
    s = cmd("doctor", c_doctor, "Check this computer, a printer, or a network address")
    s.add_argument("target", nargs="?")

    return ap


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    try:
        return int(a.fn(a) or 0)
    except PrintglotError as e:
        print("printglot: %s" % e, file=sys.stderr)
        return 1
    except KeyError as e:
        print("printglot: %s" % str(e).strip("'\""), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
