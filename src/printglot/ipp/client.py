"""Talking to real IPP printers, including AirPrint and IPP Everywhere models."""
from __future__ import annotations

import hashlib
import http.client
import io
import re
import select
import socket
import ssl
import tempfile
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

from .. import __version__
from ..deviceid import best_language, clean, parse
from ..errors import CHECK, PrintglotError, SendFailed, Unreachable
from ..page import ONE_SIDED, JobOptions
from . import codec as c

PRINT_JOB, VALIDATE_JOB, CANCEL_JOB, GET_JOB, GET_PRINTER, IDENTIFY = 0x2, 0x4, 0x8, 0x9, 0xB, 0x3C
_FINAL = {7: "canceled", 8: "aborted", 9: "completed"}
REASONS = {
    "media-empty": "The printer is out of paper.", "media-needed": "The printer needs paper loaded.",
    "media-jam": "Paper is jammed in the printer.", "toner-empty": "The printer is out of toner.",
    "marker-supply-empty": "The printer is out of ink or toner.", "door-open": "A door on the printer is open.",
    "cover-open": "The printer's cover is open.", "input-tray-missing": "The paper tray is missing.",
    "output-area-full": "The output tray is full.", "paused": "The printer is paused.",
    "offline": "The printer is offline.", "shutdown": "The printer is switched off.",
}


def explain(reasons: Iterable[str]) -> str:
    for r in reasons:
        r = re.sub(r"-(error|warning|report)$", "", str(r))
        if r in REASONS:
            return REASONS[r]
    return ""


_GO_ON = re.compile(rb"HTTP/1\.\d 1\d\d[^\n]*\n(?:[^\r\n][^\n]*\n)*\r?\n")       # "100 Continue" is no answer yet
_LATER = (BlockingIOError, ssl.SSLWantReadError, ssl.SSLWantWriteError)


class _Line(io.RawIOBase):
    """The connection to a printer while a document goes out.

    It waits as long as the printer needs, which may be out of paper, and it listens meanwhile.  A printer that is
    busy, or cannot take a document of unknown length, says so at once and then reads no further.  Whoever only
    sends finds a broken connection and never learns why.
    """

    def __init__(self, sock: socket.socket, ctx):
        super().__init__()
        self.sock, self.ctx = sock, ctx
        self.heard = bytearray()                 # the answer, as far as it has come
        self.go = self.gone = False              # the printer has said "100 Continue"; it has closed the connection
        sock.setblocking(False)

    def _hear(self) -> None:
        try:
            said = self.sock.recv(4096)
        except _LATER:
            return
        except OSError:
            said = b""
        self.heard += said
        self.gone = self.gone or not said
        m = _GO_ON.match(self.heard)
        if m:
            self.go = True
            del self.heard[:m.end()]

    def pause(self, seconds: float) -> None:
        """Give the printer a moment to turn the job down, while there is nothing on its way that could cut it short."""
        self.go = False
        end = time.monotonic() + seconds
        while not (self.go or self.heard or self.gone) and time.monotonic() < end:
            if select.select([self.sock], [], [], 0.1)[0]:
                self._hear()

    def refused(self) -> bool:
        """Has the printer turned the job down before it had all of it, or closed the connection?"""
        if self.gone:
            return True
        m = re.match(rb"HTTP/1\.\d ([2-9]\d\d)", self.heard)
        if not m or m.group(1) != b"200":
            return bool(m)
        head, _, body = self.heard.partition(b"\r\n\r\n")
        if b"chunked" in head.lower():
            body = body.partition(b"\r\n")[2]
        return body[2:3] > b"\0"                 # an IPP status of 0x0100 or more; after any other it still reads on

    def put(self, data: bytes) -> bool:
        """Send all of this, however long it takes.  False when the printer does not want it."""
        view = memoryview(data)
        while view:
            self.ctx.check()
            r, w, _ = select.select([self.sock] if len(self.heard) < 65536 else [], [self.sock], [], 1.0)
            if r:
                self._hear()
            if self.refused():
                return False
            if w:
                try:
                    n = self.sock.send(view)
                except _LATER:
                    n = 0
                except OSError:
                    self._hear()                 # it may have said why before it closed the connection
                    self.gone = True
                    continue
                if n:
                    view = view[n:]
                    self.ctx.moves()
                    continue
            self.ctx.waits()
        return True

    def answer(self, limit: float = 1800) -> http.client.HTTPResponse:
        """What the printer says about the job, which it may print to the last page first."""
        end = time.monotonic() + limit
        while not self.heard and not self.gone:
            if self.ctx.cancel.is_set():         # the answer holds the number by which the job can be canceled there
                end = min(end, time.monotonic() + 5)
            if time.monotonic() > end:
                self.ctx.check()
                raise SendFailed("The printer took the whole job, but has not said for half an hour what became of it.")
            if select.select([self.sock], [], [], 0.5)[0]:
                self._hear()
            else:
                self.ctx.waits()
        self.ctx.moves()
        self.sock.settimeout(30)
        r = http.client.HTTPResponse(self, method="POST")
        r.begin()
        return r

    # what HTTPResponse needs in order to read what has been heard already, and then the rest
    def makefile(self, _mode):
        return io.BufferedReader(self)

    def readable(self):
        return True

    def readinto(self, b):
        n = min(len(b), len(self.heard))
        if not n:
            return self.sock.recv_into(b)
        b[:n] = self.heard[:n]
        del self.heard[:n]
        return n


