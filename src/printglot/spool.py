"""The job queue: one worker per printer, with patient retries."""
from __future__ import annotations

import contextlib
import hmac
import os
import re
import shutil
import tempfile
import threading
import time
from collections import OrderedDict
from typing import Callable, Dict, List, Optional

from .config import Printer, Store
from .errors import Canceled, PrintglotError, SendFailed, Unreachable
from .page import JobOptions
from .transports import Sending
from .worker import is_running, run_job

PENDING, HELD, PROCESSING, STOPPED, CANCELED, ABORTED, COMPLETED = 3, 4, 5, 6, 7, 8, 9
FINAL = (CANCELED, ABORTED, COMPLETED)
STATE_NAME = {3: "waiting", 4: "receiving", 5: "printing", 6: "stopped", 7: "canceled", 8: "failed", 9: "done"}


class Job:
    def __init__(self, jid: int, printer: Printer, options: JobOptions, fmt: str):
        self.id = jid
        self.printer_id = printer.id
        self.options = options
        self.format = fmt
        self.path: Optional[str] = None
        self.size = 0
        self.state = HELD
        self.reason = "job-incoming"
        self.message = ""
        self.created = time.time()
        self.started: Optional[float] = None
        self.finished: Optional[float] = None
        self.pages_done = 0
        self.pages_total: Optional[int] = None
        self.sending = Sending(job=options)
        self.document_closed = False
        self.arriving = False             # its document is being received right now
        self.touched = time.monotonic()   # when its sender was last heard from
        self.ticket = None                # the client's original job attributes
        self.key = ""                     # what a page needs to know to follow this job

    @property
    def done(self) -> bool:
        return self.state in FINAL

    def told(self, printer: Optional[Printer]) -> str:
        """The message as other devices get it.  Where this computer keeps its files is not for them to know."""
        saves = printer is not None and printer.uri.lower().startswith("file:")
        return "" if saves and re.search(r"[/\\]", self.message) else self.message

    def as_dict(self) -> dict:
        return {"id": self.id, "printer": self.printer_id, "title": self.options.title, "user": self.options.user,
                "state": STATE_NAME[self.state], "message": self.message, "created": self.created,
                "finished": self.finished, "pages": self.pages_done, "total": self.pages_total,
                "copies": self.options.copies, "size": self.size, "sent": self.sending.sent, "format": self.format}


def _sweep(base: str) -> None:
    """Remove what copies that crashed left behind."""
    for name in os.listdir(base):
        pid = name.partition("-")[0]
        if not pid.isdigit() or not is_running(int(pid)):
            shutil.rmtree(os.path.join(base, name), ignore_errors=True)


