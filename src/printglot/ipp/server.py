"""The virtual printer: what phones and computers see when they look for a printer.

Implements the IPP/2.0 operations IPP Everywhere requires, for any number of
printers at once.  Each configured printer appears as a modern driverless
printer, whatever the real device is.
"""
from __future__ import annotations

import datetime
import os
import re
import socket
import threading
import time
import zlib
from typing import Any, BinaryIO, Callable, Dict, List, Optional, Tuple

from .. import PRODUCT, langs
from ..config import Printer
from ..deviceid import clean
from ..errors import DocumentError, PrintglotError
from ..media import SIZES, Media, from_size, lookup, lookup_all
from ..page import LONG_EDGE, ONE_SIDED, SHORT_EDGE, JobOptions
from ..render import JPEG, OCTET, OFFICE_TYPES, PDF, PNG, PWG, TEXT, URF, find_program, sniff
from ..spool import STOPPED, Job, Spooler
from ..transports.base import STOPPED as STUCK
from . import codec as c
from .client import REASONS

OK, OK_IGNORED = 0x0000, 0x0001
BAD_REQUEST, FORBIDDEN, NOT_POSSIBLE, NOT_FOUND, TOO_LARGE, BAD_FORMAT, BAD_VALUES, BAD_CHARSET, BAD_COMPRESSION, \
    BAD_DATA, IGNORED_ALL = (0x0400, 0x0401, 0x0404, 0x0406, 0x0408, 0x040A, 0x040B, 0x040D, 0x040F, 0x0410, 0x0411)
INTERNAL, NO_OPERATION, NO_VERSION, TEMPORARY, NOT_ACCEPTING, NO_MULTIPLE = 0x0500, 0x0501, 0x0503, 0x0505, 0x0506, 0x0509

PRINT_JOB, VALIDATE_JOB, CREATE_JOB, SEND_DOCUMENT, CANCEL_JOB, GET_JOB, GET_JOBS, GET_PRINTER, CANCEL_MY_JOBS, \
    CLOSE_JOB, IDENTIFY = 0x02, 0x04, 0x05, 0x06, 0x08, 0x09, 0x0A, 0x0B, 0x39, 0x3B, 0x3C
OPERATIONS = {PRINT_JOB: "Print-Job", VALIDATE_JOB: "Validate-Job", CREATE_JOB: "Create-Job", SEND_DOCUMENT: "Send-Document",
              CANCEL_JOB: "Cancel-Job", GET_JOB: "Get-Job-Attributes", GET_JOBS: "Get-Jobs", GET_PRINTER: "Get-Printer-Attributes",
              CANCEL_MY_JOBS: "Cancel-My-Jobs", CLOSE_JOB: "Close-Job", IDENTIFY: "Identify-Printer"}

COMMON_MEDIA = ("na_letter_8.5x11in", "na_legal_8.5x14in", "na_executive_7.25x10.5in", "na_invoice_5.5x8.5in",
                "iso_a4_210x297mm", "iso_a5_148x210mm", "iso_a6_105x148mm", "jis_b5_182x257mm",
                "na_index-4x6_4x6in", "na_5x7_5x7in", "na_number-10_4.125x9.5in", "iso_dl_110x220mm")
JOB_ATTRS = ("copies", "document-format", "document-name", "finishings", "ipp-attribute-fidelity", "job-name",
             "media", "media-col", "multiple-document-handling", "orientation-requested", "output-bin",
             "page-ranges", "print-color-mode", "print-content-optimize", "print-quality", "print-rendering-intent",
             "print-scaling", "printer-resolution", "sides")
KNOWN_JOB_ATTRS = frozenset(JOB_ATTRS) | {"job-priority", "job-sheets", "job-hold-until", "job-pages-per-set", "overrides",
                                          "media-source", "number-up", "page-delivery", "job-account-id",
                                          "job-accounting-user-id"}
COLOR_MODES = ("auto", "color", "monochrome")
SCALINGS = ("auto", "auto-fit", "fill", "fit", "none")
MEDIA_TYPES = ("stationery", "stationery-lightweight", "photographic", "photographic-glossy", "labels", "envelope")
KINDS = ("document", "envelope", "label", "large-format", "photo", "postcard", "receipt")
# What can be wrong with the printer behind this one while a job is on its way, for the phone or computer that sent the job.
TROUBLE = dict({said: word + "-error" for word, said in REASONS.items()}, **{STUCK: "other-error"})


def default_paper() -> str:
    """Letter in the countries that use it, A4 everywhere else."""
    names = [os.environ.get(k, "") for k in ("LC_ALL", "LC_PAPER", "LANG")]
    if os.name == "nt":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(16)
            ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, 16)
            names.insert(0, buf.value)
        except (AttributeError, OSError):
            pass
    for n in names:
        m = re.search(r"[_-]([A-Z]{2})(?:[.@]|$)", n)
        if m:
            return "na_letter_8.5x11in" if m.group(1) in ("US", "CA", "MX", "PH", "CL", "CO", "VE", "GT", "CR",
                                                          "PA", "SV", "DO", "PR") else "iso_a4_210x297mm"
    return "na_letter_8.5x11in"


class Reply(Exception):
    """Stops an operation early with an IPP status."""

    def __init__(self, status: int, message: str = "", unsupported: Optional[List[c.Attr]] = None):
        super().__init__(message)
        self.status, self.message, self.unsupported = status, message, unsupported