class IppClient:
    def __init__(self, uri: str, pin: Optional[str] = None, timeout: float = 15.0):
        s = urlsplit(uri)
        self.secure = s.scheme in ("ipps", "https")
        self.host = s.hostname or ""
        self.port = s.port or (443 if s.scheme == "https" else 80 if s.scheme == "http" else 631)
        self.path = s.path or "/ipp/print"
        if s.query:
            self.path += "?" + s.query
        shown = "[%s]" % self.host if ":" in self.host else self.host
        self.uri = "%s://%s:%d%s" % ("ipps" if self.secure else "ipp", shown, self.port, self.path)
        self.pin, self.seen_pin, self.timeout = pin, None, timeout
        self.version = (2, 0)
        self.http = 11                           # the version of HTTP in the printer's last answer: 10 or 11
        self.whole = False                       # it has to know the length of a job first, as some older printers do
        self._id = 0

    def _connect(self):
        if self.secure:
            # Printers sign their own certificates, so a name check proves nothing.
            # Instead the certificate is remembered when the printer is added and
            # must stay the same afterwards.
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            conn = http.client.HTTPSConnection(self.host, self.port, timeout=self.timeout, context=ctx)
        else:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            conn.connect()
        except ssl.SSLError:
            raise Unreachable("The printer at %s does not offer a secure connection Printglot can use." % self.host)
        except OSError:
            raise Unreachable("The printer at %s is not answering. %s" % (self.host, CHECK))
        if self.secure:
            self.seen_pin = hashlib.sha256(conn.sock.getpeercert(True) or b"").hexdigest()
            if self.pin and self.pin != self.seen_pin:
                conn.close()
                raise PrintglotError("The printer at %s is showing a different security certificate than before. "
                                     "If you reset or replaced it, remove and add it again." % self.host)
        return conn

    def message(self, op: int, *attrs: c.Attr) -> c.Message:
        self._id += 1
        g = c.Group(c.OPERATION, [c.charset("attributes-charset", "utf-8"),
                                  c.language("attributes-natural-language", "en"),
                                  c.uri("printer-uri", self.uri), *attrs])
        return c.Message(op, self._id, self.version, [g])

    def call(self, msg: c.Message, document: Optional[Iterable[bytes]] = None, length: Optional[int] = None,
             ctx=None) -> c.Message:
        head = msg.encode()
        conn = self._connect()
        sent = False
        try:
            conn.putrequest("POST", self.path, skip_accept_encoding=True)
            conn.putheader("Content-Type", "application/ipp")
            conn.putheader("User-Agent", "Printglot/%s IPP/2.0" % __version__)
            if document is None:
                conn.putheader("Content-Length", str(len(head)))
                conn.endheaders(head)
                r = conn.getresponse()
            else:
                pack = bytes
                if length is not None:
                    conn.putheader("Content-Length", str(len(head) + length))
                else:
                    pack = lambda b: b"%x\r\n%b\r\n" % (len(b), b)
                    conn.putheader("Transfer-Encoding", "chunked")
                    conn.putheader("Expect", "100-continue")
                conn.endheaders()
                line = _Line(conn.sock, ctx)
                if length is None:
                    line.pause(1.0)                  # for "411 Length Required"; an old printer does not know that it is asked
                line.put(pack(head))
                line.pause(0.3)                      # for "busy"
                for b in () if line.refused() else filter(len, document):
                    ctx.check()
                    ctx.begin()
                    ctx.sent += len(b)
                    if not line.put(pack(b)):
                        break
                    sent = True
                else:
                    if length is None:
                        line.put(b"0\r\n\r\n")
                r = line.answer()
            body = r.read(4_000_000)
            self.http = r.version
        except (OSError, http.client.HTTPException) as e:
            if sent:
                raise SendFailed("The connection to the printer was lost in the middle of the job.")
            raise Unreachable("The printer at %s stopped answering (%s)." % (self.host, type(e).__name__))
        finally:
            conn.close()
        if r.status == 503:
            raise Unreachable("The printer at %s is busy." % self.host)
        if r.status != 200:
            raise HttpStatus(r.status, self.host)
        try:
            return c.read(io.BytesIO(body))
        except c.IppError:
            raise PrintglotError("The device at %s answered, but not like a printer." % self.host)

    def attributes(self) -> c.Group:
        """Everything the printer says about itself."""
        last = None
        for version in ((2, 0), (1, 1), (1, 0)):
            self.version = version
            try:
                r = self.call(self.message(GET_PRINTER, c.keyword("requested-attributes", "all",
                                                                  "media-col-database")))
            except HttpStatus as e:
                last = e
                continue
            if r.code < 0x100:
                return r.group(c.PRINTER)
            last = PrintglotError("The printer refused to describe itself (IPP status 0x%04x)." % r.code)
        raise last or Unreachable("The printer is not answering.")

    def print_job(self, chunks_again, content_type: str, job: JobOptions, caps: Dict[str, Any], ctx) -> int:
        """Print a document.  chunks_again() must return a fresh stream each time it is called."""
        fmt = content_type
        known = [f for f in caps.get("formats", [])]
        for f in known:                              # match the printer's own spelling and case
            if f.lower() == content_type.lower():
                fmt = f
                break
        op = [c.name_("requesting-user-name", clean(job.user, 100) or "user"),
              c.name_("job-name", clean(job.title, 200) or "Untitled"), c.mime("document-format", fmt)]
        ticket = c.Group(c.JOB, self._ticket(job, caps))
        # Printers from before about 2010 speak IPP 1.1 or 1.0 and turn away a request marked 2.0.
        spoken = [v for v in caps.get("ipp_versions", []) if v in ("2.0", "1.1", "1.0")]
        if spoken and "2.0" not in spoken:
            self.version = (1, 1) if "1.1" in spoken else (1, 0)

        ask = IppClient(self.uri, self.pin, 5.0)     # a line of its own, and not so patient that a cancel has to wait
        ask.version = self.version

        def why() -> Optional[str]:
            try:
                return ask.trouble()
            except PrintglotError:
                ctx.why = lambda: None               # this one talks to one computer at a time
                return None
        ctx.why = why
        self.whole = self.whole or caps.get("http") == "1.0"
        before = ctx.sent                            # with earlier copies
        while True:
            ctx.sent = before
            msg = self.message(PRINT_JOB, *op)
            if ticket:
                msg.groups.append(ticket)
            if not self.whole:
                try:
                    r = self.call(msg, chunks_again(), None, ctx)
                except HttpStatus as e:
                    if e.status not in (400, 411, 413, 417, 501, 505):
                        raise
                    self.whole, ctx.sent = True, before
            if self.whole:
                with tempfile.TemporaryFile() as f:
                    for b in chunks_again():
                        ctx.check()
                        f.write(b)
                    n = f.tell()
                    f.seek(0)
                    r = self.call(msg, iter(lambda: f.read(65536), b""), n, ctx)
            if r.code == 0x0503 and self.version > (1, 0):       # "version not supported": nothing was printed
                self.version = (1, 1) if self.version > (1, 1) else (1, 0)
                continue
            break
        if r.code >= 0x100:
            detail = clean(str(r.group(c.OPERATION).get("status-message", "")), 200)
            if r.code in (0x0506, 0x0507, 0x0502):
                raise Unreachable("The printer is busy or not ready. " + detail)
            raise PrintglotError("The printer rejected the job (%s)." % (detail or "IPP status 0x%04x" % r.code))
        return int(r.group(c.JOB).get("job-id", 0) or 0)

    @staticmethod
    def _ticket(job: JobOptions, caps: Dict[str, Any]) -> List[c.Attr]:
        """Only settings the printer says it understands."""
        out = []
        if job.copies > 1 and caps.get("copies", 1) > 1:
            out.append(c.integer("copies", min(job.copies, caps["copies"])))
        if job.sides in caps.get("sides", []):
            out.append(c.keyword("sides", job.sides))
        if job.media and job.media in caps.get("media", []):
            out.append(c.keyword("media", job.media))
        modes = caps.get("color_modes", [])
        if job.color in modes and job.color != "auto":
            out.append(c.keyword("print-color-mode", job.color))
        if job.quality in caps.get("qualities", []):
            out.append(c.enum("print-quality", job.quality))
        return out

    def trouble(self) -> str:
        """What the printer says is wrong with it."""
        r = self.call(self.message(GET_PRINTER, c.keyword("requested-attributes", "printer-state-reasons")))
        if r.code >= 0x100:
            raise PrintglotError("The printer does not say how it is (IPP status 0x%04x)." % r.code)
        return explain(r.group(c.PRINTER).all("printer-state-reasons"))

    def watch(self, job_id: int, ctx, limit: float = 1800) -> None:
        """Follow the job until the printer says it is done, passing on problems."""
        end = time.monotonic() + limit
        pause, misses = 0.7, 0
        while job_id and time.monotonic() < end:
            if ctx.cancel.is_set():
                try:
                    self.call(self.message(CANCEL_JOB, c.integer("job-id", job_id),
                                           c.name_("requesting-user-name", clean(ctx.job.user, 100) or "user")))
                except PrintglotError:
                    pass
                ctx.check()
            try:
                r = self.call(self.message(GET_JOB, c.integer("job-id", job_id)))
            except PrintglotError:
                misses += 1
                if misses > 5:
                    return
                time.sleep(2)
                continue
            misses = 0
            if r.code >= 0x100:
                return                               # the printer has already forgotten the job: it is done
            g = r.group(c.JOB)
            state = g.get("job-state")
            if state in _FINAL:
                if state == 8:
                    raise PrintglotError("The printer gave up on the job. "
                                         + (explain(g.all("job-state-reasons")) or
                                            "It may not support this paper size or document type."))
                if state == 7:
                    raise PrintglotError("The job was canceled at the printer.")
                return
            try:
                ctx.report(self.trouble())
            except PrintglotError:
                pass
            time.sleep(pause)
            pause = min(5.0, pause * 1.4)


