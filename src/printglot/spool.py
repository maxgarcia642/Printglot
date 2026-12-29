"""The job queue: one worker per printer, with patient retries.

The jobs that wait in the service outlive it.  Each lies on the disk as its document, a
record of what was asked for and, from just before the first byte leaves for the printer,
a mark.  After a restart a job without a mark prints.  One with a mark may have printed
already, so it is reported and not sent again.
"""
from __future__ import annotations

import contextlib
import hmac
import json
import os
import re
import shutil
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import asdict
from typing import Any, Callable, Dict, List, Optional

from .config import Printer, Store
from .errors import Canceled, PrintglotError, SendFailed, Unreachable
from .page import JobOptions
from .transports import Sending
from .worker import GRACE, is_running, run_job, settle

PENDING, HELD, PROCESSING, STOPPED, CANCELED, ABORTED, COMPLETED = 3, 4, 5, 6, 7, 8, 9
FINAL = (CANCELED, ABORTED, COMPLETED)
STATE_NAME = {3: "waiting", 4: "receiving", 5: "printing", 6: "stopped", 7: "canceled", 8: "failed", 9: "done"}
WAITING = "waiting"                       # the folder for jobs that outlive the service
RECORD, MARK = ".json", ".sent"           # what lies beside a document there


class Job:
    def __init__(self, jid: int, printer_id: str, options: JobOptions, fmt: str):
        self.id = jid
        self.printer_id = printer_id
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
        self.origin = ""                  # which file in a watched folder it is
        self.called_off = False           # a person or a program has canceled it

    @property
    def done(self) -> bool:
        return self.state in FINAL

    def record(self) -> Dict[str, Any]:
        """All that is needed to print this job after a restart."""
        return {"id": self.id, "printer": self.printer_id, "options": asdict(self.options), "format": self.format,
                "size": self.size, "created": self.created, "key": self.key, "origin": self.origin}

    @classmethod
    def revive(cls, d: Dict[str, Any]) -> "Job":
        """The job that a record describes."""
        o = {k: v for k, v in d["options"].items() if k in JobOptions.__dataclass_fields__}
        o["page_ranges"] = [(int(a), int(b)) for a, b in o.get("page_ranges", [])]
        job = cls(int(d["id"]), str(d["printer"]), JobOptions(**o), str(d["format"]))
        job.size, job.created, job.key, job.origin = int(d["size"]), float(d["created"]), str(d["key"]), str(d["origin"])
        return job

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
        pid, folder = name.partition("-")[0], os.path.join(base, name)
        if name != WAITING and os.path.isdir(folder) and (not pid.isdigit() or not is_running(int(pid))):
            shutil.rmtree(folder, ignore_errors=True)


def _take_hold(path: str):
    """Open a file in a way that only one process can at a time, or return None.

    The system lets go of it when that process ends, however it ends.
    """
    try:
        f = open(path, "ab")
    except OSError:
        return None
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def _write(path: str, text: str) -> None:
    """Replace a small file, so that it is whole at every moment."""
    with open(path + ".new", "w", encoding="utf-8") as f:
        f.write(text)
    settle(path + ".new")
    os.replace(path + ".new", path)


