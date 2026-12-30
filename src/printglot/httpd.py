"""The web server: IPP for printing, and a small control page for people."""
from __future__ import annotations

import json
import os
import re
import socket
import socketserver
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

from . import PRODUCT, __version__
from .errors import PrintglotError
from .transports import pickup

STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/index.html": ("index.html", "text/html; charset=utf-8"),
          "/print": ("print.html", "text/html; charset=utf-8"), "/print.js": ("print.js", "text/javascript; charset=utf-8"),
          "/common.js": ("common.js", "text/javascript; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8"),
          "/icon-48.png": ("icon-48.png", "image/png"), "/icon-128.png": ("icon-128.png", "image/png"),
          "/icon-512.png": ("icon-512.png", "image/png"), "/favicon.ico": ("icon-48.png", "image/png")}
FOR_ALL = ("print.html", "print.js", "common.js", "style.css")      # what other devices may see besides the icons


class _Body:
    """The request body as a file, whether it was sent whole or in chunks."""

    def __init__(self, handler: "Handler"):
        self.f = handler.rfile
        h = handler.headers
        self.chunked = "chunked" in (h.get("Transfer-Encoding") or "").lower()
        try:
            self.left = int(h.get("Content-Length") or 0)
        except ValueError:
            self.left = 0
        self.done = not self.chunked and self.left <= 0
        self.in_chunk = 0

    def _line(self) -> bytes:
        b = self.f.readline(1024)
        if not b.endswith(b"\n"):
            raise ConnectionError("broken chunk")
        return b.strip()

    def read(self, n: int) -> bytes:
        if self.done or n <= 0:
            return b""
        if not self.chunked:
            b = self.f.read(min(n, self.left))
            if not b:
                raise ConnectionError("the client went away")
            self.left -= len(b)
            self.done = self.left <= 0
            return b
        if self.in_chunk == 0:
            try:
                self.in_chunk = int(self._line().split(b";")[0], 16)
            except ValueError:
                raise ConnectionError("broken chunk")
            if self.in_chunk == 0:
                while self._line():
                    pass
                self.done = True
                return b""
        b = self.f.read(min(n, self.in_chunk))
        if not b:
            raise ConnectionError("the client went away")
        self.in_chunk -= len(b)
        if self.in_chunk == 0:
            self._line()
        return b

    def drain(self, limit: int = 50_000_000) -> bool:
        """Read what the operation left behind, so the connection can be reused."""
        while not self.done and limit > 0:
            limit -= len(self.read(65536))
        return self.done


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "%s/%s IPP/2.0" % (PRODUCT, __version__)
    sys_version = ""
    timeout = 300
    app = None                                       # set by make_server
    asked = "-"                                      # what a print request was about, for the log

    def log_request(self, code="-", size="-"):
        super().log_request(code, self.asked)

    def log_message(self, fmt, *args):
        self.app.log("%s %s" % (self.address_string(), fmt % args))

    # ------------------------------------------------------------ guards
    def _local(self) -> bool:
        ip = self.client_address[0].replace("::ffff:", "")
        return ip.startswith("127.") or ip == "::1"

    def _host_ok(self) -> bool:
        """Refuse web pages that try to reach this service under another name."""
        host = (self.headers.get("Host") or "").strip().lower()
        name = re.sub(r":\d+$", "", host).strip("[]").rstrip(".")
        return name in self.app.names()

    def _may_manage(self) -> bool:
        return self._local() or self.app.settings.get("remote_admin") is True

    def _named(self) -> str:
        """The name the client used for this service, for the addresses in the answer."""
        host = self.headers.get("Host") or ""
        return host if re.match(r"^[A-Za-z0-9.\-:\[\]_]{1,255}$", host) else "localhost:%d" % self.app.port

    # ------------------------------------------------------------ replies
    def _send(self, status: int, body: bytes, kind: str, extra: Optional[Dict[str, str]] = None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
                         "connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data: Any, status: int = 200):
        self._send(status, json.dumps(data).encode(), "application/json", {"Cache-Control": "no-store"})

    def _error(self, status: int, message: str):
        self._json({"error": message}, status)

    def _refuse(self, body: _Body, status: int, message: str):
        """Say no.  Closing with unread data would make Windows discard the answer, so read a little first."""
        self.close_connection = not _quiet_drain(body, 1_000_000)
        self._error(status, message)

    # ------------------------------------------------------------ methods
    def do_GET(self):
        path = urlsplit(self.path).path
        if path in STATIC:
            name, kind = STATIC[path]
            if name.endswith("png"):                 # phones fetch the icon from the announcement
                return self._send(200, _asset(name), kind, {"Cache-Control": "max-age=86400"})
            if not self._host_ok():
                return self._error(421, "Open this page as http://localhost:%d" % self.app.port)
            if not self._may_manage() and name not in FOR_ALL:
                name, kind = STATIC["/print"]
            page = _print_page(self.app, self._named()) if name == "print.html" else _asset(name)
            return self._send(200, page, kind, {"Cache-Control": "no-cache"})
        if path.startswith("/api/"):
            return self._api("GET", path)
        if path.startswith("/pickup/"):
            return self._pickup("GET", path)
        if path.startswith("/ipp/print"):
            return self._send(200, b"This address is for printing. Add it as a printer on your device.\n",
                              "text/plain; charset=utf-8")
        self._error(404, "Nothing here.")

    do_HEAD = do_GET

    def do_DELETE(self):
        path = urlsplit(self.path).path
        if path.startswith("/pickup/"):
            return self._pickup("DELETE", path)
        self._api("DELETE", path)

    def do_PUT(self):
        self._api("PUT", urlsplit(self.path).path)

    def do_POST(self):
        path = urlsplit(self.path).path
        if path.startswith("/api/"):
            return self._api("POST", path)
        if path.startswith("/pickup/"):
            return self._pickup("POST", path)
        body, asked = _Body(self), []
        try:
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/ipp":
                return self._refuse(body, 415, "This address only takes print jobs.")
            # Printing programs never say which web page they come from; browsers always do when they
            # post.  So a job with an Origin was sent by a web page, and no web page may print here.
            if self.headers.get("Origin") is not None:
                return self._refuse(body, 403, "Web pages cannot print here.")
            # A page can also reach this computer under a name of its own choosing.  Programs on
            # this computer are held to the names the service really has.
            if self._local() and not self._host_ok():
                return self._refuse(body, 421, "Use the printer address that %s shows." % PRODUCT)
            out = self.app.service.handle(path, body, self._named(), asked.append)
            if not body.drain():
                self.close_connection = True
        except (ConnectionError, socket.timeout, OSError):
            self.close_connection = True
            return
        self.asked = " ".join(asked) or "-"
        self.send_response(200)
        self.asked = "-"                             # the next request on this connection may be another kind
        self.send_header("Content-Type", "application/ipp")
        self.send_header("Content-Length", str(len(out)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(out)

    def _pickup(self, method: str, path: str):
        """A printer that fetches its own jobs (see transports/pickup.py)."""
        body = _Body(self)
        try:
            data = b""
            while not body.done and len(data) < 1_000_000:
                data += body.read(65536)
            self.close_connection = self.close_connection or not body.done
        except (ConnectionError, socket.timeout, OSError):
            self.close_connection = True
            return
        query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
        status, out, kind = pickup.answer(method, unquote(path[8:]).strip("/"), query,
                                          (self.headers.get("Content-Type") or "").lower(), data)
        self._send(status, out, kind, {"Cache-Control": "no-store"})

    # ------------------------------------------------------------ control API
    def _api(self, method: str, path: str):
        body = _Body(self)
        guest = path.startswith("/api/guest/")       # for the page that every device may open
        try:
            if not self._host_ok():
                return self._refuse(body, 421, "Open this page as http://localhost:%d" % self.app.port)
            if not (guest or self._may_manage()):
                return self._refuse(body, 403, "Printers can only be managed on the computer running %s." % PRODUCT)
            if self.headers.get("X-Printglot") != "1":
                # Other web pages cannot add this header, so they can neither send commands nor
                # make this computer look around the network for them.
                return self._refuse(body, 403, "This request did not come from a page of %s." % PRODUCT)
            query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
            parts = [unquote(p) for p in path[5:].strip("/").split("/")]
            if guest:
                result = self.app.guest(method, parts[1:], query, body, self.client_address[0].replace("::ffff:", ""))
            else:
                result = self.app.api(method, parts, query, body, local=self._local())
            if not body.drain():
                self.close_connection = True
            if isinstance(result, tuple):            # a file to download
                data, kind, name = result
                safe = re.sub(r"[^A-Za-z0-9._\- ]", "_", name)
                return self._send(200, data, kind, {"Content-Disposition": 'attachment; filename="%s"' % safe})
            self._json(result)
        except (LookupError, PrintglotError) as e:       # a document may still be on its way
            body_ok = _quiet_drain(body)
            self.close_connection = self.close_connection or not body_ok
            if isinstance(e, PrintglotError):
                return self._error(400, str(e))
            self._error(404, str(e).strip("'\"") or "Nothing here.")
        except (ConnectionError, socket.timeout):
            self.close_connection = True
        except (ValueError, TypeError) as e:
            self.close_connection = True
            self._error(400, "The request was not understood (%s)." % str(e)[:120])


def _quiet_drain(body: _Body, limit: int = 50_000_000) -> bool:
    try:
        return body.drain(limit)
    except (ConnectionError, OSError):
        return False


_cache: Dict[str, bytes] = {}


def _asset(name: str) -> bytes:
    if name not in _cache:
        _cache[name] = resources.files("printglot").joinpath("web").joinpath(name).read_bytes()
    return _cache[name]


def _print_page(app, host: str) -> bytes:
    """What anyone on the network sees: print a file from here, or add one of the shared printers.

    The list of printers is written into the page, so that it is there without JavaScript too.
    """
    from html import escape
    rows = "".join("<li><strong>%s</strong><br><code>%s</code></li>"
                   % (escape(p.name), escape(app.service.printer_uri(p, host=host)))
                   for p in app.store.all() if p.shared)
    page = _asset("print.html").replace(b"<!-- printers -->", (rows or "<li>No printers are shared yet.</li>").encode())
    if app.settings.get("no_print_page"):            # then the list is all there is
        page = re.sub(rb"<script [^>]*></script>\n?", b"", page)
    return page


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64
    allow_reuse_address = os.name != "nt"
    EACH = 24                                        # connections one other device may hold at a time

    def __init__(self, addr: Tuple[str, int], handler, tls: Optional[Tuple[str, str]] = None):
        if ":" in addr[0]:
            self.address_family = socket.AF_INET6
        self.slots = threading.BoundedSemaphore(100)
        self._held: Dict[str, int] = {}
        self._count = threading.Lock()
        super().__init__(addr, handler)
        if tls:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(*tls)
            self.socket = ctx.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)

    def server_bind(self):
        # HTTPServer would also ask the network for this computer's full name here, and a Mac can wait half a minute for that.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def process_request(self, request, client_address):
        who = str(client_address[0]).replace("::ffff:", "")
        ours = who.startswith("127.") or who == "::1"
        with self._count:
            # One device that opens connection after connection must not shut everyone else out.
            ok = (ours or self._held.get(who, 0) < self.EACH) and self.slots.acquire(blocking=False)
            if ok:
                self._held[who] = self._held.get(who, 0) + 1
        if not ok:                                   # too many at once: let the client retry
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            who = str(client_address[0]).replace("::ffff:", "")
            with self._count:
                left = self._held.get(who, 1) - 1
                if left > 0:
                    self._held[who] = left
                else:
                    self._held.pop(who, None)
            self.slots.release()

    def handle_error(self, request, client_address):
        pass                                         # clients vanish all the time; that is not news


def make_server(app, bind: str, port: int, tls=None) -> Server:
    handler = type("BoundHandler", (Handler,), {"app": app})
    pickup.serving = True
    return Server((bind, port), handler, tls)