class HttpStatus(PrintglotError):
    def __init__(self, status: int, host: str):
        self.status = status
        hint = {401: "it needs a user name and password", 403: "it does not allow printing from this computer",
                404: "there is no printer at that path", 426: "it insists on a secure connection (use ipps://)"}
        super().__init__("The printer at %s refused the request (HTTP %d%s)."
                         % (host, status, ": " + hint[status] if status in hint else ""))


# ---------------------------------------------------------------- understanding what a printer can do

def _res(values) -> List[int]:
    out = set()
    for v in values:
        if not (isinstance(v, tuple) and len(v) == 3 and all(isinstance(n, int) for n in v)):
            continue                             # a printer may answer anything at all
        x, y, unit = v
        if unit == 4:
            x, y = round(x * 2.54), round(y * 2.54)
        if x == y and 72 <= x <= 2400:
            out.add(int(x))
    return sorted(out)


def _words(values, limit: int = 300) -> List[str]:
    """The text values among what a printer answered, and not too many of them."""
    return [v[:255] for v in values if isinstance(v, str)][:limit]


def _whole(v, default: int) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else default


def capabilities(g: c.Group) -> Dict[str, Any]:
    """The parts of a printer's self-description that Printglot uses."""
    def word(name: str, default: str = "") -> str:
        v = g.get(name)
        return v if isinstance(v, str) else default

    urf = _words(g.all("urf-supported"), 60)
    urf_res: List[int] = []
    for k in urf:
        if k.startswith("RS"):
            urf_res = sorted(int(x) for x in k[2:].split("-") if x.isdigit() and len(x) < 6)
    back = {"DM1": "normal", "DM2": "flipped", "DM3": "rotated", "DM4": "manual-tumble"}
    copies = g.get("copies-supported", (1, 1))
    if isinstance(copies, tuple) and len(copies) == 2:
        copies = copies[1]
    strip = g.get("pclm-strip-height-preferred")
    default = g.get("media-default")
    return {
        "make_model": clean(word("printer-make-and-model") or word("printer-info") or "Printer"),
        "device_id": parse(word("printer-device-id")),
        "formats": _words(g.all("document-format-supported"), 100),
        "urf": urf, "urf_res": urf_res,
        "urf_back": next((back[k] for k in urf if k in back), "normal"),
        "pwg_types": _words(g.all("pwg-raster-document-type-supported"), 60),
        "pwg_res": _res(g.all("pwg-raster-document-resolution-supported")),
        "pwg_back": word("pwg-raster-document-sheet-back", "normal"),
        "resolutions": _res(g.all("printer-resolution-supported")),
        "color": g.get("color-supported") is True,
        "color_modes": _words(g.all("print-color-mode-supported"), 30),
        "qualities": [x for x in g.all("print-quality-supported") if isinstance(x, int) and not isinstance(x, bool)][:10],
        "sides": _words(g.all("sides-supported"), 10),
        "media": _words(g.all("media-supported")),
        "media_default": default[:255] if isinstance(default, str) else None,
        "media_ready": _words(g.all("media-ready"), 20),
        "kinds": _words(g.all("printer-kind"), 10),
        "copies": max(1, min(9999, _whole(copies, 1))),
        "pclm_strip": strip if isinstance(strip, int) and not isinstance(strip, bool) and 1 <= strip <= 4096 else None,
        "ipp_versions": _words(g.all("ipp-versions-supported"), 10),
        "features": _words(g.all("ipp-features-supported"), 40),
        "location": clean(word("printer-location")),
        "uuid": word("printer-uuid")[:80],
    }