class Spooler:
    KEEP = 200                            # finished jobs remembered
    GIVE_UP = 30 * 60                     # seconds of "not answering" before a job fails
    WAITS = (3, 5, 10, 20, 30)
    FORGOTTEN = 120                       # seconds a job may wait for its document (IPP multiple-operation-time-out)
    ROOM = 200_000_000                    # bytes of disk that must stay free
    STALE = 3 * 24 * 3600                 # seconds after which a job from before a restart is not wanted any more
    LETS_GO = 5.0                         # seconds in which the system has let go of what an ended process held

    def __init__(self, store: Store):
        self.store = store
        self._folder: Optional[str] = None
        self._mine = None                 # held while this is the copy whose jobs outlive it
        self._promised = 0                # job numbers below this one are written down as used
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
                self._folder = tempfile.mkdtemp(dir=self._base(), prefix="%d-" % os.getpid())
            return self._folder

    def _base(self) -> str:
        base = os.path.join(self.store.folder, "spool")
        os.makedirs(base, mode=0o700, exist_ok=True)
        _sweep(base)
        return base

    # ------------------------------------------------------------ outliving a restart
    def keep(self) -> List[Job]:
        """From now on, waiting jobs outlive this process.  Takes up those that an earlier one left, and returns them.

        Only one copy can do this at a time.  Any other keeps its jobs to itself, as the command line does.
        """
        with self._lock:
            if self._folder is not None:
                return []
            base, end = self._base(), time.monotonic() + self.LETS_GO
            while self._mine is None:
                self._mine = _take_hold(os.path.join(base, "lock"))
                if self._mine is None:
                    if time.monotonic() > end:
                        return []
                    time.sleep(0.1)
            self._folder = os.path.join(base, WAITING)
            os.makedirs(self._folder, mode=0o700, exist_ok=True)
            names = sorted(os.listdir(self._folder), key=lambda n: not n.endswith(RECORD))
            found = [self._take_up(os.path.join(self._folder, n[:-len(RECORD)])) for n in names if n.endswith(RECORD)]
            for j in sorted((j for j in found if j), key=lambda j: j.id):
                self._jobs.setdefault(j.id, j)
            wanted = {p for j in self._jobs.values() if j.path for p in (j.path, j.path + RECORD)}
            for p in (os.path.join(self._folder, n) for n in names):     # records first: without its mark, one would print again
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                elif p not in wanted:
                    self._unlink(p)
            try:
                with open(os.path.join(base, "next"), encoding="ascii") as f:
                    self._next = max(1, int(f.read()))
            except (OSError, ValueError):
                pass
            self._next = max([self._next] + [j.id + 1 for j in self._jobs.values()])
            for pid in {j.printer_id for j in self._jobs.values() if not j.done}:
                self._ensure_worker(pid)
            return list(self._jobs.values())

    def _take_up(self, path: str) -> Optional[Job]:
        """The job whose record lies beside a document: ready to print, or with the reason why it does not."""
        try:
            with open(path + RECORD, encoding="utf-8") as f:
                job = Job.revive(json.load(f))
            size = os.path.getsize(path) if os.path.isfile(path) else -1
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return None
        job.document_closed = True
        if os.path.exists(path + MARK):
            why = "Printglot stopped while this job was on its way. It was not sent again, because that could print twice."
        elif size != job.size:
            why = "The document was lost when this computer stopped."
        elif time.time() - job.created > self.STALE:
            why = "This job waited for more than %d days, so it was not printed any more." % (self.STALE // 86400)
        else:
            job.path, job.state, job.reason = path, PENDING, "none"
            return job
        job.state, job.reason, job.message, job.finished = ABORTED, "aborted-by-system", why, time.time()
        return job

    def _note(self, job: Job, path: str) -> None:
        """Write down what was asked for, so that the job can be taken up after a restart."""
        if self._mine:
            try:
                settle(path)
                _write(path + RECORD, json.dumps(job.record()))
            except (OSError, TypeError, ValueError):
                pass                             # it prints all the same, as long as this copy runs

    def _promise(self, number: int) -> None:
        """Job numbers go on after a restart, because other computers know their jobs by number."""
        if self._mine and number != self._promised:
            self._promised = number
            try:
                _write(os.path.join(self.store.folder, "spool", "next"), str(number))
            except OSError:
                pass

    # ------------------------------------------------------------ intake
    def create(self, printer: Printer, options: JobOptions, fmt: str = "application/octet-stream") -> Job:
        if not printer.accepting:
            raise PrintglotError("The printer '%s' is not accepting jobs right now." % printer.name)
        self._expire()
        with self._lock:
            waiting = sum(1 for j in self._jobs.values() if not j.done)
            if waiting >= 500:
                raise PrintglotError("There are too many jobs waiting. Cancel some first.")
            job = Job(self._next, printer.id, options, fmt)
            self._next += 1
            if self._next > self._promised:
                self._promise(self._next + 100)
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
        self._note(job, path)                        # not under the lock, because disks can be slow
        with self._lock:
            if job.done:                             # canceled in that moment
                self._clear(path)
                raise PrintglotError("That job is already finished.")
            job.state, job.reason = PENDING, "none"
            self._ensure_worker(job.printer_id)
            self._lock.notify_all()

    def submit_file(self, printer: Printer, source: str, options: JobOptions, fmt: Optional[str] = None, origin: str = "") -> Job:
        self.check_room()
        p = self.spool_path()
        try:
            shutil.copyfile(source, p)
            job = self.create(printer, options, fmt or "application/octet-stream")
            job.origin = origin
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
            while not job.done and not self._stop and time.monotonic() < end:
                self._lock.wait(0.5)
        return job

    # ------------------------------------------------------------ control
    def cancel(self, job: Job, reason: str = "job-canceled-by-user") -> bool:
        with self._lock:
            if job.done:
                return False
            job.called_off = True
            job.sending.cancel.set()
            if job.state in (PENDING, HELD):
                self._end(job, CANCELED, reason, "Canceled.")
            else:
                job.reason = "processing-to-stop-point"
            self._lock.notify_all()
            return True

    def close(self):
        """Stop printing.  What has not left yet waits for the next start, if this copy's jobs outlive it."""
        with self._lock:
            self._stop = True
            for j in self._jobs.values():
                if not j.done:
                    j.sending.cancel.set()
            self._lock.notify_all()
        end = time.monotonic() + GRACE + 2
        for t in list(self._workers.values()):
            t.join(max(0.0, end - time.monotonic()))
        if self._mine:
            self._promise(self._next)
            self._mine.close()
        elif self._folder:
            shutil.rmtree(self._folder, ignore_errors=True)

    # ------------------------------------------------------------ inside
    @classmethod
    def _unlink(cls, path: Optional[str], tries: int = 30) -> None:
        """Remove a file.  Windows refuses while another program has it open, so that is tried again for a minute."""
        if path:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
            except OSError:
                if tries:
                    again = threading.Timer(2, cls._unlink, (path, tries - 1))
                    again.daemon = True
                    again.start()

    def _clear(self, path: Optional[str]) -> None:
        """Remove a document and what lies beside it.  The record goes first: without it, nothing prints again."""
        if path:
            for end in (RECORD, MARK, "") if self._mine else ("",):
                self._unlink(path + end)

    def _trim(self):
        finished = [j.id for j in self._jobs.values() if j.done]
        for jid in finished[:max(0, len(finished) - self.KEEP)]:
            del self._jobs[jid]

    def _end(self, job: Job, state: int, reason: str, message: str = ""):
        with self._lock:
            if self._stop and self._mine and state != COMPLETED and not job.called_off:
                return                           # it stays on the disk for the next start
            job.state, job.reason, job.message, job.finished = state, reason, message, time.time()
            self._clear(job.path)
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
                job.sending.restart()
                run_job(printer, job.path, job.options, job.format, job.sending, on_page, job.path + MARK if self._mine else None)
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