def from_network(path: str, settings: Dict[str, Any]) -> str:
    """What kind of document another device has sent.  Raises when it is none that may be opened here."""
    try:
        real = sniff(path)
    except PrintglotError:
        real = OCTET
    if real == OCTET:
        raise DocumentError("Printglot does not recognize this kind of document.")
    if real in OFFICE_TYPES and not settings.get("office_from_network"):
        # Opening one starts LibreOffice on this computer.  Any device on the network can send a job,
        # so that is only done for documents that come from this computer itself.
        raise DocumentError("Office documents and web pages are not accepted over the network. "
                            "Print from the program that made the document, or save it as a PDF first.")
    return real


# ---------------------------------------------------------------- what each printer offers

class Offer:
    """The capabilities announced for one configured printer."""

    def __init__(self, p: Printer):
        self.printer = p
        lang = self.lang = langs.get(p.language)
        caps = p.caps or {}
        self.color = lang.is_color(p, JobOptions())
        if caps.get("formats"):
            self.color = self.color and bool(caps.get("color"))
        self.duplex = lang.two_sided(p) and bool(p.duplex if p.duplex is not None else len(caps.get("sides", [])) > 1)
        self.dpis = self._resolutions(caps)
        self.media = self._media(caps)
        offered = {m.name: m for m in self.media}
        usual = lookup_all([p.media or caps.get("media_default"), default_paper()])
        self.default = next((m.name for m in map(self._sheet, usual) if m.name in offered), self.media[0].name)
        # An iPhone lets people choose only among paper that is loaded, so the usual one always is.
        loaded = [self.default] + [self._sheet(m).name for m in lookup_all(p.media_ready)]
        self.ready = [offered[n] for n in dict.fromkeys(loaded)]
        self.formats = [OCTET, PDF, PWG, URF, JPEG, PNG, TEXT]
        if lang.native and lang.native[0] not in self.formats and not lang.id == "pclm":
            self.formats.append(lang.native[0])
        if find_program("gs", "gswin64c", "gswin32c") and "application/postscript" not in self.formats:
            self.formats.append("application/postscript")

    @staticmethod
    def _sheet(m: Media) -> Media:
        """Rolls are offered as long sheets, because IPP names need two sides."""
        if m.is_roll:
            return from_size(m.width, 20000, 1)
        return m

    def _resolutions(self, caps) -> List[int]:
        # Clients draw at one of these, so match the printer to avoid rescaling.
        d = self.printer.dpi or self.lang.default_dpi
        native = d if isinstance(d, int) else max(d)
        if self.lang.text_only:
            return [150]
        have = set(caps.get("urf_res") or caps.get("pwg_res") or [])
        good = {r for r in have if 150 <= r <= 600} if self.printer.dpi is None else set()
        if not good:
            good = {next((r for r in (150, 180, 203, 300, 360, 600) if r >= native), 600)}
        return sorted(good)

    def _media(self, caps) -> List[Media]:
        out: List[Media] = []
        names = list(self.lang.media_names) or list(COMMON_MEDIA)
        reported = [m for m in caps.get("media", []) if isinstance(m, str)]
        if reported:
            names = [n for n in reported if not n.startswith(("custom_m", "oe_custom", "om_custom"))][:60] or names
        for m in map(self._sheet, lookup_all([self.printer.media, *self.printer.media_ready, *names])):
            if m.name not in [x.name for x in out]:
                out.append(m)
        return out or [SIZES["na_letter_8.5x11in"]]

    def margins(self, m: Media) -> Dict[str, int]:
        """Unprintable edges in hundredths of a millimeter."""
        if self.lang.group in ("Label", "Receipt", "Plotter"):
            side = 0
            if self.lang.roll:                       # paper is a little wider than the print head
                t = self.lang.target(self.printer, JobOptions(media=m.name))
                if t.max_dots:
                    side = max(0, int((m.width - t.max_dots * 2540.0 / t.dpi_x) / 2))
            return {"bottom": 0, "left": side, "right": side, "top": 0}
        left, top, right, bottom = self.lang.edges(self.printer, m)
        return {"bottom": bottom, "left": left, "right": right, "top": top}

    def media_col(self, m: Media, source: str = "auto") -> List[c.Attr]:
        return [c.coll("media-size", [c.integer("x-dimension", m.width), c.integer("y-dimension", m.height)]),
                *[c.integer("media-%s-margin" % s, v) for s, v in self.margins(m).items()],
                c.keyword("media-source", source), c.keyword("media-type", self.media_types[0])]

    @property
    def media_types(self) -> List[str]:
        if self.lang.group == "Label":
            return ["labels"]
        if self.lang.group == "Receipt":
            return ["continuous", "stationery"]
        return list(MEDIA_TYPES)

    @property
    def urf(self) -> List[str]:
        k = ["V1.4", "CP99", "W8"] + (["SRGB24"] if self.color else [])
        k.append("RS" + "-".join(str(r) for r in self.dpis))
        k += ["DM1"] if self.duplex else []
        return k + ["PQ3-4-5", "MT1-2-8-11", "IS1", "OB10"]

    @property
    def kind(self) -> str:
        return {"Label": "label", "Receipt": "receipt", "Plotter": "large-format"}.get(self.lang.group, "document")

    @property
    def kinds(self) -> List[str]:
        """What the printer is good for.  An app that prints photos may leave out those that do not say "photo"."""
        told = [k for k in (self.printer.caps or {}).get("kinds", []) if k in KINDS]
        if told or self.kind in ("label", "receipt"):
            return told or [self.kind]
        out = ["document"]
        if self.kind != "document":
            out.append(self.kind)
        elif any(m.title.startswith("Envelope") for m in self.media):
            out.append("envelope")
        return out + (["photo"] if self.color else [])


