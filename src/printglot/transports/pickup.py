"""Printers that fetch their jobs: Star CloudPRNT and Epson Server Direct Print.

These call a web address every few seconds and ask whether there is something to print.
That works through firewalls and mobile networks, where nothing can call the printer.
Set the printer's server address to  http://THIS-COMPUTER:8631/pickup/NAME  and add it
here as  pickup://NAME .  Whoever knows the name can fetch the jobs, so choose one that
nobody guesses.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
from html import unescape
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import parse_qs

from ..errors import PrintglotError, SendFailed, Unreachable
from .base import Sending, Transport

serving = False                                          # set by the web server; without it nobody would ever fetch the job


class Waiting:
    """One job, from the time it is ready until the printer says how it went."""

    def __init__(self, data: bytes, kind: str, leaving: Callable[[], None] = lambda: None):
        self.data, self.kind, self.leaving = data, kind, leaving
        self.token = secrets.token_hex(8)
        self.fetched = threading.Event()
        self.over = threading.Event()
        self.withdrawn = False
        self.trouble = ""

    def fetch(self) -> bytes:
        """The printer has come for it.  Nothing is left for a printer that comes too late."""
        with _lock:
            if self.withdrawn:
                return b""
            self.leaving()
            self.fetched.set()
        return self.data

    def withdraw(self) -> bool:
        """Take the job back.  False when the printer has it already."""
        with _lock:
            self.withdrawn = not self.fetched.is_set()
        return self.withdrawn


_jobs: Dict[str, Waiting] = {}
_lock = threading.Lock()


def kind_of(data: bytes) -> str:
    if data[:200].lstrip().startswith((b"<epos-print", b"<?xml")):
        return "text/xml"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:2] == b"\xff\xd8":
        return "image/jpeg"
    return "application/vnd.star.starprnt"


class Pickup(Transport):
    scheme = "pickup"
    title = "The printer fetches its jobs (Star CloudPRNT, Epson Server Direct Print)"
    beside_the_web_server = True

    def __init__(self, a):
        super().__init__(a)
        self.name = a.plain.strip("/")
        if not re.match(r"^[A-Za-z0-9_\-]{1,60}$", self.name):
            raise PrintglotError("The address of a printer that fetches its jobs looks like pickup://NAME, "
                                 "with a name of letters, digits and dashes.")
        self.patience = a.number("wait", 600)

    def check_service(self) -> None:
        if not serving:
            raise PrintglotError("This printer fetches its jobs from the running service. Start it with 'printglot serve' and print "
                                 "from there.")

    def send(self, chunks, ctx: Sending):
        self.check_service()
        parts = []
        for c in chunks:
            ctx.check()
            parts.append(c)
        data = b"".join(parts)
        job = Waiting(data, kind_of(data), ctx.begin)
        with _lock:
            if self.name in _jobs:
                raise Unreachable("Another job is still waiting for this printer.")
            _jobs[self.name] = job
        start, told = time.monotonic(), False
        try:
            while not job.over.wait(0.2):
                ctx.check()
                if job.fetched.is_set() and not told:
                    ctx.sent += len(job.data)
                    ctx.report("The printer has fetched the job.")
                    told = True
                if time.monotonic() - start > self.patience:
                    if not job.withdraw():
                        return                           # some never say how it went
                    raise Unreachable("The printer has not asked for its job. Check that its server address ends in /pickup/%s." % self.name)
            if job.trouble:
                raise SendFailed("The printer reported a problem: %s." % job.trouble)
            if not told:
                ctx.sent += len(job.data)
        finally:
            job.withdraw()
            with _lock:
                _jobs.pop(self.name, None)


def _find(name: str, token: Optional[str]) -> Optional[Waiting]:
    with _lock:
        job = _jobs.get(name)
    return job if job and (not token or token == job.token) else None


def answer(method: str, name: str, query: Dict[str, str], kind: str, body: bytes) -> Tuple[int, bytes, str]:
    """What the web server says to a printer: status, body and content type."""
    job = _find(name, query.get("token"))
    if method == "POST" and "json" in kind:              # Star asks whether there is something to print
        try:
            if not isinstance(json.loads(body or b"{}"), dict):
                raise ValueError
        except (ValueError, RecursionError):
            return 400, b"", "text/plain"
        ready: Dict[str, Any] = {"jobReady": bool(job and job.kind != "text/xml" and not job.fetched.is_set())}
        if ready["jobReady"] and job:
            ready.update(mediaTypes=[job.kind], jobToken=job.token, deleteMethod="DELETE")
        return 200, json.dumps(ready).encode(), "application/json"
    if method == "POST":                                 # Epson asks with a web form
        form = {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace")).items()}
        page = job.fetch() if form.get("ConnectionType") == "GetRequest" and job and job.kind == "text/xml" \
            and not job.fetched.is_set() else b""
        if page and job:
            page = re.sub(rb"^\s*<\?xml[^>]*\?>\s*", b"", page)
            return 200, (b'<?xml version="1.0" encoding="utf-8"?>\n<PrintRequestInfo Version="2.00"><ePOSPrint><Parameter>'
                         b"<devid>local_printer</devid><timeout>60000</timeout><printjobid>" + job.token.encode()
                         + b"</printjobid></Parameter><PrintData>" + page + b"</PrintData></ePOSPrint></PrintRequestInfo>"), \
                "text/xml; charset=utf-8"
        if form.get("ConnectionType") == "SetResponse" and job:
            said = unescape(form.get("ResponseFile", ""))
            if job.token in said or "printjobid" not in said:
                m = re.search(r'success="(\w+)"', said)
                if m and m.group(1).lower() not in ("true", "1"):
                    code = re.search(r'code="([\w ]{1,40})"', said)
                    job.trouble = code.group(1) if code and code.group(1) else "it did not print the page"
                job.over.set()
        return 200, b"", "text/xml; charset=utf-8"
    if method == "GET" and job and job.kind != "text/xml":
        if query.get("type") not in (None, job.kind):
            return 415, b"", "text/plain"
        data = job.fetch()
        return (200, data, job.kind) if data else (404, b"", "text/plain")
    if method == "DELETE" and job:
        code = query.get("code", "200")
        if not code.startswith("2"):
            job.trouble = "code " + re.sub(r"[^\w ]", "", code)[:40]
        job.over.set()
        return 200, b"", "text/plain"
    return (200 if method == "DELETE" else 404), b"", "text/plain"