class Spooler:
    KEEP = 200                            # finished jobs remembered
    GIVE_UP = 30 * 60                     # seconds of "not answering" before a job fails
    WAITS = (3, 5, 10, 20, 30)
    FORGOTTEN = 120                       # seconds a job may wait for its document (IPP multiple-operation-time-out)
    ROOM = 200_000_000                    # bytes of disk that must stay free

    def __init__(self, store: Store):
        self.store = store
        self._folder: Optional[str] = None
        self._lock = threading.Condition(threading.RLock())
        self._jobs: "OrderedDict[int, Job]" = OrderedDict()
        self._workers: Dict[str, threading.Thread] = {}
        self._next = 1
        self._stop = False
        self.listeners: List[Callable[[Job], None]] = []

    @property
    def folder(self) -> str:
        """Where waiting documents are kept.

        Each running copy has a folder of its own, because the command line and the
        service can both be printing.
        """
        with self._lock:
            if self._folder is None:
                base = os.path.join(self.store.folder, "spool")
                os.makedirs(base, mode=0o700, exist_ok=True)
                _sweep(base)
                self._folder = tempfile.mkdtemp(dir=base, prefix="%d-" % os.getpid())
            return self._folder

    # ------------------------------------------------------------ intake
    def create(self, printer: Printer, options: JobOptions, fmt: str = "application/octet-stream") -> Job:
        if not printer.accepting:
            raise PrintglotError("The printer '%s' is not accepting jobs right now." % printer.name)
        self._expire()
        with self._lock:
            waiting = sum(1 for j in self._jobs.values() if not j.done)
            if waiting >= 500:
                raise PrintglotError("There are too many jobs waiting. Cancel some first.")
            job = Job(self._next, printer, options, fmt)
            self._next += 1
            self._jobs[job.id] = job
            self._trim()
            return job

    def spool_path(self) -> str:
        fd, p = tempfile.mkstemp(dir=self.folder, prefix="job-")
        os.close(fd)
        return p

    def check_room(self) -> None:
        """Refuse new documents before the disk is full: a full disk harms every program on the computer."""
        try:
            free = shutil.disk_usage(self.folder).free
        except OSError:
            return
        if free < self.ROOM:
            raise PrintglotError("This computer's disk is almost full, so no more documents can be accepted.")

    @contextlib.contextmanager
    def arriving(self, job: Job):
        """While a job's document is being received, the job is not forgotten."""
        with self._lock:
            if job.done:
                raise PrintglotError("That job is already finished.")
            job.arriving = True
        try:
            yield
        finally:
            job.arriving, job.touched = False, time.monotonic()

    def _expire(self) -> None:
        """End jobs that were announced but whose document never came."""
        now = time.monotonic()
        late = []
        with self._lock:
            for j in self._jobs.values():
                if j.state == HELD and not j.arriving and not j.document_closed and now - j.touched > self.FORGOTTEN:
                    j.state, j.reason, j.message, j.finished = ABORTED, "aborted-by-system", "The document never arrived.", time.time()
                    late.append(j)
            if late:
                self._lock.notify_all()
        for j in late:
            self._tell(j)

    def attach(self, job: Job, path: str, fmt: Optional[str] = None) -> None:
        """Give a job its document and let it print."""
        with self._lock:
            if job.done:
                self._unlink(path)
                raise PrintglotError("That job is already finished.")
            job.path, job.size = path, os.path.getsize(path)
            job.format = fmt or job.format
            job.document_closed = True
            job.state, job.reason = PENDING, "none"
            self._ensure_worker(job.printer_id)
            self._lock.notify_all()

    def submit_file(self, printer: Printer, source: str, options: JobOptions, fmt: Optional[str] = None) -> Job:
        self.check_room()
        p = self.spool_path()
        try:
            shutil.copyfile(source, p)
            job = self.create(printer, options, fmt or "application/octet-stream")
        except BaseException:
            self._unlink(p)
            raise
        self.attach(job, p)
        return job

    # ------------------------------------------------------------ queries
    def get(self, jid: int) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(jid)

    def by_key(self, key: str) -> Optional[Job]:
        """The job a page may follow.  Every key is compared in full, so timing says nothing about it."""
        with self._lock:
            found = [j for j in self._jobs.values() if j.key and hmac.compare_digest(j.key.encode(), key.encode())]
        return found[0] if found else None

    def jobs(self, printer_id: Optional[str] = None) -> List[Job]:
        self._expire()
        with self._lock:
            return [j for j in self._jobs.values() if printer_id in (None, j.printer_id)]

    def busy(self, printer_id: str) -> Optional[Job]:
        return next((j for j in self.jobs(printer_id) if j.state in (PROCESSING, STOPPED)), None)

    def wait(self, job: Job, timeout: float = 600) -> Job:
        end = time.monotonic() + timeout
        with self._lock:
            while not job.done and time.monotonic() < end:
                self._lock.wait(0.5)
        return job

    # ------------------------------------------------------------ control
    def cancel(self, job: Job, reason: str = "job-canceled-by-user") -> bool:
        with self._lock:
            if job.done:
                return False
            job.sending.cancel.set()
            if job.state in (PENDING, HELD):
                self._end(job, CANCELED, reason, "Canceled.")
            else:
                job.reason = "processing-to-stop-point"
            self._lock.notify_all()
            return True

    def close(self):
        with self._lock:
            self._stop = True
            for j in self._jobs.values():
                if not j.done:
                    j.sending.cancel.set()
            self._lock.notify_all()
        for t in list(self._workers.values()):
            t.join(5)
        if self._folder:
            shutil.rmtree(self._folder, ignore_errors=True)

    # ------------------------------------------------------------ inside
    @staticmethod
    def _unlink(path):
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _trim(self):
        finished = [j.id for j in self._jobs.values() if j.done]
        for jid in finished[:max(0, len(finished) - self.KEEP)]:
            del self._jobs[jid]

    def _end(self, job: Job, state: int, reason: str, message: str = ""):
        with self._lock:
            job.state, job.reason, job.message, job.finished = state, reason, message, time.time()
            self._unlink(job.path)
            job.path = None
            self._lock.notify_all()
        self._tell(job)

    def _tell(self, job: Job):
        for f in list(self.listeners):
            try:
                f(job)
            except Exception:
                pass

    def _ensure_worker(self, printer_id: str):
        t = self._workers.get(printer_id)
        if not t or not t.is_alive():
            t = threading.Thread(target=self._work, args=(printer_id,), name="print-" + printer_id, daemon=True)
            self._workers[printer_id] = t
            t.start()

    def _take(self, printer_id: str) -> Optional[Job]:
        with self._lock:
            idle_until = time.monotonic() + 60
            while not self._stop:
                for j in self._jobs.values():
                    if j.printer_id == printer_id and j.state == PENDING:
                        j.state, j.reason, j.started = PROCESSING, "job-printing", time.time()
                        return j
                left = idle_until - time.monotonic()
                if left <= 0:
                    self._workers.pop(printer_id, None)
                    return None
                self._lock.wait(min(left, 5))
        return None

    def _work(self, printer_id: str):
        while True:
            job = self._take(printer_id)
            if job is None:
                return
            try:
                self._print(job)
            except Exception as e:                       # a bug must not stop the queue
                self._end(job, ABORTED, "aborted-by-system", "Something went wrong inside Printglot (%s: %s)."
                          % (type(e).__name__, str(e)[:200]))

    def _print(self, job: Job):
        def on_page(n, total):
            job.pages_done, job.pages_total = n, total
            job.sending.check()

        def report(message):
            job.message = message

        job.sending.report = report
        since = time.monotonic()
        tries = 0
        while True:
            printer = self.store.get(job.printer_id)
            if printer is None:
                return self._end(job, ABORTED, "aborted-by-system", "The printer was removed.")
            try:
                job.sending.check()
                job.sending.sent = 0
                run_job(printer, job.path, job.options, job.format, job.sending, on_page)
                return self._end(job, COMPLETED, "job-completed-successfully",
                                 job.message if job.message.startswith("Saved to") else "")
            except Canceled:
                return self._end(job, CANCELED, "job-canceled-by-user", "Canceled.")
            except Unreachable as e:
                # Nothing has been printed yet, so waiting and trying again is safe.
                if time.monotonic() - since > self.GIVE_UP:
                    return self._end(job, ABORTED, "aborted-by-system", str(e))
                job.message = str(e) + " Trying again."
                job.state, job.reason = STOPPED, "printer-stopped"
                wait = self.WAITS[min(tries, len(self.WAITS) - 1)]
                tries += 1
                if job.sending.cancel.wait(wait):
                    return self._end(job, CANCELED, "job-canceled-by-user", "Canceled.")
                job.state, job.reason = PROCESSING, "job-printing"
            except SendFailed as e:
                return self._end(job, ABORTED, "aborted-by-system",
                                 str(e) + " It was not sent again, because that could print twice.")
            except PrintglotError as e:
                return self._end(job, ABORTED, "document-format-error", str(e))
