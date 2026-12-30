"""Puts the pieces together and keeps them running."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
from collections import deque
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import PRODUCT, __version__, guide, langs, mdns, qr
from .config import Printer, Store
from .deviceid import clean
from .discovery import discover, identify, probe, recognize
from .errors import REFUSED, PrintglotError
from .guide import find
from .httpd import make_server
from .intake import Folder, parse_port_map, start_lpd, start_raw
from .ipp.server import IppService, Offer, from_network
from .langs import external
from .media import lookup_all
from .page import LONG_EDGE, ONE_SIDED, SHORT_EDGE, JobOptions
from .pipeline import content_type
from .render import sniff
from .spool import Job, Spooler
from .testpage import sign, test_page
from .transports import Sending, transports
from .worker import run_job

PORT = 8631
EDITABLE = ("name", "uri", "language", "location", "dpi", "color", "duplex", "media", "media_ready", "options",
            "shared", "accepting", "make_model")
OWNER_ONLY = ("driver", "firmware")                     # options that name a file or a program on this computer


class App:
    def __init__(self, folder: Optional[str] = None, port: int = PORT, share: bool = False, announce: bool = True,
                 quiet: bool = True, tls=None, bind: Optional[str] = None):
        self.store = Store(folder)
        self.settings = self.store.settings
        self.spooler = Spooler(self.store)
        self.service = IppService(self.store, self.spooler, self.settings)
        self.port, self.share, self.announce, self.quiet, self.tls = port, share, announce and share, quiet, tls
        self.bind = bind or ("0.0.0.0" if share else "127.0.0.1")
        self.lines: "deque[str]" = deque(maxlen=400)
        tag = hashlib.sha256((socket.gethostname() + self.store.folder).encode()).hexdigest()[:6]
        self.host_label = "%s-%s" % (PRODUCT.lower(), tag)
        self.responder: Optional[mdns.Responder] = None
        self.http = None
        self.extra: List[Any] = []
        self._names: set = set()
        self._names_at = 0.0
        self._full_name = ""
        self._stopping = threading.Event()
        self.service.identify = lambda p, message: self.log("%s was asked to identify itself. %s" % (p.name, message))
        self.service.trouble = lambda text: self.log("A print request could not be handled (%s)." % text)
        threading.Thread(target=self._learn_name, daemon=True, name="name").start()

    # ------------------------------------------------------------ running
    def log(self, line: str):
        line = clean(line, 400)
        self.lines.append(time.strftime("%H:%M:%S ") + line)
        if not self.quiet:
            print(self.lines[-1], file=sys.stderr, flush=True)

    def _learn_name(self):
        """This computer's full name on its network.  Asking can take seconds, so it is asked once, aside."""
        try:
            self._full_name = socket.getfqdn().lower().rstrip(".")
        except OSError:
            pass
        self._names_at = 0.0

    def names(self) -> set:
        """Host names this service answers to."""
        if time.monotonic() - self._names_at > 30 or not self._names:
            h = socket.gethostname().lower()
            more = self.settings.get("allowed_hosts", [])
            self._names = {"localhost", "127.0.0.1", "::1", h, h.split(".")[0], h.split(".")[0] + ".local",
                           self.host_label + ".local", *mdns.local_addresses(),
                           *[str(x).lower() for x in (more if isinstance(more, list) else [])]} - {""}
            if self._full_name:
                self._names.add(self._full_name)
            self._names_at = time.monotonic()
        return self._names

    def start(self, raw: Optional[str] = None, lpd: Optional[int] = None, folder: Optional[str] = None,
              folder_printer: Optional[str] = None) -> "App":
        try:
            self.http = make_server(self, self.bind, self.port, self.tls)
        except OverflowError:
            raise PrintglotError("Port numbers go from 1 to 65535.")
        except OSError as e:
            raise PrintglotError("Port %d is not available (%s). Another copy may already be running."
                                 % (self.port, e.strerror or e))
        self.port = self.http.server_address[1]
        self.service.base = ("https" if self.tls else "http",
                             self.host_label + ".local" if self.announce else "localhost", self.port)
        for job in self.spooler.keep():
            self.log("'%s' was waiting when Printglot stopped. %s" % (job.options.title, job.message or "It prints now."))
        threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True, name="http").start()
        threading.Thread(target=self._watch, daemon=True, name="settings").start()
        if self.announce:
            try:
                self.responder = mdns.Responder(self.host_label)
                self.responder.start()
                self.refresh()
            except OSError as e:
                self.responder = None
                self.log("Bonjour could not start (%s). Devices can still be added by address." % e)
        try:
            for port, pid in parse_port_map(raw):
                self.store.need(pid)
                self.extra.append(start_raw(self, self.bind, port, pid))
            if lpd:
                self.extra.append(start_lpd(self, self.bind, lpd))
        except OverflowError:
            raise PrintglotError("Port numbers go from 1 to 65535.")
        except OSError as e:
            raise PrintglotError("A port for raw or LPD jobs is not available (%s). Low numbers such as 515 need "
                                 "administrator rights on some systems." % (e.strerror or e))
        if folder:
            p = self.store.need(folder_printer) if folder_printer else self.service.default()
            if not p:
                raise PrintglotError("Add a printer before using a print folder.")
            f = Folder(self, os.path.abspath(folder), p.id)
            f.start()
            self.extra.append(f)
        return self

    def _watch(self):
        """Announce printers that were added or changed from the command line."""
        last, refused = None, False
        while not self._stopping.wait(2):
            if mdns.refused != refused:
                refused = mdns.refused
                self.log(REFUSED if refused else "macOS lets Printglot use the local network now.")
            try:
                now = [(p.id, p.name, p.uri, p.shared) for p in self.store.all()] + [repr(sorted(self.settings.items(), key=str))]
                if last is not None and now != last:
                    self._names_at = 0.0             # a setting may have changed the names we answer to
                    self.refresh()
                last = now
            except Exception as e:                           # one bad moment must not end the watch
                self.log("The printer list could not be announced (%s: %s)." % (type(e).__name__, str(e)[:120]))

    def refresh(self):
        """Tell the network about the current set of printers."""
        if not self.responder:
            return
        ty = "_ipps._tcp" if self.tls else "_ipp._tcp"
        self.responder.set_services([
            mdns.Service(p.name[:60], self.port, self.service.txt_record(p), ty, ("_universal", "_print"))
            for p in self.store.all() if p.shared])

    def stop(self):
        self._stopping.set()
        for e in self.extra:
            if isinstance(e, Folder):
                e.stop.set()
            else:
                e.shutdown()
                e.server_close()
        if self.responder:
            self.responder.stop()
        if self.http:
            self.http.shutdown()
            self.http.server_close()
        self.spooler.close()

    # ------------------------------------------------------------ adding printers
    def add(self, uri: str, name: Optional[str] = None, language: Optional[str] = None, model: Optional[str] = None,
            **fields) -> Printer:
        """Add a printer, asking it about itself where that is possible.

        `model` is the brand and model as a person knows it.  It fills in for printers that cannot say.
        """
        info: Dict[str, Any] = {"make_model": "", "caps": {}, "options": {}, "why": ""}
        try:
            info = identify(uri)
        except PrintglotError:
            if not (language or model):
                raise
        if model and not info.get("caps"):
            known = recognize({"MDL": clean(model)})
            if not info.get("language") or info["language"] == "pcl3" and known["language"] == "pcl3gui2":
                info.update(language=known["language"], why=known["why"], driver=known["driver"], device=known["device"],
                            driver_needed=not known["language"] and bool(known["driver"]), **known["settings"])
            if uri.startswith("pickup:") and known["language"] == "escpos":
                info.update(language="epos", why="Epson receipt printers that fetch their jobs take ePOS-Print XML")
            info["make_model"] = info["make_model"] or clean(model)
        lang = language or info.get("language")
        if not lang and info.get("driver_needed"):       # borrow by ourselves when the right driver is installed
            fit, choice, _ = external.borrowed(info["make_model"], info.get("device", ""))
            if fit:
                lang = info["language"] = fit
                info["options"] = choice
        if not lang:
            if info.get("driver_needed"):
                raise PrintglotError("%s uses a private format, so it needs an existing driver%s. %sOn Linux, run 'printglot "
                                     "drivers MODEL', then add it with --language ppd and --option driver=NAME. On Windows "
                                     "or a Mac, install the driver and add it as queue://NAME." % (
                                         info["make_model"] or "This printer",
                                         ": " + info["driver"] if info.get("driver") else "",
                                         "" if not info.get("device") else
                                         "The easiest way is to install Ghostscript (free, from ghostscript.com), which has one, and to add "
                                         "the printer again. " if guide.on_windows_too(info["device"]) else
                                         "On Linux or a Mac, the easiest way is to install Ghostscript with the package manager (Homebrew on "
                                         "a Mac), which has one, and to add the printer again. "))
            raise PrintglotError("Printglot could not tell which language this printer speaks. Give its brand and model with "
                                 "--model, or choose with --language; 'printglot languages' lists them all.")
        name = name or info["make_model"] or "Printer"
        if fields.get("color") is None:
            fields.pop("color", None)
        if fields.get("dpi") is None:
            fields.pop("dpi", None)
        same = lang == info.get("language")              # the family's settings belong to its own language
        options = dict(info.get("options") or {}) if same else {}
        options.update(fields.pop("options", None) or {})
        if same and info.get("media") and not fields.get("media"):
            fields["media"] = info["media"]
        if fields.get("media_ready") is None:            # what it says is loaded now
            fields["media_ready"] = [m.name for m in lookup_all((info.get("caps") or {}).get("media_ready", []))]
        p = Printer(id=fields.pop("id", None) or self.store.fresh_id(name), name=name, uri=uri, language=lang,
                    make_model=fields.pop("make_model", None) or info["make_model"], caps=info.get("caps") or {},
                    options=options, duplex=fields.pop("duplex", None) if "duplex" in fields else info.get("duplex"),
                    dpi=fields.pop("dpi", info.get("dpi") if same else None),
                    color=fields.pop("color", None) if fields.get("color") is not None else info.get("color"),
                    location=fields.pop("location", None) or info.get("location", ""),
                    **{k: v for k, v in fields.items() if k in EDITABLE and v is not None})
        if self.store.get(p.id):
            raise PrintglotError("There is already a printer called '%s'." % p.id)
        self.store.put(p)
        self.refresh()
        return p

    def edit(self, pid: str, fields: Dict[str, Any]) -> Printer:
        p = self.store.need(pid)
        new = Printer(**dict(p.__dict__))
        for k, v in fields.items():
            if k not in EDITABLE:
                raise PrintglotError("'%s' is not a printer setting." % clean(str(k), 40))
            setattr(new, k, v)
        if new.uri != p.uri:
            new.caps = {}
        self.store.put(new)
        self.refresh()
        return new

    def remove(self, pid: str):
        self.store.remove(pid)
        for j in self.spooler.jobs(pid):
            self.spooler.cancel(j)
        self.refresh()

    # ------------------------------------------------------------ describing things
    def _shown_host(self) -> str:
        """The name other devices can use for this computer, for the addresses on the control page."""
        return "%s:%d" % ((mdns.local_addresses() or ["localhost"])[0] if self.share else "localhost", self.port)

    def view(self, p: Printer, host: Optional[str] = None) -> Dict[str, Any]:
        o = Offer(p)
        d = asdict(p)
        d.pop("caps")
        busy = self.spooler.busy(p.id)
        d.update(language_title=o.lang.title, group=o.lang.group,
                 address=self.service.printer_uri(p, host=host or self._shown_host()),
                 color_now=o.color, duplex_now=o.duplex, media_default=o.default, media_ready=[m.name for m in o.ready[1:]],
                 media_choices=[[m.name, m.title] for m in o.media], option_help=o.lang.options,
                 state="stopped" if busy and busy.state == 6 else "printing" if busy else "ready",
                 message=busy.message if busy else "",
                 waiting=sum(1 for j in self.spooler.jobs(p.id) if not j.done))
        return d

    def state(self) -> Dict[str, Any]:
        host = self._shown_host()
        return {"product": PRODUCT, "version": __version__, "shared": self.share, "port": self.port,
                "bonjour": bool(self.responder), "addresses": mdns.local_addresses(), "platform": sys.platform,
                "trouble": REFUSED if mdns.refused else "",
                "printers": [self.view(p, host) for p in self.store.all()],
                "jobs": [j.as_dict() for j in reversed(self.spooler.jobs())][:50], "now": time.time()}

    # ------------------------------------------------------------ control API (see httpd.py)
    def api(self, method: str, parts: List[str], q: Dict[str, str], body, local: bool = True) -> Any:
        """One request from the control page.  `local` is False when it comes from another computer,
        which only happens when the owner has switched remote management on."""
        what = (method, parts[0], len(parts))
        if what == ("GET", "state", 1):
            return self.state()
        if what == ("GET", "log", 1):
            return {"lines": list(self.lines)}
        if what == ("GET", "phone", 2):
            return self.phone(parts[1])
        if what == ("GET", "languages", 1):
            return [{"id": x.id, "title": x.title, "group": x.group, "examples": x.examples,
                     "options": x.options} for x in langs.everything()]
        if what == ("GET", "connections", 1):
            return [{"scheme": k, "title": v.title} for k, v in transports().items()]
        if what == ("GET", "discover", 1):
            return discover(3.0, [p.uuid for p in self.store.all()])
        if what == ("GET", "find", 1):
            return find(q.get("name", ""))
        if what == ("GET", "probe", 1):
            return probe(q.get("host", ""))
        if what == ("POST", "printers", 1):
            f = self._fields(body)
            uri = str(f.pop("uri", ""))
            if f.pop("driver", None):
                raise PrintglotError("Set drivers from the command line, where their source can be checked.")
            self._from_afar(uri, local)
            name, language, model = f.pop("name", None), f.pop("language", None), f.pop("model", None)
            if not all(v is None or isinstance(v, str) for v in (name, language, model)):
                raise PrintglotError("A printer's name, language and model are written as text.")
            return self.view(self.add(uri, name, language, (model or "")[:120] or None, **self._safe(f)))
        if what == ("PUT", "printers", 2):
            f = self._safe(self._fields(body), self.store.need(parts[1]).options)
            self._from_afar(str(f.get("uri", "")), local)
            return self.view(self.edit(parts[1], f))
        if what == ("DELETE", "printers", 2):
            self.remove(parts[1])
            return {"ok": True}
        if what in (("POST", "test", 2), ("POST", "sign", 2)):
            p = self.store.need(parts[1])
            title, page = ("Test page", test_page(p)) if parts[0] == "test" else ("Sign for phones", sign(p, self.phone(p.id)["address"]))
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
                f.write(page)
            try:
                return self.spooler.submit_file(p, f.name, JobOptions(title=title, user="you"), "application/pdf").as_dict()
            finally:
                os.unlink(f.name)
        if what in (("POST", "print", 2), ("POST", "convert", 2)):
            return self._upload(parts, q, body)
        if what == ("POST", "jobs", 3) and parts[2] == "cancel":
            j = self.spooler.get(int(parts[1]))
            if not j:
                raise LookupError("There is no such job.")
            self.spooler.cancel(j)
            return j.as_dict()
        raise LookupError("Nothing here.")

    @staticmethod
    def _fields(body) -> Dict[str, Any]:
        raw = b""
        while len(raw) < 200_000:
            b = body.read(65536)
            if not b:
                break
            raw += b
        data = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(data, dict):
            raise ValueError("expected settings")
        return data

    @staticmethod
    def _from_afar(uri: str, local: bool) -> None:
        """Another computer may not point a printer at this computer's files or ports."""
        scheme = uri.partition(":")[0].strip().lower()
        if not local and scheme in ("file", "serial", "com", "parallel", "lpt"):
            raise PrintglotError("An address of that kind can only be set on the computer that runs %s." % PRODUCT)

    @staticmethod
    def _safe(f: Dict[str, Any], now: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """The web page may not choose drivers or files: those can run programs or overwrite things.

        `now` holds the options the printer has.  A page that sends them back unchanged chooses nothing.
        """
        if isinstance(f.get("options"), dict) and any(k in f["options"] and f["options"][k] != (now or {}).get(k) for k in OWNER_ONLY):
            raise PrintglotError("Set drivers and firmware from the command line, where their source can be checked.")
        return {k: v for k, v in f.items() if k in EDITABLE}

    @staticmethod
    def _wishes(q: Dict[str, str], user: str) -> JobOptions:
        """The settings a page sends along with a document."""
        title = clean(os.path.basename(q.get("name", "")), 150) or "Uploaded document"
        o = JobOptions(title=title, user=user)
        o.copies = max(1, min(999, int(q.get("copies", 1))))
        o.sides = q.get("sides", ONE_SIDED) if q.get("sides") in (ONE_SIDED, LONG_EDGE, SHORT_EDGE) else ONE_SIDED
        o.color = q.get("color") if q.get("color") in ("auto", "color", "monochrome") else "auto"
        o.scaling = q.get("scaling") if q.get("scaling") in ("auto", "fit", "fill", "none") else "auto"
        o.quality = int(q["quality"]) if q.get("quality") in ("3", "4", "5") else 4
        if q.get("media"):
            from .media import lookup
            o.media = lookup(q["media"]).name
        if q.get("pages"):
            o.page_ranges = page_ranges(q["pages"])
        return o

    def _receive(self, body) -> str:
        """Save an uploaded document.  Returns where."""
        self.spooler.check_room()
        path, size, checked = self.spooler.spool_path(), 0, 0
        try:
            with open(path, "wb") as f:
                while True:
                    b = body.read(65536)
                    if not b:
                        break
                    size += len(b)
                    if size > 1_000_000_000:
                        raise PrintglotError("That file is too large.")
                    if size - checked > 64_000_000:
                        self.spooler.check_room()
                        checked = size
                    f.write(b)
            if not size:
                raise PrintglotError("The file is empty.")
            return path
        except BaseException:
            os.unlink(path)
            raise

    def _upload(self, parts, q, body) -> Any:
        """A document from the control page: print it, or give back a printer-ready file."""
        o = self._wishes(q, "you")
        path = self._receive(body)
        try:
            if parts[0] == "print":
                p = self.store.need(parts[1])
                job = self.spooler.create(p, o)
                self.spooler.attach(job, path)
                path = None
                return job.as_dict()
            mine = self.store.get(parts[1])          # one of the printers, or just a language
            lang = langs.LANGUAGES.get(mine.language if mine else parts[1])
            if not lang or lang.id == "system" or (lang.file_based and not mine):
                raise PrintglotError("Choose one of the listed languages.")
            made = self.spooler.spool_path()
            try:
                p = Printer(**dict(mine.__dict__)) if mine else Printer("convert", "convert", "", lang.id, media=o.media)
                p.uri = Path(made).as_uri()
                run_job(p, path, o, sniff(path), Sending(job=o), lambda n, total: None)
                if os.path.getsize(made) > 500_000_000:
                    raise PrintglotError("The result is too large to download. Use the command line instead.")
                with open(made, "rb") as f:
                    data = f.read()
            finally:
                os.unlink(made)
            from .transports.ports import File
            return data, "application/octet-stream", os.path.splitext(o.title)[0] + File.EXT.get(content_type(p), "." + lang.id)
        finally:
            if path and os.path.exists(path):
                os.unlink(path)

    # ------------------------------------------------------------ the page that phones print from (see httpd.py)
    def phone(self, pid: str) -> Dict[str, Any]:
        """Where that page is, for the owner to show to other people."""
        if self.settings.get("no_print_page"):
            raise LookupError("The page for phones is switched off.")
        address = "%s#%s" % (self.print_page(), self.store.need(pid).id)
        return {"address": address, "qr": qr.svg(address)}

    def print_page(self) -> str:
        return "%s://%s/print" % (self.service.base[0], self._shown_host())

    def guest(self, method: str, parts: List[str], q: Dict[str, str], body, who: str) -> Any:
        """One request from the page that any device on the network may open.

        It can do no more than the same device can do over IPP: see the shared printers, print on them,
        and follow or cancel a job.  Of the jobs it knows only those it sent, each by a key nobody can guess.
        """
        if self.settings.get("no_print_page"):
            raise PrintglotError("Printing from the browser is switched off on this computer.")
        what = (method, *parts[:1], len(parts))
        if what == ("GET", "printers", 1):
            return {"printers": [self._brief(p) for p in self.store.all() if p.shared], "office": bool(self.settings.get("office_from_network"))}
        if what == ("POST", "print", 2):
            return self._from_guest(parts[1], q, body, who)
        if parts[:1] == ["jobs"] and len(parts) > 1:
            job = self.spooler.by_key(parts[1])
            if not job:
                raise LookupError("There is no such job.")
            if what == ("GET", "jobs", 2):
                return self._followed(job)
            if what == ("POST", "jobs", 3) and parts[2] == "cancel":
                self.spooler.cancel(job)
                return self._followed(job)
        raise LookupError("Nothing here.")

    def _brief(self, p: Printer) -> Dict[str, Any]:
        """What other devices may know about a printer.  Its own address and settings are not among it."""
        o, busy = Offer(p), self.spooler.busy(p.id)
        return {"id": p.id, "name": p.name, "location": p.location, "color": o.color, "duplex": o.duplex, "kind": o.kind, "accepting": p.accepting,
                "state": "stopped" if busy and busy.state == 6 else "printing" if busy else "ready",
                "waiting": sum(1 for j in self.spooler.jobs(p.id) if not j.done), "media": [[m.name, m.title] for m in o.media], "media_default": o.default}

    def _followed(self, j: Job) -> Dict[str, Any]:
        """A job as its sender sees it."""
        d = dict(j.as_dict(), key=j.key, message=j.told(self.store.get(j.printer_id)))
        return {k: d[k] for k in ("key", "title", "state", "message", "printer", "created", "pages", "total", "copies")}

    def _from_guest(self, pid: str, q: Dict[str, str], body, who: str) -> Dict[str, Any]:
        p = self.store.get(pid)
        if not p or not p.shared:
            raise LookupError("There is no printer at that address.")
        if not p.accepting:
            raise PrintglotError("The printer '%s' is not accepting jobs right now." % p.name)
        offer, o = Offer(p), self._wishes(q, "web page, " + who)
        if o.media and o.media not in [m.name for m in offer.media]:
            raise PrintglotError("This printer does not take that paper.")
        if not offer.duplex:
            o.sides = ONE_SIDED
        path = self._receive(body)
        try:
            fmt = from_network(path, self.settings)
            job = self.spooler.create(p, o, fmt)
        except BaseException:
            os.unlink(path)
            raise
        job.key = secrets.token_urlsafe(16)
        self.spooler.attach(job, path, fmt)
        return self._followed(job)


def page_ranges(text: str) -> List[tuple]:
    """'1-3,7' as [(1, 3), (7, 7)]."""
    out = []
    for part in text.replace(" ", "").split(","):
        m = re.match(r"^(\d{1,5})(?:-(\d{1,5}))?$", part)
        if not m:
            raise PrintglotError("Write pages like 1-3,7")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if a < 1 or b < a:
            raise PrintglotError("Write pages like 1-3,7")
        out.append((a, b))
    return sorted(out)
