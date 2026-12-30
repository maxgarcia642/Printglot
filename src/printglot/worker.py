"""Runs each job in a process of its own.

The PDF engine (PDFium) cannot be used from two threads at once, and a damaged
document can crash it.  Separate processes let several printers draw pages at the
same time, and mean that a bad document spoils one job instead of the service.

The parent writes the order to the child's input and closes it.  The child answers
with lines of JSON: progress and, at the end, how it went.  To cancel, the parent
creates a file that the child looks for.  (The child must not wait for messages on
its input: on Windows, a thread waiting there freezes every library being loaded.)

Just before the first byte leaves for the printer, the child leaves a mark beside the
document.  Only one process can make that mark, so a job is never sent twice, not even
when the service crashes and starts again while an old child is still drawing.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Callable, Optional

from . import errors
from .config import Printer
from .errors import Canceled, DocumentError, PrintglotError, SendFailed, Unreachable
from .page import JobOptions
from .transports import Sending, Transport, open_transport
from .transports.base import shut

GRACE = 8.0                            # seconds a canceled job gets to stop by itself
WORK = "--work"                        # what tells a build with its own Python to do one job (see scripts/standalone.py)
# How a child ends when the system puts an end to it, as it does while the computer shuts down.
SHUT_DOWN = (0x40010004, 0xC000013A) if os.name == "nt" else (-signal.SIGTERM, -signal.SIGHUP, -signal.SIGINT)


def is_running(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, pid)              # only enough access to ask whether it ended
        if not h:
            return False
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        k32.CloseHandle(ctypes.c_void_p(h))
        return code.value == 259                             # "still active"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


def _has_ended(pid: int) -> Callable[[], bool]:
    """A question to ask again and again: has the service that started this process ended?"""
    if os.name == "nt":
        import ctypes
        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x100000, False, pid)            # held on to, so that no other process gets the same number
        return lambda: not h or k32.WaitForSingleObject(ctypes.c_void_p(h), 0) == 0
    first = os.getppid()
    return lambda: os.getppid() != first or not is_running(pid)


# ---------------------------------------------------------------- the mark

def settle(path: str) -> None:
    """Make sure that a file is on the disk and not only in memory."""
    for where in (path, os.path.dirname(path)) if os.name != "nt" else (path,):
        fd = os.open(where, os.O_RDONLY if os.name != "nt" else os.O_RDWR | os.O_BINARY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def leave_mark(path: str) -> None:
    """Note that a job is on its way.  Whoever finds the note must not send the job."""
    try:
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        settle(path)
    except FileExistsError:
        raise SendFailed("This job was already on its way when Printglot started again.")
    except OSError:
        pass                                                 # a disk in trouble must not keep the job from printing


def _forget(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


# ---------------------------------------------------------------- the parent's side

def run_job(printer: Printer, path: str, job: JobOptions, fmt: Optional[str], ctx: Sending,
            on_page: Callable[[int, Optional[int]], None], mark: Optional[str] = None) -> None:
    """Like pipeline.print_file, but in another process.  Raises the same errors.

    `mark` is where to note that the job is on its way.  The note is gone again if nothing left after all.
    """
    link = open_transport(printer.uri)
    if link.beside_the_web_server:
        _draw_here_send_there(link, printer, path, job, fmt, ctx, on_page, mark)
    else:
        _run(printer, path, job, fmt, ctx, on_page, mark)


def _draw_here_send_there(link: Transport, printer: Printer, path: str, job: JobOptions, fmt: Optional[str], ctx: Sending, on_page,
                          mark: Optional[str]) -> None:
    """Some printers fetch their jobs from the web server, which is in this process.  Only the drawing happens in another."""
    link.check_service()
    folder = tempfile.mkdtemp(dir=os.path.dirname(path), prefix="drawn-")
    try:
        _run(replace(printer, uri=Path(folder).as_uri() + "/"), path, job, fmt, Sending(job=job, cancel=ctx.cancel), on_page, None)
        if mark:
            ctx.starting = lambda: leave_mark(mark)
        for name in sorted(os.listdir(folder), key=lambda n: (len(n), n)):       # name, name-2, name-3 and so on
            with open(os.path.join(folder, name), "rb") as f:
                data = f.read()
            try:
                link.send([data], ctx)
            except Unreachable as e:
                if not ctx.begun:
                    raise
                raise SendFailed("The printer did not come back for the rest of the job. %s" % e)
    finally:
        ctx.starting = lambda: None
        shutil.rmtree(folder, ignore_errors=True)


def _run(printer: Printer, path: str, job: JobOptions, fmt: Optional[str], ctx: Sending, on_page, mark: Optional[str]) -> None:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (root, env.get("PYTHONPATH"))))
    extra = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}
    me = [sys.executable, WORK] if getattr(sys, "frozen", False) else [sys.executable, "-m", "printglot.worker"]
    child = subprocess.Popen(me, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, **extra)
    finished = threading.Event()
    stop = path + ".stop"
    threading.Thread(target=_watch_cancel, args=(child, ctx, finished, stop), daemon=True).start()
    result = None
    try:
        order = {"printer": asdict(printer), "options": asdict(job), "path": path, "format": fmt, "stop": stop,
                 "parent": os.getpid(), "mark": mark}
        try:
            child.stdin.write(json.dumps(order).encode())
            child.stdin.close()
        except OSError:
            pass                                    # it has already gone; the exit code tells
        for line in child.stdout:
            try:
                news = json.loads(line)
            except ValueError:
                continue
            ctx.sent = news.get("sent", ctx.sent)
            if "message" in news:
                ctx.report(news["message"])
            if "page" in news and not ctx.cancel.is_set():
                on_page(news["page"], news.get("total"))
            if "result" in news:
                result = news
        code = child.wait()
    finally:
        finished.set()
        _kill(child)
        shut(child.stdin)
        shut(child.stdout)
        _forget(stop)
    if result is None:
        if ctx.cancel.is_set():
            raise Canceled("The job was canceled.")
        if ctx.sent or mark and os.path.exists(mark):
            raise SendFailed("Printing stopped unexpectedly part of the way through (code %s)." % code)
        if code in SHUT_DOWN:
            raise Unreachable("The computer stopped this job before it was sent.")
        raise DocumentError("This document could not be drawn: the page renderer stopped unexpectedly (code %s)." % code)
    if mark and (result["result"] == "Unreachable" or result["result"] == "Canceled" and not result.get("sent")):
        _forget(mark)                               # nothing has reached the printer after all
    if result["result"] != "ok":
        raise getattr(errors, result["result"], PrintglotError)(result.get("error") or "Printing failed.")


def _watch_cancel(child, ctx: Sending, finished: threading.Event, stop: str):
    while not finished.is_set():
        if ctx.cancel.wait(0.5):
            break
    if finished.is_set():
        return
    try:
        open(stop, "w").close()
    except OSError:
        pass
    if not finished.wait(GRACE):
        _kill(child)
    _forget(stop)                                   # it may have been made just after the job had ended


def _kill(child):
    if child.poll() is not None:
        return
    try:
        if os.name == "nt":
            child.kill()
        else:
            os.killpg(child.pid, signal.SIGKILL)    # with any driver it started
    except OSError:
        pass
    child.wait()


# ---------------------------------------------------------------- the child's side

def main() -> int:
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)                                   # nothing else may write into the conversation
    talk = threading.Lock()

    def say(**news):
        with talk:
            out.write(json.dumps(news) + "\n")
            out.flush()

    order = json.loads(sys.stdin.buffer.read())
    o = order["options"]
    o["page_ranges"] = [tuple(r) for r in o["page_ranges"]]
    job, printer = JobOptions(**o), Printer(**order["printer"])
    alone = _has_ended(order["parent"])

    def starting():
        """The last moment at which the job can still be left to someone else."""
        if alone():
            raise Canceled("The service has stopped.")
        if order.get("mark"):
            leave_mark(order["mark"])

    ctx = Sending(job=job, report=lambda message: say(message=message), starting=starting)

    def mind():
        last = 0
        while True:
            time.sleep(0.3)
            if os.path.exists(order["stop"]) or alone():
                ctx.cancel.set()
            ctx.tell(2.0)                           # that the printer has stopped, if the sending thread is stuck in a write
            if ctx.sent != last:
                last = ctx.sent
                say(sent=last)

    threading.Thread(target=mind, daemon=True).start()

    def on_page(n, total):
        ctx.check()
        say(page=n, total=total)

    from .pipeline import print_file
    try:
        print_file(printer, order["path"], job, order["format"], ctx, on_page)
        say(result="ok", sent=ctx.sent)
    except PrintglotError as e:
        say(result=type(e).__name__, error=str(e), sent=ctx.sent)
    except MemoryError:
        say(result="DocumentError", error="This document needs more memory than this computer has free.", sent=ctx.sent)
    except Exception as e:
        say(result="PrintglotError", sent=ctx.sent,
            error="Something went wrong inside Printglot (%s: %s)." % (type(e).__name__, str(e)[:200]))
    out.flush()
    os._exit(0)                                     # do not wait for the listening thread


if __name__ == "__main__":
    sys.exit(main())
