"""Other ways in: raw port 9100, LPD, and a folder that prints whatever lands in it.

These let machines that predate IPP (old Macs, Unix boxes, Windows 95, factory
controllers, mainframes) print to a printer that postdates them.
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import socketserver
import threading
import time
from typing import Optional

from .deviceid import clean
from .errors import PrintglotError
from .page import JobOptions
from .render import OFFICE_TYPES, sniff

MAX = 2_000_000_000
FILES = 50                                   # documents in one LPD job


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


class Raw(socketserver.BaseRequestHandler):
    """Everything until the sender hangs up (or goes quiet) is one job."""
    app, printer_id = None, None

    def handle(self):
        self.request.settimeout(90)
        try:
            self.app.spooler.check_room()
        except PrintglotError as e:
            self.app.log("Job refused: %s" % e)
            return
        path = self.app.spooler.spool_path()
        size = 0
        try:
            with open(path, "wb") as f:
                while size < MAX:
                    try:
                        b = self.request.recv(65536)
                    except socket.timeout:
                        break
                    if not b:
                        break
                    f.write(b)
                    size += len(b)
            if size:
                _submit(self.app, self.printer_id, path, JobOptions(title="Job from %s" % self.client_address[0],
                                                                    user=self.client_address[0]))
                path = None
        finally:
            if path and os.path.exists(path):
                os.unlink(path)


class LPD(socketserver.StreamRequestHandler):
    """Receives jobs from lpr clients (RFC 1179).  The queue name is the printer ID."""
    app = None
    timeout = 120

    def _line(self) -> bytes:
        return self.rfile.readline(1024).rstrip(b"\r\n")

    def _ack(self, ok=True):
        self.wfile.write(b"\0" if ok else b"\1")

    def handle(self):
        first = self._line()
        if not first:
            return
        cmd, queue = first[0], first[1:].split(b" ")[0].decode("latin-1").strip()
        printer = self.app.store.get(queue.lower()) or (self.app.service.default() if queue.lower() in ("lp", "auto", "raw", "")
                                                        else None)
        if printer is not None and not printer.shared:
            printer = None                           # as with IPP, the network sees shared printers only
        if cmd in (3, 4):
            self.wfile.write(b"%s\n" % (("%s is ready" % printer.name) if printer else "no such printer").encode())
            return
        if cmd != 2 or printer is None:
            return self._ack(False)
        self._ack()
        title, user = "LPD job", "anonymous"
        waiting: list = []                           # one job may carry several documents
        try:
            while True:
                line = self._line()
                if not line:
                    break
                sub, args = line[0], line[1:].split(b" ")
                if sub == 1:
                    return
                try:
                    count = int(args[0])
                except (ValueError, IndexError):
                    return self._ack(False)
                if count < 0:                        # a length below zero would mean "read for ever"
                    return self._ack(False)
                if sub == 2 and count < 100_000:
                    self._ack()
                    control = self.rfile.read(count).decode("latin-1", "replace")
                    self.rfile.read(1)
                    for item in control.splitlines():
                        if item[:1] == "J":
                            title = clean(item[1:], 100) or title
                        elif item[:1] == "P":
                            user = clean(item[1:], 100) or user
                    self._ack()
                elif sub == 3 and count <= MAX and len(waiting) < FILES:
                    try:
                        self.app.spooler.check_room()
                    except PrintglotError as e:
                        self.app.log("Job refused: %s" % e)
                        return self._ack(False)
                    self._ack()
                    path = self.app.spooler.spool_path()
                    waiting.append(path)
                    left = count or MAX              # zero means "until I hang up"
                    with open(path, "wb") as f:
                        while left > 0:
                            b = self.rfile.read1(min(65536, left))
                            if not b:
                                break
                            f.write(b)
                            left -= len(b)
                    if count and left:
                        return                       # cut short: nothing of this job is printed
                    if count:
                        self.rfile.read(1)
                    self._ack()
                else:
                    return self._ack(False)
            ready, waiting = [p for p in waiting if os.path.getsize(p)], [p for p in waiting if not os.path.getsize(p)]
            for n, path in enumerate(ready, 1):
                name = title if len(ready) == 1 else "%s (%d of %d)" % (title[:80], n, len(ready))
                _submit(self.app, printer.id, path, JobOptions(title=name, user=user))
        finally:
            for path in waiting:                     # whatever was not handed to the queue
                if os.path.exists(path):
                    os.unlink(path)


def _submit(app, printer_id: str, path: str, options: JobOptions) -> None:
    printer = app.store.get(printer_id)
    if not printer:
        os.unlink(path)
        return
    try:
        kind = sniff(path)
    except PrintglotError:
        kind = ""                                    # the queue will say what is wrong with it
    if kind in OFFICE_TYPES and not app.settings.get("office_from_network"):
        # Opening one starts LibreOffice on this computer, and anyone on the network can send a job.
        app.log("Job refused: office documents and web pages are not accepted over the network.")
        os.unlink(path)
        return
    try:
        job = app.spooler.create(printer, options)
        app.spooler.attach(job, path)
    except PrintglotError as e:
        app.log("Job refused: %s" % e)
        if os.path.exists(path):
            os.unlink(path)


def start_raw(app, bind: str, port: int, printer_id: str) -> _Server:
    s = _Server((bind, port), type("BoundRaw", (Raw,), {"app": app, "printer_id": printer_id}))
    threading.Thread(target=s.serve_forever, daemon=True, name="raw-%d" % port).start()
    return s


def start_lpd(app, bind: str, port: int = 515) -> _Server:
    s = _Server((bind, port), type("BoundLPD", (LPD,), {"app": app}))
    threading.Thread(target=s.serve_forever, daemon=True, name="lpd").start()
    return s


class Folder(threading.Thread):
    """Prints files dropped into a folder, then files them under "printed" or "failed"."""

    def __init__(self, app, path: str, printer_id: str, every: float = 2.0):
        super().__init__(daemon=True, name="folder-" + printer_id)
        self.app, self.path, self.printer_id, self.every = app, path, printer_id, every
        self.stop = threading.Event()
        for d in ("", "printed", "failed"):
            os.makedirs(os.path.join(path, d), exist_ok=True)

    def run(self):
        seen: dict = {}
        stuck: dict = {}                             # printed, but still lying in the folder
        while not self.stop.wait(self.every):
            now = {}
            try:
                entries = [e for e in os.scandir(self.path) if e.is_file(follow_symlinks=False)
                           and not e.name.startswith((".", "~$"))]
            except OSError:
                continue
            for e in entries:
                try:
                    st = e.stat()
                except OSError:                      # gone again already
                    continue
                mark = (st.st_size, st.st_mtime_ns)
                now[e.name] = mark
                if not st.st_size or seen.get(e.name) != mark or stuck.get(e.name) == mark:
                    continue                         # empty, still being written, or done before
                try:
                    moved = self._take(e.path, e.name)
                except Exception as err:             # one file's trouble must not end the watch
                    self.app.log("Folder: %s could not be printed (%s)." % (clean(e.name, 80), type(err).__name__))
                    moved = False
                if moved:
                    now.pop(e.name, None)
                elif moved is False:
                    stuck[e.name] = mark
            stuck = {k: v for k, v in stuck.items() if now.get(k) == v}
            seen = now

    def _take(self, path: str, name: str):
        """Print one file and file it away.  True when it is out of the way, False when it was
        handled but could not be moved, None when nothing could be done yet."""
        printer = self.app.store.get(self.printer_id)
        if not printer:
            return None
        dest = "failed"
        try:
            st = os.stat(path)
            origin = "%s|%d|%d" % (path, st.st_size, st.st_mtime_ns)
            job = next((j for j in self.app.spooler.jobs() if j.origin == origin), None)     # from before a restart
            if job is None:
                job = self.app.spooler.submit_file(printer, path, JobOptions(title=os.path.splitext(name)[0], user="folder"),
                                                   origin=origin)
            self.app.spooler.wait(job, 3600)
            if not job.done:
                return None                          # the service is stopping, or this is a very long job
            job.origin = ""
            dest = "printed" if job.state == 9 else "failed"
        except OSError:
            return None                              # it cannot be read yet: the program writing it still has it
        except PrintglotError as e:
            self.app.log("Folder: %s" % e)
        target = os.path.join(self.path, dest, name)
        if os.path.exists(target):
            stem, ext = os.path.splitext(name)
            target = os.path.join(self.path, dest, "%s %s%s" % (stem, time.strftime("%Y-%m-%d %H%M%S"), ext))
        try:
            shutil.move(path, target)
        except OSError:
            # Often another program still has it open.  It must not print again every two seconds.
            self.app.log("Folder: %s was handled but could not be moved to '%s'. It will not be printed again unless it changes."
                         % (clean(name, 80), dest))
            return False
        return True


def parse_port_map(text: Optional[str]):
    """'9100=office,9101=labels' as [(9100, 'office'), (9101, 'labels')]."""
    out = []
    for item in (text or "").split(","):
        m = re.match(r"^\s*(\d{2,5})\s*=\s*([a-z0-9_-]+)\s*$", item)
        if m:
            out.append((int(m.group(1)), m.group(2)))
        elif item.strip():
            raise PrintglotError("Write raw ports as number=printer, for example 9100=office.")
    return out