def choose_language(caps: Dict[str, Any]) -> Tuple[Optional[str], str]:
    """Pick the best encoder for an IPP printer: (language id, why)."""
    have = {f.lower() for f in caps.get("formats", [])}
    order = [("image/urf", "urf", "it accepts Apple Raster (AirPrint)"),
             ("image/pwg-raster", "pwg", "it accepts PWG Raster (IPP Everywhere)"),
             ("application/pclm", "pclm", "it accepts PCLm (Mopria and Wi-Fi Direct)"),
             ("application/pdf", "pdf", "it accepts PDF"),
             ("application/vnd.hp-pclxl", "pclxl", "it accepts PCL 6"),
             ("application/postscript", "postscript", "it accepts PostScript"),
             ("application/vnd.hp-pcl", "pcl5", "it accepts PCL"),
             ("application/vnd.pcl", "pcl5", "it accepts PCL"),
             ("application/vnd.epson.escpr", "escpr", "it accepts Epson ESC/P-R"),
             ("application/vnd.zebra-zpl", "zpl", "it accepts ZPL"),
             ("application/vnd.zebra.zpl", "zpl", "it accepts ZPL"),
             ("application/vnd.eltron-epl", "epl2", "it accepts EPL"),
             ("image/jpeg", "jpeg", "it accepts JPEG pictures, one per job")]
    for mime, lang, why in order:
        if mime in have:
            if lang == "urf" and not caps.get("urf"):
                continue
            return lang, why
    lang, why = best_language(caps.get("device_id") or {})
    return lang, why


def pick_resolution(caps: Dict[str, Any], language: str, quality: int) -> Optional[int]:
    have = caps.get("urf_res" if language == "urf" else "pwg_res" if language == "pwg" else "resolutions") or \
        caps.get("resolutions") or []
    have = [r for r in have if r <= 1200]
    if not have:
        return None
    if quality >= 5:
        return max(r for r in have if r <= 600) if min(have) <= 600 else min(have)
    good = [r for r in have if r >= 300]
    return min(good) if good else max(have)


def ticket_sides_ok(caps: Dict[str, Any], sides: str) -> bool:
    return sides == ONE_SIDED or sides in caps.get("sides", [])