# ---------------------------------------------------------------- the service

class IppService:
    MAX_JOB = 2_000_000_000              # bytes per job

    def __init__(self, store, spooler: Spooler, settings: Optional[Dict[str, Any]] = None):
        self.store, self.spooler = store, spooler
        self.settings = settings if settings is not None else {}     # the store's own, so later changes are seen
        self.started = time.time()
        self.changed: Dict[str, Tuple[tuple, float]] = {}
        self.identify: Callable[[Printer, str], None] = lambda printer, message: None
        self.trouble: Callable[[str], None] = lambda text: None          # told about faults of our own
        self.base = ("http", "localhost", 8631)
        self._here = threading.local()       # the name each client used for us; requests run side by side

    # ------------------------------------------------------------ entry point
    def handle(self, path: str, body: BinaryIO, host: str, tell: Callable[[str], None] = lambda text: None) -> bytes:
        """The answer to one request.  `tell` hears what was asked for, and why if it was refused."""
        try:
            req = c.read(body)
        except c.IppError:
            tell("not an IPP message")
            return self._reply(c.Message(BAD_REQUEST, 1, (2, 0)), "This is not a valid IPP message.").encode()
        asked = OPERATIONS.get(req.code, "operation 0x%04x" % req.code)
        version = req.version if req.version in ((1, 1), (2, 0)) else (2, 0)
        out = c.Message(OK, req.request_id, version)
        self._here.host = host
        try:
            try:
                groups = self._dispatch(path, req, body)
                ignored = getattr(req, "ignored", None)
                if ignored:
                    out.code = OK_IGNORED
                    groups = [c.Group(c.UNSUPPORTED, _echo(ignored))] + groups
                self._reply(out, "ignored: " + ", ".join(a.name for a in ignored) if ignored else "successful-ok")
                out.groups += groups
            except Reply as r:
                out.code = r.status
                self._reply(out, r.message)
                if r.unsupported:
                    out.groups.append(c.Group(c.UNSUPPORTED, _echo(r.unsupported)))
            except PrintglotError as e:
                out.code = NOT_ACCEPTING if "not accepting" in str(e) else TEMPORARY if "disk" in str(e) else INTERNAL
                self._reply(out, str(e))
            tell(asked if out.code == OK else "%s (0x%04x, %s)" % (asked, out.code, out.groups[0].get("status-message")))
            return out.encode()
        except (ConnectionError, TimeoutError, socket.timeout):
            raise                            # the sender went away; the web server closes the connection
        except Exception as e:               # a fault of our own must cost one answer, never the connection
            self.trouble("%s: %s" % (type(e).__name__, str(e)[:200]))
            return self._reply(c.Message(INTERNAL, req.request_id, version),
                               "Printglot could not handle this request.").encode()
        finally:
            self._here.host = None

    @staticmethod
    def _reply(m: c.Message, text: str) -> c.Message:
        m.groups.insert(0, c.Group(c.OPERATION, [
            c.charset("attributes-charset", "utf-8"), c.language("attributes-natural-language", "en"),
            c.text("status-message", (text or "error")[:255])]))
        return m

    def _dispatch(self, path, req, body) -> List[c.Group]:
        if req.version[0] not in (1, 2):
            raise Reply(NO_VERSION, "IPP version %d.%d is not supported." % req.version)
        if req.request_id < 1:
            raise Reply(BAD_REQUEST, "The request number must be 1 or more.")
        if not req.groups or req.groups[0].tag != c.OPERATION:
            raise Reply(BAD_REQUEST, "The operation attributes are missing.")
        op = req.groups[0]
        last = 0
        for g in req.groups:
            if g.tag < last and g.tag != c.JOB:
                raise Reply(BAD_REQUEST, "The attribute groups are out of order.")
            last = g.tag
        if len(op) < 2 or op[0].name != "attributes-charset" or op[1].name != "attributes-natural-language":
            raise Reply(BAD_REQUEST, "The request must start with its character set and language.")
        if str(op[0].value).lower() not in ("utf-8", "us-ascii"):
            raise Reply(BAD_CHARSET, "Only UTF-8 is supported.", [op[0]])
        printer, job = self._target(path, op)
        todo = {PRINT_JOB: self._print_job, VALIDATE_JOB: self._validate, CREATE_JOB: self._create,
                SEND_DOCUMENT: self._send_document, CANCEL_JOB: self._cancel, GET_JOB: self._get_job,
                GET_JOBS: self._get_jobs, GET_PRINTER: self._get_printer, CANCEL_MY_JOBS: self._cancel_mine,
                CLOSE_JOB: self._close, IDENTIFY: self._identify}.get(req.code)
        if not todo:
            raise Reply(NO_OPERATION, "That operation is not supported.")
        return todo(printer, job, req, op, body)

    def _target(self, path, op) -> Tuple[Printer, Optional[Job]]:
        uri = op.get("printer-uri") or op.get("job-uri")
        if not uri:
            raise Reply(BAD_REQUEST, "The request does not name a printer.")
        m = re.match(r"^[a-z]+://[^/]*(/[^?#]*)", str(uri))
        named = m.group(1) if m else ""
        job = None
        m = re.match(r"^/ipp/print/([a-z0-9_-]+)(?:/(\d+))?/?$", named)
        printer = self.store.get(m.group(1)) if m else None
        if named.rstrip("/") in ("", "/ipp/print", "/ipp") and not printer:       # the default printer
            printer = self.default()
        if not printer or not printer.shared:
            raise Reply(NOT_FOUND, "There is no printer at that address.")
        jid = m.group(2) if m and m.group(2) else op.get("job-id")
        if jid is not None:
            if isinstance(jid, str) and jid.isdigit() and len(jid) < 10:
                jid = int(jid)
            if not isinstance(jid, int) or isinstance(jid, bool):
                raise Reply(BAD_REQUEST, "The job number is not a number.")
            job = self.spooler.get(jid)
            if not job or job.printer_id != printer.id:
                raise Reply(NOT_FOUND, "There is no job number %d." % jid)
        return printer, job

    def default(self) -> Optional[Printer]:
        ps = [p for p in self.store.all() if p.shared]
        want = self.store.settings.get("default")
        return next((p for p in ps if p.id == want), ps[0] if ps else None)

    # ------------------------------------------------------------ addresses
    def _host(self, host: Optional[str] = None) -> str:
        """The name to put into addresses: the one given, the one this request came in on, or our own."""
        return host or getattr(self._here, "host", None) or "%s:%d" % self.base[1:]

    def printer_uri(self, p: Printer, scheme: Optional[str] = None, host: Optional[str] = None) -> str:
        return "%s://%s/ipp/print/%s" % (scheme or ("ipps" if self.base[0] == "https" else "ipp"), self._host(host), p.id)

    def _web(self, path: str) -> str:
        return "%s://%s%s" % (self.base[0], self._host(), path)

    # ------------------------------------------------------------ settings on a job
    def _options(self, p: Printer, req: c.Message, op: c.Group) -> JobOptions:
        offer = Offer(p)
        g = req.group(c.JOB)
        bad: List[c.Attr] = []
        o = JobOptions(title=clean(str(op.get("job-name") or op.get("document-name") or "Untitled"), 200) or "Untitled",
                       user=clean(str(op.get("requesting-user-name") or "anonymous"), 100) or "anonymous")

        def pick(name, allowed, kind=str):
            a = g.attr(name)
            if a is None:
                return None
            v = a.value
            ok = isinstance(v, kind) and (allowed(v) if callable(allowed) else v in allowed)
            if not ok or len(a.values) != 1:
                bad.append(a)
                return None
            return v

        o.copies = pick("copies", lambda v: 1 <= v <= 999, int) or 1
        o.sides = pick("sides", (ONE_SIDED, LONG_EDGE, SHORT_EDGE) if offer.duplex else (ONE_SIDED,)) or ONE_SIDED
        mode = pick("print-color-mode", COLOR_MODES + ("auto-monochrome", "bi-level", "process-monochrome"))
        o.color = {None: "auto", "auto-monochrome": "monochrome", "bi-level": "monochrome",
                   "process-monochrome": "monochrome"}.get(mode, mode)
        o.quality = pick("print-quality", (3, 4, 5), int) or 4
        o.scaling = pick("print-scaling", SCALINGS) or "auto"
        o.orientation = pick("orientation-requested", (3, 4, 5, 6), int) or 3
        ranges = g.attr("page-ranges")
        if ranges is not None:
            if all(isinstance(r, tuple) and 1 <= r[0] <= r[1] for r in ranges.values) and all(
                    a[1] < b[0] for a, b in zip(ranges.values, ranges.values[1:])):
                o.page_ranges = [tuple(r) for r in ranges.values]
            else:
                bad.append(ranges)
        names = {m.name: m for m in offer.media}
        want = pick("media", lambda v: v in names or self._size_ok(offer, v))
        col = g.attr("media-col")
        if col is not None and isinstance(col.value, c.Group):
            size = col.value.get("media-size")
            name = col.value.get("media-size-name")
            if isinstance(size, c.Group):
                x, y = size.get("x-dimension"), size.get("y-dimension")
                try:
                    m = from_size(x, y) if isinstance(x, int) and isinstance(y, int) else None
                except ValueError:
                    m = None
                if m and (m.name in names or self._size_ok(offer, m.name)):
                    want = m.name
                else:
                    bad.append(col)
            elif isinstance(name, str):
                want = name if name in names else want
            t = col.value.get("media-type")
            if isinstance(t, str):
                o.media_type = clean(t, 60)
        o.media = want or offer.default
        unknown = [c.Attr(a.name, c.UNSUPPORTED_VALUE, []) for a in g if a.name not in KNOWN_JOB_ATTRS]
        if (bad or unknown) and op.get("ipp-attribute-fidelity") is True:
            raise Reply(BAD_VALUES, "The printer cannot honor every setting of this job.", bad + unknown)
        req.ignored = bad + unknown
        return o

    @staticmethod
    def _size_ok(offer: Offer, name) -> bool:
        """Sizes beyond the list are fine as long as they are no wider than the paper path."""
        try:
            m = lookup(str(name))
        except ValueError:
            return False
        return m.width <= max(x.width for x in offer.media) + 100 and not m.is_roll and m.width >= 1000

    def _format(self, p: Printer, op: c.Group) -> str:
        fmt = str(op.get("document-format") or OCTET)
        allowed = Offer(p).formats
        for f in allowed:
            if f.lower() == fmt.lower().split(";")[0].strip():
                return f
        a = op.attr("document-format")
        raise Reply(BAD_FORMAT, "This printer cannot take documents of type %s." % clean(fmt, 80), [a] if a else None)

    def _compression(self, op: c.Group) -> str:
        a = op.attr("compression")
        v = str(a.value) if a else "none"
        if v not in ("none", "gzip", "deflate"):
            raise Reply(BAD_COMPRESSION, "That kind of compression is not supported.", [a])
        return v

    def _receive(self, body: BinaryIO, compression: str) -> str:
        """Save the document to the spool folder, unpacking it on the way."""
        self.spooler.check_room()
        path = self.spooler.spool_path()
        size = checked = 0
        z = None
        try:
            with _Stored(path) as f:
                while True:
                    b = body.read(65536)
                    if not b:
                        break
                    if size - checked > 64_000_000:
                        self.spooler.check_room()
                        checked = size
                    if z is None and compression != "none":
                        # IPP "deflate" is the bare format (RFC 1951), but some clients
                        # add the zlib wrapper (RFC 1950).  The first two bytes tell.
                        if compression == "gzip":
                            z = zlib.decompressobj(31)
                        else:
                            if len(b) < 2:
                                b += body.read(1)
                            wrapped = len(b) > 1 and b[0] & 15 == 8 and (b[0] << 8 | b[1]) % 31 == 0
                            z = zlib.decompressobj(15 if wrapped else -15)
                    while b:
                        out = z.decompress(b, 1 << 20) if z else b
                        b = z.unconsumed_tail if z else b""
                        size += len(out)
                        if size > self.MAX_JOB:
                            raise Reply(TOO_LARGE, "The document is too large.")
                        f.write(out)
                if z:
                    f.write(z.flush())
                    if not z.eof:
                        raise zlib.error("cut short")
        except zlib.error:
            os.unlink(path)
            raise Reply(BAD_DATA, "The compressed document is damaged.")
        except BaseException:
            if os.path.exists(path):
                os.unlink(path)
            raise
        return path

    # ------------------------------------------------------------ operations
    def _accepting(self, p: Printer):
        if not p.accepting:
            raise Reply(NOT_ACCEPTING, "The printer is not accepting jobs right now.")

    def _validate(self, p, job, req, op, body):
        self._accepting(p)
        self._format(p, op)
        self._compression(op)
        self._options(p, req, op)
        return []

    def _print_job(self, p, job, req, op, body):
        self._accepting(p)
        fmt, comp, opts = self._format(p, op), self._compression(op), self._options(p, req, op)
        path = self._receive(body, comp)
        if not os.path.getsize(path):
            os.unlink(path)
            raise Reply(BAD_REQUEST, "The job has no document.")
        fmt = self._settle(p, path, fmt)
        try:
            j = self.spooler.create(p, opts, fmt)
        except PrintglotError:
            os.unlink(path)
            raise
        j.ticket = _ticket(req.group(c.JOB))
        self.spooler.attach(j, path, fmt)
        return [self._job_group(p, j, _BRIEF)]

    def _settle(self, p: Printer, path: str, fmt: str) -> str:
        """Check that a document is what it claims to be."""
        if fmt != OCTET:
            return fmt
        try:
            return from_network(path, self.settings)
        except DocumentError as e:
            os.unlink(path)
            raise Reply(BAD_FORMAT, str(e))

    def _create(self, p, job, req, op, body):
        self._accepting(p)
        opts = self._options(p, req, op)
        j = self.spooler.create(p, opts)
        j.ticket = _ticket(req.group(c.JOB))
        return [self._job_group(p, j, _BRIEF)]

    def _send_document(self, p, job, req, op, body):
        if job is None:
            raise Reply(BAD_REQUEST, "The request does not say which job the document belongs to.")
        if job.done or job.document_closed:
            raise Reply(NO_MULTIPLE if job.document_closed else NOT_POSSIBLE, "That job already has its document.")
        if op.attr("last-document") is None:
            raise Reply(BAD_REQUEST, "The request does not say whether this is the last document.")
        fmt, comp = self._format(p, op), self._compression(op)
        with self.spooler.arriving(job):     # a long upload is not a forgotten job
            path = self._receive(body, comp)
        if not os.path.getsize(path):
            os.unlink(path)
            if op.get("last-document"):
                self.spooler.cancel(job, "job-canceled-by-user")
            return [self._job_group(p, job, _BRIEF)]
        fmt = self._settle(p, path, fmt)
        self.spooler.attach(job, path, fmt)
        return [self._job_group(p, job, _BRIEF)]

    def _close(self, p, job, req, op, body):
        if job is None:
            raise Reply(BAD_REQUEST, "The request does not name a job.")
        if not job.document_closed and not job.done:
            self.spooler.cancel(job, "aborted-by-system")
        return []

    def _cancel(self, p, job, req, op, body):
        if job is None:
            raise Reply(BAD_REQUEST, "The request does not name a job.")
        who = clean(str(op.get("requesting-user-name") or "anonymous"), 100)
        if job.options.user not in (who, "anonymous") and self.settings.get("strict_users"):
            raise Reply(FORBIDDEN, "Only the person who printed a job can cancel it.")
        if not self.spooler.cancel(job):
            raise Reply(NOT_POSSIBLE, "That job is already finished.")
        return []

    def _cancel_mine(self, p, job, req, op, body):
        who = clean(str(op.get("requesting-user-name") or "anonymous"), 100)
        ids = op.all("job-ids")
        for j in self.spooler.jobs(p.id):
            if j.options.user == who and (not ids or j.id in ids):
                self.spooler.cancel(j)
        return []

    def _identify(self, p, job, req, op, body):
        self.identify(p, clean(str(op.get("message") or ""), 200))
        return []

    def _get_job(self, p, job, req, op, body):
        if job is None:
            raise Reply(BAD_REQUEST, "The request does not name a job.")
        return [self._job_group(p, job, self._wanted(op))]

    def _get_jobs(self, p, job, req, op, body):
        which = str(op.get("which-jobs") or "not-completed")
        if which not in ("completed", "not-completed", "all"):
            raise Reply(BAD_VALUES, "Unknown job filter.", [op.attr("which-jobs")])
        limit = op.get("limit")
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            limit = 500
        mine = op.get("my-jobs") is True
        who = clean(str(op.get("requesting-user-name") or "anonymous"), 100)
        jobs = [j for j in self.spooler.jobs(p.id)
                if (which == "all" or j.done == (which == "completed")) and (not mine or j.options.user == who)]
        jobs.sort(key=lambda j: -(j.finished or 0) if which == "completed" else j.id)
        want = self._wanted(op, ("job-id", "job-uri"))
        return [self._job_group(p, j, want) for j in jobs[:limit]]

    def _get_printer(self, p, job, req, op, body):
        fmt = op.get("document-format")
        if fmt:
            self._format(p, op)
        want = self._wanted(op)
        return [c.Group(c.PRINTER, [a for a in self.printer_attributes(p) if want(a.name)])]

    @staticmethod
    def _wanted(op, usual: Tuple[str, ...] = ("all",)) -> Callable[[str], bool]:
        """Which attributes the client asked for, as a test on the name."""
        names = {str(x) for x in op.all("requested-attributes")} or set(usual)

        def test(name: str) -> bool:
            if name in names:
                return True
            if name == "media-col-database":             # large, so sent only when asked for by name
                return False
            if "all" in names:
                return True
            template = _is_template(name)
            return template if "job-template" in names else (
                not template if names & {"printer-description", "job-description"} else False)
        return test

    # ------------------------------------------------------------ describing jobs
    def _job_group(self, p: Printer, j: Job, want) -> c.Group:
        up = lambda t: max(1, int(t - self.started) + 1)
        stamp = lambda t: datetime.datetime.fromtimestamp(t).astimezone()
        reason = j.reason
        g = c.Group(c.JOB, [
            c.integer("job-id", j.id), c.uri("job-uri", self.printer_uri(p) + "/%d" % j.id),
            c.integer("job-printer-up-time", up(time.time())), c.uri("job-printer-uri", self.printer_uri(p)),
            c.name_("job-name", j.options.title), c.name_("job-originating-user-name", j.options.user),
            c.enum("job-state", j.state), c.keyword("job-state-reasons", reason),
            c.text("job-state-message", j.told(p)),
            c.integer("time-at-creation", up(j.created)),
            c.integer("time-at-processing", up(j.started)) if j.started else c.no_value("time-at-processing"),
            c.integer("time-at-completed", up(j.finished)) if j.finished else c.no_value("time-at-completed"),
            c.when("date-time-at-creation", stamp(j.created)),
            c.when("date-time-at-processing", stamp(j.started)) if j.started else c.no_value("date-time-at-processing"),
            c.when("date-time-at-completed", stamp(j.finished)) if j.finished else c.no_value("date-time-at-completed"),
            c.integer("job-impressions", j.pages_total) if j.pages_total else c.no_value("job-impressions"),
            c.integer("job-impressions-completed", j.pages_done),
            c.integer("job-media-sheets-completed", (j.pages_done + 1) // 2 if j.options.duplex else j.pages_done),
            c.integer("job-k-octets", (j.size + 1023) // 1024),
            c.mime("document-format-supplied", j.format), c.uri("job-uuid", "urn:uuid:" + _job_uuid(p, j)),
            c.keyword("compression-supplied", "none"),
        ])
        o = j.options
        g += [c.integer("copies", o.copies), c.keyword("sides", o.sides), c.keyword("media", o.media or "auto"),
              c.keyword("print-color-mode", o.color), c.enum("print-quality", o.quality),
              c.keyword("print-scaling", o.scaling), c.enum("orientation-requested", o.orientation)]
        have = {a.name for a in g}
        g += [a for a in (j.ticket or []) if a.name not in have]
        return c.Group(c.JOB, [a for a in g if want(a.name)])

    # ------------------------------------------------------------ describing printers
    def _state(self, p: Printer) -> Tuple[int, str, str]:
        j = self.spooler.busy(p.id)
        if j and j.state == STOPPED:
            return 5, "connecting-to-device", j.told(p) or "Not answering."
        if j and j.message in TROUBLE:
            return 5, TROUBLE[j.message], j.message
        if j:
            return 4, "none", j.told(p) or "Printing."
        return (3, "none", "Ready.") if p.accepting else (5, "paused", "Not accepting jobs.")

    def _config_time(self, p: Printer) -> float:
        key = (p.name, p.uri, p.language, str(p.dpi), p.color, p.duplex, p.media, str(p.media_ready), str(p.options), p.location)
        old = self.changed.get(p.id)
        if not old or old[0] != key:
            self.changed[p.id] = (key, time.time())
        return self.changed[p.id][1]

    def printer_attributes(self, p: Printer) -> List[c.Attr]:
        o = Offer(p)
        now = time.time()
        up = lambda t: max(1, int(t - self.started) + 1)
        stamp = lambda t: datetime.datetime.fromtimestamp(t).astimezone()
        state, reason, message = self._state(p)
        conf = self._config_time(p)
        make = p.make_model or o.lang.title
        default = next(m for m in o.media if m.name == o.default)
        types = ["sgray_8", "black_1"] + (["srgb_8"] if o.color else [])
        cmds = "PDF,PWGRaster,AppleRaster,JPEG"
        did = "MFG:%s;MDL:%s;CMD:%s;" % (PRODUCT, clean(make, 60).replace(";", " "), cmds)
        small, large = min(m.width for m in o.media), max(m.width for m in o.media)
        short, tall = min(m.height for m in o.media), max(m.height for m in o.media)
        low = "custom_min_%gx%gmm" % (small / 100, short / 100)
        high = "custom_max_%gx%gmm" % (large / 100, tall / 100)
        uid = p.uuid if re.match(r"^[0-9a-f-]{36}$", p.uuid) else "00000000-0000-0000-0000-000000000000"
        a = [
            c.charset("charset-configured", "utf-8"), c.charset("charset-supported", "utf-8", "us-ascii"),
            c.boolean("color-supported", o.color), c.keyword("compression-supported", "none", "gzip", "deflate"),
            c.integer("copies-default", 1), c.rng("copies-supported", (1, 999)),
            c.mime("document-format-default", OCTET), c.mime("document-format-supported", *o.formats),
            c.enum("finishings-default", 3), c.enum("finishings-supported", 3),
            c.language("generated-natural-language-supported", "en"),
            c.keyword("identify-actions-default", "display"), c.keyword("identify-actions-supported", "display"),
            c.keyword("ipp-features-supported", "ipp-everywhere", "ipp-everywhere-server"),
            c.keyword("ipp-versions-supported", "1.1", "2.0"),
            c.keyword("job-creation-attributes-supported", *JOB_ATTRS),
            c.boolean("job-ids-supported", True), c.rng("job-impressions-supported", (0, 99999)),
            c.rng("job-k-octets-supported", (0, self.MAX_JOB // 1024)), c.integer("job-priority-default", 50),
            c.integer("job-priority-supported", 1), c.keyword("job-sheets-default", "none"),
            c.keyword("job-sheets-supported", "none"),
            *[c.integer("media-%s-margin-supported" % s, *sorted({o.margins(m)[s] for m in o.media}))
              for s in ("bottom", "left", "right", "top")],
            c.coll("media-col-database", *[o.media_col(m) for m in o.media],
                   [c.coll("media-size", [c.rng("x-dimension", (small, large)), c.rng("y-dimension", (short, tall))]),
                    *[c.integer("media-%s-margin" % s, v) for s, v in o.margins(default).items()]]),
            c.coll("media-col-default", o.media_col(default)),
            # A tray for each size, because one tray with several sizes confuses iPads (OpenPrinting/cups, issue 738).
            c.coll("media-col-ready", *[o.media_col(m, "auto.%d" % i if i > 1 else "auto") for i, m in enumerate(o.ready, 1)]),
            c.keyword("media-col-supported", "media-bottom-margin", "media-left-margin", "media-right-margin",
                      "media-size", "media-size-name", "media-source", "media-top-margin", "media-type"),
            c.keyword("media-default", o.default), c.keyword("media-ready", *[m.name for m in o.ready]),
            c.coll("media-size-supported",
                   *[[c.integer("x-dimension", m.width), c.integer("y-dimension", m.height)] for m in o.media],
                   [c.rng("x-dimension", (small, large)), c.rng("y-dimension", (short, tall))]),
            c.keyword("media-source-supported", "auto", "main"), c.keyword("media-type-supported", *o.media_types),
            c.keyword("media-supported", *[m.name for m in o.media], low, high),
            c.keyword("multiple-document-handling-default", "separate-documents-collated-copies"),
            c.keyword("multiple-document-handling-supported", "separate-documents-collated-copies",
                      "separate-documents-uncollated-copies"),
            c.boolean("multiple-document-jobs-supported", False), c.integer("multiple-operation-time-out", Spooler.FORGOTTEN),
            c.keyword("multiple-operation-time-out-action", "abort-job"), c.language("natural-language-configured", "en"),
            c.enum("operations-supported", *OPERATIONS),
            c.enum("orientation-requested-default", 3), c.enum("orientation-requested-supported", 3, 4, 5, 6),
            c.keyword("output-bin-default", "face-down"), c.keyword("output-bin-supported", "face-down"),
            c.keyword("overrides-supported", "document-number", "pages"),
            c.boolean("page-ranges-supported", True), c.integer("pages-per-minute", 10),
            *([c.integer("pages-per-minute-color", 5)] if o.color else []),
            c.keyword("pdf-versions-supported", "iso-32000-1_2008", "adobe-1.4", "adobe-1.5", "adobe-1.6", "adobe-1.7"),
            c.keyword("pdl-override-supported", "attempted"), c.boolean("preferred-attributes-supported", False),
            # Not "auto": CUPS turns that into gray for color printers.
            c.keyword("print-color-mode-default", "color" if o.color else "monochrome"),
            c.keyword("print-color-mode-supported", *(COLOR_MODES if o.color else ("auto", "monochrome"))),
            c.keyword("print-content-optimize-default", "auto"), c.keyword("print-content-optimize-supported", "auto"),
            c.enum("print-quality-default", 4), c.enum("print-quality-supported", 3, 4, 5),
            c.keyword("print-rendering-intent-default", "auto"), c.keyword("print-rendering-intent-supported", "auto"),
            c.keyword("print-scaling-default", "auto"), c.keyword("print-scaling-supported", *SCALINGS),
            c.when("printer-config-change-date-time", stamp(conf)), c.integer("printer-config-change-time", up(conf)),
            c.when("printer-current-time", stamp(now)), c.text("printer-device-id", did),
            c.name_("printer-dns-sd-name", p.name), c.keyword("printer-get-attributes-supported", "document-format"),
            c.unknown("printer-geo-location"), c.uri("printer-icons", *[self._web("/icon-%d.png" % s) for s in (48, 128, 512)]),
            c.text("printer-info", p.name), c.boolean("printer-is-accepting-jobs", p.accepting),
            c.keyword("printer-kind", *o.kinds), c.text("printer-location", p.location),
            c.text("printer-make-and-model", make), c.uri("printer-more-info", self._web("/#" + p.id)),
            c.name_("printer-name", p.id), c.text("printer-organization", ""), c.text("printer-organizational-unit", ""),
            c.resolution("printer-resolution-default", o.dpis[0]), c.resolution("printer-resolution-supported", *o.dpis),
            c.enum("printer-state", state), c.when("printer-state-change-date-time", stamp(conf)),
            c.integer("printer-state-change-time", up(conf)), c.text("printer-state-message", message),
            c.keyword("printer-state-reasons", reason), c.uri("printer-supply-info-uri", self._web("/#" + p.id)),
            c.octets("printer-supply", b"index=1;class=other;type=unknown;unit=percent;maxcapacity=100;level=-2;"
                                       b"colorantname=unknown;"),
            c.text("printer-supply-description", "Supply level not reported"),
            c.integer("printer-up-time", up(now)), c.uri("printer-uri-supported", self.printer_uri(p)),
            c.uri("printer-uuid", "urn:uuid:" + uid),
            c.resolution("pwg-raster-document-resolution-supported", *o.dpis),
            c.keyword("pwg-raster-document-sheet-back", "normal"),
            c.keyword("pwg-raster-document-type-supported", *types),
            c.integer("queued-job-count", sum(1 for j in self.spooler.jobs(p.id) if not j.done)),
            c.keyword("sides-default", ONE_SIDED),
            c.keyword("sides-supported", *((ONE_SIDED, LONG_EDGE, SHORT_EDGE) if o.duplex else (ONE_SIDED,))),
            c.keyword("urf-supported", *o.urf), c.keyword("uri-authentication-supported", "none"),
            c.keyword("uri-security-supported", "tls" if self.base[0] == "https" else "none"),
            c.keyword("which-jobs-supported", "completed", "not-completed", "all"),
        ]
        if self.settings.get("announce_mopria"):
            # Windows may look for this key before using its built-in driver.  It
            # is off by default because this software has not been certified.
            a.append(c.text("mopria-certified", "1.3"))
        return a

    def txt_record(self, p: Printer) -> Dict[str, str]:
        """What Bonjour tells phones and computers about this printer."""
        o = Offer(p)
        biggest = max(m.width for m in o.media)
        host = "%s:%d" % self.base[1:]
        t = {"txtvers": "1", "qtotal": "1", "rp": "ipp/print/" + p.id, "ty": (p.make_model or o.lang.title)[:120],
             "adminurl": "%s://%s/#%s" % (self.base[0], host, p.id), "note": p.location[:120],
             "priority": "25", "product": "(%s)" % (p.make_model or o.lang.title)[:100].replace("(", "").replace(")", ""),
             "pdl": ",".join(f for f in o.formats if f != TEXT)[:240], "UUID": p.uuid,
             "Color": "T" if o.color else "F", "Duplex": "T" if o.duplex else "F", "URF": ",".join(o.urf),
             "kind": ",".join(o.kinds), "PaperMax": "<legal-A4" if biggest < 20900 else "legal-A4" if biggest < 22000 else "tabloid-A3"
             if biggest < 30000 else ">isoC-A2", "Scan": "F", "Fax": "F"}
        if self.settings.get("announce_mopria"):
            t["mopria-certified"] = "1.3"
        return t


class _Stored:
    """The spool file being written.  A full disk is the computer's trouble, not the sender's connection."""

    def __init__(self, path: str):
        self.path = path

    def __enter__(self):
        try:
            self.f = open(self.path, "wb")
        except OSError:
            raise Reply(TEMPORARY, "This computer could not store the document.")
        return self

    def write(self, data: bytes):
        try:
            self.f.write(data)
        except OSError:
            raise Reply(TEMPORARY, "This computer could not store the document. Its disk may be full.")

    def __exit__(self, *a):
        try:
            self.f.close()
        except OSError:
            if a[0] is None:
                raise Reply(TEMPORARY, "This computer could not store the document. Its disk may be full.")


def _echo(attrs: List[c.Attr]) -> List[c.Attr]:
    """What a client sent, as it may be sent back: without values where those cannot be written again."""
    return [a if c.sendable(a) else c.Attr(a.name[:255], c.UNSUPPORTED_VALUE, []) for a in attrs[:200] if a is not None]


def _ticket(g: c.Group) -> List[c.Attr]:
    """The client's own settings for a job, kept so that it can read them back.

    Only the settings this printer knows, only what can be written again, and not much of it:
    a job is remembered for a long time and listed for anyone who asks.
    """
    return [a for a in g if a.name in KNOWN_JOB_ATTRS and c.sendable(a, 1024)][:40]


def _job_uuid(p: Printer, j: Job) -> str:
    import uuid
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "%s/%d/%f" % (p.uuid, j.id, j.created)))


_TEMPLATE = {"copies", "finishings", "job-hold-until", "job-priority", "job-sheets", "media", "media-col",
             "multiple-document-handling", "number-up", "orientation-requested", "output-bin", "page-ranges",
             "print-color-mode", "print-content-optimize", "print-quality", "print-rendering-intent",
             "print-scaling", "printer-resolution", "sides"}


def _is_template(name: str) -> bool:
    return re.sub(r"-(default|supported|ready|database)$", "", name) in _TEMPLATE


def _BRIEF(name: str) -> bool:
    """What every reply about a new job contains."""
    return name in ("job-id", "job-uri", "job-state", "job-state-reasons", "job-state-message")
